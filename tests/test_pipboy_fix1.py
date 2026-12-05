"""FO4SFPipboyMenu fix build 1 (pipboy-fix-1, 5 Dec 2026; D-RULE-04: five fixes), offline checks, one class per fix.

F1 the INV unequip result comes from the worn state read back after the call, not from UnequipObject's returned byte;
F2 the item card and the sort button use Fallout 4's own keys ($wt, $val; DataObj.SortMode carries Fallout 4's mode);
F3 DATA lists a quest only when one of its objectives is displayed or completed (no running-flag gate);
F4 the paper doll's underwear slot (0) carries the worn apparel's resistances, refilled on every fill;
F5 the plugin's built-in defaults and the shipped INI follow D-PIP-23 (six switches on, BootOnFirstOpen off).

Source-level checks of main.cpp and the INI, as the other Pip-Boy tests do (the native build and the game run are the
PC's), plus one host compile of main.cpp's pure block (the decisions that read nothing from the engine) when the PC's
MSVC environment script is present. Every class fails on the unchanged 7b417a65 source (FL-13)."""
import pathlib
import re
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "sfse" / "FO4SFPipboyMenu"
MSVC_ENV_PS1 = pathlib.Path(r"D:\Modding\tools\msvc_env.ps1")
PURE_BEGIN = "// pipboy-fix-1 pure block: begin"
PURE_END = "// pipboy-fix-1 pure block: end"

# D-PIP-23 (owner, 5 Dec 2026): the six Fallout 4 Pip-Boy switches on, the boot screen off
D_PIP_23 = {"CodeObjSound": 1, "PopulateInCall": 1, "StatActions": 1, "InvDataAnswers": 1, "SuppressDataMenu": 1,
            "TabOpensPipboy": 1, "BootOnFirstOpen": 0}


def _src() -> str:
    return (PLUGIN / "src" / "main.cpp").read_text(encoding="utf-8")


def _body(src: str, start: str, end: str) -> str:
    """The text from the first `start` to the first `end` after it."""
    i = src.index(start)
    return src[i:src.index(end, i)]


class F1UnequipReadbackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.src = _src()
        self.toggle = _body(self.src, "void ToggleEquipInvItemMainThread(", "constexpr bool IsDroppableItemFormType(")

    def test_returned_byte_is_not_the_unequip_result(self) -> None:
        # 7b417a65 wrote UnequipObject's byte straight into ok (run A: ok=0 while the suit came off)
        self.assertNotIn("ok = reinterpret_cast<UnequipObjectCall_t>", self.toggle)
        self.assertIn("ret = reinterpret_cast<UnequipObjectCall_t>", self.toggle)
        self.assertIn("const bool         ok = unequip ? UnequipOkFromReadback(target.equipState, wornAfter) : ret;",
                      self.toggle)

    def test_snapshot_rebuilt_then_read_back_then_logged(self) -> None:
        call = self.toggle.index("ret = reinterpret_cast<UnequipObjectCall_t>")
        collect = self.toggle.index("CollectShellVitalsMainThread(s_savedPage.load());")
        read = self.toggle.index("InvWornStateOf(target.formId)")
        log = self.toggle.index("step=inv_equip node={} form={:08X} action={} ret={} worn_before={} worn_after={} ok={}")
        self.assertLess(call, collect)
        self.assertLess(collect, read)
        self.assertLess(read, log)

    def test_worn_state_found_by_form_id_or_minus_one(self) -> None:
        fn = _body(self.src, "std::int32_t InvWornStateOf(std::uint32_t a_formId)", "void ToggleEquipInvItemMainThread(")
        self.assertIn("std::scoped_lock lock(g_invDataLock);", fn)
        self.assertIn("if (it.formId == a_formId) {", fn)
        self.assertIn("return it.equipState != 0 ? 1 : 0;", fn)
        self.assertIn("return -1;", fn)


