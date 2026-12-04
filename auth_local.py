"""Local team accounts. Cleartext invite and session tokens never enter SQLite."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import hmac
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
import unicodedata


SESSION_COOKIE = "plan_studio_session"
SESSION_SECONDS = 7 * 86400
INVITE_SECONDS = 2 * 86400
BOOTSTRAP_SECONDS = 30 * 60
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}\Z")
KDF_SLOTS = threading.BoundedSemaphore(3)


class AuthError(ValueError):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def _digest(value):
    return hashlib.sha256(value.encode("ascii")).digest()


def _issue_token():
    return secrets.token_urlsafe(32)


def _valid_token(value):
    return isinstance(value, str) and TOKEN.fullmatch(value) is not None


def _passhash(password, salt):
    with KDF_SLOTS:
        return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=32768, r=8, p=1,
                              maxmem=64 * 1024 * 1024, dklen=32)


def _valid_password(password, creating):
    if not isinstance(password, str) or not (1 <= len(password) <= 128):
        raise AuthError(400, "密码长度应在 8 至 128 个字符之间。")
    if creating and len(password) < 8:
        raise AuthError(400, "请使用至少 8 个字符的密码。")
    try:
        password.encode("utf-8")
    except UnicodeError:
        raise AuthError(400, "密码含无效字符。") from None


def _username(value):
    if not isinstance(value, str):
        raise AuthError(400, "请填写账号名称。")
    name = unicodedata.normalize("NFKC", value).strip()
    if not 1 <= len(name) <= 40 or not all(c.isalnum() or c in " _.-" for c in name):
        raise AuthError(400, "账号名称可使用 1 至 40 个汉字、字母、数字、空格、点、下划线或连字符。")
    return name, name.casefold()


def _cookie_token(header):
    if not isinstance(header, str) or len(header) > 8192:
        return None
    jar = SimpleCookie()
    try:
        jar.load(header)
    except CookieError:
        return None
    item = jar.get(SESSION_COOKIE)
    if item is not None and _valid_token(item.value):
        return item.value
    return None


def cookie(token, secure=False):
    if token is not None and not _valid_token(token):
        raise ValueError("无效的会话令牌。")
    flags = "; Secure" if secure else ""
    return (f"{SESSION_COOKIE}={token or ''}; Path=/; HttpOnly; SameSite=Strict; "
            f"Max-Age={SESSION_SECONDS if token else 0}{flags}")


def _utc(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def _user(row):
    return {"id": row["id"], "username": row["username"], "role": row["role"]}


class AuthStore:
    def __init__(self, db_path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY, username TEXT NOT NULL,
                    name_key TEXT NOT NULL UNIQUE, role TEXT NOT NULL,
                    salt BLOB NOT NULL, password_hash BLOB NOT NULL,
                    disabled INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS invitations (
                    id TEXT PRIMARY KEY, digest BLOB NOT NULL UNIQUE,
                    role TEXT NOT NULL, expires INTEGER NOT NULL, state TEXT NOT NULL,
                    issuer TEXT NOT NULL, created INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    digest BLOB PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
                    expires INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS attempts (
                    bucket TEXT PRIMARY KEY, starts INTEGER NOT NULL, count INTEGER NOT NULL
                );
            """)
            db.execute("BEGIN IMMEDIATE")
            if not any(r["name"] == "disabled" for r in db.execute("PRAGMA table_info(users)")):
                db.execute("ALTER TABLE users ADD COLUMN disabled INTEGER NOT NULL DEFAULT 0")

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    def _take_attempt(self, operation, ip, limit):
        # Reserve the attempt before an expensive hash or checking a secret.
        t = int(time.time())
        bucket = operation + ":" + str(ip)[:64]
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM attempts WHERE starts <= ?", (t-300,))
            row = db.execute("SELECT count FROM attempts WHERE bucket=?", (bucket,)).fetchone()
            if row and row["count"] >= limit:
                raise AuthError(429, "短时间内尝试次数过多，请五分钟后再试。")
            db.execute("""INSERT INTO attempts VALUES (?,?,1)
                          ON CONFLICT(bucket) DO UPDATE SET count=count+1""", (bucket,t))

    def admin_exists(self):
        with self._db() as db:
            return db.execute("SELECT 1 FROM users WHERE role='admin'").fetchone() is not None

    def bootstrap_token(self):
        """Launcher-only operation. Never expose this method to an HTTP endpoint."""
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM users WHERE role='admin'").fetchone():
                return None
            db.execute("DELETE FROM invitations WHERE role='admin'")
            return self._new_invitation(db, "admin", "launcher", BOOTSTRAP_SECONDS)["token"]

    @staticmethod
    def _new_invitation(db, role, issuer, ttl):
        t = int(time.time())
        secret = _issue_token()
        invite_id = secrets.token_hex(12)
        db.execute("INSERT INTO invitations VALUES (?,?,?,?,?,?,?)",
                   (invite_id, _digest(secret), role, t+ttl, "open", issuer, t))
        return {"id": invite_id, "token": secret, "expires_at": _utc(t+ttl)}

    @staticmethod
    def _admin(db, user):
        if not user or not db.execute(
            "SELECT 1 FROM users WHERE id=? AND role='admin' AND disabled=0", (user["id"],)
        ).fetchone():
            raise AuthError(403, "需要工作台管理员权限。")

    def issue_invite(self, user):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._admin(db, user)
            return self._new_invitation(db, "member", user["id"], INVITE_SECONDS)

    def invites(self, user):
        t = int(time.time())
        with self._db() as db:
            self._admin(db, user)
            rows = db.execute("""SELECT id, expires, state, created FROM invitations
                                 WHERE role='member' ORDER BY created DESC, rowid DESC LIMIT 100""")
            return [{"id": r["id"], "state": "expired" if r["state"] == "open" and r["expires"] <= t
                     else r["state"], "expires_at": _utc(r["expires"]), "created_at": _utc(r["created"])}
                    for r in rows]

    def revoke_invite(self, user, invite_id):
        with self._db() as db:
            self._admin(db, user)
            res = db.execute("""UPDATE invitations SET state='revoked' WHERE id=?
                                AND role='member' AND state='open'""", (invite_id,))
            if res.rowcount != 1:
                raise AuthError(409, "该邀请不存在或已经失效。")

    def members(self, user):
        with self._db() as db:
            self._admin(db, user)
            rows = db.execute("""SELECT id,username,role,disabled FROM users
                                 WHERE role='member' ORDER BY name_key""")
            return [{**_user(r), "disabled": bool(r["disabled"]),
                     "status": "disabled" if r["disabled"] else "active"} for r in rows]

    def disable_member(self, user, member_id):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._admin(db, user)
            if not isinstance(member_id, str):
                raise AuthError(400, "请选择要停用的成员。")
            row = db.execute("SELECT role FROM users WHERE id=?", (member_id,)).fetchone()
            if not row:
                raise AuthError(404, "找不到该成员。")
            if row["role"] != "member" or member_id == user["id"]:
                raise AuthError(403, "此操作只能停用普通成员。")
            db.execute("UPDATE users SET disabled=1 WHERE id=?", (member_id,))
            db.execute("DELETE FROM sessions WHERE user_id=?", (member_id,))

    @staticmethod
    def _new_session(db, user_id):
        token = _issue_token()
        t = int(time.time())
        db.execute("DELETE FROM sessions WHERE expires <= ?", (t,))
        db.execute("INSERT INTO sessions VALUES (?,?,?)",
                   (_digest(token), user_id, t+SESSION_SECONDS))
        return token

    @staticmethod
    def _invite_role(db, digest, loopback):
        invitation = db.execute("""SELECT role FROM invitations WHERE digest=?
                                   AND state='open' AND expires>?""",
                                (digest, int(time.time()))).fetchone()
        if not invitation:
            raise AuthError(403, "邀请已使用、过期或被撤回。")
        if invitation["role"] == "admin" and not loopback:
            raise AuthError(403, "首个管理员账号须在工作台主机上创建。")
        return invitation["role"]

    def register(self, token, username, password, ip, loopback=False):
        self._take_attempt("register", ip, 24)
        digest = None
        if token is not None:
            if not _valid_token(token):
                raise AuthError(403, "邀请链接无效。可从登录页创建普通成员账号。")
            digest = _digest(token)
            with self._db() as db:
                self._invite_role(db, digest, loopback)
        name, key = _username(username)
        _valid_password(password, creating=True)
        salt = secrets.token_bytes(16)
        password_hash = _passhash(password, salt)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            role = self._invite_role(db, digest, loopback) if digest is not None else "member"
            user_id = "owner" if role == "admin" else secrets.token_hex(16)
            try:
                db.execute("""INSERT INTO users (id,username,name_key,role,salt,password_hash)
                              VALUES (?,?,?,?,?,?)""",
                           (user_id, name, key, role, salt, password_hash))
            except sqlite3.IntegrityError:
                raise AuthError(409, "账号名称已使用，请换一个名称。") from None
            if digest is not None:
                db.execute("UPDATE invitations SET state='used' WHERE digest=?", (digest,))
            return {"id": user_id, "username": name, "role": role}, self._new_session(db, user_id)

    def login(self, username, password, ip):
        self._take_attempt("login", ip, 24)
        _, key = _username(username)
        _valid_password(password, creating=False)
        with self._db() as db:
            row = db.execute("SELECT * FROM users WHERE name_key=?", (key,)).fetchone()
            # Keep the unknown-name path comparable in cost to a wrong password.
            actual = _passhash(password, row["salt"] if row else b"plan-studio-null")
            if not row or not hmac.compare_digest(actual, row["password_hash"]):
                raise AuthError(401, "账号或密码有误。")
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM users WHERE id=? AND disabled=0", (row["id"],)).fetchone():
                raise AuthError(403, "此账号已停用，请联系管理员。")
            return _user(row), self._new_session(db, row["id"])

    def session(self, cookie_header):
        token = _cookie_token(cookie_header)
        if token is None:
            return None
        with self._db() as db:
            row = db.execute("""SELECT users.id, users.username, users.role
                                FROM sessions JOIN users ON users.id = sessions.user_id
                                WHERE sessions.digest=? AND sessions.expires>? AND users.disabled=0""",
                             (_digest(token), int(time.time()))).fetchone()
            return _user(row) if row else None

    def logout(self, cookie_header):
        token = _cookie_token(cookie_header)
        if token:
            with self._db() as db:
                db.execute("DELETE FROM sessions WHERE digest=?", (_digest(token),))
