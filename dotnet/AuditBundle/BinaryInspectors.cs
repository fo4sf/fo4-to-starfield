using System.Diagnostics;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using Mutagen.Bethesda.Plugins;

namespace AuditBundle;

internal sealed record PluginsTxtEntryData(string Plugin, bool Active);

internal sealed record RawSubrecord(string Tag, int ByteLength, string Sha256Short, byte[] Data);

internal sealed record RawRecordSnapshot(
    uint RecordFlagsRaw,
    List<string> FileMasters,
    List<RawSubrecord> Subrecords);

internal sealed record ParsedPexMetadata(
    string Version,
    ushort GameId,
    long CompileTimestampUnix,
    string CompileTimestampUtc,
    string SourceName,
    int UserNameLen,
    int MachineNameLen,
    int StringCount,
    string ObjectName,
    string ParentName,
    List<PexPropertyInfo> Properties);

static class BinaryInspectors
{
    public static string Sha256Hex(byte[] data) =>
        Convert.ToHexString(SHA256.HashData(data)).ToLowerInvariant();

    public static string Sha256HexFile(string path)
    {
        using var fs = File.OpenRead(path);
        return Convert.ToHexString(SHA256.HashData(fs)).ToLowerInvariant();
    }

    public static List<PluginsTxtEntryData> ReadPluginsTxt(string path)
    {
        var entries = new List<PluginsTxtEntryData>();
        foreach (string rawLine in File.ReadAllLines(path))
        {
            string line = rawLine.Trim();
            if (line.Length == 0 || line.StartsWith('#')) continue;
            bool active = line.StartsWith('*');
            string name = active ? line[1..].Trim() : line;
            if (name.Length == 0) continue;
            entries.Add(new PluginsTxtEntryData(name, active));
        }
        return entries;
    }

    public static List<SfsePluginFileInfo> InspectSfseDirectory(string sfseDir)
    {
        var result = new List<SfsePluginFileInfo>();
        if (string.IsNullOrWhiteSpace(sfseDir) || !Directory.Exists(sfseDir))
            return result;

        foreach (string path in Directory.GetFiles(sfseDir, "*", SearchOption.TopDirectoryOnly)
                     .OrderBy(Path.GetFileName, StringComparer.OrdinalIgnoreCase))
        {
            var fi = new FileInfo(path);
            result.Add(new SfsePluginFileInfo
            {
                Name = fi.Name,
                Extension = fi.Extension.ToLowerInvariant(),
                SizeBytes = fi.Length,
                MtimeUtc = fi.LastWriteTimeUtc.ToString("yyyy-MM-ddTHH:mm:ssZ"),
                Sha256 = Sha256HexFile(path),
            });
        }
        return result;
    }

    public static Dictionary<string, long> ReadGitCommitTimestamps(string? repoRoot, IEnumerable<string> relPaths)
    {
        var map = new Dictionary<string, long>(StringComparer.OrdinalIgnoreCase);
        if (string.IsNullOrWhiteSpace(repoRoot) || !Directory.Exists(repoRoot)) return map;
        string gitMarker = Path.Combine(repoRoot, ".git");
        if (!Directory.Exists(gitMarker) && !File.Exists(gitMarker)) return map;

        var wanted = new HashSet<string>(relPaths, StringComparer.OrdinalIgnoreCase);
        if (wanted.Count == 0) return map;

        try
        {
            var psi = new ProcessStartInfo("git")
            {
                WorkingDirectory = repoRoot,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                UseShellExecute = false,
                CreateNoWindow = true,
            };
            psi.ArgumentList.Add("log");
            psi.ArgumentList.Add("--format=COMMIT %ct");
            psi.ArgumentList.Add("--name-only");
            psi.ArgumentList.Add("--");
            psi.ArgumentList.Add("*.psc");
            using var proc = Process.Start(psi);
            if (proc == null) return map;
            long curTs = 0;
            string? line;
            while ((line = proc.StandardOutput.ReadLine()) != null)
            {
                if (line.StartsWith("COMMIT ", StringComparison.Ordinal))
                {
                    long.TryParse(line.AsSpan(7).Trim(), out curTs);
                }
                else if (line.Length > 0 && curTs > 0)
                {
                    string norm = line.Trim().Replace('\\', '/');
                    if (wanted.Contains(norm) && !map.ContainsKey(norm))
                    {
                        map[norm] = curTs;
                        if (map.Count == wanted.Count) break;
                    }
                }
            }
            if (!proc.HasExited)
            {
                try { proc.Kill(); } catch { }
            }
        }
        catch
        {
            // Ignore git lookup failures and fall back to filesystem timestamp
        }
        return map;
    }