class F2CardAndSortKeyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.src = _src()

    def test_card_pushes_fallout4_lower_case_keys(self) -> None:
        self.assertIn('inline constexpr const char* kCardKeyWeight = "$wt";', self.src)
        self.assertIn('inline constexpr const char* kCardKeyValue = "$val";', self.src)
        self.assertIn("pushCard(kCardKeyWeight, chosen.weight, 1u);", self.src)
        self.assertIn("pushCard(kCardKeyValue, static_cast<double>(chosen.value), 0u);", self.src)
        # Starfield's table has no upper-case $WT / $VAL (run A showed them raw) and no lower-case $rof
        for raw in ('"$WT"', '"$VAL"', '"$rof"'):
            self.assertNotIn(raw, self.src, raw)

    def test_sort_mode_published_as_fallout4_mode(self) -> None:
        sets = re.findall(r'SetMember\("SortMode", RE::Scaleform::GFx::Value\(([^;]*)\)\);', self.src)
        self.assertEqual(len(sets), 2, sets)
        for arg in sets:
            self.assertTrue(arg.startswith("Fo4SortModeOf(g_invSortMode.load(std::memory_order_relaxed))"), arg)

    def test_sort_cycle_is_fallout4_order(self) -> None:
        sort = _body(self.src, 'if (_name == "SortItemList") {', 'if (_name == "SetQuickkey") {')
        self.assertNotIn("% 4u", sort)
        self.assertIn("nextSort = NextInvSortMode(g_invSortMode.load(std::memory_order_relaxed));", sort)
        self.assertIn('REX::INFO("step=inv_sort mode={} fo4_mode={}", nextSort, Fo4SortModeOf(nextSort));', sort)


class F3QuestListTests(unittest.TestCase):
    def setUp(self) -> None:
        self.quest = _body(_src(), "const auto processCachedQuest = [&](const CachedQuestForm& a_cached) {",
                           "for (const auto& cached : g_cachedQuestForms) {")

    def test_no_running_or_completed_gate(self) -> None:
        # 7b417a65 kept a running quest with no shown objective (run A: 31 rows, 2 shown objectives)
        self.assertNotIn("if (!running && !completed && objs.empty()) {", self.quest)
        self.assertIn("if (objs.empty()) {\n\t\t\t\treturn;\n\t\t\t}", self.quest)

    def test_objectives_counted_by_the_fallout4_rule(self) -> None:
        self.assertIn("Peek(objPtr + kObjectiveStateAt, st) &&\n\t\t\t\t\t\tObjectiveShownInData(st)) {", self.quest)

    def test_name_filter_gone(self) -> None:
        for name in ('"_Probe"', '"_Bootstrap"', '"Keeper"', '"COMPreston"', '"_Travel"', '"_CoreCandidate"'):
            self.assertNotIn(name, self.quest, name)

    def test_gate_comes_before_any_list_work(self) -> None:
        gate = self.quest.index("if (objs.empty()) {")
        self.assertLess(gate, self.quest.index("activeQuestMarkers.push_back("))
        self.assertLess(gate, self.quest.index("a_out.quests.push_back(std::move(qe));"))


