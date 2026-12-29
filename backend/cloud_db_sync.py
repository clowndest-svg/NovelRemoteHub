"""Bidirectional Local <-> Cloud SQLite DB Sync & Automatic Cloud DB Failover."""
from contextlib import closing
import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

from backend.comic_publication import EDITION_DIR
from backend.config import COMICS_DIR, DB_PATH, IS_CLOUD, NOVEL_DATA_DIR
from backend.db import (
    _AUTH_USERS_LOCK,
    _DB_LOCK,
    _ensure_default_admin,
    add_notification,
    get_conn,
    init_db,
    sync_auth_users_json,
)
from backend.redis_mgr import redis_mgr

CLOUD_BASE_URL = os.environ.get("CLOUD_HUB_ORIGIN", "https://scientificexploration.art").rstrip("/")
_SYNC_STOP = threading.Event()
_SYNC_THREAD: Optional[threading.Thread] = None
_SYNC_LOCK = threading.Lock()

_HEALTH_CACHE_LOCK = threading.Lock()
_HEALTH_CACHE: dict[str, tuple[float, bool]] = {}
_HEALTH_CACHE_TTL = 5.0

_CORRUPT_STRIKES: dict[str, tuple[int, float]] = {}
_CORRUPT_CONFIRM_COUNT = 3
_CORRUPT_CONFIRM_INTERVAL = 30.0

_STATUS_RANK = {"pending": 0, "in_progress": 1, "completed": 2}

SYNC_STATE: dict[str, Any] = {
    "db_mode": "cloud_primary" if IS_CLOUD else "local_primary",
    "last_sync_at": 0.0,
    "last_sync_ok": False,
    "last_error": "",
}


def invalidate_db_health_cache() -> None:
    with _HEALTH_CACHE_LOCK:
        _HEALTH_CACHE.clear()


def _clamp_ts(val: Any, now: float) -> float:
    try:
        ts = float(val or 0.0)
    except (TypeError, ValueError):
        return 0.0
    if ts < 0.0:
        return 0.0
    if ts > now + 300.0:
        return now
    return ts


def _ro_sqlite_uri(path: Path) -> str:
    return "file:" + urllib.parse.quote(path.resolve().as_posix(), safe="/:") + "?mode=ro"


def probe_local_db() -> str:
    """Classify local SQLite state into 'ok', 'busy', or 'corrupt'. OperationalError is NEVER 'corrupt'."""
    try:
        if not DB_PATH.exists():
            return "corrupt"
        if DB_PATH.stat().st_size == 0:
            return "corrupt"
    except OSError:
        return "busy"
    conn = None
    try:
        conn = sqlite3.connect(_ro_sqlite_uri(DB_PATH), uri=True, timeout=3, check_same_thread=False)
        conn.execute("SELECT 1 FROM users LIMIT 1").fetchone()
        conn.execute("SELECT 1 FROM series LIMIT 1").fetchone()
        conn.execute("SELECT 1 FROM novels LIMIT 1").fetchone()
        return "ok"
    except sqlite3.OperationalError:
        return "busy"
    except sqlite3.DatabaseError as exc:
        msg = str(exc).lower()
        if any(k in msg for k in ("malformed", "not a database", "corrupt", "file is encrypted")):
            return "corrupt"
        return "busy"
    except OSError:
        return "busy"
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _quick_check_confirms_corrupt() -> bool:
    """Confirm database corruption with PRAGMA quick_check on a read-only connection."""
    if not DB_PATH.exists():
        return True
    try:
        if DB_PATH.stat().st_size == 0:
            return True
    except OSError:
        return False
    conn = None
    try:
        conn = sqlite3.connect(_ro_sqlite_uri(DB_PATH), uri=True, timeout=3, check_same_thread=False)
        res = conn.execute("PRAGMA quick_check").fetchone()
        return res != ("ok",)
    except sqlite3.OperationalError:
        return False
    except sqlite3.DatabaseError as exc:
        msg = str(exc).lower()
        return any(k in msg for k in ("malformed", "not a database", "corrupt", "file is encrypted"))
    except OSError:
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def is_local_db_healthy(*, force: bool = False) -> bool:
    """Cached 5s local DB health probe; immediately returns False if DB_PATH does not exist."""
    db_key = str(DB_PATH)
    if not DB_PATH.exists():
        with _HEALTH_CACHE_LOCK:
            _HEALTH_CACHE.pop(db_key, None)
        return False
    now = time.monotonic()
    if not force:
        with _HEALTH_CACHE_LOCK:
            cached = _HEALTH_CACHE.get(db_key)
            if cached is not None and (now - cached[0]) < _HEALTH_CACHE_TTL:
                return cached[1]
    healthy = probe_local_db() == "ok"
    with _HEALTH_CACHE_LOCK:
        _HEALTH_CACHE[db_key] = (now, healthy)
    return healthy


def _volume_key(row):
    return row["series_id"], int(row["volume_number"])


