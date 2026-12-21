"""Check nested, identically named originals through actual workbench consumers."""
from contextlib import contextmanager
from io import BytesIO
import os
from pathlib import Path
import runpy
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import unquote, urlencode, urlsplit

import asset_agent
import asset_discovery
import business
import case_nodes
import managed_space
import server
import space_sync
from test_space_sync import FakeCloud, SID


class DocumentDAV(FakeCloud):
    def __init__(self):
        super().__init__()
        self.bodies={"甲组/原件.txt":"产品名称：砚池一号。",
                     "乙组/归档/原件.txt":"产品名称：远山二号。\n请于2026年11月30日前补交票据。"}
        self.nodes={"":(SID,None,None), "甲组":("a",None,None), "乙组":("b",None,None),
                    "乙组/归档":("c",None,None)}
        self.writes=[]
        for fid,(path,text) in zip(("doc-a","doc-b"),self.bodies.items()):
            self.nodes[path]=(fid,'"v1"',len(text.encode()))

    @contextmanager
    def response(self,method,path,body=None,headers=None,accepted=()):
        if method=="PROPFIND":
            with super().response(method,path,body,headers,accepted) as res:
                yield res
            return
        target=unquote(urlsplit(path).path)
        base="/dav/spaces/"+SID+"/"
        if not target.startswith(base):
            raise AssertionError("请求越出测试项目根")
        original=target[len(base):]
        if method in ("MKCOL","PUT","MOVE"):
            if original.rpartition("/")[0] not in self.nodes: raise server.ApiError(409,"父目录不存在")
            self.writes.append(method)
            fid="generated-"+str(len(self.writes))
            tag='"v1"'
            if method=="MKCOL":
                if original in self.nodes: raise server.ApiError(405,"目录已存在")
                self.nodes[original]=(fid,None,None)
            elif method=="PUT":
                raw=body.read()
                self.nodes[original]=(fid,tag,len(raw))
                self.bodies[original]=raw.decode(errors="surrogateescape")
            else:
                destination=unquote(urlsplit(headers["Destination"]).path)
                if not destination.startswith(base): raise AssertionError("移动目标越界")
                final=destination[len(base):]
                if final in self.nodes: raise server.ApiError(409,"同名冲突")
                self.nodes[final]=self.nodes.pop(original)
                fid,tag,_=self.nodes[final]
                self.bodies[final]=self.bodies.pop(original)
            res=BytesIO()
            res.status=201
            res.getheader={"ETag":tag,"OC-FileId":fid}.get
            yield res
            return
        if method!="GET" or original not in self.bodies: raise server.ApiError(404,"原件不存在")
        tag=self.nodes[original][1]
        if headers.get("If-Match")!=tag:
            raise server.ApiError(412,"版本已变化")
        raw=self.bodies[original].encode(errors="surrogateescape")
        content=raw[:1] if headers.get("Range") else raw
        res=BytesIO(content)
        res.getheader={"ETag":tag,"Content-Length":str(len(content))}.get
        yield res


