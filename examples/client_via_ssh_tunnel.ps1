param(
    [Parameter(Mandatory = $true, Position = 0)]
    [ValidateSet("health", "bdp", "bdh", "bds", "bars", "ticks", "request")]
    [string]$Command,
    [string]$Security = "",
    [string]$Fields = "",
    [string]$StartDate = "",
    [string]$EndDate = "",
    [string]$Field = "",
    [string]$EventType = "TRADE",
    [string]$EventTypes = "",
    [int]$Interval = 15,
    [string]$Service = "",
    [string]$RequestType = "",
    [string]$PayloadJson = ""
)

$ErrorActionPreference = "Stop"

$baseUrl = if ($env:BBG_API_BASE_URL) { $env:BBG_API_BASE_URL } else { "http://127.0.0.1:18787" }
$apiToken = $env:BBG_API_TOKEN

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

function Invoke-BbgApi {
    param(
        [string]$Path,
        [string]$Method = "GET",
        [object]$Body = $null
    )

    $params = @{
        Uri = "$baseUrl$Path"
        Method = $Method
        UseBasicParsing = $true
    }

    if ($Path -ne "/healthz") {
        if ([string]::IsNullOrWhiteSpace($apiToken)) {
            throw "BBG_API_TOKEN is not set."
        }

        $params.Headers = @{ Authorization = "Bearer $apiToken" }
    }

    if ($null -ne $Body) {
        $params.ContentType = "application/json"
        $params.Body = ($Body | ConvertTo-Json -Depth 8 -Compress)
    }

    $response = Invoke-WebRequest @params
    $response.Content
}

function ConvertTo-PlainValue {
    param([object]$Value)

    if ($null -eq $Value) {
        return $null
    }

    if ($Value -is [System.Collections.IDictionary]) {
        $map = @{}
        foreach ($key in $Value.Keys) {
            $map[$key] = ConvertTo-PlainValue $Value[$key]
        }
        return $map
    }

    if ($Value -is [System.Collections.IEnumerable] -and -not ($Value -is [string])) {
        $items = @()
        foreach ($item in $Value) {
            $items += ,(ConvertTo-PlainValue $item)
        }
        return ,$items
    }

    if ($Value.PSObject -and $Value.PSObject.Properties.Count -gt 0 -and -not ($Value -is [string]) -and -not ($Value -is [ValueType])) {
        $map = @{}
        foreach ($property in $Value.PSObject.Properties) {
            $map[$property.Name] = ConvertTo-PlainValue $property.Value
        }
        return $map
    }

    return $Value
}

switch ($Command) {
    "health" {
        Invoke-BbgApi -Path "/healthz"
        break
    }
    "bdp" {
        $securities = Split-CsvValues $Security
        $fieldList = Split-CsvValues $Fields
        if ($securities.Count -eq 0 -or $fieldList.Count -eq 0) {
            throw "bdp requires -Security and -Fields."
        }

        Invoke-BbgApi -Path "/api/v1/bdp" -Method "POST" -Body @{
            securities = $securities
            fields = $fieldList
        }
        break
    }
    "bdh" {
        $securities = Split-CsvValues $Security
        $fieldList = Split-CsvValues $Fields
        if ($securities.Count -eq 0 -or $fieldList.Count -eq 0 -or [string]::IsNullOrWhiteSpace($StartDate) -or [string]::IsNullOrWhiteSpace($EndDate)) {
            throw "bdh requires -Security, -Fields, -StartDate, and -EndDate."
        }

        Invoke-BbgApi -Path "/api/v1/bdh" -Method "POST" -Body @{
            securities = $securities
            fields = $fieldList
            start_date = $StartDate
            end_date = $EndDate
        }
        break
    }
    "bds" {
        $securities = Split-CsvValues $Security
        if ($securities.Count -eq 0 -or [string]::IsNullOrWhiteSpace($Field)) {
            throw "bds requires -Security and -Field."
        }

        Invoke-BbgApi -Path "/api/v1/bds" -Method "POST" -Body @{
            securities = $securities
            field = $Field
        }
        break
    }
    "bars" {
        if ([string]::IsNullOrWhiteSpace($Security) -or [string]::IsNullOrWhiteSpace($StartDate) -or [string]::IsNullOrWhiteSpace($EndDate)) {
            throw "bars requires -Security, -StartDate, and -EndDate."
        }

        Invoke-BbgApi -Path "/api/v1/intraday-bars" -Method "POST" -Body @{
            security = $Security
            event_type = $EventType
            interval = $Interval
            start_datetime = $StartDate
            end_datetime = $EndDate
        }
        break
    }
    "ticks" {
        $eventTypeList = Split-CsvValues $EventTypes
        if ([string]::IsNullOrWhiteSpace($Security) -or $eventTypeList.Count -eq 0 -or [string]::IsNullOrWhiteSpace($StartDate) -or [string]::IsNullOrWhiteSpace($EndDate)) {
            throw "ticks requires -Security, -EventTypes, -StartDate, and -EndDate."
        }

        Invoke-BbgApi -Path "/api/v1/intraday-ticks" -Method "POST" -Body @{
            security = $Security
            event_types = $eventTypeList
            start_datetime = $StartDate
            end_datetime = $EndDate
        }
        break
    }
    "request" {
        if ([string]::IsNullOrWhiteSpace($Service) -or [string]::IsNullOrWhiteSpace($RequestType) -or [string]::IsNullOrWhiteSpace($PayloadJson)) {
            throw "request requires -Service, -RequestType, and -PayloadJson."
        }

        $payload = ConvertTo-PlainValue (ConvertFrom-Json -InputObject $PayloadJson)
        Invoke-BbgApi -Path "/api/v1/blp/request" -Method "POST" -Body @{
            service = $Service
            request_type = $RequestType
            payload = $payload
        }
        break
    }
}
