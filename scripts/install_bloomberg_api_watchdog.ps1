param(
    [string]$TaskName = "bbg2pc-watchdog",
    [string]$ServerTaskName = "bbg2pc-server",
    [string]$EnvFile = "",
    [string]$BaseUrl = "http://127.0.0.1:8787",
    [int]$IntervalSeconds = 60,
    [int]$MaxFailures = 3,
    [switch]$StartupFolder,
    [switch]$StartNow
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$runtimeDir = Join-Path $repoRoot "build\runtime"
$watchScript = Join-Path $PSScriptRoot "watch_bloomberg_api_server.ps1"

if ([string]::IsNullOrWhiteSpace($EnvFile)) {
    $EnvFile = Join-Path $runtimeDir "server.env"
}
if (-not (Test-Path $watchScript)) {
    throw "Watchdog script not found: $watchScript"
}
if (-not (Test-Path $EnvFile)) {
    throw "Env file not found at $EnvFile. Install the server task first."
}

$argument = @(
    "-NoProfile",
    "-ExecutionPolicy", "Bypass",
    "-File", "`"$watchScript`"",
    "-ServerTaskName", "`"$ServerTaskName`"",
    "-EnvFile", "`"$EnvFile`"",
    "-BaseUrl", "`"$BaseUrl`"",
    "-IntervalSeconds", "$IntervalSeconds",
    "-MaxFailures", "$MaxFailures"
) -join " "

if ($StartupFolder) {
    $startupDir = [Environment]::GetFolderPath("Startup")
    $startupBat = Join-Path $startupDir "$TaskName.bat"
    Set-Content -Path $startupBat -Encoding ASCII -Value @"
@echo off
start "$TaskName" /min powershell.exe $argument
"@
    Write-Host "Installed watchdog Startup launcher: $startupBat"
    Write-Host "Server task: $ServerTaskName"
    Write-Host "Base URL: $BaseUrl"
    Write-Host "Env file: $EnvFile"
    if ($StartNow) {
        Start-Process -FilePath "cmd.exe" -ArgumentList "/c",$startupBat -WindowStyle Minimized
        Write-Host "Started watchdog Startup launcher."
    }
    return
}

$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $argument
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Days 365)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null

Write-Host "Installed watchdog scheduled task: $TaskName"
Write-Host "Server task: $ServerTaskName"
Write-Host "Base URL: $BaseUrl"
Write-Host "Env file: $EnvFile"

if ($StartNow) {
    Start-ScheduledTask -TaskName $TaskName
    Write-Host "Started watchdog scheduled task: $TaskName"
}
