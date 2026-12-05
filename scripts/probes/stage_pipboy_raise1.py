"""stage_pipboy_raise1.py: Fallout 4's Pip-Boy raise, hold and lower as three clips of our own, played by our own IDLE
records (port test raise 1, owner decisions D-PIP-22 and D-PIP-25, 5 Dec 2026).

Probe P2 (27 Nov, PASS in game) played Fallout 4's pipboyUp + pipboyIdle + pipboyDown, converted with the Pip-Boy mode
of fo4sf.fp_retarget, by overriding Starfield's own idleexaminewatch.af through a record-less plugin. This stager keeps
P2's conversion (stage_fp_p2's PipboyMode settings, eases and joins) and moves the clips to a folder of our own,
named by three IDLE records of our own that copy Starfield's IDLE 000C154F idleexaminewatch field for field (only EDID
and GNAM differ). The plugin FO4SFPipboyMenu's existing arm keys play them (ArmRaiseIdle / ArmLowerIdle; no DLL change).

    python scripts/probes/stage_pipboy_raise1.py build  [--variant A|B|all]
    python scripts/probes/stage_pipboy_raise1.py verify [--variant A|B|all]

Clips (CLIPS; `actors\\human\\_1stperson\\animations\\fo4sf\\pipboy\\`):
  FO4SF_PipboyUp    pipboyUp 0-26 + pipboyIdle 1-118 + pipboyDown 0-20 = 166 f (P2a's sequence): the raise, the hold the
                    screen's pause freezes (PB-HOLD-1), and Fallout 4's own lower at the end in case no lower is sent.
                    Event pipboyOpened at frame 26 (Fallout 4: the exit event of its pipboyUp state, at the clip's end).
  FO4SF_PipboyIdle  pipboyIdle 0-1200 = 1201 f (Fallout 4's whole 40 s hold loop), eased in and out: the hold alone.
  FO4SF_PipboyDown  pipboyDown 0-20 = 21 f, eased out to the rest pose. Event pipboyClosed at frame 11 (Fallout 4: the
                    exit of PipboyRoot on pipboyDown's ReevaluateGraphState trigger 0.3 s before its end).
Variants: A = P2's hold distance (0.235 m, Starfield's examine-watch distance, proven 27 Nov); B = Fallout 4's own
(the wrist target at Fallout 4's own camera-to-hand distance, measured from pipboyIdle; s = 1 / k_arm) with Fallout
4's own shoulders (PipboyMode.fo4_shoulders: each clavicle translated so the shoulder sits where Fallout 4's stretched
collarbone puts it; from Starfield's own shoulders the arm cannot reach 0.50 m and locks straight along the view).

build writes under D:\\FO4SF-Owner-Tests\\pipboy-raise1-20261205 (private: converted game data never goes into Git):
  clips\\<V>\\Data\\meshes\\...\\fo4sf_pipboy*.af/.afx, clips\\<V>\\report.json
  stage\\<V>\\FO4SFPipboyArm.esm (the same bytes for A and B), stage\\<V>\\FO4SFPipboyArm - Main.ba2
It never installs anything and never writes into the game folder or the repository.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
for _p in (str(REPO / "src"), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fo4sf.planet import esm  # noqa: E402

OUT_ROOT = Path(r"D:\FO4SF-Owner-Tests\pipboy-raise1-20261205")
PLUGIN = "FO4SFPipboyArm.esm"
MAIN_BA2 = "FO4SFPipboyArm - Main.ba2"
OWN_FOLDER = "actors\\human\\_1stperson\\animations\\fo4sf\\pipboy"
TEMPLATE_IDLE = 0x000C154F                 # Starfield.esm IDLE idleexaminewatch (the DLL's kIdleExamineWatchFormId)
TEMPLATE_EVENT = "DynamicIdle"
ALLOWED_EVENTS = ("pipboyOpened", "pipboyClosed")   # graph events the DLL's ArmAnimGraphSink listens for
FPS = 30.0

# Fallout 4's timings (BUILD.md, "What Fallout 4 does"): pipboyUp is 27 frames (0.8667 s) and its state's exit event
# pipboyOpened fires on its _next at the clip's end; PipboyRoot's exit event pipboyClosed fires when pipboyDown's
# ReevaluateGraphState trigger (0.3 s before its 0.6667 s end) takes the graph out of the Pip-Boy behaviour.
FO4_OPENED_FRAME = 26
FO4_CLOSED_FRAME = 11
FO4_OPENED_MS = round(FO4_OPENED_FRAME / FPS * 1000)        # 867
FO4_CLOSED_MS = round(FO4_CLOSED_FRAME / FPS * 1000)        # 367
# INI values: Fallout 4's moment plus at most one frame, so that the clip's own event (Fallout 4's trigger), when the
# graph delivers it, opens the screen / frees the key first and the log line names it; the timer is the backstop.
ARM_RAISE_MS = 900
ARM_LOWER_MS = 400
ARM_KEYS = ("Arm", "ArmRaiseIdle", "ArmRaiseMs", "ArmLowerIdle", "ArmLowerEvent", "ArmLowerMs", "ArmRetryMs")
MAX_ARM_MS = 6000                           # the DLL's kMaxArmMs
ARM_NAME_RE = re.compile(r"^[A-Za-z0-9_]{1,96}$")   # the DLL's ArmName
INI_SECTION = "FO4SFPipboyMenu"

HOLD_A_M = 0.235                            # P2's hold distance (stage_fp_p2.HOLD_DISTANCE_M)


class RaiseError(ValueError):
    pass


@dataclass(frozen=True)
class ClipSpec:
    key: str
    edid: str
    stem: str                       # archive file stem (lower case, as vanilla stores its clips)
    tag: str                        # .afx tag and filename stem (CamelCase, as vanilla's IdleExamineWatch)
    plan: Tuple[Tuple[str, int, int], ...]   # (Fallout 4 clip, first frame, last frame), inclusive
    ease_in: int
    ease_out: int
    join_blend: int                 # frames eased into pipboyDown when it follows another piece
    events: Tuple[Tuple[int, str], ...]
    local_id: int


UP = ClipSpec("up", "FO4SF_PipboyUp", "fo4sf_pipboyup", "FO4SF_PipboyUp",
              (("pipboyUp", 0, 26), ("pipboyIdle", 1, 118), ("pipboyDown", 0, 20)), 6, 8, 6,
              ((FO4_OPENED_FRAME, "pipboyOpened"),), 0x800)
IDLE = ClipSpec("idle", "FO4SF_PipboyIdle", "fo4sf_pipboyidle", "FO4SF_PipboyIdle",
                (("pipboyIdle", 0, 1200),), 6, 8, 0, (), 0x801)
DOWN = ClipSpec("down", "FO4SF_PipboyDown", "fo4sf_pipboydown", "FO4SF_PipboyDown",
                (("pipboyDown", 0, 20),), 0, 8, 0, ((FO4_CLOSED_FRAME, "pipboyClosed"),), 0x802)
CLIPS = (UP, IDLE, DOWN)
VARIANT_NAMES = ("A", "B")


# =============================================================================================== pure helpers (tested)
def gnam_path(stem: str) -> str:
    """The IDLE's GNAM for a clip stem: our own folder, no meshes\\ prefix, lower case (as 000C154F's GNAM)."""
    return f"{OWN_FOLDER}\\{stem.lower()}.af"


def archive_paths(stem: str) -> Tuple[str, str]:
    g = gnam_path(stem)
    return "meshes\\" + g, "meshes\\" + g[:-3] + ".afx"


def check_own_path(gnam: str) -> str:
    """Refuses anything but `<OWN_FOLDER>\\<name>.af` (no sub-folder, no '..', no meshes\\ prefix): never a vanilla
    clip path, so no vanilla file is overridden."""
    low = gnam.replace("/", "\\").lower()
    head, _, name = low.rpartition("\\")
    if head != OWN_FOLDER.lower() or not name.endswith(".af") or not re.fullmatch(r"[a-z0-9_]+\.af", name):
        raise RaiseError(f"not a clip path of our own folder ({OWN_FOLDER}): {gnam}")
    return gnam


def check_arm_name(name: str) -> str:
    if not ARM_NAME_RE.match(name or ""):
        raise RaiseError(f"{name!r} is not an editor id the DLL accepts (1-96 letters, digits, _)")
    return name


def idle_record(template: esm.Record, formid: int, edid: str, gnam: str) -> esm.Record:
    """A copy of the template IDLE (Starfield.esm 000C154F) with only EDID and GNAM replaced: same header flags, form
    version, subrecord order and every other subrecord byte for byte. formid must be this plugin's own (index 01 with
    Starfield.esm as the only master): an id of Starfield.esm would be an override."""
    if template.sig != b"IDLE":
        raise RaiseError(f"template is a {template.sig!r}, not an IDLE")
    ev = template.get(b"ENAM")
    if ev is None or esm.zstring(ev) != TEMPLATE_EVENT or template.get(b"GNAM") is None:
        raise RaiseError("template is not a DynamicIdle that names its clip (ENAM DynamicIdle + GNAM)")
    if formid >> 24 != 1 or (formid & 0xFFFFFF) < 0x800:
        raise RaiseError(f"form id {formid:08X} is not one of this plugin's own (01xxxxxx, local >= 0x800)")
    check_arm_name(edid)
    check_own_path(gnam)
    rec = template.copy(formid)
    subs = []
    for s, d in rec.subs:
        if s == b"EDID":
            d = esm.zbytes(edid)
        elif s == b"GNAM":
            d = esm.zbytes(gnam)
        subs.append((s, d))
    rec.subs = subs
    return rec


def plugin_bytes(template: esm.Record, specs: Sequence[ClipSpec] = CLIPS) -> bytes:
    w = esm.PluginWriter(["Starfield.esm"], author="FO4SF",
                         description="FO4SF Pip-Boy raise port 1: Fallout 4's pipboyUp / pipboyIdle / pipboyDown (test)")
    for s in specs:
        w.add(idle_record(template, w.own(s.local_id), s.edid, gnam_path(s.stem)))
    return w.to_bytes(compress=False)


def _subrecords(data: bytes):
    i, big = 0, None
    while i + 6 <= len(data):
        t = data[i:i + 4]
        n = struct.unpack_from("<H", data, i + 4)[0]
        i += 6
        if t == b"XXXX":
            big = struct.unpack_from("<I", data, i)[0]
            i += n
            continue
        if big is not None:
            n, big = big, None
        yield t, data[i:i + n]
        i += n


def list_plugin(raw: bytes) -> dict:
    """An independent walk of a plugin (the shape of port-test-20261203\\check-tools\\esm_list.py): header flags,
    masters, every group (type, label) and every record (sig, form id, flags, NEW / override, EDID, subrecords)."""
    if len(raw) < 24 or raw[:4] != b"TES4":
        raise RaiseError("not a TES4 plugin")
    hsize = struct.unpack_from("<I", raw, 4)[0]
    hflags = struct.unpack_from("<I", raw, 8)[0]
    masters = [d.rstrip(b"\0").decode("latin1") for s, d in _subrecords(raw[24:24 + hsize]) if s == b"MAST"]
    groups, records = [], []

    def walk(off, end, depth):
        while off < end:
            if off + 24 > end:
                raise RaiseError(f"truncated item at {off}")
            sig = raw[off:off + 4]
            size = struct.unpack_from("<I", raw, off + 4)[0]
            if sig == b"GRUP":
                gtype = struct.unpack_from("<i", raw, off + 12)[0]
                groups.append((gtype, raw[off + 8:off + 12].decode("latin1"), depth))
                if size < 24 or off + size > end:
                    raise RaiseError(f"bad group at {off}")
                walk(off + 24, off + size, depth + 1)
                off += size
                continue
            flags, fid = struct.unpack_from("<II", raw, off + 8)
            data = raw[off + 24:off + 24 + size]
            if flags & esm.COMPRESSED:
                raise RaiseError(f"record {fid:08X} is compressed (ours are written plain)")
            subs = list(_subrecords(data))
            edid = next((d.rstrip(b"\0").decode("latin1") for s, d in subs if s == b"EDID"), "")
            records.append({"sig": sig.decode("latin1"), "formid": fid, "flags": flags, "new": (fid >> 24) >= len(masters),
                            "edid": edid, "subs": [(s.decode("latin1"), d) for s, d in subs], "depth": depth})
            off += 24 + size

    walk(24 + hsize, len(raw), 0)
    return {"header_flags": hflags, "masters": masters, "groups": groups, "records": records}


def check_plugin(raw: bytes, want: Dict[str, str]) -> dict:
    """The plugin must be: master Starfield.esm only, ESM flag, one top group IDLE, and exactly the IDLE records `want`
    ({editor id: GNAM}), each NEW (this plugin's own id), each a DynamicIdle on the first-person root graph naming its
    own clip. Anything else (an override, a CELL, WRLD or REFR as floor probe 2's crashing plugin had, another record
    or group) refuses."""
    info = list_plugin(raw)
    if info["masters"] != ["Starfield.esm"]:
        raise RaiseError(f"masters {info['masters']} (want Starfield.esm only)")
    if not info["header_flags"] & esm.ESM:
        raise RaiseError("the ESM flag is not set")
    tops = [(t, lab) for t, lab, d in info["groups"] if d == 0]
    if tops != [(0, "IDLE")] or len(info["groups"]) != 1:
        raise RaiseError(f"groups {info['groups']} (want one top group IDLE)")
    got = {}
    for r in info["records"]:
        if r["sig"] != "IDLE":
            raise RaiseError(f"{r['sig']} {r['formid']:08X} in the plugin: only IDLE records are allowed")
        if not r["new"]:
            raise RaiseError(f"IDLE {r['formid']:08X} {r['edid']} overrides a master record")
        subs = dict(r["subs"])
        g = esm.zstring(subs.get("GNAM", b""))
        if esm.zstring(subs.get("ENAM", b"")) != TEMPLATE_EVENT:
            raise RaiseError(f"{r['edid']}: event is not {TEMPLATE_EVENT}")
        check_own_path(g)
        if r["edid"] in got:
            raise RaiseError(f"editor id {r['edid']} twice")
        got[r["edid"]] = g
    if got != {k: v for k, v in want.items()}:
        raise RaiseError(f"records {got} (want {want})")
    return {"masters": info["masters"], "esm_flag": bool(info["header_flags"] & esm.ESM),
            "groups": tops, "records": [{"sig": r["sig"], "formid": f"{r['formid']:08X}", "new": r["new"],
                                         "edid": r["edid"], "flags": r["flags"]} for r in info["records"]]}


def afx_bytes(tag: str, filename: str, frame_count: int, events: Sequence[Tuple[int, str]], template: bytes) -> bytes:
    """The vanilla idleexaminewatch.afx shape (is_state, tag, filename, then the template's own other elements such as
    its 'Animation Driven' flag, kept verbatim) with our tag and filename and the given graph events. Only the events
    the DLL listens for are allowed: Fallout 4's SoundPlay.* annotations name Fallout 4's sound system and are not
    written (sound route F18)."""
    import stage_ra2_handy as ra2   # the vanilla .afx writer (byte-exact on every vanilla Mini Bot sidecar, tested)
    for f, name in events:
        if name not in ALLOWED_EVENTS:
            raise RaiseError(f"event {name!r} is not one the DLL's sink listens for ({ALLOWED_EVENTS})")
        if not 0 <= f < frame_count:
            raise RaiseError(f"event {name} at frame {f} lies outside a {frame_count}-frame clip")
    tmpl = re.search(rb"<is_state>(\d)</is_state>", template)
    is_state = int(tmpl.group(1)) if tmpl else 1
    return ra2.afx_vanilla(tag, filename, is_state, [(f, n, "") for f, n in events], (), template, frame_count=frame_count)


def plan_frames(plan) -> int:
    return sum(last - first + 1 for _clip, first, last in plan)


def variant_scale(variant: str, fo4_hold_raw_m: float, k_arm: float) -> float:
    """PipboyMode.hold_scale (s at sigma = 1; the wrist target is camera + s k_arm (FO4 hand - FO4 camera)).
    A: Starfield's 0.235 m (P2). B: Fallout 4's own camera-to-hand distance, s = 1 / k_arm."""
    if fo4_hold_raw_m <= 0 or k_arm <= 0:
        raise RaiseError("distances must be positive")
    if variant == "A":
        return HOLD_A_M / (k_arm * fo4_hold_raw_m)
    if variant == "B":
        return 1.0 / k_arm
    raise RaiseError(f"unknown variant {variant!r}")


# ---- the INI: only the arm keys change
def _ini_lines(raw: bytes) -> List[bytes]:
    return raw.split(b"\n")


def _key_of(line: bytes):
    s = line.rstrip(b"\r")
    if not s or s.startswith((b";", b"#", b"[")) or b"=" not in s:
        return None
    return s.split(b"=", 1)[0].strip().decode("latin1")


def ini_values(raw: bytes) -> Dict[str, str]:
    out = {}
    for line in _ini_lines(raw):
        k = _key_of(line)
        if k is not None:
            out[k] = line.rstrip(b"\r").split(b"=", 1)[1].decode("latin1")
    return out


def ini_diff(a: bytes, b: bytes) -> List[str]:
    """Keys whose value differs (or that only one side has), sorted; comment and section lines compared too."""
    va, vb = ini_values(a), ini_values(b)
    keys = sorted(k for k in set(va) | set(vb) if va.get(k) != vb.get(k))
    other_a = [l for l in _ini_lines(a) if _key_of(l) is None]
    other_b = [l for l in _ini_lines(b) if _key_of(l) is None]
    if other_a != other_b:
        keys.append("<non-key lines>")
    return keys


def arm_ini(installed: bytes, changes: Dict[str, str]) -> bytes:
    """The installed INI with only the arm keys in `changes` given new values; every other byte stays (line endings
    included). Refuses a non-arm key, a key that is not there exactly once, a time over the DLL's 6000 ms, an idle name
    the DLL refuses, or both lowers set."""
    bad = [k for k in changes if k not in ARM_KEYS]
    if bad:
        raise RaiseError(f"not arm keys: {bad}")
    lines = _ini_lines(installed)
    seen = {k: 0 for k in changes}
    out = []
    for line in lines:
        k = _key_of(line)
        if k in changes:
            seen[k] += 1
            cr = b"\r" if line.endswith(b"\r") else b""
            line = f"{k}={changes[k]}".encode("latin1") + cr
        out.append(line)
    wrong = {k: n for k, n in seen.items() if n != 1}
    if wrong:
        raise RaiseError(f"keys not found exactly once: {wrong}")
    new = b"\n".join(out)
    v = ini_values(new)
    for k in ("ArmRaiseMs", "ArmLowerMs", "ArmRetryMs"):
        if not v.get(k, "0").isdigit() or int(v[k]) > MAX_ARM_MS:
            raise RaiseError(f"{k}={v.get(k)} (0 to {MAX_ARM_MS})")
    check_arm_name(v.get("ArmRaiseIdle", ""))
    for k in ("ArmLowerIdle", "ArmLowerEvent"):
        if v.get(k):
            check_arm_name(v[k])
    if v.get("ArmLowerIdle") and v.get("ArmLowerEvent"):
        raise RaiseError("ArmLowerIdle and ArmLowerEvent both set (the DLL takes at most one)")
    if ini_diff(installed, new) != sorted(k for k in changes if ini_values(installed).get(k) != changes[k]):
        raise RaiseError("more than the arm keys changed")
    return new


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest().upper()


# =============================================================================================== build (game data)
def _sequence(spec: ClipSpec, clips, fpr):
    pieces = [clips[c].frames[a:b + 1] for c, a, b in spec.plan]
    frames = pieces[0]
    for (c, _a, _b), piece in zip(spec.plan[1:], pieces[1:]):
        frames = fpr.join(frames, piece, blend=spec.join_blend if c == "pipboyDown" else 0)
    if len(frames) != plan_frames(spec.plan):
        raise RaiseError(f"{spec.key}: {len(frames)} frames for a plan of {plan_frames(spec.plan)}")
    return frames


def build(variant: str, starfield_dir=None, fo4_data=None, dll=None) -> dict:
    import stage_fp_p1 as st
    import stage_fp_p2 as p2
    import stage_ra2_handy as ra2
    from fo4sf import actor_anim as aa
    from fo4sf import fp_retarget as fpr
    from fo4sf import human_retarget as hrt
    from fo4sf.ba2 import Ba2

    if variant not in VARIANT_NAMES:
        raise RaiseError(f"unknown variant {variant}")
    starfield_dir = Path(starfield_dir or st.STARFIELD_DIR)
    fo4_data = Path(fo4_data or st.FO4_DATA)
    ra2.check_starfield_not_running()
    clips_dir = ra2.check_out_dir(OUT_ROOT / "clips" / variant)
    stage_dir = ra2.check_out_dir(OUT_ROOT / "stage" / variant)
    data = clips_dir / "Data"
    work = OUT_ROOT / "work"
    for d in (data, work, stage_dir):
        d.mkdir(parents=True, exist_ok=True)
    cal = aa.Calumi(dll)
    sfa = Ba2(str(starfield_dir / "Data" / "Starfield - Animations.ba2"))
    fo4a = Ba2(str(fo4_data / "Fallout4 - Animations.ba2"))

    # ---- inputs (stage_fp_p1.build's, with its vanilla hashes)
    rig_path = work / "sf_1p_skeleton.rig"
    rig_path.write_bytes(st._read_checked(sfa, st.SF_RIG))
    v_af, v_afx = st._read_checked(sfa, st.SF_CLIP), st._read_checked(sfa, st.SF_AFX)
    (work / "vanilla_idleexaminewatch.af").write_bytes(v_af)
    rig = cal.read_rig(str(rig_path))
    bones = rig["bones"]
    cbones = hrt.clip_bones(bones)
    sf = hrt.sf_skeleton(bones)
    six = sf.index()
    vc = cal.read_clip(str(rig_path), str(work / "vanilla_idleexaminewatch.af"))
    v_frames = hrt.local_from_offsets(bones, vc["blocks"], vc["frame_count"])
    base = {n: v_frames[0][i] for i, n in enumerate(sf.names)}
    fo4 = hrt.fo4_skeleton(st._fo4(fo4a, st.FO4_SKELETON))
    fix = fo4.index()
    src = {"pipboyUp": st.FO4_UP, "pipboyIdle": st.FO4_IDLE, "pipboyDown": st.FO4_DOWN}
    raw_src = {k: st._fo4(fo4a, v) for k, v in src.items()}
    clips = {k: hrt.decode_fo4_clip(raw_src[k], fo4) for k in src}
    for name, c in clips.items():
        if max(abs(x) for r in c.root for x in r) > 1e-4 or c.stats["root_track_max"] > 1e-3:
            raise RaiseError(f"{name} carries root motion")

    # ---- Fallout 4's own hold distance (pipboyIdle frames 1-118, the hold P2 measured)
    plain = fpr.FirstPersonRetargeter(fo4, sf, base).prepare()
    idle = clips["pipboyIdle"].frames[p2.FO4_IDLE_HOLD[0]:p2.FO4_IDLE_HOLD[1] + 1]
    worlds = [hrt.world_of(fo4.parents, f) for f in idle]
    hand_raw = sum(math.dist(w[fix["Camera"]][0], w[fix["LArm_Hand"]][0]) for w in worlds) / len(worlds)
    dev_raw = sum(math.dist(w[fix["Camera"]][0], w[fix["PipboyBone"]][0]) for w in worlds) / len(worlds)
    dev_cam = [fpr.camera_space(w, fix["Camera"], fix["PipboyBone"]) for w in worlds]
    dev_cam = tuple(sum(c[i] for c in dev_cam) / len(dev_cam) for i in range(3))
    fc = fix["Camera"]
    fo4_elbow = sum(math.degrees(math.acos(max(-1.0, min(1.0, _cos_at(
        fpr.camera_space(w, fc, fix["LArm_UpperArm"]), fpr.camera_space(w, fc, fix["LArm_ForeArm1"]),
        fpr.camera_space(w, fc, fix["LArm_Hand"])))))) for w in worlds) / len(worlds)
    fo4_fore = sum(p2._angle_to_view(fpr.camera_space(w, fc, fix["LArm_ForeArm1"]), fpr.camera_space(w, fc, fix["LArm_Hand"]))
                   for w in worlds) / len(worlds)
    fo4_shoulder = [fpr.camera_space(w, fc, fix["LArm_UpperArm"]) for w in worlds]
    fo4_shoulder = tuple(round(sum(c[i] for c in fo4_shoulder) / len(fo4_shoulder), 3) for i in range(3))
    s = variant_scale(variant, hand_raw, plain.k_arm)
    mode = fpr.PipboyMode.from_vanilla(sf, v_frames[p2.VANILLA_BODY_FRAME],
                                       v_frames[p2.VANILLA_HOLD[0]:p2.VANILLA_HOLD[1] + 1], s, min_reach_m=p2.MIN_REACH_M,
                                       fo4_shoulders=(variant == "B"))

    report = {"variant": variant, "built_by": "scripts/probes/stage_pipboy_raise1.py", "k_arm": plain.k_arm,
              "fo4_hold": {"camera_to_LArm_Hand_raw_m": round(hand_raw, 4), "camera_to_PipboyBone_raw_m": round(dev_raw, 4),
                           "PipboyBone_camera_space_mean": p2.view_angles(dev_cam),
                           "left_elbow_angle_deg": round(fo4_elbow, 1), "forearm_vs_view_deg": round(fo4_fore, 1),
                           "left_shoulder_camera_space_m": list(fo4_shoulder),
                           "frames": f"pipboyIdle {p2.FO4_IDLE_HOLD[0]}-{p2.FO4_IDLE_HOLD[1]}"},
              "hold_scale": s, "wrist_target_m": round(s * plain.k_arm * hand_raw, 4),
              "fo4_sources": {k: {"path": v, "sha256": sha256_bytes(raw_src[k]), "frames": clips[k].n,
                                  "events": [(round(t, 4), e) for t, e in clips[k].events]} for k, v in src.items()},
              "vanilla": {"clip": st.SF_CLIP, "frames": vc["frame_count"], "name": vc["name"]}, "clips": {}}
    entries = []
    cam = six["Camera"]
    for spec in CLIPS:
        frames_fo4 = _sequence(spec, clips, fpr)
        n = len(frames_fo4)
        rt = fpr.FirstPersonRetargeter(fo4, sf, base, pipboy=mode).prepare()
        raw = rt.retarget(frames_fo4)
        frames = rt.ease_ends(raw, v_frames[0], spec.ease_in, spec.ease_out)
        af_rel, afx_rel = archive_paths(spec.stem)
        af_path = data / Path(*af_rel.split("\\"))
        af_path.parent.mkdir(parents=True, exist_ok=True)
        blocks = hrt.blocks_for(bones, frames, n)
        cal.write_clip(cbones, blocks, n, af_path, name=spec.tag, precision=rig["precision"])
        hdr = aa.read_af_header(af_path.read_bytes())
        if (hdr["version"], hdr["kind"], hdr["bones"], hdr["frames"]) != (aa.AF_VERSION, aa.AF_KIND_FULL, len(cbones), n):
            raise RaiseError(f"{spec.key}: written header {hdr}")
        afx = afx_bytes(spec.tag, spec.tag + ".af", n, spec.events, v_afx)
        (data / Path(*afx_rel.split("\\"))).write_bytes(afx)
        rb = cal.read_clip(str(rig_path), str(af_path))
        got = hrt.local_from_offsets(rb["rig"]["bones"], rb["blocks"], rb["frame_count"])
        if rb["frame_count"] != n:
            raise RaiseError(f"{spec.key}: read back {rb['frame_count']} frames for {n}")
        rb_err = hrt.readback_error(cbones, [fr[:len(cbones)] for fr in frames], [fr[:len(cbones)] for fr in got])
        sig = rt.stats["sigma"]
        held = [f for f in range(n) if sig[f] >= 0.999 and not _piece(spec.plan, f).startswith("pipboyDown")]
        wl = [hrt.world_of(sf.parents, got[f]) for f in range(n)]
        dev = [fpr.camera_space(w, cam, six[p2.DEVICE_SF]) for w in wl]
        hold = None
        if held:
            hold = p2.view_angles(tuple(sum(dev[f][i] for f in held) / len(held) for i in range(3)))
        upper = [p2._seg_near(fpr.camera_space(w, cam, six["L_Biceps"]), fpr.camera_space(w, cam, six["L_Forearm"]))
                 for w in wl]
        elbow = [math.degrees(math.acos(max(-1.0, min(1.0, _cos_at(fpr.camera_space(w, cam, six["L_Biceps"]),
                                                                  fpr.camera_space(w, cam, six["L_Forearm"]),
                                                                  fpr.camera_space(w, cam, six["L_Wrist"]))))))
                 for w in wl]
        misses = rt.stats["ik_miss_m"]
        fore = [p2._angle_to_view(fpr.camera_space(w, cam, six["L_Forearm"]), fpr.camera_space(w, cam, six["L_Wrist"]))
                for w in wl]
        sleeve = [f for f in range(n) if p2.view_angles(dev[f])["off_axis_deg"] <= p2.IN_VIEW_DEG and fore[f] < 45]
        key_frames = sorted({0, min(10, n - 1), min(20, n - 1), n // 2, n - 1} | {f for f, _ in spec.events})
        report["clips"][spec.key] = {
            "edid": spec.edid, "gnam": gnam_path(spec.stem), "af": af_rel, "afx": afx_rel, "frames": n,
            "seconds": round((n - 1) / FPS, 3), "plan": [list(p) for p in spec.plan], "ease": [spec.ease_in, spec.ease_out],
            "join_blend_into_down": spec.join_blend, "events": [list(e) for e in spec.events],
            "af_sha256": sha256_bytes(af_path.read_bytes()), "afx_sha256": sha256_bytes(afx), "header": hdr,
            "readback_vs_written": rb_err, "sigma_frames_at_1": sum(1 for x in sig if x >= 0.999),
            "device_hold_mean": hold, "hold_frames": [held[0], held[-1]] if held else None,
            "device_key_frames": {f: p2.view_angles(dev[f]) for f in key_frames},
            "forearm_vs_view_hold_deg": round(sum(fore[f] for f in held) / len(held), 1) if held else None,
            "sleeve_frames_device_in_view_forearm_under_45deg": len(sleeve), "sleeve_frame_list": sleeve[:40],
            "upper_arm_from_lens_min_m": round(min(upper), 3), "left_elbow_angle_hold_deg":
                round(sum(elbow[f] for f in held) / len(held), 1) if held else None,
            "ik_unreached_over_2cm": sum(1 for m in misses if m > 0.02),
            "clavicle_stretch_max_m": round(max(rt.stats.get("clavicle_stretch_m", [0.0])), 3),
            "shoulders_camera_space_hold": ([list(p2.view_angles(fpr.camera_space(wl[held[len(held) // 2]], cam, six[b]))
                                                  ["cam_m"]) for b in ("L_Biceps", "R_Biceps")] if held else None),
            "ik_unreached_in_hold_max_m": round(max((misses[2 * f] for f in held), default=0.0), 4),
            "ends_vs_vanilla_frame0": {"first": fpr.seam(sf.parents, got[0], v_frames[0], None),
                                       "last": fpr.seam(sf.parents, got[-1], v_frames[0], None)},
        }
        report["clips"][spec.key]["_got_first_last"] = (got[0], got[-1], got[min(60, n - 1)])
        entries += [(af_rel, af_path.read_bytes()), (afx_rel, afx)]
    # seams between clips: the up clip's hold (frame 60) -> the down clip's frame 0; up's hold -> idle's middle
    g_up = report["clips"]["up"].pop("_got_first_last")
    g_idle = report["clips"]["idle"].pop("_got_first_last")
    g_down = report["clips"]["down"].pop("_got_first_last")
    report["seams"] = {"up_hold_f60_to_down_f0": fpr.seam(sf.parents, g_up[2], g_down[0], None),
                       "up_hold_f60_to_idle_f60": fpr.seam(sf.parents, g_up[2], g_idle[2], None)}

    # ---- plugin (same bytes for every variant) and the archive
    with esm.Plugin(str(starfield_dir / "Data" / "Starfield.esm")) as sp:
        template = next(r for r in sp.records("IDLE") if r.formid == TEMPLATE_IDLE)
    report["template"] = {"form": f"{template.formid:08X}", "edid": template.edid, "flags": template.flags,
                          "version": template.version, "subs": [(s.decode(), esm.zstring(d) if s in (b"EDID", b"DNAM",
                                                                                                      b"ENAM", b"GNAM") else d.hex())
                                                                for s, d in template.subs]}
    raw_plugin = plugin_bytes(template, CLIPS)
    report["plugin_check"] = check_plugin(raw_plugin, {s.edid: gnam_path(s.stem) for s in CLIPS})
    (stage_dir / PLUGIN).write_bytes(raw_plugin)
    report["ba2"] = ra2.pack_gnrl_ba2_v2(entries, stage_dir / MAIN_BA2, starfield_dir)
    if not report["ba2"]["used_archive2"]:
        raise RaiseError("Archive2.exe was not used; the Python BA2 writer is untested in game, so the build stops")
    report["plugin"] = {"file": PLUGIN, "size": len(raw_plugin), "sha256": sha256_bytes(raw_plugin)}
    (clips_dir / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    report["verify"] = verify(variant)
    (clips_dir / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    return report


def _piece(plan, f: int) -> str:
    start = 0
    for c, a, b in plan:
        if f < start + (b - a + 1):
            return f"{c} {a + f - start}"
        start += b - a + 1
    raise RaiseError(f"frame {f} past the plan")


def _cos_at(a, b, c) -> float:
    u = tuple(x - y for x, y in zip(a, b))
    v = tuple(x - y for x, y in zip(c, b))
    nu, nv = math.sqrt(sum(x * x for x in u)), math.sqrt(sum(x * x for x in v))
    return sum(x * y for x, y in zip(u, v)) / (nu * nv) if nu and nv else 1.0


def verify(variant: str) -> dict:
    """The staged plugin and archive against the loose clips: plugin check, archive entries = the six clip files,
    each byte-identical to its loose copy."""
    import stage_ra2_handy as ra2
    from fo4sf.ba2 import Ba2
    stage_dir, data = OUT_ROOT / "stage" / variant, OUT_ROOT / "clips" / variant / "Data"
    raw = (stage_dir / PLUGIN).read_bytes()
    chk = check_plugin(raw, {s.edid: gnam_path(s.stem) for s in CLIPS})
    n = ra2.verify_ba2_entry_hashes(stage_dir / MAIN_BA2)
    arc = Ba2(str(stage_dir / MAIN_BA2))
    names = sorted(x.lower().replace("/", "\\") for x in arc.names)
    want = sorted(p for s in CLIPS for p in archive_paths(s.stem))
    if names != want:
        raise RaiseError(f"archive entries {names} (want {want})")
    for rel in want:
        if arc.read(arc.find(rel)) != (data / Path(*rel.split("\\"))).read_bytes():
            raise RaiseError(f"{rel}: archive and loose copy differ")
    return {"plugin": chk, "ba2_entries": n, "entries": names,
            "plugin_sha256": sha256_bytes(raw), "ba2_sha256": sha256_bytes((stage_dir / MAIN_BA2).read_bytes())}


# =============================================================================================== INIs and the P2 row
INSTALLED_INI_SHA256 = "B0E287CCBFACF7A2FD3FA682338102B8BC1A10E2E1E548F678054664551FFE7E"   # pip6 INI (D-PIP-23)
P2A_DIR = Path(r"D:\FO4SF-Owner-Tests\fp-anim\P2a")
P2A_FILES = {"FO4SF_P2aPipboyRaise.esm": "93A9ABB1D35D3ADD1EFA4CEB3A75E7719E9ED9F5625109CFC53816A4CFC01BE5",
             "FO4SF_P2aPipboyRaise - Main.ba2": "4880B63EDCC887397D1654A7C89FD856017B688097C5F8DFD99D29E159CFB474"}
INI_ROWS = {
    # G1 / G2: Fallout 4's raise and lower clips, Fallout 4's timings (ARM_RAISE_MS, ARM_LOWER_MS)
    "main": {"ArmRaiseIdle": UP.edid, "ArmRaiseMs": str(ARM_RAISE_MS), "ArmLowerIdle": DOWN.edid,
             "ArmLowerMs": str(ARM_LOWER_MS)},
    # stills: the hold alone (no pipboyOpened event in it) for 3 s before the screen covers the view
    "stills": {"ArmRaiseIdle": IDLE.edid, "ArmRaiseMs": "3000", "ArmLowerIdle": DOWN.edid,
               "ArmLowerMs": str(ARM_LOWER_MS)},
}


def stage_rows(installed_ini: Path) -> dict:
    """stage\\A and stage\\B get the main INI, stage\\stills the stills INI, stage\\P2 P2a's plugin and archive (byte
    copies, hash-checked) and a byte copy of the installed INI (the P2 row runs on the installed arm keys, as on
    27 Nov). Every staged INI differs from the installed one only in the arm keys (checked); manifest.json lists the
    sha256 of every staged file."""
    raw = Path(installed_ini).read_bytes()
    if sha256_bytes(raw) != INSTALLED_INI_SHA256:
        raise RaiseError(f"{installed_ini} is not the installed pip6 INI ({sha256_bytes(raw)})")
    out = {"installed_ini": {"path": str(installed_ini), "sha256": sha256_bytes(raw), "size": len(raw)}, "rows": {}}
    inis = {name: arm_ini(raw, ch) for name, ch in INI_ROWS.items()}
    for name, new in inis.items():
        out["rows"][name] = {"changed_keys": ini_diff(raw, new), "values": {k: ini_values(new)[k] for k in ARM_KEYS},
                             "sha256": sha256_bytes(new), "size": len(new)}
    targets = {"A": inis["main"], "B": inis["main"], "stills": inis["stills"], "P2": raw}
    for d, b in targets.items():
        p = OUT_ROOT / "stage" / d
        p.mkdir(parents=True, exist_ok=True)
        (p / "FO4SFPipboyMenu.ini").write_bytes(b)
    for name, want in P2A_FILES.items():
        b = (P2A_DIR / name).read_bytes()
        if sha256_bytes(b) != want:
            raise RaiseError(f"{P2A_DIR / name} is not P2a's file ({sha256_bytes(b)})")
        (OUT_ROOT / "stage" / "P2" / name).write_bytes(b)
    manifest = {}
    for f in sorted((OUT_ROOT / "stage").rglob("*")):
        if f.is_file():
            b = f.read_bytes()
            manifest[str(f.relative_to(OUT_ROOT))] = {"sha256": sha256_bytes(b), "size": len(b)}
    out["manifest"] = manifest
    (OUT_ROOT / "stage" / "manifest.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("build", "verify", "stage"))
    ap.add_argument("--installed-ini", default=r"D:\SteamLibrary\steamapps\common\Starfield\Data\SFSE\Plugins\FO4SFPipboyMenu.ini")
    ap.add_argument("--variant", default="all", choices=("all",) + VARIANT_NAMES)
    ap.add_argument("--starfield")
    ap.add_argument("--fo4-data")
    ap.add_argument("--dll")
    a = ap.parse_args(argv)
    if a.cmd == "stage":
        print(json.dumps(stage_rows(Path(a.installed_ini)), indent=1))
        return 0
    for v in (VARIANT_NAMES if a.variant == "all" else (a.variant,)):
        if a.cmd == "build":
            rep = build(v, a.starfield, a.fo4_data, a.dll)
            print(json.dumps({"variant": v, "fo4_hold": rep["fo4_hold"], "hold_scale": rep["hold_scale"],
                              "clips": {k: {x: c[x] for x in ("frames", "device_hold_mean", "readback_vs_written",
                                                               "ik_unreached_in_hold_max_m", "upper_arm_from_lens_min_m",
                                                               "left_elbow_angle_hold_deg", "ends_vs_vanilla_frame0")}
                                        for k, c in rep["clips"].items()},
                              "seams": rep["seams"], "plugin": rep["plugin"], "ba2": rep["ba2"]}, indent=1, default=str))
        else:
            print(json.dumps(verify(v), indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
