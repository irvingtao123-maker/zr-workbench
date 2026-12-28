"""Persistent workbench permissions and project registers for verified Graph users."""

from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import os
import re
import sqlite3
import unicodedata
from uuid import UUID, uuid4
import legal_register


class BusinessError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


ROLES = {"case_reader", "admin", "manager", "lawyer", "client"}
STATES = {"pending", "active", "disabled"}
TYPES = {"asset", "valuation", "flow", "action", "event", "claim", "opinion", "review", "followup"}
MANAGEMENT = {"asset", "valuation", "flow", "action", "event", "followup"}
LEGAL = {"claim", "opinion", "review", "action", "followup"}
CLIENT_TYPES = {"asset", "valuation", "flow", "event", "followup", "claim"}
READ_TYPES = {"case_reader": TYPES, "admin": TYPES, "manager": MANAGEMENT | {"claim"}, "lawyer": TYPES, "client": CLIENT_TYPES}
WRITE_TYPES = {"case_reader": set(), "admin": TYPES, "manager": MANAGEMENT, "lawyer": LEGAL, "client": set()}
FIELDS = {"type", "title", "source", "date", "dueDate", "amount", "auctionAmount", "assignee", "status", "notes", "fromParty", "toParty", "clientVisible", "transferRef", "cashDirection", "outstandingAmount"}
FIELD_NAMES = {"type": "类型", "title": "标题", "source": "来源", "date": "日期", "dueDate": "期限",
               "amount": "金额", "auctionAmount": "本次起拍价", "assignee": "经办人", "status": "状态", "notes": "备注",
               "fromParty": "付款方", "toParty": "收款方", "clientVisible": "客户可见", "transferRef": "单笔凭证编号",
               "cashDirection": "收付方向", "outstandingAmount": "待核余额"}
DDL = (
    """CREATE TABLE IF NOT EXISTS biz_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)""",
    """CREATE TABLE biz_users (id TEXT PRIMARY KEY, username TEXT NOT NULL, name TEXT NOT NULL,
       role TEXT NOT NULL, status TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1)""",
    """CREATE TABLE biz_projects (id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL,
       archived INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 1)""",
    """CREATE TABLE biz_members (projectId TEXT NOT NULL REFERENCES biz_projects(id),
       userId TEXT NOT NULL REFERENCES biz_users(id), access TEXT NOT NULL,
       version INTEGER NOT NULL DEFAULT 1, PRIMARY KEY(projectId,userId))""",
    """CREATE INDEX biz_member_user ON biz_members(userId,projectId)""",
    """CREATE TABLE biz_entries (id TEXT PRIMARY KEY, projectId TEXT NOT NULL REFERENCES biz_projects(id),
       type TEXT NOT NULL, title TEXT NOT NULL, source TEXT NOT NULL, date TEXT NOT NULL,
       dueDate TEXT NOT NULL, amount TEXT NOT NULL, assignee TEXT NOT NULL, status TEXT NOT NULL,
       notes TEXT NOT NULL, fromParty TEXT NOT NULL, toParty TEXT NOT NULL,
       version INTEGER NOT NULL DEFAULT 1, deleted INTEGER NOT NULL DEFAULT 0,
       createdAt TEXT NOT NULL, updatedAt TEXT NOT NULL)""",
    """CREATE INDEX biz_entries_project ON biz_entries(projectId,type,deleted)""",
    """CREATE TABLE biz_audit (id INTEGER PRIMARY KEY, at TEXT NOT NULL,
       actorId TEXT NOT NULL, actorName TEXT NOT NULL, action TEXT NOT NULL,
       projectId TEXT NOT NULL, entityId TEXT NOT NULL, detail TEXT NOT NULL)""",
    """CREATE INDEX biz_audit_project ON biz_audit(projectId,id)""",
)


