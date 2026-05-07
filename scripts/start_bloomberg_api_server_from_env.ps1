param(
    [string]$EnvFile = "",
    [switch]$AllowRemoteBind
)

$ErrorActionPreference = "Stop"

function Repair-PrivatePathAcl {
    param([Parameter(Mandatory = $true)][string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) {
        return
    }

    $resolved = (Resolve-Path -LiteralPath $Path).ProviderPath
    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
    if ($null -eq $identity.User) {
        throw "Could not determine current Windows user SID for ACL repair."
    }

    $userSid = $identity.User.Value
    & icacls $resolved /inheritance:r /grant:r "*$($userSid):(F)" "*S-1-5-18:(F)" "*S-1-5-32-544:(F)" | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to restrict ACL on $resolved with icacls exit code $LASTEXITCODE"
    }
}

function Test-Truthy {
    param([AllowNull()][string]$Value)
    if ([string]::IsNullOrWhiteSpace($Value)) {
        return $false
    }

    $normalized = $Value.Trim().ToLowerInvariant()
    return $normalized -in @("1", "true", "yes", "on")
}

if ([string]::IsNullOrWhiteSpace($EnvFile)) {
    $repoRoot = Split-Path -Parent $PSScriptRoot
    $EnvFile = Join-Path $repoRoot "build\runtime\server.env"
}

if (-not (Test-Path -LiteralPath $EnvFile)) {
    throw "Env file not found at $EnvFile"
}
Repair-PrivatePathAcl -Path $EnvFile

$values = @{}
foreach ($line in Get-Content -LiteralPath $EnvFile) {
    $trimmed = $line.Trim()
    if ([string]::IsNullOrWhiteSpace($trimmed) -or $trimmed.StartsWith("#")) {
        continue
    }

    $separator = $trimmed.IndexOf("=")
    if ($separator -lt 1) {
        continue
    }

    $key = $trimmed.Substring(0, $separator).Trim()
    $value = $trimmed.Substring($separator + 1).Trim()
    $values[$key] = $value
}

$listenHost = if ($values.ContainsKey("BBG_API_LISTEN_HOST")) { $values["BBG_API_LISTEN_HOST"] } else { "127.0.0.1" }
$port = if ($values.ContainsKey("BBG_API_PORT")) { [int]$values["BBG_API_PORT"] } else { 8787 }
$requestTimeoutSeconds = if ($values.ContainsKey("BBG_API_REQUEST_TIMEOUT_SECONDS")) { [int]$values["BBG_API_REQUEST_TIMEOUT_SECONDS"] } else { 300 }
$maxBodyBytes = if ($values.ContainsKey("BBG_API_MAX_BODY_BYTES")) { [int]$values["BBG_API_MAX_BODY_BYTES"] } else { 16777216 }
$allowRemoteBindEnabled = [bool]$AllowRemoteBind `
    -or ($values.ContainsKey("BBG_API_ALLOW_REMOTE_BIND") -and (Test-Truthy $values["BBG_API_ALLOW_REMOTE_BIND"])) `
    -or (Test-Truthy $env:BBG_API_ALLOW_REMOTE_BIND)

if (-not $values.ContainsKey("BBG_API_TOKEN") -or [string]::IsNullOrWhiteSpace($values["BBG_API_TOKEN"])) {
    throw "BBG_API_TOKEN is missing in $EnvFile"
}

$apiToken = $values["BBG_API_TOKEN"]
$repoRoot = Split-Path -Parent $PSScriptRoot
$outputExe = Join-Path $repoRoot "build\Release\bbg2pc-server.exe"

if (-not (Test-Path -LiteralPath $outputExe)) {
    throw "Server executable not found at $outputExe. Build it first with scripts\build_bloomberg_api_server.ps1."
}

$env:PATH = "C:\blp\DAPI;$env:PATH"
$env:BBG_API_TOKEN = $apiToken
$env:BBG_API_REQUEST_TIMEOUT_SECONDS = "$requestTimeoutSeconds"
$env:BBG_API_MAX_BODY_BYTES = "$maxBodyBytes"
if ($allowRemoteBindEnabled) {
    $env:BBG_API_ALLOW_REMOTE_BIND = "1"
} else {
    Remove-Item Env:\BBG_API_ALLOW_REMOTE_BIND -ErrorAction SilentlyContinue
}

$serverArgs = @(
    "--host", $listenHost,
    "--port", "$port",
    "--request-timeout-seconds", "$requestTimeoutSeconds",
    "--max-body-bytes", "$maxBodyBytes"
)
if ($allowRemoteBindEnabled) {
    $serverArgs += "--allow-remote-bind"
}

& $outputExe @serverArgs
