"""interior_batch.py: build one staged batch of the interior plan, compare it with the port it grows, plan its door
rounds, prune superseded batches (docs/terrain/interior-batches.md). Nothing here installs anything.

  python scripts/terrain/interior_batch.py build --plan <batches.json> --batch N --base <installed port doors staging>
         --base-exports <the base port's staging with its <Cell>.json exports> --core <the core build the base's doors
         name> --work <work staging> --out <NEW folder> --fo4-data <FO4 Data> --starfield <Starfield game dir>
         --content-resources <ContentResources.zip> --texconv <Texconvx64.exe> --collision-template <template.nif>
         --fo4export <Fo4Export.dll> --pluginspike <PluginSpike.dll> [--spec-mask-roughness] [--promote-arg ARG ...]
         [--convert-arg ARG ...] [--prev <the previous batch's --out>] [--dlc-data <a DLC's Data folder> ...] [--min-free-gb 40] [--no-pack] [--jobs 2]
         [--allow-source-change] [--pack-ratio R] [--census <census.json>]
         [--animated-doors --animated-pex <FO4SF_AnimatedLoadDoor.pex> [--door-flags] [--doorsounds <doorsounds.tsv>]]
  python scripts/terrain/interior_batch.py compare --old <port folder> --new <port folder> [--json <out>]
  python scripts/terrain/interior_batch.py doors --plan <batches.json> --census <census.json> --batch N --out <door_rounds.json>
  python scripts/terrain/interior_batch.py release --dir <interiors_bNN> --reason <text> --successor <interiors_bMM> --archive <dir>
         --check-refs <dir> [...] --starfield <dir>
  python scripts/terrain/interior_batch.py prune --staging-root <dir> --keep N [--delete]

build (batch 0 = the base port's own cells only: proves the pipeline reproduces the installed port before it grows it;
batch N = the base cells + every cell of batches 1..N; the port is cumulative, one FO4Port.esm, as it always grew):
  1. preflight: --out is new; the drive of --out and --work keeps --min-free-gb free after what this batch adds
     (disk_need: its packed folder plus the work staging's growth, from the plan's estimates); the base has FO4Port.esm, formids.json and doors.json (a vmad_patch.py port report).
  2. exports: the base cells' <Cell>.json are copied from --base-exports (pinned: the installed port was built from
     them); every other cell is exported with --fo4export into <work>/exports (kept: an existing non-empty export is
     reused, so a re-run only exports what is missing) from every plugin that holds the cell, in load order (the plan's
     per-cell `plugins`, else the --census row, else the formkey's owner plugin; Fallout4.esm always first, the DLC
     plugins found under --dlc-data): Fo4Export merges the cell as the game sees it (winning CELL record, each
     reference from its winning copy, deleted ones dropped), so a Fallout4.esm cell a DLC overrides
     (GeneralAtomicsFactory01, batch 8) carries the DLC's references, location and encounter zone.
     <work>/exports/sources.json pins the game files the work staging's exports and conversion checkpoints were made
     from (the same pins as result.json "sources") and, per cell, the plugins its export was made from (a cached
     export made from other plugins than the build wants is exported again); a build whose pins differ refuses to
     reuse the staging unless --allow-source-change (recorded under steps.sources.allowed_change["--work"]), a
     staging used before the pins (exports or a manifest, no usable sources.json: batches 0 to 4's) is adopted with
     this build's pins and steps.sources.work says "adopted" (its exports cannot be proven to match), else "match"
     or "new"; every adoption or allowed change stays in the record's history, so a later build says
     "match (adopted by interiors_b05)" (steps.sources.work_history lists them).
  3. convert: one merged cell json, then scripts/convert_batch.py --resume into --work (the work staging grows; the
     checkpoints make a later batch convert only its new models) with --starfield-data (rigged doors and movables, as
     the integ builds) and --spec-mask-roughness when given.
  4. plugin: --out/plugin gets the base's formids.json, or with --prev the previous batch's port\formids.json (every
     earlier record, the previous batch's new ones included, keeps its FormID; PluginSpike reuses the map) and lighting.json;
     Fo4Export's locations mode writes the base cells' FO4 location data (XLCN, XEZN, cell flags and name) to
     locations.json (their pinned exports predate it; a failed run fails the batch; one run per distinct plugin list,
     a cell's from the same sources as its export), scripts/terrain/port_promote.py
     writes promote.json, PluginSpike writes FO4Port.esm with one LCTN per FO4 location and every cell's XLCN.
  5. doors: scripts/terrain/vmad_patch.py port --keep-markers <base>/doors.json into --out/port: the base's scripted
     load doors re-applied with the SAME marker ids the installed core's exterior doors name, then vmad_patch check.
     The new cells' doors into the Commonwealth stay unwired (they need a core build with their doors: the doors gate,
     docs/terrain/interior-batches.md); their interior-to-interior doors are linked by PluginSpike (XTEL).
  6. compare (below) against the base, written to --out/port/compare.json; a renumbered or missing base id, or a
     removed base record, fails the batch. With --prev, the same compare against the previous batch's port
     (--out/port/compare_prev.json) must pass too: a save made on that staged batch carries over.
  7. pack (unless --no-pack): "FO4Port - Main.ba2" and the textures from the work staging into --out/port with
     Starfield's Archive2 (scripts/deploy_starfield.py's packer; the install step itself is not run). The textures go
     into as many DDS archives as needed, each planned under 90% of the 4,095 MiB limit (plan_parts: sorted paths,
     greedy, a file never split, a file keeps the part --prev gave it when it still fits; the cap in loose bytes is
     widened by --prev's measured packed/loose ratio, or --pack-ratio): the first is "FO4Port - Textures.ba2", every
     further part is "FO4PortTexturesN - Textures.ba2" next to an empty full-master companion plugin
     "FO4PortTexturesN.esm" (N = 2, 3, ...), listed in Plugins.txt right after FO4Port.esm so that the archive named
     after it is loaded with it (hypothesis until the PC test in docs/terrain/interior-batches.md runs: the game loads
     "<plugin> - Textures.ba2" for FO4Port.esm, verified, but no record-less plugin has carried one yet). A part that
     packs over the limit is replanned with the ratio it measured and repacked, up to three attempts; one still over
     4,095 MiB fails the batch (archive_check), one over 90% of that is listed as near_limit.
     port\textures_parts.json records the assignment for the next batch.
  --animated-doors (off by default; docs/spikes/load-door-animations.md): step 3 adds convert_batch --rig-load-doors
     (a work staging converted without it is reconverted: its checkpoint signature differs, so give a new --work), then
     scripts/door_bridge/load_door_anim.py plan (and flags over the exports with --door-flags, sounds with --doorsounds)
     writes --out/door_anim/manifest*.json, the manifest PluginSpike reads instead of <work>/manifest.json; step 5 adds
     vmad_patch port --animated-doors with it; step 7 packs --animated-pex as Scripts\\FO4SF_AnimatedLoadDoor.pex into
     "FO4Port - Main.ba2" (it extends FO4SF_LoadDoor, which the installed bridge's archive carries). steps.door_anim
     records the counts and the PEX's sha256.
  8. --out/result.json: the batch's cells with converted / checked / failed per cell, the pins (git commit, input
     sha256s of the plugins and maps), the sources (sha256 of Fallout4.esm and of each DLC plugin a cell is exported
     from; size and mtime of every BA2 under --fo4-data and --dlc-data), the files to install and their Plugins.txt
     order, timings, sizes, free space; README.txt says NOT installed. A --prev, a --base that is a batch's stage, or a
     --work built from other sources is refused unless --allow-source-change (recorded in result.json).
compare: every key of the old formids.json has the same FormID in the new one; every old record is still there with the
same signature; counts of byte-identical / changed records by signature, added records by signature, the cells added.
doors: the batch's door-round selection for scripts/bridge/door_rounds.py stage --only (FO4Port_<Cell> editor ids),
the Commonwealth doors into each cell and the interior pairs, and what must be installed first.
release: marks one passed stage as safe to delete once a passed successor was built from it (--prev, compare pass), its
plugin is not the installed one, nothing under --check-refs (queues, recovery receipts, install logs) names it, and its
evidence files are copied to --archive and verified; writes release.json with the whole tree's sha256s. Failed builds
are never released. prune repeats every check before deleting.
prune: lists the interiors_bNN folders under --staging-root that this tool made (result.json written by build), keeps the
newest --keep, and with --delete removes only the older ones that are released and unchanged since (nothing else is ever
deleted).
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import vmad_patch  # noqa: E402
import deploy_starfield  # noqa: E402
import pack_staging  # noqa: E402
from fo4sf import pipeline  # noqa: E402

PLUGIN = "FO4Port.esm"
DEFAULT_PREFIX = "fo4port"
DEFAULT_ROOT_LOCATION_PARENT = "Starfield.esm:01B736"


def normalize_parent_formkey(spec):
    """Normalize 'Plugin.esm:HexId' or 'HexId:Plugin.esm' to canonical 'Plugin.esm:XXXXXX'."""
    raw = (spec or DEFAULT_ROOT_LOCATION_PARENT).strip()
    parts = raw.split(":")
    if len(parts) != 2:
        raise ValueError(f"--root-location-parent {spec!r}: expected Plugin.esm:HexId or HexId:Plugin.esm")
    if "." in parts[0]:
        mod_part, hex_part = parts[0].strip(), parts[1].strip()
    elif "." in parts[1]:
        hex_part, mod_part = parts[0].strip(), parts[1].strip()
    else:
        raise ValueError(f"--root-location-parent {spec!r}: missing plugin extension")
    plugin_esm, _ = pack_staging.normalize_plugin_name(mod_part)
    if hex_part.lower().startswith("0x"):
        hex_part = hex_part[2:]
    if not hex_part or len(hex_part) > 6 or not re.fullmatch(r"[0-9A-Fa-f]+", hex_part):
        raise ValueError(f"--root-location-parent {spec!r}: invalid 24-bit hex FormID {hex_part!r}")
    return f"{plugin_esm}:{int(hex_part, 16):06X}"


def resolve_plugin_and_prefix(a):
    plugin_esm, _ = pack_staging.normalize_plugin_name(getattr(a, "plugin_name", "") or PLUGIN)
    prefix = (getattr(a, "prefix", "") or DEFAULT_PREFIX).strip()
    if not re.fullmatch(r"[a-z0-9_]+", prefix):
        raise ValueError(f"--prefix {prefix!r}: lower-case letters, digits and _ only")
    return plugin_esm, prefix, pipeline.editor_id_prefix(prefix)
MARKER = "result.json"
CORE_PLUGIN = "FO4TerrainCore.esm"   # the --core build's plugin; pins.core_plugin (deploy_starfield.py install --batch)
BATCH_DIR = re.compile(r"^interiors_b(\d{2})$")


def load(path):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def save(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def free_gb(path):
    return shutil.disk_usage(path).free / 1e9


# ----------------------------------------------------------------------------------------------------------- compare
MAX_LOCAL_FORMID = 0x00FFFFFF


def kept_door_marker_ids(doors_json_path):
    """Set of local FormIDs reserved by an earlier build's doors.json (--keep-markers)."""
    if not doors_json_path or not os.path.isfile(doors_json_path):
        return set()
    doc = load(doors_json_path)
    return {int(d["marker"], 16) & MAX_LOCAL_FORMID for d in (doc.get("doors") or []) if "marker" in d}


def reconcile_formids(prev_ids, authoritative_ids, prev_installed=False, reserved_ids=()):
    """Seed FormID map combining `prev_ids` (--prev) and `authoritative_ids` (--base / --installed-port) so ZERO
    authoritative/installed IDs move.
    Returns (seed_ids, reconciled_map) where `reconciled_map` is {key: {"old": int, "new": int, "reason": str}} for any
    uninstalled-prev keys whose ID was claimed by `authoritative_ids` or differed from `authoritative_ids[key]`.
    Raises ValueError if `prev_installed` is True and any ID conflicts, or if FormID space is exhausted."""
    auth_vals = set(authoritative_ids.values())
    key_diffs = [k for k in prev_ids if k in authoritative_ids and prev_ids[k] != authoritative_ids[k]]
    val_clashes = [k for k in prev_ids if k not in authoritative_ids and prev_ids[k] in auth_vals]
    if not key_diffs and not val_clashes:
        seed = dict(prev_ids)
        seed.update(authoritative_ids)
        return seed, {}
    if prev_installed:
        sample = (key_diffs + val_clashes)[:5]
        raise ValueError(
            f"--prev is marked installed and conflicts with the installed port's formids.json on "
            f"{len(key_diffs) + len(val_clashes)} key(s) (first: {sample}): refusing to move installed IDs"
        )
    seed = dict(authoritative_ids)
    used = set(authoritative_ids.values()) | set(reserved_ids)
    reconciled = {}
    for k in sorted(key_diffs):
        reconciled[k] = {"old": prev_ids[k], "new": authoritative_ids[k], "reason": "installed_key"}
    displaced = []
    for k, pv in prev_ids.items():
        if k in authoritative_ids:
            continue
        if pv in used:
            displaced.append((pv, k))
        else:
            seed[k] = pv
            used.add(pv)
    next_id = max(used | set(prev_ids.values()), default=0x7FF) + 1
    for old_v, k in sorted(displaced):
        while next_id in used:
            next_id += 1
        if next_id > MAX_LOCAL_FORMID:
            raise ValueError(f"FormID space exhausted while reconciling displaced key {k}")
        seed[k] = next_id
        used.add(next_id)
        reconciled[k] = {"old": old_v, "new": next_id, "reason": "displaced_by_installed"}
    return seed, reconciled


