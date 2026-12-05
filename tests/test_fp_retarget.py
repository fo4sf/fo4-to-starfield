"""Tests for fo4sf.fp_retarget and scripts/probes/stage_fp_p1.py (fp-anim lane, first-person probe P1).

    PYTHONPATH=src python -m unittest tests.test_fp_retarget

Made-up skeletons and files only: a toy Fallout 4 first-person skeleton (spine, arms, all fingers, camera, a leg and a
Pip-Boy bone to be left out) and a toy Starfield first-person rig built from it with other bone names, other local axis
conventions, a smaller scale and the torso lower against the camera (as the real rigs differ). The install scripts are
exercised against a fake game folder in a temp directory when PowerShell is present.
"""
import json
import math
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT / "src"), str(ROOT / "scripts" / "probes")):
    if p not in sys.path:
        sys.path.insert(0, p)

from fo4sf import actor_anim as aa  # noqa: E402
from fo4sf import fp_retarget as fpr  # noqa: E402
from fo4sf import human_retarget as hrt  # noqa: E402

FINGERS = (("Thumb", 1), ("Index", 2), ("Middle", 3), ("Ring", 4), ("Pinky", 5))


def _qx(deg):
    return aa.q_from_axis_angle((1, 0, 0), math.radians(deg))


def _frame_along(d, twist):
    """A rotation whose local +X points along d, turned about it by `twist` degrees."""
    up = (0.0, 0.0, 1.0) if abs(d[2]) < 0.9 * math.sqrt(sum(x * x for x in d)) else (0.0, 1.0, 0.0)
    return aa.q_norm(aa.q_mul(hrt.quat_from_basis(d, up), _qx(twist)))


def _joints(side):
    """Model-space joint positions of one arm (x < 0 left; mirrored for right): shoulder girdle, bent elbow, hand in
    front of the face, five three-joint fingers."""
    m = -1.0 if side == "L" else 1.0
    j = {"clav": (m * 0.03, 0.0, 1.50), "upper": (m * 0.20, 0.0, 1.50), "fore": (m * 0.25, 0.10, 1.27),
         "hand": (m * 0.15, 0.32, 1.35)}
    bases = {"Thumb": (m * 0.10, 0.36, 1.33), "Index": (m * 0.11, 0.40, 1.37), "Middle": (m * 0.13, 0.41, 1.36),
             "Ring": (m * 0.15, 0.40, 1.35), "Pinky": (m * 0.17, 0.39, 1.34)}
    for name, b in bases.items():
        step = (0.0, 0.005, -0.025) if name == "Thumb" else (0.0, 0.025, -0.004)     # the thumb hangs down
        for k in range(3):
            j[f"{name}{k}"] = tuple(c + s * k for c, s in zip(b, step))
    return j


def _skel(spec, twist):
    """Skel from [(name, parent name, world position, child name used for the bone axis or None)]."""
    names = [s[0] for s in spec]
    ix = {n: i for i, n in enumerate(names)}
    pos = {s[0]: s[2] for s in spec}
    world = []
    for name, parent, p, child in spec:
        if child is not None:
            q = _frame_along(tuple(a - b for a, b in zip(pos[child], p)), twist)
        elif parent is not None:
            q = world[ix[parent]][1]
        else:
            q = hrt.IDENTITY
        if name == "Camera":
            q = _qx(90)                      # both games: local -Z looks along world +Y
        world.append((tuple(p), q))
    parents = [ix[s[1]] if s[1] is not None else -1 for s in spec]
    local = []
    for i, (t, q) in enumerate(world):
        if parents[i] < 0:
            local.append((t, q))
        else:
            pt, pq = world[parents[i]]
            inv = aa.q_conj(pq)
            local.append((aa.q_rotate(inv, tuple(a - b for a, b in zip(t, pt))), aa.q_norm(aa.q_mul(inv, q))))
    return hrt.Skel(names, parents, local)


def toy_fo4():
    spec = [("Root", None, (0, 0, 0), None), ("COM", "Root", (0, 0, 1.0), "Spine1"),
            ("Pelvis", "COM", (0, 0, 1.0), None), ("LLeg_Thigh", "Pelvis", (-0.1, 0, 0.95), None),
            ("Spine1", "COM", (0, 0, 1.05), "Spine2"), ("Spine2", "Spine1", (0, 0, 1.2), "Chest"),
            ("Chest", "Spine2", (0, 0, 1.35), "Neck"), ("Neck", "Chest", (0, 0.02, 1.55), "Head"),
            ("Head", "Neck", (0, 0.02, 1.65), None), ("Camera", "Root", (0, 0.05, 1.70), None)]
    for s in "LR":
        j = _joints(s)
        a = f"{s}Arm_"
        spec += [(a + "Collarbone", "Chest", j["clav"], a + "UpperArm"), (a + "UpperArm", a + "Collarbone", j["upper"], a + "ForeArm1"),
                 (a + "ForeArm1", a + "UpperArm", j["fore"], a + "Hand"), (a + "Hand", a + "ForeArm1", j["hand"], a + "Finger31")]
        for name, n in FINGERS:
            for k in range(3):
                spec.append((f"{a}Finger{n}{k + 1}", a + "Hand" if k == 0 else f"{a}Finger{n}{k}", j[f"{name}{k}"],
                             f"{a}Finger{n}{k + 2}" if k < 2 else None))
        if s == "L":
            spec.append(("PipboyBone", a + "Hand", j["hand"], None))
    return _skel(spec, twist=0.0)


