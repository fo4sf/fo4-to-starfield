"""Candidate 2i, the Vault 111 exit build (D-PROC-43, 29 Nov 2026): one test class per fix.

Synthetic execution of the production Papyrus bodies with the translator of tests/test_exit_arrival.py (native calls
substituted). These are offline checks only: what the engine does with a save, a load or a move is a game-run question.

Fix 3 (D-V111-13): the vault save relock goes. Fallout 4 unlocks saving once when Vault 111 starts
(QF_MQ101_0001ED86.psc Fragment_Stage_1000_Item_00, `Game.SetInCharGen(False, False, False)`) and never locks it again in
the vault; our pod autosave already unlocks it, and nothing may lock it again afterwards.

Fix 4 (D-V111-11): the in-place pod reset goes. A death in Vault 111 is left to the engine's death reload, as in Fallout 4
(no player OnDying/OnDeath in MQ101/MQ102; QF_MQ101_0001ED86.psc:1779 kills the player and the engine reloads).
"""
import re
from types import SimpleNamespace
import unittest

from tests.test_exit_arrival import translated_functions
from tests.test_newgame import PSC, read


def _psc_with_events():
    psc = read(PSC)
    ev_timer = re.search(r"Event OnTimer\((.*?)\)\n(.*?)EndEvent", psc, re.S)
    ev_stage = re.search(r"Event OnStageSet\((.*?)\)\n(.*?)EndEvent", psc, re.S)
    assert ev_timer is not None and ev_stage is not None
    return (
        psc
        + f"\nFunction TimerEvent({ev_timer[1]})\n{ev_timer[2]}EndFunction\n"
        + f"\nFunction StageSetEvent({ev_stage[1]})\n{ev_stage[2]}EndFunction\n"
    )


