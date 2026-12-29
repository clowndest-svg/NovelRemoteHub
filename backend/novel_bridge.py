"""Unified Auth + Novel Hub Router for Desktop EXE & Standalone FastAPI."""
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Optional

import anyio
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import AliasChoices, BaseModel, Field

from backend.config import DATA_DIR, IS_CLOUD, NOVEL_DATA_DIR, NOVELS_DIR
from backend.db import (
    _AUTH_USERS_LOCK,
    _DB_LOCK,
    _ensure_default_admin,
    clear_scan_caches,
    delete_novel_chapter_safe,
    get_auth_state,
    get_conn,
    get_unified_user,
    get_user_novel_progress_map,
    is_session_revoked,
    list_novels_catalog,
    save_novel_reading_progress,
    seed_user_default_bookshelf,
    sync_auth_users_json,
    sync_novels_from_disk,
)
from backend.redis_mgr import redis_mgr

# Make NovelRemoteHub reusable modules importable in source run & cloud (/opt/novel_hub),
# but never hijack a PyInstaller frozen EXE with live external scripts on disk.
if not getattr(sys, "frozen", False):
    for _candidate_dir in (NOVEL_DATA_DIR, Path("/opt/novel_hub")):
        if _candidate_dir.exists() and str(_candidate_dir) not in sys.path:
            sys.path.insert(0, str(_candidate_dir))

import novel_manager  # type: ignore  # noqa: E402
from storage import atomic_json, atomic_write, safe_component, within  # type: ignore  # noqa: E402

router = APIRouter()
SESSION_SECONDS = 7 * 24 * 60 * 60
CLOUD_NOVEL_BASE = os.environ.get("CLOUD_NOVEL_URL", "https://scientificexploration.art/novel")

_TRUSTED_PROXIES = frozenset({"127.0.0.1", "::1", "172.17.0.1"})
_DEEPSEEK_DEFAULT_HOSTS = frozenset({"api.deepseek.com"})
_SECRET_CACHE_LOCK = threading.Lock()
_SECRET_CACHE: dict[str, tuple[int, int, str]] = {}
_REVOKED_JSON_LOCK = threading.Lock()

_CLOUD_PROXY_SUBPATH_RE = re.compile(
    r"^(?:status|engines|refresh_agents|active_tasks|task_status|auto_write_status|"
    r"dispatch_task|cancel_task|trigger_auto_write|request_sync|app_settings|"
    r"test_deepseek|fanqie_books|fanqie_publish_list|fanqie_publisher\.user\.js|novel_synopsis)"
    r"(?:/[A-Za-z0-9_.-]+)*$"
)


def _read_text_cached(path: Path) -> str:
    try:
        st = path.stat()
    except OSError:
        return ""
    key = str(path)
    with _SECRET_CACHE_LOCK:
        cached = _SECRET_CACHE.get(key)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]
    try:
        val = path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    with _SECRET_CACHE_LOCK:
        _SECRET_CACHE[key] = (st.st_mtime_ns, st.st_size, val)
    return val


def _auth_secret() -> str:
    shared_key = NOVEL_DATA_DIR / "auth_token"
    if shared_key.exists():
        value = _read_text_cached(shared_key)
        if value:
            return value
    if not IS_CLOUD:
        config = NOVEL_DATA_DIR / ".bridge-config.json"
        if config.exists():
            raw = _read_text_cached(config)
            if raw:
                try:
                    token = str(json.loads(raw).get("token") or "").strip()
                    if token:
                        return token
                except ValueError:
                    pass
    tf = DATA_DIR / "auth_token"
    try:
        with tf.open("x", encoding="utf-8") as stream:
            stream.write(secrets.token_urlsafe(48))
    except FileExistsError:
        pass
    return _read_text_cached(tf)


def _fallback_admin_password() -> str:
    env_pwd = os.environ.get("NOVEL_HUB_PASSWORD", "").strip()
    if env_pwd:
        return env_pwd
    for base in (NOVEL_DATA_DIR, DATA_DIR):
        pf = base / "access_password"
        if pf.exists():
            val = pf.read_text(encoding="utf-8").strip()
            if val:
                return val
    # A fresh installation must not share a published bootstrap password.
    initial = DATA_DIR / "access_password"
    password = secrets.token_urlsafe(24)
    try:
        fd = os.open(initial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        value = initial.read_text(encoding="utf-8").strip()
        if not value:
            raise RuntimeError("初始密码文件为空，请由管理员配置 NOVEL_HUB_PASSWORD")
        return value
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(password + "\n")
    return password


def hash_password(password: str, salt: Optional[str] = None) -> str:
    if salt is None:
        salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000).hex()
    return f"pbkdf2_sha256${salt}${h}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        if not stored_hash or not isinstance(stored_hash, str):
            return False
        algo, salt, h = stored_hash.split("$")
        if algo != "pbkdf2_sha256":
            return False
        computed = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000).hex()
        return hmac.compare_digest(h, computed)
    except Exception:
        return False


def _sync_auth_users_json() -> None:
    """Keep NOVEL_DATA_DIR/auth_users.json synchronized atomically without rolling back newer entries."""
    sync_auth_users_json()


def _sync_revoked_sessions_json(token_hash: str, expires_at: int) -> None:
    """Persist verified session revocation to NOVEL_DATA_DIR/revoked_sessions.json for companion NovelRemoteHub."""
    if not NOVEL_DATA_DIR.exists():
        return
    target = NOVEL_DATA_DIR / "revoked_sessions.json"
    now = int(time.time())
    with _REVOKED_JSON_LOCK:
        try:
            data: dict[str, Any] = {}
            if target.exists():
                try:
                    loaded = json.loads(target.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        data = loaded
                except Exception:
                    data = {}
            pruned = {
                k: v for k, v in data.items()
                if not isinstance(v, (int, float)) or int(v) == 0 or int(v) > now
            }
            pruned[token_hash] = int(expires_at)
            payload = json.dumps(pruned, ensure_ascii=False)
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=str(NOVEL_DATA_DIR), prefix=".revoked-", suffix=".tmp", delete=False
            ) as tmp:
                tmp_path = Path(tmp.name)
                tmp.write(payload)
            try:
                if os.name != "nt":
                    try:
                        os.chmod(tmp_path, 0o600)
                    except OSError:
                        pass
                os.replace(tmp_path, target)
            finally:
                tmp_path.unlink(missing_ok=True)
        except Exception:
            pass


