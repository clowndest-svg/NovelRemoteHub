"""DeepSeek 官方直连 API 客户端与创作引擎（含 SSRF 校验与思维链支持）。"""
import ipaddress
import json
import os
import re
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional, Union

DEFAULT_BASE_URL = "https://api.deepseek.com"
_DEFAULT_ALLOWED_HOSTS = frozenset({"api.deepseek.com"})

# 官方最新模型目录（同时提供 name 与 label 便于前端统一渲染）
DEEPSEEK_MODELS: list[dict[str, Any]] = [
    {
        "id": "deepseek-flash",
        "name": "deepseek-flash (DeepSeek-V4.1-Flash 官方主力 · 1M 上下文)",
        "label": "deepseek-flash (DeepSeek-V4.1-Flash 官方主力 · 1M 上下文)",
        "version": "DeepSeek-V4.1-Flash-1017",
        "is_default": True,
        "disabled": False,
        "efforts": [
            {"id": "high", "name": "深度思考模式 (High)"},
            {"id": "max", "name": "极限推演思考 (Max)"},
            {"id": "low", "name": "快速思考模式 (Low)"},
            {"id": "none", "name": "非思考极速创作 (关闭 Thinking)"},
        ],
        "default_effort": "high",
        "context_window": 1000000,
        "max_output_tokens": 393216,
        "input_modalities": ["text", "image"],
        "output_modalities": ["text"],
    },
    {
        "id": "deepseek-v4-pro",
        "name": "deepseek-v4-pro (DeepSeek-V4-Pro 旗舰专业 · 宏大世界观推演)",
        "label": "deepseek-v4-pro (DeepSeek-V4-Pro 旗舰专业 · 宏大世界观推演)",
        "version": "DeepSeek-V4-Pro-0813",
        "is_default": False,
        "disabled": False,
        "efforts": [
            {"id": "high", "name": "旗舰深度推演 (High)"},
            {"id": "max", "name": "极限宏大推演 (Max)"},
            {"id": "low", "name": "快速专业推理 (Low)"},
            {"id": "none", "name": "旗舰标准创作 (关闭 Thinking)"},
        ],
        "default_effort": "high",
        "context_window": 1000000,
        "max_output_tokens": 393216,
        "input_modalities": ["text"],
        "output_modalities": ["text"],
    },
]


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁止请求重定向至第三方地址，防止 API Key 泄露或 SSRF 绕过。"""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        raise urllib.error.HTTPError(req.full_url, code, "禁止重定向至其他地址", headers, fp)


def _is_public_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return bool(
        addr.is_global
        and not addr.is_private
        and not addr.is_loopback
        and not addr.is_link_local
        and not addr.is_multicast
        and not addr.is_reserved
        and not addr.is_unspecified
    )


def _normalize_base_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    path = parsed.path.rstrip("/")
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{path}"


def allowed_deepseek_hosts() -> set[str]:
    """返回允许直连的 DeepSeek 服务域名白名单。"""
    hosts = set(_DEFAULT_ALLOWED_HOSTS)
    extra = os.environ.get("DEEPSEEK_ALLOWED_HOSTS", "")
    for item in extra.split(","):
        cleaned = item.strip().lower()
        if cleaned:
            hosts.add(cleaned)
    return hosts


def validate_deepseek_base_url(
    raw_url: str,
    *,
    saved_base_url: str = "",
    using_saved_key: bool = False,
    resolve_dns: bool = True,
    skip_dns_for_allowed: bool = True,
) -> str:
    """校验 DeepSeek 服务地址，防止 SSRF 与已保存 API Key 两步外泄。"""
    candidate = (raw_url or saved_base_url or DEFAULT_BASE_URL).strip().rstrip("/")
    parsed = urllib.parse.urlparse(candidate)
    if parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("DeepSeek 服务地址必须为合法的 HTTPS URL")
    host = parsed.hostname.lower()
    allowed = allowed_deepseek_hosts()

    if using_saved_key:
        norm_cand = _normalize_base_url(candidate)
        norm_saved = _normalize_base_url(saved_base_url) if saved_base_url.strip() else ""
        if host not in allowed and (not norm_saved or norm_cand != norm_saved):
            raise ValueError("使用已保存密钥时禁止将请求发送至未授权服务地址")

    if host == "localhost" or host.endswith(".local") or host.endswith(".internal"):
        raise ValueError("禁止向内网或本机地址发起探测请求")

    is_ip_literal = False
    try:
        ipaddress.ip_address(host)
        is_ip_literal = True
    except ValueError:
        is_ip_literal = False

    if is_ip_literal and not _is_public_ip(host):
        raise ValueError("禁止向私网、回环或链路本地 IP 发起探测请求")

    if resolve_dns and not is_ip_literal and not (skip_dns_for_allowed and host in allowed):
        port = parsed.port or 443
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ValueError("无法解析服务地址域名") from exc
        if not infos:
            raise ValueError("无法解析服务地址域名")
        for info in infos:
            ip_str = str(info[4][0])
            if not _is_public_ip(ip_str):
                raise ValueError("服务地址解析到内网或保留 IP，已拦截")

    return candidate


def normalize_model(model_name: Optional[str]) -> str:
    """将模型别名归一化为 DeepSeek 官方标准模型 ID。"""
    if not model_name:
        return "deepseek-flash"
    lowered = str(model_name).strip().lower()
    if lowered in ("deepseek-flash", "deepseek-v4-flash", "deepseek-v4-flash-vision-exp", "deepseek-chat"):
        return "deepseek-flash"
    if lowered in ("deepseek-v4-pro", "deepseek-reasoner", "deepseek-r1"):
        return "deepseek-v4-pro"
    return "deepseek-flash"


def get_deepseek_config(config_dir: Optional[Union[str, Path]] = None) -> dict[str, Any]:
    """读取 DeepSeek 配置（优先用户设置，缺省回退环境变量）。"""
    from backend.novel.manager import get_user_settings

    settings = get_user_settings(config_dir)
    api_key = str(settings.get("deepseek_api_key") or os.environ.get("DEEPSEEK_API_KEY", "")).strip()
    enabled = bool(settings.get("deepseek_enabled", False)) and bool(api_key)
    base_url = str(
        settings.get("deepseek_base_url") or os.environ.get("DEEPSEEK_BASE_URL", DEFAULT_BASE_URL)
    ).strip().rstrip("/")
    return {
        "enabled": enabled,
        "api_key": api_key,
        "base_url": base_url or DEFAULT_BASE_URL,
        "default_model": normalize_model(settings.get("deepseek_default_model", "deepseek-flash")),
    }


def test_api_key(
    api_key: str,
    base_url: Optional[str] = None,
    *,
    validate_url: bool = True,
    saved_base_url: str = "",
    using_saved_key: bool = False,
) -> tuple[bool, str]:
    """通过官方 GET /user/balance 校验 API Key 有效性与账户余额。"""
    if not isinstance(api_key, str) or not api_key.strip():
        return False, "API Key 不能为空"
    target_base = (base_url or DEFAULT_BASE_URL).strip().rstrip("/")
    if validate_url:
        target_base = validate_deepseek_base_url(
            target_base,
            saved_base_url=saved_base_url,
            using_saved_key=using_saved_key,
            resolve_dns=True,
            skip_dns_for_allowed=True,
        )
    request = urllib.request.Request(
        f"{target_base}/user/balance",
        headers={"Authorization": "Bearer " + api_key.strip()},
    )
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        _NoRedirectHandler(),
    )
    try:
        with opener.open(request, timeout=12) as response:
            result = json.load(response)
        balances = result.get("balance_infos", [])
        detail = "；".join(
            f"{item.get('currency', '')} {item.get('total_balance', '0')}"
            for item in balances
            if isinstance(item, dict)
        )
        available = result.get("is_available") is True
        prefix = "DeepSeek 认证成功，账户正常可用" if available else "DeepSeek 认证成功，账户余额不足"
        return available, prefix + (f"，总余额 {detail}" if detail else "")
    except urllib.error.HTTPError as error:
        with error:
            return False, f"余额查询失败，HTTP {error.code}，请检查密钥与服务地址"
    except (OSError, ValueError):
        return False, "余额查询失败，请检查网络与服务地址"


def discover(
    config_dir: Optional[Union[str, Path]] = None,
    workspace_root: Optional[Union[str, Path]] = None,
) -> dict[str, Any]:
    """探测 DeepSeek 引擎状态并返回标准模型目录（不硬编码本地路径）。"""
    cfg = get_deepseek_config(config_dir)
    if not cfg["enabled"]:
        msg = "DeepSeek 官方 API 未启用，请在系统设置中开启并填入 API Key。"
        return {
            "id": "deepseek",
            "name": "DeepSeek (官方直连 API)",
            "available": False,
            "models": [],
            "default_model": "deepseek-flash",
            "error": msg,
            "reason": msg,
            "capabilities": {"text": True, "images": False},
        }
    ws_text = str(Path(workspace_root).resolve()) if workspace_root else ""
    return {
        "id": "deepseek",
        "name": "DeepSeek (官方直连 API)",
        "available": True,
        "models": DEEPSEEK_MODELS,
        "default_model": cfg["default_model"],
        "workspace": ws_text,
        "project_name": Path(ws_text).name if ws_text else "",
        "capabilities": {"text": True, "images": False},
        "permission_mode": "full-access",
        "error": "",
        "reason": "",
    }


def generate_content(
    prompt: str,
    model: str = "deepseek-flash",
    effort: str = "high",
    system_prompt: Optional[str] = None,
    config_dir: Optional[Union[str, Path]] = None,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> tuple[str, str]:
    """调用 DeepSeek Chat Completions API，支持 Thinking Mode 与思维链捕获。"""
    cfg = get_deepseek_config(config_dir)
    if not cfg["enabled"]:
        raise ValueError("DeepSeek API Key 未配置，请在系统设置中开启并填入密钥")

    target_base = validate_deepseek_base_url(
        cfg["base_url"],
        saved_base_url=cfg["base_url"],
        using_saved_key=True,
        resolve_dns=True,
        skip_dns_for_allowed=True,
    )
    target_model = normalize_model(model or cfg["default_model"])
    url = f"{target_base}/chat/completions"
    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    payload: dict[str, Any] = {
        "model": target_model,
        "messages": messages,
        "stream": False,
        "max_tokens": 16384,
    }
    if effort == "none":
        payload["thinking"] = {"type": "disabled"}
        payload["temperature"] = 0.95
    else:
        payload["thinking"] = {"type": "enabled"}
        payload["reasoning_effort"] = effort if effort in ("low", "high", "max") else "high"
        payload["top_p"] = 1.0

    if progress_cb:
        effort_names = {
            "high": "深度思考模式 (High)",
            "max": "极限推演模式 (Max)",
            "low": "快速思考模式 (Low)",
            "none": "非思考极速创作",
        }
        tag = effort_names.get(effort, "深度思考模式")
        progress_cb(f"已连接 DeepSeek 官方 API，正在调用 {target_model}（{tag}）构思并撰写...")

    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {cfg['api_key']}",
            "User-Agent": "MoshuShuge/1.0",
        },
    )
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        _NoRedirectHandler(),
    )
    with opener.open(req, timeout=300) as resp:
        res = json.loads(resp.read().decode("utf-8"))
    choices = res.get("choices", [])
    if not choices:
        raise RuntimeError("DeepSeek 未返回有效结果")
    if choices[0].get("finish_reason") not in (None, "stop"):
        raise RuntimeError("模型返回未完成内容，原因：" + str(choices[0].get("finish_reason")))
    msg = choices[0].get("message", {})
    reasoning = str(msg.get("reasoning_content") or "")
    content = msg.get("content", "")
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("DeepSeek 返回正文为空")
    return content, reasoning


def writing_material(
    book_root: Union[str, Path],
    config_dir: Optional[Union[str, Path]] = None,
    query: str = "作品整体发展",
    model: str = "deepseek-flash",
    effort: str = "high",
    progress_cb: Optional[Callable[[str], None]] = None,
) -> tuple[str, int, list[str], dict[str, Any]]:
    """为单条创作/推演指令组装当前作品的记忆与历史溯源资料。"""
    from backend.novel import manager as novel_manager
    from backend.novel import story_memory

    preferences = novel_manager.get_user_settings(config_dir)
    files = novel_manager.chapter_files(book_root)
    number = (
        max(
            (
                int(match.group(1))
                for filename in files
                if (match := re.search(r"第(\d+)章", Path(filename).name))
            ),
            default=0,
        )
        + 1
    )

    def _generate(prompt: str) -> str:
        return generate_content(prompt, model, effort, config_dir=config_dir, progress_cb=progress_cb)[0]

    material = story_memory.instruction_material(
        Path(book_root).resolve(),
        query,
        preferences,
        _generate,
        progress_cb or (lambda _msg: None),
    )
    return material, number, files, preferences


def write_serial_chapters(
    book_root: Union[str, Path],
    book_id: str,
    count: int = 1,
    user_prompt: str = "",
    model: str = "deepseek-flash",
    effort: str = "high",
    config_dir: Optional[Union[str, Path]] = None,
    progress_cb: Optional[Callable[[str], None]] = None,
    write_lock: Any = None,
    on_chapter: Optional[Callable[[str], None]] = None,
    auto_ensure_outline: Optional[bool] = None,
    preferences_snapshot: Optional[dict[str, Any]] = None,
    cancel_check: Optional[Callable[[], None]] = None,
) -> tuple[bool, str, Optional[str]]:
    """使用 DeepSeek API 执行连载章节的草稿→审稿→修订→原子发布闭环。"""
    from backend.novel import manager as novel_manager
    from backend.novel import story_memory

    preferences = (
        dict(preferences_snapshot)
        if preferences_snapshot is not None
        else novel_manager.get_user_settings(config_dir)
    )
    if auto_ensure_outline is not None:
        preferences["auto_ensure_outline"] = auto_ensure_outline

    def _generate(prompt: str) -> str:
        if cancel_check:
            cancel_check()
        content, _ = generate_content(
            prompt,
            model,
            effort,
            "遵循作品来源与任务要求。结构化阶段仅返回要求的 JSON。",
            config_dir,
            progress_cb,
        )
        if cancel_check:
            cancel_check()
        return content

    return story_memory.write_chapters(
        book_root,
        count,
        user_prompt,
        preferences,
        _generate,
        progress_cb or (lambda _msg: None),
        write_lock=write_lock,
        on_chapter=on_chapter,
        cancel_check=cancel_check,
    )


def execute_instruction(
    book_root: Union[str, Path],
    book_id: str,
    user_prompt: str,
    model: str = "deepseek-flash",
    effort: str = "high",
    config_dir: Optional[Union[str, Path]] = None,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> tuple[bool, str]:
    """执行自由创作/推演指令并返回生成文本。"""
    material, _, _, _ = writing_material(book_root, config_dir, user_prompt, model, effort, progress_cb)
    content, _ = generate_content(
        f"【作品资料与前章】\n{material}\n【作者要求】\n{user_prompt}",
        model,
        effort,
        f"你正在辅助创作《{book_id}》，严格遵循本书题材、人物与设定。",
        config_dir,
        progress_cb,
    )
    return True, content