class VaultSaveRelockRemovedTests(unittest.TestCase):
    """Fix 3: after the pod autosave (or the Pip-Boy pickup autosave) and after a load in the vault, saving stays allowed."""

    FUNCS = (
        "TriggerVaultPodRecoveryAutosave", "TriggerVaultPickupAutosave", "EnsureLoadHookRegistered",
        "ClearVaultSaveLock", "SetDeathReloadPlainBlackCover", "ApplyStage", "Actor.OnPlayerLoadGame",
        "TimerEvent", "StageSetEvent",
    )
    VARS = (
        "applied, pendingStage, pendingStageBy, looksSetStage20, exitUsedFallback, "
        "vaultPodAutosaved, vaultSavingRelocked, vaultRecoveryTriggered, vaultPodAutosaveSkips, pipboyPickupAutosaved, "
        "deathReloadPlainBlackActive, loadHookRegistered, dyingHookRegistered, h00SuspectsRead, "
        "returnSurfacePending, returnVaultAsked, returnSurfaceWaitTicks, returnSurfaceTries"
    )

    @classmethod
    def setUpClass(cls):
        wrapped = _psc_with_events()
        funcs = cls.FUNCS
        if "Function RelockVaultSaving(" in wrapped:     # the old build: still run it, so the checks below can fail
            funcs = funcs + ("RelockVaultSaving",)
        cls.compiled = compile(translated_functions(wrapped, funcs, cls.VARS), PSC, "exec")

    def setUp(self):
        self.logs, self.chargens, self.autosaves, self.timers, self.cancels = [], [], [], [], []
        self.stage = [10]
        player = SimpleNamespace(interior=True, loaded=True, dead=False)
        player.Is3DLoaded = lambda: player.loaded
        player.IsDead = lambda: player.dead
        player.IsInInterior = lambda: player.interior
        self.player = player
        ns = dict(
            GameModeGlobal=SimpleNamespace(GetValue=lambda: 1.0, SetValue=lambda *_: None),
            applied=0, pendingStage=-1, pendingStageBy="other", looksSetStage20=False, exitUsedFallback=False,
            vaultPodAutosaved=False, vaultSavingRelocked=False, vaultRecoveryTriggered=False, vaultPodAutosaveSkips=0,
            pipboyPickupAutosaved=False, deathReloadPlainBlackActive=False, loadHookRegistered=False,
            dyingHookRegistered=False, h00SuspectsRead=False, returnSurfacePending=False, returnVaultAsked=False,
            returnSurfaceWaitTicks=0, returnSurfaceTries=0, warfareFadeTicks=0, storyFadeTicks=0,
            modeBoxWaiting=False, modeBoxWaitSeconds=0, ticks=0, LogName="fo4sf_newgame",
            Debug=SimpleNamespace(OpenUserLog=lambda *_: None),
            Game=SimpleNamespace(
                GetPlayer=lambda: player,
                GetFormFromFile=lambda *_: None,
                SetInChargen=lambda a, b, c: self.chargens.append((bool(a), bool(b), bool(c))),
                RequestAutoSave=lambda: self.autosaves.append(self.stage[0]),
                ShowFirstPersonGeometry=lambda *_: None,
                FadeOutGame=lambda *_: None,
                SetCharGenHUDMode=lambda *_: None,
            ),
            RegisterForRemoteEvent=lambda *_: None,
            StandsInVault=lambda p: p.interior,
            StartTimer=lambda s, tid: self.timers.append((s, tid)),
            CancelTimer=lambda tid: self.cancels.append(tid),
            GetStage=lambda: self.stage[0],
            SetStage=lambda st: self.stage.__setitem__(0, st),
            SetObjectiveDisplayed=lambda *_: None,
            SetObjectiveCompleted=lambda *_: None,
            SetActive=lambda *_: None,
            CompleteQuest=lambda: None,
            StartLandingQuests=lambda: None,
            ReleaseStoryLandingFade=lambda: None,
            SyncPipboyOwnedWornState=lambda *_: False,
            Trace=lambda m: self.logs.append(str(m)),
        )
        exec(self.compiled, ns)
        self.ns = ns

    def locks(self):
        return [c for c in self.chargens if c[0]]

    def assert_saving_allowed(self):
        self.assertEqual(self.locks(), [], self.chargens)
        self.assertFalse(self.ns["vaultSavingRelocked"])
        self.assertFalse(any("save_locked" in m for m in self.logs), self.logs)

    def fire_started_timers(self):
        """Fire every timer the code asked for except the stage tick (1), plus id 6 as an older save's pending timer."""
        for tid in sorted({tid for _s, tid in self.timers if tid != 1} | {6}):
            self.ns["TimerEvent"](tid)

    def test_the_pod_autosave_does_not_relock_saving(self):
        self.stage[0] = 20
        self.ns["ApplyStage"](20, "Trigger")
        self.assertEqual(self.autosaves, [20])
        self.assertEqual(self.chargens, [(False, False, False)])
        self.assertNotIn(6, [tid for _s, tid in self.timers])
        self.fire_started_timers()
        self.assert_saving_allowed()

    def test_the_pipboy_pickup_autosave_does_not_relock_saving(self):
        self.stage[0] = 30
        self.ns["TriggerVaultPickupAutosave"](30)
        self.assertEqual(self.autosaves, [30])
        self.assertIn("vault_death_recovery=autosave stage=30 after=pipboy_pickup", self.logs)
        self.assertNotIn(6, [tid for _s, tid in self.timers])
        self.fire_started_timers()
        self.assert_saving_allowed()

    def test_a_load_in_the_vault_after_the_pod_autosave_leaves_saving_allowed_and_stage_40_still_clears(self):
        for st in (10, 20, 30):
            self.setUp()
            self.stage[0] = st
            self.ns["applied"] = st
            self.ns["vaultPodAutosaved"] = True
            self.ns["OnPlayerLoadGame"](self.player)
            self.assert_saving_allowed()
        # a save written by an older build while its relock was on: the exit still clears it (ClearVaultSaveLock kept)
        self.ns["vaultSavingRelocked"] = True
        self.stage[0] = 40
        self.ns["ApplyStage"](40, "Trigger")
        self.assertFalse(self.ns["vaultSavingRelocked"])
        self.assertEqual(self.chargens[-1], (False, False, False))

    def test_the_source_holds_no_relock(self):
        psc = read(PSC)
        self.assertFalse("RelockVaultSaving(" in psc, "RelockVaultSaving is still in the script")
        self.assertFalse("save_locked" in psc, "the save_locked log line is still in the script")
        self.assertIsNone(re.search(r"StartTimer\([^,()]*,\s*6\s*\)", psc))
        # the saving lock that went: SetInChargen(true, false, false); the pod's own lock before stage 20 stays
        self.assertEqual(re.findall(r"SetInChargen\(true, false, false\)", psc), [])


