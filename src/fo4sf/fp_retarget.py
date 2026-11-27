"""Fallout 4 first-person clips on Starfield's first-person rig (fp-anim lane, 27 Nov 2026).

Doc: docs/actors/first-person-animation.md. Everything here was measured offline; nothing was run in the game.

Why the third-person retarget (human_retarget.Retargeter) cannot be used as it is: Starfield's first-person rig
(`meshes/actors/human/_1stperson/characterassets/skeleton.rig`, 87 bones, 76 in clips) has no legs and no C_Hips, so
the hip-height scale, the hip-centre COM placement and the leg IK have nothing to work on. In first person what the
player sees is the arms against the view, so this module places the body relative to the CAMERA instead:

1. Rotations: the anatomical-frame transfer of human_retarget (W_sf = W_fo4 C_fo4 C_sf^-1, constants from the rest
   poses) for the spine, neck, head, clavicles, arms, wrists, fingers, COM and the Camera bone (`FP_MAP`; the arm and
   finger pairs are human_retarget's own, the leg pairs are dropped). Both skeletons rest their Camera bone at
   +90 deg about X (local -Z looks along world +Y), so the camera keeps Fallout 4's world rotation.
2. Camera position: Starfield's base camera position + k_height x (Fallout 4 camera - its rest position),
   k_height = Starfield camera height / Fallout 4 camera height (`camera_translation=False` holds it at the base).
3. Body: COM is shifted so that the shoulder centre (mid point of the L/R_Biceps joints) sits where Fallout 4's
   shoulder centre (LArm_/RArm_UpperArm joints) sits relative to its camera, scaled by k_arm = Starfield arm length /
   Fallout 4 arm length. A point maps as P_sf = camera_sf + k_arm (P_fo4 - camera_fo4): with world-aligned camera
   frames the camera-relative offset is kept in world axes.
4. Arms: two-bone IK from the shoulder puts each wrist joint on k_arm x Fallout 4's hand joint (camera-relative), the
   elbow's bend plane kept from step 1; the wrist keeps its transferred rotation.
5. Helpers: L_HandIk / R_HandIk / WeaponLeft ride their wrist with the offset they have in the base pose (in the
   vanilla examine-watch clip L/R_HandIk sit on the wrists within 0.1 mm and WeaponLeft at a constant offset from
   L_Wrist; measured 27 Nov), DirectAt holds the base world rotation, every other bone keeps the base pose (the
   shadowed vanilla clip's frame 0: Weapon, cameras' helpers, AnimObjects, C_Waist, L/R_Arm, L/R_Elbow ...).

The .af offset rule of the human rigs (q = q_bind q_off, t = t_bind + t_off; also measured on the first-person rig,
L_HandIk on L_Wrist within 0.4 mm) is human_retarget.blocks_for / local_from_offsets.

Pure Python.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from . import actor_anim as aa
from . import human_retarget as hrt
from .human_retarget import Pair, Skel, RetargetError, world_of

SF_FIRST_PERSON_RIG = hrt.SF_FIRST_PERSON_RIG
FO4_FIRST_PERSON_SKELETON = hrt.FO4_FIRST_PERSON_SKELETON


def _arm_pairs(side: str) -> List[Pair]:
    return [p for p in hrt._side_pairs(side) if not p.chain.endswith("_leg")]


FP_MAP: Tuple[Pair, ...] = tuple([
    Pair("COM", ("COM",), chain="spine"),
    Pair("C_Spine", ("Spine1",), chain="spine"),
    Pair("C_Spine1", ("Spine1", "Spine2"), chain="spine", blend=0.5),
    Pair("C_Spine2", ("Spine2",), chain="spine"),
    Pair("C_Chest", ("Chest",), chain="spine"),
    Pair("C_Neck", ("Neck",), chain="head"),
    Pair("C_Neck1", ("Neck", "Head"), chain="head", blend=0.5),
    Pair("C_Head", ("Head",), chain="head"),
    Pair("Camera", ("Camera",), chain="camera"),
] + _arm_pairs("L") + _arm_pairs("R"))

# Fallout 4 first-person bones deliberately not mapped, and why (the coverage report lists every unmapped bone).
FO4_UNMAPPED_WHY = {
    "Root": "in place: the four Pip-Boy clips carry no root motion (pickup reference frame all zero)",
    "Pelvis": "Starfield's first-person rig has no hips or legs",
    "LLeg_Thigh": "no legs in Starfield first person", "LLeg_Calf": "no legs", "LLeg_Foot": "no legs",
    "LLeg_Toe1": "no legs", "RLeg_Thigh": "no legs", "RLeg_Calf": "no legs", "RLeg_Foot": "no legs",
    "RLeg_Toe1": "no legs",
    "LArm_ForeArm2": "twist segment: its turn reaches Starfield through L_Wrist (Starfield twist bones are not keyable)",
    "LArm_ForeArm3": "twist segment (as LArm_ForeArm2)",
    "RArm_ForeArm2": "twist segment (as LArm_ForeArm2)", "RArm_ForeArm3": "twist segment (as LArm_ForeArm2)",
    "LArm_UpperTwist1": "twist (Starfield L_Biceps_Twist* are engine driven)", "LArm_UpperTwist2": "twist",
    "RArm_UpperTwist1": "twist", "RArm_UpperTwist2": "twist",
    "PipboyBone": "the device bone: Starfield's Pip-Boy is one mesh skinned to L_Wrist_Twist2 (not keyable); the "
                  "pickup's off-wrist device travel has no carrier yet",
    "Camera Control": "signal channel in Fallout 4 (drops 0.8 m during the raise); not a view offset",
    "Weapon": "Fallout 4 parks the gun 2-4 m away; Starfield's Weapon hangs from C_Chest and keeps the vanilla pose",
    "WeaponLeft": "Starfield's WeaponLeft rides L_Wrist with the vanilla offset",
    "AnimObjectA": "no prop in these clips", "AnimObjectB": "no prop in these clips",
    "L_RibHelper": "no Starfield counterpart", "R_RibHelper": "no Starfield counterpart",
}
for _b in ("WeaponBolt", "WeaponExtra1", "WeaponExtra2", "WeaponExtra3", "WeaponMagazine", "WeaponMagazineChild1",
           "WeaponMagazineChild2", "WeaponMagazineChild3", "WeaponMagazineChild4", "WeaponMagazineChild5",
           "WeaponOptics1", "WeaponOptics2", "WeaponTrigger", "WeaponIKTargetL", "WeaponIKTargetR",
           "WeaponIKTargetLMirror", "WeaponIKTargetRMirror"):
    FO4_UNMAPPED_WHY[_b] = "gun part / gun IK target (Starfield moves gun parts in separate gun clips)"
for _b in ("AnimObjectL1", "AnimObjectL2", "AnimObjectL3", "AnimObjectR1", "AnimObjectR2", "AnimObjectR3"):
    FO4_UNMAPPED_WHY[_b] = "hand prop slot, unused in these clips"

# Starfield bones that follow a wrist: (child, wrist) with the offset they have in the base pose.
ATTACH = (("L_HandIk", "L_Wrist"), ("R_HandIk", "R_Wrist"), ("WeaponLeft", "L_Wrist"))
HOLD_WORLD = ("DirectAt",)
SHOULDERS_SF = ("L_Biceps", "R_Biceps")
SHOULDERS_FO4 = ("LArm_UpperArm", "RArm_UpperArm")
ARMS_SF = (("L", "L_Biceps", "L_Forearm", "L_Wrist", "LArm_Hand"), ("R", "R_Biceps", "R_Forearm", "R_Wrist", "RArm_Hand"))
FO4_ARM = {"L": ("LArm_UpperArm", "LArm_ForeArm1", "LArm_Hand"), "R": ("RArm_UpperArm", "RArm_ForeArm1", "RArm_Hand")}


def _mid(a, b):
    return tuple((x + y) * 0.5 for x, y in zip(a, b))


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def _scale(v, s):
    return tuple(x * s for x in v)


def landmark_constants(fo4: Skel, sf: Skel, pairs: Sequence[Pair]) -> Tuple[Dict[str, tuple], Dict[str, tuple]]:
    """(c_fo4, c_sf) of human_retarget.Retargeter.prepare (C = W_rest^-1 F_rest per pair) without its hip and leg
    set-up. Raises RetargetError naming bones a skeleton lacks."""
    fw, sw = fo4.rest_world(), sf.rest_world()
    fpos = {n: fw[i][0] for i, n in enumerate(fo4.names)}
    spos = {n: sw[i][0] for i, n in enumerate(sf.names)}
    fix, six = fo4.index(), sf.index()
    missing = [p.sf for p in pairs if p.sf not in six] + [b for p in pairs for b in p.fo4 if b not in fix]
    if missing:
        raise RetargetError(f"bones missing from the skeletons: {missing}")
    c_fo4, c_sf = {}, {}
    for p in pairs:
        c_sf[p.sf] = aa.q_norm(aa.q_mul(aa.q_conj(sw[six[p.sf]][1]), hrt.landmark_frame(p.sf, p.sf_frame, spos)))
        frames = (p.fo4_frame,) if len(p.fo4) == 1 else (p.fo4_frame, p.fo4_frame_b)
        for b, spec in zip(p.fo4, frames):
            c_fo4[f"{p.sf}<{b}"] = aa.q_norm(aa.q_mul(aa.q_conj(fw[fix[b]][1]), hrt.landmark_frame(b, spec, fpos)))
    return c_fo4, c_sf


def coverage(fo4: Skel, sf: Skel, pairs: Sequence[Pair] = FP_MAP, clip_bone_count: Optional[int] = None) -> dict:
    """The bone map as data: pairs, Fallout 4 bones left out (with the reason when FO4_UNMAPPED_WHY has one) and
    Starfield clip bones that no pair drives (with what drives them instead)."""
    used_fo4 = {b for p in pairs for b in p.fo4}
    mapped_sf = {p.sf for p in pairs}
    sf_names = sf.names[:clip_bone_count] if clip_bone_count else sf.names
    driven = {c: f"rides {w} (base offset)" for c, w in ATTACH}
    driven.update({b: "holds the base world rotation" for b in HOLD_WORLD})
    return {
        "pairs": [{"sf": p.sf, "fo4": list(p.fo4), "blend": p.blend, "chain": p.chain} for p in pairs],
        "fo4_bones": len(fo4.names), "fo4_mapped": sorted(used_fo4 & set(fo4.names)),
        "fo4_unmapped": [{"bone": b, "why": FO4_UNMAPPED_WHY.get(b, "")} for b in fo4.names if b not in used_fo4],
        "sf_clip_bones": len(sf_names), "sf_mapped": [n for n in sf_names if n in mapped_sf],
        "sf_unmapped": [{"bone": n, "driven_by": driven.get(n, "base pose (shadowed vanilla clip, frame 0)")}
                        for n in sf_names if n not in mapped_sf],
    }


def _arm_length(skel: Skel, chain: Sequence[str]) -> float:
    w = skel.rest_world()
    ix = skel.index()
    return sum(math.dist(w[ix[a]][0], w[ix[b]][0]) for a, b in zip(chain, chain[1:]))


@dataclass
class FirstPersonRetargeter:
    """Fallout 4 first-person poses onto Starfield's first-person rig, placed against the camera (module doc).

    base: {Starfield bone: parent-local (t, q)} for bones the retarget does not drive, and the translations of the
    ones it rotates; normally the shadowed vanilla clip's frame 0. Bones missing from it keep the rig bind."""
    fo4: Skel
    sf: Skel
    base: Dict[str, tuple] = field(default_factory=dict)
    pairs: Tuple[Pair, ...] = FP_MAP
    arm_ik: bool = True
    place_shoulders: bool = True
    camera_translation: bool = True
    # filled by prepare()
    rt: Optional[hrt.Retargeter] = None
    k_arm: float = 1.0
    k_height: float = 1.0
    attach_offsets: Dict[str, tuple] = field(default_factory=dict)
    hold_world: Dict[str, tuple] = field(default_factory=dict)
    report: dict = field(default_factory=dict)
    fo4_cam_rest: tuple = (0.0, 0.0, 0.0)
    sf_cam_base: tuple = (0.0, 0.0, 0.0)
    stats: Dict[str, List[float]] = field(default_factory=dict)

    def base_frame(self) -> List[tuple]:
        return [tuple(self.base.get(n, self.sf.rest[i])) for i, n in enumerate(self.sf.names)]

    def prepare(self) -> "FirstPersonRetargeter":
        fix, six = self.fo4.index(), self.sf.index()
        need_sf = list(SHOULDERS_SF) + [b for a in ARMS_SF for b in a[1:4]] + [c for pair in ATTACH for c in pair]
        need_sf += list(HOLD_WORLD) + ["Camera"]
        need_fo4 = list(SHOULDERS_FO4) + [b for a in FO4_ARM.values() for b in a] + ["Camera"]
        missing = [b for b in need_sf if b not in six] + [b for b in need_fo4 if b not in fix]
        if missing:
            raise RetargetError(f"bones missing from the skeletons: {missing}")
        unknown = sorted(set(self.base) - set(six))
        if unknown:
            raise RetargetError(f"base pose names bones the rig lacks: {unknown}")
        c_fo4, c_sf = landmark_constants(self.fo4, self.sf, self.pairs)
        self.rt = hrt.Retargeter(self.fo4, self.sf, self.pairs)
        self.rt.c_fo4, self.rt.c_sf = c_fo4, c_sf
        fo4_arm = sum(_arm_length(self.fo4, FO4_ARM[s]) for s in "LR") / 2.0
        sf_arm = sum(_arm_length(self.sf, a[1:4]) for a in ARMS_SF) / 2.0
        self.k_arm = sf_arm / fo4_arm
        bw = world_of(self.sf.parents, self.base_frame())
        fw = self.fo4.rest_world()
        self.fo4_cam_rest = fw[fix["Camera"]][0]
        self.sf_cam_base = bw[six["Camera"]][0]
        if self.fo4_cam_rest[2] <= 0 or self.sf_cam_base[2] <= 0:
            raise RetargetError("camera bones are not above the ground at rest")
        self.k_height = self.sf_cam_base[2] / self.fo4_cam_rest[2]
        self.attach_offsets = {c: hrt.relative_transform(bw, six[w], six[c]) for c, w in ATTACH}
        self.hold_world = {b: bw[six[b]][1] for b in HOLD_WORLD}
        self.report = {
            "k_arm": self.k_arm, "k_height": self.k_height, "fo4_arm_length_m": fo4_arm, "sf_arm_length_m": sf_arm,
            "fo4_camera_rest_m": list(self.fo4_cam_rest), "sf_camera_base_m": list(self.sf_cam_base),
            "attach_offsets": {c: {"t_m": [round(x, 5) for x in t], "q_xyzw": [round(x, 5) for x in q]}
                               for c, (t, q) in self.attach_offsets.items()},
            "arm_ik": self.arm_ik, "place_shoulders": self.place_shoulders,
            "camera_translation": self.camera_translation}
        self.stats = {"ik_miss_m": [], "shoulder_shift_m": [], "wrist_error_m": []}
        return self

    # ---------------------------------------------------------------------------------------------------- one frame
    def camera_sf(self, fo4_world) -> tuple:
        """(t, q) of Starfield's camera in model space for one Fallout 4 pose (model space)."""
        fix = self.fo4.index()
        ft, _fq = fo4_world[fix["Camera"]]
        q = self.rt.target_world_rotations(fo4_world)["Camera"]
        if not self.camera_translation:
            return self.sf_cam_base, q
        return _add(self.sf_cam_base, _scale(_sub(ft, self.fo4_cam_rest), self.k_height)), q

    def map_point(self, p_fo4, fo4_cam_t, sf_cam_t) -> tuple:
        """A Fallout 4 model-space point at the same place against Starfield's camera (scaled by k_arm)."""
        return _add(sf_cam_t, _scale(_sub(p_fo4, fo4_cam_t), self.k_arm))

    def pose(self, fo4_local) -> List[tuple]:
        """Starfield parent-local (t, q) of every rig bone for one Fallout 4 frame (parent-local, Root at the
        identity, metres)."""
        if self.rt is None:
            raise RetargetError("prepare() first")
        sf, fo4 = self.sf, self.fo4
        six, fix = sf.index(), fo4.index()
        fw = world_of(fo4.parents, fo4_local)
        target = self.rt.target_world_rotations(fw)
        cam_t, cam_q = self.camera_sf(fw)
        fo4_cam_t = fw[fix["Camera"]][0]
        frame = self.base_frame()
        world: List[Optional[tuple]] = [None] * len(frame)
        for i, name in enumerate(sf.names):
            t, q = frame[i]
            p = sf.parents[i]
            pt, pq = ((0.0, 0.0, 0.0), hrt.IDENTITY) if p < 0 else world[p]
            inv = aa.q_conj(pq)
            if name == "Camera":
                t = aa.q_rotate(inv, _sub(cam_t, pt))
            if name in target:
                q = aa.q_norm(aa.q_mul(inv, target[name]))
            frame[i] = (tuple(t), aa.q_norm(q))
            world[i] = (_add(pt, aa.q_rotate(pq, t)), aa.q_norm(aa.q_mul(pq, q)))
        if self.place_shoulders:
            have = _mid(world[six[SHOULDERS_SF[0]]][0], world[six[SHOULDERS_SF[1]]][0])
            want = self.map_point(_mid(fw[fix[SHOULDERS_FO4[0]]][0], fw[fix[SHOULDERS_FO4[1]]][0]), fo4_cam_t, cam_t)
            ci = six["COM"]
            p = sf.parents[ci]
            pq = hrt.IDENTITY if p < 0 else world[p][1]
            shift = aa.q_rotate(aa.q_conj(pq), _sub(want, have))
            frame[ci] = (_add(frame[ci][0], shift), frame[ci][1])
            self.stats["shoulder_shift_m"].append(math.sqrt(sum(x * x for x in shift)))
            world = world_of(sf.parents, frame)
        if self.arm_ik:
            rots = {}
            wants = {}
            for side, bic, fore, wri, fo4_hand in ARMS_SF:
                sh, el, wr = world[six[bic]][0], world[six[fore]][0], world[six[wri]][0]
                want_t = self.map_point(fw[fix[fo4_hand]][0], fo4_cam_t, cam_t)
                wants[wri] = want_t
                pole = aa.q_rotate(cam_q, (0.0, 0.0, 1.0))          # fallback only: below the view
                new_el, reached, miss = hrt.two_bone_ik(sh, el, wr, want_t, pole)
                self.stats["ik_miss_m"].append(miss)
                r1 = hrt.quat_between(_sub(el, sh), _sub(new_el, sh))
                wb = aa.q_mul(r1, world[six[bic]][1])
                wf1 = aa.q_mul(r1, world[six[fore]][1])
                wr1 = _add(new_el, aa.q_rotate(wf1, frame[six[wri]][0]))
                r2 = hrt.quat_between(_sub(wr1, new_el), _sub(reached, new_el))
                rots[bic], rots[fore] = aa.q_norm(wb), aa.q_norm(aa.q_mul(r2, wf1))
                rots[wri] = target.get(wri, world[six[wri]][1])
            frame = hrt.set_world_rotations(sf, frame, rots)
            world = world_of(sf.parents, frame)
            for wri, want_t in wants.items():
                self.stats["wrist_error_m"].append(math.dist(world[six[wri]][0], want_t))
        if self.hold_world:
            frame = hrt.set_world_rotations(sf, frame, self.hold_world)
        for c, w in ATTACH:
            frame = hrt.attach_to([frame], sf, c, w, self.attach_offsets[c])[0]
        return frame

    def retarget(self, fo4_frames) -> List[List[tuple]]:
        return [self.pose(fr) for fr in fo4_frames]


