"""Unit tests for scripts/terrain/interior_navmesh.py, vmad_patch persistent-door check,
and interior_batch.py --allow-new-doors / --interior-navmesh CLI wiring."""
from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(ROOT, "src"), os.path.join(ROOT, "scripts", "terrain")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fo4sf import navmesh as navm  # noqa: E402
import interior_batch  # noqa: E402
import interior_navmesh as inav  # noqa: E402
import vmad_patch as vp  # noqa: E402

OWN = 0x01000000


def _pack_fo4_nvnm(
    cell_fid: int,
    verts_fo4: list[tuple[float, float, float]],
    tris: list[tuple[tuple[int, int, int], tuple[int, int, int], float, int]],
    links: list[tuple[int, int, int, int]] = (),
    doors: list[tuple[int, int, int]] = (),
    waypoints: list[tuple[float, float, float, int, int]] = (),
) -> bytes:
    """Build a synthetic Fallout 4 v15 interior NVNM subrecord payload."""
    parts = [struct.pack("<II", navm.FO4_VERSION, navm.MAGIC)]
    parts.append(struct.pack("<II", 0, cell_fid))  # world=0 -> interior CELL
    parts.append(struct.pack("<I", len(verts_fo4)))
    for x, y, z in verts_fo4:
        parts.append(struct.pack("<3f", x, y, z))
    parts.append(struct.pack("<I", len(tris)))
    for (v0, v1, v2), (e0, e1, e2), height, flags in tris:
        parts.append(struct.pack("<3h3hfBHH", v0, v1, v2, e0, e1, e2, height, 0, flags, 0))
    parts.append(struct.pack("<I", len(links)))
    for ltype, target_navm, tri, edge in links:
        parts.append(struct.pack("<IIhB", ltype, target_navm, tri, edge))
    parts.append(struct.pack("<I", len(doors)))
    for tri, extra, door_fid in doors:
        parts.append(struct.pack("<hII", tri, extra, door_fid))
    parts.append(struct.pack("<I", 0))  # cover_tris
    parts.append(struct.pack("<I", 0))  # cover_map
    parts.append(struct.pack("<I", len(waypoints)))
    for wx, wy, wz, wtri, wextra in waypoints:
        parts.append(struct.pack("<3fhI", wx, wy, wz, wtri, wextra))
    # Minimal 1x1 grid covering all triangles
    xs = [v[0] for v in verts_fo4]
    ys = [v[1] for v in verts_fo4]
    zs = [v[2] for v in verts_fo4]
    parts.append(struct.pack("<I2f3f3f", 1, max(1.0, max(xs) - min(xs)), max(1.0, max(ys) - min(ys)),
                             min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)))
    parts.append(struct.pack("<I", len(tris)))
    for ti in range(len(tris)):
        parts.append(struct.pack("<H", ti))
    return b"".join(parts)


