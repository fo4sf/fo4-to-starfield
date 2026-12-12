"""Convert and stage early-game Fallout 4 weapons (Vault 111 -> Sanctuary -> Red Rocket -> Concord).

Extracts weapon, ammo, attachment (OMOD), recipe (COBJ), leveled-list (LVLI), and sound-descriptor (SNDR)
metadata dynamically at runtime from `Fallout4.esm` (with zero hardcoded game numbers in source), converts
the 20 early-game weapon NIF hierarchies, 7 ammo NIFs, and 2 projectile NIFs with `stage_r11_weapons.py`
(hard-linking identical existing converted textures/meshes where available and performing zero file deletes),
decodes private weapon `.wav` sounds (including `.xwm` decoding via `xwmaencode.exe`), invokes
`dotnet/WeaponsEarly` to build `FO4SFWeaponsEarly.esm`, and packs `FO4SFWeaponsEarly - Main.ba2` and
`FO4SFWeaponsEarly - Textures.ba2`.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import mmap
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Set, Tuple
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
if os.path.join(REPO, "src") not in sys.path:
    sys.path.insert(0, os.path.join(REPO, "src"))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from fo4sf import ba2 as ba2mod  # noqa: E402
from fo4sf import convert_static, meshcollision, nif as nifmod  # noqa: E402
import stage_r11_weapons as sw  # noqa: E402

_REC_HDR = struct.Struct("<4sIII")
_GRP_HDR = struct.Struct("<4sI4si")
_COMPRESSED_FLAG = 0x00040000
_BA2_GNRL_FLAGS = 0x00100100
_BA2_ALIGN = 0xBAADF00D

LEGACY_DDS_FOURCC_TO_DXGI: Dict[bytes, int] = {
    b"DXT1": 71,
    b"DXT3": 74,
    b"DXT5": 77,
    b"ATI1": 80,
    b"BC4U": 80,
    b"ATI2": 83,
    b"BC5U": 83,
    b"BC5S": 84,
}

# Early-game weapon configurations mapped by Fallout 4 WEAP EditorID + OBTS template index -> converted NIF key
EARLY_WEAPON_CONFIGS: Tuple[Dict[str, Any], ...] = (
    {
        "config_key": "10mm",
        "edid_out": "FO4_WE_10mmPistol",
        "display_name": "10mm Pistol",
        "fo4_weap_edid": "10mm",
        "obts_index": 0,
        "nif_key": "10mm",
        "sf_donor_edid": "XM2311",
        "sf_impact_kind": "bullet",
        "anim_grip": "pistol_m1919",
        "moving_parts_spec": ("slide (MiscA06<-WeaponBolt)", "magazine (Magazine<-WeaponMagazine)", "trigger (TRIGGER<-WeaponTrigger)", "hammer (WeaponExtra2)"),
        "sound_tokens": ("pistol10mm", "itm_generic_weaponpistol"),
    },
    {
        "config_key": "pipepistol",
        "edid_out": "FO4_WE_PipePistol",
        "display_name": "Pipe Pistol",
        "fo4_weap_edid": "PipeGun",
        "obts_index": 0,
        "nif_key": "pipepistol",
        "sf_donor_edid": "Eon",
        "sf_impact_kind": "bullet",
        "anim_grip": "donor_default",
        "moving_parts_spec": ("bolt (MiscB<-WeaponBolt)", "magazine (Magazine<-WeaponExtra3)", "trigger (TRIGGER<-WeaponTrigger)"),
        "sound_tokens": ("pistolpipea", "riflepipea", "itm_generic_weaponpistol"),
    },
    {
        "config_key": "piperifle",
        "edid_out": "FO4_WE_PipeRifle",
        "display_name": "Pipe Rifle",
        "fo4_weap_edid": "PipeGun",
        "obts_index": 2,
        "nif_key": "piperifle",
        "sf_donor_edid": "Beowulf",
        "sf_impact_kind": "bullet",
        "anim_grip": "donor_default",
        "moving_parts_spec": ("bolt (MiscA<-WeaponBolt)", "magazine (Magazine<-WeaponExtra3)", "trigger (TRIGGER<-WeaponTrigger)"),
        "sound_tokens": ("riflepipea", "itm_generic_weaponrifle"),
    },
    {
        "config_key": "pipeboltpistol",
        "edid_out": "FO4_WE_PipeBoltActionPistol",
        "display_name": "Pipe Bolt-Action Pistol",
        "fo4_weap_edid": "PipeBoltAction",
        "obts_index": 0,
        "nif_key": "pipeboltpistol",
        "sf_donor_edid": "Razorback",
        "sf_impact_kind": "bullet",
        "anim_grip": "donor_default",
        "moving_parts_spec": ("bolt+spring (Bolt<-WeaponBolt)", "box_magazine (Magazine<-WeaponOptics1)", "trigger (TRIGGER<-WeaponTrigger)", "hammer (WeaponExtra2)"),
        "sound_tokens": ("pistolbolta", "riflepipea", "itm_generic_weaponpistol"),
    },
    {
        "config_key": "pipeboltrifle",
        "edid_out": "FO4_WE_PipeBoltActionRifle",
        "display_name": "Pipe Bolt-Action Rifle",
        "fo4_weap_edid": "PipeBoltAction",
        "obts_index": 2,
        "nif_key": "pipeboltrifle",
        "sf_donor_edid": "Lawgiver",
        "sf_impact_kind": "bullet",
        "anim_grip": "donor_default",
        "moving_parts_spec": ("bolt+spring (MiscA<-WeaponBolt)", "box_magazine (Magazine<-WeaponOptics1)", "trigger (TRIGGER<-WeaponTrigger)", "hammer (WeaponExtra2)"),
        "sound_tokens": ("riflebolta", "riflepipea", "itm_generic_weaponrifle"),
    },
    {
        "config_key": "piperevolver",
        "edid_out": "FO4_WE_PipeRevolverPistol",
        "display_name": "Pipe Revolver Pistol",
        "fo4_weap_edid": "PipeRevolver",
        "obts_index": 0,
        "nif_key": "piperevolver",
        "sf_donor_edid": "Razorback",
        "sf_impact_kind": "bullet",
        "anim_grip": "donor_default",
        "moving_parts_spec": ("cylinder+speedloader (Magazine<-WeaponMagazine)", "catch (Bolt<-WeaponBolt)", "trigger (TRIGGER<-WeaponTrigger)", "hammer (WeaponExtra1)"),
        "sound_tokens": ("pistolrevolvera", "revolverpipea", "itm_generic_weaponpistol"),
    },
    {
        "config_key": "piperevolverrifle",
        "edid_out": "FO4_WE_PipeRevolverRifle",
        "display_name": "Pipe Revolver Rifle",
        "fo4_weap_edid": "PipeRevolver",
        "obts_index": 2,
        "nif_key": "piperevolverrifle",
        "sf_donor_edid": "Lawgiver",
        "sf_impact_kind": "bullet",
        "anim_grip": "donor_default",
        "moving_parts_spec": ("cylinder+speedloader (Magazine<-WeaponMagazine)", "catch (Bolt<-WeaponBolt)", "trigger (TRIGGER<-WeaponTrigger)", "hammer (WeaponExtra1)"),
        "sound_tokens": ("riflerevolvera", "pistolrevolvera", "itm_generic_weaponrifle"),
    },
    {
        "config_key": "lasermusket",
        "edid_out": "FO4_WE_LaserMusket",
        "display_name": "Laser Musket",
        "fo4_weap_edid": "LaserMusket",
        "obts_index": 0,
        "nif_key": "lasermusket",
        "sf_donor_edid": "Orion",
        "sf_impact_kind": "laser_orion",
        "anim_grip": "rifle_orion",
        "moving_parts_spec": ("crank (WeaponMagazine)", "rotor_gears (WeaponExtra2)", "trigger (TRIGGER<-WeaponTrigger)"),
        "sound_tokens": ("lasermusket", "itm_generic_weaponrifle"),
    },
    {
        "config_key": "prestonlasermusket",
        "edid_out": "FO4_WE_CompPrestonLaserMusket",
        "display_name": "Preston's Laser Musket",
        "fo4_weap_edid": "CompPrestonLaserMusket",
        "obts_index": 0,
        "nif_key": "lasermusket",
        "sf_donor_edid": "Orion",
        "sf_impact_kind": "laser_orion",
        "anim_grip": "rifle_orion",
        "non_playable": True,
        "moving_parts_spec": ("crank (WeaponMagazine)", "rotor_gears (WeaponExtra2)", "trigger (TRIGGER<-WeaponTrigger)"),
        "sound_tokens": ("lasermusket",),
    },
    {
        "config_key": "minigun",
        "edid_out": "FO4_WE_Minigun",
        "display_name": "Minigun",
        "fo4_weap_edid": "Minigun",
        "obts_index": 0,
        "nif_key": "minigun",
        "sf_donor_edid": "Microgun",
        "sf_impact_kind": "bullet",
        "anim_grip": "heavy_microgun",
        "moving_parts_spec": ("spinning_barrels (Minigun_Barrel->BarrelRoot->MiscA01<-WeaponBolt)", "ammo_drum (Minigun_AmmoDrum->Magazine<-WeaponMagazine)"),
        "sound_tokens": ("minigun", "itm_special_minigun"),
    },
    {
        "config_key": "baton",
        "edid_out": "FO4_WE_Baton",
        "display_name": "Security Baton",
        "fo4_weap_edid": "Baton",
        "obts_index": 0,
        "nif_key": "baton",
        "sf_donor_edid": "RescueAxe",
        "sf_impact_kind": "melee_small",
        "anim_grip": "melee_1h",
        "moving_parts_spec": ("telescoping_segments (BatonLowExt01/BatonLowExt02 pivots preserved)",),
        "sound_tokens": ("wpn_baton", "impact_baton", "melee_swing"),
    },
    {
        "config_key": "switchblade",
        "edid_out": "FO4_WE_Switchblade",
        "display_name": "Switchblade",
        "fo4_weap_edid": "Switchblade",
        "obts_index": 0,
        "nif_key": "switchblade",
        "sf_donor_edid": "CombatKnife",
        "sf_impact_kind": "melee_small",
        "anim_grip": "donor_default",
        "moving_parts_spec": ("folding_blade (Blade pivot attached via p-MeleeMod)",),
        "sound_tokens": ("blade1hand", "swing_blade_small", "melee_swing"),
    },
    {
        "config_key": "combatknife",
        "edid_out": "FO4_WE_CombatKnife",
        "display_name": "Combat Knife",
        "fo4_weap_edid": "Knife",
        "obts_index": 0,
        "nif_key": "combatknife",
        "sf_donor_edid": "CombatKnife",
        "sf_impact_kind": "melee_small",
        "anim_grip": "donor_default",
        "moving_parts_spec": ("rigid_fixed_blade (Blade node attached via p-MeleeMod)",),
        "sound_tokens": ("blade1hand", "swing_blade_small"),
    },
    {
        "config_key": "doublebarrel",
        "edid_out": "FO4_WE_DoubleBarrelShotgun",
        "display_name": "Double-Barrel Shotgun",
        "fo4_weap_edid": "DoubleBarrelShotgun",
        "obts_index": 0,
        "nif_key": "doublebarrel",
        "sf_donor_edid": "Coachman",
        "sf_impact_kind": "shotgun_coachman",
        "anim_grip": "donor_default",
        "moving_parts_spec": ("break_action_hinge_and_barrel (Shotgun_Barrel_Medium->MiscA<-WeaponMagazine)", "trigger (TRIGGER<-WeaponTrigger)"),
        "sound_tokens": ("shotgundoublebarrel", "shotgun_doublebarrel", "shotguna"),
    },
    {
        "config_key": "tireiron",
        "edid_out": "FO4_WE_TireIron",
        "display_name": "Tire Iron",
        "fo4_weap_edid": "TireIron",
        "obts_index": 0,
        "nif_key": "tireiron",
        "sf_donor_edid": "RescueAxe",
        "sf_impact_kind": "melee_medium",
        "anim_grip": "melee_1h",
        "moving_parts_spec": ("rigid_1h_blunt (Tire_Iron root)",),
        "sound_tokens": ("impact_pipe", "melee_swing"),
    },
    {
        "config_key": "poolcue",
        "edid_out": "FO4_WE_PoolCue",
        "display_name": "Pool Cue",
        "fo4_weap_edid": "PoolCue",
        "obts_index": 0,
        "nif_key": "poolcue",
        "sf_donor_edid": "RescueAxe",
        "sf_impact_kind": "melee_medium",
        "anim_grip": "donor_default",
        "moving_parts_spec": ("rigid_2h_wood_shaft (PoolCue root)",),
        "sound_tokens": ("impact_poolcue", "swing_medium"),
    },
    {
        "config_key": "machete",
        "edid_out": "FO4_WE_Machete",
        "display_name": "Machete",
        "fo4_weap_edid": "Machete",
        "obts_index": 0,
        "nif_key": "machete",
        "sf_donor_edid": "Cutlass",
        "sf_impact_kind": "melee_medium",
        "anim_grip": "donor_default",
        "moving_parts_spec": ("rigid_blade_and_hilt (Blade node attached via p-MeleeMod)",),
        "sound_tokens": ("blade_medium", "blade1hand"),
    },
    {
        "config_key": "baseballbat",
        "edid_out": "FO4_WE_BaseballBat",
        "display_name": "Baseball Bat",
        "fo4_weap_edid": "BaseballBat",
        "obts_index": 0,
        "nif_key": "baseballbat",
        "sf_donor_edid": "RescueAxe",
        "sf_impact_kind": "melee_medium",
        "anim_grip": "donor_default",
        "moving_parts_spec": ("rigid_2h_bat_with_grip_wrap (BaseballBat + Mod_Grip_Leather)",),
        "sound_tokens": ("impact_baseballbat", "swing_medium"),
    },
    {
        "config_key": "knuckles",
        "edid_out": "FO4_WE_Knuckles",
        "display_name": "Knuckles",
        "fo4_weap_edid": "Knuckles",
        "obts_index": 0,
        "nif_key": "knuckles",
        "sf_donor_edid": "RescueAxe",
        "sf_impact_kind": "unarmed_bash",
        "anim_grip": "melee_1h",
        "moving_parts_spec": ("rigid_fist_grip (UVKnuckles root)",),
        "sound_tokens": ("impact_knuckles", "melee_swing"),
    },
    {
        "config_key": "molotov",
        "edid_out": "FO4_WE_MolotovCocktail",
        "display_name": "Molotov Cocktail",
        "fo4_weap_edid": "MolotovCocktail",
        "obts_index": None,
        "nif_key": "molotov",
        "proj_key": "molotov_proj",
        "fo4_proj_edid": "MolotovCocktailProjectile",
        "fo4_expl_edid": "ExplosionMolotovCocktail",
        "sf_donor_edid": "IncendiaryGrenade",
        "sf_impact_kind": "explosive",
        "anim_grip": "donor_default",
        "moving_parts_spec": ("thrown_bottle_and_wick (BottleVodka01Empty001 + Wick:0)",),
        "sound_tokens": ("explosion_molotov", "wpn_grenade_throw"),
    },
    {
        "config_key": "fraggrenade",
        "edid_out": "FO4_WE_FragGrenade",
        "display_name": "Fragmentation Grenade",
        "fo4_weap_edid": "fragGrenade",
        "obts_index": None,
        "nif_key": "fraggrenade",
        "proj_key": "fraggrenade_proj",
        "fo4_proj_edid": "FragGrenadeProjectile",
        "fo4_expl_edid": "ExplosionGrenadeFrag",
        "sf_donor_edid": "FragGrenade",
        "sf_impact_kind": "explosive",
        "anim_grip": "donor_default",
        "moving_parts_spec": ("thrown_grenade_body_and_pin (GrenadeFrag)",),
        "sound_tokens": ("wpn_grenade_throw", "wpn_grenademine_armed"),
    },
)

EARLY_AMMO_CONFIGS: Tuple[Dict[str, Any], ...] = (
    {"ammo_key": "10mm", "edid_out": "FO4_WE_Ammo10mm", "fo4_ammo_edid": "Ammo10mm", "nif_key": "10mm", "sf_donor_edid": "Ammo45Caliber"},
    {"ammo_key": "38cal", "edid_out": "FO4_WE_Ammo38Caliber", "fo4_ammo_edid": "Ammo38Caliber", "nif_key": "38cal", "sf_donor_edid": "Ammo777mm"},
    {"ammo_key": "308cal", "edid_out": "FO4_WE_Ammo308Caliber", "fo4_ammo_edid": "Ammo308Caliber", "nif_key": "308cal", "sf_donor_edid": "Ammo50Caliber"},
    {"ammo_key": "45cal", "edid_out": "FO4_WE_Ammo45Caliber", "fo4_ammo_edid": "Ammo45Caliber", "nif_key": "45cal", "sf_donor_edid": "Ammo45Caliber"},
    {"ammo_key": "fusioncell", "edid_out": "FO4_WE_AmmoFusionCell", "fo4_ammo_edid": "AmmoFusionCell", "nif_key": "fusioncell", "sf_donor_edid": "AmmoLaser"},
    {"ammo_key": "compfusioncell", "edid_out": "FO4_WE_CompanionAmmoFusionCell", "fo4_ammo_edid": "CompanionAmmoFusionCell", "nif_key": "fusioncell", "sf_donor_edid": "AmmoLaser", "non_playable": True},
    {"ammo_key": "5mm", "edid_out": "FO4_WE_Ammo5mm", "fo4_ammo_edid": "Ammo5mm", "nif_key": "5mm", "sf_donor_edid": "Ammo777mm"},
    {"ammo_key": "shotgunshell", "edid_out": "FO4_WE_AmmoShotgunShell", "fo4_ammo_edid": "AmmoShotgunShell", "nif_key": "shotgunshell", "sf_donor_edid": "AmmoShotshell"},
)

# Canonical FO4 CMPO crafting component EditorID -> Starfield.esm IRES EditorID (reused from WorkshopCore)
FO4_CMPO_TO_SF_IRES: Dict[str, str] = {
    "c_Steel": "ResInorgCommonIron",
    "c_Wood": "ResOrgCommonStructural",
    "c_Aluminum": "ResInorgCommonAluminum",
    "c_Adhesive": "ResOrgRareAdhesive",
    "c_Screws": "ResInorgUncommonTungsten",
    "c_Copper": "ResInorgCommonCopper",
    "c_Circuitry": "ResMfg_Tier01_ZeroWire",
    "c_NuclearMaterial": "ResInorgCommonUranium",
    "c_Lead": "ResInorgCommonLead",
    "c_Gears": "ResMfg_Tier01_AdaptiveFrame",
    "c_Springs": "ResInorgRareTitanium",
    "c_Spring": "ResInorgRareTitanium",
    "c_Oil": "ResOrgExoticLubricant",
    "c_Cloth": "ResOrgCommonFiber",
    "c_Glass": "ResOrgUncommonCosmetic",
    "c_Plastic": "ResOrgExoticPolymer",
    "c_Rubber": "ResOrgCommonSealant",
    "c_Ceramic": "ResInorgUncommonChlorosilanes_L",
    "c_Antiseptic": "ResOrgUncommonAntimicrobial",
    "c_Crystal": "ResInorgUncommonFluorine_G",
    "c_FiberOptics": "ResMfg_Tier01_ZeroWire",
    "c_Silver": "ResInorgUncommonSilver",
    "c_Gold": "ResInorgRareGold",
    "c_Cork": "ResOrgCommonStructural",
    "c_Leather": "ResOrgCommonFiber",
    "c_Bone": "ResOrgCommonStructural",
    "c_Fiberglass": "ResOrgExoticPolymer",
    "c_Asbestos": "ResInorgUncommonChlorosilanes_L",
    "c_Acid": "ResInorgUncommonChlorosilanes_L",
}

# Early-game Vault 111 + Concord Raider / Boss / Melee / Citizen / Minuteman leveled lists to export & verify
EARLY_LVLI_EDIDS: Tuple[str, ...] = (
    "LL_10mm",
    "LL_10mm_Pistol_Simple",
    "LL_PipeGun",
    "LL_PipeGun_Pistol_SemiAuto",
    "LL_PipeGun_Rifle_SemiAuto",
    "LL_PipeGun_Pistol_Auto",
    "LL_PipeBoltAction",
    "LL_PipeBoltAction_Pistol",
    "LL_PipeBoltAction_Rifle",
    "LL_PipeRevolver",
    "LL_PipeRevolver_Pistol",
    "LL_PipeRevolver_Rifle_SemiAuto",
    "LL_DoubleBarrelShotgun",
    "LL_PoolCue_Simple",
    "LL_TireIron_Simple",
    "LL_Switchblade_Simple",
    "LL_LaserMusket_Short",
    "LL_LaserMusket",
    "MQ102_LL_LaserMusket",
    "LL_HandmadeGun",
    "LLI_Weapons_Citizen",
    "LLI_Raider_Weapons",
    "LLI_Raider_Weapons_Boss",
    "LLI_Raider_Melee_Simple",
    "LLI_Raider_Melee",
    "LLI_Raider_Grenade_frag_15",
    "LL_Minutemen_Weapons_NonAuto",
    "LL_Minutemen_Weapons_Auto",
    "LL_Minutemen_Weapons_Random",
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: os.PathLike[str] | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def log_moved_file(moved_log: Optional[str], src_path: str, dst_path: str, reason: str) -> None:
    if not moved_log:
        return
    os.makedirs(os.path.dirname(os.path.abspath(moved_log)), exist_ok=True)
    with open(moved_log, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(f"MOVE {src_path} -> {dst_path} ({reason})\n")


def move_aside_no_delete(src_path: str, scratch_dir: str, moved_log: Optional[str], reason: str) -> Optional[str]:
    if not os.path.exists(src_path):
        return None
    os.makedirs(scratch_dir, exist_ok=True)
    base = os.path.basename(src_path)
    idx = 0
    while True:
        cand = os.path.join(scratch_dir, f"{idx:03d}_{base}")
        if not os.path.exists(cand):
            break
        idx += 1
    os.replace(src_path, cand)
    log_moved_file(moved_log, src_path, cand, reason)
    return cand


# ---------------------------------------------------------------------------
# Pure-Python Fallout4.esm Reader (zero third-party site-packages required)
# ---------------------------------------------------------------------------


def _iter_subrecords(data: bytes) -> Iterator[Tuple[bytes, bytes]]:
    pos, n, big = 0, len(data), None
    while pos + 6 <= n:
        sig = data[pos : pos + 4]
        sz = struct.unpack_from("<H", data, pos + 4)[0]
        pos += 6
        if big is not None:
            sz, big = big, None
        if sig == b"XXXX":
            big = struct.unpack_from("<I", data, pos)[0]
            pos += sz
            continue
        yield sig, data[pos : pos + sz]
        pos += sz


def _record_payload(buf: mmap.mmap | bytes, off: int) -> bytes:
    _typ, sz, flg, _fid = _REC_HDR.unpack_from(buf, off)
    raw = buf[off + 24 : off + 24 + sz]
    if flg & _COMPRESSED_FLAG:
        return zlib.decompress(bytes(raw[4:]))
    return bytes(raw)


def _iter_esm_items(buf: mmap.mmap | bytes, start: int, end: int) -> Iterator[Tuple[Any, ...]]:
    off = start
    while off + 24 <= end:
        typ = bytes(buf[off : off + 4])
        if typ == b"GRUP":
            _t, gsz, label, gtype = _GRP_HDR.unpack_from(buf, off)
            yield ("GRUP", off, off + gsz, label, gtype)
            off += gsz
        else:
            _t, sz, flg, fid = _REC_HDR.unpack_from(buf, off)
            yield (typ, off, flg, fid)
            off += 24 + sz


def _zstr(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("cp1252", errors="replace")


def _load_fo4_strings(fo4_data: str) -> Dict[int, str]:
    lut: Dict[int, str] = {}
    iba2 = os.path.join(fo4_data, "Fallout4 - Interface.ba2")
    if not os.path.isfile(iba2):
        return lut
    arc = ba2mod.Ba2(iba2)
    idx = arc.find("Strings/Fallout4_en.STRINGS")
    if idx is None:
        return lut
    raw = arc.read(idx)
    if len(raw) < 8:
        return lut
    count, _data_sz = struct.unpack_from("<II", raw, 0)
    base = 8 + count * 8
    for i in range(count):
        sid, off = struct.unpack_from("<II", raw, 8 + i * 8)
        pos = base + off
        end = raw.find(b"\x00", pos)
        if end != -1:
            lut[sid] = raw[pos:end].decode("utf-8", errors="replace")
    return lut


def _lstr(raw: bytes, lut: Mapping[int, str]) -> str:
    if not raw:
        return ""
    if len(raw) == 4:
        sid = struct.unpack_from("<I", raw, 0)[0]
        if sid in lut:
            return lut[sid]
    return _zstr(raw)


def parse_fo4_weap_dnam(raw: bytes) -> Dict[str, Any]:
    """Decode Fallout 4 WEAP.DNAM (132-byte binary layout)."""
    if len(raw) < 70:
        raise ValueError(f"WEAP.DNAM too short ({len(raw)} bytes)")
    ammo_fid = struct.unpack_from("<I", raw, 0)[0]
    speed = struct.unpack_from("<f", raw, 4)[0]
    reload_speed = struct.unpack_from("<f", raw, 8)[0]
    reach = struct.unpack_from("<f", raw, 12)[0]
    min_range = struct.unpack_from("<f", raw, 16)[0]
    max_range = struct.unpack_from("<f", raw, 20)[0]
    attack_delay_sec = struct.unpack_from("<f", raw, 24)[0]
    out_of_range_mult = struct.unpack_from("<f", raw, 32)[0]
    capacity = struct.unpack_from("<H", raw, 52)[0]
    weight = struct.unpack_from("<f", raw, 59)[0]
    value = struct.unpack_from("<I", raw, 63)[0]
    base_damage = struct.unpack_from("<H", raw, 67)[0]
    attack_seconds = struct.unpack_from("<f", raw, 106)[0] if len(raw) >= 110 else 0.0
    ap_cost = struct.unpack_from("<f", raw, 112)[0] if len(raw) >= 116 else 0.0
    return {
        "ammo_fid": f"{ammo_fid:08X}",
        "speed": round(speed, 5),
        "reload_speed": round(reload_speed, 5),
        "reach": round(reach, 5),
        "min_range": round(min_range, 5),
        "max_range": round(max_range, 5),
        "attack_delay_sec": round(attack_delay_sec, 5),
        "out_of_range_mult": round(out_of_range_mult, 5),
        "capacity": int(capacity),
        "weight": round(weight, 5),
        "value": int(value),
        "base_damage": int(base_damage),
        "attack_seconds": round(attack_seconds, 5),
        "ap_cost": round(ap_cost, 5),
    }


def parse_fo4_omod_data(raw: bytes) -> Dict[str, Any]:
    """Decode Fallout 4 weapon OMOD.DATA binary header, attach point, slots, includes, and 24-byte property modifiers."""
    if len(raw) < 24:
        return {"attach_point_fid": "00000000", "slots": [], "includes": [], "properties": []}
    inc_cnt, prop_cnt = struct.unpack_from("<II", raw, 0)
    form_kind = raw[10:14].decode("latin-1", errors="replace")
    ap_fid = struct.unpack_from("<I", raw, 16)[0]
    slot_cnt = struct.unpack_from("<I", raw, 20)[0]
    pos = 24
    slots: List[str] = []
    for _ in range(min(slot_cnt, 64)):
        if pos + 4 <= len(raw):
            slots.append(f"{struct.unpack_from('<I', raw, pos)[0]:08X}")
            pos += 4
    includes: List[str] = []
    for _ in range(min(inc_cnt, 64)):
        if pos + 7 <= len(raw):
            includes.append(f"{struct.unpack_from('<I', raw, pos)[0]:08X}")
            pos += 7
    if pos + 4 <= len(raw):
        pos += 4
    props: List[Dict[str, Any]] = []
    for _ in range(min(prop_cnt, 128)):
        if pos + 24 > len(raw):
            break
        vt = raw[pos]
        ft = raw[pos + 4]
        prop_id = raw[pos + 8]
        r1 = raw[pos + 12 : pos + 16]
        r2 = raw[pos + 16 : pos + 20]
        step = struct.unpack_from("<f", raw, pos + 20)[0]
        if vt == 1:  # Float
            v1: Any = round(struct.unpack_from("<f", r1, 0)[0], 6)
            v2: Any = round(struct.unpack_from("<f", r2, 0)[0], 6)
        elif vt == 4:  # FormID + Int/Float
            v1 = f"{struct.unpack_from('<I', r1, 0)[0]:08X}"
            v2 = struct.unpack_from("<i", r2, 0)[0]
        else:
            v1 = struct.unpack_from("<i", r1, 0)[0]
            v2 = struct.unpack_from("<i", r2, 0)[0]
        props.append({"vt": vt, "ft": ft, "prop": prop_id, "v1": v1, "v2": v2, "step": round(step, 5)})
        pos += 24
    return {
        "form_kind": form_kind,
        "attach_point_fid": f"{ap_fid:08X}",
        "slots": slots,
        "includes": includes,
        "properties": props,
    }


def _apply_default_omods(
    base_dnam: Mapping[str, Any],
    base_energy_dmg: int,
    default_omod_records: Sequence[Mapping[str, Any]],
) -> Dict[str, Any]:
    """Compute effective weapon stats after applying default OBTS OMOD property modifiers (FO4 base * (1 + sum_mults) + sum_adds)."""
    wt_mult = 0.0
    wt_add = 0.0
    val_mult = 0.0
    val_add = 0.0
    dmg_mult = 0.0
    dmg_add = 0.0
    min_rng_mult = 0.0
    min_rng_add = 0.0
    max_rng_mult = 0.0
    max_rng_add = 0.0
    spd_mult = 0.0
    spd_add = 0.0
    dly_mult = 0.0
    cap_mult = 0.0
    cap_add = 0
    ap_mult = 0.0

    for om in default_omod_records:
        for pr in om.get("data", {}).get("properties", []):
            vt, ft, pid, v1 = pr["vt"], pr["ft"], pr["prop"], pr["v1"]
            if not isinstance(v1, (int, float)):
                continue
            # FO4 WEAP ObjectMod Property enum on default OBTS[0] standard parts:
            # 2=MinRange, 3=MaxRange, 7=Speed, 29=Value, 30=Weight, 79=AttackActionPointCost
            # (Note: 33 is Recoil, 76 is ReloadSpeed; standard OBTS[0] receivers/mags do not alter base_damage or capacity.)
            if pid == 30 and vt == 1:
                if ft == 1:
                    wt_mult += float(v1)
                elif ft == 2:
                    wt_add += float(v1)
            elif pid == 29 and vt == 1:
                if ft == 1:
                    val_mult += float(v1)
                elif ft == 2:
                    val_add += float(v1)
            elif pid == 2 and vt == 1:
                if ft == 1:
                    min_rng_mult += float(v1)
                elif ft == 2:
                    min_rng_add += float(v1)
            elif pid == 3 and vt == 1:
                if ft == 1:
                    max_rng_mult += float(v1)
                elif ft == 2:
                    max_rng_add += float(v1)
            elif pid == 7 and vt == 1:
                if ft == 1:
                    spd_mult += float(v1)
                elif ft == 2:
                    spd_add += float(v1)
            elif pid == 79 and vt == 1:
                if ft == 1:
                    ap_mult += float(v1)

    eff_wt = max(0.0, float(base_dnam["weight"]) * (1.0 + wt_mult) + wt_add)
    eff_val = max(0, int(math.floor(float(base_dnam["value"]) * (1.0 + val_mult) + val_add + 0.5 + 1e-9)))
    eff_phys_dmg = max(0.0, float(base_dnam["base_damage"]) * (1.0 + dmg_mult) + dmg_add)
    eff_energy_dmg = max(0, int(math.floor(float(base_energy_dmg) * (1.0 + dmg_mult) + 0.5)))
    eff_cap = max(0, int(math.floor(float(base_dnam["capacity"]) * (1.0 + cap_mult) + 0.5)) + cap_add)
    eff_spd = max(0.05, float(base_dnam["speed"]) * (1.0 + spd_mult) + spd_add)
    eff_ap = max(0.0, float(base_dnam["ap_cost"]) * (1.0 + ap_mult))
    # Convert FO4 units (1 unit = 1.428 cm -> / 70.0 m) for Starfield weapon meter ranges when gun > 10 units
    raw_min_rng = max(0.0, float(base_dnam["min_range"]) * (1.0 + min_rng_mult) + min_rng_add)
    raw_max_rng = max(raw_min_rng, float(base_dnam["max_range"]) * (1.0 + max_rng_mult) + max_rng_add)
    return {
        "effective_weight": round(eff_wt, 4),
        "effective_value": eff_val,
        "effective_physical_damage": round(eff_phys_dmg, 4),
        "effective_energy_damage": eff_energy_dmg,
        "effective_capacity": eff_cap,
        "effective_speed": round(eff_spd, 5),
        "effective_attack_delay_sec": round(float(base_dnam["attack_delay_sec"]) * (1.0 + dly_mult), 5),
        "effective_ap_cost": round(eff_ap, 4),
        "effective_min_range_fo4": round(raw_min_rng, 3),
        "effective_max_range_fo4": round(raw_max_rng, 3),
        "effective_min_range_m": round(raw_min_rng * convert_static.UNIT_SCALE, 3),
        "effective_max_range_m": round(raw_max_rng * convert_static.UNIT_SCALE, 3),
    }


def extract_fo4_early_weapons_spec(fo4_data: str, out_json_path: Optional[str] = None) -> Dict[str, Any]:
    """Read Fallout4.esm directly and extract all early-game WEAP, AMMO, OMOD, COBJ, LVLI, and SNDR records."""
    fo4_esm = os.path.join(fo4_data, "Fallout4.esm")
    strings_lut = _load_fo4_strings(fo4_data)

    kywds: Dict[str, str] = {}
    cmpos: Dict[str, Dict[str, Any]] = {}
    ammos_by_fid: Dict[str, Dict[str, Any]] = {}
    ammos_by_edid: Dict[str, Dict[str, Any]] = {}
    weaps_by_fid: Dict[str, Dict[str, Any]] = {}
    weaps_by_edid: Dict[str, Dict[str, Any]] = {}
    omods_by_fid: Dict[str, Dict[str, Any]] = {}
    cobjs_by_fid: Dict[str, Dict[str, Any]] = {}
    lvlis_by_fid: Dict[str, Dict[str, Any]] = {}
    lvlis_by_edid: Dict[str, Dict[str, Any]] = {}
    expls_by_edid: Dict[str, Dict[str, Any]] = {}
    projs_by_edid: Dict[str, Dict[str, Any]] = {}
    sndrs_by_fid: Dict[str, Dict[str, Any]] = {}

    with open(fo4_esm, "rb") as fh:
        buf = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            typ, t4sz, _, _ = _REC_HDR.unpack_from(buf, 0)
            if typ != b"TES4":
                raise ValueError(f"{fo4_esm}: missing TES4 header")
            body = 24 + t4sz

            for grp in _iter_esm_items(buf, body, len(buf)):
                if grp[0] != "GRUP":
                    continue
                label = grp[3]
                gs, ge = grp[1] + 24, grp[2]

                if label == b"KYWD":
                    for rt, roff, _, rfid in _iter_esm_items(buf, gs, ge):
                        if rt == b"KYWD":
                            for sg, dd in _iter_subrecords(_record_payload(buf, roff)):
                                if sg == b"EDID":
                                    kywds[f"{rfid:08X}"] = _zstr(dd)
                                    break
                elif label == b"CMPO":
                    for rt, roff, _, rfid in _iter_esm_items(buf, gs, ge):
                        if rt == b"CMPO":
                            ed, full = "", ""
                            for sg, dd in _iter_subrecords(_record_payload(buf, roff)):
                                if sg == b"EDID":
                                    ed = _zstr(dd)
                                elif sg == b"FULL":
                                    full = _lstr(dd, strings_lut)
                            cmpos[f"{rfid:08X}"] = {"fid": f"{rfid:08X}", "edid": ed, "full": full}
                elif label == b"AMMO":
                    for rt, roff, rflg, rfid in _iter_esm_items(buf, gs, ge):
                        if rt != b"AMMO":
                            continue
                        rec: Dict[str, Any] = {"fid": f"{rfid:08X}", "flags": rflg, "value": 0, "weight": 0.0, "damage": 0.0}
                        for sg, dd in _iter_subrecords(_record_payload(buf, roff)):
                            if sg == b"EDID":
                                rec["edid"] = _zstr(dd)
                            elif sg == b"FULL":
                                rec["full"] = _lstr(dd, strings_lut)
                            elif sg == b"ONAM":
                                rec["short_name"] = _lstr(dd, strings_lut)
                            elif sg == b"MODL":
                                rec["modl"] = _zstr(dd)
                            elif sg == b"DATA" and len(dd) >= 8:
                                val, wt = struct.unpack_from("<If", dd, 0)
                                rec["value"] = int(val)
                                rec["weight"] = round(wt, 6)
                            elif sg == b"DNAM" and len(dd) >= 12:
                                proj_fid, aflags, admg = struct.unpack_from("<IIf", dd, 0)
                                rec["proj_fid"] = f"{proj_fid:08X}"
                                rec["ammo_flags"] = int(aflags)
                                rec["damage"] = round(admg, 4)
                        ammos_by_fid[rec["fid"]] = rec
                        if "edid" in rec:
                            ammos_by_edid[rec["edid"]] = rec
                elif label == b"EXPL":
                    for rt, roff, _, rfid in _iter_esm_items(buf, gs, ge):
                        if rt != b"EXPL":
                            continue
                        rec = {"fid": f"{rfid:08X}", "damage": 0.0, "force": 0.0, "inner_radius": 0.0, "outer_radius": 0.0}
                        for sg, dd in _iter_subrecords(_record_payload(buf, roff)):
                            if sg == b"EDID":
                                rec["edid"] = _zstr(dd)
                            elif sg == b"FULL":
                                rec["full"] = _lstr(dd, strings_lut)
                            elif sg == b"DATA" and len(dd) >= 36:
                                force, dmg, outer_r, is_r = struct.unpack_from("<4f", dd, 16)
                                inner_r = struct.unpack_from("<f", dd, 44)[0] if len(dd) >= 48 else outer_r * 0.25
                                rec.update({
                                    "force": round(force, 3),
                                    "damage": round(dmg, 3),
                                    "outer_radius_fo4": round(outer_r, 3),
                                    "inner_radius_fo4": round(inner_r, 3),
                                    "is_radius_fo4": round(is_r, 3),
                                })
                        if "edid" in rec:
                            expls_by_edid[rec["edid"]] = rec
                elif label == b"PROJ":
                    for rt, roff, _, rfid in _iter_esm_items(buf, gs, ge):
                        if rt != b"PROJ":
                            continue
                        rec = {"fid": f"{rfid:08X}", "speed_fo4": 1000.0, "gravity": 1.0}
                        for sg, dd in _iter_subrecords(_record_payload(buf, roff)):
                            if sg == b"EDID":
                                rec["edid"] = _zstr(dd)
                            elif sg == b"MODL":
                                rec["modl"] = _zstr(dd)
                            elif sg in (b"DNAM", b"DATA") and len(dd) >= 12:
                                grav, spd = struct.unpack_from("<ff", dd, 4)
                                rec["gravity"] = round(grav, 5)
                                rec["speed_fo4"] = round(spd, 3)
                        if "edid" in rec:
                            projs_by_edid[rec["edid"]] = rec
                elif label == b"OMOD":
                    for rt, roff, _, rfid in _iter_esm_items(buf, gs, ge):
                        if rt != b"OMOD":
                            continue
                        rec = {"fid": f"{rfid:08X}", "mnam": [], "modl": "", "full": ""}
                        for sg, dd in _iter_subrecords(_record_payload(buf, roff)):
                            if sg == b"EDID":
                                rec["edid"] = _zstr(dd)
                            elif sg == b"FULL":
                                rec["full"] = _lstr(dd, strings_lut)
                            elif sg == b"DESC":
                                rec["desc"] = _lstr(dd, strings_lut)
                            elif sg == b"MODL":
                                rec["modl"] = _zstr(dd)
                            elif sg == b"LNAM" and len(dd) == 4:
                                rec["lnam_misc"] = f"{struct.unpack_from('<I', dd, 0)[0]:08X}"
                            elif sg == b"MNAM":
                                rec["mnam"] = [f"{struct.unpack_from('<I', dd, o)[0]:08X}" for o in range(0, len(dd) - 3, 4)]
                            elif sg == b"DATA":
                                rec["data"] = parse_fo4_omod_data(dd)
                        omods_by_fid[rec["fid"]] = rec
                elif label == b"WEAP":
                    for rt, roff, rflg, rfid in _iter_esm_items(buf, gs, ge):
                        if rt != b"WEAP":
                            continue
                        rec = {
                            "fid": f"{rfid:08X}",
                            "flags": rflg,
                            "kwda": [],
                            "appr": [],
                            "dama": [],
                            "obts_templates": [],
                        }
                        in_obte = False
                        for sg, dd in _iter_subrecords(_record_payload(buf, roff)):
                            if sg == b"EDID":
                                rec["edid"] = _zstr(dd)
                            elif sg == b"FULL":
                                rec["full"] = _lstr(dd, strings_lut)
                            elif sg == b"MODL" and "modl" not in rec:
                                rec["modl"] = _zstr(dd)
                            elif sg == b"APPR":
                                rec["appr"] = [f"{struct.unpack_from('<I', dd, o)[0]:08X}" for o in range(0, len(dd) - 3, 4)]
                            elif sg == b"OBTE":
                                in_obte = True
                            elif sg == b"STOP":
                                in_obte = False
                            elif sg == b"KWDA" and not in_obte:
                                rec["kwda"] = [f"{struct.unpack_from('<I', dd, o)[0]:08X}" for o in range(0, len(dd) - 3, 4)]
                            elif sg == b"DAMA":
                                for o in range(0, len(dd) - 7, 8):
                                    dt_fid, amt_u32 = struct.unpack_from("<II", dd, o)
                                    rec["dama"].append({"dt_fid": f"{dt_fid:08X}", "amount": int(amt_u32)})
                            elif sg == b"DNAM":
                                rec["dnam"] = parse_fo4_weap_dnam(dd)
                            elif sg == b"OBTS":
                                rec["obts_templates"].append(dd.hex())
                        weaps_by_fid[rec["fid"]] = rec
                        if "edid" in rec:
                            weaps_by_edid[rec["edid"]] = rec
                elif label == b"COBJ":
                    for rt, roff, _, rfid in _iter_esm_items(buf, gs, ge):
                        if rt != b"COBJ":
                            continue
                        rec = {"fid": f"{rfid:08X}", "fvpa": [], "created_count": 1}
                        for sg, dd in _iter_subrecords(_record_payload(buf, roff)):
                            if sg == b"EDID":
                                rec["edid"] = _zstr(dd)
                            elif sg == b"CNAM" and len(dd) == 4:
                                rec["cnam_created"] = f"{struct.unpack_from('<I', dd, 0)[0]:08X}"
                            elif sg == b"BNAM" and len(dd) == 4:
                                rec["bnam_bench"] = f"{struct.unpack_from('<I', dd, 0)[0]:08X}"
                            elif sg == b"FVPA":
                                for o in range(0, len(dd) - 7, 8):
                                    cf, cc = struct.unpack_from("<II", dd, o)
                                    rec["fvpa"].append({"comp_fid": f"{cf:08X}", "count": int(cc)})
                            elif sg == b"INTV" and len(dd) >= 2:
                                rec["created_count"] = int(struct.unpack_from("<H", dd, 0)[0])
                        cobjs_by_fid[rec["fid"]] = rec
                elif label == b"LVLI":
                    for rt, roff, _, rfid in _iter_esm_items(buf, gs, ge):
                        if rt != b"LVLI":
                            continue
                        rec = {"fid": f"{rfid:08X}", "chance_none": 0, "lvlf": 0, "entries": []}
                        for sg, dd in _iter_subrecords(_record_payload(buf, roff)):
                            if sg == b"EDID":
                                rec["edid"] = _zstr(dd)
                            elif sg == b"LVLD" and len(dd) >= 1:
                                rec["chance_none"] = int(dd[0])
                            elif sg == b"LVLF" and len(dd) >= 1:
                                rec["lvlf"] = int(dd[0])
                            elif sg == b"LVLO" and len(dd) >= 12:
                                lvl, _, obj, cnt = struct.unpack_from("<HHII", dd, 0)
                                ch = int(dd[12]) if len(dd) > 12 else 0
                                rec["entries"].append({
                                    "level": int(lvl),
                                    "form_fid": f"{obj:08X}",
                                    "count": int(cnt & 0xFFFF),
                                    "chance_none": ch,
                                })
                        lvlis_by_fid[rec["fid"]] = rec
                        if "edid" in rec:
                            lvlis_by_edid[rec["edid"]] = rec
                elif label == b"SNDR":
                    for rt, roff, _, rfid in _iter_esm_items(buf, gs, ge):
                        if rt != b"SNDR":
                            continue
                        rec = {"fid": f"{rfid:08X}", "anam": []}
                        for sg, dd in _iter_subrecords(_record_payload(buf, roff)):
                            if sg == b"EDID":
                                rec["edid"] = _zstr(dd)
                            elif sg == b"ANAM":
                                rec["anam"].append(_zstr(dd))
                        if rec["anam"]:
                            sndrs_by_fid[rec["fid"]] = rec
        finally:
            buf.close()

    # Build ammo export specs
    fo4_ammo_fid_to_out_edid: Dict[str, str] = {}
    ammo_specs: List[Dict[str, Any]] = []
    for acfg in EARLY_AMMO_CONFIGS:
        src_ammo = ammos_by_edid[acfg["fo4_ammo_edid"]]
        fo4_ammo_fid_to_out_edid[src_ammo["fid"]] = acfg["edid_out"]
        nif_rel = sw.AMMO_NIF_RELS[acfg["nif_key"]]
        model_rel = nif_rel[len("meshes/") :].replace("/", "\\")
        ammo_specs.append({
            "ammo_key": acfg["ammo_key"],
            "edid_out": acfg["edid_out"],
            "fo4_fid": src_ammo["fid"],
            "fo4_edid": src_ammo["edid"],
            "full_name": src_ammo.get("full") or acfg["fo4_ammo_edid"],
            "short_name": src_ammo.get("short_name") or src_ammo.get("full") or acfg["ammo_key"],
            "value": src_ammo["value"],
            "weight": src_ammo["weight"],
            "damage": src_ammo["damage"],
            "non_playable": bool(acfg.get("non_playable", False)),
            "model": model_rel,
            "nif_rel": nif_rel,
            "sf_donor_edid": acfg["sf_donor_edid"],
        })

    # Index loose_mod MISC -> OMOD and COBJ -> OMOD
    loose_to_omod: Dict[str, str] = {}
    for ofid, om in omods_by_fid.items():
        if "lnam_misc" in om:
            loose_to_omod[om["lnam_misc"]] = ofid
    cobj_by_omod_fid: Dict[str, Dict[str, Any]] = {}
    for cfid, cb in cobjs_by_fid.items():
        cnam = cb.get("cnam_created", "")
        target_om = cnam if cnam in omods_by_fid else loose_to_omod.get(cnam)
        if target_om and target_om not in cobj_by_omod_fid:
            cobj_by_omod_fid[target_om] = cb

    # Build weapon export specs + collect weapon family ma_* keywords & attach points
    fo4_weap_fid_to_primary_out_edid: Dict[str, str] = {}
    fo4_weap_fid_to_rifle_out_edid: Dict[str, str] = {}
    needed_ma_fids: Set[str] = set()
    needed_ap_fids: Set[str] = set()
    default_omod_fids_used: Set[str] = set()
    weapon_specs: List[Dict[str, Any]] = []

    for wcfg in EARLY_WEAPON_CONFIGS:
        src_w = weaps_by_edid[wcfg["fo4_weap_edid"]]
        dnam = src_w["dnam"]
        energy_dmg = sum(int(d["amount"]) for d in src_w.get("dama", []))

        # Resolve ma_* keyword(s) on this weapon
        ma_kws = [kf for kf in src_w["kwda"] if kywds.get(kf, "").startswith("ma_") and "MaterialSwaps" not in kywds.get(kf, "") and "CanHaveNull" not in kywds.get(kf, "") and "BallisticGun" not in kywds.get(kf, "") and "Handmade_Nonshotgun" not in kywds.get(kf, "")]
        primary_ma_fid = ma_kws[0] if ma_kws else ""
        if primary_ma_fid:
            needed_ma_fids.add(primary_ma_fid)
        for ap_fid in src_w.get("appr", []):
            if not kywds.get(ap_fid, "").endswith("Legendary") and not kywds.get(ap_fid, "").endswith("WeaponMaterial"):
                needed_ap_fids.add(ap_fid)

        # Decode OBTS default OMODs for the chosen template index
        default_omods: List[Dict[str, Any]] = []
        obts_idx = wcfg.get("obts_index")
        if obts_idx is not None and obts_idx < len(src_w["obts_templates"]):
            ob_bytes = bytes.fromhex(src_w["obts_templates"][obts_idx])
            seen_om: Set[str] = set()
            for off in range(0, max(0, len(ob_bytes) - 3)):
                cand = f"{struct.unpack_from('<I', ob_bytes, off)[0]:08X}"
                if cand in omods_by_fid and cand not in seen_om:
                    om_ed = omods_by_fid[cand].get("edid", "")
                    if not om_ed.startswith("modcol_"):
                        seen_om.add(cand)
                        default_omods.append(omods_by_fid[cand])
                        default_omod_fids_used.add(cand)
                        ap_f = omods_by_fid[cand].get("data", {}).get("attach_point_fid", "00000000")
                        if ap_f in kywds:
                            needed_ap_fids.add(ap_f)

        eff = _apply_default_omods(dnam, energy_dmg, default_omods)
        nif_rel = sw.WEAPON_NIF_RELS[wcfg["nif_key"]]
        model_rel = nif_rel[len("meshes/") :].replace("/", "\\")
        ammo_out_edid = fo4_ammo_fid_to_out_edid.get(dnam["ammo_fid"], "")

        if src_w["fid"] not in fo4_weap_fid_to_primary_out_edid:
            fo4_weap_fid_to_primary_out_edid[src_w["fid"]] = wcfg["edid_out"]
        if "rifle" in wcfg["config_key"]:
            fo4_weap_fid_to_rifle_out_edid[src_w["fid"]] = wcfg["edid_out"]

        expl_info = None
        proj_info = None
        if wcfg.get("fo4_expl_edid") and wcfg["fo4_expl_edid"] in expls_by_edid:
            ex = expls_by_edid[wcfg["fo4_expl_edid"]]
            expl_info = {
                "edid_out": f"FO4_WE_{ex['edid']}",
                "fo4_fid": ex["fid"],
                "fo4_edid": ex["edid"],
                "full_name": ex.get("full") or wcfg["display_name"],
                "damage": ex["damage"],
                "force": ex["force"],
                "inner_radius_m": round(ex["inner_radius_fo4"] * convert_static.UNIT_SCALE, 3),
                "outer_radius_m": round(ex["outer_radius_fo4"] * convert_static.UNIT_SCALE, 3),
            }
        if wcfg.get("fo4_proj_edid") and wcfg["fo4_proj_edid"] in projs_by_edid:
            pr = projs_by_edid[wcfg["fo4_proj_edid"]]
            p_nif_rel = sw.PROJ_NIF_RELS[wcfg["proj_key"]]
            proj_info = {
                "edid_out": f"FO4_WE_{pr['edid']}",
                "fo4_fid": pr["fid"],
                "fo4_edid": pr["edid"],
                "model": p_nif_rel[len("meshes/") :].replace("/", "\\"),
                "nif_rel": p_nif_rel,
                "speed_m_s": round(pr["speed_fo4"] * convert_static.UNIT_SCALE, 3),
                "gravity": pr["gravity"],
            }

        # Match SNDR records for this weapon
        matched_sndrs: List[Dict[str, Any]] = []
        for sfid, srec in sorted(sndrs_by_fid.items()):
            sed = srec.get("edid", "")
            joined = (sed + " " + " ".join(srec["anam"])).lower()
            if any(tok in joined for tok in wcfg["sound_tokens"]):
                matched_sndrs.append({
                    "fo4_fid": sfid,
                    "fo4_edid": sed,
                    "files": srec["anam"],
                })

        weapon_specs.append({
            "config_key": wcfg["config_key"],
            "edid_out": wcfg["edid_out"],
            "display_name": wcfg["display_name"],
            "fo4_fid": src_w["fid"],
            "fo4_edid": src_w["edid"],
            "fo4_full": src_w.get("full", ""),
            "obts_index": obts_idx,
            "nif_key": wcfg["nif_key"],
            "nif_rel": nif_rel,
            "model": model_rel,
            "sf_donor_edid": wcfg["sf_donor_edid"],
            "sf_impact_kind": wcfg["sf_impact_kind"],
            "anim_grip": wcfg["anim_grip"],
            "non_playable": bool(wcfg.get("non_playable", False)),
            "ammo_edid_out": ammo_out_edid,
            "fo4_ammo_fid": dnam["ammo_fid"],
            "ma_keyword_fid": primary_ma_fid,
            "ma_keyword_edid": f"FO4_WE_{kywds[primary_ma_fid]}" if primary_ma_fid in kywds else "",
            "attach_point_edids": [
                f"FO4_WE_{kywds[af]}"
                for af in src_w.get("appr", [])
                if af in needed_ap_fids and af in kywds
            ],
            "base_dnam": dnam,
            "base_dama": src_w.get("dama", []),
            "default_omods": [
                {
                    "fo4_fid": om["fid"],
                    "fo4_edid": om.get("edid", ""),
                    "edid_out": f"FO4_WE_{om.get('edid', om['fid'])}",
                    "full_name": om.get("full", ""),
                    "fo4_modl": om.get("modl", ""),
                }
                for om in default_omods
            ],
            "effective": eff,
            "explosion": expl_info,
            "projectile": proj_info,
            "moving_parts_spec": list(wcfg["moving_parts_spec"]),
            "sndrs": matched_sndrs,
        })

    # Collect all default + craftable OMODs and their COBJ recipes across the 15 early-game weapon ma_* families
    omod_specs: List[Dict[str, Any]] = []
    cobj_specs: List[Dict[str, Any]] = []
    seen_omod_out: Set[str] = set()

    for ofid, om in sorted(omods_by_fid.items(), key=lambda kv: kv[1].get("edid", "")):
        om_ed = om.get("edid", "")
        if not om_ed or om_ed.startswith("modcol_"):
            continue
        target_mas = [mf for mf in om.get("mnam", []) if mf in needed_ma_fids]
        is_default = ofid in default_omod_fids_used
        has_cobj = ofid in cobj_by_omod_fid
        if not target_mas and not is_default:
            continue
        if not is_default and not has_cobj:
            continue
        ap_fid = om.get("data", {}).get("attach_point_fid", "00000000")
        if ap_fid in kywds:
            needed_ap_fids.add(ap_fid)
        out_ed = f"FO4_WE_{om_ed}"
        if out_ed in seen_omod_out:
            continue
        seen_omod_out.add(out_ed)

        omod_entry = {
            "edid_out": out_ed,
            "fo4_fid": ofid,
            "fo4_edid": om_ed,
            "full_name": om.get("full") or om_ed,
            "desc": om.get("desc", ""),
            "fo4_modl": om.get("modl", ""),
            "is_default": is_default,
            "is_craftable": bool(has_cobj and target_mas),
            "attach_point_edid": f"FO4_WE_{kywds[ap_fid]}" if ap_fid in kywds else "",
            "fo4_attach_point_fid": ap_fid,
            "target_ma_edids": [f"FO4_WE_{kywds[mf]}" for mf in target_mas if mf in kywds],
            "properties": om.get("data", {}).get("properties", []),
        }
        omod_specs.append(omod_entry)

        if has_cobj and target_mas:
            cb = cobj_by_omod_fid[ofid]
            comps_out: List[Dict[str, Any]] = []
            for fv in cb.get("fvpa", []):
                cfid = fv["comp_fid"]
                cmpo_ed = cmpos.get(cfid, {}).get("edid", "")
                sf_ires = FO4_CMPO_TO_SF_IRES.get(cmpo_ed, "ResInorgCommonIron")
                if fv["count"] > 0:
                    comps_out.append({
                        "fo4_comp_fid": cfid,
                        "fo4_comp_edid": cmpo_ed,
                        "sf_ires_edid": sf_ires,
                        "count": int(fv["count"]),
                    })
            cobj_specs.append({
                "edid_out": f"FO4_WE_{cb.get('edid', cb['fid'])}",
                "fo4_fid": cb["fid"],
                "fo4_edid": cb.get("edid", ""),
                "created_omod_edid_out": out_ed,
                "fo4_created_omod_fid": ofid,
                "created_count": cb.get("created_count", 1),
                "components": comps_out,
            })

    # Build keyword specs (ma_* and ap_*)
    keyword_specs: List[Dict[str, Any]] = []
    for kfid in sorted(needed_ma_fids | needed_ap_fids):
        if kfid in kywds:
            keyword_specs.append({
                "edid_out": f"FO4_WE_{kywds[kfid]}",
                "fo4_fid": kfid,
                "fo4_edid": kywds[kfid],
                "kind": "ma" if kfid in needed_ma_fids else "ap",
            })

    # Build early-game LVLI leveled-list specs (recursively resolving intermediate child LVLIs in leaf-first order)
    lvli_specs: List[Dict[str, Any]] = []
    emitted_lvli: Dict[str, Optional[str]] = {}
    visiting_lvli: Set[str] = set()

    def emit_lvli(lfid: str) -> Optional[str]:
        if lfid in emitted_lvli:
            return emitted_lvli[lfid]
        if lfid in visiting_lvli or lfid not in lvlis_by_fid:
            return None
        visiting_lvli.add(lfid)
        src_lv = lvlis_by_fid[lfid]
        led = src_lv.get("edid", "") or lfid
        if led.startswith("VRWorkshopShared_"):
            visiting_lvli.discard(lfid)
            emitted_lvli[lfid] = None
            return None
        out_ed = f"FO4_WE_{led}"
        prefer_rifle = "rifle" in led.lower() or "long" in led.lower()
        entries_out: List[Dict[str, Any]] = []
        for ent in src_lv["entries"]:
            efid = ent["form_fid"]
            if efid in fo4_weap_fid_to_primary_out_edid:
                w_out = (
                    fo4_weap_fid_to_rifle_out_edid.get(efid, fo4_weap_fid_to_primary_out_edid[efid])
                    if prefer_rifle
                    else fo4_weap_fid_to_primary_out_edid[efid]
                )
                entries_out.append({
                    "level": ent["level"],
                    "count": max(1, ent["count"]),
                    "chance_none": ent["chance_none"],
                    "target_kind": "WEAP",
                    "target_edid_out": w_out,
                    "fo4_target_fid": efid,
                })
            elif efid in lvlis_by_fid:
                child_out = emit_lvli(efid)
                if child_out:
                    entries_out.append({
                        "level": ent["level"],
                        "count": max(1, ent["count"]),
                        "chance_none": ent["chance_none"],
                        "target_kind": "LVLI",
                        "target_edid_out": child_out,
                        "fo4_target_fid": efid,
                    })
        visiting_lvli.discard(lfid)
        if entries_out:
            emitted_lvli[lfid] = out_ed
            lvli_specs.append({
                "edid_out": out_ed,
                "fo4_fid": lfid,
                "fo4_edid": led,
                "chance_none": src_lv["chance_none"],
                "lvlf": src_lv["lvlf"],
                "entries": entries_out,
            })
            return out_ed
        emitted_lvli[lfid] = None
        return None

    for led in EARLY_LVLI_EDIDS:
        if led in lvlis_by_edid:
            emit_lvli(lvlis_by_edid[led]["fid"])

    spec = {
        "plugin_name": "FO4SFWeaponsEarly.esm",
        "source_esm": "Fallout4.esm",
        "keywords": keyword_specs,
        "ammos": ammo_specs,
        "weapons": weapon_specs,
        "omods": omod_specs,
        "cobjs": cobj_specs,
        "lvlis": lvli_specs,
    }
    if out_json_path:
        os.makedirs(os.path.dirname(os.path.abspath(out_json_path)), exist_ok=True)
        with open(out_json_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(spec, fh, indent=2)
            fh.write("\n")
    return spec


# ---------------------------------------------------------------------------
# Move-Only / Hardlink-Caching Asset Conversion
# ---------------------------------------------------------------------------


@contextlib.contextmanager
def _no_delete_tempdirs(scratch_root: str) -> Iterator[None]:
    """Patch tempfile.TemporaryDirectory so intermediate texconv files remain under scratch_root with zero deletes."""
    os.makedirs(scratch_root, exist_ok=True)
    orig_td = tempfile.TemporaryDirectory
    counter = {"n": 0}

    class _RetainedTempDir:
        def __init__(self, suffix: Optional[str] = None, prefix: Optional[str] = None, dir: Optional[str] = None, **_kw: Any) -> None:
            counter["n"] += 1
            base_dir = dir or scratch_root
            os.makedirs(base_dir, exist_ok=True)
            self.name = tempfile.mkdtemp(suffix=suffix or "", prefix=prefix or f"td_{counter['n']:04d}_", dir=base_dir)

        def __enter__(self) -> str:
            return self.name

        def __exit__(self, *_exc: Any) -> None:
            return None

        def cleanup(self) -> None:
            return None

    tempfile.TemporaryDirectory = _RetainedTempDir  # type: ignore[misc,assignment]
    try:
        yield
    finally:
        tempfile.TemporaryDirectory = orig_td  # type: ignore[misc,assignment]


def convert_early_weapon_assets(
    fo4_data: str,
    sf_data: str,
    build_assets_dir: str,
    *,
    hardlink_cache_dirs: Sequence[str] = (),
    scratch_dir: Optional[str] = None,
    moved_log: Optional[str] = None,
    content_resources: Optional[str] = None,
    texconv: Optional[str] = None,
) -> Dict[str, Any]:
    """Convert all 20 early-game weapon NIFs, 7 ammo NIFs, and 2 projectile NIFs into `build_assets_dir` with zero deletes."""
    from fo4sf import pipeline, textures

    sw.require_starfield_not_running()
    sw.refuse_unsafe_staging_dir(build_assets_dir, fo4_data=fo4_data, sf_data=sf_data)

    cr_zip, tc_exe = sw._discover_sf_tools(sf_data, content_resources, texconv)
    if not cr_zip or not tc_exe:
        raise sw.StageWeaponsError(f"ContentResources.zip ({cr_zip}) and xtexconv.exe ({tc_exe}) are required")

    os.makedirs(build_assets_dir, exist_ok=True)
    eff_scratch = scratch_dir or os.path.join(os.path.dirname(os.path.abspath(build_assets_dir)), "tmp", "texconv_scratch")
    cache_roots = [os.path.abspath(d) for d in hardlink_cache_dirs if d and os.path.isdir(d)]
    cache_stats = {"mat_hits": 0, "dds_hardlinked": 0, "dds_converted": 0}

    class _CachingConverter(pipeline.Converter):
        def _convert_texture_set(self, stem: str, diffuse: str, normal: str, spec: str, **kwargs: Any) -> str:
            mat_rel = f"materials/{self.prefix}/{stem}.mat"
            for croot in cache_roots:
                cand_mat = os.path.join(croot, *mat_rel.split("/"))
                if not os.path.isfile(cand_mat):
                    continue
                with open(cand_mat, "r", encoding="utf-8") as mfh:
                    mat_txt = mfh.read()
                tex_paths = sw._extract_mat_texture_paths(mat_txt)
                if not tex_paths:
                    continue
                if all(os.path.isfile(os.path.join(croot, *tp.split("/"))) for tp in tex_paths):
                    dst_mat = os.path.join(self.staging, *mat_rel.split("/"))
                    os.makedirs(os.path.dirname(dst_mat), exist_ok=True)
                    with open(dst_mat, "wb") as out_mfh, open(cand_mat, "rb") as in_mfh:
                        out_mfh.write(in_mfh.read())
                    for tp in tex_paths:
                        src_dds = os.path.join(croot, *tp.split("/"))
                        dst_dds = os.path.join(self.staging, *tp.split("/"))
                        os.makedirs(os.path.dirname(dst_dds), exist_ok=True)
                        if not os.path.exists(dst_dds):
                            try:
                                os.link(src_dds, dst_dds)
                                cache_stats["dds_hardlinked"] += 1
                            except OSError:
                                shutil.copy2(src_dds, dst_dds)
                    cache_stats["mat_hits"] += 1
                    return mat_rel.replace("/", "\\")
            cache_stats["dds_converted"] += 1
            return super()._convert_texture_set(stem, diffuse, normal, spec, **kwargs)

    orig_texconv = textures.texconv
    textures.texconv = sw._run_texconv_cp437_safe
    try:
        with _no_delete_tempdirs(eff_scratch):
            src = pipeline.Fo4Archives(fo4_data)

            box_coll_blob: Optional[bytes] = None
            for cand in sw.SF_BOX_COLLISION_CANDIDATES:
                try:
                    box_coll_blob = convert_static.collision_template_from_nif(sw.read_sf_mesh_ba2(sf_data, cand))
                    break
                except (FileNotFoundError, nifmod.NifError, ValueError):
                    continue
            if box_coll_blob is None:
                raise sw.StageWeaponsError("could not locate vanilla box collision template in Starfield - Meshes*.ba2")

            dyn_coll_blob = meshcollision.check_dynamic_template(
                sw.extract_first_physics_blob(sw.read_sf_mesh_ba2(sf_data, meshcollision.DYNAMIC_TEMPLATE_NIF))
            )

            conv_weap = _CachingConverter(
                src,
                build_assets_dir,
                tc_exe,
                cr_zip,
                collision_template=box_coll_blob,
                dynamic_template=dyn_coll_blob,
                prefix="fo4sf",
            )

            wkeys = list(sw.EARLY_WEAPON_KEYS)
            akeys = list(sw.EARLY_AMMO_KEYS)
            donor_colls: Dict[str, Tuple[str, bytes]] = {
                wkey: sw._read_donor_weapon_collision(sf_data, wkey)
                for wkey in wkeys
            }

            built_weapons: Dict[str, sw.HierarchicalWeaponResult] = {}

            p10_rec_rel, p10_rec = sw._read_fo4_mesh_with_fallback(
                src, "meshes/weapons/10mmpistol/10mmpistol_1.nif", "meshes/weapons/10mmpistol/10mmpistol.nif"
            )
            p10_grp_rel, p10_grip = sw._read_fo4_mesh_with_fallback(
                src, "meshes/weapons/10mmpistol/10mmgrip_1.nif", "meshes/weapons/10mmpistol/10mmgrip.nif"
            )
            p10_mag_rel, p10_mag = sw._read_fo4_mesh_with_fallback(
                src, "meshes/weapons/10mmpistol/10mmmag01_1.nif", "meshes/weapons/10mmpistol/10mmmag01.nif"
            )
            built_weapons["10mm"] = sw.build_10mm_weapon(
                p10_rec,
                p10_grip,
                p10_mag,
                conv=conv_weap,
                weapon_collision_blob=donor_colls["10mm"][1],
                source_labels=(p10_rec_rel, p10_grp_rel, p10_mag_rel),
            )

            baton_src_rel, baton_bytes = sw._read_fo4_mesh_with_fallback(
                src, "meshes/weapons/baton/baton.nif", "meshes/weapons/baton/baton_1.nif"
            )
            built_weapons["baton"] = sw.build_baton_weapon(
                baton_bytes,
                conv=conv_weap,
                weapon_collision_blob=donor_colls["baton"][1],
                source_labels=(baton_src_rel,),
            )

            lm_r_rel, lm_rec = sw._read_fo4_mesh_with_fallback(src, "meshes/weapons/lasermusket/lasermusket.nif")
            lm_g_rel, lm_grip = sw._read_fo4_mesh_with_fallback(src, "meshes/weapons/lasermusket/lasermusketmareslegstock.nif")
            lm_b_rel, lm_bar = sw._read_fo4_mesh_with_fallback(src, "meshes/weapons/lasermusket/lasermusketcompact.nif")
            lm_s_rel, lm_sights = sw._read_fo4_mesh_with_fallback(src, "meshes/weapons/lasermusket/lasermusketironssights.nif")
            built_weapons["lasermusket"] = sw.build_laser_musket_weapon(
                lm_rec,
                lm_grip,
                lm_bar,
                lm_sights,
                conv=conv_weap,
                weapon_collision_blob=donor_colls["lasermusket"][1],
                source_labels=(lm_r_rel, lm_g_rel, lm_b_rel, lm_s_rel),
            )

            mg_r_rel, mg_rec = sw._read_fo4_mesh_with_fallback(
                src, "meshes/weapons/minigun/minigun_1.nif", "meshes/weapons/minigun/minigun.nif"
            )
            mg_b_rel, mg_bar = sw._read_fo4_mesh_with_fallback(
                src, "meshes/weapons/minigun/minigunbarrel_1.nif", "meshes/weapons/minigun/minigunbarrel.nif"
            )
            built_weapons["minigun"] = sw.build_minigun_weapon(
                mg_rec,
                mg_bar,
                conv=conv_weap,
                weapon_collision_blob=donor_colls["minigun"][1],
                source_labels=(mg_r_rel, mg_b_rel),
            )

            all_specs = {**sw.ARSENAL_WEAPON_SPECS, **sw.EARLY_EXTRA_WEAPON_SPECS}
            for wkey in wkeys:
                if wkey in built_weapons:
                    continue
                wspec = all_specs[wkey]
                r_rel, r_bytes = sw._read_fo4_mesh_with_fallback(src, wspec.receiver_nif)
                part_bytes_list: List[bytes] = []
                part_labels: List[str] = [r_rel]
                for pspec in wspec.parts:
                    p_rel, p_bytes = sw._read_fo4_mesh_with_fallback(src, pspec.fo4_nif, pspec.fallback_nif)
                    part_bytes_list.append(p_bytes)
                    part_labels.append(p_rel)
                built_weapons[wkey] = sw.build_arsenal_weapon_from_spec(
                    wspec,
                    r_bytes,
                    part_bytes_list,
                    conv=conv_weap,
                    weapon_collision_blob=donor_colls[wkey][1],
                    source_labels=part_labels,
                )

            controllers_rels: Dict[str, str] = {}
            for wkey, wres in built_weapons.items():
                wdst = os.path.join(build_assets_dir, *sw.WEAPON_NIF_RELS[wkey].split("/"))
                os.makedirs(os.path.dirname(wdst), exist_ok=True)
                with open(wdst, "wb") as wfh:
                    wfh.write(wres.nif_bytes)
                for (d_hex, f_hex), mbytes in wres.meshes.items():
                    mdst = os.path.join(build_assets_dir, "geometries", d_hex, f"{f_hex}.mesh")
                    if not os.path.exists(mdst):
                        os.makedirs(os.path.dirname(mdst), exist_ok=True)
                        with open(mdst, "wb") as mfh:
                            mfh.write(mbytes)
                ctrl_rel = os.path.splitext(sw.WEAPON_NIF_RELS[wkey])[0] + "_controllers.json"
                controllers_rels[wkey] = ctrl_rel
                cdst = os.path.join(build_assets_dir, *ctrl_rel.split("/"))
                os.makedirs(os.path.dirname(cdst), exist_ok=True)
                with open(cdst, "w", encoding="utf-8", newline="\n") as cfh:
                    json.dump(wres.controllers, cfh, indent=2)
                    cfh.write("\n")

            conv_ammo = _CachingConverter(
                src,
                build_assets_dir,
                tc_exe,
                cr_zip,
                collision_template=box_coll_blob,
                dynamic_template=dyn_coll_blob,
                prefix="fo4core",
            )
            for akey in akeys:
                fo4_ammo_nif = sw.FO4_AMMO_SOURCES[akey]
                ares = conv_ammo.convert_nif(fo4_ammo_nif)
                if not ares.get("ok"):
                    raise sw.StageWeaponsError(f"failed to convert {akey} ammo NIF ({fo4_ammo_nif}): {ares}")

            for pkey in sw.EARLY_PROJ_KEYS:
                fo4_proj_nif = sw.FO4_PROJ_SOURCES[pkey]
                pres = conv_weap.convert_nif(fo4_proj_nif)
                if not pres.get("ok"):
                    raise sw.StageWeaponsError(f"failed to convert projectile {pkey} NIF ({fo4_proj_nif}): {pres}")

            # Move aside unused _neutral fallback placeholders instead of deleting
            for unused_prefix, c_obj in (("fo4sf", conv_weap), ("fo4core", conv_ammo)):
                if c_obj.stats["materials_fallback"] == 0:
                    n_mat = os.path.join(build_assets_dir, "materials", unused_prefix, "_neutral.mat")
                    move_aside_no_delete(n_mat, eff_scratch, moved_log, "unused_neutral_fallback")
                    for kind in ("color", "normal", "rough"):
                        n_tex = os.path.join(build_assets_dir, "textures", unused_prefix, f"_neutral_{kind}.dds")
                        move_aside_no_delete(n_tex, eff_scratch, moved_log, "unused_neutral_fallback")

            verification = sw.verify_staged_weapons(
                build_assets_dir,
                require_converted_materials=True,
                require_collision=True,
                scope="early",
            )
            manifest = {
                "scope": "early",
                "status": "OFFLINE ONLY - UNPROVEN IN GAME",
                "cache_stats": cache_stats,
                "standin_disclosure": sw.STANDIN_DISCLOSURE,
                "sf_donors": {wkey: {"collision_nif": donor_colls[wkey][0]} for wkey in wkeys},
                "weapons": {
                    wkey: {
                        "nif_rel": sw.WEAPON_NIF_RELS[wkey],
                        "controllers_rel": controllers_rels[wkey],
                        "controller_block_count": wres.controllers.get("total_controller_blocks", 0),
                        "controller_sequences": [
                            seq["name"]
                            for src_info in wres.controllers.get("sources", [])
                            for seq in src_info.get("sequences", [])
                        ],
                        "fo4_part_map": wres.fo4_part_map,
                        "shape_count": len(wres.shape_names),
                        "shape_names": list(wres.shape_names),
                        "skipped_shapes": wres.skipped_shapes,
                        "bounds_min_m": [round(x, 5) for x in wres.bounds_min_m],
                        "bounds_max_m": [round(x, 5) for x in wres.bounds_max_m],
                        "named_nodes_m": {k: [round(c, 5) for c in v] for k, v in wres.named_nodes_m.items()},
                        "node_parents": wres.node_parents,
                        "node_to_shapes": wres.node_to_shapes,
                    }
                    for wkey, wres in built_weapons.items()
                },
                "verification": verification,
            }
            with open(os.path.join(build_assets_dir, "early_weapons_assets_manifest.json"), "w", encoding="utf-8", newline="\n") as mfh:
                json.dump(manifest, mfh, indent=2)
                mfh.write("\n")
            return manifest
    finally:
        textures.texconv = orig_texconv


# ---------------------------------------------------------------------------
# Private FO4 Weapon Sound Extraction & xWMA->WAV PCM Decoding (D-AUDIO-03)
# ---------------------------------------------------------------------------


def parse_and_verify_pcm_wav(wav_bytes: bytes, label: str = "") -> Dict[str, Any]:
    """Verify RIFF WAVE linear PCM format and compute non-zero RMS amplitude."""
    if len(wav_bytes) < 44 or wav_bytes[:4] != b"RIFF" or wav_bytes[8:12] != b"WAVE":
        raise ValueError(f"{label}: invalid RIFF/WAVE header")
    pos = 12
    fmt_info: Optional[Tuple[int, int, int, int]] = None
    pcm_data: Optional[bytes] = None
    while pos + 8 <= len(wav_bytes):
        cid = wav_bytes[pos : pos + 4]
        csz = struct.unpack_from("<I", wav_bytes, pos + 4)[0]
        cbody = wav_bytes[pos + 8 : min(len(wav_bytes), pos + 8 + csz)]
        if cid == b"fmt " and len(cbody) >= 16:
            audio_fmt, channels, sample_rate, _byte_rate, _align, bits = struct.unpack_from("<HHIIHH", cbody, 0)
            fmt_info = (audio_fmt, channels, sample_rate, bits)
        elif cid == b"data":
            pcm_data = cbody
        pos += 8 + csz + (csz & 1)
    if fmt_info is None or pcm_data is None:
        raise ValueError(f"{label}: missing fmt or data chunk")
    audio_fmt, channels, sample_rate, bits = fmt_info
    if audio_fmt != 1:
        raise ValueError(f"{label}: expected linear PCM fmt=1, got fmt={audio_fmt}")
    if channels < 1 or sample_rate <= 0 or bits not in (8, 16, 24, 32):
        raise ValueError(f"{label}: invalid PCM format ch={channels} sr={sample_rate} bits={bits}")
    if len(pcm_data) < (bits // 8) * channels:
        raise ValueError(f"{label}: empty PCM sample payload")

    # Compute normalized RMS across samples
    if bits == 16:
        n_samp = len(pcm_data) // 2
        step = max(1, n_samp // 16384)
        acc = 0.0
        cnt = 0
        for idx in range(0, n_samp * 2 - 1, 2 * step):
            s = struct.unpack_from("<h", pcm_data, idx)[0] / 32768.0
            acc += s * s
            cnt += 1
        rms = math.sqrt(acc / max(1, cnt))
    elif bits == 8:
        acc = 0.0
        for b in pcm_data[:: max(1, len(pcm_data) // 16384)]:
            s = (b - 128) / 128.0
            acc += s * s
        rms = math.sqrt(acc / max(1, len(pcm_data[:: max(1, len(pcm_data) // 16384)])))
    elif bits == 24:
        n_samp = len(pcm_data) // 3
        step = max(1, n_samp // 16384)
        acc = 0.0
        cnt = 0
        for idx in range(0, n_samp * 3 - 2, 3 * step):
            val = pcm_data[idx] | (pcm_data[idx + 1] << 8) | (pcm_data[idx + 2] << 16)
            if val & 0x800000:
                val -= 0x1000000
            s = val / 8388608.0
            acc += s * s
            cnt += 1
        rms = math.sqrt(acc / max(1, cnt))
    else:
        n_samp = len(pcm_data) // 4
        step = max(1, n_samp // 16384)
        acc = 0.0
        cnt = 0
        for idx in range(0, n_samp * 4 - 3, 4 * step):
            s = struct.unpack_from("<i", pcm_data, idx)[0] / 2147483648.0
            acc += s * s
            cnt += 1
        rms = math.sqrt(acc / max(1, cnt))

    if rms <= 1e-6:
        raise ValueError(f"{label}: silent WAV (rms={rms:.8f})")
    duration_sec = len(pcm_data) / float(sample_rate * channels * (bits // 8))
    return {
        "channels": channels,
        "sample_rate": sample_rate,
        "bits_per_sample": bits,
        "pcm_bytes": len(pcm_data),
        "duration_sec": round(duration_sec, 4),
        "rms": round(rms, 6),
    }


def _normalize_sound_ba2_path(raw: str) -> str:
    p = raw.replace("\\", "/").lstrip("/").lower()
    if p.startswith("data/"):
        p = p[5:]
    if p.startswith("fx/"):
        p = "sound/" + p
    return p


def convert_early_weapon_sounds(
    fo4_data: str,
    spec: Mapping[str, Any],
    build_xwm_dir: str,
    out_sounds_dir: str,
    *,
    xwmaencode_exe: Optional[str] = None,
) -> Dict[str, Any]:
    """Extract and decode FO4 early-game weapon sounds into private RIFF PCM `.wav` files."""
    sounds_ba2_path = os.path.join(fo4_data, "Fallout4 - Sounds.ba2")
    if not os.path.isfile(sounds_ba2_path):
        raise FileNotFoundError(f"Missing Fallout4 - Sounds.ba2 under {fo4_data}")
    fo4_root = os.path.dirname(os.path.abspath(fo4_data.rstrip("\\/")))
    xwma_exe = xwmaencode_exe or os.path.join(fo4_root, "Tools", "Audio", "xwmaencode.exe")
    if not os.path.isfile(xwma_exe):
        raise FileNotFoundError(f"Missing xwmaencode.exe at {xwma_exe}")

    s_arc = ba2mod.Ba2(sounds_ba2_path)
    os.makedirs(build_xwm_dir, exist_ok=True)
    os.makedirs(out_sounds_dir, exist_ok=True)

    decoded_cache: Dict[str, Dict[str, Any]] = {}
    per_weapon_sounds: Dict[str, List[Dict[str, Any]]] = {}
    xwm_decoded_count = 0
    pcm_direct_count = 0

    for wspec in spec["weapons"]:
        ckey = wspec["config_key"]
        w_entries: List[Dict[str, Any]] = []
        seen_rels: Set[str] = set()
        for sndr in wspec.get("sndrs", []):
            for raw_file in sndr.get("files", []):
                norm_wav = _normalize_sound_ba2_path(raw_file)
                if not norm_wav.endswith(".wav"):
                    norm_wav = os.path.splitext(norm_wav)[0] + ".wav"
                norm_xwm = os.path.splitext(norm_wav)[0] + ".xwm"
                if norm_wav in seen_rels:
                    continue

                idx_wav = s_arc.find(norm_wav)
                idx_xwm = s_arc.find(norm_xwm) if idx_wav is None else None
                if idx_wav is None and idx_xwm is None:
                    continue
                seen_rels.add(norm_wav)

                if norm_wav not in decoded_cache:
                    dst_wav = os.path.join(out_sounds_dir, *norm_wav.split("/"))
                    os.makedirs(os.path.dirname(dst_wav), exist_ok=True)
                    if idx_wav is not None:
                        raw_bytes = s_arc.read(idx_wav)
                        if raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"XWMA":
                            tmp_xwm = os.path.join(build_xwm_dir, *norm_xwm.split("/"))
                            os.makedirs(os.path.dirname(tmp_xwm), exist_ok=True)
                            with open(tmp_xwm, "wb") as xfh:
                                xfh.write(raw_bytes)
                            proc = subprocess.run([xwma_exe, tmp_xwm, dst_wav], capture_output=True, check=False)
                            if proc.returncode != 0 or not os.path.isfile(dst_wav):
                                raise RuntimeError(f"xwmaencode failed on {norm_wav}: rc={proc.returncode}")
                            src_fmt = "xwm_in_wav_decoded"
                            xwm_decoded_count += 1
                        else:
                            with open(dst_wav, "wb") as wfh:
                                wfh.write(raw_bytes)
                            src_fmt = "ba2_pcm_wav"
                            pcm_direct_count += 1
                    else:
                        assert idx_xwm is not None
                        raw_xwm = s_arc.read(idx_xwm)
                        tmp_xwm = os.path.join(build_xwm_dir, *norm_xwm.split("/"))
                        os.makedirs(os.path.dirname(tmp_xwm), exist_ok=True)
                        with open(tmp_xwm, "wb") as xfh:
                            xfh.write(raw_xwm)
                        proc = subprocess.run([xwma_exe, tmp_xwm, dst_wav], capture_output=True, check=False)
                        if proc.returncode != 0 or not os.path.isfile(dst_wav):
                            raise RuntimeError(f"xwmaencode failed on {norm_xwm}: rc={proc.returncode}")
                        src_fmt = "ba2_xwm_decoded"
                        xwm_decoded_count += 1

                    with open(dst_wav, "rb") as vfh:
                        wav_data = vfh.read()
                    pcm_meta = parse_and_verify_pcm_wav(wav_data, label=norm_wav)
                    decoded_cache[norm_wav] = {
                        "wav_rel": norm_wav,
                        "source_format": src_fmt,
                        "sha256": sha256_bytes(wav_data),
                        "bytes": len(wav_data),
                        **pcm_meta,
                    }

                w_entries.append({
                    "sndr_fid": sndr["fo4_fid"],
                    "sndr_edid": sndr["fo4_edid"],
                    **decoded_cache[norm_wav],
                })
        per_weapon_sounds[ckey] = w_entries

    manifest = {
        "policy": "PRIVATE ONLY (D-AUDIO-03) - never commit to Git",
        "installed_to_data_sound": False,
        "hookup_status": (
            "STAND-IN (S-28 / S-29 / F18): Starfield Wwise v140 never plays loose .wav files in Data/sound; "
            "converted FO4 PCM WAVs stay in non-installed sounds_ref/ awaiting v140 .bnk/.wem packing or SFSE callback"
        ),
        "unique_wav_count": len(decoded_cache),
        "pcm_direct_count": pcm_direct_count,
        "xwm_decoded_count": xwm_decoded_count,
        "files": dict(sorted(decoded_cache.items())),
        "weapons": per_weapon_sounds,
    }
    with open(os.path.join(out_sounds_dir, "sounds_manifest.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, indent=2)
        fh.write("\n")
    return manifest


# ---------------------------------------------------------------------------
# Starfield v2 GNRL & DX10 BA2 Packers (BS CRC32 verified, zero deletes)
# ---------------------------------------------------------------------------


def bs_crc32(text: str) -> int:
    return zlib.crc32(text.lower().replace("/", "\\").encode("latin-1"), 0xFFFFFFFF) ^ 0xFFFFFFFF


def _norm_ba2_rel(raw: str) -> str:
    norm = raw.replace("\\", "/").lstrip("/")
    parts = PurePosixPath(norm).parts
    if not norm or ":" in norm or any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"Invalid BA2 entry relative path: {raw!r}")
    return "/".join(parts).lower()


def _ba2_hashes(norm_rel: str) -> Tuple[int, bytes, int]:
    bs_path = norm_rel.replace("/", "\\")
    parent, _, base = bs_path.rpartition("\\")
    if "." in base:
        stem, _, ext_str = base.rpartition(".")
    else:
        stem, ext_str = base, ""
    ext_bytes = ext_str.lower().encode("ascii", errors="ignore")[:4].ljust(4, b"\x00")
    return bs_crc32(stem), ext_bytes, (bs_crc32(parent) if parent else 0)


def pack_gnrl_ba2(entries_map: Mapping[str, str], out_ba2: str, *, compress: bool = True) -> Dict[str, Any]:
    items = sorted((_norm_ba2_rel(k), v) for k, v in entries_map.items())
    extra = struct.pack("<II", 1, 0)
    offset = 24 + len(extra) + 36 * len(items)
    recs: List[bytes] = []
    payloads: List[bytes] = []
    names: List[bytes] = []
    for norm_name, src_file in items:
        with open(src_file, "rb") as fh:
            data = fh.read()
        nh, ext, dh = _ba2_hashes(norm_name)
        payload = zlib.compress(data, 6) if compress else data
        packed_sz = len(payload) if compress else 0
        recs.append(struct.pack("<I4sIIQIII", nh, ext, dh, _BA2_GNRL_FLAGS, offset, packed_sz, len(data), _BA2_ALIGN))
        payloads.append(payload)
        enc = norm_name.encode("utf-8")
        names.append(struct.pack("<H", len(enc)) + enc)
        offset += len(payload)
    header = struct.pack("<4sI4sIQ", b"BTDX", 2, b"GNRL", len(items), offset)
    os.makedirs(os.path.dirname(os.path.abspath(out_ba2)), exist_ok=True)
    with open(out_ba2, "wb") as out_fh:
        out_fh.write(header + extra + b"".join(recs) + b"".join(payloads) + b"".join(names))
    arc = ba2mod.Ba2(out_ba2)
    if len(arc.entries) != len(items):
        raise ValueError(f"BA2 readback entry count mismatch on {out_ba2}")
    return {"path": out_ba2, "entry_count": len(items), "bytes": os.path.getsize(out_ba2), "sha256": sha256_file(out_ba2)}


def _parse_dds_dx10(dds: bytes, name: str) -> Tuple[int, int, int, int, bool, bytes]:
    if len(dds) < 128 or dds[:4] != b"DDS ":
        raise ValueError(f"{name}: invalid DDS header")
    dw_size, _flags, height, width, _pitch, _depth, mips = struct.unpack_from("<7I", dds, 4)
    if dw_size != 124 or width <= 0 or height <= 0:
        raise ValueError(f"{name}: invalid DDS dimensions")
    mips = max(mips, 1)
    pf_flags = struct.unpack_from("<I", dds, 80)[0]
    fourcc = dds[84:88]
    caps2 = struct.unpack_from("<I", dds, 112)[0]
    if fourcc == b"DX10":
        dxgi, _res_dim, misc_flag = struct.unpack_from("<3I", dds, 128)
        cubemap = bool(misc_flag & 0x4)
        body = dds[148:]
    else:
        cubemap = bool(caps2 & 0x200)
        dxgi = LEGACY_DDS_FOURCC_TO_DXGI.get(fourcc, 87 if (pf_flags & 0x40) else 0)
        if dxgi == 0:
            raise ValueError(f"{name}: unsupported DDS fourcc={fourcc!r}")
        body = dds[128:]
    if not body:
        raise ValueError(f"{name}: empty DDS pixel payload")
    return width, height, mips, dxgi, cubemap, body


def pack_dx10_ba2(entries_map: Mapping[str, str], out_ba2: str, *, compress: bool = True) -> Dict[str, Any]:
    items = sorted((_norm_ba2_rel(k), v) for k, v in entries_map.items())
    extra = struct.pack("<II", 1, 0)
    offset = 24 + len(extra) + 48 * len(items)
    recs: List[bytes] = []
    payloads: List[bytes] = []
    names: List[bytes] = []
    for norm_name, src_file in items:
        with open(src_file, "rb") as fh:
            dds = fh.read()
        width, height, mips, dxgi, cubemap, body = _parse_dds_dx10(dds, norm_name)
        nh, ext, dh = _ba2_hashes(norm_name)
        chunk = zlib.compress(body, 6) if compress else body
        packed_sz = len(chunk) if compress else 0
        flags = 1 if cubemap else 0
        recs.append(
            struct.pack("<I4sIBBHHHBBBB", nh, ext, dh, 0, 1, 24, height, width, mips, dxgi, flags, 8)
            + struct.pack("<QIIHHI", offset, packed_sz, len(body), 0, mips - 1, _BA2_ALIGN)
        )
        payloads.append(chunk)
        enc = norm_name.encode("utf-8")
        names.append(struct.pack("<H", len(enc)) + enc)
        offset += len(chunk)
    header = struct.pack("<4sI4sIQ", b"BTDX", 2, b"DX10", len(items), offset)
    os.makedirs(os.path.dirname(os.path.abspath(out_ba2)), exist_ok=True)
    with open(out_ba2, "wb") as out_fh:
        out_fh.write(header + extra + b"".join(recs) + b"".join(payloads) + b"".join(names))
    arc = ba2mod.Ba2(out_ba2)
    if len(arc.entries) != len(items):
        raise ValueError(f"DX10 BA2 readback entry count mismatch on {out_ba2}")
    return {"path": out_ba2, "entry_count": len(items), "bytes": os.path.getsize(out_ba2), "sha256": sha256_file(out_ba2)}


def stage_assets_with_hardlinks(
    build_assets_dir: str,
    stage_data_dir: str,
    *,
    hardlink_cache_dirs: Sequence[str] = (),
) -> Dict[str, Any]:
    """Populate `stage_data_dir` from `build_assets_dir` and pack Main/Textures BA2s, hard-linking identical cache files."""
    gnrl_entries: Dict[str, str] = {}
    dx10_entries: Dict[str, str] = {}
    cache_roots = [os.path.abspath(d) for d in hardlink_cache_dirs if d and os.path.isdir(d)]
    linked_from_cache = 0
    copied_single_link = 0

    for sub in ("meshes", "geometries", "materials", "textures"):
        sub_root = os.path.join(build_assets_dir, sub)
        if not os.path.isdir(sub_root):
            continue
        for dp, dns, fns in os.walk(sub_root):
            dns.sort()
            for fn in sorted(fns):
                src_p = os.path.join(dp, fn)
                rel = os.path.relpath(src_p, build_assets_dir).replace("\\", "/")
                dst_p = os.path.join(stage_data_dir, *rel.split("/"))
                os.makedirs(os.path.dirname(dst_p), exist_ok=True)

                src_sha = sha256_file(src_p)
                linked = False
                for croot in cache_roots:
                    cand = os.path.join(croot, *rel.split("/"))
                    if os.path.isfile(cand) and os.path.getsize(cand) == os.path.getsize(src_p) and sha256_file(cand) == src_sha:
                        if not os.path.exists(dst_p):
                            try:
                                os.link(cand, dst_p)
                                linked = True
                                linked_from_cache += 1
                                break
                            except OSError:
                                pass
                if not linked and not os.path.exists(dst_p):
                    shutil.copy2(src_p, dst_p)
                    copied_single_link += 1

                if rel.lower().endswith(".dds"):
                    dx10_entries[rel] = dst_p
                else:
                    gnrl_entries[rel] = dst_p

    main_ba2 = pack_gnrl_ba2(gnrl_entries, os.path.join(stage_data_dir, "FO4SFWeaponsEarly - Main.ba2"), compress=True)
    tex_ba2 = pack_dx10_ba2(dx10_entries, os.path.join(stage_data_dir, "FO4SFWeaponsEarly - Textures.ba2"), compress=True)
    return {
        "linked_from_cache": linked_from_cache,
        "copied_single_link": copied_single_link,
        "gnrl_file_count": len(gnrl_entries),
        "dx10_file_count": len(dx10_entries),
        "main_ba2": main_ba2,
        "textures_ba2": tex_ba2,
    }


def build_weapons_early_esm(
    sf_esm: str,
    spec_json: str,
    out_dir: str,
    *,
    dotnet_project: Optional[str] = None,
) -> str:
    """Invoke `dotnet/WeaponsEarly` to build and check `FO4SFWeaponsEarly.esm`."""
    proj = dotnet_project or os.path.join(REPO, "dotnet", "WeaponsEarly", "WeaponsEarly.csproj")
    os.makedirs(out_dir, exist_ok=True)
    cmd_build = ["dotnet", "run", "--project", proj, "-c", "Release", "--", "build", sf_esm, spec_json, out_dir]
    r_b = subprocess.run(cmd_build, capture_output=True, text=True, check=False)
    if r_b.returncode != 0:
        raise RuntimeError(f"WeaponsEarly build failed (rc={r_b.returncode}):\n{r_b.stdout}\n{r_b.stderr}")
    esm_path = os.path.join(out_dir, "FO4SFWeaponsEarly.esm")
    cmd_chk = ["dotnet", "run", "--project", proj, "--no-build", "-c", "Release", "--", "check", esm_path, sf_esm, spec_json]
    r_c = subprocess.run(cmd_chk, capture_output=True, text=True, check=False)
    if r_c.returncode != 0:
        raise RuntimeError(f"WeaponsEarly check failed (rc={r_c.returncode}):\n{r_c.stdout}\n{r_c.stderr}")
    return esm_path


# ---------------------------------------------------------------------------
# Guarded Bridge-Safe Installer & Move-Only Restore Script Generators
# ---------------------------------------------------------------------------


def render_install_weapons_ps1(
    *,
    esm_sha256: str,
    esm_size: int,
    main_ba2_sha256: str,
    main_ba2_size: int,
    tex_ba2_sha256: str,
    tex_ba2_size: int,
    header_line: str = "# Bridge-safe guarded additive installer for FO4SFWeaponsEarly.esm (0 overrides, move-only).",
    branch_name: str = "gemini/prep-weapons",
    commit_sha: str = "HEAD",
    default_game_dir_expr: str = "$env:STARFIELD_DIR",
    default_baseline_expr: str = "$env:FO4SF_BASELINE_JSON",
    default_baseline_tool_expr: str = "$env:FO4SF_BASELINE_TOOL",
) -> str:
    """Render install-weapons.ps1 with STOP/GUARDIAN/OWNER-IDLE, pre/post baseline.ps1, written-drive 26 GiB floor,
    in-place Plugins.txt edit, pinned initial baseline backup, -WhatIf/-Do status, and zero loose sound copying.
    """
    esm_u = esm_sha256.upper()
    main_u = main_ba2_sha256.upper()
    tex_u = tex_ba2_sha256.upper()
    lines = [
        header_line,
        "# Additive bridge-safe installer for Early-Game Fallout 4 Weapons (FO4SFWeaponsEarly.esm + Main/Textures BA2s).",
        f"# Branch: {branch_name} @ {commit_sha}",
        "# Enforces STOP/GUARDIAN/OWNER-IDLE/process checks, dynamic written-drive >= 26.0 GiB floor,",
        "# baseline.ps1 -Do check BEFORE and AFTER install (D-RULE-12.3), in-place Plugins.txt editing",
        "# with pinned initial baseline backup across multiple installs, and move-only zero-delete updates.",
        "param(",
        "    [ValidateSet('install', 'status')][string]$Do = 'install',",
        "    [switch]$WhatIf,",
        "    [string]$Stage = $PSScriptRoot,",
        f"    [string]$GameDir = {default_game_dir_expr},",
        "    [string]$DataDir = '',",
        "    [Alias('PluginsTxtPath')][string]$PluginsTxt = (Join-Path $env:LOCALAPPDATA 'Starfield\\Plugins.txt'),",
        "    [Alias('RollbackDir')][string]$BackupDir = (Join-Path (Split-Path -Parent $PSScriptRoot) 'rollback'),",
        f"    [string]$Baseline = {default_baseline_expr},",
        f"    [string]$BaselineTool = {default_baseline_tool_expr},",
        "    [string]$Py = (Join-Path $env:LOCALAPPDATA 'Python\\pythoncore-3.14-64\\python.exe'),",
        "    [string]$StopDir = (Join-Path $env:USERPROFILE 'Desktop\\codehell'),",
        "    [string]$MovedLog = (Join-Path (Split-Path -Parent $PSScriptRoot) 'tmp\\MOVED.txt'),",
        "    [Alias('MinFreeGB')][double]$MinFreeGiB = 26.0,",
        "    [string[]]$ExtraGuard = @()",
        ")",
        "Set-StrictMode -Version Latest",
        "$ErrorActionPreference = 'Stop'",
        "",
        "if ([string]::IsNullOrWhiteSpace($DataDir)) {",
        "    if ([string]::IsNullOrWhiteSpace($GameDir)) { Write-Output 'REFUSED: specify -GameDir or -DataDir'; exit 1 }",
        "    $DataDir = Join-Path $GameDir 'Data'",
        "} elseif ([string]::IsNullOrWhiteSpace($GameDir) -or ((Join-Path $GameDir 'Data') -ne $DataDir)) {",
        "    $GameDir = Split-Path -Parent $DataDir",
        "}",
        "",
        "$plugin = 'FO4SFWeaponsEarly.esm'",
        "$mainBa2 = 'FO4SFWeaponsEarly - Main.ba2'",
        "$texBa2 = 'FO4SFWeaponsEarly - Textures.ba2'",
        "$stateFile = Join-Path $BackupDir 'installed.json'",
        "$pinnedBackupPt = Join-Path $BackupDir 'Plugins.txt.baseline-pinned'",
        "$pinnedShaFile = Join-Path $BackupDir 'Plugins.txt.baseline-pinned.sha256'",
        "$expectedBaselinePath = Join-Path $BackupDir 'expected-with-weapons-baseline.json'",
        "",
        "$expected = @(",
        f"    @{{ rel = \"Data\\$plugin\"; dst = (Join-Path $DataDir $plugin); sha = '{esm_u}'; size = {int(esm_size)}L }},",
        f"    @{{ rel = \"Data\\$mainBa2\"; dst = (Join-Path $DataDir $mainBa2); sha = '{main_u}'; size = {int(main_ba2_size)}L }},",
        f"    @{{ rel = \"Data\\$texBa2\"; dst = (Join-Path $DataDir $texBa2); sha = '{tex_u}'; size = {int(tex_ba2_size)}L }}",
        ")",
        "",
        "function Get-Sha256Upper([string]$p) {",
        "    if (-not (Test-Path -LiteralPath $p -PathType Leaf)) { return '' }",
        "    return (Get-FileHash -Algorithm SHA256 -LiteralPath $p).Hash.ToUpperInvariant()",
        "}",
        "",
        "function New-UtcStamp {",
        "    return (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssfffZ')",
        "}",
        "",
        "function Get-WrittenDrives([string[]]$targetPaths) {",
        "    $drives = New-Object System.Collections.Generic.List[string]",
        "    foreach ($tp in $targetPaths) {",
        "        if ([string]::IsNullOrWhiteSpace($tp)) { continue }",
        "        $full = [System.IO.Path]::GetFullPath($tp)",
        "        $root = [System.IO.Path]::GetPathRoot($full)",
        "        if ($root -match '^([A-Za-z]):') {",
        "            $letter = $matches[1].ToUpperInvariant()",
        "            if (-not $drives.Contains($letter)) { $drives.Add($letter) }",
        "        }",
        "    }",
        "    return ,$drives.ToArray()",
        "}",
        "",
        "function Test-StopControl {",
        "    $candidates = @(",
        "        (Join-Path $env:LOCALAPPDATA 'fo4-ai-team\\state\\testqueue.STOP'),",
        "        (Join-Path $env:LOCALAPPDATA 'fo4-ai-team\\state\\GUARDIAN.STOP'),",
        "        (Join-Path $env:LOCALAPPDATA 'fo4-ai-team\\state\\OWNER-IDLE.STOP')",
        "    )",
        "    if (-not [string]::IsNullOrWhiteSpace($StopDir)) {",
        "        $candidates += (Join-Path $StopDir 'pc-test-inbox\\GAME.STOP')",
        "        if (Test-Path -LiteralPath $StopDir -PathType Container) {",
        "            $candidates += @(Get-ChildItem -LiteralPath $StopDir -File -ErrorAction SilentlyContinue |",
        "                Where-Object { $_.Name -match '^(STOP|GUARDIAN|OWNER-IDLE|RECOVERY)' } |",
        "                ForEach-Object { $_.FullName })",
        "        }",
        "    }",
        "    foreach ($s in $candidates) {",
        "        if ($s -and (Test-Path -LiteralPath $s)) { return $s }",
        "    }",
        "    return $null",
        "}",
        "",
        "function Log-Move([string]$src, [string]$dst, [string]$why) {",
        "    if ([string]::IsNullOrWhiteSpace($MovedLog)) { return }",
        "    $dir = Split-Path -Parent $MovedLog",
        "    if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }",
        "    $line = \"MOVE $src -> $dst ($why)`n\"",
        "    [System.IO.File]::AppendAllText($MovedLog, $line, (New-Object System.Text.UTF8Encoding($false)))",
        "}",
        "",
        "function Assert-BridgeSafe([string]$ptPath) {",
        "    if (-not (Test-Path -LiteralPath $ptPath -PathType Leaf)) { throw \"REFUSED: Missing Plugins.txt: $ptPath\" }",
        "    $lines = @(Get-Content -LiteralPath $ptPath)",
        "    foreach ($ln in $lines) {",
        "        $trimmed = $ln.Trim()",
        "        if ($trimmed -ieq '*FO4SFBridge.esm') {",
        "            throw 'REFUSED: Bridge-safety guard triggered (Plugins.txt has active *FO4SFBridge.esm)'",
        "        }",
        "        if ($trimmed -ieq '*FO4SFRouteLoot.esm') {",
        "            throw 'REFUSED: Crash-T1 guard triggered (Plugins.txt has active *FO4SFRouteLoot.esm)'",
        "        }",
        "    }",
        "}",
        "",
        "function Edit-PluginsTxtInPlace([byte[]]$bytes, [string]$plugName) {",
        "    $hasBom = ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF)",
        "    $offset = $(if ($hasBom) { 3 } else { 0 })",
        "    $text = [System.Text.Encoding]::UTF8.GetString($bytes, $offset, $bytes.Length - $offset)",
        "    $eol = $(if ($text.Contains(\"`r`n\")) { \"`r`n\" } else { \"`n\" })",
        "    $endsEol = ($bytes.Length -gt $offset -and $bytes[$bytes.Length - 1] -eq 10)",
        "    $rawLines = @($text -split \"`r?`n\")",
        "    if ($endsEol -and $rawLines.Count -gt 0 -and $rawLines[$rawLines.Count - 1] -eq '') {",
        "        if ($rawLines.Count -eq 1) { $rawLines = @() } else { $rawLines = @($rawLines[0..($rawLines.Count - 2)]) }",
        "    }",
        "    $activeMatches = @($rawLines | Where-Object { $_.Trim() -ieq \"*$plugName\" })",
        "    $anyMatches = @($rawLines | Where-Object { $_.Trim().TrimStart('*') -ieq $plugName })",
        "    if ($activeMatches.Count -eq 1 -and $anyMatches.Count -eq 1) {",
        "        return ,$bytes",
        "    }",
        "    if ($anyMatches.Count -eq 0) {",
        "        $add = $(if (-not $endsEol -and $bytes.Length -gt $offset) { $eol } else { '' }) + '*' + $plugName + $(if ($endsEol -or $bytes.Length -eq $offset) { $eol } else { '' })",
        "        $ab = [System.Text.Encoding]::UTF8.GetBytes($add)",
        "        $nb = New-Object byte[] ($bytes.Length + $ab.Length)",
        "        [System.Array]::Copy($bytes, 0, $nb, 0, $bytes.Length)",
        "        [System.Array]::Copy($ab, 0, $nb, $bytes.Length, $ab.Length)",
        "        return ,$nb",
        "    }",
        "    $kept = New-Object System.Collections.Generic.List[string]",
        "    foreach ($rl in $rawLines) {",
        "        if ($rl.Trim().TrimStart('*') -ine $plugName) { $kept.Add($rl) }",
        "    }",
        "    $kept.Add('*' + $plugName)",
        "    $newBody = ($kept.ToArray() -join $eol) + $(if ($endsEol) { $eol } else { '' })",
        "    $bodyBytes = [System.Text.Encoding]::UTF8.GetBytes($newBody)",
        "    if (-not $hasBom) { return ,$bodyBytes }",
        "    $out = New-Object byte[] (3 + $bodyBytes.Length)",
        "    $out[0] = 0xEF; $out[1] = 0xBB; $out[2] = 0xBF",
        "    [System.Array]::Copy($bodyBytes, 0, $out, 3, $bodyBytes.Length)",
        "    return ,$out",
        "}",
        "",
        "function Write-ExpectedInstalledBaseline([string]$baseJsonPath, [string]$outJsonPath, [object[]]$installedItems, [string]$plugName) {",
        "    if (-not (Test-Path -LiteralPath $baseJsonPath -PathType Leaf)) { return $baseJsonPath }",
        "    $raw = Get-Content -LiteralPath $baseJsonPath -Raw -Encoding UTF8",
        "    try { $doc = $raw | ConvertFrom-Json } catch { return $baseJsonPath }",
        "    if (-not $doc -or -not ($doc.PSObject.Properties.Name -contains 'files') -or -not ($doc.PSObject.Properties.Name -contains 'active')) {",
        "        return $baseJsonPath",
        "    }",
        "    $instMap = @{}",
        "    foreach ($it in $installedItems) { $instMap[$it.dst.ToLowerInvariant()] = $true }",
        "    $newFiles = New-Object System.Collections.Generic.List[object]",
        "    foreach ($rf in @($doc.files)) {",
        "        if (-not $instMap.ContainsKey(\"$($rf.path)\".ToLowerInvariant())) { $newFiles.Add($rf) }",
        "    }",
        "    foreach ($it in $installedItems) {",
        "        $fi = Get-Item -LiteralPath $it.dst",
        "        $newFiles.Add([ordered]@{",
        "            path = $it.dst",
        "            size = [int64]$fi.Length",
        "            mtime = $fi.LastWriteTimeUtc.ToString('yyyy-MM-ddTHH:mm:ssZ')",
        "            sha256 = $it.sha",
        "        })",
        "    }",
        "    $newActive = New-Object System.Collections.Generic.List[string]",
        "    foreach ($ap in @($doc.active)) {",
        "        if (\"$ap\" -ine $plugName) { $newActive.Add(\"$ap\") }",
        "    }",
        "    $newActive.Add($plugName)",
        "    $outDoc = [ordered]@{}",
        "    foreach ($prop in $doc.PSObject.Properties) {",
        "        if ($prop.Name -eq 'files') {",
        "            $outDoc['files'] = [object[]]$newFiles.ToArray()",
        "        } elseif ($prop.Name -eq 'active') {",
        "            $outDoc['active'] = [object[]]$newActive.ToArray()",
        "        } else {",
        "            $outDoc[$prop.Name] = $prop.Value",
        "        }",
        "    }",
        "    $json = $outDoc | ConvertTo-Json -Depth 100",
        "    [System.IO.File]::WriteAllText($outJsonPath, ($json -replace \"`r`n\", \"`n\") + \"`n\", (New-Object System.Text.UTF8Encoding($false)))",
        "    return $outJsonPath",
        "}",
        "",
        "function Invoke-BaselineCheck([string]$phase, [string]$targetBaseline, [switch]$FullCheck) {",
        "    if ([string]::IsNullOrWhiteSpace($BaselineTool) -or -not (Test-Path -LiteralPath $BaselineTool -PathType Leaf)) {",
        "        Write-Output \"REFUSED: [$phase] baseline.ps1 missing at '$BaselineTool'\"",
        "        exit 1",
        "    }",
        "    if ([string]::IsNullOrWhiteSpace($targetBaseline) -or -not (Test-Path -LiteralPath $targetBaseline -PathType Leaf)) {",
        "        Write-Output \"REFUSED: [$phase] baseline JSON missing at '$targetBaseline'\"",
        "        exit 1",
        "    }",
        "    $blArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $BaselineTool, '-Do', 'check', '-Baseline', $targetBaseline, '-Game', $GameDir, '-PluginsTxt', $PluginsTxt, '-Py', $Py)",
        "    if ($FullCheck) { $blArgs += '-Full' }",
        "    $oldEap = $ErrorActionPreference; $ErrorActionPreference = 'Continue'",
        "    $blOut = @(& powershell.exe @blArgs 2>&1 | ForEach-Object { \"$_\" })",
        "    $blRc = $LASTEXITCODE",
        "    $ErrorActionPreference = $oldEap",
        "    $blOut | Select-Object -Last 3 | ForEach-Object { Write-Output \"  [baseline:$phase] $_\" }",
        "    if ($blRc -ne 0 -or -not ($blOut | Where-Object { $_ -match '^RESULT: PASS' })) {",
        "        Write-Output \"REFUSED: [$phase] baseline.ps1 -Do check did not print RESULT: PASS (rc=$blRc)\"",
        "        exit 1",
        "    }",
        "}",
        "",
        "$writtenDrives = Get-WrittenDrives @($DataDir, $BackupDir, $PluginsTxt, $MovedLog)",
        "",
        "if ($Do -eq 'status') {",
        "    $inst = Test-Path -LiteralPath $stateFile -PathType Leaf",
        "    $pinned = Test-Path -LiteralPath $pinnedBackupPt -PathType Leaf",
        "    $ptHas = $false",
        "    if (Test-Path -LiteralPath $PluginsTxt -PathType Leaf) {",
        "        $ptHas = @(Get-Content -LiteralPath $PluginsTxt | Where-Object { $_.Trim() -ieq \"*$plugin\" }).Count -gt 0",
        "    }",
        "    $drvSummary = @($writtenDrives | ForEach-Object { \"${_}:$([math]::Round((Get-PSDrive -Name $_).Free / 1GB, 3))GiB\" }) -join ','",
        "    $stopNow = Test-StopControl",
        "    Write-Output \"STATUS installed_state=$inst pinned_backup=$pinned plugins_txt_active=$ptHas written_drives=[$drvSummary] stop_active=$([bool]$stopNow)\"",
        "    foreach ($item in $expected) {",
        "        $present = Test-Path -LiteralPath $item.dst -PathType Leaf",
        "        $curSha = Get-Sha256Upper $item.dst",
        "        Write-Output (\"  FILE {0} present={1} sha_match={2}\" -f $item.rel, $present, ($curSha -eq $item.sha))",
        "    }",
        "    exit 0",
        "}",
        "",
        "Write-Output \"install-weapons.ps1$(if ($WhatIf) { ' -WhatIf (dry-run, nothing changed)' }) [ADD-ONLY 0 OVERRIDES]\"",
        "",
        "if ($MinFreeGiB -lt 26.0) {",
        "    Write-Output \"REFUSED: -MinFreeGiB $MinFreeGiB is below the mandatory 26.0 GiB floor\"",
        "    exit 1",
        "}",
        "",
        "# 1. Guarded processes + STOP / GUARDIAN / OWNER-IDLE / RECOVERY checks",
        "$guardProcs = @('Starfield', 'sfse_loader', 'CreationKit', 'Archive2', 'Fallout4', 'Fallout4Launcher', 'f4se_loader') + @($ExtraGuard | Where-Object { $_ })",
        "foreach ($gp in $guardProcs) {",
        "    if (Get-Process -Name $gp -ErrorAction SilentlyContinue) {",
        "        Write-Output \"REFUSED: guarded game or modding tool is running: $gp\"",
        "        exit 3",
        "    }",
        "}",
        "$stopHit = Test-StopControl",
        "if ($stopHit) {",
        "    Write-Output \"REFUSED: STOP/GUARDIAN/OWNER-IDLE control present: $stopHit\"",
        "    exit 1",
        "}",
        "",
        "# 2. Dynamic written-drive >= 26.0 GiB floor check (checks ONLY drives actually written to)",
        "foreach ($drv in $writtenDrives) {",
        "    $freeGiB = [math]::Round((Get-PSDrive -Name $drv -ErrorAction Stop).Free / 1GB, 3)",
        "    if ($freeGiB -lt $MinFreeGiB) {",
        "        Write-Output \"REFUSED: written drive ${drv}: has ${freeGiB} GiB free (< ${MinFreeGiB} GiB floor)\"",
        "        exit 1",
        "    }",
        "    Write-Output \"disk floor ok: ${drv}: ${freeGiB} GiB free (>= ${MinFreeGiB} GiB)\"",
        "}",
        "",
        "# 3. Verify staged binaries against pinned hashes and stage/SHA256.txt",
        "$shaListPath = Join-Path $Stage 'SHA256.txt'",
        "if (-not (Test-Path -LiteralPath $shaListPath -PathType Leaf)) {",
        "    Write-Output \"REFUSED: missing staged manifest $shaListPath\"",
        "    exit 1",
        "}",
        "foreach ($item in $expected) {",
        "    $srcFile = Join-Path $Stage $item.rel",
        "    if (-not (Test-Path -LiteralPath $srcFile -PathType Leaf)) {",
        "        Write-Output \"REFUSED: missing staged file $srcFile\"",
        "        exit 1",
        "    }",
        "    $actualSz = (Get-Item -LiteralPath $srcFile).Length",
        "    $actualSha = Get-Sha256Upper $srcFile",
        "    if ($actualSz -ne $item.size -or $actualSha -ne $item.sha) {",
        "        Write-Output \"REFUSED: staged hash/size mismatch on $srcFile (got $actualSha/$actualSz, expected $($item.sha)/$($item.size))\"",
        "        exit 1",
        "    }",
        "    Write-Output \"stage file ok: $($item.rel) sha256 $actualSha\"",
        "}",
        "",
        "Assert-BridgeSafe $PluginsTxt",
        "$isReinstall = (Test-Path -LiteralPath $pinnedBackupPt -PathType Leaf) -and (Test-Path -LiteralPath $stateFile -PathType Leaf)",
        "",
        "if ($WhatIf) {",
        "    Write-Output \"WHATIF: written drives checked = [$($writtenDrives -join ', ')] (>= $MinFreeGiB GiB)\"",
        "    Write-Output \"WHATIF: would run baseline.ps1 -Do check BEFORE and AFTER install against $Baseline\"",
        "    foreach ($item in $expected) {",
        "        Write-Output \"WHATIF: would install $(Join-Path $Stage $item.rel) -> $($item.dst) (move-backup if reinstalling=$isReinstall)\"",
        "    }",
        "    Write-Output \"WHATIF: would edit $PluginsTxt in-place (pinned initial baseline backup=$pinnedBackupPt, already_pinned=$isReinstall)\"",
        "    Write-Output 'WHATIF DONE'",
        "    exit 0",
        "}",
        "",
        "# 4. Pre-install baseline.ps1 -Do check (D-RULE-12.3)",
        "$preBaselineTarget = $(if ($isReinstall -and (Test-Path -LiteralPath $expectedBaselinePath -PathType Leaf)) { $expectedBaselinePath } else { $Baseline })",
        "Invoke-BaselineCheck -phase $(if ($isReinstall) { 'pre-install-reinstall' } else { 'pre-install' }) -targetBaseline $preBaselineTarget",
        "",
        "New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null",
        "New-Item -ItemType Directory -Force -Path $DataDir | Out-Null",
        "$ptCurrentBytes = [System.IO.File]::ReadAllBytes($PluginsTxt)",
        "",
        "# 5. Pinned initial baseline backup of Plugins.txt (NEVER overwritten on 2nd+ installs!)",
        "$installCount = 1",
        "if ($isReinstall) {",
        "    $prevState = Get-Content -LiteralPath $stateFile -Raw -Encoding UTF8 | ConvertFrom-Json",
        "    $pinnedOldSha = \"$($prevState.pinned_baseline_plugins_sha256)\"",
        "    if ((Get-Sha256Upper $pinnedBackupPt) -ne $pinnedOldSha) {",
        "        Write-Output \"REFUSED: pinned baseline Plugins.txt backup hash mismatch on $pinnedBackupPt\"",
        "        exit 2",
        "    }",
        "    if ($prevState.PSObject.Properties.Name -contains 'install_count') {",
        "        $installCount = [int]$prevState.install_count + 1",
        "    } else {",
        "        $installCount = 2",
        "    }",
        "} else {",
        "    if (Test-Path -LiteralPath $pinnedBackupPt) {",
        "        Write-Output \"REFUSED: $pinnedBackupPt exists without $stateFile; inspect or run restore-weapons.ps1\"",
        "        exit 1",
        "    }",
        "    foreach ($item in $expected) {",
        "        if (Test-Path -LiteralPath $item.dst) {",
        "            Write-Output \"REFUSED: target Data already holds $($item.dst) before initial install\"",
        "            exit 1",
        "        }",
        "    }",
        "    [System.IO.File]::WriteAllBytes($pinnedBackupPt, $ptCurrentBytes)",
        "    $pinnedOldSha = Get-Sha256Upper $pinnedBackupPt",
        "    if ($pinnedOldSha -ne (Get-Sha256Upper $PluginsTxt)) {",
        "        Write-Output 'FAILED: pinned baseline Plugins.txt byte backup mismatch'",
        "        exit 2",
        "    }",
        "    [System.IO.File]::WriteAllText($pinnedShaFile, $pinnedOldSha + \"`n\", (New-Object System.Text.UTF8Encoding($false)))",
        "}",
        "",
        "# 6. Move-only rotation of prior weapons files on reinstall (zero deletes), then verified copy",
        "$stamp = New-UtcStamp",
        "$reinstallParkDir = Join-Path $BackupDir \"reinstall-$stamp\"",
        "$suffix = 0",
        "while (Test-Path -LiteralPath $reinstallParkDir) {",
        "    $suffix++",
        "    $reinstallParkDir = Join-Path $BackupDir \"reinstall-$stamp-$suffix\"",
        "}",
        "$installedFiles = @()",
        "foreach ($item in $expected) {",
        "    if (Test-Path -LiteralPath $item.dst) {",
        "        New-Item -ItemType Directory -Force -Path $reinstallParkDir | Out-Null",
        "        $parkDst = Join-Path $reinstallParkDir (Split-Path -Leaf $item.dst)",
        "        Move-Item -LiteralPath $item.dst -Destination $parkDst",
        "        Log-Move $item.dst $parkDst \"install-weapons.ps1 move-only reinstall#$installCount\"",
        "    }",
        "    $srcFile = Join-Path $Stage $item.rel",
        "    Copy-Item -LiteralPath $srcFile -Destination $item.dst",
        "    if ((Get-Sha256Upper $item.dst) -ne $item.sha) {",
        "        Write-Output \"FAILED: post-copy SHA-256 mismatch on $($item.dst)\"",
        "        exit 2",
        "    }",
        "    $installedFiles += $item.dst",
        "}",
        "",
        "# 7. In-place Plugins.txt edit (idempotent on 2nd+ installs, never static overwrite)",
        "$ptNewBytes = Edit-PluginsTxtInPlace $ptCurrentBytes $plugin",
        "[System.IO.File]::WriteAllBytes($PluginsTxt, $ptNewBytes)",
        "Assert-BridgeSafe $PluginsTxt",
        "",
        "# 8. Post-install baseline.ps1 -Do check (D-RULE-12.3)",
        "$postBaselineTarget = Write-ExpectedInstalledBaseline $Baseline $expectedBaselinePath $expected $plugin",
        "Invoke-BaselineCheck -phase 'post-install' -targetBaseline $postBaselineTarget",
        "",
        "$stateObj = [ordered]@{",
        "    installed_utc = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')",
        f"    branch = '{branch_name}'",
        f"    commit = '{commit_sha}'",
        "    install_count = $installCount",
        "    game_dir = $GameDir",
        "    data_dir = $DataDir",
        "    plugins_txt = $PluginsTxt",
        "    baseline = $Baseline",
        "    baseline_tool = $BaselineTool",
        "    expected_installed_baseline = $postBaselineTarget",
        "    pinned_baseline_plugins_txt = $pinnedBackupPt",
        "    pinned_baseline_plugins_sha256 = $pinnedOldSha",
        "    plugins_txt_current_sha256 = (Get-Sha256Upper $PluginsTxt)",
        "    installed_paths = $installedFiles",
        "}",
        "$stateJson = ($stateObj | ConvertTo-Json -Depth 6) -replace \"`r`n\", \"`n\"",
        "[System.IO.File]::WriteAllText($stateFile, $stateJson + \"`n\", (New-Object System.Text.UTF8Encoding($false)))",
        "Write-Output \"INSTALLED FO4SFWeaponsEarly.esm + 2 BA2s (install_count=$installCount, pinned_baseline_sha=$pinnedOldSha, post_baseline=PASS)\"",
        "exit 0",
    ]
    return "\n".join(lines) + "\n"


def render_restore_weapons_ps1(
    *,
    header_line: str = "# Move-only guarded rollback script for FO4SFWeaponsEarly.esm (zero deletes).",
    default_game_dir_expr: str = "$env:STARFIELD_DIR",
    default_baseline_expr: str = "$env:FO4SF_BASELINE_JSON",
    default_baseline_tool_expr: str = "$env:FO4SF_BASELINE_TOOL",
) -> str:
    """Render restore-weapons.ps1 with STOP/GUARDIAN/OWNER-IDLE, pre/post baseline.ps1 -Do check,
    dynamic written-drive 26 GiB floor, move-only uninstall from pinned initial baseline backup, and -WhatIf/-Do status.
    """
    lines = [
        header_line,
        "# Move-only rollback for Early-Game Fallout 4 Weapons (ZERO deletes anywhere).",
        "# Enforces STOP/GUARDIAN/OWNER-IDLE/process checks, dynamic written-drive >= 26.0 GiB floor,",
        "# baseline.ps1 -Do check BEFORE and AFTER restore (D-RULE-12.3), and byte-for-byte Plugins.txt",
        "# restoration from the pinned initial baseline backup.",
        "param(",
        "    [ValidateSet('restore', 'status')][string]$Do = 'restore',",
        "    [switch]$WhatIf,",
        f"    [string]$GameDir = {default_game_dir_expr},",
        "    [string]$DataDir = '',",
        "    [Alias('PluginsTxtPath')][string]$PluginsTxt = (Join-Path $env:LOCALAPPDATA 'Starfield\\Plugins.txt'),",
        "    [Alias('RollbackDir')][string]$BackupDir = (Join-Path (Split-Path -Parent $PSScriptRoot) 'rollback'),",
        f"    [string]$Baseline = {default_baseline_expr},",
        f"    [string]$BaselineTool = {default_baseline_tool_expr},",
        "    [string]$Py = (Join-Path $env:LOCALAPPDATA 'Python\\pythoncore-3.14-64\\python.exe'),",
        "    [string]$StopDir = (Join-Path $env:USERPROFILE 'Desktop\\codehell'),",
        "    [string]$MovedLog = (Join-Path (Split-Path -Parent $PSScriptRoot) 'tmp\\MOVED.txt'),",
        "    [Alias('MinFreeGB')][double]$MinFreeGiB = 26.0,",
        "    [string[]]$ExtraGuard = @()",
        ")",
        "Set-StrictMode -Version Latest",
        "$ErrorActionPreference = 'Stop'",
        "",
        "$stateFile = Join-Path $BackupDir 'installed.json'",
        "$hasState = Test-Path -LiteralPath $stateFile -PathType Leaf",
        "$state = $null",
        "if ($hasState) {",
        "    $state = Get-Content -LiteralPath $stateFile -Raw -Encoding UTF8 | ConvertFrom-Json",
        "    if (-not $PSBoundParameters.ContainsKey('GameDir') -and -not $PSBoundParameters.ContainsKey('DataDir') -and $state.PSObject.Properties.Name -contains 'game_dir' -and \"$($state.game_dir)\") {",
        "        $GameDir = \"$($state.game_dir)\"",
        "    }",
        "    if (-not $PSBoundParameters.ContainsKey('DataDir') -and $state.PSObject.Properties.Name -contains 'data_dir' -and \"$($state.data_dir)\") {",
        "        $DataDir = \"$($state.data_dir)\"",
        "    }",
        "    if (-not $PSBoundParameters.ContainsKey('PluginsTxt') -and $state.PSObject.Properties.Name -contains 'plugins_txt' -and \"$($state.plugins_txt)\") {",
        "        $PluginsTxt = \"$($state.plugins_txt)\"",
        "    }",
        "    if (-not $PSBoundParameters.ContainsKey('Baseline') -and $state.PSObject.Properties.Name -contains 'baseline' -and \"$($state.baseline)\") {",
        "        $Baseline = \"$($state.baseline)\"",
        "    }",
        "    if (-not $PSBoundParameters.ContainsKey('BaselineTool') -and $state.PSObject.Properties.Name -contains 'baseline_tool' -and \"$($state.baseline_tool)\") {",
        "        $BaselineTool = \"$($state.baseline_tool)\"",
        "    }",
        "}",
        "",
        "if ([string]::IsNullOrWhiteSpace($DataDir)) {",
        "    if (-not [string]::IsNullOrWhiteSpace($GameDir)) { $DataDir = Join-Path $GameDir 'Data' }",
        "} elseif ([string]::IsNullOrWhiteSpace($GameDir) -or ((Join-Path $GameDir 'Data') -ne $DataDir)) {",
        "    $GameDir = Split-Path -Parent $DataDir",
        "}",
        "",
        "$pinnedBackupPt = $(if ($state -and $state.PSObject.Properties.Name -contains 'pinned_baseline_plugins_txt') { \"$($state.pinned_baseline_plugins_txt)\" } else { Join-Path $BackupDir 'Plugins.txt.baseline-pinned' })",
        "$pinnedShaFile = Join-Path $BackupDir 'Plugins.txt.baseline-pinned.sha256'",
        "$expectedBaselinePath = $(if ($state -and $state.PSObject.Properties.Name -contains 'expected_installed_baseline') { \"$($state.expected_installed_baseline)\" } else { Join-Path $BackupDir 'expected-with-weapons-baseline.json' })",
        "$knownNames = @('FO4SFWeaponsEarly.esm', 'FO4SFWeaponsEarly - Main.ba2', 'FO4SFWeaponsEarly - Textures.ba2')",
        "",
        "function Get-Sha256Upper([string]$p) {",
        "    if (-not (Test-Path -LiteralPath $p -PathType Leaf)) { return '' }",
        "    return (Get-FileHash -Algorithm SHA256 -LiteralPath $p).Hash.ToUpperInvariant()",
        "}",
        "",
        "function New-UtcStamp {",
        "    return (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssfffZ')",
        "}",
        "",
        "function Get-WrittenDrives([string[]]$targetPaths) {",
        "    $drives = New-Object System.Collections.Generic.List[string]",
        "    foreach ($tp in $targetPaths) {",
        "        if ([string]::IsNullOrWhiteSpace($tp)) { continue }",
        "        $full = [System.IO.Path]::GetFullPath($tp)",
        "        $root = [System.IO.Path]::GetPathRoot($full)",
        "        if ($root -match '^([A-Za-z]):') {",
        "            $letter = $matches[1].ToUpperInvariant()",
        "            if (-not $drives.Contains($letter)) { $drives.Add($letter) }",
        "        }",
        "    }",
        "    return ,$drives.ToArray()",
        "}",
        "",
        "function Test-StopControl {",
        "    $candidates = @(",
        "        (Join-Path $env:LOCALAPPDATA 'fo4-ai-team\\state\\testqueue.STOP'),",
        "        (Join-Path $env:LOCALAPPDATA 'fo4-ai-team\\state\\GUARDIAN.STOP'),",
        "        (Join-Path $env:LOCALAPPDATA 'fo4-ai-team\\state\\OWNER-IDLE.STOP')",
        "    )",
        "    if (-not [string]::IsNullOrWhiteSpace($StopDir)) {",
        "        $candidates += (Join-Path $StopDir 'pc-test-inbox\\GAME.STOP')",
        "        if (Test-Path -LiteralPath $StopDir -PathType Container) {",
        "            $candidates += @(Get-ChildItem -LiteralPath $StopDir -File -ErrorAction SilentlyContinue |",
        "                Where-Object { $_.Name -match '^(STOP|GUARDIAN|OWNER-IDLE|RECOVERY)' } |",
        "                ForEach-Object { $_.FullName })",
        "        }",
        "    }",
        "    foreach ($s in $candidates) {",
        "        if ($s -and (Test-Path -LiteralPath $s)) { return $s }",
        "    }",
        "    return $null",
        "}",
        "",
        "function Log-Move([string]$src, [string]$dst, [string]$why) {",
        "    if ([string]::IsNullOrWhiteSpace($MovedLog)) { return }",
        "    $dir = Split-Path -Parent $MovedLog",
        "    if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }",
        "    $line = \"MOVE $src -> $dst ($why)`n\"",
        "    [System.IO.File]::AppendAllText($MovedLog, $line, (New-Object System.Text.UTF8Encoding($false)))",
        "}",
        "",
        "function Invoke-BaselineCheck([string]$phase, [string]$targetBaseline, [switch]$FullCheck) {",
        "    if ([string]::IsNullOrWhiteSpace($BaselineTool) -or -not (Test-Path -LiteralPath $BaselineTool -PathType Leaf)) {",
        "        Write-Output \"REFUSED: [$phase] baseline.ps1 missing at '$BaselineTool'\"",
        "        exit 1",
        "    }",
        "    if ([string]::IsNullOrWhiteSpace($targetBaseline) -or -not (Test-Path -LiteralPath $targetBaseline -PathType Leaf)) {",
        "        Write-Output \"REFUSED: [$phase] baseline JSON missing at '$targetBaseline'\"",
        "        exit 1",
        "    }",
        "    $blArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $BaselineTool, '-Do', 'check', '-Baseline', $targetBaseline, '-Game', $GameDir, '-PluginsTxt', $PluginsTxt, '-Py', $Py)",
        "    if ($FullCheck) { $blArgs += '-Full' }",
        "    $oldEap = $ErrorActionPreference; $ErrorActionPreference = 'Continue'",
        "    $blOut = @(& powershell.exe @blArgs 2>&1 | ForEach-Object { \"$_\" })",
        "    $blRc = $LASTEXITCODE",
        "    $ErrorActionPreference = $oldEap",
        "    $blOut | Select-Object -Last 3 | ForEach-Object { Write-Output \"  [baseline:$phase] $_\" }",
        "    if ($blRc -ne 0 -or -not ($blOut | Where-Object { $_ -match '^RESULT: PASS' })) {",
        "        Write-Output \"REFUSED: [$phase] baseline.ps1 -Do check did not print RESULT: PASS (rc=$blRc)\"",
        "        exit 2",
        "    }",
        "}",
        "",
        "$writtenDrives = Get-WrittenDrives @($DataDir, $BackupDir, $PluginsTxt, $MovedLog)",
        "",
        "if ($Do -eq 'status') {",
        "    $pinnedExists = Test-Path -LiteralPath $pinnedBackupPt -PathType Leaf",
        "    $drvSummary = @($writtenDrives | ForEach-Object { \"${_}:$([math]::Round((Get-PSDrive -Name $_).Free / 1GB, 3))GiB\" }) -join ','",
        "    Write-Output \"RESTORE_STATUS active_state=$hasState pinned_backup=$pinnedExists written_drives=[$drvSummary]\"",
        "    exit 0",
        "}",
        "",
        "Write-Output \"restore-weapons.ps1$(if ($WhatIf) { ' -WhatIf (dry-run, nothing changed)' })\"",
        "",
        "if ($MinFreeGiB -lt 26.0) {",
        "    Write-Output \"REFUSED: -MinFreeGiB $MinFreeGiB is below the mandatory 26.0 GiB floor\"",
        "    exit 1",
        "}",
        "",
        "# 1. Guarded processes + STOP / GUARDIAN / OWNER-IDLE / RECOVERY checks",
        "$guardProcs = @('Starfield', 'sfse_loader', 'CreationKit', 'Archive2', 'Fallout4', 'Fallout4Launcher', 'f4se_loader') + @($ExtraGuard | Where-Object { $_ })",
        "foreach ($gp in $guardProcs) {",
        "    if (Get-Process -Name $gp -ErrorAction SilentlyContinue) {",
        "        Write-Output \"REFUSED: guarded game or modding tool is running: $gp\"",
        "        exit 3",
        "    }",
        "}",
        "$stopHit = Test-StopControl",
        "if ($stopHit) {",
        "    Write-Output \"REFUSED: STOP/GUARDIAN/OWNER-IDLE control present: $stopHit\"",
        "    exit 1",
        "}",
        "",
        "# 2. Dynamic written-drive >= 26.0 GiB floor check (checks ONLY drives actually written to)",
        "foreach ($drv in $writtenDrives) {",
        "    $freeGiB = [math]::Round((Get-PSDrive -Name $drv -ErrorAction Stop).Free / 1GB, 3)",
        "    if ($freeGiB -lt $MinFreeGiB) {",
        "        Write-Output \"REFUSED: written drive ${drv}: has ${freeGiB} GiB free (< ${MinFreeGiB} GiB floor)\"",
        "        exit 1",
        "    }",
        "    Write-Output \"disk floor ok: ${drv}: ${freeGiB} GiB free (>= ${MinFreeGiB} GiB)\"",
        "}",
        "",
        "$stamp = New-UtcStamp",
        "$parkDir = Join-Path $BackupDir \"removed-$stamp\"",
        "$suffix = 0",
        "while (Test-Path -LiteralPath $parkDir) {",
        "    $suffix++",
        "    $parkDir = Join-Path $BackupDir \"removed-$stamp-$suffix\"",
        "}",
        "",
        "if ($WhatIf) {",
        "    Write-Output \"WHATIF: written drives checked = [$($writtenDrives -join ', ')] (>= $MinFreeGiB GiB)\"",
        "    Write-Output \"WHATIF: would run baseline.ps1 -Do check BEFORE and -Do check -Full AFTER restore against $Baseline\"",
        "    foreach ($nm in $knownNames) {",
        "        Write-Output \"WHATIF: would Move-Item $(Join-Path $DataDir $nm) (if present) -> $(Join-Path $parkDir $nm)\"",
        "    }",
        "    Write-Output \"WHATIF: would restore $PluginsTxt from pinned initial baseline backup $pinnedBackupPt (present=$(Test-Path -LiteralPath $pinnedBackupPt -PathType Leaf))\"",
        "    Write-Output 'WHATIF DONE'",
        "    exit 0",
        "}",
        "",
        "if (-not $hasState) {",
        "    Write-Output \"REFUSED: no active installation state found at $stateFile\"",
        "    exit 1",
        "}",
        "if (-not (Test-Path -LiteralPath $pinnedBackupPt -PathType Leaf)) {",
        "    Write-Output \"REFUSED: missing pinned initial baseline Plugins.txt backup at $pinnedBackupPt\"",
        "    exit 1",
        "}",
        "$expectedPinnedSha = \"$($state.pinned_baseline_plugins_sha256)\"",
        "if ((Get-Sha256Upper $pinnedBackupPt) -ne $expectedPinnedSha) {",
        "    Write-Output \"REFUSED: pinned baseline Plugins.txt backup SHA-256 mismatch on $pinnedBackupPt\"",
        "    exit 2",
        "}",
        "",
        "# 3. Pre-restore baseline.ps1 -Do check (D-RULE-12.3)",
        "$preRestoreBaseline = $(if (Test-Path -LiteralPath $expectedBaselinePath -PathType Leaf) { $expectedBaselinePath } else { $Baseline })",
        "Invoke-BaselineCheck -phase 'pre-restore' -targetBaseline $preRestoreBaseline",
        "",
        "New-Item -ItemType Directory -Force -Path $parkDir | Out-Null",
        "",
        "# 4. Move every installed FO4SFWeaponsEarly artifact out of Data (zero deletes)",
        "$pathsToMove = @()",
        "if ($state.PSObject.Properties.Name -contains 'installed_paths') { $pathsToMove += @($state.installed_paths) }",
        "foreach ($nm in $knownNames) {",
        "    $cand = Join-Path $DataDir $nm",
        "    if ($pathsToMove -notcontains $cand) { $pathsToMove += $cand }",
        "}",
        "foreach ($instPath in $pathsToMove) {",
        "    $p = \"$instPath\"",
        "    if ($p -and (Test-Path -LiteralPath $p -PathType Leaf)) {",
        "        $dst = Join-Path $parkDir (Split-Path -Leaf $p)",
        "        Move-Item -LiteralPath $p -Destination $dst",
        "        Log-Move $p $dst 'restore-weapons.ps1 move-only uninstall'",
        "    }",
        "}",
        "",
        "# 5. Move modified Plugins.txt aside and restore byte-for-byte from pinned initial baseline backup",
        "if (Test-Path -LiteralPath $PluginsTxt -PathType Leaf) {",
        "    $parkLivePt = Join-Path $parkDir 'Plugins.installed.txt'",
        "    Move-Item -LiteralPath $PluginsTxt -Destination $parkLivePt",
        "    Log-Move $PluginsTxt $parkLivePt 'restore-weapons.ps1 move modified Plugins.txt aside'",
        "}",
        "[System.IO.File]::WriteAllBytes($PluginsTxt, [System.IO.File]::ReadAllBytes($pinnedBackupPt))",
        "if ((Get-Sha256Upper $PluginsTxt) -ne $expectedPinnedSha) {",
        "    Write-Output 'FAILED: restored Plugins.txt SHA-256 differs from pinned initial baseline backup'",
        "    exit 2",
        "}",
        "",
        "$parkPinnedPt = Join-Path $parkDir 'Plugins.baseline-pinned.txt'",
        "Move-Item -LiteralPath $pinnedBackupPt -Destination $parkPinnedPt",
        "Log-Move $pinnedBackupPt $parkPinnedPt 'restore-weapons.ps1 archive pinned baseline backup'",
        "if (Test-Path -LiteralPath $pinnedShaFile -PathType Leaf) {",
        "    $parkSha = Join-Path $parkDir 'Plugins.baseline-pinned.sha256'",
        "    Move-Item -LiteralPath $pinnedShaFile -Destination $parkSha",
        "    Log-Move $pinnedShaFile $parkSha 'restore-weapons.ps1 archive pinned sha256'",
        "}",
        "if (Test-Path -LiteralPath $expectedBaselinePath -PathType Leaf) {",
        "    $parkExpBl = Join-Path $parkDir 'expected-with-weapons-baseline.json'",
        "    Move-Item -LiteralPath $expectedBaselinePath -Destination $parkExpBl",
        "    Log-Move $expectedBaselinePath $parkExpBl 'restore-weapons.ps1 archive expected baseline'",
        "}",
        "$parkState = Join-Path $parkDir 'installed.json'",
        "Move-Item -LiteralPath $stateFile -Destination $parkState",
        "Log-Move $stateFile $parkState 'restore-weapons.ps1 archive state'",
        "",
        "# 6. Post-restore full baseline.ps1 -Do check -Full against original frozen baseline (D-RULE-12.3)",
        "Invoke-BaselineCheck -phase 'post-restore' -targetBaseline $Baseline -FullCheck",
        "Write-Output \"RESTORED baseline Plugins.txt ($expectedPinnedSha), moved artifacts to $parkDir, and post-restore full baseline check printed RESULT: PASS.\"",
        "exit 0",
    ]
    return "\n".join(lines) + "\n"


def write_weapons_installer_scripts(
    stage_dir: str,
    *,
    esm_sha256: str,
    esm_size: int,
    main_ba2_sha256: str,
    main_ba2_size: int,
    tex_ba2_sha256: str,
    tex_ba2_size: int,
    header_line: Optional[str] = None,
    branch_name: str = "gemini/prep-weapons",
    commit_sha: str = "HEAD",
    default_game_dir_expr: str = "$env:STARFIELD_DIR",
    default_baseline_expr: str = "$env:FO4SF_BASELINE_JSON",
    default_baseline_tool_expr: str = "$env:FO4SF_BASELINE_TOOL",
) -> Dict[str, str]:
    os.makedirs(stage_dir, exist_ok=True)
    inst_kwargs: Dict[str, Any] = {
        "esm_sha256": esm_sha256,
        "esm_size": esm_size,
        "main_ba2_sha256": main_ba2_sha256,
        "main_ba2_size": main_ba2_size,
        "tex_ba2_sha256": tex_ba2_sha256,
        "tex_ba2_size": tex_ba2_size,
        "branch_name": branch_name,
        "commit_sha": commit_sha,
        "default_game_dir_expr": default_game_dir_expr,
        "default_baseline_expr": default_baseline_expr,
        "default_baseline_tool_expr": default_baseline_tool_expr,
    }
    rest_kwargs: Dict[str, Any] = {
        "default_game_dir_expr": default_game_dir_expr,
        "default_baseline_expr": default_baseline_expr,
        "default_baseline_tool_expr": default_baseline_tool_expr,
    }
    if header_line is not None:
        inst_kwargs["header_line"] = header_line
        rest_kwargs["header_line"] = header_line

    inst_path = os.path.join(stage_dir, "install-weapons.ps1")
    rest_path = os.path.join(stage_dir, "restore-weapons.ps1")
    with open(inst_path, "w", encoding="utf-8", newline="\n") as ifh:
        ifh.write(render_install_weapons_ps1(**inst_kwargs))
    with open(rest_path, "w", encoding="utf-8", newline="\n") as rfh:
        rfh.write(render_restore_weapons_ps1(**rest_kwargs))
    return {"install_ps1": inst_path, "restore_ps1": rest_path}


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Convert and stage early-game Fallout 4 weapons, ESM, BA2s, and private WAVs.")
    ap.add_argument("--fo4-data", required=True, help="Path to Fallout 4 Data directory")
    ap.add_argument("--sf-data", required=True, help="Path to Starfield Data directory")
    ap.add_argument("--build-dir", required=True, help="Intermediate build directory (outside Git and C:)")
    ap.add_argument("--stage-dir", required=True, help="Output stage directory (outside Git and C:)")
    ap.add_argument("--scratch-dir", default=None, help="Scratch directory for move-only intermediates")
    ap.add_argument("--moved-log", default=None, help="Optional MOVED.txt log path")
    ap.add_argument("--hardlink-cache", action="append", default=[], help="Existing converted assets dir(s) on D: to hard-link")
    ap.add_argument("--extra-site-packages", default=None, help="Optional site-packages path for numpy/PIL during texture conversion")
    ap.add_argument("--skip-esm", action="store_true", help="Convert assets and sounds only without running dotnet WeaponsEarly")
    args = ap.parse_args(argv)

    if args.extra_site_packages and os.path.isdir(args.extra_site_packages):
        if args.extra_site_packages not in sys.path:
            sys.path.insert(0, args.extra_site_packages)

    build_dir = os.path.abspath(args.build_dir)
    stage_dir = os.path.abspath(args.stage_dir)
    sw.refuse_unsafe_staging_dir(build_dir, fo4_data=args.fo4_data, sf_data=args.sf_data)
    sw.refuse_unsafe_staging_dir(stage_dir, fo4_data=args.fo4_data, sf_data=args.sf_data)

    spec_json = os.path.join(build_dir, "fo4_early_weapons_spec.json")
    spec = extract_fo4_early_weapons_spec(args.fo4_data, spec_json)
    print(
        f"Extracted Fallout4.esm spec: weapons={len(spec['weapons'])} ammos={len(spec['ammos'])} "
        f"omods={len(spec['omods'])} cobjs={len(spec['cobjs'])} lvlis={len(spec['lvlis'])}"
    )

    build_assets = os.path.join(build_dir, "assets")
    assets_manifest = convert_early_weapon_assets(
        args.fo4_data,
        args.sf_data,
        build_assets,
        hardlink_cache_dirs=args.hardlink_cache,
        scratch_dir=args.scratch_dir,
        moved_log=args.moved_log,
    )
    print(f"Converted weapon/ammo/projectile assets: weapons={len(assets_manifest['weapons'])} cache={assets_manifest['cache_stats']}")

    stage_sounds = os.path.join(stage_dir, "sounds_ref")
    sounds_manifest = convert_early_weapon_sounds(
        args.fo4_data,
        spec,
        os.path.join(build_dir, "xwm_raw"),
        stage_sounds,
    )
    print(
        f"Decoded non-installed reference weapon WAVs (sounds_ref/): unique={sounds_manifest['unique_wav_count']} "
        f"(pcm_direct={sounds_manifest['pcm_direct_count']}, xwm_decoded={sounds_manifest['xwm_decoded_count']})"
    )

    stage_data = os.path.join(stage_dir, "Data")
    pack_summary = stage_assets_with_hardlinks(
        build_assets,
        stage_data,
        hardlink_cache_dirs=args.hardlink_cache,
    )
    print(
        f"Staged Data & BA2s: gnrl={pack_summary['gnrl_file_count']} dx10={pack_summary['dx10_file_count']} "
        f"hardlinked={pack_summary['linked_from_cache']} copied={pack_summary['copied_single_link']}"
    )

    if not args.skip_esm:
        sf_esm = os.path.join(args.sf_data, "Starfield.esm")
        built_esm = build_weapons_early_esm(sf_esm, spec_json, os.path.join(build_dir, "esm"))
        dst_esm = os.path.join(stage_data, "FO4SFWeaponsEarly.esm")
        shutil.copy2(built_esm, dst_esm)
        esm_sz = os.path.getsize(dst_esm)
        esm_sha = sha256_file(dst_esm)
        print(f"Built & staged FO4SFWeaponsEarly.esm ({esm_sz} bytes, sha256={esm_sha})")
        write_weapons_installer_scripts(
            stage_dir,
            esm_sha256=esm_sha,
            esm_size=esm_sz,
            main_ba2_sha256=pack_summary["main_ba2"]["sha256"],
            main_ba2_size=pack_summary["main_ba2"]["bytes"],
            tex_ba2_sha256=pack_summary["textures_ba2"]["sha256"],
            tex_ba2_size=pack_summary["textures_ba2"]["bytes"],
        )

    stage_summary = {
        "spec_json": spec_json,
        "counts": {
            "weapons": len(spec["weapons"]),
            "weapon_nifs": len(assets_manifest["weapons"]),
            "ammos": len(spec["ammos"]),
            "omods": len(spec["omods"]),
            "cobjs": len(spec["cobjs"]),
            "lvlis": len(spec["lvlis"]),
            "unique_wavs": sounds_manifest["unique_wav_count"],
            "xwm_decoded": sounds_manifest["xwm_decoded_count"],
            "pcm_direct": sounds_manifest["pcm_direct_count"],
        },
        "pack_summary": pack_summary,
    }
    with open(os.path.join(build_dir, "stage_summary.json"), "w", encoding="utf-8", newline="\n") as sfh:
        json.dump(stage_summary, sfh, indent=2)
        sfh.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