def decode_session_username(value: str) -> str:
    if not value.startswith("~"):
        return value
    try:
        return base64.urlsafe_b64decode(value[1:] + "=" * (-len(value[1:]) % 4)).decode("utf-8")
    except ValueError:
        return ""


def issue_unified_session(username: str) -> dict[str, Any]:
    with closing(get_conn()) as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if not row and username == "admin":
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                _ensure_default_admin(conn)
            row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        version = int(row["session_version"] or 0) if row else 0
        role = "admin" if username == "admin" else "reader"

    expires_at = int(time.time()) + SESSION_SECONDS
    username_field = username if username.isascii() else "~" + base64.urlsafe_b64encode(username.encode()).decode().rstrip("=")
    payload = f"session.{expires_at}.{username_field}.v{version}~{secrets.token_urlsafe(24)}"
    secret = _auth_secret()
    sig = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return {
        "ok": True,
        "token": f"{payload}.{sig}",
        "username": username,
        "role": role,
        "expires_at": expires_at,
        "expires_in": SESSION_SECONDS,
    }


def _verify_session_signature(token: str, secret: str) -> Optional[tuple[str, Optional[str], int]]:
    """Verify session token structure, expiry, and HMAC signature; return (username, nonce, exp) or None."""
    if not secret or not isinstance(token, str) or not token or len(token) > 1024:
        return None
    parts = token.split(".")
    if len(parts) not in (4, 5) or parts[0] != "session":
        return None
    try:
        exp = int(parts[1])
    except ValueError:
        return None
    if exp <= time.time():
        return None
    payload = ".".join(parts[:-1])
    expected = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(parts[-1].encode(), expected.encode()):
        return None
    username = "admin" if len(parts) == 4 else decode_session_username(parts[2])
    if not username:
        return None
    nonce = None if len(parts) == 4 else parts[3]
    return username, nonce, exp


def validate_token_for_local(token: str) -> tuple[bool, str, str]:
    secret = _auth_secret()
    if not secret or not isinstance(token, str) or not token or len(token) > 1024:
        return False, "", "reader"
    if hmac.compare_digest(token.encode(), secret.encode()):
        return True, "admin", "admin"
    verified = _verify_session_signature(token, secret)
    if verified is None:
        return False, "", "reader"
    username, nonce, _ = verified
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    user, revoked = get_auth_state(username, token_hash)
    if not user or revoked:
        return False, "", "reader"
    ver = 0
    if nonce and re.match(r"^v\d+~", nonce):
        ver = int(nonce[1:].split("~", 1)[0])
    if ver != int(user.get("session_version", 0) or 0):
        return False, "", "reader"
    return True, username, "admin" if username == "admin" else user.get("role", "reader")


def ensure_local_admin_password_initialized() -> None:
    updated = False
    with _AUTH_USERS_LOCK:
        with closing(get_conn()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            _ensure_default_admin(conn)
            admin = conn.execute("SELECT * FROM users WHERE username = 'admin'").fetchone()
            if admin and not admin["password_hash"]:
                pwd = _fallback_admin_password()
                conn.execute(
                    "UPDATE users SET password_hash = ? WHERE username = 'admin'",
                    (hash_password(pwd),),
                )
                updated = True
        if updated:
            sync_auth_users_json()


class LoginReq(BaseModel):
    username: str = "admin"
    password: str = ""


class ChangePasswordReq(BaseModel):
    old_password: str = ""
    new_password: str = ""


class RegisterUserReq(BaseModel):
    username: str
    password: str


class CreateBookReq(BaseModel):
    title: str
    author: str = "作者"
    genre: str = "科幻修真 / 网文"
    novel_type: str = "million_long"
    description: str = ""


class SaveChapterReq(BaseModel):
    book: str
    file: str
    content: str
    volume: str = "第一卷"


class SaveSettingReq(BaseModel):
    book: str
    file: str
    content: str


class TomatoFixReq(BaseModel):
    book: str = ""
    file: str = ""
    content: str = ""
    wrong_word: Optional[str] = None
    correct_word: Optional[str] = None
    save: bool = False


def require_admin(request: Request) -> None:
    if getattr(request.state, "username", "") != "admin":
        raise HTTPException(status_code=403, detail="权限不足：仅管理员 admin 可使用创作与管理功能，当前账号仅限阅读")


def _client_ip(request: Request) -> str:
    peer = request.client.host if request.client else ""
    if peer in _TRUSTED_PROXIES:
        xff = request.headers.get("X-Forwarded-For", "").strip()
        if xff:
            first = xff.split(",", 1)[0].strip()
            if first:
                return first
        xri = request.headers.get("X-Real-IP", "").strip()
        if xri:
            return xri
    return peer or "unknown"


def _set_session_cookies(resp: Response, token: str) -> None:
    sid = hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]
    resp.set_cookie("novel_token", token, path="/", max_age=SESSION_SECONDS, samesite="lax", secure=IS_CLOUD, httponly=False)
    resp.set_cookie("tmg_sid", sid, path="/", max_age=SESSION_SECONDS, samesite="lax", secure=IS_CLOUD, httponly=False)
    resp.delete_cookie("tmg_logged_out", path="/", samesite="lax", secure=IS_CLOUD)


def _clear_session_cookies(resp: Response) -> None:
    resp.delete_cookie("novel_token", path="/", samesite="lax", secure=IS_CLOUD)
    resp.delete_cookie("tmg_sid", path="/", samesite="lax", secure=IS_CLOUD)
    resp.set_cookie("tmg_logged_out", "1", path="/", max_age=SESSION_SECONDS, samesite="lax", secure=IS_CLOUD)


@router.post("/auth/login")
def api_auth_login(req: LoginReq, request: Request) -> Response:
    ensure_local_admin_password_initialized()
    username = (req.username or "admin").strip() or "admin"
    pwd = req.password or ""
    ip = _client_ip(request)

    user_rl_key = f"tangmange:rl:login:u:{ip}:{username.lower()}"
    ip_rl_key = f"tangmange:rl:login:ip:{ip}"
    u_cnt, u_ttl = redis_mgr.rate_limit_get(user_rl_key)
    ip_cnt, ip_ttl = redis_mgr.rate_limit_get(ip_rl_key)
    if u_cnt >= 5 or ip_cnt >= 20:
        retry_after = max(1, u_ttl if u_cnt >= 5 else ip_ttl)
        return JSONResponse(
            status_code=429,
            content={"ok": False, "error": "登录失败次数过多，请稍后再试"},
            headers={"Retry-After": str(retry_after)},
        )

    user = get_unified_user(username)

    authenticated = False
    if user and user.get("password_hash") and verify_password(pwd, user["password_hash"]):
        authenticated = True
    elif username == "admin" and (not user or user.get("updated_at") is None):
        fallback = _fallback_admin_password()
        if hmac.compare_digest(pwd.encode(), fallback.encode()):
            authenticated = True

    if not authenticated:
        redis_mgr.rate_limit_hit(user_rl_key, 60)
        redis_mgr.rate_limit_hit(ip_rl_key, 60)
        return JSONResponse(status_code=401, content={"ok": False, "error": "账号或密码错误"})

    session = issue_unified_session(username)
    resp = JSONResponse(content=session)
    _set_session_cookies(resp, session["token"])
    return resp


