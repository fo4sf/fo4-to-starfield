"""Tests for scripts/probes/stage_pipboy_raise1.py (Pip-Boy raise port 1, D-PIP-22 / D-PIP-25, 5 Dec 2026).

    PYTHONPATH=src python -m unittest tests.test_pipboy_raise1

Made-up records, INI text and archive paths only (no game data). FL-13: every check here is also run on the shapes that
failed before or must never ship (a vanilla clip path, an override record, a CELL / WRLD / REFR as in floor probe 2's
crashing plugin, an INI line other than the arm keys changed) and must refuse them.
"""
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT / "src"), str(ROOT / "scripts" / "probes")):
    if p not in sys.path:
        sys.path.insert(0, p)

from fo4sf.planet import esm  # noqa: E402
import stage_pipboy_raise1 as pr  # noqa: E402

VANILLA_GNAM = "actors\\human\\_1stperson\\animations\\common\\idleexaminewatch.af"


def _template(gnam=VANILLA_GNAM, event="DynamicIdle"):
    """A made-up IDLE shaped like Starfield.esm 000C154F (EDID, DNAM, ENAM, ANAM 8 zero bytes, FNAM 01, GNAM)."""
    return esm.Record(b"IDLE", 0x000C154F, [
        (b"EDID", esm.zbytes("idleexaminewatch")),
        (b"DNAM", esm.zbytes("AnimTextData\\Tables\\Graphs\\Human_1stPersonRoot.agx")),
        (b"ENAM", esm.zbytes(event)),
        (b"ANAM", bytes(8)),
        (b"FNAM", b"\x01"),
        (b"GNAM", esm.zbytes(gnam)),
    ], flags=0, version=581)


def _plugin(records, masters=("Starfield.esm",)):
    w = esm.PluginWriter(list(masters), author="test")
    for r in records:
        w.add(r)
    return w.to_bytes()


INI = (b"; header line\n[FO4SFPipboyMenu]\nStage=2\nKey=0x76\nArm=1\nArmRaiseIdle=idleexaminewatch\nArmRaiseMs=2000\n"
       b"ArmLowerIdle=\nArmLowerEvent=\nArmLowerMs=3500\nArmRetryMs=2000\nCancelCode1=0x1B\n")


class PathTests(unittest.TestCase):
    def test_own_paths(self):
        g = pr.gnam_path("fo4sf_pipboyup")
        self.assertEqual(g, "actors\\human\\_1stperson\\animations\\fo4sf\\pipboy\\fo4sf_pipboyup.af")
        af, afx = pr.archive_paths("fo4sf_pipboyup")
        self.assertEqual(af, "meshes\\" + g)
        self.assertEqual(afx, "meshes\\" + g[:-3] + ".afx")
        pr.check_own_path(g)

    def test_vanilla_and_foreign_paths_refused(self):
        for bad in (VANILLA_GNAM, "actors\\human\\_1stperson\\animations\\fo4sf\\pipboy\\..\\common\\idleexaminewatch.af",
                    "actors\\human\\_1stperson\\animations\\fo4sf\\pipboy\\x.hkx", "meshes\\" + pr.gnam_path("a"),
                    "actors\\human\\_1stperson\\animations\\fo4sf\\pipboy\\Sub\\a.af"):
            with self.assertRaises(pr.RaiseError, msg=bad):
                pr.check_own_path(bad)

    def test_specs_are_distinct_and_own(self):
        specs = pr.CLIPS
        self.assertEqual([s.edid for s in specs], ["FO4SF_PipboyUp", "FO4SF_PipboyIdle", "FO4SF_PipboyDown"])
        self.assertEqual(len({s.stem for s in specs}), 3)
        self.assertEqual(len({s.local_id for s in specs}), 3)
        for s in specs:
            pr.check_own_path(pr.gnam_path(s.stem))
            self.assertRegex(s.edid, r"^[A-Za-z0-9_]{1,96}$")          # the DLL's ArmName rule


