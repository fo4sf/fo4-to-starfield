"""scripts/guard.py's engine-internals leak check (D-PIP-34): each kind of leak is refused, the normal modding
forms (Address Library ids, struct offsets, log placeholders) pass, reviewed lines pass only where reviewed, and
the cleaned tree passes. Every address below is made up."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import guard  # noqa: E402

DOC = "docs/example.md"


def kinds(line, rel=DOC, values=frozenset()):
    return [p.rsplit("(", 1)[1].rstrip(")") for p in guard.leak_problems(rel, [line], values)]


class LeakKindsTests(unittest.TestCase):
    def assertCaught(self, line, kind, rel=DOC):
        self.assertEqual(kinds(line, rel), [kind], line)

    def test_each_kind_is_caught(self):
        self.assertCaught("crashed at `Starfield.exe+0xABCDE0` twice", "exe-offset")
        self.assertCaught("the editor died at CreationKit.exe + 0x1234", "exe-offset")
        self.assertCaught("layout crashed in game (SF+0xABCDE)", "exe-offset")
        self.assertCaught("UI::RegisterMenu (REL::ID 1, RVA `0x1234567`)", "rva-hex")
        self.assertCaught("the function (rva 0xABCDE0, 0x1F6 bytes)", "rva-hex")
        self.assertCaught("| `0x1234567` (RVA) |", "rva-hex")
        self.assertCaught("constexpr std::uint32_t kSomeRva = 0x1234567;", "rva-constant", "sfse/X/src/main.cpp")
        self.assertCaught("the file's vtable at 0x4ABCDE0 has RTTI", "vtable-hex")
        self.assertCaught("image base 0x7FF612340000 in this dump", "image-base-hex")
        self.assertCaught("jumps to 0x141234567 first", "absolute-address")
        self.assertCaught("REL::Offset hook{ 0x10 };", "rel-offset", "sfse/X/src/main.cpp")
        self.assertCaught("calls FUN_14abcdef0 with the actor", "pseudo-code")
        self.assertCaught("undefined8 local_res8;", "pseudo-code")
        self.assertCaught("reads it (vmovss xmm0, [r8+0x48])", "instruction-quote")
        self.assertCaught("then `cmp byte ptr [r15+2Eh],0CFh` with r15 = 0", "instruction-quote")
        self.assertCaught("(`movzx eax, byte ptr [r8+9]`, r8 = 0)", "instruction-quote")
        self.assertCaught("query the sf_decomp server", "decomp-tooling")
        self.assertCaught("results cached in decomp-cache/sf", "decomp-tooling")
        self.assertCaught("the ghidra_projects folder", "decomp-tooling")
        self.assertCaught("checked in the decompiled AS3: the shell", "decompiled-claim")
        self.assertCaught("as shown in the disassembly listing", "decompiled-claim")

    def test_the_reverse_engineering_words_need_a_reviewed_file(self):
        word = "reverse-engineering word; reword or add the file to LEAK_WORD_FILES after review"
        for line in ("a Ghidra read of the menu", "the owner PC's disassembly reading", "decompile the movie first",
                     "opened it in IDA"):
            self.assertEqual(kinds(line), [word], line)
        eula = "docs/research/framework/launcher-sources/eula.md"
        self.assertIn(eula, guard.LEAK_WORD_FILES)
        self.assertEqual(kinds("> reverse engineer, decompile or disassemble the Software", eula), [])
        # a reviewed prose file still refuses the hard kinds
        self.assertEqual(kinds("checked in the decompiled AS3", eula), ["decompiled-claim"])

    def test_normal_modding_forms_pass(self):
        for line in ("constexpr std::uint32_t kActorPlayIdleId = 102136;   // Actor.PlayIdle helper",
                     "const auto addr = REL::ID(130618).address();",
                     "step=ready stage=a locator=<rva>",
                     "step=starmap_block_install menu=<menu> found=1 slot=0 orig_rva=0x1AB2",
                     "TESDataHandler::formArrays at +0x70, 0x18 each",
                     "the float at **+0x48**; the object is 0x50 bytes",
                     "// lea r64, [rip+disp32]: REX.W (0x48-0x4F), 0x8D",
                     "Starfield.esm form 0x0003F5A1 and EditorID JemisonPlanetData",
                     "ACCESS_VIOLATION at `Starfield.exe` crash site T1",
                     "BA2 magic 0xBAADF00D and NTSTATUS 0xC0000005",
                     "NVIDIA drivers; a VALIDATION step"):
            self.assertEqual(kinds(line), [], line)

    def test_known_values_come_from_a_private_list_only(self):
        line = "{ kValueSomething, 0x0ABCDE1 },"
        self.assertEqual(kinds(line), [])
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "values.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(["0xabcde1"], f)
            values = guard.load_leak_values(path)
        self.assertEqual(values, {"abcde1"})
        self.assertEqual(kinds(line, values=values), ["known address value"])
        self.assertEqual(guard.load_leak_values(os.path.join(ROOT, "no-such-file.json")), set())

    def test_private_names_come_from_the_private_list_only(self):
        line = "see the acme-research-team notes"
        self.assertEqual(kinds(line), [])
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "values.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(["Acme-Research-Team", "0xabcde1"], f)
            values = guard.load_leak_values(path)
        self.assertEqual(kinds(line, values=values), ["known private name"])
        self.assertEqual(kinds("decomp_fail = Counter()", values=values), [])
        self.assertEqual(kinds("decomp = zlib.decompress(data)"), [])

    def test_reviewed_code_lines_pass_only_in_their_file(self):
        line = "BASE = 0x140000000"
        self.assertEqual(kinds(line, "tests/test_recon_console.py"), [])
        self.assertNotEqual(kinds(line, "tests/test_other.py"), [])
        # the allowance covers the reviewed line, not the rest of the file
        self.assertEqual(kinds("// read at RVA 0x1234567", "tests/test_recon_console.py"), ["rva-hex"])
        # the plugin's raw-address cross-checks are gone (D-PIP-34): no allowance is left for its sources
        for rel in ("sfse/FO4SFPipboyMenu/src/main.cpp", "sfse/FO4SFPipboyMenu/src/pipboy_map.cpp"):
            self.assertNotIn(rel, guard.LEAK_CODE_ALLOW)
        self.assertEqual(kinds("\tconstexpr std::uint32_t kLoadMovieRva = 0x1234567;", "sfse/FO4SFPipboyMenu/src/main.cpp"),
                         ["rva-constant"])

    def test_code_files_are_scanned(self):
        for ext in (".cpp", ".h", ".hpp", ".ini", ".psc", ".md", ".py"):
            self.assertIn(ext, guard.LEAK_EXT)
        for ext in (".i64", ".idb", ".gzf"):
            self.assertIn(ext, guard.BANNED_EXT)


class CleanTreeTests(unittest.TestCase):
    def test_the_tree_passes_the_guard(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = guard.main()
        self.assertEqual(code, 0, out.getvalue())


if __name__ == "__main__":
    unittest.main()
