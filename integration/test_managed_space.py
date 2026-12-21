import io
import multiprocessing
import os
import sqlite3
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from unittest.mock import Mock, call, patch

import business
import gateway
import managed_space as managed
import server
import space_sync


def _rotate_test_grant(folder, barrier):
    # Each child has its own gateway module and an independent in-memory session.
    provider = Path(folder, "provider")
    def issue(params):
        token = int(params["refresh_token"])
        time.sleep(0.04)
        if str(token) != provider.read_text():
            raise ValueError("consumed synthetic grant")
        provider.write_text(str(token + 1))
        return {"access_token": "ok", "refresh_token": str(token + 1)}
    with patch.object(gateway, "grant_dir", Path(folder)), patch.object(gateway, "tokens", side_effect=issue):
        barrier.wait(10)
        gateway.managed_access()


class ManagedAPITest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        location = patch.object(server, "DATABASE", str(Path(folder.name, "workbench.sqlite")))
        location.start()
        self.addCleanup(location.stop)
        server.init_db()
        self.db = sqlite3.connect(server.DATABASE)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(self.db.close)
        self.user = {"id": "editor", "name": "经办", "username": "editor"}
        business.session(self.db, self.user)
        self.db.execute("UPDATE biz_users SET role='lawyer',status='active'")
        for pid in ("P", "P2"):
            self.db.execute("INSERT INTO biz_projects(id,name,description) VALUES (?,?, '')", (pid, pid))
            self.db.execute("INSERT INTO biz_members(projectId,userId,access) VALUES (?,'editor','editor')", (pid,))
        self.db.execute("""INSERT INTO sync_bindings(id,projectId,spaceId,ownerId,name,rootId,
                     enabled,useModel,state,nextAt) VALUES ('managed-P','P','drive','editor','试点','drive',1,0,'idle',100)""")
        self.db.commit()
        self.file = {"id": "drive!file", "name": "原件.txt", "etag": '"v1"', "size": 5}
        self.service = Mock(root_id="drive", space_id="drive")
        self.service.list_files.return_value = [self.file]
        self.service.upload.return_value = self.file
        self.service.metadata.return_value = self.file
        self.service.check_read.return_value = self.file
        replaced = patch.object(managed, "service_cloud", return_value=self.service)
        self.get_service = replaced.start()
        self.addCleanup(replaced.stop)
        env = patch.dict(os.environ, WORKBENCH_MANAGED_PROJECT="P", WORKBENCH_MANAGED_SPACE="drive")
        env.start()
        self.addCleanup(env.stop)

    def call(self, operation, data=None, body=b"hello", headers=None):
        data = data if data is not None else {"projectId": "P"}
        handler = Mock(headers=headers or {"Content-Type": "application/octet-stream", "Content-Length": str(len(body))},
                       rfile=io.BytesIO(body), wfile=io.BytesIO())
        managed.handle(handler, operation, urlsplit("/?" + urlencode(data)), self.db, self.user)
        return handler

    def test_archive_follows_file_version_and_member_permissions(self):
        import file_classification
        params = dict(projectId="P", fileId=self.file["id"], etag=self.file["etag"], expectedActorId="editor")
        self.call("managed-upload", {"projectId":"P","name":"原件.txt"}, body="资产评估报告".encode())
        def archive(method="GET", **edits):
            return file_classification.dispatch(self.db,self.user,method,dict(params,**edits))
        initial=archive()
        self.assertEqual(initial["record"]["code"],"0202")
        self.assertIn("资产评估报告",initial["suggestion"]["excerpt"])
        changed=archive("POST",code="0202",tags=["基准日","基准日"],revision=1)
        self.assertEqual(changed["record"]["tags"],["基准日"])
        with self.assertRaises(server.ApiError) as conflict:
            archive("POST",code="",tags=[],revision=1)
        self.assertEqual(conflict.exception.status,409)
        self.db.execute("UPDATE biz_members SET access='viewer' WHERE projectId='P'")
        self.db.commit()
        self.assertFalse(archive()["editable"])
        with self.assertRaises(business.BusinessError):
            archive("POST",code="",tags=[],revision=2)
        self.db.execute("UPDATE biz_users SET role='client'")
        self.db.execute("UPDATE managed_file_access SET visibility='shared'")
        self.db.commit()
        with self.assertRaises(server.ApiError) as denied:
            archive()
        self.assertEqual(denied.exception.status,403)
        listing=self.call("managed-files",{"projectId":"P","fileId":self.file["id"]}).write_json.call_args.args[1]
        self.assertEqual(listing["files"][0]["name"],self.file["name"])
        self.assertNotIn("archive",listing["files"][0])
        self.service.list_files.assert_not_called()

    def test_archive_keeps_ambiguous_document_for_review(self):
        import file_classification
        data="资产评估报告".encode()
        result=file_classification.classify_stream("信托合同.txt",io.BytesIO(data),len(data))
        self.assertEqual(result["code"],"")
        self.assertEqual(result["suggestion"]["candidates"],["0202","0101"])
        damaged=file_classification.classify_stream("附件.docx",io.BytesIO(b"broken"),6)
        self.assertEqual(damaged["code"],"")

    def test_platform_membership_controls_visibility_upload_and_revocation(self):
        listing = self.call("managed-files").write_json.call_args.args[1]
        self.assertTrue(listing["managed"] and listing["canUpload"] and listing["canUploadInternal"])
        self.assertEqual(listing["actorId"], "editor")
        self.assertFalse(listing["canManageVisibility"])
        self.assertEqual(listing["files"], [dict(self.file, visibility="internal", uploadedBy=None,
                                               uploadedAt=None, canReturnToSubmitter=False, canAttachToTask=True)])
        upload = {"projectId": "P", "name": "原件.txt"}
        status, payload = self.call("managed-upload", upload).write_json.call_args.args
        self.assertEqual(status,201)
        self.assertEqual(payload["file"]["visibility"],"internal")
        self.assertEqual(payload["file"]["uploadedBy"],"经办")
        self.assertTrue(payload["file"]["uploadedAt"])
        name, stream, size = self.service.upload.call_args.args
        self.assertEqual((name, size), ("原件.txt", 5))
        self.assertTrue(stream.closed)
        audit = self.db.execute("SELECT actorId,entityId,detail FROM biz_audit WHERE action='cloud.upload'").fetchone()
        self.assertEqual(tuple(audit), ("editor", self.file["id"], '原件.txt · 版本 "v1"'))
        self.assertEqual(self.db.execute("SELECT nextAt FROM sync_bindings").fetchone()[0], 0)
        self.db.execute("UPDATE biz_members SET access='viewer' WHERE projectId='P'")
        self.db.commit()
        self.assertFalse(self.call("managed-files").write_json.call_args.args[1]["canUpload"])
        self.get_service.reset_mock()
        with self.assertRaises(business.BusinessError) as exc:
            self.call("managed-upload", upload)
        self.assertEqual(exc.exception.status, 403)
        self.db.execute("UPDATE biz_members SET access='remove' WHERE projectId='P'")
        for operation, data in (("managed-files", {"projectId": "P"}),
                                ("managed-source", {"projectId": "P", "id": "drive!file", "etag": "v1"})):
            with self.assertRaises(business.BusinessError) as exc:
                self.call(operation, data)
            self.assertEqual(exc.exception.status, 404)
        self.get_service.assert_not_called()

    def test_legacy_project_and_unconfigured_managed_binding(self):
        self.assertEqual(self.call("managed-files", {"projectId": "P2"}).write_json.call_args.args,
                         (200, {"managed": False}))
        for config in ("", "another"):
            with patch.dict(os.environ, WORKBENCH_MANAGED_SPACE=config):
                with self.assertRaises(business.BusinessError) as exc:
                    self.call("managed-files")
                self.assertEqual(exc.exception.status, 503)
        self.get_service.assert_not_called()

    def test_client_submitter_can_deliver_evidence_and_cannot_edit_ledger(self):
        self.db.execute("UPDATE biz_users SET role='client' WHERE id='editor'")
        self.db.execute("UPDATE biz_members SET access='submitter' WHERE projectId='P'")
        self.db.commit()
        self.assertTrue(self.call("managed-files").write_json.call_args.args[1]["canUpload"])
        upload = {"projectId": "P", "name": "原件.txt"}
        self.assertEqual(self.call("managed-upload", upload).write_json.call_args.args[0], 201)
        with self.assertRaises(business.BusinessError) as exc:
            business.dispatch(self.db, self.user, "entries", "POST", {"projectId": "P", "type": "flow"})
        self.assertEqual(exc.exception.status, 403)
        self.db.execute("UPDATE biz_projects SET archived=1 WHERE id='P'")
        self.db.commit()
        self.assertFalse(self.call("managed-files").write_json.call_args.args[1]["canUpload"])
        with self.assertRaises(business.BusinessError) as exc:
            self.call("managed-upload", upload)
        self.assertEqual(exc.exception.status, 403)

    def test_invalid_upload_never_reaches_storage(self):
        for name in (".", "..", ".hidden", "../材料", "x\\y", "a%2fb", "a\r\nb", "a" * 256):
            with self.assertRaises(server.ApiError):
                self.call("managed-upload", {"projectId": "P", "name": name})
        for length, status in (("8x", 400), (str(100 * 1024 * 1024 + 1), 413), ("7", 400)):
            with self.assertRaises(server.ApiError) as exc:
                self.call("managed-upload", {"projectId": "P", "name": "a"}, headers={
                    "Content-Type": "application/octet-stream", "Content-Length": length})
            self.assertEqual(exc.exception.status, status)
        with self.assertRaises(server.ApiError):
            self.call("managed-files", {"projectId": "P", "spaceId": "other"})
        self.service.upload.assert_not_called()

    def test_large_upload_reads_in_bounded_chunks_and_closes_the_staged_file(self):
        size = 8 * 1024 * 1024 + 1
        handler = Mock(headers={"Content-Type": "application/octet-stream", "Content-Length": str(size)})
        def read(count):
            self.assertGreater(count, 0)
            self.assertLessEqual(count, 1024 * 1024)
            return b"x" * count
        def upload(name, staged, length):
            self.assertEqual(length, size)
            self.assertEqual(staged.tell(), 0)
            self.assertEqual(os.fstat(staged.fileno()).st_size, size)
            self.assertEqual(staged.read(1), b"x")
            return dict(self.file, name=name, size=size)
        handler.rfile.read.side_effect = read
        self.service.upload.side_effect = upload
        managed.handle(handler, "managed-upload", urlsplit("/?projectId=P&name=large.pdf"), self.db, self.user)
        self.assertEqual(handler.write_json.call_args.args[0], 201)
        self.assertTrue(self.service.upload.call_args.args[1].closed)

    def test_download_keeps_actor_and_rechecks_membership(self):
        @contextmanager
        def download(*args):
            res = io.BytesIO(b"hello")
            res.getheader = lambda header, default="": "5" if header == "Content-Length" else default
            yield res
        self.service.download.side_effect = download
        params = {"projectId": "P", "id": "drive!file", "etag": '"v1"'}
        h = self.call("managed-source", params)
        self.assertEqual(h.wfile.getvalue(), b"hello")
        self.assertEqual(self.db.execute("SELECT actorId FROM biz_audit WHERE action='cloud.download'").fetchone()[0],
                         "editor")
        def revoke(*args):
            self.db.execute("UPDATE biz_members SET access='remove'")
            self.db.commit()
            return download()
        self.service.download.side_effect = revoke
        with self.assertRaises(business.BusinessError):
            self.call("managed-source", params)

    def test_large_pdf_preview_is_local_and_bounded(self):
        import analysis
        def render(tool, args, seconds):
            self.assertEqual(tool, "pdftotext")
            Path(args[-1]).write_text("正文\n"*3200 + "\f\f末行\f", encoding="utf-8")
        warnings = []
        with patch("ocr._run", side_effect=render):
            rows = managed._long_pdf_preview(b"pdf", warnings)
        self.assertEqual(rows["第 3 页 · 第 1 行"], "末行")
        self.assertEqual(len(rows), 3201)
        self.assertTrue(warnings)
        self.assertEqual(analysis.MAX_CHARS, 60_000)
        with patch("ocr._run", side_effect=lambda _, args, __: Path(args[-1]).write_bytes(b"x\n"*16001)):
            with self.assertRaises(server.ApiError) as caught:
                managed._long_pdf_preview(b"pdf", [])
        self.assertEqual(caught.exception.status, 413)

    def test_local_preview_tracks_original_version_and_rechecks_readers(self):
        params = {"projectId": "P", "id": self.file["id"], "etag": self.file["etag"]}
        self.service.download.side_effect = lambda *_: io.BytesIO("合同正文".encode())
        with patch("analysis._model", side_effect=AssertionError("模型不参与阅卷预览")):
            result = self.call("managed-preview", params).write_json.call_args.args[1]
        self.assertEqual(result["lines"], [{"location":"第 1 行", "text":"合同正文"}])
        self.assertEqual(result["etag"], self.file["etag"])
        with self.assertRaises(server.ApiError) as stale:
            self.call("managed-preview", dict(params, etag="changed"))
        self.assertEqual(stale.exception.status, 409)
        def revoke(*_):
            self.db.execute("DELETE FROM biz_members WHERE projectId='P'")
            self.db.commit()
            return io.BytesIO(b"private")
        self.service.download.side_effect = revoke
        with self.assertRaises(business.BusinessError):
            self.call("managed-preview", params)

    def test_managed_page_rechecks_reader_after_render_and_rejects_stale_links(self):
        self.file.update(name="合成合同.pdf")
        params = {"projectId": "P", "id": self.file["id"], "etag": self.file["etag"], "page": "2"}
        self.service.download.side_effect = lambda *_: io.BytesIO(b"synthetic")
        rendered = dict(pages=7, page=2, image="synthetic-image")
        with patch("review_anchor.pdf_page", return_value=rendered) as render:
            response = self.call("managed-page", params).write_json.call_args.args[1]
            self.assertEqual(response, rendered | dict(actorId=self.user["id"], etag=self.file["etag"]))
            with self.assertRaises(server.ApiError) as stale:
                self.call("managed-page", dict(params, etag="old-version"))
            self.assertEqual(stale.exception.status, 409)
            render.assert_called_once_with(b"synthetic", 2, render=True)
            def revoke(*_, **kwargs):
                with self.db:
                    self.db.execute("DELETE FROM biz_members WHERE projectId='P' AND userId='editor'")
                return rendered
            render.side_effect = revoke
            with self.assertRaises(business.BusinessError):
                self.call("managed-page", params)
        self.assertEqual(self.db.execute("SELECT count(*) FROM biz_audit WHERE action='cloud.preview'").fetchone()[0], 1)

    def add_member(self, uid, role, access):
        actor = {"id":uid, "name":"同名成员", "username":uid}
        business.session(self.db,actor)
        with self.db:
            self.db.execute("UPDATE biz_users SET status='active',role=? WHERE id=?", (role,uid))
            self.db.execute("INSERT INTO biz_members(projectId,userId,access) VALUES ('P',?,?)", (uid,access))
        return actor

    def api(self, operation, data):
        handler = object.__new__(server.Handler)
        handler.path = server.API + operation + "?" + urlencode(data)
        handler.command = "GET"
        personal = Mock()
        personal.identity.return_value = self.user
        handler.cloud_client = lambda: personal
        handler.write_json = Mock()
        handler.dispatch()
        return handler.write_json.call_args.args[1]

    def test_two_submitters_publication_withdrawal_and_legacy_evidence(self):
        manager = self.add_member("manager","manager","manager")
        submitter = self.add_member("client1","client","submitter")
        other = self.add_member("client2","client","submitter")
        src = {"projectId":"P","id":self.file["id"],"etag":self.file["etag"]}
        old_src = {"projectId":"P","fileId":self.file["id"],"etag":self.file["etag"]}
        project = {"projectId":"P"}
        def files():
            return self.call("managed-files").write_json.call_args.args[1]["files"]
        def change(previous,scope,**extra):
            return self.call("managed-visibility",dict(src,previous=previous,visibility=scope) | extra,body=b"")
        self.user = submitter
        self.assertEqual(files(), [])
        for scope in ("internal","shared"):
            with self.assertRaises(server.ApiError) as denied:
                self.call("managed-upload",dict(project,name="交件.pdf",visibility=scope))
            self.assertEqual(denied.exception.status,403)
        self.service.upload.assert_not_called()
        entry = self.call("managed-upload",dict(project,name="交件.pdf")).write_json.call_args.args[1]["file"]
        self.assertEqual(entry["visibility"],"submission")
        self.assertTrue(entry["canReturnToSubmitter"])
        self.assertEqual(entry["uploadedBy"],submitter["name"])
        self.assertEqual(files(), [entry])
        self.assertEqual(len(self.api("records",project)["records"]),1)
        with self.assertRaises(server.ApiError) as denied:
            change("submission","shared")
        self.assertEqual(denied.exception.status,403)
        self.user = other
        self.assertEqual(files(),[])
        self.assertEqual(self.api("records",project)["records"],[])
        self.get_service.reset_mock()
        with self.assertRaises(server.ApiError) as denied:
            self.call("managed-source",src)
        self.assertEqual(denied.exception.status,404)
        self.get_service.assert_not_called()
        with self.assertRaises(server.ApiError) as denied:
            self.api("source",old_src)
        self.assertEqual(denied.exception.status,404)
        with self.assertRaises(business.BusinessError):
            self.api("audit",project)

        self.user = manager
        with self.assertRaises(server.ApiError) as stale:
            change("submission","shared",etag="stale")
        self.assertEqual(stale.exception.status,409)
        change("submission","shared")
        with self.assertRaises(server.ApiError) as stale:
            change("submission","internal")
        self.assertEqual(stale.exception.status,409)
        published = business.dispatch(self.db, manager, "entries","POST",
            dict(project,type="followup",title="业务进展",notes="交件的原文摘录",clientVisible=True))["entry"]
        with self.db:
            self.db.execute("""INSERT INTO ai_drafts(id,binding,project,file,etag,kind,payload,created,adopted)
                               VALUES ('draft','managed-P','P',?,'"v1"','followup','{}','2026',?)""",
                            (self.file["id"],published["id"]))
        self.user = other
        self.assertEqual(files()[0]["visibility"],"shared")
        self.assertFalse(files()[0]["canAttachToTask"])
        self.assertEqual(self.api("entries",project)["entries"][0]["notes"],"交件的原文摘录")
        self.user = manager
        change("shared","submission")
        self.user = other
        self.assertEqual(files(),[])
        self.assertEqual(self.api("entries",dict(project,q="原文摘录"))["entries"],[])
        with self.assertRaises(server.ApiError) as revoked:
            self.api("source",old_src)
        self.assertEqual(revoked.exception.status,404)
        self.user = submitter
        self.assertEqual(len(files()),1)
        self.assertEqual(len(self.api("entries",project)["entries"]),1)
        with self.db:
            self.db.execute("UPDATE biz_members SET access='remove' WHERE userId=?", (submitter["id"],))
        with self.assertRaises(business.BusinessError) as revoked:
            self.call("managed-source",src)
        self.assertEqual(revoked.exception.status,404)

    def test_retired_demo_upload_does_not_restore_access_on_restart(self):
        for key in ("drive!old", "drive!keep"):
            business.append_audit(self.db,self.user,"cloud.upload","P",key,"")
        business.append_audit(self.db,self.user,"case.retire.demo","P","drive!old","")
        business.append_audit(self.db,self.user,"case.retire.demo","P2","drive!keep","")
        managed.init(self.db)
        managed.init(self.db)
        self.assertEqual([tuple(row) for row in self.db.execute(
            "SELECT file,visibility FROM managed_file_access WHERE project='P'")], [("drive!keep","internal")])
        business.append_audit(self.db,self.user,"cloud.upload","P","drive!old","")
        managed.init(self.db)
        self.assertEqual(self.db.execute(
            "SELECT count(*) FROM managed_file_access WHERE project='P'").fetchone()[0],2)

    def test_legacy_audit_attribution_does_not_infer_consent(self):
        manager = self.add_member("owner","manager","manager")
        client = self.add_member("legacy","client","viewer")
        business.append_audit(self.db,client,"cloud.upload","P",self.file["id"],"上传")
        managed.init(self.db)
        self.db.commit()
        self.user = client
        self.assertEqual(self.call("managed-files").write_json.call_args.args[1]["files"],[])
        self.user = manager
        record = self.call("managed-files").write_json.call_args.args[1]["files"][0]
        self.assertEqual(record["uploadedBy"],client["name"])
        self.assertTrue(record["uploadedAt"])
        self.assertFalse(record["canReturnToSubmitter"])
        self.assertEqual(record["visibility"],"internal")
        src = {"projectId":"P","id":self.file["id"],"etag":self.file["etag"],"previous":"internal"}
        with self.assertRaises(server.ApiError) as invalid:
            self.call("managed-visibility",dict(src,visibility="submission"),body=b"")
        self.assertEqual(invalid.exception.status,400)
        self.call("managed-visibility",dict(src,visibility="shared"),body=b"")
        managed.init(self.db)
        self.db.commit()
        self.user = client
        self.assertEqual(self.call("managed-files").write_json.call_args.args[1]["files"][0]["visibility"],"shared")
        self.user = manager
        with self.db:
            self.db.execute("UPDATE biz_projects SET archived=1 WHERE id='P'")
        with self.assertRaises(server.ApiError) as denied:
            self.call("managed-visibility",dict(src,previous="shared",visibility="internal"),body=b"")
        self.assertEqual(denied.exception.status,403)

    def test_cross_project_file_binding_and_old_source_denied(self):
        data = {"projectId":"P2","fileId":self.file["id"],"etag":self.file["etag"]}
        personal = Mock()
        with self.assertRaises(server.ApiError) as denied:
            server.operate(self.db,personal,self.user,"records",data)
        self.assertEqual(denied.exception.status,404)
        personal.check_read.assert_not_called()
        with self.db:
            self.db.execute("INSERT INTO project_files(project,file,bound_etag) VALUES ('P2',?,?)",
                            (self.file["id"],self.file["etag"]))
        self.assertEqual(self.api("records",{"projectId":"P2"})["records"],[])
        with self.assertRaises(server.ApiError) as denied:
            self.api("source",data)
        self.assertEqual(denied.exception.status,404)

    def test_same_name_client_uploads_keep_distinct_private_files_and_original_download_names(self):
        actors = [self.add_member(uid,"client","submitter") for uid in ("client-a","client-b")]
        storage = {}
        def upload(name,body,size):
            self.assertNotIn(name,storage)
            self.assertRegex(name,r"^[0-9a-f]{48}\.pdf$")
            item = dict(self.file, name=name,id=f"drive!{len(storage)+1}")
            storage[name] = item
            return item
        def get(file_id):
            return next(f for f in storage.values() if f["id"] == file_id)
        @contextmanager
        def download(file_id,etag):
            response = io.BytesIO(b"hello")
            response.getheader = lambda *args:"5"
            yield response
        self.service.upload.side_effect = upload
        self.service.metadata.side_effect = get
        self.service.check_read.side_effect = get
        self.service.list_files.side_effect = lambda:list(storage.values())
        self.service.download.side_effect = download
        name = "身份证明.pdf"
        project = {"projectId":"P"}
        from urllib.parse import quote
        self.user = actors[0]
        with self.assertRaises(server.ApiError) as switch:
            self.call("managed-upload",dict(project,name=name,expectedActorId=actors[1]["id"]))
        self.assertEqual(switch.exception.status,409)
        self.service.upload.assert_not_called()
        for actor in actors:
            self.user = actor
            uploaded = self.call("managed-upload",dict(project,name=name,expectedActorId=actor["id"])).write_json.call_args.args[1]["file"]
            self.assertEqual(uploaded["name"],name)
        for actor in actors:
            self.user = actor
            file, = self.call("managed-files").write_json.call_args.args[1]["files"]
            record, = self.api("records",project)["records"]
            self.assertEqual((file["name"],record["name"],record["fileId"]),(name,name,file["id"]))
            h = self.call("managed-source",dict(project,id=file["id"],etag=file["etag"]))
            h.send_header.assert_any_call("Content-Disposition","attachment; filename*=UTF-8''"+quote(name))
            self.assertEqual(h.wfile.getvalue(),b"hello")


