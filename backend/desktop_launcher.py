"""墨枢书阁 Windows 桌面启动器（PyWebView2 + 本地 FastAPI 固定端口优先）。"""
import ctypes
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import shutil
import socket
import sys
import threading
import time
import traceback
from typing import Optional

# 先导入 config，确保 TEMP / TMP / WEBVIEW2_USER_DATA_FOLDER 重定向到本地数据盘
from backend.config import APP_NAME, DATA_DIR, WEBVIEW_DATA_DIR  # noqa: E402

WINDOW_TITLE = APP_NAME
SINGLE_INSTANCE_MUTEX_NAME = "Local\\MoShuShuGe.Desktop.v1"
PREFERRED_PORT = 18666
FALLBACK_PORT_END = 18670
_MUTEX_HANDLE: Optional[int] = None


def _is_pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return int(exit_code.value) == STILL_ACTIVE
                return True
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def prepare_webview_profile(base_dir: Path = WEBVIEW_DATA_DIR) -> str:
    """使用固定持久化 WebView2 目录；首次以复制方式安全迁移最新历史 profile_<pid> 后清理无用旧目录。"""
    base_dir.mkdir(parents=True, exist_ok=True)
    fixed_dir = base_dir / "profile"
    legacy_dead: list[tuple[int, Path]] = []

    for child in list(base_dir.iterdir()):
        if not child.is_dir() or not child.name.startswith("profile_"):
            continue
        pid_part = child.name.split("_", 1)[1]
        is_alive = False
        try:
            old_pid = int(pid_part)
            is_alive = _is_pid_running(old_pid)
        except ValueError:
            is_alive = False
        if is_alive:
            continue
        try:
            mtime = child.stat().st_mtime_ns
        except OSError:
            mtime = 0
        legacy_dead.append((mtime, child))

    legacy_dead.sort(key=lambda item: item[0], reverse=True)
    migrated = False
    if not fixed_dir.exists() and legacy_dead:
        staging_dir = base_dir / f".profile_migrating_{os.getpid()}"
        for _, candidate in legacy_dead:
            if staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)
            try:
                # 先完整复制到临时暂存目录，再原子替换，杜绝半途失败损毁原缓存
                shutil.copytree(candidate, staging_dir)
                staging_dir.replace(fixed_dir)
                migrated = True
                break
            except OSError:
                shutil.rmtree(staging_dir, ignore_errors=True)
                continue

    if fixed_dir.exists() or migrated:
        for _, dead_dir in legacy_dead:
            if dead_dir.exists() and dead_dir != fixed_dir:
                shutil.rmtree(dead_dir, ignore_errors=True)

    fixed_dir.mkdir(parents=True, exist_ok=True)
    return str(fixed_dir)


def _acquire_single_instance_mutex() -> bool:
    """确保桌面端单实例运行；若已有实例运行则唤醒原窗口并退出。"""
    global _MUTEX_HANDLE
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        ERROR_ALREADY_EXISTS = 183
        kernel32.SetLastError(0)
        handle = kernel32.CreateMutexW(None, False, SINGLE_INSTANCE_MUTEX_NAME)
        last_err = kernel32.GetLastError()
        if not handle:
            return True
        if last_err == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            try:
                user32 = ctypes.windll.user32
                hwnd = user32.FindWindowW(None, WINDOW_TITLE)
                if hwnd:
                    SW_RESTORE = 9
                    user32.ShowWindow(hwnd, SW_RESTORE)
                    user32.SetForegroundWindow(hwnd)
            except Exception:
                pass
            return False
        _MUTEX_HANDLE = int(handle)
        return True
    except Exception:
        return True


def _release_single_instance_mutex() -> None:
    global _MUTEX_HANDLE
    if _MUTEX_HANDLE is not None and os.name == "nt":
        try:
            ctypes.windll.kernel32.CloseHandle(_MUTEX_HANDLE)
        except Exception:
            pass
        _MUTEX_HANDLE = None


