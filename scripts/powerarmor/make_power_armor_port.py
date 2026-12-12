"""Offline stager for the Phase 3 Port-First (D-RULE-11) Power Armor candidate.

Stages into --stage-dir (never touches the Starfield game folder or Plugins.txt):
  - FO4SFPowerArmorPort.esm            (ADD-ONLY, 0 Starfield overrides)
  - FO4SFPowerArmorDFOBPatch.esm       (EXACT 4 DFOB overrides; BLOCKED ON OWNER YES)
  - FO4SFPowerArmorPort - Main.ba2     (PEX + PowerArmorHUDMenu.swf + NIF + .mesh + .mat)
  - FO4SFPowerArmorPort - Textures.ba2 (DX10 DDS textures)
  - FO4SFPAHud.ini                     (HUD hand-off contract)
  - install-pa.ps1                     (bridge-safe, 26 GiB floor, explicit -IncludeDfobOverride gate)
  - restore-pa.ps1                     (move-only rollback, zero deletes)
  - Plugins.txt.order.txt
  - README.md
  - SHA256.txt

Hard-links converted PA assets from --reuse-assets-dir and --parig-assets-dir (0 extra bytes).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
from typing import Dict, List, Set

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO / "src"))

from fo4sf.powerarmor import port_spec  # noqa: E402

def _code_header(text_hdr: str) -> str:
    return (f"# {text_hdr}\n") if text_hdr else ""


def _text_header(text_hdr: str) -> str:
    return (f"{text_hdr}\n") if text_hdr else ""

REUSED_PA_NIFS = (
    "meshes/fo4sf/powerarmor/powerarmorfurniture.nif",
    "meshes/fo4sf/powerarmor/fusioncore.nif",
    "meshes/fo4sf/powerarmor/frame.nif",
    "meshes/fo4sf/powerarmor/frame_exo.nif",
    "meshes/fo4sf/powerarmor/t45_body.nif",
    "meshes/fo4sf/powerarmor/t45_helmet.nif",
    "meshes/fo4sf/powerarmor/t45_larm.nif",
    "meshes/fo4sf/powerarmor/t45_rarm.nif",
    "meshes/fo4sf/powerarmor/t45_lleg.nif",
    "meshes/fo4sf/powerarmor/t45_rleg.nif",
)

PARIG_NIF = "meshes/fo4sf/powerarmor/parig02.nif"

_NIF_STR_RE = re.compile(rb"(?:geometries|materials|meshes)[\\/][A-Za-z0-9_./\\-]+\.(?:mesh|mat|nif)", re.I)
_GEO_HASH_RE = re.compile(rb"[0-9a-f]{20}[\\/][0-9a-f]{20}", re.I)


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def link_or_copy(src: pathlib.Path, dst: pathlib.Path) -> str:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        if sha256_file(src) == sha256_file(dst):
            return "existing"
        raise FileExistsError(f"Refusing to overwrite differing file {dst} (move-only policy)")
    try:
        os.link(src, dst)
        return "hardlink"
    except OSError:
        shutil.copyfile(src, dst)
        return "copy"


def collect_nif_closure(root: pathlib.Path, nif_rel: str) -> Set[str]:
    found: Set[str] = {nif_rel.replace("\\", "/").lower()}
    nif_path = root / nif_rel
    if not nif_path.is_file():
        raise FileNotFoundError(f"Missing NIF {nif_path}")
    raw = nif_path.read_bytes()
    mats: Set[str] = set()
    for m in _NIF_STR_RE.finditer(raw):
        dep = m.group(0).decode("latin1").replace("\\", "/").lower()
        if dep.endswith(".mat"):
            if "fo4sf/" not in dep:
                continue  # Starfield base material lives in Starfield - Materials.ba2
            found.add(dep)
            mats.add(dep)
        elif dep.endswith(".mesh"):
            found.add(dep)
    for m in _GEO_HASH_RE.finditer(raw):
        gh = "geometries/" + m.group(0).decode("latin1").replace("\\", "/").lower() + ".mesh"
        if (root / gh).is_file():
            found.add(gh)
    for mat_rel in sorted(mats):
        mp = root / mat_rel
        if not mp.is_file():
            raise FileNotFoundError(f"Missing material {mp} referenced by {nif_rel}")
        txt = mp.read_text(encoding="utf-8-sig")
        for dds in re.findall(r"(?:Data\\\\)?Textures\\\\[^\"']+\.dds", txt, re.I):
            norm = dds.replace("\\\\", "/").lower()
            if norm.startswith("data/"):
                norm = norm[5:]
            if "fo4sf/" in norm:
                found.add(norm)
    return found


def build_ba2(archive2_exe: pathlib.Path, root_dir: pathlib.Path, folders: List[str], out_ba2: pathlib.Path, fmt: str) -> None:
    out_ba2.parent.mkdir(parents=True, exist_ok=True)
    # Write directly to fresh path (caller uses a clean stage dir or temp file on D:)
    cmd = [
        str(archive2_exe),
        ",".join(folders),
        f"-create={out_ba2}",
        f"-root={root_dir}",
        f"-format={fmt}",
        "-compression=None",
    ]
    r = subprocess.run(cmd, cwd=str(root_dir), capture_output=True, text=True)
    if r.returncode != 0 or not out_ba2.is_file():
        raise RuntimeError(f"Archive2 failed ({r.returncode}): {r.stdout}\n{r.stderr}")
    with open(out_ba2, "rb") as f:
        if f.read(4) != b"BTDX":
            raise RuntimeError(f"Invalid BA2 magic in {out_ba2}")


def render_install_ps1(
    stage_dir: pathlib.Path,
    hashes: Dict[str, str],
    work_dir: pathlib.Path,
    private_header_text: str = "",
) -> str:
    hdr = _code_header(private_header_text)
    return f"""{hdr}# Bridge-safe manual installer for Phase 3 Port-First Power Armor (check.md A1, A2, A3).