# ================================================================================================= clip sequences
def join(a: Sequence[Sequence[tuple]], b: Sequence[Sequence[tuple]], skip_first: bool = False,
         blend: int = 0) -> List[List[tuple]]:
    """Frames of clip a followed by clip b (parent-local poses of one skeleton). skip_first drops b's frame 0 (when it
    repeats a's last frame). blend > 0 eases b's first `blend` frames from a's last pose: frame j of b becomes
    lerp / slerp(a[-1], b[j], (j + 1) / (blend + 1))."""
    if not a or not b:
        raise RetargetError("join needs two non-empty clips")
    if len(a[0]) != len(b[0]):
        raise RetargetError("clips on different skeletons")
    tail = [list(fr) for fr in (b[1:] if skip_first else b)]
    last = a[-1]
    for j in range(min(blend, len(tail))):
        w = (j + 1) / (blend + 1)
        row = []
        for (t0, q0), (t1, q1) in zip(last, tail[j]):
            q0, q1 = aa.q_norm(q0), aa.q_norm(q1)
            if aa.q_dot(q0, q1) < 0:
                q1 = tuple(-v for v in q1)
            row.append((tuple(x + (y - x) * w for x, y in zip(t0, t1)), aa.q_slerp(q0, q1, w)))
        tail[j] = row
    return [list(fr) for fr in a] + tail