@router.post("/auth/logout")
def api_auth_logout(request: Request) -> Response:
    token = request.headers.get("X-Novel-Token", "").strip() or request.cookies.get("novel_token", "").strip()
    if token and token.startswith("session."):
        verified = _verify_session_signature(token, _auth_secret())
        if verified is not None:
            uname, _nonce, exp = verified
            thash = hashlib.sha256(token.encode()).hexdigest()
            now = time.time()
            try:
                with closing(get_conn()) as conn, conn:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute("DELETE FROM revoked_sessions WHERE expires_at > 0 AND expires_at <= ?", (int(now),))
                    conn.execute(
                        "INSERT OR REPLACE INTO revoked_sessions(token_hash, username, expires_at, revoked_at) VALUES (?, ?, ?, ?)",
                        (thash, uname, exp, now),
                    )
                _sync_revoked_sessions_json(thash, exp)
            except Exception:
                pass
    resp = JSONResponse(content={"ok": True, "message": "已安全退出登录"})
    _clear_session_cookies(resp)
    return resp


@router.post("/auth/change_password")
def api_auth_change_password(req: ChangePasswordReq, request: Request) -> dict[str, Any]:
    ensure_local_admin_password_initialized()
    uname = getattr(request.state, "username", "admin")
    if not req.new_password or len(req.new_password) < 8:
        raise HTTPException(status_code=400, detail="新密码至少需要 8 位字符")
    user = get_unified_user(uname)
    if not user:
        raise HTTPException(status_code=404, detail="当前账号不存在")

    ok_old = bool(user.get("password_hash") and verify_password(req.old_password, user["password_hash"]))
    if not ok_old and uname == "admin" and user.get("updated_at") is None:
        ok_old = hmac.compare_digest(req.old_password.encode(), _fallback_admin_password().encode())
    if not ok_old:
        raise HTTPException(status_code=400, detail="原密码不正确")

    with _AUTH_USERS_LOCK:
        with closing(get_conn()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            cur_row = conn.execute("SELECT session_version FROM users WHERE username = ?", (uname,)).fetchone()
            new_ver = int(cur_row["session_version"] or 0) + 1 if cur_row else 1
            conn.execute(
                "UPDATE users SET password_hash = ?, updated_at = ?, session_version = ? WHERE username = ?",
                (hash_password(req.new_password), time.time(), new_ver, uname),
            )
        sync_auth_users_json()
    return {"ok": True, "message": "密码已修改，请使用新密码重新登录"}


@router.post("/auth/register")
def api_auth_public_register(req: RegisterUserReq, request: Request) -> Response:
    ip = _client_ip(request)
    reg_cnt, reg_ttl = redis_mgr.rate_limit_hit(f"tangmange:rl:register:ip:{ip}", 600)
    if reg_cnt > 10:
        return JSONResponse(
            status_code=429,
            content={"ok": False, "detail": "注册请求过于频繁，请稍后再试"},
            headers={"Retry-After": str(max(1, reg_ttl))},
        )

    uname = (req.username or "").strip()
    if len(uname) < 2 or len(uname) > 32 or not re.match(r"^[a-zA-Z0-9_\u4e00-\u9fa5]+$", uname):
        raise HTTPException(status_code=400, detail="用户名需为 2-32 位中文、字母、数字或下划线")
    if uname.lower() == "admin":
        raise HTTPException(status_code=400, detail="保留用户名不可注册")
    if not req.password or len(req.password) < 8:
        raise HTTPException(status_code=400, detail="密码至少需要 8 位字符")

    now = time.time()
    with _AUTH_USERS_LOCK:
        with closing(get_conn()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                """
                INSERT INTO users(username, password_hash, role, session_version, created_by, created_at, updated_at)
                VALUES (?, ?, 'reader', 0, 'self_register', ?, ?)
                ON CONFLICT(username) DO NOTHING
                """,
                (uname, hash_password(req.password), now, now),
            )
            if cursor.rowcount != 1:
                raise HTTPException(status_code=409, detail="账号已存在，请直接登录或更换用户名")
        sync_auth_users_json()
    seed_user_default_bookshelf(uname)
    session = issue_unified_session(uname)
    resp = JSONResponse(content=session)
    _set_session_cookies(resp, session["token"])
    return resp


@router.post("/auth/register_user")
def api_auth_register(req: RegisterUserReq, request: Request) -> dict[str, Any]:
    require_admin(request)
    actor = getattr(request.state, "username", "admin")
    uname = req.username.strip()
    if len(uname) < 2 or len(uname) > 32 or not re.match(r"^[a-zA-Z0-9_\u4e00-\u9fa5]+$", uname):
        raise HTTPException(status_code=400, detail="用户名需为 2-32 位中文、字母、数字或下划线")
    if uname.lower() == "admin":
        raise HTTPException(status_code=400, detail="保留用户名不可注册")
    if len(req.password) < 8:
        raise HTTPException(status_code=400, detail="密码至少需要 8 位字符")

    now = time.time()
    with _AUTH_USERS_LOCK:
        with closing(get_conn()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                """
                INSERT INTO users(username, password_hash, role, session_version, created_by, created_at, updated_at)
                VALUES (?, ?, 'reader', 0, ?, ?, ?)
                ON CONFLICT(username) DO NOTHING
                """,
                (uname, hash_password(req.password), actor, now, now),
            )
            if cursor.rowcount != 1:
                raise HTTPException(status_code=400, detail=f"账号「{uname}」已存在")
        sync_auth_users_json()
    seed_user_default_bookshelf(uname)
    return {"ok": True, "user": {"username": uname, "role": "reader"}}


@router.get("/auth/users")
def api_auth_users(request: Request) -> dict[str, Any]:
    require_admin(request)
    with closing(get_conn()) as conn:
        rows = conn.execute("SELECT username, role, created_at FROM users ORDER BY created_at ASC").fetchall()
        return {"ok": True, "users": [dict(r) for r in rows]}


# ---- Unified Novel Hub Endpoints (Local EXE uses D:\小说 + unified_hub.db directly) ----


@router.get("/novel/books")
def api_novel_books(request: Request) -> dict[str, Any]:
    uname = getattr(request.state, "username", "admin")
    books = novel_manager.list_books(str(NOVELS_DIR))
    catalog = {n["book_id"]: n for n in list_novels_catalog(uname)}
    for b in books:
        bid = b.get("id") or b.get("title")
        if bid in catalog:
            b["linked_comics"] = catalog[bid].get("linked_comics", [])
            b["in_bookshelf"] = catalog[bid].get("in_bookshelf", True)
            b["last_read_chapter"] = catalog[bid].get("last_read_chapter", "")
            b["last_read_percent"] = catalog[bid].get("last_read_percent", 0)
            b["last_char_offset"] = catalog[bid].get("last_char_offset", 0)
            b["last_scroll_ratio"] = catalog[bid].get("last_scroll_ratio", 0.0)
            b["chapter_progress_map"] = catalog[bid].get("chapter_progress_map", {})
            b["chapter_comic_map"] = catalog[bid].get("chapter_comic_map", {})
        else:
            b["linked_comics"] = []
            b["in_bookshelf"] = True
            b["last_read_chapter"] = ""
            b["last_read_percent"] = 0
            b["last_char_offset"] = 0
            b["last_scroll_ratio"] = 0.0
            b["chapter_progress_map"] = {}
            b["chapter_comic_map"] = {}
    return {"ok": True, "books": books}


@router.post("/novel/books/create")
def api_novel_create_book(req: CreateBookReq, request: Request) -> dict[str, Any]:
    require_admin(request)
    try:
        title = safe_component(req.title.strip())
        bdir = within(str(NOVELS_DIR), title)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if os.path.exists(bdir):
        raise HTTPException(status_code=400, detail=f"作品《{title}》已存在")
    os.makedirs(within(bdir, "00_设定集"), exist_ok=True)
    os.makedirs(within(bdir, "01_正文", "第一卷"), exist_ok=True)
    meta = {
        "title": title,
        "author": req.author.strip() or "作者",
        "genre": req.genre.strip() or "科幻修真 / 网文",
        "novel_type": req.novel_type.strip() or "million_long",
        "description": req.description.strip(),
    }
    atomic_json(within(bdir, "00_设定集", "book.json"), meta)
    atomic_write(
        within(bdir, "00_设定集", "01_核心设定.md"),
        f"# 《{title}》世界观与大纲设定\n\n- 题材：{meta['genre']}\n- 简介：{meta['description'] or '待补充'}\n",
    )
    with _DB_LOCK, closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM deleted_tombstones WHERE entity_type = 'novel' AND entity_id = ?", (title,))
    sync_novels_from_disk(force=True)
    return {"ok": True, "book_id": title, "meta": meta}


def _novel_book_path(book: str) -> tuple[str, str]:
    try:
        return novel_manager.get_book_path(book, str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="本端暂无该小说的正文") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _safe_name(name: str) -> str:
    try:
        return safe_component(name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/novel/chapters")
def api_novel_chapters(book: str, request: Request) -> dict[str, Any]:
    bpath, btitle = _novel_book_path(book)
    files = novel_manager.chapter_files(bpath)
    uname = getattr(request.state, "username", "admin")
    cat = {n["book_id"]: n for n in list_novels_catalog(uname)}.get(book, {})
    comic_map = cat.get("chapter_comic_map", {})
    prog_info = get_user_novel_progress_map(uname, book)
    prog_map = prog_info.get("chapters", {})
    last_read_file = prog_info.get("last_read_chapter") or cat.get("last_read_chapter", "")
    volumes_map: dict[str, list[dict[str, Any]]] = {}
    flat: list[dict[str, Any]] = []
    seen: set[str] = set()
    for fpath in files:
        p = Path(fpath)
        if p.name in seen:
            continue
        seen.add(p.name)
        vol = p.parent.name if p.parent.name != "01_正文" else "第一卷"
        try:
            chars = len(p.read_text(encoding="utf-8", errors="ignore").strip())
        except Exception:
            chars = 0
        title = p.stem.replace("_", " ")
        cp = prog_map.get(p.name) or {}
        item = {
            "filename": p.name,
            "title": title,
            "volume": vol,
            "char_count": chars,
            "read_percent": int(cp.get("read_percent") or 0),
            "char_offset": int(cp.get("char_offset") or 0),
            "scroll_ratio": float(cp.get("scroll_ratio") or 0.0),
            "is_last_read": bool(last_read_file and last_read_file == p.name),
            "comic_map": comic_map.get(p.name) or comic_map.get(p.stem) or None,
        }
        flat.append(item)
        volumes_map.setdefault(vol, []).append(item)
    volumes = [{"volume": k, "chapters": v} for k, v in volumes_map.items()]
    return {
        "ok": True,
        "book_title": btitle,
        "chapters": flat,
        "volumes": volumes,
        "last_read_chapter": last_read_file,
        "last_read_percent": int(prog_info.get("last_read_percent") or 0),
        "last_char_offset": int(prog_info.get("last_char_offset") or 0),
        "last_scroll_ratio": float(prog_info.get("last_scroll_ratio") or 0.0),
        "chapter_progress_map": prog_map,
    }


class NovelProgressReq(BaseModel):
    book_id: str = Field(min_length=1, validation_alias=AliasChoices("book_id", "book"))
    chapter_file: str = Field(min_length=1, validation_alias=AliasChoices("chapter_file", "file"))
    read_percent: int = Field(default=0, ge=0, le=100)
    char_offset: int = Field(default=0, ge=0, le=2147483647)
    scroll_ratio: float = Field(default=0, ge=0, le=1)


@router.post("/novel/progress")
@router.post("/novels/progress")
def api_novel_progress(payload: NovelProgressReq, request: Request) -> dict[str, Any]:
    if not save_novel_reading_progress(
        payload.book_id,
        payload.chapter_file,
        read_percent=payload.read_percent,
        char_offset=payload.char_offset,
        scroll_ratio=payload.scroll_ratio,
        username=request.state.username,
    ):
        raise HTTPException(status_code=404, detail="章节不存在")
    return {"ok": True}


@router.get("/novel/chapter")
def api_novel_chapter(book: str, file: str, request: Request) -> dict[str, Any]:
    fname = _safe_name(file)
    try:
        content = novel_manager.read_chapter(book, fname, str(NOVELS_DIR))
    except FileNotFoundError:
        bpath, _ = _novel_book_path(book)
        matches = [p for p in novel_manager.chapter_files(bpath) if Path(p).name == fname]
        if not matches:
            raise HTTPException(status_code=404, detail=f"未找到章节：{fname}")
        content = Path(matches[0]).read_text(encoding="utf-8", errors="ignore")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    cleaned = novel_manager.clean_for_tomato(content, fname)
    audit = novel_manager.audit_for_tomato(cleaned) if request.state.username == "admin" else None
    return {"ok": True, "filename": fname, "title": cleaned["title"], "content": content, "audit": audit}


@router.post("/novel/save_chapter")
def api_novel_save_chapter(req: SaveChapterReq, request: Request) -> dict[str, Any]:
    require_admin(request)
    fname = _safe_name(req.file)
    vol = _safe_name((req.volume or "第一卷").strip() or "第一卷")
    bpath, _ = _novel_book_path(req.book)
    candidates = [p for p in novel_manager.chapter_files(bpath) if os.path.basename(p) == fname]
    try:
        target = candidates[0] if candidates else within(bpath, "01_正文", vol, fname)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    os.makedirs(os.path.dirname(target), exist_ok=True)
    atomic_write(target, req.content)
    with _DB_LOCK, closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "DELETE FROM deleted_tombstones WHERE entity_type = 'novel_chapter' AND entity_id = ?",
            (f"{Path(bpath).name}::{fname}",),
        )
    sync_novels_from_disk(force=True)
    cleaned = novel_manager.clean_for_tomato(req.content, fname)
    audit = novel_manager.audit_for_tomato(cleaned)
    return {"ok": True, "filename": fname, "audit": audit}


@router.get("/novel/settings")
def api_novel_settings(book: str, request: Request) -> dict[str, Any]:
    require_admin(request)
    bpath, _ = _novel_book_path(book)
    sdir = Path(bpath) / "00_设定集"
    docs = []
    if sdir.exists():
        for f in sorted(sdir.glob("*.md")):
            docs.append({"filename": f.name, "title": f.stem, "size": f.stat().st_size})
    return {"ok": True, "settings": docs}


@router.get("/novel/setting")
def api_novel_setting(book: str, file: str, request: Request) -> dict[str, Any]:
    require_admin(request)
    fname = _safe_name(file)
    bpath, _ = _novel_book_path(book)
    try:
        target = Path(within(bpath, "00_设定集", fname))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not target.exists():
        raise HTTPException(status_code=404, detail="设定文档不存在")
    return {"ok": True, "filename": fname, "content": target.read_text(encoding="utf-8", errors="ignore")}


@router.post("/novel/save_setting")
def api_novel_save_setting(req: SaveSettingReq, request: Request) -> dict[str, Any]:
    require_admin(request)
    fname = _safe_name(req.file)
    bpath, _ = _novel_book_path(req.book)
    try:
        target = within(bpath, "00_设定集", fname)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    os.makedirs(os.path.dirname(target), exist_ok=True)
    atomic_write(target, req.content)
    return {"ok": True, "filename": fname}


@router.get("/novel/tomato_clean")
def api_novel_tomato_clean(book: str, file: str, request: Request) -> dict[str, Any]:
    require_admin(request)
    fname = _safe_name(file)
    try:
        raw = novel_manager.read_chapter(book, fname, str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"未找到章节：{fname}") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    cleaned = novel_manager.clean_for_tomato(raw, fname)
    audit = novel_manager.audit_for_tomato(cleaned)
    return {"ok": True, "filename": fname, **cleaned, "audit": audit}


@router.post("/novel/tomato_autofix")
def api_novel_tomato_autofix(req: TomatoFixReq, request: Request) -> dict[str, Any]:
    require_admin(request)
    raw = req.content
    if not raw and req.book and req.file:
        fname = _safe_name(req.file)
        try:
            raw = novel_manager.read_chapter(req.book, fname, str(NOVELS_DIR))
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail=f"未找到章节：{fname}") from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    cleaned = novel_manager.clean_for_tomato(raw, req.file)
    if req.wrong_word:
        fixed = cleaned["content"].replace(req.wrong_word, req.correct_word or "")
        replaced = cleaned["content"].count(req.wrong_word)
    else:
        res = novel_manager.auto_fix_tomato_content(cleaned["content"])
        fixed = res["fixed_content"]
        replaced = res["replaced_count"]
    new_cleaned = novel_manager.clean_for_tomato(fixed, req.file)
    audit = novel_manager.audit_for_tomato(new_cleaned)
    if req.save and req.book and req.file:
        api_novel_save_chapter(SaveChapterReq(book=req.book, file=req.file, content=fixed), request)
    return {"ok": True, "replaced_count": replaced, **new_cleaned, "audit": audit}


