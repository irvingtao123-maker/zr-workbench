"""OpenCloud authorization-code client for the local workbench."""
from __future__ import annotations
import base64
from dataclasses import dataclass, field
import fcntl
import hashlib
import hmac
from http import HTTPStatus
from http.cookies import SimpleCookie, CookieError
import http.client
import json
import logging
import os
from pathlib import Path
import secrets
import re
import sqlite3
import threading
import time
from contextlib import closing
from urllib.parse import parse_qs, urlencode, urlsplit

from server import ApiError, Cloud, CloudConnection, DATABASE, Handler, init_db
from http.server import ThreadingHTTPServer
import business
import space_sync
import workflow
import managed_workflow

ORIGIN = "https://localhost:19200"
PREFIX = "/workbench-api/"
HOME = "/workbench/"
CALLBACK = ORIGIN + PREFIX + "callback"
CLIENT = "zhongrong-workbench"
COOKIE = "zr_cloud_session"
PENDING_COOKIE = "zr_cloud_login"


@dataclass
class Session:
    access: str
    refresh: str
    access_expiry: float
    deadline: float
    lock: threading.Lock = field(default_factory=threading.Lock)
    owner: str = ""
    persist_dirty: bool = False
    managed_grant: Path | None = None
    managed_previous: str = ""


sessions = {}
pending = {}
lock = threading.Lock()


class TokenExchangeRejected(ValueError):
    def __init__(self, status):
        self.status = status
        super().__init__("云盘未接受本次授权，请重新登录。")


def tokens(params):
    conn = CloudConnection("cloud", 19200, timeout=12)
    try:
        conn.request("POST", "/konnect/v1/token", urlencode({"client_id": CLIENT, **params}),
                     {"Host": "localhost:19200", "Content-Type": "application/x-www-form-urlencoded"})
        response = conn.getresponse()
        if response.status != 200:
            raise TokenExchangeRejected(response.status)
        data = json.loads(response.read(65536))
        if not data.get("access_token") or data.get("token_type", "").lower() != "bearer":
            raise ValueError("云盘没有返回可用的访问凭证。")
        return data
    finally:
        conn.close()


# A binding grant is independent of the browser cookie. Only its rotating refresh
# credential is stored on a separate mode-0700 volume outside database backups.
grant_dir = Path(os.environ.get("SPACE_GRANTS_DIR", "/grants"))
grants = {}
online = {}
due_discovery = {}
wake = threading.Event()


def grant_file(uid):
    return grant_dir / hashlib.sha256(uid.encode()).hexdigest()


def save_refresh(uid, refresh):
    save_refresh_file(grant_file(uid), refresh)


def save_refresh_file(dest, refresh):
    tmp = dest.with_suffix(".new")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        if os.geteuid() == 0 and dest.exists():
            # A maintenance process can renew the grant on behalf of the service user.
            owner = dest.stat()
            os.fchown(f.fileno(), owner.st_uid, owner.st_gid)
        f.write(refresh)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, dest)


def access_for(session):
    with session.lock:
        if session.access_expiry <= time.monotonic() + 15:
            if not session.refresh:
                raise ValueError("需要重新登录云盘")
            data = tokens({"grant_type": "refresh_token", "refresh_token": session.refresh})
            session.access = data["access_token"]
            session.refresh = data.get("refresh_token") or session.refresh
            session.access_expiry = time.monotonic() + int(data.get("expires_in", 300))
            session.persist_dirty = True
        if session.persist_dirty:
            if session.managed_grant:
                save_refresh_file(session.managed_grant, session.refresh)
            else:
                with lock:
                    if session.owner and grants.get(session.owner) is session:
                        save_refresh(session.owner, session.refresh)
            session.persist_dirty = False
        return session.access


managed_session = None


