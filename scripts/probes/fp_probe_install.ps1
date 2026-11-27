<#
fp_probe_install.ps1: installs one first-person animation probe bundle (staged by stage_fp_p1.py) into Starfield.
Copied next to the bundle as install.ps1; everything it needs is in probe.json beside it.

  powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1 [-GameDir <Starfield dir>] [-PluginsTxt <path>]

Rules (each one refuses and changes nothing):
  1. Starfield (or its SFSE loader) must be closed.
  2. The bundle must not be installed already (receipt.json beside this script), and no other probe variant listed in
     probe.json "conflicts" may be in Data or Plugins.txt.
  3. Every staged file must match the SHA-256 in probe.json; no target file may exist (nothing is ever overwritten).
  4. Plugins.txt must exist and must not list the plugin yet.
Then: a byte copy of Plugins.txt goes to backup\<time>\Plugins.txt, the files are copied, "*<plugin>" is appended
with the file's own line ending (LF stays LF), and receipt.json records every added file with its SHA-256 plus the
Plugins.txt SHA-256 and size before and after. Any failure rolls back what this run did.
#>
param(
    [string]$GameDir = 'D:\SteamLibrary\steamapps\common\Starfield',
    [string]$PluginsTxt = (Join-Path $env:LOCALAPPDATA 'Starfield\Plugins.txt')
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2

$here = $PSScriptRoot
$latin1 = [Text.Encoding]::GetEncoding(28591)

function Get-BytesSha256([byte[]]$Bytes) {
    $h = [Security.Cryptography.SHA256]::Create()
    try { return (-join ($h.ComputeHash($Bytes) | ForEach-Object { $_.ToString('x2') })) } finally { $h.Dispose() }
}
function Get-FileSha256([string]$Path) { return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant() }
function Stop-Refused([string]$Why) { Write-Host "REFUSED: $Why" -ForegroundColor Red; exit 1 }
function Test-ListsPlugin([byte[]]$Bytes, [string]$Plugin) {
    foreach ($line in ($latin1.GetString($Bytes) -split "`r?`n")) {
        if ($line.Trim().TrimStart('*').Trim() -ieq $Plugin) { return $true }
    }
    return $false
}

$probePath = Join-Path $here 'probe.json'
if (-not (Test-Path -LiteralPath $probePath)) { Stop-Refused "probe.json not found beside this script ($here)" }
$probe = Get-Content -Raw -LiteralPath $probePath | ConvertFrom-Json
$plugin = [string]$probe.plugin
$dataDir = Join-Path $GameDir 'Data'

# 1. game closed
$running = @(Get-Process -Name 'Starfield', 'sfse_loader' -ErrorAction SilentlyContinue)
if ($running.Count -gt 0) { Stop-Refused ("Starfield is running (pid " + (($running | ForEach-Object { $_.Id }) -join ', ') + "); close the game first") }
if (-not (Test-Path -LiteralPath (Join-Path $GameDir 'Starfield.exe'))) { Stop-Refused "$GameDir has no Starfield.exe" }
if (-not (Test-Path -LiteralPath $dataDir -PathType Container)) { Stop-Refused "$dataDir not found" }

# 2. not installed yet, no conflicting variant
$receiptPath = Join-Path $here 'receipt.json'
if (Test-Path -LiteralPath $receiptPath) { Stop-Refused "already installed (receipt.json exists); run uninstall.ps1 first" }
if (-not (Test-Path -LiteralPath $PluginsTxt -PathType Leaf)) { Stop-Refused "Plugins.txt not found: $PluginsTxt" }
[byte[]]$before = [IO.File]::ReadAllBytes($PluginsTxt)
foreach ($c in @($probe.conflicts)) {
    if (Test-Path -LiteralPath (Join-Path $dataDir $c)) { Stop-Refused "another probe variant is installed: Data\$c" }
    if (Test-ListsPlugin $before $c) { Stop-Refused "Plugins.txt already lists $c" }
}
if (Test-ListsPlugin $before $plugin) { Stop-Refused "Plugins.txt already lists $plugin" }

# 3. staged files intact, no target exists
$plan = @()
foreach ($f in @($probe.install_files)) {
    $src = Join-Path $here ([string]$f.src)
    if (-not (Test-Path -LiteralPath $src -PathType Leaf)) { Stop-Refused "staged file missing: $src" }
    $sha = Get-FileSha256 $src
    if ($sha -ne [string]$f.sha256) { Stop-Refused "staged file changed since the build: $src ($sha)" }
    $root = if ([string]$f.root -eq 'data') { $dataDir } elseif ([string]$f.root -eq 'game') { $GameDir } else { Stop-Refused "unknown root $($f.root)" }
    $dst = Join-Path $root ([string]$f.dest)
    if (Test-Path -LiteralPath $dst) { Stop-Refused "target exists, nothing is overwritten: $dst" }
    $plan += [pscustomobject]@{ src = $src; dst = $dst; sha256 = $sha; size = (Get-Item -LiteralPath $src).Length }
}

# install
$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$backupDir = Join-Path $here ('backup\' + $stamp)
New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
$backupPath = Join-Path $backupDir 'Plugins.txt'
[IO.File]::WriteAllBytes($backupPath, $before)
$beforeSha = Get-BytesSha256 $before
if ((Get-FileSha256 $backupPath) -ne $beforeSha) { Stop-Refused "backup copy of Plugins.txt does not match" }

$nl = if ($latin1.GetString($before).Contains("`r`n")) { "`r`n" } else { "`n" }
$prefix = if ($before.Length -gt 0 -and $before[$before.Length - 1] -ne 10) { $nl } else { '' }
[byte[]]$appended = $latin1.GetBytes($prefix + '*' + $plugin + $nl)
[byte[]]$after = New-Object byte[] ($before.Length + $appended.Length)
[Array]::Copy($before, 0, $after, 0, $before.Length)
[Array]::Copy($appended, 0, $after, $before.Length, $appended.Length)
$afterSha = Get-BytesSha256 $after

$copied = @()
$pluginsWritten = $false
try {
    foreach ($p in $plan) {
        $parent = Split-Path -Parent $p.dst
        if (-not (Test-Path -LiteralPath $parent)) { throw "target folder missing: $parent" }
        Copy-Item -LiteralPath $p.src -Destination $p.dst
        $copied += $p
        if ((Get-FileSha256 $p.dst) -ne $p.sha256) { throw "copy of $($p.dst) does not match its SHA-256" }
    }
    [IO.File]::WriteAllBytes($PluginsTxt, $after)
    $pluginsWritten = $true
    if ((Get-FileSha256 $PluginsTxt) -ne $afterSha) { throw "Plugins.txt write did not verify" }
    $receipt = [ordered]@{
        probe = $probe.probe; plugin = $plugin; installed_utc = $stamp; game_dir = $GameDir; plugins_txt = $PluginsTxt
        plugins_before = [ordered]@{ sha256 = $beforeSha; size = $before.Length; backup = $backupPath }
        plugins_after = [ordered]@{ sha256 = $afterSha; size = $after.Length }
        appended_hex = (-join ($appended | ForEach-Object { $_.ToString('x2') }))
        files = @($plan | ForEach-Object { [ordered]@{ path = $_.dst; sha256 = $_.sha256; size = $_.size } })
    }
    $receipt | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $receiptPath -Encoding UTF8
} catch {
    Write-Host "FAILED: $($_.Exception.Message); rolling back" -ForegroundColor Red
    foreach ($p in $copied) {
        if ((Test-Path -LiteralPath $p.dst) -and (Get-FileSha256 $p.dst) -eq $p.sha256) { Remove-Item -LiteralPath $p.dst -Force }
    }
    if ($pluginsWritten -and (Get-FileSha256 $PluginsTxt) -eq $afterSha) { [IO.File]::WriteAllBytes($PluginsTxt, $before) }
    if (Test-Path -LiteralPath $receiptPath) { Remove-Item -LiteralPath $receiptPath -Force }
    exit 1
}

Write-Host "INSTALLED $($probe.probe): $plugin"
foreach ($p in $plan) { Write-Host "  added $($p.dst)  $($p.sha256)" }
Write-Host "  Plugins.txt $PluginsTxt  before $beforeSha ($($before.Length) B)  after $afterSha ($($after.Length) B)"
Write-Host "  backup $backupPath"
Write-Host "  receipt $receiptPath"
exit 0
