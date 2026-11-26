import os
import socket
import sys
import threading
import time
import traceback

# Import config first so TEMP / TMP / WEBVIEW2_USER_DATA_FOLDER redirect to D: before anything loads
from backend.config import APP_ROOT, DATA_DIR, WEBVIEW_DATA_DIR  # noqa: E402


def _prepare_webview_profile() -> str:
    """Use per-PID WebView2 profile folder on D: and prune dead PID folders to prevent 0x800700AA locks."""
    import shutil

    for child in WEBVIEW_DATA_DIR.iterdir():
        if child.is_dir() and child.name.startswith("profile_"):
            try:
                old_pid = int(child.name.split("_", 1)[1])
                # Check if process still exists on Windows
                import ctypes

                SYNCHRONIZE = 0x00100000
                handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, old_pid)
                if handle:
                    ctypes.windll.kernel32.CloseHandle(handle)
                    continue
            except Exception:
                pass
            shutil.rmtree(child, ignore_errors=True)

    profile_dir = WEBVIEW_DATA_DIR / f"profile_{os.getpid()}"
    profile_dir.mkdir(parents=True, exist_ok=True)
    return str(profile_dir)


PROFILE_DIR = _prepare_webview_profile()
os.environ["WEBVIEW2_USER_DATA_FOLDER"] = PROFILE_DIR

# In PyInstaller --windowed mode, sys.stdout/stderr are None; redirect to D: log file to prevent uvicorn/logging crashes
_log_path = DATA_DIR / "app.log"
if sys.stdout is None:
    sys.stdout = open(_log_path, "a", encoding="utf-8", buffering=1)
if sys.stderr is None:
    sys.stderr = open(_log_path, "a", encoding="utf-8", buffering=1)

import uvicorn  # noqa: E402
import webview  # noqa: E402

from backend.app import app  # noqa: E402


def find_free_port(preferred: int = 18666) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", preferred)) != 0:
            return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_for_server(port: int, timeout: float = 12.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.1)


def main() -> None:
    try:
        port = find_free_port(18666)
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            log_config=None,
            access_log=False,
        )
        server = uvicorn.Server(config)

        t = threading.Thread(target=server.run, daemon=True)
        t.start()
        wait_for_server(port)

        window = webview.create_window(
            title="唐漫阁 · 国风动态漫画与AI创作工坊",
            url=f"http://127.0.0.1:{port}",
            width=1420,
            height=880,
            min_size=(1120, 700),
            background_color="#12100E",
            text_select=False,
        )

        def on_closed():
            server.should_exit = True

        window.events.closed += on_closed
        webview.start(gui="edgechromium", debug=False, private_mode=False, storage_path=PROFILE_DIR)
    except Exception:
        with open(DATA_DIR / "crash.log", "a", encoding="utf-8") as f:
            f.write(traceback.format_exc() + "\n")
        raise


if __name__ == "__main__":
    main()