def compare(old_dir, new_dir, plugin=PLUGIN, reconciled=None):
    """The new port against the old one: ids, records, cells. {"pass", "problems", ...}.
    When `reconciled` is None (default, always used for --base and --installed-port), every old key must keep its exact
    FormID and record at that FormID. When `reconciled` ({key: {"old", "new", ...}}) is given for an uninstalled --prev
    reconciled against an installed port, non-reconciled keys must stay at their exact FormIDs and reconciled keys must
    sit at their exact reconciled FormIDs with preserved record signatures."""
    plugin_esm, _ = pack_staging.normalize_plugin_name(plugin)
    old_ids, new_ids = load(os.path.join(old_dir, "formids.json")), load(os.path.join(new_dir, "formids.json"))
    rec_map = reconciled or {}
    problems = []
    missing = sorted(k for k in old_ids if k not in new_ids)
    moved = sorted(
        k for k in old_ids
        if k in new_ids and new_ids[k] != (rec_map[k]["new"] if k in rec_map else old_ids[k])
    )
    if missing:
        problems.append(f"{len(missing)} base id key(s) missing from the new formids.json (first: {missing[:5]})")
    if moved:
        problems.append(f"{len(moved)} base id key(s) renumbered (first: {moved[:5]})")
    old_p = vmad_patch.Plugin.read(os.path.join(old_dir, plugin_esm))
    new_p = vmad_patch.Plugin.read(os.path.join(new_dir, plugin_esm))
    if old_p.masters() != new_p.masters():
        problems.append(f"masters {old_p.masters()} -> {new_p.masters()}")
    own = len(old_p.masters()) << 24
    local_remap = {
        rec_map[k]["old"]: rec_map[k]["new"]
        for k in rec_map
        if k in old_ids and old_ids[k] == rec_map[k]["old"]
    }
    old_r, new_r = old_p.records(), new_p.records()
    same, changed, removed, resig = Counter(), Counter(), [], []
    changed_ids = []
    for fid, (sig, flags, data, path) in old_r.items():
        target_fid = (own | local_remap[fid & MAX_LOCAL_FORMID]) if ((fid >> 24) == len(old_p.masters()) and (fid & MAX_LOCAL_FORMID) in local_remap) else fid
        n = new_r.get(target_fid)
        if n is None:
            removed.append(f"{sig.decode()} {fid:08X}")
        elif n[0] != sig:
            resig.append(f"{fid:08X} {sig.decode()} -> {n[0].decode()}")
        elif target_fid == fid and (n[1], n[2]) == (flags, data):
            same[sig.decode()] += 1
        else:
            changed[sig.decode()] += 1
            if len(changed_ids) < 50:
                changed_ids.append(f"{sig.decode()} {fid:08X}")
    added = Counter(new_r[f][0].decode() for f in set(new_r) - set(old_r))
    why = removed_causes(old_ids, new_ids, removed, new_r)
    if removed:
        problems.append(f"{len(removed)} base record(s) removed (first: {removed[:5]}; by cause: {why['counts']})")
    if resig:
        problems.append(f"{len(resig)} base record(s) changed signature (first: {resig[:5]})")
    old_cells = {k[5:] for k in old_ids if k.startswith("CELL:")}
    new_cells = {k[5:] for k in new_ids if k.startswith("CELL:")}
    ids_summary = {"old": len(old_ids), "new": len(new_ids), "missing": len(missing), "renumbered": len(moved)}
    if reconciled is not None:
        ids_summary["reconciled"] = len(rec_map)
    return {"old": os.path.abspath(old_dir), "new": os.path.abspath(new_dir), "pass": not problems, "problems": problems,
            "ids": ids_summary,
            "records": {"old": len(old_r), "new": len(new_r), "identical": dict(sorted(same.items())),
                        "changed": dict(sorted(changed.items())), "changed_first": changed_ids,
                        "removed": len(removed), "removed_causes": why, "added": dict(sorted(added.items()))},
            "hedr": {"old": list(old_p.hedr()[1:]), "new": list(new_p.hedr()[1:])},
            "cells_added": sorted(new_cells - old_cells), "cells_removed": sorted(old_cells - new_cells)}


def removed_causes(old_ids, new_ids, removed, new_records):
    """Why base records went: {"counts": {cause: n}, "first": {cause: [keys]}}. Per removed record its old key
    ("SIG:editor id"); the new build wrote a record under a key with the same editor id in another case ("renamed_case":
    a converter that names models differently, e.g. a work staging without the base's editorids.json), under another
    signature ("retyped": e.g. a DOOR that is a STAT now, a door rig the build did not make), or not at all ("gone": a
    promotion or a model the build left out)."""
    inv = {v: k for k, v in old_ids.items()}
    live = {}
    for k, v in new_ids.items():
        if (v | 0x01000000) in new_records and ":" in k:
            sig, rest = k.split(":", 1)
            live.setdefault(rest.casefold(), set()).add((sig, rest))
    counts, first = Counter(), {}
    for entry in removed:
        sig, fid = entry.split(" ")
        key = inv.get(int(fid, 16) & 0xFFFFFF, f"{sig}:?")
        ksig, rest = key.split(":", 1) if ":" in key else (sig, key)
        alts = live.get(rest.casefold(), set()) - {(ksig, rest)}
        cause = ("renamed_case" if any(a[0] == ksig for a in alts) else "retyped" if alts else "gone")
        counts[cause] += 1
        first.setdefault(cause, [])
        if len(first[cause]) < 10:
            first[cause].append(key + (" -> " + ",".join(sorted(f"{a}:{b}" for a, b in alts)) if alts else ""))
    return {"counts": dict(sorted(counts.items())), "first": first}


# ------------------------------------------------------------------------------------------------------------- build
def disk_need(plan, n, work_started):
    """GB this batch adds on the drive (supported estimate from the plan): its packed port folder, plus the work
    staging's growth (all of it when the work staging is new). The peak estimate in the plan counts the work staging
    and two batches from nothing, which over-counts once the work staging and the previous batch exist."""
    if not n:
        return 0.0
    b = plan["batches"][n - 1]
    prev_work = plan["batches"][n - 2]["work_staging_gb_est"] if n > 1 else 0.0
    grow = b["work_staging_gb_est"] - (prev_work if work_started else 0.0)
    return round(b["archives_gb_est"] + max(0.0, grow), 2)


def stage_ancestor_base_pin(port_or_stage):
    """If `port_or_stage` is a stage or a stage's `port` folder, return its result.json pins.base_plugin (else None)."""
    for d in (port_or_stage, os.path.dirname(os.path.abspath(port_or_stage))):
        marker = os.path.join(d, MARKER)
        if os.path.isfile(marker):
            try:
                return ((load(marker).get("pins") or {}).get("base_plugin"))
            except (OSError, ValueError):
                return None
    return None


def resolve_installed_port(a, plugin_esm):
    """Resolve optional --installed-port / --compare-installed to a directory holding <plugin_esm> and formids.json."""
    raw = getattr(a, "installed_port", "") or ""
    if not raw:
        return None
    cand = os.path.join(raw, "port") if os.path.isfile(os.path.join(raw, "port", "formids.json")) else raw
    for need in (plugin_esm, "formids.json"):
        if not os.path.isfile(os.path.join(cand, need)):
            sys.exit(f"--installed-port {raw} lacks {need}")
    return cand


def build_authoritative_formids(base_dir, installed_port=None):
    """Return authoritative FormID map from --base (and optional --installed-port), refusing any disagreement between them."""
    base_ids = load(os.path.join(base_dir, "formids.json"))
    if not installed_port:
        return dict(base_ids)
    inst_ids = load(os.path.join(installed_port, "formids.json"))
    clashes = sorted(k for k in base_ids if k in inst_ids and base_ids[k] != inst_ids[k])
    if clashes:
        raise ValueError(
            f"--base and --installed-port disagree on {len(clashes)} FormID key(s) (first: {clashes[:5]})"
        )
    merged = dict(base_ids)
    merged.update(inst_ids)
    return merged


def check_prev(a, n):
    """The previous batch this one grows (batch n - 1, or batch n when rebuilding with --animated-doors) over the same
    base port (or a sibling base stage built over the same ancestor base_plugin). Returns (its port folder, its result.json)."""
    plugin_esm, _, _ = resolve_plugin_and_prefix(a)
    r = load(os.path.join(a.prev, MARKER))
    port = os.path.join(a.prev, "port")
    allowed_batches = {n - 1} | ({n} if getattr(a, "animated_doors", False) else set())
    if not (r.get("pass") and isinstance(r.get("batch"), int) and r["batch"] in allowed_batches):
        sys.exit(f"--prev {a.prev}: not a passing build of batch {n - 1} (batch {r.get('batch')}, pass {r.get('pass')}): "
                 f"batch {n} grows exactly the batch before it, so every id a skipped batch gave out is kept")
    prev_base_pin = (r.get("pins") or {}).get("base_plugin")
    cur_base_sha = sha256(os.path.join(a.base, plugin_esm))
    cur_base_ancestor = stage_ancestor_base_pin(a.base)
    if prev_base_pin != cur_base_sha and (not cur_base_ancestor or prev_base_pin != cur_base_ancestor):
        sys.exit(f"--prev {a.prev} was built over another base port")
    for need in (plugin_esm, "formids.json"):
        if not os.path.isfile(os.path.join(port, need)):
            sys.exit(f"--prev {a.prev} lacks port\\{need}")
    want = (r.get("pins") or {}).get("plugin")
    if not want or sha256(os.path.join(port, plugin_esm)) != want:
        sys.exit(f"--prev {a.prev}: port\\{plugin_esm} is not the plugin that build passed with "
                 f"(pins.plugin {str(want)[:12]}): refusing to grow a changed or unpinned stage")
    return port, r


# ---------------------------------------------------------------------------------------------------- sources (X8)
def source_pins(a, plan, n, extra=None):
    """What this batch reads from the game: {"plugins": {name: {"sha256", "bytes"}}, "archives": {file name: {"bytes",
    "mtime", "folder"}}} (keyed by name, so a moved game folder changes no pin). The plugins are Fallout4.esm and each DLC plugin a cell of batches 1..n is exported from (hashed:
    330 MB and 8 MB, seconds; `extra`: more {cell: [plugins]} lists to pin, the base cells'). The archives are every .ba2 directly under --fo4-data and each --dlc-data folder, the
    set convert_batch.py can open (a superset of what one batch reads); they are pinned by size and mtime only, since
    hashing some 30 GB of BA2s would take longer than the convert step. A missing plugin is pinned as None (the export
    step reports it)."""
    plugins = {}
    fo4 = os.path.join(a.fo4_data, "Fallout4.esm")
    lists = list(cell_plugins(plan, n, getattr(a, "census_data", None)).values()) + list((extra or {}).values())
    others = {p for ps in lists for p in ps if p.lower() != "fallout4.esm" and not pipeline.is_excluded_dlc_name(p)}
    names = ["Fallout4.esm"] + sorted(others, key=str.casefold)
    for name in names:
        path = fo4 if name == "Fallout4.esm" else find_plugin(a.dlc_data, name)
        plugins[name] = ({"sha256": sha256(path), "bytes": os.path.getsize(path)} if path and os.path.isfile(path) else None)
    dlc_stems = pipeline.parse_dlc_plugins(getattr(a, "dlc_plugins", None))
    archives = {}
    for d in [a.fo4_data] + list(a.dlc_data):
        if not os.path.isdir(d):
            continue
        if dlc_stems is not None:
            non_dlc = [f for f in sorted(os.listdir(d), key=str.casefold)
                       if f.lower().endswith(".ba2") and not f.lower().startswith("dlc") and not pipeline.is_excluded_dlc_name(f)]
            dlc_files = pipeline.select_dlc_archive_names(d, dlc_plugins=dlc_stems, converter_only=False)
            candidates = non_dlc + dlc_files
        else:
            candidates = [f for f in sorted(os.listdir(d), key=str.casefold)
                          if f.lower().endswith(".ba2") and not pipeline.is_excluded_dlc_name(f)]
        for f in candidates:
            p = os.path.join(d, f)
            if os.path.isfile(p):
                st = os.stat(p)
                archives[f] = {"bytes": st.st_size, "mtime": st.st_mtime, "folder": os.path.abspath(d)}
    return {"plugins": plugins, "archives": archives}


