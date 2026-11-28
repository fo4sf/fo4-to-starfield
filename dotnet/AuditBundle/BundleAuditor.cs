using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Mutagen.Bethesda;
using Mutagen.Bethesda.Plugins;
using Mutagen.Bethesda.Plugins.Aspects;
using Mutagen.Bethesda.Plugins.Binary.Parameters;
using Mutagen.Bethesda.Plugins.Cache;
using Mutagen.Bethesda.Plugins.Records;
using Mutagen.Bethesda.Starfield;
using Noggog;

namespace AuditBundle;

static class BundleAuditor
{
    private const uint StartupQuestDoId = 0x00562D;
    private const uint MapMarkerStatId = 0x000010;
    private const float MergedMinX = -4400.0f;
    private const float MergedMaxX = 2000.0f;
    private const float MergedMinY = -5900.0f;
    private const float MergedMaxY = 500.0f;
    private const float RawMinX = -3200.0f;
    private const float RawMaxX = 3200.0f;
    private const float RawMinY = -3200.0f;
    private const float RawMaxY = 3200.0f;

    private static readonly Regex PropDeclRe = new(
        @"^\s*([A-Za-z_][A-Za-z0-9_]*(?:\[\])?)\s+[Pp]roperty\s+([A-Za-z_][A-Za-z0-9_]*)\b(.*)$",
        RegexOptions.Compiled);

    private static readonly Regex HookRe = new(
        @"(?i)\b(?:Event\s+(OnInit|OnQuestInit|OnPlayerLoadGame)\s*\(|(StartTimer|StartTimerGameTime|RegisterForSingleUpdate|RegisterForUpdate)\s*\()",
        RegexOptions.Compiled);

    private static readonly Regex StringConstRe = new(
        @"^\s*string\s+(?:[Pp]roperty\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*""([^""]*)""",
        RegexOptions.Compiled | RegexOptions.IgnoreCase);

    private static readonly Regex IntConstRe = new(
        @"^\s*int\s+(?:[Pp]roperty\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(0x[0-9A-Fa-f]+|\d+)",
        RegexOptions.Compiled | RegexOptions.IgnoreCase);

    private static readonly Regex ScriptNameRe = new(
        @"^\s*Scriptname\s+([A-Za-z_][A-Za-z0-9_]*)(?:\s+extends\s+([A-Za-z_][A-Za-z0-9_]*))?",
        RegexOptions.Compiled | RegexOptions.IgnoreCase);

    private static readonly Regex FuncStartRe = new(
        @"^\s*(?:[A-Za-z_][A-Za-z0-9_]*(?:\[\])?\s+)?Function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)",
        RegexOptions.Compiled | RegexOptions.IgnoreCase);

    private static readonly Regex EventStartRe = new(
        @"^\s*Event\s+(?:[A-Za-z_][A-Za-z0-9_]*\.)?([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)",
        RegexOptions.Compiled | RegexOptions.IgnoreCase);

    private static readonly Regex EndBlockRe = new(
        @"^\s*(?:EndFunction|EndEvent)\b",
        RegexOptions.Compiled | RegexOptions.IgnoreCase);

    private static readonly Regex ReturnRe = new(
        @"^\s*return\s+(.+?)\s*$",
        RegexOptions.Compiled | RegexOptions.IgnoreCase);

    private static readonly Regex LocalAssignRe = new(
        @"^\s*(?:[A-Za-z_][A-Za-z0-9_]*(?:\[\])?\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*(.+?)\s*$",
        RegexOptions.Compiled);