# Works while FO4SFBridge.esm is held off (NEVER calls exp_install.py or plugin_toggle.py on).
# Defaults to ADD-ONLY FO4SFPowerArmorPort.esm (0 Starfield overrides, D-RULE-12 change 3 compliant).
# Companion 4-DFOB override patch FO4SFPowerArmorDFOBPatch.esm is BLOCKED ON OWNER YES (D-RULE-12 change 3)
# and is ONLY installed when BOTH -IncludeDfobOverride AND -OwnerYesDfob are passed explicitly.
# Dynamic written-drive 26.0 GiB floor check (DataDir, BackupDir, PluginsTxt).
# In-place Plugins.txt edit + pinned initial baseline backup for multi-install safe restore.
# Deletes nothing. Undo with restore-pa.ps1 (move-only).
param(
    [switch]$WhatIf,
    [switch]$IncludeDfobOverride,
    [switch]$OwnerYesDfob,
    [string]$GameDir = 'D:\\SteamLibrary\\steamapps\\common\\Starfield',
    [string]$DataDir = '',
    [string]$BackupDir = '{work_dir}',
    [string]$PluginsTxt = '',
    [string]$StageDir = '{stage_dir}',
    [string]$Baseline = 'D:\\FO4SF-Owner-Tests\\review-20261128\\baseline\\installed-2i-r3-baseline.json',
    [string]$BaselineTool = 'D:\\FO4SF-Owner-Tests\\tools\\baseline.ps1',
    [string]$StopDir = '',
    [string]$Py = (Join-Path $env:LOCALAPPDATA 'Python\\pythoncore-3.14-64\\python.exe')
)
$ErrorActionPreference = 'Stop'

if (-not $DataDir) {{ $DataDir = Join-Path $GameDir 'Data' }}
if (-not $PluginsTxt) {{ $PluginsTxt = Join-Path $env:LOCALAPPDATA 'Starfield\\Plugins.txt' }}
if (-not $StopDir) {{ $StopDir = Join-Path $env:USERPROFILE 'Desktop\\codehell' }}

$ptBaselineBak = Join-Path $BackupDir 'Plugins.txt.baseline-before-pa-port'
$minFreeGiB = 26.0

$esmPort = '{port_spec.PORT_PLUGIN}'
$esmDfob = '{port_spec.DFOB_PLUGIN}'
$ba2Main = '{port_spec.PORT_MAIN_BA2}'
$ba2Tex  = '{port_spec.PORT_TEX_BA2}'

$allPaNames = @($esmPort, $esmDfob, $ba2Main, $ba2Tex)
$files = @(
    @{{ name = $esmPort; sha = '{hashes[port_spec.PORT_PLUGIN].upper()}' }},
    @{{ name = $ba2Main; sha = '{hashes[port_spec.PORT_MAIN_BA2].upper()}' }},
    @{{ name = $ba2Tex;  sha = '{hashes[port_spec.PORT_TEX_BA2].upper()}' }}
)
$pluginsToAppend = @('*' + $esmPort)

if ($IncludeDfobOverride) {{
    if (-not $OwnerYesDfob) {{
        'REFUSED: FO4SFPowerArmorDFOBPatch.esm (4 DFOB overrides: 0005C254, 0022BC97, 00140C44, 0015503E) is BLOCKED ON OWNER YES (D-RULE-12 change 3). Pass -IncludeDfobOverride -OwnerYesDfob ONLY after explicit owner approval.'
        exit 1
    }}
    $files += @{{ name = $esmDfob; sha = '{hashes[port_spec.DFOB_PLUGIN].upper()}' }}
    $pluginsToAppend += ('*' + $esmDfob)
}}