def toy_sf(scale=0.95, drop=0.10, twist=90.0):
    """Starfield-named rig: the Fallout 4 toy scaled about the camera height line, torso and arms `drop` m lower
    against the camera, every bone axis turned by `twist` about itself, two more spine/neck joints, helpers."""
    def P(p, torso=True):
        return (p[0] * scale, p[1] * scale, p[2] * scale - (drop if torso else 0.0))
    spec = [("Root", None, (0, 0, 0), None), ("Camera", "Root", P((0, 0.05, 1.70), torso=False), None),
            ("COM", "Root", P((0, 0, 1.0)), "C_Spine"), ("C_Spine", "COM", P((0, 0, 1.05)), "C_Spine1"),
            ("C_Spine1", "C_Spine", P((0, 0, 1.12)), "C_Spine2"), ("C_Spine2", "C_Spine1", P((0, 0, 1.2)), "C_Chest"),
            ("C_Chest", "C_Spine2", P((0, 0, 1.35)), "C_Neck"), ("C_Neck", "C_Chest", P((0, 0.02, 1.55)), "C_Neck1"),
            ("C_Neck1", "C_Neck", P((0, 0.02, 1.60)), "C_Head"), ("C_Head", "C_Neck1", P((0, 0.02, 1.65)), None),
            ("DirectAt", "C_Chest", P((0, 0, 1.35)), None)]
    for s in "LR":
        j = _joints(s)
        spec += [(f"{s}_Clavicle", "C_Chest", P(j["clav"]), f"{s}_Biceps"), (f"{s}_Biceps", f"{s}_Clavicle", P(j["upper"]), f"{s}_Forearm"),
                 (f"{s}_Forearm", f"{s}_Biceps", P(j["fore"]), f"{s}_Wrist"), (f"{s}_Wrist", f"{s}_Forearm", P(j["hand"]), f"{s}_Middle")]
        for name, _n in FINGERS:
            seq = [f"{s}_{name}", f"{s}_{name}1", f"{s}_{name}2"]
            for k in range(3):
                spec.append((seq[k], f"{s}_Wrist" if k == 0 else seq[k - 1], P(j[f"{name}{k}"]), seq[k + 1] if k < 2 else None))
        spec.append((f"{s}_HandIk", "C_Chest", P(j["hand"]), None))
    spec.append(("WeaponLeft", "C_Chest", P(tuple(a + b for a, b in zip(_joints("L")["hand"], (0.05, 0.0, -0.02)))), None))
    return _skel(spec, twist=twist)


def _world(skel, frame):
    return hrt.world_of(skel.parents, frame)


def _rest_frame(skel):
    return [((0.0, 0.0, 0.0), hrt.IDENTITY)] + list(skel.rest[1:])