class F4PaperDollTests(unittest.TestCase):
    def setUp(self) -> None:
        self.src = _src()
        self.fill = _body(self.src, "void FillPipboyDataObj(", "bool ReadPath(")

    def test_slot_resists_refilled_on_every_fill(self) -> None:
        # 7b417a65 built 9 empty arrays inside the structural block only (skipped on partial refreshes)
        structural = _body(self.fill, "if (needStructuralLists) {", "g_staticListsInitMovie.store(movie);")
        self.assertNotIn('"SlotResists"', structural)
        self.assertEqual(self.fill.count('GetMember("SlotResists", &slotResists)'), 1)
        self.assertGreater(self.fill.index('GetMember("SlotResists", &slotResists)'),
                           self.fill.index("g_staticListsInitMovie.store(movie);"))

    def test_underwear_slot_carries_the_three_damage_types(self) -> None:
        block = _body(self.fill, 'GetMember("SlotResists", &slotResists)', "// ActiveEffects")
        self.assertIn("const std::array<double, 3> dollValues{ snap.damageResist, snap.energyResist, snap.radResist };",
                      block)
        self.assertIn("for (std::size_t s = 0; s < kDollSlotCount && stageOk; ++s) {", block)
        self.assertIn("if (DollSlotHoldsWornApparel(s)) {", block)
        self.assertIn('entry.SetMember("type", RE::Scaleform::GFx::Value(kDollDamageTypes[d]));', block)
        self.assertIn('entry.SetMember("value", RE::Scaleform::GFx::Value(dollValues[d]));', block)
        self.assertIn("(void)ReplaceAs3ArrayFromStaged(slotResists, staged);", block)

    def test_selected_item_doll_flags_use_the_same_slot(self) -> None:
        self.assertIn("RE::Scaleform::GFx::Value b(chosen.formType == 0x22 && DollSlotHoldsWornApparel(si));", self.src)
        self.assertIn("for (std::size_t si = 0; si < kDollSlotCount; ++si) {", self.src)


class F5DefaultTests(unittest.TestCase):
    def setUp(self) -> None:
        self.src = _src()
        self.ini = (PLUGIN / "FO4SFPipboyMenu.ini").read_text(encoding="utf-8")

    def test_built_in_defaults_follow_d_pip_23(self) -> None:
        for key, want in D_PIP_23.items():
            found = re.findall(r'ReadNumber\(ini, L"' + key + r'", (\d+)\)', self.src)
            self.assertEqual(found, [str(want)], key)

    def test_shipped_ini_follows_d_pip_23(self) -> None:
        section = self.ini.split("\n[Kit]")[0]   # the [FO4SFPipboyMenu] section (comments name [Kit] earlier)
        for key, want in D_PIP_23.items():
            found = re.findall(r"^" + key + r"=(\S*)\s*$", section, re.M)
            self.assertEqual(found, [str(want)], key)