def _versioned_volumes(pages):
    result = set()
    for page in pages:
        parts = str(page.get("image_rel_path") or "").rsplit("/", 2)
        if len(parts) == 3 and EDITION_DIR.fullmatch(parts[1]):
            result.add(_volume_key(page))
    return result


def _read_bridge_token() -> str:
    for p in (NOVEL_DATA_DIR / "auth_token", DB_PATH.parent / "auth_token"):
        if p.exists():
            val = p.read_text(encoding="utf-8").strip()
            if val:
                return val
    for cfg_path in (NOVEL_DATA_DIR / ".bridge-config.json", Path(r"D:\RuanJian\NovelRemoteHub\.bridge-config.json")):
        if cfg_path.exists():
            try:
                tok = str(json.loads(cfg_path.read_text(encoding="utf-8")).get("token") or "").strip()
                if tok:
                    return tok
            except Exception:
                pass
    return ""


def _local_authoritative_series() -> set[str]:
    result: set[str] = set()
    if not COMICS_DIR.exists():
        return result
    try:
        for entry in COMICS_DIR.iterdir():
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            outline_path = entry / "master_outline.json"
            if outline_path.is_file():
                result.add(entry.name)
                try:
                    data = json.loads(outline_path.read_text(encoding="utf-8-sig"))
                    if isinstance(data, dict) and isinstance(data.get("series_id"), str) and data["series_id"].strip():
                        result.add(data["series_id"].strip())
                except Exception:
                    pass
    except OSError:
        pass
    return result


def export_db_snapshot() -> dict[str, Any]:
    """Export relational unified_hub.db tables as a consistent read-only JSON snapshot."""
    tables = [
        "users",
        "revoked_sessions",
        "novels",
        "novel_chapters",
        "series",
        "volumes",
        "pages",
        "bookshelf",
        "novel_bookshelf",
        "novel_chapter_progress",
        "reading_progress",
        "novel_comic_links",
        "notifications",
        "deleted_tombstones",
    ]
    now = int(time.time())
    conn = get_conn()
    try:
        conn.execute("BEGIN DEFERRED")
        data: dict[str, list[dict[str, Any]]] = {}
        for tbl in tables:
            try:
                if tbl == "revoked_sessions":
                    rows = conn.execute(
                        "SELECT * FROM revoked_sessions WHERE expires_at = 0 OR expires_at > ?",
                        (now,),
                    ).fetchall()
                else:
                    rows = conn.execute(f"SELECT * FROM {tbl}").fetchall()
                data[tbl] = [dict(r) for r in rows]
            except Exception:
                data[tbl] = []
        editions = _versioned_volumes(data["pages"])
        for table in ("volumes", "pages"):
            data[table] = [row for row in data[table] if _volume_key(row) not in editions]
        return {"ok": True, "exported_at": time.time(), "tables": data}
    finally:
        conn.close()


