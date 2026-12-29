"""本机 Antigravity LanguageServer RPC 引擎驱动（动态绑定书库目录，无硬编码个人路径）。"""
import json
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional, Union

from backend.novel.engines.workspace import choose_project, resolve_workspace_root, selected_model

SAFETY_FILTER_KEYWORDS = (
    "blocked by gemini's filters",
    "blocked by gemini’s filters",
    "trigger by mistake on safe coding",
    "safety policy",
    "content policy violation",
    "violates our safety guidelines",
    "violates our content policy",
    "i cannot fulfill this request due to safety",
    "harmful content",
)

NETWORK_AND_SERVER_ERROR_KEYWORDS = (
    "user location is not supported",
    "503 service unavailable",
    "502 bad gateway",
    "504 gateway timeout",
    "500 internal server error",
    "connection refused",
    "connection reset",
    "socket hang up",
    "proxy error",
    "network error",
    "failed to connect",
    "econnrefused",
    "econnreset",
    "etimedout",
    "ehostunreach",
    "resource has been exhausted",
    "quota exceeded",
    "rate limit exceeded",
    "an internal error has occurred",
    "error communicating with",
    "无法连接到服务器",
    "代理网络连接失败",
    "网络请求超时",
    "套接字操作",
)


def _antigravity_home() -> Path:
    custom = os.environ.get("ANTIGRAVITY_HOME", "").strip()
    if custom:
        return Path(custom)
    return Path.home() / ".gemini" / "antigravity"


