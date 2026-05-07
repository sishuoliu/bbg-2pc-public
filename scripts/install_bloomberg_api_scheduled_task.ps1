param(
    [string]$TaskName = "bbg2pc-server",
    [string]$EnvFile = "",
    [string]$ApiToken = "",
    [string]$ListenHost = "127.0.0.1",
    [int]$Port = 8787,
    [int]$RequestTimeoutSeconds = 300,
    [int]$MaxBodyBytes = 16777216,
    [int]$DelaySeconds = 30,
    [switch]$AllowRemoteBind,
    [switch]$Build,
    [switch]$StartNow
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

$repoRoot = Split-Path -Parent $PSScriptRoot
$buildScript = Join-Path $PSScriptRoot "build_bloomberg_api_server.ps1"
$startScript = Join-Path $PSScriptRoot "start_bloomberg_api_server_from_env.ps1"
$serverExe = Join-Path $repoRoot "build\Release\bbg2pc-server.exe"
$runtimeDir = Join-Path $repoRoot "build\runtime"
$logDir = Join-Path $runtimeDir "logs"

if ([string]::IsNullOrWhiteSpace($EnvFile)) {
    $EnvFile = Join-Path $runtimeDir "server.env"
}

if ($Build) {
    & $buildScript
}

if (-not (Test-Path $serverExe)) {
    throw "Server executable not found at $serverExe. Run with -Build or build it first."
}

New-Item -ItemType Directory -Force -Path $runtimeDir | Out-Null
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

if (-not [string]::IsNullOrWhiteSpace($ApiToken)) {
    $envContent = @(
        "BBG_API_LISTEN_HOST=$ListenHost"
        "BBG_API_PORT=$Port"
        "BBG_API_TOKEN=$ApiToken"
        "BBG_API_REQUEST_TIMEOUT_SECONDS=$RequestTimeoutSeconds"
        "BBG_API_MAX_BODY_BYTES=$MaxBodyBytes"
    )
    if ($AllowRemoteBind) {
        $envContent += "BBG_API_ALLOW_REMOTE_BIND=1"
    }
    Set-Content -LiteralPath $EnvFile -Value $envContent -Encoding ASCII
} elseif (-not (Test-Path -LiteralPath $EnvFile)) {
    throw "Env file not found at $EnvFile. Pass -ApiToken once to create it, or create it manually."
}
Repair-PrivatePathAcl -Path $EnvFile

$allowRemoteBindLiteral = if ($AllowRemoteBind) { '$true' } else { '$false' }

$taskScript = @"
`$ErrorActionPreference = "Stop"
Set-Location "$repoRoot"
`$logDir = "$logDir"
`$serverStartScript = "$startScript"
`$serverEnvFile = "$EnvFile"
`$allowRemoteBind = $allowRemoteBindLiteral
New-Item -ItemType Directory -Force -Path `$logDir | Out-Null
`$stdout = Join-Path `$logDir "scheduled-task.stdout.log"
`$stderr = Join-Path `$logDir "scheduled-task.stderr.log"
function Rotate-LogIfLarge {
    param([string]`$Path, [int64]`$MaxBytes = 5242880, [int]`$Keep = 5)
    if (-not (Test-Path `$Path)) {
        return
    }
    `$item = Get-Item -LiteralPath `$Path
    if (`$item.Length -lt `$MaxBytes) {
        return
    }
    for (`$index = `$Keep; `$index -ge 1; `$index--) {
        `$source = if (`$index -eq 1) { `$Path } else { "`$Path.`$(`$index - 1)" }
        `$target = "`$Path.`$index"
        if (Test-Path `$source) {
            Move-Item -LiteralPath `$source -Destination `$target -Force
        }
    }
}
Rotate-LogIfLarge -Path `$stdout
Rotate-LogIfLarge -Path `$stderr
`$utf8NoBom = New-Object System.Text.UTF8Encoding(`$false)
`$stdoutWriter = New-Object System.IO.StreamWriter(`$stdout, `$true, `$utf8NoBom)
`$stderrWriter = New-Object System.IO.StreamWriter(`$stderr, `$true, `$utf8NoBom)