def source_changes(old, new):
    """The source pins that differ between an earlier record (a --prev's or a base's result.json "sources") and this
    build's: ["Fallout4.esm sha256 a1b2.. -> c3d4..", ...]. A plugin or archive the earlier record pinned and this
    build no longer has counts ("... -> None": something the chain read is gone); one pinned here for the first time
    does not (the first batch with a DLC cell pins its plugin and its BA2s: nothing the earlier batches read changed,
    so no --allow-source-change is needed, and the flag keeps meaning only a real change). source_added lists those."""
    out = []
    for kind, key in (("plugins", "sha256"), ("archives", "bytes"), ("archives", "mtime")):
        o, n = (old or {}).get(kind) or {}, (new or {}).get(kind) or {}
        for name in sorted(o, key=str.casefold):
            ov, nv = (o.get(name) or {}).get(key), (n.get(name) or {}).get(key)
            if ov != nv and not (kind == "archives" and name not in n and key == "mtime"):
                out.append(f"{name} {key} {ov} -> {nv}")
    return out


def source_added(old, new):
    """The plugins and archives this build pins that the earlier record did not: ["DLCRobot.esm", ...] (recorded,
    never refused)."""
    out = []
    for kind in ("plugins", "archives"):
        o, n = (old or {}).get(kind) or {}, (new or {}).get(kind) or {}
        out += sorted((name for name in n if name not in o), key=str.casefold)
    return out


def base_sources(base):
    """The "sources" record of the stage --base belongs to, when it is a batch this tool built (--base is a stage's
    port folder, or the stage itself): None for the installed port's doors staging, which predates the pins."""
    for d in (base, os.path.dirname(os.path.abspath(base))):
        marker = os.path.join(d, MARKER)
        if os.path.isfile(marker):
            try:
                return load(marker).get("sources")
            except (OSError, ValueError):
                return None
    return None


FO4 = "Fallout4.esm"


def plugins_of(row):
    """The plugins a plan or census cell row is read from, in load order, Fallout4.esm first: the row's `plugins` (the
    census's: every plugin that holds the cell), else its formkey's owner. Always a list; [Fallout4.esm] for a cell
    only the base game holds."""
    plugins = list(row.get("plugins") or [])
    if not plugins:
        owner = (row.get("formkey") or "").partition(":")[2]
        plugins = [owner] if owner else []
    return [FO4] + [p for p in plugins if p.lower() != FO4.lower() and not pipeline.is_excluded_dlc_name(p)]


def cell_plugins(plan, n, census=None):
    """{editor id: [plugins in load order, Fallout4.esm first]} for the cells of batches 1..n that a plugin other than
    Fallout4.esm holds: a DLC's own cell (its formkey's owner), or a Fallout4.esm cell a DLC overrides (listed by the
    plan row's `plugins`, interior_batches.py's copy of the census's; a plan written before that key falls back to the
    census row of the same formkey, or without --census to the formkey's owner alone, which misses the override:
    steps.export.plugins_from says which). Every other cell is exported from Fallout4.esm alone."""
    rows = {r["formkey"]: r for r in (census or {}).get("cells", [])}
    out = {}
    for b in plan["batches"][:n]:
        for c in b["cells"]:
            row = c if c.get("plugins") else rows.get(c.get("formkey"), c)
            plugins = plugins_of(row)
            if len(plugins) > 1:
                out[c["editor_id"]] = plugins
    return out


def plugins_from(plan, n, census):
    """Where cell_plugins read the lists: "plan" when every cell of batches 1..n carries `plugins`, else "census" when
    one was given, else "formkey"."""
    cells = [c for b in plan["batches"][:n] for c in b["cells"]]
    if all(c.get("plugins") for c in cells):
        return "plan"
    return "census" if census else "formkey"


def find_plugin(dirs, name):
    for d in dirs:
        p = os.path.join(d, name)
        if os.path.isfile(p):
            return p
    return None


def batch_cells(plan, n):
    """The cells of batches 1..n, in plan order."""
    if n < 0 or n > len(plan["batches"]):
        raise ValueError(f"batch {n} not in the plan (1..{len(plan['batches'])}, or 0 for the base cells only)")
    return [c["editor_id"] for b in plan["batches"][:n] for c in b["cells"]]


def base_cells(base_exports):
    helpers = {"editorids", "formids", "lighting", "merged", "manifest", "promote", "teleports", "doors", "doors_check",
               "failure-summary", "build-state", "activation", "texture_log", "compare", "result"}
    return sorted(n[:-5] for n in os.listdir(base_exports) if n.lower().endswith(".json") and n[:-5] not in helpers
                  and not n.startswith(("routes", "probe")))


def run(cmd, log, env=None, cwd=None):
    t = time.time()
    with open(log, "a", encoding="utf-8") as f:
        f.write(f"\n$ {' '.join(cmd)}\n")
        f.flush()
        r = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, env=env, cwd=cwd)
    return r.returncode, round(time.time() - t, 1)


def export_plugins(path, recorded=None):
    """The plugins an existing export was made from, in load order: the work record's entry for the cell (`recorded`:
    sources.json "cells", kept by export_cell since the pins), else the export's formkey owner (an export cached before
    the record was exported from that plugin alone, with Fallout4.esm as the master for a DLC's own cell); [Fallout4.esm]
    for one that cannot be read."""
    cell = os.path.splitext(os.path.basename(path))[0]
    if recorded and recorded.get(cell):
        return plugins_of({"plugins": recorded[cell]})
    try:
        return plugins_of({"formkey": load(path).get("formkey") or ""})
    except (OSError, ValueError, AttributeError):
        return [FO4]


def export_cell(a, cell, exports, log, plugins=None, recorded=None):
    """Fo4Export one cell from Fallout4.esm, or (plugins: the load order that holds it, Fallout4.esm first) from the last
    of them with the earlier ones as --master, the DLC plugins found in --dlc-data: Fo4Export merges the cell over the
    load order, so a DLC's own cell resolves its base records and Commonwealth doors through Fallout4.esm and a
    Fallout4.esm cell a DLC overrides gets the DLC's references, location and zone. A cached export is reused only when
    it was made from the same plugins (export_plugins: the work record `recorded`, else its formkey's owner); one made
    from fewer (a cell exported before its DLC override was known) is exported again, the log says so."""
    dst = os.path.join(exports, cell + ".json")
    wanted = plugins_of({"plugins": plugins or []})
    if os.path.isfile(dst) and os.path.getsize(dst) > 0:
        have = export_plugins(dst, recorded)
        if have == wanted:
            return cell, 0, 0.0
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"{cell}: cached export was made from {have}, now {wanted}: exporting again\n")
    tmp = dst + ".tmp"
    src, why = export_sources(a, plugins)
    if src is None:
        with open(log + f".{cell}", "w", encoding="utf-8") as f:
            f.write(why + "\n")
        return cell, 2, 0.0
    rc, s = run(["dotnet", a.fo4export] + src + ["export", cell, tmp], log + f".{cell}")
    if rc == 0 and os.path.isfile(tmp) and os.path.getsize(tmp) > 0:
        os.replace(tmp, dst)
    elif rc == 0:
        # Fo4Export said it worked but wrote nothing: a failed export, not a cell to convert.
        with open(log + f".{cell}", "a", encoding="utf-8") as f:
            f.write(f"exit 0 but {tmp} is missing or empty\n")
        rc = 3
    return cell, rc, s


def export_sources(a, plugins=None):
    """The Fo4Export source arguments for a cell held by `plugins` (load order, Fallout4.esm first; None or
    [Fallout4.esm] for a base-game cell): [Fallout4.esm], or [the last plugin, --master, Fallout4.esm, --master, the
    next, ...] (Fo4Export's load order is the masters in order, then the plugin); None (and the reason) when a DLC
    plugin is not under --dlc-data."""
    fo4 = os.path.join(a.fo4_data, FO4)
    order = [p for p in (plugins or []) if p.lower() != FO4.lower()]
    if not order:
        return [fo4], None
    paths = [fo4]
    for plugin in order:
        path = find_plugin(a.dlc_data, plugin)
        if path is None:
            return None, f"{plugin} not found in --dlc-data {a.dlc_data}"
        paths.append(path)
    return [paths[-1]] + [x for m in paths[:-1] for x in ("--master", m)], None


def lacks_location_keys(doc):
    """True for a cell export that predates schema 3: neither "location" nor "encounter_zone" is present, the test
    PluginSpike applies before it falls back to locations.json."""
    return isinstance(doc, dict) and "location" not in doc and "encounter_zone" not in doc


def locations_sidecar(a, exports, dst, log, plugins=None):
    """Fo4Export's location data (XLCN location, XEZN encounter zone, cell flags and name) for the cells of `exports`
    ({cell editor id: its export's path}) whose exports predate schema 3 and never carry it (the pinned base cells, and
    any earlier batch's cell whose export is still cached in --work from before schema 3: export_cell never re-exports
    a cached file), into dst (PluginSpike's locations.json: {"schema_version": 1, "cells": {cell editor id: {...}}}).
    One Fo4Export run per distinct plugin list (`plugins`: {cell: [plugins in load order]}, cell_plugins'; a cell not
    listed is read from its export's formkey owner: a DLC's own cell with Fallout4.esm as its master, the rest from
    Fallout4.esm alone), merged in editor-id order; no run at all when every export already carries the keys. Returns
    (exit code, seconds): non-zero when a run fails, a DLC plugin is missing, or a run wrote nothing."""
    t = time.time()
    by_plugin = {}
    for c, path in exports.items():
        if c in (plugins or {}):
            order = plugins[c]
        else:
            try:
                order = plugins_of({"formkey": load(path).get("formkey") or ""})
            except (OSError, ValueError, AttributeError):
                order = [FO4]
        by_plugin.setdefault(tuple(order), []).append(c)
    merged = {}
    for order, names in sorted(by_plugin.items()):
        src, why = export_sources(a, list(order))
        if src is None:
            with open(log, "a", encoding="utf-8") as f:
                f.write(f"locations: {why}\n")
            return 2, round(time.time() - t, 1)
        tmp = dst + "".join(f".{p}" for p in order[1:]) + ".tmp"
        rc, _s = run(["dotnet", a.fo4export] + src + ["locations", tmp] + sorted(names), log)
        try:
            part = load(tmp)["cells"] if rc == 0 else {}
        except (OSError, ValueError, KeyError, TypeError):
            part = {}
        if rc != 0 or not part:
            with open(log, "a", encoding="utf-8") as f:
                f.write(f"locations: Fo4Export exit {rc}, {tmp} {'missing or empty' if rc == 0 else 'not used'}\n")
            return rc or 3, round(time.time() - t, 1)
        merged.update(part)
        os.remove(tmp)
    save(dst, {"schema_version": 1, "cells": dict(sorted(merged.items()))})
    return 0, round(time.time() - t, 1)


WORK_SOURCES = "sources.json"                                 # under <work>/exports


def work_record(work):
    """What a work staging was made from: (its <work>/exports/sources.json record, "pinned") when that record pins at
    least one plugin; (None, "adopted") for a staging that holds exports or a conversion manifest but no usable record
    (used before the pins: batches 0 to 4's interiors_work2; or a record that is unreadable or pins nothing, a partial
    write or a hand edit: its exports cannot be proven to match any game files); (None, "new") for an empty or absent
    one. The record: {"sources": the pins, "cells": {cell: [plugins its export was made from]}, "history": [every
    unproven step the staging went through, sticky: {"batch", "status": "adopted" | "changed", "differences"}]}."""
    exports = os.path.join(work, "exports")
    path = os.path.join(exports, WORK_SOURCES)
    if os.path.isfile(path):
        try:
            record = load(path)
            if ((record.get("sources") or {}).get("plugins") or {}):
                return record, "pinned"
        except (OSError, ValueError, AttributeError):
            pass
        return None, "adopted"
    used = os.path.isfile(os.path.join(work, "manifest.json")) or (
        os.path.isdir(exports) and any(n.lower().endswith(".json") for n in os.listdir(exports)))
    return None, "adopted" if used else "new"


def work_sources(work):
    """(the staging's pins or None, its status): work_record's "sources"."""
    record, status = work_record(work)
    return (record or {}).get("sources"), status


def check_work(a, sources):
    """The work staging against this build's pins (X8, like --prev and --base): ("match", []), ("adopted", []),
    ("new", []), or ("changed", [differences]) when the staging's exports and checkpoints were made from other game
    files. Exits unless --allow-source-change; the caller records the status and the allowed differences."""
    old, status = work_sources(a.work)
    if status != "pinned":
        return status, []
    diff = source_changes(old, sources)
    if diff and not a.allow_source_change:
        sys.exit(f"--work {a.work} was built from other game files ({len(diff)} difference(s): {'; '.join(diff[:5])}): "
                 f"refusing to reuse its exports and checkpoints; pass --allow-source-change to build over it anyway, or use a new --work")
    return ("changed" if diff else "match"), diff


def retire_stale_work(work, batch):
    """An allowed source change (--allow-source-change over a staging made from other game files): nothing the staging
    cached may reach this build, so its cell exports (<work>/exports/*.json but the record) and its conversion
    checkpoints (<work>/.checkpoints) are moved aside, never deleted, into <work>/stale-<batch>/; every cell is then
    exported again and every model converted again (--resume finds no checkpoint). Returns what was moved."""
    dest = os.path.join(work, "stale-" + batch)
    moved = []
    exports = os.path.join(work, "exports")
    names = sorted(n for n in os.listdir(exports) if n.lower().endswith(".json") and n != WORK_SOURCES) if os.path.isdir(exports) else []
    if names:
        os.makedirs(os.path.join(dest, "exports"), exist_ok=True)
        for n in names:
            os.replace(os.path.join(exports, n), os.path.join(dest, "exports", n))
        moved.append(f"exports ({len(names)} cell(s))")
    ck = os.path.join(work, ".checkpoints")
    if os.path.isdir(ck):
        os.makedirs(dest, exist_ok=True)
        os.replace(ck, os.path.join(dest, ".checkpoints"))
        moved.append(".checkpoints")
    return moved


