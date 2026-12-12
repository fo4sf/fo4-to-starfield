"""Unit tests for Phase 3 Port-First (D-RULE-11) Power Armor candidate.

Verifies:
  - Add-only main ESM invariant (0 Starfield overrides in FO4SFPowerArmorPort.esm)
  - Exact 4-DFOB companion patch invariant (0005C254, 0022BC97, 00140C44, 0015503E)
  - Raw Starfield.esm 0x2EF..0x388 BPTD limb & foot keys (check.md A9)
  - All 5 PA subsystems (frame+battery insert, entry/exit, HUD hand-off FL-11/FL-02,
    Fusion Core drain/swap/slow-walk, PA Station PArig02 + WorkbenchArmor callback)
  - Zero M/N/V console bench ban (check.md A4)
  - Bridge-safe install-pa.ps1 & move-only restore-pa.ps1 (check.md A1/A2/A3)
  - Zero unresolved internal FormIDs and negative tamper rejections
"""
from __future__ import annotations

import os
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "scripts" / "powerarmor"))

from fo4sf.planet.esm import Plugin, Record, pack_subrecords  # noqa: E402
from fo4sf.powerarmor import port_spec  # noqa: E402
import make_power_armor_port as mport  # noqa: E402

PSC_DIR = REPO / "scripts" / "powerarmor" / "port"
CSPROJ = REPO / "dotnet" / "PowerArmorPort" / "PowerArmorPort.csproj"