@contextmanager
def _transaction(db, write=False):
    # A caller may already be grouping a project permission check with a cloud write.
    if db.in_transaction:
        yield
        return
    db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def init(db):
    """Migrate only the business tables; cloud records use a separate schema."""
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    with _transaction(db, True):
        db.execute(DDL[0])
        version = db.execute("SELECT value FROM biz_meta WHERE key='schema'").fetchone()
        if not version:
            for statement in DDL[1:]:
                db.execute(statement)
            db.execute("INSERT INTO biz_meta VALUES ('schema','1')")
        elif version[0] not in {"1", "2", "3", "4", "5"}:
            raise RuntimeError("无法识别业务数据库版本")
        if not version or version[0] == "1":
            db.execute("ALTER TABLE biz_entries ADD COLUMN clientVisible INTEGER NOT NULL DEFAULT 0")
            db.execute("UPDATE biz_meta SET value='2' WHERE key='schema'")
        if not version or version[0] in {"1", "2"}:
            db.execute("""ALTER TABLE biz_entries ADD COLUMN auctionAmount TEXT NOT NULL DEFAULT ''
                          CHECK (auctionAmount='' OR type='valuation')""")
            db.execute("UPDATE biz_meta SET value='3' WHERE key='schema'")
        if not version or version[0] in {"1", "2", "3"}:
            db.execute("ALTER TABLE biz_entries ADD COLUMN transferRef TEXT NOT NULL DEFAULT ''")
            db.execute("ALTER TABLE biz_entries ADD COLUMN cashDirection TEXT NOT NULL DEFAULT ''")
            db.execute("ALTER TABLE biz_entries ADD COLUMN outstandingAmount TEXT NOT NULL DEFAULT ''")
            db.execute("""CREATE UNIQUE INDEX biz_flow_reference ON biz_entries(projectId,transferRef)
                          WHERE type='flow' AND deleted=0 AND transferRef<>''""")
            db.execute("""UPDATE biz_entries SET cashDirection=CASE status WHEN '实收' THEN 'income' ELSE 'expense' END
                          WHERE type='flow' AND status IN ('实收','实付')""")
            db.execute("UPDATE biz_meta SET value='4' WHERE key='schema'")
        if not version or version[0] in {"1", "2", "3", "4"}:
            db.execute("ALTER TABLE biz_entries ADD COLUMN legalDetails TEXT NOT NULL DEFAULT '{}'")
            db.execute("ALTER TABLE biz_entries ADD COLUMN legalHistory TEXT NOT NULL DEFAULT '[]'")
            db.execute("UPDATE biz_meta SET value='5' WHERE key='schema'")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _string(value, label, limit=300, required=False):
    if not isinstance(value, str):
        raise BusinessError(400, f"{label}格式不正确")
    value = value.strip()
    if (required and not value) or len(value) > limit or "\x00" in value:
        raise BusinessError(400, f"{label}为空或过长")
    return value


def _choice(value, choices, label):
    if not isinstance(value, str) or value not in choices:
        raise BusinessError(400, f"{label}无效")
    return value


def _check_keys(data, allowed):
    if data.keys() - allowed:
        raise BusinessError(400, "提交中含有不支持的字段")


def _check_version(data, current):
    if type(data.get("version")) is not int or data["version"] != current:
        raise BusinessError(409, "数据版本已变化，请刷新后重试")


def _audit(db, user, action, project_id, entity_id, detail):
    db.execute("INSERT INTO biz_audit(at,actorId,actorName,action,projectId,entityId,detail) VALUES (?,?,?,?,?,?,?)",
               (_now(), user["id"], user["name"], action, project_id, entity_id, detail))


def append_audit(db, cloud_user, action, project_id, entity_id, detail=""):
    with _transaction(db, True):
        _audit(db, cloud_user, action, project_id, entity_id, detail)


def _bootstrap_candidate(identity):
    try:
        return UUID(os.environ.get("WORKBENCH_BOOTSTRAP_ID", "")) == UUID(identity)
    except (ValueError, TypeError, AttributeError):
        return False


def _user(db, user_id):
    row = db.execute("SELECT * FROM biz_users WHERE id=?", (user_id,)).fetchone()
    return dict(row) if row else None


