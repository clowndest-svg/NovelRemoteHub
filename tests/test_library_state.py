"""Offline ASGI regressions; no lifespan, sockets, credentials or production database."""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch


class LibraryStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        # Isolate even import-time configuration: the real config creates directories
        # and can migrate a live database unless an explicit DB path is supplied.
        stack.enter_context(patch.dict(os.environ, COMIC_HUB_CLOUD="0", UNIFIED_DB_PATH=str(root / "init.db")))
        stack.enter_context(patch.object(sys, "path", list(sys.path)))
        stack.enter_context(patch.dict(sys.modules))
        for name in tuple(sys.modules):
            if name == "backend" or name.startswith("backend."):
                del sys.modules[name]
        with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(root / "reader.exe")):
            from backend import config
        config.NOVEL_DATA_DIR = root / "novel_data"
        config.NOVELS_DIR = root / "novels"
        # The unrelated novel-editing companion is not vendored in this project.
        sys.modules["novel_manager"] = ModuleType("novel_manager")
        storage = ModuleType("storage")
        for name in ("atomic_json", "atomic_write", "safe_component", "within"):
            setattr(storage, name, Mock(side_effect=AssertionError("Unexpected novel filesystem access")))
        sys.modules["storage"] = storage
        from backend import app, db
        from backend.redis_mgr import RedisManager
        cls.api, cls.db, cls.cfg, cls.cache_class = app, db, config, RedisManager
        # Use the normal authenticated middleware/permission checks, but synthetic identities.
        stack.enter_context(patch.object(app, "IS_CLOUD", True))
        stack.enter_context(patch.object(app, "_validate_cloud_token", lambda t: (t in {"admin", "alice", "bob"}, t, "reader")))

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        comics = root / "comics"
        novels = root / "novels"
        comics.mkdir()
        novels.mkdir()
        stack.enter_context(patch.object(self.cfg, "WORKSPACE_ROOT", root))
        stack.enter_context(patch.multiple(self.db, DB_PATH=root / "library.db", NOVEL_DATA_DIR=root / "auth",
                                          COMICS_DIR=comics, NOVELS_DIR=novels, redis_mgr=self.cache_class(), _SEEDED_USERS=set()))
        self.db.init_db()
        self.sql("INSERT INTO users(username) VALUES ('alice'), ('bob')")
        self.sql("INSERT INTO series(series_id,title) VALUES ('comic','《示例》')")
        self.sql("INSERT INTO novels(book_id,title) VALUES ('novel','示例小说')")
        self.sql("INSERT INTO novel_chapters(book_id,chapter_file) VALUES ('novel','chapter.md')")
        self.sql("INSERT INTO volumes(series_id,volume_number,vol_dir,title) VALUES "
                 "('comic',1,'vol_01','卷一'), ('comic',2,'vol_02','卷二'), ('comic',3,'vol_03','待创作')")
        self.sql("INSERT INTO pages(series_id,volume_number,page_number,has_image) VALUES "
                 "('comic',1,1,1), ('comic',1,7,0), ('comic',2,9,1)")

    def sql(self, query, *args):
        with closing(self.db.get_conn()) as conn, conn:
            return [tuple(row) for row in conn.execute(query, args)]

    def request(self, method, path, user="alice", payload=None):
        # Drive the ASGI HTTP protocol in memory without requiring httpx or a listening server.
        async def dispatch():
            messages = []
            body = json.dumps(payload).encode() if payload is not None else b""
            scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
                     "http_version": "1.1", "method": method, "path": path, "scheme": "http",
                     "query_string": b"", "headers": [(b"content-type", b"application/json"),
                                                      (b"x-novel-token", user.encode())]}
            consumed = False

            async def receive():
                nonlocal consumed
                if consumed:
                    await asyncio.Event().wait()
                consumed = True
                return {"type": "http.request", "body": body}

            async def send(message):
                messages.append(message)

            await self.api.app(scope, receive, send)
            raw = b"".join(m.get("body", b"") for m in messages)
            return messages[0]["status"], json.loads(raw)

        return asyncio.run(dispatch())

    def test_catalog_queries_do_not_grow_per_volume(self):
        for i in range(80):
            self.sql("INSERT INTO series(series_id,title) VALUES (?,?)", f'id{i}', f'书{i}')
            self.sql("INSERT INTO volumes(series_id,volume_number,vol_dir,title) VALUES (?,1,'vol_01','卷一')", f'id{i}')
        statements = []
        original = self.db.get_conn
        def traced():
            conn = original()
            conn.set_trace_callback(statements.append)
            return conn
        with patch.object(self.db, 'get_conn', traced):
            result = self.db.list_all_series('alice')
        self.assertEqual(len(result), 81)
        self.assertEqual(len([q for q in statements if q.lstrip().upper().startswith('SELECT')]), 3)
        self.assertEqual(len(next(s for s in result if s['series_id'] == 'comic')['volumes']), 3)

    def test_newer_membership_survives_older_remote_removal(self):
        from backend import cloud_db_sync
        self.sql("INSERT INTO bookshelf(username,series_id,added_at) VALUES ('alice','comic',1)")
        self.sql("INSERT INTO novel_bookshelf(username,book_id,added_at) VALUES ('alice','novel',1)")
        cloud_db_sync.merge_db_snapshot({'tables': {'bookshelf':[{'username':'alice','series_id':'comic','added_at':3}], 'novel_bookshelf':[{'username':'alice','book_id':'novel','added_at':3}]}})
        cloud_db_sync.merge_db_snapshot({'tables': {'deleted_tombstones':[{'entity_type': k + '_off','entity_id':'alice::' + i,'deleted_at':2} for k,i in [('bookshelf','comic'), ('novel_bookshelf','novel')]]}})
        for table in ('bookshelf','novel_bookshelf'):
            self.assertEqual(self.sql(f"SELECT added_at FROM {table} WHERE username='alice'"), [(3.0,)])

    def test_motion_requires_actual_script_page(self):
        path = self.db.COMICS_DIR / 'comic' / 'vol_01' / 'script.json'
        path.parent.mkdir(parents=True)
        path.write_text('{"pages": []}', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.db.update_page_motion('comic', 1, 1, {'camera':'still'})
        self.assertEqual(json.loads(path.read_text()), {'pages':[]})
        path.write_text('{"pages": [{"page":1}]}', encoding='utf-8')
        self.db.update_page_motion('comic', 1, 1, {'camera':'still'})
        self.assertEqual(json.loads(path.read_text())['pages'][0]['motion_config'], {'camera':'still'})
        self.assertEqual(json.loads(self.sql("SELECT motion_config_json FROM pages WHERE series_id='comic' AND volume_number=1 AND page_number=1")[0][0]), {'camera':'still'})

        (path.parent / 'publication-policy.json').write_text('{}')
        sealed = path.read_bytes()
        with self.assertRaises(ValueError):
            self.db.update_page_motion('comic', 1, 1, {'camera':'different'})
        self.assertEqual(path.read_bytes(), sealed)

    def test_new_install_gets_a_unique_stable_bootstrap_password(self):
        from backend import novel_bridge
        parent = self.db.COMICS_DIR.parent
        for name in ('one','two'):
            (parent / name).mkdir()
        with patch.dict(os.environ, NOVEL_HUB_PASSWORD=''), patch.object(novel_bridge,'NOVEL_DATA_DIR',parent / 'no-credentials'):
            with patch.object(novel_bridge,'DATA_DIR',parent / 'one'):
                first = novel_bridge._fallback_admin_password()
                self.assertEqual(novel_bridge._fallback_admin_password(), first)
            with patch.object(novel_bridge,'DATA_DIR',parent / 'two'):
                self.assertNotEqual(novel_bridge._fallback_admin_password(), first)

    def test_shelf_delete_is_personal_idempotent_and_compatible_with_toggle(self):
        for path, table, marker in (("/api/bookshelf/comic", "bookshelf", "alice::comic"),
                                    ("/api/novels/novel/bookshelf", "novel_bookshelf", "alice::novel")):
            with self.subTest(path=path):
                self.assertEqual(self.request("DELETE", path, user="")[0], 401)
                for user in ("alice", "bob"):
                    self.assertEqual(self.request("POST", path + "/toggle", user), (200, {"ok": True, "in_bookshelf": True}))
                off = (200, {"ok": True, "in_bookshelf": False})
                self.assertEqual(self.request("DELETE", path, payload={"username": "bob"}), off)
                query = "SELECT deleted_at FROM deleted_tombstones WHERE entity_type=? AND entity_id=?"
                ts = self.sql(query, table + "_off", marker)
                self.assertEqual(len(ts), 1)
                self.assertEqual(self.request("DELETE", path), off)
                self.assertEqual(self.sql(query, table + "_off", marker), ts)
                self.assertEqual(self.sql(f"SELECT username FROM {table}"), [("bob",)])
                self.assertTrue(self.request("POST", path + "/toggle")[1]["in_bookshelf"])
                self.assertEqual(self.sql(query, table + "_off", marker), [])
                self.assertEqual(self.request("POST", path + "/toggle"), off)
                self.assertEqual(len(self.sql(query, table + "_off", marker)), 1)

    def test_removing_absent_membership_blocks_stale_reseed_but_not_unknown_ids(self):
        self.assertEqual(self.request("DELETE", "/api/bookshelf/missing")[0], 200)
        self.assertEqual(self.request("DELETE", "/api/novels/missing/bookshelf")[0], 200)
        self.assertEqual(self.sql("SELECT * FROM deleted_tombstones"), [])
        self.assertEqual(self.request("DELETE", "/api/bookshelf/comic")[0], 200)
        self.db.seed_user_default_bookshelf("alice")
        self.assertEqual(self.sql("SELECT * FROM bookshelf WHERE username='alice'"), [])
        self.assertEqual(self.sql("SELECT entity_type,entity_id FROM deleted_tombstones"), [("bookshelf_off", "alice::comic")])

    def test_empty_novel_shelf_survives_scan_and_reading(self):
        self.assertTrue(self.db.toggle_novel_bookshelf("novel", "admin"))
        self.request("DELETE", "/api/novels/novel/bookshelf", "admin")
        self.assertTrue(self.db.save_novel_reading_progress("novel", "chapter.md", 75, username="admin"))
        self.assertFalse(self.request("GET", "/api/novels", "admin")[1]["novels"][0]["in_bookshelf"])
        self.db.seed_user_default_bookshelf("admin")
        self.assertEqual(self.sql("SELECT * FROM novel_bookshelf"), [])
        self.assertEqual(self.sql("SELECT username, read_percent FROM novel_chapter_progress"), [("admin", 75)])

    def test_progress_is_latest_real_page_not_membership_or_max_volume(self):
        def record(vol, page, user="alice"):
            return self.request("POST", "/api/progress", user, {"series_id": "comic", "volume_number": vol, "page_number": page})[0]

        def summary(user):
            s = self.request("GET", "/api/series", user)[1][0]
            return s["in_bookshelf"], s["last_read_volume"], s["last_read_page"], s["last_read_at"]

        self.sql("INSERT INTO bookshelf(username,series_id,last_read_volume,last_read_page) VALUES ('bob','comic',2,9)")
        self.assertEqual(summary("bob"), (True, 2, 9, 0))  # unmigrated shelf-only position
        self.assertEqual(summary("alice"), (False, 1, 1, 0))
        self.assertEqual(record(2, 9), 200)
        self.sql("UPDATE reading_progress SET updated_at=1")
        self.assertEqual(record(1, 7), 200)  # displayed script page; drawing not required
        off, v, p, ts = summary("alice")
        self.assertEqual((off, v, p), (False, 1, 7))
        self.assertGreater(ts, 1)
        self.assertEqual(record(1, 1, "bob"), 200)
        self.assertEqual(self.sql("SELECT username,last_read_volume,last_read_page FROM bookshelf"), [("bob", 1, 1)])
        self.assertEqual(summary("alice"), (False, 1, 7, ts))
        self.request("POST", "/api/bookshelf/comic/toggle")
        self.request("DELETE", "/api/bookshelf/comic")
        self.assertEqual(summary("alice"), (False, 1, 7, ts))
        self.assertEqual(record(1, 1), 200)
        self.assertEqual(summary("alice")[:3], (False, 1, 1))

    def test_progress_rejects_empty_volume_missing_or_foreign_page_without_writing(self):
        for series, vol, page, expected in (("other", 1, 1, 404), ("comic", 4, 1, 404), ("comic", 3, 1, 404),
                                             ("comic", 1, 9, 404), ("comic", 1, 2, 404), ("comic", 1, 0, 422)):
            with self.subTest(series=series, vol=vol, page=page):
                self.assertEqual(self.request("POST", "/api/progress", payload={"series_id": series, "volume_number": vol,
                                                                              "page_number": page})[0], expected)
        self.assertEqual(self.sql("SELECT * FROM reading_progress"), [])
        self.assertEqual(self.sql("SELECT * FROM bookshelf"), [])

    def test_series_deletion_requires_exact_nonempty_confirmation_and_existing_row(self):
        path = self.db.COMICS_DIR / "comic"
        path.mkdir()
        (path / "page.txt").write_text("page")
        url = "/api/series/comic/delete"
        self.assertEqual(self.request("POST", url, payload={"confirm_title": "《示例》"})[0], 403)
        for value in (None, "", "   ", "示例", "《示例》 ", 1):
            self.assertEqual(self.request("POST", url, "admin", {"confirm_title": value})[0], 400)
        self.assertEqual(self.request("POST", url, "admin", {})[0], 400)
        self.assertEqual(self.request("POST", "/api/series/co!mic/delete", "admin", {"confirm_title": "comic"})[0], 400)
        orphan = self.db.COMICS_DIR / "unknown"
        orphan.mkdir()
        self.assertEqual(self.request("POST", "/api/series/unknown/delete", "admin", {"confirm_title": "unknown"})[0], 404)
        self.assertTrue(orphan.is_dir())
        self.assertFalse((self.db.COMICS_DIR / ".trash").exists())
        code, result = self.request("POST", url, "admin", {"confirm_title": "《示例》"})
        self.assertEqual(code, 200)
        self.assertFalse(path.exists())
        self.assertEqual((Path(result["trash_path"]) / "page.txt").read_text(), "page")
        self.assertEqual(self.sql("SELECT * FROM volumes"), [])
        self.assertEqual(self.sql("SELECT entity_type,entity_id FROM deleted_tombstones"), [("series", "comic")])

    def test_series_deletion_rolls_back_cascades_and_restores_directory_on_db_failure(self):
        path = self.db.COMICS_DIR / "comic"
        path.mkdir()
        (path / "marker").write_bytes(b"original")
        self.sql("CREATE TRIGGER refuse_marker BEFORE INSERT ON deleted_tombstones BEGIN SELECT RAISE(ABORT, 'test'); END")
        status, data = self.request("POST", "/api/series/comic/delete", "admin", {"confirm_title": "comic"})
        self.assertEqual(status, 503)
        self.assertIn("数据库", data["detail"])
        self.assertEqual((path / "marker").read_bytes(), b"original")
        self.assertFalse((self.db.COMICS_DIR / ".trash").exists())
        self.assertEqual(list((self.cfg.WORKSPACE_ROOT / ".trash" / "comics").iterdir()), [])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM pages"), [(3,)])
        self.assertEqual(self.sql("SELECT * FROM deleted_tombstones"), [])

    def test_failed_commit_also_restores_workspace(self):
        path = self.db.COMICS_DIR / "comic"
        path.mkdir()
        self.sql("CREATE TABLE commit_guard(series_id TEXT REFERENCES series(series_id) DEFERRABLE INITIALLY DEFERRED)")
        self.sql("INSERT INTO commit_guard VALUES ('comic')")
        self.assertEqual(self.request("POST", "/api/series/comic/delete", "admin", {"confirm_title": "comic"})[0], 503)
        self.assertTrue(path.is_dir())
        self.assertEqual(self.sql("SELECT COUNT(*) FROM series"), [(1,)])
        self.assertEqual(self.sql("SELECT * FROM deleted_tombstones"), [])

    def test_mark_one_notification_is_admin_only_and_does_not_change_other_items(self):
        first = self.db.add_notification("一", "内容")
        second = self.db.add_notification("二", "内容")
        url = f"/api/notifications/{first}/read"
        self.assertEqual(self.request("POST", url)[0], 403)
        self.assertEqual(self.sql("SELECT is_read FROM notifications ORDER BY id"), [(0,), (0,)])
        for _ in range(2):
            self.assertEqual(self.request("POST", url, "admin")[0], 200)
        self.assertEqual(self.request("POST", f"/api/notifications/{second + 1}/read", "admin")[0], 404)
        self.assertEqual(self.sql("SELECT is_read FROM notifications ORDER BY id"), [(1,), (0,)])
        self.assertEqual(self.request("POST", "/api/notifications/read-all", "admin")[0], 200)
        self.assertEqual(self.sql("SELECT is_read FROM notifications ORDER BY id"), [(1,), (1,)])
