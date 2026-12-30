"""墨枢书阁云端-Windows 桌面端远程引擎桥接与双向同步全链路验收测试。"""
import asyncio
import http.cookiejar
import io
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any
from unittest.mock import patch

if __package__:
    from .support_unified_hub import offline_hub, request_json, request_raw
else:
    from support_unified_hub import offline_hub, request_json, request_raw


CLOUD_HOST = "scientificexploration.art"


class _MemoryHTTPResponse:
    def __init__(self, body: bytes) -> None:
        self._bio = io.BytesIO(body)

    def read(self, amt: int = -1) -> bytes:
        return self._bio.read(amt)

    def close(self) -> None:
        self._bio.close()


class _ASGIBridgeOpener:
    """将 DesktopCloudBridge 的出站 HTTPS 请求直接路由至内存中云端 FastAPI ASGI 应用（零真实网络请求）。"""

    def __init__(self, cloud_app: Any, runner: asyncio.Runner, *, host: str = CLOUD_HOST) -> None:
        self.cloud_app = cloud_app
        self.runner = runner
        self.host = host
        self._lock = threading.Lock()
        self.recorded_requests: list[dict[str, Any]] = []

    def open(self, req: urllib.request.Request, timeout: float = 30.0) -> _MemoryHTTPResponse:  # noqa: ARG002
        parsed = urllib.parse.urlsplit(req.full_url)
        raw_path = parsed.path
        if raw_path.startswith("/novel/"):
            raw_path = raw_path[len("/novel") :]
        elif raw_path == "/novel":
            raw_path = "/"
        path_qs = raw_path + (f"?{parsed.query}" if parsed.query else "")
        headers = {k: v for k, v in req.header_items()}
        body = req.data
        method = req.get_method()
        self.recorded_requests.append(
            {
                "method": method,
                "url": req.full_url,
                "path": path_qs,
                "headers": dict(headers),
                "body": body.decode("utf-8", errors="ignore") if isinstance(body, (bytes, bytearray)) else body,
            }
        )
        with self._lock:
            st, _hdrs, raw = self.runner.run(
                request_raw(
                    self.cloud_app,
                    path_qs,
                    body=body,
                    headers=headers,
                    method=method,
                    host=self.host,
                    scheme="https",
                )
            )
        if st >= 400:
            raise urllib.error.HTTPError(req.full_url, st, f"HTTP {st}", {}, io.BytesIO(raw))
        return _MemoryHTTPResponse(raw)


def _bind_cloud_session(runner: asyncio.Runner, app_mod: Any, device_key: str) -> http.cookiejar.CookieJar:
    jar = http.cookiejar.CookieJar()
    st, doc = runner.run(
        request_json(
            app_mod.app,
            "/novel/api/device/bind",
            {"key": device_key},
            jar=jar,
            host=CLOUD_HOST,
            scheme="https",
        )
    )
    assert st == 200 and doc.get("ok"), doc
    return jar


def _make_desktop_bridge(
    cloud_app: Any,
    runner: asyncio.Runner,
    desktop_root: Path,
    *,
    custom_executor: Any = None,
    engines_catalog: dict[str, Any] | None = None,
) -> tuple[Any, Any, _ASGIBridgeOpener, Path, Path]:
    from backend.novel.bridge_client import DesktopCloudBridge
    from backend.novel.task_runner import NovelTaskRunner

    d_data = desktop_root / "desktop_data"
    d_books = desktop_root / "desktop_books"
    d_data.mkdir(parents=True, exist_ok=True)
    d_books.mkdir(parents=True, exist_ok=True)
    d_runner = NovelTaskRunner(
        books_dir=d_books,
        data_dir=d_data,
        is_cloud=False,
        custom_executor=custom_executor,
    )
    default_catalog = engines_catalog or {
        "engines": [
            {"id": "antigravity", "name": "Antigravity", "available": True, "models": [{"id": "gemini-pro"}]},
            {"id": "codex", "name": "ChatGPT（Codex）", "available": True, "models": [{"id": "gpt-5.4"}]},
        ],
        "updated_at": time.time(),
    }
    d_runner.discover_engines = lambda force_refresh=False: default_catalog  # type: ignore[method-assign]

    opener = _ASGIBridgeOpener(cloud_app, runner)
    bridge = DesktopCloudBridge(
        data_dir=d_data,
        books_dir=d_books,
        task_runner=d_runner,
        is_cloud=False,
        opener_factory=lambda _base: opener,
        poll_wait_seconds=0.0,
    )
    return bridge, d_runner, opener, d_data, d_books


