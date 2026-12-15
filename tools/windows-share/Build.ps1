param(
    [Parameter(Mandatory = $true)][string]$OutDir,
    [switch]$Test
)
$ErrorActionPreference = 'Stop'

$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) {
    $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe'
}
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) {
    throw 'Microsoft .NET Framework 4.8 is required.'
}

$destination = [IO.Directory]::CreateDirectory($ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutDir)).FullName
$common = @('/nologo', '/optimize+', '/platform:anycpu', '/warnaserror+', '/codepage:65001',
            '/r:System.Security.dll', '/r:System.Net.Http.dll', '/r:System.Drawing.dll',
            '/r:System.Windows.Forms.dll', '/r:System.Runtime.Serialization.dll',
            (Join-Path $PSScriptRoot 'ShareCore.cs'))

function Build-ShareExecutable([string]$Name, [string]$Kind) {
    $output = Join-Path $destination "$Name.exe"
    $sources = @((Join-Path $PSScriptRoot "$Name.cs"))
    if ($Name -ne 'PairFlightWall') {
        $sources += Join-Path $PSScriptRoot 'LiveSender.cs'
        $sources += Join-Path $PSScriptRoot 'AreaPicker.cs'
    }
    & $compiler "/target:$Kind" "/out:$output" @common @sources
    if ($LASTEXITCODE -ne 0) { throw "Build failed for $Name" }
}

Build-ShareExecutable 'FlightWallShare' 'winexe'
Build-ShareExecutable 'PairFlightWall' 'exe'
if ($Test) {
    Build-ShareExecutable 'ShareTests' 'exe'
    & (Join-Path $destination 'ShareTests.exe')
    if ($LASTEXITCODE -ne 0) { throw 'Desktop sharing tests failed.' }
}
Write-Host "Built Windows sharing tools in $destination"