    private static readonly Regex IfGuardEmptyRe = new(
        @"^\s*(?:else)?if\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:==\s*""""|<=\s*0|==\s*0)\b",
        RegexOptions.Compiled | RegexOptions.IgnoreCase);

    private static readonly Regex FuncCallExprRe = new(
        @"^([A-Za-z_][A-Za-z0-9_]*)\s*\((.*)\)$",
        RegexOptions.Compiled);

    private static readonly Regex ArrayIndexRe = new(
        @"^([A-Za-z_][A-Za-z0-9_]*)\s*\[\s*([^\]]+)\s*\]$",
        RegexOptions.Compiled);

    private static readonly HashSet<string> PrimitivePapyrusTypes = new(StringComparer.OrdinalIgnoreCase)
    {
        "int", "float", "bool", "string", "var",
        "int[]", "float[]", "bool[]", "string[]", "var[]",
    };

    internal sealed record PscPropertyDecl(
        string Name,
        string Type,
        bool IsAuto,
        bool IsConst,
        bool HasDefault);

    internal sealed record PscFunctionInfo(
        string Name,
        Dictionary<string, List<(string Expr, bool IsFallback)>> LocalAssigns,
        List<string> ReturnExprs);

    internal sealed record PscGetFormCall(
        string IdExpr,
        string PluginExpr,
        string? EnclosingFunc,
        int Line);

    internal sealed record PscInfo(
        string ScriptName,
        string? ExtendsType,
        string RelPath,
        string FullPath,
        Dictionary<string, string> Properties,
        List<PscPropertyDecl> PropertyDecls,
        List<string> Hooks,
        Dictionary<string, uint> IntConsts,
        Dictionary<string, string> StrConsts,
        Dictionary<string, PscFunctionInfo> Functions,
        List<PscGetFormCall> RawGetFormCalls);

    internal sealed record RecordMeta(
        FormKey Key,
        string TypeName,
        string? EditorId,
        string? Name);

    public static void EnsureSafeOutputPath(string outPath, string? sfDataDir)
    {
        string full = Path.GetFullPath(outPath);
        for (string? dir = Path.GetDirectoryName(full); !string.IsNullOrEmpty(dir); dir = Path.GetDirectoryName(dir))
        {
            string gitEntry = Path.Combine(dir, ".git");
            if (Directory.Exists(gitEntry) || File.Exists(gitEntry))
                throw new InvalidOperationException($"Refusing to write audit output inside Git repository: {full}");
        }
        if (!string.IsNullOrWhiteSpace(sfDataDir))
        {
            string sfRoot = Path.GetFullPath(Path.Combine(Path.GetFullPath(sfDataDir), ".."))
                .TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar) + Path.DirectorySeparatorChar;
            if (full.StartsWith(sfRoot, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException($"Refusing to write audit output inside Starfield directory: {full}");
        }
    }

    public static MasterStyle ReadMasterStyle(string path, out uint rawFlags, out List<ModKey> declaredMasters)
    {
        declaredMasters = new List<ModKey>();
        using var fs = File.OpenRead(path);
        using var br = new BinaryReader(fs);
        byte[] magic = br.ReadBytes(4);
        if (magic.Length < 4 || magic[0] != (byte)'T' || magic[1] != (byte)'E' || magic[2] != (byte)'S' || magic[3] != (byte)'4')
            throw new InvalidDataException($"Not a TES4 plugin: {path}");
        uint dataSize = br.ReadUInt32();
        rawFlags = br.ReadUInt32();
        _ = br.ReadBytes(12); // formId (4) + revision (4) + formVersion (2) + version2 (2)
        long endPos = Math.Min(fs.Length, 24L + dataSize);
        uint? xxxxLen = null;
        while (fs.Position + 6 <= endPos)
        {
            byte[] subType = br.ReadBytes(4);
            uint subLen = br.ReadUInt16();
            if (xxxxLen.HasValue)
            {
                subLen = xxxxLen.Value;
                xxxxLen = null;
            }
            if (subType[0] == (byte)'X' && subType[1] == (byte)'X' && subType[2] == (byte)'X' && subType[3] == (byte)'X' && subLen == 4 && fs.Position + 4 <= endPos)
            {
                xxxxLen = br.ReadUInt32();
                continue;
            }
            if (fs.Position + subLen > endPos) break;
            if (subType[0] == (byte)'M' && subType[1] == (byte)'A' && subType[2] == (byte)'S' && subType[3] == (byte)'T')
            {
                byte[] strBytes = br.ReadBytes((int)subLen);
                string mastName = Encoding.UTF8.GetString(strBytes).TrimEnd('\0').Trim();
                if (ModKey.TryFromFileName(mastName, out var mmk))
                    declaredMasters.Add(mmk);
            }
            else
            {
                fs.Position += subLen;
            }
        }
        if ((rawFlags & 0x0100u) != 0) return MasterStyle.Small;
        if ((rawFlags & 0x0400u) != 0) return MasterStyle.Medium;
        return MasterStyle.Full;
    }

    public static AuditReport Run(
        string bundleDir,
        string portEsmPath,
        string outJsonPath,
        string? sfDataDir,
        string? mapMarkersEsmPath,
        string? repoRoot,
        string? pluginsTxtPath = null,
        string? sfseDirPath = null)
    {
        string fullBundle = Path.GetFullPath(bundleDir);
        string fullPort = Path.GetFullPath(portEsmPath);
        if (!Directory.Exists(fullBundle))
            throw new DirectoryNotFoundException($"Bundle directory not found: {fullBundle}");
        if (!File.Exists(fullPort))
            throw new FileNotFoundException($"Port ESM not found: {fullPort}");

        string? resolvedMapMarkers = mapMarkersEsmPath;
        if (string.IsNullOrWhiteSpace(resolvedMapMarkers))
        {
            string candidate = Path.Combine(fullBundle, "map-markers", "FO4SFMapMarkers.esm");
            if (File.Exists(candidate)) resolvedMapMarkers = candidate;
        }
        if (string.IsNullOrWhiteSpace(resolvedMapMarkers) || !File.Exists(resolvedMapMarkers))
            throw new FileNotFoundException($"FO4SFMapMarkers.esm not found (checked {resolvedMapMarkers})");

        List<string> stagedNames = DiscoverBundlePluginNames(fullBundle);
        string? resolvedSfData = ResolveSfDataDir(fullBundle, sfDataDir);
        EnsureSafeOutputPath(outJsonPath, resolvedSfData);

        string? resolvedSfseDir = !string.IsNullOrWhiteSpace(sfseDirPath)
            ? Path.GetFullPath(sfseDirPath)
            : (!string.IsNullOrWhiteSpace(resolvedSfData) && Directory.Exists(Path.Combine(resolvedSfData, "SFSE", "Plugins"))
                ? Path.GetFullPath(Path.Combine(resolvedSfData, "SFSE", "Plugins"))
                : null);

        var stagedLookup = new Dictionary<string, (string Path, string Category)>(StringComparer.OrdinalIgnoreCase)
        {
            [Path.GetFileName(fullPort)] = (fullPort, "port"),
            [Path.GetFileName(resolvedMapMarkers)] = (Path.GetFullPath(resolvedMapMarkers), "map_markers"),
        };
        foreach (string name in stagedNames)
        {
            string p = Path.Combine(fullBundle, name);
            if (File.Exists(p))
                stagedLookup[name] = (Path.GetFullPath(p), "staged_bundle");
        }

        var pluginEntries = new List<(string Name, string Path, string Category, uint Flags, MasterStyle Style)>();
        var masterStyles = new Cache<IModMasterStyledGetter, ModKey>(x => x.ModKey);
        var allDeclaredMasters = new HashSet<ModKey>();
        var registeredNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        void RegisterPlugin(string path, string category)
        {
            ModKey mk = ModKey.FromFileName(Path.GetFileName(path));
            if (!registeredNames.Add(mk.FileName.String)) return;
            MasterStyle style = ReadMasterStyle(path, out uint flags, out var declMasters);
            masterStyles.Set(new KeyedMasterStyle(mk, style));
            foreach (var dm in declMasters) allDeclaredMasters.Add(dm);
            pluginEntries.Add((mk.FileName, Path.GetFullPath(path), category, flags, style));
        }

        // Collect implicit official masters first
        if (!string.IsNullOrWhiteSpace(resolvedSfData) && Directory.Exists(resolvedSfData))
        {
            var implicitPriority = new[]
            {
                "Starfield.esm",
                "BlueprintShips-Starfield.esm",
                "constellation.esm",
                "oldmars.esm",
                "shatteredspace.esm",
            };
            foreach (string name in implicitPriority)
            {
                string p = Path.Combine(resolvedSfData, name);
                if (File.Exists(p))
                    RegisterPlugin(p, "official");
            }
            foreach (string p in Directory.GetFiles(resolvedSfData, "SFBGS*.esm").OrderBy(Path.GetFileName, StringComparer.OrdinalIgnoreCase))
            {
                RegisterPlugin(p, "official_creation");
            }
        }

        string loadOrderSource = "bundle_plan_fallback";
        string? fullPluginsTxt = null;
        var pluginsTxtEntriesReport = new List<PluginsTxtReportEntry>();
        var ba2CandidatePlugins = new List<(string PluginFileName, bool Active)>();

        if (!string.IsNullOrWhiteSpace(pluginsTxtPath))
        {
            fullPluginsTxt = Path.GetFullPath(pluginsTxtPath);
            if (!File.Exists(fullPluginsTxt))
                throw new FileNotFoundException($"Plugins.txt not found: {fullPluginsTxt}");

            loadOrderSource = "plugins_txt";
            var parsedEntries = BinaryInspectors.ReadPluginsTxt(fullPluginsTxt);
            foreach (var entry in parsedEntries)
            {
                ba2CandidatePlugins.Add((entry.Plugin, entry.Active));
                string? dataCandidate = !string.IsNullOrWhiteSpace(resolvedSfData)
                    ? Path.Combine(resolvedSfData, entry.Plugin)
                    : null;
                bool existsInData = dataCandidate != null && File.Exists(dataCandidate);
                bool existsInStaged = stagedLookup.TryGetValue(entry.Plugin, out var stagedInfo);

                bool? matchesStaged = null;
                if (existsInData && existsInStaged)
                {
                    matchesStaged = string.Equals(
                        BinaryInspectors.Sha256HexFile(dataCandidate!),
                        BinaryInspectors.Sha256HexFile(stagedInfo.Path),
                        StringComparison.OrdinalIgnoreCase);
                }

                string resolvedSource = existsInData ? "sf_data"
                    : existsInStaged ? stagedInfo.Category
                    : "missing";

                pluginsTxtEntriesReport.Add(new PluginsTxtReportEntry
                {
                    Plugin = entry.Plugin,
                    Active = entry.Active,
                    ResolvedSource = resolvedSource,
                    InstalledMatchesStaged = matchesStaged,
                });

                if (!entry.Active) continue;

                // Prefer installed Data ESM when present (FL-12), falling back to staged bundle/port/map-markers
                if (existsInData)
                {
                    string cat = existsInStaged ? stagedInfo.Category : "installed_extra";
                    RegisterPlugin(dataCandidate!, cat);
                }
                else if (existsInStaged)
                {
                    RegisterPlugin(stagedInfo.Path, stagedInfo.Category);
                }
                else
                {
                    throw new FileNotFoundException($"Active plugin from Plugins.txt not found in Data or staged bundle: {entry.Plugin}");
                }
            }
        }
        else
        {
            RegisterPlugin(fullPort, "port");
            ba2CandidatePlugins.Add((Path.GetFileName(fullPort), true));
            foreach (string name in stagedNames)
            {
                string p = Path.Combine(fullBundle, name);
                if (!File.Exists(p)) throw new FileNotFoundException($"Staged bundle plugin not found: {p}");
                RegisterPlugin(p, "staged_bundle");
                ba2CandidatePlugins.Add((name, true));
            }
            RegisterPlugin(resolvedMapMarkers, "map_markers");
            ba2CandidatePlugins.Add((Path.GetFileName(resolvedMapMarkers), true));
        }

        foreach (var dm in allDeclaredMasters)
        {
            if (!masterStyles.ContainsKey(dm))
                masterStyles.Set(new KeyedMasterStyle(dm, MasterStyle.Full));
        }

        var readParams = new BinaryReadParameters { MasterFlagsLookup = masterStyles };
        var loadedOfficial = new List<IStarfieldModDisposableGetter>();
        var loadedOurs = new List<IStarfieldModDisposableGetter>();
        var modInfoByKey = new Dictionary<ModKey, (string Name, string Path, string Category, uint Flags, MasterStyle Style, long Size)>();

        try
        {
            foreach (var e in pluginEntries)
            {
                var mod = StarfieldMod.CreateFromBinaryOverlay(e.Path, StarfieldRelease.Starfield, readParams);
                long sz = new FileInfo(e.Path).Length;
                modInfoByKey[mod.ModKey] = (e.Name, e.Path, e.Category, e.Flags, e.Style, sz);
                if (e.Category.StartsWith("official", StringComparison.Ordinal))
                    loadedOfficial.Add(mod);
                else
                    loadedOurs.Add(mod);
            }

            return BuildReport(
                fullBundle,
                fullPort,
                resolvedMapMarkers,
                resolvedSfData,
                repoRoot,
                loadOrderSource,
                fullPluginsTxt,
                pluginsTxtEntriesReport,
                resolvedSfseDir,
                ba2CandidatePlugins,
                loadedOfficial,
                loadedOurs,
                modInfoByKey);
        }
        finally
        {
            foreach (var m in loadedOurs) m.Dispose();
            foreach (var m in loadedOfficial) m.Dispose();
        }
    }

    private static List<string> DiscoverBundlePluginNames(string bundleDir)
    {
        string planPath = Path.Combine(bundleDir, "bundle_plan.json");
        if (File.Exists(planPath))
        {
            using var doc = JsonDocument.Parse(File.ReadAllText(planPath));
            if (doc.RootElement.TryGetProperty("plugins", out var arr) && arr.ValueKind == JsonValueKind.Array)
            {
                var list = arr.EnumerateArray().Select(x => x.GetString()!).Where(x => !string.IsNullOrWhiteSpace(x)).ToList();
                if (list.Count > 0) return list;
            }
        }
        return Directory.GetFiles(bundleDir, "*.esm")
            .Select(Path.GetFileName)
            .Where(n => n != null && !n.Equals("FO4Port.esm", StringComparison.OrdinalIgnoreCase)
                                  && !n.Equals("FO4SFMapMarkers.esm", StringComparison.OrdinalIgnoreCase))
            .OrderBy(n => n, StringComparer.OrdinalIgnoreCase)
            .ToList()!;
    }

    private static string? ResolveSfDataDir(string bundleDir, string? explicitSfData)
    {
        if (!string.IsNullOrWhiteSpace(explicitSfData)) return Path.GetFullPath(explicitSfData);
        string planPath = Path.Combine(bundleDir, "bundle_plan.json");
        if (File.Exists(planPath))
        {
            using var doc = JsonDocument.Parse(File.ReadAllText(planPath));
            if (doc.RootElement.TryGetProperty("args", out var argsEl)
                && argsEl.TryGetProperty("starfield_dir", out var sfEl))
            {
                string? sfDir = sfEl.GetString();
                if (!string.IsNullOrWhiteSpace(sfDir))
                {
                    string dataDir = Path.Combine(sfDir, "Data");
                    if (Directory.Exists(dataDir)) return Path.GetFullPath(dataDir);
                }
            }
        }
        return null;
    }

    private static string StripPapyrusLineComment(string line, ref bool inDocComment)
    {
        var sb = new StringBuilder(line.Length);
        bool inStr = false;
        for (int i = 0; i < line.Length; i++)
        {
            char c = line[i];
            if (inDocComment)
            {
                if (c == '}') inDocComment = false;
                continue;
            }
            if (inStr)
            {
                sb.Append(c);
                if (c == '\\' && i + 1 < line.Length)
                {
                    sb.Append(line[++i]);
                }
                else if (c == '"')
                {
                    inStr = false;
                }
                continue;
            }
            if (c == ';') break;
            if (c == '{')
            {
                inDocComment = true;
                continue;
            }
            if (c == '"') inStr = true;
            sb.Append(c);
        }
        return sb.ToString();
    }

    private static List<(string IdExpr, string PluginExpr)> ExtractGetFormCalls(string codeLine)
    {
        var calls = new List<(string, string)>();
        const string needle = "Game.GetFormFromFile";
        int idx = 0;
        while ((idx = codeLine.IndexOf(needle, idx, StringComparison.OrdinalIgnoreCase)) >= 0)
        {
            int p = idx + needle.Length;
            while (p < codeLine.Length && char.IsWhiteSpace(codeLine[p])) p++;
            if (p >= codeLine.Length || codeLine[p] != '(')
            {
                idx += needle.Length;
                continue;
            }
            int argStart = p + 1;
            int depth = 1;
            bool inStr = false;
            int commaPos = -1;
            int closePos = -1;
            for (int j = argStart; j < codeLine.Length; j++)
            {
                char c = codeLine[j];
                if (inStr)
                {
                    if (c == '\\' && j + 1 < codeLine.Length) { j++; continue; }
                    if (c == '"') inStr = false;
                    continue;
                }
                if (c == '"') { inStr = true; continue; }
                if (c == '(' || c == '[') depth++;
                else if (c == ')' || c == ']')
                {
                    depth--;
                    if (depth == 0 && c == ')')
                    {
                        closePos = j;
                        break;
                    }
                }
                else if (c == ',' && depth == 1 && commaPos < 0)
                {
                    commaPos = j;
                }
            }
            if (commaPos > argStart && closePos > commaPos)
            {
                string idExpr = codeLine[argStart..commaPos].Trim();
                string plExpr = codeLine[(commaPos + 1)..closePos].Trim();
                calls.Add((idExpr, plExpr));
                idx = closePos + 1;
            }
            else
            {
                idx += needle.Length;
            }
        }
        return calls;
    }

    private static Dictionary<string, PscInfo> ScanRepoPscFiles(string? repoRoot)
    {
        var result = new Dictionary<string, PscInfo>(StringComparer.OrdinalIgnoreCase);
        if (string.IsNullOrWhiteSpace(repoRoot) || !Directory.Exists(repoRoot)) return result;

        foreach (string path in Directory.GetFiles(repoRoot, "*.psc", SearchOption.AllDirectories))
        {
            string rel = Path.GetRelativePath(repoRoot, path).Replace('\\', '/');
            string[] lines = File.ReadAllLines(path);
            string scriptName = Path.GetFileNameWithoutExtension(path);
            string? extendsType = null;
            var props = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            var propDecls = new List<PscPropertyDecl>();
            var hooks = new List<string>();
            var strConsts = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            var intConsts = new Dictionary<string, uint>(StringComparer.OrdinalIgnoreCase);
            var functions = new Dictionary<string, PscFunctionInfo>(StringComparer.OrdinalIgnoreCase);
            var rawCalls = new List<PscGetFormCall>();

            bool inDocComment = false;
            PscFunctionInfo? curFunc = null;
            int ifDepth = 0;
            var fallbackGuardDepths = new Stack<int>();

            for (int i = 0; i < lines.Length; i++)
            {
                string code = StripPapyrusLineComment(lines[i], ref inDocComment);
                string trimmed = code.Trim();
                if (trimmed.Length == 0) continue;

                var sn = ScriptNameRe.Match(code);
                if (sn.Success)
                {
                    scriptName = sn.Groups[1].Value;
                    if (sn.Groups[2].Success) extendsType = sn.Groups[2].Value;
                }

                foreach (Match hm in HookRe.Matches(code))
                {
                    string tok = hm.Groups[1].Success ? hm.Groups[1].Value : hm.Groups[2].Value;
                    hooks.Add($"{rel}:{i + 1} ({tok})");
                }

                if (curFunc == null)
                {
                    var pm = PropDeclRe.Match(code);
                    if (pm.Success)
                    {
                        string pType = pm.Groups[1].Value;
                        string pName = pm.Groups[2].Value;
                        string rest = pm.Groups[3].Value;
                        bool isAuto = Regex.IsMatch(rest, @"\bAuto\b", RegexOptions.IgnoreCase);
                        bool isConst = Regex.IsMatch(rest, @"\bConst\b", RegexOptions.IgnoreCase);
                        bool hasDefault = rest.Contains('=');
                        props[pName] = pType;
                        propDecls.Add(new PscPropertyDecl(pName, pType, isAuto, isConst, hasDefault));
                    }

                    var sm = StringConstRe.Match(code);
                    if (sm.Success && !string.IsNullOrEmpty(sm.Groups[2].Value))
                        strConsts[sm.Groups[1].Value] = sm.Groups[2].Value;

                    var im = IntConstRe.Match(code);
                    if (im.Success && TryParseHexOrDec(im.Groups[2].Value, out uint iv) && iv > 0)
                        intConsts[im.Groups[1].Value] = iv;

                    var fm = FuncStartRe.Match(code);
                    if (fm.Success)
                    {
                        string fnName = fm.Groups[1].Value;
                        curFunc = new PscFunctionInfo(fnName, new Dictionary<string, List<(string, bool)>>(StringComparer.OrdinalIgnoreCase), new List<string>());
                        functions[fnName] = curFunc;
                        ifDepth = 0;
                        fallbackGuardDepths.Clear();
                        continue;
                    }
                    var em = EventStartRe.Match(code);
                    if (em.Success)
                    {
                        string evName = $"__event_{em.Groups[1].Value}_{i + 1}";
                        curFunc = new PscFunctionInfo(evName, new Dictionary<string, List<(string, bool)>>(StringComparer.OrdinalIgnoreCase), new List<string>());
                        functions[evName] = curFunc;
                        ifDepth = 0;
                        fallbackGuardDepths.Clear();
                        continue;
                    }
                }
                else
                {
                    if (EndBlockRe.IsMatch(code))
                    {
                        curFunc = null;
                        ifDepth = 0;
                        fallbackGuardDepths.Clear();
                        continue;
                    }

                    if (Regex.IsMatch(trimmed, @"^if\b", RegexOptions.IgnoreCase))
                    {
                        ifDepth++;
                        if (IfGuardEmptyRe.IsMatch(trimmed))
                            fallbackGuardDepths.Push(ifDepth);
                    }
                    else if (Regex.IsMatch(trimmed, @"^endif\b", RegexOptions.IgnoreCase))
                    {
                        if (fallbackGuardDepths.Count > 0 && fallbackGuardDepths.Peek() == ifDepth)
                            fallbackGuardDepths.Pop();
                        if (ifDepth > 0) ifDepth--;
                    }
                    else
                    {
                        var rm = ReturnRe.Match(code);
                        if (rm.Success)
                        {
                            curFunc.ReturnExprs.Add(StripPapyrusCast(rm.Groups[1].Value));
                        }
                        else
                        {
                            var am = LocalAssignRe.Match(code);
                            if (am.Success)
                            {
                                string lhs = am.Groups[1].Value;
                                string rhs = StripPapyrusCast(am.Groups[2].Value);
                                if (!curFunc.LocalAssigns.TryGetValue(lhs, out var list))
                                {
                                    list = new List<(string, bool)>();
                                    curFunc.LocalAssigns[lhs] = list;
                                }
                                bool isFb = fallbackGuardDepths.Count > 0;
                                if (!rhs.Equals(lhs, StringComparison.OrdinalIgnoreCase)
                                    && !list.Any(x => x.Expr.Equals(rhs, StringComparison.OrdinalIgnoreCase) && x.IsFallback == isFb))
                                {
                                    list.Add((rhs, isFb));
                                }
                            }
                        }
                    }
                }

                foreach (var (idExpr, plExpr) in ExtractGetFormCalls(code))
                {
                    rawCalls.Add(new PscGetFormCall(idExpr, plExpr, curFunc?.Name, i + 1));
                }
            }

            result[scriptName] = new PscInfo(scriptName, extendsType, rel, path, props, propDecls, hooks, intConsts, strConsts, functions, rawCalls);
        }
        return result;
    }

    private static string StripPapyrusCast(string expr)
    {
        string s = expr.Trim();
        int asIdx = s.LastIndexOf(" as ", StringComparison.OrdinalIgnoreCase);
        if (asIdx > 0 && !s[(asIdx + 4)..].Contains('"') && !s[(asIdx + 4)..].Contains(')'))
            s = s[..asIdx].Trim();
        return s;
    }

    private static bool TryParseHexOrDec(string s, out uint value)
    {
        s = s.Trim();
        if (s.StartsWith("0x", StringComparison.OrdinalIgnoreCase))
            return uint.TryParse(s.AsSpan(2), NumberStyles.HexNumber, CultureInfo.InvariantCulture, out value);
        return uint.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out value);
    }

    private static AuditReport BuildReport(
        string bundleDir,
        string portPath,
        string mapMarkersPath,
        string? sfDataDir,
        string? repoRoot,
        string loadOrderSource,
        string? pluginsTxtPath,
        List<PluginsTxtReportEntry> pluginsTxtEntries,
        string? sfseDir,
        List<(string PluginFileName, bool Active)> ba2CandidatePlugins,
        List<IStarfieldModDisposableGetter> officialMods,
        List<IStarfieldModDisposableGetter> ourMods,
        Dictionary<ModKey, (string Name, string Path, string Category, uint Flags, MasterStyle Style, long Size)> modInfoByKey)
    {
        var report = new AuditReport
        {
            BundleDir = bundleDir,
            PortEsm = portPath,
            MapMarkersEsm = mapMarkersPath,
            SfDataDir = sfDataDir,
            LoadOrderSource = loadOrderSource,
            PluginsTxtPath = pluginsTxtPath,
            SfseDir = sfseDir,
        };
        report.PluginsTxtEntries.AddRange(pluginsTxtEntries);

        // (c) Inventory Data\SFSE\Plugins
        if (!string.IsNullOrWhiteSpace(sfseDir))
            report.SfsePlugins.AddRange(BinaryInspectors.InspectSfseDirectory(sfseDir));

        var pscByScript = ScanRepoPscFiles(repoRoot);
        var officialModKeys = officialMods.Select(m => m.ModKey).ToHashSet();
        var ourModKeys = ourMods.Select(m => m.ModKey).ToHashSet();
        var loadedPluginNames = officialMods.Concat(ourMods)
            .Select(m => m.ModKey.FileName.String)
            .ToHashSet(StringComparer.OrdinalIgnoreCase);

        // (b) Inspect installed .pex inside *- Main.ba2 (and loose Data\Scripts)
        var installedPexByScript = new Dictionary<string, (ParsedPexMetadata Meta, bool ArchiveActive, string Archive)>(StringComparer.OrdinalIgnoreCase);
        if (!string.IsNullOrWhiteSpace(sfDataDir) && Directory.Exists(sfDataDir))
        {
            var rawPexList = BinaryInspectors.ReadInstalledPexFiles(sfDataDir, ba2CandidatePlugins);
            var gitTimes = BinaryInspectors.ReadGitCommitTimestamps(repoRoot, pscByScript.Values.Select(p => p.RelPath));
            var archivesSeen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            foreach (var (archiveName, archiveActive, entryPath, bytes) in rawPexList)
            {
                archivesSeen.Add(archiveName);
                var meta = BinaryInspectors.TryParsePex(bytes);
                string scriptKey = !string.IsNullOrWhiteSpace(meta?.ObjectName)
                    ? meta!.ObjectName
                    : Path.GetFileNameWithoutExtension(entryPath);

                PscInfo? matchedPsc = null;
                if (!pscByScript.TryGetValue(scriptKey, out matchedPsc) && !string.IsNullOrWhiteSpace(meta?.SourceName))
                {
                    string srcStem = Path.GetFileNameWithoutExtension(meta!.SourceName);
                    pscByScript.TryGetValue(srcStem, out matchedPsc);
                }

                var pscOnlyProps = new List<string>();
                var pexOnlyProps = new List<string>();
                var typeMismatches = new List<string>();
                bool stale = false;
                string? pscRefTsUtc = null;
                var flags = new List<string>();

                if (!archiveActive)
                {
                    flags.Add("inactive_archive");
                    report.InstalledScripts.InactiveArchivePexCount++;
                }

                if (meta != null)
                {
                    if (!installedPexByScript.TryGetValue(scriptKey, out var existing) || (!existing.ArchiveActive && archiveActive))
                        installedPexByScript[scriptKey] = (meta, archiveActive, archiveName);

                    if (matchedPsc != null)
                    {
                        var pexPropMap = meta.Properties
                            .GroupBy(p => p.Name, StringComparer.OrdinalIgnoreCase)
                            .ToDictionary(g => g.Key, g => g.First().Type, StringComparer.OrdinalIgnoreCase);

                        foreach (var kv in matchedPsc.Properties)
                        {
                            if (!pexPropMap.TryGetValue(kv.Key, out var pexType))
                                pscOnlyProps.Add(kv.Key);
                            else if (!string.Equals(pexType, kv.Value, StringComparison.OrdinalIgnoreCase))
                                typeMismatches.Add($"{kv.Key}:psc={kv.Value},pex={pexType}");
                        }
                        foreach (var kv in pexPropMap)
                        {
                            if (!matchedPsc.Properties.ContainsKey(kv.Key))
                                pexOnlyProps.Add(kv.Key);
                        }
                        pscOnlyProps.Sort(StringComparer.OrdinalIgnoreCase);
                        pexOnlyProps.Sort(StringComparer.OrdinalIgnoreCase);
                        typeMismatches.Sort(StringComparer.OrdinalIgnoreCase);

                        if (pscOnlyProps.Count > 0 || pexOnlyProps.Count > 0 || typeMismatches.Count > 0)
                        {
                            flags.Add("property_mismatch");
                            report.InstalledScripts.PropertyMismatchCount++;
                        }

                        long pscRefUnix = gitTimes.TryGetValue(matchedPsc.RelPath, out long gts)
                            ? gts
                            : new DateTimeOffset(File.GetLastWriteTimeUtc(matchedPsc.FullPath)).ToUnixTimeSeconds();
                        pscRefTsUtc = DateTimeOffset.FromUnixTimeSeconds(pscRefUnix).UtcDateTime.ToString("yyyy-MM-ddTHH:mm:ssZ");
                        if (meta.CompileTimestampUnix > 0 && meta.CompileTimestampUnix + 2 < pscRefUnix)
                        {
                            stale = true;
                            flags.Add("stale_compile_timestamp");
                            report.InstalledScripts.StaleCount++;
                        }
                    }
                    else
                    {
                        flags.Add("no_matching_repo_psc");
                    }
                }
                else
                {
                    flags.Add("pex_parse_failed");
                }

                report.InstalledScripts.Scripts.Add(new InstalledPexInfo
                {
                    Archive = archiveName,
                    ArchiveActive = archiveActive,
                    EntryPath = entryPath,
                    SizeBytes = bytes.Length,
                    Sha256 = BinaryInspectors.Sha256Hex(bytes),
                    PexVersion = meta?.Version,
                    GameId = meta?.GameId,
                    CompileTimestampUtc = meta?.CompileTimestampUtc,
                    SourceName = meta?.SourceName,
                    UserNameLen = meta?.UserNameLen ?? 0,
                    MachineNameLen = meta?.MachineNameLen ?? 0,
                    StringCount = meta?.StringCount ?? 0,
                    ObjectName = meta?.ObjectName,
                    ParentName = meta?.ParentName,
                    PexPropertyCount = meta?.Properties.Count ?? 0,
                    PscPath = matchedPsc?.RelPath,
                    PscReferenceTimestampUtc = pscRefTsUtc,
                    PscPropertyCount = matchedPsc?.Properties.Count,
                    PscOnlyProperties = pscOnlyProps,
                    PexOnlyProperties = pexOnlyProps,
                    PropertyTypeMismatches = typeMismatches,
                    StaleAgainstPsc = stale,
                    Flags = flags,
                });
            }

            report.InstalledScripts.ArchivesScanned.AddRange(archivesSeen.OrderBy(a => a, StringComparer.OrdinalIgnoreCase));
            report.InstalledScripts.PexCount = report.InstalledScripts.Scripts.Count;
        }

        // Compute runtime slot prefixes matching Starfield runtime load order
        var slotByMod = new Dictionary<ModKey, string>();
        int nextFull = 0;
        int nextMed = 0;
        int nextSmall = 0;
        var blueprintOfficialMods = new List<ModKey>();
        foreach (var m in officialMods)
        {
            var info = modInfoByKey[m.ModKey];
            if (info.Style == MasterStyle.Medium)
                slotByMod[m.ModKey] = $"FD:{nextMed++:X2}";
            else if (info.Style == MasterStyle.Small)
                slotByMod[m.ModKey] = $"FE:{nextSmall++:X3}";
            else if ((info.Flags & 0x0800u) != 0)
                blueprintOfficialMods.Add(m.ModKey);
            else
                slotByMod[m.ModKey] = $"{nextFull++:X2}";
        }
        foreach (var m in ourMods)
        {
            var info = modInfoByKey[m.ModKey];
            slotByMod[m.ModKey] = info.Style switch
            {
                MasterStyle.Small => $"FE:{nextSmall++:X3}",
                MasterStyle.Medium => $"FD:{nextMed++:X2}",
                _ => $"{nextFull++:X2}",
            };
        }
        foreach (var bmk in blueprintOfficialMods)
            slotByMod[bmk] = $"{nextFull++:X2}";

        string FormatRuntimeId(FormKey fk)
        {
            if (fk.IsNull) return "00000000";
            if (slotByMod.TryGetValue(fk.ModKey, out var slot) && slot.Length == 2)
                return $"{slot}{fk.ID:X6}";
            if (slot != null && (slot.StartsWith("FD:") || slot.StartsWith("FE:")))
                return $"{slot}:{fk.ID:X4}";
            return $"??{fk.ID:X6}";
        }

        var officialCache = officialMods.ToImmutableLinkCache();
        var fullCache = officialMods.Concat(ourMods).ToImmutableLinkCache();

        var definingMeta = new Dictionary<FormKey, RecordMeta>();
        var definingOurRecords = new Dictionary<FormKey, IMajorRecordGetter>();
        var definingOurModByFk = new Dictionary<FormKey, ModKey>();
        var overridesByMod = new Dictionary<ModKey, List<IMajorRecordGetter>>();
        var definedCountByMod = new Dictionary<ModKey, int>();
        var overrideCountByMod = new Dictionary<ModKey, int>();
        var targetTouches = new Dictionary<FormKey, TargetTouchAccumulator>();
        var allOurQuests = new List<(ModKey Mod, IQuestGetter Quest)>();
        var scriptAttachments = new Dictionary<string, List<string>>(StringComparer.OrdinalIgnoreCase);
        var mapMarkerRefs = new List<(ModKey Mod, bool IsOverride, IPlacedObjectGetter Ref)>();
        var allPlacedBases = new Dictionary<FormKey, FormKey>();
        var questMarkerAssignments = new Dictionary<FormKey, List<string>>();
        var nonMapMarkersInQuestArrays = new List<string>();
        var ourLocations = new List<(ModKey Mod, bool IsOverride, ILocationGetter Rec)>();
        var ourWorldspaces = new List<(ModKey Mod, bool IsOverride, IWorldspaceGetter Rec)>();
        var ourPlanets = new List<(ModKey Mod, bool IsOverride, IPlanetGetter Rec)>();
        var ourMessages = new List<(ModKey Mod, bool IsOverride, IMessageGetter Rec)>();
        var ourNamedCells = new List<(ModKey Mod, bool IsOverride, ICellGetter Rec)>();
        var ourLscrTargets = new HashSet<FormKey>();
        int totalQuestArraySlots = 0;

        TargetTouchAccumulator GetAcc(FormKey fk)
        {
            if (!targetTouches.TryGetValue(fk, out var acc))
            {
                acc = new TargetTouchAccumulator(fk);
                targetTouches[fk] = acc;
            }
            return acc;
        }

        RecordMeta? ResolveMeta(FormKey fk)
        {
            if (fk.IsNull) return null;
            if (definingMeta.TryGetValue(fk, out var m)) return m;
            if (fullCache.TryResolve<IMajorRecordGetter>(fk, out var rec))
            {
                string typeName = rec.Registration.ClassType.Name;
                string? name = (rec as INamedGetter)?.Name;
                var rm = new RecordMeta(fk, typeName, rec.EditorID, name);
                definingMeta[fk] = rm;
                return rm;
            }
            return null;
        }

        var sfMapMarkerBase = new FormKey(ModKey.FromFileName("Starfield.esm"), MapMarkerStatId);

        foreach (var mod in ourMods)
        {
            overridesByMod[mod.ModKey] = new List<IMajorRecordGetter>();
            int defCnt = 0;
            int ovrCnt = 0;

            foreach (var rec in mod.EnumerateMajorRecords())
            {
                bool isOvr = rec.FormKey.ModKey != mod.ModKey;
                string typeName = rec.Registration.ClassType.Name;

                if (isOvr)
                {
                    ovrCnt++;
                    overridesByMod[mod.ModKey].Add(rec);
                    var acc = GetAcc(rec.FormKey);
                    acc.OverriddenIn.Add(mod.ModKey.FileName);
                    if (rec is ILoadScreenGetter) ourLscrTargets.Add(rec.FormKey);
                }
                else
                {
                    defCnt++;
                    string? nm = (rec as INamedGetter)?.Name;
                    definingMeta[rec.FormKey] = new RecordMeta(rec.FormKey, typeName, rec.EditorID, nm);
                    definingOurRecords[rec.FormKey] = rec;
                    definingOurModByFk[rec.FormKey] = mod.ModKey;
                    GetAcc(rec.FormKey).DefinedIn ??= mod.ModKey.FileName;
                }

                foreach (var link in rec.EnumerateFormLinks())
                {
                    if (link.FormKey.IsNull) continue;
                    var acc = GetAcc(link.FormKey);
                    acc.ReferencedByPlugins.Add(mod.ModKey.FileName);
                    if (acc.ReferenceSites.Count < 40)
                        acc.ReferenceSites.Add($"{mod.ModKey.FileName}:{typeName}:{FormatRuntimeId(rec.FormKey)}({rec.EditorID ?? "-"})");
                }

                if (rec is IPlacedObjectGetter po)
                {
                    allPlacedBases[po.FormKey] = po.Base.FormKey;
                    if (po.Base.FormKey == sfMapMarkerBase)
                        mapMarkerRefs.Add((mod.ModKey, isOvr, po));
                }
                if (rec is IQuestGetter q)
                    allOurQuests.Add((mod.ModKey, q));
                if (rec is ILocationGetter loc) ourLocations.Add((mod.ModKey, isOvr, loc));
                else if (rec is IWorldspaceGetter wrld) ourWorldspaces.Add((mod.ModKey, isOvr, wrld));
                else if (rec is IPlanetGetter pndt) ourPlanets.Add((mod.ModKey, isOvr, pndt));
                else if (rec is IMessageGetter msg) ourMessages.Add((mod.ModKey, isOvr, msg));
                else if (rec is ICellGetter cell && !string.IsNullOrWhiteSpace(cell.EditorID)) ourNamedCells.Add((mod.ModKey, isOvr, cell));
            }

            definedCountByMod[mod.ModKey] = defCnt;
            overrideCountByMod[mod.ModKey] = ovrCnt;
        }

        // Collect VMAD attachments, bindings, unbound Auto properties (d), untyped object props (d),
        // and full local/helper GetFormFromFile resolution (a)
        var attachedScriptsByMod = new Dictionary<string, HashSet<string>>(StringComparer.OrdinalIgnoreCase);
        var unresolvedGetFormDedup = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        void RecordAttachment(string scriptName, string attachmentDesc, string pluginFile)
        {
            if (string.IsNullOrWhiteSpace(scriptName)) return;
            if (!scriptAttachments.TryGetValue(scriptName, out var list))
            {
                list = new List<string>();
                scriptAttachments[scriptName] = list;
            }
            if (!list.Contains(attachmentDesc)) list.Add(attachmentDesc);
            if (!attachedScriptsByMod.TryGetValue(scriptName, out var modsSet))
            {
                modsSet = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                attachedScriptsByMod[scriptName] = modsSet;
            }
            modsSet.Add(pluginFile);
        }

        void InspectScriptEntry(
            IStarfieldModDisposableGetter hostMod,
            IMajorRecordGetter hostRec,
            string context,
            IScriptEntryGetter entry)
        {
            string sname = entry.Name ?? "";
            string hostFk = hostRec.FormKey.ToString();
            string hostRt = FormatRuntimeId(hostRec.FormKey);
            string hostType = hostRec.Registration.ClassType.Name;
            string pluginFile = hostMod.ModKey.FileName;
            RecordAttachment(sname, $"{pluginFile} {hostType} {hostRt} ({hostRec.EditorID ?? "-"}) [{context}]", pluginFile);

            report.ScriptBindings.TotalScriptEntries++;
            pscByScript.TryGetValue(sname, out var psc);
            installedPexByScript.TryGetValue(sname, out var pexEntry);
            var propList = new List<ScriptPropertyEntry>();
            var boundPropNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            var declaredMasters = hostMod.ModHeader.MasterReferences.Select(mr => mr.Master).ToHashSet();
            var vmadInts = new Dictionary<string, uint>(StringComparer.OrdinalIgnoreCase);
            var vmadStrs = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            var vmadIntLists = new Dictionary<string, List<uint>>(StringComparer.OrdinalIgnoreCase);
            var vmadStrLists = new Dictionary<string, List<string>>(StringComparer.OrdinalIgnoreCase);

            string? LookupDeclaredType(string propName)
            {
                if (psc != null && psc.Properties.TryGetValue(propName, out var dt)) return dt;
                if (pexEntry.Meta != null)
                {
                    var pp = pexEntry.Meta.Properties.FirstOrDefault(p => p.Name.Equals(propName, StringComparison.OrdinalIgnoreCase));
                    if (pp != null) return pp.Type;
                }
                return null;
            }

            foreach (var prop in entry.Properties)
            {
                report.ScriptBindings.TotalProperties++;
                boundPropNames.Add(prop.Name);
                string? declType = LookupDeclaredType(prop.Name);

                if (prop is IScriptObjectPropertyGetter objProp)
                {
                    if (declType == null)
                    {
                        report.ScriptBindings.UntypedObjectPropertyCount++;
                        report.ScriptBindings.UntypedObjectBindings.Add(new UntypedObjectPropertyEntry
                        {
                            Plugin = pluginFile,
                            HostFormKey = hostFk,
                            HostRuntimeId = hostRt,
                            HostEditorId = hostRec.EditorID,
                            ScriptName = sname,
                            PropertyName = prop.Name,
                            Kind = "Object",
                        });
                    }
                    var target = AnalyzeObjectTarget(null, objProp.Object.FormKey, objProp.Alias);
                    propList.Add(new ScriptPropertyEntry
                    {
                        Name = prop.Name,
                        Kind = "Object",
                        DeclaredPscType = declType,
                        Targets = new List<ScriptObjectTarget> { target },
                    });
                }
                else if (prop is IScriptObjectListPropertyGetter listProp)
                {
                    if (declType == null)
                    {
                        report.ScriptBindings.UntypedObjectPropertyCount++;
                        report.ScriptBindings.UntypedObjectBindings.Add(new UntypedObjectPropertyEntry
                        {
                            Plugin = pluginFile,
                            HostFormKey = hostFk,
                            HostRuntimeId = hostRt,
                            HostEditorId = hostRec.EditorID,
                            ScriptName = sname,
                            PropertyName = prop.Name,
                            Kind = $"ObjectList[{listProp.Objects.Count}]",
                        });
                    }
                    var targets = new List<ScriptObjectTarget>();
                    for (int idx = 0; idx < listProp.Objects.Count; idx++)
                    {
                        var item = listProp.Objects[idx];
                        var target = AnalyzeObjectTarget(idx, item.Object.FormKey, item.Alias);
                        targets.Add(target);
                        if (sname.Equals("FO4SF_MapMarkers", StringComparison.OrdinalIgnoreCase)
                            && prop.Name.Equals("Markers", StringComparison.OrdinalIgnoreCase))
                        {
                            totalQuestArraySlots++;
                            if (!item.Object.IsNull)
                            {
                                if (!questMarkerAssignments.TryGetValue(item.Object.FormKey, out var qList))
                                {
                                    qList = new List<string>();
                                    questMarkerAssignments[item.Object.FormKey] = qList;
                                }
                                qList.Add($"{hostRec.EditorID ?? hostRt}[{idx}]");

                                // (e) Check actual Base FormKey == MapMarker STAT (000010:Starfield.esm),
                                // catching PlacedObjects like ShipLandingMarker / landingZoneTrigger / XMarkerHeading!
                                bool isActualMapMarker = allPlacedBases.TryGetValue(item.Object.FormKey, out var baseFk)
                                    && baseFk == sfMapMarkerBase;
                                if (!isActualMapMarker)
                                {
                                    string baseDesc = allPlacedBases.TryGetValue(item.Object.FormKey, out var bfk)
                                        ? $"{bfk}({ResolveMeta(bfk)?.EditorId ?? "-"})"
                                        : target.ResolvedType ?? "unknown";
                                    nonMapMarkersInQuestArrays.Add(
                                        $"{hostRec.EditorID ?? hostRt}[{idx}] -> {FormatRuntimeId(item.Object.FormKey)} ({target.ResolvedEditorId ?? "-"}, base={baseDesc})");
                                }
                            }
                        }
                    }
                    propList.Add(new ScriptPropertyEntry
                    {
                        Name = prop.Name,
                        Kind = $"ObjectList[{listProp.Objects.Count}]",
                        DeclaredPscType = declType,
                        Targets = targets,
                    });
                }
                else
                {
                    if (prop is IScriptIntPropertyGetter ip2 && ip2.Data > 0)
                        vmadInts[prop.Name] = (uint)ip2.Data;
                    else if (prop is IScriptStringPropertyGetter sp2 && !string.IsNullOrWhiteSpace(sp2.Data))
                        vmadStrs[prop.Name] = sp2.Data;
                    else if (prop is IScriptIntListPropertyGetter ilp)
                        vmadIntLists[prop.Name] = ilp.Data.Where(v => v > 0).Select(v => (uint)v).ToList();
                    else if (prop is IScriptStringListPropertyGetter slp)
                        vmadStrLists[prop.Name] = slp.Data.ToList();

                    string val = prop switch
                    {
                        IScriptIntPropertyGetter ip => ip.Data.ToString(CultureInfo.InvariantCulture),
                        IScriptFloatPropertyGetter fp => fp.Data.ToString("G", CultureInfo.InvariantCulture),
                        IScriptBoolPropertyGetter bp => bp.Data ? "true" : "false",
                        IScriptStringPropertyGetter sp => sp.Data ?? "",
                        IScriptIntListPropertyGetter il => $"[{il.Data.Count} ints]",
                        IScriptFloatListPropertyGetter fl => $"[{fl.Data.Count} floats]",
                        IScriptStringListPropertyGetter sl => $"[{sl.Data.Count} strings]",
                        IScriptBoolListPropertyGetter bl => $"[{bl.Data.Count} bools]",
                        _ => prop.GetType().Name.Replace("BinaryOverlay", ""),
                    };
                    propList.Add(new ScriptPropertyEntry
                    {
                        Name = prop.Name,
                        Kind = prop.GetType().Name.Replace("Script", "").Replace("PropertyBinaryOverlay", ""),
                        DeclaredPscType = declType,
                        Value = val,
                    });
                }

                ScriptObjectTarget AnalyzeObjectTarget(int? idx, FormKey fk, short aliasIdx)
                {
                    var flags = new List<string>();
                    RecordMeta? meta = fk.IsNull ? null : ResolveMeta(fk);
                    string targetPlugin = fk.IsNull ? "None" : fk.ModKey.FileName.String;
                    string rt = FormatRuntimeId(fk);

                    if (fk.IsNull)
                    {
                        flags.Add("none_property");
                        report.ScriptBindings.NonePropertyCount++;
                    }
                    else
                    {
                        var acc = GetAcc(fk);
                        acc.ReferencedByPlugins.Add(pluginFile);
                        if (acc.ReferenceSites.Count < 40)
                            acc.ReferenceSites.Add($"{pluginFile}:VMAD:{sname}.{prop.Name}{(idx.HasValue ? $"[{idx}]" : "")}@{hostRt}");

                        if (meta == null)
                        {
                            flags.Add("unresolved_form");
                            report.ScriptBindings.UnresolvedCount++;
                        }
                        if (fk.ModKey != hostMod.ModKey)
                        {
                            flags.Add("cross_plugin");
                            report.ScriptBindings.CrossPluginCount++;
                            int hostWeight = OrderWeight(slotByMod.GetValueOrDefault(hostMod.ModKey));
                            bool masterValidAndPrior = declaredMasters.Contains(fk.ModKey)
                                && slotByMod.TryGetValue(fk.ModKey, out var targetSlot)
                                && targetSlot != "UNLISTED_FULL"
                                && !(hostWeight >= 0 && OrderWeight(targetSlot) >= 0 && OrderWeight(targetSlot) > hostWeight);
                            if (!masterValidAndPrior)
                            {
                                flags.Add("missing_master_for_cross_plugin");
                                report.ScriptBindings.MissingMasterCrossPluginCount++;
                            }
                        }
                        if (meta != null && declType != null && !IsCompatiblePscType(declType, meta.TypeName, pscByScript))
                        {
                            flags.Add($"wrong_type(declared={declType},actual={meta.TypeName})");
                            report.ScriptBindings.WrongTypeCount++;
                        }
                    }

                    if (flags.Contains("none_property") || flags.Contains("unresolved_form")
                        || flags.Contains("missing_master_for_cross_plugin")
                        || flags.Any(f => f.StartsWith("wrong_type", StringComparison.Ordinal))
                        || (flags.Contains("cross_plugin") && !fk.ModKey.FileName.String.Equals("Starfield.esm", StringComparison.OrdinalIgnoreCase)))
                    {
                        report.ScriptBindings.FlaggedBindings.Add(new ScriptBindingEntry
                        {
                            Plugin = pluginFile,
                            HostFormKey = hostFk,
                            HostEditorId = hostRec.EditorID,
                            Context = context,
                            ScriptName = sname,
                            PropertyName = prop.Name,
                            DeclaredPscType = declType,
                            Index = idx,
                            TargetFormKey = fk.IsNull ? "Null" : fk.ToString(),
                            TargetRuntimeId = rt,
                            TargetPlugin = targetPlugin,
                            ResolvedType = meta?.TypeName,
                            ResolvedEditorId = meta?.EditorId,
                            Flags = flags,
                        });
                    }

                    return new ScriptObjectTarget
                    {
                        Index = idx,
                        FormKey = fk.IsNull ? "Null" : fk.ToString(),
                        RuntimeId = rt,
                        Alias = aliasIdx,
                        ResolvedType = meta?.TypeName,
                        ResolvedEditorId = meta?.EditorId,
                        TargetPlugin = targetPlugin,
                        Flags = flags,
                    };
                }
            }

            // (d) Detect declared Auto properties absent from VMAD (from .psc, or .pex fallback)
            var unboundNames = new List<string>();
            if (psc != null)
            {
                foreach (var pd in psc.PropertyDecls)
                {
                    if (!pd.IsAuto || boundPropNames.Contains(pd.Name)) continue;
                    unboundNames.Add($"{pd.Name}:{pd.Type}{(pd.HasDefault ? "(default)" : "")}");
                    report.ScriptBindings.UnboundAutoPropertyCount++;
                    report.ScriptBindings.UnboundAutoBindings.Add(new UnboundAutoPropertyEntry
                    {
                        Plugin = pluginFile,
                        HostFormKey = hostFk,
                        HostRuntimeId = hostRt,
                        HostEditorId = hostRec.EditorID,
                        ScriptName = sname,
                        PropertyName = pd.Name,
                        DeclaredType = pd.Type,
                        IsConst = pd.IsConst,
                        HasDefault = pd.HasDefault,
                        IsObjectType = !PrimitivePapyrusTypes.Contains(pd.Type),
                        Source = "psc",
                    });
                }
            }
            else if (pexEntry.Meta != null)
            {
                foreach (var pp in pexEntry.Meta.Properties)
                {
                    if (!pp.IsAuto || boundPropNames.Contains(pp.Name)) continue;
                    unboundNames.Add($"{pp.Name}:{pp.Type}");
                    report.ScriptBindings.UnboundAutoPropertyCount++;
                    report.ScriptBindings.UnboundAutoBindings.Add(new UnboundAutoPropertyEntry
                    {
                        Plugin = pluginFile,
                        HostFormKey = hostFk,
                        HostRuntimeId = hostRt,
                        HostEditorId = hostRec.EditorID,
                        ScriptName = sname,
                        PropertyName = pp.Name,
                        DeclaredType = pp.Type,
                        IsConst = false,
                        HasDefault = false,
                        IsObjectType = !PrimitivePapyrusTypes.Contains(pp.Type),
                        Source = "pex",
                    });
                }
            }

            // (a) Resolve VMAD + local-variable + helper-function GetFormFromFile calls
            if (psc != null)
            {
                ResolveScriptGetFormCalls(
                    psc, pluginFile, vmadInts, vmadStrs, vmadIntLists, vmadStrLists,
                    loadedPluginNames, GetAcc, report, unresolvedGetFormDedup);
            }

            report.ScriptBindings.AllScripts.Add(new ScriptSummaryEntry
            {
                Plugin = pluginFile,
                HostFormKey = hostFk,
                HostRuntimeId = hostRt,
                HostType = hostType,
                HostEditorId = hostRec.EditorID,
                Context = context,
                ScriptName = sname,
                PropertyCount = propList.Count,
                UnboundAutoPropertyCount = unboundNames.Count,
                UnboundAutoProperties = unboundNames,
                Properties = propList,
            });
        }

        // Walk VMAD on all records in our plugins
        foreach (var mod in ourMods)
        {
            foreach (var rec in mod.EnumerateMajorRecords())
            {
                if (rec is IHaveVirtualMachineAdapterGetter hvma && hvma.VirtualMachineAdapter != null)
                {
                    var vma = hvma.VirtualMachineAdapter;
                    foreach (var se in vma.Scripts)
                        InspectScriptEntry(mod, rec, "record_script", se);

                    if (vma is IQuestAdapterGetter qa)
                    {
                        if (!string.IsNullOrWhiteSpace(qa.Script?.Name))
                            InspectScriptEntry(mod, rec, "quest_fragment", qa.Script);
                        foreach (var al in qa.Aliases)
                            foreach (var se in al.Scripts)
                                InspectScriptEntry(mod, rec, $"quest_alias:{al.Property.Name}", se);
                    }
                    else if (vma is IPackageAdapterGetter pa && pa.ScriptFragments?.Script != null && !string.IsNullOrWhiteSpace(pa.ScriptFragments.Script.Name))
                        InspectScriptEntry(mod, rec, "package_fragment", pa.ScriptFragments.Script);
                    else if (vma is IDialogResponsesAdapterGetter da && da.ScriptFragments?.Script != null && !string.IsNullOrWhiteSpace(da.ScriptFragments.Script.Name))
                        InspectScriptEntry(mod, rec, "dialog_fragment", da.ScriptFragments.Script);
                    else if (vma is ISceneAdapterGetter sa && sa.ScriptFragments?.Script != null && !string.IsNullOrWhiteSpace(sa.ScriptFragments.Script.Name))
                        InspectScriptEntry(mod, rec, "scene_fragment", sa.ScriptFragments.Script);
                    else if (vma is IPerkAdapterGetter pka && pka.ScriptFragments?.Script != null && !string.IsNullOrWhiteSpace(pka.ScriptFragments.Script.Name))
                        InspectScriptEntry(mod, rec, "perk_fragment", pka.ScriptFragments.Script);
                }
            }
        }

        // Flag attached VMAD scripts that have no active .pex in scanned BA2s/loose Scripts
        if (report.InstalledScripts.ArchivesScanned.Count > 0)
        {
            var missingPex = new List<string>();
            foreach (string sname in attachedScriptsByMod.Keys.OrderBy(x => x, StringComparer.OrdinalIgnoreCase))
            {
                if (installedPexByScript.TryGetValue(sname, out var entry))
                {
                    if (!entry.ArchiveActive)
                        missingPex.Add($"{sname} (only in inactive archive {entry.Archive})");
                }
                else if (pscByScript.ContainsKey(sname))
                {
                    missingPex.Add($"{sname} (repo .psc exists; no .pex in scanned archives)");
                }
            }
            report.InstalledScripts.VmadScriptsMissingActivePex.AddRange(missingPex);
        }

        // Also resolve helper library scripts (like static libraries without VMAD attachment)
        foreach (var kv in pscByScript)
        {
            if (attachedScriptsByMod.ContainsKey(kv.Key)) continue;
            if (kv.Key.Equals("FO4SF_Placement", StringComparison.OrdinalIgnoreCase))
            {
                ResolveScriptGetFormCalls(
                    kv.Value, "FO4SFNewGame.esm",
                    new Dictionary<string, uint>(StringComparer.OrdinalIgnoreCase),
                    new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase),
                    new Dictionary<string, List<uint>>(StringComparer.OrdinalIgnoreCase),
                    new Dictionary<string, List<string>>(StringComparer.OrdinalIgnoreCase),
                    loadedPluginNames, GetAcc, report, unresolvedGetFormDedup);
            }
        }

        // Populate LoadOrder & OfficialPlugins headers
        foreach (var mod in ourMods)
        {
            var info = modInfoByKey[mod.ModKey];
            var masters = mod.ModHeader.MasterReferences.Select(m => m.Master.FileName.String).ToList();
            report.LoadOrder.Add(new PluginHeaderInfo
            {
                Plugin = info.Name,
                Category = info.Category,
                SlotHex = slotByMod[mod.ModKey],
                MasterStyle = info.Style.ToString(),
                RawHeaderFlags = $"0x{info.Flags:X8}",
                SizeBytes = info.Size,
                Sha256 = BinaryInspectors.Sha256HexFile(info.Path),
                Masters = masters,
                MissingOrLateMasters = FindBadMasters(mod.ModKey, masters, slotByMod),
                DefiningRecords = definedCountByMod.GetValueOrDefault(mod.ModKey),
                OverrideRecords = overrideCountByMod.GetValueOrDefault(mod.ModKey),
            });
        }
        foreach (var mod in officialMods)
        {
            var info = modInfoByKey[mod.ModKey];
            report.OfficialPlugins.Add(new PluginHeaderInfo
            {
                Plugin = info.Name,
                Category = info.Category,
                SlotHex = slotByMod[mod.ModKey],
                MasterStyle = info.Style.ToString(),
                RawHeaderFlags = $"0x{info.Flags:X8}",
                SizeBytes = info.Size,
                Masters = mod.ModHeader.MasterReferences.Select(m => m.Master.FileName.String).ToList(),
            });
        }

        // (f) Preload raw binary subrecord snapshots for WRLD, CELL, LCTN overrides
        var rawTargetsByMod = new Dictionary<ModKey, HashSet<(string Sig, FormKey Key)>>();
        void RequestRaw(ModKey mk, string sig, FormKey fk)
        {
            if (!rawTargetsByMod.TryGetValue(mk, out var set))
            {
                set = new HashSet<(string, FormKey)>();
                rawTargetsByMod[mk] = set;
            }
            set.Add((sig, fk));
        }
        foreach (var mod in ourMods)
        {
            foreach (var rec in overridesByMod[mod.ModKey])
            {
                string? sig = GetRawSubrecordSig(rec);
                if (sig == null) continue;
                RequestRaw(mod.ModKey, sig, rec.FormKey);
                RequestRaw(rec.FormKey.ModKey, sig, rec.FormKey);
            }
        }
        var rawSnapshotsByMod = new Dictionary<ModKey, Dictionary<(string Sig, FormKey Key), RawRecordSnapshot>>();
        foreach (var (mk, targets) in rawTargetsByMod)
        {
            if (modInfoByKey.TryGetValue(mk, out var info))
                rawSnapshotsByMod[mk] = BinaryInspectors.ReadTargetedRawRecords(info.Path, targets);
        }

        // Section 1: Overrides (with full field + raw subrecord diff for WRLD/CELL/LCTN and numeric NAVI diff)
        foreach (var mod in ourMods)
        {
            foreach (var rec in overridesByMod[mod.ModKey])
            {
                string targetOwner = rec.FormKey.ModKey.FileName;
                bool isOfficial = officialModKeys.Contains(rec.FormKey.ModKey);
                RawRecordSnapshot? beforeRaw = null;
                RawRecordSnapshot? afterRaw = null;
                string? sig = GetRawSubrecordSig(rec);
                if (sig != null)
                {
                    if (rawSnapshotsByMod.TryGetValue(rec.FormKey.ModKey, out var origMap))
                        origMap.TryGetValue((sig, rec.FormKey), out beforeRaw);
                    if (rawSnapshotsByMod.TryGetValue(mod.ModKey, out var ovrMap))
                        ovrMap.TryGetValue((sig, rec.FormKey), out afterRaw);
                }

                var diffResult = DescribeOverrideDiff(rec, officialCache, definingOurRecords, beforeRaw, afterRaw, FormatRuntimeId);
                var entry = new OverrideEntry
                {
                    Plugin = mod.ModKey.FileName.String,
                    FormKey = rec.FormKey.ToString(),
                    RuntimeId = FormatRuntimeId(rec.FormKey),
                    RecordType = rec.Registration.ClassType.Name,
                    EditorId = rec.EditorID,
                    TargetOwner = targetOwner,
                    Changes = diffResult.Changes,
                    HeaderSubrecordsByteIdentical = diffResult.HeaderByteIdentical,
                    SubrecordDiffs = diffResult.SubrecordDiffs,
                    ChildCountChanges = diffResult.ChildCountChanges,
                    NaviSummary = diffResult.NaviSummary,
                };
                if (isOfficial)
                {
                    report.Overrides.OfficialOverrides.Add(entry);
                    report.Overrides.OfficialOverrideCount++;
                    report.Overrides.ByPlugin[mod.ModKey.FileName.String] =
                        report.Overrides.ByPlugin.GetValueOrDefault(mod.ModKey.FileName.String) + 1;
                }
                else if (ourModKeys.Contains(rec.FormKey.ModKey))
                {
                    report.Overrides.OurCrossPluginOverrides.Add(entry);
                    report.Overrides.OurCrossPluginOverrideCount++;
                }
            }
        }

        // Section 5: Persistent references (e: deduplicated by distinct FormKey; g: geometry-only frame)
        var persistentByFk = new Dictionary<FormKey, PersistentRefEntry>();
        var persistentOverridesByFk = new Dictionary<FormKey, List<string>>();
        var persistentOrder = new List<FormKey>();

        foreach (var mod in ourMods)
        {
            void AddPersistent(IPlacedGetter placed, ICellGetter cell, IWorldspaceGetter? wrld)
            {
                bool isOvr = placed.FormKey.ModKey != mod.ModKey;
                report.PersistentReferences.TotalPersistentRecordsIncludingOverrides++;
                report.PersistentReferences.ByPluginIncludingOverrides[mod.ModKey.FileName.String] =
                    report.PersistentReferences.ByPluginIncludingOverrides.GetValueOrDefault(mod.ModKey.FileName.String) + 1;

                if (isOvr)
                {
                    report.PersistentReferences.OverridePersistentRefCount++;
                    if (!persistentOverridesByFk.TryGetValue(placed.FormKey, out var olist))
                    {
                        olist = new List<string>();
                        persistentOverridesByFk[placed.FormKey] = olist;
                    }
                    if (!olist.Contains(mod.ModKey.FileName.String, StringComparer.OrdinalIgnoreCase))
                        olist.Add(mod.ModKey.FileName.String);
                }

                FormKey? baseFk = null;
                string? baseType = null;
                string? baseEdid = null;
                bool isMapMarker = false;
                string? xtel = null;
                P3Float pos = default;
                P3Float rot = default;

                if (placed is IPlacedObjectGetter po)
                {
                    baseFk = po.Base.FormKey;
                    pos = po.Position;
                    rot = po.Rotation;
                    isMapMarker = baseFk == sfMapMarkerBase;
                    if (po.TeleportDestination != null && !po.TeleportDestination.Door.IsNull)
                        xtel = $"{po.TeleportDestination.Door.FormKey} pos=({po.TeleportDestination.Position.X:F1},{po.TeleportDestination.Position.Y:F1},{po.TeleportDestination.Position.Z:F1}) flags={po.TeleportDestination.Flags}";
                }
                else if (placed is IPlacedNpcGetter pn)
                {
                    baseFk = pn.Base.FormKey;
                    pos = pn.Position;
                    rot = pn.Rotation;
                }
                if (baseFk.HasValue && !baseFk.Value.IsNull)
                {
                    var bm = ResolveMeta(baseFk.Value);
                    baseType = bm?.TypeName;
                    baseEdid = bm?.EditorId;
                }

                // (g) Classify purely by geometry — never infer runtime frame from plugin name!
                string frame = ClassifyCoordBox(wrld, pos);
                int scriptCnt = (placed is IHaveVirtualMachineAdapterGetter hv && hv.VirtualMachineAdapter != null)
                    ? hv.VirtualMachineAdapter.Scripts.Count : 0;
                bool disabled = (placed.MajorRecordFlagsRaw & 0x0800) != 0;

                if (!persistentByFk.ContainsKey(placed.FormKey))
                    persistentOrder.Add(placed.FormKey);

                string definedIn = placed.FormKey.ModKey.FileName.String;
                var ovrList = persistentOverridesByFk.TryGetValue(placed.FormKey, out var ol)
                    ? new List<string>(ol)
                    : new List<string>();

                // Keep winning record entry per distinct FormKey
                var prefEntry = new PersistentRefEntry
                {
                    Plugin = mod.ModKey.FileName.String,
                    DefinedIn = definedIn,
                    OverriddenIn = ovrList,
                    FormKey = placed.FormKey.ToString(),
                    RuntimeId = FormatRuntimeId(placed.FormKey),
                    IsOverride = isOvr,
                    EditorId = placed.EditorID,
                    RecordKind = placed is IPlacedNpcGetter ? "ACHR" : "REFR",
                    BaseFormKey = baseFk?.ToString(),
                    BaseType = baseType,
                    BaseEditorId = baseEdid,
                    CellFormKey = cell.FormKey.ToString(),
                    CellEditorId = cell.EditorID,
                    WorldspaceFormKey = wrld?.FormKey.ToString(),
                    WorldspaceEditorId = wrld?.EditorID ?? "Interior",
                    Position = new[] { pos.X, pos.Y, pos.Z },
                    Rotation = new[] { rot.X, rot.Y, rot.Z },
                    Frame = frame,
                    InitiallyDisabled = disabled,
                    IsMapMarker = isMapMarker,
                    TeleportDest = xtel,
                    ScriptCount = scriptCnt,
                };
                persistentByFk[placed.FormKey] = prefEntry;
            }

            foreach (var blk in mod.Cells.Records)
                foreach (var sub in blk.SubBlocks)
                    foreach (var cell in sub.Cells)
                        foreach (var p in cell.Persistent)
                            AddPersistent(p, cell, null);

            foreach (var w in mod.Worldspaces)
            {
                if (w.TopCell != null)
                    foreach (var p in w.TopCell.Persistent)
                        AddPersistent(p, w.TopCell, w);
                foreach (var blk in w.SubCells)
                    foreach (var sub in blk.Items)
                        foreach (var cell in sub.Items)
                            foreach (var p in cell.Persistent)
                                AddPersistent(p, cell, w);
            }
        }

        foreach (var fk in persistentOrder)
        {
            var entry = persistentByFk[fk];
            report.PersistentReferences.Refs.Add(entry);
            report.PersistentReferences.TotalPersistentRefs++;
            report.PersistentReferences.ByPlugin[entry.DefinedIn] =
                report.PersistentReferences.ByPlugin.GetValueOrDefault(entry.DefinedIn) + 1;
            report.PersistentReferences.ByCellDistinct[entry.CellFormKey] =
                report.PersistentReferences.ByCellDistinct.GetValueOrDefault(entry.CellFormKey) + 1;
            report.PersistentReferences.ByFrame[entry.Frame] =
                report.PersistentReferences.ByFrame.GetValueOrDefault(entry.Frame) + 1;
        }

        // Section 2: Shared records + focus forms + map markers
        var focusSpecs = new (string Label, ModKey Mod, uint LocalId)[]
        {
            ("040A775B Vault 111 MapMarker", ModKey.FromFileName("FO4TerrainCore.esm"), 0x0A775B),
            ("040A775C Concord MapMarker", ModKey.FromFileName("FO4TerrainCore.esm"), 0x0A775C),
            ("04000800 CommonwealthAnchor", ModKey.FromFileName("FO4TerrainCore.esm"), 0x000800),
            ("0B000827 NewGame DiscoveryMarker", ModKey.FromFileName("FO4SFNewGame.esm"), 0x000827),
            ("04005A77 Surface Cog Ref", ModKey.FromFileName("FO4TerrainCore.esm"), 0x005A77),
            ("040A2D4B Surface Cog Base Activator", ModKey.FromFileName("FO4TerrainCore.esm"), 0x0A2D4B),
            ("02001618 Port Exit Lift Ref", ModKey.FromFileName("FO4Port.esm"), 0x001618),
            ("0200E0E6 Port Exit Lift Base Activator", ModKey.FromFileName("FO4Port.esm"), 0x00E0E6),
            ("0200DEF9 Vault Gear Door Base", ModKey.FromFileName("FO4Port.esm"), 0x00DEF9),
            ("09000801 PlayerCryoPodRef", ModKey.FromFileName("FO4SFVaultPod.esm"), 0x000801),
            ("0B000819 GearDoorConsoleRef", ModKey.FromFileName("FO4SFNewGame.esm"), 0x000819),
            ("0B00080F PipboyCorpsePickupRef", ModKey.FromFileName("FO4SFNewGame.esm"), 0x00080F),
            ("0A000811 CodsworthRef", ModKey.FromFileName("FO4SFMission.esm"), 0x000811),
            ("110008F2 Landing Area Marker", ModKey.FromFileName("FO4SFMapMarkers.esm"), 0x0008F2),
        };

        SharedRecordEntry BuildSharedEntry(FormKey fk, string? label, TargetTouchAccumulator? acc, bool isFocus)
        {
            var meta = ResolveMeta(fk);
            var touched = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (acc != null)
            {
                if (acc.DefinedIn != null) touched.Add(acc.DefinedIn);
                foreach (var x in acc.OverriddenIn) touched.Add(x);
                foreach (var x in acc.ReferencedByPlugins) touched.Add(x);
                foreach (var x in acc.ScriptGetFormPlugins) touched.Add(x);
            }
            string? detail = null;
            if (persistentByFk.TryGetValue(fk, out var pref))
            {
                detail = $"persistent=True cell={pref.CellFormKey}({pref.CellEditorId ?? "-"}) world={pref.WorldspaceEditorId} base={pref.BaseFormKey}({pref.BaseEditorId ?? "-"}) pos=({pref.Position[0]:F2},{pref.Position[1]:F2},{pref.Position[2]:F2}) coord_box={pref.Frame}";
            }
            else if (label != null && definingOurRecords.TryGetValue(fk, out var dRec) && dRec is IPlacedObjectGetter tpo)
            {
                ICellGetter? parentCell = null;
                if (fullCache.TryResolveSimpleContext<IPlacedObjectGetter>(fk, out var sCtx))
                    parentCell = sCtx.Parent?.Record as ICellGetter;
                var bMeta = ResolveMeta(tpo.Base.FormKey);
                detail = $"persistent=False(temporary) cell={parentCell?.FormKey}({parentCell?.EditorID ?? "-"}) base={tpo.Base.FormKey}({bMeta?.EditorId ?? "-"}) pos=({tpo.Position.X:F2},{tpo.Position.Y:F2},{tpo.Position.Z:F2})";
            }
            var sites = acc == null
                ? new List<string>()
                : (isFocus ? acc.ReferenceSites.Distinct().ToList() : acc.ReferenceSites.Distinct().Take(30).ToList());
            return new SharedRecordEntry
            {
                Label = label,
                FormKey = fk.ToString(),
                RuntimeId = FormatRuntimeId(fk),
                ResolvedType = meta?.TypeName,
                EditorId = meta?.EditorId,
                Name = meta?.Name,
                Detail = detail,
                DefinedIn = acc?.DefinedIn ?? (officialModKeys.Contains(fk.ModKey) ? (string?)fk.ModKey.FileName.String : null),
                OverriddenIn = acc?.OverriddenIn.OrderBy(x => x).ToList() ?? new(),
                ReferencedByPlugins = acc?.ReferencedByPlugins.OrderBy(x => x).ToList() ?? new(),
                ScriptGetFormPlugins = acc?.ScriptGetFormPlugins.OrderBy(x => x).ToList() ?? new(),
                PluginTouchCount = touched.Count,
                ReferenceSites = sites,
            };
        }

        foreach (var (lbl, mk, lid) in focusSpecs)
        {
            var fk = new FormKey(mk, lid);
            targetTouches.TryGetValue(fk, out var acc);
            report.SharedRecords.FocusForms.Add(BuildSharedEntry(fk, lbl, acc, isFocus: true));
        }

        foreach (var kv in targetTouches.OrderBy(k => k.Key.ModKey.FileName.String).ThenBy(k => k.Key.ID))
        {
            var entry = BuildSharedEntry(kv.Key, null, kv.Value, isFocus: false);
            if (entry.PluginTouchCount > 1)
                report.SharedRecords.Shared.Add(entry);
        }
        report.SharedRecords.AllSharedCount = report.SharedRecords.Shared.Count;

        // MapMarker inventory
        int coreMarkers = 0, mmOwn = 0, otherMarkers = 0;
        foreach (var (mk, isOvr, _) in mapMarkerRefs)
        {
            if (!isOvr)
            {
                if (mk.FileName.String.Equals("FO4TerrainCore.esm", StringComparison.OrdinalIgnoreCase)) coreMarkers++;
                else if (mk.FileName.String.Equals("FO4SFMapMarkers.esm", StringComparison.OrdinalIgnoreCase)) mmOwn++;
                else otherMarkers++;
            }
        }
        var winningMarkerByFk = new Dictionary<FormKey, (ModKey Mod, bool IsOvr, IPlacedObjectGetter Ref)>();
        foreach (var item in mapMarkerRefs)
            winningMarkerByFk[item.Ref.FormKey] = item;

        foreach (var (_, _, po) in winningMarkerByFk.Values.OrderBy(x => FormatRuntimeId(x.Ref.FormKey)))
        {
            var fk = po.FormKey;
            questMarkerAssignments.TryGetValue(fk, out var qOwners);
            targetTouches.TryGetValue(fk, out var acc);
            var otherRefs = acc == null
                ? new List<string>()
                : acc.ScriptGetFormPlugins.Select(p => $"GetForm:{p}")
                    .Concat(acc.ReferenceSites.Where(s => !s.Contains("FO4SF_MapMarkers.Markers")))
                    .Distinct().ToList();
            report.SharedRecords.MapMarkerInventory.Markers.Add(new MapMarkerDetail
            {
                FormKey = fk.ToString(),
                RuntimeId = FormatRuntimeId(fk),
                Plugin = fk.ModKey.FileName.String,
                EditorId = po.EditorID,
                MarkerName = po.MapMarker?.Name?.String,
                Flags = po.MapMarker?.Flags.ToString(),
                Position = new[] { po.Position.X, po.Position.Y, po.Position.Z },
                QuestOwners = qOwners ?? new(),
                OtherScriptRefs = otherRefs,
            });
        }
        int mapMarkersQuestCount = allOurQuests.Count(x => x.Mod.FileName.String.Equals("FO4SFMapMarkers.esm", StringComparison.OrdinalIgnoreCase));
        report.SharedRecords.MapMarkerInventory.Markers.Sort((a, b) => string.CompareOrdinal(a.RuntimeId, b.RuntimeId));
        report.SharedRecords.MapMarkerInventory.CoreMarkerCount = coreMarkers;
        report.SharedRecords.MapMarkerInventory.MapMarkersPluginOwnCount = mmOwn;
        report.SharedRecords.MapMarkerInventory.MapMarkersQuestCount = mapMarkersQuestCount;
        report.SharedRecords.MapMarkerInventory.TotalQuestArraySlots = totalQuestArraySlots;
        report.SharedRecords.MapMarkerInventory.OtherPluginMarkerCount = otherMarkers;
        report.SharedRecords.MapMarkerInventory.NonMapMarkersInQuestArrays.AddRange(nonMapMarkersInQuestArrays);

        // Section 4: Unprompted execution (our quests + official ESM SGE quest counts)
        var startupFk = new FormKey(ModKey.FromFileName("Starfield.esm"), StartupQuestDoId);
        foreach (var ovr in report.Overrides.OfficialOverrides)
        {
            if (ovr.FormKey == startupFk.ToString())
                report.UnpromptedExecution.StartupQuestOverride = $"{ovr.Plugin}: {string.Join("; ", ovr.Changes)}";
        }
        foreach (var (mk, q) in allOurQuests)
        {
            bool sge = q.Data?.Flags.HasFlag(Quest.Flag.StartGameEnabled) == true;
            bool isStartupTarget = report.UnpromptedExecution.StartupQuestOverride?.Contains(q.FormKey.ToString(), StringComparison.OrdinalIgnoreCase) == true
                || (q.EditorID != null && report.UnpromptedExecution.StartupQuestOverride?.Contains(q.EditorID, StringComparison.OrdinalIgnoreCase) == true);
            if (!sge && !isStartupTarget) continue;

            var qScripts = q.VirtualMachineAdapter?.Scripts.Select(s => s.Name ?? "").Where(s => s != "").ToList() ?? new();
            var aScripts = q.VirtualMachineAdapter?.Aliases
                .SelectMany(a => a.Scripts.Select(s => $"{a.Property.Name}:{s.Name}"))
                .ToList() ?? new();

            report.UnpromptedExecution.StartGameEnabledQuests.Add(new StartQuestEntry
            {
                Plugin = mk.FileName.String,
                FormKey = q.FormKey.ToString(),
                RuntimeId = FormatRuntimeId(q.FormKey),
                EditorId = q.EditorID,
                Name = q.Name?.String,
                Flags = q.Data?.Flags.ToString() ?? "None",
                Scripts = qScripts,
                AliasScripts = aScripts,
                StageCount = q.Stages.Count,
            });
        }

        // Official ESM StartGameEnabled quest inventory (all loaded official ESMs)
        int officialSgeTotal = 0;
        foreach (var omod in officialMods)
        {
            var info = modInfoByKey[omod.ModKey];
            int totalQ = 0;
            var sgeList = new List<OfficialSgeQuestEntry>();
            foreach (var q in omod.Quests)
            {
                totalQ++;
                if (q.Data?.Flags.HasFlag(Quest.Flag.StartGameEnabled) == true)
                {
                    sgeList.Add(new OfficialSgeQuestEntry
                    {
                        FormKey = q.FormKey.ToString(),
                        RuntimeId = FormatRuntimeId(q.FormKey),
                        EditorId = q.EditorID,
                        Name = q.Name?.String,
                        Flags = q.Data.Flags.ToString(),
                    });
                }
            }
            officialSgeTotal += sgeList.Count;
            report.UnpromptedExecution.OfficialSgeByPlugin.Add(new OfficialSgePluginSummary
            {
                Plugin = info.Name,
                Category = info.Category,
                SlotHex = slotByMod[omod.ModKey],
                TotalQuests = totalQ,
                SgeQuests = sgeList.Count,
                Quests = sgeList,
            });
        }
        report.UnpromptedExecution.OfficialSgeQuestTotal = officialSgeTotal;

        foreach (var psc in pscByScript.Values.Where(p => p.Hooks.Count > 0).OrderBy(p => p.ScriptName, StringComparer.OrdinalIgnoreCase))
        {
            scriptAttachments.TryGetValue(psc.ScriptName, out var att);
            var entry = new UnpromptedScriptEntry
            {
                ScriptName = psc.ScriptName,
                PscPath = psc.RelPath,
                AttachedTo = att ?? new(),
                Hooks = psc.Hooks,
            };
            if (att != null && att.Count > 0)
                report.UnpromptedExecution.AttachedUnpromptedScripts.Add(entry);
            else
                report.UnpromptedExecution.UnattachedRepoScriptsWithHooks.Add(entry);
        }

        // Section 6: Starfield leftovers
        int offLscrTotal = 0, offLscrUncond = 0;
        foreach (var mod in officialMods.Concat(ourMods))
        {
            var info = modInfoByKey[mod.ModKey];
            int total = 0, uncond = 0, cond = 0, ovrByOurs = 0;
            foreach (var ls in mod.LoadScreens)
            {
                total++;
                if (ls.Conditions.Count == 0) uncond++; else cond++;
                if (officialModKeys.Contains(mod.ModKey) && ourLscrTargets.Contains(ls.FormKey)) ovrByOurs++;
            }
            if (officialModKeys.Contains(mod.ModKey))
            {
                offLscrTotal += total;
                offLscrUncond += uncond;
            }
            if (total > 0 || officialModKeys.Contains(mod.ModKey))
            {
                report.StarfieldLeftovers.LscrByPlugin.Add(new LscrPluginCount
                {
                    Plugin = info.Name,
                    Category = info.Category,
                    Total = total,
                    Unconditional = uncond,
                    Conditioned = cond,
                    OverriddenByOurs = ovrByOurs,
                });
            }
        }
        report.StarfieldLeftovers.OfficialLscrTotal = offLscrTotal;
        report.StarfieldLeftovers.OfficialLscrUnconditional = offLscrUncond;

        foreach (var (mk, isOvr, loc) in ourLocations)
        {
            report.StarfieldLeftovers.Locations.Add(new NamedRecordInfo
            {
                Plugin = mk.FileName.String,
                FormKey = loc.FormKey.ToString(),
                RuntimeId = FormatRuntimeId(loc.FormKey),
                IsOverride = isOvr,
                EditorId = loc.EditorID,
                Name = loc.Name?.String,
                Detail = $"LCSR={loc.MasterSpecialReferences?.Count ?? 0}",
            });
        }
        foreach (var (mk, isOvr, w) in ourWorldspaces)
        {
            report.StarfieldLeftovers.Worldspaces.Add(new NamedRecordInfo
            {
                Plugin = mk.FileName.String,
                FormKey = w.FormKey.ToString(),
                RuntimeId = FormatRuntimeId(w.FormKey),
                IsOverride = isOvr,
                EditorId = w.EditorID,
                Name = w.Name?.String,
                Detail = $"Location={w.Location.FormKey} Flags={w.Flags}",
            });
        }
        foreach (var (mk, isOvr, p) in ourPlanets)
        {
            report.StarfieldLeftovers.Planets.Add(new NamedRecordInfo
            {
                Plugin = mk.FileName.String,
                FormKey = p.FormKey.ToString(),
                RuntimeId = FormatRuntimeId(p.FormKey),
                IsOverride = isOvr,
                EditorId = p.EditorID,
                Name = p.Name,
                Detail = $"SurfaceTree={p.SurfaceTree?.FormKey}",
            });
        }
        foreach (var (mk, isOvr, m) in ourMessages)
        {
            string? desc = m.Description?.String;
            if (desc != null && desc.Length > 140) desc = desc[..140] + "...";
            report.StarfieldLeftovers.Messages.Add(new MessageRecordInfo
            {
                Plugin = mk.FileName.String,
                FormKey = m.FormKey.ToString(),
                RuntimeId = FormatRuntimeId(m.FormKey),
                IsOverride = isOvr,
                EditorId = m.EditorID,
                Title = m.Name?.String,
                DescriptionPreview = desc,
                Buttons = m.MenuButtons.Select(b => b.Text?.String ?? "").ToList(),
            });
        }
        foreach (var (mk, isOvr, c) in ourNamedCells.Take(250))
        {
            report.StarfieldLeftovers.CellsNamed.Add(new NamedRecordInfo
            {
                Plugin = mk.FileName.String,
                FormKey = c.FormKey.ToString(),
                RuntimeId = FormatRuntimeId(c.FormKey),
                IsOverride = isOvr,
                EditorId = c.EditorID,
                Name = c.Name?.String,
                Detail = $"Location={c.Location.FormKey} Flags={c.Flags}",
            });
        }

        return report;
    }

    private static void ResolveScriptGetFormCalls(
        PscInfo psc,
        string hostPluginFile,
        Dictionary<string, uint> vmadInts,
        Dictionary<string, string> vmadStrs,
        Dictionary<string, List<uint>> vmadIntLists,
        Dictionary<string, List<string>> vmadStrLists,
        HashSet<string> loadedPluginNames,
        Func<FormKey, TargetTouchAccumulator> getAcc,
        AuditReport report,
        HashSet<string> unresolvedDedup)
    {
        List<string> ResolveStringExpr(string expr, string? fnName, int depth, HashSet<string> visited)
        {
            var found = new List<string>();
            if (depth > 6 || string.IsNullOrWhiteSpace(expr)) return found;
            expr = StripPapyrusCast(expr);
            string vKey = $"S|{fnName ?? ""}|{expr}";
            if (!visited.Add(vKey)) return found;

            if (expr.Length >= 2 && expr[0] == '"' && expr[^1] == '"')
            {
                string s = expr[1..^1];
                if (!string.IsNullOrWhiteSpace(s)) found.Add(s);
                return found;
            }

            var fc = FuncCallExprRe.Match(expr);
            if (fc.Success)
            {
                string callee = fc.Groups[1].Value;
                if (psc.Functions.TryGetValue(callee, out var fnInfo))
                {
                    var allRets = new List<string>();
                    foreach (string retExpr in fnInfo.ReturnExprs.Distinct(StringComparer.OrdinalIgnoreCase))
                        allRets.AddRange(ResolveStringExpr(retExpr, callee, depth + 1, visited));
                    allRets = allRets.Distinct(StringComparer.OrdinalIgnoreCase).ToList();
                    var loadedMatches = allRets.Where(p => loadedPluginNames.Contains(p)).ToList();
                    return loadedMatches.Count > 0 ? loadedMatches : allRets;
                }
                return found;
            }

            var arr = ArrayIndexRe.Match(expr);
            if (arr.Success)
            {
                string arrName = arr.Groups[1].Value;
                string idxExpr = arr.Groups[2].Value.Trim();
                if (vmadStrLists.TryGetValue(arrName, out var sList))
                {
                    if (int.TryParse(idxExpr, NumberStyles.Integer, CultureInfo.InvariantCulture, out int litIdx))
                    {
                        if (litIdx >= 0 && litIdx < sList.Count && !string.IsNullOrWhiteSpace(sList[litIdx]))
                            found.Add(sList[litIdx]);
                    }
                    else
                    {
                        found.AddRange(sList.Where(x => !string.IsNullOrWhiteSpace(x)));
                    }
                }
                return found.Distinct(StringComparer.OrdinalIgnoreCase).ToList();
            }

            if (fnName != null && psc.Functions.TryGetValue(fnName, out var curFn)
                && curFn.LocalAssigns.TryGetValue(expr, out var assigns))
            {
                foreach (var (rhs, isFb) in assigns.Where(a => !a.IsFallback))
                    found.AddRange(ResolveStringExpr(rhs, fnName, depth + 1, visited));
                if (found.Count == 0)
                {
                    foreach (var (rhs, isFb) in assigns.Where(a => a.IsFallback))
                        found.AddRange(ResolveStringExpr(rhs, fnName, depth + 1, visited));
                }
                if (found.Count > 0) return found.Distinct(StringComparer.OrdinalIgnoreCase).ToList();
            }

            if (vmadStrs.TryGetValue(expr, out var vs) && !string.IsNullOrWhiteSpace(vs))
                found.Add(vs);
            else if (psc.StrConsts.TryGetValue(expr, out var sc) && !string.IsNullOrWhiteSpace(sc))
                found.Add(sc);

            return found.Distinct(StringComparer.OrdinalIgnoreCase).ToList();
        }

        List<uint> ResolveIntExpr(string expr, string? fnName, int depth, HashSet<string> visited)
        {
            var found = new List<uint>();
            if (depth > 6 || string.IsNullOrWhiteSpace(expr)) return found;
            expr = StripPapyrusCast(expr);
            string vKey = $"I|{fnName ?? ""}|{expr}";
            if (!visited.Add(vKey)) return found;

            if (TryParseHexOrDec(expr, out uint lit))
            {
                if (lit > 0) found.Add(lit);
                return found;
            }

            var fc = FuncCallExprRe.Match(expr);
            if (fc.Success)
            {
                string callee = fc.Groups[1].Value;
                if (psc.Functions.TryGetValue(callee, out var fnInfo))
                {
                    foreach (string retExpr in fnInfo.ReturnExprs.Distinct(StringComparer.OrdinalIgnoreCase))
                        found.AddRange(ResolveIntExpr(retExpr, callee, depth + 1, visited));
                    return found.Distinct().ToList();
                }
                return found;
            }

            var arr = ArrayIndexRe.Match(expr);
            if (arr.Success)
            {
                string arrName = arr.Groups[1].Value;
                string idxExpr = arr.Groups[2].Value.Trim();
                if (vmadIntLists.TryGetValue(arrName, out var iList))
                {
                    if (int.TryParse(idxExpr, NumberStyles.Integer, CultureInfo.InvariantCulture, out int litIdx))
                    {
                        if (litIdx >= 0 && litIdx < iList.Count && iList[litIdx] > 0)
                            found.Add(iList[litIdx]);
                    }
                    else
                    {
                        found.AddRange(iList.Where(v => v > 0));
                    }
                }
                return found.Distinct().ToList();
            }

            if (fnName != null && psc.Functions.TryGetValue(fnName, out var curFn)
                && curFn.LocalAssigns.TryGetValue(expr, out var assigns))
            {
                foreach (var (rhs, _) in assigns.Where(a => !a.IsFallback))
                    found.AddRange(ResolveIntExpr(rhs, fnName, depth + 1, visited));
                if (found.Count == 0)
                {
                    foreach (var (rhs, _) in assigns.Where(a => a.IsFallback))
                        found.AddRange(ResolveIntExpr(rhs, fnName, depth + 1, visited));
                }
                if (found.Count > 0) return found.Distinct().ToList();
            }

            if (vmadInts.TryGetValue(expr, out var vi) && vi > 0)
                found.Add(vi);
            else if (psc.IntConsts.TryGetValue(expr, out var ic) && ic > 0)
                found.Add(ic);

            return found.Distinct().ToList();
        }

        void RecordSoft(uint localId, string targetPluginName, string idLabel, int lineNo)
        {
            if (!ModKey.TryFromFileName(targetPluginName, out var targetMk)) return;
            var fk = new FormKey(targetMk, localId);
            var acc = getAcc(fk);
            acc.ScriptGetFormPlugins.Add(hostPluginFile);
            string site = $"{hostPluginFile}:GetFormFromFile({idLabel}=0x{localId:X6},{targetPluginName}):{psc.RelPath}:{lineNo}";
            if (!acc.ReferenceSites.Contains(site))
                acc.ReferenceSites.Add(site);
            report.ScriptBindings.ResolvedGetFormCount++;
        }

        foreach (var call in psc.RawGetFormCalls)
        {
            // Paired index list shortcut: GetFormFromFile(ids[i], plugins[i])
            var idArr = ArrayIndexRe.Match(call.IdExpr);
            var plArr = ArrayIndexRe.Match(call.PluginExpr);
            if (idArr.Success && plArr.Success
                && vmadIntLists.TryGetValue(idArr.Groups[1].Value, out var iList)
                && vmadStrLists.TryGetValue(plArr.Groups[1].Value, out var sList)
                && !int.TryParse(idArr.Groups[2].Value.Trim(), out _))
            {
                int n = Math.Min(iList.Count, sList.Count);
                if (n > 0)
                {
                    for (int k = 0; k < n; k++)
                        if (iList[k] > 0 && !string.IsNullOrWhiteSpace(sList[k]))
                            RecordSoft(iList[k], sList[k], $"{idArr.Groups[1].Value}[{k}]", call.Line);
                    continue;
                }
            }

            var resolvedIds = ResolveIntExpr(call.IdExpr, call.EnclosingFunc, 0, new HashSet<string>(StringComparer.OrdinalIgnoreCase));
            var resolvedPlugins = ResolveStringExpr(call.PluginExpr, call.EnclosingFunc, 0, new HashSet<string>(StringComparer.OrdinalIgnoreCase));

            if (resolvedIds.Count > 0 && resolvedPlugins.Count > 0)
            {
                foreach (uint lid in resolvedIds)
                    foreach (string pl in resolvedPlugins)
                        RecordSoft(lid, pl, call.IdExpr, call.Line);
            }
            else
            {
                string reason = (resolvedIds.Count == 0, resolvedPlugins.Count == 0) switch
                {
                    (true, true) => "dynamic_or_unresolvable_id_and_plugin",
                    (true, false) => "dynamic_or_unresolvable_id",
                    _ => "dynamic_or_unresolvable_plugin",
                };
                string dedupKey = $"{hostPluginFile}|{psc.RelPath}|{call.Line}|{call.IdExpr}|{call.PluginExpr}";
                if (unresolvedDedup.Add(dedupKey))
                {
                    report.ScriptBindings.UnresolvedGetFormCount++;
                    report.ScriptBindings.UnresolvedGetFormCalls.Add(new UnresolvedGetFormEntry
                    {
                        Plugin = hostPluginFile,
                        ScriptName = psc.ScriptName,
                        PscPath = psc.RelPath,
                        Line = call.Line,
                        IdExpr = call.IdExpr,
                        PluginExpr = call.PluginExpr,
                        Reason = reason,
                    });
                }
            }
        }
    }

    private static string? GetRawSubrecordSig(IMajorRecordGetter rec) => rec switch
    {
        IWorldspaceGetter => "WRLD",
        ICellGetter => "CELL",
        ILocationGetter => "LCTN",
        _ => null,
    };

    private static List<string> FindBadMasters(ModKey modKey, List<string> masters, Dictionary<ModKey, string> slotByMod)
    {
        var bad = new List<string>();
        int myOrder = OrderWeight(slotByMod.GetValueOrDefault(modKey));
        foreach (var m in masters)
        {
            if (!ModKey.TryFromFileName(m, out var mmk) || !slotByMod.TryGetValue(mmk, out var mSlot))
            {
                bad.Add($"{m}(missing)");
                continue;
            }
            if (mSlot == "UNLISTED_FULL")
            {
                bad.Add($"{m}(unlisted_full)");
                continue;
            }
            if (myOrder >= 0 && OrderWeight(mSlot) >= 0 && OrderWeight(mSlot) > myOrder)
                bad.Add($"{m}(slot {mSlot} after {slotByMod[modKey]})");
        }
        return bad;
    }

    private static int OrderWeight(string? slot)
    {
        if (string.IsNullOrEmpty(slot) || slot.StartsWith("FD:") || slot.StartsWith("FE:") || slot == "UNLISTED_FULL")
            return -1;
        return int.TryParse(slot, NumberStyles.HexNumber, CultureInfo.InvariantCulture, out int v) ? v : -1;
    }

    // (g) Geometry-only bounding-box label; NEVER infers runtime frame from plugin name!
    private static string ClassifyCoordBox(IWorldspaceGetter? wrld, P3Float pos)
    {
        if (wrld == null) return "interior";
        bool inRaw = pos.X >= RawMinX && pos.X <= RawMaxX && pos.Y >= RawMinY && pos.Y <= RawMaxY;
        bool inMerged = pos.X >= MergedMinX && pos.X <= MergedMaxX && pos.Y >= MergedMinY && pos.Y <= MergedMaxY;
        if (inRaw && inMerged) return "exterior_coords_in_both_raw_and_merged_boxes";
        if (inRaw) return "exterior_coords_in_raw_box_only";
        if (inMerged) return "exterior_coords_in_merged_box_only";
        return "exterior_coords_outside_known_boxes";
    }

    private static bool IsCompatiblePscType(string declaredPscType, string actualType, Dictionary<string, PscInfo> pscByScript)
    {
        string raw = declaredPscType.Trim().TrimEnd('[', ']');
        if (string.IsNullOrEmpty(raw)) return true;

        string resolvedPsc = raw;
        var visited = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        while (pscByScript.TryGetValue(resolvedPsc, out var pInfo) && !string.IsNullOrWhiteSpace(pInfo.ExtendsType) && visited.Add(resolvedPsc))
            resolvedPsc = pInfo.ExtendsType!;

        string d = resolvedPsc.ToLowerInvariant();
        if (d is "form" or "var" or "scriptobject") return true;
        return d switch
        {
            "objectreference" => actualType.StartsWith("Placed", StringComparison.Ordinal),
            "actor" => actualType is "PlacedNpc",
            "actorbase" => actualType is "Npc" or "LeveledNpc",
            "quest" => actualType is "Quest",
            "message" => actualType is "Message",
            "globalvariable" => actualType.StartsWith("Global", StringComparison.Ordinal),
            "actorvalue" => actualType is "ActorValueInformation",
            "worldspace" => actualType is "Worldspace",
            "location" => actualType is "Location",
            "locationreftype" or "locreftype" => actualType is "LocationReferenceType",
            "cell" => actualType is "Cell",
            "faction" => actualType is "Faction",
            "race" => actualType is "Race",
            "armor" => actualType is "Armor",
            "armoraddon" => actualType is "ArmorAddon",
            "weapon" => actualType is "Weapon",
            "ammo" => actualType is "Ammunition" or "Ammo",
            "miscobject" => actualType is "MiscItem" or "MiscObject",
            "activator" => actualType is "Activator",
            "static" => actualType is "Static",
            "idle" => actualType is "IdleAnimation" or "Idle",
            "scene" => actualType is "Scene",
            "topicinfo" => actualType is "DialogResponses",
            "topic" => actualType is "DialogTopic",
            "package" => actualType is "Package",
            "keyword" => actualType is "Keyword",
            "spell" => actualType is "Spell",
            "perk" => actualType is "Perk",
            "weathersetting" => actualType is "WeatherSetting",
            "weather" => actualType is "Weather",
            "outfit" => actualType is "Outfit",
            "terminal" => actualType is "Terminal",
            "door" => actualType is "Door",
            "furniture" => actualType is "Furniture",
            "container" => actualType is "Container",
            "potion" => actualType is "Ingestible" or "Potion",
            "npc" => actualType is "Npc",
            "leveleditem" => actualType is "LeveledItem",
            "levelednpc" => actualType is "LeveledNpc",
            "formlist" => actualType is "FormList",
            "voicetype" => actualType is "VoiceType",
            "planet" => actualType is "Planet",
            "book" => actualType is "Book",
            "light" => actualType is "Light",
            "constructibleobject" => actualType is "ConstructibleObject",
            "imagespacemodifier" => actualType is "ImageSpaceAdapter" or "ImageSpaceModifier",
            "effectshader" => actualType is "EffectShader",
            "explosion" => actualType is "Explosion",
            "projectile" => actualType is "Projectile",
            _ => string.Equals(d, actualType, StringComparison.OrdinalIgnoreCase),
        };
    }

    private sealed record OverrideDiffResult(
        List<string> Changes,
        bool? HeaderByteIdentical,
        List<SubrecordDiffEntry>? SubrecordDiffs,
        List<string>? ChildCountChanges,
        NaviDiffSummary? NaviSummary);

    private static (bool ByteIdentical, List<SubrecordDiffEntry> Diffs) DiffRawSubrecords(
        RawRecordSnapshot before,
        RawRecordSnapshot after,
        Func<string, byte[], string?>? decoder = null)
    {
        var diffs = new List<SubrecordDiffEntry>();
        bool identical = before.RecordFlagsRaw == after.RecordFlagsRaw;

        if (before.RecordFlagsRaw != after.RecordFlagsRaw)
        {
            diffs.Add(new SubrecordDiffEntry
            {
                Tag = "HEADER_FLAGS",
                Status = "modified",
                BeforeBytes = 4,
                AfterBytes = 4,
                DecodedBefore = $"0x{before.RecordFlagsRaw:X8}",
                DecodedAfter = $"0x{after.RecordFlagsRaw:X8}",
            });
        }

        // Index subrecords by occurrence key (Tag or Tag#k when repeated)
        static List<(string Key, RawSubrecord Sub)> Keyed(List<RawSubrecord> list)
        {
            var counts = new Dictionary<string, int>(StringComparer.Ordinal);
            var outList = new List<(string, RawSubrecord)>(list.Count);
            foreach (var s in list)
            {
                int n = counts.GetValueOrDefault(s.Tag);
                counts[s.Tag] = n + 1;
                outList.Add((n == 0 ? s.Tag : $"{s.Tag}#{n + 1}", s));
            }
            return outList;
        }

        var bKeyed = Keyed(before.Subrecords);
        var aKeyed = Keyed(after.Subrecords);
        var bMap = bKeyed.ToDictionary(x => x.Key, x => x.Sub, StringComparer.Ordinal);
        var aMap = aKeyed.ToDictionary(x => x.Key, x => x.Sub, StringComparer.Ordinal);
        var allKeys = bKeyed.Select(x => x.Key).Concat(aKeyed.Select(x => x.Key)).Distinct(StringComparer.Ordinal).ToList();

        foreach (string key in allKeys)
        {
            bool hasB = bMap.TryGetValue(key, out var bs);
            bool hasA = aMap.TryGetValue(key, out var asub);
            string baseTag = key.Contains('#') ? key[..key.IndexOf('#')] : key;

            if (hasB && hasA)
            {
                bool same = bs!.ByteLength == asub!.ByteLength && bs.Data.AsSpan().SequenceEqual(asub.Data);
                if (!same) identical = false;
                diffs.Add(new SubrecordDiffEntry
                {
                    Tag = key,
                    Status = same ? "identical" : "modified",
                    BeforeBytes = bs.ByteLength,
                    AfterBytes = asub.ByteLength,
                    BeforeSha256 = bs.Sha256Short,
                    AfterSha256 = asub.Sha256Short,
                    DecodedBefore = decoder?.Invoke(baseTag, bs.Data),
                    DecodedAfter = decoder?.Invoke(baseTag, asub.Data),
                });
            }
            else if (hasB)
            {
                identical = false;
                diffs.Add(new SubrecordDiffEntry
                {
                    Tag = key,
                    Status = "removed",
                    BeforeBytes = bs!.ByteLength,
                    BeforeSha256 = bs.Sha256Short,
                    DecodedBefore = decoder?.Invoke(baseTag, bs.Data),
                });
            }
            else if (hasA)
            {
                identical = false;
                diffs.Add(new SubrecordDiffEntry
                {
                    Tag = key,
                    Status = "added",
                    AfterBytes = asub!.ByteLength,
                    AfterSha256 = asub.Sha256Short,
                    DecodedAfter = decoder?.Invoke(baseTag, asub.Data),
                });
            }
        }

        return (identical, diffs);
    }

    private static string? DecodeCommonSubrecord(string tag, byte[] data)
    {
        if (tag is "EDID" or "FULL" or "BFCB" or "XEMP")
        {
            if (data.Length == 0) return "";
            if (tag == "FULL" && data.Length == 4 && data[3] == 0 && !data.Take(3).All(b => b >= 32 && b < 127))
                return $"strId=0x{BitConverter.ToUInt32(data, 0):X8}";
            return Encoding.UTF8.GetString(data).TrimEnd('\0');
        }
        if (tag == "LCSR")
            return $"{data.Length / 20} rows ({data.Length} bytes)";
        if (tag is "NAM0" or "NAM9" && data.Length == 8)
            return $"({BitConverter.ToSingle(data, 0):G}, {BitConverter.ToSingle(data, 4):G})";
        if (tag == "HNAM" && data.Length > 0)
            return "[" + string.Join(",", data.Select(b => b.ToString(CultureInfo.InvariantCulture))) + "]";
        if (tag == "DATA" && data.Length == 1)
            return $"0x{data[0]:X2}";
        if (tag == "DATA" && data.Length == 4)
            return $"0x{BitConverter.ToUInt32(data, 0):X8}";
        if (data.Length <= 16)
            return "0x" + Convert.ToHexString(data).ToLowerInvariant();
        return $"{data.Length} bytes";
    }

    private static OverrideDiffResult DescribeOverrideDiff(
        IMajorRecordGetter rec,
        ILinkCache<IStarfieldMod, IStarfieldModGetter> officialCache,
        Dictionary<FormKey, IMajorRecordGetter> definingOurRecords,
        RawRecordSnapshot? beforeRaw,
        RawRecordSnapshot? afterRaw,
        Func<FormKey, string> formatRuntimeId)
    {
        var changes = new List<string>();
        bool? headerIdentical = null;
        List<SubrecordDiffEntry>? subDiffs = null;
        List<string>? childChanges = null;
        NaviDiffSummary? naviSummary = null;

        if (!officialCache.TryResolve(rec.FormKey, rec.Registration.GetterType, out var orig))
            definingOurRecords.TryGetValue(rec.FormKey, out orig);

        if (rec is INavigationMeshInfoMapGetter navi)
        {
            var onavi = orig as INavigationMeshInfoMapGetter;
            int beforeCnt = onavi?.MapInfos.Count ?? 0;
            int afterCnt = navi.MapInfos.Count;
            var byOwner = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
            var samples = new List<string>();
            int vanillaRetained = 0;
            foreach (var mi in navi.MapInfos)
            {
                FormKey navFk = mi.NavigationMesh.FormKey;
                string owner = navFk.IsNull ? "Null" : navFk.ModKey.FileName.String;
                byOwner[owner] = byOwner.GetValueOrDefault(owner) + 1;
                if (owner.Equals("Starfield.esm", StringComparison.OrdinalIgnoreCase))
                    vanillaRetained++;
                if (samples.Count < 8)
                    samples.Add($"{formatRuntimeId(navFk)}({navFk})");
            }
            naviSummary = new NaviDiffSummary
            {
                NvmiCountBefore = beforeCnt,
                NvmiCountAfter = afterCnt,
                VanillaRowsRetained = vanillaRetained,
                RowsByOwner = byOwner,
                SampleNavmeshes = samples,
            };
            changes.Add($"nvmi_count: {beforeCnt} -> {afterCnt}");
            changes.Add($"vanilla_rows_retained: {vanillaRetained}");
            changes.Add("rows_by_owner: " + string.Join(", ", byOwner.OrderBy(k => k.Key).Select(k => $"{k.Key}={k.Value}")));
        }
        else if (rec is IWorldspaceGetter w)
        {
            var ow = orig as IWorldspaceGetter;
            if (beforeRaw != null && afterRaw != null)
            {
                (headerIdentical, subDiffs) = DiffRawSubrecords(beforeRaw, afterRaw, DecodeCommonSubrecord);
                var modifiedTags = subDiffs.Where(d => d.Status != "identical").Select(d => $"{d.Tag}({d.Status})").ToList();
                changes.Add(headerIdentical.Value
                    ? $"WRLD header subrecords byte-identical ({subDiffs.Count} subrecords, 0 field diffs)"
                    : $"WRLD header subrecords differ: {string.Join(", ", modifiedTags)}");
            }
            string hBefore = "[" + string.Join(",", ow?.HNAM?.ToArray() ?? Array.Empty<byte>()) + "]";
            string hAfter = "[" + string.Join(",", w.HNAM?.ToArray() ?? Array.Empty<byte>()) + "]";
            changes.Add($"Flags: {ow?.Flags} -> {w.Flags}");
            changes.Add($"FULL: '{ow?.Name?.String ?? "-"}' -> '{w.Name?.String ?? "-"}'");
            changes.Add($"XLCN: {ow?.Location.FormKey} -> {w.Location.FormKey}");
            changes.Add($"HNAM: {hBefore} -> {hAfter}");
            changes.Add($"OFST: {(ow?.OffsetData?.Length ?? 0)}B -> {(w.OffsetData?.Length ?? 0)}B; CLSZ: {(ow?.CellSizeData?.Length ?? 0)}B -> {(w.CellSizeData?.Length ?? 0)}B");
            changes.Add($"NAM0/NAM9: {ow?.ObjectBoundsMin}..{ow?.ObjectBoundsMax} -> {w.ObjectBoundsMin}..{w.ObjectBoundsMax}");
            childChanges = new List<string>
            {
                $"SubCells blocks: {ow?.SubCells.Count ?? 0} -> {w.SubCells.Count}",
                $"TopCell persistent: {ow?.TopCell?.Persistent.Count ?? 0} -> {w.TopCell?.Persistent.Count ?? 0}",
            };
        }
        else if (rec is ICellGetter cell)
        {
            var oc = orig as ICellGetter;
            if (beforeRaw != null && afterRaw != null)
            {
                (headerIdentical, subDiffs) = DiffRawSubrecords(beforeRaw, afterRaw, DecodeCommonSubrecord);
                var modifiedTags = subDiffs.Where(d => d.Status != "identical").Select(d => $"{d.Tag}({d.Status})").ToList();
                changes.Add(headerIdentical.Value
                    ? $"CELL header subrecords byte-identical ({subDiffs.Count} subrecords, 0 field diffs)"
                    : $"CELL header subrecords differ: {string.Join(", ", modifiedTags)}");
            }
            changes.Add($"Flags: {oc?.Flags} -> {cell.Flags}");
            changes.Add($"XLCN: {oc?.Location.FormKey} -> {cell.Location.FormKey}");
            changes.Add($"LTMP: {oc?.LightingTemplate.FormKey} -> {cell.LightingTemplate.FormKey}; XCIM: {oc?.ImageSpace.FormKey} -> {cell.ImageSpace.FormKey}");
            childChanges = new List<string>
            {
                $"Persistent: {oc?.Persistent.Count ?? 0} -> {cell.Persistent.Count}",
                $"Temporary: {oc?.Temporary.Count ?? 0} -> {cell.Temporary.Count}",
            };
        }
        else if (rec is ILocationGetter loc)
        {
            var ol = orig as ILocationGetter;
            if (beforeRaw != null && afterRaw != null)
            {
                (headerIdentical, subDiffs) = DiffRawSubrecords(beforeRaw, afterRaw, DecodeCommonSubrecord);
                var modifiedTags = subDiffs.Where(d => d.Status != "identical").Select(d => $"{d.Tag}({d.Status})").ToList();
                changes.Add(headerIdentical.Value
                    ? $"LCTN subrecords byte-identical ({subDiffs.Count} subrecords, 0 field diffs)"
                    : $"LCTN subrecords differ: {string.Join(", ", modifiedTags)}");
            }
            int lcsrBefore = ol?.MasterSpecialReferences?.Count ?? 0;
            int lcsrAfter = loc.MasterSpecialReferences?.Count ?? 0;
            changes.Add($"FULL: '{ol?.Name?.String ?? "-"}' -> '{loc.Name?.String ?? "-"}'");
            changes.Add($"PNAM: {ol?.ParentLocation.FormKey} -> {loc.ParentLocation.FormKey}");
            changes.Add($"LCSR: {lcsrBefore} rows ({lcsrBefore * 20}B) -> {lcsrAfter} rows ({lcsrAfter * 20}B)");
        }
        else if (rec is IDefaultObjectGetter dfob)
        {
            string after = dfob.Object.FormKey.ToString();
            string before = (orig as IDefaultObjectGetter)?.Object.FormKey.ToString() ?? "unknown";
            changes.Add($"DefaultObject.Object: {before} -> {after}");
        }
        else if (rec is IGlobalGetter glob)
        {
            changes.Add($"Global.Data: {(orig as IGlobalGetter)?.Data} -> {glob.Data}");
        }
        else if (rec is IGameSettingIntGetter gmstI)
        {
            changes.Add($"GameSettingInt.Data: {(orig as IGameSettingIntGetter)?.Data} -> {gmstI.Data}");
        }
        else if (rec is IGameSettingFloatGetter gmstF)
        {
            changes.Add($"GameSettingFloat.Data: {(orig as IGameSettingFloatGetter)?.Data} -> {gmstF.Data}");
        }
        else if (rec is IGameSettingStringGetter gmstS)
        {
            changes.Add($"GameSettingString.Data: '{(orig as IGameSettingStringGetter)?.Data}' -> '{gmstS.Data}'");
        }
        else if (rec is IGameSettingBoolGetter gmstB)
        {
            changes.Add($"GameSettingBool.Data: {(orig as IGameSettingBoolGetter)?.Data} -> {gmstB.Data}");
        }
        else if (rec is IQuestGetter q)
        {
            var oq = orig as IQuestGetter;
            changes.Add($"Flags: {oq?.Data?.Flags} -> {q.Data?.Flags}");
            if (q.VirtualMachineAdapter?.Scripts.Count > 0 || oq?.VirtualMachineAdapter?.Scripts.Count > 0)
                changes.Add($"VMAD scripts: {oq?.VirtualMachineAdapter?.Scripts.Count ?? 0} -> {q.VirtualMachineAdapter?.Scripts.Count ?? 0}");
            changes.Add($"Stages: {oq?.Stages.Count ?? 0} -> {q.Stages.Count}");
        }
        else if (rec is IPlacedObjectGetter po)
        {
            var op = orig as IPlacedObjectGetter;
            changes.Add($"Pos: ({op?.Position.X:F2},{op?.Position.Y:F2},{op?.Position.Z:F2}) -> ({po.Position.X:F2},{po.Position.Y:F2},{po.Position.Z:F2})");
            if (op != null && op.Base.FormKey != po.Base.FormKey)
                changes.Add($"Base: {op.Base.FormKey} -> {po.Base.FormKey}");
            if ((op != null && (op.MajorRecordFlagsRaw & 0x0800) != 0) != ((po.MajorRecordFlagsRaw & 0x0800) != 0))
                changes.Add($"InitiallyDisabled: {(op != null && (op.MajorRecordFlagsRaw & 0x0800) != 0)} -> {(po.MajorRecordFlagsRaw & 0x0800) != 0}");
            if (po.MapMarker != null || op?.MapMarker != null)
                changes.Add($"MapMarker Name='{op?.MapMarker?.Name?.String}'->'{po.MapMarker?.Name?.String}' Flags={op?.MapMarker?.Flags}->{po.MapMarker?.Flags}");
        }
        else if (rec is IPlacedNpcGetter pn)
        {
            var opn = orig as IPlacedNpcGetter;
            changes.Add($"Pos: ({opn?.Position.X:F2},{opn?.Position.Y:F2},{opn?.Position.Z:F2}) -> ({pn.Position.X:F2},{pn.Position.Y:F2},{pn.Position.Z:F2}); Base: {opn?.Base.FormKey} -> {pn.Base.FormKey}");
        }
        else if (rec is IPlanetGetter pndt)
        {
            var op = orig as IPlanetGetter;
            changes.Add($"Name='{op?.Name}'->'{pndt.Name}' SurfaceTree={op?.SurfaceTree?.FormKey}->{pndt.SurfaceTree?.FormKey}");
            AppendGenericPropertyDiffs(orig, rec, changes);
        }
        else if (rec is ILoadScreenGetter ls)
        {
            var ols = orig as ILoadScreenGetter;
            changes.Add($"Conditions: {ols?.Conditions.Count ?? 0} -> {ls.Conditions.Count}");
        }
        else if (rec is IFormListGetter flst)
        {
            var ofl = orig as IFormListGetter;
            changes.Add($"FormList.Items: {ofl?.Items.Count ?? 0} -> {flst.Items.Count}");
        }
        else
        {
            AppendGenericPropertyDiffs(orig, rec, changes);
            if (changes.Count == 0)
                changes.Add($"Record overridden ({rec.Registration.ClassType.Name}); flags=0x{rec.MajorRecordFlagsRaw:X}");
        }

        return new OverrideDiffResult(changes, headerIdentical, subDiffs, childChanges, naviSummary);
    }

    private static void AppendGenericPropertyDiffs(IMajorRecordGetter? orig, IMajorRecordGetter rec, List<string> changes)
    {
        if (orig == null) return;
        var getterType = rec.Registration.GetterType;
        var props = getterType.GetProperties(System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.Instance)
            .Concat(getterType.GetInterfaces().SelectMany(i => i.GetProperties(System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.Instance)))
            .GroupBy(p => p.Name)
            .Select(g => g.First());

        foreach (var p in props)
        {
            if (p.GetIndexParameters().Length > 0) continue;
            if (p.Name is "FormKey" or "EditorID" or "Registration" or "FormVersion" or "Version2" or "IsCompressed" or "MajorRecordFlagsRaw")
                continue;
            try
            {
                string before = FormatPropVal(p.GetValue(orig), 0);
                string after = FormatPropVal(p.GetValue(rec), 0);
                if (before != after)
                    changes.Add($"{p.Name}: {before} -> {after}");
            }
            catch
            {
                // Ignore overlay binary parsing quirks on optional subrecords
            }
        }
    }

    private static string FormatPropVal(object? val, int depth)
    {
        if (val == null) return "null";
        if (val is string s) return $"'{s}'";
        if (val is bool or byte or sbyte or short or ushort or int or uint or long or ulong or float or double or Enum or FormKey)
            return Convert.ToString(val, CultureInfo.InvariantCulture) ?? "";
        if (val is IFormLinkGetter fl) return fl.FormKey.ToString();
        if (val is IModeledGetter mg) return $"Model('{mg.Model?.File}')";
        if (val is IModelGetter mdl) return $"Model('{mdl.File}')";
        if (val is System.Collections.ICollection col) return $"count={col.Count}";
        if (val is System.Collections.IEnumerable en && val is not IEnumerable<char>)
        {
            int c = 0;
            bool hasOverlay = false;
            var samples = new List<string>();
            foreach (var item in en)
            {
                if (item != null && item.GetType().Name.Contains("BinaryOverlay", StringComparison.Ordinal))
                    hasOverlay = true;
                if (c < 4 && depth < 1 && !hasOverlay)
                    samples.Add(FormatPropVal(item, depth + 1));
                c++;
            }
            return (!hasOverlay && c <= 4 && depth < 1) ? $"[{string.Join(", ", samples)}]" : $"count={c}";
        }
        if (depth < 1)
        {
            var subParts = new List<string>();
            foreach (var sp in val.GetType().GetProperties(System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.Instance).Take(8))
            {
                if (sp.GetIndexParameters().Length > 0 || sp.Name.Contains("Binary") || sp.Name is "Registration") continue;
                try
                {
                    subParts.Add($"{sp.Name}={FormatPropVal(sp.GetValue(val), depth + 1)}");
                }
                catch { }
            }
            if (subParts.Count > 0) return "{" + string.Join(", ", subParts) + "}";
        }
        return val.ToString() ?? val.GetType().Name;
    }

    private sealed class TargetTouchAccumulator
    {
        public FormKey Key { get; }
        public string? DefinedIn { get; set; }
        public HashSet<string> OverriddenIn { get; } = new(StringComparer.OrdinalIgnoreCase);
        public HashSet<string> ReferencedByPlugins { get; } = new(StringComparer.OrdinalIgnoreCase);
        public HashSet<string> ScriptGetFormPlugins { get; } = new(StringComparer.OrdinalIgnoreCase);
        public List<string> ReferenceSites { get; } = new();

        public TargetTouchAccumulator(FormKey key) => Key = key;
    }
}
