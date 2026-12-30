"""写前细纲完备性预检、自动补纲与直连进程内 task_runner 的每日自动连更管理器。"""
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional, Union

from backend import config as app_config
from backend.novel import bridge_store
from backend.novel import engines as engine_facade
from backend.novel import manager as novel_manager
from backend.novel.engines.workspace import canonical_engine
from backend.novel.storage import atomic_json, atomic_write

STATUS_FILE_NAME = "auto_write_status.json"
PIPELINE_LOCK = threading.Lock()


def get_status_file_path(data_dir: Union[str, Path]) -> Path:
    return Path(data_dir).resolve() / STATUS_FILE_NAME


def load_auto_write_status(data_dir: Union[str, Path]) -> dict[str, Any]:
    """读取每日自动连更状态文件。"""
    path = get_status_file_path(data_dir)
    defaults: dict[str, Any] = {
        "enabled": False,
        "status": "disabled",
        "last_run_date": "",
        "last_run_time": 0,
        "active_engine": "",
        "probe_reports": {},
        "message": "每日自动续写未开启（可在系统设置中手动开启）",
        "novel_reports": {},
        "history": [],
    }
    if path.is_file():
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                defaults.update(saved)
        except (OSError, ValueError):
            pass
    return defaults


def save_auto_write_status(status: dict[str, Any], data_dir: Union[str, Path]) -> dict[str, Any]:
    path = get_status_file_path(data_dir)
    atomic_json(path, status)
    return status


def probe_engine_health(
    engine_id: str,
    *,
    config_dir: Optional[Union[str, Path]] = None,
    workspace_root: Optional[Union[str, Path]] = None,
    engine_catalog: Optional[dict[str, Any]] = None,
    is_cloud: Optional[bool] = None,
) -> tuple[bool, str, dict[str, Any]]:
    """探测 DeepSeek / Antigravity / Codex 引擎可用性（云端模式联动电脑端桥接状态）。"""
    eng = (engine_id or "").strip().lower()
    resolved_cloud = bool(app_config.IS_CLOUD if is_cloud is None else is_cloud)

    if eng == "deepseek":
        try:
            ds_cfg = engine_facade.deepseek.get_deepseek_config(config_dir)
            api_key = str(ds_cfg.get("api_key") or "").strip()
            if not ds_cfg.get("enabled") or not api_key:
                return False, "未启用或未配置 DeepSeek 官方 API Key", {"error": "missing_api_key"}
            ok, msg = engine_facade.deepseek.test_api_key(
                api_key,
                ds_cfg.get("base_url"),
                saved_base_url=str(ds_cfg.get("base_url") or ""),
                using_saved_key=True,
            )
            return ok, msg, {"api_test_msg": msg}
        except Exception as exc:
            return False, f"DeepSeek 接口探测异常：{exc}", {"error": str(exc)}

    if eng in ("antigravity", "codex"):
        if engine_catalog is not None:
            entry = next((item for item in engine_catalog.get("engines", []) if item.get("id") == eng), None)
            if entry and entry.get("available"):
                suffix = "桌面端在线就绪" if (entry.get("remote_desktop") or resolved_cloud) else "本机在线就绪"
                return True, f"{entry.get('name', eng)} {suffix}", {"models_count": len(entry.get("models", []))}
            reason = (entry or {}).get("error") or (entry or {}).get("reason") or f"{eng} 桌面客户端未连接"
            return False, str(reason), {"available": False}
        if resolved_cloud:
            if not bridge_store.is_online():
                return (
                    False,
                    engine_facade.CLOUD_BRIDGE_OFFLINE_REASON,
                    {"available": False, "bridge_online": False},
                )
            entry = next(
                (item for item in bridge_store.get_engines() if str(item.get("id") or "").lower() == eng),
                None,
            )
            if entry and entry.get("available"):
                return (
                    True,
                    f"{entry.get('name', eng)} 桌面端在线就绪",
                    {"models_count": len(entry.get("models", [])), "bridge_online": True},
                )
            reason = (entry or {}).get("reason") or (entry or {}).get("error") or f"{eng} 桌面端当前未就绪"
            return False, str(reason), {"available": False, "bridge_online": True}
        if not workspace_root:
            return False, f"缺少书库目录，无法探测 {eng}", {"available": False}
        try:
            if eng == "antigravity":
                info = engine_facade.antigravity.discover(workspace_root=workspace_root)
            else:
                info = engine_facade.codex.CLIENT.discover(workspace_root=workspace_root)
            return True, f"{info.get('name', eng)} 本机在线就绪", {"models_count": len(info.get("models", []))}
        except Exception as exc:
            return False, str(exc)[:300], {"available": False, "error": str(exc)[:300]}

    return False, f"未知或不支持的引擎类型：{engine_id}", {}


