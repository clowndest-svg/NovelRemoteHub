"""桌面端与 API 引擎共享的工作区匹配、引擎归一化与模型选择逻辑（无硬编码个人路径）。"""
import ntpath
import os
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Union
from urllib.parse import unquote, urlparse


def resolve_workspace_root(workspace_root: Optional[Union[str, Path]] = None) -> str:
    """解析小说工作区根目录，仅使用显式参数或环境变量，禁止隐式硬编码个人路径。"""
    raw = workspace_root if workspace_root is not None else os.environ.get("NOVEL_HUB_BOOKS_DIR", "")
    text = str(raw).strip()
    if not text:
        raise ValueError("未指定小说书库工作区目录（workspace_root）")
    return str(Path(text).resolve())


def normalized_path(value: Union[str, Path]) -> str:
    """规范化本地路径与 file:// URI，兼容 Windows 盘符大小写差异。"""
    text = unquote(str(value))
    if text.startswith("file:"):
        text = urlparse(text).path
        if len(text) > 2 and text[0] == "/" and text[2] == ":":
            text = text[1:]
    if os.name == "nt":
        return ntpath.normcase(ntpath.normpath(text))
    return os.path.normpath(text)


def is_workspace(value: Union[str, Path], workspace_root: Union[str, Path]) -> bool:
    """判断给定路径是否与当前绑定的小说书库目录一致。"""
    return normalized_path(value) == normalized_path(workspace_root)


def choose_project(
    projects: Iterable[dict[str, Any]],
    roots: Callable[[dict[str, Any]], Iterable[str]],
    *,
    workspace_root: Union[str, Path],
    workspace_name: Optional[str] = None,
) -> dict[str, Any]:
    """在桌面客户端项目列表中匹配唯一绑定到 workspace_root 的小说项目。"""
    resolved_root = resolve_workspace_root(workspace_root)
    expected_name = workspace_name or Path(resolved_root).name
    target = normalized_path(resolved_root)
    project_list = list(projects)

    # 优先精确匹配项目名 + 根目录
    exact_matches = [
        project
        for project in project_list
        if project.get("name") == expected_name
        and any(normalized_path(path) == target for path in roots(project))
    ]
    if len(exact_matches) == 1:
        return exact_matches[0]

    # 若项目自定义了别名，但根目录唯一精确命中，也允许安全绑定
    if not exact_matches:
        root_matches = [
            project
            for project in project_list
            if any(normalized_path(path) == target for path in roots(project))
        ]
        if len(root_matches) == 1:
            return root_matches[0]

    raise RuntimeError(f"请在桌面客户端保留唯一的“{expected_name}”项目，并绑定 {resolved_root}")


def canonical_engine(value: Optional[str]) -> str:
    """将引擎别名归一化为 antigravity / codex / deepseek 三种标准值。"""
    if not value:
        return "antigravity"
    normalized = str(value).strip().lower()
    if normalized in ("antigravity", "antigravity_pro", "sop_engine", "gemini_pro_direct"):
        return "antigravity"
    if normalized in ("codex", "chatgpt"):
        return "codex"
    if normalized in ("deepseek", "ds", "deepseek_chat", "deepseek_reasoner"):
        return "deepseek"
    raise ValueError(f"未知执行类型：{value}，请重新选择")


def selected_model(
    catalog: dict[str, Any],
    model_id: Optional[str] = None,
    effort: Optional[str] = None,
) -> tuple[dict[str, Any], str]:
    """按目录校验并解析选定的模型与思考等级。"""
    models = [model for model in catalog.get("models", []) if not model.get("disabled")]
    if not catalog.get("available") or not models:
        raise ValueError(catalog.get("error") or catalog.get("reason") or "当前执行引擎尚未连接，请刷新模型列表")
    if model_id:
        model = next((item for item in models if item.get("id") == model_id), None)
    else:
        model = next((item for item in models if item.get("is_default")), models[0])
    if not model:
        raise ValueError("所选模型已不可用，请刷新模型列表")
    resolved_effort = effort or model.get("default_effort", "default")
    valid_efforts = [item["id"] for item in model.get("efforts", []) if isinstance(item, dict) and "id" in item]
    if valid_efforts and resolved_effort not in valid_efforts:
        raise ValueError("所选模型不支持此思考等级，请重新选择")
    return model, str(resolved_effort)
