"""D-LIFT-18 exit-target probe (29 Nov): the Vault 111 lift ride moves the player to FO4TerrainCore.esm 0x0A773F.

Synthetic execution of the production Surface / FinishSurface / fallback bodies (the translator of
tests/test_exit_arrival.py, native calls substituted). It is not an engine model: whether MoveTo to 0x0A773F leaves the
vault after a locked load is the PC test this build exists for. What these tests hold:
  - the ride's own move (the paired lift's transfer) and its "moving again" retry target 0x0A773F;
  - every other caller of Surface (lift refused: fallback_move; the offered way up after three failures: by=move; a
    direct call) and every fallback leg (0x000800, the fast travels) keep ExitAnchorId 0x0A775B;
  - a probe marker that does not resolve leaves the ride on ExitAnchorId;
  - one added log line names the probe target, on the ride only.
"""
import unittest

import tests.test_exit_arrival as exit_arrival          # the module, so its test classes are not collected here again
from tests.test_newgame import PSC, read

PROBE_ID = 0x0A773F
PROBE_LINE = "surface probe_target rule=D-LIFT-18 target=FO4TerrainCore.esm:0A773F ref="


class ExitTargetProbeTests(unittest.TestCase):
    EXIT_FUNCTIONS = exit_arrival.ExitRetryAndFallbackExecutionTests.EXIT_FUNCTIONS
    EXIT_VARS = exit_arrival.ExitRetryAndFallbackExecutionTests.EXIT_VARS

    def setUp(self):
        exit_arrival.ExitRetryAndFallbackExecutionTests.setUp(self)
        # the installed record: XMarker, persistent, FO4Core_Commonwealth's persistent cell, raw (267.923, 888.810, 16.431)
        self.probe_anchor = exit_arrival.Reference(self.surface_world, (267.923, 888.810286, 16.43064), form_id=0x030A773F)
        self.probe_anchor.interior = False
        self.probe_anchor.cell = self.exit_anchor.cell
        self.probe_resolves = True
        base_get_form = self.ns["Game"].GetFormFromFile

        def get_form(fid, plg):
            if plg == "FO4TerrainCore.esm" and fid == PROBE_ID:
                return self.probe_anchor if self.probe_resolves else None
            return base_get_form(fid, plg)

        self.ns["Game"].GetFormFromFile = get_form

    def probe_lines(self):
        return [t for t in self.traces if t.startswith("surface probe_target ")]

    def ride_to_the_transfer(self):
        """The prompt's Continue, the lift's Play01 and its Done at the top: the next tick transfers (calls Surface)."""
        self.ns["InVault"](self.player, 30)
        self.assertTrue(self.ns["liftPairActive"])
        self.now += 10.0
        self.player.pos = (-77.742, -3.958, 19.88)
        self.ns["OnAnimationEvent"](self.lift, "Done")
        self.ns["CheckPairedLiftRide"](self.player)
        self.assertTrue(any(t.startswith("lift_pair transfer dir=up ") for t in self.traces), self.traces)

    def test_the_ride_moves_to_the_probe_marker_and_lands_on_the_merged_arrival(self):
        self.ride_to_the_transfer()
        self.assertEqual([c[0] for c in self.player.moveto_calls], [self.probe_anchor])
        self.assertEqual(self.probe_anchor.enables, [False])
        self.assertEqual(self.exit_anchor.enables, [])
        self.assertEqual(len(self.probe_lines()), 1)
        self.assertTrue(self.probe_lines()[0].startswith(PROBE_LINE), self.probe_lines())
        self.assertIn(" replaces=", self.probe_lines()[0])
        # the unchanged lines now carry the probe marker's own raw spot, outside the merged footprint
        self.assertTrue(any(t.startswith("surface moveto_target source=fo4_0009f272_div70 pos=267.923 888.810286 16.43064 ")
                            and t.endswith("inside_footprint=False") for t in self.traces), self.traces)
        self.assertTrue(any(t.startswith("place move=surface target=267.923 888.810286 16.43064 frame=raw inside_footprint=False")
                            for t in self.traces), self.traces)
        self.assertFalse(self.player.interior)
        self.assertEqual(self.player.pos, (267.923, 888.810286, 16.43064))
        self.assertEqual(self.ns["surfaceMoves"], 1)
        # the next tick: the existing set-position rescue to the merged arrival, then stage 40 (core cell judged
        # against ExitAnchorId's plugin index, as before)
        self.now += 1.0
        self.ns["CheckPairedLiftRide"](self.player)
        self.assertEqual(self.player.moves[-1], (-1200.0, -2700.0, 100.0))
        self.assertEqual(self.stages, [40])
        self.assertEqual(self.ns["exitFailures"], 0)
        self.assertEqual(self.fast_travels, [])
        self.assertEqual(self.core_anchor.enables, [])

    def test_the_rides_moving_again_retry_targets_the_probe_marker_and_the_fallback_legs_keep_the_old_target(self):
        self.player.take_move = False                      # a locked load: no MoveTo leaves the vault
        self.ride_to_the_transfer()
        self.assertEqual([c[0] for c in self.player.moveto_calls], [self.probe_anchor])
        self.assertTrue(self.player.interior)
        self.now += 11.0
        self.ns["CheckPairedLiftRide"](self.player)
        self.assertIn("surface still inside 10.0 s after the moveto: moving again", self.traces)
        self.assertEqual([c[0] for c in self.player.moveto_calls], [self.probe_anchor, self.probe_anchor])
        self.assertEqual(self.ns["surfaceMoves"], 2)
        self.assertEqual(len(self.probe_lines()), 2)
        self.assertEqual(self.exit_anchor.enables, [])
        # third look: the fallback legs, exactly as before: 0x000800, fast travel to 0x0008F2, fast travel to 0x0A775B
        self.now += 11.0
        self.ns["CheckPairedLiftRide"](self.player)
        self.assertEqual([c[0] for c in self.player.moveto_calls],
                         [self.probe_anchor, self.probe_anchor, self.core_anchor, self.land_marker, self.exit_anchor])
        self.assertEqual(self.core_anchor.enables, [False])
        self.assertEqual(self.fast_travels, [self.land_marker, self.exit_anchor])
        self.assertEqual(self.exit_anchor.enable_fast_travel_calls, [True])
        self.assertEqual(self.probe_anchor.enable_fast_travel_calls, [])
        self.assertEqual(len(self.probe_lines()), 2)
        self.assertIn("exit retry n=1 reason=lift_surface_missed stage=30", self.traces)
        self.assertFalse(self.ns["liftPairTransferPending"])
        self.assertFalse(self.ns["liftPairTransferred"])

    def test_a_probe_marker_that_does_not_resolve_leaves_the_ride_on_the_exit_anchor(self):
        self.probe_resolves = False
        self.ride_to_the_transfer()
        self.assertEqual([c[0] for c in self.player.moveto_calls], [self.exit_anchor])
        self.assertEqual(self.exit_anchor.enables, [False])
        self.assertEqual(self.probe_lines(), [PROBE_LINE + "None replaces=" + str(self.exit_anchor)])
        self.now += 1.0
        self.ns["CheckPairedLiftRide"](self.player)
        self.assertEqual(self.stages, [40])

    def test_every_other_caller_of_surface_keeps_the_exit_anchor(self):
        # a direct call (no ride in progress)
        self.ns["Surface"](self.player)
        self.assertEqual([c[0] for c in self.player.moveto_calls], [self.exit_anchor])
        self.assertEqual(self.probe_lines(), [])
        self.assertEqual(self.probe_anchor.enables, [])
        # the lift refuses Play01: lift_pair fallback_move
        self.setUp()
        self.lift.accepted = False
        self.ns["InVault"](self.player, 30)
        self.assertIn("lift_pair fallback_move dir=up reason=play_refused", self.traces)
        self.assertEqual([c[0] for c in self.player.moveto_calls], [self.exit_anchor])
        self.assertEqual(self.probe_lines(), [])
        self.now += 1.0
        self.ns["FinishSurface"](self.player)
        self.assertEqual(self.stage, 40)
        # the way up offered after three failures: exit fallback by=move
        self.setUp()
        self.ns["exitFailures"] = 3
        self.fallback_button = 0
        self.ns["InVault"](self.player, 30)
        self.assertIn("exit fallback by=move", self.traces)
        self.assertEqual([c[0] for c in self.player.moveto_calls], [self.exit_anchor])
        self.assertEqual(self.probe_lines(), [])
        self.assertEqual(self.probe_anchor.enables, [])

    def test_the_source_changes_only_the_rides_target(self):
        psc = read(PSC)
        surface = psc[psc.index("Function Surface(Actor player)"):psc.index("Function FinishSurface")]
        rest = psc.replace(surface, "")
        code = "\n".join(line.split(";")[0] for line in psc.splitlines())
        self.assertEqual(code.count("0x0A773F"), 1)
        self.assertEqual(code.count("0A773F"), 2)                       # the lookup and the one log line
        self.assertNotIn("0A773F", rest)
        self.assertIn("    if liftPairTransferPending || liftPairTransferred\n", surface)
        self.assertIn("ObjectReference probeAnchor = Game.GetFormFromFile(0x0A773F, CorePlugin) as ObjectReference", surface)
        self.assertEqual(surface.count("Trace("), 4)                    # the three it had and the probe line
        self.assertEqual(psc.count("probe_target"), 1)
        self.assertLess(surface.index("Game.GetFormFromFile(ExitAnchorId, CorePlugin)"), surface.index("0x0A773F"))
        self.assertLess(surface.index("anchor = probeAnchor"), surface.index("if anchor == None"))
        # the old target stays where it was: the eight lookups of ExitAnchorId, the fallback legs' among them
        self.assertEqual(psc.count("Game.GetFormFromFile(ExitAnchorId, CorePlugin) as ObjectReference"), 8)
        finish = psc[psc.index("Function FinishSurface"):psc.index("Function CheckLanding")]
        self.assertIn("ObjectReference fbAnchor = Game.GetFormFromFile(ExitAnchorId, CorePlugin) as ObjectReference\n"
                      "                TrySurfaceExteriorFallbacks(player, fbAnchor)", finish)
        self.assertIn("int Property ExitAnchorId Auto Const Mandatory", psc)


if __name__ == "__main__":
    unittest.main()