def seam(parents: Sequence[int], a: Sequence[tuple], b: Sequence[tuple], bones: Optional[Sequence[int]] = None) -> dict:
    """Largest parent-local rotation (deg) and model-space position (m) change between two poses, over `bones`
    (default all): the size of the step a join leaves."""
    idx = list(range(len(a))) if bones is None else list(bones)
    wa, wb = world_of(parents, a), world_of(parents, b)
    r = max(math.degrees(aa.q_angle(aa.q_norm(a[i][1]), aa.q_norm(b[i][1]))) for i in idx)
    t = max(math.dist(wa[i][0], wb[i][0]) for i in idx)
    return {"rot_deg": round(r, 4), "pos_m": round(t, 5)}


def fit_length(frames: Sequence[Sequence[tuple]], n: int) -> List[List[tuple]]:
    """The first n frames, or the frames with the last one held up to n."""
    if not frames or n < 1:
        raise RetargetError("fit_length needs frames and n >= 1")
    out = [list(fr) for fr in frames[:n]]
    while len(out) < n:
        out.append(list(frames[-1]))
    return out


def camera_space(world, cam: int, bone: int) -> tuple:
    """(right, forward, up) metres of a bone against a camera bone whose local -Z is the view and +Y is up (both
    games' Camera bones rest at +90 deg about X, so at rest right = +X, forward = +Y, up = +Z)."""
    t, q = hrt.relative_transform(world, cam, bone)
    return (t[0], -t[2], t[1])