class RemoteBridgeAcceptanceTests(unittest.TestCase):
    def test_pairing_auth_middleware_rate_limit_and_disconnect(self) -> None:
        """1. 一次性 8 位配对码、X-Bridge-Token 即使无 PERSONAL_DEVICE_KEY 也强拦截、错误频控 429 与断开撤销。"""
        with offline_hub(cloud_mode=True, device_key="") as (_root, _cfg, _db, app_mod, runner):
            from backend.novel import bridge_store, manager as novel_manager

            # 1a. 未授权访问 /api/bridge/poll 必须返回 401 BRIDGE_UNAUTHORIZED
            st_unauth, unauth_doc = runner.run(
                request_json(
                    app_mod.app,
                    "/novel/api/bridge/poll",
                    {"desktop_id": "d1", "wait_seconds": 0},
                    host=CLOUD_HOST,
                    scheme="https",
                )
            )
            self.assertEqual(st_unauth, 401)
            self.assertEqual(unauth_doc.get("code"), "BRIDGE_UNAUTHORIZED")

            st_bad_tok, _ = runner.run(
                request_json(
                    app_mod.app,
                    "/novel/api/bridge/poll",
                    {"desktop_id": "d1", "wait_seconds": 0},
                    headers={"X-Bridge-Token": "forged-token"},
                    host=CLOUD_HOST,
                    scheme="https",
                )
            )
            self.assertEqual(st_bad_tok, 401)

            # 1b. 云端生成 8 位配对码
            st_pc, pc_doc = runner.run(
                request_json(
                    app_mod.app,
                    "/novel/api/novel/bridge/pair_code",
                    {},
                    host=CLOUD_HOST,
                    scheme="https",
                )
            )
            self.assertEqual(st_pc, 200)
            code = pc_doc["code"]
            self.assertEqual(len(code), 8)
            self.assertTrue(all(ch in bridge_store.BRIDGE_PAIR_ALPHABET for ch in code))

            # 1c. 桌面端用配对码兑换一次性 bridge_token；二次复用同配对码必须拒绝（400）
            with tempfile.TemporaryDirectory(prefix="moshu_desk_") as td:
                bridge, d_runner, _opener, d_data, _d_books = _make_desktop_bridge(
                    app_mod.app, runner, Path(td)
                )
                try:
                    with patch.object(bridge, "_ensure_worker_started"):
                        status = bridge.connect(code, cloud_url=f"https://{CLOUD_HOST}/novel")
                    self.assertTrue(status["connected"])
                    self.assertTrue(status["paired"])

                    # 二次复用同配对码必须失败（计第 1 次失败）
                    st_reuse, reuse_doc = runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/bridge/pair",
                            {"code": code, "desktop_id": "d2"},
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    self.assertEqual(st_reuse, 400)
                    self.assertEqual(reuse_doc.get("code"), "invalid_code")

                    # 再连续 4 次错误尝试（累计 5 次），第 6 次触发 429 频控
                    for i in range(4):
                        st_err, _ = runner.run(
                            request_json(
                                app_mod.app,
                                "/novel/api/bridge/pair",
                                {"code": f"BAD0000{i}", "desktop_id": "d2"},
                                host=CLOUD_HOST,
                                scheme="https",
                            )
                        )
                        self.assertEqual(st_err, 400)
                    st_429, _ = runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/bridge/pair",
                            {"code": "BAD99999", "desktop_id": "d2"},
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    self.assertEqual(st_429, 429)

                    # 已配对令牌在云端断开前可用，断开后立即 401 且标记离线
                    cfg_saved = novel_manager.get_user_settings(d_data)
                    tok = cfg_saved["cloud_bridge_token"]
                    st_poll_ok, _ = runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/bridge/poll",
                            {"desktop_id": "d1", "wait_seconds": 0},
                            headers={"X-Bridge-Token": tok},
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    self.assertEqual(st_poll_ok, 200)

                    st_disc, disc_doc = runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/novel/bridge/disconnect",
                            {},
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    self.assertEqual(st_disc, 200)
                    self.assertTrue(disc_doc.get("disconnected"))

                    st_st, cur_st = runner.run(
                        request_json(app_mod.app, "/novel/api/novel/bridge/status", host=CLOUD_HOST, scheme="https")
                    )
                    self.assertEqual(st_st, 200)
                    self.assertFalse(cur_st["online"])
                    self.assertFalse(cur_st["paired"])

                    st_revoked, _ = runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/bridge/poll",
                            {"desktop_id": "d1", "wait_seconds": 0},
                            headers={"X-Bridge-Token": tok},
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    self.assertEqual(st_revoked, 401)
                finally:
                    bridge.stop()
                    d_runner.shutdown(wait=False)

    def test_online_engine_catalog_wake_and_zero_credential_leakage(self) -> None:
        """2 & 5. 桥接在线引擎目录、远程唤醒回执，以及防封禁凭据/本地路径脱敏审计。"""
        dev_key = "device-key-bridge-test-2026"
        with offline_hub(cloud_mode=True, device_key=dev_key) as (_root, _cfg, _db, app_mod, runner):
            jar = _bind_cloud_session(runner, app_mod, dev_key)

            # 2a. 离线状态：返回明确离线原因
            st_off, off_eng = runner.run(
                request_json(app_mod.app, "/novel/api/novel/engines", jar=jar, host=CLOUD_HOST, scheme="https")
            )
            self.assertEqual(st_off, 200)
            self.assertFalse(off_eng["bridge"]["online"])
            off_map = {e["id"]: e for e in off_eng["engines"]}
            self.assertFalse(off_map["antigravity"]["available"])
            self.assertFalse(off_map["codex"]["available"])
            self.assertFalse(off_map["antigravity"]["desktop_only"])
            self.assertFalse(off_map["antigravity"]["bridge_online"])

            # 2b. 桌面端携带含敏感字段的本地发现目录进行 poll，验证云端与传输层彻底剥离敏感字段
            sensitive_catalog = {
                "engines": [
                    {
                        "id": "antigravity",
                        "name": "Antigravity",
                        "available": True,
                        "default_model": "gemini-3.8-flash-high",
                        "models": [{"id": "gemini-3.8-flash-high", "label": "Gemini 3.8 Flash"}],
                        "capabilities": {"stream": True},
                        "workspace": r"D:\Users\Secret\novel_ws",
                        "project_id": "proj-internal-99",
                        "server_project_id": "srv-secret-88",
                        "csrfToken": "LEAK-CSRF-TOKEN",
                        "cookie_path": "/home/user/.gemini/antigravity/daemon/hub_123.json",
                    },
                    {
                        "id": "codex",
                        "name": "ChatGPT（Codex）",
                        "available": True,
                        "default_model": "gpt-5.4-codex",
                        "models": [{"id": "gpt-5.4-codex", "label": "GPT-5.4 Codex"}],
                        "auth_file": "~/.codex/auth.json",
                        "csrfToken": "LEAK-OPENAI-TOKEN",
                    },
                ],
                "updated_at": time.time(),
            }
            with tempfile.TemporaryDirectory(prefix="moshu_desk_") as td:
                bridge, d_runner, opener, _d_data, _d_books = _make_desktop_bridge(
                    app_mod.app, runner, Path(td), engines_catalog=sensitive_catalog
                )
                try:
                    with patch.object(bridge, "_ensure_worker_started"):
                        bridge.connect(dev_key, cloud_url=f"https://{CLOUD_HOST}/novel", auth_mode="device_key")

                    dumped_reqs = json.dumps(opener.recorded_requests, ensure_ascii=False)
                    for forbidden in ("csrfToken", "LEAK-CSRF", "LEAK-OPENAI", "hub_123.json", ".codex", "auth.json", "Secret", "proj-internal"):
                        self.assertNotIn(forbidden, dumped_reqs)

                    st_on, on_eng = runner.run(
                        request_json(app_mod.app, "/novel/api/novel/engines", jar=jar, host=CLOUD_HOST, scheme="https")
                    )
                    self.assertEqual(st_on, 200)
                    self.assertTrue(on_eng["bridge"]["online"])
                    on_map = {e["id"]: e for e in on_eng["engines"]}
                    self.assertTrue(on_map["antigravity"]["available"])
                    self.assertTrue(on_map["antigravity"]["remote_desktop"])
                    self.assertTrue(on_map["antigravity"]["bridge_online"])
                    self.assertFalse(on_map["antigravity"]["desktop_only"])
                    self.assertTrue(on_map["codex"]["available"])
                    dumped_catalog = json.dumps(on_eng, ensure_ascii=False)
                    for forbidden in ("csrfToken", "hub_", ".codex", "auth.json", "Secret", dev_key):
                        self.assertNotIn(forbidden, dumped_catalog)

                    # 2c. 在线远程唤醒测试：/api/novel/engines/wake 挂起等待桌面端 /api/bridge/poll + /api/bridge/wake_result 回执
                    async def _run_remote_wake() -> dict[str, Any]:
                        wake_coro = request_json(
                            app_mod.app,
                            "/novel/api/novel/engines/wake",
                            {"engine": "antigravity"},
                            jar=jar,
                            host=CLOUD_HOST,
                            scheme="https",
                        )

                        async def _desktop_answer() -> None:
                            await asyncio.sleep(0.05)
                            st_p, poll_doc = await request_json(
                                app_mod.app,
                                "/novel/api/bridge/poll",
                                {
                                    "desktop_id": bridge._desktop_id,
                                    "desktop_name": "DESKTOP-TEST",
                                    "wait_seconds": 0,
                                },
                                headers={"X-Bridge-Token": dev_key},
                                host=CLOUD_HOST,
                                scheme="https",
                            )
                            self.assertEqual(st_p, 200)
                            wakes = poll_doc.get("wake_requests") or []
                            self.assertEqual(len(wakes), 1)
                            self.assertEqual(wakes[0]["engine"], "antigravity")
                            st_wr, _ = await request_json(
                                app_mod.app,
                                "/novel/api/bridge/wake_result",
                                {
                                    "wake_id": wakes[0]["wake_id"],
                                    "engine": "antigravity",
                                    "ok": True,
                                    "message": "Antigravity 本地引擎已唤醒",
                                    "engines": on_eng["engines"],
                                },
                                headers={"X-Bridge-Token": dev_key},
                                host=CLOUD_HOST,
                                scheme="https",
                            )
                            self.assertEqual(st_wr, 200)

                        (st_w, wake_doc), _ = await asyncio.gather(wake_coro, _desktop_answer())
                        self.assertEqual(st_w, 200)
                        return wake_doc

                    wake_res = runner.run(_run_remote_wake())
                    self.assertTrue(wake_res["ok"])
                    self.assertTrue(wake_res.get("remote_desktop"))
                    self.assertIn("Antigravity", wake_res["message"])
                finally:
                    bridge.stop()
                    d_runner.shutdown(wait=False)

    def test_e2e_remote_task_pull_incremental_push_sse_cancel_and_lease_timeout(self) -> None:
        """3. 云端派发远程任务 -> 桌面领单 Pre-Task Pull -> 实时日志 & 增量章节回推 & SSE -> 取消与租约超时。"""
        dev_key = "device-key-e2e-task-2026"
        with offline_hub(cloud_mode=True, device_key=dev_key) as (_root, cfg, db, app_mod, runner):
            from backend.novel import manager as novel_manager

            jar = _bind_cloud_session(runner, app_mod, dev_key)
            cloud_runner = app_mod.get_task_runner()

            # 云端创建一本测试书（含第 1 章与 01_世界观.md）
            novel_manager.create_book("远征星海", str(cfg.NOVELS_DIR), author="墨枢")
            novel_manager.save_chapter(
                "远征星海",
                "第一卷/第001章_起航.md",
                "# 第001章 起航\n\n云端初始第一章正文。",
                str(cfg.NOVELS_DIR),
            )
            novel_manager.save_setting("远征星海", "01_世界观.md", "# 世界观\n\n群星纪元。", str(cfg.NOVELS_DIR))
            db.sync_novels_from_disk(force=True)

            with tempfile.TemporaryDirectory(prefix="moshu_desk_") as td:
                desk_root = Path(td)

                def fake_executor(task_obj: dict[str, Any], progress: Any, cancel_check: Any) -> dict[str, Any]:
                    bid = task_obj["book_id"]
                    book_path = desk_root / "desktop_books" / bid
                    ch1 = book_path / "01_正文" / "第一卷" / "第001章_起航.md"
                    assert ch1.is_file() and "云端初始第一章正文" in ch1.read_text(encoding="utf-8")

                    progress("续写进度 1/2：正在撰写第 2 章")
                    novel_manager.save_chapter(
                        bid,
                        "第一卷/第002章_跃迁.md",
                        "# 第002章 跃迁\n\n桌面端生成的第二章正文。",
                        str(desk_root / "desktop_books"),
                    )
                    d_runner.publish_chapter_written(task_obj["task_id"], bid, "第一卷/第002章_跃迁.md")
                    time.sleep(0.08)
                    cancel_check()

                    progress("续写进度 2/2：正在撰写第 3 章与补充细纲")
                    novel_manager.save_chapter(
                        bid,
                        "第一卷/第003章_星门.md",
                        "# 第003章 星门\n\n桌面端生成的第三章正文。",
                        str(desk_root / "desktop_books"),
                    )
                    novel_manager.save_setting(
                        bid,
                        "03_细纲.md",
                        "# 细纲\n\n第003章星门开启。",
                        str(desk_root / "desktop_books"),
                    )
                    return {"summary": "已完成第2-3章远程创作与设定更新"}

                bridge, d_runner, opener, _d_data, d_books = _make_desktop_bridge(
                    app_mod.app, runner, desk_root, custom_executor=fake_executor
                )
                try:
                    with patch.object(bridge, "_ensure_worker_started"):
                        bridge.connect(dev_key, cloud_url=f"https://{CLOUD_HOST}/novel", auth_mode="device_key")

                    sub_id, sse_q = cloud_runner.subscribe()
                    try:
                        # 3a. 云端提交远程连载任务
                        st_sub, sub_doc = runner.run(
                            request_json(
                                app_mod.app,
                                "/novel/api/novel/tasks",
                                {
                                    "book_id": "远征星海",
                                    "workflow": "serial",
                                    "engine": "antigravity",
                                    "model": "gemini-pro",
                                    "count": 2,
                                    "prompt": "继续推进星海远征",
                                },
                                jar=jar,
                                host=CLOUD_HOST,
                                scheme="https",
                            )
                        )
                        self.assertEqual(st_sub, 200, sub_doc)
                        tid = sub_doc["task_id"]
                        self.assertEqual(sub_doc["task"]["execution_mode"], "remote_desktop")
                        self.assertEqual(sub_doc["task"]["status"], "queued")

                        # 桌面端 poll 领单并在本地执行完整个远程任务周期
                        st_p, poll_doc = runner.run(
                            request_json(
                                app_mod.app,
                                "/novel/api/bridge/poll",
                                {
                                    "desktop_id": bridge._desktop_id,
                                    "desktop_name": "DESKTOP-TEST",
                                    "available_slots": 4,
                                    "wait_seconds": 0,
                                },
                                headers={"X-Bridge-Token": dev_key},
                                host=CLOUD_HOST,
                                scheme="https",
                            )
                        )
                        self.assertEqual(st_p, 200)
                        self.assertEqual(len(poll_doc["tasks"]), 1)
                        remote_task = poll_doc["tasks"][0]
                        self.assertEqual(remote_task["task_id"], tid)

                        bridge._execute_remote_task(f"https://{CLOUD_HOST}/novel", dev_key, remote_task, threading.Event())

                        # 核对云端任务完成态、章节落盘、SQLite 目录与 SSE 事件
                        st_tk, tk_doc = runner.run(
                            request_json(app_mod.app, "/novel/api/novel/tasks?book=%E8%BF%9C%E5%BE%81%E6%98%9F%E6%B5%B7", jar=jar, host=CLOUD_HOST, scheme="https")
                        )
                        self.assertEqual(st_tk, 200)
                        done_task = next(t for t in tk_doc["tasks"] if t["task_id"] == tid)
                        self.assertEqual(done_task["status"], "completed")
                        self.assertEqual(done_task["progress"], 100)
                        self.assertIn("已完成第2-3章远程创作", done_task["result"]["summary"])

                        st_chs, chs_doc = runner.run(
                            request_json(app_mod.app, "/novel/api/novel/chapters?book=%E8%BF%9C%E5%BE%81%E6%98%9F%E6%B5%B7", jar=jar, host=CLOUD_HOST, scheme="https")
                        )
                        self.assertEqual(st_chs, 200)
                        rels = [c["rel_path"] for c in chs_doc["chapters"]]
                        self.assertIn("第一卷/第002章_跃迁.md", rels)
                        self.assertIn("第一卷/第003章_星门.md", rels)

                        st_set, set_doc = runner.run(
                            request_json(app_mod.app, "/novel/api/novel/setting?book=%E8%BF%9C%E5%BE%81%E6%98%9F%E6%B5%B7&file=03_%E7%BB%86%E7%BA%B2.md", jar=jar, host=CLOUD_HOST, scheme="https")
                        )
                        self.assertEqual(st_set, 200)
                        set_text = set_doc["content"]["content"] if isinstance(set_doc.get("content"), dict) else str(set_doc.get("content") or "")
                        self.assertIn("星门开启", set_text)

                        events: list[dict[str, Any]] = []
                        while not sse_q.empty():
                            events.append(sse_q.get_nowait())
                        ev_names = {e["event"] for e in events}
                        self.assertIn("task_log", ev_names)
                        self.assertIn("chapter_written", ev_names)
                        self.assertIn("task_update", ev_names)
                    finally:
                        cloud_runner.unsubscribe(sub_id)

                    # 3b. 中途取消测试：提交第二轮远程任务，桌面写出第 4 章后云端请求取消，须保留第 4 章并标记 cancelled
                    cancel_ev = threading.Event()
                    cancel_armed = threading.Event()

                    def cancel_mid_executor(task_obj: dict[str, Any], progress: Any, cancel_check: Any) -> dict[str, Any]:
                        bid = task_obj["book_id"]
                        novel_manager.save_chapter(
                            bid,
                            "第一卷/第004章_前哨.md",
                            "# 第004章 前哨\n\n取消前已写完的第 4 章。",
                            str(d_books),
                        )
                        d_runner.publish_chapter_written(task_obj["task_id"], bid, "第一卷/第004章_前哨.md")
                        progress("已写完第 4 章，等待取消信号")
                        cancel_armed.set()
                        deadline = time.monotonic() + 5.0
                        while time.monotonic() < deadline:
                            time.sleep(0.05)
                            progress("正在轮询取消信号…")
                            cancel_check()
                        return {"summary": "unexpected"}

                    d_runner._custom_executor = cancel_mid_executor
                    st_csub, csub_doc = runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/novel/tasks",
                            {"book_id": "远征星海", "workflow": "serial", "engine": "codex", "count": 3},
                            jar=jar,
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    self.assertEqual(st_csub, 200)
                    ctid = csub_doc["task_id"]

                    st_cp, cp_doc = runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/bridge/poll",
                            {"desktop_id": bridge._desktop_id, "wait_seconds": 0},
                            headers={"X-Bridge-Token": dev_key},
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    self.assertEqual(st_cp, 200)
                    c_task = cp_doc["tasks"][0]

                    def _trigger_cancel_shortly() -> None:
                        if cancel_armed.wait(timeout=3.0):
                            time.sleep(0.05)
                            cloud_runner.cancel_task(ctid)
                            app_mod.novel_bridge_store.enqueue_cancel(ctid)

                    canceller = threading.Thread(target=_trigger_cancel_shortly, daemon=True)
                    canceller.start()
                    bridge._execute_remote_task(f"https://{CLOUD_HOST}/novel", dev_key, c_task, cancel_ev)
                    canceller.join(timeout=3.0)

                    cancelled_snap = cloud_runner.get_task(ctid)
                    self.assertEqual(cancelled_snap["status"], "cancelled")
                    self.assertTrue((cfg.NOVELS_DIR / "远征星海" / "01_正文" / "第一卷" / "第004章_前哨.md").is_file())
                    self.assertTrue((d_books / "远征星海" / "01_正文" / "第一卷" / "第004章_前哨.md").is_file())

                    # 同时验证主线程调用 HTTP /cancel 接口时，下一次 /api/bridge/poll 立即返回 cancel_task_ids
                    st_c2, c2_doc = runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/novel/tasks",
                            {"book_id": "远征星海", "workflow": "outline", "engine": "codex", "count": 1},
                            jar=jar,
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    self.assertEqual(st_c2, 200)
                    c2_tid = c2_doc["task_id"]
                    runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/bridge/poll",
                            {"desktop_id": bridge._desktop_id, "wait_seconds": 0},
                            headers={"X-Bridge-Token": dev_key},
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    st_http_cancel, _ = runner.run(
                        request_json(
                            app_mod.app,
                            f"/novel/api/novel/tasks/{c2_tid}/cancel",
                            {},
                            jar=jar,
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    self.assertEqual(st_http_cancel, 200)
                    st_poll_c2, poll_c2 = runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/bridge/poll",
                            {"desktop_id": bridge._desktop_id, "wait_seconds": 0},
                            headers={"X-Bridge-Token": dev_key},
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    self.assertEqual(st_poll_c2, 200)
                    self.assertIn(c2_tid, poll_c2.get("cancel_task_ids") or [])
                    cloud_runner.fail_remote_task(c2_tid, error="已取消", cancelled=True)

                    # 3c. 租约超时看门狗：超 60s 未续约自动失败、释放单书锁并拒绝延迟 /complete (409)
                    st_lsub, lsub_doc = runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/novel/tasks",
                            {"book_id": "远征星海", "workflow": "outline", "engine": "antigravity", "count": 1},
                            jar=jar,
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    self.assertEqual(st_lsub, 200)
                    ltid = lsub_doc["task_id"]
                    runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/bridge/poll",
                            {"desktop_id": bridge._desktop_id, "wait_seconds": 0},
                            headers={"X-Bridge-Token": dev_key},
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    expired = app_mod.novel_bridge_store.check_stale_leases(
                        cloud_runner, now=time.time() + 120.0
                    )
                    self.assertIn(ltid, expired)
                    self.assertEqual(cloud_runner.get_task(ltid)["status"], "failed")
                    self.assertIsNone(cloud_runner.get_active_task_for_book("远征星海"))

                    st_late_prog, late_prog = runner.run(
                        request_json(
                            app_mod.app,
                            f"/novel/api/bridge/tasks/{ltid}/progress",
                            {"logs": ["延迟日志"], "progress": 50},
                            headers={"X-Bridge-Token": dev_key},
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    self.assertEqual(st_late_prog, 200)
                    self.assertFalse(late_prog["ok"])
                    self.assertTrue(late_prog["terminal"])

                    st_late_comp, _ = runner.run(
                        request_json(
                            app_mod.app,
                            f"/novel/api/bridge/tasks/{ltid}/complete",
                            {"result": {"summary": "late"}},
                            headers={"X-Bridge-Token": dev_key},
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    self.assertEqual(st_late_comp, 409)
                finally:
                    bridge.stop()
                    d_runner.shutdown(wait=False)

    def test_concurrent_conflict_preservation_and_cloud_deletion_archival(self) -> None:
        """4. Pre-Task Pull 冲突保留双端原稿不调引擎 + Post-Task Push 冲突 409 保护 + 云端删除归档。"""
        dev_key = "device-key-conflict-2026"
        with offline_hub(cloud_mode=True, device_key=dev_key) as (_root, cfg, db, app_mod, runner):
            from backend.novel import bridge_sync, manager as novel_manager

            jar = _bind_cloud_session(runner, app_mod, dev_key)
            cloud_runner = app_mod.get_task_runner()

            novel_manager.create_book("双城谜案", str(cfg.NOVELS_DIR), author="作者")
            novel_manager.save_chapter(
                "双城谜案",
                "第一卷/第001章_初案.md",
                "# 第001章 初案\n\n基线共同原稿。",
                str(cfg.NOVELS_DIR),
            )
            novel_manager.save_chapter(
                "双城谜案",
                "第一卷/第002章_线索.md",
                "# 第002章 线索\n\n第二章基线原稿。",
                str(cfg.NOVELS_DIR),
            )
            db.sync_novels_from_disk(force=True)

            with tempfile.TemporaryDirectory(prefix="moshu_desk_") as td:
                desk_root = Path(td)
                exec_calls = {"count": 0}

                def guarded_executor(task_obj: dict[str, Any], progress: Any, cancel_check: Any) -> dict[str, Any]:
                    exec_calls["count"] += 1
                    bid = task_obj["book_id"]
                    novel_manager.save_chapter(
                        bid,
                        "第一卷/第002章_线索.md",
                        "# 第002章 线索\n\n桌面端精修新版稿件。",
                        str(desk_root / "desktop_books"),
                    )
                    return {"summary": "精修完成"}

                bridge, d_runner, _opener, d_data, d_books = _make_desktop_bridge(
                    app_mod.app, runner, desk_root, custom_executor=guarded_executor
                )
                try:
                    with patch.object(bridge, "_ensure_worker_started"):
                        bridge.connect(dev_key, cloud_url=f"https://{CLOUD_HOST}/novel", auth_mode="device_key")

                    # 先同步一次建立双端一致基线
                    cloud_snap = bridge_sync.full_book_snapshot(cfg.NOVELS_DIR / "双城谜案")
                    novel_manager.create_book("双城谜案", str(d_books), author="作者", create_starter_setting=False)
                    novel_manager.save_chapter("双城谜案", "第一卷/第001章_初案.md", "# 第001章 初案\n\n基线共同原稿。", str(d_books))
                    novel_manager.save_chapter("双城谜案", "第一卷/第002章_线索.md", "# 第002章 线索\n\n第二章基线原稿。", str(d_books))
                    bridge_sync.save_sync_baseline(d_data, "双城谜案", cloud_snap)

                    # 4a. Pre-Task Pull 并发修改冲突：云端与桌面端同时修改第 1 章
                    novel_manager.save_chapter("双城谜案", "第一卷/第001章_初案.md", "# 第001章 初案\n\n云端并发修改版本。", str(cfg.NOVELS_DIR))
                    novel_manager.save_chapter("双城谜案", "第一卷/第001章_初案.md", "# 第001章 初案\n\n桌面本地未同步修改版本。", str(d_books))

                    st_t1, t1_doc = runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/novel/tasks",
                            {"book_id": "双城谜案", "workflow": "serial", "engine": "antigravity", "count": 1},
                            jar=jar,
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    self.assertEqual(st_t1, 200)
                    tid1 = t1_doc["task_id"]
                    poll1 = runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/bridge/poll",
                            {"desktop_id": bridge._desktop_id, "wait_seconds": 0},
                            headers={"X-Bridge-Token": dev_key},
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )[1]
                    bridge._execute_remote_task(f"https://{CLOUD_HOST}/novel", dev_key, poll1["tasks"][0], threading.Event())

                    self.assertEqual(exec_calls["count"], 0)
                    fail1 = cloud_runner.get_task(tid1)
                    self.assertEqual(fail1["status"], "failed")
                    self.assertTrue(fail1["result"]["conflict"])
                    self.assertEqual(fail1["result"]["conflicts"][0]["file"], "第一卷/第001章_初案.md")
                    self.assertIn(
                        "桌面本地未同步修改版本",
                        (d_books / "双城谜案" / "01_正文" / "第一卷" / "第001章_初案.md").read_text(encoding="utf-8"),
                    )
                    self.assertIn(
                        "云端并发修改版本",
                        (cfg.NOVELS_DIR / "双城谜案" / "01_正文" / "第一卷" / "第001章_初案.md").read_text(encoding="utf-8"),
                    )
                    conflict_root1 = d_books / "双城谜案" / ".sync-conflicts" / f"pull_{tid1}"
                    self.assertTrue((conflict_root1 / "chapters_local" / "第一卷" / "第001章_初案.md").is_file())
                    self.assertTrue((conflict_root1 / "chapters_remote" / "第一卷" / "第001章_初案.md").is_file())

                    # 4b. 解决第 1 章冲突并验证云端删除第 2 章时，桌面未改动副本自动归档至 .sync-archive
                    novel_manager.save_chapter("双城谜案", "第一卷/第001章_初案.md", "# 第001章 初案\n\n人工合并定稿。", str(cfg.NOVELS_DIR))
                    novel_manager.save_chapter("双城谜案", "第一卷/第001章_初案.md", "# 第001章 初案\n\n人工合并定稿。", str(d_books))
                    (cfg.NOVELS_DIR / "双城谜案" / "01_正文" / "第一卷" / "第002章_线索.md").unlink()
                    aligned_snap = bridge_sync.full_book_snapshot(cfg.NOVELS_DIR / "双城谜案")
                    bridge_sync.save_sync_baseline(
                        d_data,
                        "双城谜案",
                        {
                            **aligned_snap,
                            "chapters": {**aligned_snap["chapters"], "第一卷/第002章_线索.md": cloud_snap["chapters"]["第一卷/第002章_线索.md"]},
                        },
                    )
                    d_runner._custom_executor = lambda *_a: {"summary": "空转同步完成"}
                    st_t2, t2_doc = runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/novel/tasks",
                            {"book_id": "双城谜案", "workflow": "freeform", "engine": "antigravity", "prompt": "同步"},
                            jar=jar,
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    self.assertEqual(st_t2, 200)
                    poll2 = runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/bridge/poll",
                            {"desktop_id": bridge._desktop_id, "wait_seconds": 0},
                            headers={"X-Bridge-Token": dev_key},
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )[1]
                    bridge._execute_remote_task(f"https://{CLOUD_HOST}/novel", dev_key, poll2["tasks"][0], threading.Event())
                    self.assertEqual(cloud_runner.get_task(t2_doc["task_id"])["status"], "completed")
                    self.assertFalse((d_books / "双城谜案" / "01_正文" / "第一卷" / "第002章_线索.md").exists())
                    self.assertTrue(any((d_books / "双城谜案" / ".sync-archive").rglob("第002章_线索.md")))

                    # 4c. Post-Task Push 并发冲突：桌面任务运行期间云端抢先修改第 1 章 -> 回推 409 保留双端原稿
                    def push_conflict_executor(task_obj: dict[str, Any], progress: Any, cancel_check: Any) -> dict[str, Any]:
                        novel_manager.save_chapter(
                            "双城谜案",
                            "第一卷/第001章_初案.md",
                            "# 第001章 初案\n\n云端中途抢先手改版本。",
                            str(cfg.NOVELS_DIR),
                        )
                        novel_manager.save_chapter(
                            "双城谜案",
                            "第一卷/第001章_初案.md",
                            "# 第001章 初案\n\n桌面端同期生成新版稿件。",
                            str(d_books),
                        )
                        return {"summary": "桌面端已生成"}

                    d_runner._custom_executor = push_conflict_executor
                    st_t3, t3_doc = runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/novel/tasks",
                            {"book_id": "双城谜案", "workflow": "polish", "engine": "antigravity"},
                            jar=jar,
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    self.assertEqual(st_t3, 200)
                    tid3 = t3_doc["task_id"]
                    poll3 = runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/bridge/poll",
                            {"desktop_id": bridge._desktop_id, "wait_seconds": 0},
                            headers={"X-Bridge-Token": dev_key},
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )[1]
                    bridge._execute_remote_task(f"https://{CLOUD_HOST}/novel", dev_key, poll3["tasks"][0], threading.Event())

                    fail3 = cloud_runner.get_task(tid3)
                    self.assertEqual(fail3["status"], "failed")
                    self.assertTrue(fail3["result"]["conflict"])
                    self.assertIn(
                        "云端中途抢先手改版本",
                        (cfg.NOVELS_DIR / "双城谜案" / "01_正文" / "第一卷" / "第001章_初案.md").read_text(encoding="utf-8"),
                    )
                    self.assertTrue(
                        (cfg.NOVELS_DIR / "双城谜案" / ".sync-conflicts" / tid3 / "chapters" / "第一卷" / "第001章_初案.md").is_file()
                    )
                    revs = db.list_chapter_revisions("双城谜案", "第一卷/第001章_初案.md")
                    self.assertTrue(any(r.get("source") == "conflict_desktop" for r in revs))
                    self.assertIn(
                        "桌面端同期生成新版稿件",
                        (d_books / "双城谜案" / "01_正文" / "第一卷" / "第001章_初案.md").read_text(encoding="utf-8"),
                    )
                finally:
                    bridge.stop()
                    d_runner.shutdown(wait=False)

    def test_sanitize_model_entry_preserves_variants_and_strips_secrets(self) -> None:
        """5a. _sanitize_model_entry 必须保留 disabled/is_default/default_effort/effort_models 并剥离敏感字段。"""
        from backend.novel import bridge_store

        raw_engines = [
            {
                "id": "antigravity",
                "name": "Antigravity",
                "available": True,
                "default_model": "gemini-3.8-flash-high",
                "csrfToken": "SECRET-CSRF",
                "workspace": r"D:\Secret\Path",
                "models": [
                    {
                        "id": "gemini-3.8-flash-high",
                        "name": "Gemini 3.8 Flash",
                        "label": "Gemini 3.8 Flash",
                        "default": True,
                        "is_default": True,
                        "disabled": False,
                        "supports_effort": True,
                        "default_effort": "high",
                        "effort_models": {
                            "low": "gemini-3.8-flash-low",
                            "high": "gemini-3.8-flash-high",
                        },
                        "efforts": [{"id": "low", "name": "快速"}, {"id": "high", "name": "深度"}],
                        "effort_levels": ["low", "high"],
                        "description": "主力模型",
                        "csrfToken": "MODEL-SECRET",
                        "auth_file": "/root/.codex/auth.json",
                    },
                    {
                        "id": "disabled-preview-model",
                        "name": "Disabled Preview",
                        "disabled": True,
                    },
                ],
            }
        ]
        cleaned = bridge_store.sanitize_engine_payload(raw_engines)
        self.assertEqual(len(cleaned), 1)
        m0 = cleaned[0]["models"][0]
        self.assertTrue(m0["is_default"])
        self.assertTrue(m0["default"])
        self.assertFalse(m0["disabled"])
        self.assertTrue(m0["supports_effort"])
        self.assertEqual(m0["default_effort"], "high")
        self.assertEqual(m0["effort_models"], {"low": "gemini-3.8-flash-low", "high": "gemini-3.8-flash-high"})
        self.assertEqual(m0["effort_levels"], ["low", "high"])
        self.assertEqual(cleaned[0]["models"][1]["disabled"], True)
        dumped = json.dumps(cleaned, ensure_ascii=False)
        for secret in ("csrfToken", "SECRET-CSRF", "MODEL-SECRET", "auth_file", "workspace", "Secret"):
            self.assertNotIn(secret, dumped)

    def test_desktop_bridge_stop_interrupts_active_long_poll_under_one_second(self) -> None:
        """5b. DesktopCloudBridge.stop() 必须在 1 秒内打断阻塞中的 20 秒 /api/bridge/poll 长轮询连接。"""
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from backend.novel import manager as novel_manager
        from backend.novel.bridge_client import DesktopCloudBridge
        from backend.novel.task_runner import NovelTaskRunner

        poll_entered = threading.Event()
        release_poll = threading.Event()

        class _BlockingPollHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: object) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or "0")
                if length > 0:
                    self.rfile.read(length)
                if self.path.endswith("/api/bridge/poll"):
                    poll_entered.set()
                    release_poll.wait(timeout=20.0)
                    body = json.dumps({"ok": True, "tasks": [], "wake_requests": [], "cancel_task_ids": []}).encode("utf-8")
                    try:
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    except OSError:
                        pass
                    return
                self.send_response(404)
                self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _BlockingPollHandler)
        port = srv.server_address[1]
        srv_thread = threading.Thread(target=srv.serve_forever, daemon=True)
        srv_thread.start()
        try:
            with tempfile.TemporaryDirectory(prefix="moshu_stop_") as td:
                root = Path(td)
                d_data = root / "data"
                d_books = root / "books"
                d_data.mkdir()
                d_books.mkdir()
                d_runner = NovelTaskRunner(books_dir=d_books, data_dir=d_data, is_cloud=False)
                d_runner.discover_engines = lambda force_refresh=False: {"engines": [], "updated_at": time.time()}  # type: ignore[method-assign]
                novel_manager.save_user_settings(
                    {
                        "cloud_bridge_enabled": True,
                        "cloud_bridge_url": f"http://127.0.0.1:{port}/novel",
                        "cloud_bridge_token": "stop-test-token",
                    },
                    d_data,
                )
                bridge = DesktopCloudBridge(
                    data_dir=d_data,
                    books_dir=d_books,
                    task_runner=d_runner,
                    is_cloud=False,
                    poll_wait_seconds=20.0,
                )
                try:
                    self.assertTrue(bridge.start_if_configured())
                    self.assertTrue(poll_entered.wait(timeout=3.0), "poll request did not reach server in time")
                    time.sleep(0.05)
                    t0 = time.monotonic()
                    bridge.stop()
                    elapsed = time.monotonic() - t0
                    self.assertLess(elapsed, 1.0, f"bridge.stop() took {elapsed:.2f}s (>1.0s)")
                    self.assertTrue(bridge._poll_thread is None or not bridge._poll_thread.is_alive())
                finally:
                    bridge.stop()
                    d_runner.shutdown(wait=False)
        finally:
            release_poll.set()
            srv.shutdown()
            srv.server_close()

    def test_new_materialized_cloud_renamed_book_no_false_meta_conflict(self) -> None:
        """5c. 云端已改名书籍（title != book_id）首次在桌面端物化拉取时，绝不误报 meta 冲突。"""
        dev_key = "device-key-renamed-book-2026"
        with offline_hub(cloud_mode=True, device_key=dev_key) as (_root, cfg, db, app_mod, runner):
            from backend.novel import manager as novel_manager

            jar = _bind_cloud_session(runner, app_mod, dev_key)
            cloud_runner = app_mod.get_task_runner()

            novel_manager.create_book("cloud_dir_id", str(cfg.NOVELS_DIR), author="原作者")
            novel_manager.save_book_meta(
                "cloud_dir_id",
                {"title": "云端改名书名", "author": "原作者", "genre": "东方玄幻"},
                str(cfg.NOVELS_DIR),
                rename=False,
            )
            novel_manager.save_chapter(
                "cloud_dir_id",
                "第一卷/第001章_初章.md",
                "# 第001章 初章\n\n云端改名后的正文。",
                str(cfg.NOVELS_DIR),
            )
            db.sync_novels_from_disk(force=True)

            with tempfile.TemporaryDirectory(prefix="moshu_desk_") as td:
                desk_root = Path(td)

                def ok_exec(task_obj: dict[str, Any], _p: Any, _c: Any) -> dict[str, Any]:
                    bid = task_obj["book_id"]
                    meta_local = novel_manager.read_book_meta(desk_root / "desktop_books" / bid, bid)
                    self.assertEqual(meta_local.get("title"), "云端改名书名")
                    return {"summary": "物化并执行成功"}

                bridge, d_runner, _opener, _d_data, d_books = _make_desktop_bridge(
                    app_mod.app, runner, desk_root, custom_executor=ok_exec
                )
                try:
                    with patch.object(bridge, "_ensure_worker_started"):
                        bridge.connect(dev_key, cloud_url=f"https://{CLOUD_HOST}/novel", auth_mode="device_key")

                    st_sub, sub_doc = runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/novel/tasks",
                            {"book_id": "cloud_dir_id", "workflow": "freeform", "engine": "antigravity", "prompt": "检查"},
                            jar=jar,
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )
                    self.assertEqual(st_sub, 200)
                    tid = sub_doc["task_id"]
                    poll_doc = runner.run(
                        request_json(
                            app_mod.app,
                            "/novel/api/bridge/poll",
                            {"desktop_id": bridge._desktop_id, "wait_seconds": 0},
                            headers={"X-Bridge-Token": dev_key},
                            host=CLOUD_HOST,
                            scheme="https",
                        )
                    )[1]
                    bridge._execute_remote_task(f"https://{CLOUD_HOST}/novel", dev_key, poll_doc["tasks"][0], threading.Event())
                    snap = cloud_runner.get_task(tid)
                    self.assertEqual(snap["status"], "completed", snap)
                    self.assertEqual(
                        novel_manager.read_book_meta(d_books / "cloud_dir_id", "cloud_dir_id").get("title"),
                        "云端改名书名",
                    )
                finally:
                    bridge.stop()
                    d_runner.shutdown(wait=False)

    def test_connect_auto_mode_fallback_and_error_preservation(self) -> None:
        """5d. connect(auth_mode='auto') 在 invalid_code 回退 device_key，但保留 expired_code 与 HTTP 429 错误。"""
        short_dev_key = "shortkey"
        with offline_hub(cloud_mode=True, device_key=short_dev_key) as (_root, _cfg, _db, app_mod, runner):
            from backend.novel import bridge_store

            with tempfile.TemporaryDirectory(prefix="moshu_auto_") as td:
                bridge, d_runner, _opener, _d_data, _d_books = _make_desktop_bridge(
                    app_mod.app, runner, Path(td)
                )
                try:
                    with patch.object(bridge, "_ensure_worker_started"):
                        # 1. invalid_code 时 auto 模式平滑回退至 device_key 验证成功
                        st = bridge.connect(short_dev_key, cloud_url=f"https://{CLOUD_HOST}/novel", auth_mode="auto")
                        self.assertTrue(st["connected"])

                        # 2. 过期配对码即使在 auto 模式下也必须明确抛出 expired_code，不可回退掩盖
                        pc = app_mod.novel_bridge_store.create_pair_code(now=time.time() - 600.0)
                        with self.assertRaises(bridge_store.BridgePairError) as exp_ctx:
                            bridge.connect(pc["code"], cloud_url=f"https://{CLOUD_HOST}/novel", auth_mode="auto")
                        self.assertEqual(exp_ctx.exception.code, "expired_code")

                        # 3. 累计达 5 次配对失败（前面 auto 回退 1 次 + 过期码 1 次 + 下面 3 次）后，第 6 次必须抛出 BridgeRateLimitError (HTTP 429)
                        for i in range(3):
                            with self.assertRaises(bridge_store.BridgePairError):
                                bridge.connect(f"WRONG00{i}", cloud_url=f"https://{CLOUD_HOST}/novel", auth_mode="pair_code")
                        with self.assertRaises(bridge_store.BridgeRateLimitError):
                            bridge.connect("WRONG999", cloud_url=f"https://{CLOUD_HOST}/novel", auth_mode="auto")
                finally:
                    bridge.stop()
                    d_runner.shutdown(wait=False)


if __name__ == "__main__":
    unittest.main()
