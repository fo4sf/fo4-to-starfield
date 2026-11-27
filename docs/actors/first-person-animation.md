# First-person animation: Fallout 4 clips on Starfield's first-person rig (fp-anim lane, 27 Nov 2026)

Owner decision D-PIP-22 (27 Nov): the Pip-Boy raise becomes Fallout 4's own `pipboyUp` / `pipboyIdle` / `pipboyDown`,
and the pickup becomes Fallout 4's own pickup clip. This doc covers the converter pieces and probe P1. Everything here
was built and measured offline; nothing has run in the game yet. Converted files never go into Git; the tests use
made-up skeletons and files.

Marks: **[measured]** read from the game files; **[built]** in this branch; **[not proven]** needs the game.

## 1. Inputs [measured]

| | Fallout 4 | Starfield |
|---|---|---|
| skeleton | `meshes\actors\character\_1stperson\characterassets\skeleton.hkx`, 94 bones, has legs | `meshes\actors\human\_1stperson\characterassets\skeleton.rig`, 87 bones (76 in clips), precision first_person, no legs, no C_Hips |
| camera bone | `Camera` under Root, rest 1.721 m, +90 deg about X | `Camera` under Root, 1.670 m, +90 deg about X (local -Z = view) |
| device | `PipboyBone` under `LArm_ForeArm3`, keyed by the clips | one mesh on `L_Wrist_Twist2` (a twist bone: never keyable) |
| clips | `pipboyUp` 27 f, `pipboyIdle` 1201 f (Lossless), `pipboyDown` 21 f, `Furniture\Pipboy\Activate` (pickup) 581 f; all NORMAL, 30 fps, no root motion | `idleexaminewatch.af` 166 f, full layout, 76 bones, named by IDLE 000C154F's GNAM |

Shoulder height below the camera: Fallout 4 0.13-0.16 m, Starfield 0.256 m. Arm length (shoulder to wrist): Fallout 4
0.520 m, Starfield 0.511 m. Fallout 4 holds the Pip-Boy about 0.49 m in front of the view (Starfield's examine-watch:
0.23-0.25 m).

## 2. Decoder: hkaLosslessCompressedAnimation [built]

`fo4sf.hkanim.decode_lossless`, layout measured on `pipboyIdle.hkx` (doc string of the module has the offsets): static
and dynamic arrays per channel, a code per component `(index << 2) | type` (0 default, 1 static, 2 dynamic), dynamic
values stored frame by frame. Checks: array sizes equal dynamic count x frames exactly; unknown code types and indexes
past an array raise. `hkanim.load` now raises on any `hka*Animation` class it does not decode (before, a Lossless clip
gave an empty list without an error). On the real file: 1201 frames, 94 tracks; `pipboyUp`'s last frame equals the
idle's first within 0.02 deg.

## 3. Retarget: `fo4sf.fp_retarget` [built]

The third-person `human_retarget.Retargeter` needs hips and legs, so first person places the body against the camera:

1. **Rotations**: the anatomical-frame transfer of `human_retarget` (`W_sf = W_fo4 C_fo4 C_sf^-1`) for COM, spine,
   neck, head, clavicles, arms, wrists, fingers and the Camera bone (`FP_MAP`: the third-person arm and finger pairs,
   legs dropped, Camera added).
2. **Camera position**: Starfield base camera + `k_height` x (Fallout 4 camera - its rest), `k_height` = camera height
   ratio 0.970. `camera_translation=False` holds it.
3. **Body**: COM is shifted so the shoulder centre (L/R_Biceps joints) sits where Fallout 4's (LArm_/RArm_UpperArm)
   sits against its camera, scaled by `k_arm` = arm length ratio 0.981. A point maps as
   `P_sf = camera_sf + k_arm (P_fo4 - camera_fo4)`: both camera frames are world-aligned at rest, so the
   camera-relative offset stays in world axes.
4. **Arms**: two-bone IK from the shoulder puts each wrist on `k_arm` x Fallout 4's hand (camera-relative), keeping the
   elbow's bend plane; the wrist keeps its transferred rotation.
