import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Optional
from uuid import uuid4

from backend.comic_publication import ACTIVE_EDITION, MANIFEST, POLICY, active_edition, load_json, pick_cover, published_files
from backend.comic_timeline import SCHEMA
from backend.config import COMICS_DIR, DB_PATH, NOVEL_DATA_DIR, NOVELS_DIR, assert_in_creation_workspace
from backend.redis_mgr import redis_mgr

_DB_LOCK = threading.Lock()
_WRITE_LOCK = _DB_LOCK
_AUTH_USERS_LOCK = threading.RLock()

_AUTH_USERS_IMPORT_CACHE: dict[tuple[str, str], tuple[int, int]] = {}
_NOVEL_FINGERPRINTS: dict[tuple[str, str], dict[str, Any]] = {}
_COMIC_FINGERPRINTS: dict[tuple[str, str], dict[str, Any]] = {}
SCAN_ERRORS: dict[str, str] = {}

_WIN_RESERVED_NAME = re.compile(r"^(?:con|aux|prn|nul|(?:com|lpt)[1-9])$", re.I)
_SERIES_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def clear_scan_caches() -> None:
    db_key = str(DB_PATH)
    for cache in (_AUTH_USERS_IMPORT_CACHE, _NOVEL_FINGERPRINTS, _COMIC_FINGERPRINTS):
        for k in [k for k in cache if k[0] == db_key]:
            cache.pop(k, None)


def get_conn() -> sqlite3.Connection:
    if not DB_PATH.parent.exists():
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _user_version_tuple(ver: Any, upd: Any) -> tuple[int, float]:
    return int(ver or 0), float(upd or 0.0)


