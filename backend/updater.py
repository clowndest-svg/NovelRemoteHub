"""墨枢书阁（MoShu ShuGe）服务端安装包自动解析与桌面端在线更新引擎。

核心能力：
1. 服务端自动解析（零手动维护 manifest.json）：
   将任意新版 `墨枢书阁*.exe`（或 `.apk`）放入服务器发布目录后，按 `(mtime_ns, size)` 增量缓存自动解析：
   - 优先读取 PyInstaller `--onefile` CArchive 内嵌 `build-info.json`（含精确版本号、version_code、更新说明、构建时间）；
   - 次选读取 Windows PE `VS_FIXEDFILEINFO` 资源版本（兼容任意标准 Windows 安装包）或 Android APK 清单；
   - 兜底解析文件名语义版本（如 `墨枢书阁-v3.2.0-win64.exe`）及同目录 `.notes.txt` / `release-notes.txt`；
   - 实时计算并校验文件体积与 SHA-256 摘要，返回最新跨平台版本信息与流式下载路由。
2. 桌面端自动检查、流式下载与安全替换重启：
   - 仅允许受信任 HTTPS 域名（或本地测试回环地址），严禁 HTTPS 降级与路径穿越；
   - 严格单调防回滚（high_water_version_code）、流式下载进度上报、体积上限与 SHA-256 + PE `MZ` 头强校验；
   - 冻结态单文件 EXE 支持一键生成隔离替换脚本：等待当前进程完全退出释放锁 -> 备份旧版 `.bak` -> 原子替换并自动拉起新版。
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Optional
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib

from backend.config import (
    APP_NAME,
    APP_RELEASE_NOTES,
    APP_VERSION,
    APP_VERSION_CODE,
    DATA_DIR,
    IS_CLOUD,
    RELEASES_DIR,
    TMP_DIR,
    UPDATES_CACHE_DIR,
    get_allowed_update_hosts,
    get_update_server_url,
)

# PyInstaller CArchive 魔数签名
_PYI_COOKIE_MAGIC = b"MEI\x0c\x0b\x0a\x0b\x0e"
_VS_FIXEDFILEINFO_SIG = b"\xbd\x04\xef\xfe"

_SEMVER_RE = re.compile(r"(?:^|[^0-9A-Za-z])v?(\d+)\.(\d+)(?:\.(\d+))?(?:$|[^0-9])")
_SAFE_FILENAME_RE = re.compile(r"^[0-9A-Za-z\u4e00-\u9fff._\-() ]{1,160}\.(?:exe|apk)$", re.IGNORECASE)

_MAX_MANIFEST_BYTES = 256 * 1024
_MAX_INSTALLER_BYTES = 350 * 1024 * 1024
_MIN_INSTALLER_BYTES = 1024
_ALLOWED_PLATFORMS = frozenset({"windows", "android"})

# 增量缓存：(abs_path) -> (mtime_ns, size, parsed_dict)
_PARSE_CACHE_LOCK = threading.Lock()
_PARSE_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}


def parse_version_tuple(raw: str) -> tuple[int, int, int]:
    """将语义化版本号解析为 (major, minor, patch) 三元组。"""
    text = (raw or "").strip()
    if text.lower().startswith("v"):
        text = text[1:]
    m = re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?", text)
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def version_to_code(raw: str) -> int:
    """将语义化版本号换算为单调递增整型版本码：major*10000 + minor*100 + patch。"""
    major, minor, patch = parse_version_tuple(raw)
    if major == 0 and minor == 0 and patch == 0:
        return 0
    return major * 10000 + minor * 100 + patch


def sha256_file(path: Path) -> str:
    """分块计算文件小写 64 位 SHA-256。"""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(131072), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def extract_filename_version(filename: str) -> Optional[tuple[str, int]]:
    """从安装包文件名中提取语义化版本号（例如 `墨枢书阁-v3.2.0-win64.exe`）。"""
    stem = Path(filename).stem
    for m in _SEMVER_RE.finditer(stem):
        major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
        # 过滤类似 win64 / x64 之类非版本片段
        if major > 999:
            continue
        ver = f"{major}.{minor}.{patch}"
        return ver, major * 10000 + minor * 100 + patch
    return None


def extract_pyinstaller_build_info(exe_path: Path) -> Optional[dict[str, Any]]:
    """纯标准库解析 PyInstaller `--onefile` CArchive 内嵌的 `build-info.json`。"""
    try:
        file_size = exe_path.stat().st_size
        if file_size < 128:
            return None
        with exe_path.open("rb") as f:
            tail_size = min(file_size, 1024 * 1024)
            f.seek(file_size - tail_size)
            tail = f.read(tail_size)
            magic_rel = tail.rfind(_PYI_COOKIE_MAGIC)
            if magic_rel < 0:
                return None
            cookie_pos = (file_size - tail_size) + magic_rel
            rem = file_size - cookie_pos

            # PyInstaller 4+/5+/6+ 88 字节 Cookie: !8siiii64s（24 字节旧式无 py_libname）
            if rem >= 88:
                magic, pkg_len, toc_offset, toc_len, _pyver = struct.unpack_from("!8siiii", tail, magic_rel)
                cookie_len = 88
            elif rem >= 24:
                magic, pkg_len, toc_offset, toc_len, _pyver = struct.unpack_from("!8siiii", tail, magic_rel)
                cookie_len = 24
            else:
                return None

            if magic != _PYI_COOKIE_MAGIC or pkg_len <= cookie_len or pkg_len > file_size:
                return None
            pkg_start = (cookie_pos + cookie_len) - pkg_len
            if pkg_start < 0 or toc_offset < 0 or toc_len <= 0 or toc_offset + toc_len > pkg_len:
                return None

            f.seek(pkg_start + toc_offset)
            toc_bytes = f.read(toc_len)
            cursor = 0
            while cursor + 18 <= len(toc_bytes):
                entry_len, dpos, dlen, _ulen, cflag, _typecode = struct.unpack_from("!iiiiBB", toc_bytes, cursor)
                if entry_len <= 18 or cursor + entry_len > len(toc_bytes):
                    break
                raw_name = toc_bytes[cursor + 18 : cursor + entry_len].rstrip(b"\x00")
                name = raw_name.decode("utf-8", errors="ignore").replace("\\", "/")
                cursor += entry_len
                if name == "build-info.json" or name.endswith("/build-info.json"):
                    if dpos < 0 or dlen <= 0 or dlen > _MAX_MANIFEST_BYTES or pkg_start + dpos + dlen > file_size:
                        return None
                    f.seek(pkg_start + dpos)
                    raw_data = f.read(dlen)
                    if cflag == 1:
                        raw_data = zlib.decompress(raw_data)
                    parsed = json.loads(raw_data.decode("utf-8-sig"))
                    if isinstance(parsed, dict):
                        return parsed
                    return None
    except Exception:
        return None
    return None


def extract_pe_file_version(exe_path: Path) -> Optional[tuple[str, int]]:
    """纯标准库解析 Windows PE `.rsrc` 节中的 `VS_FIXEDFILEINFO` 文件版本号。"""
    try:
        file_size = exe_path.stat().st_size
        if file_size < 256:
            return None
        with exe_path.open("rb") as f:
            mz = f.read(64)
            if len(mz) < 64 or mz[:2] != b"MZ":
                return None
            pe_offset = struct.unpack_from("<I", mz, 60)[0]
            if pe_offset <= 0 or pe_offset + 24 >= file_size:
                return None
            f.seek(pe_offset)
            pe_hdr = f.read(24)
            if len(pe_hdr) < 24 or pe_hdr[:4] != b"PE\x00\x00":
                return None
            num_sections = struct.unpack_from("<H", pe_hdr, 6)[0]
            opt_hdr_size = struct.unpack_from("<H", pe_hdr, 20)[0]
            sec_table_pos = pe_offset + 24 + opt_hdr_size
            f.seek(sec_table_pos)
            sec_table = f.read(num_sections * 40)

            rsrc_blobs: list[bytes] = []
            for idx in range(num_sections):
                off = idx * 40
                if off + 40 > len(sec_table):
                    break
                sec_name = sec_table[off : off + 8].rstrip(b"\x00")
                raw_size, raw_ptr = struct.unpack_from("<II", sec_table, off + 16)
                if sec_name == b".rsrc" and raw_ptr > 0 and raw_size > 0:
                    read_len = min(raw_size, 4 * 1024 * 1024)
                    if raw_ptr + read_len <= file_size:
                        f.seek(raw_ptr)
                        rsrc_blobs.append(f.read(read_len))
                    break

            for blob in rsrc_blobs:
                pos = blob.find(_VS_FIXEDFILEINFO_SIG)
                if pos >= 0 and pos + 20 <= len(blob):
                    _sig, _struc_ver, file_ms, file_ls = struct.unpack_from("<IIII", blob, pos)
                    major = (file_ms >> 16) & 0xFFFF
                    minor = file_ms & 0xFFFF
                    patch = (file_ls >> 16) & 0xFFFF
                    if major > 0 or minor > 0 or patch > 0:
                        ver = f"{major}.{minor}.{patch}"
                        return ver, major * 10000 + minor * 100 + patch
    except Exception:
        return None
    return None


def _parse_axml_manifest(raw: bytes) -> Optional[dict[str, Any]]:
    """纯标准库最小解析 Android 二进制 AndroidManifest.xml（提取 versionCode 与 versionName）。"""
    if len(raw) < 16:
        return None
    res_type, hdr_size, _total_size = struct.unpack_from("<HHI", raw, 0)
    if res_type != 0x0003:  # RES_XML_TYPE
        return None

    strings: list[str] = []
    pos = hdr_size
    while pos + 8 <= len(raw):
        ctype, chdr_size, csize = struct.unpack_from("<HHI", raw, pos)
        if csize < 8 or pos + csize > len(raw):
            break
        if ctype == 0x0001:  # RES_STRING_POOL_TYPE
            string_count, _style_count, flags, strings_start, _styles_start = struct.unpack_from("<IIIII", raw, pos + 8)
            is_utf8 = bool(flags & (1 << 8))
            offsets_pos = pos + chdr_size
            data_base = pos + strings_start
            for i in range(string_count):
                if offsets_pos + i * 4 + 4 > pos + csize:
                    break
                soff = struct.unpack_from("<I", raw, offsets_pos + i * 4)[0]
                sp = data_base + soff
                if sp >= pos + csize:
                    strings.append("")
                    continue
                if is_utf8:
                    # 跳过 UTF-16 长度与 UTF-8 字节长度（各 1~2 字节 varint）
                    if sp < len(raw) and (raw[sp] & 0x80):
                        sp += 2
                    else:
                        sp += 1
                    if sp < len(raw) and (raw[sp] & 0x80):
                        blen = ((raw[sp] & 0x7F) << 8) | raw[sp + 1]
                        sp += 2
                    elif sp < len(raw):
                        blen = raw[sp]
                        sp += 1
                    else:
                        blen = 0
                    strings.append(raw[sp : sp + blen].decode("utf-8", errors="ignore"))
                else:
                    if sp + 2 > len(raw):
                        strings.append("")
                        continue
                    clen = struct.unpack_from("<H", raw, sp)[0]
                    sp += 2
                    if clen & 0x8000 and sp + 2 <= len(raw):
                        clen = ((clen & 0x7FFF) << 16) | struct.unpack_from("<H", raw, sp)[0]
                        sp += 2
                    strings.append(raw[sp : sp + clen * 2].decode("utf-16le", errors="ignore"))
        elif ctype == 0x0102:  # RES_XML_START_ELEMENT_TYPE
            if pos + 36 > len(raw):
                break
            _ns, name_idx, _attr_start, attr_size, attr_count = struct.unpack_from("<iiHHH", raw, pos + 16)
            elem_name = strings[name_idx] if 0 <= name_idx < len(strings) else ""
            if elem_name == "manifest":
                version_code = 0
                version_name = ""
                attr_base = pos + 36
                step = max(20, attr_size)
                for idx in range(attr_count):
                    ap = attr_base + idx * step
                    if ap + 20 > pos + csize:
                        break
                    _ans, aname_idx, raw_val_idx, _vsize, _zero, vtype, vdata = struct.unpack_from("<iiiHBBI", raw, ap)
                    aname = strings[aname_idx] if 0 <= aname_idx < len(strings) else ""
                    if aname == "versionCode" and vtype in (0x10, 0x11):
                        version_code = int(vdata)
                    elif aname == "versionName":
                        if raw_val_idx >= 0 and raw_val_idx < len(strings):
                            version_name = strings[raw_val_idx]
                        elif vtype == 0x03 and 0 <= vdata < len(strings):
                            version_name = strings[vdata]
                if version_code > 0 or version_name:
                    return {"version_code": version_code, "version": version_name}
        pos += csize
    return None


def extract_apk_manifest_info(apk_path: Path) -> Optional[dict[str, Any]]:
    """从 APK 归档读取 AndroidManifest.xml（二进制 AXML / 明文 XML）及可选内嵌 assets/build-info.json。"""
    try:
        with zipfile.ZipFile(apk_path, "r") as zf:
            names = set(zf.namelist())
            info: dict[str, Any] = {}
            if "assets/build-info.json" in names:
                try:
                    raw_bi = zf.read("assets/build-info.json")
                    if len(raw_bi) <= _MAX_MANIFEST_BYTES:
                        bi = json.loads(raw_bi.decode("utf-8-sig"))
                        if isinstance(bi, dict):
                            info["build_info"] = bi
                except Exception:
                    pass
            if "AndroidManifest.xml" in names:
                raw = zf.read("AndroidManifest.xml")
                parsed = _parse_axml_manifest(raw)
                if parsed:
                    info.update(parsed)
                else:
                    text = raw.decode("utf-8", errors="ignore")
                    vc_m = re.search(r'versionCode="(\d+)"', text)
                    vn_m = re.search(r'versionName="([^"]+)"', text)
                    if vc_m or vn_m:
                        info["version_code"] = int(vc_m.group(1)) if vc_m else 0
                        info["version"] = vn_m.group(1).strip() if vn_m else ""
            return info if info else None
    except Exception:
        return None


def _read_companion_notes(file_path: Path) -> str:
    """读取安装包旁挂的更新说明（`<stem>.notes.txt` 或目录内 `release-notes.txt`）。"""
    candidates = [
        file_path.with_suffix(".notes.txt"),
        file_path.parent / f"{file_path.stem}.notes.txt",
        file_path.parent / "release-notes.txt",
    ]
    for c in candidates:
        if c.is_file():
            try:
                text = c.read_text(encoding="utf-8", errors="ignore").strip()
                if text:
                    return text[:2000]
            except OSError:
                continue
    return ""


def inspect_installer_file(file_path: Path, platform: str) -> dict[str, Any]:
    """自动解析单个安装包文件并按 `(mtime_ns, size)` 增量缓存，避免重复哈希。"""
    resolved = file_path.resolve()
    st = resolved.stat()
    cache_key = str(resolved)
    with _PARSE_CACHE_LOCK:
        cached = _PARSE_CACHE.get(cache_key)
        if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return dict(cached[2])

    sources: list[str] = []
    version = ""
    version_code = 0
    notes = ""
    commit = ""
    built_at = ""

    if platform == "windows":
        pyi_info = extract_pyinstaller_build_info(resolved)
        if pyi_info:
            sources.append("pyinstaller")
            version = str(pyi_info.get("version") or "").strip()
            try:
                version_code = int(pyi_info.get("version_code") or 0)
            except (TypeError, ValueError):
                version_code = 0
            notes = str(pyi_info.get("notes") or "").strip()
            commit = str(pyi_info.get("commit") or "").strip()
            built_at = str(pyi_info.get("built_at") or "").strip()

        pe_ver = extract_pe_file_version(resolved)
        if pe_ver:
            sources.append("pe_version")
            if not version:
                version, version_code = pe_ver
            elif version_code <= 0:
                version_code = pe_ver[1]

        fn_ver = extract_filename_version(resolved.name)
        if fn_ver:
            sources.append("filename")
            if not version or fn_ver[1] > max(version_code, version_to_code(version)):
                version, version_code = fn_ver
    elif platform == "android":
        apk_info = extract_apk_manifest_info(resolved)
        if apk_info:
            if apk_info.get("version") or apk_info.get("version_code"):
                sources.append("apk_manifest")
                version = str(apk_info.get("version") or "").strip()
                version_code = int(apk_info.get("version_code") or 0)
            bi = apk_info.get("build_info")
            if isinstance(bi, dict):
                sources.append("build_info")
                if not version:
                    version = str(bi.get("version") or "").strip()
                if version_code <= 0:
                    try:
                        version_code = int(bi.get("version_code") or 0)
                    except (TypeError, ValueError):
                        version_code = 0
                notes = str(bi.get("notes") or "").strip()
                commit = str(bi.get("commit") or "").strip()
                built_at = str(bi.get("built_at") or "").strip()
        fn_ver = extract_filename_version(resolved.name)
        if fn_ver:
            sources.append("filename")
            if not version:
                version = fn_ver[0]
            if version_code <= 0:
                version_code = fn_ver[1]

    if version and version_code <= 0:
        version_code = version_to_code(version)

    companion_notes = _read_companion_notes(resolved)
    if companion_notes:
        notes = companion_notes

    digest = sha256_file(resolved)
    if not version:
        version = "0.0.0"
        sources.append("fallback")

    info: dict[str, Any] = {
        "platform": platform,
        "filename": resolved.name,
        "version": version,
        "version_code": int(version_code),
        "size": int(st.st_size),
        "sha256": digest,
        "notes": notes or f"{APP_NAME} v{version} 最新安装包（服务器自动解析校验通过）。",
        "commit": commit,
        "built_at": built_at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_mtime)),
        "mtime": float(st.st_mtime),
        "mtime_ns": int(st.st_mtime_ns),
        "parse_source": "+".join(sources) if sources else "unknown",
    }

    with _PARSE_CACHE_LOCK:
        _PARSE_CACHE[cache_key] = (st.st_mtime_ns, st.st_size, dict(info))
    return info


def _collect_release_candidates(releases_dir: Path) -> list[tuple[str, Path]]:
    """收集发布根目录及 windows/android 子目录下的合法安装包（跳过临时文件与异常体积）。"""
    if not releases_dir.is_dir():
        return []
    candidates: list[tuple[str, Path]] = []
    scan_dirs: list[tuple[Optional[str], Path]] = [(None, releases_dir)]
    for sub_plat in ("windows", "android"):
        sub_dir = releases_dir / sub_plat
        if sub_dir.is_dir():
            scan_dirs.append((sub_plat, sub_dir))

    seen_paths: set[str] = set()
    for forced_platform, directory in scan_dirs:
        try:
            entries = sorted(directory.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for entry in entries:
            if not entry.is_file() or entry.name.startswith("."):
                continue
            low = entry.name.lower()
            if low.endswith((".part", ".tmp", ".bak")):
                continue
            if not _SAFE_FILENAME_RE.fullmatch(entry.name):
                continue
            if low.endswith(".exe"):
                platform = "windows"
            elif low.endswith(".apk"):
                platform = "android"
            else:
                continue
            if forced_platform and forced_platform != platform:
                continue
            try:
                sz = entry.stat().st_size
            except OSError:
                continue
            if sz < _MIN_INSTALLER_BYTES or sz > _MAX_INSTALLER_BYTES:
                continue
            key = str(entry.resolve())
            if key not in seen_paths:
                seen_paths.add(key)
                candidates.append((platform, entry))
    return candidates


def scan_releases_dir(releases_dir: Optional[Path] = None, mount_prefix: str = "") -> dict[str, Any]:
    """扫描服务器发布目录，自动解析全部安装包并选出各端最新版本。"""
    target_dir = releases_dir if releases_dir is not None else RELEASES_DIR
    prefix = mount_prefix.rstrip("/")
    packages: list[dict[str, Any]] = []

    for platform, file_path in _collect_release_candidates(target_dir):
        try:
            item = inspect_installer_file(file_path, platform)
        except OSError:
            continue
        encoded_name = urllib.parse.quote(item["filename"], safe="")
        item["download_path"] = f"{prefix}/api/updates/download/{platform}/{encoded_name}"
        packages.append(item)

    def _rank_key(item: dict[str, Any]) -> tuple[int, tuple[int, int, int], str, int]:
        return (
            int(item.get("version_code") or 0),
            parse_version_tuple(str(item.get("version") or "")),
            str(item.get("built_at") or ""),
            int(item.get("mtime_ns") or 0),
        )

    latest_by_platform: dict[str, Optional[dict[str, Any]]] = {"windows": None, "android": None}
    for plat in ("windows", "android"):
        plat_items = [p for p in packages if p["platform"] == plat]
        if plat_items:
            plat_items.sort(key=_rank_key, reverse=True)
            latest_by_platform[plat] = plat_items[0]

    # 对外响应去掉内部 mtime_ns 仅保留干净字段
    def _public_item(item: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if not item:
            return None
        return {k: v for k, v in item.items() if k != "mtime_ns"}

    packages.sort(key=_rank_key, reverse=True)
    return {
        "ok": True,
        "app_name": APP_NAME,
        "server_version": APP_VERSION,
        "server_version_code": APP_VERSION_CODE,
        "checked_at": int(time.time()),
        "windows": _public_item(latest_by_platform["windows"]),
        "android": _public_item(latest_by_platform["android"]),
        "packages": [_public_item(p) for p in packages],
    }


def resolve_release_file(platform: str, filename: str, releases_dir: Optional[Path] = None) -> Optional[Path]:
    """安全定位供下载的安装包路径（防路径穿越与非法后缀）。"""
    plat = (platform or "").strip().lower()
    if plat not in _ALLOWED_PLATFORMS:
        return None
    name = (filename or "").strip()
    if not name or "/" in name or "\\" in name or ".." in name:
        return None
    if not _SAFE_FILENAME_RE.fullmatch(name):
        return None
    expected_ext = ".exe" if plat == "windows" else ".apk"
    if not name.lower().endswith(expected_ext):
        return None

    target_dir = (releases_dir if releases_dir is not None else RELEASES_DIR).resolve()
    if not target_dir.is_dir():
        return None
    for candidate in (target_dir / name, target_dir / plat / name):
        try:
            resolved = candidate.resolve()
            resolved.relative_to(target_dir)
        except (OSError, ValueError):
            continue
        if resolved.is_file():
            return resolved
    return None


def _is_loopback_host(host: str) -> bool:
    return (host or "").strip().lower() in ("127.0.0.1", "localhost", "::1")


def validate_update_url(raw_url: str, *, allow_http_loopback: bool = True) -> str:
    """校验更新接口或安装包下载 URL：仅允许白名单主机且禁止远程非 HTTPS 降级。"""
    url = (raw_url or "").strip()
    if not url or any(ch in url for ch in ("\r", "\n", "\t", "\x00")):
        raise ValueError("更新地址格式无效")
    parsed = urllib.parse.urlparse(url)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if not host or parsed.username or parsed.password:
        raise ValueError("更新地址主机受限")
    if scheme == "https":
        pass
    elif scheme == "http" and allow_http_loopback and _is_loopback_host(host):
        pass
    else:
        raise ValueError("更新下载仅允许 HTTPS 安全协议")

    allowed = get_allowed_update_hosts()
    if host not in allowed and not (allow_http_loopback and _is_loopback_host(host)):
        raise ValueError(f"更新地址主机不在白名单中：{host}")
    return url


def _is_newer_package(remote: dict[str, Any], current_version: str, current_version_code: int) -> bool:
    r_code = int(remote.get("version_code") or 0)
    r_tuple = parse_version_tuple(str(remote.get("version") or ""))
    c_tuple = parse_version_tuple(current_version)
    if r_code > current_version_code:
        return True
    if r_code == 0 and r_tuple > c_tuple:
        return True
    return r_tuple > c_tuple


def _has_valid_pe_header(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            return f.read(2) == b"MZ"
    except OSError:
        return False


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """限制 HTTP 重定向必须保留在安全主机白名单且禁止 HTTPS 降级。"""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        old_url = req.full_url
        resolved = urllib.parse.urljoin(old_url, newurl)
        if old_url.lower().startswith("https://") and not resolved.lower().startswith("https://"):
            raise ValueError("拒绝不安全的 HTTPS 降级跳转")
        validate_update_url(resolved)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


class DesktopUpdater:
    """桌面端自动检查、流式下载校验与单文件 EXE 替换重启管理器。"""

    def __init__(
        self,
        *,
        state_dir: Optional[Path] = None,
        cache_dir: Optional[Path] = None,
        releases_dir: Optional[Path] = None,
        update_server_url: Optional[str] = None,
        current_version: str = APP_VERSION,
        current_version_code: int = APP_VERSION_CODE,
        is_cloud: bool = IS_CLOUD,
    ) -> None:
        self.state_dir = state_dir if state_dir is not None else DATA_DIR
        self.cache_dir = cache_dir if cache_dir is not None else UPDATES_CACHE_DIR
        self.releases_dir = releases_dir if releases_dir is not None else RELEASES_DIR
        self._explicit_server_url = update_server_url
        self.current_version = current_version
        self.current_version_code = int(current_version_code)
        self.is_cloud = bool(is_cloud)

        self.state_file = self.state_dir / "updater_state.json"
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._poll_stop = threading.Event()
        self._poll_thread: Optional[threading.Thread] = None
        self._download_thread: Optional[threading.Thread] = None
        self._shutdown_hook: Optional[Callable[[], None]] = None

        saved = self._load_persisted_state()
        self._auto_check: bool = bool(saved.get("auto_check", True))
        self._high_water_code: int = max(self.current_version_code, int(saved.get("high_water_version_code") or 0))
        self._last_checked_at: float = float(saved.get("last_checked_at") or 0.0)

        self._status: str = "idle"  # idle | checking | available | downloading | ready | applying | latest | error
        self._message: str = f"当前版本 v{self.current_version}"
        self._progress: int = 0
        self._downloaded_bytes: int = 0
        self._total_bytes: int = 0
        self._available_update: Optional[dict[str, Any]] = None
        self._server_package: Optional[dict[str, Any]] = None
        self._downloaded_path: Optional[Path] = None

        self._restore_cached_download(saved.get("downloaded"))

    def set_shutdown_hook(self, hook: Optional[Callable[[], None]]) -> None:
        """桌面启动器注册优雅退出回调，用于更新应用前安全关闭窗口与 FastAPI 服务。"""
        with self._lock:
            self._shutdown_hook = hook

    def _resolve_server_base_url(self) -> str:
        raw = self._explicit_server_url if self._explicit_server_url is not None else get_update_server_url()
        return raw.strip().rstrip("/")

    def _load_persisted_state(self) -> dict[str, Any]:
        if not self.state_file.is_file():
            return {}
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_persisted_state(self) -> None:
        payload: dict[str, Any] = {
            "auto_check": self._auto_check,
            "high_water_version_code": self._high_water_code,
            "last_checked_at": self._last_checked_at,
        }
        if self._available_update and self._downloaded_path and self._downloaded_path.is_file():
            payload["downloaded"] = {
                "filename": self._downloaded_path.name,
                "version": self._available_update.get("version"),
                "version_code": self._available_update.get("version_code"),
                "size": self._available_update.get("size"),
                "sha256": self._available_update.get("sha256"),
                "notes": self._available_update.get("notes"),
                "parse_source": self._available_update.get("parse_source"),
                "download_url": self._available_update.get("download_url"),
            }
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.state_file)
        except OSError:
            pass

    def _restore_cached_download(self, cached: Any) -> None:
        if self.is_cloud or not isinstance(cached, dict):
            return
        fname = str(cached.get("filename") or "").strip()
        expected_sha = str(cached.get("sha256") or "").strip().lower()
        expected_size = int(cached.get("size") or 0)
        if not fname or not expected_sha or expected_size <= 0:
            return
        if not _is_newer_package(cached, self.current_version, self.current_version_code):
            return
        candidate = self.cache_dir / fname
        if not candidate.is_file():
            return
        try:
            if candidate.stat().st_size == expected_size and _has_valid_pe_header(candidate) and sha256_file(candidate) == expected_sha:
                self._available_update = dict(cached)
                self._server_package = dict(cached)
                self._downloaded_path = candidate
                self._status = "ready"
                self._progress = 100
                self._downloaded_bytes = expected_size
                self._total_bytes = expected_size
                self._message = f"v{cached.get('version')} 安装包已下载并校验完成，可立即更新。"
        except OSError:
            pass

    def get_status(self, *, mount_prefix: str = "") -> dict[str, Any]:
        """返回前端与桌面端可直接渲染的实时更新状态快照。"""
        if self.is_cloud:
            scanned = scan_releases_dir(self.releases_dir, mount_prefix=mount_prefix)
            win_pkg = scanned.get("windows")
            return {
                "ok": True,
                "is_cloud": True,
                "status": "latest",
                "current_version": self.current_version,
                "current_version_code": self.current_version_code,
                "release_notes": APP_RELEASE_NOTES,
                "auto_check": False,
                "progress": 0,
                "downloaded_bytes": 0,
                "total_bytes": 0,
                "message": (
                    f"云端已收录桌面端 v{win_pkg['version']} 安装包，可直接下载"
                    if win_pkg
                    else "云端暂未上传桌面端安装包"
                ),
                "update": None,
                "server_package": win_pkg,
                "android_package": scanned.get("android"),
                "downloaded_path": "",
                "can_self_replace": False,
                "last_checked_at": scanned.get("checked_at", 0),
            }

        with self._lock:
            return {
                "ok": True,
                "is_cloud": False,
                "status": self._status,
                "current_version": self.current_version,
                "current_version_code": self.current_version_code,
                "release_notes": APP_RELEASE_NOTES,
                "auto_check": self._auto_check,
                "progress": self._progress,
                "downloaded_bytes": self._downloaded_bytes,
                "total_bytes": self._total_bytes,
                "message": self._message,
                "update": dict(self._available_update) if self._available_update else None,
                "server_package": dict(self._server_package) if self._server_package else None,
                "downloaded_path": str(self._downloaded_path) if self._downloaded_path else "",
                "can_self_replace": bool(getattr(sys, "frozen", False) and os.name == "nt"),
                "last_checked_at": self._last_checked_at,
                "update_server_url": self._resolve_server_base_url(),
            }

    def set_auto_check(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self._auto_check = bool(enabled)
            self._save_persisted_state()
        return self.get_status()

    def _build_opener(self) -> urllib.request.OpenerDirector:
        return urllib.request.build_opener(_SafeRedirectHandler())

    def check_for_update(self, *, manual: bool = False, timeout: float = 10.0) -> dict[str, Any]:
        """向云端 `/api/updates/latest` 拉取服务器自动解析的安装包元数据并比对版本。"""
        if self.is_cloud:
            return self.get_status()

        with self._lock:
            if self._status in ("downloading", "applying"):
                return self.get_status()
            self._status = "checking"
            self._message = "正在连接服务器检查最新版本…"

        base_url = self._resolve_server_base_url()
        manifest_url = f"{base_url}/api/updates/latest"
        try:
            validate_update_url(manifest_url)
            req = urllib.request.Request(
                manifest_url,
                headers={
                    "Cache-Control": "no-cache",
                    "User-Agent": f"MoShuShuGe-Desktop/{self.current_version}",
                    "Accept": "application/json",
                },
            )
            opener = self._build_opener()
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read(_MAX_MANIFEST_BYTES + 1)
                if len(raw) > _MAX_MANIFEST_BYTES:
                    raise ValueError("更新清单体积超出安全限制")
            doc = json.loads(raw.decode("utf-8"))
            if not isinstance(doc, dict) or not doc.get("ok"):
                raise ValueError("服务器返回了无效的更新清单")
        except Exception as exc:
            with self._lock:
                self._last_checked_at = time.time()
                if self._downloaded_path and self._downloaded_path.is_file() and self._available_update:
                    self._status = "ready"
                elif self._available_update:
                    self._status = "available"
                else:
                    self._status = "error" if manual else "idle"
                self._message = f"检查更新失败：{exc}"
                self._save_persisted_state()
            return self.get_status()

        win_pkg = doc.get("windows")
        now_ts = time.time()
        if not isinstance(win_pkg, dict) or not win_pkg.get("filename"):
            with self._lock:
                self._last_checked_at = now_ts
                self._server_package = None
                self._available_update = None
                self._downloaded_path = None
                self._status = "latest"
                self._message = f"当前已是最新版本 v{self.current_version}（服务器暂无桌面安装包）"
                self._save_persisted_state()
            return self.get_status()

        # 校验远端安装包元数据并构造受信任下载 URL
        pkg_name = str(win_pkg.get("filename") or "").strip()
        pkg_sha = str(win_pkg.get("sha256") or "").strip().lower()
        pkg_size = int(win_pkg.get("size") or 0)
        pkg_ver = str(win_pkg.get("version") or "0.0.0").strip()
        pkg_code = int(win_pkg.get("version_code") or version_to_code(pkg_ver))
        dl_path = str(win_pkg.get("download_path") or "").strip()

        if (
            not _SAFE_FILENAME_RE.fullmatch(pkg_name)
            or not pkg_name.lower().endswith(".exe")
            or not re.fullmatch(r"[0-9a-f]{64}", pkg_sha)
            or pkg_size < _MIN_INSTALLER_BYTES
            or pkg_size > _MAX_INSTALLER_BYTES
        ):
            with self._lock:
                self._last_checked_at = now_ts
                self._status = "error"
                self._message = "服务器安装包校验元数据异常，已拒绝更新"
                self._save_persisted_state()
            return self.get_status()

        if dl_path.startswith("http://") or dl_path.startswith("https://"):
            download_url = dl_path
        elif dl_path.startswith("/"):
            parsed_base = urllib.parse.urlparse(base_url)
            download_url = f"{parsed_base.scheme}://{parsed_base.netloc}{dl_path}"
        else:
            download_url = f"{base_url}/api/updates/download/windows/{urllib.parse.quote(pkg_name, safe='')}"

        try:
            validate_update_url(download_url)
        except ValueError as exc:
            with self._lock:
                self._last_checked_at = now_ts
                self._status = "error"
                self._message = str(exc)
                self._save_persisted_state()
            return self.get_status()

        normalized = {
            "platform": "windows",
            "filename": pkg_name,
            "version": pkg_ver,
            "version_code": pkg_code,
            "size": pkg_size,
            "sha256": pkg_sha,
            "notes": str(win_pkg.get("notes") or "").strip() or f"{APP_NAME} v{pkg_ver} 已发布。",
            "commit": str(win_pkg.get("commit") or "").strip(),
            "built_at": str(win_pkg.get("built_at") or "").strip(),
            "parse_source": str(win_pkg.get("parse_source") or "auto"),
            "download_url": download_url,
        }

        with self._lock:
            self._last_checked_at = now_ts
            self._server_package = dict(normalized)

            # 防回滚保护：忽略低于高水位或等于/低于当前版本的包
            if pkg_code < self._high_water_code:
                self._available_update = None
                self._downloaded_path = None
                self._status = "latest"
                self._message = f"当前版本 v{self.current_version}（服务器版本 v{pkg_ver} 低于安全基线，已忽略）"
                self._save_persisted_state()
                return self.get_status()

            if not _is_newer_package(normalized, self.current_version, self.current_version_code):
                self._available_update = None
                self._downloaded_path = None
                self._status = "latest"
                self._message = f"当前已是最新版本 v{self.current_version}"
                self._save_persisted_state()
                return self.get_status()

            self._high_water_code = max(self._high_water_code, pkg_code)
            self._available_update = dict(normalized)

            # 如果本地缓存已有完全匹配的 SHA-256 文件，直接标记就绪无需重复下载
            cached_file = self.cache_dir / pkg_name
            if (
                cached_file.is_file()
                and cached_file.stat().st_size == pkg_size
                and _has_valid_pe_header(cached_file)
                and sha256_file(cached_file) == pkg_sha
            ):
                self._downloaded_path = cached_file
                self._status = "ready"
                self._progress = 100
                self._downloaded_bytes = pkg_size
                self._total_bytes = pkg_size
                self._message = f"发现新版本 v{pkg_ver}（安装包已下载并校验完成）"
            else:
                self._downloaded_path = None
                self._status = "available"
                self._progress = 0
                self._downloaded_bytes = 0
                self._total_bytes = pkg_size
                self._message = f"发现新版本 v{pkg_ver}（{pkg_size / (1024 * 1024):.1f} MB）"
            self._save_persisted_state()
        return self.get_status()

    def start_download(self) -> dict[str, Any]:
        """异步流式下载当前发现的新版安装包并执行实时 SHA-256 与 PE 头校验。"""
        if self.is_cloud:
            raise ValueError("云端网页模式请直接通过浏览器下载桌面安装包")
        with self._lock:
            if self._status == "downloading":
                return self.get_status()
            if not self._available_update:
                raise ValueError("当前没有可下载的新版本，请先检查更新")
            target = dict(self._available_update)
            self._cancel_event.clear()
            self._status = "downloading"
            self._progress = 0
            self._downloaded_bytes = 0
            self._total_bytes = int(target["size"])
            self._message = f"正在下载 v{target['version']}（0%）…"

        def _worker() -> None:
            part_path = self.cache_dir / f"{target['filename']}.part"
            final_path = self.cache_dir / target["filename"]
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                validate_update_url(str(target["download_url"]))
                req = urllib.request.Request(
                    str(target["download_url"]),
                    headers={
                        "Cache-Control": "no-cache",
                        "Accept-Encoding": "identity",
                        "User-Agent": f"MoShuShuGe-Desktop/{self.current_version}",
                    },
                )
                opener = self._build_opener()
                hasher = hashlib.sha256()
                received = 0
                expected_size = int(target["size"])
                with opener.open(req, timeout=30.0) as resp, part_path.open("wb") as out:
                    while True:
                        if self._cancel_event.is_set():
                            raise InterruptedError("已取消下载")
                        chunk = resp.read(131072)
                        if not chunk:
                            break
                        received += len(chunk)
                        if received > max(expected_size, _MAX_INSTALLER_BYTES):
                            raise ValueError("下载体积超出预期，已中断")
                        out.write(chunk)
                        hasher.update(chunk)
                        pct = min(99, int(received * 100 / max(1, expected_size)))
                        with self._lock:
                            self._downloaded_bytes = received
                            self._progress = pct
                            self._message = f"正在下载 v{target['version']}（{pct}%）…"

                if received != expected_size:
                    raise ValueError(f"安装包体积不完整（期望 {expected_size} 字节，实收 {received} 字节）")
                actual_sha = hasher.hexdigest().lower()
                if actual_sha != str(target["sha256"]).lower():
                    raise ValueError("安装包 SHA-256 校验未通过，已拒绝安装")
                if not _has_valid_pe_header(part_path):
                    raise ValueError("安装包不是有效的 Windows 可执行文件")

                part_path.replace(final_path)
                with self._lock:
                    self._downloaded_path = final_path
                    self._downloaded_bytes = expected_size
                    self._progress = 100
                    self._status = "ready"
                    self._message = f"v{target['version']} 已下载并校验通过，可一键重启更新。"
                    self._save_persisted_state()
            except InterruptedError:
                try:
                    part_path.unlink(missing_ok=True)
                except OSError:
                    pass
                with self._lock:
                    self._status = "available"
                    self._progress = 0
                    self._downloaded_bytes = 0
                    self._message = f"已取消下载，v{target['version']} 仍可随时重新下载。"
            except Exception as exc:
                try:
                    part_path.unlink(missing_ok=True)
                except OSError:
                    pass
                with self._lock:
                    self._status = "error"
                    self._message = f"下载失败：{exc}"

        t = threading.Thread(target=_worker, daemon=True, name="moshu-updater-download")
        self._download_thread = t
        t.start()
        return self.get_status()

    def cancel_download(self) -> dict[str, Any]:
        self._cancel_event.set()
        return self.get_status()

    def apply_update(self) -> dict[str, Any]:
        """校验本地已下载安装包后执行安全替换重启（冻结 EXE）或打开安装包所在目录（源码开发态）。"""
        if self.is_cloud:
            raise ValueError("云端模式不支持自更新替换")

        with self._lock:
            target = dict(self._available_update) if self._available_update else None
            staged = self._downloaded_path
            shutdown_hook = self._shutdown_hook

        if not target or not staged or not staged.is_file():
            raise ValueError("尚未下载新版安装包，请先下载后再更新")
        if staged.stat().st_size != int(target["size"]) or sha256_file(staged) != str(target["sha256"]).lower():
            raise ValueError("安装包完整性复验失败，请重新下载")
        if not _has_valid_pe_header(staged):
            raise ValueError("安装包 PE 文件头校验失败")

        is_frozen_win = bool(getattr(sys, "frozen", False) and os.name == "nt")
        if not is_frozen_win:
            if os.name == "nt":
                try:
                    subprocess.Popen(["explorer", f"/select,{str(staged)}"])
                except OSError:
                    pass
            return {
                "ok": True,
                "mode": "reveal_folder",
                "file_path": str(staged),
                "message": f"开发模式已为你定位校验通过的新版安装包：{staged.name}",
            }

        current_exe = Path(sys.executable).resolve()
        backup_exe = current_exe.with_suffix(".exe.bak")
        script_path = TMP_DIR / f"apply_moshu_update_{os.getpid()}.cmd"
        TMP_DIR.mkdir(parents=True, exist_ok=True)

        # 批处理替换脚本：等旧进程释放文件锁 -> 备份旧 EXE -> 覆盖新 EXE（失败回滚旧版）-> 拉起新版
        pid = os.getpid()
        cmd_lines = [
            "@echo off",
            "chcp 65001 >nul",
            "setlocal",
            f'set "PID={pid}"',
            f'set "SRC={staged}"',
            f'set "DST={current_exe}"',
            f'set "BAK={backup_exe}"',
            "set /a TRIES=0",
            ":WAIT_LOOP",
            'tasklist /FI "PID eq %PID%" 2>nul | find /I "%PID%" >nul',
            "if errorlevel 1 goto DO_REPLACE",
            "set /a TRIES+=1",
            "if %TRIES% GEQ 50 goto DO_REPLACE",
            "ping -n 2 127.0.0.1 >nul",
            "goto WAIT_LOOP",
            ":DO_REPLACE",
            'if exist "%BAK%" del /f /q "%BAK%" >nul 2>&1',
            'copy /y "%DST%" "%BAK%" >nul 2>&1',
            'copy /y "%SRC%" "%DST%" >nul 2>&1',
            "if errorlevel 1 (",
            '  if exist "%BAK%" copy /y "%BAK%" "%DST%" >nul 2>&1',
            "  exit /b 1",
            ")",
            'start "" "%DST%"',
            'del /f /q "%~f0" >nul 2>&1',
        ]
        script_path.write_text("\r\n".join(cmd_lines) + "\r\n", encoding="utf-8")

        with self._lock:
            self._status = "applying"
            self._message = f"正在替换为 v{target['version']} 并重启 {APP_NAME}…"

        creationflags = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
        subprocess.Popen(
            ["cmd.exe", "/c", str(script_path)],
            close_fds=True,
            creationflags=creationflags,
        )

        def _delayed_exit() -> None:
            time.sleep(0.5)
            if shutdown_hook is not None:
                try:
                    shutdown_hook()
                    return
                except Exception:
                    pass
            os._exit(0)

        threading.Thread(target=_delayed_exit, daemon=True, name="moshu-updater-exit").start()
        return {
            "ok": True,
            "mode": "restart_replace",
            "version": target["version"],
            "message": f"正在关闭当前实例并升级至 v{target['version']}…",
        }

    def start_background_polling(self, *, initial_delay: float = 4.0, interval_seconds: float = 1800.0) -> None:
        """桌面端启动后轻量异步轮询检查更新（仅桌面非测试态启用，绝不阻塞启动）。"""
        if self.is_cloud or os.environ.get("NOVEL_HUB_TESTING") == "1":
            return
        with self._lock:
            if self._poll_thread is not None and self._poll_thread.is_alive():
                return
            self._poll_stop.clear()

            def _loop() -> None:
                if self._poll_stop.wait(initial_delay):
                    return
                while not self._poll_stop.is_set():
                    if self._auto_check:
                        try:
                            self.check_for_update(manual=False)
                        except Exception:
                            pass
                    if self._poll_stop.wait(interval_seconds):
                        return

            self._poll_thread = threading.Thread(target=_loop, daemon=True, name="moshu-updater-poll")
            self._poll_thread.start()

    def stop_background_polling(self) -> None:
        self._poll_stop.set()
        self._cancel_event.set()
