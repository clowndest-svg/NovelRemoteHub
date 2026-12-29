"""Codex 桌面端 app-server 传输层与本地项目桥接（动态探测可执行文件，无硬编码个人路径）。"""
import atexit
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional, Union

from backend.novel.engines.workspace import (
    choose_project,
    is_workspace,
    resolve_workspace_root,
    selected_model,
)


def bridge_script_path() -> Path:
    """定位内置的 desktop_app_bridge.mjs（同时兼容源码运行与 PyInstaller 打包）。"""
    local_path = Path(__file__).with_name("desktop_app_bridge.mjs")
    if local_path.is_file():
        return local_path
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        for rel in (
            Path("backend/novel/engines/desktop_app_bridge.mjs"),
            Path("desktop_app_bridge.mjs"),
        ):
            cand = Path(meipass) / rel
            if cand.is_file():
                return cand
    return local_path


def find_codex_executable() -> Optional[str]:
    """动态探测本机 Codex 可执行程序（环境变量 -> PATH -> npm 全局目录 -> 运行中进程 -> WindowsApps）。"""
    env_exe = os.environ.get("CODEX_EXECUTABLE", "").strip()
    if env_exe and os.path.isfile(env_exe):
        return env_exe

    exe = shutil.which("codex")
    if exe and os.path.isfile(exe):
        return exe

    if os.name == "nt":
        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            for name in ("codex.exe", "codex.cmd"):
                cand = Path(appdata) / "npm" / name
                if cand.is_file():
                    return str(cand)

        try:
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "(Get-Process -Name codex -ErrorAction SilentlyContinue | Select-Object -First 1).Path",
                ],
                capture_output=True,
                text=True,
                timeout=3,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            found = proc.stdout.strip()
            if found and os.path.isfile(found):
                return found
        except Exception:
            pass

        try:
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "(Get-AppxPackage *codex* -ErrorAction SilentlyContinue | Select-Object -First 1).InstallLocation",
                ],
                capture_output=True,
                text=True,
                timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            install_dir = proc.stdout.strip()
            if install_dir and os.path.isdir(install_dir):
                for cand_rel in (
                    os.path.join("app", "resources", "codex.exe"),
                    os.path.join("resources", "codex.exe"),
                    "codex.exe",
                ):
                    cand = os.path.join(install_dir, cand_rel)
                    if os.path.isfile(cand):
                        return cand
        except Exception:
            pass

        win_apps = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "WindowsApps"
        if win_apps.is_dir():
            try:
                candidates = list(win_apps.glob("OpenAI.Codex_*/app/resources/codex.exe"))
                if candidates:
                    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                    return str(candidates[0])
            except Exception:
                pass

    return None


def find_chatgpt_executable() -> Optional[str]:
    """动态探测本机 ChatGPT 桌面端程序。"""
    codex_exe = find_codex_executable()
    if codex_exe:
        cand1 = Path(codex_exe).parents[1] / "ChatGPT.exe"
        if cand1.is_file():
            return str(cand1)
        cand2 = Path(codex_exe).parent / "ChatGPT.exe"
        if cand2.is_file():
            return str(cand2)
    if os.name == "nt":
        try:
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "(Get-AppxPackage *codex* -ErrorAction SilentlyContinue | Select-Object -First 1).InstallLocation",
                ],
                capture_output=True,
                text=True,
                timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            install_dir = proc.stdout.strip()
            if install_dir and os.path.isdir(install_dir):
                cand = Path(install_dir) / "app" / "ChatGPT.exe"
                if cand.is_file():
                    return str(cand)
        except Exception:
            pass
    return None


def find_node_executable() -> Optional[str]:
    """动态探测 Node.js 运行时，供 desktop_app_bridge.mjs 通信使用。"""
    node = shutil.which("node")
    if node and os.path.isfile(node):
        return node
    codex_exe = find_codex_executable()
    if codex_exe:
        cand = Path(codex_exe).parent / "cua_node/bin/node.exe"
        if cand.is_file():
            return str(cand)
    return None