class ConnectorTest(unittest.TestCase):
    def setUp(self):
        self.storage = Mock()
        self.connector = managed.ProjectSpace(self.storage, "drive", "drive")
        self.root = dict(id="drive", dir=True, self=True)
        self.file = dict(id="file", dir=False, self=False, name="原件.txt", etag='"v1"', size=5)

    def test_reads_only_root_files_by_current_name_and_etag(self):
        @contextmanager
        def response(method, path, headers, accepted):
            self.assertEqual(method, "GET")
            self.assertEqual(path, "/dav/spaces/drive/%E5%8E%9F%E4%BB%B6.txt")
            self.assertEqual(headers, {"If-Match": '"v1"'})
            body = io.BytesIO(b"hello")
            body.getheader = lambda name: '"v1"'
            yield body
        self.storage.response.side_effect = response
        entries = [self.root, self.file, dict(self.file, id="folder", dir=True),
                   dict(self.file, name="../bad", id="outside")]
        with patch.object(space_sync, "_dav", return_value=entries):
            for file_id in ("other", "folder", "outside"):
                with self.assertRaises(server.ApiError) as exc:
                    self.connector.metadata(file_id)
                self.assertEqual(exc.exception.status, 404)
            with self.assertRaises(server.ApiError) as exc:
                with self.connector.download("file", '"v2"'):
                    self.fail()
            self.assertEqual(exc.exception.status, 409)
            with self.connector.download("file", '"v1"') as body:
                self.assertEqual(body.read(), b"hello")
        with patch.object(space_sync, "_dav", return_value=[dict(self.root, id="other"), self.file]):
            with self.assertRaises(server.ApiError):
                self.connector.list_files()

    def test_creation_uses_create_only_move_and_never_overwrites_duplicate(self):
        paths = []
        @contextmanager
        def response(method, path, body=None, headers=None, accepted=()):
            paths.append(path)
            self.assertEqual(accepted, (201,))
            self.assertRegex(path, r"^/dav/spaces/drive/\.workbench-upload-[0-9a-f]{48}\.tmp$")
            if method == "PUT":
                self.assertEqual(body.read(), b"hello")
                self.assertEqual(headers["Content-Length"], "5")
            else:
                self.assertEqual(method, "MOVE")
                self.assertEqual(headers, {"Destination": "https://localhost:19200/dav/spaces/drive/%E5%8E%9F%E4%BB%B6.txt",
                                           "Overwrite": "F"})
                self.assertEqual(paths[0], path)
            res = Mock()
            res.getheader.side_effect = {"OC-FileId": "file", "ETag": '"v1"'}.get
            yield res
        self.storage.response.side_effect = response
        with patch.object(space_sync, "_dav", side_effect=[[self.root], [self.root, self.file], [self.root, self.file]]):
            self.assertEqual(self.connector.upload("原件.txt", io.BytesIO(b"hello"), 5)["id"], "file")
            with self.assertRaises(server.ApiError) as exc:
                self.connector.upload("原件.txt", io.BytesIO(b"hello"), 5)
            self.assertEqual(exc.exception.status, 409)
        self.assertEqual(self.storage.response.call_count, 2)

    def test_collision_during_move_leaves_uncertain_hidden_file_untouched(self):
        @contextmanager
        def response(method, path, body=None, headers=None, accepted=()):
            if method == "MOVE":
                raise server.ApiError(409, "precondition")
            self.assertEqual(method, "PUT")
            yield Mock()
        self.storage.response.side_effect = response
        with patch.object(space_sync, "_dav", return_value=[self.root]), self.assertLogs(level="WARNING"):
            with self.assertRaises(server.ApiError) as exc:
                self.connector.upload("原件.txt", io.BytesIO(b"hello"), 5)
        self.assertEqual(exc.exception.status, 409)
        self.assertEqual(self.storage.response.call_count, 2)

    def test_uncertain_move_resolves_committed_target_or_retries_verified_stage_only(self):
        for committed in (True,False):
            with self.subTest(committed=committed):
                moves = []
                stage = ".workbench-upload-" + "a"*48 + ".tmp"
                @contextmanager
                def response(method,path,body=None,headers=None,accepted=()):
                    if method == "MOVE":
                        moves.append(dict(headers))
                        if len(moves) == 1:
                            raise server.ApiError(502,"上游响应不确定")
                    res = Mock()
                    res.getheader.side_effect = {"OC-FileId":"file","ETag":'"v1"'}.get
                    yield res
                self.storage.response.side_effect = response
                current = self.file if committed else dict(self.file,name=stage)
                with patch.object(space_sync,"_dav",side_effect=[[self.root],[self.root,current],[self.root,self.file]]), \
                     patch.object(managed.secrets,"token_hex",return_value="a"*48):
                    self.assertEqual(self.connector.upload("原件.txt", io.BytesIO(b"hello"), 5)["id"],"file")
                self.assertEqual(len(moves),1 if committed else 2)
                self.assertTrue(all(headers["Overwrite"]=="F" for headers in moves))
                if not committed:
                    self.assertEqual(moves[-1]["If-Match"],'"v1"')

    def test_uncertain_move_never_moves_an_unrecognized_staged_file(self):
        stage = ".workbench-upload-" + "a"*48 + ".tmp"
        @contextmanager
        def response(method,*args,**kwargs):
            if method == "MOVE":
                raise server.ApiError(502,"上游响应不确定")
            yield Mock(getheader=lambda name:"original-id")
        self.storage.response.side_effect = response
        with patch.object(space_sync,"_dav",side_effect=[[self.root],[self.root,dict(self.file,name=stage,id="other")]]), \
             patch.object(managed.secrets,"token_hex",return_value="a"*48),self.assertLogs(level="WARNING"), \
             self.assertRaises(server.ApiError) as uncertain:
            self.connector.upload("原件.txt", io.BytesIO(b"hello"), 5)
        self.assertEqual(uncertain.exception.status,502)
        self.assertEqual(self.storage.response.call_count,2)

    def test_exact_opencloud_root_id_and_private_staging_files(self):
        cloud = managed.ProjectSpace(self.storage, "storage$drive", "storage$drive")
        entry = dict(self.root, id="storage$drive!drive")
        hidden = dict(self.file, name=".workbench-upload-123.tmp")
        with patch.object(space_sync, "_dav", return_value=[entry, self.file, hidden]):
            self.assertEqual([f["id"] for f in cloud.list_files()], ["file"])
        for wrong in (dict(entry, id="storage$drive!other"), dict(entry, self=False)):
            with patch.object(space_sync, "_dav", return_value=[wrong]), self.assertRaises(server.ApiError):
                cloud.list_files()

    def test_scoped_project_folder_pins_identity_and_all_file_operations(self):
        folder_id = "drive!new-folder"
        folder = dict(self.root, id=folder_id, name="示例项目")
        current_files = [folder]
        file = dict(self.file, id="drive!new-file", name="test.txt")
        self.storage.identity.return_value = {"id":"svc"}
        drives = {"drive":dict(type="project", id="drive", rootId="drive")}

        def dav(cloud, root, path, depth):
            self.assertIs(cloud, self.storage)
            if (root, path, depth) == ("drive", "示例项目", 0):
                return [folder]
            self.assertEqual((root, path, depth), (folder_id, "", 1))
            return current_files

        @contextmanager
        def response(method, path, body=None, headers=None, accepted=()):
            base = "/dav/spaces/drive%21new-folder/"
            self.assertTrue(path.startswith(base))
            if method == "PUT":
                self.assertTrue(path[len(base):].startswith(".workbench-upload-"))
                self.assertEqual(body.read(), b"hello")
            elif method == "MOVE":
                self.assertEqual(headers["Destination"], "https://localhost:19200" + base + "test.txt")
                current_files.append(file)
            else:
                self.assertEqual((method, path, headers["If-Match"]), ("GET", base + "test.txt", '"v1"'))
            content = io.BytesIO(b"hello")
            content.getheader = {"OC-FileId":file["id"], "ETag":file["etag"]}.get
            yield content

        self.storage.response.side_effect = response
        with patch.dict(os.environ, WORKBENCH_MANAGED_PROJECT="P", WORKBENCH_MANAGED_SPACE="drive",
                        WORKBENCH_MANAGED_SERVICE_USER="svc", WORKBENCH_MANAGED_ROOT=folder_id,
                        WORKBENCH_MANAGED_FOLDER_NAME="示例项目"), patch.object(gateway, "managed_access", return_value="test"), \
             patch.object(managed, "Cloud", return_value=self.storage), patch.object(space_sync, "_drives", return_value=drives), \
             patch.object(space_sync, "_dav", side_effect=dav):
            connector = managed.service_cloud()
            self.assertEqual(connector.list_files(), [])
            self.assertEqual(connector.upload("test.txt", io.BytesIO(b"hello"), 5)["id"], file["id"])
            self.assertEqual(connector.check_read(file["id"])["id"], file["id"])
            with connector.download(file["id"], file["etag"]) as body:
                self.assertEqual(body.read(), b"hello")
            with self.assertRaises(server.ApiError) as denied, connector.download("drive!old-sibling", '"v1"'):
                self.fail("旧空间原件不可达")
            self.assertEqual(denied.exception.status, 404)
            for replacement in (dict(folder, id="drive!replacement"), dict(folder, name="已改名"),
                                dict(folder, dir=False), dict(folder, self=False)):
                with patch.object(space_sync, "_dav", return_value=[replacement]), self.assertRaises(server.ApiError):
                    managed.service_cloud()
            for invalid in ({"WORKBENCH_MANAGED_ROOT":""}, {"WORKBENCH_MANAGED_FOLDER_NAME":""},
                            {"WORKBENCH_MANAGED_ROOT":"foreign!folder"}):
                with patch.dict(os.environ, invalid), self.assertRaises(server.ApiError):
                    managed.service_cloud()

    def test_source_fails_closed_for_replaced_credentials_or_broadened_cloud_permissions(self):
        self.storage.identity.return_value = {"id": "svc"}
        drive = dict(type="project", id="drive", rootId="drive")
        with patch.dict(os.environ, WORKBENCH_MANAGED_PROJECT="P", WORKBENCH_MANAGED_SPACE="drive",
                        WORKBENCH_MANAGED_SERVICE_USER="svc"), patch.object(gateway, "managed_access", return_value="test"), \
             patch.object(managed, "Cloud", return_value=self.storage), patch.object(space_sync, "_drives") as lookup:
            lookup.return_value = {"drive": drive}
            self.assertEqual(managed.service_cloud().root_id, "drive")
            lookup.return_value = {"drive": drive, "other": dict(drive, id="other")}
            with self.assertRaises(server.ApiError):
                managed.service_cloud()
            self.storage.identity.return_value = {"id": "different"}
            with self.assertRaises(server.ApiError):
                managed.service_cloud()

    def test_dedicated_refresh_survives_restart_without_touching_personal_grants(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(gateway, "grant_dir", Path(folder)), \
             patch.object(gateway, "managed_session", None), patch.object(gateway, "tokens") as refresh:
            path = Path(folder, "managed-refresh")
            path.write_text("r0")
            refresh.return_value = {"access_token": "a1", "refresh_token": "r1", "expires_in": 600}
            self.assertEqual(gateway.managed_access(), "a1")
            self.assertEqual(gateway.managed_access(), "a1")
            self.assertEqual(refresh.call_count, 1)
            self.assertEqual(path.read_text(), "r1")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            gateway.managed_session = None
            refresh.return_value = {"access_token": "a2", "expires_in": 600}
            self.assertEqual(gateway.managed_access(), "a2")
            refresh.assert_called_with({"grant_type": "refresh_token", "refresh_token": "r1"})
            self.assertEqual(list(Path(folder).iterdir()), [path])

    def test_cloud_401_rechecks_full_binding_once_with_refreshed_access(self):
        drive = dict(type="project", id="drive", rootId="drive")
        folder = dict(self.root, name="folder", id="drive!folder")
        env = dict(WORKBENCH_MANAGED_PROJECT="P", WORKBENCH_MANAGED_SPACE="drive",
                   WORKBENCH_MANAGED_SERVICE_USER="svc", WORKBENCH_MANAGED_ROOT=folder["id"],
                   WORKBENCH_MANAGED_FOLDER_NAME=folder["name"])
        for result in ("success", "second 401", "wrong identity", "extra space", "changed folder"):
            first, second = Mock(), Mock()
            first.identity.return_value = {"id":"svc"}
            second.identity.return_value = {"id":"other" if result == "wrong identity" else "svc"}
            drives = {"drive":drive}
            if result == "extra space":
                drives["other"] = dict(drive, id="other")
            elif result == "second 401":
                second.identity.side_effect = server.CloudUnauthorized()
            with self.subTest(result=result), patch.dict(os.environ, env), \
                 patch.object(gateway, "managed_access", side_effect=["old","new"]) as access, \
                 patch.object(managed, "Cloud", side_effect=[first, second]), \
                 patch.object(space_sync, "_drives", side_effect=[server.CloudUnauthorized(), drives]), \
                 patch.object(space_sync, "_dav", return_value=[] if result=="changed folder" else [folder]) as dav:
                if result == "success":
                    self.assertEqual(managed.service_cloud().root_id, folder["id"])
                    dav.assert_called_once_with(second, "drive", "folder", 0)
                else:
                    with self.assertRaises(server.ApiError) as denied:
                        managed.service_cloud()
                    self.assertEqual(denied.exception.status, 503)
                second.identity.assert_called_once_with()
                self.assertEqual(access.call_args_list, [call(), call(rejected="old")])

    def test_only_an_upstream_401_retries_managed_access(self):
        for failure in (server.ApiError(401,"malformed identity"), server.ApiError(403,"forbidden"),
                        server.ApiError(404,"missing"), OSError("unreachable")):
            with self.subTest(failure=failure), patch.dict(os.environ, WORKBENCH_MANAGED_PROJECT="P",
                     WORKBENCH_MANAGED_SPACE="drive", WORKBENCH_MANAGED_SERVICE_USER="svc"), \
                 patch.object(gateway, "managed_access",return_value="cached") as access, \
                 patch.object(managed, "Cloud", return_value=self.storage):
                self.storage.identity.side_effect = failure
                with self.assertRaises(server.ApiError):
                    managed.service_cloud()
                access.assert_called_once_with()

    def test_concurrent_401s_only_replace_the_rejected_cached_access(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(gateway,"grant_dir",Path(folder)), \
             patch.object(gateway,"managed_session",None), patch.object(gateway,"tokens") as exchange:
            Path(folder,"managed-refresh").write_text("r0")
            exchange.side_effect = [{"access_token":"a1","refresh_token":"r1"},{"access_token":"a2","refresh_token":"r2"}]
            self.assertEqual(gateway.managed_access(), "a1")
            with ThreadPoolExecutor(4) as pool:
                tries = [pool.submit(gateway.managed_access,rejected="a1") for _ in range(4)]
                self.assertEqual([t.result(timeout=5) for t in tries], ["a2"]*4)
            self.assertEqual(exchange.call_count,2)

    def test_managed_diagnostics_expose_stage_without_credential_or_error_text(self):
        with patch.dict(os.environ,WORKBENCH_MANAGED_PROJECT="P",WORKBENCH_MANAGED_SPACE="drive",
                        WORKBENCH_MANAGED_SERVICE_USER="svc"), patch.object(gateway,"managed_access") as access, \
             patch.object(managed,"Cloud",return_value=self.storage):
            access.side_effect = ["synthetic-access-secret",gateway.TokenExchangeRejected(400)]
            self.storage.identity.side_effect = server.CloudUnauthorized()
            with self.assertLogs(level="INFO") as events, self.assertRaises(server.ApiError):
                managed.service_cloud()
            self.assertIn("stage=identity HTTP=401",events.output[0])
            self.assertIn("stage=renew-rejected-access token_endpoint_http=400",events.output[1])
            self.assertNotIn("synthetic-access-secret",str(events.output))
            access.side_effect = None
            self.storage.identity.side_effect = OSError("private-original-text")
            with self.assertLogs(level="WARNING") as events, self.assertRaises(server.ApiError):
                managed.service_cloud()
            self.assertIn("stage=identity exception=OSError",events.output[0])
            self.assertNotIn("private-original-text",str(events.output))

    def test_running_server_recovers_rotated_grant_and_respects_removal(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(gateway, "grant_dir", Path(folder)), \
             patch.object(gateway, "managed_session", None), patch.object(gateway, "tokens") as refresh:
            def issue(params):
                n = int(params["refresh_token"])
                return {"access_token": "access"+str(n+1), "refresh_token": str(n+1)}
            refresh.side_effect = issue
            path = Path(folder, "managed-refresh")
            path.write_text("0")
            self.assertEqual(gateway.managed_access(), "access1")
            path.write_text("9")  # rotation by an independent process
            gateway.managed_session.access_expiry = 0
            self.assertEqual(gateway.managed_access(), "access10")
            path.unlink()
            with self.assertRaises(FileNotFoundError):
                gateway.managed_access()
            self.assertEqual(refresh.call_count, 2)

    def test_managed_rotation_retries_failed_save_without_replaying_consumed_token(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(gateway, "grant_dir", Path(folder)), \
             patch.object(gateway, "managed_session", None), patch.object(gateway, "tokens") as refresh:
            path = Path(folder, "managed-refresh")
            path.write_text("original")
            refresh.return_value = {"access_token": "ok", "refresh_token": "rotated"}
            with patch.object(gateway, "save_refresh_file", side_effect=OSError("synthetic disk error")), \
                 self.assertRaises(OSError):
                gateway.managed_access()
            self.assertEqual(gateway.managed_access(), "ok")
            self.assertEqual(path.read_text(), "rotated")
            self.assertEqual(refresh.call_count, 1)

    def test_independent_processes_serialize_managed_rotation(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "managed-refresh")
            path.write_text("0")
            Path(folder, "provider").write_text("0")
            ctx = multiprocessing.get_context("spawn")
            barrier = ctx.Barrier(2)
            children = [ctx.Process(target=_rotate_test_grant, args=(folder, barrier)) for _ in range(2)]
            for child in children:
                child.start()
            try:
                for child in children:
                    child.join(15)
                    self.assertEqual(child.exitcode, 0)
            finally:
                for child in children:
                    if child.is_alive():
                        child.terminate()
                        child.join()
            self.assertEqual(path.read_text(), "2")