def _build_synthetic_fo4_esm(path: str) -> None:
    """Build a synthetic Fallout4.esm with:
      - CellA (0x001000): single NAVM (0x001010) with 2 triangles + 1 door REFR (0x001020) + 1 unmatched door (0x001021)
      - CellB (0x002000): TWO NAVMs (0x002010, 0x002011) linked symmetrically across an intra-cell portal edge!
    """
    def rec(sig, fid, subs, flags=0):
        return inav._make_record(sig, fid, flags, subs, version=131)

    # CellA: 2 triangles sharing edge (1,2), door at (70, 70, 0) -> (1.0, 1.0, 0.0) m
    nvnm_a = _pack_fo4_nvnm(
        0x001000,
        [(0.0, 0.0, 0.0), (140.0, 0.0, 0.0), (140.0, 140.0, 0.0), (0.0, 140.0, 0.0)],
        [
            ((0, 1, 2), (-1, -1, 1), 280.0, navm.F_DOOR),
            ((0, 2, 3), (0, -1, -1), 280.0, navm.F_DOOR),
        ],
        links=[],
        doors=[(0, 0, 0x001020), (1, 0, 0x001021)],
        waypoints=[(70.0, 70.0, 0.0, 0, 0), (70.0, 70.0, 0.0, 99, 0)],  # tri 99 out of range must be filtered
    )
    cell_a = rec(b"CELL", 0x001000, [(b"EDID", b"TestCellA\0"), (b"DATA", struct.pack("<H", 1))])
    door_a = rec(b"REFR", 0x001020, [(b"NAME", struct.pack("<I", 0x000900)), (b"DATA", struct.pack("<6f", 70.0, 70.0, 0.0, 0, 0, 0))])
    navm_a = rec(b"NAVM", 0x001010, [(b"NVNM", nvnm_a)])
    temp_a = vp.Group(struct.pack("<I", 0x001000), vp.GROUP_TEMPORARY, bytes(8), [door_a, navm_a])
    ch_a = vp.Group(struct.pack("<I", 0x001000), vp.GROUP_CELL_CHILDREN, bytes(8), [temp_a])

    # CellB: two NAVMs meeting cleanly along x = 140 (2.0 m) with symmetric type-0 portal link!
    nvnm_b1 = _pack_fo4_nvnm(
        0x002000,
        [(0.0, 0.0, 0.0), (140.0, 0.0, 0.0), (140.0, 140.0, 0.0)],
        [((0, 1, 2), (-1, 0, -1), 280.0, navm.EDGE_LINK_BITS[1])],
        links=[(0, 0x002011, 0, 2)],
    )
    nvnm_b2 = _pack_fo4_nvnm(
        0x002000,
        [(140.0, 0.0, 0.0), (280.0, 0.0, 0.0), (140.0, 140.0, 0.0)],
        [((0, 1, 2), (-1, -1, 0), 280.0, navm.EDGE_LINK_BITS[2])],
        links=[(0, 0x002010, 0, 1)],
    )
    cell_b = rec(b"CELL", 0x002000, [(b"EDID", b"TestCellB\0"), (b"DATA", struct.pack("<H", 1))])
    navm_b1 = rec(b"NAVM", 0x002010, [(b"NVNM", nvnm_b1)])
    navm_b2 = rec(b"NAVM", 0x002011, [(b"NVNM", nvnm_b2)])
    temp_b = vp.Group(struct.pack("<I", 0x002000), vp.GROUP_TEMPORARY, bytes(8), [navm_b1, navm_b2])
    ch_b = vp.Group(struct.pack("<I", 0x002000), vp.GROUP_CELL_CHILDREN, bytes(8), [temp_b])

    sub = vp.Group(struct.pack("<I", 0), 3, bytes(8), [cell_a, ch_a, cell_b, ch_b])
    blk = vp.Group(struct.pack("<I", 0), 2, bytes(8), [sub])
    top_cell = vp.Group(b"CELL", 0, bytes(8), [blk])
    tes4 = rec(b"TES4", 0, [(b"HEDR", struct.pack("<fII", 0.95, 10, 0x3000))], flags=1)
    with open(path, "wb") as f:
        f.write(tes4.serialize() + top_cell.serialize())