def session(db, cloud_user):
    """Return the local principal for this request's already verified Graph identity."""
    db.row_factory = sqlite3.Row
    if not isinstance(cloud_user, dict):
        raise BusinessError(401, "需要云盘登录")
    identity = _string(cloud_user.get("id"), "云盘身份", 200, True)
    username = _string(cloud_user.get("username"), "云盘账号", 300, True)
    name = _string(cloud_user.get("name") or username, "云盘姓名", 300, True)
    candidate = _bootstrap_candidate(identity)
    existing = _user(db, identity)
    marker_sql = "SELECT 1 FROM biz_meta WHERE key='bootstrap'"
    if (existing and existing["username"] == username and existing["name"] == name
            and (not candidate or db.execute(marker_sql).fetchone())):
        return existing
    with _transaction(db, True):
        existing = _user(db, identity)
        if existing is None:
            db.execute("INSERT INTO biz_users(id,username,name,role,status) VALUES (?,?,?,'client','pending')",
                       (identity, username, name))
            _audit(db, {"id": identity, "name": name}, "user.register", "", identity, username)
        elif existing["username"] != username or existing["name"] != name:
            db.execute("UPDATE biz_users SET username=?,name=?,version=version+1 WHERE id=?",
                       (username, name, identity))
            _audit(db, {"id": identity, "name": name}, "user.profile", "", identity, "云盘账号显示信息已更新")
        if candidate and not db.execute(marker_sql).fetchone():
            db.execute("INSERT INTO biz_meta VALUES ('bootstrap',?)", (identity,))
            db.execute("UPDATE biz_users SET role='admin',status='active',version=version+1 WHERE id=?", (identity,))
            _audit(db, {"id": identity, "name": name}, "user.bootstrap", "", identity, "初始化管理员")
        return _user(db, identity)


def _active(user):
    if user["status"] != "active":
        raise BusinessError(403, "账号等待审批" if user["status"] == "pending" else "账号已停用")
    return user


def _admin(user):
    if user["role"] != "admin":
        raise BusinessError(403, "需要管理员权限")


def _projects(db, user, project_id=None):
    params = [user["id"], user["role"]]
    where = "(?='admin' OR m.access IN ('viewer','submitter','editor','manager'))"
    if project_id is not None:
        where += " AND p.id=?"
        params.append(project_id)
    rows = db.execute(
        f"""SELECT p.*,m.access FROM biz_projects p LEFT JOIN biz_members m
        ON p.id=m.projectId AND m.userId=? WHERE {where} ORDER BY p.id""", params)
    result = []
    for row in rows:
        project = dict(row)
        project["archived"] = bool(project["archived"])
        if user["role"] == "case_reader" and project["access"] != "viewer":
            continue
        if user["role"] == "admin":
            project["access"] = "manager"
        elif user["role"] == "client" or project["access"] == "submitter":
            project["access"] = "viewer"
        elif user["role"] == "lawyer" and project["access"] == "manager":
            project["access"] = "editor"
        result.append(project)
    return result


def _project(db, user, project_id, write=False):
    project_id = _string(project_id, "项目编号", 128, True)
    rows = _projects(db, user, project_id)
    if not rows:
        raise BusinessError(404, "项目不存在或无权访问")
    project = rows[0]
    if write and (project["access"] == "viewer" or project["archived"]):
        raise BusinessError(403, "当前项目为只读")
    return project


def require_project(db, cloud_user, project_id, write=False):
    user = _active(session(db, cloud_user))
    return _project(db, user, project_id, write)


def require_file_access(db, cloud_user, project_id, upload=False):
    project = require_project(db, cloud_user, project_id)
    submitter = db.execute("""SELECT 1 FROM biz_members WHERE projectId=? AND userId=?
                              AND access='submitter'""", (project_id, cloud_user["id"])).fetchone()
    project["canUpload"] = not project["archived"] and (project["access"] in {"editor", "manager"} or bool(submitter))
    if upload and not project["canUpload"]:
        raise BusinessError(403, "当前成员无权向此项目上传资料")
    return project


def visible_projects(db, cloud_user):
    return _projects(db, _active(session(db, cloud_user)))


def _project_manager(project):
    if project["access"] != "manager":
        raise BusinessError(403, "需要项目负责人权限")


def _users(db, actor, method, data):
    _admin(actor)
    if method == "GET":
        _check_keys(data, set())
        return {"users": [dict(r) for r in db.execute("SELECT * FROM biz_users ORDER BY name,id")]}
    _check_keys(data, {"id", "role", "status", "version"})
    user_id = _string(data.get("id"), "账号编号", 200, True)
    target = _user(db, user_id)
    if not target:
        raise BusinessError(404, "找不到已登记的账号")
    _check_version(data, target["version"])
    role = _choice(data.get("role", target["role"]), ROLES, "账号角色")
    status = _choice(data.get("status", target["status"]), STATES, "账号状态")
    if role != target["role"] and "case_reader" in (role,target["role"]) and db.execute(
            "SELECT 1 FROM biz_members WHERE userId=? AND access!='remove'",(target["id"],)).fetchone():
        raise BusinessError(409, "请先撤销原项目权限，再调整全卷只读身份")
    if (role, status) == (target["role"], target["status"]):
        return {"user": target}
    if target["role"] == "admin" and target["status"] == "active":
        count = db.execute("SELECT COUNT(*) FROM biz_users WHERE role='admin' AND status='active'").fetchone()[0]
        if count == 1:
            raise BusinessError(409, "必须保留一名启用的管理员")
    db.execute("UPDATE biz_users SET role=?,status=?,version=version+1 WHERE id=?", (role, status, user_id))
    _audit(db, actor, "user.update", "", user_id, f"{target['role']}/{target['status']} → {role}/{status}")
    return {"user": _user(db, user_id)}


