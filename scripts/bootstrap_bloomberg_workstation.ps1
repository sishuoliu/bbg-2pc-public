param(
    [string]$ProjectRoot = "",
    [string]$PythonExe = "",
    [switch]$InstallMissingPython,
    [switch]$IncludeHttpMcp,
    [switch]$SkipLiveSmoke,
    [switch]$NoStart
)

$ErrorActionPreference = "Stop"

function Resolve-ProjectRoot {
    param([string]$Requested)
    if (-not [string]::IsNullOrWhiteSpace($Requested)) {
        return [System.IO.Path]::GetFullPath($Requested)
    }
    return [System.IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
}

function Test-ExternalCommand {
    param([string]$Name)
    return $null -ne (Get-Command $Name -ErrorAction SilentlyContinue)
}

function Get-PythonCommand {
    param([string]$Requested)
    if (-not [string]::IsNullOrWhiteSpace($Requested)) {
        return @{ Command = $Requested; Args = @() }
    }
    if (Test-ExternalCommand "py") {
        return @{ Command = "py"; Args = @("-3") }
    }
    if (Test-ExternalCommand "python") {
        return @{ Command = "python"; Args = @() }
    }
    if (Test-ExternalCommand "python3") {
        return @{ Command = "python3"; Args = @() }
    }
    return $null
}

function Ensure-Python {
    param([string]$Requested, [bool]$AllowInstall)
    $python = Get-PythonCommand -Requested $Requested
    if ($null -ne $python) {
        return $python
    }
    if (-not $AllowInstall) {
        throw "Python 3.10+ was not found. Install Python first or rerun with -InstallMissingPython when winget is available."
    }
    if (-not (Test-ExternalCommand "winget")) {
        throw "Python is missing and winget is not available. Install Python 3.10+ manually, then rerun this script."
    }
    Write-Host "Python not found. Installing Python 3.12 with winget..."
    & winget install --id Python.Python.3.12 --exact --source winget --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) {
        throw "winget Python install failed with exit code $LASTEXITCODE"
    }
    $env:PATH = [System.Environment]::GetEnvironmentVariable("PATH", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("PATH", "User")
    $python = Get-PythonCommand -Requested $Requested
    if ($null -eq $python) {
        throw "Python install completed, but no python command is visible in this shell. Open a new PowerShell window and rerun."
    }
    return $python
}

function Invoke-Python {
    param(
        [hashtable]$Python,
        [string[]]$Arguments
    )
    & $Python.Command @($Python.Args) @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Python command failed with exit code ${LASTEXITCODE}: $($Arguments -join ' ')"
    }
}

function Assert-FileExists {
    param([string]$Path, [string]$Message)
    if (-not (Test-Path -LiteralPath $Path)) {
        throw $Message
    }
}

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

function Invoke-Bbg {
    param(
        [string]$VenvPython,
        [string[]]$Arguments,
        [bool]$AllowFailure = $false
    )
    & $VenvPython -m bbg2pc.cli @Arguments
    $code = $LASTEXITCODE
    if ($code -ne 0 -and -not $AllowFailure) {
        throw "bbg command failed with exit code ${code}: $($Arguments -join ' ')"
    }
    return $code
}

$root = Resolve-ProjectRoot -Requested $ProjectRoot
Set-Location $root

$compiler = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$blpManagedDll = "C:\blp\API\Office Tools\Bloomberglp.Blpapi.dll"
Assert-FileExists -Path $compiler -Message "C# compiler not found at $compiler. Enable/install .NET Framework developer components, then rerun."
Assert-FileExists -Path $blpManagedDll -Message "Bloomberg .NET API assembly not found at $blpManagedDll. Install Bloomberg Terminal/Desktop API components, then rerun."

$python = Ensure-Python -Requested $PythonExe -AllowInstall ([bool]$InstallMissingPython)

$venvDir = Join-Path $root ".venv"
$venvPython = Join-Path $venvDir "Scripts\python.exe"
if (-not (Test-Path -LiteralPath $venvPython)) {
    Write-Host "Creating virtual environment: $venvDir"
    Invoke-Python -Python $python -Arguments @("-m", "venv", $venvDir)
}

Write-Host "Installing bbg-2pc package..."
& $venvPython -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) {
    throw "pip upgrade failed with exit code $LASTEXITCODE"
}
$packageSpec = if ($IncludeHttpMcp) { ".[http]" } else { "." }
& $venvPython -m pip install -e $packageSpec
if ($LASTEXITCODE -ne 0) {
    throw "package install failed with exit code $LASTEXITCODE"
}

$serverEnv = Join-Path $root "build\runtime\server.env"
if (-not (Test-Path -LiteralPath $serverEnv)) {
    Write-Host "Creating private server env file."
    Invoke-Bbg -VenvPython $venvPython -Arguments @("init", "server-env", "--path", $serverEnv) | Out-Null
} else {
    Write-Host "Using existing private server env file: $serverEnv"
}
Repair-PrivatePathAcl -Path $serverEnv

$installArgs = @("install", "windows-task", "--env-file", $serverEnv, "--build")
if (-not $NoStart) {
    $installArgs += "--start-now"
}
Invoke-Bbg -VenvPython $venvPython -Arguments $installArgs | Out-Null

Invoke-Bbg -VenvPython $venvPython -Arguments @(
    "init",
    "local-client",
    "--from-server-env",
    $serverEnv,
    "--base-url",
    "http://127.0.0.1:8787",
    "--overwrite"
) | Out-Null

if (-not $NoStart) {
    Start-Sleep -Seconds 5
}

$statusArgs = @("deployment", "status", "--json")
if (-not $SkipLiveSmoke) {
    $statusArgs += "--live"
}
$statusCode = Invoke-Bbg -VenvPython $venvPython -Arguments $statusArgs -AllowFailure $true

Write-Host ""
Write-Host "Bootstrap complete."
Write-Host "Project root: $root"
Write-Host "Server env: $serverEnv"
Write-Host "Venv python: $venvPython"
Write-Host "MCP stdio command: $(Join-Path $venvDir 'Scripts\bbg-mcp.exe')"
if ($IncludeHttpMcp) {
    Write-Host "MCP HTTP command: $(Join-Path $venvDir 'Scripts\bbg-mcp-http.exe') --host 127.0.0.1 --port 8000"
}

if ($statusCode -ne 0) {
    throw "Deployment status check failed with exit code $statusCode. Review the redacted status output above."
}
