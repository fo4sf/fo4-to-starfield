# First-person animation: Fallout 4 clips on Starfield's first-person rig (fp-anim lane, 27 Nov 2026)

Owner decision D-PIP-22 (27 Nov): the Pip-Boy raise becomes Fallout 4's own `pipboyUp` / `pipboyIdle` / `pipboyDown`,
and the pickup becomes Fallout 4's own pickup clip. This doc covers the converter pieces and probes P1 and P2. Everything
here was built and measured offline; P1 ran in game on 27 Nov (section 4), P2 has not. Converted files never go into Git; the tests use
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

In game (27 Nov, lead): the override is read (console and F7 raise), the clip's Camera bone drives the view, and P1b's
kneel looks right. In the standing hold (pipboyIdle, the pickup's standing part) and the start of pipboyDown the left
upper arm crosses the lower view as a huge sleeve.

## 5. Probe P2: Pip-Boy mode [built, not run]

Cause (offline, `D:\FO4SF-Owner-Tests\fp-anim\P2-diagnosis.md`) [measured]: Fallout 4's Pip-Boy clips translate
`LArm_Collarbone` 0.205 m and `RArm_Collarbone` 0.201 m from rest (shoulder joints 0.36 -> 0.71 m apart). The retarget
copies rotations only, so Starfield's shoulders stay 0.24 m apart; the shoulder-centre fit matches the midpoint only,
and the wrist IK reaches almost straight forward to Fallout 4's 0.49 m wrist spot: the elbow lands at eye level 0.26 m
in front of the lens, the forearm 18 deg off the view axis, the device hidden behind the upper arm. In the kneel the
collarbones barely move, which is why it looked right.

Fix [built]: `FirstPersonRetargeter(pipboy=PipboyMode...)`, opt-in (module doc of `fp_retarget`, rules a-e). Per frame
sigma = smoothstep(|RArm_Collarbone translation - rest| / 0.201); in proportion to sigma the body (COM, spine, neck,
head, clavicles) takes Starfield's vanilla examine-watch hold against the camera (frame 90), the shoulder centre sits at
Starfield's own place, the left wrist target is scaled about the lens to Starfield's 0.235 m (s = 0.4748), the left
elbow bends toward the vanilla side (`two_bone_ik_pole`), the right hand keeps Fallout 4's offset from the left, and no
wrist target comes nearer than 0.20 m to its shoulder (`keep_reach`, pushed out along its lens ray; without it the lower
folds the arm flat onto the shoulder and the elbow jumps up to 0.4 m a frame, out of view). With sigma = 0 the solver
is P1's exactly. `ease_ends` mixes the first and last frames with the vanilla frame 0 (smoothstep, per bone in
parent-local space), so the clip starts and ends on it.

`scripts/probes/stage_fp_p2.py` (uses `stage_fp_p1.build` with P2 hooks) writes `P2a` (`FO4SF_P2aPipboyRaise.esm`, 166
frames, ease 6 in / 8 out) and `P2b` (`FO4SF_P2bPipboyPickup.esm`, 602 frames, ease 15 in / 8 out); batch files
`pp2a`/`pp2as`/`pp2ar`, `pp2b`/`pp2bs`/`pp2br`. Every P1/P2 variant lists the others as conflicts (P1's staged
probe.json lists only P1's).

Pip-Boy device in camera space (Starfield `L_Wrist_Twist2`, Fallout 4 `PipboyBone`; distance, angle off the view
axis, right / up) [measured on the read-back clips]:

| | distance | off axis | right | up |
|---|---|---|---|---|
| Fallout 4 pipboyIdle | 0.500 m | 9.9 deg | +7.3 cm | -4.5 cm |
| Starfield vanilla examine-watch hold (f60-130) | 0.242 m | 12.1 deg | -2.7 cm | -4.3 cm |
| P1a hold | 0.468 m | 12.2 deg | | |
| P2a hold (f19-144), P2b standing (f550-580) | 0.234 / 0.233 m | 7.3 / 7.9 deg | +1.1 cm | -2.8 / -3.0 cm |

P2 hold: forearm 93 deg to the view axis (P1: 18), elbow (-0.195, 0.243, -0.066) (vanilla (-0.236, 0.24, -0.074)),
screen turned 4 deg from vanilla's hold, upper arm never nearer than 0.272 m to the lens (P2a). The P2b kneel
(frames 15-520) equals P1b. Remaining: right-arm IK misses of 2-3 cm in the ease-in and at P2a f156 / P2b f592 (out of
view); a 161 deg parent-local turn of the left wrist at P2a f159 (P2b f595) while the forearm swings out of view.

## 6. Not proven

1. ~~That a plugin-archive override of a first-person DynamicIdle clip is read~~: read (P1, 27 Nov).
2. ~~That the view follows the clip's Camera bone~~: rotation and translation both apply (P1b kneel stills; see
   P2-diagnosis.md section 4).
