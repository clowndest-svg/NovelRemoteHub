"""墨枢书阁（MoShu ShuGe）双端路径、安全边界与环境配置。"""
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Optional

APP_NAME = "墨枢书阁"
APP_VERSION = "3.3.0"
APP_VERSION_CODE = 30300
APP_RELEASE_NOTES = "v3.3.0 恢复并完善手机/云端远程控制 Windows 桌面端 Antigravity 与 ChatGPT/Codex 本地 AI 引擎：支持 8 位配对码一键接入云端、离线明确拦截提示、实时进度与日志流、章节/设定/记忆/插图双向增量同步及双端并发冲突原稿保护。"
APK_COMPAT_VERSION = "2.5.1"

DEFAULT_UPDATE_SERVER_URL = "https://scientificexploration.art/novel"
DEFAULT_CLOUD_BRIDGE_URL = DEFAULT_UPDATE_SERVER_URL
BRIDGE_TOKEN_HEADER = "X-Bridge-Token"
BRIDGE_HEARTBEAT_TTL_SECONDS = 45.0
BRIDGE_TASK_LEASE_SECONDS = 60.0

DEVICE_COOKIE_NAME = "moshu_device_pass"
DEVICE_COOKIE_MAX_AGE = 365 * 24 * 60 * 60
FANQIE_RO_SCOPE = "fanqie-publish-ro-v1"


def _env_truthy(*names: str, default: bool = False) -> bool:
    for name in names:
        raw = os.environ.get(name)
        if raw is not None and raw.strip() != "":
            return raw.strip().lower() in ("1", "true", "yes", "on")
    return default


IS_CLOUD: bool = _env_truthy("NOVEL_HUB_CLOUD_MODE", "NOVEL_STUDIO_CLOUD", "COMIC_HUB_CLOUD", default=False)


def resolve_app_root() -> Path:
    for env_name in ("NOVEL_STUDIO_APP_ROOT", "NOVEL_HUB_APP_ROOT", "COMIC_HUB_APP_ROOT"):
        root = os.environ.get(env_name)
        if root:
            return Path(root).resolve()
    if IS_CLOUD:
        return Path("/opt/novel_studio")
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def _load_local_settings(data_dir: Path) -> dict[str, Any]:
    cfg = data_dir / "settings.json"
    if cfg.is_file():
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    return {}


def _path(
    names: tuple[str, ...],
    default: Path,
    settings: Optional[dict[str, Any]] = None,
    setting_key: str = "",
) -> Path:
    for name in names:
        value = os.environ.get(name)
        if value and value.strip():
            return Path(value.strip()).resolve()
    if settings and setting_key and settings.get(setting_key):
        return Path(str(settings[setting_key])).resolve()
    return default


def _default_novel_data_dir(data_dir: Path) -> Path:
    if IS_CLOUD:
        live = Path("/root/novel_hub_data")
        if live.is_dir():
            return live
    return data_dir


def _default_novels_dir(app_root: Path, data_dir: Path, novel_data_dir: Path) -> Path:
    if IS_CLOUD:
        for candidate in (novel_data_dir / "books", Path("/root/novel_hub_data/books"), Path("/opt/novel_studio/books")):
            if candidate.is_dir():
                return candidate
        return novel_data_dir / "books"
    local_books = data_dir / "books"
    if local_books.is_dir() and any(local_books.iterdir()):
        return local_books
    # 按安装盘根目录自动探测常见个人书库目录，避免硬编码盘符路径
    if os.name == "nt" and app_root.anchor:
        drive_books = Path(app_root.anchor) / "小说"
        if drive_books.is_dir():
            return drive_books
    return local_books


def _default_redis_exe(app_root: Path, data_dir: Path) -> Path:
    found = shutil.which("redis-server")
    if found:
        return Path(found).resolve()
    bundled = app_root / "redis" / "redis-server.exe"
    if bundled.exists():
        return bundled
    return data_dir / "redis" / "redis-server.exe"


def get_personal_device_key() -> str:
    """动态读取云端方案 A 设备绑定密钥，不缓存到日志或磁盘。"""
    return os.environ.get("PERSONAL_DEVICE_KEY", "").strip()


def get_update_server_url() -> str:
    """读取桌面端在线更新检查源地址（不含末尾斜杠，严禁硬编码公网 IP）。"""
    for env_name in ("NOVEL_UPDATE_SERVER_URL", "MOSHU_UPDATE_SERVER_URL"):
        raw = os.environ.get(env_name, "").strip()
        if raw:
            return raw.rstrip("/")
    local_cfg = _load_local_settings(DATA_DIR) if not IS_CLOUD else {}
    cfg_url = str(local_cfg.get("update_server_url") or "").strip()
    if cfg_url:
        return cfg_url.rstrip("/")
    return DEFAULT_UPDATE_SERVER_URL