def call_desktop(tool: str, arguments: dict[str, Any], caller_thread: str) -> dict[str, Any]:
    """经由命名管道与 desktop_app_bridge.mjs 调用 Codex 桌面侧边栏项目接口。"""
    candidates: list[str] = []
    if os.environ.get("CODEX_APP_TOOLS_PIPE_PATH"):
        candidates.append(os.environ["CODEX_APP_TOOLS_PIPE_PATH"])
    if os.name == "nt":
        try:
            candidates.extend(
                "\\\\.\\pipe\\" + name
                for name in os.listdir("\\\\.\\pipe\\")
                if name.startswith("codex-app-tools-")
            )
        except OSError:
            pass
    node = find_node_executable()
    if not node:
        raise RuntimeError("未找到桌面项目接口所需的 Node 运行时")
    script = bridge_script_path()
    if not script.is_file():
        raise RuntimeError(f"未找到内置桥接脚本：{script}")
    errors: list[str] = []
    for pipe in dict.fromkeys(candidates):
        result = subprocess.run(
            [node, str(script)],
            input=json.dumps({"pipe": pipe, "tool": tool, "arguments": arguments, "threadId": caller_thread}),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode == 1:
            raise RuntimeError(result.stderr.strip()[:500] or "Codex 桌面操作失败")
        if result.returncode:
            errors.append(result.stderr.strip()[:200])
            continue
        text = json.loads(result.stdout)["text"]
        try:
            return json.loads(text)
        except ValueError:
            return {"message": text}
    raise RuntimeError("Codex 桌面项目接口尚未连接，请打开桌面端。" + (" ".join(errors))[:300])


def require_full_access() -> None:
    """校验 Codex 桌面端本地权限已设置为 full-access，防止无人值守任务阻塞。"""
    home = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
    state_file = home / ".codex-global-state.json"
    if not state_file.is_file():
        raise RuntimeError("未找到 Codex 全局状态文件，请先启动并配置 Codex 桌面端")
    state = json.loads(state_file.read_text(encoding="utf-8"))
    choices = [
        value.get("permission-selection-by-host-id:local")
        for value in state.values()
        if isinstance(value, dict) and "permission-selection-by-host-id:local" in value
    ]
    if not choices or any(choice != {"kind": "agent-mode", "agentMode": "full-access"} for choice in choices):
        raise RuntimeError("请将 Codex 桌面端的本地权限设置为完全访问，软件会在创建前核验该设置")


class CodexClient:
    """Codex 桌面端持久 JSON-RPC 客户端，支持按调用动态绑定书库目录。"""

    def __init__(self, workspace_root: Optional[Union[str, Path]] = None) -> None:
        self.process: Optional[subprocess.Popen[str]] = None
        self.lock = threading.RLock()
        self.pending: dict[int, queue.Queue[dict[str, Any]]] = {}
        self.next_id = 0
        self.task_turns: dict[str, str] = {}
        self.caller_thread: str = ""
        self.desktop_project: str = ""
        self._workspace_root: Optional[str] = str(Path(workspace_root).resolve()) if workspace_root else None

    def _resolve_root(self, workspace_root: Optional[Union[str, Path]] = None) -> str:
        if workspace_root is not None:
            return resolve_workspace_root(workspace_root)
        if self._workspace_root:
            return self._workspace_root
        return resolve_workspace_root(None)

    def start(self, workspace_root: Optional[Union[str, Path]] = None) -> None:
        resolved = self._resolve_root(workspace_root)
        with self.lock:
            if self.process and self.process.poll() is None:
                return
            executable = find_codex_executable()
            if not executable:
                raise RuntimeError("未找到 Codex 桌面端执行程序")
            cwd_dir = resolved if os.path.isdir(resolved) else os.getcwd()
            self.process = subprocess.Popen(
                [executable, "app-server", "--listen", "stdio://"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                bufsize=1,
                cwd=cwd_dir,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self._workspace_root = resolved
            threading.Thread(target=self._read, args=(self.process,), daemon=True).start()
            self.request(
                "initialize",
                {
                    "clientInfo": {"name": "moshu_shuge", "title": "墨枢书阁", "version": "1.0.0"},
                    "capabilities": {"experimentalApi": True},
                },
            )
            self._send({"method": "initialized"})

    def _send(self, message: dict[str, Any]) -> None:
        with self.lock:
            if not self.process or self.process.poll() is not None or self.process.stdin is None:
                raise RuntimeError("Codex 连接已关闭")
            self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            self.process.stdin.flush()

    def _read(self, process: subprocess.Popen[str]) -> None:
        try:
            if process.stdout is None:
                return
            for line in process.stdout:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                identifier = message.get("id")
                if "method" in message and identifier is not None:
                    self._send({"id": identifier, "error": {"code": -32601, "message": "无人值守任务不支持此交互请求"}})
                    continue
                if identifier is not None:
                    recipient = self.pending.get(identifier)
                    if recipient:
                        recipient.put(message)
        finally:
            failure = {"error": {"message": "Codex 进程连接已断开"}}
            if self.process is process:
                for recipient in list(self.pending.values()):
                    recipient.put(failure)

    def request(self, method: str, params: Optional[dict[str, Any]] = None, timeout: int = 60) -> dict[str, Any]:
        with self.lock:
            self.next_id += 1
            identifier = self.next_id
            recipient: queue.Queue[dict[str, Any]] = queue.Queue()
            self.pending[identifier] = recipient
            self._send({"id": identifier, "method": method, "params": params or {}})
        try:
            result = recipient.get(timeout=timeout)
            if result.get("error"):
                err = result["error"]
                msg = err.get("message", err) if isinstance(err, dict) else err
                raise RuntimeError(str(msg)[:1500])
            return result["result"]
        except queue.Empty as error:
            raise TimeoutError("Codex 接口响应超时") from error
        finally:
            self.pending.pop(identifier, None)

    def pages(self, method: str) -> list[dict[str, Any]]:
        data: list[dict[str, Any]] = []
        cursor: Optional[str] = None
        while True:
            result = self.request(method, {"limit": 100, "cursor": cursor})
            data.extend(result.get("data", []))
            cursor = result.get("nextCursor")
            if not cursor:
                return data

    def discover(
        self,
        workspace_root: Optional[Union[str, Path]] = None,
        workspace_name: Optional[str] = None,
    ) -> dict[str, Any]:
        resolved = self._resolve_root(workspace_root)
        expected_name = workspace_name or Path(resolved).name
        self.start(resolved)
        require_full_access()
        project = choose_project(
            self.pages("project/list"),
            lambda item: [root["path"] for root in item.get("roots", [])],
            workspace_root=resolved,
            workspace_name=expected_name,
        )
        caller = os.environ.get("CODEX_THREAD_ID")
        if not caller:
            threads = self.request(
                "thread/list", {"cwd": resolved, "limit": 1, "currentAccountOnly": True}
            ).get("data", [])
            if not threads:
                threads = self.request("thread/list", {"limit": 1, "currentAccountOnly": True}).get("data", [])
            if not threads:
                try:
                    created = self.request("thread/start", {"cwd": resolved})
                    if created and created.get("thread"):
                        threads = [created["thread"]]
                except Exception:
                    pass
            if not threads:
                raise RuntimeError("Codex 桌面端尚未提供本地会话上下文，请先打开小说项目")
            caller = threads[0]["id"]
        desktop_projects = call_desktop("list_projects", {}, caller).get("projects", [])
        desktop_project = choose_project(
            [{**entry, "name": entry.get("label")} for entry in desktop_projects],
            lambda item: [item.get("path", "")],
            workspace_root=resolved,
            workspace_name=expected_name,
        )
        self.caller_thread = caller
        self.desktop_project = desktop_project["projectId"]
        models: list[dict[str, Any]] = []
        for item in self.pages("model/list"):
            if item.get("hidden"):
                continue
            efforts = [
                {"id": entry["reasoningEffort"], "name": entry["reasoningEffort"]}
                for entry in item.get("supportedReasoningEfforts", [])
            ]
            label = item.get("displayName", item["id"])
            models.append(
                {
                    "id": item.get("model", item["id"]),
                    "name": label,
                    "label": label,
                    "is_default": item.get("isDefault", False),
                    "disabled": False,
                    "efforts": efforts,
                    "default_effort": item.get("defaultReasoningEffort", "medium"),
                }
            )
        if not models:
            raise RuntimeError("Codex 当前未返回可用模型")
        default_model = next((m["id"] for m in models if m.get("is_default")), models[0]["id"])
        return {
            "id": "codex",
            "name": "ChatGPT（Codex）",
            "available": True,
            "project_id": desktop_project["projectId"],
            "server_project_id": project["id"],
            "workspace": resolved,
            "project_name": expected_name,
            "models": models,
            "default_model": default_model,
            "capabilities": {"images": True, "text": True},
            "permission_mode": "full-access",
            "error": "",
            "reason": "",
        }

    def wake(self, workspace_root: Optional[Union[str, Path]] = None) -> dict[str, Any]:
        desktop = find_chatgpt_executable()
        if not desktop or not os.path.isfile(desktop):
            raise RuntimeError("未找到 ChatGPT（Codex）桌面程序")
        subprocess.Popen([str(desktop)], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            try:
                return self.discover(workspace_root=workspace_root)
            except (RuntimeError, OSError):
                time.sleep(2)
        raise RuntimeError("ChatGPT（Codex）桌面连接尚未就绪，请检查桌面端登录与小说项目")

    def new_conversation(
        self,
        prompt: str,
        title: str,
        *,
        workspace_root: Union[str, Path],
        workspace_name: Optional[str] = None,
        model: Optional[str] = None,
        effort: Optional[str] = None,
    ) -> str:
        resolved = self._resolve_root(workspace_root)
        catalog = self.discover(workspace_root=resolved, workspace_name=workspace_name)
        chosen, resolved_effort = selected_model(catalog, model, effort)
        result = call_desktop(
            "create_thread",
            {
                "title": title,
                "prompt": "小说软件初始化连接。请只回复“初始化完成”，不要操作文件。",
                "target": {"type": "project", "projectId": self.desktop_project, "environment": {"type": "local"}},
            },
            self.caller_thread,
        )
        identifier = result.get("threadId")
        if not identifier:
            raise RuntimeError("Codex 桌面端未返回任务编号")
        self.wait(identifier, timeout=120)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            threads = call_desktop("list_threads", {"limit": 50}, self.caller_thread).get("threads", [])
            thread = next((entry for entry in threads if entry["id"] == identifier), {})
            if thread.get("projectId") == self.desktop_project and is_workspace(thread.get("cwd", ""), resolved):
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("Codex 桌面任务的小说工作区归属校验失败")
        initial = call_desktop(
            "read_thread",
            {"threadId": identifier, "turnLimit": 1, "includeOutputs": False},
            self.caller_thread,
        )
        initial_turn = initial["turns"][0]["id"]
        return self._send_existing(identifier, prompt, chosen, resolved_effort, initial_turn)

    def continue_conversation(
        self,
        identifier: str,
        prompt: str,
        *,
        workspace_root: Union[str, Path],
        workspace_name: Optional[str] = None,
        model: Optional[str] = None,
        effort: Optional[str] = None,
    ) -> str:
        resolved = self._resolve_root(workspace_root)
        catalog = self.discover(workspace_root=resolved, workspace_name=workspace_name)
        chosen, resolved_effort = selected_model(catalog, model, effort)
        threads = call_desktop("list_threads", {"limit": 100}, self.caller_thread).get("threads", [])
        thread = next((item for item in threads if item["id"] == identifier), {})
        if thread.get("projectId") != self.desktop_project or not is_workspace(thread.get("cwd", ""), resolved):
            raise RuntimeError("续接会话的小说工作区校验失败")
        previous = call_desktop(
            "read_thread",
            {"threadId": identifier, "turnLimit": 1, "includeOutputs": False},
            self.caller_thread,
        )
        initial_turn = previous["turns"][0]["id"]
        return self._send_existing(identifier, prompt, chosen, resolved_effort, initial_turn)

    def _send_existing(
        self,
        identifier: str,
        prompt: str,
        chosen: dict[str, Any],
        effort: str,
        initial_turn: str,
    ) -> str:
        require_full_access()
        call_desktop(
            "send_message_to_thread",
            {
                "threadId": identifier,
                "hostId": "local",
                "prompt": prompt,
                "model": chosen["id"],
                "thinking": effort,
            },
            self.caller_thread,
        )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            info = self.request("thread/read", {"threadId": identifier}).get("thread", {})
            path = info.get("path")
            if path and Path(path).is_file():
                contexts: list[dict[str, Any]] = []
                with open(path, encoding="utf-8") as stream:
                    for line in stream:
                        try:
                            record = json.loads(line)
                        except ValueError:
                            continue
                        if record.get("type") == "turn_context":
                            contexts.append(record["payload"])
                if contexts:
                    context = contexts[-1]
                    if context.get("turn_id") == initial_turn:
                        time.sleep(0.5)
                        continue
                    if (
                        context.get("approval_policy") != "never"
                        or context.get("sandbox_policy", {}).get("type") != "danger-full-access"
                        or context.get("model") != chosen["id"]
                        or context.get("effort") != effort
                    ):
                        raise RuntimeError("Codex 桌面任务权限、模型或思考等级与请求不符")
                    self.task_turns[identifier] = context["turn_id"]
                    return identifier
            time.sleep(0.5)
        raise TimeoutError("Codex 桌面任务已建立，执行配置回执尚未就绪，请在小说项目中查看")

    def wait(
        self,
        identifier: str,
        progress: Optional[Callable[[str], None]] = None,
        timeout: int = 1200,
        cancel_check: Optional[Callable[[], None]] = None,
    ) -> None:
        deadline = time.monotonic() + timeout
        next_report = 0.0
        while time.monotonic() < deadline:
            if cancel_check:
                cancel_check()
            result = call_desktop(
                "read_thread",
                {"threadId": identifier, "hostId": "local", "turnLimit": 1, "includeOutputs": False},
                self.caller_thread,
            )
            turns = result.get("turns", [])
            expected = self.task_turns.get(identifier)
            latest = turns[0] if turns else {}
            status = latest.get("status") if not expected or latest.get("id") == expected else None
            if status in ("failed", "interrupted"):
                raise RuntimeError("Codex 桌面任务失败或已中断，请查看小说项目中的会话")
            if status == "completed":
                return
            thread_status = result.get("thread", {}).get("status", {}).get("type")
            if thread_status in ("systemError", "needsAttention"):
                raise RuntimeError("Codex 桌面任务需要处理，请查看小说项目中的会话")
            if progress and time.monotonic() >= next_report:
                progress(f"ChatGPT（Codex）小说项目任务 {identifier} 正在执行...")
                next_report = time.monotonic() + 15
            time.sleep(5)
        raise TimeoutError("Codex 桌面任务等待超时，请在小说项目中查看")

    def close(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()


CLIENT = CodexClient()
atexit.register(CLIENT.close)
