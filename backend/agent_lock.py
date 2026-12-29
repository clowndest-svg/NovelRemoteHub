import json
import os
import time
from pathlib import Path
from typing import Any

from backend.config import DATA_DIR, IS_CLOUD, NOVEL_DATA_DIR

if IS_CLOUD:
    LOCK_FILE = DATA_DIR / ".shared-locks" / "desktop_agent.lock"
else:
    LOCK_FILE = NOVEL_DATA_DIR / ".shared-locks" / "desktop_agent.lock"


def get_lock_status(stale_seconds: float = 1800.0) -> dict[str, Any]:
    if not LOCK_FILE.exists():
        return {"busy": False, "owner": "", "task": "", "age_sec": 0}
    try:
        data = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
        age = time.time() - float(data.get("heartbeat", data.get("started_at", 0)))
        if age > stale_seconds:
            return {"busy": False, "owner": "", "task": "", "age_sec": age, "stale": True}
        return {
            "busy": True,
            "owner": data.get("owner", "unknown"),
            "task": data.get("task", ""),
            "pid": data.get("pid", 0),
            "age_sec": round(age, 1),
        }
    except Exception:
        return {"busy": False, "owner": "", "task": "", "age_sec": 0}


def acquire_agent_lock(owner: str, task_desc: str, stale_seconds: float = 1800.0) -> dict[str, Any]:
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    status = get_lock_status(stale_seconds=stale_seconds)
    if status["busy"] and status.get("owner") != owner:
        raise RuntimeError(
            f"桌面 AI 客户端当前正被「{status['owner']}」占用（任务：{status['task']}），已安全排队避免冲突，请等待其完成后再启动。"
        )
    payload = {
        "owner": owner,
        "task": task_desc,
        "pid": os.getpid(),
        "started_at": time.time(),
        "heartbeat": time.time(),
    }
    LOCK_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def release_agent_lock(owner: str) -> None:
    if not LOCK_FILE.exists():
        return
    try:
        data = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
        if data.get("owner") == owner:
            LOCK_FILE.unlink(missing_ok=True)
    except Exception:
        pass