class FirstPersonRetargetTests(unittest.TestCase):
    def setUp(self):
        self.fo4, self.sf = toy_fo4(), toy_sf()
        self.rt = fpr.FirstPersonRetargeter(self.fo4, self.sf).prepare()

    def cam_rel(self, skel, w, bone):
        ix = skel.index()
        return tuple(a - b for a, b in zip(w[ix[bone]][0], w[ix["Camera"]][0]))

    def test_coverage_leaves_out_legs_device_and_lists_helpers(self):
        cov = fpr.coverage(self.fo4, self.sf)
        mapped = {p["sf"] for p in cov["pairs"]}
        self.assertFalse(any(n.endswith(("_Thigh", "_Calf", "_Foot", "_Toe")) or n == "C_Hips" for n in mapped))
        un = {u["bone"]: u["why"] for u in cov["fo4_unmapped"]}
        self.assertIn("Pelvis", un)
        self.assertIn("LLeg_Thigh", un)
        self.assertIn("PipboyBone", un)
        self.assertTrue(un["PipboyBone"])
        sf_un = {u["bone"]: u["driven_by"] for u in cov["sf_unmapped"]}
        self.assertIn("rides L_Wrist", sf_un["L_HandIk"])
        self.assertIn("world rotation", sf_un["DirectAt"])
        self.assertEqual(len(cov["pairs"]), len(fpr.FP_MAP))

    def test_scales_from_the_rigs(self):
        self.assertAlmostEqual(self.rt.k_arm, 0.95, places=9)
        self.assertAlmostEqual(self.rt.k_height, 0.95, places=9)

    def test_rest_pose_lands_camera_relative_and_keeps_anatomy(self):
        """FO4 at rest: the Starfield shoulders and wrists come up by `drop` to k x Fallout 4's camera-relative
        place, the camera stays at its base, every mapped single-bone anatomical frame equals Fallout 4's."""
        fr = self.rt.pose(_rest_frame(self.fo4))
        sw, fw = _world(self.sf, fr), self.fo4.rest_world()
        six, fix = self.sf.index(), self.fo4.index()
        self.assertLess(math.dist(sw[six["Camera"]][0], self.sf.rest_world()[six["Camera"]][0]), 1e-9)
        for sb, fb in (("L_Wrist", "LArm_Hand"), ("R_Wrist", "RArm_Hand"), ("L_Biceps", "LArm_UpperArm")):
            want = tuple(x * 0.95 for x in self.cam_rel(self.fo4, fw, fb))
            self.assertLess(math.dist(self.cam_rel(self.sf, sw, sb), want), 1e-6, sb)
        for p in fpr.FP_MAP:
            if len(p.fo4) != 1:
                continue
            a = aa.q_mul(sw[six[p.sf]][1], self.rt.rt.c_sf[p.sf])
            b = aa.q_mul(fw[fix[p.fo4[0]]][1], self.rt.rt.c_fo4[f"{p.sf}<{p.fo4[0]}"])
            self.assertLess(math.degrees(aa.q_angle(a, b)), 1e-4, p.sf)
        self.assertAlmostEqual(max(self.rt.stats["shoulder_shift_m"]), 0.10, places=6)

    def test_posed_arms_and_camera_pitch(self):
        """Random arm / finger rotations and a 16 deg camera pitch: wrists on k x the Fallout 4 hands against the
        camera, wrist and finger frames match, the camera takes Fallout 4's world rotation, the IK helpers sit on the
        wrists and WeaponLeft keeps its base offset."""
        rng = random.Random(7)
        fix, six = self.fo4.index(), self.sf.index()
        fr = _rest_frame(self.fo4)
        for i, n in enumerate(self.fo4.names):
            if n.startswith(("LArm", "RArm")) or n in ("Spine2", "Chest"):
                axis = tuple(rng.uniform(-1, 1) for _ in range(3))
                t, q = fr[i]
                fr[i] = (t, aa.q_norm(aa.q_mul(q, aa.q_from_axis_angle(axis, math.radians(rng.uniform(-12, 12))))))
        ci = fix["Camera"]
        fr[ci] = (fr[ci][0], aa.q_norm(aa.q_mul(aa.q_from_axis_angle((1, 0, 0), math.radians(-16)), fr[ci][1])))
        out = self.rt.pose(fr)
        sw, fw = _world(self.sf, out), _world(self.fo4, fr)
        self.assertLess(aa.q_angle(sw[six["Camera"]][1], fw[ci][1]), 1e-9)
        self.assertEqual(max(self.rt.stats["ik_miss_m"]), 0.0)
        for sb, fb in (("L_Wrist", "LArm_Hand"), ("R_Wrist", "RArm_Hand")):
            want = tuple(x * 0.95 for x in self.cam_rel(self.fo4, fw, fb))
            self.assertLess(math.dist(self.cam_rel(self.sf, sw, sb), want), 1e-6, sb)
        for p in fpr.FP_MAP:
            if p.chain.endswith("_fingers") or p.sf.endswith("_Wrist"):
                a = aa.q_mul(sw[six[p.sf]][1], self.rt.rt.c_sf[p.sf])
                b = aa.q_mul(fw[fix[p.fo4[0]]][1], self.rt.rt.c_fo4[f"{p.sf}<{p.fo4[0]}"])
                self.assertLess(math.degrees(aa.q_angle(a, b)), 1e-4, p.sf)
        for c, w in (("L_HandIk", "L_Wrist"), ("R_HandIk", "R_Wrist")):
            self.assertLess(math.dist(sw[six[c]][0], sw[six[w]][0]), 1e-9)
        base_off = self.rt.attach_offsets["WeaponLeft"]
        got = hrt.relative_transform(sw, six["L_Wrist"], six["WeaponLeft"])
        self.assertLess(math.dist(got[0], base_off[0]), 1e-9)
        self.assertLess(aa.q_angle(sw[six["DirectAt"]][1], self.rt.hold_world["DirectAt"]), 1e-9)

    def test_camera_translation_and_its_switch(self):
        fix, six = self.fo4.index(), self.sf.index()
        fr = _rest_frame(self.fo4)
        ci = fix["Camera"]
        fr[ci] = (tuple(a + b for a, b in zip(fr[ci][0], (0.0, 0.2, -0.3))), fr[ci][1])
        base_cam = self.sf.rest_world()[six["Camera"]][0]
        sw = _world(self.sf, self.rt.pose(fr))
        want = tuple(a + b * 0.95 for a, b in zip(base_cam, (0.0, 0.2, -0.3)))
        self.assertLess(math.dist(sw[six["Camera"]][0], want), 1e-9)
        locked = fpr.FirstPersonRetargeter(self.fo4, self.sf, camera_translation=False).prepare()
        sw = _world(self.sf, locked.pose(fr))
        self.assertLess(math.dist(sw[six["Camera"]][0], base_cam), 1e-9)

    def test_unreachable_wrist_is_reported(self):
        fix = self.fo4.index()
        fr = _rest_frame(self.fo4)
        i = fix["LArm_ForeArm1"]
        fr[i] = (tuple(x * 3.0 for x in fr[i][0]), fr[i][1])           # a stretched Fallout 4 upper arm
        self.rt.pose(fr)
        self.assertGreater(max(self.rt.stats["ik_miss_m"]), 0.1)

    def test_base_pose_is_used_for_unmapped_bones(self):
        six = self.sf.index()
        t, q = self.sf.rest[six["DirectAt"]]
        base = {"WeaponLeft": ((0.3, 0.2, 0.1), hrt.IDENTITY)}
        rt = fpr.FirstPersonRetargeter(self.fo4, self.sf, base).prepare()
        bw = hrt.world_of(self.sf.parents, rt.base_frame())
        self.assertEqual(rt.attach_offsets["WeaponLeft"], hrt.relative_transform(bw, six["L_Wrist"], six["WeaponLeft"]))
        with self.assertRaises(hrt.RetargetError):
            fpr.FirstPersonRetargeter(self.fo4, self.sf, {"NoSuchBone": (t, q)}).prepare()

    def test_missing_bones_raise(self):
        sf = toy_sf()
        sf.names[sf.names.index("L_Wrist")] = "L_Hand"
        with self.assertRaises(hrt.RetargetError):
            fpr.FirstPersonRetargeter(self.fo4, sf).prepare()

    def test_camera_space_axes(self):
        w = [((0.0, 0.0, 0.0), hrt.IDENTITY), ((0.0, 0.0, 1.7), _qx(90)), ((0.1, 0.5, 1.6), hrt.IDENTITY)]
        r = fpr.camera_space(w, 1, 2)
        for got, want in zip(r, (0.1, 0.5, -0.1)):
            self.assertAlmostEqual(got, want, places=9)


