"""单用户 novel_studio.db、只读旧库迁移、增量章节索引、快照 Diff、回收站、ZIP 导出与 SSE 集成测试。"""
import hashlib
import io
import json
import os
import sqlite3
import time
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

from PIL import Image

if __package__:
    from .support_unified_hub import offline_hub, request_json, request_raw
else:
    from support_unified_hub import offline_hub, request_json, request_raw


def _build_legacy_unified_db(db_path: Path) -> None:
    """构造与真实线上/本地一致的旧 unified_hub.db（含 admin 与非 admin 读者数据及旧漫画表）。"""
    with closing(sqlite3.connect(str(db_path))) as conn, conn:
        conn.executescript(
            """
            CREATE TABLE users (username TEXT PRIMARY KEY, password_hash TEXT, role TEXT);
            CREATE TABLE series (series_id TEXT PRIMARY KEY, title TEXT);
            CREATE TABLE novels (book_id TEXT PRIMARY KEY, title TEXT);
            CREATE TABLE novel_bookshelf (
                username TEXT NOT NULL,
                book_id TEXT NOT NULL,
                added_at REAL,
                last_read_chapter TEXT DEFAULT '',
                last_read_percent INTEGER DEFAULT 0,
                last_char_offset INTEGER DEFAULT 0,
                last_read_at REAL DEFAULT 0,
                PRIMARY KEY(username, book_id)
            );
            CREATE TABLE novel_chapter_progress (
                username TEXT NOT NULL,
                book_id TEXT NOT NULL,
                chapter_file TEXT NOT NULL,
                read_percent INTEGER DEFAULT 0,
                char_offset INTEGER DEFAULT 0,
                scroll_ratio REAL DEFAULT 0.0,
                updated_at REAL DEFAULT 0,
                PRIMARY KEY(username, book_id, chapter_file)
            );
            INSERT INTO users VALUES ('admin', 'pbkdf2_sha256$x$y', 'admin'), ('test', 'pbkdf2_sha256$a$b', 'reader');
            INSERT INTO series VALUES ('changan_fox', '旧漫画');
            INSERT INTO novels VALUES ('星海长歌', '星海长歌'), ('山河旧卷', '山河旧卷');
            INSERT INTO novel_bookshelf VALUES
                ('admin', '星海长歌', 1700000100.0, '第002章_暗流.md', 64, 880, 1700000900.0),
                ('admin', '山河旧卷', 1700000200.0, '第001章_序幕.md', 15, 200, 1700000300.0),
                ('test',  '星海长歌', 1700000500.0, '第001章_启程.md', 99, 999, 1700009999.0);
            INSERT INTO novel_chapter_progress VALUES
                ('admin', '星海长歌', '第002章_暗流.md', 68, 910, 0.68, 1700000950.0),
                ('test',  '星海长歌', '第001章_启程.md', 99, 999, 0.99, 1700009999.0);
            """
        )


