"""Candidate 2i, the Vault 111 exit build (D-PROC-43, 29 Nov 2026): one test class per fix.

Synthetic execution of the production Papyrus bodies with the translator of tests/test_exit_arrival.py (native calls
substituted). These are offline checks only: what the engine does with a save, a load or a move is a game-run question.

Fix 3 (D-V111-13): the vault save relock goes. Fallout 4 unlocks saving once when Vault 111 starts
(QF_MQ101_0001ED86.psc Fragment_Stage_1000_Item_00, `Game.SetInCharGen(False, False, False)`) and never locks it again in
the vault; our pod autosave already unlocks it, and nothing may lock it again afterwards.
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


if __name__ == "__main__":
    unittest.main()
