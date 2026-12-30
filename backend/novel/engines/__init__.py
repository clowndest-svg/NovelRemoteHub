"""本地三引擎统一发现与调度门面（DeepSeek / Antigravity / Codex）。"""
import time
from pathlib import Path
from typing import Any, Callable, Optional, Union

from backend.novel import bridge_store
from backend.novel.engines import antigravity, codex, deepseek
from backend.novel.engines.workspace import (
    canonical_engine,
    choose_project,
    is_workspace,
    normalized_path,
    resolve_workspace_root,
    selected_model,
)

CLOUD_BRIDGE_OFFLINE_REASON = "Windows 电脑桌面端当前离线，请打开电脑上的「墨枢书阁」并保持云端桥接在线。"


def catalog(
    workspace_root: Union[str, Path],
    config_dir: Optional[Union[str, Path]] = None,
    *,
    include_unavailable_deepseek: bool = True,
    is_cloud: bool = False,
    user_settings: Optional[dict[str, Any]] = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """统一探测本机或云端 DeepSeek / Antigravity / Codex 三引擎可用状态与模型列表。"""
    _ = (user_settings, force_refresh)
    resolved_root = resolve_workspace_root(workspace_root)
    engines_list: list[dict[str, Any]] = []

    try:
        ds = deepseek.discover(config_dir=config_dir, workspace_root=resolved_root)
        if ds.get("available") or include_unavailable_deepseek:
            engines_list.append(ds)
    except Exception as error:
        if include_unavailable_deepseek:
            msg = str(error)[:500]
            engines_list.append(
                {
                    "id": "deepseek",
                    "name": "DeepSeek (官方直连 API)",
                    "available": False,
                    "models": [],
                    "default_model": "deepseek-flash",
                    "error": msg,
                    "reason": msg,
                }
            )

    bridge_online = bridge_store.is_online() if is_cloud else False
    remote_map: dict[str, dict[str, Any]] = {}
    if is_cloud and bridge_online:
        for item in bridge_store.sanitize_engine_payload(bridge_store.get_engines()):
            remote_map[str(item.get("id") or "").lower()] = item

    for identifier, name, discover_fn in (
        ("antigravity", "Antigravity", lambda: antigravity.discover(workspace_root=resolved_root)),
        ("codex", "ChatGPT（Codex）", lambda: codex.CLIENT.discover(workspace_root=resolved_root)),
    ):
        if is_cloud:
            if bridge_online:
                remote_item = dict(remote_map.get(identifier) or {})
                if remote_item:
                    remote_item.setdefault("id", identifier)
                    remote_item.setdefault("name", name)
                    remote_item["remote_desktop"] = True
                    remote_item["desktop_only"] = False
                    remote_item["bridge_online"] = True
                    engines_list.append(remote_item)
                else:
                    msg = f"{name} 正在等待电脑端上报状态"
                    engines_list.append(
                        {
                            "id": identifier,
                            "name": name,
                            "available": False,
                            "remote_desktop": True,
                            "desktop_only": False,
                            "bridge_online": True,
                            "models": [],
                            "default_model": "",
                            "error": msg,
                            "reason": msg,
                        }
                    )
            else:
                engines_list.append(
                    {
                        "id": identifier,
                        "name": name,
                        "available": False,
                        "remote_desktop": True,
                        "desktop_only": False,
                        "bridge_online": False,
                        "models": [],
                        "default_model": "",
                        "error": CLOUD_BRIDGE_OFFLINE_REASON,
                        "reason": CLOUD_BRIDGE_OFFLINE_REASON,
                    }
                )
            continue
        try:
            item = discover_fn()
            item.setdefault("desktop_only", False)
            engines_list.append(item)
        except Exception as error:
            msg = str(error)[:500]
            engines_list.append(
                {
                    "id": identifier,
                    "name": name,
                    "available": False,
                    "desktop_only": False,
                    "models": [],
                    "default_model": "",
                    "error": msg,
                    "reason": msg,
                }
            )

    result: dict[str, Any] = {
        "engines": engines_list,
        "updated_at": time.time(),
        "is_cloud": bool(is_cloud),
    }
    if is_cloud:
        status = bridge_store.get_status()
        result["bridge"] = {
            "online": bool(status.get("online")),
            "paired": bool(status.get("paired")),
            "desktop_name": str(status.get("desktop_name") or ""),
            "last_seen_at": float(status.get("last_seen_at") or 0.0),
        }
    return result


def new_conversation(
    prompt: str,
    title: str,
    *,
    workspace_root: Union[str, Path],
    model: Optional[str] = None,
    engine: str = "antigravity",
    effort: Optional[str] = None,
) -> str:
    """按引擎类型创建新的桌面智能体会话。"""
    resolved_engine = canonical_engine(engine)
    if resolved_engine == "codex":
        return codex.CLIENT.new_conversation(
            prompt, title, workspace_root=workspace_root, model=model, effort=effort
        )
    return antigravity.new_conversation(
        prompt, title, workspace_root=workspace_root, model=model, effort=effort
    )


def continue_conversation(
    conversation: str,
    prompt: str,
    *,
    workspace_root: Union[str, Path],
    model: Optional[str] = None,
    engine: str = "antigravity",
    effort: Optional[str] = None,
) -> str:
    """在已有桌面智能体会话中继续发送指令。"""
    resolved_engine = canonical_engine(engine)
    if resolved_engine == "codex":
        return codex.CLIENT.continue_conversation(
            conversation, prompt, workspace_root=workspace_root, model=model, effort=effort
        )
    return antigravity.continue_conversation(
        conversation, prompt, workspace_root=workspace_root, model=model, effort=effort
    )


def wait_for_receipt(
    path: Union[str, Path],
    conversation: str,
    progress: Optional[Callable[[str], None]] = None,
    engine: str = "antigravity",
    timeout: int = 1200,
    cancel_check: Optional[Callable[[], None]] = None,
) -> dict[str, Any]:
    """等待桌面智能体落盘成果回执并返回解析结果。"""
    if canonical_engine(engine) == "codex":
        codex.CLIENT.wait(conversation, progress, timeout, cancel_check=cancel_check)
        return antigravity.read_receipt(path)
    return antigravity.wait_for_receipt(path, conversation, progress, timeout, cancel_check=cancel_check)


__all__ = [
    "antigravity",
    "codex",
    "deepseek",
    "catalog",
    "canonical_engine",
    "choose_project",
    "continue_conversation",
    "is_workspace",
    "new_conversation",
    "normalized_path",
    "resolve_workspace_root",
    "selected_model",
    "wait_for_receipt",
]