function Sha([string]$p) {{ return (Get-FileHash -Algorithm SHA256 -LiteralPath $p).Hash.ToUpperInvariant() }}
function Stamp {{ return (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ') }}
function ActiveList([string]$path) {{ return @(Get-Content -LiteralPath $path | Where-Object {{ $_ -match '^\\*' }} | ForEach-Object {{ $_.Substring(1).Trim() }}) }}
function StopControl {{
    $l = @((Join-Path $env:LOCALAPPDATA 'fo4-ai-team\\state\\testqueue.STOP'), (Join-Path $StopDir 'pc-test-inbox\\GAME.STOP'))
    if (Test-Path -LiteralPath $StopDir -PathType Container) {{
        $l += @(Get-ChildItem -LiteralPath $StopDir -File | Where-Object {{ $_.Name -match '^(STOP|GUARDIAN|OWNER-IDLE|RECOVERY)' }} | ForEach-Object {{ $_.FullName }})
    }}
    foreach ($s in $l) {{ if ($s -and (Test-Path -LiteralPath $s)) {{ return $s }} }}
    return $null
}}
function Get-WrittenDrives([string[]]$paths) {{
    $drives = New-Object System.Collections.Generic.List[string]
    foreach ($p in $paths) {{
        if (-not $p) {{ continue }}
        $root = [IO.Path]::GetPathRoot([IO.Path]::GetFullPath($p))
        if ($root -match '^([A-Za-z]):') {{
            $d = $Matches[1].ToUpperInvariant()
            if (-not $drives.Contains($d)) {{ $drives.Add($d) }}
        }}
    }}
    return @($drives)
}}
function Test-OnlyExpectedPaDrift([string[]]$lines) {{
    $unexpected = @()
    foreach ($ln in $lines) {{
        if ($ln -notmatch '^FAIL\\s+(.+)$') {{ continue }}
        $msg = $Matches[1]
        if ($msg -match '^active plugin list or order changed') {{ continue }}
        $isPaNew = $false
        foreach ($n in $allPaNames) {{
            if ($msg -like ('new file not in the baseline: *' + $n)) {{ $isPaNew = $true; break }}
        }}
        if (-not $isPaNew) {{ $unexpected += $ln }}
    }}
    return @($unexpected)
}}

"install-pa.ps1$(if ($WhatIf) {{ ' -WhatIf (dry-run, nothing changed)' }})$(if ($IncludeDfobOverride) {{ ' [WITH 4-DFOB PATCH - OWNER YES CONFIRMED]' }} else {{ ' [ADD-ONLY MODE - 0 OVERRIDES]' }})"

# 1. Process, STOP/GUARDIAN/OWNER-IDLE, and dynamic written-drive 26.0 GiB floor checks
if (Get-Process Starfield, sfse_loader, CreationKit, Archive2 -ErrorAction SilentlyContinue) {{ 'REFUSED: Starfield or a modding tool is running'; exit 3 }}
$stop = StopControl
if ($stop) {{ "REFUSED: STOP control present: $stop"; exit 1 }}
$writtenDrives = Get-WrittenDrives @($DataDir, $BackupDir, $PluginsTxt)
foreach ($drv in $writtenDrives) {{
    $freeGiB = [math]::Round((Get-PSDrive $drv).Free / 1GB, 2)
    if ($freeGiB -lt $minFreeGiB) {{ "REFUSED: Written drive ${{drv}}: has ${{freeGiB}} GiB free (< ${{minFreeGiB}} GiB floor)"; exit 1 }}
    "written-drive floor ok: ${{drv}}: ${{freeGiB}} GiB free (>= ${{minFreeGiB}} GiB)"
}}

# 2. Verify staged file hashes
foreach ($f in $files) {{
    $p = Join-Path $StageDir $f.name
    if (-not (Test-Path -LiteralPath $p -PathType Leaf)) {{ "REFUSED: missing staged file $p"; exit 1 }}
    $h = Sha $p
    if ($h -ne $f.sha) {{ "REFUSED: $p sha256 $h != expected $($f.sha)"; exit 1 }}
    "stage file ok: $($f.name) sha256 $h"
}}

if (-not (Test-Path -LiteralPath $PluginsTxt -PathType Leaf)) {{ "REFUSED: $PluginsTxt not found"; exit 1 }}
$before = ActiveList $PluginsTxt
"Plugins.txt ok: $($before.Count) active plugins, last=$($before[$before.Count - 1])"

$hasPinnedBak = Test-Path -LiteralPath $ptBaselineBak -PathType Leaf
if ($WhatIf) {{
    'WHATIF: bridge hold on FO4SFBridge.esm stays untouched (neither exp_install.py nor plugin_toggle.py is called)'
    foreach ($f in $files) {{ "WHATIF: would copy $(Join-Path $StageDir $f.name) -> $(Join-Path $DataDir $f.name)" }}
    if ($hasPinnedBak) {{
        "WHATIF: pinned initial baseline backup already exists at $ptBaselineBak (would preserve untouched for multi-install safe restore)"
    }} else {{
        "WHATIF: would pin initial baseline backup $PluginsTxt -> $ptBaselineBak"
    }}
    "WHATIF: would edit $PluginsTxt in-place to ensure [$($pluginsToAppend -join ', ')] are appended LAST"
    "WHATIF: would run $BaselineTool -Do check BEFORE and AFTER install"
    'WHATIF DONE'
    exit 0
}}

# 3. Pre-install baseline.ps1 -Do check (D-RULE-12.3)
$stamp = Stamp
New-Item -ItemType Directory -Force $BackupDir | Out-Null
$blPre = @(& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $BaselineTool -Do check -Baseline $Baseline -Game $GameDir -PluginsTxt $PluginsTxt -Py $Py 2>&1 | ForEach-Object {{ "$_" }})
[IO.File]::WriteAllLines((Join-Path $BackupDir ('baseline-before-install-' + $stamp + '.txt')), [string[]]$blPre)
$blPre | Select-Object -Last 2
if (-not $hasPinnedBak) {{
    if (-not ($blPre | Where-Object {{ $_ -match '^RESULT: PASS' }})) {{
        'REFUSED: pre-install baseline check did not print RESULT: PASS on initial install'
        exit 1
    }}
}} else {{
    $unexpPre = Test-OnlyExpectedPaDrift $blPre
    if ($unexpPre.Count -gt 0) {{
        "REFUSED: pre-install baseline check found unexpected non-PA drift before re-install: $($unexpPre -join '; ')"
        exit 1
    }}
    'pre-install baseline ok (re-install mode: pinned initial baseline backup preserved; only PA files differ)'
}}

# 4. Pin initial Plugins.txt backup once (NEVER overwrite on multi-install!)
$bytes = [IO.File]::ReadAllBytes($PluginsTxt)
$shaPtBefore = Sha $PluginsTxt
if (-not $hasPinnedBak) {{
    [IO.File]::WriteAllBytes($ptBaselineBak, $bytes)
    if ((Sha $ptBaselineBak) -ne $shaPtBefore) {{ 'FAILED: Plugins.txt pinned baseline backup mismatch'; exit 2 }}
    "pinned initial baseline backup: $ptBaselineBak"
}} else {{
    $reBak = Join-Path $BackupDir ('Plugins.txt.before-reinstall-' + $stamp)
    [IO.File]::WriteAllBytes($reBak, $bytes)
    "preserved pinned baseline backup $ptBaselineBak (saved pre-reinstall copy $reBak)"
}}

# 5. Copy staged files (move-only replacement if already present on re-install)
$replacedDir = Join-Path $BackupDir ('replaced-' + $stamp)
foreach ($f in $files) {{
    $dst = Join-Path $DataDir $f.name
    if (Test-Path -LiteralPath $dst -PathType Leaf) {{
        New-Item -ItemType Directory -Force $replacedDir | Out-Null
        Move-Item -LiteralPath $dst -Destination (Join-Path $replacedDir $f.name)
    }}
    Copy-Item -LiteralPath (Join-Path $StageDir $f.name) -Destination $dst
    if ((Sha $dst) -ne $f.sha) {{ "FAILED: $dst hash mismatch after copy (run restore-pa.ps1)"; exit 2 }}
    "copied: $dst"
}}

# 6. In-place Plugins.txt edit (append ONLY missing PA plugin lines LAST; preserve all existing lines byte-for-byte)
$text = [Text.Encoding]::ASCII.GetString($bytes)
$eol = if ($text.Contains("`r`n")) {{ "`r`n" }} else {{ "`n" }}
$existingActive = @{{}}
foreach ($a in (ActiveList $PluginsTxt)) {{ $existingActive[$a.ToLowerInvariant()] = $true }}
$missingLines = @()
foreach ($entry in $pluginsToAppend) {{
    $bare = $entry.TrimStart('*').Trim().ToLowerInvariant()
    if (-not $existingActive.ContainsKey($bare)) {{ $missingLines += $entry }}
}}
if ($missingLines.Count -gt 0) {{
    $endsEol = ($bytes.Length -gt 0 -and $bytes[$bytes.Length - 1] -eq 10)
    $add = if ($endsEol) {{ '' }} else {{ $eol }}
    $add += ($missingLines -join $eol)
    if ($endsEol) {{ $add += $eol }}
    $ab = [Text.Encoding]::ASCII.GetBytes($add)
    $nb = New-Object byte[] ($bytes.Length + $ab.Length)
    [Array]::Copy($bytes, 0, $nb, 0, $bytes.Length)
    [Array]::Copy($ab, 0, $nb, $bytes.Length, $ab.Length)
    [IO.File]::WriteAllBytes($PluginsTxt, $nb)
}}

# 7. Post-install baseline.ps1 -Do check (verify ZERO non-PA baseline files modified or missing)
$blPost = @(& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $BaselineTool -Do check -Baseline $Baseline -Game $GameDir -PluginsTxt $PluginsTxt -Py $Py 2>&1 | ForEach-Object {{ "$_" }})
[IO.File]::WriteAllLines((Join-Path $BackupDir ('baseline-after-install-' + $stamp + '.txt')), [string[]]$blPost)
$unexpPost = Test-OnlyExpectedPaDrift $blPost
if ($unexpPost.Count -gt 0) {{
    "FAILED: post-install baseline check reported unexpected non-PA drift: $($unexpPost -join '; ')"
    exit 2
}}
'post-install baseline check ok: 0 non-PA baseline files modified or missing'

$rec = [ordered]@{{
    kind = 'pa-port-phase3'; stamp = $stamp; include_dfob = [bool]$IncludeDfobOverride
    files = $files; plugins_appended = $pluginsToAppend; plugins_newly_added = $missingLines
    plugins_txt_sha256_before = $shaPtBefore; plugins_txt_sha256_after = (Sha $PluginsTxt)
    pinned_baseline_backup = $ptBaselineBak; baseline = $Baseline; written_drives = $writtenDrives
}}
[IO.File]::WriteAllText((Join-Path $BackupDir 'install-pa.json'), ($rec | ConvertTo-Json -Depth 4))
'INSTALLED: Phase 3 Power Armor Port staged files copied and edited in-place at end of Plugins.txt.'
exit 0
"""


def render_restore_ps1(
    work_dir: pathlib.Path,
    removed_root: pathlib.Path,
    private_header_text: str = "",
) -> str:
    hdr = _code_header(private_header_text)
    return f"""{hdr}# Move-only rollback for Phase 3 Port-First Power Armor (check.md A3).
# ZERO deletes anywhere: moves every installed PA port file to {removed_root}\\<stamp>\\,
# restores Plugins.txt byte-for-byte from the pinned initial baseline backup,
# checks dynamic written-drive 26.0 GiB floor, and runs baseline.ps1 -Do check BEFORE and AFTER restore.
param(
    [switch]$WhatIf,
    [string]$GameDir = 'D:\\SteamLibrary\\steamapps\\common\\Starfield',
    [string]$DataDir = '',
    [string]$BackupDir = '{work_dir}',
    [string]$RemovedRoot = '{removed_root}',
    [string]$PluginsTxt = '',
    [string]$Baseline = 'D:\\FO4SF-Owner-Tests\\review-20261128\\baseline\\installed-2i-r3-baseline.json',
    [string]$BaselineTool = 'D:\\FO4SF-Owner-Tests\\tools\\baseline.ps1',
    [string]$StopDir = '',
    [string]$Py = (Join-Path $env:LOCALAPPDATA 'Python\\pythoncore-3.14-64\\python.exe')
)
$ErrorActionPreference = 'Stop'

if (-not $DataDir) {{ $DataDir = Join-Path $GameDir 'Data' }}
if (-not $PluginsTxt) {{ $PluginsTxt = Join-Path $env:LOCALAPPDATA 'Starfield\\Plugins.txt' }}
if (-not $StopDir) {{ $StopDir = Join-Path $env:USERPROFILE 'Desktop\\codehell' }}

$ptBaselineBak = Join-Path $BackupDir 'Plugins.txt.baseline-before-pa-port'
$minFreeGiB = 26.0

$names = @(
    '{port_spec.PORT_PLUGIN}',
    '{port_spec.DFOB_PLUGIN}',
    '{port_spec.PORT_MAIN_BA2}',
    '{port_spec.PORT_TEX_BA2}'
)

function Sha([string]$p) {{ return (Get-FileHash -Algorithm SHA256 -LiteralPath $p).Hash.ToUpperInvariant() }}
function Stamp {{ return (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ') }}
function StopControl {{
    $l = @((Join-Path $env:LOCALAPPDATA 'fo4-ai-team\\state\\testqueue.STOP'), (Join-Path $StopDir 'pc-test-inbox\\GAME.STOP'))
    if (Test-Path -LiteralPath $StopDir -PathType Container) {{
        $l += @(Get-ChildItem -LiteralPath $StopDir -File | Where-Object {{ $_.Name -match '^(STOP|GUARDIAN|OWNER-IDLE|RECOVERY)' }} | ForEach-Object {{ $_.FullName }})
    }}
    foreach ($s in $l) {{ if ($s -and (Test-Path -LiteralPath $s)) {{ return $s }} }}
    return $null
}}
function Get-WrittenDrives([string[]]$paths) {{
    $drives = New-Object System.Collections.Generic.List[string]
    foreach ($p in $paths) {{
        if (-not $p) {{ continue }}
        $root = [IO.Path]::GetPathRoot([IO.Path]::GetFullPath($p))
        if ($root -match '^([A-Za-z]):') {{
            $d = $Matches[1].ToUpperInvariant()
            if (-not $drives.Contains($d)) {{ $drives.Add($d) }}
        }}
    }}
    return @($drives)
}}

"restore-pa.ps1$(if ($WhatIf) {{ ' -WhatIf (dry-run, nothing changed)' }})"
if (Get-Process Starfield, sfse_loader, CreationKit, Archive2 -ErrorAction SilentlyContinue) {{ 'REFUSED: Starfield or a tool is running'; exit 3 }}
$stop = StopControl
if ($stop) {{ "REFUSED: STOP control present: $stop"; exit 1 }}
$writtenDrives = Get-WrittenDrives @($DataDir, $BackupDir, $RemovedRoot, $PluginsTxt)
foreach ($drv in $writtenDrives) {{
    $freeGiB = [math]::Round((Get-PSDrive $drv).Free / 1GB, 2)
    if ($freeGiB -lt $minFreeGiB) {{ "REFUSED: Written drive ${{drv}}: has ${{freeGiB}} GiB free (< ${{minFreeGiB}} GiB floor)"; exit 1 }}
    "written-drive floor ok: ${{drv}}: ${{freeGiB}} GiB free (>= ${{minFreeGiB}} GiB)"
}}

$stamp = Stamp
$keep = Join-Path $RemovedRoot $stamp
$hasBak = Test-Path -LiteralPath $ptBaselineBak -PathType Leaf

if ($WhatIf) {{
    "WHATIF: would run $BaselineTool -Do check BEFORE restore"
    foreach ($n in $names) {{ "WHATIF: would Move-Item $(Join-Path $DataDir $n) (if present) -> $(Join-Path $keep $n)" }}
    if ($hasBak) {{ "WHATIF: would restore $PluginsTxt from pinned $ptBaselineBak and Move-Item backup to .restored-$stamp" }}
    "WHATIF: would run $BaselineTool -Do check -Full AFTER restore (must print RESULT: PASS)"
    'WHATIF DONE'
    exit 0
}}

New-Item -ItemType Directory -Force $BackupDir | Out-Null
$preOut = @(& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $BaselineTool -Do check -Baseline $Baseline -Game $GameDir -PluginsTxt $PluginsTxt -Py $Py 2>&1 | ForEach-Object {{ "$_" }})
[IO.File]::WriteAllLines((Join-Path $BackupDir ('baseline-before-restore-' + $stamp + '.txt')), [string[]]$preOut)

foreach ($n in $names) {{
    $src = Join-Path $DataDir $n
    if (Test-Path -LiteralPath $src -PathType Leaf) {{
        New-Item -ItemType Directory -Force $keep | Out-Null
        $h = Sha $src
        $dst = Join-Path $keep $n
        Move-Item -LiteralPath $src -Destination $dst
        if (Test-Path -LiteralPath $src) {{ "FAILED: $src still present after Move-Item"; exit 2 }}
        "moved: $src -> $dst (sha256 $h)"
    }}
}}

if ($hasBak) {{
    [IO.File]::WriteAllBytes($PluginsTxt, [IO.File]::ReadAllBytes($ptBaselineBak))
    if ((Sha $PluginsTxt) -ne (Sha $ptBaselineBak)) {{ 'FAILED: Plugins.txt differs from pinned baseline backup after write'; exit 2 }}
    Move-Item -LiteralPath $ptBaselineBak -Destination ($ptBaselineBak + '.restored-' + $stamp)
    "restored Plugins.txt from pinned baseline backup (sha256 $(Sha $PluginsTxt))"
}}

$o = @(& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $BaselineTool -Do check -Full -Baseline $Baseline -Game $GameDir -PluginsTxt $PluginsTxt -Py $Py 2>&1 | ForEach-Object {{ "$_" }})
[IO.File]::WriteAllLines((Join-Path $BackupDir ('baseline-after-restore-' + $stamp + '.txt')), [string[]]$o)
$o | Select-Object -Last 3
if (-not ($o | Where-Object {{ $_ -match '^RESULT: PASS' }})) {{ 'RESTORE INCOMPLETE: baseline check did not print RESULT: PASS'; exit 2 }}
'RESTORED: Move-only rollback complete and full baseline check printed RESULT: PASS.'
exit 0
"""


def stage_all(args: argparse.Namespace) -> int:
    build_dir = pathlib.Path(args.build_dir).resolve()
    stage_dir = pathlib.Path(args.stage_dir).resolve()
    reuse_dir = pathlib.Path(args.reuse_assets_dir).resolve()
    parig_dir = pathlib.Path(args.parig_assets_dir).resolve()
    archive2 = pathlib.Path(args.archive2).resolve()

    plugins_dir = build_dir / "plugins"
    scripts_dir = build_dir / "scripts"
    pack_root = build_dir / "pack_data"
    pack_root.mkdir(parents=True, exist_ok=True)
    stage_dir.mkdir(parents=True, exist_ok=True)

    # 1. Hard-link compiled .pex scripts
    link_counts = {"hardlink": 0, "copy": 0, "existing": 0}
    for rel_pex in port_spec.REQUIRED_PEX_FILES:
        src = scripts_dir / pathlib.Path(rel_pex).name
        if not src.is_file():
            raise FileNotFoundError(f"Missing compiled PEX: {src}")
        kind = link_or_copy(src, pack_root / rel_pex)
        link_counts[kind] += 1

    # 2. Hard-link extracted PowerArmorHUDMenu.swf
    swf_src = parig_dir / port_spec.REQUIRED_HUD_SWF
    if not swf_src.is_file():
        raise FileNotFoundError(f"Missing extracted HUD SWF: {swf_src}")
    link_counts[link_or_copy(swf_src, pack_root / port_spec.REQUIRED_HUD_SWF)] += 1

    # 3. Hard-link reused PA meshes + transitive closure (ZERO Minigun/5mm files!)
    reused_files: Set[str] = set()
    for nif_rel in REUSED_PA_NIFS:
        reused_files |= collect_nif_closure(reuse_dir, nif_rel)
    for rel in sorted(reused_files):
        src = reuse_dir / rel
        if not src.is_file():
            raise FileNotFoundError(f"Missing reused PA asset: {src}")
        link_counts[link_or_copy(src, pack_root / rel)] += 1

    # 4. Hard-link freshly converted PArig02.nif + transitive closure
    parig_files = collect_nif_closure(parig_dir, PARIG_NIF)
    for rel in sorted(parig_files):
        src = parig_dir / rel
        if not src.is_file():
            raise FileNotFoundError(f"Missing converted PArig02 asset: {src}")
        link_counts[link_or_copy(src, pack_root / rel)] += 1

    # 5. Stage both ESMs (hard-link from build/plugins)
    for esm_name in (port_spec.PORT_PLUGIN, port_spec.DFOB_PLUGIN):
        link_counts[link_or_copy(plugins_dir / esm_name, stage_dir / esm_name)] += 1

    # 6. Build Main.ba2 (General) & Textures.ba2 (DDS) directly into stage_dir
    main_folders = [d for d in ("Scripts", "Interface", "Meshes", "Geometries", "Materials") if (pack_root / d.lower()).is_dir() or (pack_root / d).is_dir()]
    # Use actual casing on disk
    actual_dirs = {p.name.lower(): p.name for p in pack_root.iterdir() if p.is_dir()}
    main_args = [actual_dirs[k] for k in ("scripts", "interface", "meshes", "geometries", "materials") if k in actual_dirs]
    tex_args = [actual_dirs["textures"]] if "textures" in actual_dirs else []
    if not tex_args:
        raise RuntimeError("No textures directory assembled for Textures.ba2")

    build_ba2(archive2, pack_root, main_args, stage_dir / port_spec.PORT_MAIN_BA2, "General")
    reuse_tex = getattr(args, "reuse_textures_ba2", "") or ""
    if reuse_tex:
        tex_src = pathlib.Path(reuse_tex).resolve()
        if not tex_src.is_file():
            raise FileNotFoundError(f"Missing --reuse-textures-ba2: {tex_src}")
        with open(tex_src, "rb") as tf:
            if tf.read(4) != b"BTDX":
                raise RuntimeError(f"Invalid BA2 magic in {tex_src}")
        link_counts[link_or_copy(tex_src, stage_dir / port_spec.PORT_TEX_BA2)] += 1
    else:
        build_ba2(archive2, pack_root, tex_args, stage_dir / port_spec.PORT_TEX_BA2, "DDS")

    # 7. Stage HUD contract INI with optional private header
    priv_hdr = getattr(args, "private_header_text", "") or ""
    hud_src = HERE / "port" / "FO4SFPAHud.ini"
    hud_txt = hud_src.read_text(encoding="utf-8").replace("\r\n", "\n")
    (stage_dir / "FO4SFPAHud.ini").write_text(_code_header(priv_hdr) + hud_txt, encoding="utf-8", newline="\n")

    # 8. Compute hashes for the 4 game artifacts
    artifact_hashes = {
        name: sha256_file(stage_dir / name)
        for name in (port_spec.PORT_PLUGIN, port_spec.DFOB_PLUGIN, port_spec.PORT_MAIN_BA2, port_spec.PORT_TEX_BA2)
    }

    # 9. Render bridge-safe install-pa.ps1 & move-only restore-pa.ps1
    work_dir = pathlib.Path(args.install_work_dir)
    removed_root = pathlib.Path(args.removed_root)
    (stage_dir / "install-pa.ps1").write_text(
        render_install_ps1(stage_dir, artifact_hashes, work_dir, private_header_text=priv_hdr),
        encoding="utf-8",
        newline="\n",
    )
    (stage_dir / "restore-pa.ps1").write_text(
        render_restore_ps1(work_dir, removed_root, private_header_text=priv_hdr),
        encoding="utf-8",
        newline="\n",
    )

    # 10. Plugins.txt load-order reference
    order_lines = ([priv_hdr] if priv_hdr else []) + [
        "# Append LAST to %LOCALAPPDATA%\\Starfield\\Plugins.txt (MapMarkers remains 0x11; Bridge remains unticked).",
        "# Default ADD-ONLY mode (D-RULE-12 change 3 compliant, 0 Starfield overrides):",
        f"*{port_spec.PORT_PLUGIN}",
        "",
        "# Optional 4-DFOB Companion Patch — BLOCKED ON OWNER YES (D-RULE-12 change 3):",
        "# Append ONLY after explicit owner approval via install-pa.ps1 -IncludeDfobOverride -OwnerYesDfob:",
        f"# *{port_spec.DFOB_PLUGIN}",
        "",
    ]
    (stage_dir / "Plugins.txt.order.txt").write_text("\n".join(order_lines), encoding="utf-8", newline="\n")

    # 11. Stage README.md
    readme_lines = ([priv_hdr] if priv_hdr else []) + [
        "# Phase 3 Port-First Power Armor Stage Bundle (DO NOT INSTALL WITHOUT OWNER RELEASE)",
        "",
        "- **Main Add-Only Plugin (`0` overrides):** `FO4SFPowerArmorPort.esm` (D-RULE-12 change 3 compliant)",
        "- **Companion 4-DFOB Patch (`BLOCKED ON OWNER YES`):** `FO4SFPowerArmorDFOBPatch.esm` (overrides ONLY `0005C254`, `0022BC97`, `00140C44`, `0015503E`)",
        "- **Archives:** `FO4SFPowerArmorPort - Main.ba2` + `FO4SFPowerArmorPort - Textures.ba2`",
        "- **HUD Contract:** `FO4SFPAHud.ini` (paired with `Interface\\PowerArmorHUDMenu.swf` inside Main BA2)",
        "- **Install (bridge-safe, 26 GiB floor):** `powershell -NoProfile -ExecutionPolicy Bypass -File install-pa.ps1 -WhatIf`",
        "- **Rollback (move-only, 0 deletes):** `powershell -NoProfile -ExecutionPolicy Bypass -File restore-pa.ps1 -WhatIf`",
        "",
        "## Console Commands (ZERO M/N/V — check.md A4)",
        "",
        "```text",
        *port_spec.CANONICAL_CONSOLE_COMMANDS,
        "```",
        "",
    ]
    (stage_dir / "README.md").write_text("\n".join(readme_lines), encoding="utf-8", newline="\n")

    # 12. Write SHA256.txt for every file in stage_dir (except SHA256.txt itself)
    sha_lines = [priv_hdr] if priv_hdr else []
    for p in sorted(stage_dir.iterdir(), key=lambda x: x.name.lower()):
        if p.is_file() and p.name != "SHA256.txt":
            sha_lines.append(f"{sha256_file(p)}  {p.name}")
    (stage_dir / "SHA256.txt").write_text("\n".join(sha_lines) + "\n", encoding="utf-8", newline="\n")

    print(
        f"staged {stage_dir}: links={link_counts}, reused_files={len(reused_files)}, "
        f"parig_files={len(parig_files)}, artifacts={list(artifact_hashes.keys())}"
    )
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("stage")
    st.add_argument("--build-dir", required=True)
    st.add_argument("--stage-dir", required=True)
    st.add_argument("--reuse-assets-dir", required=True)
    st.add_argument("--parig-assets-dir", required=True)
    st.add_argument("--archive2", default=r"D:\SteamLibrary\steamapps\common\Starfield\Tools\Archive2\Archive2.exe")
    st.add_argument("--install-work-dir", required=True)
    st.add_argument("--removed-root", required=True)
    st.add_argument("--private-header-text", default="")
    st.add_argument("--reuse-textures-ba2", default="")
    a = ap.parse_args(argv)
    if a.cmd == "stage":
        return stage_all(a)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
