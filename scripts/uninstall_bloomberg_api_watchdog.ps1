param(
    [string]$TaskName = "bbg2pc-watchdog",
    [switch]$StartupFolder,
    [switch]$Stop
)

$ErrorActionPreference = "Stop"

if ($StartupFolder) {
    $startupDir = [Environment]::GetFolderPath("Startup")
    $startupBat = Join-Path $startupDir "$TaskName.bat"
    if (Test-Path $startupBat) {
        Remove-Item -LiteralPath $startupBat -Force
        Write-Host "Removed watchdog Startup launcher: $startupBat"
    } else {
        Write-Host "Watchdog Startup launcher not found: $startupBat"
    }
    return
}

if ($Stop) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
}

if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed watchdog scheduled task: $TaskName"
} else {
    Write-Host "Watchdog scheduled task not found: $TaskName"
}