def managed_access(*, rejected=None):
    global managed_session
    path = grant_dir / "managed-refresh"
    # The grant file is atomically replaced, so lock the stable volume directory.
    # This serializes refreshes in the web server and in separate maintenance processes.
    fd = os.open(grant_dir, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        refresh = path.read_text(encoding="ascii").strip()
        if not refresh:
            raise ValueError("工作台云盘连接尚未授权")
        session = managed_session
        if session and session.managed_grant == path:
            if rejected and session.access == rejected:
                session.access_expiry = 0
            if session.persist_dirty and session.managed_previous == refresh:
                return access_for(session)
            if not session.persist_dirty and session.refresh == refresh:
                session.managed_previous = refresh
                return access_for(session)
        # Another process rotated the credential, or an operator replaced the grant.
        managed_session = Session("", refresh, 0, 0, managed_grant=path, managed_previous=refresh)
        return access_for(managed_session)
    finally:
        os.close(fd)


def sync_session(uid):
    with lock:
        if uid not in grants:
            path = grant_file(uid)
            if path.exists():
                grants[uid] = Session("",path.read_text(),0,0,owner=uid)
        return grants.get(uid) or online.get(uid)


def remember_binding(uid, session, enabled):
    with session.lock, lock, workflow.connection() as state:
        enabled = bool(state.execute("SELECT 1 FROM sync_bindings WHERE ownerId=? AND enabled=1 AND id NOT LIKE 'managed-%'", (uid,)).fetchone())
        if enabled:
            session.owner = uid
            if session.refresh:
                save_refresh(uid, session.refresh)
                session.persist_dirty = False
            elif grant_file(uid).exists():
                # This new browser session has no offline credential. Keep the earlier
                # delegated grant and its own rotation lock intact.
                if uid not in grants:
                    grants[uid] = Session("",grant_file(uid).read_text(),0,0,owner=uid)
                return
            grants[uid] = session
        else:
            grants.pop(uid,None)
            grant_file(uid).unlink(missing_ok=True)
    wake.set()


def worker_once():
    now = time.monotonic()
    with lock:
        for uid in list(online):
            if online[uid].deadline <= now:
                online.pop(uid)
                due_discovery.pop(uid,None)
        discovery = [(uid,s) for uid,s in online.items() if due_discovery.get(uid,0) <= now]
        for uid,_ in discovery:
            due_discovery[uid] = now+60
    with workflow.connection() as db:
        for uid,session in discovery:
            try:
                cloud = Cloud(access_for(session))
                user = cloud.identity()
                if user["id"] == uid:
                    workflow.discover(db,cloud,user)
                    if db.execute("SELECT 1 FROM sync_bindings WHERE ownerId=? AND enabled=1 AND id NOT LIKE 'managed-%'", (uid,)).fetchone():
                        with lock:
                            bound = grants.get(uid) is session
                        if not bound:
                            remember_binding(uid,session,True)
            except (ApiError,business.BusinessError, ValueError, OSError) as exc:
                logging.warning("空间发现暂缓 (%s)",type(exc).__name__)
        owners = db.execute("""SELECT DISTINCT b.ownerId FROM sync_bindings b JOIN biz_users u ON u.id=b.ownerId
                       WHERE u.status='active' AND b.enabled=1 AND b.id NOT LIKE 'managed-%' AND b.nextAt<=? AND b.leaseUntil<=?""",
                       (time.time(),time.time())).fetchall()
        progressed = managed_workflow.tick_due(db, workflow.prepare, workflow.commit)
        for (uid,) in owners:
            session = sync_session(uid)
            if not session:
                continue
            try:
                cloud = Cloud(access_for(session))
                user = cloud.identity()
                if user["id"] != uid:
                    raise ValueError("云盘授权账号发生变化")
                for bid in space_sync.schedule_ids(db,uid):
                    try:
                        space_sync.tick(db,cloud,user,bid,workflow.prepare,workflow.commit)
                        progressed = True
                    except business.BusinessError as exc:
                        if exc.status not in (403,404):
                            raise
                        with db:
                            db.execute("UPDATE sync_bindings SET state='revoked',error='项目归档或负责人权限已变化',nextAt=? WHERE id=?", (time.time()+60,bid))
            except (ApiError, ValueError, OSError, http.client.HTTPException) as exc:
                with db:
                    db.execute("UPDATE sync_bindings SET state='error',error='云盘授权暂不可用，请重新登录后恢复同步',nextAt=? WHERE ownerId=? AND enabled=1 AND id NOT LIKE 'managed-%'",
                               (time.time()+60,uid))
        return progressed


def sync_loop():
    while True:
        try:
            delay = 0.1 if worker_once() else 3
        except Exception as exc:
            logging.error("空间同步暂缓 (%s)",type(exc).__name__)
            delay = 5
        wake.wait(delay)
        wake.clear()


def cookie(name, value, ttl):
    return f"{name}={value}; Path={PREFIX}; Max-Age={ttl}; Secure; HttpOnly; SameSite=Lax"


def cancel_flows(jar):
    """Caller holds lock. Cancel only this browser's in-progress logins."""
    names = [name for name in jar if name == PENDING_COOKIE or
             re.fullmatch(re.escape(PENDING_COOKIE) + r"[a-f0-9]{24}", name)]
    for name in names:
        pending.pop(jar[name], None)
    return names


def return_to_workbench(requested):
    url = urlsplit(requested)
    if url.scheme or url.netloc:
        return HOME
    if url.path.rstrip("/") == "/workbench/admin":
        return "/workbench/admin"
    if url.path.rstrip("/") != "/workbench":
        return HOME
    params = parse_qs(url.query)
    key = "view" if "view" in params else "cloudView"
    view = params.get(key, [""])[0]
    if view not in {"overview","projects","project-files","evidence","followup","search","asset","valuation",
                    "flow","event","action","claim","opinion","review","investigation","delivery"}:
        return HOME
    result = {key: view}
    project = params.get("project", [""])[0]
    if 0 < len(project) <= 128 and project.isprintable():
        result["project"] = project
    fields = {"project-files": ("file","etag","note","location","fromTask"),
              "followup": ("task","file","scope"), "investigation": ("viewId","edge","file"),
              "flow": ("topicId",), "delivery": ("origin","sourceId")}
    for name in fields.get(view, ()):
        value = params.get(name, [""])[0]
        if 0 < len(value) <= 512 and value.isprintable():
            result[name] = value
    anchor = "#ledger-review" if view == "projects" and url.fragment == "ledger-review" else ""
    return HOME + "?" + urlencode(result) + anchor


class Workbench(Handler):
    def log_message(self, *args):
        pass  # Callback query parameters and credentials must not be logged.

    def cookies(self):
        jar = SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except CookieError:
            pass
        return {k: v.value for k, v in jar.items()}

    def reply(self, status, body=None, *, location=None, cookies=()):
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        if location:
            self.send_header("Location", location)
        for value in cookies:
            self.send_header("Set-Cookie", value)
        raw = json.dumps(body, ensure_ascii=False).encode() if body is not None else b""
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def authorize(self, query):
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state, browser_key = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        now = time.monotonic()
        requested = query.get("return", [HOME])[0]
        dest = return_to_workbench(requested)
        # A new return flow must not evict an existing session on cancellation.
        sso = (ORIGIN == "https://localhost:19200" and query.get("sso") == ["1"]
               and dest == HOME + "?view=project-files&project=ZR-TRUST")
        flow = secrets.token_hex(12) if sso else ""
        if sso:
            state = flow + "." + state
        jar = self.cookies()
        current = jar.get(COOKIE)
        with lock:
            for k in [k for k, v in pending.items() if v[0] <= now]:
                del pending[k]
            for k in [k for k, v in sessions.items() if v.deadline <= now]:
                del sessions[k]
            if not sso:
                sessions.pop(current, None)
                cancel_flows(jar)
            pending[browser_key] = (now + 300, state, verifier, dest, current if sso else None)
        args = {"client_id": CLIENT, "redirect_uri": CALLBACK, "response_type": "code",
                "scope": "openid profile email offline_access", "state": state, "prompt": "login",
                "code_challenge_method": "S256", "code_challenge": challenge}
        cookies = [cookie(PENDING_COOKIE + flow, browser_key, 300)]
        if sso:
            del args["prompt"]
        else:
            cookies.append(cookie(COOKIE, "", 0))
        return self.reply(303, location=ORIGIN + "/signin/v1/identifier/_/authorize?" + urlencode(args),
                          cookies=cookies)

    def callback(self, query):
        states = query.get("state", [])
        state = states[0] if len(states) == 1 else ""
        match = re.fullmatch(r"([0-9a-f]{24})[.][a-zA-Z0-9_-]{43}", state)
        flow = match.group(1) if match else ""
        jar = self.cookies()
        browser_key = jar.get(PENDING_COOKIE + flow)
        clear = cookie(PENDING_COOKIE + flow, "", 0)
        # Single-use claim. Logout can still cancel the marker during the network exchange.
        with lock:
            entry = pending.get(browser_key)
            if (entry and len(entry) == 5 and entry[0] > time.monotonic()
                    and state.isascii() and hmac.compare_digest(entry[1], state)):
                pending[browser_key] = marker = (entry[0],)
            else:
                entry = None
        if not entry:
            return self.reply(400, {"error": "授权已过期，请返回工作台重新连接。"})
        if len(query.get("code", [])) != 1 or "error" in query or not query["code"][0]:
            with lock:
                pending.pop(browser_key, None)
            return self.reply(303, location=HOME, cookies=[clear])
        code = query["code"][0]
        try:
            data = tokens({"grant_type": "authorization_code", "code": code, "code_verifier": entry[2],
                           "redirect_uri": CALLBACK})
        except (ApiError, OSError, ValueError, http.client.HTTPException):
            with lock:
                pending.pop(browser_key, None)
            return self.reply(502, {"error": "交换云盘授权失败，请从项目资料页重新连接。"}, cookies=[clear])
        try:
            uid = Cloud(data["access_token"]).identity()["id"]
        except (ApiError, ValueError, OSError):
            with lock:
                pending.pop(browser_key, None)
            return self.reply(502, {"error": "无法核对当前云盘账号，请稍后重试"}, cookies=[clear])
        sid = secrets.token_urlsafe(32)
        now = time.monotonic()
        current = jar.get(COOKIE)
        new_session = Session(data["access_token"], data.get("refresh_token", ""),
                              now + int(data.get("expires_in", 300)), now + 8 * 3600, owner=uid)
        with lock:
            previous = sessions.get(current) if flow else None
            if pending.pop(browser_key, None) is not marker or marker[0] <= now:
                outcome = "cancelled"
            elif previous and previous.owner != uid:
                outcome = "different"
            elif previous and current != entry[4] and previous.deadline > now:
                outcome = "already_connected"
            else:
                outcome = "created"
                if previous:
                    sessions.pop(current, None)
                sessions[sid] = online[uid] = new_session
                due_discovery[uid] = 0
        if outcome == "cancelled":
            return self.reply(400, {"error": "授权已取消，请重新登录。"}, cookies=[clear])
        if outcome == "different":
            return self.reply(409, {"error": "当前云盘账号已切换，请先退出原账号再重新登录。"}, cookies=[clear])
        if outcome == "already_connected":
            return self.reply(303, location=entry[3], cookies=[clear])
        if grant_file(uid).exists():
            remember_binding(uid,new_session,True)
        wake.set()
        self.reply(303, location=entry[3],
                   cookies=[cookie(COOKIE, sid, 8 * 3600), clear])

    def authenticated(self):
        sid = self.cookies().get(COOKIE)
        with lock:
            session = sessions.get(sid)
        if not session or session.deadline <= time.monotonic():
            self.reply(401, {"error": "请授权当前业务账号使用云盘资料。"})
            return False
        try:
            access = access_for(session)
        except (ApiError, OSError, ValueError, http.client.HTTPException):
            with lock:
                sessions.pop(sid, None)
            self.reply(401, {"error": "云盘授权已到期，请重新连接。"})
            return False
        del self.headers["Authorization"]
        self.headers["Authorization"] = "Bearer " + access
        self.workbench_session = session
        return True

    def space_authorization(self, user, db):
        if self.workbench_session.owner != user["id"]:
            raise ApiError(403, "云盘授权账号发生变化")
        enabled = db.execute("SELECT 1 FROM sync_bindings WHERE ownerId=? AND enabled=1 AND id NOT LIKE 'managed-%'",(user["id"],)).fetchone()
        remember_binding(user["id"],self.workbench_session, bool(enabled))

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/healthz":
            try:
                with closing(sqlite3.connect(DATABASE, timeout=2)) as db:
                    ready = db.execute("SELECT 1 FROM biz_meta WHERE key='schema'").fetchone()
            except sqlite3.Error:
                ready = None
            return self.reply(200 if ready else 503, {"ready": bool(ready)})
        if url.path == PREFIX + "login":
            return self.authorize(parse_qs(url.query))
        if url.path == PREFIX + "callback":
            return self.callback(parse_qs(url.query))
        if self.authenticated():
            super().do_GET()

    def do_POST(self):
        if self.headers.get("Origin") != ORIGIN:
            return self.reply(HTTPStatus.FORBIDDEN, {"error": "此操作只能从本机工作台发起。"})
        if urlsplit(self.path).path == PREFIX + "logout":
            jar = self.cookies()
            with lock:
                session = sessions.pop(jar.get(COOKIE), None)
                if session and online.get(session.owner) is session:
                    online.pop(session.owner,None)
                cleared = cancel_flows(jar)
            return self.reply(200, {"ok": True}, cookies=[cookie(k, "", 0) for k in [COOKIE, *cleared]])
        if self.authenticated():
            super().do_POST()


def run():
    init_db()
    import asset_agent, folder_extraction, archive_auto
    archive_auto.start(DATABASE)
    asset_agent.start(DATABASE)
    folder_extraction.start(DATABASE)
    threading.Thread(target=sync_loop,name="space-sync",daemon=True).start()
    with ThreadingHTTPServer(("0.0.0.0",8080),Workbench) as server:
        server.serve_forever()


if __name__ == "__main__":
    run()