class PureBlockHostTests(unittest.TestCase):
    """Compiles main.cpp's pure block alone with the host compiler and checks its decisions (static_assert, so a
    wrong decision fails the compile). The block must exist on every source; only the compile needs the PC's MSVC."""

    CASES = r"""
// F1: run A, 4-5 Dec: UnequipObject returned 0 while the suit came off (worn 1 -> 0): that is a success
static_assert(fix1::UnequipOkFromReadback(1u, 0));
// the byte said 1 but the row is still worn: not a success (check-q10-A-spec-pb-01.md section 2)
static_assert(!fix1::UnequipOkFromReadback(1u, 1));
static_assert(!fix1::UnequipOkFromReadback(1u, -1));   // the row was not found again
static_assert(!fix1::UnequipOkFromReadback(0u, 0));    // nothing was worn
// F2: Fallout 4's own keys, exact case
static_assert(std::string_view(fix1::kCardKeyWeight) == "$wt");
static_assert(std::string_view(fix1::kCardKeyValue) == "$val");
// F2: name, value, weight -> Fallout 4's $SORT (0), $SORT_VAL (5), $SORT_WT (6); the retired equip sort (1) -> 0
static_assert(fix1::Fo4SortModeOf(0u) == 0u && fix1::Fo4SortModeOf(3u) == 5u && fix1::Fo4SortModeOf(2u) == 6u);
static_assert(fix1::Fo4SortModeOf(1u) == 0u && fix1::NextInvSortMode(1u) == 0u);
constexpr bool CycleIsFallout4Order()
{
    // Fallout 4 steps mode + 1 and skips modes outside the tab's set; its Aid/Misc/Junk/Mods/Ammo set is 0, 5, 6
    std::uint32_t m = 0u;
    const std::uint32_t want[] = { 5u, 6u, 0u, 5u };
    for (std::uint32_t w : want) {
        m = fix1::NextInvSortMode(m);
        if (fix1::Fo4SortModeOf(m) != w || ((0x61u >> fix1::Fo4SortModeOf(m)) & 1u) == 0u) {
            return false;
        }
    }
    return true;
}
static_assert(CycleIsFallout4Order());
// F3: displayed (1) and completed (3) objectives count; dormant (0) and failed (2) do not
static_assert(!fix1::ObjectiveShownInData(0) && fix1::ObjectiveShownInData(1) && !fix1::ObjectiveShownInData(2) &&
              fix1::ObjectiveShownInData(3) && !fix1::ObjectiveShownInData(4));
constexpr int ListedOfRunAShape()
{
    // run A's DATA tab: 31 rows, 2 shown objectives between them (two quests with one shown objective each, the
    // others with none or with objectives never shown); a completed quest with a completed objective is listed too
    constexpr std::uint8_t kNone[] = { 0 };
    int listed = 0;
    for (int q = 0; q < 31; ++q) {
        const std::uint8_t one[] = { 1 };
        const std::uint8_t five[] = { 0, 0, 0, 0, 0 };
        const std::uint8_t* states = q < 2 ? one : (q == 2 ? five : kNone);
        const int count = q < 2 ? 1 : (q == 2 ? 5 : 0);
        bool any = false;
        for (int i = 0; i < count; ++i) {
            any = any || fix1::ObjectiveShownInData(states[i]);
        }
        listed += any ? 1 : 0;
    }
    return listed;
}
static_assert(ListedOfRunAShape() == 2);
// F4: 9 slots, the underwear slot 0 holds the worn apparel, the doll's damage types 1, 4, 6
static_assert(fix1::kDollSlotCount == 9u && fix1::kDollUnderwearSlot == 0u);
static_assert(fix1::DollSlotHoldsWornApparel(0) && !fix1::DollSlotHoldsWornApparel(1) && !fix1::DollSlotHoldsWornApparel(5) &&
              !fix1::DollSlotHoldsWornApparel(8));
static_assert(fix1::kDollDamageTypes[0] == 1u && fix1::kDollDamageTypes[1] == 4u && fix1::kDollDamageTypes[2] == 6u);
int main() { std::puts("pipboy-fix-1 pure block: PASS"); return 0; }
"""

    def test_pure_block_present_and_engine_free(self) -> None:
        src = _src()
        self.assertEqual(src.count(PURE_BEGIN), 1)
        self.assertEqual(src.count(PURE_END), 1)
        block = src[src.index(PURE_BEGIN):src.index(PURE_END)]
        for engine in ("RE::", "REX::", "Peek(", "g_base", "Scaleform"):
            self.assertNotIn(engine, block, engine)

    def test_pure_block_compiles_and_decides_as_fallout4(self) -> None:
        src = _src()
        self.assertIn(PURE_BEGIN, src)
        self.assertIn(PURE_END, src)
        if not MSVC_ENV_PS1.is_file():
            self.skipTest(f"{MSVC_ENV_PS1} not present (the PC's MSVC environment)")
        block = src[src.index(PURE_BEGIN):src.index(PURE_END)]
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            cpp = root / "fix1_pure.cpp"
            cpp.write_text("#include <array>\n#include <cstddef>\n#include <cstdint>\n#include <cstdio>\n"
                           "#include <string_view>\nnamespace fix1 {\n" + block + "\n}\n" + self.CASES, encoding="utf-8")
            exe = root / "fix1_pure.exe"
            ps1 = root / "run.ps1"
            ps1.write_text(f'. "{MSVC_ENV_PS1}"\n'
                           f'& cl.exe /nologo /std:c++20 /EHsc /W4 /WX "{cpp}" /Fe:"{exe}"\n'
                           'if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\n'
                           f'& "{exe}"\nexit $LASTEXITCODE\n', encoding="utf-8")
            r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1)],
                               cwd=str(root), capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + "\n" + r.stderr)
            self.assertIn("pipboy-fix-1 pure block: PASS", r.stdout)


if __name__ == "__main__":
    unittest.main()