def evaluate_engine_ladder(
    order: Optional[list[str]] = None,
    fallback_enabled: bool = True,
    *,
    config_dir: Optional[Union[str, Path]] = None,
    workspace_root: Optional[Union[str, Path]] = None,
    engine_catalog: Optional[dict[str, Any]] = None,
    is_cloud: Optional[bool] = None,
) -> tuple[Optional[str], dict[str, Any]]:
    """按优先级梯队探测引擎健康度，返回首个可用引擎及完整诊断报告。"""
    ladder = list(order) if order else ["antigravity", "codex", "deepseek"]
    targets = ladder if fallback_enabled else ladder[:1]
    probe_reports: dict[str, Any] = {}
    chosen_engine: Optional[str] = None

    for eng in targets:
        eng_clean = eng.strip().lower()
        ok, msg, details = probe_engine_health(
            eng_clean,
            config_dir=config_dir,
            workspace_root=workspace_root,
            engine_catalog=engine_catalog,
            is_cloud=is_cloud,
        )
        probe_reports[eng_clean] = {
            "ok": ok,
            "message": msg,
            "timestamp": time.time(),
            "details": details,
        }
        if ok and not chosen_engine:
            chosen_engine = eng_clean
            if not fallback_enabled:
                break

    return chosen_engine, probe_reports


def inspect_book_outlines(
    book_root: Union[str, Path],
    start_chapter: int,
    count: int,
) -> dict[str, Any]:
    """通读 00_设定集/*.md，检查 [start_chapter, start_chapter + count - 1] 的分章细纲完备性。"""
    count = novel_manager.validate_chapter_count(int(count))
    book_path = Path(book_root)
    settings_dir = book_path / "00_设定集"
    target_chapters = list(range(start_chapter, start_chapter + count))

    if not settings_dir.is_dir():
        return {
            "ready": False,
            "missing_chapters": target_chapters,
            "covered_count": 0,
            "outline_file": None,
            "summary": f"缺少 00_设定集 目录，缺失第 {target_chapters[0]}~{target_chapters[-1]} 章细纲",
            "details": [{"chapter": c, "present": False} for c in target_chapters],
        }

    setting_files = sorted(settings_dir.glob("*.md"))
    combined_text = ""
    preferred_outline_file: Optional[str] = None

    for path in setting_files:
        try:
            content = path.read_text(encoding="utf-8-sig")
            combined_text += "\n" + content
            if "细纲" in path.name or "大纲" in path.name:
                if not preferred_outline_file or "03_" in path.name:
                    preferred_outline_file = str(path)
        except OSError:
            continue

    if not preferred_outline_file and setting_files:
        preferred_outline_file = str(setting_files[0])

    missing: list[int] = []
    details: list[dict[str, Any]] = []
    for chap_num in target_chapters:
        pattern = rf"(?m)(?:^|[^\d])第0*{chap_num}章(?:[^\d]|$)"
        found = bool(re.search(pattern, combined_text))
        details.append({"chapter": chap_num, "present": found})
        if not found:
            missing.append(chap_num)

    covered = count - len(missing)
    summary = (
        f"第 {target_chapters[0]}~{target_chapters[-1]} 章细纲齐备（{covered}/{count}）"
        if not missing
        else f"缺失 {len(missing)} 章细纲：{', '.join(f'第{c}章' for c in missing[:10])}"
    )
    return {
        "ready": len(missing) == 0,
        "missing_chapters": missing,
        "covered_count": covered,
        "outline_file": preferred_outline_file,
        "summary": summary,
        "details": details,
    }