def _stretched(fo4, amount, pitch_deg=0.0):
    """The toy Fallout 4 rest frame with both collarbones translated `amount` m outwards (as the real Pip-Boy clips
    do, about 0.20 m) and the camera pitched."""
    fix = fo4.index()
    fr = _rest_frame(fo4)
    cw = hrt.world_of(fo4.parents, fr)[fix["Chest"]][1]
    for side, sx in (("L", -1.0), ("R", 1.0)):
        i = fix[f"{side}Arm_Collarbone"]
        t, q = fr[i]
        fr[i] = (tuple(a + b for a, b in zip(t, aa.q_rotate(aa.q_conj(cw), (sx * amount, 0.0, 0.0)))), q)
    if pitch_deg:
        ci = fix["Camera"]
        fr[ci] = (fr[ci][0], aa.q_norm(aa.q_mul(aa.q_from_axis_angle((1, 0, 0), math.radians(pitch_deg)), fr[ci][1])))
    return fr


class PipboyModeTests(unittest.TestCase):
    """P2 Pip-Boy mode on the toy rigs; the toy Starfield rest pose stands in for the vanilla examine-watch hold."""

    def setUp(self):
        self.fo4, self.sf = toy_fo4(), toy_sf()
        rest = _rest_frame(self.sf)
        self.mode = fpr.PipboyMode.from_vanilla(self.sf, rest, [rest, rest], 0.5)
        self.rt = fpr.FirstPersonRetargeter(self.fo4, self.sf, pipboy=self.mode).prepare()
        self.plain = fpr.FirstPersonRetargeter(self.fo4, self.sf).prepare()
        self.six, self.fix = self.sf.index(), self.fo4.index()

    def cs(self, skel, w, bone):
        return fpr.camera_space(w, skel.index()["Camera"], skel.index()[bone])

    def test_from_vanilla_reads_the_hold(self):
        w = self.sf.rest_world()
        sh = fpr._mid(self.cs(self.sf, w, "L_Biceps"), self.cs(self.sf, w, "R_Biceps"))
        el = tuple(a - b for a, b in zip(self.cs(self.sf, w, "L_Forearm"), self.cs(self.sf, w, "L_Biceps")))
        for got, want in zip(self.mode.shoulder_centre_cam + self.mode.elbow_offset_cam, sh + el):
            self.assertAlmostEqual(got, want, places=9)
        self.assertEqual(sorted(self.mode.body_cam), sorted(fpr.BODY_SF))
        with self.assertRaises(hrt.RetargetError):
            fpr.PipboyMode.from_vanilla(self.sf, _rest_frame(self.sf), [], 0.5)

    def test_sigma_follows_the_collarbone_stretch(self):
        for amount, want in ((0.0, 0.0), (0.1005, 0.5), (0.201, 1.0), (0.3, 1.0)):
            self.assertAlmostEqual(self.rt.pipboy_weight(_stretched(self.fo4, amount)), want, places=6)
        self.assertEqual(self.plain.pipboy_weight(_stretched(self.fo4, 0.201)), 0.0)

    def test_no_stretch_is_the_p1_solver_exactly(self):
        rng = random.Random(3)
        fr = _rest_frame(self.fo4)
        for i, n in enumerate(self.fo4.names):
            if n.startswith(("LArm_U", "LArm_F", "RArm_U", "RArm_F")) or n == "Chest":
                t, q = fr[i]
                axis = tuple(rng.uniform(-1, 1) for _ in range(3))
                fr[i] = (t, aa.q_norm(aa.q_mul(q, aa.q_from_axis_angle(axis, math.radians(rng.uniform(-15, 15))))))
        a, b = self.rt.pose(fr), self.plain.pose(fr)
        self.assertEqual(self.rt.stats["sigma"], [0.0])
        for (ta, qa), (tb, qb) in zip(a, b):
            self.assertLess(math.dist(ta, tb), 1e-12)
            self.assertLess(aa.q_angle(qa, qb), 1e-9)

    def test_full_stretch_keeps_starfields_body_and_scales_the_hands(self):
        """sigma 1 with a 16 deg pitch: the shoulder centre and body sit as in the reference against the camera (P1
        would follow Fallout 4's higher torso), the left wrist is s x k x Fallout 4's hand about the lens, the right
        wrist keeps k x Fallout 4's offset from the left, the elbow bends toward the reference side."""
        fr = _stretched(self.fo4, 0.201, pitch_deg=-16)
        out = self.rt.pose(fr)
        self.assertAlmostEqual(self.rt.stats["sigma"][-1], 1.0, places=9)
        self.assertEqual(max(self.rt.stats["ik_miss_m"]), 0.0)
        sw, fw = _world(self.sf, out), _world(self.fo4, fr)
        six, fix = self.six, self.fix
        sh = fpr._mid(self.cs(self.sf, sw, "L_Biceps"), self.cs(self.sf, sw, "R_Biceps"))
        self.assertLess(math.dist(sh, self.mode.shoulder_centre_cam), 1e-6)
        cq = sw[six["Camera"]][1]
        for b, rel in self.mode.body_cam.items():
            got = aa.q_mul(aa.q_conj(cq), sw[six[b]][1])
            self.assertLess(math.degrees(aa.q_angle(aa.q_norm(got), rel)), 1e-4, b)
        rel = lambda skel, w, b: tuple(x - y for x, y in zip(w[skel.index()[b]][0], w[skel.index()["Camera"]][0]))
        fl, fr_ = rel(self.fo4, fw, "LArm_Hand"), rel(self.fo4, fw, "RArm_Hand")
        want_l = tuple(0.5 * 0.95 * x for x in fl)
        self.assertLess(math.dist(rel(self.sf, sw, "L_Wrist"), want_l), 1e-6)
        want_r = tuple(a + 0.95 * (b - c) for a, b, c in zip(want_l, fr_, fl))
        self.assertLess(math.dist(rel(self.sf, sw, "R_Wrist"), want_r), 1e-6)
        # the elbow lies on the reference elbow's side of the shoulder -> wrist line
        s_, e_, w_ = (self.cs(self.sf, sw, b) for b in ("L_Biceps", "L_Forearm", "L_Wrist"))
        u = tuple(b - a for a, b in zip(s_, w_))
        n = math.sqrt(sum(x * x for x in u))
        u = tuple(x / n for x in u)
        perp = lambda v: tuple(x - u[i] * sum(a * b for a, b in zip(v, u)) for i, x in enumerate(v))
        side = sum(a * b for a, b in zip(perp(tuple(b - a for a, b in zip(s_, e_))), perp(self.mode.elbow_offset_cam)))
        self.assertGreater(side, 0.0)
        # P1 follows Fallout 4's shoulders instead: the toy torso sits `drop` = 0.10 m lower in Starfield
        p1 = _world(self.sf, self.plain.pose(fr))
        sh1 = fpr._mid(self.cs(self.sf, p1, "L_Biceps"), self.cs(self.sf, p1, "R_Biceps"))
        self.assertGreater(math.dist(sh1, self.mode.shoulder_centre_cam), 0.05)

    def test_min_reach_pushes_the_target_along_its_ray(self):
        mode = fpr.PipboyMode.from_vanilla(self.sf, _rest_frame(self.sf), [_rest_frame(self.sf)], 0.5,
                                           min_reach_m=0.30)
        rt = fpr.FirstPersonRetargeter(self.fo4, self.sf, pipboy=mode).prepare()
        fr = _stretched(self.fo4, 0.201)
        sw, base = _world(self.sf, rt.pose(fr)), _world(self.sf, self.rt.pose(fr))
        a, b = self.cs(self.sf, sw, "L_Wrist"), self.cs(self.sf, base, "L_Wrist")
        self.assertGreater(math.hypot(*a), math.hypot(*b) + 0.01)            # farther away ...
        cos = sum(x * y for x, y in zip(a, b)) / (math.hypot(*a) * math.hypot(*b))
        self.assertGreater(cos, 1 - 1e-9)                                     # ... on the same ray
        self.assertAlmostEqual(math.dist(sw[self.six["L_Wrist"]][0], sw[self.six["L_Biceps"]][0]), 0.30, places=6)

    def test_fo4_shoulders_put_each_shoulder_on_fallout4s_by_its_clavicle(self):
        """(f), raise port 1 variant B: at sigma 1 each Starfield shoulder joint sits on Fallout 4's (stretched) shoulder
        joint scaled about the lens by hold_scale x k_arm, the move is carried by the clavicle's translation, the body
        keeps the reference hold, and the wrist still lands on its target. The toy k_arm is 0.95, so hold_scale 1 / 0.95
        is Fallout 4's own geometry about the lens."""
        mode = fpr.PipboyMode(self.mode.body_cam, self.mode.shoulder_centre_cam, self.mode.elbow_offset_cam, 1 / 0.95,
                              fo4_shoulders=True)
        rt = fpr.FirstPersonRetargeter(self.fo4, self.sf, pipboy=mode).prepare()
        self.assertTrue(rt.report["pipboy"]["fo4_shoulders"])
        fr = _stretched(self.fo4, 0.201, pitch_deg=-16)
        out = rt.pose(fr)
        sw, fw = _world(self.sf, out), _world(self.fo4, fr)
        for sb, fb in (("L_Biceps", "LArm_UpperArm"), ("R_Biceps", "RArm_UpperArm")):
            self.assertLess(math.dist(self.cs(self.sf, sw, sb), self.cs(self.fo4, fw, fb)), 1e-6, sb)
        p2 = self.rt.pose(fr)                                             # the same frame without (f)
        six = self.six
        for c in ("L_Clavicle", "R_Clavicle"):
            self.assertGreater(math.dist(out[six[c]][0], p2[six[c]][0]), 0.05, c)
        for b in ("C_Chest", "C_Head", "COM"):
            self.assertLess(math.dist(out[six[b]][0], p2[six[b]][0]), 1e-9, b)
            self.assertLess(aa.q_angle(out[six[b]][1], p2[six[b]][1]), 1e-9, b)
        self.assertEqual(len(rt.stats["clavicle_stretch_m"]), 2)
        want_l = self.cs(self.fo4, fw, "LArm_Hand")
        self.assertLess(math.dist(self.cs(self.sf, sw, "L_Wrist"), want_l), 1e-6)

    def test_fo4_shoulders_change_nothing_without_the_stretch(self):
        mode = fpr.PipboyMode(self.mode.body_cam, self.mode.shoulder_centre_cam, self.mode.elbow_offset_cam, 1 / 0.95,
                              fo4_shoulders=True)
        rt = fpr.FirstPersonRetargeter(self.fo4, self.sf, pipboy=mode).prepare()
        fr = _rest_frame(self.fo4)
        a, b = rt.pose(fr), self.plain.pose(fr)
        self.assertEqual(rt.stats["sigma"], [0.0])
        self.assertNotIn("clavicle_stretch_m", rt.stats)
        for (ta, qa), (tb, qb) in zip(a, b):
            self.assertLess(math.dist(ta, tb), 1e-12)
            self.assertLess(aa.q_angle(qa, qb), 1e-9)

    def test_prepare_checks_the_mode(self):
        bad = fpr.PipboyMode(dict(self.mode.body_cam, NoSuchBone=hrt.IDENTITY), (0, 0, 0), (0, 0, 0), 0.5)
        with self.assertRaises(hrt.RetargetError):
            fpr.FirstPersonRetargeter(self.fo4, self.sf, pipboy=bad).prepare()
        bad = fpr.PipboyMode(self.mode.body_cam, (0, 0, 0), (0, 0, 0), 0.5, stretch_bone="NoSuchBone")
        with self.assertRaises(hrt.RetargetError):
            fpr.FirstPersonRetargeter(self.fo4, self.sf, pipboy=bad).prepare()
        bad = fpr.PipboyMode(self.mode.body_cam, (0, 0, 0), (0, 0, 0), 0.0)
        with self.assertRaises(hrt.RetargetError):
            fpr.FirstPersonRetargeter(self.fo4, self.sf, pipboy=bad).prepare()


