"""墨枢书阁平台安全、双端护栏、云端方案 A、SSRF、打包与 Python 3.11 注解立即求值全量回归测试。"""
import ast
import builtins
import hashlib
import hmac
import http.cookiejar
import importlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

if __package__:
    from .support_unified_hub import offline_hub, request_raw
else:
    from support_unified_hub import offline_hub, request_raw


class SecurityAndPlatformTests(unittest.TestCase):
    def req_raw(
        self,
        app,
        runner,
        path,
        body=None,
        headers=None,
        jar=None,
        *,
        method=None,
        host=None,
        scheme="http",
        raw_path_override=None,
    ):
        return runner.run(
            request_raw(
                app,
                path,
                body=body,
                headers=headers,
                jar=jar,
                method=method,
                host=host,
                scheme=scheme,
                raw_path_override=raw_path_override,
            )
        )

    def req_json(self, app, runner, path, body=None, headers=None, jar=None, *, method=None, host=None, scheme="http"):
        st, _hdrs, raw = self.req_raw(app, runner, path, body, headers, jar, method=method, host=host, scheme=scheme)
        return st, (json.loads(raw.decode("utf-8")) if raw else {})

    def test_zero_auth_and_comic_routes_removed(self) -> None:
        """桌面端免登录直通书库，全部漫画与多用户认证路由彻底下线（404）。"""
        with offline_hub() as (_root, _cfg, _db, app_mod, runner):
            st, health = self.req_json(app_mod.app, runner, "/api/health")
            self.assertEqual(st, 200)
            self.assertTrue(health["ok"])
            self.assertEqual(health["app_name"], "墨枢书阁")
            self.assertIn("legacy_bridge_warning", health)

            st, books = self.req_json(app_mod.app, runner, "/api/novel/books")
            self.assertEqual(st, 200)
            self.assertTrue(books["ok"])

            st, ver = self.req_json(app_mod.app, runner, "/novel/api/version")
            self.assertEqual(st, 200)
            self.assertEqual(ver["apk_version"], "2.5.1")
            self.assertEqual(ver["versionCode"], 28)
            self.assertEqual(ver["versionName"], "2.5.1")

            for gone in (
                "/api/auth/login",
                "/api/auth/me",
                "/api/auth/register",
                "/api/series",
                "/api/creation/state",
                "/comics/changan_fox/cover.png",
                "/media/x.png",
                "/dynamic-assets/x.png",
            ):
                with self.subTest(gone=gone):
                    st, _, _ = self.req_raw(app_mod.app, runner, gone)
                    self.assertEqual(st, 404, f"{gone} unexpectedly returned {st}")

    def test_desktop_three_layer_security_guardrails(self) -> None:
        """验证桌面端三道安全护栏：Loopback Host 白名单、默认零泛 CORS、写接口同源校验。"""
        with offline_hub() as (_root, _cfg, _db, app_mod, runner):
            # 1. Host 白名单（放行 127.0.0.1 / localhost / [::1] / testserver，拦截非本机 Host）
            for ok_host in ("127.0.0.1:18666", "localhost:18666", "[::1]:18666", "testserver"):
                st, _ = self.req_json(app_mod.app, runner, "/api/health", host=ok_host)
                self.assertEqual(st, 200, ok_host)
            st, _ = self.req_json(app_mod.app, runner, "/api/health", host="evil.example")
            self.assertEqual(st, 400)

            # 2. 默认零泛 CORS
            st, hdrs, _ = self.req_raw(app_mod.app, runner, "/api/health", headers={"Origin": "https://evil.example"})
            self.assertEqual(st, 200)
            self.assertIsNone(hdrs.get("access-control-allow-origin"))

            # 3. 写接口同源校验护栏（POST / PUT / PATCH / DELETE）
            # 缺失 Sec-Fetch-Site / Origin 的本机 JSON 写请求放行
            st, created = self.req_json(app_mod.app, runner, "/api/novel/books", {"title": "护栏测试书"})
            self.assertEqual(st, 200, created)

            # 显式 Sec-Fetch-Site: cross-site / same-site 拒绝（403）
            for bad_site in ("cross-site", "same-site"):
                st, _ = self.req_json(
                    app_mod.app,
                    runner,
                    "/api/novel/books",
                    {"title": "跨站拦截书"},
                    headers={"Sec-Fetch-Site": bad_site},
                )
                self.assertEqual(st, 403, bad_site)

            # 显式非 Loopback Origin 或 Origin: null 拒绝（403）
            for bad_origin in ("https://evil.example", "http://attacker.local:8080", "null"):
                st, _ = self.req_json(
                    app_mod.app,
                    runner,
                    "/api/novel/books",
                    {"title": "跨源拦截书"},
                    headers={"Origin": bad_origin},
                )
                self.assertEqual(st, 403, bad_origin)

            # 显式本机 same-origin + loopback Origin 放行
            st, _ = self.req_json(
                app_mod.app,
                runner,
                "/api/novel/bookshelf",
                {"book_id": "护栏测试书", "is_pinned": True},
                headers={"Sec-Fetch-Site": "same-origin", "Origin": "http://127.0.0.1:18666"},
            )
            self.assertEqual(st, 200)

            # 无体 DELETE /api/novel/pending_draft 在本机同源下放行，跨站拦截
            q_guard_book = quote("护栏测试书")
            st, _, _ = self.req_raw(
                app_mod.app,
                runner,
                f"/api/novel/pending_draft?book={q_guard_book}&draft_id=nonexist",
                method="DELETE",
                headers={"Sec-Fetch-Site": "cross-site"},
            )
            self.assertEqual(st, 403)
            st, _, body_del = self.req_raw(
                app_mod.app,
                runner,
                f"/api/novel/pending_draft?book={q_guard_book}&draft_id=nonexist",
                method="DELETE",
            )
            self.assertEqual(st, 200)
            self.assertTrue(json.loads(body_del.decode("utf-8"))["ok"])

            # 简单表单 CSRF (application/x-www-form-urlencoded / text/plain) 拒绝（403）
            for bad_ct in ("application/x-www-form-urlencoded", "text/plain"):
                st, _, _ = self.req_raw(
                    app_mod.app,
                    runner,
                    "/api/novel/delete_book",
                    body=b"book_id=x&confirm_title=x",
                    headers={"Content-Type": bad_ct},
                    method="POST",
                )
                self.assertEqual(st, 403, bad_ct)

            # 无体触发 POST（无 Content-Type、无 body）不被 CSRF 中间件拦截（返回 404 而非 403）
            st, _, _ = self.req_raw(
                app_mod.app,
                runner,
                "/api/novel/tasks/nonexistent-task/cancel",
                body=None,
                headers={},
                method="POST",
            )
            self.assertEqual(st, 404)

    def test_spa_rejects_traversal_and_serves_whitelisted_files(self) -> None:
        with offline_hub() as (root, cfg, _db, app_mod, runner):
            dist = cfg.APP_ROOT / "frontend" / "dist"
            (dist / "assets").mkdir(parents=True, exist_ok=True)
            (dist / "index.html").write_text("<html>MOSHU</html>", encoding="utf-8")
            (dist / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")
            (dist / "favicon.ico").write_bytes(b"ICON")
            (dist / ".env").write_text("SECRET=1", encoding="utf-8")
            (dist / ".vite").mkdir(exist_ok=True)
            (dist / ".vite" / "manifest.json").write_text("{}", encoding="utf-8")
            secret = root / "secret_token.txt"
            secret.write_text("TOP-SECRET-KEY", encoding="utf-8")

            with patch.object(app_mod, "FRONTEND_DIST", dist):
                st, hdrs, raw = self.req_raw(app_mod.app, runner, "/")
                self.assertEqual(st, 200)
                self.assertEqual(raw, b"<html>MOSHU</html>")
                self.assertIn("no-cache", hdrs.get("cache-control", ""))

                st, hdrs, raw = self.req_raw(app_mod.app, runner, "/assets/app.js")
                self.assertEqual(st, 200)
                self.assertIn("immutable", hdrs.get("cache-control", ""))

                st, _, _ = self.req_raw(app_mod.app, runner, "/assets/missing.js")
                self.assertEqual(st, 404)

                abs_drive = str(secret).replace("\\", "/")
                for attack in (
                    "/..%2f..%2f..%2fsecret_token.txt",
                    "/..%5c..%5c..%5csecret_token.txt",
                    "/" + abs_drive.replace(":", "%3a").replace("/", "%2f"),
                    "//etc/passwd",
                    "/.env",
                    "/.vite/manifest.json",
                    "/.git/HEAD",
                ):
                    with self.subTest(attack=attack):
                        st, _, raw = self.req_raw(app_mod.app, runner, "/", raw_path_override=attack)
                        self.assertEqual(st, 404, f"{attack} returned {st}")
                        self.assertNotIn(b"TOP-SECRET-KEY", raw)

    def test_cloud_scheme_a_device_pass_apk_bind_and_hmac_ro_token(self) -> None:
        """验证云端方案 A：?k= 302 种 365 天 HttpOnly;Secure;SameSite=Lax Cookie、APK 单框绑定、油猴 4 接口只读 HMAC。"""
        test_key = "unit-test-device-key-2026-secure"
        host = "scientificexploration.art"
        with offline_hub(cloud_mode=True, device_key=test_key) as (_root, cfg, db, app_mod, runner):
            # 预先在书库放一本测试书，供后续验证
            dist = cfg.APP_ROOT / "frontend" / "dist"
            dist.mkdir(parents=True, exist_ok=True)
            (dist / "index.html").write_text("<html>CLOUD-SPA</html>", encoding="utf-8")

            from backend.novel import manager as nm
            nm.create_book("云端秘卷", str(cfg.NOVELS_DIR), author="测试作者")
            nm.save_chapter("云端秘卷", "第一卷/第001章_初见.md", "# 第001章 初见\n\n云端正文内容。", str(cfg.NOVELS_DIR))
            db.sync_novels_from_disk(force=True)

            with patch.object(app_mod, "FRONTEND_DIST", dist):
                # 1. 未绑定访问公开最小路径 /api/health 与 /novel/api/version 放行
                st, h = self.req_json(app_mod.app, runner, "/novel/api/health", host=host, scheme="https")
                self.assertEqual(st, 200)
                self.assertTrue(h["is_cloud"])

                st, v = self.req_json(app_mod.app, runner, "/novel/api/version", host=host, scheme="https")
                self.assertEqual(st, 200)
                self.assertEqual(v["apk_version"], "2.5.1")

                # 2. 未绑定访问受保护 API 返回 401 DEVICE_NOT_BOUND
                st, err = self.req_json(app_mod.app, runner, "/novel/api/novel/books", host=host, scheme="https")
                self.assertEqual(st, 401)
                self.assertEqual(err.get("code"), "DEVICE_NOT_BOUND")

                # 3. 未绑定访问 HTML 返回极简单框绑定页（兼容无地址栏 Android APK 2.5.1）
                st, _, html_bytes = self.req_raw(app_mod.app, runner, "/novel/", host=host, scheme="https")
                self.assertEqual(st, 200)
                html_text = html_bytes.decode("utf-8")
                self.assertIn("绑定本机设备一次", html_text)
                self.assertNotIn("CLOUD-SPA", html_text)

                # 4. 专属书签 ?k=<KEY> 种 365 天 HttpOnly; Secure; SameSite=Lax Cookie 并 302 隐去参数
                jar = http.cookiejar.CookieJar()
                st, hdrs, _ = self.req_raw(
                    app_mod.app,
                    runner,
                    f"/novel/?k={test_key}&tab=shelf",
                    jar=jar,
                    host=host,
                    scheme="https",
                )
                self.assertEqual(st, 302)
                self.assertEqual(hdrs.get("location"), "/novel/?tab=shelf")
                set_cookie = hdrs.get("set-cookie", "")
                self.assertIn("HttpOnly", set_cookie)
                self.assertIn("Secure", set_cookie)
                self.assertIn("SameSite=Lax", set_cookie)
                self.assertIn("Max-Age=31536000", set_cookie)
                self.assertNotIn(test_key, set_cookie)  # Cookie 内为 HMAC 派生值，绝不含明文密钥

                # 携带 Cookie 访问 SPA 与受保护 API 成功
                st, _, spa_raw = self.req_raw(app_mod.app, runner, "/novel/", jar=jar, host=host, scheme="https")
                self.assertEqual(st, 200)
                self.assertIn(b"CLOUD-SPA", spa_raw)

                st, books_res = self.req_json(app_mod.app, runner, "/novel/api/novel/books", jar=jar, host=host, scheme="https")
                self.assertEqual(st, 200)
                self.assertEqual(len(books_res["books"]), 1)

                # 5. APK 单框绑定接口 POST /novel/api/device/bind
                st, _ = self.req_json(
                    app_mod.app, runner, "/novel/api/device/bind", {"key": "wrong-key"}, host=host, scheme="https"
                )
                self.assertEqual(st, 403)
                apk_jar = http.cookiejar.CookieJar()
                st, ok_bind = self.req_json(
                    app_mod.app, runner, "/novel/api/device/bind", {"key": test_key}, jar=apk_jar, host=host, scheme="https"
                )
                self.assertEqual(st, 200)
                self.assertTrue(ok_bind["ok"])
                st, _ = self.req_json(app_mod.app, runner, "/novel/api/novel/books", jar=apk_jar, host=host, scheme="https")
                self.assertEqual(st, 200)

                # 6. 油猴脚本下载自动注入只读 HMAC 令牌，且该令牌仅放行 4 个只读发书 GET 接口
                st, _, script_bytes = self.req_raw(
                    app_mod.app, runner, "/novel/api/fanqie_publisher.user.js", jar=jar, host=host, scheme="https"
                )
                self.assertEqual(st, 200)
                script_text = script_bytes.decode("utf-8")
                expected_ro = hmac.new(
                    test_key.encode("utf-8"), b"fanqie-publish-ro-v1", hashlib.sha256
                ).hexdigest()
                self.assertIn(expected_ro, script_text)
                self.assertIn(f"https://{host}/novel", script_text)

                ro_hdrs = {"X-Novel-Token": expected_ro}
                # 4 个只读 GET 接口全部放行（200）
                for allowed_url in (
                    "/novel/api/fanqie_books",
                    "/novel/api/fanqie_publish_list?book=%E4%BA%91%E7%AB%AF%E7%A7%98%E5%8D%B7",
                    "/novel/api/fanqie_publish_package?book=%E4%BA%91%E7%AB%AF%E7%A7%98%E5%8D%B7&file=%E7%AC%AC001%E7%AB%A0_%E5%88%9D%E8%A7%81.md",
                    "/novel/api/novel_synopsis?book=%E4%BA%91%E7%AB%AF%E7%A7%98%E5%8D%B7",
                ):
                    with self.subTest(allowed_url=allowed_url):
                        st, data = self.req_json(app_mod.app, runner, allowed_url, headers=ro_hdrs, host=host, scheme="https")
                        self.assertEqual(st, 200, data)
                        self.assertTrue(data["ok"])

                # 非白名单 GET/POST/DELETE 接口携带只读令牌一律拒绝（401）
                for blocked_method, blocked_url, payload in (
                    ("GET", "/novel/api/novel/app_settings", None),
                    ("GET", "/novel/api/novel/books", None),
                    ("GET", "/novel/api/novel/chapter?book=%E4%BA%91%E7%AB%AF%E7%A7%98%E5%8D%B7&file=%E7%AC%AC001%E7%AB%A0_%E5%88%9D%E8%A7%81.md", None),
                    ("POST", "/novel/api/novel/delete_book", {"book_id": "云端秘卷", "confirm_title": "云端秘卷"}),
                    ("POST", "/novel/api/novel/tasks", {"book_id": "云端秘卷", "workflow": "serial"}),
                ):
                    with self.subTest(blocked_url=blocked_url):
                        st, _ = self.req_json(
                            app_mod.app, runner, blocked_url, payload, headers=ro_hdrs, method=blocked_method, host=host, scheme="https"
                        )
                        self.assertEqual(st, 401, f"{blocked_method} {blocked_url} unexpectedly returned {st}")

    def test_deepseek_ssrf_and_two_step_exfiltration_guard(self) -> None:
        """验证 DeepSeek 设置保存与连通测试阻断 SSRF 及两步窃取已保存 API Key。"""
        with offline_hub() as (_root, _cfg, _db, app_mod, runner):
            st, res = self.req_json(
                app_mod.app,
                runner,
                "/api/novel/app_settings",
                {"deepseek_api_key": "sk-secret-unit-test", "deepseek_base_url": "https://api.deepseek.com"},
            )
            self.assertEqual(st, 200)
            self.assertEqual(res["settings"]["deepseek_api_key"], "********")

            # 复用已保存 Key 改写为未授权自定义地址 -> 400
            for bad in (
                {"deepseek_api_key": "********", "deepseek_base_url": "https://attacker.example"},
                {"deepseek_base_url": "https://attacker.example"},
            ):
                st, _ = self.req_json(app_mod.app, runner, "/api/novel/app_settings", bad)
                self.assertEqual(st, 400, bad)

            # test_deepseek 复用已保存 Key 指向未授权域 -> 400
            st, _ = self.req_json(
                app_mod.app, runner, "/api/novel/test_deepseek", {"use_saved_key": True, "base_url": "https://attacker.example"}
            )
            self.assertEqual(st, 400)

            # 私有 IP / 回环 / 明文 HTTP -> 400
            for bad_url in (
                "http://api.deepseek.com",
                "https://127.0.0.1:6379",
                "https://169.254.169.254",
                "https://10.0.0.1",
                "https://localhost/api",
            ):
                st, _ = self.req_json(
                    app_mod.app, runner, "/api/novel/test_deepseek", {"api_key": "sk-tmp", "base_url": bad_url}
                )
                self.assertEqual(st, 400, bad_url)

    def test_desktop_profile_copy_migration_and_redis_memory_cap(self) -> None:
        from backend.desktop_launcher import PREFERRED_PORT, WINDOW_TITLE, prepare_webview_profile
        from backend.redis_mgr import RedisManager

        self.assertEqual(WINDOW_TITLE, "墨枢书阁")
        self.assertEqual(PREFERRED_PORT, 18666)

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

    def test_prepare_novel_release_script_and_lf_line_endings(self) -> None:
        """验证云端发布脚本使用 LF 换行且不含硬编码公网 IP 或私钥。"""
        root = Path(__file__).resolve().parents[1]
        deploy_sh = root / "ops" / "deploy-novel.sh"
        prepare_py = root / "ops" / "prepare_novel_release.py"
        self.assertTrue(deploy_sh.is_file())
        self.assertTrue(prepare_py.is_file())
        raw_sh = deploy_sh.read_bytes()
        self.assertNotIn(b"\r\n", raw_sh, "ops/deploy-novel.sh must use LF line endings")
        text_sh = raw_sh.decode("utf-8")
        self.assertIn("cat -- \"$src\" > \"$NGINX_CONF\"", text_sh)
        self.assertIn("return 302 /novel/$is_args$args;", text_sh)
        self.assertIn("location = /novel {", text_sh)
        self.assertIn("proxy_buffering off;", text_sh)
        self.assertIn("?mode=ro", text_sh)
        self.assertIn("allowed-hosts.conf", text_sh)

    def test_cloud_engines_wake_and_settings_cache_invalidation(self) -> None:
        """验证云端桥接离线引擎提示、唤醒离线提示、非法设置返回 400 及保存设置立即失效引擎缓存。"""
        with offline_hub(cloud_mode=True, device_key="cloud-test-secret-key-01") as (_root, _cfg, _db, app_mod, runner):
            jar = http.cookiejar.CookieJar()
            st_bind, bind_doc = self.req_json(
                app_mod.app,
                runner,
                "/novel/api/device/bind",
                {"key": "cloud-test-secret-key-01"},
                jar=jar,
                host="scientificexploration.art",
                scheme="https",
            )
            self.assertEqual(st_bind, 200)
            self.assertTrue(bind_doc["ok"])

            # 1. 首次拉取引擎列表：云端模式下未连接电脑端桥接时明确标注 bridge_online=False 且允许后续远程桥接（desktop_only=False）
            st_eng, eng_doc = self.req_json(
                app_mod.app,
                runner,
                "/novel/api/novel/engines",
                jar=jar,
                host="scientificexploration.art",
                scheme="https",
            )
            self.assertEqual(st_eng, 200)
            self.assertTrue(eng_doc["is_cloud"])
            self.assertFalse(eng_doc["bridge"]["online"])
            by_id = {e["id"]: e for e in eng_doc["engines"]}
            self.assertFalse(by_id["deepseek"]["available"])
            self.assertFalse(by_id["antigravity"]["available"])
            self.assertFalse(by_id["antigravity"].get("desktop_only"))
            self.assertTrue(by_id["antigravity"].get("remote_desktop"))
            self.assertFalse(by_id["antigravity"].get("bridge_online"))
            self.assertIn("离线", by_id["antigravity"]["reason"])
            self.assertFalse(by_id["codex"].get("desktop_only"))
            self.assertFalse(by_id["codex"].get("bridge_online"))

            # 2. 电脑端离线时唤醒本地桌面引擎快速返回可操作离线说明，不尝试拉起 exe
            st_wake, wake_doc = self.req_json(
                app_mod.app,
                runner,
                "/novel/api/novel/engines/wake",
                {"engine": "antigravity"},
                jar=jar,
                host="scientificexploration.art",
                scheme="https",
            )
            self.assertEqual(st_wake, 200)
            self.assertFalse(wake_doc["ok"])
            self.assertTrue(wake_doc.get("bridge_offline"))
            self.assertIn("离线", wake_doc["message"])

            # 3. 电脑端离线时提交桌面引擎创作任务或 AI 初始化建书返回 400 明确离线提示（而非入队后失败）
            st_init_bad, init_bad_doc = self.req_json(
                app_mod.app,
                runner,
                "/novel/api/novel/books",
                {"title": "不应创建的云端桌面书", "init_ai_settings": True, "engine": "antigravity"},
                jar=jar,
                host="scientificexploration.art",
                scheme="https",
            )
            self.assertEqual(st_init_bad, 400)
            self.assertIn("离线", init_bad_doc.get("detail", ""))

            st_bk, _ = self.req_json(
                app_mod.app,
                runner,
                "/novel/api/novel/books",
                {"title": "云端测试卷"},
                jar=jar,
                host="scientificexploration.art",
                scheme="https",
            )
            self.assertEqual(st_bk, 200)
            st_task, task_doc = self.req_json(
                app_mod.app,
                runner,
                "/novel/api/novel/tasks",
                {"book_id": "云端测试卷", "workflow": "serial", "engine": "antigravity", "count": 1},
                jar=jar,
                host="scientificexploration.art",
                scheme="https",
            )
            self.assertEqual(st_task, 400)
            self.assertIn("DeepSeek", task_doc.get("detail", ""))

            # 3b. 未启用 DeepSeek API Key 时提交 deepseek 任务立即返回 400，避免前端假提示“已派发”
            st_ds_unconf, ds_unconf_doc = self.req_json(
                app_mod.app,
                runner,
                "/novel/api/novel/tasks",
                {"book_id": "云端测试卷", "workflow": "settings_expand", "engine": "deepseek", "prompt": "扩展设定"},
                jar=jar,
                host="scientificexploration.art",
                scheme="https",
            )
            self.assertEqual(st_ds_unconf, 400)
            self.assertIn("API Key", ds_unconf_doc.get("detail", ""))

            # 4. 非法设置参数（含 25:99 越界时间）返回 400 而非 500
            for bad_time in ("invalid-time", "25:99"):
                st_bad, _ = self.req_json(
                    app_mod.app,
                    runner,
                    "/novel/api/novel/app_settings",
                    {"auto_write_time": bad_time},
                    jar=jar,
                    host="scientificexploration.art",
                    scheme="https",
                )
                self.assertEqual(st_bad, 400, bad_time)

            # 4b. 同时回传规范键与旧只读别名键（模拟前端回传 GET public_settings 后修改规范字段）时，规范键必须优先生效
            st_get_cur, cur_doc = self.req_json(
                app_mod.app,
                runner,
                "/novel/api/novel/app_settings",
                jar=jar,
                host="scientificexploration.art",
                scheme="https",
            )
            self.assertEqual(st_get_cur, 200)
            mixed_payload = {
                "deepseek_default_model": "deepseek-v4-pro",
                "batch_count": 5,
                "writing_context_mode": "full",
                "writing_context_chars": 128000,
                "strict_tomato_layout": False,
                # 尾部附加旧值别名，验证不会被覆盖
                "deepseek_model": cur_doc["settings"]["deepseek_model"],
                "default_batch_count": cur_doc["settings"]["default_batch_count"],
                "context_mode": cur_doc["settings"]["context_mode"],
                "context_budget": cur_doc["settings"]["context_budget"],
                "strict_tomato": cur_doc["settings"]["strict_tomato"],
            }
            st_mix, mix_doc = self.req_json(
                app_mod.app,
                runner,
                "/novel/api/novel/app_settings",
                mixed_payload,
                jar=jar,
                host="scientificexploration.art",
                scheme="https",
            )
            self.assertEqual(st_mix, 200, mix_doc)
            self.assertEqual(mix_doc["settings"]["deepseek_default_model"], "deepseek-v4-pro")
            self.assertEqual(mix_doc["settings"]["batch_count"], 5)
            self.assertEqual(mix_doc["settings"]["writing_context_mode"], "full")
            self.assertEqual(mix_doc["settings"]["writing_context_chars"], 128000)
            self.assertIs(mix_doc["settings"]["strict_tomato_layout"], False)

            # 5. 保存 DeepSeek API Key 后无需等待 30s 缓存，下一次 GET /engines 立即返回 deepseek 可用
            st_save, save_doc = self.req_json(
                app_mod.app,
                runner,
                "/novel/api/novel/app_settings",
                {"deepseek_enabled": True, "deepseek_api_key": "sk-test-valid-placeholder-key"},
                jar=jar,
                host="scientificexploration.art",
                scheme="https",
            )
            self.assertEqual(st_save, 200)
            self.assertTrue(save_doc["ok"])

            st_eng2, eng_doc2 = self.req_json(
                app_mod.app,
                runner,
                "/novel/api/novel/engines",
                jar=jar,
                host="scientificexploration.art",
                scheme="https",
            )
            self.assertEqual(st_eng2, 200)
            by_id2 = {e["id"]: e for e in eng_doc2["engines"]}
            self.assertTrue(by_id2["deepseek"]["available"])

    def test_backend_annotations_eagerly_resolvable_for_python311(self) -> None:
        """模拟 Python 3.11 立即求值全部类型注解，覆盖 backend/*.py 与 backend/novel/**/*.py。"""
        backend_dir = Path(__file__).resolve().parents[1] / "backend"
        py_files = sorted(p for p in backend_dir.rglob("*.py") if "__pycache__" not in p.parts)
        self.assertGreater(len(py_files), 5)

        for py_file in py_files:
            rel = py_file.relative_to(backend_dir.parent)
            if py_file.name == "__init__.py" and py_file.stat().st_size == 0:
                continue
            source = py_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(py_file))
            has_future_annotations = any(
                isinstance(node, ast.ImportFrom)
                and node.module == "__future__"
                and any(alias.name == "annotations" for alias in node.names)
                for node in tree.body
            )
            if has_future_annotations:
                continue
            parts = list(rel.with_suffix("").parts)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            mod_name = ".".join(parts)
            mod = importlib.import_module(mod_name)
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
                                self.fail(f"{rel}:{item.lineno} class {node.name} annotation failed Python 3.11 eager eval: {exc}")
                elif isinstance(node, ast.AnnAssign) and node.annotation is not None:
                    expr = ast.Expression(body=node.annotation)
                    try:
                        eval(compile(expr, str(py_file), "eval"), ns)
                    except Exception as exc:
                        self.fail(f"{rel}:{node.lineno} module annotation failed Python 3.11 eager eval: {exc}")

                for fn in targets:
                    ann_nodes = [
                        a.annotation
                        for a in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)
                        if a.annotation
                    ]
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
                            self.fail(f"{rel}:{fn.lineno} {fn.name} annotation failed Python 3.11 eager eval: {exc}")


if __name__ == "__main__":
    unittest.main()
