param(
    [string]$OutDir,
    [string]$ReleaseDir,
    [string]$Version,
    [string]$Notes,
    [switch]$SkipFrontendBuild
)
$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
if (-not $OutDir) { $OutDir = $Root }
if (-not $ReleaseDir) { $ReleaseDir = Join-Path $Root "release" }

$AppName = "墨枢书阁"
$ExeName = "$AppName.exe"

# 从 backend/config.py 读取单一真源版本号与更新说明，避免多处版本号漂移
$pyExe = Join-Path $Root ".venv\Scripts\python.exe"
$metaJson = & $pyExe -c "import json, backend.config as c; print(json.dumps({'version': c.APP_VERSION, 'version_code': c.APP_VERSION_CODE, 'notes': c.APP_RELEASE_NOTES}, ensure_ascii=False))"
if ($LASTEXITCODE -ne 0 -or -not $metaJson) {
    throw "[ERR] Failed to read version metadata from backend/config.py"
}
$metaObj = $metaJson | ConvertFrom-Json
if (-not $Version) { $Version = [string]$metaObj.version }
if (-not $Notes) { $Notes = [string]$metaObj.notes }
$verParts = @($Version -split '\.')
$vMaj = if ($verParts.Count -ge 1) { [int]$verParts[0] } else { 3 }
$vMin = if ($verParts.Count -ge 2) { [int]$verParts[1] } else { 0 }
$vPat = if ($verParts.Count -ge 3) { [int]$verParts[2] } else { 0 }
$VersionCode = ($vMaj * 10000) + ($vMin * 100) + $vPat

# 检查是否已有运行中的旧进程，避免覆盖失败
$running = Get-Process -ErrorAction SilentlyContinue | Where-Object {
    ($_.ProcessName -like '*墨枢书阁*') -or ($_.ProcessName -like '*唐漫阁*')
}
if ($running) {
    Write-Error "[ERR] Detected running desktop instance. Please close it before building."
    exit 1
}

$BridgeMjs = Join-Path $Root "backend\novel\engines\desktop_app_bridge.mjs"
$UserscriptJs = Join-Path $Root "backend\novel\fanqie_publisher.user.js"
if (-not (Test-Path -LiteralPath $BridgeMjs)) {
    throw "[ERR] Missing bundled Codex bridge script: $BridgeMjs"
}
if (-not (Test-Path -LiteralPath $UserscriptJs)) {
    throw "[ERR] Missing bundled Fanqie userscript template: $UserscriptJs"
}

$env:TEMP = Join-Path $Root ".tmp"
$env:TMP = Join-Path $Root ".tmp"
$env:PYINSTALLER_CONFIG_DIR = Join-Path $Root ".cache\pyinstaller"
New-Item -ItemType Directory -Force -Path (Join-Path $Root ".cache\pyinstaller\work"), (Join-Path $Root ".cache\pyinstaller\spec"), (Join-Path $Root ".tmp"), $OutDir, $ReleaseDir | Out-Null

$repoCommit = (& git -C $Root rev-parse HEAD 2>$null)
if ($LASTEXITCODE -ne 0 -or -not $repoCommit) { $repoCommit = "unknown" } else { $repoCommit = $repoCommit.Trim() }
$buildInfo = @{
    app_name = $AppName
    version = $Version
    version_code = $VersionCode
    notes = $Notes
    commit = $repoCommit
    built_at = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
} | ConvertTo-Json -Depth 3
$buildInfoPath = Join-Path $Root ".cache\pyinstaller\build-info.json"
$utf8NoBom = [System.Text.UTF8Encoding]::new($false)
[System.IO.File]::WriteAllText($buildInfoPath, $buildInfo, $utf8NoBom)

# 生成 Windows PE VS_VERSION_INFO 文件（无 BOM + # UTF-8 声明），使资源管理器与云端服务器 PE 解析器都能自动读取版本号
$versionFilePath = Join-Path $Root ".cache\pyinstaller\version_info.txt"
$versionFileContent = @"
# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=($vMaj, $vMin, $vPat, 0),
    prodvers=($vMaj, $vMin, $vPat, 0),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          '080404B0',
          [
            StringStruct('CompanyName', 'MoShu ShuGe'),
            StringStruct('FileDescription', '墨枢书阁 - 纯小说阅读与 AI 创作工作台'),
            StringStruct('FileVersion', '$Version.0'),
            StringStruct('InternalName', 'moshu-shuge'),
            StringStruct('OriginalFilename', '墨枢书阁.exe'),
            StringStruct('ProductName', '墨枢书阁'),
            StringStruct('ProductVersion', '$Version')
          ]
        )
      ]
    ),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"@
[System.IO.File]::WriteAllText($versionFilePath, $versionFileContent, $utf8NoBom)

