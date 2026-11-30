"""Exercise the project-bound DAV connector against actual multistatus XML."""
from contextlib import contextmanager
from io import BytesIO
from itertools import count
import unittest
from urllib.parse import quote, unquote, urlsplit
from uuid import uuid4
import xml.etree.ElementTree as ET

import managed_space
from server import ApiError
from space_sync import DAV, OC


class Reply(BytesIO):
    def __init__(self, body=b"", status=200, **headers):
        super().__init__(body)
        self.status=status
        self.headers=headers

    def getheader(self,key):
        return self.headers.get(key)


class DAVStore:
    def __init__(self):
        self.root="drive!"+uuid4().hex
        self.base="/dav/spaces/"+quote(self.root,safe="")+"/"
        self.files={"":(self.root,None)}
        self.ids=count(1)
        self.denied=set()
        self.inject=[]
        self.reads=[]

    def add(self,path,body=None):
        fid="drive!"+str(next(self.ids))
        self.files[path]=(fid,body)
        return fid

    def endpoint(self,path):
        return self.base+"/".join(quote(p,safe="") for p in path.split("/"))

    def multistatus(self,path):
        tree=ET.Element(DAV+"multistatus")
        def item(fid,href,name,body):
            row=ET.SubElement(tree,DAV+"response")
            ET.SubElement(row,DAV+"href").text=href
            stat=ET.SubElement(row,DAV+"propstat")
            ET.SubElement(stat,DAV+"status").text="HTTP/1.1 200 OK"
            p=ET.SubElement(stat,DAV+"prop")
            for field,value in ((OC+"fileid",fid),(OC+"name",name),(DAV+"getetag",'"v1"')):
                ET.SubElement(p,field).text=value
            t=ET.SubElement(p,DAV+"resourcetype")
            if body is None:
                ET.SubElement(t,DAV+"collection")
            else:
                ET.SubElement(p,DAV+"getcontentlength").text=str(len(body))
        for name,(fid,body) in self.files.items():
            if name==path or name and name.rpartition("/")[0]==path:
                item(fid,self.endpoint(name),name.rsplit("/",1)[-1] or "项目",body)
        if not path:
            for row in self.inject:
                item(*row)
        return ET.tostring(tree,encoding="utf-8")

    @contextmanager
    def response(self,method,endpoint,body=None,headers=None,accepted=()):
        assert endpoint.startswith(self.base)
        path=unquote(endpoint[len(self.base):])
        if path in self.denied: raise ApiError(403,"不可读")
        if method=="PROPFIND":
            self.reads.append(path)
            if path not in self.files: raise ApiError(404,"目录已迁移")
            result=Reply(self.multistatus(path),207)
        elif method=="MKCOL":
            if path in self.files: result=Reply(status=405)
            else:
                self.add(path)
                result=Reply(status=201)
        elif method=="PUT":
            value=body.read()
            fid=self.add(path,value)
            result=Reply(status=201,**{"OC-FileId":fid})
        elif method=="MOVE":
            assert headers["Overwrite"]=="F"
            target=unquote(urlsplit(headers["Destination"]).path[len(self.base):])
            if target in self.files: raise ApiError(409,"已存在")
            self.files[target]=self.files.pop(path)
            result=Reply(status=201,ETag='"v1"')
        elif method=="GET":
            if path not in self.files: raise ApiError(404,"原件已迁移")
            assert headers["If-Match"]=='"v1"'
            result=Reply(self.files[path][1],ETag='"v1"',**{"OC-FileId":self.files[path][0]})
        else:
            raise AssertionError(method)
        yield result


class FolderCloudTest(unittest.TestCase):
    def setUp(self):
        self.store=DAVStore()
        self.cloud=managed_space.ProjectSpace(self.store,"drive",self.store.root)

    def test_read_and_upload_by_nested_id_preserve_each_parent(self):
        first=self.cloud.mkdir("root","产品甲")
        second=self.cloud.mkdir("root","产品乙")
        sub=self.cloud.mkdir(first["id"],"合同")
        alias=self.cloud.mkdir(second["id"],"合同")
        for folder,body in ((sub,b"first"),(alias,b"second")):
            self.cloud.upload("协议.pdf",BytesIO(body),len(body),folder["id"])
        self.assertEqual(self.cloud.mkdir(first["id"],"合同",True),{**sub,"created":False})
        with self.assertRaises(ApiError) as collision:
            self.cloud.mkdir(first["id"],"合同")
        self.assertEqual(collision.exception.status,409)
        with self.assertRaises(ApiError):
            self.cloud.upload("协议.pdf",BytesIO(b"x"),1,sub["id"])
        folder=self.cloud.list_folder(sub["id"])
        self.assertEqual([x["name"] for x in folder["breadcrumbs"]],["项目资料","产品甲","合同"])
        self.assertEqual(folder["files"][0]["parentId"],sub["id"])
        files=self.cloud.list_files()
        self.assertCountEqual([x["path"] for x in files],["产品甲/合同/协议.pdf","产品乙/合同/协议.pdf"])
        for f in files:
            with self.cloud.download(f["id"],f["etag"]) as res:
                self.assertEqual(res.read(),b"first" if f["parentId"]==sub["id"] else b"second")

    def test_moved_outside_bound_root_loses_access_on_same_connector(self):
        folder=self.store.add("起诉材料")
        original=self.store.add("起诉材料/诉状.txt",b"original")
        listed=self.cloud.list_folder(folder)["files"][0]
        self.assertEqual(listed["id"],original)
        self.store.files.pop("起诉材料")
        self.store.files.pop("起诉材料/诉状.txt")
        self.store.add("起诉材料")
        self.store.add("起诉材料/诉状.txt",b"new")
        with self.assertRaises(ApiError) as replaced: self.cloud.check_listed(listed)
        self.assertEqual(replaced.exception.status,409)
        with self.assertRaises(ApiError) as directory:
            self.cloud.list_folder(folder)
        self.assertEqual(directory.exception.status,404)
        with self.assertRaises(ApiError) as old:
            with self.cloud.download(original,'"v1"'): self.fail()
        self.assertEqual(old.exception.status,404)

    def test_non_direct_hrefs_hidden_files_and_unreadable_sibling(self):
        self.store.add("归档")
        fid=self.store.add("归档/材料",b"ok")
        self.store.add("无权")
        self.store.denied.add("无权")
        self.store.add(".workbench-upload-pending.tmp",b"x")
        self.store.inject=[
            ("drive!outside","/dav/spaces/other/外部","外部",b"bad"),
            ("drive!slash",self.store.base+"sub%2F伪造","伪造",b"bad"),
            ("drive!wrong",self.store.base+"合法名","另一合法名",b"bad"),
        ]
        self.assertEqual([x["id"] for x in self.cloud.list_files()],[fid])
        self.store.denied.add("")
        with self.assertRaises(ApiError) as exc: self.cloud.list_files()
        self.assertEqual(exc.exception.status,403)

    def test_cached_directory_rebuilds_breadcrumbs_after_move(self):
        old=self.store.add("旧夹")
        new=self.store.add("新夹")
        sub=self.store.add("旧夹/资料")
        self.assertEqual(self.cloud.list_folder(sub)["breadcrumbs"][1]["id"],old)
        self.store.files["新夹/资料"]=self.store.files.pop("旧夹/资料")
        self.assertEqual(self.cloud.list_folder(sub)["breadcrumbs"][1]["id"],new)


if __name__=="__main__":
    unittest.main()
