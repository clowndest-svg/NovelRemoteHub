<#
.SYNOPSIS
    原子上传「墨枢书阁」Windows (.exe) 或 Android (.apk) 安装包到云端服务器发布目录，并立即验证服务端自动解析结果。
.DESCRIPTION
    严禁硬编码服务器公网 IP 或私钥路径；调用时通过参数注入。
    上传完成后，云端服务端会自动扫描解析安装包内的版本元数据（EXE: PyInstaller/PE；APK: AndroidManifest.xml + build-info.json）与 SHA-256，
    无需手动编辑任何 manifest.json。
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$ServerHost,
    [Parameter(Mandatory = $true)]
    [string]$SshKeyPath,
    [string]$SshUser = "root",
    [ValidateSet("windows", "android", "all")]
    [string]$Platform = "all",
    [string]$InstallerPath,
    [string]$RemoteReleasesDir = "/opt/novel_studio/releases",
    [string]$VerifyUrl = "https://scientificexploration.art/novel/api/updates/latest",
    [switch]$PruneOldInstallers
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot

if (-not (Test-Path -LiteralPath $SshKeyPath)) {
    throw "[ERR] SSH key not found: $SshKeyPath"
}

$targets = @()
if ($InstallerPath) {
    if (-not (Test-Path -LiteralPath $InstallerPath)) {
        throw "[ERR] Installer not found: $InstallerPath"
    }
    $ext = [System.IO.Path]::GetExtension($InstallerPath).ToLower()
    $plat = if ($ext -eq ".apk") { "android" } else { "windows" }
    $targets += @{ Platform = $plat; Path = (Resolve-Path -LiteralPath $InstallerPath).Path; Ext = $ext }
} else {
    $releaseDir = Join-Path $Root "release"
    if ($Platform -in @("windows", "all")) {
        $win = Get-ChildItem -Path $releaseDir -Filter "*win64.exe" -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
        if (-not $win) { $win = Get-Item -LiteralPath (Join-Path $releaseDir "墨枢书阁.exe") -ErrorAction SilentlyContinue }
        if ($win) { $targets += @{ Platform = "windows"; Path = $win.FullName; Ext = ".exe" } }
    }
    if ($Platform -in @("android", "all")) {
        $apk = Get-ChildItem -Path $releaseDir -Filter "*android.apk" -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
        if (-not $apk) { $apk = Get-Item -LiteralPath (Join-Path $releaseDir "墨枢书阁.apk") -ErrorAction SilentlyContinue }
        if ($apk) { $targets += @{ Platform = "android"; Path = $apk.FullName; Ext = ".apk" } }
    }
}

if ($targets.Count -eq 0) {
    throw "[ERR] No installer files found for platform=$Platform"
}

$remoteTarget = "${SshUser}@${ServerHost}"
& ssh -i $SshKeyPath -o BatchMode=yes -o ConnectTimeout=15 $remoteTarget "mkdir -p '$RemoteReleasesDir'"
if ($LASTEXITCODE -ne 0) { throw "[ERR] Failed to prepare remote releases dir" }

$expectedByPlatform = @{}
foreach ($t in $targets) {
    $item = Get-Item -LiteralPath $t.Path
    $fileName = $item.Name
    $localSha = (Get-FileHash -LiteralPath $t.Path -Algorithm SHA256).Hash.ToLower()
    $sizeDisplay = if ($item.Length -lt 1MB) { "$([math]::Round($item.Length / 1KB, 1)) KB" } else { "$([math]::Round($item.Length / 1MB, 2)) MB" }
    Write-Host "[STEP] Uploading [$($t.Platform)] $fileName ($sizeDisplay, sha256=$localSha) -> ${remoteTarget}:${RemoteReleasesDir}"

    $remotePart = "$RemoteReleasesDir/.${fileName}.part"
    $remoteFinal = "$RemoteReleasesDir/${fileName}"
    & scp -i $SshKeyPath -o BatchMode=yes -o ConnectTimeout=15 $t.Path "${remoteTarget}:${remotePart}"
    if ($LASTEXITCODE -ne 0) { throw "[ERR] SCP upload failed for $fileName" }

    $promoteCmd = "chmod 0644 '$remotePart' && mv -f '$remotePart' '$remoteFinal'"
    if ($PruneOldInstallers) {
        $extGlob = "*" + $t.Ext
        $promoteCmd += " && find '$RemoteReleasesDir' -maxdepth 1 -type f -name '$extGlob' ! -name '$fileName' -delete"
    }
    & ssh -i $SshKeyPath -o BatchMode=yes -o ConnectTimeout=15 $remoteTarget $promoteCmd
    if ($LASTEXITCODE -ne 0) { throw "[ERR] Failed to promote $fileName" }
    $expectedByPlatform[$t.Platform] = @{ Name = $fileName; Sha = $localSha }
}

Write-Host "[STEP] Verifying server auto-parser at $VerifyUrl ..."
$respRaw = & curl.exe -fsS --max-time 15 $VerifyUrl
if ($LASTEXITCODE -ne 0 -or -not $respRaw) { throw "[ERR] Failed to fetch $VerifyUrl" }
$respObj = $respRaw | ConvertFrom-Json
if (-not $respObj.ok) {
    throw "[ERR] Server auto-parser returned ok=false"
}
foreach ($plat in $expectedByPlatform.Keys) {
    $pkg = $respObj.$plat
    if (-not $pkg) {
        throw "[ERR] Server auto-parser did not return a $plat installer record"
    }
    $expSha = $expectedByPlatform[$plat].Sha
    if ($pkg.sha256 -ne $expSha) {
        throw "[ERR] SHA256 mismatch for ${plat}! local=$expSha remote=$($pkg.sha256)"
    }
    Write-Host "[OK] Server auto-parsed [$plat]: $($pkg.filename) v$($pkg.version) (code=$($pkg.version_code), source=$($pkg.parse_source))"
}
