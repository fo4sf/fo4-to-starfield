"""stage_fp_p1.py: first-person probe P1 (fp-anim lane, 27 Nov 2026): Fallout 4's own first-person Pip-Boy arm motion
played through Starfield's examine-watch idle (IDLE 000C154F idleexaminewatch, DynamicIdle, first-person root graph).

Route (proven in game on 23 Nov for a gun clip): an empty plugin plus "<plugin> - Main.ba2" carrying a clip at the
vanilla path replaces the vanilla clip while the plugin is active. Doc: docs/actors/first-person-animation.md.

    python scripts/probes/stage_fp_p1.py build  [--variant p1a|p1b|all]
    python scripts/probes/stage_fp_p1.py verify [--variant ...]
    python scripts/probes/stage_fp_p1.py status [--variant ...] [--starfield <game dir>]

Variants (separate plugins and archives; each install.ps1 refuses while the other is installed):
  p1a  FO4SF_P1aPipboyRaise.esm   pipboyUp (27 f) + pipboyIdle held (118 f) + pipboyDown (21 f) = 166 frames, the
                                  vanilla clip's own length (only the motion changes)
  p1b  FO4SF_P1bPipboyPickup.esm  Furniture\\Pipboy\\Activate, the pickup (581 f) + pipboyDown (21 f) = 602 frames
                                  (also tests whether a DynamicIdle plays a clip longer than the vanilla one)

build writes under D:\\FO4SF-Owner-Tests\\fp-anim\\P1a or P1b (private; never Git, never the game folder):
  Data\\meshes\\actors\\human\\_1stperson\\animations\\common\\idleexaminewatch.af + .afx   the loose copies packed
  <plugin>, <plugin> - Main.ba2     the bundle (BA2 built by Starfield's own Archive2, uncompressed)
  bat\\*.txt                         console batch files (go to the game root at install)
  install.ps1, uninstall.ps1, probe.json   receipt-keeping install (copied from fp_probe_install/uninstall.ps1)
  README.md, bone-map.md, report.json, manifest.json, work\\ (vanilla inputs, read-back)
Install and uninstall are never run by this script; the lead runs install.ps1 / uninstall.ps1 at game time.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
for _p in (str(REPO / "src"), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import stage_ra2_handy as ra2  # noqa: E402  (BA2 packer + checks, .afx writer, batch-file rule, out-dir guard)
from fo4sf import actor_anim as aa  # noqa: E402
from fo4sf import fp_retarget as fpr  # noqa: E402
from fo4sf import human_retarget as hrt  # noqa: E402
from fo4sf.ba2 import Ba2  # noqa: E402
from fo4sf.planet import esm  # noqa: E402

STARFIELD_DIR = Path(r"D:\SteamLibrary\steamapps\common\Starfield")
FO4_DATA = Path(r"D:\SteamLibrary\steamapps\common\Fallout 4\Data")
OUT_ROOT = Path(r"D:\FO4SF-Owner-Tests\fp-anim")

# ---- Starfield vanilla inputs (Starfield - Animations.ba2), SHA-256 measured 27 Nov 2026 (study-sf-fp.md)
SF_CLIP = "meshes\\actors\\human\\_1stperson\\animations\\common\\idleexaminewatch.af"
SF_AFX = "meshes\\actors\\human\\_1stperson\\animations\\common\\idleexaminewatch.afx"
SF_RIG = "meshes\\actors\\human\\_1stperson\\characterassets\\skeleton.rig"
VANILLA_SHA256 = {
    SF_CLIP: "fa04a9a2238d17f95de2eb38c5d954d7e4cf278e12311ca1f573668781340b95",
    SF_AFX: "ef085657c15fbd55353070821f2bcd1e54de63f383286b476f4efe240e2fa65f",
    SF_RIG: "9a2d5925ce178e200bdc71e7cc7ce120e0e29010d3c5a4db3564dc87433d2ea3",
}
IDLE_FORM = "000C154F"
IDLE_EDID = "idleexaminewatch"

# ---- Fallout 4 inputs (Fallout4 - Animations.ba2)
FO4_1P = "meshes\\actors\\character\\_1stperson\\"
FO4_SKELETON = FO4_1P + "characterassets\\skeleton.hkx"
FO4_UP = FO4_1P + "animations\\pipboy\\pipboyup.hkx"
FO4_IDLE = FO4_1P + "animations\\pipboy\\pipboyidle.hkx"
FO4_DOWN = FO4_1P + "animations\\pipboy\\pipboydown.hkx"
FO4_PICKUP = FO4_1P + "animations\\furniture\\pipboy\\activate.hkx"

JOIN_BLEND = {"p1a": 6, "p1b": 8}       # frames eased into pipboyDown (measured seams in report.json)
IN_VIEW_DEG = 40                         # a hand within this angle of the view axis counts as "in view"


class P1Error(ValueError):
    pass


@dataclass(frozen=True)
class Variant:
    name: str
    title: str
    plugin: str
    description: str
    bats: Dict[str, str]           # file -> text
    slow: str                      # the sgtm value of the slow batch
    kind: str = "raise"            # "raise" (pipboyUp + Idle + Down, vanilla length) | "pickup" (pickup + Down)
    stage: str = ""                # folder under OUT_ROOT
    join_blend: int = 0            # frames eased into pipboyDown

    @property
    def main_ba2(self) -> str:
        return self.plugin[:-4] + " - Main.ba2"


def _bats(stem: str, slow: str, what: str) -> Dict[str, str]:
    play = f"; FO4SF fp-anim {what}: plays Starfield's examine-watch idle, which this probe overrides\nplayer.playidle {IDLE_EDID}\n"
    return {f"{stem}.txt": play,
            f"{stem}s.txt": f"; slow motion (sgtm {slow}) then the idle; run {stem}r afterwards\nsgtm {slow}\n"
                            f"player.playidle {IDLE_EDID}\n",
            f"{stem}r.txt": "; back to normal speed\nsgtm 1\n"}


P1A = Variant("p1a", "P1a: Fallout 4 pipboyUp + pipboyIdle + pipboyDown", "FO4SF_P1aPipboyRaise.esm",
              "fp-anim P1a: FO4 pipboyUp/Idle/Down on idleexaminewatch", _bats("pp1a", "0.05", "P1a"), "0.05",
              kind="raise", stage="P1a", join_blend=JOIN_BLEND["p1a"])
P1B = Variant("p1b", "P1b: Fallout 4 Pip-Boy pickup (Furniture\\Pipboy\\Activate) + pipboyDown",
              "FO4SF_P1bPipboyPickup.esm", "fp-anim P1b: FO4 Pip-Boy pickup on idleexaminewatch",
              _bats("pp1b", "0.25", "P1b"), "0.25", kind="pickup", stage="P1b", join_blend=JOIN_BLEND["p1b"])
VARIANTS = {v.name: v for v in (P1A, P1B)}


def out_dir(v: Variant) -> Path:
    if not v.stage:
        raise P1Error(f"variant {v.name} names no stage folder")
    return OUT_ROOT / v.stage


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# =============================================================================================== pure helpers (tested)
def sequence_plan(v: Variant, n_up: int, n_idle: int, n_down: int, n_pick: int, target: int = 166) -> List[dict]:
    """The clip pieces of a variant as [{clip, first, last}] (inclusive Fallout 4 frame ranges). p1a fills the
    vanilla length `target`: all of pipboyUp, pipboyIdle from its frame 1 (frame 0 repeats pipboyUp's end) held for
    the frames left, then all of pipboyDown. p1b: the whole pickup, then all of pipboyDown."""
    if v.kind == "raise":
        idle = target - n_up - n_down
        if idle < 1 or idle + 1 > n_idle:
            raise P1Error(f"pipboyIdle cannot fill {idle} frames of a {target}-frame clip")
        return [{"clip": "pipboyUp", "first": 0, "last": n_up - 1},
                {"clip": "pipboyIdle", "first": 1, "last": idle},
                {"clip": "pipboyDown", "first": 0, "last": n_down - 1}]
    if v.kind == "pickup":
        return [{"clip": "pickup", "first": 0, "last": n_pick - 1},
                {"clip": "pipboyDown", "first": 0, "last": n_down - 1}]
    raise P1Error(f"unknown variant kind {v.kind!r} ({v.name})")


def plan_frames(plan: Sequence[dict]) -> int:
    return sum(p["last"] - p["first"] + 1 for p in plan)


def probe_config(v: Variant, files: Dict[str, str], family: Optional[Sequence[Variant]] = None) -> dict:
    """probe.json for install.ps1 / uninstall.ps1. files: {staged path relative to the stage: sha256}. family: the
    variants that override the same clip (default the P1 ones); install refuses while any other one is present."""
    install = [{"src": v.plugin, "root": "data", "dest": v.plugin, "sha256": files[v.plugin]},
               {"src": v.main_ba2, "root": "data", "dest": v.main_ba2, "sha256": files[v.main_ba2]}]
    for b in sorted(v.bats):
        install.append({"src": "bat\\" + b, "root": "game", "dest": b, "sha256": files["bat\\" + b]})
    return {"probe": f"fp-anim-{v.name}", "plugin": v.plugin, "ba2": v.main_ba2,
            "conflicts": sorted(o.plugin for o in (VARIANTS.values() if family is None else family)
                                if o.plugin != v.plugin),
            "install_files": install}


def bone_map_md(cov: dict, rt_report: dict) -> str:
    lines = ["# Bone map: Fallout 4 first person -> Starfield first person", "",
             "Generated by stage_fp_p1.py from the real skeletons (Fallout 4 `_1stPerson\\CharacterAssets\\skeleton.hkx`, "
             f"{cov['fo4_bones']} bones; Starfield `_1stperson\\characterassets\\skeleton.rig`, {cov['sf_clip_bones']} clip "
             "bones). Method: docs/actors/first-person-animation.md (anatomical-frame rotation transfer, camera-relative "
             "shoulders, two-bone wrist IK).", "",
             f"k_arm (Starfield / Fallout 4 arm length) = {rt_report['k_arm']:.4f}; k_height (camera height) = "
             f"{rt_report['k_height']:.4f}.", "",
             f"## Mapped ({len(cov['pairs'])} Starfield bones from {len(cov['fo4_mapped'])} Fallout 4 bones)", "",
             "| Starfield | Fallout 4 | chain |", "|---|---|---|"]
    for p in cov["pairs"]:
        src = p["fo4"][0] if len(p["fo4"]) == 1 else f"{p['fo4'][0]} / {p['fo4'][1]} (slerp {p['blend']})"
        lines.append(f"| {p['sf']} | {src} | {p['chain']} |")
    lines += ["", f"## Fallout 4 bones not mapped ({len(cov['fo4_unmapped'])})", "", "| bone | why |", "|---|---|"]
    lines += [f"| {u['bone']} | {u['why']} |" for u in cov["fo4_unmapped"]]
    lines += ["", f"## Starfield clip bones no pair drives ({len(cov['sf_unmapped'])})", "", "| bone | driven by |",
              "|---|---|"]
    lines += [f"| {u['bone']} | {u['driven_by']} |" for u in cov["sf_unmapped"]]
    lines += ["", "The 11 twist bones after the clip prefix (C_Neck_Twist, L/R_Wrist_Twist 0-2, L/R_Biceps_Twist 0-1) are "
              "never in a Starfield clip; the engine drives them. The Pip-Boy mesh rides L_Wrist_Twist2.", ""]
    return "\n".join(lines)


# =============================================================================================== build
def _read_checked(arc: Ba2, rel: str) -> bytes:
    i = arc.find(rel)
    if i is None:
        raise P1Error(f"{rel} not found in {arc.path}")
    raw = arc.read(i)
    want = VANILLA_SHA256.get(rel)
    if want and sha256_bytes(raw) != want:
        raise P1Error(f"{rel}: SHA-256 {sha256_bytes(raw)} is not the one studied ({want}); the game data changed")
    return raw


def _fo4(arc: Ba2, rel: str) -> bytes:
    i = arc.find(rel)
    if i is None:
        raise P1Error(f"{rel} not found in {arc.path}")
    return arc.read(i)


def _r(v, n=4):
    return [round(x, n) for x in v]


class P1Hooks:
    """What build() does differently per probe generation. P1: the plain retarget (no Pip-Boy mode, no ease)."""
    family: Optional[Sequence[Variant]] = None       # probe_config conflicts (None: the P1 variants)

    def retarget(self, v: Variant, ctx: dict):
        """(retargeter, Starfield parent-local frames) for ctx's Fallout 4 frames."""
        rt = fpr.FirstPersonRetargeter(ctx["fo4"], ctx["sf"], ctx["base"]).prepare()
        return rt, rt.retarget(ctx["frames_fo4"])

    def measure(self, v: Variant, ctx: dict) -> dict:
        """Extra report entries, from the read-back clip (ctx["got"])."""
        return {}

    def readme(self, v: Variant, rep: dict, manifest: dict) -> str:
        return readme(v, rep, manifest)


def build(v: Variant, starfield_dir: Path = STARFIELD_DIR, fo4_data: Path = FO4_DATA, dll: Optional[str] = None,
          hooks: Optional[P1Hooks] = None) -> dict:
    hooks = hooks or P1Hooks()
    out = ra2.check_out_dir(out_dir(v))
    if (out / "receipt.json").exists():
        raise P1Error(f"{out}: receipt.json exists (installed); run uninstall.ps1 before rebuilding")
    for sub in ("Data", "work", "bat"):
        if (out / sub).exists():
            shutil.rmtree(out / sub)
    data, work = out / "Data", out / "work"
    work.mkdir(parents=True)
    cal = aa.Calumi(dll)
    sfa = Ba2(str(starfield_dir / "Data" / "Starfield - Animations.ba2"))
    fo4a = Ba2(str(fo4_data / "Fallout4 - Animations.ba2"))

    # ---------------------------------------------------------------- inputs
    rig_path = work / "sf_1p_skeleton.rig"
    rig_path.write_bytes(_read_checked(sfa, SF_RIG))
    v_af = _read_checked(sfa, SF_CLIP)
    v_afx = _read_checked(sfa, SF_AFX)
    (work / "vanilla_idleexaminewatch.af").write_bytes(v_af)
    (work / "vanilla_idleexaminewatch.afx").write_bytes(v_afx)
    rig = cal.read_rig(str(rig_path))
    bones = rig["bones"]
    cbones = hrt.clip_bones(bones)
    sf = hrt.sf_skeleton(bones)
    six = sf.index()
    vc = cal.read_clip(str(rig_path), str(work / "vanilla_idleexaminewatch.af"))
    v_frames = hrt.local_from_offsets(bones, vc["blocks"], vc["frame_count"])
    v_hdr = aa.read_af_header(v_af)
    if (v_hdr["version"], v_hdr["kind"], v_hdr["bones"]) != (aa.AF_VERSION, aa.AF_KIND_FULL, len(cbones)):
        raise P1Error(f"vanilla clip header {v_hdr} is not a {len(cbones)}-bone full clip")
    base = {n: v_frames[0][i] for i, n in enumerate(sf.names)}
    fo4 = hrt.fo4_skeleton(_fo4(fo4a, FO4_SKELETON))
    fix = fo4.index()
    clips = {"pipboyUp": hrt.decode_fo4_clip(_fo4(fo4a, FO4_UP), fo4),
             "pipboyIdle": hrt.decode_fo4_clip(_fo4(fo4a, FO4_IDLE), fo4),
             "pipboyDown": hrt.decode_fo4_clip(_fo4(fo4a, FO4_DOWN), fo4)}
    if v.kind == "pickup":
        clips["pickup"] = hrt.decode_fo4_clip(_fo4(fo4a, FO4_PICKUP), fo4)
    for name, c in clips.items():
        if max(abs(x) for r in c.root for x in r) > 1e-4 or c.stats["root_track_max"] > 1e-3:
            raise P1Error(f"{name} carries root motion; this probe keeps the clip in place")
    src_paths = {"pipboyUp": FO4_UP, "pipboyIdle": FO4_IDLE, "pipboyDown": FO4_DOWN, "pickup": FO4_PICKUP}

    # ---------------------------------------------------------------- sequence (Fallout 4 frames)
    plan = sequence_plan(v, clips["pipboyUp"].n, clips["pipboyIdle"].n, clips["pipboyDown"].n,
                         clips["pickup"].n if "pickup" in clips else 0, target=vc["frame_count"])
    pieces = [clips[p["clip"]].frames[p["first"]:p["last"] + 1] for p in plan]
    arm_idx = [fix[n] for n in fo4.names if n.startswith(("LArm", "RArm", "Pipboy")) or n in ("COM", "Chest", "Camera")]
    seams = []
    frames_fo4 = pieces[0]
    events = []
    for k, (p, piece) in enumerate(zip(plan, pieces)):
        c = clips[p["clip"]]
        start = len(frames_fo4) if k else 0
        if k:
            raw_step = fpr.seam(fo4.parents, frames_fo4[-1], piece[0], arm_idx)
            blend = v.join_blend if p["clip"] == "pipboyDown" else 0
            frames_fo4 = fpr.join(frames_fo4, piece, blend=blend)
            seams.append({"into": p["clip"], "at_frame": start, "step_without_blend": raw_step, "blend_frames": blend,
                          "step_at_join": fpr.seam(fo4.parents, frames_fo4[start - 1], frames_fo4[start], arm_idx),
                          "clip_own_first_step": fpr.seam(fo4.parents, piece[0], piece[1], arm_idx)})
        for t, txt in c.events:
            f = int(round(t * hrt.FPS))
            if p["first"] <= f <= p["last"]:
                events.append({"frame": start + f - p["first"], "time_s": round((start + f - p["first"]) / hrt.FPS, 3),
                               "fo4_clip": p["clip"], "fo4_time_s": round(t, 4), "event": txt})
    n = len(frames_fo4)
    if n != plan_frames(plan):
        raise P1Error(f"{n} frames for a plan of {plan_frames(plan)}")
    if v.kind == "raise" and n != vc["frame_count"]:
        raise P1Error(f"{v.name} must keep the vanilla length {vc['frame_count']}, has {n}")

    # ---------------------------------------------------------------- retarget, write, read back
    ctx = {"fo4": fo4, "sf": sf, "base": base, "v_frames": v_frames, "frames_fo4": frames_fo4, "plan": plan,
           "clips": clips, "bones": bones}
    rt, sf_frames = hooks.retarget(v, ctx)
    clip_dir = data / Path(*SF_CLIP.split("\\")).parent
    clip_dir.mkdir(parents=True)
    af_path = data / Path(*SF_CLIP.split("\\"))
    afx_path = data / Path(*SF_AFX.split("\\"))
    blocks = hrt.blocks_for(bones, sf_frames, n)
    cal.write_clip(cbones, blocks, n, af_path, name=vc["name"], precision=rig["precision"])
    afx_info = aa.parse_afx(v_afx)
    afx_bytes = ra2.afx_vanilla(afx_info["tag"], afx_info["filename"], afx_info["is_state"], (), (), v_afx, frame_count=n)
    afx_path.write_bytes(afx_bytes)
    hdr = aa.read_af_header(af_path.read_bytes())
    if (hdr["version"], hdr["kind"], hdr["bones"], hdr["frames"]) != (aa.AF_VERSION, aa.AF_KIND_FULL, len(cbones), n):
        raise P1Error(f"written header {hdr}")
    rb = cal.read_clip(str(rig_path), str(af_path))
    got = hrt.local_from_offsets(rb["rig"]["bones"], rb["blocks"], rb["frame_count"])
    if rb["frame_count"] != n:
        raise P1Error(f"read back {rb['frame_count']} frames for {n}")
    rb_err = hrt.readback_error(cbones, [fr[:len(cbones)] for fr in sf_frames], [fr[:len(cbones)] for fr in got])

    # ---------------------------------------------------------------- measurements (read-back clip vs Fallout 4)
    cam_sf, cam_fo4 = six["Camera"], fix["Camera"]
    track = []
    worst = {"L_Wrist": 0.0, "R_Wrist": 0.0}
    worst_view = {"L_Wrist": 0.0, "R_Wrist": 0.0}
    for f in range(n):
        sw = hrt.world_of(sf.parents, got[f])
        fw = hrt.world_of(fo4.parents, frames_fo4[f])
        for sb, fb in (("L_Wrist", "LArm_Hand"), ("R_Wrist", "RArm_Hand")):
            a = fpr.camera_space(sw, cam_sf, six[sb])
            b = _scale3(fpr.camera_space(fw, cam_fo4, fix[fb]), rt.k_arm)
            worst[sb] = max(worst[sb], math.dist(a, b))
            if b[1] > 0 and math.degrees(math.atan2(math.hypot(b[0], b[2]), b[1])) <= IN_VIEW_DEG:
                worst_view[sb] = max(worst_view[sb], math.dist(a, b))
        if f % 10 == 0 or f == n - 1:
            track.append({"frame": f, "camera_m": _r(sw[cam_sf][0]),
                          "camera_pitch_deg": round(_pitch_deg(sw[cam_sf][1]), 2),
                          "fo4_camera_pitch_deg": round(_pitch_deg(fw[cam_fo4][1]), 2),
                          "L_Wrist_cam": _r(fpr.camera_space(sw, cam_sf, six["L_Wrist"]), 3),
                          "fo4_LArm_Hand_cam_x_k": _r(_scale3(fpr.camera_space(fw, cam_fo4, fix["LArm_Hand"]), rt.k_arm), 3),
                          "pipboy_L_Wrist_Twist2_cam": _r(fpr.camera_space(sw, cam_sf, six["L_Wrist_Twist2"]), 3),
                          "fo4_PipboyBone_cam": _r(fpr.camera_space(fw, cam_fo4, fix["PipboyBone"]), 3),
                          "R_Wrist_cam": _r(fpr.camera_space(sw, cam_sf, six["R_Wrist"]), 3)})
    cov = fpr.coverage(fo4, sf, clip_bone_count=len(cbones))
    van_track = []
    for f in range(0, vc["frame_count"], 10):
        vw = hrt.world_of(sf.parents, v_frames[f])
        van_track.append({"frame": f, "camera_pitch_deg": round(_pitch_deg(vw[cam_sf][1]), 2),
                          "L_Wrist_cam": _r(fpr.camera_space(vw, cam_sf, six["L_Wrist"]), 3),
                          "watch_L_Wrist_Twist2_cam": _r(fpr.camera_space(vw, cam_sf, six["L_Wrist_Twist2"]), 3)})

    report = {
        "variant": v.name, "title": v.title, "overrides": [SF_CLIP, SF_AFX], "idle": f"{IDLE_FORM} {IDLE_EDID}",
        "fo4_sources": {k: src_paths[k] for k in clips}, "fo4_clip_frames": {k: c.n for k, c in clips.items()},
        "fo4_blend": {k: c.blend for k, c in clips.items()}, "plan": plan, "seams": seams,
        "frames": n, "seconds": round((n - 1) / hrt.FPS, 3),
        "vanilla": {"frames": vc["frame_count"], "seconds": round((vc["frame_count"] - 1) / hrt.FPS, 3),
                    "header": v_hdr, "blocks": len(vc["blocks"]), "name": vc["name"], "afx": afx_info},
        "written": {"header": hdr, "blocks": len(blocks), "af_bytes": af_path.stat().st_size,
                    "afx_equals_vanilla": afx_bytes == v_afx, "clip_name": vc["name"]},
        "readback_vs_written": rb_err,
        "camera_space_error_vs_k_fo4_max_m": {k: round(x, 4) for k, x in worst.items()},
        f"camera_space_error_in_view_{IN_VIEW_DEG}deg_max_m": {k: round(x, 4) for k, x in worst_view.items()},
        "ik_unreached_max_m": round(max(rt.stats["ik_miss_m"]), 4),
        "ik_unreached_frames_over_2cm": sum(1 for m in rt.stats["ik_miss_m"] if m > 0.02),
        "com_shift_max_m": round(max(rt.stats["shoulder_shift_m"]), 4),
        "retarget": rt.report, "coverage": cov,
        "fo4_events_dropped": events,
        "events_note": "the vanilla .afx has no events; Fallout 4's clip annotations are listed here and not written",
        "track_every_10_frames": track, "vanilla_track_every_10_frames": van_track,
        "rig": {"path": SF_RIG, "bones": len(bones), "clip_bones": len(cbones), "precision": rig["precision"]},
    }
    ctx.update({"rt": rt, "written": sf_frames, "got": got})
    report.update(hooks.measure(v, ctx))

    # ---------------------------------------------------------------- plugin, archive, batch files, scripts
    plugin_path = out / v.plugin
    esm.PluginWriter(["Starfield.esm"], author="FO4SF", description=v.description).write(plugin_path)
    report["ba2"] = ra2.pack_gnrl_ba2_v2([(SF_CLIP, af_path.read_bytes()), (SF_AFX, afx_bytes)], out / v.main_ba2,
                                         starfield_dir)
    if not report["ba2"]["used_archive2"]:
        (out / v.main_ba2).unlink()
        raise P1Error("Archive2.exe was not used; the Python BA2 writer is untested in game, so the build stops")
    bat_dir = out / "bat"
    bat_dir.mkdir()
    report["bats"] = ra2.validate_bats(v.bats)
    for f, text in v.bats.items():
        (bat_dir / f).write_bytes(text.replace("\n", "\r\n").encode("ascii"))
    for src, dst in (("fp_probe_install.ps1", "install.ps1"), ("fp_probe_uninstall.ps1", "uninstall.ps1")):
        shutil.copyfile(HERE / src, out / dst)
    staged = {v.plugin: ra2.sha256_file(plugin_path), v.main_ba2: ra2.sha256_file(out / v.main_ba2)}
    staged.update({"bat\\" + f: ra2.sha256_file(bat_dir / f) for f in v.bats})
    (out / "probe.json").write_text(json.dumps(probe_config(v, staged, hooks.family), indent=1), encoding="utf-8")
    (out / "bone-map.md").write_text(bone_map_md(cov, rt.report), encoding="utf-8")
    (out / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    manifest = {"probe": f"fp-anim-{v.name}", "files": {}, "data_files": {}}
    for p in sorted(x for x in out.rglob("*") if x.is_file() and x.parts[len(out.parts)] not in ("work", "backup")
                    and x.name not in ("manifest.json", "README.md", "report.json") and not x.name.startswith("receipt")):
        key = "data_files" if p.parts[len(out.parts)] == "Data" else "files"
        manifest[key][str(p.relative_to(out))] = {"sha256": ra2.sha256_file(p), "size_bytes": p.stat().st_size}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    (out / "README.md").write_text(hooks.readme(v, report, manifest), encoding="utf-8")
    report["verify"] = verify(v)
    (out / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    return report


def _scale3(v, k):
    return tuple(x * k for x in v)


def _pitch_deg(q) -> float:
    """Pitch of a camera bone (local -Z = view): + up, - down."""
    d = aa.q_rotate(q, (0.0, 0.0, -1.0))
    return math.degrees(math.atan2(d[2], math.hypot(d[0], d[1])))


# =============================================================================================== verify / status
def verify(v: Variant, dll: Optional[str] = None) -> dict:
    out = out_dir(v)
    m = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    bad = [k for sect in ("files", "data_files") for k, e in m[sect].items()
           if ra2.sha256_file(out / k) != e["sha256"]]
    if bad:
        raise P1Error(f"files changed since the build: {bad}")
    cfg = json.loads((out / "probe.json").read_text(encoding="utf-8"))
    for f in cfg["install_files"]:
        if ra2.sha256_file(out / f["src"]) != f["sha256"]:
            raise P1Error(f"probe.json hash of {f['src']} is stale")
    n_entries = ra2.verify_ba2_entry_hashes(out / v.main_ba2)
    arc = Ba2(str(out / v.main_ba2))
    names = sorted(x.lower().replace("/", "\\") for x in arc.names)
    if names != sorted([SF_CLIP, SF_AFX]):
        raise P1Error(f"archive entries {names}")
    for rel in (SF_CLIP, SF_AFX):
        if arc.read(arc.find(rel)) != (out / "Data" / Path(*rel.split("\\"))).read_bytes():
            raise P1Error(f"{rel} in the archive differs from the loose copy")
    hdr = aa.read_af_header(arc.read(arc.find(SF_CLIP)))
    raw = (out / v.plugin).read_bytes()
    if raw[:4] != b"TES4" or b"Starfield.esm\x00" not in raw or raw.count(b"GRUP") != 0:
        raise P1Error("plugin is not a record-less TES4 header with master Starfield.esm")
    ra2.validate_bats({f: (out / "bat" / f).read_text(encoding="ascii") for f in v.bats})
    return {"manifest_ok": True, "ba2_entries": n_entries, "af_header": hdr, "plugin_bytes": len(raw),
            "plugin_flags": f"0x{int.from_bytes(raw[8:12], 'little'):08x}"}


def status(v: Variant, starfield_dir: Path = STARFIELD_DIR) -> dict:
    data = starfield_dir / "Data"
    out = out_dir(v)
    return {"variant": v.name, "stage": str(out), "built": (out / "manifest.json").exists(),
            "receipt": (out / "receipt.json").exists(),
            "in_data": {f: (data / f).exists() for f in (v.plugin, v.main_ba2)},
            "bats_in_game_root": {f: (starfield_dir / f).exists() for f in v.bats}}


# =============================================================================================== README
def readme(v: Variant, rep: dict, manifest: dict) -> str:
    seq = " + ".join(f"{p['clip']} frames {p['first']}-{p['last']}" for p in rep["plan"])
    stem = sorted(v.bats)[0][:-4]
    van_s, our_s = rep["vanilla"]["seconds"], rep["seconds"]
    lines = [
        f"# {v.title}", "",
        "Private probe bundle (fp-anim lane, built offline 27 Nov 2026 by `scripts/probes/stage_fp_p1.py` on branch "
        "claude/fp-anim). Converted game data: never put this folder in Git. Not installed, not run in game.", "",
        "## What it overrides", "",
        f"- Starfield's first-person examine-watch idle, IDLE `{IDLE_FORM}` `{IDLE_EDID}` (DynamicIdle on "
        "`Human_1stPersonRoot.agx`), by replacing its clip at the vanilla path:",
        f"  - `{SF_CLIP}` ({rep['frames']} frames = {our_s} s; vanilla {rep['vanilla']['frames']} frames = {van_s} s)",
        f"  - `{SF_AFX}` (the vanilla sidecar, unchanged: tag IdleExamineWatch, flag Animation Driven, no events; "
        f"byte-identical to vanilla: {rep['written']['afx_equals_vanilla']})",
        f"- Content: Fallout 4's own first-person clips, retargeted onto Starfield's first-person rig: {seq}.",
        "- Route: the one proven on 23 Nov (gun clip): a record-less plugin plus `<plugin> - Main.ba2` with the clip at "
        "the vanilla path. While the plugin is active EVERY use of this idle plays the Fallout 4 motion (our "
        "`HandlePipboyPickup` stand-in and the F7 raise included).",
        f"- Files: `{v.plugin}` (header only, master Starfield.esm) and `{v.main_ba2}` (2 entries, uncompressed, built "
        "by Starfield's Archive2). Bone map: `bone-map.md`; all numbers: `report.json`.", "",
        "## Install / uninstall (lead only, game closed, after an explicit release)", "",
        "```", "powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1",
        "powershell -NoProfile -ExecutionPolicy Bypass -File uninstall.ps1", "```", "",
        "- install.ps1 refuses while Starfield or sfse_loader runs, while this bundle or the other P1 variant "
        f"({', '.join(o.plugin for o in VARIANTS.values() if o.name != v.name)}) is installed, when a staged file "
        "differs from probe.json, or when any target file exists (nothing is overwritten).",
        "- It copies the plugin and the archive into `Data`, the batch files into the game root, appends "
        f"`*{v.plugin}` to `%LOCALAPPDATA%\\Starfield\\Plugins.txt` with the file's own line ending, keeps a byte copy "
        "of Plugins.txt under `backup\\<time>\\`, and writes `receipt.json` (every added file with SHA-256, Plugins.txt "
        "SHA-256 and size before and after).",
        "- uninstall.ps1 deletes only the receipt's files whose SHA-256 still matches, and writes the backup back so "
        "Plugins.txt is byte-exact again (if Plugins.txt changed in between, it removes only the appended bytes and "
        "keeps the rest).",
        "- Session rule still applies: take the session prestate copy of Plugins.txt first; compare at the end.", "",
        "## How to trigger", "",
        "First person, unarmed (the idle is refused with a gun out: holster first), console closed after typing:", "",
        f"- `bat {stem}`: `player.playidle {IDLE_EDID}` at normal speed.",
        f"- `bat {stem}s`: `sgtm {v.slow}` then the idle (slow motion for timed stills); `bat {stem}r` sets `sgtm 1` "
        "back.",
        "- The F7 raise and the mission's `HandlePipboyPickup` play the same idle, so they show the override too.",
        "- Batch names have no m, n or v; the files hold only vanilla names.", "",
        "## What to look for", "",
    ]
    if v.kind == "raise":
        lines += [
            "- No 0.6 s still lead-in: the left arm comes up at once and reaches the face-on pose at about 0.43 s "
            "(vanilla: still until 0.6 s, raised by 1.9 s).",
            "- Held pose (0.9-4.8 s): the wrist about 0.49 m in front of the view, 5 cm below centre and 8 cm right "
            "(vanilla holds it 0.23-0.25 m away, 11-13 deg below-left), the RIGHT hand up beside it, about 9 cm from the "
            "device (vanilla's right arm stays down), the view pitched down about 16 deg.",
            "- The lower (4.8-5.5 s): both arms drop out of view fast (Fallout 4's 0.67 s pipboyDown).",
            "- A/B: run the same batch once with the plugin line removed from Plugins.txt (files left in Data): the "
            "vanilla examine-watch must come back.",
        ]
    else:
        lines += [
            "- The pickup is 20 s (vanilla 5.5 s). 0-1.8 s: kneeling, the view pitched 60-66 deg down at the floor "
            "while the right hand reaches forward; 1.8-6.5 s: the right hand lifts and turns an (invisible) object; "
            "6.5-7.4 s: it is brought onto the left forearm; 12.7-17.4 s: the right hand works the wrist (knob, tap, "
            "wipe); 17.4-18.3 s: stand up into the raised Pip-Boy pose (view back to 16 deg down); 19.4-20 s: "
            "pipboyDown.",
            "- The Pip-Boy mesh stays on the wrist the whole time (Fallout 4's PipboyBone, the device leaving the "
            "wrist, has no carrier in Starfield yet): the hands mime the pickup.",
            "- Whether the VIEW follows the clip's Camera bone translation (the kneel). The clip starts with the camera "
            "0.56 m ahead of and 0.46 m below the standing eye, sinks to about 0.6 m height at 1.3 s, kneels at "
            "1.2-1.3 m from 3 s and rises back at 17.4-18.3 s. Precedent: vanilla first-person furniture clips "
            "(surgicalbed_angle and neurosurgery enterfromstand) move the Camera bone up to 0.30 m vertically and "
            "1.0 m forward, so a moving view is expected. If the view stays at standing height while the arms reach "
            "down and away, the engine applies only the camera rotation (or none) for this idle: record which.",
            "- Whether the whole 20 s plays or the idle is cut at 5.5 s (the vanilla length) or blends out early: time "
            "it from the first stills.",
        ]
    lines += [
        "", "## What would mean the override did not apply", "",
        "- The vanilla examine-watch plays: still for 0.6 s, the left forearm raised to about 0.24 m with the watch "
        "below-left of centre, the right arm down, back by itself at 5.5 s. Check that Plugins.txt has "
        f"`*{v.plugin}` and that `Data\\{v.main_ba2}` is present (archives load only for active plugins).",
        "- No motion at all / the idle refused: a gun is out, or the console was still open, or the idle is not "
        "playable in that state (as with vanilla); test the vanilla idle first in the same state.",
        "- Arms in a wrong place but clearly not the vanilla motion: the override applied and the retarget is off "
        "(report it with stills; the numbers to compare are in report.json `track_every_10_frames`).", "",
        "## Measured offline (report.json)", "",
        f"- Read-back through CALUMI vs written poses: {rep['readback_vs_written']}.",
        f"- Wrist joints against k_arm x Fallout 4's, in camera space, worst frame: "
        f"{rep['camera_space_error_vs_k_fo4_max_m']} m (hands within {IN_VIEW_DEG} deg of the view axis: "
        f"{rep[f'camera_space_error_in_view_{IN_VIEW_DEG}deg_max_m']} m); arm IK unreachable at most "
        f"{rep['ik_unreached_max_m']} m "
        f"({rep['ik_unreached_frames_over_2cm']} arm-frames over 2 cm).",
        "- Seams between the Fallout 4 pieces (arm, hand, Pip-Boy, spine and camera bones, Fallout 4 space): " + "; ".join(
            f"into {s['into']} at frame {s['at_frame']}: step {s['step_without_blend']['pos_m']} m / "
            f"{s['step_without_blend']['rot_deg']} deg, eased over {s['blend_frames']} frames to "
            f"{s['step_at_join']['pos_m']} m / {s['step_at_join']['rot_deg']} deg (the clip's own first step: "
            f"{s['clip_own_first_step']['pos_m']} m)" for s in rep["seams"]) + ".",
        f"- Fallout 4 clip events not written (Starfield has no matching events in this .afx): "
        f"{sorted({e['event'] for e in rep['fo4_events_dropped']})}.",
        f"- Header: {rep['written']['header']}.", "",
        "## Not proven (this probe settles some)", "",
        "- That a plugin-archive override of a first-person DynamicIdle clip is read (proven only for gun clips).",
        "- The first-person retarget itself (camera-relative placement; nothing converted in first person ran yet).",
        "- Whether the clip's Camera rotation / translation drives the view (vanilla rotates it about 15 deg).",
        "- Whether a different clip length works (P1b) and what the third-person body does meanwhile.", "",
        "## Files", "",
    ]
    for sect in ("files", "data_files"):
        for k, e in manifest[sect].items():
            lines.append(f"- `{k}` {e['size_bytes']} B `{e['sha256']}`")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("build", "verify", "status"))
    ap.add_argument("--variant", default="all", choices=("all",) + tuple(VARIANTS))
    ap.add_argument("--starfield", type=Path, default=STARFIELD_DIR)
    ap.add_argument("--fo4-data", type=Path, default=FO4_DATA)
    ap.add_argument("--dll")
    a = ap.parse_args(argv)
    vs = list(VARIANTS.values()) if a.variant == "all" else [VARIANTS[a.variant]]
    for v in vs:
        if a.cmd == "build":
            rep = build(v, a.starfield, a.fo4_data, a.dll)
            print(json.dumps({k: rep[k] for k in ("variant", "frames", "seconds", "readback_vs_written",
                                                  "camera_space_error_vs_k_fo4_max_m", f"camera_space_error_in_view_{IN_VIEW_DEG}deg_max_m",
                                                  "ik_unreached_max_m", "com_shift_max_m", "seams",
                                                  "verify")}, indent=1, default=str))
        elif a.cmd == "verify":
            print(json.dumps(verify(v, a.dll), indent=1, default=str))
        else:
            print(json.dumps(status(v, a.starfield), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