def _project_id_in_use(db, project_id):
    return db.execute("""SELECT 1 FROM biz_projects WHERE id=?
                         UNION ALL SELECT 1 FROM biz_meta WHERE key=? LIMIT 1""",
                      (project_id, "retired-project:" + project_id)).fetchone() is not None


def _project_route(db, user, method, data):
    if method == "GET":
        _check_keys(data, set())
        return {"projects": _projects(db, user)}
    if "version" in data:
        _check_keys(data, {"id", "version", "name", "description", "archived"})
        project = _project(db, user, data.get("id"))
        _project_manager(project)
        _check_version(data, project["version"])
        if project["archived"] and not (data.keys() == {"id", "version", "archived"} and data["archived"] is False):
            raise BusinessError(403, "请先恢复已归档项目")
        archived = data.get("archived", project["archived"])
        if type(archived) is not bool:
            raise BusinessError(400, "归档标记无效")
        name = _string(data.get("name", project["name"]), "项目名称", 240, True)
        description = _string(data.get("description", project["description"]), "项目说明", 8000)
        project_id = project["id"]
        db.execute("UPDATE biz_projects SET name=?,description=?,archived=?,version=version+1 WHERE id=?",
                   (name, description, archived, project_id))
        action = "project.update"
        if archived != project["archived"]:
            action = "project.archive" if archived else "project.restore"
    else:
        _check_keys(data, {"id", "name", "description"})
        if user["role"] not in {"manager", "admin"}:
            raise BusinessError(403, "需要项目创建权限")
        name = _string(data.get("name"), "项目名称", 240, True)
        description = _string(data.get("description", ""), "项目说明", 8000)
        if "id" in data:
            project_id = _string(data["id"], "项目编号", 128, True)
            if not project_id.isprintable() or any(c in "/\\?#" for c in project_id):
                raise BusinessError(400, "项目编号含不支持的字符")
            if _project_id_in_use(db, project_id):
                raise BusinessError(409, "项目编号已使用")
        else:
            number = db.execute("SELECT COUNT(*)+1 FROM biz_projects").fetchone()[0]
            while _project_id_in_use(db, f"P-{number:02}"):
                number += 1
            project_id = f"P-{number:02}"
        db.execute("INSERT INTO biz_projects(id,name,description) VALUES (?,?,?)", (project_id, name, description))
        db.execute("INSERT INTO biz_members(projectId,userId,access) VALUES (?,?,'manager')", (project_id, user["id"]))
        action = "project.create"
    _audit(db, user, action, project_id, project_id, name)
    return {"project": _project(db, user, project_id)}


