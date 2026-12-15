#Requires -Version 7.0
param(
    [Parameter(Mandatory = $true)][string]$SshConfig,
    [Parameter(Mandatory = $true)][Alias('Host')][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._@-]*$')][string]$HostName,
    [Parameter(Mandatory = $true)][string]$CompanionUrl,
    [string]$BinDir = (Join-Path $env:LOCALAPPDATA 'FlightWall\Share')
)
$ErrorActionPreference = 'Stop'
$config = (Resolve-Path -LiteralPath $SshConfig).ProviderPath
$pair = (Resolve-Path -LiteralPath (Join-Path $BinDir 'PairFlightWall.exe')).ProviderPath
$ssh = (Get-Command ssh.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
$pairFile = Join-Path $env:LOCALAPPDATA 'FlightWall\Share\pairing.dat'

# No input travels through shell arguments, temporary files, command history or transcripts.
function Invoke-ShareProcess([string]$Program, [string[]]$Parameters, [byte[]]$Bytes) {
    $process = [Diagnostics.Process]::new()
    try {
        $start = $process.StartInfo
        $start.FileName = $Program
        $start.UseShellExecute = $false
        $start.CreateNoWindow = $true
        $start.RedirectStandardInput = $true
        $start.RedirectStandardOutput = $true
        $start.RedirectStandardError = $true
        foreach ($argument in $Parameters) { $start.ArgumentList.Add($argument) }
        if (-not $process.Start()) { throw 'Could not launch the pairing tool.' }
        $outputText = $process.StandardOutput.ReadToEndAsync()
        $errorText = $process.StandardError.ReadToEndAsync()
        if ($Bytes.Length) {
            $pipe = $process.StandardInput.BaseStream
            $pipe.Write($Bytes, 0, $Bytes.Length)
            $pipe.Flush()
        }
        $process.StandardInput.Close()
        if (-not $process.WaitForExit(30000)) {
            $process.Kill()
            throw 'Pairing timed out.'
        }
        $null = $outputText.GetAwaiter().GetResult()
        $null = $errorText.GetAwaiter().GetResult()
        if ($process.ExitCode -ne 0) { throw 'Private pairing command failed.' }
    }
    finally { $process.Dispose() }
}

# The SSH process receives only 64 lowercase ASCII digest bytes, with no trailing newline.
$remote = @'
import os, re, sys, tempfile
folder = "/userdata/system/configs/flightwall"
digest = sys.stdin.buffer.read(65)
if not re.fullmatch(b"[0-9a-f]{64}", digest) or not os.path.isdir(folder) or os.path.islink(folder):
    raise SystemExit(2)
fd, temporary = tempfile.mkstemp(prefix=".desktop-share-", dir=folder)
try:
    with os.fdopen(fd, "wb") as output:
        os.fchmod(output.fileno(), 0o600)
        output.write(digest)
        output.flush()
        os.fsync(output.fileno())
    os.replace(temporary, os.path.join(folder, "desktop-share.sha256"))
finally:
    if os.path.exists(temporary):
        os.unlink(temporary)
'@
$parameters = @('-T', '-F', $config, '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
                '-o', 'ClearAllForwardings=yes', '-o', 'ConnectTimeout=10', $HostName, "python3 -c '$remote'")
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
$sha = [Security.Cryptography.SHA256]::Create()
$random = [byte[]]::new(32)
$token = $null
$previous = $null
$changed = $false
$step = 'local Windows setup'
try {
    if ([IO.File]::Exists($pairFile)) { $previous = [IO.File]::ReadAllBytes($pairFile) }
    $rng.GetBytes($random)
    $token = [Text.Encoding]::ASCII.GetBytes(
        [Convert]::ToBase64String($random).TrimEnd('=').Replace('+', '-').Replace('/', '_'))
    $digest = [Text.Encoding]::ASCII.GetBytes(
        [BitConverter]::ToString($sha.ComputeHash($token)).Replace('-', '').ToLowerInvariant())
    if ($token.Length -ne 43 -or $digest.Length -ne 64) { throw 'Invalid pairing format.' }
    Invoke-ShareProcess $pair @($CompanionUrl) $token
    $changed = $true
    Invoke-ShareProcess $pair @('--check') ([byte[]]::new(0))
    $step = 'verified SSH connection and board setup'
    Invoke-ShareProcess $ssh $parameters $digest
}
catch {
    if ($changed) {
        if ($null -eq $previous) { [IO.File]::Delete($pairFile) }
        else { [IO.File]::WriteAllBytes($pairFile, $previous) }
    }
    throw "Could not complete $step. Check the address and trusted SSH settings, then rerun pairing."
}
finally {
    [Array]::Clear($random, 0, $random.Length)
    if ($null -ne $token) { [Array]::Clear($token, 0, $token.Length) }
    $rng.Dispose()
    $sha.Dispose()
}
Write-Host 'The desktop pairing passed the Windows check and its digest was installed on Flight Wall.'
