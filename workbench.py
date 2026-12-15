"""本机室内平面绘图工作台。使用 Python 标准库启动网页和串行 CAD 任务。"""
import argparse
import ipaddress
import json
import os
import re
import sqlite3
import socket
import threading
import ssl
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from cad_worker import engine_paths, generate_dwg
from layout import DEFAULT_PARAMS, make_layout
import studio
from auth_local import AuthError, AuthStore, cookie


ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
DATA = ROOT / "projects"
PRIVATE = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PlanStudio"
PUBLIC_FILES = {"/login.html", "/login.js", "/account.css", "/studio.css"}
JOB_ROUTE = re.compile(r"/api/jobs/([a-f0-9]{32})(/download)?")
STATIC_TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css",
                ".svg": "image/svg+xml", ".ico": "image/x-icon", ".woff2": "font/woff2"}


def connect():
    db = sqlite3.connect(DATA / "jobs.sqlite", timeout=10)
    db.row_factory = sqlite3.Row
    return db


def setup():
    DATA.mkdir(exist_ok=True)
    with closing(connect()) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS jobs(
            id TEXT PRIMARY KEY, status TEXT NOT NULL, created_at TEXT NOT NULL,
            params TEXT NOT NULL, error TEXT, validation TEXT)""")
        if "owner_id" not in {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}:
            db.execute("ALTER TABLE jobs ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'owner'")
        db.execute("""UPDATE jobs SET status='failed', error=?
                      WHERE status IN ('running', 'queued')""",
                   ("服务重新启动，之前的任务中断。可使用原参数重新生成。",))


def job_data(row):
    return dict(id=row["id"], status=row["status"], created_at=row["created_at"],
                params=json.loads(row["params"]), error=row["error"],
                validation=json.loads(row["validation"]) if row["validation"] else None,
                download_url=f"/api/jobs/{row['id']}/download" if row["status"] == "done" else None)


def run_job(job_id, layout):
    with closing(connect()) as db:
        try:
            with db:
                db.execute("UPDATE jobs SET status='running' WHERE id=?", (job_id,))
            outdir = DATA / job_id
            outdir.mkdir(exist_ok=False)
            (outdir / "layout.json").write_text(json.dumps(layout, ensure_ascii=False, indent=2),
                                               encoding="utf-8")
            result = generate_dwg(layout, outdir)
            if result.get("verified") is not True or not (outdir / "room.dwg").is_file():
                raise RuntimeError("DWG 未通过重新打开检查。")
            with db:
                db.execute("UPDATE jobs SET status='done', validation=? WHERE id=?",
                           (json.dumps(result, ensure_ascii=False), job_id))
        except Exception as exc:
            with db:
                db.execute("UPDATE jobs SET status='failed', error=? WHERE id=?",
                           (str(exc) or type(exc).__name__, job_id))


def parse_layout(values, query=False):
    if not isinstance(values, dict) or set(values).difference(DEFAULT_PARAMS):
        raise ValueError("请提交房间长宽、门宽及家具选项。")
    params = DEFAULT_PARAMS.copy()
    for key, value in values.items():
        if query:
            if len(value) != 1:
                raise ValueError("每个参数只能有一个值。")
            value = value[0]
            if key == "furniture":
                if value not in ("true", "false"):
                    raise ValueError("家具选项无效。")
                value = value == "true"
            else:
                try:
                    value = int(value)
                except ValueError:
                    raise ValueError("尺寸必须是以毫米为单位的整数。") from None
        if type(value) is not (bool if key == "furniture" else int):
            raise ValueError("尺寸必须为整数，家具选项必须为布尔值。")
        params[key] = value
    return make_layout(params)


class Handler(BaseHTTPRequestHandler):
    timeout = 40

    def log_message(self, fmt, *args):
        # 任务状态保存在数据库中。本机轮询不写入访问日志。
        pass

    def reply(self, status, body, content_type="application/json; charset=utf-8", filename=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if getattr(self, "session_cookie", None):
            self.send_header("Set-Cookie", self.session_cookie)
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        try:
            self.wfile.write(body)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass

    def data(self, value, status=200):
        self.reply(status, json.dumps(value, ensure_ascii=False).encode("utf-8"))

    def valid_request(self):
        host = self.headers.get("Host", "").lower()
        if host not in self.server.hosts or not self.server.accepts_peer(self.client_address[0]):
            self.data({"error": "请使用工作台提供的访问地址。"}, 403)
            return False
        origin = self.headers.get("Origin")
        scheme = "https" if self.server.encrypted else "http"
        if origin and origin != f"{scheme}://{host}":
            self.data({"error": "请求来源与工作台不一致。"}, 403)
            return False
        return True

    def gate(self, post=False):
        if not self.valid_request():
            return False
        path = urlsplit(self.path).path
        self.user = self.server.auth.session(self.headers.get("Cookie"))
        if path.startswith("/api/auth/"):
            self.auth_endpoint(path, post)
            return False
        if self.user or (not post and path in PUBLIC_FILES):
            return True
        if not post and path == "/api/status":
            self.data({"app":"room-workbench","team":True})
        elif not post and path in ("/", "/index.html", "/demo.html"):
            self.send_response(303)
            self.send_header("Location","/login.html?next="+quote(self.path,safe=""))
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Length","0")
            self.end_headers()
        else:
            self.data({"error":"请登录工作台。"},401)
        return False

    def auth_endpoint(self,path,post):
        store = self.server.auth
        try:
            if not post:
                if path == "/api/auth/me":
                    return self.data({"user":self.user,"setup_required":not store.admin_exists(),"self_registration":True,
                                      "lan_url":self.server.lan_url if self.user else None,
                                      "certificate_url":"/api/auth/certificate" if self.server.lan_url and
                                      self.user and self.user["role"]=="admin" else None})
                if not self.user:
                    raise AuthError(401,"请先登录。")
                if path == "/api/auth/invites":
                    return self.data({"invites":store.invites(self.user)})
                if path == "/api/auth/members":
                    return self.data({"members":store.members(self.user)})
                if path == "/api/auth/certificate" and self.user["role"]=="admin" and self.server.lan_url:
                    return self.reply(200,self.server.cert_path.read_bytes(),"application/pkix-cert","PlanStudio.cer")
                return self.data({"error":"资源不可用。"},404)
            size = int(self.headers.get("Content-Length","0"))
            if self.headers.get_content_type() != "application/json" or not 0 < size <= 8192:
                raise AuthError(400,"账号请求格式无效。")
            payload = json.loads(self.rfile.read(size))
            if not isinstance(payload,dict):
                raise AuthError(400,"账号请求格式无效。")
            if path in ("/api/auth/register","/api/auth/login"):
                args = (payload.get("username"),payload.get("password"),self.client_address[0])
                if path.endswith("/register"):
                    user, token = store.register(payload.get("token"),*args,loopback=
                                                 not self.server.encrypted and ipaddress.ip_address(self.client_address[0]).is_loopback)
                else:
                    user, token = store.login(*args)
                self.session_cookie = cookie(token,secure=self.server.encrypted)
                return self.data({"user":user})
            if path == "/api/auth/logout":
                store.logout(self.headers.get("Cookie"))
                self.session_cookie = cookie(None,secure=self.server.encrypted)
                return self.data({"user":None})
            if not self.user:
                raise AuthError(401,"请先登录。")
            if path == "/api/auth/invite":
                if self.user["role"] != "admin":
                    raise AuthError(403,"需要管理员权限。")
                if not self.server.lan_url:
                    raise AuthError(409,"暂未连接可用的局域网，请连接办公网络并重启工作台。")
                invite = store.issue_invite(self.user)
                invite["url"] = self.server.lan_url+"/login.html#invite="+invite.pop("token")
                return self.data(invite,201)
            if path == "/api/auth/revoke":
                store.revoke_invite(self.user,payload.get("id"))
                return self.data({"ok":True})
            if path == "/api/auth/disable":
                store.disable_member(self.user,payload.get("id"))
                return self.data({"ok":True})
            return self.data({"error":"操作不存在。"},404)
        except AuthError as exc:
            return self.data({"error":str(exc)},exc.status)
        except (ValueError, TypeError, sqlite3.InterfaceError):
            return self.data({"error":"请检查账号表单。"},400)

    def do_GET(self):
        if not self.gate():
            return
        url = urlsplit(self.path)
        if url.path.startswith(("/projects/", "/api/projects/")):
            import workflow_api
            return workflow_api.serve(self)
        if url.path.startswith("/api/studio"):
            return studio.serve(self)
        if url.path == "/api/status":
            try:
                engine_paths()
                available = True
            except RuntimeError:
                available = False
            return self.data({"app": "room-workbench", "cad_name": "AutoCAD 2025",
                              "cad_available": available})
        if url.path == "/api/layout":
            try:
                return self.data(parse_layout(parse_qs(url.query, keep_blank_values=True), True))
            except ValueError as exc:
                return self.data({"error": str(exc)}, 400)
        if url.path == "/api/jobs":
            with closing(connect()) as db:
                rows = db.execute("SELECT * FROM jobs WHERE owner_id=? ORDER BY rowid DESC LIMIT 100",(self.user["id"],))
                return self.data({"jobs": [job_data(row) for row in rows]})
        match = JOB_ROUTE.fullmatch(url.path)
        if match:
            job_id, download = match.groups()
            with closing(connect()) as db:
                row = db.execute("SELECT * FROM jobs WHERE id=? AND owner_id=?", (job_id,self.user["id"])).fetchone()
            if row is None:
                return self.data({"error": "找不到该出图记录。"}, 404)
            if not download:
                return self.data(job_data(row))
            path = DATA / job_id / "room.dwg"
            if row["status"] != "done" or not path.is_file():
                return self.data({"error": "此版本暂无可下载的 DWG。"}, 409)
            params = json.loads(row["params"])
            return self.reply(200, path.read_bytes(), "application/octet-stream",
                              f"Room-{params['length']}x{params['width']}-{job_id[:8]}.dwg")
        relative = url.path.strip("/") or "index.html"
        path = (WEB / relative).resolve()
        if path.is_relative_to(WEB) and path.suffix in STATIC_TYPES and path.is_file():
            return self.reply(200, path.read_bytes(), STATIC_TYPES[path.suffix])
        self.data({"error": "页面不存在。"}, 404)

    def do_POST(self):
        if not self.gate(post=True):
            return
        if urlsplit(self.path).path.startswith(("/projects/", "/api/projects/")):
            import workflow_api
            return workflow_api.serve(self,post=True)
        if urlsplit(self.path).path.startswith("/api/studio"):
            return studio.serve(self,post=True)
        if self.path != "/api/jobs":
            return self.data({"error": "该操作不存在。"}, 404)
        if self.headers.get_content_type() != "application/json":
            return self.data({"error": "需要 JSON 格式的参数。"}, 415)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                raise ValueError("请求大小无效。")
            layout = parse_layout(json.loads(self.rfile.read(length)))
        except (ValueError, UnicodeError) as exc:
            return self.data({"error": str(exc)}, 400)
        params = json.dumps(layout["params"], sort_keys=True)
        with closing(connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            active = db.execute("SELECT * FROM jobs WHERE status IN ('running','queued')").fetchall()
            for row in active:
                if row["owner_id"] == self.user["id"] and row["params"] == params:
                    return self.data(job_data(row), 202)
            if len(active) >= 8:
                return self.data({"error": "已有多个任务排队，请稍后提交。"}, 429)
            job_id = uuid.uuid4().hex
            with db:
                db.execute("INSERT INTO jobs(id,status,created_at,params,owner_id) VALUES(?,'queued',?,?,?)",
                           (job_id, datetime.now(timezone.utc).isoformat(), params,self.user["id"]))
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        self.server.executor.submit(run_job, job_id, layout)
        self.data(job_data(row), HTTPStatus.ACCEPTED)


class TeamServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, address, *, tls=None, subnet=None):
        self.tls = tls
        self.encrypted = tls is not None
        self.subnet = ipaddress.ip_network(subnet, strict=False) if subnet else None
        super().__init__(address, Handler)
        host, port = self.server_address
        self.hosts = {f"{host}:{port}"}
        if not self.encrypted:
            self.hosts.add(f"localhost:{port}")

    def accepts_peer(self, source):
        ip = ipaddress.ip_address(source)
        return ip in self.subnet if self.encrypted else ip.is_loopback

    def verify_request(self, request, client_address):
        return self.accepts_peer(client_address[0])

    def finish_request(self, request, client_address):
        if self.tls:
            request.settimeout(15)
            try:
                with self.tls.wrap_socket(request,server_side=True) as stream:
                    super().finish_request(stream,client_address)
            except (ssl.SSLError, TimeoutError, ConnectionError):
                return
        else:
            super().finish_request(request,client_address)


def open_local(store, url, *, setup_admin=False):
    token = store.bootstrap_token() if setup_admin else None
    webbrowser.open(url + ("/login.html#setup="+token if token else "/"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--setup-admin", action="store_true", help="在本机打开首次管理员设置")
    args = parser.parse_args()
    port = 8765
    url = f"http://127.0.0.1:{port}"
    try:
        server = TeamServer(("127.0.0.1", port))
    except OSError:
        from urllib.request import urlopen
        try:
            with urlopen(url + "/api/status", timeout=2) as response:
                meta = json.load(response)
                already_running = meta.get("app") == "room-workbench" and meta.get("team")
        except (OSError, ValueError):
            already_running = False
        if already_running and (args.open or args.setup_admin):
            open_local(AuthStore(PRIVATE/"accounts.sqlite"),url,setup_admin=args.setup_admin)
            return
        raise SystemExit(f"端口 {port} 已被占用，请检查本机工作台是否已经启动。")
    from contextlib import ExitStack
    with server, ThreadPoolExecutor(max_workers=1) as executor, ExitStack() as resources:
        setup()
        studio.recover()
        store = AuthStore(PRIVATE/"accounts.sqlite")
        lan = None
        lan_url = None
        try:
            from lan_config import discover, make_tls
            network = discover()
            if network:
                tls = make_tls(network["ip"], PRIVATE/"tls")
                lan = resources.enter_context(TeamServer((network["ip"],8766),tls=tls,subnet=network["cidr"]))
                lan_url = f"https://{network['ip']}:8766"
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"局域网入口未启动：{exc}",flush=True)
        for endpoint in (server,lan):
            if endpoint is not None:
                endpoint.auth = store
                endpoint.lan_url = lan_url
                endpoint.executor = executor
                endpoint.cert_path = PRIVATE/"tls"/"team-ca.cer"
        if lan:
            threading.Thread(target=lan.serve_forever,daemon=True).start()
            resources.callback(lan.shutdown)
            print(lan_url,flush=True)
        print(url, flush=True)
        if args.open or args.setup_admin:
            threading.Timer(0.25, open_local, args=(store,url), kwargs={"setup_admin":args.setup_admin}).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
