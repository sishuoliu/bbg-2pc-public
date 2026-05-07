param(
    [string]$Security = "EURUSD Curncy",
    [string]$Service = "//blp/mktdata",
    [string]$Fields = "BID,ASK",
    [string]$Options = "interval=1",
    [int]$MaxEvents = 10,
    [int]$TimeoutSeconds = 30
)

$ErrorActionPreference = "Stop"

$baseUrl = if ($env:BBG_API_BASE_URL) { $env:BBG_API_BASE_URL } else { "http://127.0.0.1:18787" }
$apiToken = $env:BBG_API_TOKEN

if ([string]::IsNullOrWhiteSpace($apiToken)) {
    throw "BBG_API_TOKEN is not set."
}

function Split-CsvValues {
    param([string]$Value)

    if ([string]::IsNullOrWhiteSpace($Value)) {
        return ,@()
    }

    return ,@(
        $Value.Split(",") |
        ForEach-Object { $_.Trim() } |
        Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
    )
}

$payload = @{
    service = $Service
    securities = @( $Security )
    fields = Split-CsvValues $Fields
    options = Split-CsvValues $Options
    max_events = $MaxEvents
    timeout_seconds = $TimeoutSeconds
}

$request = [System.Net.HttpWebRequest]::Create("$baseUrl/api/v1/blp/subscribe")
$request.Method = "POST"
$request.ContentType = "application/json"
$request.Headers["Authorization"] = "Bearer $apiToken"
$request.AllowReadStreamBuffering = $false
$request.KeepAlive = $false

$json = ($payload | ConvertTo-Json -Depth 8 -Compress)
$bytes = [System.Text.Encoding]::UTF8.GetBytes($json)
$request.ContentLength = $bytes.Length

$requestStream = $request.GetRequestStream()
$requestStream.Write($bytes, 0, $bytes.Length)
$requestStream.Close()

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