class RecordTests(unittest.TestCase):
    def test_idle_copies_the_template_and_changes_only_edid_and_gnam(self):
        t = _template()
        g = pr.gnam_path("fo4sf_pipboyup")
        r = pr.idle_record(t, 0x01000800, "FO4SF_PipboyUp", g)
        self.assertEqual(r.sig, b"IDLE")
        self.assertEqual((r.formid, r.flags, r.version, r.vc, r.unknown), (0x01000800, t.flags, t.version, t.vc, t.unknown))
        self.assertEqual([s for s, _ in r.subs], [s for s, _ in t.subs])
        for (s, d), (_, d0) in zip(r.subs, t.subs):
            if s == b"EDID":
                self.assertEqual(d, esm.zbytes("FO4SF_PipboyUp"))
            elif s == b"GNAM":
                self.assertEqual(d, esm.zbytes(g))
            else:
                self.assertEqual(d, d0, s)
        self.assertEqual(t.get(b"GNAM"), esm.zbytes(VANILLA_GNAM), "the template is not changed")

    def test_idle_refuses_a_vanilla_path_a_wrong_template_and_a_master_id(self):
        g = pr.gnam_path("fo4sf_pipboyup")
        with self.assertRaises(pr.RaiseError):
            pr.idle_record(_template(), 0x01000800, "FO4SF_PipboyUp", VANILLA_GNAM)
        with self.assertRaises(pr.RaiseError):
            pr.idle_record(_template(event="pipboyOpen"), 0x01000800, "FO4SF_PipboyUp", g)
        with self.assertRaises(pr.RaiseError):
            pr.idle_record(_template(), 0x000C154F, "FO4SF_PipboyUp", g)    # Starfield.esm's own id: an override
        with self.assertRaises(pr.RaiseError):
            pr.idle_record(_template(), 0x01000800, "FO4SF Pipboy Up", g)   # not an ArmName

    def test_plugin_with_the_three_idles_passes_the_check(self):
        raw = pr.plugin_bytes(_template(), pr.CLIPS)
        rep = pr.check_plugin(raw, {s.edid: pr.gnam_path(s.stem) for s in pr.CLIPS})
        self.assertEqual(rep["masters"], ["Starfield.esm"])
        self.assertEqual([(r["sig"], r["new"]) for r in rep["records"]], [("IDLE", True)] * 3)
        self.assertEqual(rep["groups"], [(0, "IDLE")])
        self.assertTrue(rep["esm_flag"])
        hedr = esm.Record.parse(raw, 0).get(b"HEDR")
        self.assertEqual(struct.unpack("<fII", hedr)[1:], (4, 0x803))     # 3 records + 1 group; next id

    def test_check_refuses_the_shapes_that_must_never_ship(self):
        g = {s.edid: pr.gnam_path(s.stem) for s in pr.CLIPS}
        good = [pr.idle_record(_template(), 0x01000800 | s.local_id, s.edid, pr.gnam_path(s.stem)) for s in pr.CLIPS]
        cell = esm.Record(b"CELL", 0x00000CF0, [(b"XCLC", bytes(12))])
        wrld = esm.Record(b"WRLD", 0x01000803, [(b"EDID", esm.zbytes("W"))])
        refr = esm.Record(b"REFR", 0x01000804, [(b"NAME", struct.pack("<I", 0x21))])
        override = _template()                                             # 000C154F: Starfield.esm's own record
        missing = good[:2]
        wrong_path = good[:2] + [pr.idle_record(_template(), 0x01000802, "FO4SF_PipboyDown", pr.gnam_path("other"))]
        for name, recs in (("cell", good + [cell]), ("wrld", good + [wrld]), ("refr", good + [refr]),
                           ("override", good + [override]), ("missing", missing), ("wrong path", wrong_path),
                           ("none", [])):
            with self.assertRaises(pr.RaiseError, msg=name):
                pr.check_plugin(_plugin(recs), g)
        with self.assertRaises(pr.RaiseError, msg="two masters"):
            pr.check_plugin(_plugin(good, masters=("Starfield.esm", "FO4SFCoreValues.esm")), g)
        with self.assertRaises(pr.RaiseError, msg="not a plugin"):
            pr.check_plugin(b"BTDX" + bytes(40), g)


class AfxTests(unittest.TestCase):
    TEMPLATE = (b"<root>\r\n\t<is_state>1</is_state>\r\n\t<tag>IdleExamineWatch</tag>\r\n\t<filename>IdleExamineWatch.af"
                b"</filename>\r\n\t<flags>\r\n\t\t<flag>Animation Driven</flag>\r\n\t</flags>\r\n</root>")

    def test_afx_keeps_the_template_flags_and_adds_events(self):
        raw = pr.afx_bytes("FO4SF_PipboyUp", "FO4SF_PipboyUp.af", 166, ((26, "pipboyOpened"),), self.TEMPLATE)
        self.assertIn(b"<tag>FO4SF_PipboyUp</tag>", raw)
        self.assertIn(b"<filename>FO4SF_PipboyUp.af</filename>", raw)
        self.assertIn(b"<flag>Animation Driven</flag>", raw)
        self.assertIn(b"<frame>26</frame><name>pipboyOpened</name>", raw)
        self.assertNotIn(b"IdleExamineWatch", raw)

    def test_afx_refuses_events_outside_the_clip_and_unknown_names(self):
        with self.assertRaises(pr.RaiseError):
            pr.afx_bytes("T", "T.af", 21, ((21, "pipboyClosed"),), self.TEMPLATE)
        with self.assertRaises(pr.RaiseError):
            pr.afx_bytes("T", "T.af", 21, ((5, "SoundPlay.UIPipBoyAccessDown"),), self.TEMPLATE)


