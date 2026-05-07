Set-StrictMode -Version Latest

function New-Bbg2PcClient {
    param(
        [string]$BaseUrl = "",
        [string]$ApiToken = ""
    )

    if ([string]::IsNullOrWhiteSpace($BaseUrl)) {
        $BaseUrl = if ($env:BBG_API_BASE_URL) { $env:BBG_API_BASE_URL } else { "http://127.0.0.1:18787" }
    }

    if ([string]::IsNullOrWhiteSpace($ApiToken)) {
        $ApiToken = $env:BBG_API_TOKEN
    }

    $client = [pscustomobject]@{
        BaseUrl    = $BaseUrl.TrimEnd("/")
        ApiToken   = $ApiToken
    }

    $client.PSObject.TypeNames.Insert(0, "Bbg2Pc.Client")
    $client
}

function Get-BbgHealth {
    param(
        [Parameter(ValueFromPipeline = $true)]
        $Client
    )

    $resolved = Resolve-BbgClient $Client
    Invoke-BbgJsonRequest -Client $resolved -Path "/healthz" -Method "GET"
}

function Get-BbgMktdataStatus {
    param(
        [Parameter(ValueFromPipeline = $true)]
        $Client
    )

    $resolved = Resolve-BbgClient $Client
    Invoke-BbgJsonRequest -Client $resolved -Path "/api/v1/mktdata/status" -Method "GET" -RequireAuth
}

function Reset-BbgMktdataConnection {
    param(
        [Parameter(ValueFromPipeline = $true)]
        $Client
    )

    $resolved = Resolve-BbgClient $Client
    Invoke-BbgJsonRequest -Client $resolved -Path "/api/v1/mktdata/reset" -Method "POST" -RequireAuth -Body @{}
}

function Invoke-BbgBdp {
    param(
        [Parameter(ValueFromPipeline = $true)]
        $Client,
        [Parameter(Mandatory = $true)]
        [string[]]$Securities,
        [Parameter(Mandatory = $true)]
        [string[]]$Fields,
        [hashtable]$Overrides
    )

    $resolved = Resolve-BbgClient $Client
    Invoke-BbgJsonRequest -Client $resolved -Path "/api/v1/bdp" -Method "POST" -RequireAuth -Body @{
        securities = $Securities
        fields = $Fields
        overrides = $Overrides
    }
}

function Invoke-BbgBdh {
    param(
        [Parameter(ValueFromPipeline = $true)]
        $Client,
        [Parameter(Mandatory = $true)]
        [string[]]$Securities,
        [Parameter(Mandatory = $true)]
        [string[]]$Fields,
        [Parameter(Mandatory = $true)]
        [string]$StartDate,
        [Parameter(Mandatory = $true)]
        [string]$EndDate,
        [string]$Periodicity = "DAILY",
        [string]$Adjustment = "",
        [hashtable]$Overrides
    )

    $resolved = Resolve-BbgClient $Client
    $body = @{
        securities = $Securities
        fields = $Fields
        start_date = $StartDate
        end_date = $EndDate
        periodicity = $Periodicity
        overrides = $Overrides
    }
    if (-not [string]::IsNullOrWhiteSpace($Adjustment)) {
        $body.adjustment = $Adjustment
    }
    Invoke-BbgJsonRequest -Client $resolved -Path "/api/v1/bdh" -Method "POST" -RequireAuth -Body $body
}

function Invoke-BbgBds {
    param(
        [Parameter(ValueFromPipeline = $true)]
        $Client,
        [Parameter(Mandatory = $true)]
        [string[]]$Securities,
        [Parameter(Mandatory = $true)]
        [string]$Field,
        [hashtable]$Overrides
    )

    $resolved = Resolve-BbgClient $Client
    Invoke-BbgJsonRequest -Client $resolved -Path "/api/v1/bds" -Method "POST" -RequireAuth -Body @{
        securities = $Securities
        field = $Field
        overrides = $Overrides
    }
}

function Invoke-BbgIntradayBars {
    param(
        [Parameter(ValueFromPipeline = $true)]
        $Client,
        [Parameter(Mandatory = $true)]
        [string]$Security,
        [Parameter(Mandatory = $true)]
        [string]$StartDateTime,
        [Parameter(Mandatory = $true)]
        [string]$EndDateTime,
        [string]$EventType = "TRADE",
        [int]$Interval = 15,
        [bool]$GapFillInitialBar = $false
    )

    $resolved = Resolve-BbgClient $Client
    Invoke-BbgJsonRequest -Client $resolved -Path "/api/v1/intraday-bars" -Method "POST" -RequireAuth -Body @{
        security = $Security
        event_type = $EventType
        interval = $Interval
        start_datetime = $StartDateTime
        end_datetime = $EndDateTime
        gap_fill_initial_bar = $GapFillInitialBar
    }
}