class ProjectFolderConsumers(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.start(patch.object(server,"DATABASE",str(Path(tmp.name)/"platform.sqlite")))
        self.start(patch.dict(os.environ,WORKBENCH_MANAGED_SPACE=SID,WORKBENCH_MANAGED_PROJECT="P"))
        server.init_db()
        self.db=sqlite3.connect(server.DATABASE)
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.db.execute("INSERT INTO biz_projects(id,name,description) VALUES('P','资料目录测试','')")
        for uid,role,access in (("mgr","manager","manager"),("law","lawyer","editor"),
                                ("client","client","submitter"),("other","client","submitter")):
            self.db.execute("INSERT INTO biz_users(id,username,name,role,status) VALUES(?,?,?,?, 'active')",
                            (uid,uid,uid,role))
            self.db.execute("INSERT INTO biz_members(projectId,userId,access) VALUES('P',?,?)",(uid,access))
        self.db.execute("""INSERT INTO sync_bindings(id,projectId,spaceId,ownerId,name,rootId,enabled,useModel,state,nextAt)
                           VALUES('managed-P','P',?,'mgr','资料目录测试',?,1,0,'queued',0)""",(SID,SID))
        self.db.commit()
        self.dav=DocumentDAV()
        self.connector=managed_space.ProjectSpace(self.dav,SID,SID)
        self.start(patch.object(managed_space,"service_cloud",return_value=self.connector))

    def start(self,patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def files_api(self,op,uid="law",body=b"",headers=None,**data):
        handler=Mock(wfile=BytesIO(),rfile=BytesIO(body),
                     headers={"Content-Length":str(len(body)),"Content-Type":"application/octet-stream",**(headers or {})})
        params=dict(projectId="P",expectedActorId=uid,**data)
        managed_space.handle(handler,op,urlsplit("/?"+urlencode(params)),self.db,self.user(uid))
        return handler

    def result(self,op,uid,**data):
        return self.files_api(op,uid,**data).write_json.call_args.args[1]

    @staticmethod
    def user(uid):
        return {"id":uid,"name":uid,"username":uid}

    def test_nested_sources_survive_handoff_and_do_not_cross_between_siblings(self):
        catalog=asset_agent.catalog(self.db,"P",self.connector)
        self.assertEqual(asset_discovery.sync(self.db,"P",self.connector,catalog),2)
        visible=asset_agent.dispatch(self.db,self.user("law"),"GET",dict(projectId="P",expectedActorId="law"))
        origins={item["name"]:{s["fileId"] for s in item["sources"]} for item in visible["products"]}
        self.assertEqual(origins,{"砚池一号":{"doc-a"},"远山二号":{"doc-b"}})
        joined={p["name"]:{s["path"] for s in p["sources"]} for p in visible["products"]}
        self.assertEqual(joined,{"砚池一号":{"甲组/原件.txt"},"远山二号":{"乙组/归档/原件.txt"}})
        p={"projectId":"P","fileId":"doc-b","expectedActorId":"law"}
        case_nodes.dispatch(self.db,self.user("law"),"POST",dict(p,action="add-note",requestId="nested-reviewed",
                            etag='"v1"',location="第 1 段",note="远山二号的产品名称已核对"))
        for file_id,expected in (("doc-b",["doc-b"]),("doc-a",[])):
            reply=case_nodes.dispatch(self.db,self.user("mgr"),"GET",dict(p,fileId=file_id,expectedActorId="mgr"))
            self.assertEqual([r["fileId"] for r in reply["notes"]],expected)
        file=self.files_api("managed-source",id="doc-b",etag='"v1"')
        self.assertEqual(file.wfile.getvalue().decode(),self.dav.bodies["乙组/归档/原件.txt"])
        self.files_api("managed-visibility","mgr",id="doc-b",etag='"v1"',previous="internal",visibility="shared")
        with self.assertRaises(server.ApiError):
            self.files_api("managed-source","client",id="doc-a",etag='"v1"')
        shared=self.files_api("managed-files","client").write_json.call_args.args[1]["files"]
        self.assertEqual([r["id"] for r in shared],["doc-b"])
        self.assertFalse({"parentId","path"}.intersection(shared[0]))

    def test_folder_move_preserves_fact_review_and_updates_display_path(self):
        def investigate():
            return asset_agent.dispatch(self.db,self.user("law"),"GET",dict(projectId="P",expectedActorId="law"))
        asset_discovery.sync(self.db,"P",self.connector)
        gap=next(f for f in investigate()["facts"] if f["kind"]=="gap")
        asset_agent.dispatch(self.db,self.user("law"),"POST",dict(projectId="P",expectedActorId="law",
                             action="review",factId=gap["id"],productId=gap["productId"],expectedStatus="candidate",
                             decision="confirmed"))
        for path in ("乙组/归档","乙组/归档/原件.txt"):
            updated=path.replace("乙组/归档","甲组/移交卷")
            self.dav.nodes[updated]=self.dav.nodes.pop(path)
            if path in self.dav.bodies: self.dav.bodies[updated]=self.dav.bodies.pop(path)
        snapshot=investigate()
        result=next(f for f in snapshot["facts"] if f["id"]==gap["id"])
        self.assertEqual((result["status"],result["sources"][0]["path"]),("confirmed","甲组/移交卷/原件.txt"))
        self.assertEqual(next(f["path"] for f in snapshot["files"] if f["fileId"]=="doc-b"),"甲组/移交卷/原件.txt")

    def test_sync_keeps_relative_folder_and_display_name(self):
        self.db.execute("""INSERT INTO managed_file_access(project,file,visibility,submitterId,displayName)
                           VALUES('P','doc-b','submission','client','交件说明.txt')""")
        self.db.commit()
        prepared={}
        def read(cloud,user,source):
            prepared[source["fileId"]]=source["path"]
        for _ in range(8):
            state=space_sync.tick(self.db,self.connector,self.user("mgr"),"managed-P",read,lambda *_:None)
            if state["state"]=="idle":
                break
        self.assertEqual(state["state"],"idle")
        self.assertEqual(prepared,{"doc-a":"甲组/原件.txt","doc-b":"乙组/归档/交件说明.txt"})
        self.assertEqual(dict(self.db.execute("SELECT id,path FROM sync_files")),
                         {"doc-a":"甲组/原件.txt","doc-b":"乙组/归档/原件.txt"})

    def test_submitters_can_use_same_folder_names_without_disclosing_either_tree(self):
        roots={}
        for uid in ("client","other"):
            created=self.result("managed-folder",uid,folderId="root",name="本次交件",existOk=1)
            self.assertTrue(created["created"])
            root=roots[uid]=created["folder"]["id"]
            again=self.result("managed-folder",uid,folderId="root",name="本次交件",existOk=1)
            self.assertEqual((again["created"],again["folder"]["id"]),(False,root))
        self.assertNotEqual(roots["client"],roots["other"])
        mine=self.result("managed-folder","mgr",folderId=roots["client"],name="补充材料")["folder"]["id"]
        uploaded=self.result("managed-upload","client",folderId=mine,name="往来函.txt",
                             body="产品名称：风荷三号。".encode())["file"]
        self.assertEqual([item["name"] for item in self.result("managed-files","client",folderId=mine)["breadcrumbs"]],
                         ["项目资料","本次交件","补充材料"])
        for uid in ("client","other"):
            items=self.result("managed-files",uid,folderId="root")
            self.assertEqual([(r["id"],r["name"]) for r in items["folders"]],[(roots[uid],"本次交件")])
        prior_writes=list(self.dav.writes)
        for op,args in (("managed-files",{}),("managed-folder",dict(name="猜测目录")),
                        ("managed-upload",dict(name="猜测.txt",body=b"x"))):
            with self.subTest(op=op),self.assertRaises(server.ApiError) as denied:
                self.files_api(op,"other",folderId=mine,**args)
            self.assertEqual(denied.exception.status,404)
        self.assertEqual(self.dav.writes,prior_writes)
        asset_discovery.sync(self.db,"P",self.connector)
        investigated=asset_agent.dispatch(self.db,self.user("law"),"GET",dict(projectId="P",expectedActorId="law"))
        declared=next(p for p in investigated["products"] if p["name"]=="风荷三号")
        self.assertEqual(declared["sources"][0]["path"],"本次交件/补充材料/往来函.txt")
        self.assertNotIn("submission-",str(declared))
        self.files_api("managed-visibility","mgr",id=uploaded["id"],etag=uploaded["etag"],
                       previous="submission",visibility="shared")
        exposed=self.result("managed-files","other",folderId="root")
        self.assertEqual([r["id"] for r in exposed["files"]],[uploaded["id"]])
        self.assertFalse({"parentId","path"}.intersection(exposed["files"][0]))
        self.assertNotIn(mine,str(exposed))
        self.assertFalse(self.result("managed-files","client",folderId="root")["files"])

    def test_replay_checks_contents_and_current_authority(self):
        root=self.result("managed-folder","client",folderId="root",name="送审")["folder"]["id"]
        params=dict(folderId=root,name="说明.txt",requestId="upload-retry-001")
        first=self.result("managed-upload","client",body=b"one",**params)
        writes=list(self.dav.writes)
        replay=self.result("managed-upload","client",body=b"one",**params)
        self.assertEqual(first["file"],replay["file"])
        with self.assertRaises(server.ApiError) as altered:
            self.result("managed-upload","client",body=b"two",**params)
        self.assertEqual(altered.exception.status,409)
        self.assertEqual(len(self.result("managed-files","client",folderId=root)["files"]),1)
        self.db.execute("UPDATE biz_members SET access='viewer' WHERE projectId='P' AND userId='client'")
        self.db.commit()
        with self.assertRaises(business.BusinessError) as revoked:
            self.result("managed-upload","client",body=b"one",**params)
        self.assertEqual(revoked.exception.status,403)
        self.assertEqual(self.dav.writes,writes)

    def test_old_rehearsal_folders_write_only_to_submission_root(self):
        rehearsal=runpy.run_path(str(Path(__file__).resolve().parents[1]/"storage-rehearsal.py"))
        fixed_name=next(iter(rehearsal["FILES"]))
        originals=Mock(space_id="drive",root_id="immutable")
        originals.list_folder.return_value={"folders":[],"files":[{"name":fixed_name,"id":"source"}]}
        writable=Mock()
        writable.list_folder.return_value={"folders":[{"id":"sub","name":"交件"}],"files":[],
                                           "breadcrumbs":[{"id":"root","name":"项目资料"}]}
        cloud=rehearsal["InteractiveProject"](originals,writable)
        self.assertEqual(cloud.list_folder()["files"][0]["id"],"source")
        self.assertEqual(cloud.list_folder()["folders"][0]["id"],"sub")
        with self.assertRaises(server.ApiError):
            cloud.mkdir("root",fixed_name)
        cloud.mkdir("root","新目录")
        writable.mkdir.assert_called_once_with("root","新目录",False)
        body=BytesIO(b"x")
        cloud.upload(fixed_name,body,1,"sub")
        writable.upload.assert_called_once_with(fixed_name,body,1,"sub")
        originals.upload.assert_not_called()
        originals.mkdir.assert_not_called()


if __name__=="__main__":
    unittest.main()