try {
    `$timestamp = (Get-Date).ToString("s")
    `$stdoutWriter.WriteLine("[`$timestamp] starting bbg2pc server from scheduled task")
    `$stdoutWriter.WriteLine("[`$timestamp] scheduled task logs are UTF-8 without BOM")
    `$stdoutWriter.Flush()

    `$psi = New-Object System.Diagnostics.ProcessStartInfo
    `$psi.FileName = "powershell.exe"
    `$quote = [char]34
    `$psi.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `$quote`$serverStartScript`$quote -EnvFile `$quote`$serverEnvFile`$quote"
    if (`$allowRemoteBind) {
        `$psi.Arguments += " -AllowRemoteBind"
    }
    `$psi.WorkingDirectory = "$repoRoot"
    `$psi.UseShellExecute = `$false
    `$psi.RedirectStandardOutput = `$true
    `$psi.RedirectStandardError = `$true
    `$psi.CreateNoWindow = `$true

    `$process = New-Object System.Diagnostics.Process
    `$process.StartInfo = `$psi

    `$stdoutHandler = [System.Diagnostics.DataReceivedEventHandler]{
        param(`$sender, `$eventArgs)
        if (`$null -ne `$eventArgs.Data) {
            `$stdoutWriter.WriteLine(`$eventArgs.Data)
            `$stdoutWriter.Flush()
        }
    }
    `$stderrHandler = [System.Diagnostics.DataReceivedEventHandler]{
        param(`$sender, `$eventArgs)
        if (`$null -ne `$eventArgs.Data) {
            `$stderrWriter.WriteLine(`$eventArgs.Data)
            `$stderrWriter.Flush()
        }
    }

    `$process.add_OutputDataReceived(`$stdoutHandler)
    `$process.add_ErrorDataReceived(`$stderrHandler)

    if (-not `$process.Start()) {
        throw "Failed to start bbg2pc server process"
    }

    `$process.BeginOutputReadLine()
    `$process.BeginErrorReadLine()
    `$process.WaitForExit()

    `$timestamp = (Get-Date).ToString("s")
    if (`$process.ExitCode -ne 0) {
        `$stderrWriter.WriteLine("[`$timestamp] bbg2pc server exited with code `$(`$process.ExitCode)")
        exit `$process.ExitCode
    }

    `$stdoutWriter.WriteLine("[`$timestamp] bbg2pc server exited with code 0")
} finally {
    if (`$null -ne `$process) {
        if (`$null -ne `$stdoutHandler) {
            `$process.remove_OutputDataReceived(`$stdoutHandler)
        }
        if (`$null -ne `$stderrHandler) {
            `$process.remove_ErrorDataReceived(`$stderrHandler)
        }
        `$process.Dispose()
    }
    `$stdoutWriter.Dispose()
    `$stderrWriter.Dispose()
}
"@

$encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($taskScript))
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -EncodedCommand $encoded"
$trigger = New-ScheduledTaskTrigger -AtLogOn
if ($DelaySeconds -gt 0) {
    $trigger.Delay = "PT${DelaySeconds}S"
}

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Days 365)

$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
$task = New-ScheduledTask -Action $action -Trigger $trigger -Settings $settings -Principal $principal

Register-ScheduledTask -TaskName $TaskName -InputObject $task -Force | Out-Null

Write-Host "Installed scheduled task: $TaskName"
Write-Host "Repo root: $repoRoot"
Write-Host "Env file: $EnvFile"
Write-Host "Log directory: $logDir"
Write-Host "Listen address stays controlled by server.env; recommended value is 127.0.0.1:$Port"
if ($AllowRemoteBind) {
    Write-Warning "Remote bind is enabled. Use only behind an authenticated gateway on a private network."
}

if ($StartNow) {
    Start-ScheduledTask -TaskName $TaskName
    Write-Host "Started scheduled task: $TaskName"
}
