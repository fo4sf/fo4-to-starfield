"""Offline pure-stdlib unit tests for Early-Game Weapons (`stage_early_weapons.py` & `dotnet/WeaponsEarly`).

Covers:
1. New early-game weapon NIF build specs (`pipeboltpistol`, `pipeboltrifle`, `piperevolverrifle`,
   `switchblade`, `combatknife`, `tireiron`, `poolcue`, `machete`, `knuckles`, `molotov`) and moving-part
   `NiNode` hierarchies (`REQUIRED_MOVING_SHAPE_PARENTS`).
2. Binary `WEAP.DNAM` and `OMOD.DATA` parsers + `_apply_default_omods` half-up rounding and recoil/reload exclusion.
3. RIFF WAVE linear PCM verification (`parse_and_verify_pcm_wav`) rejecting silent, non-PCM, and corrupt headers.
4. Starfield v2 GNRL and DX10 BA2 packing and BS-CRC32 readback verification.
5. `dotnet/WeaponsEarly` binary `selftest` (`FO4SFWeaponsEarly.esm` `WEAP`/`AMMO`/`OMOD`/`COBJ`/`LVLI`/`KYWD`,
   `0` foreign/cell overrides, and negative tamper refusal).
"""
from __future__ import annotations

import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))
if str(REPO_ROOT / "scripts" / "weapons") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "weapons"))

import stage_early_weapons as sew  # noqa: E402
import stage_r11_weapons as sw  # noqa: E402
from fo4sf import ba2 as ba2mod  # noqa: E402


def _make_retained_workdir(prefix: str) -> Path:
    return Path(tempfile.mkdtemp(prefix=prefix))


def _make_sine_pcm_wav(freq_hz: float = 440.0, sample_rate: int = 22050, num_samples: int = 2048) -> bytes:
    samples = bytearray()
    for i in range(num_samples):
        amp = int(12000.0 * math.sin(2.0 * math.pi * freq_hz * i / sample_rate))
        samples.extend(struct.pack("<h", amp))
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, sample_rate, sample_rate * 2, 2, 16)
    data = struct.pack("<4sI", b"data", len(samples)) + bytes(samples)
    return b"RIFF" + struct.pack("<I", 4 + len(fmt) + len(data)) + b"WAVE" + fmt + data


def _make_silent_pcm_wav(sample_rate: int = 22050, num_samples: int = 1024) -> bytes:
    pcm = b"\x00\x00" * num_samples
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, sample_rate, sample_rate * 2, 2, 16)
    data = struct.pack("<4sI", b"data", len(pcm)) + pcm
    return b"RIFF" + struct.pack("<I", 4 + len(fmt) + len(data)) + b"WAVE" + fmt + data


def _make_minimal_dx10_dds(width: int = 4, height: int = 4, dxgi_format: int = 71) -> bytes:
    hdr = bytearray(148)
    hdr[0:4] = b"DDS "
    struct.pack_into("<7I", hdr, 4, 124, 0x1007, height, width, 8, 1, 1)
    struct.pack_into("<2I", hdr, 76, 32, 0x4)
    hdr[84:88] = b"DX10"
    struct.pack_into("<I", hdr, 108, 0x1000)
    struct.pack_into("<5I", hdr, 128, dxgi_format, 3, 0, 1, 0)
    return bytes(hdr) + (b"\xAA\x55\xAA\x55\x00\xFF\x00\xFF")


