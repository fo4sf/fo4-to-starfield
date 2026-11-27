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
