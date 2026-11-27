<#
fp_probe_uninstall.ps1: removes one first-person animation probe bundle installed by install.ps1 (fp_probe_install.ps1).
Copied next to the bundle as uninstall.ps1; it works only from receipt.json beside it.

  powershell -NoProfile -ExecutionPolicy Bypass -File uninstall.ps1

Rules:
  1. Starfield (or its SFSE loader) must be closed; without receipt.json nothing is done.
  2. Only files listed in the receipt are deleted, and only while their SHA-256 still equals the receipt's (a changed
     file is left in place and reported). No other file is touched.
  3. Plugins.txt: if it is byte for byte what install wrote, the backup taken before install is written back (byte-exact
     restore, checked against the receipt's "before" SHA-256). If it changed since, only the exact bytes install
     appended are removed (the appended tail, else the one "*<plugin>" line) and everything else is kept.
Exit 0 = clean (Plugins.txt back to its "before" SHA-256), 2 = done with warnings, 1 = refused.
#>
param()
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

$running = @(Get-Process -Name 'Starfield', 'sfse_loader' -ErrorAction SilentlyContinue)
if ($running.Count -gt 0) { Stop-Refused ("Starfield is running (pid " + (($running | ForEach-Object { $_.Id }) -join ', ') + "); close the game first") }
$receiptPath = Join-Path $here 'receipt.json'
if (-not (Test-Path -LiteralPath $receiptPath)) { Stop-Refused "not installed: no receipt.json beside this script" }
$r = Get-Content -Raw -LiteralPath $receiptPath | ConvertFrom-Json
$warn = @()

# check the byte-exact restore is possible before touching anything
$pt = [string]$r.plugins_txt
$beforeSha = [string]$r.plugins_before.sha256
if ((Test-Path -LiteralPath $pt -PathType Leaf) -and (Get-FileSha256 $pt) -eq [string]$r.plugins_after.sha256) {
    $bk = [string]$r.plugins_before.backup
    if (-not (Test-Path -LiteralPath $bk)) { Stop-Refused "backup missing: $bk (nothing changed)" }
    if ((Get-FileSha256 $bk) -ne $beforeSha) { Stop-Refused "backup $bk does not match the receipt (nothing changed)" }
}

# files
foreach ($f in @($r.files)) {
    $p = [string]$f.path
    if (-not (Test-Path -LiteralPath $p)) { $warn += "already gone: $p"; continue }
    $sha = Get-FileSha256 $p
    if ($sha -ne [string]$f.sha256) { $warn += "changed since install, left in place: $p ($sha)"; continue }
    Remove-Item -LiteralPath $p -Force
    Write-Host "  removed $p"
}

# Plugins.txt
if (-not (Test-Path -LiteralPath $pt -PathType Leaf)) {
    $warn += "Plugins.txt missing: $pt (not recreated)"
} else {
    [byte[]]$cur = [IO.File]::ReadAllBytes($pt)
    $curSha = Get-BytesSha256 $cur
    if ($curSha -eq [string]$r.plugins_after.sha256) {
        $bk = [string]$r.plugins_before.backup
        if (-not (Test-Path -LiteralPath $bk)) { Stop-Refused "backup missing: $bk (Plugins.txt left as installed)" }
        [byte[]]$orig = [IO.File]::ReadAllBytes($bk)
        if ((Get-BytesSha256 $orig) -ne $beforeSha) { Stop-Refused "backup $bk does not match the receipt (Plugins.txt left as installed)" }
        [IO.File]::WriteAllBytes($pt, $orig)
        Write-Host "  Plugins.txt restored byte for byte from $bk"
    } elseif ($curSha -eq $beforeSha) {
        Write-Host "  Plugins.txt already equals its pre-install bytes"
    } else {
        $text = $latin1.GetString($cur)
        $tail = $latin1.GetString([byte[]](@(for ($i = 0; $i -lt $r.appended_hex.Length; $i += 2) { [Convert]::ToByte($r.appended_hex.Substring($i, 2), 16) })))
        $line = '*' + [string]$r.plugin
        if ($text.EndsWith($tail)) {
            $text = $text.Substring(0, $text.Length - $tail.Length)
            $how = 'removed the appended tail'
        } else {
            $rx = '(?im)^\*?' + [regex]::Escape([string]$r.plugin) + '[ \t]*(\r?\n|$)'
            if ([regex]::IsMatch($text, $rx)) { $text = [regex]::Replace($text, $rx, ''); $how = "removed the line $line" }
            else { $how = $null }
        }
        if ($how) {
            [IO.File]::WriteAllBytes($pt, $latin1.GetBytes($text))
            Write-Host "  Plugins.txt changed since install: $how, other edits kept"
        } else {
            $warn += "Plugins.txt changed since install and does not list $line; left untouched"
        }
    }
    $final = Get-FileSha256 $pt
    if ($final -eq $beforeSha) { Write-Host "  Plugins.txt SHA-256 $final = before install" }
    else { $warn += "Plugins.txt SHA-256 $final differs from before install ($beforeSha): other edits since install" }
}

$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
Move-Item -LiteralPath $receiptPath -Destination (Join-Path $here ("receipt.uninstalled-$stamp.json"))
if ($warn.Count -gt 0) {
    foreach ($w in $warn) { Write-Host "WARNING: $w" -ForegroundColor Yellow }
    Write-Host "UNINSTALLED $($r.probe) with warnings"
    exit 2
}
Write-Host "UNINSTALLED $($r.probe)"
exit 0
