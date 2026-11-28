import http.cookiejar
import json
import unittest
from contextlib import closing
from unittest.mock import patch

if __package__:
    from .support_unified_hub import offline_hub, request_json
else:  # unittest discover -s tests
    from support_unified_hub import offline_hub, request_json


class UnifiedHubIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_root, self.cfg, self.db, self.app_mod, self.runner = self.enterContext(offline_hub())
        status, login = self.req("/api/auth/login", {"username": "admin", "password": "admin888"})
        self.assertEqual(status, 200, login)
        self.admin_token = login["token"]

    def req(self, path: str, body: dict | None = None, headers: dict | None = None, jar=None, *, method=None):
        hdrs = dict(headers or {})
        if headers is None and jar is None and not path.startswith("/api/auth/"):
            hdrs["X-Novel-Token"] = self.admin_token
        return self.runner.run(request_json(self.app_mod.app, path, body, hdrs, jar, method=method))

    def test_synced_novel_without_local_files_keeps_cover_and_returns_404_for_text(self) -> None:
        from urllib.parse import quote
        from backend.novel_bridge import api_novel_cover

        title = "集 & 云"
        self.assertEqual(self.req("/api/novel/books/create", {"title": title})[0], 200)
        book = quote(title)
        with patch("backend.novel_bridge.novel_manager.get_book_path", side_effect=FileNotFoundError):
            cover = api_novel_cover(title)
            self.assertEqual(cover.media_type, "image/svg+xml")
            self.assertIn("集 &amp; 云", cover.body.decode())
            for path in (f"/api/novel/chapters?book={book}", f"/api/novel/chapter?book={book}&file=chapter.md",
                         "/api/novel/cover?book=missing"):
                self.assertEqual(self.req(path)[0], 404)

    def test_01_unified_schema_and_foreign_keys_cascade(self) -> None:
        conn = self.db.get_conn()
        try:
            tables = {
                r["name"]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            expected = {
                "users",
                "revoked_sessions",
                "novels",
                "novel_chapters",
                "series",
                "volumes",
                "pages",
                "bookshelf",
                "reading_progress",
                "novel_comic_links",
                "creation_tasks",
                "notifications",
            }
            self.assertTrue(expected.issubset(tables), f"Missing tables: {expected - tables}")
            fk_on = conn.execute("PRAGMA foreign_keys").fetchone()[0]
            self.assertEqual(fk_on, 1)
        finally:
            conn.close()

    def test_02_novel_creation_chapters_tomato_and_comic_fk_link(self) -> None:
        st, _ = self.req(
            "/api/novel/books/create",
            {"title": "大唐测试录", "author": "测试君", "genre": "国风 / 奇幻", "description": "一本测试小说"},
        )
        self.assertEqual(st, 200)

        st, _ = self.req(
            "/api/novel/save_chapter",
            {
                "book": "大唐测试录",
                "volume": "第一卷",
                "file": "第001章_初雪.md",
                "content": '# 第001章 初雪\n\n长安大雪纷纷,"你好世界"',
            },
        )
        self.assertEqual(st, 200)

        st, fix_data = self.req(
            "/api/novel/tomato_autofix",
            {"book": "大唐测试录", "file": "第001章_初雪.md", "save": True},
        )
        self.assertEqual(st, 200)
        self.assertIn("你好世界", fix_data["content"])

        st, _ = self.req(
            "/api/series/create",
            {
                "series_id": "tang_test_comic",
                "title": "大唐测试录·漫改",
                "subtitle": "联动漫改测试",
                "source_book_id": "大唐测试录",
                "chapter_file": "第001章_初雪.md",
            },
        )
        self.assertEqual(st, 200)

        _, books_res = self.req("/api/novel/books")
        target_book = next(b for b in books_res["books"] if b["title"] == "大唐测试录")
        self.assertEqual(len(target_book["linked_comics"]), 1)
        self.assertEqual(target_book["linked_comics"][0]["series_id"], "tang_test_comic")

        _, series_list = self.req("/api/series")
        target_series = next(s for s in series_list if s["series_id"] == "tang_test_comic")
        self.assertEqual(target_series["source_book_id"], "大唐测试录")
        self.assertEqual(target_series["source_book_chapters"], 1)

        conn = self.db.get_conn()
        try:
            conn.execute("DELETE FROM novels WHERE book_id = ?", ("大唐测试录",))
            conn.commit()
            ch_cnt = conn.execute("SELECT COUNT(*) FROM novel_chapters WHERE book_id = ?", ("大唐测试录",)).fetchone()[0]
            link_cnt = conn.execute("SELECT COUNT(*) FROM novel_comic_links WHERE book_id = ?", ("大唐测试录",)).fetchone()[0]
            s_row = conn.execute("SELECT source_book_id FROM series WHERE series_id = ?", ("tang_test_comic",)).fetchone()
            self.assertEqual(ch_cnt, 0)
            self.assertEqual(link_cnt, 0)
            self.assertIsNone(s_row["source_book_id"])
        finally:
            conn.close()

    def test_03_unified_sso_switch_logout_change_password_and_user_isolation(self) -> None:
        # Create a series before registering Alice so her default shelf includes it,
        # even when this is the only test run.
        book, series = "通行证书架测试", "sso_shelf"
        self.assertEqual(self.req("/api/novel/books/create", {"title": book})[0], 200)
        self.assertEqual(self.req("/api/series/create", {
            "series_id": series, "title": book, "source_book_id": book,
        })[0], 200)
        st, d_admin = self.req("/api/auth/login", {"username": "admin", "password": "admin888"})
        self.assertEqual(st, 200)
        admin_tok = d_admin["token"]

        st, _ = self.req(
            "/api/auth/register_user",
            {"username": "alice", "password": "alice_pass_1"},
            headers={"X-Novel-Token": admin_tok},
        )
        self.assertEqual(st, 200)

        # Single CookieJar tests real browser/WebView single-sign-on across BOTH comic & novel endpoints
        jar = http.cookiejar.CookieJar()

        st, d_alice = self.req("/api/auth/login", {"username": "alice", "password": "alice_pass_1"}, jar=jar)
        self.assertEqual(st, 200)
        alice_tok = d_alice["token"]

        # Cookie automatically authenticates BOTH /api/auth/me, /api/series, AND /api/novel/books
        st, me = self.req("/api/auth/me", jar=jar)
        self.assertEqual(st, 200)
        self.assertEqual(me["username"], "alice")
        self.assertEqual(me["role"], "reader")

        st, books_res = self.req("/api/novel/books", jar=jar)
        self.assertEqual(st, 200)
        self.assertTrue(books_res["ok"])

        # Reader cannot create new users (403)
        st, _ = self.req(
            "/api/auth/register_user",
            {"username": "bob", "password": "bob_pass_1"},
            jar=jar,
        )
        self.assertEqual(st, 403)

        # User-scoped bookshelf toggle & verification
        st, tog = self.req(f"/api/bookshelf/{series}/toggle", {}, jar=jar)
        self.assertEqual(st, 200)
        self.assertFalse(tog["in_bookshelf"])

        # Password change invalidates old session version
        st, _ = self.req(
            "/api/auth/change_password",
            {"old_password": "alice_pass_1", "new_password": "alice_pass_2"},
            jar=jar,
        )
        self.assertEqual(st, 200)
        st, _ = self.req("/api/auth/me", headers={"X-Novel-Token": alice_tok, "X-Logged-Out": "1"})
        self.assertEqual(st, 401)

        # New password works
        st, d_alice2 = self.req("/api/auth/login", {"username": "alice", "password": "alice_pass_2"}, jar=jar)
        self.assertEqual(st, 200)
        alice_tok2 = d_alice2["token"]

        # Logout revokes token & rejects subsequent requests
        st, _ = self.req("/api/auth/logout", {}, jar=jar)
        self.assertEqual(st, 200)
        self.assertTrue(self.db.is_session_revoked(alice_tok2))
        st, _ = self.req("/api/series", jar=jar)
        self.assertEqual(st, 401)

    def test_04_novel_first_constraint_and_full_novel_endpoints(self) -> None:
        # 1. Creating comic without source_book_id MUST be rejected (400)
        st, err = self.req(
            "/api/series/create",
            {"series_id": "no_novel_comic", "title": "无源漫画", "source_book_id": ""},
        )
        self.assertEqual(st, 400)

        st2, _ = self.req(
            "/api/series/create",
            {"series_id": "bad_novel_comic", "title": "不存在源", "source_book_id": "不存在的书"},
        )
        self.assertEqual(st2, 400)

        # 2. App settings save & mask check
        st, _ = self.req(
            "/api/novel/app_settings",
            {"deepseek_enabled": True, "deepseek_api_key": "sk-secret-demo", "auto_write_time": "07:30"},
        )
        self.assertEqual(st, 200)
        st, get_set = self.req("/api/novel/app_settings")
        self.assertEqual(st, 200)
        self.assertEqual(get_set["settings"]["deepseek_api_key"], "********")
        self.assertEqual(get_set["settings"]["auto_write_time"], "07:30")

        # 3. Book meta edit + chapter notes + outline_check + tomato zip + safe delete
        self.req("/api/novel/books/create", {"title": "测试全功能小说", "author": "甲", "genre": "玄幻"})
        self.req(
            "/api/novel/save_chapter",
            {"book": "测试全功能小说", "volume": "第一卷", "file": "第001章_序.md", "content": "# 第001章 序\n\n正文内容测试。"},
        )
        st, _ = self.req(
            "/api/novel/book_meta",
            {"book_id": "测试全功能小说", "description": "新简介", "novel_type": "short_story"},
        )
        self.assertEqual(st, 200)

        st, _ = self.req(
            "/api/novel/save_chapter_notes",
            {"book": "测试全功能小说", "file": "第001章_序.md", "author_note": "作者彩蛋", "chapter_comments": ["很好看"]},
        )
        self.assertEqual(st, 200)
        st, ext = self.req("/api/novel/chapter_extras?book=%E6%B5%8B%E8%AF%95%E5%85%A8%E5%8A%9F%E8%83%BD%E5%B0%8F%E8%AF%B4&file=%E7%AC%AC001%E7%AB%A0_%E5%BA%8F.md")
        self.assertEqual(st, 200)
        self.assertEqual(ext["meta"]["author_note"], "作者彩蛋")

        st, oc = self.req("/api/novel/outline_check?book=%E6%B5%8B%E8%AF%95%E5%85%A8%E5%8A%9F%E8%83%BD%E5%B0%8F%E8%AF%B4&count=2")
        self.assertEqual(st, 200)
        self.assertEqual(oc["check"]["start_chapter"], 2)

        # Delete book rejects wrong confirm_title and accepts exact title
        st, _ = self.req("/api/novel/delete_book", {"book_id": "测试全功能小说", "confirm_title": "错名"})
        self.assertEqual(st, 400)
        st, _ = self.req("/api/novel/delete_book", {"book_id": "测试全功能小说", "confirm_title": "测试全功能小说"})
        self.assertEqual(st, 200)

    def test_05_db_snapshot_merge_and_cloud_failover(self) -> None:
        import backend.cloud_db_sync as sync_mod
        snap = sync_mod.export_db_snapshot()
        self.assertTrue(snap["ok"])
        self.assertIn("series", snap["tables"])
        merged = sync_mod.merge_db_snapshot(snap)
        self.assertIn("users", merged)

        # Simulate broken/missing local DB and verify automatic cloud failover proxy kicks in
        mock_payload = json.dumps([{"series_id": "cloud_fallback_ok", "title": "云端兜底剧集"}]).encode("utf-8")
        with (
            patch.object(sync_mod, "is_local_db_healthy", return_value=False),
            patch("backend.app.is_local_db_healthy", return_value=False),
            patch(
                "backend.app.proxy_to_cloud_api",
                return_value=(200, {"Content-Type": "application/json", "X-DB-Failover": "cloud"}, mock_payload),
            ) as mock_proxy,
        ):
            st, res = self.req("/api/series")
            self.assertEqual(st, 200)
            self.assertTrue(mock_proxy.called)
            self.assertEqual(res[0]["series_id"], "cloud_fallback_ok")
            self.assertEqual(sync_mod.SYNC_STATE["db_mode"], "cloud_failover")

    def test_06_unified_bookshelf_chapter_mapping_and_engines(self) -> None:
        import urllib.parse

        book_name = "书架映射测试书"
        st, _ = self.req(
            "/api/novel/books/create",
            {"title": book_name, "author": "测试君", "genre": "国风 / 奇幻", "description": "书架与章节映射测试"},
        )
        self.assertEqual(st, 200)
        st, _ = self.req(
            "/api/novel/save_chapter",
            {"book": book_name, "volume": "第一卷", "file": "第001章_初雪.md", "content": "# 第001章 初雪\n\n长安大雪。"},
        )
        self.assertEqual(st, 200)
        st, _ = self.req(
            "/api/series/create",
            {
                "series_id": "shelf_map_comic",
                "title": "书架映射测试书·漫改",
                "subtitle": "映射测试",
                "source_book_id": book_name,
                "chapter_file": "第001章_初雪.md",
            },
        )
        self.assertEqual(st, 200)

        # Check chapter comic mapping & unified bookshelf
        st, novels_res = self.req("/api/novels")
        self.assertEqual(st, 200)
        target = next((n for n in novels_res["novels"] if n["book_id"] == book_name), None)
        self.assertIsNotNone(target)
        self.assertIn("第001章_初雪.md", target.get("chapter_comic_map", {}))

        # Toggle novel bookshelf off then back on and record chapter progress
        qbook = urllib.parse.quote(book_name)
        st, t1 = self.req(f"/api/novels/{qbook}/bookshelf/toggle", {})
        self.assertEqual(st, 200)
        initial_state = t1["in_bookshelf"]
        st, t2 = self.req(f"/api/novels/{qbook}/bookshelf/toggle", {})
        self.assertEqual(st, 200)
        self.assertNotEqual(t2["in_bookshelf"], initial_state)
        if not t2["in_bookshelf"]:
            self.req(f"/api/novels/{qbook}/bookshelf/toggle", {})

        st, p_res = self.req("/api/novels/progress", {"book_id": book_name, "chapter_file": "第001章_初雪.md"})
        self.assertEqual(st, 200)

        # Verify chapters endpoint attaches comic_map and deduplicates safely
        st, chs = self.req(f"/api/novel/chapters?book={qbook}")
        self.assertEqual(st, 200)
        self.assertEqual(len(chs["chapters"]), 1)
        self.assertEqual(chs["chapters"][0]["comic_map"]["series_id"], "shelf_map_comic")

        # Exercise the real catalog merge, with both device discovery calls offline.
        catalog = {"engines": [{"id": "antigravity", "available": True}]}
        with (
            patch("desktop_agents.catalog", return_value=catalog),
            patch("deepseek_client.discover", return_value=None),
        ):
            st, eng = self.req("/api/novel/engines")
        self.assertEqual(st, 200)
        self.assertEqual(eng["engines"], catalog["engines"])
        self.assertEqual(eng["source"], "local_desktop")

        # Verify chapter delete & comic series safe delete endpoints
        st, dc = self.req("/api/novel/delete_chapter", {"book_id": book_name, "file": "第001章_初雪.md"})
        self.assertEqual(st, 200)
        st, chs_after = self.req(f"/api/novel/chapters?book={qbook}")
        self.assertEqual(st, 200)
        self.assertEqual(len(chs_after["chapters"]), 0)

        # Deleting comic series rejects wrong title then deletes cleanly
        st, _ = self.req("/api/series/shelf_map_comic/delete", {"confirm_title": "错误名称"})
        self.assertEqual(st, 400)
        st, ds = self.req("/api/series/shelf_map_comic/delete", {"confirm_title": "书架映射测试书·漫改"})
        self.assertEqual(st, 200)
        _, series_after = self.req("/api/series")
        self.assertFalse(any(s["series_id"] == "shelf_map_comic" for s in series_after))

        # Verify deletion tombstones & prefix cache invalidation
        from backend.cloud_db_sync import export_db_snapshot
        snap = export_db_snapshot()
        tombs = {(t["entity_type"], t["entity_id"]) for t in snap["tables"].get("deleted_tombstones", [])}
        self.assertIn(("series", "shelf_map_comic"), tombs)
        self.assertIn(("novel_chapter", f"{book_name}::第001章_初雪.md"), tombs)



    def test_07_self_registration_reader_permissions_and_resume_position(self) -> None:
        from urllib.parse import quote

        book = "阅读隔离测试"
        chapter = "第001章_测试.md"
        self.assertEqual(self.req("/api/novel/books/create", {"title": book})[0], 200)
        self.assertEqual(self.req("/api/novel/save_chapter", {
            "book": book, "file": chapter, "content": "# 测试\n\n" + "阅读正文。" * 50,
        })[0], 200)
        self.assertEqual(self.req("/api/novels", headers={})[0], 401)
        self.assertEqual(self.req("/api/auth/register", {"username": "ADMIN", "password": "test-password"})[0], 400)

        tokens = []
        for username in ("progress_reader_a", "读者乙"):
            status, result = self.req("/api/auth/register", {"username": username, "password": "test-password"})
            self.assertEqual(status, 200)
            self.assertEqual(result["role"], "reader")
            self.assertTrue(result["token"].isascii())
            tokens.append({"X-Novel-Token": result["token"]})
            self.assertEqual(self.req("/api/auth/me", headers=tokens[-1])[1]["username"], username)
        self.assertEqual(self.req("/api/auth/register", {
            "username": "progress_reader_a", "password": "test-password"
        })[0], 409)
        with closing(self.db.get_conn()) as connection, connection:
            connection.execute("UPDATE users SET role='admin' WHERE username='progress_reader_a'")
        for path, body in [
            ("/api/novel/save_chapter", {"book": book, "file": chapter, "content": "changed"}),
            ("/api/auth/users", None),
            ("/api/creation/state", None),
            ("/api/sync/upload-file", {"rel_path": "ignored.md", "content_b64": ""}),
        ]:
            self.assertEqual(self.req(path, body, headers=tokens[0])[0], 403, path)

        path = f"/api/novel/chapters?book={quote(book)}"
        payload = {"book_id": book, "chapter_file": chapter, "read_percent": 70, "char_offset": 100}
        self.assertEqual(self.req("/api/novels/progress", payload, headers=tokens[0])[0], 200)
        payload.update(read_percent=30, char_offset=40)
        self.assertEqual(self.req("/api/novels/progress", payload, headers=tokens[0])[0], 200)
        status, result = self.req(path, headers=tokens[0])
        self.assertEqual(status, 200)
        self.assertEqual(result["last_read_chapter"], chapter)
        self.assertEqual(result["chapter_progress_map"][chapter]["read_percent"], 70)
        self.assertEqual(result["last_char_offset"], 40)
        self.assertEqual(self.req(path, headers=tokens[1])[1]["chapter_progress_map"], {})
        self.assertEqual(self.req("/api/novels/progress", {
            **payload, "chapter_file": "unpublished.md",
        }, headers=tokens[0])[0], 404)

    def test_08_comic_opens_codex_draft_once_not_an_automatic_submission(self) -> None:
        from pathlib import Path
        from backend import comic_agent

        book, series = "漫画派发验收", "comic_variant_qa"
        self.assertEqual(self.req("/api/novel/books/create", {"title": book})[0], 200)
        self.assertEqual(self.req("/api/series/create", {
            "series_id": series, "title": book, "source_book_id": book,
        })[0], 200)
        settings = {"series_id": series, "volume_number": 1}
        with patch.object(comic_agent, "_windows") as desktop:
            desktop.return_value.returncode = 2
            self.assertEqual(self.req("/api/creation/models")[0], 503)
            self.assertEqual(self.req("/api/creation/start", settings)[0], 503)
            self.assertFalse((self.cfg.TASKS_DIR / "current_task.json").exists())
            desktop.return_value.returncode = 0
            desktop.return_value.stdout = b"test-version"
            self.assertEqual(self.req("/api/creation/models")[1]["id"], "codex_desktop")
            desktop.reset_mock()
            status, result = self.req("/api/creation/start", settings)
            self.assertEqual(status, 200, result)
            self.assertTrue(result["requires_user_submit"])
            self.assertEqual(result["dispatch_status"], "awaiting_user")
            draft = Path(result["draft_dir"])
            self.assertTrue(draft.is_relative_to(self.cfg.TASKS_DIR / "comic_drafts"))
            self.assertEqual(draft.name, result["task_id"])
            self.assertTrue((draft / comic_agent.TASK_FILE).exists())
            from urllib.parse import parse_qs, urlparse
            link = urlparse(desktop.call_args.args[1])
            self.assertEqual((link.scheme, link.netloc), ("codex", "new"))
            args = parse_qs(link.query)
            self.assertEqual(args["path"], [str(self.cfg.WORKSPACE_ROOT)])
            self.assertIn((draft / comic_agent.TASK_FILE).relative_to(self.cfg.WORKSPACE_ROOT).as_posix(), args["prompt"][0])
            self.assertNotIn(book, args["prompt"][0])
            self.assertEqual(self.req("/api/creation/start", settings)[0], 400)
            self.assertEqual(desktop.call_count, 2)  # probe, one desktop launch only

    def test_09_comic_rejects_cloud_and_non_draft_workspace(self) -> None:
        from backend import comic_agent

        with patch.object(comic_agent, "_windows") as launch:
            with self.assertRaisesRegex(ValueError, "专用候选工作区"):
                comic_agent.open_draft(self.cfg.WORKSPACE_ROOT)
            with patch.object(self.app_mod, "IS_CLOUD", True), patch.object(self.app_mod, "_validate_cloud_token", return_value=(True, "admin", "admin")):
                for path, body in [("/api/creation/models", None), ("/api/creation/start", {"series_id":"mock","volume_number":1}),
                                   ("/api/creation/open-workspace", {})]:
                    self.assertEqual(self.req(path, body)[0], 409)
            launch.assert_not_called()


    def test_10_gated_volume_stays_hidden_until_a_complete_download_set_is_published(self) -> None:
        from PIL import Image
        from backend.comic_publication import RECEIPT, file_digest, publish_draft, require_publication

        book, series = "漫画原图门禁测试", "publication_qa"
        self.assertEqual(self.req("/api/novel/books/create", {"title": book})[0], 200)
        self.assertEqual(self.req("/api/series/create",
            {"series_id": series, "title": book, "source_book_id": book, "planned_pages": 20})[0], 200)
        live = self.cfg.COMICS_DIR / series / "vol_01"
        require_publication(live)
        (live / "status.json").write_text('{"status":"completed"}', encoding="utf-8")
        Image.new("RGB", (768, 1024), (120, 20, 80)).save(live / "page_01.png")
        self.db.sync_workspace_comics()
        info = self.db.get_volume_pages(series, 1)
        self.assertEqual(info["volume"]["completed_pages"], 0)
        self.assertEqual(info["pages"], [])

        draft = self.tmp_root / "publication_draft"
        draft.mkdir()
        thread = "https://chatgpt.com/c/test-thread"
        entries = []
        for number in range(1, 21):
            name = f"page_{number:02d}.png"
            Image.new("RGB", (768, 1024), (number, 30, 80)).save(draft / name)
            entries.append({"page": number, "filename": name, "message_id": f"simulated-gpt-message-{number}",
                            "sha256": file_digest(draft / name)})
        (draft / "story.md").write_text("模拟剧本", encoding="utf-8")
        (draft / "script.json").write_text(json.dumps({
            "total_pages": 20, "pages": [{"page": p["page"], "image": p["filename"]} for p in entries]
        }), encoding="utf-8")
        receipt = {"source": "chatgpt_browser_download", "conversation_url": thread, "pages": entries}
        (draft / RECEIPT).write_text(json.dumps(receipt), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "绑定对话"):
            publish_draft(draft, live, 20, "https://chatgpt.com/c/elsewhere")
        publish_draft(draft, live, 20, thread)
        self.db.sync_workspace_comics()
        info = self.db.get_volume_pages(series, 1)
        self.assertEqual(info["volume"]["status"], "completed")
        self.assertEqual(len(info["pages"]), 20)
        (live / "page_01.png").write_bytes(b"changed")
        self.db.sync_workspace_comics()
        self.assertEqual(self.db.get_volume_pages(series, 1)["pages"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