5. **Helpers**: L/R_HandIk ride their wrist and WeaponLeft rides L_Wrist with the offsets they have in the vanilla
   clip's frame 0 (measured: HandIk on the wrist within 0.1 mm, WeaponLeft at a fixed offset); DirectAt holds its base
   world rotation; every other bone keeps the vanilla frame 0 (Weapon, camera helpers, AnimObjects, C_Waist, L/R_Arm,
   L/R_Elbow: the vanilla clip keys the elbows at their bind).
6. **Offsets**: the human-rig rule `q = q_bind q_off`, `t = t_bind + t_off`, which the sf-fp study also measured on the
   first-person rig (`human_retarget.blocks_for`).

Bone map: 47 Starfield clip bones from 45 Fallout 4 bones; 49 Fallout 4 bones left out (legs and pelvis, forearm and
upper-arm twist segments, PipboyBone, Camera Control, Weapon and its 17 part / IK bones, AnimObjects, rib helpers), each
with its reason in `fp_retarget.FO4_UNMAPPED_WHY`. The probe build writes the full table as `bone-map.md`.

Helpers: `join` (concatenate clips, optional ease-in), `seam` (step size at a join), `fit_length`, `camera_space`.

## 4. Probe P1 [built, not run]

`scripts/probes/stage_fp_p1.py build` writes two bundles under `D:\FO4SF-Owner-Tests\fp-anim\P1a` and `P1b` (private).
Each one overrides `meshes\actors\human\_1stperson\animations\common\idleexaminewatch.af` (plus the unchanged vanilla
`.afx`) through a record-less plugin and its `- Main.ba2`, the route proven on 23 Nov for a gun clip.

| variant | content | frames |
|---|---|---|
| P1a `FO4SF_P1aPipboyRaise.esm` | pipboyUp 0-26 + pipboyIdle 1-118 + pipboyDown 0-20 (6-frame ease into the lower) | 166 (= vanilla) |
| P1b `FO4SF_P1bPipboyPickup.esm` | pickup 0-580 + pipboyDown 0-20 (8-frame ease) | 602 |

pipboyDown is added to both so the clip ends with the arms out of view, as the vanilla clip ends with its own lower.
P1a keeps the vanilla length (only the motion changes); P1b also tests a longer clip.

Measured on the read-back clips: wrists within 1.5 cm of `k_arm` x Fallout 4's while in view (worst 6 cm in the
lowered, out-of-view frames where the shorter Starfield arm cannot reach); read-back error 0.15 mm.

Install: `install.ps1` / `uninstall.ps1` (from `scripts/probes/fp_probe_install.ps1` / `fp_probe_uninstall.ps1`):
refuse while the game runs, while either variant is installed, when a staged file differs from `probe.json`, or when a
target exists; keep a byte copy of Plugins.txt and a receipt; uninstall deletes only files whose SHA-256 still matches
and restores Plugins.txt byte for byte. Tested against a fake game folder (`tests/test_fp_retarget.py`).

Trigger: `bat pp1a` / `bat pp1b` (`player.playidle idleexaminewatch`), `pp1as` / `pp1bs` slow motion, `pp1ar` / `pp1br`
back to `sgtm 1`. The F7 raise and `HandlePipboyPickup` play the same idle.

## 5. Not proven

1. That a plugin-archive override of a first-person DynamicIdle clip is read (proven for gun clips only).
2. That the view follows the clip's Camera bone. Vanilla precedent: the examine-watch clip pitches it about 15 deg, and
   first-person furniture clips (`surgicalbed_angle`, `neurosurgery` enterfromstand / exittostand) translate it up to
   0.30 m vertically and 1.0 m forward (scan of all 1,434 vanilla first-person clips, 27 Nov).
3. That a DynamicIdle plays a clip longer than the vanilla one (P1b).
4. The first-person retarget in the game (camera-relative shoulders move COM up to 0.34 m in P1a and 0.84 m in P1b,
   where the pickup kneels).
5. Device travel off the wrist during the pickup (no keyable carrier: candidates L_AnimObject1-3, AnimObjectA-D,
   L_Arm, or a separate device object).
6. Fallout 4's clip events (`UIPipBoyAccessUp/Down` sounds, `pipboyClamp`, `BootUp`, `pipboyIdleRoot`) are listed in
   the probe report but not written; the vanilla `.afx` has no events.
