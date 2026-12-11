"""Fail if the repo contains game data, machine-specific paths or engine-internals leaks.

Run before every commit (CI runs it too):  python scripts/guard.py
Walks the working tree, so it also catches untracked files you're about to `git add`.

Engine-internals leak check (D-PIP-34): the public tree must not carry raw executable
addresses (RVAs, module+offset crash sites, absolute addresses), quoted machine
instructions, reverse-engineering tool output or names of decompilation projects and
caches. Address Library ids (REL::ID(n)) are normal modding practice and stay allowed.
Set FO4SF_LEAK_VALUES to a private JSON list of hex values and private names to also
refuse those exact values and names anywhere (the list itself never goes into Git).
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP_DIRS = {".git", "__pycache__", ".venv", "bin", "obj", ".vs", "node_modules",
             ".claude"}      # agent worktrees (whole repo copies, untracked) live under .claude/worktrees
BANNED_EXT = {
    ".ba2", ".bsa", ".esm", ".esp", ".esl", ".nif", ".dds", ".mesh", ".hkx", ".fuz", ".wem", ".xwm",
    ".bgsm", ".bgem", ".btd", ".btr", ".bto", ".cdb", ".pex", ".swf", ".exe", ".dll", ".7z", ".zip",
    ".bnk", ".af", ".afx", ".agx", ".rig", ".ffxanim", ".dmp", ".i64", ".idb", ".gzf",
}
MAX_BYTES = 2_000_000
TEXT_EXT = {".md", ".py", ".json", ".toml", ".yml", ".yaml", ".txt", ".cs", ".csproj", ".sln", ".ps1", ".sh", ".xml"}
LOCAL_PATH = re.compile(r"[A-Za-z]:[\\/]Users[\\/][^\\/\s\"']+|/Users/[^/\s\"']+|/home/[^/\s\"']+")
ALLOWED_PATH_WORDS = {"<user>", "<you>", "%USERNAME%", "$HOME", "username"}

# ---- engine-internals leak check -------------------------------------------------------------
LEAK_EXT = TEXT_EXT | {".cpp", ".cc", ".c", ".h", ".hpp", ".inl", ".ini", ".cfg", ".psc", ".as",
                       ".cmake", ".bat", ".cmd", ".html", ".js", ".ts", ".csv", ".log"}
HEX5 = r"0x[0-9a-f]{5,}"
# Never allowed (outside LEAK_CODE_ALLOW below).
LEAK_HARD = [
    ("exe-offset", re.compile(r"\.exe\s*\+\s*0x[0-9a-f]+|\b(?:SF|FO4)\s*\+\s*0x[0-9a-f]+", re.I)),
    ("rva-hex", re.compile(r"(?<![a-z])rvas?(?![a-z])[^\n]{0,24}?" + HEX5 + "|" + HEX5 + r"[^\n]{0,16}?(?<![a-z])rva(?![a-z])", re.I)),
    ("rva-constant", re.compile(r"\b\w*Rva\w*\s*=\s*" + HEX5, re.I)),
    ("vtable-hex", re.compile(r"vtable[^\n]{0,24}?" + HEX5, re.I)),
    ("image-base-hex", re.compile(r"image\s*base[^\n]{0,24}?" + HEX5, re.I)),
    ("absolute-address", re.compile(r"\b0x14[0-9a-f]{7}\b", re.I)),
    ("rel-offset", re.compile(r"REL::Offset\b")),
    ("pseudo-code", re.compile(r"\b(?:FUN|DAT|LAB|PTR|thunk_FUN)_[0-9a-f]{6,}\b|\bundefined[1248]\b")),
    ("instruction-quote", re.compile(
        r"\b(?:v?movs[sd]|movzx|mov|cmp|lea|test|or|and)\s+(?:xmm\d+|[re]?[abcd]x|r\d+[dwb]?|byte|word|dword|qword)\b"
        r"[^\n]{0,24}?\[\s*[re]?(?:[abcd]x|[sd]i|[sb]p|ip|\d+)\s*[+-]\s*(?:0x[0-9a-f]+|\d[0-9a-f]*h?)\s*\]", re.I)),
    ("decomp-tooling", re.compile(
        r"\b(?:fnv|fo?3|fo?4|fo4sf|fo76|sf|starfield)[-_]?decomp\b|\bdecomp(?:[-_](?:cache|server|plugin)|\.ps1)\b"
        r"|\bghidra[-_]projects?\b", re.I)),
    ("decompiled-claim", re.compile(r"decompiled\s+(?:AS3|ActionScript|movies?|C\+\+|exe|executable|binary)"
                                    r"|\b(?:in|from|per) the (?:decompil|disassembl)", re.I)),
]
# Allowed only in files that discuss tools, licences or EULAs in prose (LEAK_WORD_FILES).
LEAK_WORD = re.compile(r"decompil|disassembl|\bghidra\b|(?<![A-Za-z])IDA(?![A-Za-z])", re.I)
LEAK_WORD_FILES = {
    # EULA / terms / legal quotes
    "docs/research/framework/launcher-sources/eula.md",
    "docs/research/framework/findings/fo76-terms.md",
    "docs/research/framework/findings/legal-policy.md",
    "docs/research/framework/release-community-legal.md",
    "docs/research/framework/background-game-audio.md",
    "docs/research/framework/engine-mechanics-notes/quests-dialogue-voice.md",
    # public modding-tool surveys (Champollion, JPEXS, Caprica, BACUP, FO1/FO2 bytecode)
    "docs/research/framework/engine-mechanics-notes/conversion-precedents.md",
    "docs/research/framework/engine-mechanics-notes/tools-and-scripting.md",
    "docs/research/framework/engine-mechanics-notes/ui-pipboy-vats.md",
    "docs/research/framework/engine-mechanics-notes/workshop-items-economy.md",
    "docs/research/framework/findings/fallout-systems-precedents.md",
    "docs/research/framework/findings/multi-game-scope.md",
    "docs/research/framework/launcher-sources/sfstack.md",
    "docs/research/framework/modding-tool-workflows-oct25.md",
    "docs/research/framework/newgame-notes/04-character-and-ui.md",
    "docs/research/framework/newgame-notes/05-tools-ecosystem.md",
    "docs/plan/core-and-assets-plan.md",
    "docs/research/all-games-quests-scripts.md",
    # hygiene statements ("no decompiled code ...")
    "docs/quests/fo3-fnv-conversion-readiness.md",
    "docs/spikes/B4-mission-anatomy.md",
    "docs/ai/decisions.md",
}
# Reviewed lines kept on purpose (path -> substrings). Each needs a SCRUB/owner note.
LEAK_CODE_ALLOW = {
    # Live start-up cross-checks against public SFSE 0.2.21 source values. Removing them changes the
    # plugin's refusal behaviour, so they are flagged for the owner instead (D-PIP-34).
    "sfse/FO4SFPipboyMenu/src/main.cpp": (
        "kLoadMovieRva = 0x", "kPrecedentCtorRva = 0x", "kDataHandlerRva = 0x", "kLookupByIdRva = 0x",
        "{ kValueAddRef, 0x", "{ kValueRelease, 0x", "{ kValueGetMember, 0x", "{ kValueSetMember, 0x",
        "{ kValueInvoke, 0x",
    ),
    "sfse/FO4SFPipboyMenu/src/pipboy_map.cpp": (
        "kDataHandlerRva = 0x", "kLookupByIdRva = 0x", "kGetExtraMapMarkerRva = 0x",
    ),
    # Synthetic fixtures: the default x64 image base, and the minidump reader's module+offset output format.
    "tests/sfse_border_scan_test.cpp": ("rbase = 0x140001000, dbase = 0x140100000",),
    "tests/test_recon_console.py": ("BASE = 0x140000000",),
    "tests/test_minidump_read.py": ("+0x",),
}
LEAK_SKIP = {"scripts/guard.py", "tests/test_guard_leaks.py"}


def normalize_hex(value):
    return value.lower().removeprefix("0x").lstrip("0") or "0"


def load_leak_values(path=None):
    """Exact hex values ("0x...") and private names (any other entry, matched case-insensitively as a
    substring) to refuse, from a private JSON list (never committed)."""
    path = path or os.environ.get("FO4SF_LEAK_VALUES")
    if not path or not os.path.isfile(path):
        return set()
    with open(path, encoding="utf-8") as f:
        entries = json.load(f)
    return {normalize_hex(v) if v.lower().startswith("0x") else WORD_PREFIX + v.lower() for v in entries}


WORD_PREFIX = "word:"


HEX_TOKEN = re.compile(r"\b0x([0-9a-f]+)\b", re.I)


def leak_problems(rel, lines, values=frozenset()):
    """Return 'path:line: ...' strings for engine-internals leaks in one file's lines."""
    out = []
    if rel in LEAK_SKIP:
        return out
    allow = LEAK_CODE_ALLOW.get(rel, ())
    word_ok = rel in LEAK_WORD_FILES
    for n, line in enumerate(lines, 1):
        if allow and any(a in line for a in allow):
            continue
        kind = next((k for k, pat in LEAK_HARD if pat.search(line)), None)
        if kind is None and not word_ok and LEAK_WORD.search(line):
            kind = "reverse-engineering word; reword or add the file to LEAK_WORD_FILES after review"
        if kind is None and values and any(normalize_hex(m.group(1)) in values for m in HEX_TOKEN.finditer(line)):
            kind = "known address value"
        if kind is None and values and any(v.startswith(WORD_PREFIX) and v[len(WORD_PREFIX):] in line.lower()
                                           for v in values):
            kind = "known private name"
        if kind:
            out.append(f"{rel}:{n}: engine-internals leak ({kind})")
    return out


def main():
    problems = []
    values = load_leak_values()
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, ROOT).replace("\\", "/")
            ext = os.path.splitext(fn)[1].lower()
            if ext in BANNED_EXT:
                problems.append(f"{rel}: banned file type {ext} (game data / binaries are never committed)")
                continue
            size = os.path.getsize(path)
            if size > MAX_BYTES:
                problems.append(f"{rel}: {size:,} bytes exceeds {MAX_BYTES:,}")
            if fn == "config.toml":
                problems.append(f"{rel}: local config must not be committed")
            if ext in TEXT_EXT and rel != "scripts/guard.py":
                with open(path, encoding="utf-8", errors="replace") as f:
                    for n, line in enumerate(f, 1):
                        m = LOCAL_PATH.search(line)
                        if m and not any(w in m.group(0) for w in ALLOWED_PATH_WORDS):
                            problems.append(f"{rel}:{n}: machine-specific path {m.group(0)!r}")
            if ext in LEAK_EXT and size <= MAX_BYTES:
                with open(path, encoding="utf-8", errors="replace") as f:
                    problems.extend(leak_problems(rel, f.read().splitlines(), values))
    if problems:
        print("guard: FAILED")
        for p in problems:
            print("  " + p)
        return 1
    print("guard: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