3. That a DynamicIdle plays a clip longer than the vanilla one: P1b's stills reach its standing part (about 18 s), so
   it plays past 5.5 s; the full length was not timed.
4. The P2 Pip-Boy mode in game: hold distance (0.235 m may read too close or too large), the raise and lower with eased
   ends, and P2b's 15-frame ease from standing into the kneeling start (the view moves about 0.7 m in 0.5 s).
5. Device travel off the wrist during the pickup (no keyable carrier: candidates L_AnimObject1-3, AnimObjectA-D,
   L_Arm, or a separate device object).
6. Fallout 4's clip events (`UIPipBoyAccessUp/Down` sounds, `pipboyClamp`, `BootUp`, `pipboyIdleRoot`) are listed in
   the probe report but not written; the vanilla `.afx` has no events.

## 7. Raise port 1: own records (5 Dec 2026, D-PIP-22 / D-PIP-25) [built, not run]

P2 ran in game on 27 Nov (PASS: clean raise, device face-on). `scripts/probes/stage_pipboy_raise1.py` moves it off the
vanilla override onto records of our own, for the DLL's existing arm keys (`ArmRaiseIdle`, `ArmLowerIdle`; no DLL
change). Private output: `D:\FO4SF-Owner-Tests\pipboy-raise1-20261205` (BUILD.md there has the game rows).

- **Records** `FO4SFPipboyArm.esm` (master Starfield.esm, add-only, one top group IDLE): `FO4SF_PipboyUp` 01000800,
  `FO4SF_PipboyIdle` 01000801, `FO4SF_PipboyDown` 01000802, each a copy of Starfield's IDLE 000C154F
  `idleexaminewatch` with only EDID and GNAM changed (DNAM `Human_1stPersonRoot.agx`, ENAM `DynamicIdle`, ANAM 8 zero
  bytes, FNAM 01, record flags 0, form version 581). `check_plugin` refuses anything else (an override, a CELL / WRLD /
  REFR, another group).
- **Clips** under our own folder `actors\human\_1stperson\animations\fo4sf\pipboy\` (never a vanilla path):
  `fo4sf_pipboyup` = P2a's sequence (pipboyUp 0-26 + pipboyIdle 1-118 + pipboyDown 0-20, 166 f; variant A's .af is
  byte-identical to P2a's) with the graph event `pipboyOpened` at frame 26; `fo4sf_pipboyidle` = pipboyIdle 0-1200;
  `fo4sf_pipboydown` = pipboyDown 0-20 with `pipboyClosed` at frame 11. Fallout 4's `SoundPlay.*` annotations are not
  written (Fallout 4's sound system; sound route F18).
- **Hold**: no first-person DynamicIdle of Starfield loops (the four that exist are one-shot; no .afx in
  `Starfield - Animations.ba2` carries a loop flag (22 flag names in use); the `NT_DYNAMIC_ANIMATION` node of `1stPerson_MeleeActions.agx` has no loop
  property). The screen's pause freezes the clip (PB-HOLD-1), so the raise clip carries Fallout 4's hold section long
  enough to be under the pause when the screen opens, and Fallout 4's own lower at its end in case no lower is sent.
- **Variant B** (Fallout 4's own hold distance, 0.50 m): from Starfield's shoulders the arm cannot reach it (device
  0.446 m, elbow locked straight, forearm 36 deg to the view axis: P1's sleeve, 143 frames). `PipboyMode.fo4_shoulders`
  (module doc, f) moves each shoulder onto Fallout 4's stretched shoulder by translating its clavicle (0.33 m):
  device 0.493 m, 8.8 deg off axis, forearm 76 deg to the view, elbow 155 deg (Fallout 4: 0.500 m, 9.9, 79, 147).
- **INI** (only the arm keys change): `ArmRaiseIdle=FO4SF_PipboyUp`, `ArmRaiseMs=900` (Fallout 4's `pipboyOpened`
  at 867 ms plus one frame, so the clip's own event, if the graph delivers it, opens the screen first),
  `ArmLowerIdle=FO4SF_PipboyDown`, `ArmLowerMs=400` (`pipboyClosed` at 367 ms plus one frame).