class PlanTests(unittest.TestCase):
    def test_plans_from_fallout4_frame_counts(self):
        n = {"pipboyUp": 27, "pipboyIdle": 1201, "pipboyDown": 21}
        got = {s.key: pr.plan_frames(s.plan) for s in pr.CLIPS}
        self.assertEqual(got, {"up": 166, "idle": 1201, "down": 21})
        for s in pr.CLIPS:
            for clip, first, last in s.plan:
                self.assertTrue(0 <= first <= last < n[clip], (s.key, clip, first, last))
            for f, _name in s.events:
                self.assertLess(f, pr.plan_frames(s.plan))

    def test_fallout4_timings(self):
        # pipboyOpened: the exit event of FO4's pipboyUp state, at its clip's end (26 / 30 s); pipboyClosed: the exit of
        # PipboyRoot on pipboyDown's ReevaluateGraphState trigger 0.3 s before its end (0.3667 s, frame 11)
        self.assertEqual(pr.UP.events, ((26, "pipboyOpened"),))
        self.assertEqual(pr.DOWN.events, ((11, "pipboyClosed"),))
        self.assertEqual(pr.FO4_OPENED_MS, 867)
        self.assertEqual(pr.FO4_CLOSED_MS, 367)
        self.assertGreaterEqual(pr.ARM_RAISE_MS, pr.FO4_OPENED_MS)
        self.assertLessEqual(pr.ARM_RAISE_MS - pr.FO4_OPENED_MS, 34)          # at most one frame later
        self.assertGreaterEqual(pr.ARM_LOWER_MS, pr.FO4_CLOSED_MS)
        self.assertLessEqual(pr.ARM_LOWER_MS - pr.FO4_CLOSED_MS, 34)

    def test_variant_scales(self):
        self.assertAlmostEqual(pr.variant_scale("A", fo4_hold_raw_m=0.50, k_arm=0.98), 0.235 / (0.98 * 0.50))
        self.assertAlmostEqual(pr.variant_scale("B", fo4_hold_raw_m=0.50, k_arm=0.98), 1 / 0.98)
        with self.assertRaises(pr.RaiseError):
            pr.variant_scale("C", fo4_hold_raw_m=0.50, k_arm=0.98)


class IniTests(unittest.TestCase):
    CHANGES = {"ArmRaiseIdle": "FO4SF_PipboyUp", "ArmRaiseMs": "900", "ArmLowerIdle": "FO4SF_PipboyDown",
               "ArmLowerMs": "400"}

    def test_only_the_arm_keys_change_and_every_other_byte_stays(self):
        new = pr.arm_ini(INI, self.CHANGES)
        self.assertEqual(pr.ini_diff(INI, new), sorted(self.CHANGES))
        v = pr.ini_values(new)
        self.assertEqual(v["ArmRaiseIdle"], "FO4SF_PipboyUp")
        self.assertEqual(v["ArmLowerEvent"], "")
        old_lines, new_lines = INI.split(b"\n"), new.split(b"\n")
        self.assertEqual(len(old_lines), len(new_lines))
        for a, b in zip(old_lines, new_lines):
            if a.split(b"=", 1)[0].decode() not in self.CHANGES:
                self.assertEqual(a, b)

    def test_crlf_is_kept(self):
        crlf = INI.replace(b"\n", b"\r\n")
        new = pr.arm_ini(crlf, self.CHANGES)
        self.assertEqual(new.count(b"\r\n"), crlf.count(b"\r\n"))
        self.assertEqual(pr.ini_diff(crlf, new), sorted(self.CHANGES))

    def test_refusals(self):
        with self.assertRaises(pr.RaiseError):
            pr.arm_ini(INI, {"Stage": "3"})                                 # not an arm key
        with self.assertRaises(pr.RaiseError):
            pr.arm_ini(INI.replace(b"ArmLowerMs=3500\n", b""), self.CHANGES)  # key missing
        with self.assertRaises(pr.RaiseError):
            pr.arm_ini(INI + b"ArmRaiseMs=1\n", self.CHANGES)                # key twice
        with self.assertRaises(pr.RaiseError):
            pr.arm_ini(INI, {"ArmRaiseMs": "7000"})                          # over the DLL's 6000 ms
        with self.assertRaises(pr.RaiseError):
            pr.arm_ini(INI, {"ArmLowerIdle": "FO4SF_PipboyDown", "ArmLowerEvent": "ActionInterrupt"})  # both lowers

    def test_staged_rows_change_only_arm_keys(self):
        for name, ch in pr.INI_ROWS.items():
            new = pr.arm_ini(INI, ch)
            self.assertTrue(set(pr.ini_diff(INI, new)) <= set(pr.ARM_KEYS), name)
            v = pr.ini_values(new)
            self.assertEqual(v["ArmLowerIdle"], pr.DOWN.edid, name)
            self.assertEqual(v["ArmLowerEvent"], "", name)
            self.assertEqual(v["ArmRetryMs"], "2000", name)
        self.assertEqual(pr.ini_values(pr.arm_ini(INI, pr.INI_ROWS["main"]))["ArmRaiseIdle"], pr.UP.edid)
        self.assertEqual(pr.ini_values(pr.arm_ini(INI, pr.INI_ROWS["stills"]))["ArmRaiseIdle"], pr.IDLE.edid)
        self.assertFalse(pr.IDLE.events, "the stills hold clip carries no pipboyOpened: the timer opens the screen")

    def test_diff_sees_a_changed_other_key(self):
        bad = INI.replace(b"Key=0x76", b"Key=0x77")
        self.assertEqual(pr.ini_diff(INI, bad), ["Key"])


if __name__ == "__main__":
    unittest.main()