class _RotatingStream:
    """PyInstaller --windowed 模式下的滚动文件日志流，避免 stdout/stderr 为 None 报错。"""

    def __init__(self, log_path: Path, max_bytes: int = 5 * 1024 * 1024, backup_count: int = 3) -> None:
        self._logger = logging.getLogger("moshu.desktop.stdio")
        self._logger.setLevel(logging.INFO)
        self._logger.propagate = False
        if not self._logger.handlers:
            handler = RotatingFileHandler(
                str(log_path), maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
            )
            handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
            self._logger.addHandler(handler)

    def write(self, message: str) -> int:
        if not message:
            return 0
        text = message.rstrip("\r\n")
        if text:
            self._logger.info("%s", text)
        return len(message)

    def flush(self) -> None:
        for h in self._logger.handlers:
            try:
                h.flush()
            except Exception:
                pass

    def isatty(self) -> bool:
        return False


def _setup_windowed_logging() -> None:
    log_path = DATA_DIR / "app.log"
    stream = _RotatingStream(log_path)
    if sys.stdout is None:
        sys.stdout = stream  # type: ignore[assignment]
    if sys.stderr is None:
        sys.stderr = stream  # type: ignore[assignment]


def _show_error_dialog(title: str, message: str) -> None:
    if os.name == "nt":
        try:
            MB_ICONERROR = 0x10
            ctypes.windll.user32.MessageBoxW(None, message, title, MB_ICONERROR)
        except Exception:
            pass


def find_free_port(preferred: int = PREFERRED_PORT, fallback_end: int = FALLBACK_PORT_END) -> int:
    """优先固定端口 18666（冲突时顺序尝试 18667-18670，全占用再回退动态端口）。"""
    for port in range(preferred, max(preferred, fallback_end) + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_for_server(port: int, server_thread: Optional[threading.Thread] = None, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if server_thread is not None and not server_thread.is_alive():
            return False
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.3)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.1)
    return False


def main() -> None:
    if not _acquire_single_instance_mutex():
        sys.exit(0)

    server = None
    server_thread: Optional[threading.Thread] = None
    try:
        profile_dir = prepare_webview_profile(WEBVIEW_DATA_DIR)
        os.environ["WEBVIEW2_USER_DATA_FOLDER"] = profile_dir
        _setup_windowed_logging()

        import uvicorn  # noqa: E402
        import webview  # noqa: E402
        from backend.app import app, get_desktop_updater  # noqa: E402
        from backend.redis_mgr import redis_mgr  # noqa: E402

        port = find_free_port(PREFERRED_PORT, FALLBACK_PORT_END)
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            log_config=None,
            access_log=False,
        )
        server = uvicorn.Server(config)

        server_thread = threading.Thread(target=server.run, daemon=False, name="moshu-uvicorn")
        server_thread.start()

        if not wait_for_server(port, server_thread, timeout=15.0):
            msg = f"本地服务在 127.0.0.1:{port} 启动失败或超时，请查看日志：{DATA_DIR / 'crash.log'}"
            with open(DATA_DIR / "crash.log", "a", encoding="utf-8") as f:
                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
            _show_error_dialog(f"{APP_NAME}启动失败", msg)
            server.should_exit = True
            server_thread.join(timeout=5.0)
            redis_mgr.shutdown()
            sys.exit(1)

        window = webview.create_window(
            title=WINDOW_TITLE,
            url=f"http://127.0.0.1:{port}",
            width=1420,
            height=880,
            min_size=(1120, 700),
            background_color="#F6F4EF",
            text_select=True,
        )

        def on_closed() -> None:
            server.should_exit = True

        def request_graceful_shutdown() -> None:
            server.should_exit = True
            try:
                window.destroy()
            except Exception:
                pass

        get_desktop_updater().set_shutdown_hook(request_graceful_shutdown)

        window.events.closed += on_closed
        try:
            webview.start(gui="edgechromium", debug=False, private_mode=False, storage_path=profile_dir)
        finally:
            server.should_exit = True
            server_thread.join(timeout=8.0)
            redis_mgr.shutdown()
    except SystemExit:
        raise
    except Exception:
        err_text = traceback.format_exc()
        with open(DATA_DIR / "crash.log", "a", encoding="utf-8") as f:
            f.write(err_text + "\n")
        _show_error_dialog(f"{APP_NAME}运行异常", f"程序启动或运行发生错误，详情已写入：{DATA_DIR / 'crash.log'}")
        if server is not None:
            server.should_exit = True
        if server_thread is not None and server_thread.is_alive():
            server_thread.join(timeout=5.0)
        try:
            from backend.redis_mgr import redis_mgr
            redis_mgr.shutdown()
        except Exception:
            pass
        raise
    finally:
        _release_single_instance_mutex()


if __name__ == "__main__":
    main()