function Invoke-BbgIntradayTicks {
    param(
        [Parameter(ValueFromPipeline = $true)]
        $Client,
        [Parameter(Mandatory = $true)]
        [string]$Security,
        [Parameter(Mandatory = $true)]
        [string[]]$EventTypes,
        [Parameter(Mandatory = $true)]
        [string]$StartDateTime,
        [Parameter(Mandatory = $true)]
        [string]$EndDateTime
    )

    $resolved = Resolve-BbgClient $Client
    Invoke-BbgJsonRequest -Client $resolved -Path "/api/v1/intraday-ticks" -Method "POST" -RequireAuth -Body @{
        security = $Security
        event_types = $EventTypes
        start_datetime = $StartDateTime
        end_datetime = $EndDateTime
    }
}

function Invoke-BbgServiceRequest {
    param(
        [Parameter(ValueFromPipeline = $true)]
        $Client,
        [Parameter(Mandatory = $true)]
        [string]$Service,
        [Parameter(Mandatory = $true)]
        [string]$RequestType,
        [Parameter(Mandatory = $true)]
        [hashtable]$Payload
    )

    $resolved = Resolve-BbgClient $Client
    Invoke-BbgJsonRequest -Client $resolved -Path "/api/v1/blp/request" -Method "POST" -RequireAuth -Body @{
        service = $Service
        request_type = $RequestType
        payload = $Payload
    }
}

function Get-BbgServiceHints {
    param(
        [Parameter(ValueFromPipeline = $true)]
        $Client
    )

    $resolved = Resolve-BbgClient $Client
    Invoke-BbgJsonRequest -Client $resolved -Path "/api/v1/blp/services" -Method "GET" -RequireAuth
}

function Get-BbgServiceSchema {
    param(
        [Parameter(ValueFromPipeline = $true)]
        $Client,
        [Parameter(Mandatory = $true)]
        [string]$Service,
        [string]$RequestType = ""
    )

    $body = @{ service = $Service }
    if (-not [string]::IsNullOrWhiteSpace($RequestType)) {
        $body.request_type = $RequestType
    }

    $resolved = Resolve-BbgClient $Client
    Invoke-BbgJsonRequest -Client $resolved -Path "/api/v1/blp/schema" -Method "POST" -RequireAuth -Body $body
}

function Watch-BbgMarketData {
    param(
        [Parameter(ValueFromPipeline = $true)]
        $Client,
        [Parameter(Mandatory = $true)]
        [string[]]$Securities,
        [Parameter(Mandatory = $true)]
        [string[]]$Fields,
        [string]$Service = "//blp/mktdata",
        [string[]]$Options = @("interval=1"),
        [int]$MaxEvents = 10,
        [int]$TimeoutSeconds = 30
    )

    $resolved = Resolve-BbgClient $Client
    if ([string]::IsNullOrWhiteSpace($resolved.ApiToken)) {
        throw "BBG_API_TOKEN is not set."
    }

    $payload = @{
        service = $Service
        securities = $Securities
        fields = $Fields
        options = $Options
        max_events = $MaxEvents
        timeout_seconds = $TimeoutSeconds
    }

    $request = [System.Net.HttpWebRequest]::Create("$($resolved.BaseUrl)/api/v1/blp/subscribe")
    $request.Method = "POST"
    $request.ContentType = "application/json"
    $request.Headers["Authorization"] = "Bearer $($resolved.ApiToken)"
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

function Resolve-BbgClient {
    param($Client)

    if ($null -eq $Client) {
        return New-Bbg2PcClient
    }

    if (($Client.PSObject -and $Client.PSObject.TypeNames -contains "Bbg2Pc.Client") -or
        ($Client.PSObject -and $Client.PSObject.Properties["BaseUrl"])) {
        return $Client
    }

    throw "Unsupported client object. Use New-Bbg2PcClient."
}

function Invoke-BbgJsonRequest {
    param(
        [Parameter(Mandatory = $true)]
        $Client,
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [string]$Method,
        [object]$Body = $null,
        [switch]$RequireAuth
    )

    $params = @{
        Uri = "$($Client.BaseUrl)$Path"
        Method = $Method
        UseBasicParsing = $true
    }

    if ($RequireAuth) {
        if ([string]::IsNullOrWhiteSpace($Client.ApiToken)) {
            throw "BBG_API_TOKEN is not set."
        }

        $params.Headers = @{ Authorization = "Bearer $($Client.ApiToken)" }
    }

    if ($null -ne $Body) {
        $params.ContentType = "application/json"
        $params.Body = ($Body | ConvertTo-Json -Depth 12 -Compress)
    }

    $response = Invoke-WebRequest @params
    if ([string]::IsNullOrWhiteSpace($response.Content)) {
        return $null
    }

    ConvertFrom-Json -InputObject $response.Content
}

Export-ModuleMember -Function `
    New-Bbg2PcClient, `
    Get-BbgHealth, `
    Get-BbgMktdataStatus, `
    Reset-BbgMktdataConnection, `
    Invoke-BbgBdp, `
    Invoke-BbgBdh, `
    Invoke-BbgBds, `
    Invoke-BbgIntradayBars, `
    Invoke-BbgIntradayTicks, `
    Invoke-BbgServiceRequest, `
    Get-BbgServiceHints, `
    Get-BbgServiceSchema, `
    Watch-BbgMarketData