def _members(db, actor, method, data):
    project = _project(db, actor, data.get("projectId"), write=method == "POST")
    pid = project["id"]
    if method == "POST":
        _project_manager(project)
        _check_keys(data, {"projectId", "userId", "access", "version"})
        target_id = _string(data.get("userId"), "成员编号", 200, True)
        access = _choice(data.get("access"), {"viewer", "editor", "submitter", "remove"}, "成员权限")
        if access == "submitter" and (pid != os.environ.get("WORKBENCH_MANAGED_PROJECT") or not db.execute(
                "SELECT 1 FROM sync_bindings WHERE projectId=? AND spaceId=? AND id LIKE 'managed-%'",
                (pid, os.environ.get("WORKBENCH_MANAGED_SPACE"))).fetchone()):
            raise BusinessError(400, "仅工作台托管的项目空间支持单独授予交资料权限")
        target = _user(db, target_id)
        current = db.execute("SELECT * FROM biz_members WHERE projectId=? AND userId=?", (pid, target_id)).fetchone()
        if not target or (access != "remove" and target["status"] != "active"):
            raise BusinessError(400, "请选择已启用的成员")
        if current and current["access"] == "manager":
            raise BusinessError(409, "项目负责人不可移除或更改")
        if target["role"]=="case_reader" and access not in ("viewer","remove"):
            raise BusinessError(403,"全卷只读成员不能上传或编辑")
        if access == "editor" and target["role"] == "client":
            raise BusinessError(400, "客户不能编辑业务台账")
        existing = current and current["access"] != "remove"
        _check_version(data, current["version"] if existing else 0)
        if access == "remove" and not existing:
            raise BusinessError(404, "成员不存在")
        if not existing or current["access"] != access:
            db.execute("""INSERT INTO biz_members(projectId,userId,access) VALUES (?,?,?)
                          ON CONFLICT(projectId,userId) DO UPDATE SET access=excluded.access,version=version+1""",
                       (pid, target_id, access))
            _audit(db, actor, "member.update", pid, target_id, f"{target['name']} · {access}")
    else:
        _check_keys(data, {"projectId"})
    rows = db.execute("""SELECT m.userId,u.name,u.username,u.role,m.access,m.version FROM biz_members m
                         JOIN biz_users u ON u.id=m.userId WHERE m.projectId=? AND m.access!='remove'
                         ORDER BY u.name,u.id""", (pid,))
    return {"members": [dict(r) for r in rows]}


def _date(value):
    value = _string(value, "日期", 10)
    if value:
        try:
            if date.fromisoformat(value).isoformat() != value:
                raise ValueError()
        except ValueError:
            raise BusinessError(400, "日期需为有效的 YYYY-MM-DD") from None
    return value


def _amount(value):
    if value == "" or value is None:
        return ""
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise BusinessError(400, "金额无效")
    raw = str(value).strip()
    if not re.fullmatch(r"[+-]?[0-9]{1,18}(?:\.[0-9]{1,2})?", raw):
        raise BusinessError(400, "金额应填写十进制元，最多两位小数")
    try:
        return format(Decimal(raw), ".2f")
    except InvalidOperation:
        raise BusinessError(400, "金额无效") from None


def transfer_reference(value):
    raw = _string(value, "单笔凭证编号", 128)
    return unicodedata.normalize("NFKC", raw).upper().strip()


def _entry(db, pid, entry_id):
    row = db.execute("SELECT * FROM biz_entries WHERE id=? AND projectId=? AND deleted=0",
                     (entry_id, pid)).fetchone()
    if not row:
        raise BusinessError(404, "业务记录不存在")
    return legal_register.decode(row)


def _search(db, actor, data):
    _check_keys(data, {"projectId", "type", "q"})
    sql = """SELECT e.* FROM biz_entries e WHERE e.deleted=0 AND
             (?='admin' OR EXISTS(SELECT 1 FROM biz_members m WHERE m.projectId=e.projectId
             AND m.userId=? AND m.access IN ('manager','editor','viewer','submitter')))"""
    params = [actor["role"], actor["id"]]
    allowed = sorted(READ_TYPES[actor["role"]])
    sql += " AND e.type IN (" + ",".join("?" for _ in allowed) + ")"
    params.extend(allowed)
    if actor["role"] == "client":
        sql += " AND e.clientVisible=1"
    if "projectId" in data:
        pid = _project(db, actor, data["projectId"])["id"]
        sql += " AND e.projectId=?"
        params.append(pid)
    if "type" in data:
        sql += " AND e.type=?"
        params.append(_choice(data["type"], TYPES, "业务类型"))
    if data.get("q") != "" and "q" in data:
        term = _string(data["q"], "检索词", 300)
        fields = ("title", "source", "notes", "status", "assignee", "fromParty", "toParty", "amount", "auctionAmount", "date", "dueDate", "transferRef", "outstandingAmount")
        if actor["role"] != "client":
            fields += ("legalDetails",)
        sql += " AND (" + " OR ".join(f"instr(lower(e.{field}),lower(?))>0" for field in fields) + ")"
        params.extend([term] * len(fields))
    rows = db.execute(sql + " ORDER BY e.updatedAt DESC,e.id", params)
    entries = (legal_register.decode(r, actor["role"] == "client") for r in rows)
    return {"entries": [row for row in entries if not row.get("legalDetails", {}).get("opinionId") or
                        legal_register.sources_visible(db, actor, row)]}