Push-Location $Root
try {
    if (-not $SkipFrontendBuild) {
        Write-Host "[STEP] Building frontend bundle..."
        & npm.cmd --prefix (Join-Path $Root "frontend") run build
        if ($LASTEXITCODE -ne 0) { throw "[ERR] Vue build failed ($LASTEXITCODE)" }
    }
    $FrontendDist = Join-Path $Root "frontend\dist"
    if (-not (Test-Path -LiteralPath (Join-Path $FrontendDist "index.html"))) {
        throw "[ERR] Missing frontend/dist/index.html"
    }

    Write-Host "[STEP] Packaging standalone desktop EXE (v$Version / code $VersionCode)..."
    & (Join-Path $Root ".venv\Scripts\pyinstaller.exe") `
        --noconfirm --clean --onefile --windowed --name $AppName `
        --version-file "$versionFilePath" `
        --distpath $OutDir `
        --workpath (Join-Path $Root ".cache\pyinstaller\work") `
        --specpath (Join-Path $Root ".cache\pyinstaller\spec") `
        --paths $Root `
        --add-data "$FrontendDist;frontend_dist" `
        --add-data "$BridgeMjs;backend\novel\engines" `
        --add-data "$UserscriptJs;backend\novel" `
        --add-data "$buildInfoPath;." `
        --hidden-import backend.updater `
        --hidden-import backend.novel `
        --hidden-import backend.novel.storage `
        --hidden-import backend.novel.manager `
        --hidden-import backend.novel.story_memory `
        --hidden-import backend.novel.task_runner `
        --hidden-import backend.novel.auto_writer `
        --hidden-import backend.novel.tomato `
        --hidden-import backend.novel.illustrations `
        --hidden-import backend.novel.sync `
        --hidden-import backend.novel.bridge_store `
        --hidden-import backend.novel.bridge_sync `
        --hidden-import backend.novel.bridge_client `
        --hidden-import backend.novel.engines `
        --hidden-import backend.novel.engines.workspace `
        --hidden-import backend.novel.engines.deepseek `
        --hidden-import backend.novel.engines.antigravity `
        --hidden-import backend.novel.engines.codex `
        --hidden-import anyio --hidden-import anyio._backends._asyncio `
        --hidden-import uvicorn.logging `
        --hidden-import uvicorn.loops --hidden-import uvicorn.loops.auto `
        --hidden-import uvicorn.protocols --hidden-import uvicorn.protocols.http --hidden-import uvicorn.protocols.http.auto `
        --hidden-import uvicorn.lifespan --hidden-import uvicorn.lifespan.on `
        --hidden-import webview.platforms.edgechromium --hidden-import clr_loader --hidden-import pythonnet `
        (Join-Path $Root "backend\desktop_launcher.py")
    if ($LASTEXITCODE -ne 0) { throw "[ERR] PyInstaller desktop build failed ($LASTEXITCODE)" }

    $BuiltExe = Join-Path $OutDir $ExeName
    if (-not (Test-Path -LiteralPath $BuiltExe)) {
        throw "[ERR] Expected output EXE not found: $BuiltExe"
    }

    # 同步副本至 release 目录（同时生成带版本号的 OTA 上传包）并清理残留旧唐漫阁.exe
    $ReleaseExe = Join-Path $ReleaseDir $ExeName
    $VersionedExe = Join-Path $ReleaseDir "$AppName-v$Version-win64.exe"
    if ([System.IO.Path]::GetFullPath($BuiltExe) -ne [System.IO.Path]::GetFullPath($ReleaseExe)) {
        Copy-Item -LiteralPath $BuiltExe -Destination $ReleaseExe -Force
    }
    Copy-Item -LiteralPath $BuiltExe -Destination $VersionedExe -Force
    $LegacyRootExe = Join-Path $Root "唐漫阁.exe"
    if (Test-Path -LiteralPath $LegacyRootExe) {
        Remove-Item -LiteralPath $LegacyRootExe -Force
    }
    Get-ChildItem -Path $ReleaseDir -Filter "唐漫阁.exe" -Recurse -ErrorAction SilentlyContinue | ForEach-Object {
        Remove-Item -LiteralPath $_.FullName -Force
    }

    $sizeMb = [math]::Round((Get-Item -LiteralPath $BuiltExe).Length / 1MB, 2)
    $exeHash = (Get-FileHash -LiteralPath $BuiltExe -Algorithm SHA256).Hash.ToLower()
    Write-Host "[OK] Built standalone desktop EXE v$Version ($sizeMb MB, SHA256=$exeHash): $BuiltExe"
    Write-Host "[OK] Synced release copy: $ReleaseExe"
    Write-Host "[OK] OTA upload installer: $VersionedExe"
} finally {
    Pop-Location
}
