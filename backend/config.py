import os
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


def _path(name: str, default: Path) -> Path:
    value = os.environ.get(name)
    return Path(value).resolve() if value else default


APP_ROOT = resolve_app_root()
DATA_DIR = _path("COMIC_HUB_DATA_DIR", Path("/root/comic_hub_data") if IS_CLOUD else APP_ROOT / "data")
WORKSPACE_ROOT = (_path("COMIC_HUB_WORKSPACE_ROOT", DATA_DIR / "workspace").resolve()
                  if IS_CLOUD else APP_ROOT / "JuQingChuangZuo")
if not IS_CLOUD and WORKSPACE_ROOT.resolve() != WORKSPACE_ROOT:
    raise PermissionError("JuQingChuangZuo 必须是唐漫阁目录中的实际工作区")
NOVEL_DATA_DIR = _path(
    "NOVEL_HUB_DATA_DIR", Path("/root/novel_hub_data") if IS_CLOUD else Path(r"D:\RuanJian\NovelRemoteHub")
)
NOVELS_DIR = _path("NOVEL_HUB_BOOKS_DIR", NOVEL_DATA_DIR / "books" if IS_CLOUD else Path(r"D:\小说"))
TMP_DIR = DATA_DIR / "tmp" if IS_CLOUD else APP_ROOT / ".tmp"
REDIS_DATA_DIR = DATA_DIR / "redis"
WEBVIEW_DATA_DIR = DATA_DIR / "webview2"
DB_PATH = _path("UNIFIED_DB_PATH", Path("/opt/shared_hub/unified_hub.db") if IS_CLOUD else DATA_DIR / "unified_hub.db")

COMICS_DIR = WORKSPACE_ROOT / "comics"
TASKS_DIR = WORKSPACE_ROOT / "tasks"
DESIGN_REFS_DIR = APP_ROOT / "design_refs"

REDIS_EXE = _path("COMIC_HUB_REDIS_EXE", Path(r"E:\BianChengGongJu\Redis\5.0.14.1\redis-server.exe"))

for d in (DATA_DIR, DB_PATH.parent, TMP_DIR, REDIS_DATA_DIR, WEBVIEW_DATA_DIR, COMICS_DIR, TASKS_DIR):
    d.mkdir(parents=True, exist_ok=True)

# One-time non-destructive migration from legacy tangmange.db to unified_hub.db (live runs only)
_LEGACY_DB_PATH = DATA_DIR / "tangmange.db"
if not os.environ.get("UNIFIED_DB_PATH") and not DB_PATH.exists() and _LEGACY_DB_PATH.exists():
    import shutil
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