def merge_db_snapshot(snapshot: dict[str, Any]) -> dict[str, int]:
    """Merge a cloud or local DB snapshot cleanly with FK integrity, local catalog authority, and anti-rollback."""
    tables = snapshot.get("tables") or {}
    merged: dict[str, int] = {}
    now = time.time()
    local_series = _local_authoritative_series()
    users_changed = False

    with _AUTH_USERS_LOCK:
        with _DB_LOCK:
            conn = get_conn()
            try:
                conn.execute("BEGIN IMMEDIATE")
                _ensure_default_admin(conn)

                # 1. Users (strict tuple (session_version, updated_at) comparison; never accept pushed role escalation)
                for u in tables.get("users", []):
                    uname = u.get("username")
                    if not uname or not isinstance(uname, str):
                        continue
                    safe_role = "admin" if uname == "admin" else "reader"
                    in_ver = int(u.get("session_version") or 0)
                    in_upd_raw = u.get("updated_at")
                    in_upd = _clamp_ts(in_upd_raw, now) if in_upd_raw is not None else 0.0
                    in_hash = str(u.get("password_hash") or "")
                    cur = conn.execute("SELECT * FROM users WHERE username = ?", (uname,)).fetchone()
                    if not cur:
                        conn.execute(
                            """
                            INSERT INTO users(username, password_hash, role, session_version, created_by, created_at, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                uname,
                                in_hash,
                                safe_role,
                                in_ver,
                                u.get("created_by", ""),
                                _clamp_ts(u.get("created_at"), now) or now,
                                in_upd if in_upd_raw is not None else None,
                            ),
                        )
                        users_changed = True
                    else:
                        cur_ver = int(cur["session_version"] or 0)
                        cur_upd = float(cur["updated_at"] or 0.0)
                        if (in_ver, in_upd) > (cur_ver, cur_upd) or (in_hash and not cur["password_hash"]):
                            conn.execute(
                                """
                                UPDATE users SET password_hash=?, role=?, session_version=?, updated_at=?
                                WHERE username=?
                                """,
                                (
                                    in_hash or cur["password_hash"],
                                    safe_role,
                                    max(in_ver, cur_ver),
                                    in_upd if in_upd_raw is not None else cur["updated_at"],
                                    uname,
                                ),
                            )
                            users_changed = True
                merged["users"] = len(tables.get("users", []))

                # 2. Revoked sessions (prune expired + skip expired incoming)
                conn.execute("DELETE FROM revoked_sessions WHERE expires_at > 0 AND expires_at <= ?", (int(now),))
                for rs in tables.get("revoked_sessions", []):
                    exp = int(rs.get("expires_at") or 0)
                    if rs.get("token_hash") and (exp == 0 or exp > now):
                        conn.execute(
                            "INSERT OR IGNORE INTO revoked_sessions(token_hash, username, expires_at, revoked_at) VALUES (?, ?, ?, ?)",
                            (rs["token_hash"], rs.get("username", ""), exp, _clamp_ts(rs.get("revoked_at"), now)),
                        )

                # 0. Merge deletion tombstones cleanly so deletions never resurrect across Local <-> Cloud sync
                tomb_map: dict[tuple[str, str], float] = {}
                for row in conn.execute("SELECT entity_type, entity_id, deleted_at FROM deleted_tombstones").fetchall():
                    tomb_map[(row["entity_type"], row["entity_id"])] = float(row["deleted_at"] or 0.0)
                for tb in tables.get("deleted_tombstones", []):
                    et, eid = tb.get("entity_type"), tb.get("entity_id")
                    dt = _clamp_ts(tb.get("deleted_at"), now)
                    if not et or not eid or dt <= 0.0:
                        continue
                    tomb_map[(et, eid)] = max(tomb_map.get((et, eid), 0.0), dt)
                    conn.execute(
                        """
                        INSERT INTO deleted_tombstones(entity_type, entity_id, deleted_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(entity_type, entity_id) DO UPDATE SET
                            deleted_at=MAX(deleted_tombstones.deleted_at, excluded.deleted_at)
                        """,
                        (et, eid, dt),
                    )
                for (et, eid), dt in tomb_map.items():
                    if et == "novel":
                        conn.execute("DELETE FROM novels WHERE book_id = ? AND COALESCE(updated_at, 0) <= ?", (eid, dt))
                    elif et == "series":
                        conn.execute("DELETE FROM series WHERE series_id = ? AND COALESCE(updated_at, 0) <= ?", (eid, dt))
                    elif et == "novel_chapter" and "::" in eid:
                        bk, chf = eid.split("::", 1)
                        conn.execute("DELETE FROM novel_chapters WHERE book_id = ? AND chapter_file = ? AND COALESCE(updated_at, 0) <= ?", (bk, chf, dt))
                    elif et == "bookshelf_off" and "::" in eid:
                        un, sid = eid.split("::", 1)
                        conn.execute("DELETE FROM bookshelf WHERE username = ? AND series_id = ? AND COALESCE(added_at, 0) <= ?", (un, sid, dt))
                    elif et == "novel_bookshelf_off" and "::" in eid:
                        un, bk = eid.split("::", 1)
                        conn.execute("DELETE FROM novel_bookshelf WHERE username = ? AND book_id = ? AND COALESCE(added_at, 0) <= ?", (un, bk, dt))

                # 3. Novels
                for n in tables.get("novels", []):
                    bid = n.get("book_id")
                    n_upd = _clamp_ts(n.get("updated_at"), now)
                    if not bid or tomb_map.get(("novel", bid), 0.0) >= n_upd:
                        continue
                    owner = n.get("owner_username") or "admin"
                    conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role) VALUES (?, '', 'reader')", (owner,))
                    conn.execute(
                        """
                        INSERT INTO novels(book_id, title, author, genre, novel_type, description, chapter_count, word_count, owner_username, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(book_id) DO UPDATE SET
                            title=CASE WHEN excluded.updated_at >= COALESCE(novels.updated_at, 0) THEN excluded.title ELSE novels.title END,
                            author=CASE WHEN excluded.updated_at >= COALESCE(novels.updated_at, 0) THEN excluded.author ELSE novels.author END,
                            genre=CASE WHEN excluded.updated_at >= COALESCE(novels.updated_at, 0) THEN excluded.genre ELSE novels.genre END,
                            description=CASE WHEN excluded.updated_at >= COALESCE(novels.updated_at, 0) AND excluded.description != '' THEN excluded.description ELSE novels.description END,
                            chapter_count=MAX(novels.chapter_count, excluded.chapter_count),
                            word_count=MAX(novels.word_count, excluded.word_count),
                            updated_at=MAX(COALESCE(novels.updated_at, 0), COALESCE(excluded.updated_at, 0))
                        """,
                        (
                            bid,
                            n.get("title", bid),
                            n.get("author", "作者"),
                            n.get("genre", ""),
                            n.get("novel_type", "million_long"),
                            n.get("description", ""),
                            int(n.get("chapter_count") or 0),
                            int(n.get("word_count") or 0),
                            owner,
                            n_upd,
                        ),
                    )
                merged["novels"] = len(tables.get("novels", []))

                # 4. Novel chapters
                existing_novels = {r["book_id"] for r in conn.execute("SELECT book_id FROM novels").fetchall()}
                for nc in tables.get("novel_chapters", []):
                    if nc.get("book_id") in existing_novels and nc.get("chapter_file"):
                        nc_upd = _clamp_ts(nc.get("updated_at"), now)
                        if tomb_map.get(("novel_chapter", f"{nc['book_id']}::{nc['chapter_file']}"), 0.0) >= nc_upd:
                            continue
                        conn.execute(
                            """
                            INSERT INTO novel_chapters(book_id, volume_name, chapter_file, chapter_title, chapter_order, word_count, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(book_id, chapter_file) DO UPDATE SET
                                volume_name=CASE WHEN excluded.updated_at >= COALESCE(novel_chapters.updated_at, 0) THEN excluded.volume_name ELSE novel_chapters.volume_name END,
                                chapter_title=CASE WHEN excluded.updated_at >= COALESCE(novel_chapters.updated_at, 0) THEN excluded.chapter_title ELSE novel_chapters.chapter_title END,
                                chapter_order=CASE WHEN excluded.updated_at >= COALESCE(novel_chapters.updated_at, 0) THEN excluded.chapter_order ELSE novel_chapters.chapter_order END,
                                word_count=CASE WHEN excluded.updated_at >= COALESCE(novel_chapters.updated_at, 0) THEN excluded.word_count ELSE novel_chapters.word_count END,
                                updated_at=MAX(COALESCE(novel_chapters.updated_at, 0), COALESCE(excluded.updated_at, 0))
                            """,
                            (
                                nc["book_id"],
                                nc.get("volume_name", "第一卷"),
                                nc["chapter_file"],
                                nc.get("chapter_title", ""),
                                int(nc.get("chapter_order") or 0),
                                int(nc.get("word_count") or 0),
                                nc_upd,
                            ),
                        )

                # 5. Series (local master_outline.json is authoritative; remote-only series merge cleanly)
                for s in tables.get("series", []):
                    sid = s.get("series_id")
                    if not sid or sid in local_series:
                        continue
                    s_upd = _clamp_ts(s.get("updated_at"), now)
                    if tomb_map.get(("series", sid), 0.0) >= s_upd:
                        continue
                    src_bk = s.get("source_book_id")
                    if src_bk and src_bk not in existing_novels:
                        src_bk = None
                    owner = s.get("owner_username") or "admin"
                    conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role) VALUES (?, '', 'reader')", (owner,))
                    conn.execute(
                        """
                        INSERT INTO series(series_id, title, subtitle, author, era, tags_json, cover_image, hero_image, heat_score, description, chatgpt_thread_url, source_book_id, owner_username, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(series_id) DO UPDATE SET
                            title=CASE WHEN excluded.updated_at >= COALESCE(series.updated_at, 0) THEN excluded.title ELSE series.title END,
                            subtitle=CASE WHEN excluded.updated_at >= COALESCE(series.updated_at, 0) THEN excluded.subtitle ELSE series.subtitle END,
                            cover_image=CASE WHEN excluded.updated_at >= COALESCE(series.updated_at, 0) AND excluded.cover_image != '' THEN excluded.cover_image ELSE series.cover_image END,
                            chatgpt_thread_url=CASE WHEN excluded.chatgpt_thread_url != '' THEN excluded.chatgpt_thread_url ELSE series.chatgpt_thread_url END,
                            source_book_id=COALESCE(excluded.source_book_id, series.source_book_id),
                            updated_at=MAX(COALESCE(series.updated_at, 0), COALESCE(excluded.updated_at, 0))
                        """,
                        (
                            sid,
                            s.get("title", sid),
                            s.get("subtitle", ""),
                            s.get("author", "Antigravity × ChatGPT"),
                            s.get("era", "大唐"),
                            s.get("tags_json", "[]"),
                            s.get("cover_image", ""),
                            s.get("hero_image", ""),
                            s.get("heat_score", "289.6万"),
                            s.get("description", ""),
                            s.get("chatgpt_thread_url", ""),
                            src_bk,
                            owner,
                            s_upd,
                        ),
                    )
                merged["series"] = len(tables.get("series", []))

                # 6. Volumes & Pages (skip local authoritative series and dynamic editions)
                edition_rows = conn.execute(
                    "SELECT series_id,volume_number,image_rel_path FROM pages WHERE image_rel_path LIKE '%/rev_%/%'"
                ).fetchall()
                editions = _versioned_volumes(tables.get("pages", [])) | _versioned_volumes(map(dict, edition_rows))
                existing_series = {r["series_id"] for r in conn.execute("SELECT series_id FROM series").fetchall()}
                existing_vols: dict[tuple[str, int], dict[str, Any]] = {
                    (r["series_id"], int(r["volume_number"])): dict(r)
                    for r in conn.execute("SELECT series_id, volume_number, completed_pages, status, updated_at FROM volumes").fetchall()
                }
                incoming_vol_upd: dict[tuple[str, int], float] = {}
                for v in tables.get("volumes", []):
                    sid = v.get("series_id")
                    if not sid or sid in local_series or sid not in existing_series:
                        continue
                    vkey = _volume_key(v)
                    if vkey in editions:
                        continue
                    v_upd = _clamp_ts(v.get("updated_at"), now)
                    incoming_vol_upd[vkey] = v_upd
                    in_comp = int(v.get("completed_pages") or 0)
                    in_status = str(v.get("status") or "pending")
                    cur_v = existing_vols.get(vkey)
                    if cur_v is None:
                        conn.execute(
                            """
                            INSERT INTO volumes(series_id, volume_number, vol_dir, title, subtitle, summary, planned_pages, completed_pages, status, bgm_mood, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                sid,
                                vkey[1],
                                v.get("vol_dir", f"vol_{vkey[1]:02d}"),
                                v.get("title", ""),
                                v.get("subtitle", ""),
                                v.get("summary", ""),
                                int(v.get("planned_pages") or 22),
                                in_comp,
                                in_status,
                                v.get("bgm_mood", "winter_lullaby"),
                                v_upd,
                            ),
                        )
                    else:
                        cur_comp = int(cur_v.get("completed_pages") or 0)
                        cur_status = str(cur_v.get("status") or "pending")
                        cur_upd = float(cur_v.get("updated_at") or 0.0)
                        if in_comp > cur_comp:
                            next_status = in_status
                        elif in_comp == cur_comp:
                            next_status = in_status if _STATUS_RANK.get(in_status, 0) > _STATUS_RANK.get(cur_status, 0) else cur_status
                        else:
                            next_status = cur_status
                        if v_upd >= cur_upd:
                            conn.execute(
                                """
                                UPDATE volumes
                                SET title=?, subtitle=?, summary=?, planned_pages=?, completed_pages=?, status=?, bgm_mood=?, updated_at=?
                                WHERE series_id=? AND volume_number=?
                                """,
                                (
                                    v.get("title", "") or cur_v.get("title", ""),
                                    v.get("subtitle", ""),
                                    v.get("summary", ""),
                                    int(v.get("planned_pages") or 22),
                                    max(cur_comp, in_comp),
                                    next_status,
                                    v.get("bgm_mood", "winter_lullaby"),
                                    max(cur_upd, v_upd),
                                    sid,
                                    vkey[1],
                                ),
                            )
                        else:
                            conn.execute(
                                """
                                UPDATE volumes SET completed_pages=?, status=? WHERE series_id=? AND volume_number=?
                                """,
                                (max(cur_comp, in_comp), next_status, sid, vkey[1]),
                            )

                for p in tables.get("pages", []):
                    sid = p.get("series_id")
                    if not sid or sid in local_series or sid not in existing_series:
                        continue
                    vkey = _volume_key(p)
                    if vkey in editions:
                        continue
                    has_vol = conn.execute(
                        "SELECT 1 FROM volumes WHERE series_id=? AND volume_number=?",
                        vkey,
                    ).fetchone()
                    if not has_vol:
                        continue
                    cur_v = existing_vols.get(vkey)
                    cur_v_upd = float(cur_v.get("updated_at") or 0.0) if cur_v else -1.0
                    in_v_upd = incoming_vol_upd.get(vkey, 0.0)
                    newer_vol = cur_v is None or in_v_upd >= cur_v_upd
                    conn.execute(
                        """
                        INSERT INTO pages(series_id, volume_number, page_number, title, narration, dialogue, prompt, image_rel_path, has_image, motion_config_json, bubbles_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(series_id, volume_number, page_number) DO UPDATE SET
                            title=CASE WHEN ? THEN excluded.title ELSE pages.title END,
                            narration=CASE WHEN ? THEN excluded.narration ELSE pages.narration END,
                            dialogue=CASE WHEN ? THEN excluded.dialogue ELSE pages.dialogue END,
                            image_rel_path=CASE WHEN (? AND excluded.image_rel_path != '') OR pages.image_rel_path = '' THEN excluded.image_rel_path ELSE pages.image_rel_path END,
                            has_image=MAX(pages.has_image, excluded.has_image),
                            motion_config_json=CASE WHEN ? THEN excluded.motion_config_json ELSE pages.motion_config_json END,
                            bubbles_json=CASE WHEN ? THEN excluded.bubbles_json ELSE pages.bubbles_json END
                        """,
                        (
                            sid,
                            vkey[1],
                            int(p["page_number"]),
                            p.get("title", ""),
                            p.get("narration", ""),
                            p.get("dialogue", ""),
                            p.get("prompt", ""),
                            p.get("image_rel_path", ""),
                            int(p.get("has_image") or 0),
                            p.get("motion_config_json", "{}"),
                            p.get("bubbles_json", "[]"),
                            newer_vol,
                            newer_vol,
                            newer_vol,
                            newer_vol,
                            newer_vol,
                            newer_vol,
                        ),
                    )

                # 7. Novel-Comic Links, Bookshelf & Reading Progress
                for l in tables.get("novel_comic_links", []):
                    if l.get("book_id") in existing_novels and l.get("series_id") in existing_series:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO novel_comic_links(book_id, series_id, volume_number, chapter_file, relation_type, created_by, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                l["book_id"],
                                l["series_id"],
                                int(l.get("volume_number") or 1),
                                l.get("chapter_file", ""),
                                l.get("relation_type", "adaptation"),
                                l.get("created_by") or "admin",
                                _clamp_ts(l.get("created_at"), now) or now,
                            ),
                        )

                for bs in tables.get("bookshelf", []):
                    if bs.get("series_id") in existing_series and bs.get("username"):
                        added_at = _clamp_ts(bs.get("added_at"), now) or now
                        if tomb_map.get(("bookshelf_off", f"{bs['username']}::{bs['series_id']}"), 0.0) >= added_at:
                            continue
                        conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role) VALUES (?, '', 'reader')", (bs["username"],))
                        conn.execute(
                            """
                            INSERT INTO bookshelf(username, series_id, added_at, last_read_volume, last_read_page)
                            VALUES (?, ?, ?, ?, ?)
                            ON CONFLICT(username, series_id) DO UPDATE SET
                                added_at=MAX(COALESCE(bookshelf.added_at, 0), excluded.added_at),
                                last_read_volume=CASE
                                    WHEN excluded.last_read_volume > bookshelf.last_read_volume
                                      OR (excluded.last_read_volume = bookshelf.last_read_volume AND excluded.last_read_page > bookshelf.last_read_page)
                                    THEN excluded.last_read_volume
                                    ELSE bookshelf.last_read_volume
                                END,
                                last_read_page=CASE
                                    WHEN excluded.last_read_volume > bookshelf.last_read_volume
                                      OR (excluded.last_read_volume = bookshelf.last_read_volume AND excluded.last_read_page > bookshelf.last_read_page)
                                    THEN excluded.last_read_page
                                    ELSE bookshelf.last_read_page
                                END
                            """,
                            (
                                bs["username"],
                                bs["series_id"],
                                added_at,
                                int(bs.get("last_read_volume") or 1),
                                int(bs.get("last_read_page") or 1),
                            ),
                        )

                existing_novels_set = {r["book_id"] for r in conn.execute("SELECT book_id FROM novels").fetchall()}
                for nb in tables.get("novel_bookshelf", []):
                    if nb.get("book_id") in existing_novels_set and nb.get("username"):
                        added_at = _clamp_ts(nb.get("added_at"), now) or now
                        if tomb_map.get(("novel_bookshelf_off", f"{nb['username']}::{nb['book_id']}"), 0.0) >= added_at:
                            continue
                        conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role) VALUES (?, '', 'reader')", (nb["username"],))
                        last_read_at = _clamp_ts(nb.get("last_read_at"), now)
                        conn.execute(
                            """
                            INSERT INTO novel_bookshelf(username, book_id, added_at, last_read_chapter, last_read_percent, last_char_offset, last_read_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(username, book_id) DO UPDATE SET
                                added_at=MAX(COALESCE(novel_bookshelf.added_at, 0), excluded.added_at),
                                last_read_chapter=CASE WHEN COALESCE(excluded.last_read_at, 0) >= COALESCE(novel_bookshelf.last_read_at, 0) AND excluded.last_read_chapter != '' THEN excluded.last_read_chapter ELSE novel_bookshelf.last_read_chapter END,
                                last_read_percent=CASE WHEN COALESCE(excluded.last_read_at, 0) >= COALESCE(novel_bookshelf.last_read_at, 0) THEN excluded.last_read_percent ELSE novel_bookshelf.last_read_percent END,
                                last_char_offset=CASE WHEN COALESCE(excluded.last_read_at, 0) >= COALESCE(novel_bookshelf.last_read_at, 0) THEN excluded.last_char_offset ELSE novel_bookshelf.last_char_offset END,
                                last_read_at=MAX(COALESCE(novel_bookshelf.last_read_at, 0), COALESCE(excluded.last_read_at, 0))
                            """,
                            (
                                nb["username"],
                                nb["book_id"],
                                added_at,
                                nb.get("last_read_chapter") or "",
                                int(nb.get("last_read_percent") or 0),
                                int(nb.get("last_char_offset") or 0),
                                last_read_at,
                            ),
                        )

                for ncp in tables.get("novel_chapter_progress", []):
                    if ncp.get("book_id") in existing_novels_set and ncp.get("username") and ncp.get("chapter_file"):
                        conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role) VALUES (?, '', 'reader')", (ncp["username"],))
                        ncp_upd = _clamp_ts(ncp.get("updated_at"), now)
                        conn.execute(
                            """
                            INSERT INTO novel_chapter_progress(username, book_id, chapter_file, read_percent, char_offset, scroll_ratio, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(username, book_id, chapter_file) DO UPDATE SET
                                read_percent=MAX(excluded.read_percent, novel_chapter_progress.read_percent),
                                char_offset=CASE WHEN excluded.updated_at >= COALESCE(novel_chapter_progress.updated_at, 0) THEN excluded.char_offset ELSE novel_chapter_progress.char_offset END,
                                scroll_ratio=CASE WHEN excluded.updated_at >= COALESCE(novel_chapter_progress.updated_at, 0) THEN excluded.scroll_ratio ELSE novel_chapter_progress.scroll_ratio END,
                                updated_at=MAX(COALESCE(novel_chapter_progress.updated_at, 0), COALESCE(excluded.updated_at, 0))
                            """,
                            (
                                ncp["username"],
                                ncp["book_id"],
                                ncp["chapter_file"],
                                int(ncp.get("read_percent") or 0),
                                int(ncp.get("char_offset") or 0),
                                float(ncp.get("scroll_ratio") or 0.0),
                                ncp_upd,
                            ),
                        )

                for rp in tables.get("reading_progress", []):
                    if rp.get("series_id") in existing_series and rp.get("username"):
                        conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role) VALUES (?, '', 'reader')", (rp["username"],))
                        rp_upd = _clamp_ts(rp.get("updated_at"), now)
                        conn.execute(
                            """
                            INSERT INTO reading_progress(username, series_id, volume_number, page_number, read_mode, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?)
                            ON CONFLICT(username, series_id, volume_number) DO UPDATE SET
                                page_number=CASE WHEN excluded.updated_at >= COALESCE(reading_progress.updated_at, 0) THEN excluded.page_number ELSE reading_progress.page_number END,
                                read_mode=CASE WHEN excluded.updated_at >= COALESCE(reading_progress.updated_at, 0) THEN excluded.read_mode ELSE reading_progress.read_mode END,
                                updated_at=MAX(COALESCE(reading_progress.updated_at, 0), COALESCE(excluded.updated_at, 0))
                            """,
                            (
                                rp["username"],
                                rp["series_id"],
                                int(rp.get("volume_number") or 1),
                                int(rp.get("page_number") or 1),
                                rp.get("read_mode", "dynamic"),
                                rp_upd,
                            ),
                        )
                conn.commit()
            finally:
                conn.close()
        if users_changed:
            sync_auth_users_json()

    # Clear Redis cached listings after merge for all users
    redis_mgr.delete_prefix("tangmange:series:all")
    return merged


