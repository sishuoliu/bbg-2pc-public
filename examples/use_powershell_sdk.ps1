param(
    [string]$BaseUrl = "",
    [string]$ApiToken = ""
)

$ErrorActionPreference = "Stop"

$modulePath = Join-Path (Split-Path -Parent $PSScriptRoot) "powershell\Bbg2PcClient.psm1"
Import-Module $modulePath -Force

$client = New-Bbg2PcClient -BaseUrl $BaseUrl -ApiToken $ApiToken

Write-Output "=== health ==="
Get-BbgHealth -Client $client | ConvertTo-Json -Depth 8

Write-Output "=== bdp ==="
Invoke-BbgBdp -Client $client -Securities @("AAPL US Equity") -Fields @("PX_LAST", "PX_VOLUME") | ConvertTo-Json -Depth 8

Write-Output "=== generic request ==="
Invoke-BbgServiceRequest -Client $client -Service "//blp/refdata" -RequestType "ReferenceDataRequest" -Payload @{
    securities = @("AAPL US Equity")
    fields = @("PX_LAST")
} | ConvertTo-Json -Depth 8
