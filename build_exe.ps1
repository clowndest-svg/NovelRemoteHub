param([string]$OutDir, [string]$NovelHubSource)
$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
if (-not $OutDir) { $OutDir = $Root }
if (-not $NovelHubSource) { $NovelHubSource = Join-Path (Split-Path $Root -Parent) "NovelRemoteHub" }
if (-not (Test-Path (Join-Path $NovelHubSource "novel_manager.py"))) { throw "Missing NovelRemoteHub sources" }
$env:TEMP = "$Root\.tmp"
$env:TMP = "$Root\.tmp"
$env:PYINSTALLER_CONFIG_DIR = "$Root\.cache\pyinstaller"
New-Item -ItemType Directory -Force -Path "$Root\.cache\pyinstaller\work", "$Root\.cache\pyinstaller\spec", "$Root\.tmp", $OutDir | Out-Null
Push-Location $Root
try {
    & npm.cmd --prefix "$Root\frontend" run build
    if ($LASTEXITCODE -ne 0) { throw "Vue build failed ($LASTEXITCODE)" }
    & "$Root\.venv\Scripts\pyinstaller.exe" `
      --noconfirm --clean --onefile --windowed --name "唐漫阁" `
      --distpath "$OutDir" --workpath "$Root\.cache\pyinstaller\work" --specpath "$Root\.cache\pyinstaller\spec" `
      --paths "$Root" --paths "$NovelHubSource" --add-data "$Root\frontend\dist;frontend_dist" `
      --hidden-import novel_manager --hidden-import storage --hidden-import auto_writer `
      --hidden-import deepseek_client --hidden-import desktop_agents --hidden-import agent_client `
      --hidden-import codex_client --hidden-import agent_workspace --hidden-import uvicorn.logging `
      --hidden-import uvicorn.loops --hidden-import uvicorn.loops.auto --hidden-import uvicorn.protocols `
      --hidden-import uvicorn.protocols.http --hidden-import uvicorn.protocols.http.auto `
      --hidden-import uvicorn.lifespan --hidden-import uvicorn.lifespan.on `
      --hidden-import webview.platforms.edgechromium --hidden-import clr_loader --hidden-import pythonnet `
      "$Root\backend\desktop_launcher.py"
    if ($LASTEXITCODE -ne 0) { throw "Desktop build failed ($LASTEXITCODE)" }
} finally { Pop-Location }