def _ensure_default_admin(conn: sqlite3.Connection) -> None:
    """Import auth_users.json with version-aware merge if changed, and ensure admin exists for FKs."""
    users_json = NOVEL_DATA_DIR / "auth_users.json"
    now = time.time()
    cache_key = (str(DB_PATH), str(users_json))
    if users_json.exists():
        try:
            st = users_json.stat()
            sig = (st.st_mtime_ns, st.st_size)
            if _AUTH_USERS_IMPORT_CACHE.get(cache_key) != sig:
                data = json.loads(users_json.read_text(encoding="utf-8")).get("users", {})
                if isinstance(data, dict):
                    for uname, info in data.items():
                        if not isinstance(uname, str) or not uname or not isinstance(info, dict):
                            continue
                        cur = conn.execute(
                            "SELECT password_hash, role, session_version, updated_at FROM users WHERE username = ?",
                            (uname,),
                        ).fetchone()
                        in_hash = str(info.get("password_hash") or "")
                        in_role = "admin" if uname == "admin" else str(info.get("role") or "reader")
                        in_ver = int(info.get("session_version", 0) or 0)
                        in_upd = info.get("updated_at")
                        if not cur:
                            conn.execute(
                                """
                                INSERT INTO users(username, password_hash, role, session_version, created_by, created_at, updated_at)
                                VALUES (?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    uname,
                                    in_hash,
                                    in_role,
                                    in_ver,
                                    str(info.get("created_by") or ""),
                                    float(info.get("created_at") or now),
                                    in_upd,
                                ),
                            )
                        else:
                            cur_tuple = _user_version_tuple(cur["session_version"], cur["updated_at"])
                            in_tuple = _user_version_tuple(in_ver, in_upd)
                            if in_tuple > cur_tuple or (in_hash and not cur["password_hash"]):
                                conn.execute(
                                    """
                                    UPDATE users SET password_hash = ?, session_version = ?, updated_at = ?
                                    WHERE username = ?
                                    """,
                                    (
                                        in_hash or cur["password_hash"],
                                        max(in_ver, int(cur["session_version"] or 0)),
                                        in_upd if in_upd is not None else cur["updated_at"],
                                        uname,
                                    ),
                                )
                _AUTH_USERS_IMPORT_CACHE[cache_key] = sig
        except Exception:
            pass
    has_admin = conn.execute("SELECT 1 FROM users WHERE username = 'admin'").fetchone()
    if not has_admin:
        conn.execute(
            "INSERT OR IGNORE INTO users(username, password_hash, role, session_version, created_at) VALUES ('admin', '', 'admin', 0, ?)",
            (now,),
        )


def sync_auth_users_json() -> None:
    """Atomically read-merge-write NOVEL_DATA_DIR/auth_users.json preserving unknown fields and preventing rollbacks."""
    if not NOVEL_DATA_DIR.exists():
        return
    target = NOVEL_DATA_DIR / "auth_users.json"
    with _AUTH_USERS_LOCK:
        try:
            with closing(get_conn()) as conn:
                rows = conn.execute("SELECT * FROM users ORDER BY created_at ASC").fetchall()
            existing_doc: dict[str, Any] = {}
            if target.exists():
                try:
                    loaded = json.loads(target.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        existing_doc = loaded
                except Exception:
                    existing_doc = {}
            existing_users = existing_doc.get("users")
            users: dict[str, Any] = dict(existing_users) if isinstance(existing_users, dict) else {}
            for r in rows:
                if not r["password_hash"]:
                    continue
                uname = r["username"]
                db_ver = int(r["session_version"] or 0)
                db_upd = r["updated_at"]
                prev = users.get(uname)
                if isinstance(prev, dict):
                    if _user_version_tuple(prev.get("session_version"), prev.get("updated_at")) > _user_version_tuple(db_ver, db_upd):
                        continue
                    entry = dict(prev)
                else:
                    entry = {}
                entry.update(
                    {
                        "password_hash": r["password_hash"],
                        "role": "admin" if uname == "admin" else (r["role"] or "reader"),
                        "session_version": db_ver,
                        "created_at": r["created_at"] or entry.get("created_at") or time.time(),
                    }
                )
                if r["created_by"]:
                    entry["created_by"] = r["created_by"]
                if db_upd is not None:
                    entry["updated_at"] = db_upd
                users[uname] = entry
            if not users:
                return
            out_doc = dict(existing_doc)
            out_doc["users"] = users
            payload = json.dumps(out_doc, ensure_ascii=False, indent=2)
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=str(NOVEL_DATA_DIR), prefix=".auth_users-", suffix=".tmp", delete=False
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
            try:
                st = target.stat()
                _AUTH_USERS_IMPORT_CACHE[(str(DB_PATH), str(target))] = (st.st_mtime_ns, st.st_size)
            except OSError:
                pass
        except Exception:
            pass


def _migrate_legacy_user_tables(conn: sqlite3.Connection) -> None:
    """Upgrade legacy tables without FKs (series/volumes/pages/bookshelf/reading_progress) to strict FK schema."""
    series_fks = conn.execute("PRAGMA foreign_key_list(series)").fetchall()
    if not series_fks:
        scols = {r["name"] for r in conn.execute("PRAGMA table_info(series)").fetchall()}
        src_expr = (
            "CASE WHEN _ls.source_book_id IS NOT NULL AND EXISTS (SELECT 1 FROM novels n WHERE n.book_id = _ls.source_book_id) "
            "THEN _ls.source_book_id ELSE NULL END"
            if "source_book_id" in scols
            else "NULL"
        )
        owner_expr = "COALESCE(_ls.owner_username, 'admin')" if "owner_username" in scols else "'admin'"
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("PRAGMA legacy_alter_table = ON")
        conn.executescript(
            f"""
            ALTER TABLE series RENAME TO _legacy_series;
            CREATE TABLE series (
                series_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                subtitle TEXT DEFAULT '',
                author TEXT DEFAULT 'Antigravity × ChatGPT',
                era TEXT DEFAULT '大唐',
                tags_json TEXT DEFAULT '[]',
                cover_image TEXT DEFAULT '',
                hero_image TEXT DEFAULT '',
                heat_score TEXT DEFAULT '289.6万',
                description TEXT DEFAULT '',
                chatgpt_thread_url TEXT DEFAULT '',
                source_book_id TEXT DEFAULT NULL REFERENCES novels(book_id) ON DELETE SET NULL ON UPDATE CASCADE,
                owner_username TEXT DEFAULT 'admin' REFERENCES users(username) ON UPDATE CASCADE,
                updated_at REAL
            );
            INSERT OR IGNORE INTO series(series_id, title, subtitle, author, era, tags_json, cover_image, hero_image, heat_score, description, chatgpt_thread_url, source_book_id, owner_username, updated_at)
            SELECT _ls.series_id, _ls.title, _ls.subtitle, _ls.author, _ls.era, _ls.tags_json, _ls.cover_image, _ls.hero_image, _ls.heat_score, _ls.description, COALESCE(_ls.chatgpt_thread_url, ''), {src_expr}, {owner_expr}, _ls.updated_at
            FROM _legacy_series _ls;
            DROP TABLE _legacy_series;
            """
        )
        conn.execute("PRAGMA legacy_alter_table = OFF")
        conn.execute("PRAGMA foreign_keys = ON")

    # Self-heal any child table whose FK DDL was rewritten to _legacy_series by modern SQLite
    broken_children = conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='table' AND sql LIKE '%_legacy_series%'"
    ).fetchall()
    if broken_children:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("PRAGMA legacy_alter_table = ON")
        for row in broken_children:
            tname = row["name"]
            new_ddl = row["sql"].replace('"_legacy_series"', "series").replace("_legacy_series", "series")
            tmp_name = f"_heal_{tname}"
            conn.executescript(
                f"""
                DROP TABLE IF EXISTS "{tmp_name}";
                ALTER TABLE "{tname}" RENAME TO "{tmp_name}";
                {new_ddl};
                INSERT INTO "{tname}" SELECT * FROM "{tmp_name}";
                DROP TABLE "{tmp_name}";
                """
            )
        conn.execute("PRAGMA legacy_alter_table = OFF")
        conn.execute("PRAGMA foreign_keys = ON")

    shelf_cols = [r["name"] for r in conn.execute("PRAGMA table_info(bookshelf)").fetchall()]
    if shelf_cols and "username" not in shelf_cols:
        conn.executescript(
            """
            ALTER TABLE bookshelf RENAME TO _legacy_bookshelf;
            CREATE TABLE bookshelf (
                username TEXT NOT NULL DEFAULT 'admin' REFERENCES users(username) ON DELETE CASCADE ON UPDATE CASCADE,
                series_id TEXT NOT NULL REFERENCES series(series_id) ON DELETE CASCADE ON UPDATE CASCADE,
                added_at REAL,
                last_read_volume INTEGER DEFAULT 1,
                last_read_page INTEGER DEFAULT 1,
                PRIMARY KEY(username, series_id)
            );
            INSERT OR IGNORE INTO bookshelf(username, series_id, added_at, last_read_volume, last_read_page)
            SELECT 'admin', l.series_id, l.added_at, l.last_read_volume, l.last_read_page
            FROM _legacy_bookshelf l
            WHERE EXISTS (SELECT 1 FROM series s WHERE s.series_id = l.series_id);
            DROP TABLE _legacy_bookshelf;
            """
        )

    prog_cols = [r["name"] for r in conn.execute("PRAGMA table_info(reading_progress)").fetchall()]
    if prog_cols and "username" not in prog_cols:
        conn.executescript(
            """
            ALTER TABLE reading_progress RENAME TO _legacy_reading_progress;
            CREATE TABLE reading_progress (
                username TEXT NOT NULL DEFAULT 'admin' REFERENCES users(username) ON DELETE CASCADE ON UPDATE CASCADE,
                series_id TEXT NOT NULL REFERENCES series(series_id) ON DELETE CASCADE ON UPDATE CASCADE,
                volume_number INTEGER NOT NULL,
                page_number INTEGER NOT NULL,
                read_mode TEXT DEFAULT 'dynamic',
                updated_at REAL,
                PRIMARY KEY(username, series_id, volume_number)
            );
            INSERT OR IGNORE INTO reading_progress(username, series_id, volume_number, page_number, read_mode, updated_at)
            SELECT 'admin', p.series_id, p.volume_number, p.page_number, p.read_mode, p.updated_at
            FROM _legacy_reading_progress p
            WHERE EXISTS (SELECT 1 FROM series s WHERE s.series_id = p.series_id);
            DROP TABLE _legacy_reading_progress;
            """
        )


def init_db() -> None:
    clear_scan_caches()
    with _DB_LOCK:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = get_conn()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    username TEXT PRIMARY KEY,
                    password_hash TEXT NOT NULL DEFAULT '',
                    role TEXT NOT NULL DEFAULT 'reader',
                    session_version INTEGER NOT NULL DEFAULT 0,
                    created_by TEXT DEFAULT '',
                    created_at REAL,
                    updated_at REAL
                );

                CREATE TABLE IF NOT EXISTS revoked_sessions (
                    token_hash TEXT PRIMARY KEY,
                    username TEXT DEFAULT '',
                    expires_at INTEGER NOT NULL DEFAULT 0,
                    revoked_at REAL
                );

                CREATE TABLE IF NOT EXISTS novels (
                    book_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    author TEXT DEFAULT '作者',
                    genre TEXT DEFAULT '科幻修真 / 网文',
                    novel_type TEXT DEFAULT 'million_long',
                    description TEXT DEFAULT '',
                    chapter_count INTEGER DEFAULT 0,
                    word_count INTEGER DEFAULT 0,
                    owner_username TEXT DEFAULT 'admin' REFERENCES users(username) ON UPDATE CASCADE,
                    updated_at REAL
                );

                CREATE TABLE IF NOT EXISTS novel_chapters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    book_id TEXT NOT NULL REFERENCES novels(book_id) ON DELETE CASCADE ON UPDATE CASCADE,
                    volume_name TEXT DEFAULT '第一卷',
                    chapter_file TEXT NOT NULL,
                    chapter_title TEXT DEFAULT '',
                    chapter_order INTEGER DEFAULT 0,
                    word_count INTEGER DEFAULT 0,
                    updated_at REAL,
                    UNIQUE(book_id, chapter_file)
                );

                CREATE TABLE IF NOT EXISTS series (
                    series_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    subtitle TEXT DEFAULT '',
                    author TEXT DEFAULT 'Antigravity × ChatGPT',
                    era TEXT DEFAULT '大唐',
                    tags_json TEXT DEFAULT '[]',
                    cover_image TEXT DEFAULT '',
                    hero_image TEXT DEFAULT '',
                    heat_score TEXT DEFAULT '289.6万',
                    description TEXT DEFAULT '',
                    chatgpt_thread_url TEXT DEFAULT '',
                    source_book_id TEXT DEFAULT NULL REFERENCES novels(book_id) ON DELETE SET NULL ON UPDATE CASCADE,
                    owner_username TEXT DEFAULT 'admin' REFERENCES users(username) ON UPDATE CASCADE,
                    updated_at REAL
                );

                CREATE TABLE IF NOT EXISTS volumes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    series_id TEXT NOT NULL REFERENCES series(series_id) ON DELETE CASCADE ON UPDATE CASCADE,
                    volume_number INTEGER NOT NULL,
                    vol_dir TEXT NOT NULL,
                    title TEXT NOT NULL,
                    subtitle TEXT DEFAULT '',
                    summary TEXT DEFAULT '',
                    planned_pages INTEGER DEFAULT 22,
                    completed_pages INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'pending',
                    bgm_mood TEXT DEFAULT 'winter_lullaby',
                    updated_at REAL,
                    UNIQUE(series_id, volume_number)
                );

                CREATE TABLE IF NOT EXISTS pages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    series_id TEXT NOT NULL,
                    volume_number INTEGER NOT NULL,
                    page_number INTEGER NOT NULL,
                    title TEXT DEFAULT '',
                    narration TEXT DEFAULT '',
                    dialogue TEXT DEFAULT '',
                    prompt TEXT DEFAULT '',
                    image_rel_path TEXT DEFAULT '',
                    has_image INTEGER DEFAULT 0,
                    motion_config_json TEXT DEFAULT '{}',
                    bubbles_json TEXT DEFAULT '[]',
                    UNIQUE(series_id, volume_number, page_number),
                    FOREIGN KEY(series_id, volume_number) REFERENCES volumes(series_id, volume_number) ON DELETE CASCADE ON UPDATE CASCADE
                );

                CREATE TABLE IF NOT EXISTS bookshelf (
                    username TEXT NOT NULL DEFAULT 'admin' REFERENCES users(username) ON DELETE CASCADE ON UPDATE CASCADE,
                    series_id TEXT NOT NULL REFERENCES series(series_id) ON DELETE CASCADE ON UPDATE CASCADE,
                    added_at REAL,
                    last_read_volume INTEGER DEFAULT 1,
                    last_read_page INTEGER DEFAULT 1,
                    PRIMARY KEY(username, series_id)
                );

                CREATE TABLE IF NOT EXISTS reading_progress (
                    username TEXT NOT NULL DEFAULT 'admin' REFERENCES users(username) ON DELETE CASCADE ON UPDATE CASCADE,
                    series_id TEXT NOT NULL REFERENCES series(series_id) ON DELETE CASCADE ON UPDATE CASCADE,
                    volume_number INTEGER NOT NULL,
                    page_number INTEGER NOT NULL,
                    read_mode TEXT DEFAULT 'dynamic',
                    updated_at REAL,
                    PRIMARY KEY(username, series_id, volume_number)
                );

                CREATE TABLE IF NOT EXISTS novel_comic_links (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    book_id TEXT NOT NULL REFERENCES novels(book_id) ON DELETE CASCADE ON UPDATE CASCADE,
                    series_id TEXT NOT NULL REFERENCES series(series_id) ON DELETE CASCADE ON UPDATE CASCADE,
                    volume_number INTEGER DEFAULT 1,
                    chapter_file TEXT DEFAULT '',
                    relation_type TEXT DEFAULT 'adaptation',
                    created_by TEXT DEFAULT 'admin' REFERENCES users(username) ON UPDATE CASCADE,
                    created_at REAL,
                    UNIQUE(book_id, series_id, volume_number)
                );

                CREATE TABLE IF NOT EXISTS novel_bookshelf (
                    username TEXT NOT NULL DEFAULT 'admin' REFERENCES users(username) ON DELETE CASCADE ON UPDATE CASCADE,
                    book_id TEXT NOT NULL REFERENCES novels(book_id) ON DELETE CASCADE ON UPDATE CASCADE,
                    added_at REAL,
                    last_read_chapter TEXT DEFAULT '',
                    last_read_percent INTEGER DEFAULT 0,
                    last_char_offset INTEGER DEFAULT 0,
                    last_read_at REAL DEFAULT 0,
                    PRIMARY KEY(username, book_id)
                );

                CREATE TABLE IF NOT EXISTS novel_chapter_progress (
                    username TEXT NOT NULL DEFAULT 'admin' REFERENCES users(username) ON DELETE CASCADE ON UPDATE CASCADE,
                    book_id TEXT NOT NULL REFERENCES novels(book_id) ON DELETE CASCADE ON UPDATE CASCADE,
                    chapter_file TEXT NOT NULL,
                    read_percent INTEGER NOT NULL DEFAULT 0,
                    char_offset INTEGER NOT NULL DEFAULT 0,
                    scroll_ratio REAL NOT NULL DEFAULT 0.0,
                    updated_at REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY(username, book_id, chapter_file)
                );

                CREATE TABLE IF NOT EXISTS creation_tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    series_id TEXT NOT NULL REFERENCES series(series_id) ON DELETE CASCADE ON UPDATE CASCADE,
                    volume_number INTEGER NOT NULL,
                    workspace_path TEXT NOT NULL,
                    status TEXT NOT NULL,
                    total_pages INTEGER DEFAULT 22,
                    completed_pages INTEGER DEFAULT 0,
                    message TEXT DEFAULT '',
                    started_at REAL,
                    completed_at REAL
                );

                CREATE TABLE IF NOT EXISTS notifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel TEXT DEFAULT 'comic',
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    book_id TEXT DEFAULT '',
                    series_id TEXT DEFAULT '',
                    volume_number INTEGER DEFAULT 0,
                    target_username TEXT DEFAULT '',
                    is_read INTEGER DEFAULT 0,
                    created_at REAL
                );

                CREATE TABLE IF NOT EXISTS deleted_tombstones (
                    entity_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    deleted_at REAL NOT NULL,
                    PRIMARY KEY(entity_type, entity_id)
                );
                """
            )
            _ensure_default_admin(conn)
            _migrate_legacy_user_tables(conn)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_progress_resume ON reading_progress"
                         "(username, series_id, updated_at DESC, volume_number DESC)")

            # Backward-compatible column upgrades
            pcols = [r["name"] for r in conn.execute("PRAGMA table_info(pages)").fetchall()]
            if "bubbles_json" not in pcols:
                conn.execute("ALTER TABLE pages ADD COLUMN bubbles_json TEXT DEFAULT '[]'")
            scols = [r["name"] for r in conn.execute("PRAGMA table_info(series)").fetchall()]
            if "chatgpt_thread_url" not in scols:
                conn.execute("ALTER TABLE series ADD COLUMN chatgpt_thread_url TEXT DEFAULT ''")
            if "source_book_id" not in scols:
                conn.execute("ALTER TABLE series ADD COLUMN source_book_id TEXT DEFAULT NULL")
            if "owner_username" not in scols:
                conn.execute("ALTER TABLE series ADD COLUMN owner_username TEXT DEFAULT 'admin'")
            ncols = [r["name"] for r in conn.execute("PRAGMA table_info(notifications)").fetchall()]
            if "channel" not in ncols:
                conn.execute("ALTER TABLE notifications ADD COLUMN channel TEXT DEFAULT 'comic'")
            if "book_id" not in ncols:
                conn.execute("ALTER TABLE notifications ADD COLUMN book_id TEXT DEFAULT ''")
            if "target_username" not in ncols:
                conn.execute("ALTER TABLE notifications ADD COLUMN target_username TEXT DEFAULT ''")
            nbcols = [r["name"] for r in conn.execute("PRAGMA table_info(novel_bookshelf)").fetchall()]
            if "last_read_percent" not in nbcols:
                conn.execute("ALTER TABLE novel_bookshelf ADD COLUMN last_read_percent INTEGER DEFAULT 0")
            if "last_char_offset" not in nbcols:
                conn.execute("ALTER TABLE novel_bookshelf ADD COLUMN last_char_offset INTEGER DEFAULT 0")
            if "last_read_at" not in nbcols:
                conn.execute("ALTER TABLE novel_bookshelf ADD COLUMN last_read_at REAL DEFAULT 0")

            # Clean any legacy orphan FK rows caused by external/pre-migration tools
            allowed_fk_tables = {"novel_chapters", "volumes", "pages", "bookshelf", "novel_bookshelf", "novel_chapter_progress", "reading_progress", "novel_comic_links", "creation_tasks"}
            for fk_row in conn.execute("PRAGMA foreign_key_check").fetchall():
                tbl_name, row_id = fk_row[0], fk_row[1]
                if tbl_name in allowed_fk_tables:
                    conn.execute(f"DELETE FROM {tbl_name} WHERE rowid = ?", (row_id,))

            conn.commit()
        finally:
            conn.close()

    sync_novels_from_disk()