class PodResetRemovedTests(unittest.TestCase):
    """Fix 4 (D-V111-11): a death in Vault 111 is never reset in place; it is left to the engine's death reload.

    Fallout 4 read first: MQ101 and MQ102 (Base.zip, every MQ10* script) hold no OnDying/OnDeath handler for the player,
    and QF_MQ101_0001ED86.psc:1779 (Fragment_Stage_5000_Item_00) simply kills the player: the engine's own death and
    reload handle it. Our old handler restored health, moved the player back to the pod and re-armed the pod autosave.
    """

    VARS = (
        "vaultRecoveryTriggered, vaultPodAutosaved, vaultPodAutosaveSkips, deathReloadPlainBlackActive, "
        "podHoldLayer, podFellBack, podExitDone"
    )

    @classmethod
    def setUpClass(cls):
        cls.compiled = compile(
            translated_functions(read(PSC), ("Actor.OnDying", "SetDeathReloadPlainBlackCover"), cls.VARS), PSC, "exec"
        )

    def make(self, *, stage, autosaved, interior=True):
        rec = SimpleNamespace(logs=[], restores=[], sets=[], moves=[], angles=[], timers=[], autosaves=[], released=[],
                              covers=[])
        player = SimpleNamespace(interior=interior)
        player.IsInInterior = lambda: player.interior
        player.RestoreValue = lambda av, v: rec.restores.append((av, v))
        player.SetPosition = lambda x, y, z: rec.sets.append((x, y, z))
        player.MoveTo = lambda *a: rec.moves.append(a)
        player.SetAngle = lambda *a: rec.angles.append(a)
        health_av, pod_anchor = object(), object()

        def get_form(fid, plugin):
            if (fid, plugin) == (0x0002D4, "Starfield.esm"):
                return health_av
            if (fid, plugin) == (0x805, "FO4Port.esm"):
                return pod_anchor
            return None

        ns = dict(
            vaultRecoveryTriggered=False, vaultPodAutosaved=autosaved, vaultPodAutosaveSkips=0,
            deathReloadPlainBlackActive=False, podHoldLayer=object(), podFellBack=False, podExitDone=True,
            GameModeGlobal=SimpleNamespace(GetValue=lambda: 1.0),
            Game=SimpleNamespace(GetPlayer=lambda: player, GetFormFromFile=get_form,
                                 RequestAutoSave=lambda: rec.autosaves.append(stage)),
            GetStage=lambda: stage,
            StandsInVault=lambda p: p.interior,
            ReleasePodHold=lambda: rec.released.append(True),
            SetLoadingBlackCover=lambda on, why: rec.covers.append((bool(on), why)),
            StartTimer=lambda s, tid: rec.timers.append((s, tid)),
            Trace=lambda m: rec.logs.append(str(m)),
            # the old handler's pod geometry (only read by the in-place reset)
            PodEntryX=lambda: -62.5, PodEntryY=lambda: 0.8, PodSafeX=lambda: -62.5, PodSafeY=lambda: 0.8,
            PodSeatPosX=lambda: -62.5, PodSeatPosY=lambda: 1.5, PodAnimReady=lambda: True,
            PodHeading=90.0, PodSeatHeadingDeg=90.0, PodSafeHeading=270.0, PodExitMode="safe_spawn",
            PodZ=-1.0, PodLift=0.3, AnchorX=-60.0, AnchorY=0.0, AnchorZ=-1.0, VaultAnchorId=0x805,
            VaultPlugin="FO4Port.esm",
        )
        exec(self.compiled, ns)
        return ns, player, rec

    def assert_left_to_the_engine(self, ns, rec, stage):
        self.assertEqual(rec.restores, [], "health was restored in place")
        self.assertEqual(rec.sets, [], "the player was set back to the pod")
        self.assertEqual(rec.moves, [], "the player was moved back to the pod")
        self.assertEqual(rec.angles, [])
        self.assertNotIn(7, [tid for _s, tid in rec.timers], "the pod autosave retry was re-armed by the death")
        self.assertEqual(rec.autosaves, [])
        self.assertFalse(any("pod_reset" in m for m in rec.logs), rec.logs)
        self.assertTrue(ns["deathReloadPlainBlackActive"], "the death reload must get the plain-black cover")
        self.assertIn("death_reload plain_black_cover=True", rec.logs)
        self.assertEqual(rec.released, [True], "the pod input hold is still released on a death")

    def test_a_death_in_the_vault_before_the_pod_autosave_is_not_reset_in_place(self):
        for stage in (10, 20, 30):
            ns, player, rec = self.make(stage=stage, autosaved=False)
            ns["OnDying"](player, None)
            self.assert_left_to_the_engine(ns, rec, stage)
            self.assertIn(f"vault_death_recovery=engine_reload stage={stage} autosaved=false", rec.logs)
        # after the pod autosave the handler is as before: cover + the autosave line
        ns, player, rec = self.make(stage=20, autosaved=True)
        ns["OnDying"](player, None)
        self.assert_left_to_the_engine(ns, rec, 20)
        self.assertIn("vault_death_recovery=autosave stage=20", rec.logs)

    def test_a_death_outside_the_vault_cell_before_the_autosave_is_not_moved_to_the_pod(self):
        ns, player, rec = self.make(stage=30, autosaved=False, interior=False)
        ns["OnDying"](player, None)
        self.assert_left_to_the_engine(ns, rec, 30)
        # a second OnDying for the same death does nothing more
        ns["OnDying"](player, None)
        self.assertEqual(rec.restores, [])
        self.assertEqual(rec.logs.count("vault_death_recovery=engine_reload stage=30 autosaved=false"), 1)

    def test_the_source_holds_no_pod_reset(self):
        psc = read(PSC)
        body = re.search(r"Event Actor\.OnDying\((.*?)\)\n(.*?)EndEvent", psc, re.S)
        self.assertIsNotNone(body)
        self.assertFalse("pod_reset" in psc, "the pod_reset log line is still in the script")
        for call in ("RestoreValue(", "SetPosition(", "MoveTo(", "SetAngle(", "StartTimer("):
            self.assertNotIn(call, body[2], call + " is still in Actor.OnDying")


if __name__ == "__main__":
    unittest.main()
