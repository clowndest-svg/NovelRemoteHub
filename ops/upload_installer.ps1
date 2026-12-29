<#
.SYNOPSIS
    原子上传「墨枢书阁」Windows 安装包到云端服务器发布目录，并立即验证服务端自动解析结果。
.DESCRIPTION
    严禁硬编码服务器公网 IP 或私钥路径；调用时通过参数或环境变量注入。
    上传完成后，云端服务端会自动扫描解析安装包内的 PyInstaller/PE 版本信息与 SHA-256，
    无需手动编辑任何 manifest.json。
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$ServerHost,
    [Parameter(Mandatory = $true)]
    [string]$SshKeyPath,
    [string]$SshUser = "root",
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

if (-not $InstallerPath) {
    $releaseDir = Join-Path $Root "release"
    $candidate = Get-ChildItem -Path $releaseDir -Filter "*win64.exe" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
    if ($candidate) {
        $InstallerPath = $candidate.FullName
    } else {
        $InstallerPath = Join-Path $releaseDir "墨枢书阁.exe"
    }
}
if (-not (Test-Path -LiteralPath $InstallerPath)) {
    throw "[ERR] Installer not found: $InstallerPath"
}

$fileItem = Get-Item -LiteralPath $InstallerPath
$fileName = $fileItem.Name
$localSha = (Get-FileHash -LiteralPath $InstallerPath -Algorithm SHA256).Hash.ToLower()
$sizeMb = [math]::Round($fileItem.Length / 1MB, 2)
Write-Host "[STEP] Uploading $fileName ($sizeMb MB, sha256=$localSha) -> ${SshUser}@${ServerHost}:${RemoteReleasesDir}"

$remoteTarget = "${SshUser}@${ServerHost}"
$remotePart = "$RemoteReleasesDir/.${fileName}.part"
$remoteFinal = "$RemoteReleasesDir/${fileName}"

& ssh -i $SshKeyPath -o BatchMode=yes -o ConnectTimeout=15 $remoteTarget "mkdir -p '$RemoteReleasesDir'"
if ($LASTEXITCODE -ne 0) { throw "[ERR] Failed to prepare remote releases dir" }

& scp -i $SshKeyPath -o BatchMode=yes -o ConnectTimeout=15 $InstallerPath "${remoteTarget}:${remotePart}"
if ($LASTEXITCODE -ne 0) { throw "[ERR] SCP upload failed" }

$promoteCmd = "chmod 0644 '$remotePart' && mv -f '$remotePart' '$remoteFinal'"
if ($PruneOldInstallers) {
    $promoteCmd += " && find '$RemoteReleasesDir' -maxdepth 1 -type f -name '*.exe' ! -name '$fileName' -delete"
}
& ssh -i $SshKeyPath -o BatchMode=yes -o ConnectTimeout=15 $remoteTarget $promoteCmd
if ($LASTEXITCODE -ne 0) { throw "[ERR] Failed to promote uploaded installer" }

Write-Host "[STEP] Verifying server auto-parser at $VerifyUrl ..."
$respRaw = & curl.exe -fsS --max-time 15 $VerifyUrl
if ($LASTEXITCODE -ne 0 -or -not $respRaw) { throw "[ERR] Failed to fetch $VerifyUrl" }
$respObj = $respRaw | ConvertFrom-Json
if (-not $respObj.ok -or -not $respObj.windows) {
    throw "[ERR] Server auto-parser did not return a windows installer record"
}
if ($respObj.windows.sha256 -ne $localSha) {
    throw "[ERR] SHA256 mismatch! local=$localSha remote=$($respObj.windows.sha256)"
}
Write-Host "[OK] Server auto-parsed installer: $($respObj.windows.filename) v$($respObj.windows.version) (code=$($respObj.windows.version_code), source=$($respObj.windows.parse_source))"