def _tiny_file_sig(path: Path) -> Optional[tuple[int, int, str]]:
    """Stat + sha256 digest for small JSON metadata files so same-ms/same-size edits are always detected."""
    try:
        if not path.is_file():
            return None
        st = path.stat()
        raw = path.read_bytes() if st.st_size <= 512 * 1024 else b""
        digest = hashlib.sha256(raw).hexdigest() if raw else ""
        return (st.st_mtime_ns, st.st_size, digest)
    except OSError:
        return None


def _file_stat_sig(path: Path) -> Optional[tuple[int, int]]:
    try:
        if not path.is_file():
            return None
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def sync_novels_from_disk(*, force: bool = False) -> bool:
    """Fingerprint-driven scan of NOVELS_DIR into unified novels + novel_chapters (I/O outside DB lock)."""
    if not NOVELS_DIR.exists():
        return False

    cache_key = (str(DB_PATH), str(NOVELS_DIR))
    prev_fps = _NOVEL_FINGERPRINTS.get(cache_key)

    # Phase 1: Disk stat + content reading OUTSIDE _DB_LOCK and SQLite write transactions.
    new_fps: dict[str, Any] = {}
    scanned_books: list[dict[str, Any]] = []
    try:
        book_dirs = sorted(NOVELS_DIR.iterdir())
    except OSError:
        return False

    for bdir in book_dirs:
        if not bdir.is_dir() or bdir.name.startswith("."):
            continue
        book_id = bdir.name
        meta_file = bdir / "00_设定集" / "book.json"
        chapters_dir = bdir / "01_正文"
        ch_entries: list[tuple[Path, str, int, int, float]] = []
        if chapters_dir.exists():
            try:
                for f in sorted(chapters_dir.rglob("*.md")):
                    try:
                        rel = f.relative_to(chapters_dir)
                    except ValueError:
                        continue
                    if any(part.startswith(".") for part in rel.parts):
                        continue
                    try:
                        st = f.stat()
                    except OSError:
                        continue
                    ch_entries.append((f, rel.as_posix(), st.st_mtime_ns, st.st_size, st.st_mtime))
            except OSError:
                pass
        meta_sig = _tiny_file_sig(meta_file)
        fp = (meta_sig, tuple((rel, mns, sz) for _, rel, mns, sz, _ in ch_entries))
        new_fps[book_id] = fp

        if not force and prev_fps is not None and prev_fps.get(book_id) == fp:
            continue

        meta: dict[str, Any] = {}
        max_mtime = 0.0
        try:
            max_mtime = max(max_mtime, bdir.stat().st_mtime)
        except OSError:
            pass
        if meta_file.exists():
            try:
                max_mtime = max(max_mtime, meta_file.stat().st_mtime)
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        chapters_prepared: list[tuple[str, str, str, int, int, float]] = []
        for idx, (cf, _rel, _mns, _sz, ch_mtime) in enumerate(ch_entries, start=1):
            max_mtime = max(max_mtime, ch_mtime)
            try:
                text = cf.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                text = ""
            wcount = len(text.strip())
            vol_name = cf.parent.name if cf.parent.name != "01_正文" else "第一卷"
            ctitle = cf.stem.replace("_", " ")
            chapters_prepared.append((vol_name, cf.name, ctitle, idx, wcount, ch_mtime))
        scanned_books.append(
            {
                "book_id": book_id,
                "meta": meta,
                "max_mtime": max_mtime or time.time(),
                "chapters": chapters_prepared,
            }
        )

    if not force and prev_fps is not None and not scanned_books and set(new_fps) == set(prev_fps):
        return False

    # Phase 2: Short BEGIN IMMEDIATE write transaction inside _DB_LOCK.
    any_changed = False
    now = time.time()
    with _DB_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            _ensure_default_admin(conn)
            novel_tombs = {
                r["entity_id"]: float(r["deleted_at"] or 0.0)
                for r in conn.execute("SELECT entity_id, deleted_at FROM deleted_tombstones WHERE entity_type = 'novel'").fetchall()
            }
            chapter_tombs = {
                r["entity_id"]: float(r["deleted_at"] or 0.0)
                for r in conn.execute("SELECT entity_id, deleted_at FROM deleted_tombstones WHERE entity_type = 'novel_chapter'").fetchall()
            }
            for item in scanned_books:
                book_id = item["book_id"]
                book_mtime = float(item["max_mtime"])
                if book_mtime <= novel_tombs.get(book_id, 0.0):
                    continue
                meta = item["meta"]
                active_chapters = [
                    ch for ch in item["chapters"]
                    if ch[5] > chapter_tombs.get(f"{book_id}::{ch[1]}", 0.0)
                ]
                total_words = sum(ch[4] for ch in active_chapters)
                conn.execute(
                    """
                    INSERT INTO novels(book_id, title, author, genre, novel_type, description, chapter_count, word_count, owner_username, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'admin', ?)
                    ON CONFLICT(book_id) DO UPDATE SET
                        title=excluded.title,
                        author=excluded.author,
                        genre=excluded.genre,
                        novel_type=excluded.novel_type,
                        description=CASE WHEN excluded.description != '' THEN excluded.description ELSE novels.description END,
                        chapter_count=excluded.chapter_count,
                        word_count=excluded.word_count,
                        updated_at=CASE
                            WHEN novels.title != excluded.title
                              OR novels.author != excluded.author
                              OR novels.genre != excluded.genre
                              OR novels.novel_type != excluded.novel_type
                              OR (excluded.description != '' AND novels.description != excluded.description)
                              OR novels.chapter_count != excluded.chapter_count
                              OR novels.word_count != excluded.word_count
                              OR COALESCE(novels.updated_at, 0) < excluded.updated_at
                            THEN MAX(COALESCE(novels.updated_at, 0), excluded.updated_at)
                            ELSE novels.updated_at
                        END
                    """,
                    (
                        book_id,
                        meta.get("title", book_id),
                        meta.get("author", "作者"),
                        meta.get("genre", "科幻修真 / 网文"),
                        meta.get("novel_type", "million_long"),
                        meta.get("description", ""),
                        len(active_chapters),
                        total_words,
                        book_mtime,
                    ),
                )
                for vol_name, ch_file, ctitle, idx, wcount, ch_mtime in active_chapters:
                    conn.execute(
                        """
                        INSERT INTO novel_chapters(book_id, volume_name, chapter_file, chapter_title, chapter_order, word_count, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(book_id, chapter_file) DO UPDATE SET
                            volume_name=excluded.volume_name,
                            chapter_title=excluded.chapter_title,
                            chapter_order=excluded.chapter_order,
                            word_count=excluded.word_count,
                            updated_at=MAX(COALESCE(novel_chapters.updated_at, 0), excluded.updated_at)
                        """,
                        (book_id, vol_name, ch_file, ctitle, idx, wcount, ch_mtime),
                    )
                any_changed = True
            # Keep the initial admin shelf, but never re-add a novel explicitly removed from it.
            if not conn.execute("SELECT 1 FROM novel_bookshelf WHERE username = 'admin' LIMIT 1").fetchone():
                _seed_novel_bookshelf(conn, "admin", now)
            conn.commit()
            _NOVEL_FINGERPRINTS[cache_key] = new_fps
        finally:
            conn.close()
    return any_changed


def _series_fingerprint(series_dir: Path, outline_path: Path, outline: dict[str, Any]) -> tuple[Any, ...]:
    outline_sig = _tiny_file_sig(outline_path)
    covers_sig = tuple((name, _file_stat_sig(series_dir / name)) for name in ("cover.webp", "cover.png"))
    vols_sig = []
    for vol_meta in outline.get("volumes", []):
        if not isinstance(vol_meta, dict) or "volume" not in vol_meta:
            continue
        vol_num = int(vol_meta["volume"])
        vname = vol_meta.get("vol_dir") or f"vol_{vol_num:02d}"
        vol_dir = series_dir / vname
        if not vol_dir.is_dir():
            vols_sig.append((vol_num, vname, None))
            continue
        ptr_sig = _tiny_file_sig(vol_dir / ACTIVE_EDITION)
        pol_sig = _file_stat_sig(vol_dir / POLICY)
        man_sig = _tiny_file_sig(vol_dir / MANIFEST)
        st_sig = _tiny_file_sig(vol_dir / "status.json")
        sc_sig = _tiny_file_sig(vol_dir / "script.json")
        # Include edition dir files if active-edition pointer exists
        ed_sig = None
        if ptr_sig is not None:
            try:
                ptr = load_json(vol_dir / ACTIVE_EDITION)
                ed_entries = []
                for ed_name in (ptr.get("edition"), ptr.get("previous")):
                    if isinstance(ed_name, str) and ed_name:
                        ed_dir = vol_dir / ed_name
                        if ed_dir.is_dir():
                            ed_entries.append(
                                (
                                    ed_name,
                                    _tiny_file_sig(ed_dir / MANIFEST),
                                    _tiny_file_sig(ed_dir / "script.json"),
                                    _tiny_file_sig(ed_dir / "story.md"),
                                    tuple(
                                        (p.name, p.stat().st_mtime_ns, p.stat().st_size)
                                        for p in sorted(ed_dir.iterdir())
                                        if p.is_file() and not p.name.startswith(".")
                                    ),
                                )
                            )
                ed_sig = tuple(ed_entries)
            except Exception:
                ed_sig = ("err",)
        pages_sig = tuple(
            (p.name, p.stat().st_mtime_ns, p.stat().st_size)
            for p in sorted(vol_dir.iterdir())
            if p.is_file() and p.name.lower().startswith("page_")
        )
        vols_sig.append((vol_num, vname, ptr_sig, pol_sig, man_sig, st_sig, sc_sig, ed_sig, pages_sig))
    return (outline_sig, covers_sig, tuple(vols_sig))