class EarlyWeaponsPipelineTests(unittest.TestCase):
    def test_early_scope_keys_and_moving_part_contracts_registered(self) -> None:
        self.assertEqual(len(sw.EARLY_WEAPON_KEYS), 20)
        self.assertEqual(len(sw.EARLY_AMMO_KEYS), 7)
        self.assertEqual(len(sw.EARLY_PROJ_KEYS), 2)
        self.assertEqual(len(sew.EARLY_WEAPON_CONFIGS), 21)
        self.assertEqual(len(sew.EARLY_AMMO_CONFIGS), 8)

        for wkey in sw.EARLY_WEAPON_KEYS:
            self.assertIn(wkey, sw.WEAPON_NIF_RELS)
            self.assertIn(wkey, sw.SF_DONOR_COLLISION_NIFS)
        for req_key in ("pipeboltpistol", "pipeboltrifle", "piperevolverrifle", "switchblade", "combatknife", "machete"):
            self.assertIn(req_key, sw.REQUIRED_MOVING_SHAPE_PARENTS)
        for me_key in ("switchblade", "combatknife", "tireiron", "poolcue", "machete"):
            self.assertEqual(sw.EARLY_EXTRA_WEAPON_SPECS[me_key].root_frame_rot, sw.R_MELEE_FO4_Y_TO_SF_Z)

    def test_weap_dnam_and_omod_data_binary_parsers_and_half_up_modifiers(self) -> None:
        raw_dnam = bytearray(132)
        struct.pack_into("<I", raw_dnam, 0, 0x00010001)
        struct.pack_into("<fffff", raw_dnam, 4, 1.0, 1.0, 1.0, 140.0, 280.0)
        struct.pack_into("<f", raw_dnam, 24, 0.20)
        struct.pack_into("<f", raw_dnam, 32, 0.50)
        struct.pack_into("<H", raw_dnam, 52, 12)
        struct.pack_into("<f", raw_dnam, 59, 4.0)
        struct.pack_into("<I", raw_dnam, 63, 100)
        struct.pack_into("<H", raw_dnam, 67, 20)
        struct.pack_into("<f", raw_dnam, 112, 28.0)

        dnam = sew.parse_fo4_weap_dnam(bytes(raw_dnam))
        self.assertEqual(dnam["base_damage"], 20)
        self.assertEqual(dnam["capacity"], 12)
        self.assertAlmostEqual(dnam["weight"], 4.0, places=4)
        self.assertEqual(dnam["value"], 100)

        # Synthetic OMOD.DATA with 4 properties: Weight(+0.125), Value(+0.025 -> 102.5 -> 103 half-up),
        # Recoil(prop 33 = -0.25, must NOT alter damage), ReloadSpeed(prop 76 = +0.10, must NOT alter capacity)
        props_blob = b"".join([
            struct.pack("<IIIff", 1, 1, 30, 0.125, 0.0) + struct.pack("<f", 0.0),
            struct.pack("<IIIff", 1, 1, 29, 0.025, 0.0) + struct.pack("<f", 0.0),
            struct.pack("<IIIff", 1, 1, 33, -0.25, 0.0) + struct.pack("<f", 0.0),
            struct.pack("<IIIff", 1, 1, 76, 0.10, 0.0) + struct.pack("<f", 0.0),
        ])
        omod_hdr = (
            struct.pack("<IIH", 0, 4, 0)
            + b"WEAP"
            + struct.pack("<HII", 0, 0x00020002, 0)
            + struct.pack("<I", 0)
            + props_blob
        )
        parsed_om = sew.parse_fo4_omod_data(omod_hdr)
        self.assertEqual(parsed_om["attach_point_fid"], "00020002")
        self.assertEqual(len(parsed_om["properties"]), 4)

        eff = sew._apply_default_omods(dnam, 0, [{"data": parsed_om}])
        self.assertAlmostEqual(eff["effective_physical_damage"], 20.0, places=4)
        self.assertEqual(eff["effective_capacity"], 12)
        self.assertAlmostEqual(eff["effective_weight"], 4.5, places=4)
        self.assertEqual(eff["effective_value"], 103)

    def test_pcm_wav_verifier_accepts_signal_and_rejects_silent_or_corrupt(self) -> None:
        meta = sew.parse_and_verify_pcm_wav(_make_sine_pcm_wav(), label="sine.wav")
        self.assertEqual(meta["channels"], 1)
        self.assertEqual(meta["bits_per_sample"], 16)
        self.assertGreater(meta["rms"], 0.2)

        with self.assertRaisesRegex(ValueError, "silent WAV"):
            sew.parse_and_verify_pcm_wav(_make_silent_pcm_wav(), label="silent.wav")

        with self.assertRaisesRegex(ValueError, "invalid RIFF/WAVE"):
            sew.parse_and_verify_pcm_wav(b"NOT_A_WAV_FILE_0123456789" * 3, label="corrupt.wav")

        non_pcm = bytearray(_make_sine_pcm_wav())
        struct.pack_into("<H", non_pcm, 20, 2)  # ADPCM format tag != 1
        with self.assertRaisesRegex(ValueError, "expected linear PCM"):
            sew.parse_and_verify_pcm_wav(bytes(non_pcm), label="adpcm.wav")

    def test_gnrl_and_dx10_ba2_pack_and_readback(self) -> None:
        work = _make_retained_workdir("fo4sf_we_ba2_")
        src_mesh = work / "sample.mesh"
        src_mesh.write_bytes(b"\x01\x00\x00\x00" + b"MESH_PAYLOAD" * 8)
        gnrl_out = work / "Test - Main.ba2"
        g_rep = sew.pack_gnrl_ba2({"geometries/aa/bb.mesh": str(src_mesh)}, str(gnrl_out), compress=True)
        self.assertEqual(g_rep["entry_count"], 1)
        g_arc = ba2mod.Ba2(str(gnrl_out))
        self.assertEqual(g_arc.read(0), src_mesh.read_bytes())

        src_dds = work / "sample.dds"
        src_dds.write_bytes(_make_minimal_dx10_dds())
        dx10_out = work / "Test - Textures.ba2"
        d_rep = sew.pack_dx10_ba2({"textures/fo4sf/test_color.dds": str(src_dds)}, str(dx10_out), compress=True)
        self.assertEqual(d_rep["entry_count"], 1)
        d_arc = ba2mod.Ba2(str(dx10_out))
        self.assertTrue(d_arc.read(0).startswith(b"DDS "))

    @unittest.skipUnless(shutil.which("dotnet") is not None, "dotnet SDK required for WeaponsEarly binary selftest")
    def test_dotnet_weapons_early_binary_selftest(self) -> None:
        work = _make_retained_workdir("fo4sf_we_dotnet_")
        proj = REPO_ROOT / "dotnet" / "WeaponsEarly" / "WeaponsEarly.csproj"
        obj_dir = str(work / "obj") + os.sep
        bin_dir = work / "bin"
        rb = subprocess.run(
            ["dotnet", "build", str(proj), "-c", "Release", f"-p:BaseIntermediateOutputPath={obj_dir}", "-o", str(bin_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(rb.returncode, 0, rb.stdout + "\n" + rb.stderr)
        rs = subprocess.run(
            ["dotnet", str(bin_dir / "WeaponsEarly.dll"), "selftest", str(work / "selftest")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(rs.returncode, 0, rs.stdout + "\n" + rs.stderr)
        self.assertIn("WeaponsEarly selftest: ok", rs.stdout)

    def test_installer_and_restore_script_generators_enforce_guards_and_omit_loose_sounds(self) -> None:
        inst_ps1 = sew.render_install_weapons_ps1(
            esm_sha256="A" * 64,
            esm_size=163376,
            main_ba2_sha256="B" * 64,
            main_ba2_size=1361511,
            tex_ba2_sha256="C" * 64,
            tex_ba2_size=103780176,
        )
        rest_ps1 = sew.render_restore_weapons_ps1()

        for label, script_txt in (("install-weapons.ps1", inst_ps1), ("restore-weapons.ps1", rest_ps1)):
            self.assertIn("Test-StopControl", script_txt, label)
            self.assertIn("^(STOP|GUARDIAN|OWNER-IDLE|RECOVERY)", script_txt, label)
            self.assertIn("testqueue.STOP", script_txt, label)
            self.assertIn("GAME.STOP", script_txt, label)
            self.assertIn("Get-WrittenDrives", script_txt, label)
            self.assertIn("$MinFreeGiB = 26.0", script_txt, label)
            self.assertIn("Invoke-BaselineCheck", script_txt, label)
            self.assertIn("[switch]$WhatIf", script_txt, label)
            self.assertIn("'status'", script_txt, label)
            for forbidden in ("IncludePrivateSounds", "Data\\sound", "Data/sound", ".wav", "Remove-Item", "[IO.File]::Delete"):
                self.assertNotIn(forbidden, script_txt, f"{label} must not contain {forbidden}")

        self.assertIn("Invoke-BaselineCheck -phase $(if ($isReinstall)", inst_ps1)
        self.assertIn("Invoke-BaselineCheck -phase 'post-install'", inst_ps1)
        self.assertIn("Edit-PluginsTxtInPlace", inst_ps1)
        self.assertIn("Plugins.txt.baseline-pinned", inst_ps1)
        self.assertIn("Invoke-BaselineCheck -phase 'pre-restore'", rest_ps1)
        self.assertIn("Invoke-BaselineCheck -phase 'post-restore'", rest_ps1)
        self.assertIn("-FullCheck", rest_ps1)

    def test_hygiene_no_local_paths_or_raw_addresses(self) -> None:
        for p in (
            REPO_ROOT / "scripts" / "weapons" / "stage_early_weapons.py",
            REPO_ROOT / "dotnet" / "WeaponsEarly" / "Program.cs",
        ):
            txt = p.read_text(encoding="utf-8")
            self.assertNotIn("C:\\" + "Users", txt)
            self.assertNotIn("Steam" + "Library", txt)


if __name__ == "__main__":
    unittest.main()