def _entries(db, actor, method, data):
    if method == "GET":
        return _search(db, actor, data)
    pid = _project(db, actor, data.get("projectId"), write=True)["id"]
    _check_keys(data, FIELDS | {"id", "projectId", "version", "deleted", "legalDetails"})
    previous = None
    if "id" in data:
        entry_id = _string(data["id"], "记录编号", 128, True)
        previous = _entry(db, pid, entry_id)
        if previous["type"] not in READ_TYPES[actor["role"]]:
            raise BusinessError(404, "业务记录不存在")
        if previous["type"] in ("opinion","review") and not legal_register.sources_visible(db, actor, previous):
            raise BusinessError(404, "送审原件不可访问")
        if previous["type"] not in WRITE_TYPES[actor["role"]]:
            raise BusinessError(403, "当前角色无权修改此类记录")
        _check_version(data, previous["version"])
    else:
        if "version" in data or "deleted" in data:
            raise BusinessError(400, "更新时需要记录编号")
        entry_id = uuid4().hex
    if "deleted" in data:
        legal_register.guard_pending(db,pid,previous,actor)
        if data["deleted"] is not True or data.keys() - {"deleted", "version", "projectId", "id"}:
            raise BusinessError(400, "删除请求格式不正确")
        when = _now()
        db.execute("UPDATE biz_entries SET deleted=1,version=version+1,updatedAt=? WHERE id=?", (when, entry_id))
        _audit(db, actor, "entry.delete", pid, entry_id, previous["title"])
        return {"entry": {**previous, "deleted": True, "version": previous["version"] + 1, "updatedAt": when}}
    values = {**(previous or {}), **data}
    if previous and values["type"] != previous["type"]:
        raise BusinessError(400, "业务记录类型不能修改")
    kind = _choice(values.get("type"), TYPES, "业务类型")
    if kind not in WRITE_TYPES[actor["role"]]:
        raise BusinessError(403, "当前角色无权修改此类记录")
    publish = values.get("clientVisible", False)
    if type(publish) is not bool or (publish and kind not in CLIENT_TYPES):
        raise BusinessError(400, "此记录的客户可见设置无效")
    auction_amount = _amount(values.get("auctionAmount", ""))
    if auction_amount:
        if kind != "valuation":
            raise BusinessError(400, "仅估值记录可以填写本次起拍价")
        if Decimal(auction_amount) <= 0:
            raise BusinessError(400, "本次起拍价须大于零")
    reference = transfer_reference(values.get("transferRef", ""))
    direction = _choice(values.get("cashDirection", ""), {"", "income", "expense"}, "收付方向")
    status = _string(values.get("status", "待处理"), "状态", 100)
    amount = _amount(values.get("amount", ""))
    if kind == "flow" and previous and previous["status"] in ("实收","实付"):
        if (previous["transferRef"] and not reference) or (previous["amount"] and not amount):
            raise BusinessError(400, "已确认收付的资金记录须保留原有的凭证编号和金额")
    if kind != "flow" and (reference or direction):
        raise BusinessError(400, "仅资金记录可以登记单笔凭证编号和收付方向")
    if kind == "flow" and status in ("实收", "实付"):
        if previous and (not reference or not amount):
            adopted = db.execute("""SELECT 1 FROM biz_audit WHERE projectId=? AND entityId=?
                                 AND action='ai.adopt' LIMIT 1""", (pid,entry_id)).fetchone()
            if adopted:
                raise BusinessError(400, "请先补齐已采纳资金记录的单笔凭证编号和交易金额，再确认实收或实付")
        confirmed = "income" if status == "实收" else "expense"
        if "cashDirection" in data and direction and direction != confirmed:
            raise BusinessError(400, "办理状态与收付方向不一致")
        direction = confirmed
    if reference and db.execute("""SELECT 1 FROM biz_entries WHERE projectId=? AND type='flow'
                              AND transferRef=? AND id<>? AND deleted=0""", (pid, reference, entry_id)).fetchone():
        raise BusinessError(409, "此项目已经登记该单笔凭证，请核对现有资金记录")
    outstanding = _amount(values.get("outstandingAmount", ""))
    if outstanding and (kind != "claim" or Decimal(outstanding) < 0):
        raise BusinessError(400, "仅债权记录可填写非负的待核余额")
    cleaned = {
        "type": kind,
        "clientVisible": publish,
        "title": _string(values.get("title"), "记录标题", 300, True),
        "amount": amount,
        "auctionAmount": auction_amount,
        "date": _date(values.get("date", "")),
        "dueDate": _date(values.get("dueDate", "")),
        "status": status, "cashDirection": direction, "transferRef": reference, "outstandingAmount": outstanding,
    }
    for key, limit in (("notes", 24000), ("source", 3000), ("assignee", 300), ("fromParty", 300), ("toParty", 300)):
        cleaned[key] = _string(values.get(key, ""), key, limit)
    legal = values.get("legalDetails", {})
    if isinstance(legal,dict) and ((kind == "opinion" and (legal.get("caseDoc") or legal.get("caseEvent")))
                                   or (kind == "review" and legal.get("reviewerId"))):
        from case_redact import mask_aliases
        for key in ("title","notes","source"):
            cleaned[key] = mask_aliases(cleaned[key])
    details, decisions = legal_register.clean(db, pid, actor, kind, {**values, **cleaned}, previous)
    changed_fields = [FIELD_NAMES[key] for key in cleaned if previous and previous[key] != cleaned[key]]
    if previous and "legalDetails" in data and data["legalDetails"] != previous.get("legalDetails", {}):
        changed_fields.append("专业字段")
    cleaned.update(legalDetails=details, legalHistory=decisions)
    when = _now()
    # Columns here only come from the fixed cleaned mapping, never from client keys.
    if previous:
        changes = ",".join(f"{key}=?" for key in cleaned)
        db.execute(f"UPDATE biz_entries SET {changes},version=version+1,updatedAt=? WHERE id=?",
                   (*cleaned.values(), when, entry_id))
    else:
        columns = ",".join(cleaned)
        placeholders = ",".join("?" for _ in cleaned)
        db.execute(f"INSERT INTO biz_entries(id,projectId,createdAt,updatedAt,{columns}) VALUES (?,?,?,?,{placeholders})",
                   (entry_id, pid, when, when, *cleaned.values()))
    detail = cleaned["title"]
    if previous:
        if changed_fields:
            detail += " · 修改" + "、".join(changed_fields)
        if previous["clientVisible"] != publish:
            detail += " · " + ("已向项目客户发布" if publish else "已撤回客户可见性")
    elif publish:
        detail += " · 已向项目客户发布"
    _audit(db, actor, "entry.update" if previous else "entry.create", pid, entry_id, detail)
    return {"entry": _entry(db, pid, entry_id)}