class NovelLibraryAndDataTests(unittest.TestCase):
    def test_01_schema_has_7_core_tables_and_zero_legacy_tables(self) -> None:
        with offline_hub() as (_root, _cfg, db, _app_mod, _runner):
            with closing(db.get_conn()) as conn:
                tables = {
                    r["name"]
                    for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                expected = {
                    "novels",
                    "novel_chapters",
                    "novel_bookshelf",
                    "novel_chapter_progress",
                    "writing_tasks",
                    "chapter_revisions",
                    "deleted_tombstones",
                    "meta_kv",
                }
                self.assertTrue(expected.issubset(tables), f"Missing tables: {expected - tables}")
                for forbidden in ("users", "revoked_sessions", "series", "volumes", "pages", "bookshelf", "reading_progress"):
                    self.assertNotIn(forbidden, tables)
                self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)

    def test_02_readonly_migration_from_legacy_unified_db_preserves_admin_only_and_untouched_source(self) -> None:
        """首次启动以 ?mode=ro 只读迁入 admin 书架与 rel_path 精确进度，旧库 SHA-256 零变动。"""
        legacy_sha_before: list[str] = []

        def setup_legacy(legacy_db: Path) -> None:
            _build_legacy_unified_db(legacy_db)
            legacy_sha_before.append(hashlib.sha256(legacy_db.read_bytes()).hexdigest())

        with offline_hub(legacy_db_setup=setup_legacy) as (_root, cfg, db, app_mod, runner):
            # 在磁盘放入对应两本书及多卷章节，验证重新触发迁移时能精确回填跨卷唯一 rel_path
            legacy_db = cfg.LEGACY_UNIFIED_DB_PATH
            for book, rel, text in (
                ("星海长歌", "第一卷/第001章_启程.md", "# 第001章 启程\n\n星辰初现。"),
                ("星海长歌", "第二卷/第002章_暗流.md", "# 第002章 暗流\n\n暗潮涌动。"),
                ("山河旧卷", "卷一/第001章_序幕.md", "# 第001章 序幕\n\n山河万里。"),
            ):
                p = cfg.NOVELS_DIR / book / "01_正文" / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                (cfg.NOVELS_DIR / book / "00_设定集").mkdir(parents=True, exist_ok=True)
                p.write_text(text, encoding="utf-8")

            # 清空迁移标记后在真实磁盘章节就绪状态下执行一次性迁移
            with closing(db.get_conn()) as conn, conn:
                conn.execute("DELETE FROM meta_kv WHERE key = 'migrated_from_unified_v1'")
            db.sync_novels_from_disk(force=True)
            mig1 = db.migrate_from_unified_db_once(legacy_db)
            self.assertTrue(mig1.get("migrated"))
            self.assertEqual(mig1["shelf_rows"], 2)

            # 第二次调用严格幂等跳过
            mig2 = db.migrate_from_unified_db_once(legacy_db)
            self.assertTrue(mig2.get("skipped"))

            # 校验旧 unified_hub.db 字节哈希完全未改变（绝未写入或 DROP）
            legacy_sha_after = hashlib.sha256(legacy_db.read_bytes()).hexdigest()
            self.assertEqual(legacy_sha_after, legacy_sha_before[0])

            # 校验仅迁入 admin 数据，且 chapter_file 精确映射为跨卷唯一 rel_path
            st, res = runner.run(request_json(app_mod.app, "/api/novel/books"))
            self.assertEqual(st, 200)
            by_id = {b["book_id"]: b for b in res["books"]}
            self.assertEqual(by_id["星海长歌"]["last_read_rel_path"], "第二卷/第002章_暗流.md")
            self.assertEqual(by_id["星海长歌"]["last_read_percent"], 68)
            self.assertEqual(by_id["星海长歌"]["last_char_offset"], 910)
            self.assertAlmostEqual(by_id["星海长歌"]["last_scroll_ratio"], 0.68, places=2)
            # test 用户的 第001章_启程.md (99%) 绝不可混入
            prog = db.get_progress_map("星海长歌")
            self.assertNotIn("第一卷/第001章_启程.md", prog["chapters"])
            # 山河旧卷虽无 novel_chapter_progress，也从 novel_bookshelf 兜底无损回填
            self.assertEqual(by_id["山河旧卷"]["last_read_rel_path"], "卷一/第001章_序幕.md")
            self.assertEqual(by_id["山河旧卷"]["last_read_percent"], 15)

    def test_03_incremental_mtime_size_scan_and_cross_volume_unique_rel_path(self) -> None:
        """验证 (file_mtime_ns, file_size) 增量索引零重读，以及跨卷同名章节互不覆盖。"""
        with offline_hub() as (_root, cfg, db, app_mod, runner):
            st, _ = runner.run(request_json(app_mod.app, "/api/novel/books", {"title": "双卷测试书"}))
            self.assertEqual(st, 200)
            for vol, content in (
                ("第一卷", "# 第一章 卷一开篇\n\n第一卷内容。"),
                ("第二卷", "# 第一章 卷二开篇\n\n第二卷更长的正文内容。"),
            ):
                st, _ = runner.run(
                    request_json(
                        app_mod.app,
                        "/api/novel/save_chapter",
                        {"book": "双卷测试书", "volume": vol, "file": "第001章.md", "content": content},
                    )
                )
                self.assertEqual(st, 200)

            # 首次全量同步后，第二次 force 扫描应 0 次重读（全部命中 mtime_ns + size 缓存）
            stats1 = db.sync_novels_from_disk(force=True)
            self.assertEqual(stats1["chapters_rehashed"], 0)
            self.assertEqual(stats1["chapters_cached"], 2)

            # 仅修改第二卷章节 -> 仅重算 1 章
            ch2 = cfg.NOVELS_DIR / "双卷测试书" / "01_正文" / "第二卷" / "第001章.md"
            ch2.write_text("# 第一章 卷二开篇\n\n第二卷已更新并且字数变长。", encoding="utf-8")
            stats2 = db.sync_novels_from_disk(force=True)
            self.assertEqual(stats2["chapters_rehashed"], 1)
            self.assertEqual(stats2["chapters_cached"], 1)

            # 分别保存两卷同名章节进度，互不覆盖
            for rel, pct in (("第一卷/第001章.md", 30), ("第二卷/第001章.md", 85)):
                st, _ = runner.run(
                    request_json(
                        app_mod.app,
                        "/api/novel/progress",
                        {"book_id": "双卷测试书", "rel_path": rel, "read_percent": pct},
                    )
                )
                self.assertEqual(st, 200)
            st, ch_list = runner.run(request_json(app_mod.app, f"/api/novel/chapters?book={quote('双卷测试书')}"))
            self.assertEqual(st, 200)
            self.assertEqual(len(ch_list["chapters"]), 2)
            by_rel = {c["rel_path"]: c for c in ch_list["chapters"]}
            self.assertEqual(by_rel["第一卷/第001章.md"]["read_percent"], 30)
            self.assertEqual(by_rel["第二卷/第001章.md"]["read_percent"], 85)

    def test_04_revisions_diff_restore_trash_zip_cover_and_sse(self) -> None:
        """覆盖历史快照 Diff/恢复、回收站还原、multipart 封面上传、真实 HTTP ZIP 下载与 SSE 快照。"""
        with offline_hub() as (_root, _cfg, _db, app_mod, runner):
            book = "墨枢全流程测试"
            qbook = quote(book)
            st, _ = runner.run(request_json(app_mod.app, "/api/novel/books", {"title": book, "author": "测试作者"}))
            self.assertEqual(st, 200)

            # 1. 保存初稿 & 二稿 -> 自动生成历史快照
            st, s1 = runner.run(
                request_json(
                    app_mod.app,
                    "/api/novel/save_chapter",
                    {"book": book, "volume": "第一卷", "file": "第001章_初雪.md", "content": "# 第001章 初雪\n\n第一版正文。"},
                )
            )
            self.assertEqual(st, 200)
            rel = s1["rel_path"]

            st, s2 = runner.run(
                request_json(
                    app_mod.app,
                    "/api/novel/save_chapter",
                    {"book": book, "rel_path": rel, "content": "# 第001章 初雪\n\n第二版精修正文。"},
                )
            )
            self.assertEqual(st, 200)
            self.assertIsNotNone(s2["revision_id"])
            rev_id = s2["revision_id"]

            # 查询历史快照与行级 Diff
            st, revs = runner.run(request_json(app_mod.app, f"/api/novel/revisions?book={qbook}&rel_path={quote(rel)}"))
            self.assertEqual(st, 200)
            self.assertEqual(len(revs["revisions"]), 1)

            st, rev_detail = runner.run(request_json(app_mod.app, f"/api/novel/revisions/{rev_id}"))
            self.assertEqual(st, 200)
            diff_types = {d["type"] for d in rev_detail["revision"]["diff_lines"]}
            self.assertIn("delete", diff_types)
            self.assertIn("insert", diff_types)

            # 一键恢复旧版快照并自动备份当前版本
            st, restored = runner.run(request_json(app_mod.app, f"/api/novel/revisions/{rev_id}/restore", {}))
            self.assertEqual(st, 200)
            self.assertIn("第一版正文", restored["content"])
            self.assertIsNotNone(restored["backup_revision_id"])

            # 2. 真实 HTTP GET ZIP 导出（保 APK 2.5.1 DownloadManager 兼容）
            st, hdrs, zip_bytes = runner.run(request_raw(app_mod.app, f"/api/novel/export_tomato_zip?book={qbook}"))
            self.assertEqual(st, 200)
            self.assertIn("application/zip", hdrs.get("content-type", ""))
            with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                self.assertIsNone(zf.testzip())
                self.assertGreater(len(zf.namelist()), 0)

            # 3. 零依赖 multipart/form-data 封面上传
            img_buf = io.BytesIO()
            Image.new("RGB", (320, 480), (40, 30, 20)).save(img_buf, format="PNG")
            boundary = "----MoShuBoundary7MA4YWxkTrZu0gW"
            mp_body = (
                f"--{boundary}\r\n"
                'Content-Disposition: form-data; name="file"; filename="cover.png"\r\n'
                "Content-Type: image/png\r\n\r\n"
            ).encode("utf-8") + img_buf.getvalue() + f"\r\n--{boundary}--\r\n".encode("utf-8")
            st, _, raw_up = runner.run(
                request_raw(
                    app_mod.app,
                    f"/api/novel/books/{qbook}/cover",
                    body=mp_body,
                    headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
                    method="POST",
                )
            )
            self.assertEqual(st, 200, raw_up)
            st, cov_hdrs, cov_bytes = runner.run(request_raw(app_mod.app, f"/api/novel/cover?book={qbook}"))
            self.assertEqual(st, 200)
            self.assertIn("image/png", cov_hdrs.get("content-type", ""))
            self.assertGreater(len(cov_bytes), 100)

            # 4. 删除章节入回收站并一键还原
            st, del_res = runner.run(
                request_json(app_mod.app, "/api/novel/delete_chapter", {"book": book, "rel_path": rel})
            )
            self.assertEqual(st, 200)
            trash_id = del_res["trash_id"]
            st, trash_list = runner.run(request_json(app_mod.app, f"/api/novel/trash?book={qbook}"))
            self.assertEqual(st, 200)
            self.assertTrue(any(item["trash_id"] == trash_id for item in trash_list["items"]))

            st, rest_res = runner.run(request_json(app_mod.app, "/api/novel/trash/restore", {"trash_id": trash_id}))
            self.assertEqual(st, 200, rest_res)
            st, ch_after = runner.run(request_json(app_mod.app, f"/api/novel/chapter?book={qbook}&rel_path={quote(rel)}"))
            self.assertEqual(st, 200)
            self.assertIn("第一版正文", ch_after["content"])

            # 5. SSE 任务流快照事件（?once=1）
            st, sse_hdrs, sse_bytes = runner.run(request_raw(app_mod.app, "/api/novel/tasks/stream?once=1"))
            self.assertEqual(st, 200)
            self.assertIn("text/event-stream", sse_hdrs.get("content-type", ""))
            self.assertIn(b"event: snapshot", sse_bytes)

            # 6. /api/health 暴露旧 local_bridge 冲突告警
            with patch.object(
                app_mod,
                "_detect_legacy_bridge_warning",
                return_value={"detected": True, "processes": ["local_bridge.py (PID 1234)"], "message": "检测到旧守护进程"},
            ):
                st, health = runner.run(request_json(app_mod.app, "/api/health"))
                self.assertEqual(st, 200)
                self.assertTrue(health["legacy_bridge_warning"]["detected"])
                self.assertIn("local_bridge.py", health["legacy_bridge_warning"]["processes"][0])

    def test_05_volumes_rename_reorder_settings_audit_extras_and_book_delete_restore(self) -> None:
        """覆盖空分卷展示、章节重命名进度迁移、自定义重排、设定 CRUD、三平台智审、章评与整书软删恢复。"""
        with offline_hub() as (_root, _cfg, _db, app_mod, runner):
            book = "青莲剑歌"
            qbook = quote(book)
            st, _ = runner.run(request_json(app_mod.app, "/api/novel/books", {"title": book, "author": "测试君"}))
            self.assertEqual(st, 200)

            # 1. 新建空分卷并在 /chapters 立即可见
            st, vres = runner.run(request_json(app_mod.app, "/api/novel/volumes", {"book": book, "volume": "第二卷_风起"}))
            self.assertEqual(st, 200, vres)
            st, ch_data = runner.run(request_json(app_mod.app, f"/api/novel/chapters?book={qbook}"))
            self.assertEqual(st, 200)
            self.assertIn("第二卷_风起", [v["volume"] for v in ch_data["volumes"]])

            # 2. 保存两章、写进度、重命名第一章并验证进度随 rel_path 迁移，再测试自定义重排
            for fn, txt in (
                ("第001章_初逢.md", "# 第001章 初逢\n\n长安雪夜，剑光初现。"),
                ("第002章_问剑.md", "# 第002章 问剑\n\n青莲剑意直冲云霄，超长测试文本用于智审校验。"),
            ):
                st, _ = runner.run(
                    request_json(app_mod.app, "/api/novel/save_chapter", {"book": book, "volume": "第一卷", "file": fn, "content": txt})
                )
                self.assertEqual(st, 200)

            st, _ = runner.run(
                request_json(app_mod.app, "/api/novel/progress", {"book_id": book, "rel_path": "第一卷/第001章_初逢.md", "read_percent": 66})
            )
            self.assertEqual(st, 200)

            st, renamed = runner.run(
                request_json(
                    app_mod.app,
                    "/api/novel/chapters/rename",
                    {"book": book, "rel_path": "第一卷/第001章_初逢.md", "new_filename": "第001章_雪夜初逢.md"},
                )
            )
            self.assertEqual(st, 200, renamed)
            new_rel = renamed["rel_path"]
            self.assertEqual(new_rel, "第一卷/第001章_雪夜初逢.md")

            # 重排：把第 2 章排到第 1 章之前
            st, _ = runner.run(
                request_json(
                    app_mod.app,
                    "/api/novel/chapters/reorder",
                    {"book": book, "volume": "第一卷", "order": ["第一卷/第002章_问剑.md", new_rel]},
                )
            )
            self.assertEqual(st, 200)
            st, ch_after = runner.run(request_json(app_mod.app, f"/api/novel/chapters?book={qbook}"))
            self.assertEqual(st, 200)
            rels = [c["rel_path"] for c in ch_after["chapters"]]
            self.assertEqual(rels, ["第一卷/第002章_问剑.md", new_rel])
            # 进度已随重命名无缝迁移到新 rel_path
            self.assertEqual(ch_after["chapter_progress_map"][new_rel]["read_percent"], 66)

            # 3. 设定集 CRUD 与软删
            st, _ = runner.run(
                request_json(app_mod.app, "/api/novel/setting", {"book": book, "file": "02_人物卡.md", "content": "# 人物\n\n沈清风"})
            )
            self.assertEqual(st, 200)
            st, slist = runner.run(request_json(app_mod.app, f"/api/novel/settings?book={qbook}"))
            self.assertEqual(st, 200)
            char_doc = next(s for s in slist["settings"] if s["filename"] == "02_人物卡.md")
            self.assertEqual(char_doc["category"], "characters")
            st, sdel = runner.run(
                request_json(app_mod.app, f"/api/novel/setting?book={qbook}&file={quote('02_人物卡.md')}", method="DELETE")
            )
            self.assertEqual(st, 200, sdel)

            # 4. 创作记忆与细纲预检
            st, mem = runner.run(request_json(app_mod.app, f"/api/novel/writing_memory?book={qbook}"))
            self.assertEqual(st, 200)
            self.assertIn("summary_stats", mem)
            st, chk = runner.run(request_json(app_mod.app, f"/api/novel/outline_check?book={qbook}&count=1"))
            self.assertEqual(st, 200)
            self.assertIn("check", chk)

            # 5. 三平台智审（含七猫 20 字纯标题检查）与章评保存/复核
            st, audit_qm = runner.run(
                request_json(app_mod.app, f"/api/novel/tomato_clean?book={qbook}&rel_path={quote(new_rel)}&platform=qimao")
            )
            self.assertEqual(st, 200)
            self.assertTrue(audit_qm["qimao_title_ok"])

            st, notes_res = runner.run(
                request_json(
                    app_mod.app,
                    "/api/novel/save_chapter_notes",
                    {"book": book, "rel_path": new_rel, "author_note": "感谢追读！", "chapter_comments": ["好文必追"]},
                )
            )
            self.assertEqual(st, 200, notes_res)
            st, conf_res = runner.run(
                request_json(app_mod.app, "/api/novel/confirm_chapter_extras", {"book": book, "rel_path": new_rel})
            )
            self.assertEqual(st, 200, conf_res)

            # 6. 桌面端油猴脚本下载（空 token，直连本机）
            st, _, js_bytes = runner.run(request_raw(app_mod.app, "/api/fanqie_publisher.user.js", host="127.0.0.1:18666"))
            self.assertEqual(st, 200)
            self.assertIn(b"http://127.0.0.1:18666", js_bytes)

            # 7. 整书二次确认删除与回收站一键还原
            st, _ = runner.run(request_json(app_mod.app, f"/api/novel/books/{qbook}", {"confirm_title": "错误书名"}, method="DELETE"))
            self.assertEqual(st, 400)
            st, bdel = runner.run(request_json(app_mod.app, f"/api/novel/books/{qbook}", {"confirm_title": book}, method="DELETE"))
            self.assertEqual(st, 200, bdel)
            st, brest = runner.run(request_json(app_mod.app, "/api/novel/trash/restore", {"trash_id": bdel["trash_id"]}))
            self.assertEqual(st, 200, brest)
            st, books_after = runner.run(request_json(app_mod.app, "/api/novel/books"))
            self.assertTrue(any(b["book_id"] == book for b in books_after["books"]))

    def test_06_m2_contracts_memory_autowrite_audit_wake_draft_and_create_book(self) -> None:
        """覆盖 M2 全链路修复：writing_memory 列表结构、auto_write/status、三平台智审字段、create_book/wake/pending_draft。"""
        with offline_hub() as (_root, cfg, _db, app_mod, runner):
            book = "青锋录"
            qbook = quote(book)

            # 1. create_book(init_ai_settings=True) 应派发 create_new_novel 而非 settings_expand
            submitted_calls: list[dict[str, object]] = []

            class _FakeRunner:
                def list_tasks(self, **_kwargs):
                    return [
                        {
                            "task_id": "t_aw_01",
                            "status": "running",
                            "chapter_count": 2,
                            "logs": ["[10:00:00] 续写进度 1/2"],
                        }
                    ]

                def submit_task(self, bid, **kwargs):
                    submitted_calls.append({"book_id": bid, **kwargs})
                    return {"task_id": "mock_init_1", "book_id": bid, **kwargs}

            fake_runner = _FakeRunner()
            with patch.object(app_mod, "get_task_runner", return_value=fake_runner):
                st, created = runner.run(
                    request_json(
                        app_mod.app,
                        "/api/novel/books",
                        {
                            "title": book,
                            "author": "墨笔",
                            "genre": "仙侠",
                            "novel_type": "short_story",
                            "description": "短篇反转测试",
                            "init_ai_settings": True,
                        },
                    )
                )
                self.assertEqual(st, 200, created)
                self.assertEqual(created["init_task_id"], "mock_init_1")
                self.assertEqual(submitted_calls[0]["workflow"], "create_new_novel")
                self.assertEqual(submitted_calls[0]["action"], "create_new_novel")
                self.assertEqual(submitted_calls[0]["extra_data"]["novel_type"], "short_story")

                # 2. /api/novel/auto_write/status 含 novel_reports 与 list 任务时不崩 500 并返回完整结构
                from backend.novel import auto_writer as novel_auto_writer

                novel_auto_writer.save_auto_write_status(
                    {
                        "enabled": True,
                        "status": "running",
                        "active_engine": "deepseek",
                        "message": "自动连更调度中",
                        "last_run_date": "2026-12-29",
                        "last_run_time": 1700000100.0,
                        "probe_reports": {"deepseek": {"ok": True, "message": "在线"}},
                        "novel_reports": {
                            book: {"ok": True, "step": "writing_dispatched", "result": {"task_id": "t_aw_01"}, "previous_completed": 0}
                        },
                    },
                    app_mod._settings_dir(),
                )
                st, aw_res = runner.run(request_json(app_mod.app, "/api/novel/auto_write/status"))
                self.assertEqual(st, 200, aw_res)
                for key in ("enabled", "status", "active_engine", "message", "last_run_date", "last_run_time", "probe_reports", "novel_reports", "settings"):
                    self.assertIn(key, aw_res)
                self.assertEqual(aw_res["novel_reports"][book]["completed_chapters"], 1)

            # 3. writing_memory 返回 list[{name, detail, source, offset}] + characters_map + synopsis
            bpath = cfg.NOVELS_DIR / book
            mem_dir = bpath / ".story-memory"
            mem_dir.mkdir(parents=True, exist_ok=True)
            (mem_dir / "index.json").write_text(
                json.dumps(
                    {
                        "revision": "rev-1",
                        "sources": 1,
                        "state": {
                            "synopsis": "少年得古剑而踏入仙途。",
                            "characters": {"顾尘": {"detail": "主角，剑骨初成", "source": "第001章.md", "offset": 12}},
                            "threads": {},
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            st, mem_res = runner.run(request_json(app_mod.app, f"/api/novel/writing_memory?book={qbook}"))
            self.assertEqual(st, 200, mem_res)
            self.assertIsInstance(mem_res["characters"], list)
            self.assertEqual(mem_res["characters"][0]["name"], "顾尘")
            self.assertEqual(mem_res["characters"][0]["detail"], "主角，剑骨初成")
            self.assertIn("顾尘", mem_res["characters_map"])
            self.assertEqual(mem_res["synopsis"], "少年得古剑而踏入仙途。")

            # 4. 三平台智审字段映射（wrong / correct / replacement / category / category_name / msg / pure_title_len）
            long_title = "这是一个超过二十个字的七猫测试章节标题用来检验长度映射"
            rel_ch = f"第一卷/第001章_{long_title}.md"
            st, _ = runner.run(
                request_json(
                    app_mod.app,
                    "/api/novel/save_chapter",
                    {
                        "book": book,
                        "rel_path": rel_ch,
                        "content": f"# 第001章 {long_title}\n\n顾尘按步就班地运转剑诀。",
                    },
                )
            )
            self.assertEqual(st, 200)
            st, audit_qm = runner.run(
                request_json(app_mod.app, f"/api/novel/tomato_clean?book={qbook}&rel_path={quote(rel_ch)}&platform=qimao")
            )
            self.assertEqual(st, 200, audit_qm)
            self.assertFalse(audit_qm["qimao_title_ok"])
            self.assertEqual(audit_qm["qimao_title_len"], len(long_title))
            self.assertIn("platforms", audit_qm)
            typo_iss = next(i for i in audit_qm["issues"] if i["category"] == "typo")
            self.assertEqual(typo_iss["wrong"], "按步就班")
            self.assertEqual(typo_iss["correct"], "按部就班")
            self.assertEqual(typo_iss["replacement"], "按部就班")
            self.assertEqual(typo_iss["category_name"], "错别字")
            self.assertTrue(typo_iss["msg"])

            # 5. 设定分类 6 类对齐（含 ledger 与 synopsis）
            for fn in ("00_长期记忆账本.md", "04_作品简介与宣推文案.md"):
                runner.run(request_json(app_mod.app, "/api/novel/setting", {"book": book, "file": fn, "content": f"# {fn}"}))
            st, slist = runner.run(request_json(app_mod.app, f"/api/novel/settings?book={qbook}"))
            self.assertEqual(st, 200)
            cats = {s["filename"]: s["category"] for s in slist["settings"]}
            self.assertEqual(cats["00_长期记忆账本.md"], "ledger")
            self.assertEqual(cats["04_作品简介与宣推文案.md"], "synopsis")

            # 6. DELETE /api/novel/pending_draft（无体 Query 请求）
            drafts_dir = bpath / ".generation-drafts"
            drafts_dir.mkdir(parents=True, exist_ok=True)
            (drafts_dir / "draft_009.md").write_text("# 草稿", encoding="utf-8")
            st, _, d_res = runner.run(
                request_raw(app_mod.app, f"/api/novel/pending_draft?book={qbook}&draft_id=draft_009", method="DELETE")
            )
            self.assertEqual(st, 200)
            d_json = json.loads(d_res.decode("utf-8"))
            self.assertTrue(d_json["discarded"])
            self.assertFalse((drafts_dir / "draft_009.md").exists())

            # 7. POST /api/novel/engines/wake
            with patch.object(novel_auto_writer, "probe_engine_health", return_value=(True, "DeepSeek 在线可用", {})):
                st, wake_res = runner.run(
                    request_json(app_mod.app, "/api/novel/engines/wake", {"engine": "deepseek"})
                )
                self.assertEqual(st, 200, wake_res)
                self.assertTrue(wake_res["ok"])
                self.assertEqual(wake_res["message"], "DeepSeek 在线可用")


if __name__ == "__main__":
    unittest.main()
