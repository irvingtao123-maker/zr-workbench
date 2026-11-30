"""Translate the physical project tree into the current member's visible folders."""
import hashlib
import hmac
import json
import secrets

import business
from server import ApiError


ROOT = "root"


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS managed_private_folders(
        project TEXT NOT NULL REFERENCES biz_projects(id), folder TEXT NOT NULL,
        parent TEXT NOT NULL, owner TEXT NOT NULL, name TEXT NOT NULL, stored TEXT NOT NULL,
        PRIMARY KEY(project,folder), UNIQUE(project,parent,owner,name))""")
    db.execute("INSERT OR IGNORE INTO biz_meta(key,value) VALUES('managed-folder-key',?)",(secrets.token_hex(32),))
    db.execute("""CREATE TABLE IF NOT EXISTS managed_upload_requests(
        project TEXT NOT NULL REFERENCES biz_projects(id), actor TEXT NOT NULL, request TEXT NOT NULL,
        fingerprint TEXT NOT NULL, file TEXT NOT NULL, etag TEXT NOT NULL,
        PRIMARY KEY(project,actor,request))""")


def private_token(db,*parts):
    key=db.execute("SELECT value FROM biz_meta WHERE key='managed-folder-key'").fetchone()[0]
    return hmac.new(bytes.fromhex(key),json.dumps(parts,ensure_ascii=False).encode(),hashlib.sha256).hexdigest()


def policies(db,p):
    return {r["folder"]:r for r in db.execute("""SELECT f.*,u.name AS submittedBy
        FROM managed_private_folders f LEFT JOIN biz_users u ON u.id=f.owner WHERE f.project=?""",(p,))}


def require_known(actor,folder,rows):
    if actor["role"]=="client" and folder!=ROOT and (folder not in rows or rows[folder]["owner"]!=actor["id"]):
        raise ApiError(404,"项目中没有可访问的此文件夹")


def check_chain(actor,crumbs,rows):
    previous=ROOT
    for c in crumbs[1:]:
        fid=c["id"]
        require_known(actor,fid,rows)
        if actor["role"]=="client" and rows[fid]["parent"]!=previous:
            raise ApiError(404,"项目中没有可访问的此文件夹")
        previous=fid


def entry(meta,rows):
    policy=rows.get(meta["id"])
    if policy:
        return dict(id=meta["id"],name=policy["name"],submittedBy=policy["submittedBy"])
    return {k:meta[k] for k in ("id","name")}


def file_location(meta,actor,rows,name):
    """Only disclose the path if the member can browse every ancestor."""
    parent=meta.get("parentId",ROOT)
    if parent==ROOT:
        return {}
    parts=meta.get("path","").strip("/").split("/")
    if len(parts)<2:
        return {} if actor["role"]=="client" else {"parentId":parent}
    names=parts[:-1]
    current=parent
    for i in range(len(names)-1,-1,-1):
        row=rows.get(current)
        if not row or row["stored"]!=names[i]:
            if actor["role"]=="client":
                return {}
            break
        if actor["role"]=="client" and row["owner"]!=actor["id"]:
            return {}
        names[i]=row["name"]
        current=row["parent"]
    if actor["role"]=="client" and current!=ROOT:
        return {}
    return {"parentId":parent,"path":"/".join([*names,name])}


def make(db,cloud,p,actor,parent,name,exist_ok,rows):
    require_known(actor,parent,rows)
    if parent!=ROOT:
        check_chain(actor,cloud.list_folder(parent)["breadcrumbs"],rows)
    # Private folder names in DAV never reveal another client's submission via a name conflict.
    owner=actor["id"] if actor["role"]=="client" else None
    inherited=rows.get(parent)
    if inherited and not owner:
        owner=inherited["owner"]
    if owner:
        stored="submission-"+private_token(db,"folder",p,parent,owner,name)
    else:
        stored=name
    folder=cloud.mkdir(parent,stored,exist_ok=exist_ok)
    if owner:
        db.execute("""INSERT INTO managed_private_folders(project,folder,parent,owner,name,stored) VALUES(?,?,?,?,?,?)
            ON CONFLICT(project,parent,owner,name) DO UPDATE SET folder=excluded.folder,stored=excluded.stored""",
            (p,folder["id"],parent,owner,name,stored))
    if folder["created"]:
        business.append_audit(db,actor,"cloud.folder.create",p,folder["id"],name)
    return {"folder":{"id":folder["id"],"name":name},"created":folder["created"],"actorId":actor["id"]}