@router.get("/novel/cover")
def api_novel_cover(book: str) -> Response:
    try:
        bpath, btitle = novel_manager.get_book_path(book, str(NOVELS_DIR))
    except FileNotFoundError:
        with closing(get_conn()) as conn:
            row = conn.execute("SELECT title FROM novels WHERE book_id=?", (book,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="未找到小说") from None
        btitle = row["title"] or book
    else:
        sdir = Path(bpath) / "00_设定集"
        for ext in ("png", "webp", "jpg", "jpeg"):
            cand = sdir / f"cover.{ext}"
            try:
                content = cand.read_bytes()
            except FileNotFoundError:
                continue
            if len(content) > 200:
                mime = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext}"
                return Response(content=content, media_type=mime)
    # Dark obsidian + Tang-gold SVG cover matching unified platform aesthetic
    clean_t = escape(re.sub(r"^[《【\s]+|[》】\s]+$", "", btitle)[:18])
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 360 480">
  <defs>
    <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#211810"/><stop offset="100%" stop-color="#0e0b09"/>
    </linearGradient>
  </defs>
  <rect width="360" height="480" fill="url(#g)"/>
  <rect x="16" y="16" width="328" height="448" rx="14" fill="none" stroke="#d8b16e" stroke-opacity="0.45" stroke-width="2"/>
  <circle cx="180" cy="200" r="88" fill="none" stroke="#d8b16e" stroke-opacity="0.22" stroke-width="1.5" stroke-dasharray="6 4"/>
  <text x="180" y="210" font-size="22" font-weight="800" fill="#f6e6c2" text-anchor="middle" font-family="serif">{clean_t}</text>
  <text x="180" y="405" font-size="11" fill="#b89f78" text-anchor="middle" letter-spacing="3">TANGMANGE × NOVEL HUB</text>