def _find_or_build_port_dll(scratch: pathlib.Path) -> pathlib.Path:
    pre = os.environ.get("FO4SF_PA_PORT_DLL")
    if pre and pathlib.Path(pre).is_file():
        return pathlib.Path(pre)
    bdir = scratch / "dotnet-build"
    r = subprocess.run(
        [
            "dotnet",
            "build",
            str(CSPROJ),
            "-c",
            "Release",
            f"-p:BaseIntermediateOutputPath={bdir / 'obj'}{os.sep}",
            f"-p:BaseOutputPath={bdir / 'bin'}{os.sep}",
            "-p:UseAppHost=false",
            "--nologo",
        ],
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        raise AssertionError(f"dotnet build PowerArmorPort failed:\n{r.stdout}\n{r.stderr}")
    return bdir / "bin" / "Release" / "net9.0" / "PowerArmorPort.dll"


class PowerArmorPortPluginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if shutil.which("dotnet") is None:
            raise unittest.SkipTest("dotnet SDK not available")
        cls._td = tempfile.TemporaryDirectory(prefix="fo4sf-pa-port-test-")
        cls.tmp = pathlib.Path(cls._td.name)
        cls.dll = _find_or_build_port_dll(cls.tmp)
        cls.fix_dir = cls.tmp / "fixture"
        cls.out_dir = cls.tmp / "out"
        r1 = subprocess.run(["dotnet", str(cls.dll), "fixture", str(cls.fix_dir)], capture_output=True, text=True)
        assert r1.returncode == 0, r1.stdout + r1.stderr
        cls.sf_esm = cls.fix_dir / "Starfield.esm"
        r2 = subprocess.run(
            ["dotnet", str(cls.dll), "build", str(cls.sf_esm), str(cls.out_dir)],
            capture_output=True,
            text=True,
        )
        assert r2.returncode == 0, r2.stdout + r2.stderr
        cls.port_esm = cls.out_dir / port_spec.PORT_PLUGIN
        cls.dfob_esm = cls.out_dir / port_spec.DFOB_PLUGIN

    @classmethod
    def tearDownClass(cls) -> None:
        cls._td.cleanup()

    def test_dotnet_selftest_and_check_pass(self) -> None:
        r = subprocess.run(
            ["dotnet", str(self.dll), "check", str(self.port_esm), str(self.dfob_esm), str(self.sf_esm)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("all checks pass", r.stdout)

        r2 = subprocess.run(
            ["dotnet", str(self.dll), "selftest", str(self.tmp / "cs-selftest")],
            capture_output=True,
            text=True,
        )
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("selftest pass", r2.stdout)

    def test_add_only_esm_zero_overrides_and_raw_bptd_keys_incl_feet(self) -> None:
        problems, info = port_spec.verify_add_only_esm(self.port_esm)
        self.assertEqual(problems, [], f"unexpected problems: {problems}")
        self.assertEqual(info["override_count"], 0)
        self.assertEqual(info["masters"], ["Starfield.esm"])
        self.assertEqual(info["bptd_part_count"], 13)

        # Double-check LeftFoot (23) and RightFoot (24) carry raw Starfield.esm 0x35E and 0x388
        with Plugin(str(self.port_esm)) as p:
            bptd = next(r for r in p.records("BPTD"))
            parts = {pt: av for _, pt, av in port_spec.extract_bptd_parts(bptd)}
            self.assertEqual(parts[1], 0x000002EF)
            self.assertEqual(parts[0], 0x000002F0)
            self.assertEqual(parts[6], 0x000002F1)
            self.assertEqual(parts[8], 0x0000035D)
            self.assertEqual(parts[10], 0x0000035E)
            self.assertEqual(parts[23], 0x0000035E)  # LeftFoot
            self.assertEqual(parts[13], 0x00000388)
            self.assertEqual(parts[24], 0x00000388)  # RightFoot

    def test_dfob_companion_patch_has_exact_four_overrides(self) -> None:
        problems, info = port_spec.verify_dfob_companion_esm(self.dfob_esm)
        self.assertEqual(problems, [], f"unexpected problems: {problems}")
        self.assertEqual(info["record_count"], 4)
        self.assertEqual(
            info["dfob_ids"],
            ["0x0005C254", "0x00140C44", "0x0015503E", "0x0022BC97"],
        )

    def test_negative_broken_bptd_and_unresolved_formid_rejected(self) -> None:
        # 1. Replace raw 0x0000035E with own-plugin 0x01000812 in binary copy -> MUST FAIL
        raw = bytearray(self.port_esm.read_bytes())
        needle = struct.pack("<I", 0x0000035E)
        idx = raw.find(needle)
        self.assertGreater(idx, 0)
        raw[idx:idx + 4] = struct.pack("<I", 0x01000812)
        bad_bptd = self.tmp / "bad_bptd.esm"
        bad_bptd.write_bytes(bytes(raw))
        probs, _ = port_spec.verify_add_only_esm(bad_bptd)
        self.assertTrue(any("BPTD" in m for m in probs), probs)

        # 2. Break an internal REFR.NAME target (0x01000814 -> 0x01000999) -> MUST FAIL
        raw2 = bytearray(self.port_esm.read_bytes())
        pat = b"NAME" + struct.pack("<HI", 4, 0x01000814)
        idx2 = raw2.find(pat)
        self.assertGreater(idx2, 0)
        raw2[idx2 + 6:idx2 + 10] = struct.pack("<I", 0x01000999)
        bad_ref = self.tmp / "bad_ref.esm"
        bad_ref.write_bytes(bytes(raw2))
        probs2, _ = port_spec.verify_add_only_esm(bad_ref)
        self.assertTrue(any("unresolved internal FormIDs" in m for m in probs2), probs2)


class PowerArmorSubsystemsAndGuardsTests(unittest.TestCase):
    def test_all_five_subsystems_present_in_papyrus_sources(self) -> None:
        batt = (PSC_DIR / "FO4SF_PABatteryInsertScript.psc").read_text(encoding="utf-8")
        wb = (PSC_DIR / "FO4SF_PowerArmorWorkbench.psc").read_text(encoding="utf-8")
        quest = (PSC_DIR / "FO4SF_PAPortQuest.psc").read_text(encoding="utf-8")
        hud_ini = (PSC_DIR / "FO4SFPAHud.ini").read_text(encoding="utf-8")

        # System 1: Battery insert state machine + AddKeyword ensure + Starfield 5-arg OnItemAdded
        self.assertIn("waitingForBattery", batt)
        self.assertIn("playingBatteryAnim", batt)
        self.assertIn("AddKeyword(powerArmorFurnitureKW)", batt)
        self.assertIn("int aiTransferReason", batt)

        # System 2: Native SwitchToPowerArmor entry & SwitchToPowerArmor(None) exit + avforms
        self.assertIn("p.SwitchToPowerArmor(suit)", quest)
        self.assertIn("p.SwitchToPowerArmor(None)", quest)
        self.assertIn("0x2EF", quest)
        self.assertIn("0x388", quest)

        # System 3: HUD hand-off, FL-11 teardown, FL-02 reload, SWF contract
        self.assertIn("PowerArmorHUDMenu.swf", quest)
        self.assertIn("HudHandOffExit", quest)
        self.assertIn("OnPlayerLoadGame", quest)
        self.assertIn("SwfPath = Interface/PowerArmorHUDMenu.swf", hud_ini)

        # System 4: Real FO4 core drain (0.0 idle, 0.05/s running, 0.05/AP spend; NO fabricated 0.30/s sprint rate)
        self.assertIn("DRAIN_IDLE_PER_SEC = 0.0", quest)
        self.assertIn("DRAIN_MOVE_PER_SEC = 0.05", quest)
        self.assertIn("DRAIN_PER_AP_UNIT = 0.05", quest)
        self.assertNotIn("DRAIN_SPRINT_PER_SEC", quest)
        self.assertNotIn("0.30", quest)
        self.assertIn("SwapOrDepleteCore", quest)

        # System 5: PA Station WorkbenchArmor callback + SwitchToPowerArmor(None) forced exit
        self.assertIn("WorkbenchArmor_WBDT7", wb)
        self.assertIn("activatingActor.SwitchToPowerArmor(None)", wb)
        self.assertIn("UndoWorkbenchStuff", wb)

    def _compile_or_load_port_quest_pex(self, scratch: pathlib.Path) -> pathlib.Path | None:
        pre = os.environ.get("FO4SF_PA_PORT_PEX")
        if pre and pathlib.Path(pre).is_file():
            return pathlib.Path(pre)
        sf_dir = pathlib.Path(os.environ.get("STARFIELD_DIR", r"D:\SteamLibrary\steamapps\common\Starfield"))
        compiler = sf_dir / "Tools" / "Papyrus Compiler" / "PapyrusCompiler.exe"
        cr_zip = sf_dir / "Tools" / "ContentResources.zip"
        if not (compiler.is_file() and cr_zip.is_file()):
            return None
        src_root = scratch / "papyrus_src"
        src_dir = src_root / "Scripts" / "Source"
        out_dir = scratch / "papyrus_out"
        src_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)
        flg_path: pathlib.Path | None = None
        with open(cr_zip, "rb") as zfh:
            with zipfile.ZipFile(zfh, "r") as zf:
                for name in zf.namelist():
                    if name.startswith("Scripts/Source/") and (name.endswith(".psc") or name.endswith(".flg")):
                        dst = src_root / name
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        dst.write_bytes(zf.read(name))
                        if name.lower().endswith(".flg"):
                            flg_path = dst
        self.assertIsNotNone(flg_path, "Starfield_Papyrus_Flags.flg missing in ContentResources.zip")
        shutil.copyfile(PSC_DIR / "FO4SF_PAPortQuest.psc", src_dir / "FO4SF_PAPortQuest.psc")
        r = subprocess.run(
            [str(compiler), "FO4SF_PAPortQuest.psc", f"-i={src_dir}", f"-o={out_dir}", f"-f={flg_path}"],
            cwd=str(src_dir),
            capture_output=True,
            text=True,
        )
        self.assertEqual(r.returncode, 0, f"PapyrusCompiler failed:\n{r.stdout}\n{r.stderr}")
        pex = out_dir / "FO4SF_PAPortQuest.pex"
        self.assertTrue(pex.is_file(), f"expected compiled {pex}")
        return pex

    def test_compiled_pex_drain_and_handlers(self) -> None:
        """REAL compiled .pex binary verification (NOT a Python mirror).

        Parses compiled FO4SF_PAPortQuest.pex (string table, typed variables / IEEE-754 floats,
        compiled function definitions) and verifies:
          (a) DRAIN_SPRINT_PER_SEC and IEEE-754 0.30 are ABSENT;
          (b) DRAIN_MOVE_PER_SEC = 0.05 and DRAIN_PER_AP_UNIT = 0.05 (exact IEEE-754 floats)
              plus real drain & HUD handler functions are PRESENT;
          (c) injecting IEEE-754 0.30 into a mutated .pex copy is caught and rejected.
        """
        with tempfile.TemporaryDirectory(prefix="fo4sf-pa-pex-") as td:
            pex_path = self._compile_or_load_port_quest_pex(pathlib.Path(td))
            if pex_path is None:
                self.skipTest("Neither FO4SF_PA_PORT_PEX nor Starfield PapyrusCompiler.exe is available")
            with open(pex_path, "rb") as fh:
                raw = fh.read()
            probs, info = port_spec.verify_compiled_port_quest_pex(raw)
            self.assertEqual(probs, [], f"compiled PEX verification failed: {probs}")
            floats = info["verified_drain_floats"]
            self.assertEqual(floats["DRAIN_IDLE_PER_SEC"], struct.pack("<f", 0.0).hex())
            self.assertEqual(floats["DRAIN_MOVE_PER_SEC"], struct.pack("<f", 0.05).hex())
            self.assertEqual(floats["DRAIN_PER_AP_UNIT"], struct.pack("<f", 0.05).hex())
            handlers = set(info["verified_handlers"])
            for fn in ("Poll", "ApplyCoreDrain", "SwapOrDepleteCore", "HudHandOffEnter", "HudHandOffExit"):
                self.assertIn(fn, handlers)

            # Negative binary mutation: patch IEEE-754 0.05 -> 0.30 inside compiled PEX -> MUST FAIL
            mut = bytearray(raw)
            needle = struct.pack("<f", 0.05)
            idx = mut.find(needle)
            self.assertGreater(idx, 0)
            mut[idx:idx + 4] = struct.pack("<f", 0.30)
            bad_probs, _ = port_spec.verify_compiled_port_quest_pex(bytes(mut))
            self.assertTrue(any("0.3" in m for m in bad_probs), bad_probs)

    def test_python_spec_mirror_core_drain_state_machine_and_zero_core_swap(self) -> None:
        """Python spec mirror test of CoreDrainState (NOT compiled Papyrus runtime proof).

        Verifies Fallout 4's real mechanism: idle=0.0, moving/running (incl. sprinting)=0.05/s
        plus 0.05 per AP spent, with NO fabricated 0.30/s flat sprint drain rate.
        """
        self.assertFalse(hasattr(port_spec.CoreDrainState, "SPRINT_RATE"))
        s = port_spec.CoreDrainState(spare_cores=2)
        self.assertTrue(s.enter())
        self.assertAlmostEqual(s.charge, 100.0)
        self.assertEqual(s.spare_cores, 1)

        # Idle drains 0.0
        self.assertEqual(s.tick(10.0, moving=False), "idle")
        self.assertAlmostEqual(s.charge, 100.0)

        # Move/run drains 0.05/s
        self.assertEqual(s.tick(10.0, moving=True), "move")
        self.assertAlmostEqual(s.charge, 99.5)

        # Sprint drains ONLY running rate (0.05/s) + AP spend (0.05/AP) — NO flat 0.30/s sprint rate
        self.assertEqual(s.tick(10.0, moving=True, sprinting=True, ap_spent=40.0), "sprint")
        self.assertAlmostEqual(s.charge, 99.5 - 0.5 - 2.0)

        # Drain past 0 with 1 spare core -> auto-swaps to 100%, slow_walk stays False
        self.assertEqual(s.tick(1.0, ap_spent=2000.0), "auto_swap")
        self.assertAlmostEqual(s.charge, 100.0)
        self.assertEqual(s.spare_cores, 0)
        self.assertFalse(s.slow_walk)

        # Drain past 0 with 0 spare cores -> depleted slow-walk activates
        self.assertEqual(s.tick(1.0, ap_spent=2500.0), "depleted")
        self.assertAlmostEqual(s.charge, 0.0)
        self.assertTrue(s.slow_walk)

        # Pick up a spare core -> next tick auto-swaps & clears slow-walk
        s.spare_cores = 1
        self.assertEqual(s.tick(1.0), "pickup_swap")
        self.assertAlmostEqual(s.charge, 100.0)
        self.assertFalse(s.slow_walk)

    def test_python_spec_mirror_hud_handoff_zero_leak_fl11_and_reload_fl02(self) -> None:
        """Python spec mirror test of HudHandoffState (NOT compiled Papyrus runtime proof)."""
        h = port_spec.HudHandoffState()
        self.assertFalse(h.has_starfield_hud_leak())
        h.on_enter()
        self.assertTrue(h.hud_active and h.sf_hud_suppressed)
        # FL-02: reload while inside PA keeps HUD active
        h.on_save_reload(loaded_in_suit=True)
        self.assertTrue(h.hud_active and h.sf_hud_suppressed)
        # FL-11: exit tears down cleanly with 0 Starfield HUD leak
        h.on_exit()
        self.assertFalse(h.hud_active)
        self.assertFalse(h.sf_hud_suppressed)
        self.assertFalse(h.has_starfield_hud_leak())
        # FL-11: reload into non-PA save after being in PA forces teardown
        h.on_enter()
        h.on_save_reload(loaded_in_suit=False)
        self.assertFalse(h.has_starfield_hud_leak())

    def test_console_bench_ban_zero_mnv_and_rejects_bad_lines(self) -> None:
        self.assertEqual(port_spec.check_console_commands(port_spec.CANONICAL_CONSOLE_COMMANDS), [])
        bad = port_spec.check_console_commands(["player.moveto 14", "setangle z 90", "save test1"])
        self.assertEqual(len(bad), 4)  # m/v on moveto, n on setangle, v + save on save test1

    def test_install_and_restore_scripts_bridge_safe_and_move_only(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fo4sf-pa-ps1-") as td:
            d = pathlib.Path(td)
            dummy_hashes = {
                port_spec.PORT_PLUGIN: "a" * 64,
                port_spec.DFOB_PLUGIN: "b" * 64,
                port_spec.PORT_MAIN_BA2: "c" * 64,
                port_spec.PORT_TEX_BA2: "d" * 64,
            }
            inst = d / "install-pa.ps1"
            rest = d / "restore-pa.ps1"
            inst.write_text(mport.render_install_ps1(d, dummy_hashes, d / "work"), encoding="utf-8")
            rest.write_text(mport.render_restore_ps1(d / "work", d / "removed"), encoding="utf-8")
            self.assertEqual(port_spec.check_install_restore_scripts(inst, rest), [])

            # Broken copy: inject Remove-Item into restore-pa.ps1 -> MUST FAIL
            bad_rest = d / "bad-restore.ps1"
            bad_rest.write_text(rest.read_text(encoding="utf-8") + "\nRemove-Item $src\n", encoding="utf-8")
            probs = port_spec.check_install_restore_scripts(inst, bad_rest)
            self.assertTrue(any("forbidden delete call" in m for m in probs), probs)


if __name__ == "__main__":
    unittest.main()