def _scan_single_series(series_dir: Path, outline_path: Path, outline: dict[str, Any]) -> dict[str, Any]:
    """Read all metadata & volume state for a single series from disk (pure I/O, no DB access)."""
    series_id = str(outline.get("series_id") or series_dir.name)
    series_max_mtime = outline_path.stat().st_mtime

    first_page_rel = ""
    cover_file = pick_cover(series_dir, outline, min_size=1025)
    if cover_file is not None:
        cst = cover_file.stat()
        series_max_mtime = max(series_max_mtime, cst.st_mtime)
        first_page_rel = f"/comics/{series_id}/{cover_file.name}?v={cst.st_mtime_ns}"
    if not first_page_rel:
        best_fp: tuple[tuple[int, int], Path] | None = None
        for pname in ("page_01.webp", "page_01.png"):
            pf = series_dir / "vol_01" / pname
            if pf.is_file():
                pst = pf.stat()
                if pst.st_size > 1024:
                    rank = (pst.st_mtime_ns, 1 if pname.endswith(".webp") else 0)
                    if best_fp is None or rank > best_fp[0]:
                        best_fp = (rank, pf)
        if best_fp is not None:
            pf = best_fp[1]
            pst = pf.stat()
            series_max_mtime = max(series_max_mtime, pst.st_mtime)
            first_page_rel = f"/comics/{series_id}/vol_01/{pf.name}?v={pst.st_mtime_ns}"

    cover_img = first_page_rel or outline.get("cover_image") or "/design-refs/ui_mockup.png"
    hero_img = outline.get("hero_image") or "/design-refs/ui_mockup.png"
    thread_url = outline.get("chatgpt_thread_url", "")
    raw_source_book = (outline.get("source_book_id") or "").strip() or None
    owner_user = (outline.get("owner_username") or "admin").strip() or "admin"

    volumes_prepared: list[dict[str, Any]] = []
    for vol_meta in outline.get("volumes", []):
        vol_num = int(vol_meta["volume"])
        vol_dir_name = vol_meta.get("vol_dir") or f"vol_{vol_num:02d}"
        vol_dir = series_dir / vol_dir_name
        planned_pages = int(vol_meta.get("planned_pages", 22))
        vol_title = vol_meta.get("title", f"第{vol_num}卷")
        vol_summary = vol_meta.get("summary", "")
        vol_max_mtime = outline_path.stat().st_mtime

        edition = active_edition(vol_dir, planned_pages)
        content_dir = edition[0] if edition else vol_dir
        url_prefix = f"/comics/{series_id}/{content_dir.relative_to(series_dir).as_posix()}"
        script_path = content_dir / "script.json"
        status_path = vol_dir / "status.json"

        for mf in (vol_dir / ACTIVE_EDITION, vol_dir / MANIFEST, status_path, script_path):
            if mf.is_file():
                vol_max_mtime = max(vol_max_mtime, mf.stat().st_mtime)

        page_files_map: dict[int, Path] = {}
        page_ranks: dict[int, tuple[int, int]] = {}
        if vol_dir.exists():
            for pattern in ("page_*.webp", "page_*.png"):
                for f in sorted(vol_dir.glob(pattern)):
                    st = f.stat()
                    if st.st_size > 1024:
                        try:
                            pidx = int(f.stem.replace("page_", ""))
                        except ValueError:
                            continue
                        rank = (st.st_mtime_ns, 1 if f.suffix.lower() == ".webp" else 0)
                        if pidx not in page_ranks or rank > page_ranks[pidx]:
                            page_ranks[pidx] = rank
                            page_files_map[pidx] = f
                            vol_max_mtime = max(vol_max_mtime, st.st_mtime)

        gated_publication = edition is not None or (vol_dir / POLICY).is_file()
        if edition:
            page_files_map = edition[1]
            for pf in page_files_map.values():
                if pf.is_file():
                    vol_max_mtime = max(vol_max_mtime, pf.stat().st_mtime)
        elif gated_publication:
            page_files_map = published_files(vol_dir, planned_pages)
            for pf in page_files_map.values():
                if pf.is_file():
                    vol_max_mtime = max(vol_max_mtime, pf.stat().st_mtime)

        completed_pages = len(page_files_map)
        vol_status = "pending"
        if status_path.exists():
            try:
                st_data = json.loads(status_path.read_text(encoding="utf-8"))
                vol_status = st_data.get("status", "pending")
            except Exception:
                pass
        elif completed_pages >= planned_pages and planned_pages > 0:
            vol_status = "completed"
        elif completed_pages > 0 or script_path.exists():
            vol_status = "in_progress"

        if gated_publication:
            vol_status = "completed" if page_files_map else ("pending" if vol_status == "pending" else "in_progress")

        bgm_mood = "winter_lullaby"
        pages_data: list[dict[str, Any]] = []
        if script_path.exists() and (page_files_map or not gated_publication):
            try:
                script = json.loads(script_path.read_text(encoding="utf-8"))
                bgm_mood = script.get("bgm_mood", bgm_mood)
                planned_pages = int(script.get("total_pages", planned_pages))
                pages_data = script.get("pages", [])
            except Exception:
                pages_data = []

        pages_prepared: list[dict[str, Any]] = []
        known_pages: set[int] = set()
        for p in pages_data:
            p_num = int(p["page"])
            known_pages.add(p_num)
            img_name = p.get("image") or f"page_{p_num:02d}.png"
            stem = Path(img_name).stem
            resolved_file = page_files_map.get(p_num) if gated_publication else None
            if not gated_publication:
                # Prefer newest mtime among script-named / .webp / .png variants
                best_cand: tuple[tuple[int, int], Path] | None = None
                for cand_name in dict.fromkeys((img_name, f"{stem}.webp", f"{stem}.png")):
                    cand = vol_dir / cand_name
                    if cand.is_file():
                        cst = cand.stat()
                        if cst.st_size > 1024:
                            rank = (cst.st_mtime_ns, 1 if cand.suffix.lower() == ".webp" else 0)
                            if best_cand is None or rank > best_cand[0]:
                                best_cand = (rank, cand)
                if best_cand is not None:
                    resolved_file = best_cand[1]
            has_img = 1 if resolved_file is not None else 0
            rel_url = f"{url_prefix}/{resolved_file.name}" if resolved_file else ""
            pages_prepared.append(
                {
                    "page_number": p_num,
                    "title": p.get("title", f"第{p_num}幕"),
                    "narration": p.get("narration", ""),
                    "dialogue": p.get("dialogue", ""),
                    "prompt": p.get("prompt", ""),
                    "image_rel_path": rel_url,
                    "has_image": has_img,
                    "motion_config_json": json.dumps(p.get("motion_config", {}), ensure_ascii=False),
                    "bubbles_json": json.dumps(p.get("bubbles", []), ensure_ascii=False),
                    "standalone": False,
                }
            )

        for p_num, img_file in sorted(page_files_map.items()):
            if p_num not in known_pages:
                rel_url = f"{url_prefix}/{img_file.name}"
                default_motion = {
                    "camera": "slow_zoom_in",
                    "duration_ms": 6000,
                    "particle_type": "snow" if vol_num == 1 else "dust_gold",
                    "particle_density": 30,
                    "light_effect": "lantern_flicker",
                    "ambient_sound": "winter_wind",
                    "parallax_depth": 18,
                }
                pages_prepared.append(
                    {
                        "page_number": p_num,
                        "title": f"第{p_num}幕",
                        "narration": "",
                        "dialogue": "",
                        "prompt": "",
                        "image_rel_path": rel_url,
                        "has_image": 1,
                        "motion_config_json": json.dumps(default_motion, ensure_ascii=False),
                        "bubbles_json": "[]",
                        "standalone": True,
                    }
                )

        series_max_mtime = max(series_max_mtime, vol_max_mtime)
        volumes_prepared.append(
            {
                "volume_number": vol_num,
                "vol_dir": vol_dir_name,
                "title": vol_title,
                "subtitle": vol_meta.get("subtitle", ""),
                "summary": vol_summary,
                "planned_pages": planned_pages,
                "completed_pages": completed_pages,
                "status": vol_status,
                "bgm_mood": bgm_mood,
                "updated_at": vol_max_mtime,
                "has_edition": edition is not None,
                "gated_publication": gated_publication,
                "has_published_pages": bool(page_files_map),
                "pages": pages_prepared,
            }
        )

    return {
        "dir_name": series_dir.name,
        "series_id": series_id,
        "outline": outline,
        "cover_img": cover_img,
        "hero_img": hero_img,
        "thread_url": thread_url,
        "raw_source_book": raw_source_book,
        "owner_user": owner_user,
        "updated_at": series_max_mtime,
        "volumes": volumes_prepared,
    }


