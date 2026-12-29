param(
    [string]$OutDir,
    [string]$NovelHubSource,
    [switch]$AllowDirty
)
$ErrorActionPreference = "Stop"
$ExpectedNovelHubCommit = "75fd0e90e82a4d5c31e1b419710d28f60a04af40"
$Root = $PSScriptRoot
if (-not $OutDir) { $OutDir = $Root }
if (-not $NovelHubSource) { $NovelHubSource = Join-Path (Split-Path $Root -Parent) "NovelRemoteHub" }
if (-not (Test-Path (Join-Path $NovelHubSource "novel_manager.py"))) { throw "Missing NovelRemoteHub sources" }

$novelCommit = (& git -C $NovelHubSource rev-parse HEAD 2>$null).Trim()
if ($LASTEXITCODE -ne 0 -or $novelCommit -ne $ExpectedNovelHubCommit) {
    throw "NovelRemoteHub commit mismatch: got '$novelCommit', expected '$ExpectedNovelHubCommit'"
}
$novelStatus = (& git -C $NovelHubSource status --porcelain 2>$null)
$novelDirty = [bool]($novelStatus -and $novelStatus.Count -gt 0)
if ($novelDirty -and -not $AllowDirty) {
    throw "NovelRemoteHub working tree has uncommitted changes; pass -AllowDirty to proceed intentionally"
}

$env:TEMP = "$Root\.tmp"
$env:TMP = "$Root\.tmp"
$env:PYINSTALLER_CONFIG_DIR = "$Root\.cache\pyinstaller"
New-Item -ItemType Directory -Force -Path "$Root\.cache\pyinstaller\work", "$Root\.cache\pyinstaller\spec", "$Root\.tmp", $OutDir | Out-Null

$comicCommit = (& git -C $Root rev-parse HEAD 2>$null)
if ($LASTEXITCODE -ne 0) { $comicCommit = "unknown" } else { $comicCommit = $comicCommit.Trim() }
$buildInfo = @{
    comic_commit = $comicCommit
    novel_hub_commit = $novelCommit
    novel_hub_dirty = $novelDirty
    built_at = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
} | ConvertTo-Json -Depth 3
$buildInfoPath = Join-Path "$Root\.cache\pyinstaller" "build-info.json"
Set-Content -LiteralPath $buildInfoPath -Value $buildInfo -Encoding UTF8

Push-Location $Root
try {
    & npm.cmd --prefix "$Root\frontend" run build
    if ($LASTEXITCODE -ne 0) { throw "Vue build failed ($LASTEXITCODE)" }
    & "$Root\.venv\Scripts\pyinstaller.exe" `
      --noconfirm --clean --onefile --windowed --name "唐漫阁" `
      --distpath "$OutDir" --workpath "$Root\.cache\pyinstaller\work" --specpath "$Root\.cache\pyinstaller\spec" `
      --paths "$Root" --paths "$NovelHubSource" `
      --add-data "$Root\frontend\dist;frontend_dist" `
      --add-data "$buildInfoPath;." `
      --hidden-import novel_manager --hidden-import storage --hidden-import auto_writer `
      --hidden-import deepseek_client --hidden-import desktop_agents --hidden-import agent_client `
      --hidden-import codex_client --hidden-import agent_workspace --hidden-import story_memory `
      --hidden-import sync_protocol --hidden-import codex_desktop `
      --hidden-import anyio --hidden-import anyio._backends._asyncio `
      --hidden-import uvicorn.logging `
      --hidden-import uvicorn.loops --hidden-import uvicorn.loops.auto --hidden-import uvicorn.protocols `
      --hidden-import uvicorn.protocols.http --hidden-import uvicorn.protocols.http.auto `
      --hidden-import uvicorn.lifespan --hidden-import uvicorn.lifespan.on `
      --hidden-import webview.platforms.edgechromium --hidden-import clr_loader --hidden-import pythonnet `
      "$Root\backend\desktop_launcher.py"
    if ($LASTEXITCODE -ne 0) { throw "Desktop build failed ($LASTEXITCODE)" }
} finally { Pop-Location }