class GeometryHelperTests(unittest.TestCase):
    def test_ik_pole_matches_two_bone_ik_and_bends_toward_the_pole(self):
        hip, knee, ankle, tgt = (0, 0, 0), (0.1, 0.25, 0.0), (0.0, 0.5, 0.0), (0.0, 0.3, 0.1)
        a, b = hrt.two_bone_ik(hip, knee, ankle, tgt), fpr.two_bone_ik_pole(hip, knee, ankle, tgt, knee)
        for x, y in zip(a[:2], b[:2]):
            self.assertLess(math.dist(x, y), 1e-12)
        k, reached, miss = fpr.two_bone_ik_pole(hip, knee, ankle, tgt, (-1.0, 0.1, 0.0))
        self.assertLess(k[0], 0.0)
        self.assertEqual(miss, 0.0)
        self.assertAlmostEqual(math.dist(hip, k), math.dist(hip, knee), places=9)
        self.assertAlmostEqual(math.dist(k, reached), math.dist(knee, ankle), places=9)
        self.assertLess(math.dist(reached, tgt), 1e-9)

    def test_keep_reach(self):
        cam, sh = (0.0, 0.0, 0.0), (-0.17, 0.05, -0.25)
        far = (0.0, 0.3, -0.05)
        self.assertEqual(fpr.keep_reach(cam, far, sh, 0.2), far)
        near = (-0.15, 0.06, -0.28)
        got = fpr.keep_reach(cam, near, sh, 0.2)
        self.assertAlmostEqual(math.dist(got, sh), 0.2, places=9)
        n0, n1 = math.hypot(*near), math.hypot(*got)
        self.assertGreater(n1, n0)
        for x, y in zip(near, got):
            self.assertAlmostEqual(x / n0, y / n1, places=9)
        self.assertEqual(fpr.keep_reach(cam, near, sh, 0.0), near)

    def test_cam_to_model_inverts_camera_space(self):
        q = aa.q_norm(aa.q_mul(aa.q_from_axis_angle((1, 0, 0), math.radians(-16)), _qx(90)))
        w = [((0.0, 0.0, 0.0), hrt.IDENTITY), ((0.0, 0.0, 1.6), q)]
        v = (0.07, 0.49, -0.045)
        p = tuple(a + b for a, b in zip(w[1][0], fpr.cam_to_model(q, v)))
        w.append((p, hrt.IDENTITY))
        for got, want in zip(fpr.camera_space(w, 1, 2), v):
            self.assertAlmostEqual(got, want, places=9)

    def test_smoothstep(self):
        self.assertEqual([fpr.smoothstep(x) for x in (-1, 0, 0.5, 1, 2)], [0.0, 0.0, 0.5, 1.0, 1.0])