</svg>"""
    return Response(content=svg.encode("utf-8"), media_type="image/svg+xml")


@router.get("/novel/app_settings")
def api_novel_get_app_settings(request: Request) -> dict[str, Any]:
    require_admin(request)
    cfg_dir = str(NOVEL_DATA_DIR if NOVEL_DATA_DIR.exists() else DATA_DIR)
    settings = novel_manager.get_user_settings(cfg_dir)
    masked = {**settings, "deepseek_api_key": "********" if settings.get("deepseek_api_key") else ""}
    return {"ok": True, "settings": masked}


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "禁止重定向至其他地址", headers, fp)


def _is_public_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return bool(
        addr.is_global
        and not addr.is_private
        and not addr.is_loopback
        and not addr.is_link_local
        and not addr.is_multicast
        and not addr.is_reserved
        and not addr.is_unspecified
    )


def _normalize_base_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    path = parsed.path.rstrip("/")
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{path}"


def _deepseek_allowed_hosts() -> set[str]:
    allowed_hosts = set(_DEEPSEEK_DEFAULT_HOSTS)
    extra = os.environ.get("DEEPSEEK_ALLOWED_HOSTS", "")
    for item in extra.split(","):
        item = item.strip().lower()
        if item:
            allowed_hosts.add(item)
    return allowed_hosts


def _validate_deepseek_base_url(
    raw_url: str,
    *,
    saved_base_url: str = "",
    using_saved_key: bool = False,
    resolve_dns: bool = True,
    skip_dns_for_allowed: bool = False,
) -> str:
    candidate = (raw_url or saved_base_url or "https://api.deepseek.com").strip().rstrip("/")
    parsed = urllib.parse.urlparse(candidate)
    if parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise HTTPException(status_code=400, detail="DeepSeek 服务地址必须为合法的 HTTPS URL")
    host = parsed.hostname.lower()
    allowed_hosts = _deepseek_allowed_hosts()

    if using_saved_key:
        norm_cand = _normalize_base_url(candidate)
        norm_saved = _normalize_base_url(saved_base_url) if saved_base_url.strip() else ""
        if host not in allowed_hosts and (not norm_saved or norm_cand != norm_saved):
            raise HTTPException(status_code=400, detail="使用已保存密钥时禁止将请求发送至未授权服务地址")

    # Reject literal private/internal IPs and localhost before any DNS call
    if host in ("localhost",) or host.endswith(".local") or host.endswith(".internal"):
        raise HTTPException(status_code=400, detail="禁止向内网或本机地址发起探测请求")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        is_ip_literal = False
    else:
        is_ip_literal = True
        if not _is_public_ip(host):
            raise HTTPException(status_code=400, detail="禁止向私网、回环或链路本地 IP 发起探测请求")

    if resolve_dns and not is_ip_literal and not (skip_dns_for_allowed and host in allowed_hosts):
        port = parsed.port or 443
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise HTTPException(status_code=400, detail="无法解析服务地址域名") from exc
        if not infos:
            raise HTTPException(status_code=400, detail="无法解析服务地址域名")
        for info in infos:
            ip_str = info[4][0]
            if not _is_public_ip(ip_str):
                raise HTTPException(status_code=400, detail="服务地址解析到内网或保留 IP，已拦截")

    return candidate


@router.post("/novel/app_settings")
def api_novel_save_app_settings(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    require_admin(request)
    cfg_dir = str(NOVEL_DATA_DIR if NOVEL_DATA_DIR.exists() else DATA_DIR)
    current = novel_manager.get_user_settings(cfg_dir)
    if "deepseek_base_url" in payload and str(payload.get("deepseek_base_url") or "").strip():
        new_base_raw = str(payload["deepseek_base_url"]).strip()
        old_key = str(current.get("deepseek_api_key") or "").strip()
        old_base = str(current.get("deepseek_base_url") or "").strip()
        incoming_key = payload.get("deepseek_api_key")
        supplied_new_key = bool(
            isinstance(incoming_key, str) and incoming_key.strip() and incoming_key.strip() != "********"
        )
        # Prevent two-step saved-key exfiltration: changing to a non-allowlisted custom base_url
        # while reusing a saved API key requires re-entering the full API key.
        parsed_new = urllib.parse.urlparse(new_base_raw)
        new_host = (parsed_new.hostname or "").lower()
        norm_new = _normalize_base_url(new_base_raw) if parsed_new.scheme and parsed_new.netloc else ""
        norm_old = _normalize_base_url(old_base) if old_base else ""
        if (
            old_key
            and not supplied_new_key
            and new_host not in _deepseek_allowed_hosts()
            and (not norm_old or norm_new != norm_old)
        ):
            raise HTTPException(status_code=400, detail="更改自定义服务地址时必须重新输入完整的 API Key")
        _validate_deepseek_base_url(
            new_base_raw,
            saved_base_url=old_base,
            using_saved_key=False,
            resolve_dns=True,
            skip_dns_for_allowed=True,
        )
    merged = {**current, **payload}
    if payload.get("deepseek_api_key") == "********":
        merged["deepseek_api_key"] = current.get("deepseek_api_key", "")
    saved = novel_manager.save_user_settings(merged, cfg_dir)
    masked = {**saved, "deepseek_api_key": "********" if saved.get("deepseek_api_key") else ""}
    return {"ok": True, "settings": masked}


@router.post("/novel/test_deepseek")
def api_novel_test_deepseek(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    require_admin(request)
    cfg_dir = str(NOVEL_DATA_DIR if NOVEL_DATA_DIR.exists() else DATA_DIR)
    saved_settings = novel_manager.get_user_settings(cfg_dir)
    api_key = str(payload.get("api_key") or "").strip()
    using_saved_key = bool(payload.get("use_saved_key") or api_key == "********" or not api_key)
    if using_saved_key:
        api_key = str(saved_settings.get("deepseek_api_key") or "").strip()
    if not api_key:
        return {"ok": False, "message": "API Key 不能为空"}
    saved_base = str(saved_settings.get("deepseek_base_url") or "").strip()
    raw_base = str(payload.get("base_url") or "").strip()
    validated_base = _validate_deepseek_base_url(raw_base, saved_base_url=saved_base, using_saved_key=using_saved_key)

    req = urllib.request.Request(
        f"{validated_base}/user/balance",
        headers={"Authorization": "Bearer " + api_key},
    )
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        _NoRedirectHandler(),
    )
    try:
        with opener.open(req, timeout=12) as response:
            result = json.load(response)
        balances = result.get("balance_infos", [])
        detail = "；".join(f"{item.get('currency', '')} {item.get('total_balance', '0')}" for item in balances)
        available = result.get("is_available") is True
        msg = ("DeepSeek 认证成功，账户正常可用" if available else "DeepSeek 认证成功，账户余额不足") + (
            "，总余额 " + detail if detail else ""
        )
        return {"ok": available, "message": msg}
    except urllib.error.HTTPError as error:
        with error:
            return {"ok": False, "message": f"余额查询失败，HTTP {error.code}，请检查密钥与服务地址"}
    except (OSError, ValueError):
        return {"ok": False, "message": "余额查询失败，请检查网络与服务地址"}


@router.post("/novel/book_meta")
def api_novel_book_meta(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    require_admin(request)
    book_id = payload.get("book_id")
    if not book_id:
        raise HTTPException(status_code=400, detail="缺少作品编号")
    meta_update = {}
    for k in ("title", "genre", "description", "author", "tags", "novel_type", "scale_type"):
        if k in payload:
            meta_update[k] = payload[k]
    try:
        save_res = novel_manager.save_book_meta(book_id, meta_update, str(NOVELS_DIR), rename=False)
        target_id = save_res.get("book_id", book_id)
        if payload.get("cover_base64"):
            novel_manager.save_book_cover(target_id, payload["cover_base64"], root_dir=str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"未找到作品：{book_id}") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    sync_novels_from_disk(force=True)
    return {"ok": True, "book_id": target_id, "meta": save_res.get("meta", {})}


@router.post("/novel/delete_book")
def api_novel_delete_book(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    require_admin(request)
    raw_book_id = str(payload.get("book_id") or "").strip()
    confirm_title = str(payload.get("confirm_title") or "").strip()
    if not raw_book_id:
        raise HTTPException(status_code=400, detail="缺少作品编号")
    book_id = _safe_name(raw_book_id)
    try:
        exact_dir = within(str(NOVELS_DIR), book_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not os.path.isdir(exact_dir):
        raise HTTPException(status_code=404, detail=f"未找到精确匹配的作品：{book_id}")

    meta = novel_manager.read_book_meta(exact_dir, book_id)
    btitle = str(meta.get("title") or book_id)
    clean_confirm = re.sub(r"^[《【\s]+|[》】\s]+$", "", confirm_title)
    clean_btitle = re.sub(r"^[《【\s]+|[》】\s]+$", "", btitle)
    clean_id = re.sub(r"^[《【\s]+|[》】\s]+$", "", book_id)
    if not clean_confirm or (clean_confirm != clean_btitle and clean_confirm != clean_id):
        raise HTTPException(status_code=400, detail=f"确认失败：请输入完整书名「{btitle}」")
    del_res = novel_manager.delete_book_safe(book_id, str(NOVELS_DIR))
    with _DB_LOCK, closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM novels WHERE book_id = ?", (book_id,))
        conn.execute(
            "INSERT OR REPLACE INTO deleted_tombstones(entity_type, entity_id, deleted_at) VALUES ('novel', ?, ?)",
            (book_id, time.time()),
        )
    clear_scan_caches()
    redis_mgr.delete_prefix("tangmange:series:all")
    return {"ok": True, "result": del_res, "message": f"作品《{btitle}》已安全移入回收站"}


@router.post("/novel/delete_chapter")
def api_novel_delete_chapter(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    require_admin(request)
    book_id = str(payload.get("book_id") or payload.get("book") or "").strip()
    fname = _safe_name(str(payload.get("file") or ""))
    if not book_id or not fname:
        raise HTTPException(status_code=400, detail="缺少作品编号或章节文件名")
    try:
        res = delete_novel_chapter_safe(book_id, fname)
        sync_novels_from_disk(force=True)
        return res
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/novel/export_tomato_zip")
def api_novel_export_tomato_zip(book: str, request: Request) -> Response:
    require_admin(request)
    try:
        zip_bytes, zip_name = novel_manager.export_tomato_zip(book, str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到小说") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    encoded = urllib.parse.quote(zip_name)
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{encoded}"; filename*=UTF-8\'\'{encoded}'},
    )


@router.get("/novel/chapter_extras")
def api_novel_chapter_extras(book: str, file: str) -> dict[str, Any]:
    fname = _safe_name(file)
    try:
        return {"ok": True, **novel_manager.get_chapter_extras(book, fname, str(NOVELS_DIR))}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到小说或章节") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/novel/save_chapter_notes")
def api_novel_save_chapter_notes(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    require_admin(request)
    book = payload.get("book") or ""
    fname = _safe_name(payload.get("file") or "")
    bpath, _ = _novel_book_path(book)
    try:
        extras = novel_manager.get_chapter_extras(book, fname, str(NOVELS_DIR))
        directory = within(bpath, "02_插图", extras["chap_dir"])
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到小说或章节") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    meta = dict(extras.get("meta") or {})
    note = str(payload.get("author_note") or "")
    comments = payload.get("chapter_comments") or []
    meta.update(chapter_filename=fname, chapter_code=extras["chap_dir"], author_note=note, chapter_comments=comments)
    atomic_write(os.path.join(directory, "作者有话说.md"), note)
    atomic_write(os.path.join(directory, "章节评论.md"), "\n\n".join(str(c) for c in comments))
    atomic_json(os.path.join(directory, "meta.json"), meta)
    return {"ok": True, "meta": meta}


@router.get("/novel/illustration")
def api_novel_illustration(book: str, file: str, name: str) -> Response:
    fname = _safe_name(file)
    img_name = _safe_name(name)
    bpath, _ = _novel_book_path(book)
    try:
        extras = novel_manager.get_chapter_extras(book, fname, str(NOVELS_DIR))
        target = Path(within(bpath, "02_插图", extras["chap_dir"], img_name))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="插画文件不存在") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not target.exists():
        raise HTTPException(status_code=404, detail="插画文件不存在")
    mime = "image/jpeg" if target.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    return Response(content=target.read_bytes(), media_type=mime)


@router.get("/novel/outline_check")
def api_novel_outline_check(book: str, request: Request, count: int = 1) -> dict[str, Any]:
    require_admin(request)
    import auto_writer  # type: ignore

    bpath, _ = _novel_book_path(book)
    c_files = novel_manager.chapter_files(bpath)
    current_max = 0
    for cf in c_files:
        m = re.search(r"第(\d+)章", Path(cf).name)
        if m:
            current_max = max(current_max, int(m.group(1)))
    start_chap = current_max + 1
    try:
        check = auto_writer.inspect_book_outlines(bpath, start_chap, novel_manager.validate_chapter_count(count))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到作品大纲") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    check.update(book_id=book, start_chapter=start_chap, current_max=current_max, target_count=count)
    return {"ok": True, "check": check}


@router.get("/novel/fanqie_publish_package")
def api_novel_fanqie_package(book: str, file: str, request: Request) -> dict[str, Any]:
    require_admin(request)
    fname = _safe_name(file)
    try:
        return {"ok": True, **novel_manager.get_fanqie_publish_payload(book, fname, str(NOVELS_DIR))}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到小说或章节") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _cloud_bridge_cfg() -> dict[str, str]:
    """Read NovelRemoteHub .bridge-config.json (token + server_url) when running locally."""
    candidates = [
        NOVEL_DATA_DIR / ".bridge-config.json",
        Path(r"D:\RuanJian\NovelRemoteHub\.bridge-config.json"),
    ]
    for cfg_path in candidates:
        if cfg_path.exists():
            try:
                data = json.loads(cfg_path.read_text(encoding="utf-8"))
                return {
                    "token": str(data.get("token") or "").strip(),
                    "server_url": str(data.get("server_url") or CLOUD_NOVEL_BASE).strip().rstrip("/"),
                }
            except Exception:
                pass
    return {"token": "", "server_url": CLOUD_NOVEL_BASE.rstrip("/")}


_LOCAL_ENGINES_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}


def _discover_local_engines(force_refresh: bool = False) -> Optional[dict[str, Any]]:
    """Discover live local desktop Antigravity / Codex / DeepSeek models and efforts directly."""
    if IS_CLOUD:
        return None
    now = time.time()
    if not force_refresh and _LOCAL_ENGINES_CACHE["data"] and (now - float(_LOCAL_ENGINES_CACHE["ts"])) < 30.0:
        return _LOCAL_ENGINES_CACHE["data"]
    try:
        import deepseek_client  # type: ignore
        import desktop_agents  # type: ignore

        catalog = desktop_agents.catalog()
        engines = list(catalog.get("engines") or [])
        cfg_dir = str(NOVEL_DATA_DIR if NOVEL_DATA_DIR.exists() else DATA_DIR)
        try:
            ds = deepseek_client.discover(cfg_dir)
            if ds and ds.get("available"):
                engines = [e for e in engines if e.get("id") != "deepseek"] + [ds]
        except Exception:
            pass
        result = {
            "engines": engines,
            "updated_at": catalog.get("updated_at") or now,
            "stale": False,
            "source": "local_desktop",
        }
        _LOCAL_ENGINES_CACHE["ts"] = now
        _LOCAL_ENGINES_CACHE["data"] = result
        return result
    except Exception:
        return None


@router.get("/novel/engines")
def api_novel_local_engines(request: Request) -> dict[str, Any]:
    """Return live local desktop engine/model catalog for EXE."""
    require_admin(request)
    local = _discover_local_engines()
    if local and local.get("engines"):
        return local
    cfg = _cloud_bridge_cfg()
    headers = {"Accept": "application/json"}
    if cfg.get("token"):
        headers["X-Novel-Token"] = cfg["token"]
    req = urllib.request.Request(f"{cfg['server_url']}/api/engines", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        return {"engines": [], "error": str(exc), "stale": True}


def _validate_cloud_proxy_subpath(subpath: str) -> str:
    if (
        not subpath
        or subpath.startswith("/")
        or ".." in subpath
        or "%" in subpath
        or "\\" in subpath
        or not _CLOUD_PROXY_SUBPATH_RE.fullmatch(subpath)
    ):
        raise HTTPException(status_code=403, detail="禁止代理非授权路径")
    parts = subpath.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise HTTPException(status_code=403, detail="禁止代理非授权路径")
    return subpath


def _execute_cloud_proxy(
    subpath: str, method: str, qs: str, req_token: str, cookie_token: str, body_bytes: Optional[bytes]
) -> Response:
    # On desktop EXE, serve live local Antigravity/Codex/DeepSeek discovery directly for instant accurate models/efforts
    if not IS_CLOUD and subpath == "engines" and method == "GET":
        local_cat = _discover_local_engines()
        if local_cat and any(e.get("models") for e in local_cat.get("engines", [])):
            return JSONResponse(content=local_cat)
    if not IS_CLOUD and subpath == "refresh_agents" and method == "POST":
        _discover_local_engines(force_refresh=True)

    cfg = _cloud_bridge_cfg()
    base_url = cfg["server_url"] or CLOUD_NOVEL_BASE.rstrip("/")
    target = f"{base_url}/api/{subpath}" + (f"?{qs}" if qs else "")
    headers = {"Accept": "application/json, text/javascript, */*"}
    token = req_token or cookie_token or cfg.get("token")
    if not token and NOVEL_DATA_DIR.exists():
        tf = NOVEL_DATA_DIR / "auth_token"
        if tf.exists():
            token = _read_text_cached(tf)
    if token:
        headers["X-Novel-Token"] = token
    if body_bytes is not None:
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(target, data=body_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            ctype = resp.headers.get("Content-Type") or "application/json"
            return Response(content=resp.read(), status_code=resp.status, media_type=ctype.split(";")[0])
    except urllib.error.HTTPError as exc:
        if not IS_CLOUD and subpath == "engines":
            local_cat = _discover_local_engines()
            if local_cat:
                return JSONResponse(content=local_cat)
        return Response(content=exc.read(), status_code=exc.code, media_type="application/json")
    except Exception as exc:
        if not IS_CLOUD and subpath == "engines":
            local_cat = _discover_local_engines()
            if local_cat:
                return JSONResponse(content=local_cat)
        return JSONResponse(status_code=503, content={"ok": False, "offline": True, "error": str(exc)})


@router.get("/novel/cloud/{subpath:path}")
@router.post("/novel/cloud/{subpath:path}")
async def api_novel_cloud_proxy(subpath: str, request: Request) -> Response:
    """Relay AI task / engine / auto-writer / fanqie calls with strict path validation in threadpool."""
    require_admin(request)
    clean_subpath = _validate_cloud_proxy_subpath(subpath)
    body_bytes = await request.body() if request.method == "POST" else None
    req_token = request.headers.get("X-Novel-Token", "").strip()
    cookie_token = request.cookies.get("novel_token", "").strip()
    return await anyio.to_thread.run_sync(
        _execute_cloud_proxy,
        clean_subpath,
        request.method,
        request.url.query,
        req_token,
        cookie_token,
        body_bytes,
    )