def work_status_label(status, history):
    """steps.sources.work: this build's status, and every unproven step earlier builds put the staging through (sticky,
    from its record's history): "match (adopted by interiors_b05; changed by interiors_b02w)". A bare "match" means
    every build over the staging since it was created found its pins equal to the files; steps.sources.work_history
    has the entries, this build's included."""
    if not history:
        return status
    steps = "; ".join(f"{h.get('status')} by {h.get('batch')}" for h in history)
    return f"{status} ({steps})"


def base_export_pins(base_exports, cells):
    """{base cell: sha256 of its <cell>.json under --base-exports}: what this batch's base cells were rebuilt from."""
    return {c: sha256(os.path.join(base_exports, c + ".json")) for c in cells}


def base_plugins(old_cells, base_exports, census):
    """{base cell: [plugins in load order]} for the pinned base cells a plugin other than Fallout4.esm holds, read from
    the census row of each export's formkey (the base cells are not in the plan): the locations sidecar reads their
    FO4 location data from the same load order as a batch cell's, and the pins cover the plugin. Empty without a
    census, or for base cells only the base game holds (every one today)."""
    rows = {r["formkey"]: r for r in (census or {}).get("cells", [])}
    out = {}
    for c in old_cells:
        try:
            formkey = load(os.path.join(base_exports, c + ".json")).get("formkey") or ""
        except (OSError, ValueError, AttributeError):
            continue
        row = rows.get(formkey)
        if row is None:
            continue
        plugins = plugins_of(row)
        if len(plugins) > 1:
            out[c] = plugins
    return out