class EaseTests(unittest.TestCase):
    def _clip(self, n):
        return [[((0.0, 0.0, 0.0), hrt.IDENTITY), ((1.0, 0.1 * f, 0.0), aa.q_from_axis_angle((0, 0, 1), math.radians(10 * f)))]
                for f in range(n)]

    def test_ends_land_on_the_pose_and_the_middle_is_kept(self):
        clip = self._clip(20)
        pose0 = [((0.0, 0.0, 0.0), hrt.IDENTITY), ((1.0, -1.0, 0.5), aa.q_from_axis_angle((1, 0, 0), math.radians(170)))]
        out = fpr.ease_ends(clip, pose0, 6, 8)
        for f in (0, 19):
            self.assertEqual(fpr.seam([-1, 0], out[f], pose0), {"rot_deg": 0.0, "pos_m": 0.0})
        for f in range(6, 12):
            self.assertEqual(out[f], clip[f])
        w = fpr.ease_weights(20, 6, 8)
        self.assertEqual((w[0], w[3], w[6], w[11], w[19]), (0.0, 0.5, 1.0, 1.0, 0.0))
        self.assertTrue(all(a <= b for a, b in zip(w[:7], w[1:7])))
        self.assertAlmostEqual(out[3][1][0][1], (-1.0 + 0.3) / 2, places=9)
        with self.assertRaises(hrt.RetargetError):
            fpr.ease_weights(10, 6, 8)
        with self.assertRaises(hrt.RetargetError):
            fpr.ease_ends(clip, pose0[:1], 2, 2)

    def test_retargeter_ease_keeps_helpers_on_the_wrists(self):
        fo4, sf = toy_fo4(), toy_sf()
        rt = fpr.FirstPersonRetargeter(fo4, sf).prepare()
        frames = rt.retarget([_stretched(fo4, 0.0, pitch_deg=-10 * k) for k in range(8)])
        pose0 = [((0.0, 0.0, 0.0), hrt.IDENTITY)] + list(sf.rest[1:])
        six = sf.index()
        for fr in rt.ease_ends(frames, pose0, 3, 3):
            w = _world(sf, fr)
            for c, wr in (("L_HandIk", "L_Wrist"), ("R_HandIk", "R_Wrist")):
                self.assertLess(math.dist(w[six[c]][0], w[six[wr]][0]), 1e-9)