def sync_workspace_comics(*, force: bool = False) -> bool:
    """Fingerprint-driven scan of JuQingChuangZuo/comics into SQLite + Redis (isolated per series, I/O outside lock)."""
    if not COMICS_DIR.exists():
        return False

    cache_key = (str(DB_PATH), str(COMICS_DIR))
    prev_fps = _COMIC_FINGERPRINTS.get(cache_key)
    new_fps: dict[str, Any] = {}
    prepared_series: list[tuple[str, Any, dict[str, Any]]] = []

    try:
        series_dirs = sorted(COMICS_DIR.iterdir())
    except OSError:
        return False

    # Phase 1: Pure filesystem scan & validation OUTSIDE _DB_LOCK
    for series_dir in series_dirs:
        if not series_dir.is_dir() or series_dir.name.startswith("."):
            continue
        try:
            assert_in_creation_workspace(series_dir)
            outline_path = series_dir / "master_outline.json"
            if not outline_path.exists():
                continue
            outline = json.loads(outline_path.read_text(encoding="utf-8-sig"))
            if not isinstance(outline, dict):
                raise ValueError("master_outline.json 必须为 JSON 对象")
            fp = _series_fingerprint(series_dir, outline_path, outline)
            new_fps[series_dir.name] = fp
            if not force and prev_fps is not None and prev_fps.get(series_dir.name) == fp:
                SCAN_ERRORS.pop(series_dir.name, None)
                continue
            bundle = _scan_single_series(series_dir, outline_path, outline)
            prepared_series.append((series_dir.name, fp, bundle))
            SCAN_ERRORS.pop(series_dir.name, None)
        except Exception as exc:
            SCAN_ERRORS[series_dir.name] = str(exc)[:200]
            continue

    if not force and prev_fps is not None and not prepared_series and set(new_fps) == set(prev_fps):
        return False

    # Phase 2: Short BEGIN IMMEDIATE transaction inside _DB_LOCK with per-series SAVEPOINT isolation
    any_changed = False
    now = time.time()
    succeeded_fps = dict(prev_fps or {})
    for gone in list(succeeded_fps):
        if gone not in new_fps:
            succeeded_fps.pop(gone, None)

    with _DB_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            _ensure_default_admin(conn)
            series_tombs = {
                r["entity_id"]: float(r["deleted_at"] or 0.0)
                for r in conn.execute("SELECT entity_id, deleted_at FROM deleted_tombstones WHERE entity_type = 'series'").fetchall()
            }
            for idx, (dir_name, fp, bundle) in enumerate(prepared_series):
                series_id = bundle["series_id"]
                series_mtime = float(bundle["updated_at"])
                if series_mtime <= series_tombs.get(series_id, 0.0):
                    succeeded_fps[dir_name] = fp
                    continue
                sp = f"sp_series_{idx}"
                conn.execute(f"SAVEPOINT {sp}")
                try:
                    outline = bundle["outline"]
                    raw_source_book = bundle["raw_source_book"]
                    owner_user = bundle["owner_user"]
                    is_new_series = conn.execute("SELECT 1 FROM series WHERE series_id = ?", (series_id,)).fetchone() is None
                    if raw_source_book:
                        bk_row = conn.execute("SELECT book_id FROM novels WHERE book_id = ?", (raw_source_book,)).fetchone()
                        source_book_id = raw_source_book if bk_row else None
                    else:
                        source_book_id = None

                    conn.execute(
                        """
                        INSERT INTO series(series_id, title, subtitle, author, era, tags_json, cover_image, hero_image, heat_score, description, chatgpt_thread_url, source_book_id, owner_username, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(series_id) DO UPDATE SET
                            title=excluded.title,
                            subtitle=excluded.subtitle,
                            author=excluded.author,
                            era=excluded.era,
                            tags_json=excluded.tags_json,
                            cover_image=CASE WHEN excluded.cover_image != '' THEN excluded.cover_image ELSE series.cover_image END,
                            hero_image=CASE WHEN excluded.hero_image != '' THEN excluded.hero_image ELSE series.hero_image END,
                            description=excluded.description,
                            chatgpt_thread_url=CASE WHEN excluded.chatgpt_thread_url != '' THEN excluded.chatgpt_thread_url ELSE series.chatgpt_thread_url END,
                            source_book_id=COALESCE(excluded.source_book_id, series.source_book_id),
                            updated_at=MAX(COALESCE(series.updated_at, 0), excluded.updated_at)
                        """,
                        (
                            series_id,
                            outline.get("title", series_id),
                            outline.get("subtitle", ""),
                            outline.get("author", "Antigravity × ChatGPT"),
                            outline.get("era", "大唐"),
                            json.dumps(outline.get("tags", []), ensure_ascii=False),
                            bundle["cover_img"],
                            bundle["hero_img"],
                            outline.get("heat_score", "289.6万"),
                            outline.get("subtitle", ""),
                            bundle["thread_url"],
                            source_book_id,
                            owner_user,
                            series_mtime,
                        ),
                    )

                    if source_book_id:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO novel_comic_links(book_id, series_id, volume_number, chapter_file, relation_type, created_by, created_at)
                            VALUES (?, ?, 1, ?, 'adaptation', ?, ?)
                            """,
                            (source_book_id, series_id, outline.get("source_chapter_file", ""), owner_user, series_mtime),
                        )

                    if is_new_series:
                        off_tomb = conn.execute(
                            "SELECT 1 FROM deleted_tombstones WHERE entity_type = 'bookshelf_off' AND entity_id = ?",
                            (f"admin::{series_id}",),
                        ).fetchone()
                        if not off_tomb:
                            conn.execute(
                                "INSERT OR IGNORE INTO bookshelf(username, series_id, added_at, last_read_volume, last_read_page) VALUES ('admin', ?, ?, 1, 1)",
                                (series_id, now),
                            )

                    for vol in bundle["volumes"]:
                        vol_num = vol["volume_number"]
                        planned_pages = vol["planned_pages"]
                        if vol["has_edition"]:
                            conn.execute(
                                "DELETE FROM pages WHERE series_id=? AND volume_number=? AND (page_number<1 OR page_number>?)",
                                (series_id, vol_num, planned_pages),
                            )
                        elif vol["gated_publication"] and not vol["has_published_pages"]:
                            conn.execute("DELETE FROM pages WHERE series_id=? AND volume_number=?", (series_id, vol_num))

                        conn.execute(
                            """
                            INSERT INTO volumes(series_id, volume_number, vol_dir, title, subtitle, summary, planned_pages, completed_pages, status, bgm_mood, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(series_id, volume_number) DO UPDATE SET
                                vol_dir=excluded.vol_dir,
                                title=excluded.title,
                                subtitle=excluded.subtitle,
                                summary=excluded.summary,
                                planned_pages=excluded.planned_pages,
                                completed_pages=excluded.completed_pages,
                                status=excluded.status,
                                bgm_mood=excluded.bgm_mood,
                                updated_at=MAX(COALESCE(volumes.updated_at, 0), excluded.updated_at)
                            """,
                            (
                                series_id,
                                vol_num,
                                vol["vol_dir"],
                                vol["title"],
                                vol["subtitle"],
                                vol["summary"],
                                planned_pages,
                                vol["completed_pages"],
                                vol["status"],
                                vol["bgm_mood"],
                                vol["updated_at"],
                            ),
                        )

                        for p in vol["pages"]:
                            if not p["standalone"]:
                                conn.execute(
                                    """
                                    INSERT INTO pages(series_id, volume_number, page_number, title, narration, dialogue, prompt, image_rel_path, has_image, motion_config_json, bubbles_json)
                                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                    ON CONFLICT(series_id, volume_number, page_number) DO UPDATE SET
                                        title=excluded.title,
                                        narration=excluded.narration,
                                        dialogue=excluded.dialogue,
                                        prompt=excluded.prompt,
                                        image_rel_path=excluded.image_rel_path,
                                        has_image=excluded.has_image,
                                        motion_config_json=excluded.motion_config_json,
                                        bubbles_json=excluded.bubbles_json
                                    """,
                                    (
                                        series_id,
                                        vol_num,
                                        p["page_number"],
                                        p["title"],
                                        p["narration"],
                                        p["dialogue"],
                                        p["prompt"],
                                        p["image_rel_path"],
                                        p["has_image"],
                                        p["motion_config_json"],
                                        p["bubbles_json"],
                                    ),
                                )
                            else:
                                conn.execute(
                                    """
                                    INSERT INTO pages(series_id, volume_number, page_number, title, narration, dialogue, prompt, image_rel_path, has_image, motion_config_json)
                                    VALUES (?, ?, ?, ?, '', '', '', ?, 1, ?)
                                    ON CONFLICT(series_id, volume_number, page_number) DO UPDATE SET
                                        image_rel_path=excluded.image_rel_path,
                                        has_image=1
                                    """,
                                    (
                                        series_id,
                                        vol_num,
                                        p["page_number"],
                                        p["title"],
                                        p["image_rel_path"],
                                        p["motion_config_json"],
                                    ),
                                )
                    conn.execute(f"RELEASE SAVEPOINT {sp}")
                    succeeded_fps[dir_name] = fp
                    any_changed = True
                except Exception as exc:
                    conn.execute(f"ROLLBACK TO SAVEPOINT {sp}")
                    conn.execute(f"RELEASE SAVEPOINT {sp}")
                    SCAN_ERRORS[dir_name] = str(exc)[:200]
            conn.commit()
            _COMIC_FINGERPRINTS[cache_key] = succeeded_fps
        finally:
            conn.close()

    if any_changed:
        redis_mgr.delete_prefix("tangmange:series:all")
    return any_changed


def list_all_series(username: str = "admin") -> list[dict[str, Any]]:
    uname = (username or "admin").strip() or "admin"
    is_admin = uname == "admin"
    cache_key = f"tangmange:series:all:{uname}"
    cached = redis_mgr.get_json(cache_key)
    if cached is not None:
        return cached

    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT s.*, n.title AS source_book_title, n.chapter_count AS source_book_chapters,
                   b.series_id IS NOT NULL AS in_bookshelf,
                   COALESCE(p.volume_number, b.last_read_volume, 1) AS last_read_volume,
                   COALESCE(p.page_number, b.last_read_page, 1) AS last_read_page,
                   COALESCE(p.updated_at, 0) AS last_read_at
            FROM series s
            LEFT JOIN novels n ON s.source_book_id = n.book_id
            LEFT JOIN bookshelf b ON b.username = ? AND b.series_id = s.series_id
            LEFT JOIN reading_progress p ON p.rowid = (
                SELECT rowid FROM reading_progress WHERE username = ? AND series_id = s.series_id
                ORDER BY updated_at DESC, volume_number DESC LIMIT 1
            )
            ORDER BY s.updated_at DESC
            """,
            (uname, uname),
        ).fetchall()
        volumes_by_series: dict[str, list] = {}
        for v in conn.execute("""SELECT v.*, COALESCE((
                SELECT p.image_rel_path FROM pages p WHERE p.series_id = v.series_id
                AND p.volume_number = v.volume_number AND p.has_image = 1
                ORDER BY p.page_number LIMIT 1), s.cover_image) AS cover_thumb
                FROM volumes v JOIN series s USING(series_id) ORDER BY v.series_id, v.volume_number"""):
            volumes_by_series.setdefault(v["series_id"], []).append(dict(v))
        links_by_series: dict[str, list] = {}
        for link in conn.execute("""SELECT l.series_id, l.book_id, l.volume_number, l.chapter_file, l.relation_type,
                n.title AS book_title FROM novel_comic_links l JOIN novels n USING(book_id)
                ORDER BY l.series_id, l.volume_number"""):
            item = dict(link)
            links_by_series.setdefault(item.pop("series_id"), []).append(item)
        result = []
        for r in rows:
            sid = r["series_id"]
            result.append(
                {
                    "series_id": sid,
                    "title": r["title"],
                    "subtitle": r["subtitle"],
                    "author": r["author"],
                    "era": r["era"],
                    "tags": json.loads(r["tags_json"] or "[]"),
                    "cover_image": r["cover_image"],
                    "hero_image": r["hero_image"],
                    "heat_score": r["heat_score"],
                    "description": r["description"],
                    "chatgpt_thread_url": (r["chatgpt_thread_url"] if "chatgpt_thread_url" in r.keys() else "") if is_admin else "",
                    "source_book_id": r["source_book_id"] or "",
                    "source_book_title": r["source_book_title"] or "",
                    "source_book_chapters": int(r["source_book_chapters"] or 0),
                    "novel_links": links_by_series.get(sid, []),
                    "has_cover": pick_cover(COMICS_DIR / sid, min_size=1) is not None,
                    "in_bookshelf": bool(r["in_bookshelf"]),
                    "last_read_volume": r["last_read_volume"],
                    "last_read_page": r["last_read_page"],
                    "last_read_at": r["last_read_at"],
                    "volumes": volumes_by_series.get(sid, []),
                }
            )
        redis_mgr.set_json(cache_key, result, ex=30)
        return result
    finally:
        conn.close()


