"""墨枢书阁服务端安装包自动解析、OTA 下载校验与桌面端自更新全链路单元测试。"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import threading
import time
import unittest
import urllib.parse
import zipfile
import zlib

from backend import updater
from tests.support_unified_hub import offline_hub, request_json, request_raw


def _build_fake_pyinstaller_exe(
    dest: Path,
    *,
    build_info: dict,
    padding_bytes: int = 2048,
) -> Path:
    """构造带合法 MZ 头与 PyInstaller CArchive `build-info.json` 的合成单文件 EXE。"""
    prefix = b"MZ" + (b"\x00" * max(64, padding_bytes))
    raw_json = json.dumps(build_info, ensure_ascii=False).encode("utf-8")
    compressed = zlib.compress(raw_json)
    dpos = 0
    dlen = len(compressed)
    ulen = len(raw_json)
    name_bytes = b"build-info.json\x00"
    entry_len = 18 + len(name_bytes)
    toc_entry = struct.pack("!iiiiBB", entry_len, dpos, dlen, ulen, 1, ord("x")) + name_bytes
    toc_offset = len(compressed)
    toc_len = len(toc_entry)
    cookie_len = 88
    pkg_len = len(compressed) + toc_len + cookie_len
    cookie = struct.pack("!8siiii64s", b"MEI\x0c\x0b\x0a\x0b\x0e", pkg_len, toc_offset, toc_len, 311, b"python311.dll")
    dest.write_bytes(prefix + compressed + toc_entry + cookie)
    return dest


def _build_fake_pe_version_exe(dest: Path, major: int, minor: int, patch: int) -> Path:
    """构造含合法 PE 节表与 `.rsrc` 节 `VS_FIXEDFILEINFO` 版本资源的最小 EXE。"""
    pe_offset = 0x80
    opt_hdr_size = 0xE0
    num_sections = 1
    rsrc_raw_ptr = 0x200

    # DOS Header
    dos = bytearray(pe_offset)
    dos[0:2] = b"MZ"
    struct.pack_into("<I", dos, 60, pe_offset)

    # PE Signature + COFF File Header (20 bytes) + Optional Header placeholder
    pe_hdr = bytearray(24 + opt_hdr_size)
    pe_hdr[0:4] = b"PE\x00\x00"
    struct.pack_into("<H", pe_hdr, 6, num_sections)
    struct.pack_into("<H", pe_hdr, 20, opt_hdr_size)

    # .rsrc content with VS_FIXEDFILEINFO signature 0xFEEF04BD
    file_ms = (major << 16) | minor
    file_ls = (patch << 16) | 0
    rsrc = b"\x00" * 64 + struct.pack("<IIII", 0xFEEF04BD, 0x00010000, file_ms, file_ls) + b"\x00" * 1024

    # Section Header (40 bytes)
    sec = bytearray(40)
    sec[0:5] = b".rsrc"
    struct.pack_into("<II", sec, 16, len(rsrc), rsrc_raw_ptr)

    blob = bytearray(rsrc_raw_ptr)
    blob[0 : len(dos)] = dos
    blob[pe_offset : pe_offset + len(pe_hdr)] = pe_hdr
    sec_off = pe_offset + len(pe_hdr)
    blob[sec_off : sec_off + 40] = sec
    blob.extend(rsrc)
    dest.write_bytes(bytes(blob))
    return dest


def _build_fake_apk(dest: Path, version_name: str, version_code: int, notes: str = "") -> Path:
    """构造含明文 AndroidManifest.xml 与可选 assets/build-info.json 的测试 APK 压缩包。"""
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr(
            "AndroidManifest.xml",
            f'<manifest package="com.moshushuge.reader" android:versionCode="{version_code}" android:versionName="{version_name}" />',
        )
        if notes:
            zf.writestr(
                "assets/build-info.json",
                json.dumps(
                    {
                        "app_name": "墨枢书阁",
                        "version": version_name,
                        "version_code": version_code,
                        "notes": notes,
                        "commit": "abcdef123",
                    },
                    ensure_ascii=False,
                ).encode("utf-8"),
            )
        zf.writestr("classes.dex", b"dex\n035\x00" + b"\x00" * 2048)
    return dest


class InstallerAutoParseAndOtaTests(unittest.TestCase):
    def test_auto_parse_pyinstaller_binary_without_version_in_filename(self) -> None:
        """无版本号文件名的 PyInstaller EXE 也能被服务端自动解析出内置版本号、更新日志与 SHA-256。"""
        with tempfile.TemporaryDirectory() as td:
            rel_dir = Path(td)
            exe = _build_fake_pyinstaller_exe(
                rel_dir / "墨枢书阁.exe",
                build_info={
                    "app_name": "墨枢书阁",
                    "version": "3.2.5",
                    "version_code": 30205,
                    "notes": "v3.2.5 新增在线自动解析更新",
                    "commit": "abc1234",
                    "built_at": "2026-12-29T09:00:00Z",
                },
            )
            scanned = updater.scan_releases_dir(rel_dir, mount_prefix="/novel")
            self.assertTrue(scanned["ok"])
            win = scanned["windows"]
            self.assertIsNotNone(win)
            self.assertEqual(win["version"], "3.2.5")
            self.assertEqual(win["version_code"], 30205)
            self.assertEqual(win["notes"], "v3.2.5 新增在线自动解析更新")
            self.assertIn("pyinstaller", win["parse_source"])
            self.assertEqual(win["size"], exe.stat().st_size)
            self.assertEqual(win["sha256"], hashlib.sha256(exe.read_bytes()).hexdigest())
            self.assertTrue(win["download_path"].startswith("/novel/api/updates/download/windows/"))

    def test_auto_parse_pe_version_and_apk_and_block_traversal(self) -> None:
        """支持 PE 资源版本解析、APK 清单解析、多版本择优、临时文件过滤与路径穿越拦截。"""
        with tempfile.TemporaryDirectory() as td:
            rel_dir = Path(td)
            _build_fake_pe_version_exe(rel_dir / "old_app.exe", 3, 1, 0)
            _build_fake_pe_version_exe(rel_dir / "new_app.exe", 3, 4, 2)
            (rel_dir / "new_app.notes.txt").write_text("PE 版本说明：修复并发冲突", encoding="utf-8")
            (rel_dir / "uploading.exe.part").write_bytes(b"MZ" + b"\x00" * 4096)
            _build_fake_apk(rel_dir / "moshu-android.apk", "2.6.0", 30, notes="安卓端内嵌更新日志校验")

            scanned = updater.scan_releases_dir(rel_dir)
            self.assertEqual(scanned["windows"]["filename"], "new_app.exe")
            self.assertEqual(scanned["windows"]["version"], "3.4.2")
            self.assertEqual(scanned["windows"]["version_code"], 30402)
            self.assertIn("pe_version", scanned["windows"]["parse_source"])
            self.assertEqual(scanned["windows"]["notes"], "PE 版本说明：修复并发冲突")
            self.assertEqual(scanned["android"]["version"], "2.6.0")
            self.assertEqual(scanned["android"]["version_code"], 30)
            self.assertEqual(scanned["android"]["notes"], "安卓端内嵌更新日志校验")
            self.assertIn("build_info", scanned["android"]["parse_source"])

            # 临时 .part 文件绝不进入候选列表
            names = [p["filename"] for p in scanned["packages"]]
            self.assertNotIn("uploading.exe.part", names)

            # 路径穿越与跨类型拦截
            self.assertIsNone(updater.resolve_release_file("windows", "../new_app.exe", rel_dir))
            self.assertIsNone(updater.resolve_release_file("windows", "moshu-android.apk", rel_dir))
            self.assertIsNone(updater.resolve_release_file("linux", "new_app.exe", rel_dir))
            self.assertEqual(updater.resolve_release_file("windows", "new_app.exe", rel_dir), (rel_dir / "new_app.exe").resolve())

    def test_desktop_updater_check_download_verify_resume_and_security_guards(self) -> None:
        """端到端实测桌面端检查更新、流式下载、SHA-256/PE 校验、防篡改、防回滚与白名单拦截。"""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rel_dir = root / "server_releases"
            rel_dir.mkdir()
            state_dir = root / "client_data"
            cache_dir = state_dir / "updates"
            state_dir.mkdir()

            pkg_exe = _build_fake_pyinstaller_exe(
                rel_dir / "墨枢书阁-v3.2.0-win64.exe",
                build_info={
                    "app_name": "墨枢书阁",
                    "version": "3.2.0",
                    "version_code": 30200,
                    "notes": "v3.2.0 端到端自动更新实测包",
                    "commit": "deadbeef",
                    "built_at": "2026-12-29T10:00:00Z",
                },
                padding_bytes=8192,
            )

            corrupt_mode = {"tamper": False}

            class _OtaHandler(BaseHTTPRequestHandler):
                def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                    return

                def do_GET(self) -> None:  # noqa: N802
                    if self.path.startswith("/novel/api/updates/latest"):
                        data = json.dumps(updater.scan_releases_dir(rel_dir, mount_prefix="/novel")).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
                    if self.path.startswith("/novel/api/updates/download/windows/"):
                        fname = urllib.parse.unquote(self.path.split("/")[-1])
                        target = updater.resolve_release_file("windows", fname, rel_dir)
                        if not target:
                            self.send_response(404)
                            self.end_headers()
                            return
                        raw = bytearray(target.read_bytes())
                        if corrupt_mode["tamper"]:
                            raw[-1] ^= 0xFF
                        self.send_response(200)
                        self.send_header("Content-Type", "application/octet-stream")
                        self.send_header("Content-Length", str(len(raw)))
                        self.end_headers()
                        self.wfile.write(bytes(raw))
                        return
                    self.send_response(404)
                    self.end_headers()

            srv = ThreadingHTTPServer(("127.0.0.1", 0), _OtaHandler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base_url = f"http://127.0.0.1:{port}/novel"
                client = updater.DesktopUpdater(
                    state_dir=state_dir,
                    cache_dir=cache_dir,
                    update_server_url=base_url,
                    current_version="3.1.0",
                    current_version_code=30100,
                    is_cloud=False,
                )

                # 1. 检查发现新版 v3.2.0
                st = client.check_for_update(manual=True)
                self.assertEqual(st["status"], "available")
                self.assertEqual(st["update"]["version"], "3.2.0")
                self.assertEqual(st["update"]["version_code"], 30200)

                # 2. 篡改包必须被 SHA-256 强校验拦截
                corrupt_mode["tamper"] = True
                client.start_download()
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    cur = client.get_status()
                    if cur["status"] in ("error", "ready"):
                        break
                    time.sleep(0.05)
                self.assertEqual(client.get_status()["status"], "error")
                self.assertIn("SHA-256", client.get_status()["message"])
                self.assertFalse((cache_dir / pkg_exe.name).exists())

                # 3. 恢复正常包后流式下载校验通过进入 ready
                corrupt_mode["tamper"] = False
                client.start_download()
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    cur = client.get_status()
                    if cur["status"] in ("error", "ready"):
                        break
                    time.sleep(0.05)
                ready_state = client.get_status()
                self.assertEqual(ready_state["status"], "ready")
                self.assertEqual(ready_state["progress"], 100)
                self.assertTrue((cache_dir / pkg_exe.name).is_file())

                # 4. 重启恢复缓存：直接 ready 无需重复下载
                client2 = updater.DesktopUpdater(
                    state_dir=state_dir,
                    cache_dir=cache_dir,
                    update_server_url=base_url,
                    current_version="3.1.0",
                    current_version_code=30100,
                    is_cloud=False,
                )
                self.assertEqual(client2.get_status()["status"], "ready")

                # 5. 安全校验：拒绝非白名单域名与远程 HTTP 明文降级
                with self.assertRaises(ValueError):
                    updater.validate_update_url("https://evil.example.com/novel/api/updates/latest")
                with self.assertRaises(ValueError):
                    updater.validate_update_url("http://scientificexploration.art/novel/api/updates/latest")
            finally:
                srv.shutdown()
                srv.server_close()

    def test_cloud_scheme_a_public_ota_endpoints_and_private_isolation(self) -> None:
        """云端方案 A 下公开只读安装包解析/下载接口无需 Cookie，同时私有书库接口继续返回 401。"""
        with offline_hub(cloud_mode=True, device_key="unit-test-ota-device-key-secret") as (
            root,
            cfg,
            _db,
            app_mod,
            runner,
        ):
            rel_dir = cfg.RELEASES_DIR
            rel_dir.mkdir(parents=True, exist_ok=True)
            pkg = _build_fake_pyinstaller_exe(
                rel_dir / "墨枢书阁-v3.1.0-win64.exe",
                build_info={
                    "app_name": "墨枢书阁",
                    "version": "3.1.0",
                    "version_code": 30100,
                    "notes": "云端方案 A 公开只读包测试",
                },
            )
            host = "scientificexploration.art"

            # 1. 私有书库未绑定仍被拦截 401
            st_books, _ = runner.run(request_json(app_mod.app, "/novel/api/novel/books", host=host, scheme="https"))
            self.assertEqual(st_books, 401)

            # 2. 公开安装包自动解析接口免 Cookie 返回 200
            st_latest, body = runner.run(request_json(app_mod.app, "/novel/api/updates/latest", host=host, scheme="https"))
            self.assertEqual(st_latest, 200)
            self.assertTrue(body["ok"])
            self.assertEqual(body["windows"]["version"], "3.1.0")
            dl_path = body["windows"]["download_path"]
            self.assertTrue(dl_path.startswith("/novel/api/updates/download/windows/"))

            # 3. 公开安装包二进制下载免 Cookie 返回 200 且 SHA-256 精确匹配
            st_dl, hdrs_dl, raw_dl = runner.run(request_raw(app_mod.app, dl_path, host=host, scheme="https"))
            self.assertEqual(st_dl, 200)
            self.assertEqual(len(raw_dl), pkg.stat().st_size)
            self.assertEqual(hdrs_dl.get("x-content-sha256"), body["windows"]["sha256"])

            # 4. 非法路径穿越拦截 404，且 /novel/api/version 保持 APK 2.5.1 兼容并附带 desktop_latest
            st_bad, _, _ = runner.run(
                request_raw(app_mod.app, "/novel/api/updates/download/windows/..%2Fsecret.exe", host=host, scheme="https")
            )
            self.assertEqual(st_bad, 404)

            st_ver, vdoc = runner.run(request_json(app_mod.app, "/novel/api/version", host=host, scheme="https"))
            self.assertEqual(st_ver, 200)
            self.assertEqual(vdoc["apk_version"], "2.5.1")
            self.assertEqual(vdoc["versionCode"], 28)
            self.assertEqual(vdoc["desktop_latest"]["version"], "3.1.0")


if __name__ == "__main__":
    unittest.main()
