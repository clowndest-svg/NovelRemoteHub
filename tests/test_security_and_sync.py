"""Comprehensive offline regression tests for backend security, sync, performance, and desktop hardening."""
import base64
import hashlib
import http.cookiejar
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from PIL import Image

if __package__:
    from .support_unified_hub import offline_hub, request_json, request_raw
else:
    from support_unified_hub import offline_hub, request_json, request_raw


class SecurityAndSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root, self.cfg, self.db, self.app_mod, self.runner = self.enterContext(offline_hub())
        st, login = self.req_json("/api/auth/login", {"username": "admin", "password": "admin888"})
        self.assertEqual(st, 200, login)
        self.admin_token = login["token"]

    def req_raw(self, path, body=None, headers=None, jar=None, *, method=None, host=None, raw_path_override=None):
        hdrs = dict(headers) if headers is not None else {}
        if headers is None and jar is None and not path.startswith(("/api/auth/", "/api/health")):
            hdrs["X-Novel-Token"] = self.admin_token
        return self.runner.run(
            request_raw(
                self.app_mod.app,
                path,
                body=body,
                headers=hdrs,
                jar=jar,
                method=method,
                host=host,
                raw_path_override=raw_path_override,
            )
        )

    def req_json(self, path, body=None, headers=None, jar=None, *, method=None, host=None):
        st, _hdrs, raw = self.req_raw(path, body=body, headers=headers, jar=jar, method=method, host=host)
        return st, (json.loads(raw) if raw else {})

    def test_spa_rejects_traversal_and_serves_whitelisted_files(self) -> None:
        dist = self.cfg.APP_ROOT / "frontend" / "dist"
        (dist / "assets").mkdir(parents=True, exist_ok=True)
        (dist / "index.html").write_text("<html>INDEX</html>", encoding="utf-8")
        (dist / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")
        (dist / "favicon.ico").write_bytes(b"ICON")
        (dist / ".env").write_text("SECRET=1", encoding="utf-8")
        (dist / ".vite").mkdir(exist_ok=True)
        (dist / ".vite" / "manifest.json").write_text("{}", encoding="utf-8")
        secret = self.root / "secret_token.txt"
        secret.write_text("TOP-SECRET-KEY", encoding="utf-8")

        with patch.object(self.app_mod, "FRONTEND_DIST", dist):
            st, hdrs, raw = self.req_raw("/", headers={})
            self.assertEqual(st, 200)
            self.assertEqual(raw, b"<html>INDEX</html>")
            self.assertIn("no-cache", hdrs.get("cache-control", ""))

            st, hdrs, raw = self.req_raw("/index.html", headers={})
            self.assertEqual(st, 200)
            self.assertEqual(raw, b"<html>INDEX</html>")
            self.assertIn("no-cache", hdrs.get("cache-control", ""))

            st, _, raw = self.req_raw("/favicon.ico", headers={})
            self.assertEqual(st, 200)
            self.assertEqual(raw, b"ICON")

            # Client-side SPA route falls back to index.html
            st, _, raw = self.req_raw("/reader/changan_fox", headers={})
            self.assertEqual(st, 200)
            self.assertEqual(raw, b"<html>INDEX</html>")

            # Missing asset must return 404, not index.html
            st, _, _ = self.req_raw("/assets/missing.js", headers={})
            self.assertEqual(st, 404)

            # Traversal, Windows drive path, dotfiles, double slash must ALL be 404 and never leak secrets
            abs_drive = str(secret).replace("\\", "/")
            attacks = [
                "/..%2f..%2f..%2fsecret_token.txt",
                "/..%5c..%5c..%5csecret_token.txt",
                "/" + abs_drive.replace(":", "%3a").replace("/", "%2f"),
                "//etc/passwd",
                "/.env",
                "/.vite/manifest.json",
                "/.git/HEAD",
            ]
            for attack in attacks:
                with self.subTest(attack=attack):
                    st, _, raw = self.req_raw("/", headers={}, raw_path_override=attack)
                    self.assertEqual(st, 404, f"{attack} unexpectedly returned {st}: {raw[:80]!r}")
                    self.assertNotIn(b"TOP-SECRET-KEY", raw)

    def test_comics_gate_normalized_blocks_bypasses_and_metadata(self) -> None:
        from backend.comic_publication import ACTIVE_EDITION, MANIFEST, POLICY, file_digest, write_json

        sdir = self.cfg.COMICS_DIR / "gate_series"
        vdir = sdir / "vol_01"
        ed_name = "rev_" + "a" * 32
        ed_dir = vdir / ed_name
        ed_dir.mkdir(parents=True)
        (sdir / "master_outline.json").write_text('{"series_id":"gate_series","volumes":[]}', encoding="utf-8")
        (vdir / "script.json").write_text('{"pages":[]}', encoding="utf-8")
        (vdir / "story.md").write_text("secret story", encoding="utf-8")
        img_path = ed_dir / "page_01.png"
        Image.new("RGB", (708, 944), (10, 20, 30)).save(img_path)
        asset_path = ed_dir / "motion_01_bg.webp"
        Image.new("RGBA", (64, 64), (1, 2, 3, 255)).save(asset_path)
        (ed_dir / "script.json").write_text("{}", encoding="utf-8")
        (ed_dir / "story.md").write_text("story", encoding="utf-8")
        trash_dir = self.cfg.COMICS_DIR / ".trash" / "deleted_item"
        trash_dir.mkdir(parents=True)
        Image.new("RGB", (64, 64), (5, 5, 5)).save(trash_dir / "page_01.png")

        # Unauthenticated request is 401
        st, _, _ = self.req_raw(f"/comics/gate_series/vol_01/{ed_name}/page_01.png", headers={})
        self.assertEqual(st, 401)

        # Before activation: direct, //, /./, and uppercase REV_ bypasses MUST all be 404
        for raw_url in (
            f"/comics/gate_series/vol_01/{ed_name}/page_01.png",
            f"/comics//gate_series/vol_01/{ed_name}/page_01.png",
            f"/comics/gate_series/./vol_01/{ed_name}/page_01.png",
            f"/comics/gate_series/vol_01/{ed_name.upper()}/page_01.png",
            "/comics/.trash/deleted_item/page_01.png",
            "/comics/gate_series/master_outline.json",
            "/comics/gate_series/vol_01/script.json",
            "/comics/gate_series/vol_01/story.md",
        ):
            with self.subTest(url=raw_url):
                st, _, _ = self.req_raw(
                    f"/comics/gate_series/vol_01/{ed_name}/page_01.png",
                    raw_path_override=raw_url,
                )
                self.assertEqual(st, 404)

        # Unsealed POLICY volume hides staged page_01.png
        v2 = sdir / "vol_02"
        v2.mkdir()
        (v2 / POLICY).write_text('{"version":1}', encoding="utf-8")
        Image.new("RGB", (708, 944), (40, 50, 60)).save(v2 / "page_01.png")
        st, _, _ = self.req_raw("/comics/gate_series/vol_02/page_01.png")
        self.assertEqual(st, 404)

        # Activate dynamic edition properly -> exact lowercase path returns 200 + immutable cache; uppercase still 404
        write_json(
            ed_dir / MANIFEST,
            {
                "version": 2,
                "files": {"page_01.png": file_digest(img_path)},
                "assets": {"motion_01_bg.webp": file_digest(asset_path)},
                "metadata": {
                    "script.json": file_digest(ed_dir / "script.json"),
                    "story.md": file_digest(ed_dir / "story.md"),
                },
            },
        )
        write_json(vdir / ACTIVE_EDITION, {"version": 1, "edition": ed_name, "previous": None})

        st, hdrs, raw = self.req_raw(f"/comics/gate_series/vol_01/{ed_name}/page_01.png")
        self.assertEqual(st, 200)
        self.assertGreater(len(raw), 100)
        self.assertIn("immutable", hdrs.get("cache-control", ""))

        st, _, _ = self.req_raw(f"/comics/gate_series/vol_01/{ed_name.upper()}/page_01.png")
        self.assertEqual(st, 404)

    def test_host_cors_and_health_boundary(self) -> None:
        # No CORS wildcard header by default
        st, hdrs, raw = self.req_raw("/api/health", headers={"Origin": "https://evil.example"})
        self.assertEqual(st, 200)
        self.assertIsNone(hdrs.get("access-control-allow-origin"))
        anon_health = json.loads(raw)
        self.assertEqual(set(anon_health.keys()), {"ok", "redis_mode", "is_cloud", "local_db_healthy", "db_mode"})
        self.assertTrue(anon_health["ok"])
        self.assertTrue(anon_health["local_db_healthy"])

        # Admin gets full diagnostic fields
        st, admin_health = self.req_json("/api/health", headers={"X-Novel-Token": self.admin_token})
        self.assertEqual(st, 200)
        self.assertIn("workspace_root", admin_health)
        self.assertIn("db", admin_health)

        # Desktop Host validation: allow loopback, reject evil host
        st, _ = self.req_json("/api/health", headers={}, host="127.0.0.1:18666")
        self.assertEqual(st, 200)
        st, _ = self.req_json("/api/health", headers={}, host="localhost:18666")
        self.assertEqual(st, 200)
        st, _ = self.req_json("/api/health", headers={}, host="[::1]:18666")
        self.assertEqual(st, 200)
        st, _ = self.req_json("/api/health", headers={}, host="evil.attacker.com")
        self.assertEqual(st, 400)

        # Cloud Host validation: allow apex, www, docker0, plus COMIC_HUB_ALLOWED_HOSTS; reject evil host
        with (
            patch.object(self.app_mod, "IS_CLOUD", True),
            patch.dict(os.environ, {"COMIC_HUB_ALLOWED_HOSTS": "203.0.113.10"}),
        ):
            for ok_host in (
                "scientificexploration.art",
                "www.scientificexploration.art",
                "203.0.113.10",
                "172.17.0.1:18666",
            ):
                st, _ = self.req_json("/api/health", headers={}, host=ok_host)
                self.assertEqual(st, 200, ok_host)
            st, _ = self.req_json("/api/health", headers={}, host="evil.attacker.com")
            self.assertEqual(st, 400)

    def test_failover_allowlist_and_body_replay_no_stream_consumed(self) -> None:
        # 1. Pre-check unhealthy DB: allowlisted GET & POST /api/progress proxy cleanly; destructive writes return 503
        with (
            patch.object(self.app_mod, "is_local_db_healthy", return_value=False),
            patch.object(
                self.app_mod,
                "proxy_to_cloud_api",
                return_value=(200, {"Content-Type": "application/json", "X-DB-Failover": "cloud"}, b'{"ok":true}'),
            ) as mock_proxy,
        ):
            st, data = self.req_json("/api/progress", {"series_id": "s", "volume_number": 1, "page_number": 1})
            self.assertEqual(st, 200)
            self.assertTrue(mock_proxy.called)
            self.assertIn(b'"series_id"', mock_proxy.call_args.args[4])

            mock_proxy.reset_mock()
            for blocked_path, body in (
                ("/api/series/foo/delete", {"confirm_title": "foo"}),
                ("/api/novel/delete_book", {"book_id": "x", "confirm_title": "x"}),
                ("/api/novel/save_chapter", {"book": "x", "file": "a.md", "content": "hi"}),
                ("/api/bookshelf/foo/toggle", {}),
                ("/api/creation/start", {"series_id": "foo", "volume_number": 1}),
            ):
                st, err = self.req_json(blocked_path, body)
                self.assertEqual(st, 503, blocked_path)
                self.assertEqual(err.get("code"), "LOCAL_DB_UNAVAILABLE")
            mock_proxy.assert_not_called()

        # 2. Mid-request sqlite3.Error on allowlisted POST replays pre-buffered body without RuntimeError: Stream consumed
        with (
            patch.object(self.app_mod, "save_reading_progress", side_effect=sqlite3.OperationalError("database is locked")),
            patch.object(
                self.app_mod,
                "proxy_to_cloud_api",
                return_value=(200, {"Content-Type": "application/json", "X-DB-Failover": "cloud"}, b'{"ok":true}'),
            ) as mock_proxy,
        ):
            st, data = self.req_json("/api/progress", {"series_id": "s", "volume_number": 1, "page_number": 2})
            self.assertEqual(st, 200)
            self.assertTrue(data["ok"])
            self.assertTrue(mock_proxy.called)
            self.assertIn(b'"page_number": 2', mock_proxy.call_args.args[4])

    def test_event_loop_not_blocked_by_write_lock(self) -> None:
        # Hold _DB_LOCK in a background thread; /api/health and read-only /api/series must still respond rapidly
        held = threading.Event()
        release = threading.Event()

        def hold_lock():
            with self.db._DB_LOCK:
                held.set()
                release.wait(5.0)

        t = threading.Thread(target=hold_lock, daemon=True)
        t.start()
        self.assertTrue(held.wait(2.0))
        try:
            t0 = time.monotonic()
            st_h, _ = self.req_json("/api/health", headers={})
            st_s, _ = self.req_json("/api/series")
            elapsed = time.monotonic() - t0
            self.assertEqual(st_h, 200)
            self.assertEqual(st_s, 200)
            self.assertLess(elapsed, 0.8)
        finally:
            release.set()
            t.join(timeout=2.0)

    def test_logout_signature_x_logged_out_tmg_sid_and_cloud_unknown_user_reject(self) -> None:
        # 1. Forged logout token MUST NOT write to revoked_sessions
        forged = f"session.{int(time.time()) + 3600}.admin.v0~nonce.{'0' * 64}"
        st, _ = self.req_json("/api/auth/logout", {}, headers={"X-Novel-Token": forged})
        self.assertEqual(st, 200)
        self.assertFalse(self.db.is_session_revoked(forged))

        # 2. Login sets novel_token AND readable tmg_sid cookie
        jar = http.cookiejar.CookieJar()
        st, hdrs, raw = self.req_raw("/api/auth/login", {"username": "admin", "password": "admin888"}, headers={}, jar=jar)
        self.assertEqual(st, 200)
        token = json.loads(raw)["token"]
        set_cookies = hdrs.get_all("set-cookie") or []
        self.assertTrue(any(c.startswith("novel_token=") for c in set_cookies))
        expected_sid = hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]
        self.assertTrue(any(f"tmg_sid={expected_sid}" in c for c in set_cookies))

        # 3. X-Logged-Out: 1 blocks Cookie-only auth, while explicit X-Novel-Token still authenticates
        st, _ = self.req_json("/api/auth/me", headers={"X-Logged-Out": "1"}, jar=jar)
        self.assertEqual(st, 401)
        st, me = self.req_json("/api/auth/me", headers={"X-Novel-Token": token, "X-Logged-Out": "1"})
        self.assertEqual(st, 200)
        self.assertEqual(me["username"], "admin")

        # 4. Valid logout writes revoked_sessions + revokes expired rows + syncs revoked_sessions.json
        with closing(self.db.get_conn()) as conn, conn:
            conn.execute(
                "INSERT INTO revoked_sessions(token_hash, username, expires_at, revoked_at) VALUES ('oldhash', 'x', 1, 1)"
            )
        st, _ = self.req_json("/api/auth/logout", {}, jar=jar)
        self.assertEqual(st, 200)
        self.assertTrue(self.db.is_session_revoked(token))
        with closing(self.db.get_conn()) as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM revoked_sessions WHERE token_hash='oldhash'").fetchone())
        rev_file = self.cfg.NOVEL_DATA_DIR / "revoked_sessions.json"
        self.assertTrue(rev_file.is_file())
        self.assertIn(hashlib.sha256(token.encode()).hexdigest(), json.loads(rev_file.read_text(encoding="utf-8")))

        # 5. _validate_cloud_token fails closed when user does not exist in DB and auth_users.json is absent
        (self.cfg.NOVEL_DATA_DIR / "auth_token").write_text("cloud-shared-secret", encoding="utf-8")
        (self.cfg.NOVEL_DATA_DIR / "auth_users.json").unlink(missing_ok=True)
        import hmac
        payload = f"session.{int(time.time()) + 3600}.ghost_user.v0~abc"
        sig = hmac.new(b"cloud-shared-secret", payload.encode(), hashlib.sha256).hexdigest()
        ghost_tok = f"{payload}.{sig}"
        ok, _, _ = self.app_mod._validate_cloud_token(ghost_tok)
        self.assertFalse(ok)

    def test_login_and_register_rate_limits_and_password_policy(self) -> None:
        # Short password (< 8) rejected on registration
        st, _ = self.req_json("/api/auth/register", {"username": "shortpwd", "password": "1234567"}, headers={})
        self.assertEqual(st, 400)

        # 5 failed logins trigger 429 with Retry-After; successful login before threshold does NOT consume limit
        for _ in range(5):
            st, _ = self.req_json("/api/auth/login", {"username": "admin", "password": "wrong-password"}, headers={})
            self.assertEqual(st, 401)
        st, hdrs, _ = self.req_raw("/api/auth/login", {"username": "admin", "password": "admin888"}, headers={})
        self.assertEqual(st, 429)
        self.assertTrue(int(hdrs.get("retry-after", "0")) >= 1)

        # Register rate limit: 10 requests in 10 minutes allowed (including the 1 shortpwd call above -> 9 more)
        for i in range(9):
            st, _ = self.req_json("/api/auth/register", {"username": f"rl_user_{i}", "password": "valid_password"}, headers={})
            self.assertEqual(st, 200)
        st, hdrs, _ = self.req_raw("/api/auth/register", {"username": "rl_user_over", "password": "valid_password"}, headers={})
        self.assertEqual(st, 429)
        self.assertTrue(int(hdrs.get("retry-after", "0")) >= 1)

    def test_auth_users_json_merge_prevents_rollback_and_preserves_unknown_fields(self) -> None:
        from backend.cloud_db_sync import merge_db_snapshot

        users_file = self.cfg.NOVEL_DATA_DIR / "auth_users.json"
        users_file.write_text(
            json.dumps(
                {
                    "custom_top": "keep_me",
                    "users": {
                        "alice": {
                            "password_hash": "pbkdf2_sha256$salt$oldhash",
                            "role": "reader",
                            "session_version": 0,
                            "created_at": 100.0,
                            "custom_field": "preserve",
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        # Newer version merged into DB must also update auth_users.json without losing custom_field
        merge_db_snapshot(
            {
                "tables": {
                    "users": [
                        {
                            "username": "alice",
                            "password_hash": "pbkdf2_sha256$salt$newhash",
                            "role": "admin",  # attempted escalation MUST be ignored
                            "session_version": 2,
                            "updated_at": time.time(),
                        }
                    ]
                }
            }
        )
        alice = self.db.get_unified_user("alice")
        self.assertEqual(alice["role"], "reader")
        self.assertEqual(alice["session_version"], 2)
        self.assertEqual(alice["password_hash"], "pbkdf2_sha256$salt$newhash")

        doc = json.loads(users_file.read_text(encoding="utf-8"))
        self.assertEqual(doc["custom_top"], "keep_me")
        self.assertEqual(doc["users"]["alice"]["custom_field"], "preserve")
        self.assertEqual(doc["users"]["alice"]["session_version"], 2)
        self.assertEqual(doc["users"]["alice"]["password_hash"], "pbkdf2_sha256$salt$newhash")

        # Older session_version with newer clock MUST NOT roll back password_hash
        merge_db_snapshot(
            {
                "tables": {
                    "users": [
                        {
                            "username": "alice",
                            "password_hash": "pbkdf2_sha256$salt$stale_rollback",
                            "role": "reader",
                            "session_version": 1,
                            "updated_at": time.time() + 100,
                        }
                    ]
                }
            }
        )
        self.assertEqual(self.db.get_unified_user("alice")["password_hash"], "pbkdf2_sha256$salt$newhash")

    def test_rescan_idempotent_tombstone_survives_and_bad_outline_isolated(self) -> None:
        self.assertEqual(self.req_json("/api/novel/books/create", {"title": "原著甲"})[0], 200)
        self.assertEqual(
            self.req_json("/api/series/create", {"series_id": "good_one", "title": "好作品", "source_book_id": "原著甲"})[0],
            200,
        )
        # Create a corrupt sibling outline; scan must NOT abort good_one
        bad_dir = self.cfg.COMICS_DIR / "broken_one"
        bad_dir.mkdir(parents=True)
        (bad_dir / "master_outline.json").write_text("{not valid json", encoding="utf-8")

        self.db.sync_workspace_comics(force=True)
        with closing(self.db.get_conn()) as conn:
            upd1 = conn.execute("SELECT updated_at FROM series WHERE series_id='good_one'").fetchone()["updated_at"]
        self.assertIn("broken_one", self.db.SCAN_ERRORS)

        # Second scan with no disk changes must be a no-op (same updated_at, no Redis invalidation)
        with patch.object(self.db.redis_mgr, "delete_prefix") as mock_del:
            changed = self.db.sync_workspace_comics()
        self.assertFalse(changed)
        mock_del.assert_not_called()
        with closing(self.db.get_conn()) as conn:
            upd2 = conn.execute("SELECT updated_at FROM series WHERE series_id='good_one'").fetchone()["updated_at"]
        self.assertEqual(upd1, upd2)

        # Simulate remote deletion tombstone newer than local files -> local rescan MUST NOT resurrect deleted series
        with closing(self.db.get_conn()) as conn, conn:
            conn.execute("DELETE FROM series WHERE series_id='good_one'")
            conn.execute(
                "INSERT OR REPLACE INTO deleted_tombstones(entity_type, entity_id, deleted_at) VALUES ('series', 'good_one', ?)",
                (time.time() + 10.0,),
            )
        self.db.sync_workspace_comics(force=True)
        with closing(self.db.get_conn()) as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM series WHERE series_id='good_one'").fetchone())

    def test_bookshelf_pair_merge_and_local_catalog_authority(self) -> None:
        from backend.cloud_db_sync import merge_db_snapshot

        self.assertEqual(self.req_json("/api/novel/books/create", {"title": "合卷测试书"})[0], 200)
        self.assertEqual(
            self.req_json("/api/series/create", {"series_id": "pair_series", "title": "原名", "source_book_id": "合卷测试书"})[0],
            200,
        )
        with closing(self.db.get_conn()) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO bookshelf(username, series_id, added_at, last_read_volume, last_read_page) VALUES ('admin', 'pair_series', 10, 1, 22)"
            )
        # Merge (vol=2, page=3) with existing (vol=1, page=22) -> MUST become (2, 3), NEVER ghost (2, 22)
        # Also attempt to overwrite local series title via DB snapshot -> MUST be ignored because master_outline.json exists locally
        merge_db_snapshot(
            {
                "tables": {
                    "series": [{"series_id": "pair_series", "title": "远端篡改名", "updated_at": time.time()}],
                    "bookshelf": [
                        {"username": "admin", "series_id": "pair_series", "added_at": 12, "last_read_volume": 2, "last_read_page": 3}
                    ],
                }
            }
        )
        with closing(self.db.get_conn()) as conn:
            bs = conn.execute("SELECT last_read_volume, last_read_page FROM bookshelf WHERE username='admin' AND series_id='pair_series'").fetchone()
            s = conn.execute("SELECT title FROM series WHERE series_id='pair_series'").fetchone()
        self.assertEqual((bs["last_read_volume"], bs["last_read_page"]), (2, 3))
        self.assertEqual(s["title"], "原名")

    def test_sync_busy_never_moves_db_and_sync_mutex(self) -> None:
        from backend import cloud_db_sync

        wal_path = Path(f"{self.cfg.DB_PATH}-wal")
        wal_path.write_bytes(b"fake-wal-bytes")

        with patch.object(cloud_db_sync, "probe_local_db", return_value="busy"):
            res = cloud_db_sync.sync_with_cloud("tok")
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("busy"))
        self.assertTrue(self.cfg.DB_PATH.exists())
        self.assertTrue(wal_path.exists())
        self.assertFalse((self.cfg.DB_PATH.parent / "quarantine").exists())

        # Concurrent sync mutex returns busy=True immediately
        self.assertTrue(cloud_db_sync._SYNC_LOCK.acquire(blocking=False))
        try:
            res2 = cloud_db_sync.sync_with_cloud("tok")
            self.assertFalse(res2["ok"])
            self.assertTrue(res2.get("busy"))
        finally:
            cloud_db_sync._SYNC_LOCK.release()

        # Concurrent /api/sync/db-now while bridge upload lock is held returns busy=True immediately
        from backend import comic_sync_bridge
        self.assertTrue(comic_sync_bridge._BRIDGE_UPLOAD_LOCK.acquire(blocking=False))
        try:
            st, busy_res = self.req_json("/api/sync/db-now", {})
            self.assertEqual(st, 200)
            self.assertFalse(busy_res["ok"])
            self.assertTrue(busy_res.get("busy"))
        finally:
            comic_sync_bridge._BRIDGE_UPLOAD_LOCK.release()

        # Confirmed corrupt (real malformed DB + 3 strikes + real quick_check) quarantines .db, -wal, -shm together
        self.cfg.DB_PATH.write_bytes(b"NOT A VALID SQLITE DATABASE" * 100)
        wal_path.write_bytes(b"fake-wal-bytes")
        shm_path = Path(f"{self.cfg.DB_PATH}-shm")
        shm_path.write_bytes(b"fake-shm-bytes")
        class _FakeResp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps({"ok": True, "tables": {}}).encode("utf-8")

        with (
            patch.object(cloud_db_sync, "_CORRUPT_CONFIRM_INTERVAL", 0.0),
            patch("urllib.request.urlopen", return_value=_FakeResp()),
        ):
            r1 = cloud_db_sync.sync_with_cloud("tok")
            r2 = cloud_db_sync.sync_with_cloud("tok")
            self.assertFalse(r1["ok"])
            self.assertFalse(r2["ok"])
            self.assertFalse((self.cfg.DB_PATH.parent / "quarantine").exists())
            r3 = cloud_db_sync.sync_with_cloud("tok")
            self.assertTrue(r3["ok"], r3)

        qroot = self.cfg.DB_PATH.parent / "quarantine"
        self.assertTrue(qroot.is_dir())
        qdirs = list(qroot.iterdir())
        self.assertEqual(len(qdirs), 1)
        qnames = {p.name for p in qdirs[0].iterdir()}
        self.assertIn(self.cfg.DB_PATH.name, qnames)
        self.assertIn(f"{self.cfg.DB_PATH.name}-wal", qnames)
        self.assertIn(f"{self.cfg.DB_PATH.name}-shm", qnames)

    def test_accept_sync_file_validates_image_and_metadata_bounds(self) -> None:
        self.assertEqual(self.req_json("/api/novel/books/create", {"title": "上传校验书"})[0], 200)
        self.assertEqual(
            self.req_json("/api/series/create", {"series_id": "upload_guard", "title": "上传校验", "source_book_id": "上传校验书"})[0],
            200,
        )
        # Corrupt non-image bytes uploaded as cover.png MUST fail 409
        st, _ = self.req_json(
            "/api/sync/upload-file",
            {"rel_path": "upload_guard/cover.png", "content_b64": base64.b64encode(b"not-a-real-png").decode("ascii")},
        )
        self.assertEqual(st, 409)
        # Oversized metadata (> 2 MiB) MUST fail 409
        big_meta = b"{" + b" " * (2 * 1024 * 1024 + 16) + b"}"
        st, _ = self.req_json(
            "/api/sync/upload-file",
            {"rel_path": "upload_guard/master_outline.json", "content_b64": base64.b64encode(big_meta).decode("ascii")},
        )
        self.assertEqual(st, 409)

    def test_delete_book_exact_match_only_and_novel_missing_returns_404(self) -> None:
        self.assertEqual(self.req_json("/api/novel/books/create", {"title": "星河长明录"})[0], 200)
        # Prefix / substring must NOT fuzzy-delete "星河长明录"
        st, _ = self.req_json("/api/novel/delete_book", {"book_id": "星河长明", "confirm_title": "星河长明录"})
        self.assertEqual(st, 404)
        self.assertTrue((self.cfg.NOVELS_DIR / "星河长明录").is_dir())

        # Missing novel endpoints return 404 cleanly (never 500)
        for path in (
            "/api/novel/settings?book=does_not_exist",
            "/api/novel/tomato_clean?book=does_not_exist&file=c1.md",
            "/api/novel/chapter_extras?book=does_not_exist&file=c1.md",
            "/api/novel/export_tomato_zip?book=does_not_exist",
        ):
            st, _ = self.req_json(path)
            self.assertEqual(st, 404, path)

    def test_deepseek_ssrf_and_cloud_proxy_guards(self) -> None:
        self.assertEqual(
            self.req_json(
                "/api/novel/app_settings",
                {"deepseek_api_key": "sk-real-secret", "deepseek_base_url": "https://api.deepseek.com"},
            )[0],
            200,
        )
        # Two-step exfiltration guard: cannot change base_url to an untrusted custom host while reusing saved key
        for bad_settings in (
            {"deepseek_api_key": "********", "deepseek_base_url": "https://attacker.example"},
            {"deepseek_base_url": "https://attacker.example"},
        ):
            st, _ = self.req_json("/api/novel/app_settings", bad_settings)
            self.assertEqual(st, 400, bad_settings)
        # Saved base_url must remain intact
        st, cur_set = self.req_json("/api/novel/app_settings")
        self.assertEqual(st, 200)
        self.assertEqual(cur_set["settings"]["deepseek_base_url"], "https://api.deepseek.com")

        # Using saved key against attacker URL -> 400
        st, _ = self.req_json(
            "/api/novel/test_deepseek",
            {"use_saved_key": True, "base_url": "https://attacker.example"},
        )
        self.assertEqual(st, 400)
        # Private/loopback/non-HTTPS URLs -> 400
        for bad_url in (
            "http://api.deepseek.com",
            "https://127.0.0.1:6379",
            "https://169.254.169.254",
            "https://10.0.0.1",
            "https://localhost/api",
        ):
            st, _ = self.req_json("/api/novel/test_deepseek", {"api_key": "sk-tmp", "base_url": bad_url})
            self.assertEqual(st, 400, bad_url)

        # cloud_proxy rejects .., %, and unauthorized subpaths
        for bad_sub in ("status/../../etc/passwd", "status_evil", "status/%2e%2e/x", "unknown_endpoint"):
            st, _, _ = self.req_raw(f"/api/novel/cloud/{bad_sub}", raw_path_override=f"/api/novel/cloud/{bad_sub}")
            self.assertEqual(st, 403, bad_sub)

    def test_cover_prefers_newest_mtime_and_reader_strips_private_fields(self) -> None:
        self.assertEqual(self.req_json("/api/novel/books/create", {"title": "封面测试原著"})[0], 200)
        self.assertEqual(
            self.req_json("/api/series/create", {"series_id": "cover_test", "title": "封面测试", "source_book_id": "封面测试原著"})[0],
            200,
        )
        sdir = self.cfg.COMICS_DIR / "cover_test"
        png = sdir / "cover.png"
        webp = sdir / "cover.webp"
        Image.new("RGB", (708, 944), (10, 10, 10)).save(png)
        Image.new("RGB", (708, 944), (20, 20, 20)).save(webp)
        os.utime(png, (1000, 1000))
        os.utime(webp, (2000, 2000))
        self.db.sync_workspace_comics(force=True)

        # Admin sees newest .webp cover with ?v= and chatgpt_thread_url
        self.db.update_series_thread_url("cover_test", "https://chatgpt.com/c/secret-thread")
        _, admin_series = self.req_json("/api/series")
        s_admin = next(s for s in admin_series if s["series_id"] == "cover_test")
        self.assertIn("/comics/cover_test/cover.webp?v=", s_admin["cover_image"])
        self.assertEqual(s_admin["chatgpt_thread_url"], "https://chatgpt.com/c/secret-thread")

        # Put a pending page with internal prompt
        vdir = sdir / "vol_01"
        vdir.mkdir(exist_ok=True)
        (vdir / "script.json").write_text(
            json.dumps({"total_pages": 1, "pages": [{"page": 1, "title": "第一幕", "prompt": "INTERNAL-PROMPT"}]}),
            encoding="utf-8",
        )
        self.db.sync_workspace_comics(force=True)

        # Reader cannot see chatgpt_thread_url or internal prompt
        st, reg = self.req_json("/api/auth/register", {"username": "reader_priv", "password": "reader_pass_1"}, headers={})
        self.assertEqual(st, 200)
        rh = {"X-Novel-Token": reg["token"]}
        _, reader_series = self.req_json("/api/series", headers=rh)
        s_reader = next(s for s in reader_series if s["series_id"] == "cover_test")
        self.assertEqual(s_reader["chatgpt_thread_url"], "")
        _, vol_reader = self.req_json("/api/series/cover_test/volumes/1", headers=rh)
        self.assertEqual(vol_reader["pages"][0]["prompt"], "")
        _, vol_admin = self.req_json("/api/series/cover_test/volumes/1")
        self.assertEqual(vol_admin["pages"][0]["prompt"], "INTERNAL-PROMPT")

    def test_create_series_rejects_reserved_names_and_non_ascii(self) -> None:
        self.assertEqual(self.req_json("/api/novel/books/create", {"title": "校验原著"})[0], 200)
        for bad_id in ("con", "NUL", "com1", "中文id", "bad!id"):
            st, _ = self.req_json(
                "/api/series/create",
                {"series_id": bad_id, "title": "测试", "source_book_id": "校验原著"},
            )
            self.assertEqual(st, 400, bad_id)

    def test_desktop_profile_migration_and_redis_memory_ttl_cap(self) -> None:
        from backend.desktop_launcher import prepare_webview_profile
        from backend.redis_mgr import RedisManager

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            old1 = base / "profile_999991"
            old2 = base / "profile_999992"
            old1.mkdir()
            old2.mkdir()
            (old1 / "marker").write_text("older", encoding="utf-8")
            (old2 / "marker").write_text("newer", encoding="utf-8")
            os.utime(old1, (1000, 1000))
            os.utime(old2, (2000, 2000))
            prof = Path(prepare_webview_profile(base))
            self.assertEqual(prof, base / "profile")
            self.assertEqual((prof / "marker").read_text(encoding="utf-8"), "newer")
            self.assertFalse(old1.exists())
            self.assertFalse(old2.exists())

        mgr = RedisManager(max_mem_keys=16)
        for i in range(25):
            mgr.set_json(f"k:{i}", {"i": i}, ex=60)
        self.assertLessEqual(len(mgr._mem_fallback), 16)
        mgr.set_json("short_ttl", {"v": 1}, ex=1)
        mgr._mem_fallback["short_ttl"] = (time.monotonic() - 1.0, '{"v":1}')
        self.assertIsNone(mgr.get_json("short_ttl"))

    def test_backend_annotations_eagerly_resolvable_for_python311(self) -> None:
        """Simulate Python 3.11 eager annotation evaluation across all backend/*.py modules (defeats PEP 649 masking)."""
        import ast
        import builtins
        import importlib

        backend_dir = Path(__file__).resolve().parents[1] / "backend"
        for py_file in sorted(backend_dir.glob("*.py")):
            if py_file.name == "__init__.py":
                continue
            source = py_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(py_file))
            # Check module-level imports/defs if future annotations is not enabled
            has_future_annotations = any(
                isinstance(node, ast.ImportFrom)
                and node.module == "__future__"
                and any(alias.name == "annotations" for alias in node.names)
                for node in tree.body
            )
            if has_future_annotations:
                continue
            mod = importlib.import_module(f"backend.{py_file.stem}")
            ns = {**vars(builtins), **vars(mod)}
            for node in tree.body:
                targets = []
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    targets.append(node)
                elif isinstance(node, ast.ClassDef):
                    for item in node.body:
                        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            targets.append(item)
                        elif isinstance(item, ast.AnnAssign) and item.annotation is not None:
                            expr = ast.Expression(body=item.annotation)
                            try:
                                eval(compile(expr, str(py_file), "eval"), ns)
                            except Exception as exc:
                                self.fail(f"{py_file.name}:{item.lineno} class {node.name} annotation failed Python 3.11 eager eval: {exc}")
                elif isinstance(node, ast.AnnAssign) and node.annotation is not None:
                    expr = ast.Expression(body=node.annotation)
                    try:
                        eval(compile(expr, str(py_file), "eval"), ns)
                    except Exception as exc:
                        self.fail(f"{py_file.name}:{node.lineno} module annotation failed Python 3.11 eager eval: {exc}")
                for fn in targets:
                    ann_nodes = [a.annotation for a in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs) if a.annotation]
                    if fn.args.vararg and fn.args.vararg.annotation:
                        ann_nodes.append(fn.args.vararg.annotation)
                    if fn.args.kwarg and fn.args.kwarg.annotation:
                        ann_nodes.append(fn.args.kwarg.annotation)
                    if fn.returns:
                        ann_nodes.append(fn.returns)
                    for ann in ann_nodes:
                        expr = ast.Expression(body=ann)
                        try:
                            eval(compile(expr, str(py_file), "eval"), ns)
                        except Exception as exc:
                            self.fail(f"{py_file.name}:{fn.lineno} {fn.name} annotation failed Python 3.11 eager eval: {exc}")


if __name__ == "__main__":
    unittest.main()