def find_language_server_exe() -> Optional[Path]:
    """动态探测本机 Antigravity language_server 可执行文件。"""
    env_path = os.environ.get("ANTIGRAVITY_LANGUAGE_SERVER", "").strip()
    if env_path and Path(env_path).is_file():
        return Path(env_path)
    which = shutil.which("language_server")
    if which and Path(which).is_file():
        return Path(which)
    candidates = [
        Path.home() / "AppData/Local/Programs/antigravity/resources/bin/language_server.exe",
        Path("/usr/local/bin/language_server"),
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def find_antigravity_exe() -> Optional[Path]:
    """动态探测本机 Antigravity 桌面客户端可执行文件。"""
    env_path = os.environ.get("ANTIGRAVITY_EXE", "").strip()
    if env_path and Path(env_path).is_file():
        return Path(env_path)
    which = shutil.which("Antigravity") or shutil.which("antigravity")
    if which and Path(which).is_file():
        return Path(which)
    cand = Path.home() / "AppData/Local/Programs/antigravity/Antigravity.exe"
    return cand if cand.is_file() else None


def daemon_environment() -> dict[str, str]:
    """从当前用户 .gemini/antigravity/daemon/hub_*.json 动态探测运行中的语言服务端口。"""
    daemon_dir = _antigravity_home() / "daemon"
    if not daemon_dir.is_dir():
        raise RuntimeError("Antigravity 语言服务尚未就绪，请启动客户端后重试")
    candidates = sorted(
        daemon_dir.glob("hub_*.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for path in candidates:
        try:
            hub = json.loads(path.read_text(encoding="utf-8-sig"))
            with socket.create_connection(("127.0.0.1", int(hub["httpPort"])), timeout=1):
                env = os.environ.copy()
                env["ANTIGRAVITY_LS_ADDRESS"] = f"127.0.0.1:{hub['httpPort']}"
                env["ANTIGRAVITY_CSRF_TOKEN"] = hub["csrfToken"]
                return env
        except (OSError, ValueError, KeyError):
            continue
    raise RuntimeError("Antigravity 语言服务尚未就绪，请启动客户端后重试")


def is_antigravity_running() -> bool:
    """检查本地 Antigravity 语言服务是否可达。"""
    try:
        daemon_environment()
        return True
    except RuntimeError:
        return False


def ensure_antigravity_running(
    progress_cb: Optional[Callable[[str], None]] = None,
    timeout: int = 15,
) -> tuple[bool, str]:
    """检测并在桌面环境按需拉起本机 Antigravity 客户端。"""
    if is_antigravity_running():
        return True, "Antigravity 客户端及后台语言服务均在线活跃"
    exe = find_antigravity_exe()
    if not exe:
        return False, "未检测到运行中的 Antigravity 语言服务，且未找到本机客户端程序"
    if progress_cb:
        progress_cb("检测到本机 Antigravity 未运行，正在自动拉起客户端...")
    try:
        subprocess.Popen(
            [str(exe)],
            cwd=str(exe.parent),
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        return False, f"拉起 Antigravity 客户端失败：{exc}"
    for sec in range(1, max(1, timeout) + 1):
        time.sleep(1)
        if is_antigravity_running():
            if progress_cb:
                progress_cb("Antigravity 核心语言服务已就绪")
            return True, "已成功自动拉起并连接本机 Antigravity 客户端"
        if progress_cb and sec % 3 == 0:
            progress_cb(f"正在等待 Antigravity 启动初始化 ({sec}/{timeout}s)...")
    return False, "Antigravity 语言服务在等待时间内尚未就绪，请稍后重试"


def invoke(arguments: list[str], timeout: int = 90) -> tuple[str, dict[str, Any]]:
    """调用本地 language_server agentapi 子命令。"""
    exe = find_language_server_exe()
    if not exe:
        raise RuntimeError("未找到本机 Antigravity language_server 程序")
    result = subprocess.run(
        [str(exe), "agentapi", *arguments],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=daemon_environment(),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    output = result.stdout.strip()
    try:
        payload = json.loads(output)
    except ValueError:
        payload = {}
    if result.returncode or payload.get("error"):
        raise RuntimeError(str(payload.get("error") or result.stderr or output)[:1500])
    return output, payload


def rpc(method: str, params: Optional[dict[str, Any]] = None, timeout: int = 30) -> dict[str, Any]:
    """直连本机 LanguageServerService HTTP JSON RPC（显式绕过系统代理）。"""
    env = daemon_environment()
    request = urllib.request.Request(
        "http://" + env["ANTIGRAVITY_LS_ADDRESS"] + "/exa.language_server_pb.LanguageServerService/" + method,
        data=json.dumps(params or {}, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-codeium-csrf-token": env["ANTIGRAVITY_CSRF_TOKEN"]},
    )
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        with error:
            try:
                message = json.load(error).get("message", str(error.code))
            except ValueError:
                message = f"HTTP {error.code}"
        raise RuntimeError("Antigravity 接口错误 " + message) from error


def discover_workspace(
    workspace_root: Union[str, Path],
    workspace_name: Optional[str] = None,
) -> dict[str, Any]:
    """按指定书库目录探测 Antigravity 绑定项目与可用模型列表。"""
    resolved_root = resolve_workspace_root(workspace_root)
    resolved_name = workspace_name or Path(resolved_root).name
    ids = rpc("ListProjects").get("projectIds", [])
    projects = rpc("ReadProjects", {"ids": ids}).get("projects", [])
    project = choose_project(
        projects,
        lambda item: [
            resource.get("folderUri", "")
            for resource in item.get("projectResources", {}).get("resources", [])
        ],
        workspace_root=resolved_root,
        workspace_name=resolved_name,
    )
    configs = (
        rpc("GetUserStatus")
        .get("userStatus", {})
        .get("cascadeModelConfigData", {})
        .get("clientModelConfigs", [])
    )
    models: list[dict[str, Any]] = []
    for config in configs:
        identifier = config.get("modelId")
        model_enum = config.get("modelOrAlias", {}).get("model")
        if not identifier or not model_enum:
            continue
        variant = re.search(r"-(high|medium|low)$", identifier)
        effort = variant.group(1) if variant else "default"
        label = config.get("label", identifier)
        models.append(
            {
                "id": identifier,
                "name": label,
                "label": label,
                "disabled": bool(config.get("disabled")),
                "model_enum": model_enum,
                "default_effort": effort,
                "efforts": [{"id": effort, "name": effort if variant else "模型内置思考"}],
                "is_default": not models,
                "quota_remaining": config.get("quotaInfo", {}).get("remainingFraction"),
            }
        )
    for model in models:
        variant = re.match(r"^(.*)-(high|medium|low)$", model["id"])
        if variant:
            family = variant.group(1)
            choices = {
                other["default_effort"]: other["id"]
                for other in models
                if not other["disabled"]
                and re.match(r"^(.*)-(high|medium|low)$", other["id"])
                and other["id"].rsplit("-", 1)[0] == family
            }
            model["effort_models"] = choices
            model["efforts"] = [{"id": eff, "name": eff} for eff in choices]
    if not any(not model["disabled"] for model in models):
        raise RuntimeError("Antigravity 尚未返回可用模型")
    default_model = next((m["id"] for m in models if not m["disabled"]), "")
    return {
        "id": "antigravity",
        "name": "Antigravity",
        "available": True,
        "project_id": project["id"],
        "workspace": resolved_root,
        "project_name": resolved_name,
        "models": models,
        "default_model": default_model,
        "capabilities": {"images": True, "text": True},
        "permission_mode": "full-access",
        "error": "",
        "reason": "",
    }


def discover(
    workspace_root: Optional[Union[str, Path]] = None,
    workspace_name: Optional[str] = None,
) -> dict[str, Any]:
    """探测 Antigravity 当前绑定工作区及模型目录。"""
    resolved = resolve_workspace_root(workspace_root)
    return discover_workspace(resolved, workspace_name)


def _folder_uri(workspace_root: str) -> str:
    posix = workspace_root.replace("\\", "/")
    if not posix.startswith("/"):
        posix = "/" + posix
    return "file://" + urllib.parse.quote(posix, safe="/:")


def new_conversation(
    prompt: str,
    title: str,
    *,
    workspace_root: Union[str, Path],
    workspace_name: Optional[str] = None,
    model: Optional[str] = None,
    effort: Optional[str] = None,
) -> str:
    """在指定小说书库项目内创建全新 Antigravity 会话并发送首条消息。"""
    resolved_root = resolve_workspace_root(workspace_root)
    catalog = discover_workspace(resolved_root, workspace_name)
    chosen, resolved_effort = selected_model(catalog, model, effort)
    actual_id = chosen.get("effort_models", {}).get(resolved_effort, chosen["id"])
    chosen = next(item for item in catalog["models"] if item["id"] == actual_id)
    project_id = catalog["project_id"]
    response = rpc(
        "StartCascade",
        {
            "source": "CORTEX_TRAJECTORY_SOURCE_AGENT_API",
            "requestedModel": chosen["model_enum"],
            "workspaceUris": [_folder_uri(resolved_root)],
            "projectEnvConfig": {"projectId": project_id},
        },
    )
    conversation_id = response["cascadeId"]
    metadata = rpc("GetConversationMetadata", {"conversationId": conversation_id}).get("metadata", {})
    if metadata.get("projectId") != project_id:
        raise RuntimeError("会话工作区校验失败，任务尚未发送")
    rpc(
        "UpdateConversationAnnotations",
        {
            "cascadeId": conversation_id,
            "annotations": {"title": title, "permissionPreset": "AGENT_PERMISSION_PRESET_TURBO"},
            "mergeAnnotations": True,
        },
    )
    summary = rpc("GetAllCascadeTrajectories").get("trajectorySummaries", {}).get(conversation_id, {})
    if summary.get("annotations", {}).get("permissionPreset") != "AGENT_PERMISSION_PRESET_TURBO":
        raise RuntimeError("会话完全访问权限校验失败，任务尚未发送")
    rpc(
        "SendUserCascadeMessage",
        {
            "cascadeId": conversation_id,
            "items": [{"text": prompt}],
            "cascadeConfig": {"plannerConfig": {"requestedModel": {"model": chosen["model_enum"]}}},
        },
    )
    return conversation_id


def continue_conversation(
    conversation_id: str,
    prompt: str,
    *,
    workspace_root: Union[str, Path],
    workspace_name: Optional[str] = None,
    model: Optional[str] = None,
    effort: Optional[str] = None,
) -> str:
    """校验工作区归属后在已有 Antigravity 会话中续发消息。"""
    resolved_root = resolve_workspace_root(workspace_root)
    catalog = discover_workspace(resolved_root, workspace_name)
    chosen, resolved_effort = selected_model(catalog, model, effort)
    actual_id = chosen.get("effort_models", {}).get(resolved_effort, chosen["id"])
    chosen = next(item for item in catalog["models"] if item["id"] == actual_id)
    metadata = rpc("GetConversationMetadata", {"conversationId": conversation_id}).get("metadata", {})
    summary = rpc("GetAllCascadeTrajectories").get("trajectorySummaries", {}).get(conversation_id, {})
    if (
        metadata.get("projectId") != catalog["project_id"]
        or summary.get("annotations", {}).get("permissionPreset") != "AGENT_PERMISSION_PRESET_TURBO"
    ):
        raise RuntimeError("续接会话的小说工作区或权限校验失败")
    rpc(
        "SendUserCascadeMessage",
        {
            "cascadeId": conversation_id,
            "items": [{"text": prompt}],
            "cascadeConfig": {"plannerConfig": {"requestedModel": {"model": chosen["model_enum"]}}},
        },
    )
    return conversation_id


def read_receipt(path: Union[str, Path]) -> dict[str, Any]:
    """读取并校验执行端落盘的完成回执 JSON。"""
    receipt = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(receipt, dict):
        raise ValueError("执行端完成回执必须为 JSON 对象")
    if receipt.get("error"):
        raise RuntimeError(str(receipt["error"]))
    return receipt


def wait_for_idle(
    conversation_id: str,
    progress: Optional[Callable[[str], None]] = None,
    timeout: int = 1200,
    cancel_check: Optional[Callable[[], None]] = None,
) -> None:
    """等待重启前未完成的会话进入 IDLE 状态。"""
    deadline = time.monotonic() + timeout
    next_report = 0.0
    while time.monotonic() < deadline:
        if cancel_check:
            cancel_check()
        trajectory = rpc("GetCascadeTrajectory", {"cascadeId": conversation_id}, timeout=10)
        if trajectory.get("status") == "CASCADE_RUN_STATUS_IDLE":
            return
        if progress and time.monotonic() >= next_report:
            progress(f"正在恢复会话 {conversation_id}，等待上一轮生成结束后续接")
            next_report = time.monotonic() + 15
        time.sleep(2)
    raise TimeoutError("重启前的 Antigravity 会话仍在运行，请核对桌面端进度")


def wait_for_response(
    conversation_id: str,
    marker: str,
    progress: Optional[Callable[[str], None]] = None,
    timeout: int = 1200,
    cancel_check: Optional[Callable[[], None]] = None,
) -> str:
    """读取指定阶段标记之后的最终纯文本回复，过滤安全拦截与上游错误。"""
    deadline = time.monotonic() + timeout
    next_report = 0.0
    last_activity: Any = None
    disconnected_since: Optional[float] = None
    connection_error: Optional[str] = None
    while time.monotonic() < deadline:
        if cancel_check:
            cancel_check()
        try:
            trajectory = rpc("GetCascadeTrajectory", {"cascadeId": conversation_id}, timeout=10)
            disconnected_since = None
            connection_error = None
        except (OSError, RuntimeError, ValueError) as error:
            disconnected_since = disconnected_since if disconnected_since is not None else time.monotonic()
            connection_error = str(error)
            if time.monotonic() - disconnected_since >= 60:
                raise RuntimeError(f"Antigravity 本地接口持续无法连接，已停止本阶段。{error}") from error
            trajectory = {}
        steps = trajectory.get("trajectory", {}).get("steps", [])
        boundary = next(
            (
                idx
                for idx in range(len(steps) - 1, -1, -1)
                if steps[idx].get("type") == "CORTEX_STEP_TYPE_USER_INPUT"
                and any(
                    marker in item.get("text", "")
                    for item in steps[idx].get("userInput", {}).get("items", [])
                )
            ),
            None,
        )
        if boundary is not None and steps[boundary + 1 :]:
            current = steps[boundary + 1 :]
            last = current[-1]
            activity = (len(current), last.get("status"), last.get("metadata", {}).get("completedAt"))
            if activity != last_activity:
                deadline = time.monotonic() + timeout
                last_activity = activity
            if trajectory.get("status") == "CASCADE_RUN_STATUS_IDLE":
                if last.get("type") == "CORTEX_STEP_TYPE_ERROR_MESSAGE":
                    err_info = last.get("errorMessage", {}).get("error", {})
                    message = (
                        err_info.get("modelErrorMessage")
                        or err_info.get("shortError")
                        or err_info.get("userErrorMessage")
                        or "执行端已终止任务"
                    )
                    raise RuntimeError("Antigravity 执行失败 " + str(message)[:1000])
                response = last.get("plannerResponse", {}).get("response")
                if (
                    isinstance(response, str)
                    and response.strip()
                    and not last.get("plannerResponse", {}).get("toolCalls")
                ):
                    res_str = response.strip()
                    lower = res_str.lower()
                    if any(kw in lower for kw in SAFETY_FILTER_KEYWORDS):
                        raise RuntimeError(f"Antigravity 生成被安全策略拦截: {res_str[:300]}")
                    if len(res_str) < 500 and any(kw in lower for kw in NETWORK_AND_SERVER_ERROR_KEYWORDS):
                        raise RuntimeError(f"Antigravity 上游接口或网络代理临时错误: {res_str[:300]}")
                    return res_str
                raise RuntimeError("Antigravity 本阶段已结束，但未返回完整的正文或 JSON")
        if progress and time.monotonic() >= next_report:
            progress(
                f"Antigravity 本地接口连接中断，正在重连。{connection_error[:300]}"
                if connection_error
                else f"Antigravity 会话 {conversation_id} 正在生成本阶段文本..."
            )
            next_report = time.monotonic() + 15
        time.sleep(2)
    raise TimeoutError(f"Antigravity 阶段长时间未返回新进展，会话 {conversation_id}")


def wait_for_receipt(
    path: Union[str, Path],
    conversation_id: str,
    progress: Optional[Callable[[str], None]] = None,
    timeout: int = 1200,
    cancel_check: Optional[Callable[[], None]] = None,
) -> dict[str, Any]:
    """等待执行端写完目标文件并落盘合法 JSON 回执，缺回执时自动催补一次。"""
    deadline = time.monotonic() + timeout
    next_report = 0.0
    next_status = 0.0
    invalid_receipt = False
    idle_since: Optional[float] = None
    recovery_sent = False
    receipt: Optional[dict[str, Any]] = None
    last_activity: Any = None
    while time.monotonic() < deadline:
        if cancel_check:
            cancel_check()
        if Path(path).is_file():
            try:
                receipt = read_receipt(path)
                invalid_receipt = False
            except (json.JSONDecodeError, OSError):
                invalid_receipt = True
        if time.monotonic() >= next_status:
            next_status = time.monotonic() + 10
            try:
                trajectory = rpc("GetCascadeTrajectory", {"cascadeId": conversation_id}, timeout=5)
            except (RuntimeError, OSError, ValueError):
                trajectory = {}
            idle = trajectory.get("status") == "CASCADE_RUN_STATUS_IDLE"
            if invalid_receipt and idle:
                try:
                    receipt = read_receipt(path)
                except json.JSONDecodeError as error:
                    raise ValueError("执行端已结束，但完成回执不是有效 JSON，请核对本轮成果") from error
            steps = trajectory.get("trajectory", {}).get("steps", [])
            if steps:
                last = steps[-1]
                activity = (
                    trajectory.get("numTotalSteps", len(steps)),
                    last.get("status"),
                    last.get("metadata", {}).get("completedAt"),
                )
                if activity != last_activity:
                    deadline = time.monotonic() + timeout
                    last_activity = activity
            if idle and steps and steps[-1].get("type") == "CORTEX_STEP_TYPE_ERROR_MESSAGE":
                err_info = steps[-1].get("errorMessage", {}).get("error", {})
                message = (
                    err_info.get("modelErrorMessage")
                    or err_info.get("shortError")
                    or err_info.get("userErrorMessage")
                    or "执行端已终止任务"
                )
                raise RuntimeError("Antigravity 执行失败 " + str(message)[:1000])
            if idle and receipt is not None:
                return read_receipt(path)
            if idle and steps and steps[-1].get("type") == "CORTEX_STEP_TYPE_PLANNER_RESPONSE":
                idle_since = idle_since if idle_since is not None else time.monotonic()
                if time.monotonic() - idle_since >= 15:
                    if recovery_sent:
                        raise RuntimeError("Agent 已结束但仍未保存成果回执，已停止等待，请核对本轮文件")
                    rpc(
                        "SendUserCascadeMessage",
                        {
                            "cascadeId": conversation_id,
                            "items": [
                                {
                                    "text": (
                                        f"上一轮尚未完成文件保存和成果回执。请核对原任务，补齐本轮指定成果文件，"
                                        f"并用 JSON 序列化写入回执 {path}。已存在的成果先核对，只补齐原任务，禁止新增下一章或扩大任务范围。"
                                    )
                                }
                            ],
                        },
                    )
                    recovery_sent = True
                    idle_since = None
                    if progress:
                        progress("Agent 已停止回复但缺少成果回执，正在原会话补齐保存与回执（一次）")
            else:
                idle_since = None
        if progress and time.monotonic() >= next_report:
            progress(f"Antigravity 会话 {conversation_id} 正在执行，等待成果校验...")
            next_report = time.monotonic() + 15
        time.sleep(2)
    raise TimeoutError(f"等待成果超时，会话 {conversation_id} 可在 Antigravity 中继续查看")
