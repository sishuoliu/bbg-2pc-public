param(
    [string]$BaseUrl = "",
    [string]$ApiToken = "",
    [string]$PythonExe = "",
    [string]$Security = "EURUSD Curncy",
    [string]$Fields = "BID,ASK",
    [switch]$SkipPython,
    [switch]$AllowWorkflowReview
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $repoRoot "build\runtime\server.env"
$watchOptions = @("interval=1")
$watchTimeoutSeconds = 20
$watchMaxEvents = 100

function Write-Step {
    param([string]$Name)

    Write-Host ""
    Write-Host "== $Name =="
}

function Assert-True {
    param(
        [bool]$Condition,
        [string]$Message
    )

    if (-not $Condition) {
        throw $Message
    }
}

function Test-WorkflowReviewError {
    param($ResponseError)

    return (
        $null -ne $ResponseError -and
        [string]$ResponseError.category -eq "LIMIT" -and
        [string]$ResponseError.subcategory -eq "WORKFLOW_REVIEW_NEEDED"
    )
}

function Get-PreviousBusinessDateUtc {
    $date = (Get-Date).ToUniversalTime().Date.AddDays(-1)
    while ($date.DayOfWeek -eq [System.DayOfWeek]::Saturday -or $date.DayOfWeek -eq [System.DayOfWeek]::Sunday) {
        $date = $date.AddDays(-1)
    }

    return $date
}

function Format-UtcDate {
    param([DateTime]$Value)

    return $Value.ToString("yyyy-MM-dd", [System.Globalization.CultureInfo]::InvariantCulture)
}

function Format-UtcDateTime {
    param([DateTime]$Value)

    return $Value.ToString("yyyy-MM-ddTHH:mm:ssZ", [System.Globalization.CultureInfo]::InvariantCulture)
}

function Assert-BloombergResponseOk {
    param(
        $Response,
        [string]$Label,
        [int]$MinMessages = 1
    )

    Assert-True ($Response.ok -eq $true) "$Label request failed."

    $messages = @()
    if ($null -ne $Response.data -and $null -ne $Response.data.messages) {
        $messages = @($Response.data.messages)
    }

    if ($MinMessages -gt 0) {
        Assert-True ($messages.Count -ge $MinMessages) "$Label returned fewer than $MinMessages Bloomberg messages."
    }

    foreach ($message in $messages) {
        if ($null -ne $message.payload.responseError) {
            $responseErrorJson = $message.payload.responseError | ConvertTo-Json -Compress -Depth 8
            throw "$Label returned Bloomberg responseError: $responseErrorJson"
        }
    }

    return $messages
}

function Import-ServerEnv {
    param([string]$Path)

    $values = @{}
    if (-not (Test-Path $Path)) {
        return $values
    }

    foreach ($line in Get-Content $Path) {
        if ([string]::IsNullOrWhiteSpace($line) -or $line.TrimStart().StartsWith("#")) {
            continue
        }

        if ($line -match "^(.*?)=(.*)$") {
            $name = $matches[1].Trim()
            $value = $matches[2]
            $values[$name] = $value
            Set-Item -Path ("Env:" + $name) -Value $value
        }
    }

    return $values
}

function Resolve-PythonExecutable {
    param([string]$Requested)

    if (-not [string]::IsNullOrWhiteSpace($Requested)) {
        return $Requested
    }

    $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
    if ($pythonCommand) {
        return $pythonCommand.Source
    }

    throw "Python executable was not found. Pass -PythonExe or use -SkipPython."
}

function Invoke-ApiJson {
    param(
        [string]$BaseUrl,
        [string]$Path,
        [string]$Method = "GET",
        [string]$ApiToken = "",
        [bool]$RequireAuth = $false,
        $Body = $null
    )

    $params = @{
        Uri = $BaseUrl.TrimEnd("/") + $Path
        Method = $Method
    }

    if ($RequireAuth) {
        Assert-True (-not [string]::IsNullOrWhiteSpace($ApiToken)) "BBG_API_TOKEN is required for $Path"
        $params.Headers = @{ Authorization = "Bearer $ApiToken" }
    }

    if ($null -ne $Body) {
        $params.Body = ($Body | ConvertTo-Json -Depth 10 -Compress)
        $params.ContentType = "application/json"
    }

    return Invoke-RestMethod @params
}

function Start-WatcherJob {
    param(
        [string]$RepoRoot,
        [string]$BaseUrl,
        [string]$ApiToken,
        [string]$Security,
        [string]$Fields,
        [int]$MaxEvents,
        [int]$TimeoutSeconds,
        [string]$EndpointPath = "/api/v1/blp/subscribe"
    )

    $jobScript = {
        param($JobRepoRoot, $JobBaseUrl, $JobApiToken, $JobSecurity, $JobFields, $JobMaxEvents, $JobTimeoutSeconds, $JobEndpointPath)

        Set-Location $JobRepoRoot
        $env:BBG_API_BASE_URL = $JobBaseUrl
        $env:BBG_API_TOKEN = $JobApiToken

        if ($JobEndpointPath -eq "/api/v1/blp/subscribe") {
            & .\examples\watch_mktdata_stream.ps1 `
                -Security $JobSecurity `
                -Fields $JobFields `
                -MaxEvents $JobMaxEvents `
                -TimeoutSeconds $JobTimeoutSeconds
            return
        }

        $payload = @{
            service = "//blp/mktdata"
            securities = @($JobSecurity)
            fields = @(
                $JobFields.Split(",") |
                ForEach-Object { $_.Trim() } |
                Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
            )
            options = @("interval=1")
            max_events = $JobMaxEvents
            timeout_seconds = $JobTimeoutSeconds
        }

        $request = [System.Net.HttpWebRequest]::Create($JobBaseUrl.TrimEnd("/") + $JobEndpointPath)
        $request.Method = "POST"
        $request.ContentType = "application/json"
        $request.Headers["Authorization"] = "Bearer $JobApiToken"
        $request.AllowReadStreamBuffering = $false
        $request.KeepAlive = $false

        $json = ($payload | ConvertTo-Json -Depth 10 -Compress)
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($json)
        $request.ContentLength = $bytes.Length

        $requestStream = $request.GetRequestStream()
        try {
            $requestStream.Write($bytes, 0, $bytes.Length)
        } finally {
            $requestStream.Close()
        }

        $response = $request.GetResponse()
        try {
            $reader = New-Object System.IO.StreamReader($response.GetResponseStream())
            while (-not $reader.EndOfStream) {
                $line = $reader.ReadLine()
                if ($null -ne $line) {
                    Write-Output $line
                }
            }
        } finally {
            $response.Close()
        }
    }

    return Start-Job -ScriptBlock $jobScript -ArgumentList $RepoRoot, $BaseUrl, $ApiToken, $Security, $Fields, $MaxEvents, $TimeoutSeconds, $EndpointPath
}

function Stop-WatcherJobs {
    param([System.Management.Automation.Job[]]$Jobs)

    foreach ($job in @($Jobs | Where-Object { $null -ne $_ })) {
        try {
            Stop-Job -Job $job -ErrorAction SilentlyContinue | Out-Null
        } catch {
        }

        try {
            Receive-Job -Job $job -Wait -ErrorAction SilentlyContinue | Out-Null
        } catch {
        }

        try {
            Remove-Job -Job $job -Force -ErrorAction SilentlyContinue | Out-Null
        } catch {
        }
    }
}

function Get-MatchingSubscriptions {
    param(
        $StatusResponse,
        [string]$Security,
        [string[]]$Fields,
        [string[]]$Options
    )

    $expectedFields = @($Fields | Sort-Object)
    $expectedOptions = @($Options | Sort-Object)
    $subscriptions = @($StatusResponse.data.subscriptions)

    return @(
        $subscriptions | Where-Object {
            $_.security -eq $Security -and
            ((@($_.fields | Sort-Object) -join ",") -eq ($expectedFields -join ",")) -and
            ((@($_.options | Sort-Object) -join ",") -eq ($expectedOptions -join ","))
        }
    )
}

function Wait-ForMatchingSubscriptions {
    param(
        [string]$BaseUrl,
        [string]$ApiToken,
        [string]$Security,
        [string[]]$Fields,
        [string[]]$Options,
        [switch]$RequireSubscribed,
        [int]$Attempts = 6,
        [int]$DelaySeconds = 1
    )

    $lastStatus = $null
    $lastMatches = @()

    for ($attempt = 0; $attempt -lt $Attempts; $attempt++) {
        $lastStatus = Invoke-ApiJson -BaseUrl $BaseUrl -Path "/api/v1/mktdata/status" -Method "GET" -ApiToken $ApiToken -RequireAuth $true
        $lastMatches = @(Get-MatchingSubscriptions -StatusResponse $lastStatus -Security $Security -Fields $Fields -Options $Options)

        if ($RequireSubscribed) {
            $subscribedMatches = @($lastMatches | Where-Object { $_.isSubscribed -eq $true })
            if ($subscribedMatches.Count -gt 0) {
                return [pscustomobject]@{
                    Status = $lastStatus
                    Matches = $subscribedMatches
                }
            }
        } elseif ($lastMatches.Count -gt 0) {
            return [pscustomobject]@{
                Status = $lastStatus
                Matches = $lastMatches
            }
        }

        Start-Sleep -Seconds $DelaySeconds
    }

    $lastSubscriptionsJson = @($lastStatus.data.subscriptions) | ConvertTo-Json -Compress -Depth 8
    if ($RequireSubscribed) {
        throw "Timed out waiting for matching subscribed subscriptions. Last subscriptions: $lastSubscriptionsJson"
    }

    throw "Timed out waiting for matching subscriptions. Last subscriptions: $lastSubscriptionsJson"
}

function Get-ReferencePxLast {
    param(
        $Response,
        [string]$Label,
        [switch]$AllowWorkflowReview
    )

    $messages = @($Response.data.messages)
    Assert-True ($messages.Count -gt 0) "$Label returned no messages."

    $firstPayload = $messages[0].payload
    if ($null -ne $firstPayload.responseError) {
        $responseErrorJson = $firstPayload.responseError | ConvertTo-Json -Compress -Depth 8
        if ($AllowWorkflowReview -and (Test-WorkflowReviewError -ResponseError $firstPayload.responseError)) {
            return [pscustomobject]@{
                PxLast = $null
                WorkflowReview = $true
                ResponseError = $firstPayload.responseError
            }
        }

        throw "$Label returned Bloomberg responseError: $responseErrorJson"
    }

    $securityData = @($firstPayload.securityData)
    Assert-True ($securityData.Count -gt 0) "$Label returned no securityData."

    $pxLast = $securityData[0].fieldData.PX_LAST
    Assert-True ($null -ne $pxLast) "$Label did not return PX_LAST."
    return [pscustomobject]@{
        PxLast = $pxLast
        WorkflowReview = $false
        ResponseError = $null
    }
}

$serverEnv = Import-ServerEnv -Path $envFile

if ([string]::IsNullOrWhiteSpace($BaseUrl)) {
    if (-not [string]::IsNullOrWhiteSpace($env:BBG_API_BASE_URL)) {
        $BaseUrl = $env:BBG_API_BASE_URL
    } elseif ($serverEnv.ContainsKey("BBG_API_PORT")) {
        $listenHost = if ($serverEnv.ContainsKey("BBG_API_LISTEN_HOST")) { $serverEnv["BBG_API_LISTEN_HOST"] } else { "127.0.0.1" }
        $BaseUrl = "http://{0}:{1}" -f $listenHost, $serverEnv["BBG_API_PORT"]
    } else {
        $BaseUrl = "http://127.0.0.1:8787"
    }
}

if ([string]::IsNullOrWhiteSpace($ApiToken)) {
    if (-not [string]::IsNullOrWhiteSpace($env:BBG_API_TOKEN)) {
        $ApiToken = $env:BBG_API_TOKEN
    } elseif ($serverEnv.ContainsKey("BBG_API_TOKEN")) {
        $ApiToken = $serverEnv["BBG_API_TOKEN"]
    }
}

$env:BBG_API_BASE_URL = $BaseUrl
if (-not [string]::IsNullOrWhiteSpace($ApiToken)) {
    $env:BBG_API_TOKEN = $ApiToken
}

$fieldsArray = @(
    $Fields.Split(",") |
    ForEach-Object { $_.Trim() } |
    Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
)

Assert-True ($fieldsArray.Count -gt 0) "At least one market-data field is required."

$lastBusinessDateUtc = Get-PreviousBusinessDateUtc
$historicalStartDate = Format-UtcDate -Value ($lastBusinessDateUtc.AddDays(-7))
$historicalEndDate = Format-UtcDate -Value $lastBusinessDateUtc
$intradayStartDateTime = Format-UtcDateTime -Value ($lastBusinessDateUtc.AddHours(12))
$intradayEndDateTime = Format-UtcDateTime -Value ($lastBusinessDateUtc.AddHours(12).AddMinutes(5))

$summary = [ordered]@{
    verifiedAt = (Get-Date).ToString("s")
    baseUrl = $BaseUrl
    health = $null
    powershellSdk = $null
    pythonSdk = $null
    endpointCoverage = $null
    sharedSubscription = $null
    reconnect = $null
}

Write-Step "Health check"
$liveness = Invoke-ApiJson -BaseUrl $BaseUrl -Path "/healthz" -Method "GET"
Assert-True ($liveness.ok -eq $true) "Process liveness check did not return ok=true."
$health = Invoke-ApiJson -BaseUrl $BaseUrl -Path "/api/v1/health" -Method "GET" -ApiToken $ApiToken -RequireAuth $true
Assert-True ($health.ok -eq $true) "Bloomberg health check did not return ok=true."
Assert-True ($health.desktopApiConnected -eq $true) "Desktop API is not connected."
$summary.health = [ordered]@{
    service = $health.service
    message = $health.message
    checkedAtUtc = $health.checkedAtUtc
}
Write-Host ("OK: {0}" -f $health.message)

Write-Step "PowerShell SDK"
$modulePath = Join-Path $repoRoot "powershell\Bbg2PcClient.psm1"
Import-Module $modulePath -Force
$client = New-Bbg2PcClient -BaseUrl $BaseUrl -ApiToken $ApiToken
$psHealth = Get-BbgHealth -Client $client
$psBdp = Invoke-BbgBdp -Client $client -Securities @("AAPL US Equity") -Fields @("PX_LAST")
$psRequest = Invoke-BbgServiceRequest -Client $client -Service "//blp/refdata" -RequestType "ReferenceDataRequest" -Payload @{
    securities = @("AAPL US Equity")
    fields = @("PX_LAST")
}
Assert-True ($psHealth.ok -eq $true) "PowerShell SDK health request failed."
Assert-True ($psBdp.ok -eq $true) "PowerShell SDK BDP request failed."
Assert-True ($psRequest.ok -eq $true) "PowerShell SDK generic request failed."
$psLast = Get-ReferencePxLast -Response $psBdp -Label "PowerShell SDK BDP" -AllowWorkflowReview:$AllowWorkflowReview
$genericLast = Get-ReferencePxLast -Response $psRequest -Label "PowerShell SDK generic request" -AllowWorkflowReview:$AllowWorkflowReview
if ($psLast.WorkflowReview -or $genericLast.WorkflowReview) {
    $summary.powershellSdk = [ordered]@{
        referenceStatus = "workflow_review_needed"
        bdpResponseError = $psLast.ResponseError
        genericResponseError = $genericLast.ResponseError
    }
    Write-Warning "PowerShell SDK refdata reached Bloomberg but is blocked by WORKFLOW_REVIEW_NEEDED."
} else {
    $summary.powershellSdk = [ordered]@{
        pxLast = $psLast.PxLast
        genericPxLast = $genericLast.PxLast
    }
    Write-Host ("OK: PX_LAST={0}" -f $psLast.PxLast)
}

if (-not $SkipPython) {
    Write-Step "Python SDK"
    $resolvedPythonExe = Resolve-PythonExecutable -Requested $PythonExe
    $pythonScript = @'
import json
import os
from bbg2pc import BloombergHttpClient

allow_workflow_review = os.environ.get("BBG_VERIFY_ALLOW_WORKFLOW_REVIEW") == "1"
client = BloombergHttpClient.from_env()
health = client.bloomberg_health()
if not health.get("ok"):
    raise SystemExit("health not ok")

bdp = client.bdp(["AAPL US Equity"], ["PX_LAST"])
messages = bdp.get("messages", [])
if not messages:
    raise SystemExit("bdp returned no messages")

first_payload = messages[0].get("payload", {})
response_error = first_payload.get("responseError")
if response_error:
    if (
        allow_workflow_review
        and response_error.get("category") == "LIMIT"
        and response_error.get("subcategory") == "WORKFLOW_REVIEW_NEEDED"
    ):
        print(json.dumps({
            "health_message": health.get("message"),
            "workflow_review_needed": True,
            "response_error": response_error,
        }, ensure_ascii=False))
        raise SystemExit(0)

    raise SystemExit("bdp returned Bloomberg responseError: " + json.dumps(response_error, ensure_ascii=False))

security_data = first_payload.get("securityData", [])
if not security_data:
    raise SystemExit("securityData missing")

field_data = security_data[0].get("fieldData", {})
if "PX_LAST" not in field_data:
    raise SystemExit("PX_LAST missing")

print(json.dumps({
    "health_message": health.get("message"),
    "workflow_review_needed": False,
    "px_last": field_data["PX_LAST"],
}))
'@

    Push-Location $repoRoot
    $previousAllowWorkflowReview = $env:BBG_VERIFY_ALLOW_WORKFLOW_REVIEW
    $env:BBG_VERIFY_ALLOW_WORKFLOW_REVIEW = if ($AllowWorkflowReview) { "1" } else { "0" }
    try {
        $pythonOutput = @($pythonScript | & $resolvedPythonExe - 2>&1)
        if ($LASTEXITCODE -ne 0) {
            throw ($pythonOutput -join "`n")
        }
    } finally {
        if ($null -eq $previousAllowWorkflowReview) {
            Remove-Item Env:\BBG_VERIFY_ALLOW_WORKFLOW_REVIEW -ErrorAction SilentlyContinue
        } else {
            $env:BBG_VERIFY_ALLOW_WORKFLOW_REVIEW = $previousAllowWorkflowReview
        }
        Pop-Location
    }

    $pythonResult = $pythonOutput[-1] | ConvertFrom-Json
    if ($pythonResult.workflow_review_needed) {
        $summary.pythonSdk = [ordered]@{
            pythonExe = $resolvedPythonExe
            referenceStatus = "workflow_review_needed"
            responseError = $pythonResult.response_error
        }
        Write-Warning ("Python SDK refdata reached Bloomberg but is blocked by WORKFLOW_REVIEW_NEEDED via {0}." -f $resolvedPythonExe)
    } else {
        $summary.pythonSdk = [ordered]@{
            pythonExe = $resolvedPythonExe
            pxLast = $pythonResult.px_last
        }
        Write-Host ("OK: PX_LAST={0} via {1}" -f $pythonResult.px_last, $resolvedPythonExe)
    }
}

Write-Step "Endpoint coverage"
$endpointCoverage = [ordered]@{}

$services = Invoke-ApiJson -BaseUrl $BaseUrl -Path "/api/v1/blp/services" -Method "GET" -ApiToken $ApiToken -RequireAuth $true
Assert-True ($services.ok -eq $true) "Service hints request failed."
$endpointCoverage.services = [ordered]@{
    ok = $services.ok
    endpoint = $services.endpoint
}

$schema = Invoke-ApiJson -BaseUrl $BaseUrl -Path "/api/v1/blp/schema" -Method "POST" -ApiToken $ApiToken -RequireAuth $true -Body @{
    service = "//blp/refdata"
    request_type = "ReferenceDataRequest"
}
Assert-True ($schema.ok -eq $true) "Service schema request failed."
Assert-True ($schema.data.service -eq "//blp/refdata") "Service schema returned an unexpected service."
Assert-True ($schema.data.requestType -eq "ReferenceDataRequest") "Service schema returned an unexpected request type."
$endpointCoverage.schema = [ordered]@{
    service = $schema.data.service
    requestType = $schema.data.requestType
}

$endpointRequests = @(
    [pscustomobject]@{
        Name = "bdh"
        Path = "/api/v1/bdh"
        Body = @{
            securities = @("AAPL US Equity")
            fields = @("PX_LAST")
            start_date = $historicalStartDate
            end_date = $historicalEndDate
            periodicity = "DAILY"
            timeout_seconds = 120
        }
    },
    [pscustomobject]@{
        Name = "bds"
        Path = "/api/v1/bds"
        Body = @{
            securities = @("SPX Index")
            field = "INDX_MEMBERS"
            timeout_seconds = 120
        }
    },
    [pscustomobject]@{
        Name = "indexMembers"
        Path = "/api/v1/index-members"
        Body = @{
            securities = @("SPX Index")
            field = "INDX_MEMBERS"
            timeout_seconds = 120
        }
    },
    [pscustomobject]@{
        Name = "etfHoldings"
        Path = "/api/v1/etf-holdings"
        Body = @{
            securities = @("SPY US Equity")
            field = "ETF_UNDL_HOLDINGS"
            timeout_seconds = 120
        }
    },
    [pscustomobject]@{
        Name = "chain"
        Path = "/api/v1/chain"
        Body = @{
            securities = @("ES1 Index")
            field = "FUT_CHAIN"
            timeout_seconds = 120
        }
    },
    [pscustomobject]@{
        Name = "bondAnalytics"
        Path = "/api/v1/bond-analytics"
        Body = @{
            securities = @("US91282CKV27 Govt")
            fields = @("PX_LAST", "YLD_YTM_MID", "DUR_ADJ_MID", "CRNCY")
            timeout_seconds = 120
        }
    },
    [pscustomobject]@{
        Name = "intradayBars"
        Path = "/api/v1/intraday-bars"
        Body = @{
            security = "EURUSD Curncy"
            event_type = "BID"
            interval = 60
            start_datetime = $intradayStartDateTime
            end_datetime = $intradayEndDateTime
            timeout_seconds = 120
        }
    },
    [pscustomobject]@{
        Name = "intradayTicks"
        Path = "/api/v1/intraday-ticks"
        Body = @{
            security = "EURUSD Curncy"
            event_types = @("BID", "ASK")
            start_datetime = $intradayStartDateTime
            end_datetime = $intradayEndDateTime
            timeout_seconds = 120
        }
    }
)

foreach ($endpointRequest in $endpointRequests) {
    $response = Invoke-ApiJson -BaseUrl $BaseUrl -Path $endpointRequest.Path -Method "POST" -ApiToken $ApiToken -RequireAuth $true -Body $endpointRequest.Body
    $messages = @(Assert-BloombergResponseOk -Response $response -Label $endpointRequest.Name)
    $endpointCoverage[$endpointRequest.Name] = [ordered]@{
        endpoint = $response.endpoint
        messageCount = $messages.Count
    }
    Write-Host ("OK: {0} messages={1}" -f $endpointRequest.Name, $messages.Count)
}

$summary.endpointCoverage = $endpointCoverage

Write-Step "Shared subscription reuse"
$statusBeforeShared = Invoke-ApiJson -BaseUrl $BaseUrl -Path "/api/v1/mktdata/status" -Method "GET" -ApiToken $ApiToken -RequireAuth $true
$baselineSubscriptions = Get-MatchingSubscriptions -StatusResponse $statusBeforeShared -Security $Security -Fields $fieldsArray -Options $watchOptions
$baselineClientCount = if ($baselineSubscriptions.Count -gt 0) { [int]$baselineSubscriptions[0].clientCount } else { 0 }
$watcherJob1 = $null
$watcherJob2 = $null

try {
    $watcherJob1 = Start-WatcherJob -RepoRoot $repoRoot -BaseUrl $BaseUrl -ApiToken $ApiToken -Security $Security -Fields $Fields -MaxEvents $watchMaxEvents -TimeoutSeconds $watchTimeoutSeconds -EndpointPath "/api/v1/mktdata/stream"
    $watcherJob2 = Start-WatcherJob -RepoRoot $repoRoot -BaseUrl $BaseUrl -ApiToken $ApiToken -Security $Security -Fields $Fields -MaxEvents $watchMaxEvents -TimeoutSeconds $watchTimeoutSeconds
    Start-Sleep -Seconds 2

    $sharedProbe = Wait-ForMatchingSubscriptions -BaseUrl $BaseUrl -ApiToken $ApiToken -Security $Security -Fields $fieldsArray -Options $watchOptions -RequireSubscribed
    $statusDuringShared = $sharedProbe.Status
    $duringSubscriptions = @($sharedProbe.Matches)

    Assert-True ($duringSubscriptions.Count -eq 1) "Expected one shared subscription for the watcher pair."

    $duringClientCount = [int]$duringSubscriptions[0].clientCount
    Assert-True ($duringClientCount -ge ($baselineClientCount + 2)) "Expected watcher pair to reuse one subscription and increase client count by 2."
    Assert-True ([int]$statusDuringShared.data.activeBloombergSubscriptions -ge 1) "Expected at least one active Bloomberg subscription during watcher test."

    $endpointCoverage.mktdataStream = [ordered]@{
        endpoint = "/api/v1/mktdata/stream"
        clientCount = $duringClientCount
        activeBloombergSubscriptions = [int]$statusDuringShared.data.activeBloombergSubscriptions
    }
    $endpointCoverage.blpSubscribe = [ordered]@{
        endpoint = "/api/v1/blp/subscribe"
        clientCount = $duringClientCount
        activeBloombergSubscriptions = [int]$statusDuringShared.data.activeBloombergSubscriptions
    }
    $summary.sharedSubscription = [ordered]@{
        security = $Security
        fields = $fieldsArray
        routes = @("/api/v1/mktdata/stream", "/api/v1/blp/subscribe")
        clientCount = $duringClientCount
        activeBloombergSubscriptions = [int]$statusDuringShared.data.activeBloombergSubscriptions
    }
    Write-Host ("OK: shared clientCount={0}" -f $duringClientCount)
} finally {
    Stop-WatcherJobs -Jobs @($watcherJob1, $watcherJob2)
}

Start-Sleep -Seconds 2
$statusAfterShared = Invoke-ApiJson -BaseUrl $BaseUrl -Path "/api/v1/mktdata/status" -Method "GET" -ApiToken $ApiToken -RequireAuth $true
$afterSubscriptions = Get-MatchingSubscriptions -StatusResponse $statusAfterShared -Security $Security -Fields $fieldsArray -Options $watchOptions
$afterClientCount = if ($afterSubscriptions.Count -gt 0) { [int]$afterSubscriptions[0].clientCount } else { 0 }
Assert-True ($afterClientCount -le $baselineClientCount) "Watcher cleanup did not return the subscription client count to baseline."

Write-Step "Manual reset reconnect"
$statusBeforeReconnect = Invoke-ApiJson -BaseUrl $BaseUrl -Path "/api/v1/mktdata/status" -Method "GET" -ApiToken $ApiToken -RequireAuth $true
$baselineReconnectCount = [int]$statusBeforeReconnect.data.reconnectCount
$resetWatcher = $null

try {
    $resetWatcher = Start-WatcherJob -RepoRoot $repoRoot -BaseUrl $BaseUrl -ApiToken $ApiToken -Security $Security -Fields $Fields -MaxEvents $watchMaxEvents -TimeoutSeconds 30
    Start-Sleep -Seconds 2

    $resetProbe = Wait-ForMatchingSubscriptions -BaseUrl $BaseUrl -ApiToken $ApiToken -Security $Security -Fields $fieldsArray -Options $watchOptions -RequireSubscribed
    $statusBeforeReset = $resetProbe.Status
    $activeSubscriptions = @($resetProbe.Matches)
    Assert-True ($activeSubscriptions.Count -eq 1) "Expected one active watcher subscription before reset."

    $resetResult = Invoke-ApiJson -BaseUrl $BaseUrl -Path "/api/v1/mktdata/reset" -Method "POST" -ApiToken $ApiToken -RequireAuth $true -Body @{}
    Assert-True ($resetResult.ok -eq $true) "Manual reset request failed."
    Assert-True ($resetResult.data.lastDisconnectReason -eq "manual_reset") "Expected lastDisconnectReason=manual_reset after reset."

    Start-Sleep -Seconds 2
    $afterResetProbe = Wait-ForMatchingSubscriptions -BaseUrl $BaseUrl -ApiToken $ApiToken -Security $Security -Fields $fieldsArray -Options $watchOptions -RequireSubscribed -Attempts 8
    $statusAfterReset = $afterResetProbe.Status
    $reconnectedSubscriptions = @($afterResetProbe.Matches)

    Assert-True ($statusAfterReset.data.sessionReady -eq $true) "Market-data session did not recover after reset."
    Assert-True ($reconnectedSubscriptions.Count -eq 1) "Expected watcher subscription to recover after reset."

    $newReconnectCount = [int]$statusAfterReset.data.reconnectCount
    Assert-True ($newReconnectCount -ge ($baselineReconnectCount + 1)) "Reconnect count did not increase after reset."

    $summary.reconnect = [ordered]@{
        reconnectCountBefore = $baselineReconnectCount
        reconnectCountAfter = $newReconnectCount
        lastDisconnectReason = $resetResult.data.lastDisconnectReason
        lastReconnectUtc = $statusAfterReset.data.lastReconnectUtc
    }
    Write-Host ("OK: reconnectCount {0} -> {1}" -f $baselineReconnectCount, $newReconnectCount)
} finally {
    Stop-WatcherJobs -Jobs @($resetWatcher)
}

Write-Step "Verification summary"
$summary | ConvertTo-Json -Depth 8
