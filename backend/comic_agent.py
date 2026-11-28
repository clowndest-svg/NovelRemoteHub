"""Public Codex desktop deep links. No desktop session inspection or automatic send.

https://learn.chatgpt.com/docs/reference/commands documents `codex://new` with
`path` (absolute local workspace) and `prompt` (initial composer text).
"""
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import quote, urlencode

from backend.config import IS_CLOUD, TASKS_DIR, WORKSPACE_ROOT, assert_in_creation_workspace

ENGINE = "codex_desktop"
FAMILY = "OpenAI.Codex_2p2nqsd0c76g0"
DOCS = "https://learn.chatgpt.com/docs/reference/commands"
TASK_FILE = "COMIC_TASK.md"
_PROBE = """
$p = Get-AppxPackage -Name OpenAI.Codex | Where-Object PackageFamilyName -eq 'OpenAI.Codex_2p2nqsd0c76g0'
if (-not $p) { exit 2 }
$m = Get-AppxPackageManifest -Package $p.PackageFullName
if (-not $m.SelectSingleNode(\"//*[local-name()='Protocol' and @Name='codex']\")) { exit 3 }
Write-Output $p.Version
"""
# Target the known publisher/package, not an arbitrary default URI handler. The
# command is constant; even the encoded path is passed as data on standard input.
_LAUNCH = """
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$o = [Windows.System.LauncherOptions,Windows.System,ContentType=WindowsRuntime]::new()
$o.TargetApplicationPackageFamilyName = 'OpenAI.Codex_2p2nqsd0c76g0'
$uri = [Uri]([Console]::In.ReadToEnd())
$op = [Windows.System.Launcher,Windows.System,ContentType=WindowsRuntime]::LaunchUriAsync($uri, $o)
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
$t = $asTask.MakeGenericMethod([bool]).Invoke($null, @($op))
if (-not $t.GetAwaiter().GetResult()) { exit 4 }
"""


def _windows(action: str, data: str = "") -> subprocess.CompletedProcess:
    if IS_CLOUD or os.name != "nt":
        raise RuntimeError("请在安装了 Codex 桌面端的 Windows 电脑上打开唐漫阁")
    system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        return subprocess.run(
            [str(system), "-NoLogo", "-NoProfile", "-NonInteractive", "-STA", "-Command",
             "$ErrorActionPreference='Stop';\n" + action], input=data.encode("ascii"),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("Windows 未能响应 Codex 桌面请求，请检查安装和桌面会话") from exc


def get_model_catalog() -> dict:
    result = _windows(_PROBE)
    if result.returncode in (2, 3):
        raise RuntimeError("未检测到注册 codex:// 的官方 Codex 桌面端，请安装或更新后重试")
    if result.returncode:
        raise RuntimeError("无法检测本机 Codex 桌面端，请检查 Windows 应用注册")
    return {"id": ENGINE, "name": "Codex 桌面端", "available": True, "models": [],
            "version": result.stdout.decode("ascii", errors="replace").strip(), "documentation_url": DOCS,
            "requires_user_submit": True}


def open_draft(draft: Path) -> None:
    root = TASKS_DIR / "comic_drafts"
    # The app always opens the fixed workspace; only the verified task can be
    # named in the composer. Reject junctions/symlinks in the candidate chain.
    if (not draft.is_absolute() or assert_in_creation_workspace(draft) != draft or
            not draft.is_relative_to(root) or not re.fullmatch(r"[0-9a-f]{32}", draft.name) or
            not (draft / TASK_FILE).is_file() or (draft / TASK_FILE).resolve().parent != draft):
        raise ValueError("Codex 只能打开本次创作的专用候选工作区")
    task = (draft / TASK_FILE).relative_to(WORKSPACE_ROOT).as_posix()
    write_root = draft.relative_to(WORKSPACE_ROOT).as_posix()
    prompt = (f"仅在当前 JuQingChuangZuo 工作区创作。读取 {task} 完成本卷，"
              f"只将创作文件写入 {write_root}，使用随任务提供的原著副本与参考资料。")
    query = urlencode({"path": str(WORKSPACE_ROOT), "prompt": prompt}, quote_via=quote)
    if _windows(_LAUNCH, "codex://new?" + query).returncode:
        raise RuntimeError("无法打开官方 Codex 桌面端；请检查其安装、协议注册及交互式桌面后重试")
