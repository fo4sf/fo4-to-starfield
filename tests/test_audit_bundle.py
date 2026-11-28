"""Synthetic-only FL-13 unit tests for dotnet/AuditBundle (B1 read-only record audit tool)."""

from __future__ import annotations

import json
import pathlib
import subprocess
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
CSPROJ = REPO / "dotnet" / "AuditBundle" / "AuditBundle.csproj"


class TestAuditBundle(unittest.TestCase):
    _selftest_dir: tempfile.TemporaryDirectory[str]
    _report: dict

    @classmethod
    def setUpClass(cls) -> None:
        res = subprocess.run(
            ["dotnet", "build", str(CSPROJ), "-v", "quiet"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"dotnet build AuditBundle failed:\n{res.stdout}\n{res.stderr}")

        cls._selftest_dir = tempfile.TemporaryDirectory(prefix="fo4sf_audit_selftest_")
        run_res = subprocess.run(
            ["dotnet", "run", "--no-build", "--project", str(CSPROJ), "--", "selftest", cls._selftest_dir.name],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            check=False,
        )
        if run_res.returncode != 0 or "audit-bundle selftest OK" not in run_res.stdout:
            raise RuntimeError(
                f"AuditBundle selftest failed:\nSTDOUT:\n{run_res.stdout}\nSTDERR:\n{run_res.stderr}"
            )
        out_json = pathlib.Path(cls._selftest_dir.name) / "audit_out.json"
        cls._report = json.loads(out_json.read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._selftest_dir.cleanup()

    def test_synthetic_selftest_passes(self) -> None:
        self.assertEqual(self._report["overrides"]["official_override_count"], 3)
        self.assertEqual(self._report["starfield_leftovers"]["official_lscr_total"], 3)

    def test_fix_a_local_var_helper_return_and_unresolved_getform(self) -> None:
        focus_by_fk = {f["form_key"]: f for f in self._report["shared_records"]["focus_forms"]}
        # Local variable with empty-string fallback resolves to VMAD DiscoveryPlugin (FO4SFNewGame.esm)
        disc_sites = focus_by_fk["000827:FO4SFNewGame.esm"]["reference_sites"]
        self.assertTrue(
            any("0x000827" in s and "SynthNewGameScript.psc" in s for s in disc_sites),
            f"expected 0B000827 local-var GetFormFromFile site, got {disc_sites}",
        )
        # Helper function returning VMAD int array + helper returning plugin name
        cog_entry = focus_by_fk["0A2D4B:FO4TerrainCore.esm"]
        self.assertEqual(cog_entry["plugin_touch_count"], 2)
        self.assertTrue(any("0x0A2D4B" in s for s in cog_entry["reference_sites"]))
        # Helper function returning CorePlugin resolves 040A775B
        v111_sites = focus_by_fk["0A775B:FO4TerrainCore.esm"]["reference_sites"]
        self.assertTrue(any("0x0A775B" in s and "SynthNewGameScript.psc" in s for s in v111_sites))
        # Dynamic parameter call is explicitly logged as unresolved, never silently dropped
        sb = self._report["script_bindings"]
        self.assertEqual(sb["unresolved_getform_count"], 1)
        self.assertEqual(sb["unresolved_getform_calls"][0]["id_expr"], "dynamicId")

    def test_fix_b_installed_pex_ba2_mismatch_and_staleness(self) -> None:
        inst = self._report["installed_scripts"]
        self.assertEqual(inst["pex_count"], 3)
        self.assertEqual(inst["inactive_archive_pex_count"], 1)
        self.assertGreaterEqual(inst["stale_count"], 1)
        self.assertGreaterEqual(inst["property_mismatch_count"], 1)
        by_arch = {s["archive"]: s for s in inst["scripts"]}
        # Zlib-compressed BA2 entry detected as stale and missing property AddedInPscOnly
        port_pex = by_arch["FO4Port - Main.ba2"]
        self.assertTrue(port_pex["stale_against_psc"])
        self.assertIn("AddedInPscOnly", port_pex["psc_only_properties"])
        self.assertEqual(len(port_pex["sha256"]), 64)
        # Uncompressed BA2 entry matches repo .psc cleanly
        core_pex = by_arch["FO4TerrainCore - Main.ba2"]
        self.assertFalse(core_pex["stale_against_psc"])
        self.assertEqual(core_pex["psc_only_properties"], [])
        self.assertEqual(core_pex["pex_property_count"], 9)

    def test_fix_c_plugins_txt_and_sfse_inventory(self) -> None:
        self.assertEqual(self._report["load_order_source"], "plugins_txt")
        entries = self._report["plugins_txt_entries"]
        self.assertEqual(len(entries), 5)
        inactive = [e for e in entries if not e["active"]]
        self.assertEqual([e["plugin"] for e in inactive], ["SynthInactive.esm"])
        # Active plugin load order matches Plugins.txt order (excluding inactive SynthInactive.esm)
        loaded_names = [p["plugin"] for p in self._report["load_order"]]
        self.assertEqual(
            loaded_names,
            ["FO4Port.esm", "FO4TerrainCore.esm", "FO4SFNewGame.esm", "FO4SFMapMarkers.esm"],
        )
        sfse = {f["name"]: f for f in self._report["sfse_plugins"]}
        self.assertEqual(set(sfse.keys()), {"SynthBorder.dll", "SynthBorder.ini", "SynthMarkers.tsv"})
        self.assertEqual(len(sfse["SynthBorder.dll"]["sha256"]), 64)

    def test_fix_d_unbound_auto_and_untyped_object_properties(self) -> None:
        sb = self._report["script_bindings"]
        self.assertEqual(sb["none_property_count"], 1)
        self.assertEqual(sb["unbound_auto_property_count"], 2)
        unbound_names = {u["property_name"]: u for u in sb["unbound_auto_bindings"]}
        self.assertIn("UnboundOptional", unbound_names)
        self.assertFalse(unbound_names["UnboundOptional"]["has_default"])
        self.assertTrue(unbound_names["UnboundOptional"]["is_object_type"])
        self.assertIn("UnboundDefault", unbound_names)
        self.assertTrue(unbound_names["UnboundDefault"]["has_default"])
        self.assertTrue(unbound_names["UnboundDefault"]["is_const"])
        self.assertEqual(sb["untyped_object_property_count"], 1)
        self.assertEqual(sb["untyped_object_bindings"][0]["property_name"], "UntypedRef")

    def test_fix_e_dedup_persistent_non_map_markers_and_numeric_navi(self) -> None:
        pr = self._report["persistent_references"]
        # 6 distinct FormKeys (7 raw entries including 1 override of 040A775B)
        self.assertEqual(pr["total_persistent_refs"], 6)
        self.assertEqual(pr["total_persistent_records_including_overrides"], 7)
        self.assertEqual(pr["override_persistent_ref_count"], 1)
        self.assertEqual(pr["by_cell_distinct"]["001805:FO4TerrainCore.esm"], 4)
        # Non-MapMarker PlacedObject (XMarker base) in Markers array must appear in JSON
        non_mm = self._report["shared_records"]["map_marker_inventory"]["non_map_markers_in_quest_arrays"]
        self.assertEqual(len(non_mm), 1)
        self.assertIn("SynthLandingPad", non_mm[0])
        # NAVI override emits numeric nvmi_count (never C# BinaryOverlay class name)
        navis = {
            o["plugin"]: o
            for o in self._report["overrides"]["official_overrides"]
            if o["record_type"] == "NavigationMeshInfoMap"
        }
        self.assertEqual(navis["FO4Port.esm"]["navi_summary"]["nvmi_count_before"], 2)
        self.assertEqual(navis["FO4Port.esm"]["navi_summary"]["nvmi_count_after"], 1)
        self.assertEqual(navis["FO4Port.esm"]["navi_summary"]["vanilla_rows_retained"], 0)
        self.assertEqual(navis["FO4TerrainCore.esm"]["navi_summary"]["nvmi_count_after"], 3)
        for ovr in navis.values():
            for line in ovr["changes"]:
                self.assertNotIn("BinaryOverlay", line)

    def test_fix_f_full_wrld_cell_lctn_raw_subrecord_diffs(self) -> None:
        ovrs = self._report["overrides"]["our_cross_plugin_overrides"]
        wrld = next(o for o in ovrs if o["plugin"] == "FO4SFMapMarkers.esm" and o["record_type"] == "Worldspace")
        cell_ident = next(o for o in ovrs if o["plugin"] == "FO4SFMapMarkers.esm" and o["record_type"] == "Cell")
        cell_mod = next(o for o in ovrs if o["plugin"] == "FO4SFNewGame.esm" and o["record_type"] == "Cell")
        lctn = next(o for o in ovrs if o["plugin"] == "FO4SFMapMarkers.esm" and o["record_type"] == "Location")

        self.assertTrue(wrld["header_subrecords_byte_identical"])
        self.assertTrue(cell_ident["header_subrecords_byte_identical"])
        self.assertFalse(cell_mod["header_subrecords_byte_identical"])
        self.assertTrue(any(d["tag"] == "DATA" and d["status"] == "modified" for d in cell_mod["subrecord_diffs"]))
        self.assertFalse(lctn["header_subrecords_byte_identical"])
        lctn_diffs = [d for d in lctn["subrecord_diffs"] if d["status"] != "identical"]
        self.assertEqual(len(lctn_diffs), 1)
        self.assertEqual(lctn_diffs[0]["tag"], "LCSR")
        self.assertEqual(lctn_diffs[0]["before_bytes"], 20)
        self.assertEqual(lctn_diffs[0]["after_bytes"], 40)

    def test_fix_g_no_plugin_name_frame_inference(self) -> None:
        refs = self._report["persistent_references"]["refs"]
        for r in refs:
            self.assertNotIn("raw_authored", r["frame"])
            self.assertNotIn("merged_authored", r["frame"])
        merged_ref = next(r for r in refs if r["editor_id"] == "SynthCoreMergedCoordRef")
        self.assertEqual(merged_ref["frame"], "exterior_coords_in_merged_box_only")

    def test_official_sge_quest_counts(self) -> None:
        ue = self._report["unprompted_execution"]
        self.assertEqual(ue["official_sge_quest_total"], 2)
        by_plug = {p["plugin"]: p for p in ue["official_sge_by_plugin"]}
        self.assertEqual(by_plug["Starfield.esm"]["total_quests"], 2)
        self.assertEqual(by_plug["Starfield.esm"]["sge_quests"], 1)
        self.assertEqual(by_plug["SFBGS004.esm"]["total_quests"], 2)
        self.assertEqual(by_plug["SFBGS004.esm"]["sge_quests"], 1)

    def test_refuses_writing_inside_git_repo(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fo4sf_audit_guard_") as tmp:
            tmp_path = pathlib.Path(tmp)
            bundle = tmp_path / "bundle"
            bundle.mkdir()
            port = tmp_path / "FO4Port.esm"
            port.write_bytes(b"")
            mm = tmp_path / "FO4SFMapMarkers.esm"
            mm.write_bytes(b"")
            bad_out = REPO / "docs" / "_should_never_write_audit.json"
            res = subprocess.run(
                [
                    "dotnet",
                    "run",
                    "--no-build",
                    "--project",
                    str(CSPROJ),
                    "--",
                    "audit-bundle",
                    str(bundle),
                    str(port),
                    str(bad_out),
                    "--map-markers",
                    str(mm),
                ],
                cwd=str(REPO),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertFalse(bad_out.exists(), "output file must never be created inside Git repo")
            self.assertIn("Refusing to write audit output inside Git repository", res.stderr)

    def test_refuses_writing_inside_starfield_dir(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fo4sf_audit_sfguard_") as tmp:
            tmp_path = pathlib.Path(tmp)
            sf_root = tmp_path / "FakeGame"
            sf_data = sf_root / "Data"
            sf_data.mkdir(parents=True)
            bundle = tmp_path / "bundle"
            bundle.mkdir()
            port = tmp_path / "FO4Port.esm"
            port.write_bytes(b"")
            mm = tmp_path / "FO4SFMapMarkers.esm"
            mm.write_bytes(b"")
            bad_out = sf_root / "audit_out.json"
            res = subprocess.run(
                [
                    "dotnet",
                    "run",
                    "--no-build",
                    "--project",
                    str(CSPROJ),
                    "--",
                    "audit-bundle",
                    str(bundle),
                    str(port),
                    str(bad_out),
                    "--sf-data",
                    str(sf_data),
                    "--map-markers",
                    str(mm),
                ],
                cwd=str(REPO),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertFalse(bad_out.exists(), "output file must never be created inside Starfield directory")
            self.assertIn("Refusing to write audit output inside Starfield directory", res.stderr)


if __name__ == "__main__":
    unittest.main()