def get_allowed_update_hosts() -> set[str]:
    """返回更新下载允许的主机白名单（防 SSRF 与恶意跳转）。"""
    hosts = {"scientificexploration.art", "www.scientificexploration.art"}
    extra = os.environ.get("NOVEL_UPDATE_ALLOWED_HOSTS", "")
    for item in extra.split(","):
        h = item.strip().lower()
        if h:
            hosts.add(h)
    return hosts


def get_allowed_hosts() -> set[str]:
    """按运行环境计算 Host 白名单，防 DNS Rebinding。"""
    if IS_CLOUD:
        allowed = {
            "scientificexploration.art",
            "www.scientificexploration.art",
            "127.0.0.1",
            "172.17.0.1",
            "localhost",
            "::1",
        }
    else:
        allowed = {"127.0.0.1", "localhost", "::1"}
        testing_flag = os.environ.get("NOVEL_HUB_TESTING", "").strip().lower()
        if testing_flag != "0" and (
            testing_flag in ("1", "true", "yes", "on")
            or bool(os.environ.get("PYTEST_CURRENT_TEST"))
            or "unittest" in sys.modules
        ):
            allowed.add("testserver")
    for env_name in ("NOVEL_HUB_ALLOWED_HOSTS", "COMIC_HUB_ALLOWED_HOSTS"):
        extra = os.environ.get(env_name, "")
        for item in extra.split(","):
            host = item.strip().lower()
            if host:
                allowed.add(host)
    return allowed


APP_ROOT: Path = resolve_app_root()
DATA_DIR: Path = _path(
    ("NOVEL_STUDIO_DATA_DIR", "NOVEL_HUB_DATA_DIR", "COMIC_HUB_DATA_DIR"),
    Path("/opt/novel_studio/data") if IS_CLOUD else APP_ROOT / "data",
)
_LOCAL_SETTINGS: dict[str, Any] = {} if IS_CLOUD else _load_local_settings(DATA_DIR)
NOVEL_DATA_DIR: Path = _path(
    ("NOVEL_HUB_DATA_DIR", "NOVEL_STUDIO_DATA_DIR"),
    _default_novel_data_dir(DATA_DIR),
    _LOCAL_SETTINGS,
    "novel_data_dir",
)
NOVELS_DIR: Path = _path(
    ("NOVEL_HUB_BOOKS_DIR", "NOVEL_STUDIO_BOOKS_DIR"),
    _default_novels_dir(APP_ROOT, DATA_DIR, NOVEL_DATA_DIR),
    _LOCAL_SETTINGS,
    "novels_dir",
)
TMP_DIR: Path = DATA_DIR / "tmp" if IS_CLOUD else APP_ROOT / ".tmp"
REDIS_DATA_DIR: Path = DATA_DIR / "redis"
WEBVIEW_DATA_DIR: Path = DATA_DIR / "webview2"
UPDATES_CACHE_DIR: Path = DATA_DIR / "updates"
RELEASES_DIR: Path = _path(
    ("NOVEL_RELEASES_DIR", "MOSHU_RELEASES_DIR"),
    Path("/opt/novel_studio/releases") if IS_CLOUD else APP_ROOT / "release",
    _LOCAL_SETTINGS,
    "releases_dir",
)

# 全新单用户数据库；旧 unified_hub.db 仅作只读单向迁移源，绝不修改或删除
DB_PATH: Path = _path(
    ("NOVEL_STUDIO_DB_PATH",),
    Path("/opt/novel_studio/data/novel_studio.db") if IS_CLOUD else DATA_DIR / "novel_studio.db",
)
LEGACY_UNIFIED_DB_PATH: Path = _path(
    ("LEGACY_UNIFIED_DB_PATH", "UNIFIED_DB_PATH"),
    Path("/opt/shared_hub/unified_hub.db") if IS_CLOUD else DATA_DIR / "unified_hub.db",
)

REDIS_EXE: Path = _path(
    ("NOVEL_HUB_REDIS_EXE", "COMIC_HUB_REDIS_EXE"),
    _default_redis_exe(APP_ROOT, DATA_DIR),
    _LOCAL_SETTINGS,
    "redis_exe",
)
USE_REDIS: bool = _env_truthy("NOVEL_HUB_REDIS", "COMIC_HUB_REDIS", default=IS_CLOUD)

for _dir in (DATA_DIR, DB_PATH.parent, TMP_DIR, REDIS_DATA_DIR, WEBVIEW_DATA_DIR, UPDATES_CACHE_DIR):
    _dir.mkdir(parents=True, exist_ok=True)
if IS_CLOUD:
    try:
        RELEASES_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
if not NOVELS_DIR.exists():
    try:
        NOVELS_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

if not IS_CLOUD:
    os.environ["TEMP"] = str(TMP_DIR)
    os.environ["TMP"] = str(TMP_DIR)
    os.environ["WEBVIEW2_USER_DATA_FOLDER"] = str(WEBVIEW_DATA_DIR)