    public static List<(string ArchiveName, bool ArchiveActive, string EntryPath, byte[] Data)> ReadInstalledPexFiles(
        string sfDataDir,
        IEnumerable<(string PluginFileName, bool Active)> candidatePlugins)
    {
        var results = new List<(string, bool, string, byte[])>();
        if (string.IsNullOrWhiteSpace(sfDataDir) || !Directory.Exists(sfDataDir))
            return results;

        var seenArchives = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var (pluginFile, active) in candidatePlugins)
        {
            string stem = Path.GetFileNameWithoutExtension(pluginFile);
            if (string.IsNullOrWhiteSpace(stem)) continue;
            string ba2Name = $"{stem} - Main.ba2";
            string ba2Path = Path.Combine(sfDataDir, ba2Name);
            if (!File.Exists(ba2Path) || !seenArchives.Add(ba2Name)) continue;

            foreach (var (entryPath, data) in ReadPexFromBa2(ba2Path))
                results.Add((ba2Name, active, entryPath, data));
        }

        // Also check loose Scripts\*.pex in Data\Scripts
        string scriptsDir = Path.Combine(sfDataDir, "Scripts");
        if (Directory.Exists(scriptsDir))
        {
            foreach (string pexPath in Directory.GetFiles(scriptsDir, "*.pex", SearchOption.AllDirectories)
                         .OrderBy(p => p, StringComparer.OrdinalIgnoreCase))
            {
                string rel = Path.GetRelativePath(sfDataDir, pexPath).Replace('\\', '/');
                results.Add(("loose", true, rel, File.ReadAllBytes(pexPath)));
            }
        }

