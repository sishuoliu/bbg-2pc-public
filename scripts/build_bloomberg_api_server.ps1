param(
    [string]$Configuration = "Release"
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$sourceFiles = Get-ChildItem (Join-Path $repoRoot "bbg2pc") -Filter "*.cs" | Select-Object -ExpandProperty FullName
$buildRoot = Join-Path $repoRoot "build"
$outputDir = Join-Path $buildRoot $Configuration
$compiler = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$blpManagedDll = "C:\blp\API\Office Tools\Bloomberglp.Blpapi.dll"
$systemWebExtensions = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\System.Web.Extensions.dll"

if (-not (Test-Path $compiler)) {
    throw "C# compiler not found at $compiler"
}

if (-not (Test-Path $blpManagedDll)) {
    throw "Bloomberg .NET API assembly not found at $blpManagedDll"
}

if (-not $sourceFiles -or $sourceFiles.Count -eq 0) {
    throw "No C# source files found under $repoRoot\bbg2pc"
}

New-Item -ItemType Directory -Force -Path $outputDir | Out-Null

$outputExe = Join-Path $outputDir "bbg2pc-server.exe"

& $compiler `
    /nologo `
    /target:exe `
    /platform:x64 `
    /optimize+ `
    /out:$outputExe `
    /r:$blpManagedDll `
    /r:$systemWebExtensions `
    $sourceFiles

if ($LASTEXITCODE -ne 0) {
    throw "Compilation failed with exit code $LASTEXITCODE"
}

Copy-Item $blpManagedDll (Join-Path $outputDir "Bloomberglp.Blpapi.dll") -Force

Write-Host "Built $outputExe"