class SequenceTests(unittest.TestCase):
    def _clip(self, n, angle0, step):
        return [[((0.0, 0.0, 0.0), hrt.IDENTITY), ((1.0, 0.0, 0.0), aa.q_from_axis_angle((0, 0, 1), math.radians(angle0 + step * f)))]
                for f in range(n)]

    def test_join_skip_and_blend(self):
        a, b = self._clip(3, 0, 10), self._clip(4, 50, 10)
        self.assertEqual(len(fpr.join(a, b)), 7)
        self.assertEqual(len(fpr.join(a, b, skip_first=True)), 6)
        j = fpr.join(a, b, blend=1)
        # b[0] at 50 deg eased halfway from a[-1] at 20 deg: 35 deg
        self.assertAlmostEqual(math.degrees(aa.q_angle(j[3][1][1], hrt.IDENTITY)), 35.0, places=6)
        self.assertAlmostEqual(math.degrees(aa.q_angle(j[4][1][1], hrt.IDENTITY)), 60.0, places=6)
        s = fpr.seam([-1, 0], a[-1], b[0])
        self.assertAlmostEqual(s["rot_deg"], 30.0, places=3)
        with self.assertRaises(hrt.RetargetError):
            fpr.join([], b)

    def test_fit_length(self):
        a = self._clip(3, 0, 10)
        self.assertEqual(len(fpr.fit_length(a, 2)), 2)
        f = fpr.fit_length(a, 5)
        self.assertEqual(len(f), 5)
        self.assertEqual(f[4], a[2])


class StageHelperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import stage_fp_p1 as st
        cls.st = st

    def test_plans(self):
        st = self.st
        plan = st.sequence_plan(st.P1A, 27, 1201, 21, 0, target=166)
        self.assertEqual(st.plan_frames(plan), 166)
        self.assertEqual([p["clip"] for p in plan], ["pipboyUp", "pipboyIdle", "pipboyDown"])
        self.assertEqual(plan[1]["first"], 1)
        with self.assertRaises(st.P1Error):
            st.sequence_plan(st.P1A, 150, 1201, 21, 0, target=166)
        plan = st.sequence_plan(st.P1B, 27, 1201, 21, 581)
        self.assertEqual(st.plan_frames(plan), 602)

    def test_variants_do_not_collide_and_bats_follow_the_rule(self):
        st = self.st
        a, b = st.P1A, st.P1B
        self.assertNotEqual(a.plugin, b.plugin)
        self.assertTrue(a.main_ba2.endswith(" - Main.ba2"))
        self.assertFalse(set(a.bats) & set(b.bats))
        for v in (a, b):
            import stage_ra2_handy as ra2
            ra2.validate_bats(v.bats)
            self.assertTrue(all("player.playidle idleexaminewatch" in t or "sgtm 1" in t for t in v.bats.values()))
            cfg = st.probe_config(v, {**{v.plugin: "1" * 64, v.main_ba2: "2" * 64}, **{"bat\\" + f: "3" * 64 for f in v.bats}})
            self.assertEqual(cfg["conflicts"], [o.plugin for o in (a, b) if o is not v])
            roots = {f["dest"]: f["root"] for f in cfg["install_files"]}
            self.assertEqual(roots[v.plugin], "data")
            self.assertTrue(all(roots[f] == "game" for f in v.bats))

    def test_p2_variants_conflict_with_every_other_override(self):
        import stage_fp_p2 as s2
        import stage_ra2_handy as ra2
        st = self.st
        everyone = list(st.VARIANTS.values()) + list(s2.VARIANTS.values())
        self.assertEqual(len({v.plugin for v in everyone}), 4)
        self.assertEqual(len({v.stage for v in everyone}), 4)
        self.assertEqual(sum(len(v.bats) for v in everyone), len({b for v in everyone for b in v.bats}))
        for v in s2.VARIANTS.values():
            ra2.validate_bats(v.bats)
            self.assertTrue(v.plugin.startswith("FO4SF_P2") and v.plugin.endswith(".esm"))
            cfg = st.probe_config(v, {**{v.plugin: "1" * 64, v.main_ba2: "2" * 64}, **{"bat\\" + f: "3" * 64 for f in v.bats}},
                                  s2.FAMILY)
            self.assertEqual(cfg["conflicts"], sorted(o.plugin for o in everyone if o is not v))
            n = st.plan_frames(st.sequence_plan(v, 27, 1201, 21, 581, target=166))
            self.assertEqual(n, {"raise": 166, "pickup": 602}[v.kind])
            self.assertTrue(all(0 <= f < n for f in s2.KEY_FRAMES[v.name]))
            self.assertLessEqual(sum(s2.EASE[v.name]), n)
        self.assertEqual(st.probe_config(st.P1A, {st.P1A.plugin: "1", st.P1A.main_ba2: "2",
                                                   **{"bat\\" + f: "3" for f in st.P1A.bats}})["conflicts"], [st.P1B.plugin])

    def test_p2_pure_helpers(self):
        import stage_fp_p2 as s2
        self.assertAlmostEqual(s2.hold_scale(0.497), 0.235 / 0.497)
        with self.assertRaises(self.st.P1Error):
            s2.hold_scale(0.0)
        plan = self.st.sequence_plan(s2.P2A, 27, 1201, 21, 0, target=166)
        self.assertEqual([s2.piece_of(plan, f) for f in (0, 26, 27, 144, 145, 165)],
                         ["pipboyUp 0", "pipboyUp 26", "pipboyIdle 1", "pipboyIdle 118", "pipboyDown 0", "pipboyDown 20"])
        with self.assertRaises(self.st.P1Error):
            s2.piece_of(plan, 166)
        d = s2.view_angles((0.07, 0.49, -0.045))
        self.assertEqual((d["dist_m"], d["right_cm"], d["up_cm"]), (0.497, 7.0, -4.5))
        self.assertAlmostEqual(d["off_axis_deg"], 9.6, places=1)
        self.assertAlmostEqual(s2._seg_near((-1.0, 1.0, 0.0), (1.0, 1.0, 0.0)), 1.0, places=9)
        self.assertAlmostEqual(s2._angle_to_view((0, 0, 0), (1.0, 0.0, 0.0)), 90.0, places=9)

    def test_bone_map_md_lists_everything(self):
        cov = fpr.coverage(toy_fo4(), toy_sf())
        md = self.st.bone_map_md(cov, {"k_arm": 0.95, "k_height": 0.95})
        for p in cov["pairs"]:
            self.assertIn(f"| {p['sf']} |", md)
        for u in cov["fo4_unmapped"]:
            self.assertIn(f"| {u['bone']} |", md)