def get_volume_pages(series_id: str, volume_number: int, *, is_admin: bool = True) -> dict[str, Any]:
    conn = get_conn()
    try:
        vol = conn.execute(
            "SELECT * FROM volumes WHERE series_id = ? AND volume_number = ?",
            (series_id, volume_number),
        ).fetchone()
        rows = conn.execute(
            "SELECT * FROM pages WHERE series_id = ? AND volume_number = ? ORDER BY page_number ASC",
            (series_id, volume_number),
        ).fetchall()
        pages = []
        for r in rows:
            d = dict(r)
            if not is_admin:
                d["prompt"] = ""
            d["motion_config"] = json.loads(d.pop("motion_config_json", "{}") or "{}")
            d["bubbles"] = json.loads(d.pop("bubbles_json", "[]") or "[]")
            pages.append(d)
        return {
            "volume": dict(vol) if vol else None,
            "pages": pages,
        }
    finally:
        conn.close()


def save_reading_progress(
    series_id: str, volume_number: int, page_number: int, read_mode: str, username: str = "admin"
) -> bool:
    uname = (username or "admin").strip() or "admin"
    with _DB_LOCK, closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        # The reader renders actual page records, including script pages awaiting an image.
        # A volume's planned_pages is not a set of readable page numbers.
        if not conn.execute(
            "SELECT 1 FROM pages JOIN volumes USING (series_id, volume_number) "
            "WHERE series_id = ? AND volume_number = ? AND page_number = ?",
            (series_id, volume_number, page_number),
        ).fetchone():
            return False
        now = time.time()
        conn.execute(
            "INSERT OR IGNORE INTO users(username, password_hash, role, session_version, created_at) VALUES (?, '', 'reader', 0, ?)",
            (uname, now),
        )
        conn.execute(
            """
            INSERT INTO reading_progress(username, series_id, volume_number, page_number, read_mode, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(username, series_id, volume_number) DO UPDATE SET
                page_number=excluded.page_number,
                read_mode=excluded.read_mode,
                updated_at=excluded.updated_at
            """,
            (uname, series_id, volume_number, page_number, read_mode, now),
        )
        conn.execute(
            "UPDATE bookshelf SET last_read_volume = ?, last_read_page = ? WHERE username = ? AND series_id = ?",
            (volume_number, page_number, uname, series_id),
        )
    redis_mgr.set_json(
        f"tangmange:progress:{uname}:{series_id}",
        {"volume_number": volume_number, "page_number": page_number, "read_mode": read_mode},
    )
    redis_mgr.delete(f"tangmange:series:all:{uname}")
    return True


class LibraryItemNotFound(LookupError):
    """The requested catalog entry no longer exists."""


def _change_bookshelf(item_id: str, username: str, *, novel: bool, remove_only: bool) -> bool:
    """Return membership after a legacy toggle or an idempotent removal."""
    uname = (username or "admin").strip() or "admin"
    # All SQL identifiers come from these two fixed schemas, never from the request.
    table, catalog, key = ("novel_bookshelf", "novels", "book_id") if novel else ("bookshelf", "series", "series_id")
    marker = (f"{table}_off", f"{uname}::{item_id}")
    with _DB_LOCK, closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute(f"SELECT 1 FROM {catalog} WHERE {key} = ?", (item_id,)).fetchone():
            if remove_only:
                return False  # No such membership, and no arbitrary ID to propagate to peers.
            raise LibraryItemNotFound("未找到该作品")
        removed = conn.execute(f"DELETE FROM {table} WHERE username = ? AND {key} = ?", (uname, item_id)).rowcount
        added = not (removed or remove_only)
        now = time.time()
        if added:
            conn.execute(
                "INSERT OR IGNORE INTO users(username, password_hash, role, session_version, created_at) VALUES (?, '', 'reader', 0, ?)",
                (uname, now),
            )
            conn.execute(f"INSERT INTO {table}(username, {key}, added_at) VALUES (?, ?, ?)", (uname, item_id, now))
            conn.execute("DELETE FROM deleted_tombstones WHERE entity_type = ? AND entity_id = ?", marker)
        else:
            # Record an absent membership too: another replica may still have it.
            # A retry must not advance its timestamp and override a later intentional re-add.
            conn.execute(
                """
                INSERT INTO deleted_tombstones(entity_type, entity_id, deleted_at) VALUES (?, ?, ?)
                ON CONFLICT(entity_type, entity_id) DO UPDATE SET deleted_at = MAX(deleted_at, excluded.deleted_at)
                WHERE ?
                """,
                (*marker, now, removed),
            )
    if not novel:
        redis_mgr.delete(f"tangmange:series:all:{uname}")
    return added


def toggle_bookshelf(series_id: str, username: str = "admin") -> bool:
    return _change_bookshelf(series_id, username, novel=False, remove_only=False)


def remove_from_bookshelf(series_id: str, username: str) -> bool:
    return _change_bookshelf(series_id, username, novel=False, remove_only=True)