def _audit_route(db, actor, data):
    _check_keys(data, {"projectId"})
    if "projectId" in data:
        project = _project(db, actor, data["projectId"])
        _project_manager(project)
        sql = "SELECT a.* FROM biz_audit a WHERE a.projectId=?"
        params = [project["id"]]
        if actor["role"] != "admin":
            allowed = sorted(READ_TYPES[actor["role"]])
            markers = ",".join("?" for _ in allowed)
            sql += f""" AND (a.action NOT LIKE 'entry.%' OR EXISTS
                   (SELECT 1 FROM biz_entries e WHERE e.id=a.entityId AND e.type IN ({markers})))"""
            params.extend(allowed)
        rows = db.execute(sql + " ORDER BY a.id DESC", params)
    else:
        _admin(actor)
        rows = db.execute("SELECT * FROM biz_audit ORDER BY id DESC")
    return {"audit": [dict(r) for r in rows]}


def dispatch(db, cloud_user, operation, method, data):
    if not isinstance(data, dict):
        raise BusinessError(400, "请求参数格式不正确")
    principal = session(db, cloud_user)
    if operation == "session" and method == "GET":
        return {"user": principal}
    if operation not in {"users", "projects", "entries", "members", "audit", "session"}:
        raise BusinessError(404, "接口不存在")
    if method not in {"GET", "POST"} or (operation in {"session", "audit"} and method != "GET"):
        raise BusinessError(405, "请求方式不支持")
    with _transaction(db, write=method == "POST"):
        # Read ACLs after transaction acquisition, including when another request just disabled this user.
        actor = _active(_user(db, principal["id"]))
        if operation == "audit":
            return _audit_route(db, actor, data)
        route = {"users": _users, "projects": _project_route, "members": _members, "entries": _entries}[operation]
        return route(db, actor, method, data)