POWERSHELL = shutil.which("powershell")


@unittest.skipUnless(POWERSHELL and os.name == "nt", "Windows PowerShell not available")
class InstallScriptTests(unittest.TestCase):
    """install.ps1 / uninstall.ps1 against a fake game folder and a fake Plugins.txt (made-up files only)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fp-probe-test-"))
        self.game, self.stage, self.local = self.tmp / "game", self.tmp / "stage", self.tmp / "local"
        (self.game / "Data").mkdir(parents=True)
        (self.game / "Starfield.exe").write_bytes(b"")
        self.stage.mkdir()
        (self.stage / "bat").mkdir()
        self.local.mkdir()
        files = {"FO4SF_TestProbe.esm": b"TES4 fake", "FO4SF_TestProbe - Main.ba2": b"BTDX fake", "bat\\tt1.txt": b"sgtm 1\r\n"}
        for rel, raw in files.items():
            (self.stage / Path(*rel.split("\\"))).write_bytes(raw)
        import hashlib
        cfg = {"probe": "fp-anim-test", "plugin": "FO4SF_TestProbe.esm", "ba2": "FO4SF_TestProbe - Main.ba2",
               "conflicts": ["FO4SF_OtherProbe.esm"],
               "install_files": [{"src": "FO4SF_TestProbe.esm", "root": "data", "dest": "FO4SF_TestProbe.esm"},
                                 {"src": "FO4SF_TestProbe - Main.ba2", "root": "data", "dest": "FO4SF_TestProbe - Main.ba2"},
                                 {"src": "bat\\tt1.txt", "root": "game", "dest": "tt1.txt"}]}
        for f in cfg["install_files"]:
            f["sha256"] = hashlib.sha256(files[f["src"]]).hexdigest()
        (self.stage / "probe.json").write_text(json.dumps(cfg), encoding="utf-8")
        here = ROOT / "scripts" / "probes"
        shutil.copyfile(here / "fp_probe_install.ps1", self.stage / "install.ps1")
        shutil.copyfile(here / "fp_probe_uninstall.ps1", self.stage / "uninstall.ps1")
        self.plugins = self.local / "Plugins.txt"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_ps(self, script, *args):
        r = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(self.stage / script), *args],
                           capture_output=True, text=True, timeout=120)
        if "Starfield is running" in r.stdout:
            self.skipTest("the real game is running on this machine")
        return r

    def install(self):
        return self.run_ps("install.ps1", "-GameDir", str(self.game), "-PluginsTxt", str(self.plugins))

    def test_round_trip_is_byte_exact_with_lf(self):
        original = b"# header\n*SFBGS003.esm\n*Mine.esm\n"
        self.plugins.write_bytes(original)
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.plugins.read_bytes(), original + b"*FO4SF_TestProbe.esm\n")
        self.assertTrue((self.game / "Data" / "FO4SF_TestProbe.esm").exists())
        self.assertTrue((self.game / "tt1.txt").exists())
        receipt = json.loads((self.stage / "receipt.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(len(receipt["files"]), 3)
        self.assertEqual(receipt["plugins_before"]["size"], len(original))
        self.assertEqual(self.install().returncode, 1)                     # already installed
        r = self.run_ps("uninstall.ps1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.plugins.read_bytes(), original)
        self.assertEqual(sorted(p.name for p in (self.game / "Data").iterdir()), [])
        self.assertFalse((self.game / "tt1.txt").exists())
        self.assertEqual(self.run_ps("uninstall.ps1").returncode, 1)       # no receipt left

    def test_refusals_change_nothing(self):
        original = b"*A.esm\r\n*FO4SF_OtherProbe.esm\r\n"
        self.plugins.write_bytes(original)
        r = self.install()                                                  # the other variant is listed
        self.assertEqual(r.returncode, 1)
        self.assertIn("FO4SF_OtherProbe.esm", r.stdout)
        self.assertEqual(self.plugins.read_bytes(), original)
        self.plugins.write_bytes(b"*A.esm\r\n")
        (self.game / "tt1.txt").write_bytes(b"someone else's")
        r = self.install()                                                  # a target exists: never overwritten
        self.assertEqual(r.returncode, 1)
        self.assertEqual((self.game / "tt1.txt").read_bytes(), b"someone else's")
        self.assertEqual(self.plugins.read_bytes(), b"*A.esm\r\n")
        self.assertEqual(list((self.game / "Data").iterdir()), [])

    def test_uninstall_keeps_later_edits_and_changed_files(self):
        self.plugins.write_bytes(b"*A.esm\r\n")
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.plugins.read_bytes(), b"*A.esm\r\n*FO4SF_TestProbe.esm\r\n")
        with self.plugins.open("ab") as fh:
            fh.write(b"*Later.esm\r\n")
        (self.game / "tt1.txt").write_bytes(b"edited")
        r = self.run_ps("uninstall.ps1")
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertEqual(self.plugins.read_bytes(), b"*A.esm\r\n*Later.esm\r\n")
        self.assertEqual((self.game / "tt1.txt").read_bytes(), b"edited")
        self.assertFalse((self.game / "Data" / "FO4SF_TestProbe.esm").exists())


if __name__ == "__main__":
    unittest.main()