def update_page_motion(series_id: str, volume_number: int, page_number: int, motion_config: dict[str, Any]) -> None:
    with _DB_LOCK, closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""SELECT v.vol_dir FROM volumes v JOIN pages p USING(series_id, volume_number)
                              WHERE p.series_id=? AND p.volume_number=? AND p.page_number=?""",
                           (series_id, volume_number, page_number)).fetchone()
        if not row:
            raise ValueError("没有找到要修改的分镜")
        folder = assert_in_creation_workspace(COMICS_DIR / series_id)
        script_path = assert_in_creation_workspace(folder / row["vol_dir"] / "script.json")
        if not script_path.is_relative_to(folder) or not script_path.is_file():
            raise ValueError("本机缺少该卷的分镜脚本，未保存动效")
        if (script_path.parent / POLICY).is_file() or (script_path.parent / ACTIVE_EDITION).is_file():
            raise ValueError("审核卷的分镜不能原地改写；本次动效仅供预览")
        if motion_config.get("schema_version") == SCHEMA:
            raise ValueError("动态分镜须通过创作工坊逐页验收后发布")
        script = json.loads(script_path.read_text(encoding="utf-8"))
        page = next((p for p in script.get("pages", []) if int(p.get("page", -1)) == page_number), None)
        if page is None:
            raise ValueError("脚本中没有对应的分镜，未保存动效")
        page["motion_config"] = motion_config
        conn.execute("UPDATE pages SET motion_config_json=? WHERE series_id=? AND volume_number=? AND page_number=?",
                     (json.dumps(motion_config, ensure_ascii=False), series_id, volume_number, page_number))
        tmp = script_path.with_name(f".motion-{uuid4().hex}.tmp")
        try:
            tmp.write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(script_path)
        finally:
            tmp.unlink(missing_ok=True)
        # The workspace script is authoritative; the next scan also rebuilds its SQLite mirror.


def add_notification(title: str, body: str, series_id: str = "", volume_number: int = 0) -> int:
    now = time.time()
    with closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            """
            INSERT INTO notifications(title, body, series_id, volume_number, is_read, created_at)
            VALUES (?, ?, ?, ?, 0, ?)
            """,
            (title, body, series_id, volume_number, now),
        )
        nid = cur.lastrowid or 0
    redis_mgr.set_json(
        "tangmange:latest_notification",
        {"id": nid, "title": title, "body": body, "series_id": series_id, "volume_number": volume_number, "created_at": now},
        ex=3600,
    )
    return nid


def list_notifications() -> list[dict[str, Any]]:
    with closing(get_conn()) as conn:
        rows = conn.execute("SELECT * FROM notifications ORDER BY created_at DESC LIMIT 30").fetchall()
        return [dict(r) for r in rows]


def mark_notification_read(notification_id: int) -> bool:
    with closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        return conn.execute("UPDATE notifications SET is_read = 1 WHERE id = ?", (notification_id,)).rowcount == 1


def mark_notifications_read() -> None:
    with closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE notifications SET is_read = 1")


def create_new_series(
    series_id: str,
    title: str,
    subtitle: str,
    era: str = "大唐",
    tags: Optional[list[str]] = None,
    art_style_anchor: str = "2D hand-drawn Chinese ink and watercolor style, multi-panel Tang comic page with clean Chinese speech bubbles",
    first_vol_title: str = "第一卷：初章",
    first_vol_summary: str = "等待创作分镜与画页。",
    planned_pages: int = 22,
    source_book_id: str = "",
    chapter_file: str = "",
    owner_username: str = "admin",
) -> dict[str, Any]:
    safe_id = series_id.strip().lower()
    if not _SERIES_ID_RE.fullmatch(safe_id) or _WIN_RESERVED_NAME.fullmatch(safe_id):
        raise ValueError("剧集 ID 只能包含 1-64 位小写英文字母、数字、下划线或连字符，且不能为系统保留名")

    clean_source_book = source_book_id.strip()
    if not clean_source_book:
        raise ValueError("必须先在「小说中枢」创作并选定对应原著小说，才能新建漫改剧集")

    sync_novels_from_disk()
    with closing(get_conn()) as conn:
        novel_row = conn.execute("SELECT book_id FROM novels WHERE book_id = ?", (clean_source_book,)).fetchone()
        if not novel_row:
            raise ValueError(f"未在小说中枢统一库找到原著《{clean_source_book}》，请先在小说中枢创建该小说")

    series_dir = assert_in_creation_workspace(COMICS_DIR / safe_id)
    if (series_dir / "master_outline.json").exists():
        raise ValueError(f"漫画剧集 {safe_id} 已存在")

    series_dir.mkdir(parents=True, exist_ok=True)
    outline = {
        "series_id": safe_id,
        "title": title.strip(),
        "subtitle": subtitle.strip(),
        "author": (owner_username or "admin").strip() or "admin",
        "era": era.strip() or "大唐",
        "chatgpt_thread_url": "",
        "cover_image": "",
        "source_book_id": clean_source_book,
        "source_chapter_file": chapter_file.strip(),
        "owner_username": (owner_username or "admin").strip() or "admin",
        "tags": tags or ["古风", "手绘", "动态漫"],
        "art_style_anchor": art_style_anchor,
        "characters": {},
        "volumes": [
            {
                "volume": 1,
                "vol_dir": "vol_01",
                "title": first_vol_title,
                "planned_pages": max(20, int(planned_pages)),
                "summary": first_vol_summary,
            }
        ],
    }
    outline_path = assert_in_creation_workspace(series_dir / "master_outline.json")
    outline_path.write_text(json.dumps(outline, ensure_ascii=False, indent=2), encoding="utf-8")
    with _DB_LOCK, closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM deleted_tombstones WHERE entity_type = 'series' AND entity_id = ?", (safe_id,))
    sync_workspace_comics(force=True)
    add_notification(
        title=f"📖 小说《{clean_source_book}》已漫改建档",
        body=f"已在《唐漫阁》创建关联剧集《{title.strip()}》，共规划 {max(20, int(planned_pages))} 幕。",
        series_id=safe_id,
        volume_number=1,
    )
    return outline


def get_unified_user(username: str) -> Optional[dict[str, Any]]:
    with closing(get_conn()) as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        return dict(row) if row else None


def is_session_revoked(token: str) -> bool:
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with closing(get_conn()) as conn:
        row = conn.execute("SELECT 1 FROM revoked_sessions WHERE token_hash = ?", (token_hash,)).fetchone()
        return bool(row)


def get_auth_state(username: str, token_hash: str) -> tuple[Optional[dict[str, Any]], bool]:
    """Single indexed point lookup for user + revocation check without holding _DB_LOCK."""
    with closing(get_conn()) as conn:
        row = conn.execute(
            """
            SELECT u.username, u.role, u.session_version,
                   EXISTS(SELECT 1 FROM revoked_sessions r WHERE r.token_hash = ?) AS is_revoked
            FROM users u
            WHERE u.username = ?
            """,
            (token_hash, username),
        ).fetchone()
        if not row:
            rev = conn.execute("SELECT 1 FROM revoked_sessions WHERE token_hash = ?", (token_hash,)).fetchone()
            return None, bool(rev)
        return (
            {
                "username": row["username"],
                "role": row["role"],
                "session_version": int(row["session_version"] or 0),
            },
            bool(row["is_revoked"]),
        )


def _build_chapter_comic_map(
    conn: sqlite3.Connection,
    book_id: str,
    chapters: list[dict[str, Any]],
    links: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Map novel chapter files to their corresponding comic volume & page anchors."""
    if not links or not chapters:
        return {}
    primary = links[0]
    sid = primary["series_id"]
    vols = conn.execute(
        "SELECT volume_number, title, completed_pages, planned_pages FROM volumes WHERE series_id = ? ORDER BY volume_number ASC",
        (sid,),
    ).fetchall()
    vol_map = {int(v["volume_number"]): dict(v) for v in vols}
    declared = {}
    mapped_volumes = set()
    try:
        outline = load_json(assert_in_creation_workspace(COMICS_DIR / sid / "master_outline.json"))
        for volume in outline.get("volumes", []):
            number = int(volume["volume"])
            files = volume.get("source_chapter_files")
            if number not in vol_map or not isinstance(files, list) or not files or not all(isinstance(f, str) for f in files):
                continue
            mapped_volumes.add(number)
            page_count = int(vol_map[number]["planned_pages"])
            for index, chapter in enumerate(files):
                start = index * page_count // len(files) + 1
                end = max(start, (index + 1) * page_count // len(files))
                declared[chapter] = (number, start, end)
    except (KeyError, OSError, TypeError, ValueError):
        declared.clear()
        mapped_volumes.clear()
    changan_scene_ranges = {
        1: (1, 1, 4, "雪夜井边初遇 · 灶火暖姜汤"),
        2: (1, 2, 7, "雪林追兵与老井契约"),
        3: (1, 5, 8, "晨醒试探 · 装傻赖宿"),
        4: (1, 9, 15, "偷鸡炸灶 · 痛击恶仆"),
        5: (1, 16, 22, "除夕汤饼 · 一宿枣木簪"),
    }
    mapping: dict[str, dict[str, Any]] = {}
    for idx, ch in enumerate(chapters, start=1):
        fname = ch.get("chapter_file") or ch.get("filename") or ""
        if not fname:
            continue
        m = re.search(r"第(\d+)章", fname)
        cnum = int(m.group(1)) if m else idx
        if fname in declared:
            vnum, p_start, p_end = declared[fname]
            slabel = f"第{vnum}卷 · 对应动态漫"
        elif sid == "changan_fox" and cnum in changan_scene_ranges:
            vnum, p_start, p_end, slabel = changan_scene_ranges[cnum]
        else:
            vnum = max(1, (cnum - 1) // 5 + 1)
            p_start = ((cnum - 1) % 5) * 4 + 1
            p_end = p_start + 3
            slabel = f"第{vnum}卷 · 对应动态漫"
        vinfo = vol_map.get(vnum, {})
        if not vinfo or vnum in mapped_volumes and fname not in declared:
            continue
        completed = int(vinfo.get("completed_pages") or 0)
        mapping[fname] = {
            "series_id": sid,
            "series_title": primary.get("series_title", ""),
            "volume_number": vnum,
            "volume_title": vinfo.get("title", f"第{vnum}卷"),
            "page_start": p_start if completed >= p_start else 1,
            "page_end": min(completed, p_end) if completed > 0 else p_end,
            "completed_pages": completed,
            "scene_label": slabel,
        }
    return mapping


def delete_comic_series_safe(series_id: str, confirm_title: str = "") -> dict[str, Any]:
    """Safely move a comic series workspace directory into .trash and cascade-delete DB rows."""
    if not re.fullmatch(r"[\w-]+", series_id):
        raise ValueError("剧集 ID 无效")
    moved_to: Optional[Path] = None
    with _DB_LOCK, closing(get_conn()) as conn:
        try:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT title FROM series WHERE series_id = ?", (series_id,)).fetchone()
                if not row:
                    raise LibraryItemNotFound("未找到该漫画剧集，未移动任何文件")
                title = row["title"]
                if not isinstance(confirm_title, str) or not confirm_title.strip() or confirm_title not in (title, series_id):
                    raise ValueError(f"确认失败：请输入完整漫画名「{title}」或 ID「{series_id}」")

                root = COMICS_DIR.resolve()
                series_dir = root / series_id
                trash_root = root.parent / ".trash"
                trash_dir = trash_root / "comics"
                if any(assert_in_creation_workspace(path) != path for path in (series_dir, trash_root, trash_dir)):
                    raise PermissionError("漫画或回收站目录指向其他位置，已取消删除")
                if series_dir.exists():
                    if not series_dir.is_dir():
                        raise ValueError("漫画工作区不是目录，已取消删除")
                    trash_dir.mkdir(parents=True, exist_ok=True)
                    dest = trash_dir / f"{series_id}_deleted_{uuid4().hex}"
                    # Same-filesystem rename: never copy or partially move a workspace.
                    series_dir.rename(dest)
                    moved_to = dest
                conn.execute("DELETE FROM series WHERE series_id = ?", (series_id,))
                conn.execute(
                    "INSERT OR REPLACE INTO deleted_tombstones(entity_type, entity_id, deleted_at) VALUES ('series', ?, ?)",
                    (series_id, time.time()),
                )
        except Exception:
            # The connection context has rolled back (including failed commits).
            if moved_to is not None:
                try:
                    if series_dir.exists() or series_dir.is_symlink():
                        raise FileExistsError(series_dir)
                    moved_to.rename(series_dir)
                except OSError as restore_error:
                    raise RuntimeError(f"删除未完成且原目录无法还原；文件保留在 .trash/comics/{moved_to.name}，请手动恢复") from restore_error
            raise
    fps = _COMIC_FINGERPRINTS.get((str(DB_PATH), str(COMICS_DIR)))
    if fps is not None:
        fps.pop(series_id, None)
    redis_mgr.delete_prefix("tangmange:series:all")
    message = f"漫画《{title}》已移入回收站并解除关联" if moved_to else f"漫画《{title}》记录已删除，本机没有对应的工作目录"
    return {"ok": True, "series_id": series_id, "title": title, "trash_path": str(moved_to or ""), "message": message}


def delete_novel_chapter_safe(book_id: str, chapter_file: str) -> dict[str, Any]:
    """Safely move a novel chapter .md file into 01_正文/.trash and remove DB chapter row."""
    import shutil

    clean_book = (book_id or "").strip()
    clean_file = (chapter_file or "").strip()
    if (
        not clean_book
        or not clean_file
        or clean_book in (".", "..")
        or clean_book.startswith(".")
        or any(sep in clean_book for sep in ("/", "\\", "\x00"))
        or any(sep in clean_file for sep in ("/", "\\", "\x00"))
        or clean_file in (".", "..")
    ):
        raise ValueError("缺少合法的作品编号或章节文件名")
    novels_root = NOVELS_DIR.resolve()
    bdir = (novels_root / clean_book).resolve()
    if not bdir.is_relative_to(novels_root) or bdir == novels_root or not bdir.is_dir():
        raise ValueError(f"未找到作品：{clean_book}")
    chapters_dir = bdir / "01_正文"
    matches = [p for p in chapters_dir.rglob("*.md") if p.name == clean_file and not any(part.startswith(".") for part in p.relative_to(chapters_dir).parts)] if chapters_dir.exists() else []
    if not matches:
        raise ValueError(f"未找到章节：{clean_file}")
    trash_dir = chapters_dir / ".trash"
    trash_dir.mkdir(parents=True, exist_ok=True)
    for src in matches:
        dest = trash_dir / f"{src.stem}_deleted_{int(time.time())}{src.suffix}"
        shutil.move(str(src), str(dest))
    with _DB_LOCK, closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM novel_chapters WHERE book_id = ? AND chapter_file = ?", (clean_book, clean_file))
        conn.execute(
            "INSERT OR REPLACE INTO deleted_tombstones(entity_type, entity_id, deleted_at) VALUES ('novel_chapter', ?, ?)",
            (f"{clean_book}::{clean_file}", time.time()),
        )
        remaining = conn.execute("SELECT COALESCE(SUM(word_count), 0) AS wc, COUNT(*) AS cnt FROM novel_chapters WHERE book_id = ?", (clean_book,)).fetchone()
        conn.execute("UPDATE novels SET chapter_count = ?, word_count = ?, updated_at = ? WHERE book_id = ?", (remaining["cnt"], remaining["wc"], time.time(), clean_book))
    _NOVEL_FINGERPRINTS.pop((str(DB_PATH), str(NOVELS_DIR)), None)
    redis_mgr.delete_prefix("tangmange:series:all")
    return {"ok": True, "book_id": clean_book, "file": clean_file, "message": f"章节 {clean_file} 已安全移入回收站"}


def toggle_novel_bookshelf(book_id: str, username: str = "admin") -> bool:
    return _change_bookshelf(book_id, username, novel=True, remove_only=False)


def remove_from_novel_bookshelf(book_id: str, username: str) -> bool:
    return _change_bookshelf(book_id, username, novel=True, remove_only=True)


def _seed_novel_bookshelf(conn: sqlite3.Connection, username: str, now: float) -> None:
    conn.execute(
        """
        INSERT OR IGNORE INTO novel_bookshelf(username, book_id, added_at)
        SELECT ?, book_id, ? FROM novels n WHERE NOT EXISTS (
            SELECT 1 FROM deleted_tombstones WHERE entity_type = 'novel_bookshelf_off'
            AND entity_id = ? || '::' || n.book_id
        )
        """,
        (username, now, username),
    )


_SEEDED_USERS: set[str] = set()


def seed_user_default_bookshelf_once(username: str) -> None:
    """Lazily seed a reader's bookshelf once (skip if they ever removed items themselves)."""
    uname = (username or "").strip()
    if not uname or uname in _SEEDED_USERS:
        return
    with closing(get_conn()) as conn:
        has_rows = conn.execute(
            "SELECT (SELECT COUNT(*) FROM novel_bookshelf WHERE username = ?) + (SELECT COUNT(*) FROM bookshelf WHERE username = ?)",
            (uname, uname),
        ).fetchone()[0]
        has_tomb = conn.execute(
            "SELECT 1 FROM deleted_tombstones WHERE entity_type IN ('novel_bookshelf_off', 'bookshelf_off') AND instr(entity_id, ?) = 1 LIMIT 1",
            (f"{uname}::",),
        ).fetchone()
    _SEEDED_USERS.add(uname)
    if not has_rows and not has_tomb:
        seed_user_default_bookshelf(uname)


def seed_user_default_bookshelf(username: str) -> None:
    """Seed existing published novels & series into a newly registered user's personal bookshelf."""
    uname = (username or "").strip()
    if not uname:
        return
    now = time.time()
    with closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT OR IGNORE INTO users(username, password_hash, role, session_version, created_at) VALUES (?, '', 'reader', 0, ?)",
            (uname, now),
        )
        if conn.execute("SELECT COUNT(*) FROM novel_bookshelf WHERE username = ?", (uname,)).fetchone()[0] == 0:
            _seed_novel_bookshelf(conn, uname, now)
        if conn.execute("SELECT COUNT(*) FROM bookshelf WHERE username = ?", (uname,)).fetchone()[0] == 0:
            conn.execute(
                """
                INSERT OR IGNORE INTO bookshelf(username, series_id, added_at)
                SELECT ?, series_id, ? FROM series s WHERE NOT EXISTS (
                    SELECT 1 FROM deleted_tombstones WHERE entity_type = 'bookshelf_off'
                    AND entity_id = ? || '::' || s.series_id
                )
                """,
                (uname, now, uname),
            )
    redis_mgr.delete(f"tangmange:series:all:{uname}")


def save_novel_reading_progress(
    book_id: str,
    chapter_file: str,
    read_percent: int = 0,
    char_offset: int = 0,
    scroll_ratio: float = 0.0,
    username: str = "admin",
) -> bool:
    uname = (username or "admin").strip() or "admin"
    pct = max(0, min(100, int(read_percent or 0)))
    coff = max(0, int(char_offset or 0))
    srat = max(0.0, min(1.0, float(scroll_ratio or 0.0)))
    now = time.time()
    with closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        chapter = conn.execute(
            "SELECT 1 FROM novel_chapters WHERE book_id = ? AND chapter_file = ?", (book_id, chapter_file)
        ).fetchone()
        if not chapter:
            return False
        conn.execute(
            """
            INSERT INTO novel_chapter_progress(username, book_id, chapter_file, read_percent, char_offset, scroll_ratio, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(username, book_id, chapter_file) DO UPDATE SET
                read_percent=MAX(novel_chapter_progress.read_percent, excluded.read_percent),
                char_offset=excluded.char_offset,
                scroll_ratio=excluded.scroll_ratio,
                updated_at=excluded.updated_at
            """,
            (uname, book_id, chapter_file, pct, coff, srat, now),
        )
        cur = conn.execute(
            "SELECT 1 FROM novel_bookshelf WHERE username = ? AND book_id = ?",
            (uname, book_id),
        ).fetchone()
        if cur:
            conn.execute(
                """
                UPDATE novel_bookshelf
                SET last_read_chapter = ?, last_read_percent = ?, last_char_offset = ?, last_read_at = ?
                WHERE username = ? AND book_id = ?
                """,
                (chapter_file, pct, coff, now, uname, book_id),
            )
        return True


def get_user_novel_progress_map(username: str = "admin", book_id: str = "") -> dict[str, Any]:
    """Return per-user chapter progress map and latest read position for one or all books."""
    uname = (username or "admin").strip() or "admin"
    with closing(get_conn()) as conn:
        if book_id:
            rows = conn.execute(
                """
                SELECT book_id, chapter_file, read_percent, char_offset, scroll_ratio, updated_at
                FROM novel_chapter_progress
                WHERE username = ? AND book_id = ?
                ORDER BY updated_at DESC
                """,
                (uname, book_id),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT book_id, chapter_file, read_percent, char_offset, scroll_ratio, updated_at
                FROM novel_chapter_progress
                WHERE username = ?
                ORDER BY updated_at DESC
                """,
                (uname,),
            ).fetchall()
        by_book: dict[str, dict[str, Any]] = {}
        for r in rows:
            bid = r["book_id"]
            bentry = by_book.setdefault(
                bid,
                {
                    "last_read_chapter": r["chapter_file"],
                    "last_read_percent": int(r["read_percent"] or 0),
                    "last_char_offset": int(r["char_offset"] or 0),
                    "last_scroll_ratio": float(r["scroll_ratio"] or 0.0),
                    "last_read_at": float(r["updated_at"] or 0.0),
                    "chapters": {},
                },
            )
            bentry["chapters"][r["chapter_file"]] = {
                "read_percent": int(r["read_percent"] or 0),
                "char_offset": int(r["char_offset"] or 0),
                "scroll_ratio": float(r["scroll_ratio"] or 0.0),
                "updated_at": float(r["updated_at"] or 0.0),
            }
        return by_book.get(book_id, {"last_read_chapter": "", "last_read_percent": 0, "last_char_offset": 0, "last_scroll_ratio": 0.0, "last_read_at": 0.0, "chapters": {}}) if book_id else by_book


def list_novels_catalog(username: str = "admin") -> list[dict[str, Any]]:
    """Return all novels from unified DB along with chapters, bookshelf status, per-user progress, and comic mappings."""
    uname = (username or "admin").strip() or "admin"
    progress_by_book = get_user_novel_progress_map(uname)
    with closing(get_conn()) as conn:
        novels = conn.execute("SELECT * FROM novels ORDER BY updated_at DESC").fetchall()
        shelf_rows = {
            r["book_id"]: dict(r)
            for r in conn.execute("SELECT * FROM novel_bookshelf WHERE username = ?", (uname,)).fetchall()
        }
        out: list[dict[str, Any]] = []
        for n in novels:
            bid = n["book_id"]
            chapters = conn.execute(
                "SELECT chapter_file, chapter_title, volume_name, word_count, chapter_order FROM novel_chapters WHERE book_id = ? ORDER BY chapter_order ASC",
                (bid,),
            ).fetchall()
            links = conn.execute(
                """
                SELECT l.series_id, l.volume_number, l.chapter_file, l.relation_type, s.title AS series_title, s.cover_image
                FROM novel_comic_links l
                JOIN series s ON s.series_id = l.series_id
                WHERE l.book_id = ?
                ORDER BY l.created_at DESC
                """,
                (bid,),
            ).fetchall()
            links_list = [dict(l) for l in links]
            chap_dicts = [dict(c) for c in chapters]
            shelf_info = shelf_rows.get(bid) or {}
            prog_info = progress_by_book.get(bid) or {}
            last_ch = prog_info.get("last_read_chapter") or shelf_info.get("last_read_chapter", "")
            last_pct = prog_info.get("last_read_percent") if prog_info else int(shelf_info.get("last_read_percent") or 0)
            last_off = prog_info.get("last_char_offset") if prog_info else int(shelf_info.get("last_char_offset") or 0)
            last_srat = prog_info.get("last_scroll_ratio", 0.0) if prog_info else 0.0
            d = dict(n)
            d["recent_chapters"] = list(reversed(chap_dicts[-20:]))
            d["linked_comics"] = links_list
            d["in_bookshelf"] = bid in shelf_rows
            d["last_read_chapter"] = last_ch
            d["last_read_percent"] = int(last_pct or 0)
            d["last_char_offset"] = int(last_off or 0)
            d["last_scroll_ratio"] = float(last_srat or 0.0)
            d["chapter_progress_map"] = prog_info.get("chapters", {})
            d["chapter_comic_map"] = _build_chapter_comic_map(conn, bid, chap_dicts, links_list)
            out.append(d)
        return out


def get_db_summary() -> dict[str, Any]:
    with closing(get_conn()) as conn:
        tables = [
            "users",
            "novels",
            "novel_chapters",
            "series",
            "volumes",
            "pages",
            "novel_comic_links",
            "bookshelf",
            "novel_bookshelf",
            "novel_chapter_progress",
            "reading_progress",
            "notifications",
            "deleted_tombstones",
        ]
        counts = {}
        for tbl in tables:
            try:
                counts[tbl] = int(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
            except Exception:
                counts[tbl] = -1
        return {"db_path": str(DB_PATH), "tables": counts}


def update_series_thread_url(series_id: str, thread_url: str) -> None:
    series_dir = assert_in_creation_workspace(COMICS_DIR / series_id)
    outline_path = assert_in_creation_workspace(series_dir / "master_outline.json")
    if not outline_path.exists():
        raise ValueError(f"未找到剧集 {series_id}")
    outline = json.loads(outline_path.read_text(encoding="utf-8"))
    outline["chatgpt_thread_url"] = thread_url.strip()
    outline_path.write_text(json.dumps(outline, ensure_ascii=False, indent=2), encoding="utf-8")
    sync_workspace_comics()