def generate_and_append_outlines(
    book_root: Union[str, Path],
    book_id: str,
    missing_chapters: list[int],
    generate_func: Callable[[str], str],
) -> tuple[bool, str]:
    """为缺失章节自动推演分章细纲并原子追加写回设定集文档。"""
    if not missing_chapters:
        return True, "细纲已齐备，无需补全"

    book_path = Path(book_root).resolve()
    settings_dir = book_path / "00_设定集"
    settings_dir.mkdir(parents=True, exist_ok=True)

    existing_materials: list[str] = []
    for path in sorted(settings_dir.glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8-sig").strip()
            if text:
                existing_materials.append(f"【设定文档 {path.name}】\n{text}")
        except OSError:
            continue

    materials_str = "\n\n".join(existing_materials)
    min_chap = min(missing_chapters)
    max_chap = max(missing_chapters)

    prompt = (
        f"【《{book_id}》分章大纲自动推演与补全指令】\n"
        f"当前小说工程工作区：`{book_path}`\n"
        f"检测到本书接下来的第 {min_chap} 至 第 {max_chap} 章尚未规划分章细纲。\n"
        "为保证后续正文写作节奏紧凑、战力不崩、前后呼应，请通读以下全书核心设定，"
        f"为缺失的第 {min_chap} 至 第 {max_chap} 章推演严密的标准化分章细纲：\n\n"
        f"全套设定集核心参考资料：\n{materials_str}\n\n"
        "【分章细纲生成标准规范】：\n"
        "每一章必须严格按照以下结构输出，拒绝水字数，突出情节推进与冲突：\n"
        "### 第XXX章 章节标题\n"
        "- **时间与核心场景**：\n"
        "- **核心剧情推进与主要冲突**：\n"
        "- **情绪爽点与反差伏笔**：\n"
        "- **章末强力断章悬念钩子**：\n\n"
        "请直接输出上述缺失章节的标准化细纲文档文本，无需输出额外开场白或解释。"
    )

    new_outlines_text = generate_func(prompt)
    min_required_len = 50 if len(missing_chapters) == 1 else 100
    if not new_outlines_text or len(new_outlines_text.strip()) < min_required_len:
        return False, "大纲生成结果过短或无效"

    target_outline_file = settings_dir / "03_全书主线与首卷分章细纲.md"
    if not target_outline_file.exists():
        candidates = sorted(settings_dir.glob("*细纲*.md")) + sorted(settings_dir.glob("*大纲*.md"))
        if candidates:
            target_outline_file = candidates[0]

    header_banner = f"\n\n---\n\n## 自动推演续接细纲（第{min_chap}章～第{max_chap}章）\n\n"
    append_content = header_banner + new_outlines_text.strip() + "\n"

    try:
        if target_outline_file.exists():
            original = target_outline_file.read_text(encoding="utf-8-sig")
            updated = original.rstrip() + append_content
            atomic_write(target_outline_file, updated)
        else:
            atomic_write(target_outline_file, f"# 《{book_id}》分章大纲\n" + append_content)
        return True, f"已成功为第 {min_chap}~{max_chap} 章推演新细纲并追加写回 {target_outline_file.name}"
    except OSError as err:
        return False, f"写入新细纲到设定集失败：{err}"


def completed_chapters(task: dict[str, Any]) -> int:
    """从任务状态或进度日志中解析已完成的章节数。"""
    count = int(task.get("chapter_count") or task.get("extra_data", {}).get("chapter_count") or 1)
    if task.get("status") == "completed":
        return count
    logs = task.get("logs") or task.get("progress_log") or []
    values = [
        int(match.group(1))
        for line in logs
        for match in re.finditer(r"(?:续写进度|已完成)\s*(\d+)/(?:\d+)", str(line))
    ]
    return min(count, max(values, default=0))


class AutoWriterManager:
    """全自动每日续写与巡检调度中枢，直接联动进程内 NovelTaskRunner。"""

    def __init__(
        self,
        data_dir: Union[str, Path],
        books_dir: Union[str, Path],
        task_runner: Optional[Any] = None,
    ) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.books_dir = Path(books_dir).resolve()
        self.task_runner = task_runner
        self._stop_event = threading.Event()
        self._scheduler_thread: Optional[threading.Thread] = None

    def get_status(
        self,
        tasks: Optional[Union[dict[str, dict[str, Any]], list[dict[str, Any]]]] = None,
    ) -> dict[str, Any]:
        """聚合自动连更配置、最近执行状态与各作品实时任务进度。"""
        settings = novel_manager.get_user_settings(self.data_dir)
        status = load_auto_write_status(self.data_dir)
        status["enabled"] = bool(settings.get("auto_write_enabled", False))
        status.setdefault("status", "disabled")
        status.setdefault("active_engine", "")
        status.setdefault("message", "")
        status.setdefault("last_run_date", "")
        status.setdefault("last_run_time", 0)
        status["probe_reports"] = dict(status.get("probe_reports") or {})
        status["novel_reports"] = dict(status.get("novel_reports") or {})

        if isinstance(tasks, list):
            task_map: Optional[dict[str, dict[str, Any]]] = {
                str(t.get("task_id") or t.get("id")): t
                for t in tasks
                if isinstance(t, dict) and (t.get("task_id") or t.get("id"))
            }
        else:
            task_map = tasks
        if task_map is None and self.task_runner is not None:
            task_map = {t["task_id"]: t for t in self.task_runner.list_tasks(limit=200)}

        if task_map is not None and status.get("novel_reports"):
            states: list[str] = []
            for report in status["novel_reports"].values():
                task_id = (report.get("result") or {}).get("task_id")
                task = task_map.get(task_id) if task_id else None
                if task:
                    report["task_status"] = task["status"]
                    report["completed_chapters"] = report.get("previous_completed", 0) + completed_chapters(task)
                    report["cancel_requested"] = bool(task.get("cancel_requested"))
                    logs = task.get("logs") or task.get("progress_log") or [""]
                    report["latest_log"] = logs[-1] if logs else ""
                    states.append(task["status"])
                elif report.get("step") == "ready":
                    states.append("completed")
                else:
                    states.append("failed")
            if states:
                status["status"] = (
                    "completed"
                    if all(item == "completed" for item in states)
                    else "running"
                    if any(item in ("queued", "pending", "assigned", "running") for item in states)
                    else "partial_failed"
                )
                save_auto_write_status(status, self.data_dir)

        status["settings"] = {
            "auto_write_enabled": bool(settings.get("auto_write_enabled", False)),
            "auto_write_chapters": int(settings.get("auto_write_chapters", 10)),
            "auto_write_time": str(settings.get("auto_write_time", "06:00")),
            "auto_write_engine_order": list(settings.get("auto_write_engine_order", ["antigravity", "codex", "deepseek"])),
            "auto_write_fallback": bool(settings.get("auto_write_fallback", True)),
        }
        return status

    def _default_dispatch(
        self,
        *,
        book_id: str,
        workflow: str,
        prompt: str,
        engine_mode: str,
        chapter_count: int = 1,
        extra: Optional[dict[str, Any]] = None,
    ) -> tuple[bool, dict[str, Any]]:
        if self.task_runner is None:
            raise RuntimeError("未绑定进程内 task_runner")
        extra_data = dict(extra or {})
        req_id = extra_data.get("daily_request_id")
        try:
            resolved_eng = canonical_engine(engine_mode)
            exec_mode = "remote_desktop" if (getattr(self.task_runner, "is_cloud", False) and resolved_eng in ("antigravity", "codex")) else "local"
            task = self.task_runner.submit_task(
                book_id=book_id,
                action="creative_instruction",
                workflow=workflow,
                prompt=prompt,
                engine=engine_mode,
                chapter_count=chapter_count,
                extra_data=extra_data,
                request_id=req_id,
                execution_mode=exec_mode,
            )
            return True, {"task_id": task["task_id"], "status": task["status"]}
        except Exception as exc:
            return False, {"error": str(exc)}

    def run_pipeline(
        self,
        trigger_type: str = "scheduled",
        force: bool = False,
        *,
        dispatch_task_func: Optional[Callable[..., tuple[bool, dict[str, Any]]]] = None,
        direct_generate_func: Optional[Callable[[str], str]] = None,
        engine_catalog: Optional[dict[str, Any]] = None,
        book_ids: Optional[list[str]] = None,
    ) -> tuple[bool, str, dict[str, Any]]:
        """执行自动巡检连更流水线（支持手动触发与定时调度）。"""
        if not PIPELINE_LOCK.acquire(blocking=False):
            return False, "自动连更调度正在执行，请查看当前进度", self.get_status()
        try:
            return self._run_pipeline(
                trigger_type=trigger_type,
                force=force,
                dispatch_task_func=dispatch_task_func,
                direct_generate_func=direct_generate_func,
                engine_catalog=engine_catalog,
                book_ids=book_ids,
            )
        finally:
            PIPELINE_LOCK.release()

    def _run_pipeline(
        self,
        *,
        trigger_type: str,
        force: bool,
        dispatch_task_func: Optional[Callable[..., tuple[bool, dict[str, Any]]]],
        direct_generate_func: Optional[Callable[[str], str]],
        engine_catalog: Optional[dict[str, Any]],
        book_ids: Optional[list[str]],
    ) -> tuple[bool, str, dict[str, Any]]:
        settings = novel_manager.get_user_settings(self.data_dir)
        status = self.get_status()
        today_str = time.strftime("%Y-%m-%d")

        if not settings.get("auto_write_enabled", False) and not force:
            status.update(status="disabled", message="每日自动续写未开启（可在系统设置中手动开启）")
            save_auto_write_status(status, self.data_dir)
            return False, "每日自动续写功能处于关闭状态", status

        if not force and status.get("last_run_date") == today_str and status.get("status") == "completed":
            return True, f"今日 ({today_str}) 自动化续写已完成，无需重复执行", status
        if not force and status.get("last_run_date") == today_str and status.get("status") in ("running", "dispatched"):
            return True, "今日任务已有记录，请查看执行结果并恢复失败任务", status

        dispatcher = dispatch_task_func or (self._default_dispatch if self.task_runner is not None else None)
        catalog_snapshot = engine_catalog
        if catalog_snapshot is None and self.task_runner is not None:
            catalog_snapshot = self.task_runner.discover_engines(force_refresh=False)

        order = settings.get("auto_write_engine_order", ["antigravity", "codex", "deepseek"])
        fallback = bool(settings.get("auto_write_fallback", True))
        chosen_engine, probe_reports = evaluate_engine_ladder(
            order,
            fallback,
            config_dir=self.data_dir,
            workspace_root=self.books_dir,
            engine_catalog=catalog_snapshot,
            is_cloud=bool(getattr(self.task_runner, "is_cloud", False)) if self.task_runner is not None else None,
        )
        status["probe_reports"] = probe_reports
        status["last_probe_time"] = time.time()

        if not chosen_engine:
            failure_reasons = [f"{eng}: {r.get('message')}" for eng, r in probe_reports.items()]
            summary_msg = "全梯队 AI 引擎不可用，今日自动续写安全熔断暂停。" + "；".join(failure_reasons)
            status.update(status="blocked", active_engine="", message=summary_msg)
            save_auto_write_status(status, self.data_dir)
            return False, summary_msg, status

        target_chapters_per_book = int(settings.get("auto_write_chapters", 10))
        status.update(
            status="running",
            active_engine=chosen_engine,
            trigger_type=trigger_type,
            message=f"已选定主力引擎【{chosen_engine}】，正在校验细纲并调度每日 {target_chapters_per_book} 章连更...",
        )
        save_auto_write_status(status, self.data_dir)

        books = novel_manager.list_books(self.books_dir)
        if book_ids is not None:
            allowed = set(book_ids)
            books = [b for b in books if b["id"] in allowed]
        previous_reports = status.get("novel_reports", {}) if status.get("last_run_date") == today_str else {}
        novel_reports: dict[str, Any] = {}
        all_success = True

        for book in books:
            b_id = book["id"]
            if book.get("status") == "completed":
                continue
            prior = previous_reports.get(b_id, {})
            target = int(prior.get("target_count", target_chapters_per_book))
            done = min(target, int(prior.get("completed_chapters", 0)))
            remaining = target - done
            attempts = int(prior.get("attempts", 0))
            if prior and (not remaining or prior.get("task_status") in ("queued", "pending", "assigned", "running")):
                novel_reports[b_id] = prior
                continue
            if prior and not force and (
                prior.get("cancel_requested") or attempts >= 3 or time.time() < prior.get("next_retry_at", 0)
            ):
                novel_reports[b_id] = prior
                all_success = False
                continue

            b_path, _ = novel_manager.get_book_path(b_id, self.books_dir)
            c_files = novel_manager.chapter_files(b_path)
            current_max = max(
                (int(m.group(1)) for cf in c_files if (m := re.search(r"第(\d+)章", Path(cf).name))),
                default=0,
            )
            start_chap = current_max + 1
            outline_check = inspect_book_outlines(b_path, start_chap, remaining)

            if not outline_check["ready"] and not dispatcher:
                if direct_generate_func:
                    gen_ok, gen_msg = generate_and_append_outlines(
                        b_path, b_id, outline_check["missing_chapters"], direct_generate_func
                    )
                    if not gen_ok:
                        novel_reports[b_id] = {"ok": False, "step": "outline", "error": gen_msg}
                        all_success = False
                        continue
                else:
                    novel_reports[b_id] = {
                        "ok": False,
                        "step": "outline_missing",
                        "missing_chapters": outline_check["missing_chapters"],
                        "error": outline_check["summary"],
                    }
                    all_success = False
                    continue

            if dispatcher:
                b_meta = novel_manager.read_book_meta(b_path, b_id)
                novel_type = b_meta.get("novel_type") or b_meta.get("scale_type") or "million_long"
                title_name = b_meta.get("title", b_id)
                if novel_type == "short_story":
                    words_range = "2000-3000"
                    user_p = (
                        f"请严格遵循《{title_name}》爆款短故事脑洞架构，开篇即黄金冲突，拉满情绪压迫感！"
                        "围绕隐秘线索与反转钥匙推进剧情，核对前章线索与反转大纲，逐章创作正文（2000-3000字，"
                        "高频反转，中文全角双引号“”，章末留强悬念钩子）。"
                    )
                elif novel_type == "mid_short":
                    words_range = "2500-3500"
                    user_p = (
                        f"请严格遵循《{title_name}》中短篇紧凑主线与大纲设定，保持单主线高速推进，绝不注水！"
                        "每章紧扣核心爽点与危机反转，逐章创作正文（2500-3500字，对话紧凑，段落精炼，"
                        "中文全角双引号“”，章末卡在高悬念节点）。"
                    )
                else:
                    words_range = str(settings.get("default_chapter_words") or "4000-5000")
                    user_p = (
                        f"请严格遵循《{title_name}》大纲设定与剧情发展边界，每轮更新剧情记忆、人物状态及伏笔，"
                        f"核对本章细纲、上一章全文及相关历史原文，草稿审核通过后保存，逐章创作正文（{words_range}字，"
                        "短段落黄金排版，中文全角双引号“”，戏带设定，章末设置强力断章钩子）。"
                    )
                t_ok, t_res = dispatcher(
                    book_id=b_id,
                    workflow="serial",
                    prompt=user_p,
                    engine_mode=chosen_engine,
                    chapter_count=remaining,
                    extra={
                        "auto_pipeline": True,
                        "daily_auto": True,
                        "auto_ensure_outline": True,
                        "novel_type": novel_type,
                        "scale_type": novel_type,
                        "default_chapter_words": words_range,
                        "daily_request_id": f"daily_{today_str}_{b_id}_{attempts + 1}",
                    },
                )
                novel_reports[b_id] = {
                    "ok": t_ok,
                    "step": "writing_dispatched",
                    "chapter_range": f"第{start_chap}至{start_chap + remaining - 1}章",
                    "result": t_res,
                    "target_count": target,
                    "previous_completed": done,
                    "completed_chapters": done,
                    "attempts": attempts + 1,
                    "next_retry_at": time.time() + min(60 * (2**attempts), 900),
                    "task_status": "queued" if t_ok else "failed",
                }
                if not t_ok:
                    all_success = False
            else:
                novel_reports[b_id] = {
                    "ok": True,
                    "step": "ready",
                    "chapter_range": f"第{start_chap}至{start_chap + remaining - 1}章",
                }

        status.update(
            status=("dispatched" if dispatcher else "ready") if all_success else "partial_failed",
            last_run_date=today_str,
            last_run_time=time.time(),
            novel_reports=novel_reports,
            message=f"自动连更流水线已调度完成（主力引擎：{chosen_engine}，目标每本 {target_chapters_per_book} 章）",
        )
        save_auto_write_status(status, self.data_dir)
        return all_success, status["message"], status

    def start_scheduler(self, poll_seconds: float = 30.0) -> None:
        """启动后台每日定时巡检线程（按 auto_write_time HH:MM 触发）。"""
        if self._scheduler_thread and self._scheduler_thread.is_alive():
            return
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.wait(poll_seconds):
                try:
                    settings = novel_manager.get_user_settings(self.data_dir)
                    if not settings.get("auto_write_enabled", False):
                        continue
                    target_hm = str(settings.get("auto_write_time") or "06:00")
                    now_hm = time.strftime("%H:%M")
                    if now_hm >= target_hm:
                        self.run_pipeline(trigger_type="scheduled", force=False)
                except Exception:
                    continue

        self._scheduler_thread = threading.Thread(target=_loop, daemon=True, name="AutoWriterScheduler")
        self._scheduler_thread.start()

    def stop_scheduler(self) -> None:
        self._stop_event.set()
