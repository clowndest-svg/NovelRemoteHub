"""Workspace watcher. Historical module name retained for desktop startup compatibility."""
import os
import subprocess
import threading
import time
from contextlib import closing

from backend.codex_creation import check_active_dispatch, get_creation_state, get_review_draft, publish_reviewed_volume, start_volume_creation
from backend.config import IS_CLOUD, WORKSPACE_ROOT
from backend.db import add_notification, get_conn, sync_novels_from_disk, sync_workspace_comics
from backend.redis_mgr import redis_mgr

_WATCHER_STOP = threading.Event()
_WATCHER_THREAD = None


def send_windows_toast(title: str, message: str) -> None:
    if IS_CLOUD or os.name != 'nt':
        return
    # Never interpolate comic titles into shell source.
    script = """
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    [System.Media.SystemSounds]::Asterisk.Play()
    $notify = New-Object System.Windows.Forms.NotifyIcon
    $notify.Icon = [System.Drawing.SystemIcons]::Information
    $notify.BalloonTipIcon = [System.Windows.Forms.ToolTipIcon]::Info
    $notify.BalloonTipTitle = $env:TMG_TOAST_TITLE
    $notify.BalloonTipText = $env:TMG_TOAST_BODY
    $notify.Visible = $true
    $notify.ShowBalloonTip(6000)
    Start-Sleep -Milliseconds 1500
    $notify.Dispose()
    """
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                         env={**os.environ, "TMG_TOAST_TITLE": title, "TMG_TOAST_BODY": message},
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        pass


def _watcher_loop() -> None:
    last_status = {}
    next_check = 0.0
    next_novel_check = 0.0
    interval = 300.0 if IS_CLOUD else 2.5
    novel_interval = 300.0 if IS_CLOUD else 30.0
    if IS_CLOUD:
        # Cloud relies on upload-file for immediate comic indexing; wait before periodic fallback.
        if _WATCHER_STOP.wait(interval):
            return
    while not _WATCHER_STOP.is_set():
        now_mono = time.monotonic()
        try:
            changed = sync_workspace_comics()
            if changed or not last_status:
                with closing(get_conn()) as conn:
                    vols = conn.execute(
                        "SELECT series_id,volume_number,title,planned_pages,completed_pages,status FROM volumes"
                    ).fetchall()
                for vol in vols:
                    key = vol["series_id"], vol["volume_number"]
                    status = vol["status"]
                    completed = status == "completed" and last_status.get(key) == "in_progress"
                    if status == "in_progress" or completed:
                        redis_mgr.set_json(
                            f"tangmange:creation:{key[0]}",
                            {**dict(vol), "workspace": str(WORKSPACE_ROOT), "updated_at": time.time()},
                        )
                    if completed:
                        message = f"《{vol['title']}》{vol['completed_pages']} 页已正式入库，可以开始阅读。"
                        add_notification(title=f"第 {key[1]} 卷创作完成", body=message, series_id=key[0], volume_number=key[1])
                        send_windows_toast(f"唐漫阁 · 第{key[1]}卷创作完成", message)
                    last_status[key] = status
        except Exception:
            pass
        if now_mono >= next_novel_check:
            try:
                sync_novels_from_disk()
            except Exception:
                pass
            next_novel_check = now_mono + novel_interval
        if not IS_CLOUD and now_mono >= next_check:
            try:
                check_active_dispatch()
            except (OSError, ValueError, KeyError, RuntimeError):
                pass
            next_check = now_mono + 10.0
        _WATCHER_STOP.wait(interval)


def start_workspace_watcher() -> None:
    global _WATCHER_THREAD
    if _WATCHER_THREAD is None or not _WATCHER_THREAD.is_alive():
        _WATCHER_STOP.clear()
        _WATCHER_THREAD = threading.Thread(target=_watcher_loop, daemon=True)
        _WATCHER_THREAD.start()


def stop_workspace_watcher() -> None:
    _WATCHER_STOP.set()