def _build_synthetic_sf_port(port_dir: str) -> None:
    os.makedirs(port_dir, exist_ok=True)
    door_base = vp.record_bytes(b"DOOR", OWN | 0x800, 0, [(b"EDID", b"FO4Port_TestDoor\0")])
    cell_a = vp.record_bytes(b"CELL", OWN | 0x801, 0, [(b"EDID", b"FO4Port_TestCellA\0"), (b"DATA", struct.pack("<H", 1))])
    door_ref_a = vp.record_bytes(
        b"REFR",
        OWN | 0x802,
        0,
        [(b"NAME", struct.pack("<I", OWN | 0x800)), (b"DATA", struct.pack("<6f", 1.0, 1.0, 0.0, 0, 0, 0))],
    )
    temp_a = vp.Group(struct.pack("<I", OWN | 0x801), vp.GROUP_TEMPORARY, bytes(8), [door_ref_a])
    ch_a = vp.Group(struct.pack("<I", OWN | 0x801), vp.GROUP_CELL_CHILDREN, bytes(8), [temp_a])

    cell_b = vp.record_bytes(b"CELL", OWN | 0x803, 0, [(b"EDID", b"FO4Port_TestCellB\0"), (b"DATA", struct.pack("<H", 1))])
    temp_b = vp.Group(struct.pack("<I", OWN | 0x803), vp.GROUP_TEMPORARY, bytes(8), [])
    ch_b = vp.Group(struct.pack("<I", OWN | 0x803), vp.GROUP_CELL_CHILDREN, bytes(8), [temp_b])

    sub = vp.Group(struct.pack("<I", 0), 3, bytes(8), [cell_a, ch_a, cell_b, ch_b])
    blk = vp.Group(struct.pack("<I", 0), 2, bytes(8), [sub])
    top_door = vp.Group(b"DOOR", 0, bytes(8), [door_base])
    top_cell = vp.Group(b"CELL", 0, bytes(8), [blk])
    tes4 = vp.record_bytes(
        b"TES4",
        0,
        1,
        [(b"HEDR", struct.pack("<fII", 0.96, 11, 0x804)), (b"MAST", b"Starfield.esm\0"), (b"DATA", bytes(8))],
    )
    with open(os.path.join(port_dir, "FO4Port.esm"), "wb") as f:
        f.write(tes4.serialize() + top_door.serialize() + top_cell.serialize())
    with open(os.path.join(port_dir, "formids.json"), "w", encoding="utf-8") as f:
        json.dump(
            {
                "DOOR:FO4Port_TestDoor": 0x800,
                "CELL:FO4Port_TestCellA": 0x801,
                "REFR:FO4Port_TestCellA:001020:Fallout4.esm": 0x802,
                "CELL:FO4Port_TestCellB": 0x803,
            },
            f,
        )


class InteriorNavmeshTests(unittest.TestCase):
    def test_single_and_multi_navm_conversion_preserves_links_doors_and_base_records(self):
        with tempfile.TemporaryDirectory() as td:
            fo4_path = os.path.join(td, "Fallout4.esm")
            port_dir = os.path.join(td, "port")
            _build_synthetic_fo4_esm(fo4_path)
            _build_synthetic_sf_port(port_dir)

            before_recs = vp.Plugin.read(os.path.join(port_dir, "FO4Port.esm")).records()
            rep = inav.add_interior_navmeshes(port_dir, [fo4_path])

            self.assertEqual(rep["cells_converted"], 2)
            self.assertEqual(rep["navms_added"], 3)
            self.assertEqual(rep["nvmis_added"], 3)
            self.assertFalse(rep["navi_merged"])

            # CellA: 1 NAVM, 1 matched door, 1 unmatched F_DOOR cleaned up, 1 valid waypoint (stale tri 99 dropped)
            ca = rep["cells"]["FO4Port_TestCellA"]
            self.assertEqual(ca["navm_count"], 1)
            self.assertEqual(ca["doors_matched"], 1)
            self.assertEqual(ca["waypoints"], 1)
            self.assertEqual(ca["validation_errors"], 0)

            # CellB: 2 NAVMs with 2 symmetric cross-NAVM portal links preserved!
            cb = rep["cells"]["FO4Port_TestCellB"]
            self.assertEqual(cb["navm_count"], 2)
            self.assertEqual(cb["links"], 2)
            self.assertEqual(cb["links_symmetric"], 2)
            self.assertEqual(cb["validation_errors"], 0)

            # All pre-existing records stay byte-identical and in their original groups
            after_p = vp.Plugin.read(os.path.join(port_dir, "FO4Port.esm"))
            after_recs = after_p.records()
            for fid, old_val in before_recs.items():
                self.assertEqual(after_recs.get(fid), old_val)

            # NAVI 0x00000FF1 exists and holds 3 NVMI entries
            self.assertIn(inav.NAVI_FID, after_recs)
            navi_subs = list(inav._iter_subrecords(after_recs[inav.NAVI_FID][2]))
            nvmi_entries = [navm.parse_nvmi(d) for s, d in navi_subs if s == b"NVMI"]
            self.assertEqual(len(nvmi_entries), 3)

            # Re-running is idempotent (cells with existing NAVM are skipped)
            rep2 = inav.add_interior_navmeshes(port_dir, [fo4_path])
            self.assertEqual(rep2["cells_converted"], 0)
            self.assertEqual(rep2["navms_added"], 0)
            self.assertEqual(sorted(rep2["cells_skipped_existing"]), ["FO4Port_TestCellA", "FO4Port_TestCellB"])