def build(a):
    try:
        plugin_esm, prefix, edid_prefix = resolve_plugin_and_prefix(a)
        root_parent = normalize_parent_formkey(getattr(a, "root_location_parent", ""))
        pipeline.parse_dlc_plugins(getattr(a, "dlc_plugins", None))
        pipeline.refuse_unsafe_output_dir(a.out, "--out")
        pipeline.refuse_unsafe_output_dir(a.work, "--work")
    except ValueError as e:
        sys.exit(str(e))
    plan = load(a.plan)
    a.census_data = load(a.census) if getattr(a, "census", "") else None
    t0 = time.time()
    if os.path.exists(a.out):
        sys.exit(f"{a.out} exists: every batch is a new folder")
    for need in (plugin_esm, "formids.json", "doors.json"):
        if not os.path.isfile(os.path.join(a.base, need)):
            sys.exit(f"--base {a.base} lacks {need} (the installed port's doors staging)")
    anim_problem = animated_args_problem(a)
    if anim_problem:
        sys.exit(anim_problem)
    new_cells = batch_cells(plan, a.batch)
    old_cells = base_cells(a.base_exports)
    clash = sorted(set(c.casefold() for c in new_cells) & set(c.casefold() for c in old_cells))
    if clash:
        sys.exit(f"cells already in the base port: {clash}")
    if a.batch > 1 and not a.prev:
        sys.exit(f"batch {a.batch} needs --prev, the passing build of batch {a.batch - 1}: without it the ids would be "
                 f"seeded from the base port alone and the earlier batches' records could be renumbered")
    prev_port, prev_result = check_prev(a, a.batch) if a.prev else (None, None)
    installed_port = resolve_installed_port(a, plugin_esm)
    try:
        auth_ids = build_authoritative_formids(a.base, installed_port)
        marker_ids = kept_door_marker_ids(os.path.join(a.base, "doors.json"))
        if prev_port:
            seed_ids, reconciled_map = reconcile_formids(
                load(os.path.join(prev_port, "formids.json")),
                auth_ids,
                prev_installed=bool((prev_result or {}).get("installed")),
                reserved_ids=marker_ids,
            )
        else:
            seed_ids, reconciled_map = auth_ids, {}
    except ValueError as e:
        sys.exit(str(e))
    # the base cells a DLC overrides (none today): the sidecar reads their location data from the DLC too, so it is pinned
    old_plugins = base_plugins(old_cells, a.base_exports, a.census_data)
    # X8: the game files this batch reads are pinned; a chain built from other files is refused, since the
    # converted models and the exported cells would silently differ from the earlier batches'.
    sources = source_pins(a, plan, a.batch, old_plugins)
    source_change, added = {}, {}
    for what, old in (("--prev", (prev_result or {}).get("sources")), ("--base", base_sources(a.base))):
        diff = source_changes(old, sources) if old else []
        if diff:
            if not a.allow_source_change:
                sys.exit(f"{what} was built from other game files ({len(diff)} difference(s): {'; '.join(diff[:5])}): "
                         f"refusing; pass --allow-source-change to build over it anyway")
            source_change[what] = diff
        if old and source_added(old, sources):
            added[what] = source_added(old, sources)
    # The base exports too: the installed port's cell exports this batch rebuilds the base cells from. Their sha256s are
    # pinned in result.json (pins.base_exports); a --prev pinned to other exports is refused like other game files,
    # since compare tolerates changed records and would pass a batch whose base cells quietly differ.
    base_pins = base_export_pins(a.base_exports, old_cells)
    old_base_pins = ((prev_result or {}).get("pins") or {}).get("base_exports")
    if old_base_pins is not None and old_base_pins != base_pins:
        diff = [f"{c}.json {'missing' if c not in base_pins else 'sha256 ' + base_pins[c][:12]} (was "
                f"{'missing' if c not in old_base_pins else old_base_pins[c][:12]})"
                for c in sorted(set(base_pins) | set(old_base_pins)) if base_pins.get(c) != old_base_pins.get(c)]
        if not a.allow_source_change:
            sys.exit(f"--base-exports {a.base_exports} differs from the exports --prev was built from ({len(diff)} "
                     f"difference(s): {'; '.join(diff[:5])}): refusing; pass --allow-source-change to build over it anyway")
        source_change["--base-exports"] = diff
    # The work staging too: its cached exports and conversion checkpoints are reused only when it was made from these
    # game files; one from before the pins is adopted (recorded, not provable), one from other files refused.
    work_status, work_diff = check_work(a, sources)
    if work_diff:
        source_change["--work"] = work_diff
    if getattr(a, "dry_run", False):
        inst_ids = load(os.path.join(installed_port, "formids.json")) if installed_port else load(os.path.join(a.base, "formids.json"))
        installed_moved = [k for k, v in inst_ids.items() if seed_ids.get(k) != v]
        core_path = os.path.join(a.core, CORE_PLUGIN)
        seed_pass = len(installed_moved) == 0
        dry = {
            "dry_run": True,
            "check_kind": "seed_check",
            "compares_run": False,
            "note": (
                "Seed check only (against reconciled seed_ids); the two plugin compares "
                "(--compare-installed and --prev) run only in a real build."
            ),
            "pass": seed_pass,
            "seed_check_pass": seed_pass,
            "batch": a.batch,
            "animated_doors": bool(getattr(a, "animated_doors", False)),
            "animated_pex_checked": bool(getattr(a, "animated_pex", "")),
            "plugin_name": plugin_esm,
            "prefix": prefix,
            "base": os.path.abspath(a.base),
            "prev": os.path.abspath(a.prev) if a.prev else None,
            "installed_port": os.path.abspath(installed_port) if installed_port else None,
            "core_plugin_sha256": sha256(core_path) if os.path.isfile(core_path) else None,
            "cells": {"base": len(old_cells), "batch_cumulative": len(new_cells), "total": len(old_cells) + len(new_cells)},
            "formids": {
                "check": "seed_id_map_only",
                "installed_count": len(inst_ids),
                "installed_moved": len(installed_moved),
                "seed_installed_moved": len(installed_moved),
                "prev_count": len(load(os.path.join(prev_port, "formids.json"))) if prev_port else 0,
                "seed_count": len(seed_ids),
                "kept_door_markers": len(marker_ids),
                "reconciled_count": len(reconciled_map),
                "installed_keys_adopted": sum(1 for v in reconciled_map.values() if v["reason"] == "installed_key"),
                "displaced_by_installed": sum(1 for v in reconciled_map.values() if v["reason"] == "displaced_by_installed"),
            },
            "sources": {
                "plugins": len(sources["plugins"]),
                "archives": len(sources["archives"]),
                "allowed_change": source_change or None,
                "work_status": work_status,
            },
        }
        os.makedirs(a.out)
        save(os.path.join(a.out, "dry_run.json"), dry)
        print(json.dumps(dry, indent=1))
        return 0 if dry["pass"] else 1
    # the staging's record: its per-cell export plugins and its history (every adoption or allowed change, kept by
    # every later build, so result.json never calls a staging proven that once was not)
    work_old = work_record(a.work)[0] or {}
    work_cells = dict(work_old.get("cells") or {})
    stale_moved = retire_stale_work(a.work, os.path.basename(os.path.abspath(a.out))) if work_status == "changed" else []
    if stale_moved:
        work_cells = {}
    work_earlier = list(work_old.get("history") or [])
    work_history = work_earlier + ([{"batch": os.path.basename(os.path.abspath(a.out)), "status": work_status, "differences": work_diff}]
                                   if work_status in ("adopted", "changed") else [])
    need = disk_need(plan, a.batch, os.path.isfile(os.path.join(a.work, "manifest.json")))
    os.makedirs(a.work, exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    free = min(free_gb(a.work), free_gb(os.path.dirname(os.path.abspath(a.out))))
    if free - need < a.min_free_gb:
        sys.exit(f"free {free:.1f} GB - this batch's estimated {need} GB < {a.min_free_gb} GB: refusing")
    os.makedirs(a.out)
    log = os.path.join(a.out, "build.log")
    steps, cells = {}, {}
    steps["sources"] = {"plugins": len(sources["plugins"]), "archives": len(sources["archives"]),
                        "allowed_change": source_change or None, "added": added or None,
                        "work": work_status_label(work_status, work_earlier), "work_history": work_history or None,
                        "work_retired": stale_moved or None}
    finish_ = lambda error: finish(a, plan, steps, cells, t0, error, sources)  # noqa: E731

    # 2. exports (the work staging now carries this build's pins: adopted, matched or allowed, they are what its
    # exports and checkpoints are made from as far as this build can tell)
    exports = os.path.join(a.work, "exports")
    os.makedirs(exports, exist_ok=True)
    work_rec = {"schema_version": 2, "sources": sources, "status": work_status, "history": work_history, "cells": work_cells,
                "batch": os.path.basename(os.path.abspath(a.out)), "commit": git_head()}
    save(os.path.join(exports, WORK_SOURCES), work_rec)
    pinned = os.path.join(a.out, "base_exports")
    os.makedirs(pinned)
    for c in old_cells:
        shutil.copyfile(os.path.join(a.base_exports, c + ".json"), os.path.join(pinned, c + ".json"))
    dlc = cell_plugins(plan, a.batch, a.census_data)
    with ThreadPoolExecutor(max_workers=max(1, a.jobs)) as pool:
        got = list(pool.map(lambda c: export_cell(a, c, exports, os.path.join(a.out, "export.log"), dlc.get(c), work_cells), new_cells))
    for c, rc, s in got:
        cells[c] = {"exported": rc == 0, "export_s": s}
        if c in dlc:
            cells[c]["plugins"] = dlc[c]
        if rc == 0:
            work_cells[c] = plugins_of({"plugins": dlc.get(c) or []})
    save(os.path.join(exports, WORK_SOURCES), work_rec)                  # now with every export's plugins
    failed_exports = [c for c, rc, _s in got if rc != 0]
    steps["export"] = {"cells": len(new_cells), "failed": failed_exports, "plugins_from": plugins_from(plan, a.batch, a.census_data),
                       "multi_plugin": sorted(dlc)}
    export_cells = old_cells + [c for c in new_cells if c not in failed_exports]
    export_paths = [os.path.join(pinned, c + ".json") for c in old_cells] + \
                   [os.path.join(exports, c + ".json") for c in new_cells if c not in failed_exports]

    # 3. convert: the base's model -> editor id map first, so every base model keeps its record name (and FormID key);
    # convert_batch names new models itself. A work staging that already names a base model differently is refused.
    seed = os.path.join(a.base_exports, "editorids.json")
    if os.path.isfile(seed):
        base_names = load(seed)
        work_names_path = os.path.join(a.work, "editorids.json")
        work_names = load(work_names_path) if os.path.isfile(work_names_path) else {}
        norm = lambda m: {k.replace("\\", "/").lower(): v for k, v in m.items()}  # noqa: E731
        bn, wn = norm(base_names), norm(work_names)
        differ = sorted(k for k in bn if k in wn and wn[k] != bn[k])
        if differ:
            return finish_(f"--work names {len(differ)} base model(s) differently from the base's "
                                                      f"editorids.json (first {differ[:3]}): use a new --work")
        merged_names = dict(work_names)
        merged_names.update({k: v for k, v in base_names.items() if k.replace("\\", "/").lower() not in wn})
        save(work_names_path, merged_names)
        steps["editorids"] = {"seeded_from": seed, "base": len(base_names), "work_before": len(work_names)}
    else:
        steps["editorids"] = {"seeded_from": None, "warning": f"{seed} missing: base models may be renamed"}
    refs, stale = [], {}                                      # stale: cells whose export predates schema 3 (step 4)
    for c, p in zip(export_cells, export_paths):
        doc = load(p)
        refs.extend(doc["refs"])
        if lacks_location_keys(doc):
            stale[c] = p
    merged = os.path.join(a.out, "merged.json")
    save(merged, {"cell": "merged", "refs": refs})
    sf_data = os.path.join(a.starfield, "Data")
    cmd = [sys.executable, os.path.join(ROOT, "scripts", "convert_batch.py"), "--fo4-data", a.fo4_data, "--staging", a.work,
           "--content-resources", a.content_resources, "--texconv", a.texconv, "--collision-template", a.collision_template,
           "--starfield-data", sf_data, "--cell-json", merged, "--limit", "100000", "--resume"]
    if a.spec_mask_roughness:
        cmd.append("--spec-mask-roughness")
    for d in a.dlc_data:
        cmd += ["--extra-data", d]
    if getattr(a, "dlc_plugins", ""):
        cmd += ["--dlc-plugins", a.dlc_plugins]
    if prefix != DEFAULT_PREFIX:
        cmd += ["--prefix", prefix]
    cmd += a.convert_arg
    if getattr(a, "animated_doors", False) and "--rig-load-doors" not in a.convert_arg:
        cmd.append("--rig-load-doors")
    rc, s = run(cmd, log, cwd=ROOT)
    os.remove(merged)                                         # the exports are kept; the merge is rebuilt each time
    steps["convert"] = {"exit": rc, "seconds": s}
    if rc != 0:
        return finish_("convert failed")
    manifest = load(os.path.join(a.work, "manifest.json"))
    failed_models = {f["nif"].replace("/", "\\").lower(): f.get("reason", "") for f in manifest.get("failures", [])}
    plugin_manifest = os.path.join(a.work, "manifest.json")
    if getattr(a, "animated_doors", False):
        plugin_manifest, steps["door_anim"] = door_anim_manifest(a, plugin_manifest, export_paths, log)
        if not plugin_manifest:
            return finish_("load_door_anim failed")

    # 4. plugin
    raw = os.path.join(a.out, "plugin")
    os.makedirs(raw)
    source_seed_file = os.path.join(prev_port or a.base, "formids.json")
    if not reconciled_map and not installed_port and (not prev_port or seed_ids == load(source_seed_file)):
        shutil.copyfile(source_seed_file, os.path.join(raw, "formids.json"))
    else:
        save(os.path.join(raw, "formids.json"), seed_ids)
    steps["formids_seed"] = os.path.abspath(source_seed_file)
    if reconciled_map:
        steps["formids_reconciled"] = {
            "count": len(reconciled_map),
            "installed_keys_adopted": sum(1 for v in reconciled_map.values() if v["reason"] == "installed_key"),
            "displaced_by_installed": sum(1 for v in reconciled_map.values() if v["reason"] == "displaced_by_installed"),
            "entries": reconciled_map,
        }
    if os.path.isfile(os.path.join(a.base, "lighting.json")):
        shutil.copyfile(os.path.join(a.base, "lighting.json"), os.path.join(raw, "lighting.json"))
    # The base cells' pinned exports predate schema 3 (no location keys), and so may an earlier batch's export cached
    # in --work (never re-exported): their FO4 location data comes from a locations.json sidecar next to lighting.json,
    # so the LCTN key of a cell is the same whether its export is old or fresh. A schema-3 export carries its own.
    rc, s = locations_sidecar(a, stale, os.path.join(raw, "locations.json"), log, dict(old_plugins, **dlc))
    steps["locations"] = {"exit": rc, "seconds": s, "cells": len(stale)}
    if rc != 0:
        return finish_("locations failed")
    tables = os.path.join(ROOT, "scripts", "terrain", "clusters")
    promote_prefix = ["--prefix", prefix] if prefix != DEFAULT_PREFIX else []
    fo4_loot_on = bool(getattr(a, "fo4_loot", False))
    beds_benches_on = bool(getattr(a, "usable_beds_benches", False))
    fidelity_on = bool(getattr(a, "interactive_fidelity", False))
    promote_switches = []
    if fo4_loot_on:
        promote_switches += [
            "--fo4-loot",
            "--manifest", plugin_manifest,
            "--loot-fallbacks-out", os.path.join(raw, "loot_fallbacks.json"),
        ]
        fo4_esm_path = os.path.join(a.fo4_data, FO4)
        if os.path.isfile(fo4_esm_path):
            promote_switches += ["--fo4-plugin", fo4_esm_path]
        for pname in sorted((sources.get("plugins") or {}).keys(), key=str.casefold):
            if pname.casefold() == FO4.casefold():
                continue
            dlc_p = find_plugin(a.dlc_data, pname)
            if dlc_p:
                promote_switches += ["--fo4-plugin", dlc_p]
    if beds_benches_on:
        promote_switches.append("--usable-beds-benches")
        has_fo4_arg = any(tok == "--fo4-data" or tok.startswith("--fo4-data=") for tok in a.promote_arg)
        if not has_fo4_arg and a.fo4_data:
            promote_switches += ["--fo4-data", a.fo4_data]
    rc, s = run([sys.executable, os.path.join(HERE, "port_promote.py"), "--out", os.path.join(raw, "promote.json"),
                 "--containers-table", os.path.join(tables, "container_table.json"),
                 "--items-table", os.path.join(tables, "item_table.json"), "--starfield-data", sf_data]
                + promote_prefix + promote_switches + a.promote_arg + export_paths, log, cwd=ROOT)
    steps["promote"] = {"exit": rc, "seconds": s}
    if rc != 0:
        return finish_("port_promote failed")
    if fo4_loot_on and os.path.isfile(os.path.join(raw, "loot_fallbacks.json")):
        lf_doc = load(os.path.join(raw, "loot_fallbacks.json"))
        steps["fo4_loot"] = {k: v for k, v in lf_doc.items() if k != "fallbacks"} | {
            "fallbacks_file": os.path.abspath(os.path.join(raw, "loot_fallbacks.json")),
        }
    if beds_benches_on and os.path.isfile(os.path.join(raw, "promote.json")):
        p_rep = (load(os.path.join(raw, "promote.json")).get("report") or {})
        steps["usable_beds_benches"] = {
            "beds": int((p_rep.get("furniture") or {}).get("beds", 0)),
            "benches": int((p_rep.get("benches") or {}).get("benches", 0)),
            "benches_report": p_rep.get("benches") or {},
        }
    env = dict(os.environ, STARFIELD_DATA=sf_data)
    spike_flags = []
    if plugin_esm != PLUGIN:
        spike_flags += ["--plugin-name", plugin_esm]
    if edid_prefix != "FO4Port":
        spike_flags += ["--edid-prefix", edid_prefix]
    if root_parent.lower() != DEFAULT_ROOT_LOCATION_PARENT.lower():
        spike_flags += ["--root-location-parent", root_parent]
    if fidelity_on:
        spike_flags.append("--interactive-fidelity")
    rc, s = run(["dotnet", a.pluginspike, raw, plugin_manifest] + spike_flags + export_paths, log, env=env)
    steps["pluginspike"] = {"exit": rc, "seconds": s}
    if rc != 0:
        return finish_("PluginSpike failed")
    if fidelity_on and os.path.isfile(os.path.join(raw, "interactive_fidelity.json")):
        if_doc = load(os.path.join(raw, "interactive_fidelity.json"))
        steps["interactive_fidelity"] = {k: v for k, v in if_doc.items() if k != "Issues"} | {
            "issues_count": len(if_doc.get("Issues") or []),
            "report_file": os.path.abspath(os.path.join(raw, "interactive_fidelity.json")),
        }
    placed = placed_counts(log, edid_prefix=edid_prefix)
    for c in new_cells:
        if c in cells and c in placed:
            cells[c].update(placed[c])

    # 5. doors
    core_plugin = os.path.join(a.core, CORE_PLUGIN)          # pinned before vmad_patch reads the core, checked in finish
    a.core_pin = sha256(core_plugin) if os.path.isfile(core_plugin) else None
    port = os.path.join(a.out, "port")
    rc, s = run([sys.executable, os.path.join(HERE, "vmad_patch.py"), "port", "--port", raw, "--core", a.core, "--out", port,
                 "--keep-markers", os.path.join(a.base, "doors.json")]
                + (["--allow-new-doors"] if getattr(a, "allow_new_doors", False) else [])
                + (["--animated-doors", plugin_manifest] if getattr(a, "animated_doors", False) else []), log, cwd=ROOT)
    steps["doors"] = {"exit": rc, "seconds": s}
    if rc != 0:
        return finish_("vmad_patch port failed")
    rc, s = run([sys.executable, os.path.join(HERE, "vmad_patch.py"), "check", "--port", raw, "--out", port, "--core", a.core],
                log, cwd=ROOT)
    steps["doors_check"] = {"exit": rc, "seconds": s}

    # 5b. optional interior NAVM + NAVI/NVMI conversion (off by default to preserve byte-identical legacy builds)
    if getattr(a, "interior_navmesh", False) and steps["doors_check"]["exit"] == 0:
        nav_report_path = os.path.join(port, "interior_navmesh.json")
        nav_cmd = [
            sys.executable, os.path.join(HERE, "interior_navmesh.py"),
            "--port", port,
            "--fo4-esm", os.path.join(a.fo4_data, FO4),
            "--plugin-name", plugin_esm,
            "--edid-prefix", edid_prefix,
            "--out-report", nav_report_path,
        ]
        for pname in sorted((sources.get("plugins") or {}).keys(), key=str.casefold):
            if pname.casefold() == FO4.casefold():
                continue
            dlc_p = find_plugin(a.dlc_data, pname)
            if dlc_p:
                nav_cmd += ["--extra-esm", dlc_p]
        rc, s = run(nav_cmd, log, cwd=ROOT)
        steps["interior_navmesh"] = {"exit": rc, "seconds": s}
        if rc != 0:
            return finish_("interior_navmesh failed")
        if os.path.isfile(nav_report_path):
            nav_doc = load(nav_report_path)
            steps["interior_navmesh"].update({
                "cells_converted": nav_doc.get("cells_converted", 0),
                "navms_added": nav_doc.get("navms_added", 0),
                "nvmis_added": nav_doc.get("nvmis_added", 0),
                "report": os.path.abspath(nav_report_path),
            })

    # 6. compare
    cmp_ = compare(a.base, port, plugin=plugin_esm)
    save(os.path.join(port, "compare.json"), cmp_)
    steps["compare"] = {"pass": cmp_["pass"], "problems": cmp_["problems"], "records": cmp_["records"],
                        "cells_added": len(cmp_["cells_added"])}
    inst_ok = True
    if installed_port:
        cmp_inst = compare(installed_port, port, plugin=plugin_esm)
        save(os.path.join(port, "compare_installed.json"), cmp_inst)
        steps["compare_installed"] = {"installed": os.path.abspath(installed_port), "pass": cmp_inst["pass"],
                                      "problems": cmp_inst["problems"], "ids": cmp_inst["ids"],
                                      "records": cmp_inst["records"], "cells_added": len(cmp_inst["cells_added"])}
        inst_ok = cmp_inst["pass"]
    prev_ok = True
    if prev_port:
        cmp_prev = compare(prev_port, port, plugin=plugin_esm, reconciled=reconciled_map or None)
        save(os.path.join(port, "compare_prev.json"), cmp_prev)
        steps["compare_prev"] = {"prev": os.path.abspath(a.prev), "pass": cmp_prev["pass"], "problems": cmp_prev["problems"],
                                 "records": cmp_prev["records"], "cells_added": len(cmp_prev["cells_added"])}
        if reconciled_map:
            steps["compare_prev"]["reconciled"] = len(reconciled_map)
        prev_ok = cmp_prev["pass"]
    teleports = load(os.path.join(raw, "teleports.json")) if os.path.isfile(os.path.join(raw, "teleports.json")) else {}
    steps["teleports"] = {k: v for k, v in teleports.items() if not isinstance(v, list)}
    added = {c.casefold() for c in cmp_["cells_added"]}
    for c in new_cells:
        e = cells.setdefault(c, {})
        e["in_plugin"] = f"{edid_prefix}_{c}".casefold() in added
        try:
            mods = {r.get("model", "").replace("/", "\\").lower() for r in load(os.path.join(exports, c + ".json"))["refs"]}
        except (OSError, ValueError, KeyError):
            mods = set()
        e["failed_models"] = sorted(m for m in mods if ("meshes\\" + m if not m.startswith("meshes\\") else m) in failed_models)
        e["result"] = ("converted" if e["in_plugin"] and e.get("exported") else "failed")
        e["checked"] = bool(e["in_plugin"] and cmp_["pass"] and inst_ok and prev_ok and steps["doors_check"]["exit"] == 0)
        if e["result"] == "failed":
            e["reason"] = "export failed" if not e.get("exported") else "cell not written by PluginSpike"

    unwritten = sorted(c for c in new_cells if cells[c]["result"] == "failed")
    steps["cells_failed"] = unwritten

    # 7. pack (not for a batch with cells missing from its plugin: it fails anyway)
    if not a.no_pack and cmp_["pass"] and inst_ok and prev_ok and not unwritten:
        try:
            steps["pack"] = pack(a, port, prev_port, prev_result, log)
        except ValueError as e:
            steps["pack"] = {"pass": False, "problem": str(e)}
    ok = (cmp_["pass"] and inst_ok and prev_ok and steps["doors_check"]["exit"] == 0 and not failed_exports and not unwritten
          and steps.get("pack", {}).get("pass", True))
    return finish_(None if ok else "checks failed (see steps)")


# --------------------------------------------------------------------------------------------------- animated doors
ANIMATED_PEX = "FO4SF_AnimatedLoadDoor.pex"
DOOR_ANIM = os.path.join(ROOT, "scripts", "door_bridge", "load_door_anim.py")


def animated_args_problem(a):
    """Why the --animated-doors options cannot run, or None."""
    if not getattr(a, "animated_doors", False):
        if getattr(a, "animated_pex", "") or getattr(a, "door_flags", False) or getattr(a, "doorsounds", ""):
            return "--animated-pex, --door-flags and --doorsounds need --animated-doors"
        return None
    if not a.no_pack and not getattr(a, "dry_run", False) and not a.animated_pex:
        return "--animated-doors needs --animated-pex (the compiled FO4SF_AnimatedLoadDoor.pex), or --no-pack"
    if a.animated_pex and (os.path.basename(a.animated_pex) != ANIMATED_PEX or not os.path.isfile(a.animated_pex)):
        return f"--animated-pex {a.animated_pex} is not an existing {ANIMATED_PEX}"
    if a.doorsounds and not os.path.isfile(a.doorsounds):
        return f"--doorsounds {a.doorsounds} not found"
    return None


def door_anim_manifest(a, manifest, export_paths, log):
    """Step 3b (--animated-doors): load_door_anim.py plan, then flags (--door-flags) and sounds (--doorsounds), each
    a new manifest under --out/door_anim. Returns (the last manifest or None on a failure, steps.door_anim)."""
    d = os.path.join(a.out, "door_anim")
    os.makedirs(d)
    step, cur = {"runs": []}, manifest
    runs = [("plan", ["--manifest", cur])]
    if a.door_flags:
        runs.append(("flags", ["--cells"] + export_paths))
    if a.doorsounds:
        runs.append(("sounds", ["--doorsounds", a.doorsounds]))
    for name, extra in runs:
        new = os.path.join(d, f"manifest_{name}.json")
        args = extra if name == "plan" else ["--manifest", cur] + extra
        rc, s = run([sys.executable, DOOR_ANIM, name] + args + ["--out", new], log, cwd=ROOT)
        step["runs"].append({"cmd": name, "exit": rc, "seconds": s})
        if rc != 0:
            return None, step
        cur = new
    items = load(cur).get("items", [])
    step["manifest"] = os.path.abspath(cur)
    step["load_doors"] = sum(1 for i in items if isinstance(i.get("load_door"), dict))
    step["animated"] = sum(1 for i in items if isinstance(i.get("load_door"), dict) and i["load_door"].get("anim"))
    if a.animated_pex:
        # a build-local snapshot: the archive packs these bytes, whatever happens to the source file meanwhile
        snap = os.path.join(d, ANIMATED_PEX)
        shutil.copyfile(a.animated_pex, snap)
        a.animated_pex_snapshot = snap
        step["pex"] = {"file": os.path.abspath(a.animated_pex), "snapshot": os.path.abspath(snap),
                       "bytes": os.path.getsize(snap), "sha256": sha256(snap)}
        a.animated_pex_sha256 = step["pex"]["sha256"]
    return cur, step


# -------------------------------------------------------------------------------------------------------------- pack
# Every vanilla Starfield archive stays under 4 GiB and no source shows the engine reading a larger one
# (research/framework/interiors.md X3), so a batch whose archive reaches this fails its check.
# Packing implementation lives in scripts/pack_staging.py; module constants stay exposed here so existing callers and
# unit tests (e.g. monkeypatching ARCHIVE_LIMIT or deploy_starfield.build_archive) behave identically.
ARCHIVE_LIMIT = pack_staging.ARCHIVE_LIMIT
ARCHIVE_WARN = pack_staging.ARCHIVE_WARN
COMPANION_PLUGIN = "FO4PortTextures{n}.esm"
COMPANION_ARCHIVE = "FO4PortTextures{n} - Textures.ba2"
COMPANION_RX = re.compile(r"^FO4PortTextures(\d+)( - Textures\.ba2|\.esm)$")
PARTS = pack_staging.PARTS
PACK_ATTEMPTS = pack_staging.PACK_ATTEMPTS

companion_plugin_bytes = pack_staging.companion_plugin_bytes
texture_sizes = pack_staging.texture_sizes
plan_parts = pack_staging.plan_parts
pack_ratio = pack_staging.pack_ratio
measured_ratio = pack_staging.measured_ratio
part_names = pack_staging.part_names
link_tree = pack_staging.link_tree


def pack(a, port, prev_port, prev_result, log):
    """Step 7: delegate BA2 + texture-companion packing to scripts/pack_staging.py."""
    plugin_esm, _prefix, _edid_prefix = resolve_plugin_and_prefix(a)
    pex = getattr(a, "animated_pex_snapshot", "") if getattr(a, "animated_doors", False) else ""
    return pack_staging.pack_staging(
        staging=a.work,
        out_dir=port,
        starfield=a.starfield,
        plugin=plugin_esm,
        prev_port=prev_port,
        prev_result=prev_result,
        pack_ratio_override=getattr(a, "pack_ratio", None),
        animated_pex=pex,
        animated_pex_sha256=getattr(a, "animated_pex_sha256", "") if pex else "",
        log_path=log,
        scratch_parent=a.out,
        limit=ARCHIVE_LIMIT,
        warn=ARCHIVE_WARN,
        build_archive_fn=deploy_starfield.build_archive,
    )


def archive_check(sizes):
    """{"bytes", "pass", "near_limit"} for the packed archives' sizes."""
    return pack_staging.archive_check(sizes, limit=ARCHIVE_LIMIT, warn=ARCHIVE_WARN)


def install_set(port, plugin=PLUGIN):
    """What a port folder installs: {"files": [...], "plugins_txt": [...]}."""
    return pack_staging.install_set(port, plugin=plugin)


def placed_counts(log, edid_prefix="FO4Port"):
    """{cell: {"placed", "lights", "skipped"}} from PluginSpike's per-cell lines."""
    out = {}
    rx = re.compile(rf"cell {re.escape(edid_prefix)}_(\S+) \S+: placed (\d+) references .*?\+ (\d+) lights .*?skipped (\d+)")
    with open(log, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = rx.search(line)
            if m:
                out[m.group(1)] = {"placed": int(m.group(2)), "lights": int(m.group(3)), "skipped": int(m.group(4))}
    return out


def finish(a, plan, steps, cells, t0, error, sources=None):
    plugin_esm, prefix, _edid_prefix = resolve_plugin_and_prefix(a)
    port = os.path.join(a.out, "port")
    base_plugin_path = os.path.join(a.base, plugin_esm)
    if not os.path.isfile(base_plugin_path) and os.path.isfile(os.path.join(a.base, PLUGIN)):
        base_plugin_path = os.path.join(a.base, PLUGIN)
    pins = {"commit": git_head(), "plan": sha256(a.plan), "base_plugin": sha256(base_plugin_path),
            "base_formids": sha256(os.path.join(a.base, "formids.json"))}
    core_pin = getattr(a, "core_pin", None)                  # the core vmad_patch wired the door returns to
    if core_pin:
        core_plugin = os.path.join(a.core, CORE_PLUGIN)
        if (sha256(core_plugin) if os.path.isfile(core_plugin) else None) != core_pin:
            error = error or f"--core's {CORE_PLUGIN} changed while the batch was built (doors wired to {core_pin[:8]})"
        pins["core_plugin"] = core_pin
    if os.path.isfile(os.path.join(port, plugin_esm)):
        pins["plugin"] = sha256(os.path.join(port, plugin_esm))
        pins["plugin_bytes"] = os.path.getsize(os.path.join(port, plugin_esm))
    pinned = os.path.join(a.out, "base_exports")              # the copies this build read, not --base-exports now
    if os.path.isdir(pinned):
        pins["base_exports"] = base_export_pins(pinned, base_cells(pinned))
    install = install_set(port, plugin=plugin_esm)
    result = {"batch": a.batch, "name": os.path.basename(os.path.abspath(a.out)), "pass": error is None, "error": error,
              "installed": False, "base": os.path.abspath(a.base), "core": os.path.abspath(a.core),
              "work": os.path.abspath(a.work), "pins": pins, "sources": sources, "install": install,
              "steps": steps, "cells": cells,
              "totals": dict(Counter(c.get("result", "pending") for c in cells.values())),
              "seconds": round(time.time() - t0, 1), "free_gb_after": round(free_gb(a.out), 1)}
    if plugin_esm != PLUGIN or prefix != DEFAULT_PREFIX:
        result["plugin_name"] = plugin_esm
        result["prefix"] = prefix
    root_parent = normalize_parent_formkey(getattr(a, "root_location_parent", ""))
    if root_parent.lower() != DEFAULT_ROOT_LOCATION_PARENT.lower():
        result["root_location_parent"] = root_parent
    ib1_switches = {
        "fo4_loot": bool(getattr(a, "fo4_loot", False)),
        "usable_beds_benches": bool(getattr(a, "usable_beds_benches", False)),
        "interactive_fidelity": bool(getattr(a, "interactive_fidelity", False)),
    }
    if any(ib1_switches.values()):
        result["start_path_switches"] = ib1_switches
    save(os.path.join(a.out, MARKER), result)
    with open(os.path.join(a.out, "README.txt"), "w", encoding="utf-8") as f:
        f.write(f"Interior batch {a.batch} (scripts/terrain/interior_batch.py build; docs/terrain/interior-batches.md).\n"
                f"{'PASS' if error is None else 'FAIL: ' + error}. NOT installed, NOT queued. The port to install is port\\ "
                f"({plugin_esm} + archives); plugin\\ is PluginSpike's output before the door patch.\n")
        if install["files"]:
            f.write("Files to install into Starfield\\Data, all of them (a texture archive beyond the first is named after "
                    "the companion plugin next to it, which must be active for the game to load it: unverified in game, "
                    "docs/terrain/interior-batches.md PC tests):\n" + "".join(f"  port\\{n}\n" for n in install["files"])
                    + f"Plugins.txt order (the companions right after {plugin_esm}):\n"
                    + "".join(f"  *{n}\n" for n in install["plugins_txt"]))
    print(json.dumps({k: result[k] for k in ("batch", "pass", "error", "totals", "seconds", "free_gb_after")}, indent=1))
    return 0 if error is None else 1


def git_head():
    try:
        return subprocess.run(["git", "-C", ROOT, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    except OSError:
        return None


# ------------------------------------------------------------------------------------------------------------- doors
def doors(plan, census, n, prefix=DEFAULT_PREFIX):
    """The door-round selection of batch n: door_rounds.py stage --only, and the doors it covers."""
    edid_prefix = pipeline.editor_id_prefix(prefix)
    rows = {r["editor_id"]: r for r in census["cells"]}
    batch = plan["batches"][n - 1]
    cells, only = [], []
    for c in batch["cells"]:
        r = rows.get(c["editor_id"], {})
        ins = r.get("load_doors_in", [])
        cw = [d for d in ins if d.get("from") == "Commonwealth"]
        other_worlds = sorted({d["from"] for d in ins if d.get("from") in census.get("worlds", {}).values()} - {"Commonwealth"})
        interiors = sorted({d["from"] for d in ins if d.get("from") and d["from"] not in census.get("worlds", {}).values()})
        cells.append({"cell": c["editor_id"], "coc": f"{edid_prefix}_{c['editor_id']}", "commonwealth_doors": [d["door"] for d in cw],
                      "other_worldspace_doors": other_worlds, "interior_doors_from": interiors})
        if cw:
            only.append(f"{edid_prefix}_{c['editor_id']}")
    return {"batch": n, "name": batch["name"], "only": ",".join(only), "cells": cells,
            "commonwealth_door_count": sum(len(c["commonwealth_doors"]) for c in cells),
            "needs": ("this batch's port installed together with a core build whose doors cluster was made against it "
                      "(make_cluster.py doors --port <this batch's port>, make_core64c.py stage --cluster, then "
                      "vmad_patch.py port): the installed core v6c/v6e only wires the 16 base cells' doors"),
            "then": ["python scripts/bridge/door_rounds.py order --plugins-txt <Plugins.txt>",
                     "python scripts/bridge/door_rounds.py stage --core <that core build> --port <this batch's port> "
                     f"--core-index HH --port-index HH --out <NEW folder> --only {','.join(only) or '<none>'}",
                     "python scripts/game/testqueue.py plan-terrain --staging <port> --exp-dir <out> --out <queue> --bridge <bridge staging>",
                     "python scripts/game/testqueue.py run --queue <queue> --max-attempts 1",
                     "python scripts/bridge/door_rounds.py judge --queue <queue>"],
            "coc_only": [c["coc"] for c in cells if not c["commonwealth_doors"]]}


# ------------------------------------------------------------------------------------------------------------- prune
RELEASE = "release.json"
REF_EXTS = (".json", ".md", ".txt", ".ps1", ".cmd", ".bat", ".log", ".csv", ".tsv", ".ini")
REF_MAX_BYTES = 5 * 2 ** 20


def references(path, roots):
    """Text files under roots (recursive; small text-like files only) that name path: its absolute path in either slash
    form, or its folder name, case-insensitive. A queue, a recovery receipt or an install record that names a stage
    keeps it."""
    full = os.path.abspath(path)
    needles = {s.lower() for s in (full, full.replace("\\", "/"), full.replace("/", "\\"), os.path.basename(full))}
    hits = []

    def unreadable(e):
        raise ValueError(f"cannot read {e.filename}: {e.strerror}")

    for root in roots:
        if not os.path.isdir(root):
            raise ValueError(f"reference folder {root} is missing")
        for d, _dirs, files in os.walk(root, onerror=unreadable):
            here = os.path.abspath(d).lower()
            if here == full.lower() or here.startswith(full.lower() + os.sep):
                continue                                                # the stage's own files don't count
            for f in files:
                fp = os.path.join(d, f)
                if not f.lower().endswith(REF_EXTS):
                    continue
                try:
                    if os.path.getsize(fp) > REF_MAX_BYTES:
                        continue
                    with open(fp, encoding="utf-8", errors="replace") as h:
                        text = h.read().lower()
                except OSError as e:
                    raise ValueError(f"cannot read {fp}: {e.strerror}")
                if any(n in text for n in needles):
                    hits.append(fp)
    return sorted(hits)


def stage_plugin_name(stage):
    """Plugin filename recorded in <stage>/result.json, defaulting to FO4Port.esm."""
    try:
        raw = load(os.path.join(stage, MARKER)).get("plugin_name")
        if raw:
            return pack_staging.normalize_plugin_name(raw)[0]
    except (OSError, ValueError):
        pass
    return PLUGIN


def dependencies(stage, check_refs, starfield):
    """Raise ValueError when stage is still needed now: its plugin is the installed one, or a text file under check_refs
    names it. A missing or unreadable check refuses too. Returns the stage plugin's sha256 (None without one)."""
    name = os.path.basename(stage)
    if not check_refs:
        raise ValueError("at least one --check-refs folder is required (queues, recovery receipts, install logs)")
    data = os.path.join(starfield, "Data")
    if not os.path.isdir(data):
        raise ValueError(f"{data} is missing, so the installed plugin cannot be checked")
    plugin_esm = stage_plugin_name(stage)
    plugin = os.path.join(stage, "port", plugin_esm)
    digest = sha256(plugin) if os.path.isfile(plugin) else None
    installed = theirs = os.path.join(data, plugin_esm)
    try:
        if digest and os.path.isfile(installed) and sha256(installed) == digest:
            raise ValueError(f"{name}: its {plugin_esm} is the one installed in {installed}")
        # The archives too: a companion plugin is the same 42 bytes in every stage, so only its archive (and the
        # port's own two) can say whose textures the game has. Same size first, so a different archive costs no hash.
        for rel in superseded_files(stage):
            if rel.endswith(".esm"):
                continue
            mine, theirs = os.path.join(stage, *rel.split("/")), os.path.join(data, rel.split("/")[-1])
            if os.path.isfile(theirs) and os.path.getsize(theirs) == os.path.getsize(mine) and sha256(theirs) == sha256(mine):
                raise ValueError(f"{name}: its {rel.split('/')[-1]} is the one installed in {theirs}")
    except OSError as e:
        raise ValueError(f"cannot read {e.filename or theirs}: {e.strerror}")
    hits = references(stage, check_refs)
    if hits:
        raise ValueError(f"{name}: still named by " + ", ".join(hits[:5]) + (f" and {len(hits) - 5} more" if len(hits) > 5 else ""))
    return digest


# The only files a release may delete without an archive copy: the stage's port plugin and archives, and the texture
# companions (FO4PortTexturesN.esm and its archive), which the successor carries forward (its own copies are checked,
# byte for byte, against its pins at release and again at prune).
SUPERSEDED = ("port/" + PLUGIN, "port/FO4Port - Main.ba2", "port/FO4Port - Textures.ba2")


def is_superseded(rel, plugin=PLUGIN):
    """True for a stage file (relative, forward slashes) the successor carries: SUPERSEDED or a texture companion."""
    return pack_staging.is_superseded(rel, plugin=plugin)


def superseded_files(stage, plugin=""):
    """The superseded files a stage has, sorted: the port's plugin and archives, then each companion plugin and archive."""
    return pack_staging.superseded_files(stage, plugin=plugin or stage_plugin_name(stage))


def tree(stage):
    """{relative path: [bytes, sha256]} of every file under stage except release.json: a deletion covers exactly this."""
    out = {}

    def unreadable(e):
        raise ValueError(f"cannot read {e.filename}: {e.strerror}")

    for d, _dirs, files in os.walk(stage, onerror=unreadable):
        for f in files:
            fp = os.path.join(d, f)
            rel = os.path.relpath(fp, stage).replace("\\", "/")
            if rel == RELEASE:
                continue
            out[rel] = [os.path.getsize(fp), sha256(fp)]
    return dict(sorted(out.items()))


def successor_check(stage, successor):
    """Raise ValueError unless successor is a passed later build chained from stage (--prev stage, compare_prev pass)
    whose port is still on disk as built: its plugin and each packed archive and texture companion match the sha256s
    pinned when it was built (a build without archive sha256s cannot stand in; a successor that needed fewer texture
    parts than the stage lacks the stage's last companion and cannot stand in either).
    Then every id and record of stage survives in a checked copy, so stage's own plugin and archives may go."""
    name = os.path.basename(stage)
    try:
        nxt = load(os.path.join(successor, MARKER))
    except (OSError, ValueError):
        raise ValueError(f"successor {successor}: no result.json")
    steps = nxt.get("steps") or {}
    cp = steps.get("compare_prev") or {}
    if nxt.get("pass") is not True:
        raise ValueError(f"successor {os.path.basename(successor)} did not pass")
    if os.path.abspath(cp.get("prev") or "").lower() != os.path.abspath(stage).lower() or cp.get("pass") is not True:
        raise ValueError(f"successor {os.path.basename(successor)} was not built with --prev {name} and a passing compare")
    plugin_esm = stage_plugin_name(stage)
    if stage_plugin_name(successor) != plugin_esm:
        raise ValueError(f"successor {os.path.basename(successor)} builds {stage_plugin_name(successor)}, not {plugin_esm}")
    plugin = os.path.join(successor, "port", plugin_esm)
    want = (nxt.get("pins") or {}).get("plugin")
    if not want or not os.path.isfile(plugin) or sha256(plugin) != want:
        raise ValueError(f"successor {os.path.basename(successor)}: its {plugin_esm} is missing or not the one it built")
    packed = (steps.get("pack") or {}).get("sha256") or {}
    for f in superseded_files(stage, plugin=plugin_esm):
        if f == "port/" + plugin_esm:
            continue                                                    # checked above against pins.plugin
        got = os.path.join(successor, *f.split("/"))
        want = packed.get(f.split("/")[-1])
        if not want:
            raise ValueError(f"successor {os.path.basename(successor)}: no build-time sha256 for {f}")
        if not os.path.isfile(got) or sha256(got) != want:
            raise ValueError(f"successor {os.path.basename(successor)}: {f} is missing or not the one it packed")


def archived_check(rec):
    """Raise ValueError unless every file of the released tree is either superseded (is_superseded) or still in its
    archive copy, byte for byte. Nothing else may be deleted, whatever its size."""
    plugin_esm = rec.get("plugin_name") or PLUGIN
    missing = sorted(f for f in set(rec.get("tree", {})) - set(rec.get("archived", {})) if not is_superseded(f, plugin=plugin_esm))
    if missing:
        raise ValueError("not archived: " + ", ".join(missing[:5]))
    for rel, (size, digest) in rec.get("archived", {}).items():
        cp = os.path.join(rec["archive"], rel)
        if not os.path.isfile(cp) or os.path.getsize(cp) != size or sha256(cp) != digest:
            raise ValueError(f"archived copy {cp} is missing or changed")


def release(stage, reason, check_refs, starfield, successor, archive):
    """Mark one interiors_bNN stage as safe to delete. It must have passed (failed builds are evidence and are never
    released here), be superseded by a passed successor built from it whose port is intact (successor_check), and be
    needed by nothing now: its plugin is not the installed one and nothing under check_refs names it (dependencies).
    Every file except its port plugin and archives (SUPERSEDED, which the successor carries forward) is copied to
    archive/<name>/<generation>/ (named by the tree's digest, never overwritten) and verified, whatever its size. release.json records the whole tree's
    sha256s, the archive copies and the checks; prune repeats every check before deleting. Raises ValueError."""
    stage = os.path.abspath(stage)
    name = os.path.basename(stage)
    if not BATCH_DIR.match(name):
        raise ValueError(f"{name}: not an interiors_bNN folder")
    try:
        made = load(os.path.join(stage, MARKER))
    except (OSError, ValueError):
        raise ValueError(f"{name}: no result.json written by build")
    if made.get("name") != name:
        raise ValueError(f"{name}: result.json names {made.get('name')!r}")
    if made.get("pass") is not True:
        raise ValueError(f"{name}: a failed build is evidence; keep it (delete it by hand once archived)")
    if not reason.strip():
        raise ValueError("a reason is required")
    plugin_esm = stage_plugin_name(stage)
    successor_check(stage, successor)
    digest = dependencies(stage, check_refs, starfield)
    files = tree(stage)
    # One generation per distinct tree, never overwritten: a stage released again after a change keeps its earlier
    # generation, and a folder name reused by another campaign lands in its own generation.
    gen = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()[:16]
    dest = os.path.join(os.path.abspath(archive), name, gen)
    if os.path.abspath(dest).lower().startswith(stage.lower() + os.sep):
        raise ValueError("the archive must be outside the stage")
    archived = {}
    for rel, (size, sha) in files.items():
        if is_superseded(rel, plugin=plugin_esm):
            continue
        cp = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(cp), exist_ok=True)
        try:
            # Exclusive publication (a hard link, or open "xb"): never replaces a file another writer put there first.
            deploy_starfield.copy_new_artifact(os.path.join(stage, rel), cp, expected_sha256=sha)
        except FileExistsError:
            pass                                                        # verified below like any existing copy
        except OSError as e:
            raise ValueError(f"cannot archive {rel}: {e}")
        if not os.path.isfile(cp) or os.path.getsize(cp) != size or sha256(cp) != sha:
            raise ValueError(f"{cp} already exists with other bytes; refusing to overwrite archived evidence")
        archived[rel] = [size, sha]
    rec = {"name": name, "released_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "reason": reason,
           "plugin_sha256": digest, "starfield": os.path.abspath(starfield),
           "checked_refs": [os.path.abspath(r) for r in check_refs], "successor": os.path.abspath(successor),
           "archive": dest, "archived": archived, "tree": files}
    if plugin_esm != PLUGIN:
        rec["plugin_name"] = plugin_esm
    archived_check(rec)
    receipt = os.path.join(dest, RELEASE)
    if not os.path.exists(receipt):                                     # the generation's own copy of its first receipt
        save(receipt, rec)
    save(os.path.join(stage, RELEASE), rec)
    return rec


def released(stage):
    """Why stage may not be deleted, or None when its release still holds. Every release check runs again here, right
    before deleting: the tree is byte-for-byte what was released (a log added later, or any change, keeps the stage),
    the archive copies are intact, the successor still passes, and nothing installed or under the recorded reference
    folders needs it. A missing or unreadable check keeps the stage."""
    try:
        rec = load(os.path.join(stage, RELEASE))
    except (OSError, ValueError):
        return "not released (run release first)"
    if rec.get("name") != os.path.basename(stage):
        return "release.json names another folder"
    try:
        if tree(stage) != rec.get("tree"):
            return "stage changed since its release"
        archived_check(rec)
        successor_check(os.path.abspath(stage), rec.get("successor") or "")
        dependencies(os.path.abspath(stage), rec.get("checked_refs") or [], rec.get("starfield") or "")
    except (OSError, ValueError, KeyError, TypeError) as e:
        return f"no longer releasable: {e}"
    return None


def prune(root, keep, delete):
    """The interiors_bNN folders this tool made, oldest first. The newest keep are kept; of the rest, --delete removes
    only those released (release.json, see release()); the others are listed with the reason they stay."""
    found = []
    for n in sorted(os.listdir(root)):
        m = BATCH_DIR.match(n)
        p = os.path.join(root, n)
        if m and os.path.isdir(p) and os.path.isfile(os.path.join(p, MARKER)):
            try:
                made = load(os.path.join(p, MARKER))
            except (OSError, ValueError):
                continue
            if made.get("name") == n:
                found.append((int(m.group(1)), p))
    found.sort()
    older = found[:-keep] if keep > 0 else found
    drop = []
    for _n, p in older:
        why = released(p)
        if why:
            print(f"keep {p} ({why})")
            continue
        drop.append(p)
        print(("delete " if delete else "would delete ") + p)
        if delete:
            shutil.rmtree(p)
    for _n, p in found[len(older):]:
        print("keep " + p + " (newest)")
    return drop


# -------------------------------------------------------------------------------------------------------- adopt-core
def adopt_core(stage, core_dir="", out_dir=""):
    """Record `pins.core_plugin` SHA-256 from the core verified by `<stage>/port/doors_check.json` so
    `deploy_starfield.py install --batch` accepts the stage without `--other-core` when the installed core matches.
    When `out_dir` is given, writes a new adopted stage folder (hard-linking `port/` files) without modifying `stage`."""
    stage = os.path.abspath(stage)
    if out_dir:
        out_dir = os.path.abspath(out_dir)
        pipeline.refuse_unsafe_output_dir(out_dir, "--out")
        if os.path.exists(out_dir):
            raise ValueError(f"--out {out_dir} already exists")
    else:
        pipeline.refuse_unsafe_output_dir(stage, "--stage")

    marker_path = os.path.join(stage, MARKER)
    if not os.path.isfile(marker_path):
        raise ValueError(f"{stage}: missing {MARKER}")
    res = load(marker_path)
    if res.get("pass") is not True:
        raise ValueError(f"{stage}: stage did not pass (pass={res.get('pass')!r})")

    plugin_esm = stage_plugin_name(stage)
    port_dir = os.path.join(stage, "port")
    plugin_path = os.path.join(port_dir, plugin_esm)
    want_plugin = (res.get("pins") or {}).get("plugin")
    if not want_plugin or not os.path.isfile(plugin_path) or sha256(plugin_path) != want_plugin:
        raise ValueError(f"{stage}: port\\{plugin_esm} missing or does not match pins.plugin")

    dc_path = os.path.join(port_dir, "doors_check.json")
    if not os.path.isfile(dc_path):
        raise ValueError(f"{stage}: missing port\\doors_check.json")
    dc = load(dc_path)
    checks = dc.get("checks") or []
    if dc.get("pass") is not True or not checks or not all(isinstance(c, list) and len(c) >= 2 and c[1] is True for c in checks):
        raise ValueError(f"{dc_path}: doors_check did not pass all checks")
    if dc.get("plugin") and dc.get("plugin") != plugin_esm:
        raise ValueError(f"{dc_path}: doors_check plugin {dc.get('plugin')!r} != {plugin_esm!r}")

    checked_core = dc.get("core") or ""
    chosen_core = os.path.abspath(core_dir or checked_core)
    if not chosen_core or not os.path.isdir(chosen_core):
        raise ValueError(f"verified core folder not found: {chosen_core!r}")
    chosen_esm = os.path.join(chosen_core, CORE_PLUGIN)
    if not os.path.isfile(chosen_esm):
        raise ValueError(f"missing {CORE_PLUGIN} in {chosen_core}")
    core_sha = sha256(chosen_esm)

    if core_dir and checked_core and os.path.abspath(core_dir).lower() != os.path.abspath(checked_core).lower():
        checked_esm = os.path.join(checked_core, CORE_PLUGIN)
        if not os.path.isfile(checked_esm) or sha256(checked_esm) != core_sha:
            raise ValueError(
                f"--core {chosen_core} does not match the core verified in doors_check.json ({checked_core})"
            )

    existing_pin = (res.get("pins") or {}).get("core_plugin")
    if existing_pin and existing_pin.lower() != core_sha.lower():
        raise ValueError(
            f"{stage}: pins.core_plugin already set to {existing_pin[:12]}, which differs from {core_sha[:12]}"
        )

    updated = json.loads(json.dumps(res))
    updated.setdefault("pins", {})["core_plugin"] = core_sha
    prev_core = updated.get("core")
    updated["core"] = chosen_core
    updated.setdefault("steps", {})["adopt_core"] = {
        "core": chosen_core,
        "core_plugin": core_sha,
        "doors_check": os.path.abspath(dc_path),
        "checks": len(checks),
        "previous_core": prev_core,
        "previous_core_plugin": existing_pin,
    }

    target_dir = out_dir or stage
    copies = 0
    if out_dir:
        os.makedirs(os.path.join(out_dir, "port"), exist_ok=True)
        for name in sorted(os.listdir(port_dir)):
            s_file = os.path.join(port_dir, name)
            if not os.path.isfile(s_file):
                continue
            d_file = os.path.join(out_dir, "port", name)
            try:
                os.link(s_file, d_file)
            except OSError:
                shutil.copyfile(s_file, d_file)
                copies += 1
        if os.path.isfile(os.path.join(stage, "README.txt")):
            shutil.copyfile(os.path.join(stage, "README.txt"), os.path.join(out_dir, "README.txt"))
        updated["name"] = os.path.basename(out_dir)
        updated["steps"]["adopt_core"]["source_stage"] = stage
        updated["steps"]["adopt_core"]["copied_files"] = copies

    save(os.path.join(target_dir, MARKER), updated)
    return {
        "stage": target_dir,
        "plugin": plugin_esm,
        "core": chosen_core,
        "core_plugin": core_sha,
        "checks": len(checks),
        "copied_files": copies,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    for k in ("plan", "base", "base-exports", "core", "work", "out", "fo4-data", "starfield", "content-resources", "texconv",
              "collision-template", "fo4export", "pluginspike"):
        b.add_argument("--" + k, required=True)
    b.add_argument("--batch", type=int, required=True)
    b.add_argument("--spec-mask-roughness", action="store_true")
    b.add_argument("--promote-arg", action="append", default=[])
    b.add_argument("--convert-arg", action="append", default=[])
    b.add_argument("--prev", default="")
    b.add_argument("--installed-port", "--compare-installed", dest="installed_port", default="",
                   help="installed port folder (or stage) whose formids.json and records must have zero IDs moved")
    b.add_argument("--dry-run", action="store_true",
                   help="verify --prev, --base, --installed-port, source pins, and FormID reconciliation without building")
    b.add_argument("--dlc-data", action="append", default=[],
                   help="a DLC's Data folder (repeatable): its plugin for that batch's cells, its DLC*.ba2 for the models")
    b.add_argument("--dlc-plugins", default="",
                   help="comma-separated DLC plugin stems in load order (DLCUltraHighResolution is always skipped)")
    b.add_argument("--min-free-gb", type=float, default=40.0)
    b.add_argument("--no-pack", action="store_true")
    b.add_argument("--jobs", type=int, default=2)
    b.add_argument("--allow-source-change", action="store_true",
                   help="build over a --prev or --base made from other game files (other Fallout4.esm, DLC or BA2 pins)")
    b.add_argument("--pack-ratio", type=float, default=None,
                   help="plan the texture parts by this packed/loose ratio (0 < r) instead of the --prev's measured one; "
                        "a smaller ratio widens the loose-byte cap, 1.0 plans by loose bytes")
    b.add_argument("--census", default="",
                   help="interior_census.py's census: which plugins hold each cell, for a plan written before its rows "
                        "carried `plugins` (docs/terrain/data/interior-census.json)")
    b.add_argument("--animated-doors", action="store_true",
                   help="off by default: rigged load doors that open before the trip (docs/spikes/load-door-animations.md)")
    b.add_argument("--animated-pex", default="", help="with --animated-doors: the compiled FO4SF_AnimatedLoadDoor.pex to pack")
    b.add_argument("--door-flags", action="store_true", help="with --animated-doors: copy FO4's door flags (load_door_anim flags)")
    b.add_argument("--doorsounds", default="", help="with --animated-doors: SfInspect doorsounds TSV (load_door_anim sounds)")
    b.add_argument("--plugin-name", default=PLUGIN, help="target plugin file or stem (default: FO4Port.esm)")
    b.add_argument("--prefix", default=DEFAULT_PREFIX, help="asset/EditorID prefix slug (default: fo4port)")
    b.add_argument("--root-location-parent", default=DEFAULT_ROOT_LOCATION_PARENT,
                   help="parent LCTN FormKey for <Prefix>_InteriorsLocation (default: Starfield.esm:01B736)")
    b.add_argument("--fo4-loot", action="store_true",
                   help="off by default (IB1): populate interior containers from FO4 CNTO/LVLI where converted items exist, logging fallbacks")
    b.add_argument("--usable-beds-benches", action="store_true",
                   help="off by default (IB1): promote FO4 beds and crafting workbenches alongside chairs")
    b.add_argument("--interactive-fidelity", action="store_true",
                   help="off by default (IB1): pass --interactive-fidelity (XLOC, XESP, XLKR, XAPR) to PluginSpike")
    b.add_argument("--allow-new-doors", action="store_true",
                   help="forward --allow-new-doors to vmad_patch.py port when --core has newly promoted doors beyond --base")
    b.add_argument("--interior-navmesh", action="store_true",
                   help="off by default: convert FO4 interior NAVM + NAVI/NVMI records into the built port plugin")
    ac = sub.add_parser("adopt-core")
    ac.add_argument("--stage", required=True, help="stage directory with passed result.json and port/doors_check.json")
    ac.add_argument("--core", default="", help="optional core directory (defaults to port/doors_check.json 'core')")
    ac.add_argument("--out", default="", help="optional new stage directory (leaves --stage untouched)")
    import interior_dlc
    bd = sub.add_parser("build-dlc")
    interior_dlc.add_cli_arguments(bd)
    import interior_start_census
    sc = sub.add_parser("start-census", help="IB1 per-cell census (non-credit loot, usable furniture, XLOC, XESP, XLKR)")
    sc_grp = sc.add_mutually_exclusive_group(required=True)
    sc_grp.add_argument("--plugin", default="", help="path to built FO4Port.esm")
    sc_grp.add_argument("--stage", default="", help="interior batch stage directory")
    sc.add_argument("--plugin-name", default=PLUGIN)
    sc.add_argument("--cells", action="append", default=[])
    sc.add_argument("--start-path-only", action="store_true")
    sc.add_argument("--out", default="")
    c = sub.add_parser("compare")
    c.add_argument("--old", required=True)
    c.add_argument("--new", required=True)
    c.add_argument("--json", default="")
    c.add_argument("--plugin-name", default=PLUGIN)
    d = sub.add_parser("doors")
    d.add_argument("--plan", required=True)
    d.add_argument("--census", required=True)
    d.add_argument("--batch", type=int, required=True)
    d.add_argument("--out", required=True)
    d.add_argument("--prefix", default=DEFAULT_PREFIX)
    p = sub.add_parser("prune")
    p.add_argument("--staging-root", required=True)
    p.add_argument("--keep", type=int, default=2)
    p.add_argument("--delete", action="store_true")
    r = sub.add_parser("release")
    r.add_argument("--dir", required=True)
    r.add_argument("--reason", required=True)
    r.add_argument("--check-refs", action="append", default=[], help="a folder to scan for names of the stage (repeatable)")
    r.add_argument("--starfield", required=True)
    r.add_argument("--successor", required=True, help="the passed later stage built with --prev this stage")
    r.add_argument("--archive", required=True, help="where the stage's evidence files are copied and verified")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        return build(a)
    if a.cmd == "build-dlc":
        return interior_dlc.run_from_namespace(a)
    if a.cmd == "start-census":
        try:
            return interior_start_census.run_from_namespace(a)
        except (OSError, ValueError) as e:
            print("refused: " + str(e), file=sys.stderr)
            return 1
    if a.cmd == "adopt-core":
        try:
            summary = adopt_core(a.stage, core_dir=a.core, out_dir=a.out)
            print(json.dumps(summary, indent=1))
            return 0
        except ValueError as e:
            print("refused: " + str(e), file=sys.stderr)
            return 1
    if a.cmd == "compare":
        r = compare(a.old, a.new, plugin=a.plugin_name)
        if a.json:
            save(a.json, r)
        print(json.dumps({k: r[k] for k in ("pass", "problems", "ids", "records", "hedr")}, indent=1))
        print(f"cells added: {len(r['cells_added'])}, removed: {r['cells_removed']}")
        return 0 if r["pass"] else 1
    if a.cmd == "doors":
        save(a.out, doors(load(a.plan), load(a.census), a.batch, prefix=a.prefix))
        return 0
    if a.cmd == "release":
        try:
            rec = release(a.dir, a.reason, a.check_refs, a.starfield, a.successor, a.archive)
            print(json.dumps({k: v for k, v in rec.items() if k not in ("tree", "archived")} | {"files": len(rec["tree"]), "archived": len(rec["archived"])}, indent=1))
        except ValueError as e:
            print("refused: " + str(e))
            return 1
        return 0
    if a.keep < 1:
        sys.exit("--keep must be at least 1 (the latest batch is never pruned)")
    prune(a.staging_root, a.keep, a.delete)
    return 0


if __name__ == "__main__":
    sys.exit(main())
