import json
import os
import shutil
import sys
from pathlib import Path

IS_CLOUD = os.environ.get("COMIC_HUB_CLOUD") == "1"


def resolve_app_root() -> Path:
    root = os.environ.get("COMIC_HUB_APP_ROOT")
    if root:
        return Path(root).resolve()
    if IS_CLOUD:
        return Path("/opt/comic_hub")
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def _load_local_settings(data_dir: Path) -> dict:
    cfg = data_dir / "settings.json"
    if cfg.is_file():
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    return {}


def _path(name: str, default: Path, settings: dict | None = None, setting_key: str = "") -> Path:
    value = os.environ.get(name)
    if value:
        return Path(value).resolve()
    if settings and setting_key and settings.get(setting_key):
        return Path(str(settings[setting_key])).resolve()
    return default


def _default_novel_data_dir(app_root: Path) -> Path:
    if IS_CLOUD:
        return Path("/root/novel_hub_data")
    sibling = app_root.parent / "NovelRemoteHub"
    if sibling.exists():
        return sibling
    legacy = Path(r"D:\RuanJian\NovelRemoteHub")
    return legacy if legacy.exists() else sibling


def _default_novels_dir(novel_data_dir: Path, data_dir: Path) -> Path:
    if IS_CLOUD:
        return novel_data_dir / "books"
    legacy = Path(r"D:\小说")
    if legacy.exists():
        return legacy
    return data_dir / "books"


def _default_redis_exe(app_root: Path, data_dir: Path) -> Path:
    found = shutil.which("redis-server")
    if found:
        return Path(found).resolve()
    bundled = app_root / "redis" / "redis-server.exe"
    if bundled.exists():
        return bundled
    legacy = Path(r"E:\BianChengGongJu\Redis\5.0.14.1\redis-server.exe")
    if legacy.exists():
        return legacy
    return data_dir / "redis" / "redis-server.exe"


APP_ROOT = resolve_app_root()
DATA_DIR = _path("COMIC_HUB_DATA_DIR", Path("/root/comic_hub_data") if IS_CLOUD else APP_ROOT / "data")
_LOCAL_SETTINGS = {} if IS_CLOUD else _load_local_settings(DATA_DIR)
WORKSPACE_ROOT = (_path("COMIC_HUB_WORKSPACE_ROOT", DATA_DIR / "workspace").resolve()
                  if IS_CLOUD else APP_ROOT / "JuQingChuangZuo")
if not IS_CLOUD and WORKSPACE_ROOT.resolve() != WORKSPACE_ROOT:
    raise PermissionError("JuQingChuangZuo 必须是唐漫阁目录中的实际工作区")
NOVEL_DATA_DIR = _path(
    "NOVEL_HUB_DATA_DIR", _default_novel_data_dir(APP_ROOT), _LOCAL_SETTINGS, "novel_data_dir"
)
NOVELS_DIR = _path(
    "NOVEL_HUB_BOOKS_DIR", _default_novels_dir(NOVEL_DATA_DIR, DATA_DIR), _LOCAL_SETTINGS, "novels_dir"
)
TMP_DIR = DATA_DIR / "tmp" if IS_CLOUD else APP_ROOT / ".tmp"
REDIS_DATA_DIR = DATA_DIR / "redis"
WEBVIEW_DATA_DIR = DATA_DIR / "webview2"
DB_PATH = _path("UNIFIED_DB_PATH", Path("/opt/shared_hub/unified_hub.db") if IS_CLOUD else DATA_DIR / "unified_hub.db")

COMICS_DIR = WORKSPACE_ROOT / "comics"
TASKS_DIR = WORKSPACE_ROOT / "tasks"
DESIGN_REFS_DIR = APP_ROOT / "design_refs"

REDIS_EXE = _path("COMIC_HUB_REDIS_EXE", _default_redis_exe(APP_ROOT, DATA_DIR), _LOCAL_SETTINGS, "redis_exe")
USE_REDIS = os.environ.get("COMIC_HUB_REDIS", "1" if IS_CLOUD else "0").strip().lower() in ("1", "true", "yes", "on")

for d in (DATA_DIR, DB_PATH.parent, TMP_DIR, REDIS_DATA_DIR, WEBVIEW_DATA_DIR, COMICS_DIR, TASKS_DIR):
    d.mkdir(parents=True, exist_ok=True)

# One-time non-destructive migration from legacy tangmange.db to unified_hub.db (live runs only)
_LEGACY_DB_PATH = DATA_DIR / "tangmange.db"
if not os.environ.get("UNIFIED_DB_PATH") and not DB_PATH.exists() and _LEGACY_DB_PATH.exists():
    shutil.copy2(_LEGACY_DB_PATH, DB_PATH)

if not IS_CLOUD:
    os.environ["TEMP"] = str(TMP_DIR)
    os.environ["TMP"] = str(TMP_DIR)
    os.environ["WEBVIEW2_USER_DATA_FOLDER"] = str(WEBVIEW_DATA_DIR)


def assert_in_creation_workspace(target_path: Path) -> Path:
    resolved = target_path.resolve()
    try:
        resolved.relative_to(WORKSPACE_ROOT)
    except ValueError as exc:
        raise PermissionError(
            f"安全限制：创作流程只能在 JuQingChuangZuo 工作区内进行 ({WORKSPACE_ROOT})，禁止访问 {resolved}"
        ) from exc
    return resolved