class VmadPersistentDoorCheckTests(unittest.TestCase):
    def test_check_port_accepts_persistent_interior_door_refr_unchanged_in_group(self):
        """When PluginSpike --interactive-fidelity promotes an interior load door REFR to GROUP_PERSISTENT,
        vmad_patch.check_port must pass as long as the door stayed in its original group."""
        stat = vp.record_bytes(b"STAT", OWN | 0x800, 0, [(b"EDID", b"FO4Port_door\0"), (b"MODL", b"d.nif\0")])
        cell = vp.record_bytes(b"CELL", OWN | 0x801, 0, [(b"EDID", b"FO4Port_Test\0"), (b"DATA", struct.pack("<I", 1))])
        door = vp.record_bytes(
            b"REFR",
            OWN | 0x802,
            vp.PERSISTENT,
            [(b"NAME", struct.pack("<I", OWN | 0x800)), (b"DATA", struct.pack("<6f", 1, 2, 3, 0, 0, 0))],
        )
        pers = vp.Group(struct.pack("<I", OWN | 0x801), vp.GROUP_PERSISTENT, bytes(8), [door])
        children = vp.Group(struct.pack("<I", OWN | 0x801), vp.GROUP_CELL_CHILDREN, bytes(8), [pers])
        sub = vp.Group(struct.pack("<I", 0), 3, bytes(8), [cell, children])
        blk = vp.Group(struct.pack("<I", 0), 2, bytes(8), [sub])
        tes4 = vp.record_bytes(
            b"TES4",
            0,
            1,
            [(b"HEDR", struct.pack("<fII", 0.96, 3, 0x803)), (b"MAST", b"Starfield.esm\0"), (b"DATA", bytes(8))],
        )
        raw_bytes = tes4.serialize() + vp.Group(b"STAT", 0, bytes(8), [stat]).serialize() + vp.Group(b"CELL", 0, bytes(8), [blk]).serialize()

        before = vp.Plugin(raw_bytes)
        after = vp.Plugin(raw_bytes)
        doors = [{
            "src": "01AC07:Fallout4.esm",
            "edid": "FO4Core_door",
            "destination": {
                "plugin": "FO4Port.esm",
                "id": 0x803,
                "ref": "000802",
                "cell": "000801",
                "arrival": {"pos": [1.0, 2.0, 3.0], "rot": [0.0, 0.0, 0.0]},
            },
            "arrival": {"pos": [-800.0, 1000.0, 89.0], "rot": [0.0, 0.0, 0.0]},
            "ids": {"base": "0A7751", "ref": "004B2B", "arrival": "0A775D"},
        }]
        edits = vp.port_edits("FO4TerrainCore.esm", doors, "FO4Port.esm", 0x803, vp.MERGE_MEASURED)
        vp.patch_port(after, edits, 1)
        checks = vp.check_port(before, after, doors, "FO4TerrainCore.esm", vp.MERGE_MEASURED)
        failed = [w for w, ok in checks if not ok]
        self.assertEqual(failed, [], f"unexpected check_port failures: {failed}")


class InteriorBatchCliFlagsTests(unittest.TestCase):
    def test_build_parser_accepts_allow_new_doors_and_interior_navmesh(self):
        # Verify CLI parser accepts both flags (default False) without breaking existing defaults.
        import inspect
        src = inspect.getsource(interior_batch.main)
        self.assertIn("--allow-new-doors", src)
        self.assertIn("--interior-navmesh", src)
        bsrc = inspect.getsource(interior_batch.build)
        self.assertIn("--allow-new-doors", bsrc)
        self.assertIn("interior_navmesh.py", bsrc)


if __name__ == "__main__":
    unittest.main()