def _quarantine_corrupt_db() -> Path:
    """Safely quarantine DB_PATH together with its -wal/-shm sidecars after best-effort online backup."""
    ts = int(time.time())
    qdir = DB_PATH.parent / "quarantine" / f"{ts}_{os.getpid()}"
    qdir.mkdir(parents=True, exist_ok=True)
    if DB_PATH.exists():
        try:
            with closing(sqlite3.connect(_ro_sqlite_uri(DB_PATH), uri=True, timeout=2)) as src, closing(
                sqlite3.connect(str(qdir / f"{DB_PATH.name}.backup.db"))
            ) as dst:
                src.backup(dst)
        except Exception:
            pass
    for suffix in ("", "-wal", "-shm"):
        side = Path(f"{DB_PATH}{suffix}")
        if side.exists():
            side.replace(qdir / side.name)
    invalidate_db_health_cache()
    return qdir


def sync_with_cloud(token: Optional[str] = None) -> dict[str, Any]:
    """Perform full bidirectional sync between local EXE SQLite and Cloud unified_hub.db."""
    if IS_CLOUD:
        return {"ok": True, "mode": "cloud_primary"}

    if not _SYNC_LOCK.acquire(blocking=False):
        return {"ok": False, "busy": True, "error": "已有同步任务正在进行中"}

    try:
        auth_tok = (token or _read_bridge_token()).strip()
        if not auth_tok:
            SYNC_STATE.update(last_sync_ok=False, db_mode="local_only", last_error="未找到云端同步令牌")
            return {"ok": False, "error": "未找到云端同步令牌"}

        db_key = str(DB_PATH)
        state = probe_local_db()
        if state == "busy":
            SYNC_STATE.update(db_mode="local_offline", last_sync_ok=False, last_error="本机数据库正忙，已跳过本次同步")
            return {"ok": False, "busy": True, "error": "本机数据库正忙，已跳过本次同步", "sync_state": dict(SYNC_STATE)}

        quarantined_dir: Optional[Path] = None
        if state == "corrupt":
            if not DB_PATH.exists():
                if any(Path(f"{DB_PATH}{sfx}").exists() for sfx in ("-wal", "-shm")):
                    _quarantine_corrupt_db()
                init_db()
                invalidate_db_health_cache()
                _CORRUPT_STRIKES.pop(db_key, None)
            else:
                if not _quick_check_confirms_corrupt():
                    SYNC_STATE.update(db_mode="local_offline", last_sync_ok=False, last_error="本机数据库校验未确认损坏，已跳过隔离")
                    return {"ok": False, "busy": True, "error": "本机数据库正忙或无法确认损坏", "sync_state": dict(SYNC_STATE)}
                now_mono = time.monotonic()
                strikes, last_ts = _CORRUPT_STRIKES.get(db_key, (0, 0.0))
                if strikes == 0 or (now_mono - last_ts) >= _CORRUPT_CONFIRM_INTERVAL:
                    strikes += 1
                    _CORRUPT_STRIKES[db_key] = (strikes, now_mono)
                if strikes < _CORRUPT_CONFIRM_COUNT:
                    msg = f"检测到本机数据库疑似损坏（{strikes}/{_CORRUPT_CONFIRM_COUNT}），等待再次确认后隔离"
                    SYNC_STATE.update(db_mode="cloud_failover", last_sync_ok=False, last_error=msg)
                    return {"ok": False, "error": msg, "sync_state": dict(SYNC_STATE)}
                SYNC_STATE["db_mode"] = "cloud_failover"
                quarantined_dir = _quarantine_corrupt_db()
                init_db()
                _CORRUPT_STRIKES.pop(db_key, None)
        else:
            _CORRUPT_STRIKES.pop(db_key, None)
            local_snap = export_db_snapshot()
            push_req = urllib.request.Request(
                f"{CLOUD_BASE_URL}/comic/api/sync/db-push",
                data=json.dumps(local_snap, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Novel-Token": auth_tok},
                method="POST",
            )
            with urllib.request.urlopen(push_req, timeout=12) as resp:
                resp.read()

        pull_req = urllib.request.Request(
            f"{CLOUD_BASE_URL}/comic/api/sync/db-snapshot",
            headers={"X-Novel-Token": auth_tok},
            method="GET",
        )
        with urllib.request.urlopen(pull_req, timeout=12) as resp:
            cloud_snap = json.loads(resp.read().decode("utf-8"))
        merged = merge_db_snapshot(cloud_snap)
        invalidate_db_health_cache()
        if quarantined_dir is not None:
            try:
                add_notification(
                    title="本地数据库已隔离并从云端重建",
                    body=f"检测到本地 SQLite 损坏，已整组隔离至 {quarantined_dir.name} 并从云端恢复数据。",
                )
            except Exception:
                pass
        SYNC_STATE.update(
            db_mode="local_synced",
            last_sync_at=time.time(),
            last_sync_ok=True,
            last_error="",
        )
        return {"ok": True, "merged": merged, "sync_state": dict(SYNC_STATE)}
    except Exception as exc:
        invalidate_db_health_cache()
        SYNC_STATE.update(
            db_mode="cloud_failover" if not is_local_db_healthy(force=True) else "local_offline",
            last_sync_ok=False,
            last_error=str(exc)[:200],
        )
        return {"ok": False, "error": str(exc), "sync_state": dict(SYNC_STATE)}
    finally:
        _SYNC_LOCK.release()


def proxy_to_cloud_api(path: str, method: str, query_str: str, headers: dict[str, str], body: Optional[bytes]) -> tuple[int, dict[str, str], bytes]:
    """Failover proxy when local DB is unavailable or damaged: route cleanly to Cloud DB API."""
    if path.startswith("/api/novel/cloud/"):
        target_path = "/novel/api/" + path[len("/api/novel/cloud/"):]
    elif path.startswith("/api/"):
        target_path = f"/comic{path}"
    else:
        target_path = f"/comic{path}"

    target_url = f"{CLOUD_BASE_URL}{target_path}" + (f"?{query_str}" if query_str else "")
    fwd_headers = {"Accept": "application/json"}
    tok = headers.get("x-novel-token")
    if tok:
        fwd_headers["X-Novel-Token"] = tok
    if headers.get("cookie"):
        fwd_headers["Cookie"] = headers["cookie"]
    if body is not None:
        fwd_headers["Content-Type"] = headers.get("content-type", "application/json")

    req = urllib.request.Request(target_url, data=body if method in ("POST", "PUT", "DELETE") else None, headers=fwd_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, {"Content-Type": resp.headers.get("Content-Type", "application/json"), "X-DB-Failover": "cloud"}, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {"Content-Type": exc.headers.get("Content-Type", "application/json"), "X-DB-Failover": "cloud"}, exc.read()


def _sync_loop() -> None:
    # Initial sync shortly after launch
    if not _SYNC_STOP.wait(2.0):
        sync_with_cloud()
    while not _SYNC_STOP.wait(45.0):
        sync_with_cloud()


def start_cloud_sync_loop() -> None:
    global _SYNC_THREAD
    if IS_CLOUD:
        return
    if _SYNC_THREAD and _SYNC_THREAD.is_alive():
        return
    _SYNC_STOP.clear()
    _SYNC_THREAD = threading.Thread(target=_sync_loop, daemon=True, name="cloud-db-sync")
    _SYNC_THREAD.start()


def stop_cloud_sync_loop() -> None:
    _SYNC_STOP.set()
