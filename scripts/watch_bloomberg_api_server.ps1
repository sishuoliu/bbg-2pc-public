param(
    [string]$ServerTaskName = "bbg2pc-server",
    [string]$EnvFile = "",
    [string]$BaseUrl = "http://127.0.0.1:8787",
    [int]$IntervalSeconds = 60,
    [int]$MaxFailures = 3,
    [string]$LogDir = ""
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$runtimeDir = Join-Path $repoRoot "build\runtime"
if ([string]::IsNullOrWhiteSpace($EnvFile)) {
    $EnvFile = Join-Path $runtimeDir "server.env"
}
if ([string]::IsNullOrWhiteSpace($LogDir)) {
    $LogDir = Join-Path $runtimeDir "logs"
}

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$logPath = Join-Path $LogDir "watchdog.log"

function Rotate-LogIfLarge {
    param([string]$Path, [int64]$MaxBytes = 5242880, [int]$Keep = 5)
    if (-not (Test-Path $Path)) {
        return
    }
    $item = Get-Item -LiteralPath $Path
    if ($item.Length -lt $MaxBytes) {
        return
    }
    for ($index = $Keep; $index -ge 1; $index--) {
        $source = if ($index -eq 1) { $Path } else { "$Path.$($index - 1)" }
        $target = "$Path.$index"
        if (Test-Path $source) {
            Move-Item -LiteralPath $source -Destination $target -Force
        }
    }
}

function Write-WatchdogLog {
    param([string]$Message)
    Rotate-LogIfLarge -Path $logPath
    $timestamp = (Get-Date).ToString("s")
    Add-Content -Path $logPath -Encoding UTF8 -Value "[$timestamp] $Message"
}

function Read-EnvFile {
    param([string]$Path)
    $values = @{}
    if (-not (Test-Path $Path)) {
        return $values
    }
    foreach ($line in Get-Content -LiteralPath $Path) {
        $trimmed = $line.Trim()
        if ([string]::IsNullOrWhiteSpace($trimmed) -or $trimmed.StartsWith("#")) {
            continue
        }
        $separator = $trimmed.IndexOf("=")
        if ($separator -lt 1) {
            continue
        }
        $key = $trimmed.Substring(0, $separator).Trim()
        $value = $trimmed.Substring($separator + 1).Trim().Trim("'").Trim('"')
        $values[$key] = $value
    }
    return $values
}

function Test-BridgeHealth {
    param([string]$Url, [string]$Token)
    Invoke-RestMethod -Method Get -Uri ($Url.TrimEnd("/") + "/healthz") -TimeoutSec 10 | Out-Null
    if (-not [string]::IsNullOrWhiteSpace($Token)) {
        $headers = @{ Authorization = "Bearer $Token" }
        $desktop = Invoke-RestMethod -Method Get -Uri ($Url.TrimEnd("/") + "/api/v1/health") -Headers $headers -TimeoutSec 20
        if ($desktop.ok -ne $true) {
            throw "Desktop API health returned ok=false"
        }
    }
}

$failures = 0
Write-WatchdogLog "watchdog started for task '$ServerTaskName' at $BaseUrl"

while ($true) {
    try {
        $envValues = Read-EnvFile -Path $EnvFile
        $token = ""
        if ($envValues.ContainsKey("BBG_API_TOKEN")) {
            $token = [string]$envValues["BBG_API_TOKEN"]
        }
        Test-BridgeHealth -Url $BaseUrl -Token $token
        if ($failures -gt 0) {
            Write-WatchdogLog "health recovered after $failures failure(s)"
        }
        $failures = 0
    } catch {
        $failures += 1
        Write-WatchdogLog "health failure $failures/${MaxFailures}: $($_.Exception.Message)"
        if ($failures -ge $MaxFailures) {
            try {
                Write-WatchdogLog "restarting scheduled task '$ServerTaskName'"
                Stop-ScheduledTask -TaskName $ServerTaskName -ErrorAction SilentlyContinue
                Start-Sleep -Seconds 2
                Start-ScheduledTask -TaskName $ServerTaskName
                $failures = 0
            } catch {
                Write-WatchdogLog "failed to restart '$ServerTaskName': $($_.Exception.Message)"
            }
        }
    }
    Start-Sleep -Seconds ([Math]::Max($IntervalSeconds, 10))
}
