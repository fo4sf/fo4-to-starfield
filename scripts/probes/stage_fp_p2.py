"""stage_fp_p2.py: first-person probe P2 (fp-anim lane, 27 Nov 2026): P1 with the Pip-Boy-mode fix and eased ends.

In game P1 (27 Nov) played through the override; the pickup's kneel looked right, but in the STANDING Pip-Boy hold (and
the start of the lower) the left upper arm crossed the lower view as a huge sleeve. Cause and fix:
D:\\FO4SF-Owner-Tests\\fp-anim\\P2-diagnosis.md and the module doc of fo4sf.fp_retarget ("Pip-Boy mode"). P2 builds
the same two bundles as P1 with `FirstPersonRetargeter(pipboy=PipboyMode...)` and `ease_ends` from the vanilla
clip's frame 0; everything else (route, plugin, archive, install guarantees) is stage_fp_p1's.

    python scripts/probes/stage_fp_p2.py build  [--variant p2a|p2b|all]
    python scripts/probes/stage_fp_p2.py verify [--variant ...]
    python scripts/probes/stage_fp_p2.py status [--variant ...] [--starfield <game dir>]

Variants (each install.ps1 refuses while any other P1 / P2 variant is installed: they override the same clip):
  p2a  FO4SF_P2aPipboyRaise.esm   pipboyUp (27 f) + pipboyIdle (118 f) + pipboyDown (21 f) = 166 frames; ease 6 in, 8 out
  p2b  FO4SF_P2bPipboyPickup.esm  pickup (581 f) + pipboyDown (21 f) = 602 frames; ease 15 in, 8 out

build writes under D:\\FO4SF-Owner-Tests\\fp-anim\\P2a or P2b (private; never Git, never the game folder). Install and
uninstall are never run by this script.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
for _p in (str(REPO / "src"), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import stage_fp_p1 as st  # noqa: E402
from fo4sf import actor_anim as aa  # noqa: E402
from fo4sf import fp_retarget as fpr  # noqa: E402
from fo4sf import human_retarget as hrt  # noqa: E402

# ---- Pip-Boy-mode constants (P2-diagnosis.md section 6)
HOLD_DISTANCE_M = 0.235          # Starfield's wrist hold distance (vanilla watch 0.23-0.25 m; the P1b kneel read right
                                 # at 0.25-0.32 m)
VANILLA_BODY_FRAME = 90          # vanilla hold frame for the body against the camera and the shoulder centre
VANILLA_HOLD = (60, 130)         # vanilla hold frames (inclusive) for the shoulder -> elbow pole and the comparisons
FO4_IDLE_HOLD = (1, 118)         # pipboyIdle frames the raise uses (its hold), for Fallout 4's hold distance
MIN_REACH_M = 0.20               # a wrist target never nearer its shoulder (fp_retarget.keep_reach, rule e)
EASE = {"p2a": (6, 8), "p2b": (15, 8)}
IN_VIEW_DEG = 40
DEVICE_SF, DEVICE_FO4 = "L_Wrist_Twist2", "PipboyBone"

P2A = st.Variant("p2a", "P2a: Fallout 4 pipboyUp + pipboyIdle + pipboyDown, Pip-Boy-mode fix", "FO4SF_P2aPipboyRaise.esm",
                 "fp-anim P2a: FO4 pipboyUp/Idle/Down on idleexaminewatch (Pip-Boy-mode fix)",
                 st._bats("pp2a", "0.05", "P2a"), "0.05", kind="raise", stage="P2a", join_blend=6)
P2B = st.Variant("p2b", "P2b: Fallout 4 Pip-Boy pickup + pipboyDown, Pip-Boy-mode fix", "FO4SF_P2bPipboyPickup.esm",
                 "fp-anim P2b: FO4 Pip-Boy pickup on idleexaminewatch (Pip-Boy-mode fix)",
                 st._bats("pp2b", "0.25", "P2b"), "0.25", kind="pickup", stage="P2b", join_blend=8)
VARIANTS = {v.name: v for v in (P2A, P2B)}
FAMILY = tuple(st.VARIANTS.values()) + (P2A, P2B)       # every variant overriding idleexaminewatch.af
KEY_FRAMES = {"p2a": (0, 3, 6, 10, 15, 20, 27, 60, 90, 120, 145, 148, 150, 153, 155, 158, 160, 165),
              "p2b": (0, 8, 15, 100, 300, 450, 520, 530, 535, 540, 545, 555, 570, 581, 586, 590, 595, 601)}


# =============================================================================================== pure helpers (tested)
def hold_scale(fo4_hold_m: float, sf_hold_m: float = HOLD_DISTANCE_M) -> float:
    """s at sigma = 1: Starfield's hold distance over k_arm x Fallout 4's (both camera-to-wrist, metres)."""
    if fo4_hold_m <= 0 or sf_hold_m <= 0:
        raise st.P1Error("hold distances must be positive")
    return sf_hold_m / fo4_hold_m


def view_angles(c) -> dict:
    """A camera-space (right, forward, up) point as distance, angle off the view axis and offsets (cm)."""
    d = math.sqrt(sum(x * x for x in c))
    off = math.degrees(math.atan2(math.hypot(c[0], c[2]), c[1])) if d > 0 else 0.0
    return {"cam_m": [round(x, 3) for x in c], "dist_m": round(d, 3), "off_axis_deg": round(off, 1),
            "right_cm": round(c[0] * 100, 1), "up_cm": round(c[2] * 100, 1)}


def piece_of(plan: Sequence[dict], f: int) -> str:
    """'clip frame' of output frame f under a sequence plan."""
    start = 0
    for p in plan:
        n = p["last"] - p["first"] + 1
        if f < start + n:
            return f"{p['clip']} {p['first'] + f - start}"
        start += n
    raise st.P1Error(f"frame {f} past the plan")


def _seg_near(a, b) -> float:
    """Distance from the origin (the lens) to segment a-b."""
    ab = tuple(y - x for x, y in zip(a, b))
    ll = sum(x * x for x in ab)
    t = 0.0 if ll == 0 else max(0.0, min(1.0, -sum(x * y for x, y in zip(ab, a)) / ll))
    return math.sqrt(sum((x + y * t) ** 2 for x, y in zip(a, ab)))


def _angle_to_view(a, b) -> float:
    """Angle (deg) between segment a->b and the view axis (camera +forward)."""
    v = tuple(y - x for x, y in zip(a, b))
    n = math.sqrt(sum(x * x for x in v))
    return math.degrees(math.acos(max(-1.0, min(1.0, v[1] / n)))) if n > 0 else 0.0


# =============================================================================================== hooks
class P2Hooks(st.P1Hooks):
    family = FAMILY

    def retarget(self, v, ctx):
        fo4, sf, base, v_frames = ctx["fo4"], ctx["sf"], ctx["base"], ctx["v_frames"]
        fix, six = fo4.index(), sf.index()
        plain = fpr.FirstPersonRetargeter(fo4, sf, base).prepare()
        idle = ctx["clips"]["pipboyIdle"].frames[FO4_IDLE_HOLD[0]:FO4_IDLE_HOLD[1] + 1]
        fo4_hold = sum(math.dist(w[fix["Camera"]][0], w[fix["LArm_Hand"]][0]) for w in
                       (hrt.world_of(fo4.parents, f) for f in idle)) / len(idle) * plain.k_arm
        s = hold_scale(fo4_hold)
        mode = fpr.PipboyMode.from_vanilla(sf, v_frames[VANILLA_BODY_FRAME],
                                           v_frames[VANILLA_HOLD[0]:VANILLA_HOLD[1] + 1], s,
                                           min_reach_m=MIN_REACH_M)
        rt = fpr.FirstPersonRetargeter(fo4, sf, base, pipboy=mode).prepare()
        raw = rt.retarget(ctx["frames_fo4"])
        e_in, e_out = EASE[v.name]
        frames = rt.ease_ends(raw, v_frames[0], e_in, e_out)
        rt.report.update({"hold_distance_m": HOLD_DISTANCE_M, "fo4_hold_distance_k_m": round(fo4_hold, 4),
                          "ease_in_frames": e_in, "ease_out_frames": e_out,
                          "vanilla_body_frame": VANILLA_BODY_FRAME, "vanilla_hold_frames": list(VANILLA_HOLD)})
        ctx["p1_key"] = {f: plain.pose(ctx["frames_fo4"][f]) for f in KEY_FRAMES[v.name]}
        ctx["sf_raw"] = raw
        return rt, frames

    def measure(self, v, ctx):
        fo4, sf, got, v_frames, rt = ctx["fo4"], ctx["sf"], ctx["got"], ctx["v_frames"], ctx["rt"]
        fix, six = fo4.index(), sf.index()
        cam, fcam = six["Camera"], fix["Camera"]
        n = len(got)

        def cs(w, b):
            return fpr.camera_space(w, cam, six[b])

        def arm(w):
            P = {b: cs(w, b) for b in ("L_Biceps", "L_Forearm", "L_Wrist", "R_Wrist")}
            return P, {"elbow_cam_m": [round(x, 3) for x in P["L_Forearm"]],
                       "forearm_vs_view_deg": round(_angle_to_view(P["L_Forearm"], P["L_Wrist"]), 1),
                       "upper_arm_from_lens_m": round(_seg_near(P["L_Biceps"], P["L_Forearm"]), 3),
                       "R_Wrist_cam_m": [round(x, 3) for x in P["R_Wrist"]]}

        def dev_turn(w, ref_rel):
            rel = aa.q_mul(aa.q_conj(w[cam][1]), w[six[DEVICE_SF]][1])
            return round(math.degrees(aa.q_angle(aa.q_norm(rel), ref_rel)), 1)

        vw90 = hrt.world_of(sf.parents, v_frames[VANILLA_BODY_FRAME])
        ref_rel = aa.q_norm(aa.q_mul(aa.q_conj(vw90[cam][1]), vw90[six[DEVICE_SF]][1]))
        hold = [hrt.world_of(sf.parents, v_frames[f]) for f in range(VANILLA_HOLD[0], VANILLA_HOLD[1] + 1)]
        van_hold = tuple(sum(cs(w, DEVICE_SF)[i] for w in hold) / len(hold) for i in range(3))
        idle = ctx["clips"]["pipboyIdle"].frames[FO4_IDLE_HOLD[0]:FO4_IDLE_HOLD[1] + 1]
        fo4_hold = [fpr.camera_space(hrt.world_of(fo4.parents, f), fcam, fix[DEVICE_FO4]) for f in idle]
        fo4_hold = tuple(sum(c[i] for c in fo4_hold) / len(fo4_hold) for i in range(3))
        sig = rt.stats["sigma"]
        rows = []
        for f in KEY_FRAMES[v.name]:
            w = hrt.world_of(sf.parents, got[f])
            fw = hrt.world_of(fo4.parents, ctx["frames_fo4"][f])
            p1w = hrt.world_of(sf.parents, ctx["p1_key"][f])
            _P, a = arm(w)
            _P1, a1 = arm(p1w)
            row = {"frame": f, "time_s": round(f / hrt.FPS, 2), "fo4": piece_of(ctx["plan"], f),
                   "sigma": round(sig[f], 3), "ease_weight": round(fpr.ease_weights(n, *EASE[v.name])[f], 3),
                   "p2_device": {**view_angles(cs(w, DEVICE_SF)), "screen_turn_vs_vanilla_hold_deg": dev_turn(w, ref_rel)},
                   "p2_arm": a,
                   "p1_device": view_angles(cs(p1w, DEVICE_SF)), "p1_arm": a1,
                   "fo4_PipboyBone": view_angles(fpr.camera_space(fw, fcam, fix[DEVICE_FO4]))}
            if f < len(v_frames):
                vw = hrt.world_of(sf.parents, v_frames[f])
                row["vanilla_same_frame_device"] = view_angles(cs(vw, DEVICE_SF))
            rows.append(row)
        # whole clip: the sleeve check, pops, ends
        worlds = [hrt.world_of(sf.parents, fr) for fr in got]
        near_upper, sleeve = [], []
        for f, w in enumerate(worlds):
            P, a = arm(w)
            near_upper.append(a["upper_arm_from_lens_m"])
            dev = view_angles(cs(w, DEVICE_SF))
            if dev["off_axis_deg"] <= IN_VIEW_DEG and a["forearm_vs_view_deg"] < 45:
                sleeve.append(f)
        watch = [six[b] for b in ("Camera", "COM", "C_Chest", "C_Head", "L_Biceps", "L_Forearm", "L_Wrist", "R_Biceps",
                                  "R_Forearm", "R_Wrist")]
        steps = [math.dist(cs(worlds[f], "L_Wrist"), cs(worlds[f + 1], "L_Wrist")) for f in range(n - 1)]
        cam_steps = [math.dist(worlds[f][cam][0], worlds[f + 1][cam][0]) for f in range(n - 1)]
        rot_steps = [max(math.degrees(aa.q_angle(aa.q_norm(got[f][i][1]), aa.q_norm(got[f + 1][i][1]))) for i in watch)
                     for f in range(n - 1)]
        e_in, e_out = EASE[v.name]
        vsteps = [math.dist(cs(hrt.world_of(sf.parents, v_frames[f]), "L_Wrist"),
                            cs(hrt.world_of(sf.parents, v_frames[f + 1]), "L_Wrist")) for f in range(len(v_frames) - 1)]
        misses = rt.stats["ik_miss_m"]
        held = [f for f in range(n) if sig[f] >= 0.999 and not piece_of(ctx["plan"], f).startswith("pipboyDown")]
        p2_hold = None
        if held:
            hd = [cs(worlds[f], DEVICE_SF) for f in held]
            p2_hold = view_angles(tuple(sum(c[i] for c in hd) / len(hd) for i in range(3)))
        return {"p2": {
            "key_frames": rows,
            "hold_means": {"p2_device_hold": p2_hold, "p2_hold_frames": [held[0], held[-1]] if held else None,
                           "fo4_PipboyBone_pipboyIdle": view_angles(fo4_hold),
                           "vanilla_device_hold_frames_60_130": view_angles(van_hold)},
            "sigma_profile": {"first_over_0_5": next((f for f in range(n) if sig[f] >= 0.5), None),
                              "frames_at_1": sum(1 for x in sig if x >= 0.999), "last_over_0_5": max((f for f in range(n) if sig[f] >= 0.5),
                                                                             default=None)},
            "upper_arm_from_lens_min_m": round(min(near_upper), 3),
            "upper_arm_from_lens_min_frame": near_upper.index(min(near_upper)),
            "sleeve_frames_device_in_view_forearm_under_45deg": sleeve,
            "ik_unreached_over_2cm": [{"frame": i // 2, "side": "LR"[i % 2], "m": round(m, 3)}
                                      for i, m in enumerate(misses) if m > 0.02],
            "wrist_error_vs_p2_target_max_m": round(max(rt.stats["wrist_error_m"]), 4),
            "ends_vs_vanilla_frame0": {"first": fpr.seam(sf.parents, got[0], v_frames[0], watch),
                                       "last": fpr.seam(sf.parents, got[-1], v_frames[0], watch)},
            "steps": {"L_Wrist_cam_max_m": round(max(steps), 4), "L_Wrist_cam_max_at": steps.index(max(steps)),
                      "L_Wrist_cam_max_in_ease_in_m": round(max(steps[:e_in]), 4),
                      "L_Wrist_cam_max_in_ease_out_m": round(max(steps[n - 1 - e_out:]), 4),
                      "camera_max_m": round(max(cam_steps), 4), "camera_max_at": cam_steps.index(max(cam_steps)),
                      "camera_max_in_ease_in_m": round(max(cam_steps[:e_in]), 4),
                      "rot_max_deg": round(max(rot_steps), 2), "rot_max_at": rot_steps.index(max(rot_steps)),
                      "vanilla_L_Wrist_cam_max_m": round(max(vsteps), 4)},
        }}

    def readme(self, v, rep, manifest):
        return readme(v, rep, manifest)


# =============================================================================================== README
def _dev(d) -> str:
    return (f"{d['dist_m']:.3f} m, {d['off_axis_deg']:.1f} deg off axis, {d['right_cm']:+.1f} cm right, "
            f"{d['up_cm']:+.1f} cm up")


def readme(v, rep: dict, manifest: dict) -> str:
    p2 = rep["p2"]
    stem = sorted(v.bats)[0][:-4]
    seq = " + ".join(f"{p['clip']} frames {p['first']}-{p['last']}" for p in rep["plan"])
    e_in, e_out = EASE[v.name]
    pb = rep["retarget"]["pipboy"]
    hm = p2["hold_means"]
    p1v = {"p2a": "P1a", "p2b": "P1b"}[v.name]
    lines = [
        f"# {v.title}", "",
        "Private probe bundle (fp-anim lane, built offline 27 Nov 2026 by `scripts/probes/stage_fp_p2.py` on branch "
        "claude/fp-anim). Converted game data: never put this folder in Git. Not installed, not run in game.", "",
        f"Same route, override and content as {p1v} (`{st.SF_CLIP}` + the unchanged vanilla `.afx`, record-less "
        f"`{v.plugin}` + `{v.main_ba2}`): {seq}, {rep['frames']} frames = {rep['seconds']} s.", "",
        f"## What changed since {p1v}", "",
        "Only the retarget and the clip ends; the Fallout 4 frames, the joins, the timing, the plugin route and the "
        "install rules are P1's.", "",
        "1. Pip-Boy-mode weight sigma = smoothstep(|RArm_Collarbone translation - rest| / 0.201 m): Fallout 4 pulls both "
        "collarbones about 0.20 m outwards in its Pip-Boy pose; the retarget copies rotations only, so P1 kept a narrow "
        "Starfield shoulder and reached from it to Fallout 4's 0.49 m wrist spot, putting the elbow at eye level 0.26 m "
        "in front of the lens (the huge sleeve). sigma is 0 while kneeling and 1 in the standing hold "
        f"(here: first frame at 0.5: {p2['sigma_profile']['first_over_0_5']}, last: "
        f"{p2['sigma_profile']['last_over_0_5']}, {p2['sigma_profile']['frames_at_1']} frames at 1).",
        "2. In that mode the torso, neck, head and clavicles take Starfield's vanilla examine-watch orientation against "
        f"the camera (vanilla frame {VANILLA_BODY_FRAME}) and the shoulder centre sits at Starfield's own place, camera "
        f"space {pb['shoulder_centre_cam_m']} m (right, forward, up): no forward/up body shift while standing.",
        f"3. Left wrist target scaled about the lens by s = lerp(1, {pb['hold_scale']:.4f}, sigma) "
        f"({HOLD_DISTANCE_M} m / k_arm x Fallout 4's {rep['retarget']['fo4_hold_distance_k_m']} m): Fallout 4's screen "
        "direction at Starfield's hold distance.",
        f"4. Left elbow bent toward the vanilla side (shoulder -> elbow {pb['elbow_offset_cam_m']} m in camera space), "
        "used as the IK pole; bone lengths unchanged.",
        "5. Right wrist target = left target + k_arm x (Fallout 4 right hand - left hand): the finger stays on the device.",
        f"5b. Neither wrist target comes nearer than {pb['min_reach_m']} m to its shoulder: it is pushed out along its "
        "lens ray (same place on screen). Without it the lower folds the left arm flat onto the shoulder at frames "
        "155-160 (out of view) and the elbow jumps up to 0.4 m a frame; the hold is not touched (0.36 / 0.26 m).",
        f"6. Eased ends: the first {e_in} frames mix from the vanilla frame 0 (smoothstep), the last {e_out} back to it, "
        "per bone in parent-local space (COM and Camera included), so the clip starts and ends exactly on vanilla frame 0 "
        f"(measured: first {p2['ends_vs_vanilla_frame0']['first']}, last {p2['ends_vs_vanilla_frame0']['last']}).",
        "7. Unchanged where sigma = 0 (the kneel): the P1 solver bit for bit; camera rotation and translation, wrist and "
        "finger rotations are Fallout 4's as in P1.", "",
        "## Install / uninstall (lead only, game closed, after an explicit release)", "",
        "```", "powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1",
        "powershell -NoProfile -ExecutionPolicy Bypass -File uninstall.ps1", "```", "",
        "Same scripts and guarantees as P1: refuse while Starfield or sfse_loader runs, while this bundle or any other "
        f"variant overriding the same clip ({', '.join(o.plugin for o in FAMILY if o is not v)}) is in Data or "
        "Plugins.txt, when a staged file differs from probe.json, or when any target exists (nothing is overwritten); "
        "Plugins.txt backup and receipt; uninstall deletes only files whose SHA-256 still matches and restores "
        "Plugins.txt byte for byte. Note: the P1 bundles' own probe.json lists only the P1 variants, so uninstall P2 "
        "before installing a P1 bundle again.", "",
        "## How to trigger", "",
        "First person, unarmed, console closed after typing:", "",
        f"- `bat {stem}`: `player.playidle {st.IDLE_EDID}`; `bat {stem}s`: `sgtm {v.slow}` then the idle; `bat {stem}r`: "
        "`sgtm 1`.",
        "- The F7 raise and `HandlePipboyPickup` play the same idle. Batch names have no m, n or v.", "",
        "## What to look for", "",
    ]
    rows = {r["frame"]: r for r in p2["key_frames"]}
    if v.kind == "raise":
        lines += [
            "- The hold (about 0.7-4.8 s): the left forearm crosses the lower view from the lower left, the elbow out "
            f"to the left and below; the Pip-Boy about {hm['p2_device_hold']['dist_m']} m away, "
            f"{hm['p2_device_hold']['off_axis_deg']} deg off centre; no sleeve filling the lower screen; the right "
            "hand beside the device; the view pitched about 16 deg down.",
            "- The raise (0-0.9 s): starts from the vanilla rest pose (no pop), the left arm comes up with the lit "
            "screen as in P1.",
            "- The lower (4.8-5.5 s): the arm folds down out of view; the last frames end on the vanilla rest pose, "
            "no pop into the next idle.",
            "- Same checks with the F7 raise.",
        ]
    else:
        lines += [
            "- The kneel (0-17 s) should look as P1b did (the solver is unchanged there): view on the floor, the right "
            "hand reaching, knob and tap on the left wrist.",
            f"- The first {e_in} frames ({e_in / hrt.FPS:.1f} s): the view moves from the standing eye down and forward "
            "into the kneel (the pickup starts already kneeling, camera 0.56 m ahead and 0.46 m down). Judge whether "
            "this ease is acceptable or the clip should start from a stand.",
            "- The stand-up and standing hold (about 17.4-19.4 s): the arm pose of the P2a hold (no sleeve), the "
            "Pip-Boy at Starfield's distance; e1-pickup-14 was this part in P1b.",
            "- The lower (19.4-20 s): out of view, ending on the vanilla rest pose.",
        ]
    lines += [
        "", "## Pip-Boy in camera space (device bone: Starfield L_Wrist_Twist2, Fallout 4 PipboyBone)", "",
        f"- Fallout 4's own hold (pipboyIdle mean): {_dev(hm['fo4_PipboyBone_pipboyIdle'])}.",
        f"- Starfield vanilla examine-watch hold (frames {VANILLA_HOLD[0]}-{VANILLA_HOLD[1]} mean): "
        f"{_dev(hm['vanilla_device_hold_frames_60_130'])}.",
        f"- P2 standing hold (sigma = 1 before pipboyDown, frames {hm['p2_hold_frames']} mean): "
        f"{_dev(hm['p2_device_hold'])}." if hm["p2_device_hold"] else "- P2: no frame at sigma = 1.", "",
        "| frame | Fallout 4 | sigma | P2 device: dist / off-axis / right / up | P2 forearm vs view | P2 upper arm from lens "
        "| P1 device | P1 forearm vs view | FO4 PipboyBone |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for f in sorted(rows):
        r = rows[f]
        d, d1, fo = r["p2_device"], r["p1_device"], r["fo4_PipboyBone"]
        lines.append(f"| {f} | {r['fo4']} | {r['sigma']:.2f} | {d['dist_m']:.3f} m / {d['off_axis_deg']:.0f} deg / "
                     f"{d['right_cm']:+.0f} / {d['up_cm']:+.0f} cm | {r['p2_arm']['forearm_vs_view_deg']:.0f} deg | "
                     f"{r['p2_arm']['upper_arm_from_lens_m']:.3f} m | {d1['dist_m']:.3f} m / {d1['off_axis_deg']:.0f} deg "
                     f"| {r['p1_arm']['forearm_vs_view_deg']:.0f} deg | {fo['dist_m']:.3f} m / {fo['off_axis_deg']:.0f} deg |")
    lines += [
        "", "## Measured offline (report.json `p2`)", "",
        f"- Upper arm nearest the lens: {p2['upper_arm_from_lens_min_m']} m (frame "
        f"{p2['upper_arm_from_lens_min_frame']}); frames with the device in view ({IN_VIEW_DEG} deg) and the forearm "
        f"under 45 deg to the view axis: {p2['sleeve_frames_device_in_view_forearm_under_45deg'] or 'none'}.",
        f"- IK unreached over 2 cm: {len(p2['ik_unreached_over_2cm'])} arm-frames "
        f"({sorted({(m['frame'], m['side']) for m in p2['ik_unreached_over_2cm']})[:12]}).",
        f"- Frame-to-frame steps: {p2['steps']}.",
        f"- Read-back through CALUMI vs written poses: {rep['readback_vs_written']}.",
        f"- Seams between the Fallout 4 pieces: as P1 ({[(s['into'], s['at_frame'], s['blend_frames']) for s in rep['seams']]}).",
        f"- Header: {rep['written']['header']}.", "",
        "## Not proven / doubts", "",
        "- The device bone is a stand-in for the screen: Starfield's Pip-Boy mesh rides L_Wrist_Twist2 (engine-driven "
        "twist bone, measured here at its rig place), Fallout 4's screen sits on PipboyBone; the screen centre is a few "
        "cm from either.",
        "- 0.235 m is Starfield's examine-watch distance; Fallout 4 holds it at about 0.49 m. If the device now looks "
        "too close or too large, HOLD_DISTANCE_M is the one number to change.",
        "- The body in the standing hold is Starfield's vanilla pose, not Fallout 4's (by design); Fallout 4's shoulder "
        "spread is not reproduced.",
        f"- The largest frame-to-frame step is {p2['steps']['rot_max_deg']} deg at frame {p2['steps']['rot_max_at']}: "
        "the left wrist's parent-local turn while the forearm swings in the lower, with everything out of view "
        "(P1 had 140 deg at its last frame). If a flicker shows at the bottom edge at the very end, it is this.",
    ]
    if v.kind == "pickup":
        lines.append(f"- The {e_in}-frame ease into a kneeling start moves the view about 0.7 m in {e_in / hrt.FPS:.1f} s.")
    lines += ["", "## Files", ""]
    for sect in ("files", "data_files"):
        for k, e in manifest[sect].items():
            lines.append(f"- `{k}` {e['size_bytes']} B `{e['sha256']}`")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("build", "verify", "status"))
    ap.add_argument("--variant", default="all", choices=("all",) + tuple(VARIANTS))
    ap.add_argument("--starfield", type=Path, default=st.STARFIELD_DIR)
    ap.add_argument("--fo4-data", type=Path, default=st.FO4_DATA)
    ap.add_argument("--dll")
    a = ap.parse_args(argv)
    vs = list(VARIANTS.values()) if a.variant == "all" else [VARIANTS[a.variant]]
    for v in vs:
        if a.cmd == "build":
            rep = st.build(v, a.starfield, a.fo4_data, a.dll, hooks=P2Hooks())
            p2 = rep["p2"]
            print(json.dumps({"variant": v.name, "frames": rep["frames"], "readback_vs_written": rep["readback_vs_written"],
                              "hold_means": p2["hold_means"], "upper_arm_from_lens_min_m": p2["upper_arm_from_lens_min_m"],
                              "sleeve_frames": p2["sleeve_frames_device_in_view_forearm_under_45deg"],
                              "ends": p2["ends_vs_vanilla_frame0"], "steps": p2["steps"],
                              "ik_over_2cm": len(p2["ik_unreached_over_2cm"]), "verify": rep["verify"]},
                             indent=1, default=str))
        elif a.cmd == "verify":
            print(json.dumps(st.verify(v, a.dll), indent=1, default=str))
        else:
            print(json.dumps(st.status(v, a.starfield), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