        return results;
    }

    public static List<(string EntryPath, byte[] Data)> ReadPexFromBa2(string ba2Path)
    {
        var results = new List<(string, byte[])>();
        using var fs = File.OpenRead(ba2Path);
        using var br = new BinaryReader(fs, Encoding.UTF8, leaveOpen: true);
        if (fs.Length < 24) return results;

        byte[] magic = br.ReadBytes(4);
        if (magic[0] != (byte)'B' || magic[1] != (byte)'T' || magic[2] != (byte)'D' || magic[3] != (byte)'X')
            return results;

        uint version = br.ReadUInt32();
        string archiveType = Encoding.ASCII.GetString(br.ReadBytes(4));
        uint fileCount = br.ReadUInt32();
        ulong nameTableOffset = br.ReadUInt64();

        if (!archiveType.Equals("GNRL", StringComparison.Ordinal))
            return results;

        // Starfield BTDX v2 adds 8 bytes, v3 adds 12 bytes before the entry table
        if (version == 2) fs.Position += 8;
        else if (version == 3) fs.Position += 12;
        long entriesStart = fs.Position;

        if (nameTableOffset == 0 || (long)nameTableOffset >= fs.Length)
            return results;

        fs.Position = (long)nameTableOffset;
        var names = new string[fileCount];
        for (uint i = 0; i < fileCount; i++)
        {
            if (fs.Position + 2 > fs.Length) break;
            ushort len = br.ReadUInt16();
            if (fs.Position + len > fs.Length) break;
            names[i] = Encoding.UTF8.GetString(br.ReadBytes(len));
        }

        for (uint i = 0; i < fileCount; i++)
        {
            string name = names[i] ?? "";
            if (!name.EndsWith(".pex", StringComparison.OrdinalIgnoreCase))
                continue;

            long recPos = entriesStart + (long)i * 36L;
            if (recPos + 36 > fs.Length) continue;
            fs.Position = recPos;
            _ = br.ReadUInt32(); // nameHash
            _ = br.ReadBytes(4); // ext
            _ = br.ReadUInt32(); // dirHash
            _ = br.ReadUInt32(); // flags
            ulong dataOffset = br.ReadUInt64();
            uint packedSize = br.ReadUInt32();
            uint realSize = br.ReadUInt32();
            _ = br.ReadUInt32(); // align

            uint readLen = packedSize > 0 ? packedSize : realSize;
            if ((long)dataOffset + readLen > fs.Length) continue;
            fs.Position = (long)dataOffset;
            byte[] raw = br.ReadBytes((int)readLen);
            byte[] payload;
            if (packedSize > 0)
            {
                using var msIn = new MemoryStream(raw);
                using var z = new ZLibStream(msIn, CompressionMode.Decompress);
                using var msOut = new MemoryStream((int)realSize);
                z.CopyTo(msOut);
                payload = msOut.ToArray();
            }
            else
            {
                payload = raw;
            }
            results.Add((name.Replace('\\', '/'), payload));
        }

        return results;
    }

    public static ParsedPexMetadata? TryParsePex(byte[] data)
    {
        if (data.Length < 16) return null;
        // Little-endian PEX magic 0xFA57C0DE (FO4 / Starfield)
        if (data[0] != 0xDE || data[1] != 0xC0 || data[2] != 0x57 || data[3] != 0xFA)
            return null;

        try
        {
            using var ms = new MemoryStream(data, writable: false);
            using var br = new BinaryReader(ms, Encoding.UTF8, leaveOpen: true);
            ms.Position = 4;
            byte major = br.ReadByte();
            byte minor = br.ReadByte();
            ushort gameId = br.ReadUInt16();
            ulong compileTs = br.ReadUInt64();

            string ReadWStr()
            {
                ushort len = br.ReadUInt16();
                return Encoding.UTF8.GetString(br.ReadBytes(len));
            }

            string sourceName = ReadWStr();
            string userName = ReadWStr();
            string machineName = ReadWStr();

            ushort strCount = br.ReadUInt16();
            var strings = new string[strCount];
            for (int i = 0; i < strCount; i++)
                strings[i] = ReadWStr();

            string GetStr(ushort idx) => idx < strings.Length ? strings[idx] : $"#{idx}";

            string objName = "";
            string parentName = "";
            var props = new List<PexPropertyInfo>();

            // Parse debug info + user flags + object header + property table
            if (ms.Position < ms.Length)
            {
                byte hasDebug = br.ReadByte();
                if (hasDebug != 0)
                {
                    _ = br.ReadUInt64(); // modTime
                    ushort fnCount = br.ReadUInt16();
                    for (int i = 0; i < fnCount; i++)
                    {
                        ms.Position += 7; // objIdx, stateIdx, fnIdx, fnType
                        ushort lineCnt = br.ReadUInt16();
                        ms.Position += lineCnt * 2L;
                    }
                    ushort pgCount = br.ReadUInt16();
                    for (int i = 0; i < pgCount; i++)
                    {
                        ms.Position += 10; // objIdx(2), grpName(2), doc(2), uflags(4)
                        ushort pCnt = br.ReadUInt16();
                        ms.Position += pCnt * 2L;
                    }
                    ushort soCount = br.ReadUInt16();
                    for (int i = 0; i < soCount; i++)
                    {
                        ms.Position += 4; // objIdx(2), structName(2)
                        ushort mCnt = br.ReadUInt16();
                        ms.Position += mCnt * 2L;
                    }
                }

                ushort ufCount = br.ReadUInt16();
                ms.Position += ufCount * 3L;

                ushort objCount = br.ReadUInt16();
                if (objCount > 0 && ms.Position + 17 <= ms.Length)
                {
                    ushort objNameIdx = br.ReadUInt16();
                    _ = br.ReadUInt32(); // objSize
                    ushort parentIdx = br.ReadUInt16();
                    _ = br.ReadUInt16(); // docIdx
                    _ = br.ReadByte();   // isConst
                    _ = br.ReadUInt32(); // userFlags
                    _ = br.ReadUInt16(); // autoStateIdx

                    objName = GetStr(objNameIdx);
                    parentName = GetStr(parentIdx);

                    void SkipVarData()
                    {
                        byte vt = br.ReadByte();
                        switch (vt)
                        {
                            case 1: case 2: ms.Position += 2; break;
                            case 3: case 4: ms.Position += 4; break;
                            case 5: ms.Position += 1; break;
                        }
                    }

                    ushort structCount = br.ReadUInt16();
                    for (int s = 0; s < structCount; s++)
                    {
                        ms.Position += 2; // nameIdx
                        ushort mCount = br.ReadUInt16();
                        for (int m = 0; m < mCount; m++)
                        {
                            ms.Position += 8; // name(2), type(2), uflags(4)
                            SkipVarData();
                            ms.Position += 3; // isConst(1), docStr(2)
                        }
                    }

                    ushort varCount = br.ReadUInt16();
                    for (int v = 0; v < varCount; v++)
                    {
                        ms.Position += 8; // name(2), type(2), uflags(4)
                        SkipVarData();
                        ms.Position += 1; // isConst(1)
                    }

                    // Starfield Papyrus v3.12 (gameId == 4) stores Guard name table before Properties
                    if (gameId == 4 || (major == 3 && minor >= 12))
                    {
                        ushort guardCount = br.ReadUInt16();
                        ms.Position += guardCount * 2L;
                    }

                    ushort propCount = br.ReadUInt16();
                    for (int p = 0; p < propCount; p++)
                    {
                        if (ms.Position + 11 > ms.Length) break;
                        ushort pnIdx = br.ReadUInt16();
                        ushort ptIdx = br.ReadUInt16();
                        _ = br.ReadUInt16(); // docIdx
                        _ = br.ReadUInt32(); // uflags
                        byte pflags = br.ReadByte();
                        bool isAuto = (pflags & 0x04) != 0;
                        props.Add(new PexPropertyInfo
                        {
                            Name = GetStr(pnIdx),
                            Type = GetStr(ptIdx),
                            IsAuto = isAuto,
                        });
                        if (isAuto)
                        {
                            ms.Position += 2; // autoVarNameIdx
                        }
                        else
                        {
                            // Custom getter/setter bytecode follows; stop scanning remaining properties safely
                            break;
                        }
                    }
                }
            }

            string tsUtc = compileTs > 0 && compileTs < 4102444800UL
                ? DateTimeOffset.FromUnixTimeSeconds((long)compileTs).UtcDateTime.ToString("yyyy-MM-ddTHH:mm:ssZ")
                : "unknown";

            return new ParsedPexMetadata(
                $"{major}.{minor}",
                gameId,
                (long)compileTs,
                tsUtc,
                sourceName,
                userName.Length,
                machineName.Length,
                strCount,
                objName,
                parentName,
                props);
        }
        catch
        {
            return null;
        }
    }

    public static Dictionary<(string RecordSig, FormKey Key), RawRecordSnapshot> ReadTargetedRawRecords(
        string esmPath,
        HashSet<(string RecordSig, FormKey Key)> targets)
    {
        var results = new Dictionary<(string, FormKey), RawRecordSnapshot>();
        if (targets.Count == 0 || !File.Exists(esmPath)) return results;

        var wantedTopGroups = new HashSet<string>(StringComparer.Ordinal);
        foreach (var (sig, _) in targets)
        {
            wantedTopGroups.Add(sig);
            if (sig == "CELL") wantedTopGroups.Add("WRLD");
        }

        string pluginFileName = Path.GetFileName(esmPath);
        using var fs = File.OpenRead(esmPath);
        using var br = new BinaryReader(fs, Encoding.ASCII, leaveOpen: true);
        if (fs.Length < 24) return results;

        byte[] tes4Hdr = br.ReadBytes(24);
        if (tes4Hdr[0] != (byte)'T' || tes4Hdr[1] != (byte)'E' || tes4Hdr[2] != (byte)'S' || tes4Hdr[3] != (byte)'4')
            return results;
        uint tes4Size = BitConverter.ToUInt32(tes4Hdr, 4);
        byte[] tes4Body = br.ReadBytes((int)tes4Size);

        var fileMasters = new List<string>();
        int tp = 0;
        while (tp + 6 <= tes4Body.Length)
        {
            string s = Encoding.ASCII.GetString(tes4Body, tp, 4);
            ushort l = BitConverter.ToUInt16(tes4Body, tp + 4);
            tp += 6;
            if (tp + l > tes4Body.Length) break;
            if (s == "MAST")
                fileMasters.Add(Encoding.UTF8.GetString(tes4Body, tp, l).TrimEnd('\0').Trim());
            tp += l;
        }

        void ScanRange(long endPos, bool isTopLevel)
        {
            while (fs.Position + 24 <= endPos && results.Count < targets.Count)
            {
                long pos = fs.Position;
                byte[] rh = br.ReadBytes(24);
                string sig = Encoding.ASCII.GetString(rh, 0, 4);
                uint size = BitConverter.ToUInt32(rh, 4);

                if (sig == "GRUP")
                {
                    long gEnd = pos + size;
                    if (gEnd > endPos) gEnd = endPos;
                    uint gType = BitConverter.ToUInt32(rh, 12);
                    if (isTopLevel && gType == 0)
                    {
                        string label = Encoding.ASCII.GetString(rh, 8, 4);
                        if (!wantedTopGroups.Contains(label))
                        {
                            fs.Position = gEnd;
                            continue;
                        }
                    }
                    // Skip temporary/persistent cell children groups (types 8 and 9) unless we actually want REFR/ACHR
                    if ((gType == 8 || gType == 9) && !wantedTopGroups.Contains("REFR") && !wantedTopGroups.Contains("ACHR"))
                    {
                        fs.Position = gEnd;
                        continue;
                    }
                    ScanRange(gEnd, isTopLevel: false);
                    fs.Position = gEnd;
                    continue;
                }

                uint flags = BitConverter.ToUInt32(rh, 8);
                uint rawFid = BitConverter.ToUInt32(rh, 12);
                long bodyEnd = pos + 24L + size;
                if (bodyEnd > endPos) break;

                if (wantedTopGroups.Contains(sig))
                {
                    int mIdx = (int)((rawFid >> 24) & 0xFF);
                    string ownerName = mIdx < fileMasters.Count ? fileMasters[mIdx] : pluginFileName;
                    uint localId = rawFid & 0x00FFFFFFu;
                    if (ModKey.TryFromFileName(ownerName, out var ownerMk))
                    {
                        var fk = new FormKey(ownerMk, localId);
                        if (targets.Contains((sig, fk)) && !results.ContainsKey((sig, fk)))
                        {
                            byte[] body = br.ReadBytes((int)size);
                            if ((flags & 0x00040000u) != 0 && body.Length > 4)
                            {
                                using var msIn = new MemoryStream(body, 4, body.Length - 4);
                                using var z = new ZLibStream(msIn, CompressionMode.Decompress);
                                using var msOut = new MemoryStream();
                                z.CopyTo(msOut);
                                body = msOut.ToArray();
                            }
                            var subs = ParseSubrecords(body);
                            results[(sig, fk)] = new RawRecordSnapshot(flags, fileMasters, subs);
                        }
                    }
                }
                fs.Position = bodyEnd;
            }
        }

        ScanRange(fs.Length, isTopLevel: true);
        return results;
    }

    private static List<RawSubrecord> ParseSubrecords(byte[] body)
    {
        var list = new List<RawSubrecord>();
        int p = 0;
        uint? xxxx = null;
        while (p + 6 <= body.Length)
        {
            string tag = Encoding.ASCII.GetString(body, p, 4);
            uint len = BitConverter.ToUInt16(body, p + 4);
            p += 6;
            if (xxxx.HasValue)
            {
                len = xxxx.Value;
                xxxx = null;
            }
            if (tag == "XXXX" && len == 4 && p + 4 <= body.Length)
            {
                xxxx = BitConverter.ToUInt32(body, p);
                p += 4;
                continue;
            }
            if (p + len > body.Length) break;
            byte[] slice = new byte[len];
            Buffer.BlockCopy(body, p, slice, 0, (int)len);
            string hash = Sha256Hex(slice)[..12];
            list.Add(new RawSubrecord(tag, (int)len, hash, slice));
            p += (int)len;
        }
        return list;
    }

    /// <summary>
    /// Writes a minimal valid Starfield BTDX v2 GNRL BA2 archive containing the given entries.
    /// Used strictly by synthetic offline tests (FL-13).
    /// </summary>
    public static void WriteSyntheticBa2(string outPath, IReadOnlyList<(string EntryPath, byte[] Data, bool Compress)> entries)
    {
        using var fs = File.Create(outPath);
        using var bw = new BinaryWriter(fs, Encoding.UTF8, leaveOpen: false);

        // Prepare payloads
        var payloads = new List<(string Name, byte[] Payload, uint PackedSize, uint RealSize)>();
        foreach (var (ep, data, compress) in entries)
        {
            if (compress)
            {
                using var ms = new MemoryStream();
                using (var z = new ZLibStream(ms, CompressionLevel.Fastest, leaveOpen: true))
                    z.Write(data, 0, data.Length);
                byte[] comp = ms.ToArray();
                payloads.Add((ep, comp, (uint)comp.Length, (uint)data.Length));
            }
            else
            {
                payloads.Add((ep, data, 0u, (uint)data.Length));
            }
        }

        // Header: 24 bytes + 8 extra bytes (v2) = 32 bytes
        // Entries: count * 36 bytes
        long dataStart = 32L + payloads.Count * 36L;
        var offsets = new ulong[payloads.Count];
        long cur = dataStart;
        for (int i = 0; i < payloads.Count; i++)
        {
            offsets[i] = (ulong)cur;
            cur += payloads[i].Payload.Length;
        }
        ulong nameTableOffset = (ulong)cur;

        bw.Write(Encoding.ASCII.GetBytes("BTDX"));
        bw.Write(2u);
        bw.Write(Encoding.ASCII.GetBytes("GNRL"));
        bw.Write((uint)payloads.Count);
        bw.Write(nameTableOffset);
        bw.Write(1u); // v2 extra u32
        bw.Write(0u); // v2 extra u32

        for (int i = 0; i < payloads.Count; i++)
        {
            bw.Write(0u); // nameHash
            bw.Write(Encoding.ASCII.GetBytes("pex\0"));
            bw.Write(0u); // dirHash
            bw.Write(0x00100100u); // flags
            bw.Write(offsets[i]);
            bw.Write(payloads[i].PackedSize);
            bw.Write(payloads[i].RealSize);
            bw.Write(0xBAADF00Du);
        }

        foreach (var p in payloads)
            bw.Write(p.Payload);

        foreach (var p in payloads)
        {
            byte[] nb = Encoding.UTF8.GetBytes(p.Name);
            bw.Write((ushort)nb.Length);
            bw.Write(nb);
        }
    }

    /// <summary>
    /// Writes a minimal valid Starfield Papyrus v3.12 binary .pex payload with declared Auto properties.
    /// Used strictly by synthetic offline tests (FL-13).
    /// </summary>
    public static byte[] BuildSyntheticPex(
        string objectName,
        string parentName,
        string sourceName,
        long compileTimestampUnix,
        IReadOnlyList<(string Name, string Type)> autoProperties)
    {
        var strings = new List<string>();
        ushort Intern(string s)
        {
            int idx = strings.IndexOf(s);
            if (idx >= 0) return (ushort)idx;
            strings.Add(s);
            return (ushort)(strings.Count - 1);
        }

        ushort objIdx = Intern(objectName);
        ushort emptyIdx = Intern("");
        ushort parentIdx = Intern(parentName);
        var propIndices = new List<(ushort NameIdx, ushort TypeIdx, ushort VarIdx)>();
        foreach (var (pn, pt) in autoProperties)
        {
            propIndices.Add((Intern(pn), Intern(pt), Intern($"::{pn}_var")));
        }

        using var ms = new MemoryStream();
        using var bw = new BinaryWriter(ms, Encoding.UTF8, leaveOpen: true);

        void WriteWStr(string s)
        {
            byte[] b = Encoding.UTF8.GetBytes(s);
            bw.Write((ushort)b.Length);
            bw.Write(b);
        }

        bw.Write(new byte[] { 0xDE, 0xC0, 0x57, 0xFA }); // magic
        bw.Write((byte)3);                                // major
        bw.Write((byte)12);                               // minor (Starfield)
        bw.Write((ushort)4);                              // gameId (Starfield)
        bw.Write((ulong)compileTimestampUnix);
        WriteWStr(sourceName);
        WriteWStr("synthuser");
        WriteWStr("synthhost");

        bw.Write((ushort)strings.Count);
        foreach (string s in strings) WriteWStr(s);

        bw.Write((byte)0);   // hasDebug = 0
        bw.Write((ushort)0); // userFlags = 0
        bw.Write((ushort)1); // objectCount = 1

        // Build object body
        using var objMs = new MemoryStream();
        using (var obw = new BinaryWriter(objMs, Encoding.UTF8, leaveOpen: true))
        {
            obw.Write(parentIdx);
            obw.Write(emptyIdx); // doc
            obw.Write((byte)0);  // isConst
            obw.Write(0u);       // uflags
            obw.Write(emptyIdx); // autoState
            obw.Write((ushort)0); // structs
            obw.Write((ushort)0); // vars
            obw.Write((ushort)0); // guards (Starfield v3.12)
            obw.Write((ushort)propIndices.Count);
            foreach (var (pnIdx, ptIdx, varIdx) in propIndices)
            {
                obw.Write(pnIdx);
                obw.Write(ptIdx);
                obw.Write(emptyIdx); // doc
                obw.Write(0u);       // uflags
                obw.Write((byte)0x07); // read | write | auto
                obw.Write(varIdx);
            }
            obw.Write((ushort)0); // states
        }
        byte[] objBytes = objMs.ToArray();
        bw.Write(objIdx);
        bw.Write((uint)objBytes.Length);
        bw.Write(objBytes);

        return ms.ToArray();
    }
}
