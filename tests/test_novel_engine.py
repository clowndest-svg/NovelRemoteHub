"""墨枢书阁纯小说本地创作内核全链路离线单测（覆盖 Python 3.11 立即求值注解检查）。"""
import ast
import base64
import builtins
import importlib
import io
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from backend.novel import (
    AutoWriterManager,
    BookBusyError,
    BookLockedError,
    NovelTaskRunner,
    TaskCancelled,
    auto_writer,
    detect_legacy_bridge_conflicts,
    engines,
    illustrations,
    manager,
    storage,
    story_memory,
    sync,
    tomato,
    writer_lock,
)


def _make_png_bytes(width: int = 320, height: int = 480, color: tuple[int, int, int] = (24, 32, 48)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, "PNG")
    return buf.getvalue()


class NovelEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.books_dir = self.root / "books"
        self.data_dir = self.root / "data"
        self.books_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)

    # ---------- 1. 离线建书 / 分卷 / 章节 / 设定 CRUD / 跨卷 rel_path / 增量扫描 ----------

    def test_book_volume_chapter_setting_crud_and_incremental_scan(self) -> None:
        created = manager.create_book(
            "星河问道",
            self.books_dir,
            author="墨枢测试",
            genre="玄幻脑洞",
            novel_type="million_long",
            description="一部用于验证离线内核的玄幻作品。",
            tags=["玄幻", "脑洞"],
        )
        self.assertTrue(created["ok"])
        book_id = created["book_id"]

        # 封面保存与缩略图缓存
        png_bytes = _make_png_bytes(400, 600)
        cover_path = manager.save_book_cover(book_id, base64.b64encode(png_bytes).decode("ascii"), self.books_dir)
        self.assertTrue(Path(cover_path).is_file())
        resolved_cover = manager.get_book_cover_path(book_id, self.books_dir)
        self.assertIsNotNone(resolved_cover)
        st = Path(cover_path).stat()
        thumb = manager.cover_thumbnail(cover_path, (st.st_mtime_ns, st.st_size))
        self.assertGreater(len(thumb), 100)

        # 新建第二卷，验证跨卷同名章节互不覆盖
        vol2 = manager.create_volume(book_id, "第二卷_星海篇", self.books_dir)
        self.assertTrue(vol2["ok"])

        c1 = manager.save_chapter(
            book_id,
            "第一卷_人界篇/第001章_初遇.md",
            "# 第001章 初遇\n\n第一卷内容正文。" * 40,
            self.books_dir,
        )
        c2 = manager.save_chapter(
            book_id,
            "第二卷_星海篇/第001章_初遇.md",
            "# 第001章 初遇\n\n第二卷全新星空剧情。" * 50,
            self.books_dir,
        )
        self.assertEqual(c1["rel_path"], "第一卷_人界篇/第001章_初遇.md")
        self.assertEqual(c2["rel_path"], "第二卷_星海篇/第001章_初遇.md")
        self.assertIn("第一卷内容正文", manager.read_chapter(book_id, c1["rel_path"], self.books_dir))
        self.assertIn("第二卷全新星空剧情", manager.read_chapter(book_id, c2["rel_path"], self.books_dir))

        # 同名章节仅传 basename 应报歧义错误，防止误覆盖
        with self.assertRaises(ValueError):
            manager.read_chapter(book_id, "第001章_初遇.md", self.books_dir)
        with self.assertRaises(ValueError):
            manager.save_chapter(book_id, "第001章_初遇.md", "误覆盖内容", self.books_dir)

        # 重命名与跨卷调序
        renamed = manager.rename_chapter(
            book_id,
            "第二卷_星海篇/第001章_初遇.md",
            "第002章_跃迁.md",
            self.books_dir,
        )
        self.assertEqual(renamed["new_rel_path"], "第二卷_星海篇/第002章_跃迁.md")

        reordered = manager.reorder_chapters(
            book_id,
            ["第二卷_星海篇/第002章_跃迁.md", "第一卷_人界篇/第001章_初遇.md"],
            self.books_dir,
            volume_order=["第二卷_星海篇", "第一卷_人界篇"],
        )
        self.assertTrue(reordered["ok"])
        bpath, _ = manager.get_book_path(book_id, self.books_dir)
        scanned = manager.scan_chapters_incremental(bpath)
        self.assertEqual([c["rel_path"] for c in scanned], ["第二卷_星海篇/第002章_跃迁.md", "第一卷_人界篇/第001章_初遇.md"])

        # (mtime_ns, size) 增量扫描命中 existing_index 时不重读磁盘正文
        existing_index = {c["rel_path"]: c for c in scanned}
        with patch.object(manager, "_read_chapter_meta_cached", side_effect=AssertionError("不应重读未变更文件")):
            scanned_cached = manager.scan_chapters_incremental(bpath, existing_index=existing_index)
        self.assertEqual(len(scanned_cached), 2)
        self.assertEqual(scanned_cached[0]["word_count"], scanned[0]["word_count"])

        # 设定集 CRUD 与全局设置脱敏
        saved_setting = manager.save_setting(book_id, "02_核心人物与关系阵营.md", "主角：林渊\n### 林渊（物理修士）", self.books_dir)
        self.assertEqual(saved_setting["category"], "characters")
        settings_list = manager.list_settings(book_id, self.books_dir)
        self.assertGreaterEqual(len(settings_list), 2)
        self.assertIn("林渊", manager.read_setting(book_id, "02_核心人物与关系阵营.md", self.books_dir)["content"])

        saved_cfg = manager.save_user_settings(
            {
                "deepseek_enabled": True,
                "deepseek_api_key": "sk-unit-test-placeholder",
                "context_budget": 96000,
                "strict_tomato": True,
            },
            self.data_dir,
        )
        self.assertEqual(saved_cfg["writing_context_chars"], 96000)
        pub = manager.public_settings(saved_cfg)
        self.assertEqual(pub["deepseek_api_key"], "********")
        self.assertNotIn("sk-unit-test-placeholder", json.dumps(pub))

        # 作品改名与元数据更新
        meta_res = manager.save_book_meta(book_id, {"title": "星河问道_修订", "status": "completed"}, self.books_dir, rename=True)
        self.assertEqual(meta_res["book_id"], "星河问道_修订")
        self.assertEqual(meta_res["meta"]["status"], "completed")

    # ---------- 2. .trash 回收站列表与一键还原 ----------

    def test_trash_list_and_restore_for_chapter_setting_and_book(self) -> None:
        manager.create_book("回收站测试书", self.books_dir)
        manager.save_chapter(
            "回收站测试书",
            "第一卷_人界篇/第001章_测试.md",
            "# 第001章 测试\n\n待删除正文内容。",
            self.books_dir,
        )
        manager.save_setting("回收站测试书", "临时草稿设定.md", "待删除设定内容", self.books_dir)

        del_chap = manager.delete_chapter_safe("回收站测试书", "第一卷_人界篇/第001章_测试.md", self.books_dir)
        del_set = manager.delete_setting_safe("回收站测试书", "临时草稿设定.md", self.books_dir)

        trash_items = manager.list_trash(self.books_dir, book_id="回收站测试书")
        trash_ids = {item["trash_id"] for item in trash_items}
        self.assertIn(del_chap["trash_id"], trash_ids)
        self.assertIn(del_set["trash_id"], trash_ids)

        # 还原章节回到原分卷与原 rel_path
        restored_c = manager.restore_trash_item(del_chap["trash_id"], self.books_dir)
        self.assertEqual(restored_c["rel_path"], "第一卷_人界篇/第001章_测试.md")
        self.assertIn("待删除正文内容", manager.read_chapter("回收站测试书", restored_c["rel_path"], self.books_dir))

        # 还原设定
        restored_s = manager.restore_trash_item(del_set["trash_id"], self.books_dir)
        self.assertEqual(restored_s["filename"], "临时草稿设定.md")
        self.assertEqual(manager.read_setting("回收站测试书", "临时草稿设定.md", self.books_dir)["content"], "待删除设定内容")

        # 软删除整本书 -> 列表可见 -> 一键还原整本书
        del_book = manager.delete_book_safe("回收站测试书", self.books_dir)
        self.assertEqual(manager.list_books(self.books_dir), [])
        all_trash = manager.list_trash(self.books_dir)
        self.assertTrue(any(item["trash_id"] == del_book["trash_id"] and item["entity_type"] == "book" for item in all_trash))

        restored_b = manager.restore_trash_item(del_book["trash_id"], self.books_dir)
        self.assertEqual(restored_b["book_id"], "回收站测试书")
        self.assertEqual(len(manager.list_books(self.books_dir)), 1)

    # ---------- 3. story_memory / Bigram RAG / 审稿闭环 / 2PC / writer.lock ----------

    def test_writer_lock_reentrant_thread_and_cross_process_exclusive(self) -> None:
        created = manager.create_book("锁测试作品", self.books_dir)
        book_root = Path(created["path"])

        # 同线程可重入
        with writer_lock(book_root):
            with writer_lock(book_root):
                self.assertTrue((book_root / ".story-memory" / "writer.lock").is_file())

        # 跨线程互斥
        acquired = threading.Event()
        release = threading.Event()

        def _holder() -> None:
            with writer_lock(book_root):
                acquired.set()
                release.wait(timeout=5.0)

        t = threading.Thread(target=_holder, daemon=True)
        t.start()
        self.assertTrue(acquired.wait(timeout=2.0))
        try:
            with self.assertRaises(BookLockedError):
                with writer_lock(book_root, timeout=0.0):
                    pass
        finally:
            release.set()
            t.join(timeout=2.0)

        # 跨 OS 进程排他锁（验证 Windows msvcrt / POSIX fcntl 真实生效）
        repo_root = str(Path(__file__).resolve().parents[1])
        helper_script = self.root / "hold_lock.py"
        helper_script.write_text(
            "import sys, time\n"
            f"sys.path.insert(0, {repo_root!r})\n"
            "from backend.novel.story_memory import writer_lock\n"
            "with writer_lock(sys.argv[1], timeout=1.0):\n"
            "    print('LOCKED', flush=True)\n"
            "    sys.stdin.readline()\n",
            encoding="utf-8",
        )
        with subprocess.Popen(
            [sys.executable, str(helper_script), str(book_root)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ) as proc:
            try:
                assert proc.stdout is not None
                line = proc.stdout.readline().strip()
                self.assertEqual(line, "LOCKED")
                with self.assertRaises(BookLockedError):
                    with writer_lock(book_root, timeout=0.05):
                        pass
            finally:
                if proc.stdin:
                    try:
                        proc.stdin.write("\n")
                        proc.stdin.flush()
                    except OSError:
                        pass
                proc.wait(timeout=5)

        # 子进程释放后本进程可立即重新加锁
        with writer_lock(book_root, timeout=0.5):
            pass

    def test_story_memory_rag_pipeline_pending_draft_and_2pc_recovery(self) -> None:
        created = manager.create_book("记忆闭环测试", self.books_dir)
        book_root = Path(created["path"])
        manager.save_setting(
            "记忆闭环测试",
            "03_全书主线与首卷分章细纲.md",
            "### 第001章 启程\n主角顾星河在青云渡口捡到青铜星盘，触发远古共鸣。\n",
            self.books_dir,
        )

        # Bigram RAG 检索验证
        docs = {
            "01_正文/第一卷_人界篇/第000章_引子.md": "青云渡口大雾弥漫，顾星河拾得一块镌刻星图的青铜星盘。",
            "01_正文/第一卷_人界篇/第000章_杂谈.md": "市集上叫卖糖葫芦与烤地瓜的声音此起彼伏。",
        }
        records = [
            {"source": "01_正文/第一卷_人界篇/第000章_引子.md", "offset": 0, "summary": "顾星河得星盘", "key": "k1"},
            {"source": "01_正文/第一卷_人界篇/第000章_杂谈.md", "offset": 0, "summary": "集市小吃", "key": "k2"},
        ]
        rag_text, rag_refs = story_memory.retrieve(docs, records, "顾星河 青铜星盘", set(), 4000)
        self.assertIn("青铜星盘", rag_text)
        self.assertEqual(rag_refs[0]["source"], "01_正文/第一卷_人界篇/第000章_引子.md")

        # 草稿 -> 审稿失败 -> 修订 -> 审稿通过 -> 2PC 发布闭环
        audit_calls = {"count": 0}
        body_paragraph = "顾星河握紧青铜星盘，听见潮水拍打渡口石阶，远处古钟轰鸣不绝，灵气流转间天幕骤然裂开一道星光缝隙。" * 25

        def _fake_generate(prompt: str) -> str:
            if prompt.startswith("【阶段 生成草稿】"):
                return f"第001章 星盘初鸣\n\n{body_paragraph}"
            if prompt.startswith("【阶段 一致性审核】"):
                audit_calls["count"] += 1
                if audit_calls["count"] == 1:
                    return json.dumps({"passed": False, "issues": ["需补足青云渡口雾气细节"]}, ensure_ascii=False)
                return json.dumps(
                    {
                        "passed": True,
                        "issues": [],
                        "summary": "顾星河在青云渡口激活青铜星盘。",
                        "synopsis": "顾星河初入修行途，于青云渡口唤醒青铜星盘。",
                        "characters": {"顾星河": "位于青云渡口，持有已激活的青铜星盘"},
                        "threads": [{"id": "bronze_astrolabe", "status": "open", "detail": "星盘指向深海遗迹"}],
                    },
                    ensure_ascii=False,
                )
            if prompt.startswith("【阶段 修订草稿】"):
                return f"第001章 星盘初鸣\n\n青云渡口大雾弥漫。{body_paragraph}"
            raise AssertionError(f"未预期阶段：{prompt[:80]}")

        prefs = {
            "default_chapter_words": "500-5000",
            "writing_context_mode": "layered",
            "writing_context_chars": 64000,
            "auto_read_previous": True,
            "auto_check_ledger": True,
            "strict_tomato_layout": True,
            "auto_ensure_outline": False,
        }
        saved_chapters: list[str] = []
        ok, msg, last_file = story_memory.write_chapters(
            book_root,
            1,
            "按细纲撰写第一章",
            prefs,
            _fake_generate,
            lambda _m: None,
            on_chapter=saved_chapters.append,
        )
        self.assertTrue(ok, msg)
        self.assertEqual(len(saved_chapters), 1)
        self.assertTrue(last_file and Path(last_file).is_file())
        self.assertEqual(audit_calls["count"], 2)

        mem_status = story_memory.status(book_root)
        self.assertTrue(mem_status["ready"])
        self.assertEqual(mem_status["open_threads"], 1)
        self.assertEqual(mem_status["open_threads_list"][0]["id"], "bronze_astrolabe")
        self.assertIn("顾星河", mem_status["characters"])
        self.assertEqual(mem_status["summary_stats"]["open_threads_count"], 1)
        self.assertTrue(len(mem_status["last_hook"]) > 10)

        # 未合入草稿读取与丢弃（.generation-drafts）
        draft_id = "test_draft_chap1"
        storage.atomic_write(book_root / ".generation-drafts" / f"{draft_id}.md", "# 第001章 草稿\n\n未合入AI草稿内容")
        storage.atomic_json(
            book_root / ".story-memory" / "reviews" / f"{draft_id}.json",
            {"chapter": 1, "status": "failed", "created_at": time.time(), "audit": {"issues": ["示例审稿意见"]}},
        )
        detail = manager.read_chapter_detail("记忆闭环测试", "第一卷_人界篇/第001章_星盘初鸣.md", self.books_dir)
        self.assertIsNotNone(detail["pending_draft"])
        self.assertEqual(detail["pending_draft"]["draft_id"], draft_id)
        self.assertTrue(story_memory.discard_pending_draft(book_root, draft_id))
        self.assertIsNone(story_memory.get_pending_draft(book_root, "第001章_星盘初鸣.md"))

        # 2PC 崩溃恢复测试：构造一个 prepared 但尚未落盘章节的 commit 日志
        before_docs = story_memory.sources(book_root)
        before_fp = story_memory.fingerprint(before_docs)
        chap2_rel = "01_正文/第一卷_人界篇/第002章_渡海.md"
        chap2_text = "# 第002章 渡海\n\n" + "顾星河踏浪而出，青铜星盘指引前路。" * 30 + "\n"
        prospective = {**before_docs, chap2_rel: chap2_text}
        prev_index = story_memory.load_json(book_root / ".story-memory" / "index.json", {})
        next_index = story_memory.memory_index(book_root, prospective, prev_index["state"], prev_index, (chap2_rel, "渡海"))
        review_rel = ".story-memory/reviews/recover_test.json"
        review_obj = {
            "chapter": 2,
            "batch": "b1",
            "status": "approved",
            "target": str(book_root / chap2_rel),
            "target_hash": story_memory.digest(chap2_text),
        }
        storage.atomic_json(
            book_root / ".story-memory" / "commits" / "recover_test.json",
            {
                "status": "prepared",
                "before": before_fp,
                "after": next_index["revision"],
                "target": chap2_rel,
                "text": chap2_text,
                "review_path": review_rel,
                "review": review_obj,
                "memory": next_index,
            },
        )
        recovered = story_memory.recover_commits(book_root)
        self.assertEqual(recovered, [chap2_rel])
        self.assertTrue((book_root / chap2_rel).is_file())
        self.assertEqual(
            story_memory.load_json(book_root / ".story-memory" / "commits" / "recover_test.json", {}).get("status"),
            "committed",
        )

    # ---------- 4. task_runner 并发 / 互斥 / 取消 / SSE / 持久化回调 / 冲突探测 ----------

    def test_task_runner_concurrency_cancel_sse_and_conflict_detector(self) -> None:
        for idx in range(5):
            manager.create_book(f"并发测试书{idx}", self.books_dir)

        persisted: dict[str, dict[str, object]] = {}
        active_now = {"count": 0, "peak": 0}
        gate = threading.Event()
        started_four = threading.Event()
        lock = threading.Lock()

        def _fake_exec(task: dict[str, object], progress: object, cancel_check: object) -> dict[str, object]:
            assert callable(progress) and callable(cancel_check)
            with lock:
                active_now["count"] += 1
                active_now["peak"] = max(active_now["peak"], active_now["count"])
                if active_now["count"] == 4:
                    started_four.set()
            try:
                progress("开始执行模拟阶段")
                for _ in range(40):
                    cancel_check()
                    if gate.is_set():
                        break
                    time.sleep(0.02)
                progress("续写进度 1/1，模拟章节落盘")
                return {"summary": f"完成 {task['book_id']}"}
            finally:
                with lock:
                    active_now["count"] -= 1

        runner = NovelTaskRunner(
            self.books_dir,
            self.data_dir,
            max_concurrent_books=4,
            on_save_task=lambda t: persisted.__setitem__(t["task_id"], t),
            custom_executor=_fake_exec,
        )
        self.addCleanup(lambda: runner.shutdown(wait=True))

        # 订阅 SSE 事件流
        stop_sse = threading.Event()
        sse_frames: list[str] = []

        def _consume_sse() -> None:
            for frame in runner.iter_sse_events(heartbeat_seconds=0.5, stop_event=stop_sse):
                sse_frames.append(frame)

        sse_thread = threading.Thread(target=_consume_sse, daemon=True)
        sse_thread.start()
        time.sleep(0.05)

        tasks = [runner.submit_task(f"并发测试书{i}", engine="deepseek", workflow="serial") for i in range(5)]
        self.assertTrue(started_four.wait(timeout=3.0))
        # 验证同书并发拦截（reject_if_busy=True 抛出 BookBusyError）
        with self.assertRaises(BookBusyError):
            runner.submit_task("并发测试书0", engine="deepseek", workflow="serial", reject_if_busy=True)

        # 取消排队中的第 5 个任务 & 运行中的第 1 个任务
        cancelled_queued = runner.cancel_task(tasks[4]["task_id"])
        self.assertEqual(cancelled_queued["status"], "cancelled")
        runner.cancel_task(tasks[0]["task_id"])

        # 放行其余任务完成
        gate.set()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            states = [runner.get_task(t["task_id"])["status"] for t in tasks]
            if all(s in ("completed", "cancelled", "failed") for s in states):
                break
            time.sleep(0.05)

        stop_sse.set()
        sse_thread.join(timeout=2.0)

        self.assertLessEqual(active_now["peak"], 4)
        self.assertEqual(active_now["peak"], 4)
        self.assertEqual(runner.get_task(tasks[0]["task_id"])["status"], "cancelled")
        self.assertEqual(runner.get_task(tasks[4]["task_id"])["status"], "cancelled")
        for idx in (1, 2, 3):
            self.assertEqual(runner.get_task(tasks[idx]["task_id"])["status"], "completed")
        self.assertEqual(len(persisted), 5)

        # 校验 SSE 帧包含 snapshot / task_update / task_log 且全部为合法 JSON
        joined_sse = "".join(sse_frames)
        self.assertIn("event: snapshot\n", joined_sse)
        self.assertIn("event: task_update\n", joined_sse)
        self.assertIn("event: task_log\n", joined_sse)
        for frame in sse_frames:
            data_lines = [ln[6:] for ln in frame.splitlines() if ln.startswith("data: ")]
            for dl in data_lines:
                json.loads(dl)

        # 启动恢复：已持久化但上次状态为 running 的任务应收敛为 failed
        reloaded_runner = NovelTaskRunner(
            self.books_dir,
            self.data_dir,
            on_load_tasks=lambda: [{"task_id": "orphan-1", "book_id": "并发测试书0", "status": "running"}],
            on_save_task=lambda t: persisted.__setitem__(t["task_id"], t),
        )
        rec = reloaded_runner.recover_on_startup()
        self.assertIn("orphan-1", rec["interrupted_tasks"])
        self.assertEqual(reloaded_runner.get_task("orphan-1")["status"], "failed")

        # 旧守护进程冲突探测（活跃 .bridge-health.json 触发告警）
        legacy_dir = self.root / "legacy_bridge"
        legacy_dir.mkdir()
        storage.atomic_json(
            legacy_dir / ".bridge-health.json",
            {"pid": 99999, "phase": "ready", "heartbeat_at": time.time()},
        )
        conflict = detect_legacy_bridge_conflicts([legacy_dir], check_ports=False, check_processes=False)
        self.assertTrue(conflict["has_conflict"])
        self.assertTrue(conflict["detected"])
        self.assertEqual(len(conflict["health_files"]), 1)

        clean_dir = self.root / "clean_bridge"
        clean_dir.mkdir()
        clean_res = detect_legacy_bridge_conflicts([clean_dir], check_ports=False, check_processes=False)
        self.assertFalse(clean_res["has_conflict"])

    # ---------- 5. 细纲预检、自动补纲与 AutoWriterManager 直连 ----------

    def test_outline_check_auto_fill_and_auto_writer_manager(self) -> None:
        created = manager.create_book("细纲预检书", self.books_dir)
        book_root = Path(created["path"])
        manager.save_setting(
            "细纲预检书",
            "03_全书主线与首卷分章细纲.md",
            "### 第001章 初入宗门\n核心冲突与反转。\n",
            self.books_dir,
        )

        check1 = auto_writer.inspect_book_outlines(book_root, 1, 3)
        self.assertFalse(check1["ready"])
        self.assertEqual(check1["missing_chapters"], [2, 3])
        self.assertEqual(check1["covered_count"], 1)

        ok, msg = auto_writer.generate_and_append_outlines(
            book_root,
            "细纲预检书",
            [2, 3],
            lambda _p: (
                "### 第002章 秘境初开\n- 核心剧情推进与主要冲突：踏入古阵，识破埋伏并夺取灵印，章末惊现上古残魂。\n\n"
                "### 第003章 残魂授法\n- 核心剧情推进与主要冲突：以智取胜收服残魂，外门大比临近暗流涌动。\n"
            ),
        )
        self.assertTrue(ok, msg)
        check2 = auto_writer.inspect_book_outlines(book_root, 1, 3)
        self.assertTrue(check2["ready"])
        self.assertEqual(check2["missing_chapters"], [])

        # AutoWriterManager 直连进程内 task_runner（模拟可用引擎目录）
        manager.save_user_settings(
            {
                "auto_write_enabled": True,
                "auto_write_chapters": 2,
                "auto_write_engine_order": ["antigravity", "deepseek"],
            },
            self.data_dir,
        )
        dispatched_books: list[str] = []
        runner = NovelTaskRunner(
            self.books_dir,
            self.data_dir,
            custom_executor=lambda task, _p, _c: (dispatched_books.append(task["book_id"]) or {"summary": "ok"}),
        )
        self.addCleanup(lambda: runner.shutdown(wait=True))
        aw_mgr = AutoWriterManager(self.data_dir, self.books_dir, task_runner=runner)
        fake_catalog = {
            "engines": [
                {"id": "antigravity", "name": "Antigravity", "available": True, "models": [{"id": "m1"}]},
            ]
        }
        ok_run, msg_run, st_run = aw_mgr.run_pipeline(trigger_type="manual", force=True, engine_catalog=fake_catalog)
        self.assertTrue(ok_run, msg_run)
        self.assertEqual(st_run["active_engine"], "antigravity")
        self.assertIn("细纲预检书", st_run["novel_reports"])
        self.assertTrue(st_run["novel_reports"]["细纲预检书"]["ok"])

    # ---------- 6. 三平台清洗 / <mark> 缺陷 / 七猫 20 字校验 / 纠错 / ZIP / 油猴令牌注入 ----------

    def test_three_platform_audit_mark_autofix_zip_and_userscript_hmac(self) -> None:
        created = manager.create_book("三平台测试书", self.books_dir, genre="科幻修真 / 网文")
        raw_md = (
            "### 第001章 这是一个故意写得超过二十个字的七猫超长标题测试用来触发校验\n\n"
            "“林渊按步就班地启动二向箔与狄拉克海观测仪,在次准备做战!\n"
            "远处传来一声暴动与傻逼的怒骂，但端粒酶已经完成逆转。”\n"
        )
        long_body = raw_md + ("\n\n林渊凝视星海，思维如电，推导着时空曲率的每一次微小波动。" * 80)

        # 未自动纠错时的机审：<mark> 应标记错别字、红黄敏感词，但放行白名单专有名词；七猫标题超 20 字应报错
        res = tomato.clean_and_audit(
            long_body,
            "第001章_这是一个故意写得超过二十个字的七猫超长标题测试用来触发校验.md",
            auto_fix_typos=False,
            platform="qimao",
        )
        self.assertFalse(res["qimao_title_ok"])
        self.assertGreater(res["qimao_title_len"], 20)
        self.assertIn("<mark class=\"tomato-mark-red\"", res["marked_html"])
        self.assertIn("<mark class=\"tomato-mark-yellow\"", res["marked_html"])
        self.assertIn("<mark class=\"tomato-mark-blue\"", res["marked_html"])
        marked_words = {m["word"] for m in res["mark_positions"]}
        self.assertIn("暴动", marked_words)
        self.assertIn("傻逼", marked_words)
        self.assertIn("按步就班", marked_words)
        self.assertNotIn("二向箔", marked_words)
        self.assertNotIn("狄拉克海", marked_words)
        self.assertNotIn("端粒酶", marked_words)

        # 一键自动纠错
        fixed = tomato.auto_fix_tomato_content(res["content"])
        self.assertIn("按部就班", fixed["fixed_content"])
        self.assertIn("再次", fixed["fixed_content"])
        self.assertIn("作战", fixed["fixed_content"])
        self.assertGreaterEqual(fixed["replaced_count"], 3)

        # 定点词汇替换
        targeted = tomato.auto_fix_tomato_content(fixed["fixed_content"], wrong_word="暴动", correct_word="骚乱")
        self.assertEqual(targeted["replaced_count"], 1)
        self.assertNotIn("暴动", targeted["fixed_content"])

        # 保存章节、作者有话说、复核并导出全本番茄 ZIP + 单章素材 ZIP
        manager.save_chapter("三平台测试书", "第一卷_人界篇/第001章_启明.md", "### 第001章 启明\n\n" + "正常合规正文。" * 350, self.books_dir)
        notes_res = illustrations.save_chapter_notes(
            "三平台测试书",
            "第一卷_人界篇/第001章_启明.md",
            self.books_dir,
            author_note="感谢大家追读本章！",
            chapter_comments=["你猜下一章主角会怎么做？"],
        )
        self.assertTrue(notes_res["ok"])
        extras_zip, _ = illustrations.export_chapter_illustrations_zip("三平台测试书", "第一卷_人界篇/第001章_启明.md", self.books_dir)
        with zipfile.ZipFile(io.BytesIO(extras_zip)) as zf:
            self.assertIsNone(zf.testzip())
            self.assertIn("作者有话说.txt", zf.namelist())

        full_zip, zip_name = tomato.export_tomato_zip("三平台测试书", self.books_dir)
        self.assertTrue(zip_name.endswith(".zip"))
        with zipfile.ZipFile(io.BytesIO(full_zip)) as zf:
            self.assertIsNone(zf.testzip())
            names = zf.namelist()
            self.assertTrue(any(n.startswith("01_纯净正文/") for n in names))
            self.assertTrue(any(n.startswith("02_随章插图与作者有话说/") for n in names))

        # 发布载荷与建档元数据
        pub_pkg = tomato.get_fanqie_publish_payload("三平台测试书", "第一卷_人界篇/第001章_启明.md", self.books_dir)
        self.assertTrue(pub_pkg["qimao_title_ok"])
        self.assertEqual(pub_pkg["chapter_title"], "启明")
        self.assertIn("感谢大家追读本章", pub_pkg["author_note"])
        pub_list = tomato.get_fanqie_publish_list("三平台测试书", self.books_dir)
        self.assertEqual(len(pub_list["chapters"]), 1)
        creation_meta = tomato.get_novel_creation_metadata("三平台测试书", self.books_dir)
        self.assertTrue(100 <= len(creation_meta["synopsis_condensed"]) <= 500)
        self.assertLessEqual(len(creation_meta["short_title"]), 15)

        # 油猴模板 HMAC 只读令牌派生、校验与脚本渲染（并用 node --check 验证渲染结果语法）
        dev_key = "test-personal-device-key-2026"
        ro_token = tomato.derive_publish_ro_token(dev_key)
        self.assertTrue(tomato.verify_publish_ro_token(ro_token, dev_key))
        self.assertFalse(tomato.verify_publish_ro_token("wrong-token", dev_key))

        rendered_js = tomato.render_fanqie_userscript(
            hub_url="https://example.invalid/novel",
            token=ro_token,
            default_book="三平台测试书",
        )
        self.assertIn(ro_token, rendered_js)
        self.assertIn("https://example.invalid/novel", rendered_js)
        self.assertIn("// @connect      example.invalid", rendered_js)
        self.assertNotIn("__MOSHU_HUB_URL__", rendered_js)
        # 确认渲染出的油猴脚本不包含任何非本机公网 IPv4 地址
        for ip_match in re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", rendered_js):
            addr = ipaddress.ip_address(ip_match)
            self.assertFalse(addr.is_global, f"油猴脚本包含未授权公网 IP：{ip_match}")

        rendered_local = tomato.render_fanqie_userscript(
            hub_url="http://127.0.0.1:18666",
            token="",
            default_book="三平台测试书",
        )
        self.assertIn('token: ""', rendered_local)
        self.assertIn('http://127.0.0.1:18666', rendered_local)

        tmp_js = self.root / "rendered_publisher.user.js"
        tmp_js.write_text(rendered_js, encoding="utf-8")
        proc = subprocess.run(["node", "--check", str(tmp_js)], capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    # ---------- 7. 单用户 SHA-256 增量同步 + 引擎边界校验 ----------

    def test_sync_reconcile_and_engine_security_guards(self) -> None:
        remote_root = self.root / "remote_books"
        local_root = self.root / "local_books"
        remote_root.mkdir()
        local_root.mkdir()
        manager.create_book("同步测试书", remote_root)
        manager.save_chapter("同步测试书", "第一卷_人界篇/第001章_序幕.md", "# 第001章 序幕\n\n远端初始正文", remote_root)

        r_book = remote_root / "同步测试书"
        manifest = {"books": {"同步测试书": sync.book_snapshot(r_book)}, "deleted": {}}

        def _get_doc(endpoint: str) -> dict[str, str]:
            from urllib.parse import parse_qs, urlparse

            qs = parse_qs(urlparse(endpoint).query)
            kind = qs["kind"][0]
            fname = qs.get("file", [""])[0]
            if kind == "chapters":
                return {"content": manager.read_chapter("同步测试书", fname, remote_root)}
            if kind == "settings":
                return {"content": manager.read_setting("同步测试书", fname, remote_root)["content"]}
            return {}

        sync.reconcile(local_root, manifest, {}, _get_doc)
        self.assertIn("远端初始正文", manager.read_chapter("同步测试书", "第一卷_人界篇/第001章_序幕.md", local_root))

        # 两端同时修改触发冲突保护，保留两端原稿
        state = {"同步测试书": sync.book_snapshot(local_root / "同步测试书")}
        manager.save_chapter("同步测试书", "第一卷_人界篇/第001章_序幕.md", "# 第001章 序幕\n\n本地新改", local_root)
        manager.save_chapter("同步测试书", "第一卷_人界篇/第001章_序幕.md", "# 第001章 序幕\n\n远端新改", remote_root)
        manifest2 = {"books": {"同步测试书": sync.book_snapshot(r_book)}, "deleted": {}}
        with self.assertRaisesRegex(ValueError, "均已修改"):
            sync.reconcile(local_root, manifest2, state, _get_doc)
        self.assertIn("本地新改", manager.read_chapter("同步测试书", "第一卷_人界篇/第001章_序幕.md", local_root))

        # DeepSeek SSRF 与动态工作区绑定校验
        self.assertEqual(
            engines.deepseek.validate_deepseek_base_url("https://api.deepseek.com", resolve_dns=False),
            "https://api.deepseek.com",
        )
        for bad_url in (
            "http://api.deepseek.com",
            "https://127.0.0.1:8080",
            "https://169.254.169.254",
            "https://localhost/v1",
        ):
            with self.assertRaises(ValueError):
                engines.deepseek.validate_deepseek_base_url(bad_url, resolve_dns=False)
        with self.assertRaises(ValueError):
            engines.deepseek.validate_deepseek_base_url(
                "https://attacker.example",
                saved_base_url="https://api.deepseek.com",
                using_saved_key=True,
                resolve_dns=False,
            )

        proj = engines.choose_project(
            [{"id": "p1", "name": "books", "roots": [str(self.books_dir)]}],
            lambda p: p["roots"],
            workspace_root=self.books_dir,
        )
        self.assertEqual(proj["id"], "p1")
        self.assertTrue(engines.codex.bridge_script_path().is_file())

    # ---------- 8. 全量 backend/novel/**/*.py Python 3.11 立即求值注解 + 零硬编码扫描 ----------

    def test_novel_package_annotations_eagerly_resolvable_for_python311(self) -> None:
        """强制模拟 Python 3.11 模块加载期立即求值，校验 backend/novel/**/*.py 全部类型注解符号已显式导入。"""
        repo_root = Path(__file__).resolve().parents[1]
        novel_dir = repo_root / "backend" / "novel"
        py_files = sorted(novel_dir.rglob("*.py"))
        self.assertGreaterEqual(len(py_files), 10)

        for py_file in py_files:
            source = py_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(py_file))
            rel_parts = py_file.relative_to(repo_root).with_suffix("").parts
            mod_name = ".".join(rel_parts[:-1] if rel_parts[-1] == "__init__" else rel_parts)
            mod = importlib.import_module(mod_name)
            ns = {**vars(builtins), **vars(mod)}

            for node in tree.body:
                targets: list[ast.AST] = []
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
                                self.fail(f"{py_file.name}:{item.lineno} class {node.name} annotation failed Py3.11 eager eval: {exc}")
                elif isinstance(node, ast.AnnAssign) and node.annotation is not None:
                    expr = ast.Expression(body=node.annotation)
                    try:
                        eval(compile(expr, str(py_file), "eval"), ns)
                    except Exception as exc:
                        self.fail(f"{py_file.name}:{node.lineno} module annotation failed Py3.11 eager eval: {exc}")

                for fn in targets:
                    assert isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
                    ann_nodes = [
                        a.annotation
                        for a in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)
                        if a.annotation is not None
                    ]
                    if fn.args.vararg and fn.args.vararg.annotation is not None:
                        ann_nodes.append(fn.args.vararg.annotation)
                    if fn.args.kwarg and fn.args.kwarg.annotation is not None:
                        ann_nodes.append(fn.args.kwarg.annotation)
                    if fn.returns is not None:
                        ann_nodes.append(fn.returns)
                    for ann in ann_nodes:
                        expr = ast.Expression(body=ann)
                        try:
                            eval(compile(expr, str(py_file), "eval"), ns)
                        except Exception as exc:
                            self.fail(f"{py_file.name}:{fn.lineno} {fn.name} annotation failed Py3.11 eager eval: {exc}")

    def test_no_hardcoded_personal_paths_or_public_ip_in_novel_package(self) -> None:
        """红线扫描：确保 backend/novel/** 零硬编码个人路径、公网 IPv4、私钥文件或密钥块。"""
        novel_dir = Path(__file__).resolve().parents[1] / "backend" / "novel"
        forbidden_patterns = (
            ("个人盘符书库路径", re.compile(r"[A-Za-z]:[\\/]+小说")),
            ("个人用户目录路径", re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+", re.IGNORECASE)),
            ("私钥文件名引用", re.compile(r"\.pem\b", re.IGNORECASE)),
            ("私钥内容头", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
        )
        ipv4_pattern = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
        for file_path in sorted(novel_dir.rglob("*")):
            if not file_path.is_file() or "__pycache__" in file_path.parts:
                continue
            text = file_path.read_text(encoding="utf-8", errors="ignore")
            for label, pattern in forbidden_patterns:
                hit = pattern.search(text)
                self.assertIsNone(hit, f"检测到禁止硬编码的{label}（{hit.group(0) if hit else ''}）出现在 {file_path}")
            for ip_text in ipv4_pattern.findall(text):
                try:
                    addr = ipaddress.ip_address(ip_text)
                except ValueError:
                    continue
                self.assertFalse(addr.is_global, f"检测到硬编码公网 IPv4（{ip_text}）出现在 {file_path}")

    # ---------- 9. M2 补全：auto_writer list 入参、serial action 兼容、polish/repair 备份留档与围栏剥离 ----------

    def test_auto_writer_get_status_accepts_list_and_returns_full_fields(self) -> None:
        manager.create_book("连更状态书", self.books_dir)
        auto_writer.save_auto_write_status(
            {
                "enabled": True,
                "status": "running",
                "active_engine": "deepseek",
                "message": "正在调度连更",
                "last_run_date": "2026-12-29",
                "last_run_time": 1700000000.0,
                "probe_reports": {"deepseek": {"ok": True, "message": "ok"}},
                "novel_reports": {
                    "连更状态书": {
                        "ok": True,
                        "step": "writing_dispatched",
                        "result": {"task_id": "t_aw_1"},
                        "previous_completed": 1,
                    }
                },
            },
            self.data_dir,
        )
        aw_mgr = AutoWriterManager(self.data_dir, self.books_dir)
        st = aw_mgr.get_status(
            tasks=[
                {
                    "task_id": "t_aw_1",
                    "status": "running",
                    "chapter_count": 3,
                    "logs": ["[12:00:00] 续写进度 2/3"],
                }
            ]
        )
        self.assertEqual(st["status"], "running")
        self.assertEqual(st["active_engine"], "deepseek")
        self.assertEqual(st["novel_reports"]["连更状态书"]["completed_chapters"], 3)
        self.assertIn("probe_reports", st)
        self.assertIn("settings", st)

    def test_task_runner_serial_write_chapters_and_polish_repair_backup_revision(self) -> None:
        created = manager.create_book("精修闭环书", self.books_dir)
        book_root = Path(created["path"])
        ch1_rel = "第一卷/第001章_初入江湖.md"
        ch2_rel = "第一卷/第002章_风雪夜归.md"
        manager.save_chapter("精修闭环书", ch1_rel, "# 第001章 初入江湖\n\n第一版开篇。", self.books_dir)
        manager.save_chapter("精修闭环书", ch2_rel, "# 第002章 风雪夜归\n\n原始第二章正文。", self.books_dir)

        revisions_recorded: list[tuple[str, str, str, str]] = []
        saved_chapters_notified: list[tuple[str, str]] = []
        runner = NovelTaskRunner(
            self.books_dir,
            self.data_dir,
            on_chapter_saved=lambda bid, rel: saved_chapters_notified.append((bid, rel)),
            on_save_revision=lambda bid, rel, content, source="", note="": (
                revisions_recorded.append((bid, rel, source, content)) or len(revisions_recorded)
            ),
        )
        self.addCleanup(lambda: runner.shutdown(wait=True))

        # 1. 验证 action="write_chapters" + workflow="serial" 正确走入 serial 主链
        with patch.object(
            engines.deepseek,
            "write_serial_chapters",
            return_value=(True, "连载 1 章完成", str(book_root / "01_正文" / ch2_rel)),
        ) as mock_serial:
            t_serial = runner.submit_task(
                "精修闭环书",
                action="write_chapters",
                workflow="serial",
                engine="deepseek",
                chapter_count=1,
                prompt="继续连载",
            )
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and runner.get_task(t_serial["task_id"])["status"] in ("queued", "running"):
                time.sleep(0.02)
            self.assertEqual(runner.get_task(t_serial["task_id"])["status"], "completed")
            mock_serial.assert_called_once()

        # 2. 验证 DeepSeek repair_chapter 剥离代码围栏、备份 .backup/、写 revision 并覆盖写盘
        with patch.object(
            engines.deepseek,
            "execute_instruction",
            return_value=(True, "```markdown\n# 第002章 风雪夜归\n\n重构后的干净正文。\n```"),
        ):
            t_rep = runner.submit_task(
                "精修闭环书",
                action="repair_chapter",
                workflow="repair_chapter",
                engine="deepseek",
                prompt="脱敏精修",
                extra_data={
                    "target_rel_path": ch2_rel,
                    "repair_mode": "polish",
                    "rejection_reason": "需调整敏感表达",
                    "audit_issues": [{"category_name": "错别字", "msg": "测试项", "correct": "新词"}],
                },
            )
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and runner.get_task(t_rep["task_id"])["status"] in ("queued", "running"):
                time.sleep(0.02)
            rep_done = runner.get_task(t_rep["task_id"])
            self.assertEqual(rep_done["status"], "completed", rep_done)
            self.assertEqual(rep_done["result"]["rel_path"], ch2_rel)
            backup_files = list((book_root / "01_正文" / ".backup").glob("第002章_风雪夜归.md.bak_*"))
            self.assertEqual(len(backup_files), 1)
            self.assertIn("原始第二章正文", backup_files[0].read_text(encoding="utf-8"))
            self.assertIn("重构后的干净正文", manager.read_chapter("精修闭环书", ch2_rel, self.books_dir))
            self.assertNotIn("```", manager.read_chapter("精修闭环书", ch2_rel, self.books_dir))
            self.assertEqual(len(revisions_recorded), 1)
            self.assertEqual(revisions_recorded[0][2], "repair")
            self.assertIn(("精修闭环书", ch2_rel), saved_chapters_notified)

        # 3. 验证 settings_expand 返回 {summary, content, target_doc}
        with patch.object(
            engines.deepseek,
            "execute_instruction",
            return_value=(True, "## 新增势力\n\n天枢阁设定详情"),
        ):
            t_exp = runner.submit_task(
                "精修闭环书",
                action="creative_instruction",
                workflow="settings_expand",
                engine="deepseek",
                prompt="扩展势力",
                extra_data={"target_doc": "01_世界观设定.md"},
            )
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and runner.get_task(t_exp["task_id"])["status"] in ("queued", "running"):
                time.sleep(0.02)
            exp_done = runner.get_task(t_exp["task_id"])
            self.assertEqual(exp_done["status"], "completed")
            self.assertEqual(exp_done["result"]["target_doc"], "01_世界观设定.md")
            self.assertIn("天枢阁", exp_done["result"]["content"])
            self.assertIn("summary", exp_done["result"])

        # 4. 验证桌面端 polish 注入前后章与 audit_issues，允许目标章改写并通过 _reconcile_stage_filesystem_changes
        target_abs = (book_root / "01_正文" / ch2_rel).resolve()

        def _fake_desktop_receipt(prompt, title, engine, model, effort, progress, cancel_check):
            self.assertIn("第001章_初入江湖.md", prompt)
            self.assertIn("机审检出问题清单", prompt)
            target_abs.write_text("# 第002章 风雪夜归\n\n桌面端精修完成的正文。", encoding="utf-8")
            return {"conversation_id": "conv-1", "summary": "桌面端精修完成", "files": [str(target_abs)]}

        with patch.object(runner, "_run_desktop_receipt_task", side_effect=_fake_desktop_receipt), patch.object(
            runner, "_desktop_stage", return_value="{}"
        ):
            t_desk = runner.submit_task(
                "精修闭环书",
                action="polish_chapter",
                workflow="polish",
                engine="codex",
                prompt="桌面精修",
                extra_data={"target_rel_path": ch2_rel, "audit_issues": [{"category_name": "标点", "msg": "优化对白"}]},
            )
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and runner.get_task(t_desk["task_id"])["status"] in ("queued", "running"):
                time.sleep(0.02)
            desk_done = runner.get_task(t_desk["task_id"])
            self.assertEqual(desk_done["status"], "completed", desk_done)
            self.assertIn("桌面端精修完成的正文", manager.read_chapter("精修闭环书", ch2_rel, self.books_dir))

    def test_extras_deepseek_routing_and_writing_memory_int_threads(self) -> None:
        """覆盖 Gate 2 回归：DeepSeek extras 生图拦截 / 仅文案直连闭环 / writing_memory open_threads 整数防御。"""
        created = manager.create_book("随章文案书", self.books_dir)
        ch_rel = "第一卷/第001章_夜雪.md"
        manager.save_chapter(
            "随章文案书",
            ch_rel,
            "# 第001章 夜雪\n\n夜雪纷飞，主角于长街孤灯下静候故人归来。",
            self.books_dir,
        )

        runner = NovelTaskRunner(self.books_dir, self.data_dir)
        self.addCleanup(lambda: runner.shutdown(wait=True))

        # 1. DeepSeek + extras + notes_only=False 应明确报错，且不调用桌面图像生成器
        with patch.object(
            illustrations,
            "generate_chapter_visual_bundle",
            side_effect=AssertionError("DeepSeek 不应落入桌面端插画生成"),
        ):
            t_img = runner.submit_task(
                "随章文案书",
                action="generate_chapter_illustrations",
                workflow="extras",
                engine="deepseek",
                extra_data={"target_rel_path": ch_rel, "notes_only": False, "image_count": 2},
            )
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and runner.get_task(t_img["task_id"])["status"] in ("queued", "running"):
                time.sleep(0.02)
            img_done = runner.get_task(t_img["task_id"])
            self.assertEqual(img_done["status"], "failed")
            self.assertIn("不支持生成章节插图", img_done["error"])

        # 2. DeepSeek + extras + notes_only=True 直接由 DeepSeek 生成并写入随章 meta.json
        ds_json = json.dumps(
            {
                "author_note": "夜雪孤灯一幕打磨了很久，感谢各位追读到这里的书友，明天继续推进主线悬念！",
                "chapter_comments": ["长街孤灯下的故人会是谁？", "你觉得主角此刻应当隐忍还是出手？"],
            },
            ensure_ascii=False,
        )
        with patch.object(
            illustrations,
            "generate_chapter_visual_bundle",
            side_effect=AssertionError("DeepSeek notes_only 不应调用桌面端"),
        ), patch.object(
            engines.deepseek,
            "execute_instruction",
            return_value=(True, ds_json),
        ) as mock_ds:
            t_notes = runner.submit_task(
                "随章文案书",
                action="generate_chapter_notes",
                workflow="extras",
                engine="deepseek",
                extra_data={"target_rel_path": ch_rel, "notes_only": True},
            )
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and runner.get_task(t_notes["task_id"])["status"] in ("queued", "running"):
                time.sleep(0.02)
            notes_done = runner.get_task(t_notes["task_id"])
            self.assertEqual(notes_done["status"], "completed", notes_done)
            mock_ds.assert_called_once()
            saved_extras = illustrations.get_chapter_extras("随章文案书", ch_rel, self.books_dir)
            self.assertTrue(saved_extras["has_extras"])
            self.assertIn("夜雪孤灯", saved_extras["meta"]["author_note"])
            self.assertEqual(len(saved_extras["meta"]["chapter_comments"]), 2)

        # 3. writing_memory 当 open_threads_list=[] 且 open_threads 为整数时不崩 500
        from urllib.parse import quote
        if __package__:
            from .support_unified_hub import offline_hub, request_json
        else:
            from support_unified_hub import offline_hub, request_json

        with offline_hub() as (_root, cfg, _db, app_mod, async_runner):
            async_runner.run(request_json(app_mod.app, "/api/novel/books", {"title": "整数防御书"}))
            fake_status = {
                "ready": True,
                "characters": {},
                "characters_list": [],
                "open_threads_list": [],
                "open_threads": 3,
                "reviews": [],
                "pending_drafts": [],
                "indexed_sources": 0,
            }
            with patch.object(app_mod.novel_story_memory, "status", return_value=fake_status):
                st, mem = async_runner.run(
                    request_json(app_mod.app, f"/api/novel/writing_memory?book={quote('整数防御书')}")
                )
                self.assertEqual(st, 200, mem)
                self.assertEqual(mem["open_threads"], [])
                self.assertEqual(mem["summary_stats"]["open_threads_count"], 0)


if __name__ == "__main__":
    unittest.main()
