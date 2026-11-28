using System.Text.Json;
using Mutagen.Bethesda;
using Mutagen.Bethesda.Plugins;
using Mutagen.Bethesda.Plugins.Binary.Parameters;
using Mutagen.Bethesda.Plugins.Records;
using Mutagen.Bethesda.Starfield;
using Noggog;

namespace AuditBundle;

static class SyntheticSelfTest
{
    public static int Run(string scratchDir)
    {
        string root = Path.GetFullPath(scratchDir);
        if (Directory.Exists(root)) Directory.Delete(root, true);
        Directory.CreateDirectory(root);

        string sfData = Path.Combine(root, "starfield", "Data");
        string sfseDir = Path.Combine(sfData, "SFSE", "Plugins");
        string bundleDir = Path.Combine(root, "bundle");
        string mmDir = Path.Combine(bundleDir, "map-markers");
        string scriptsDir = Path.Combine(root, "repo_scripts");
        Directory.CreateDirectory(sfData);
        Directory.CreateDirectory(sfseDir);
        Directory.CreateDirectory(bundleDir);
        Directory.CreateDirectory(mmDir);
        Directory.CreateDirectory(scriptsDir);

        var rel = StarfieldRelease.Starfield;
        var sfKey = ModKey.FromFileName("Starfield.esm");
        var bgsKey = ModKey.FromFileName("SFBGS004.esm");
        var portKey = ModKey.FromFileName("FO4Port.esm");
        var coreKey = ModKey.FromFileName("FO4TerrainCore.esm");
        var ngKey = ModKey.FromFileName("FO4SFNewGame.esm");
        var mmKey = ModKey.FromFileName("FO4SFMapMarkers.esm");
        var inactiveKey = ModKey.FromFileName("SynthInactive.esm");

        // 1. Synthetic Starfield.esm: StartupQuest_DO, MQ101 (non-SGE), SynthSfSgeQuest (SGE),
        //    MapMarker STAT, XMarker STAT, NAVI 00000FF1 (2 vanilla NVMI rows), 2 LSCRs, Mars LCTN
        var sf = new StarfieldMod(sfKey, rel);
        sf.ModHeader.Flags |= StarfieldModHeader.HeaderFlag.Master;
        var mq101 = new Quest(new FormKey(sfKey, 0x003448), rel) { EditorID = "MQ101" };
        var sfSge = new Quest(new FormKey(sfKey, 0x003449), rel)
        {
            EditorID = "SynthSfSgeQuest",
            Data = new QuestData { Flags = Quest.Flag.StartGameEnabled },
        };
        sf.Quests.Add(mq101);
        sf.Quests.Add(sfSge);
        sf.DefaultObjects.Add(new DefaultObject(new FormKey(sfKey, 0x00562D), rel)
        {
            EditorID = "StartupQuest_DO",
            Object = new FormLinkNullable<IStarfieldMajorRecordGetter>(mq101.FormKey),
        });
        sf.Statics.Add(new Static(new FormKey(sfKey, 0x000010), rel) { EditorID = "MapMarker" });
        sf.Statics.Add(new Static(new FormKey(sfKey, 0x00003B), rel) { EditorID = "XMarker" });
        sf.Locations.Add(new Location(new FormKey(sfKey, 0x000999), rel) { EditorID = "MarsLocation", Name = "Mars" });
        sf.LoadScreens.Add(new LoadScreen(new FormKey(sfKey, 0x000700), rel) { EditorID = "SynthLSCR_1" });
        sf.LoadScreens.Add(new LoadScreen(new FormKey(sfKey, 0x000701), rel) { EditorID = "SynthLSCR_2" });
        var sfNavi = new NavigationMeshInfoMap(new FormKey(sfKey, 0x000FF1), rel)
        {
            MapInfos =
            {
                new NavigationMapInfo { NavigationMesh = new FormLink<INavigationMeshGetter>(new FormKey(sfKey, 0x001001)) },
                new NavigationMapInfo { NavigationMesh = new FormLink<INavigationMeshGetter>(new FormKey(sfKey, 0x001002)) },
            },
        };
        sf.NavigationMeshInfoMaps.Add(sfNavi);
        sf.BeginWrite.ToPath(Path.Combine(sfData, sfKey.FileName)).WithNoLoadOrder().NoCheckIfLowerRangeDisallowed().Write();

        // 2. Synthetic SFBGS004.esm (Small master 0x0100) with 1 LSCR + 1 SGE QUST + 1 non-SGE QUST
        var bgs = new StarfieldMod(bgsKey, rel);
        bgs.ModHeader.Flags |= StarfieldModHeader.HeaderFlag.Master | (StarfieldModHeader.HeaderFlag)0x0100;
        bgs.LoadScreens.Add(new LoadScreen(new FormKey(bgsKey, 0x000800), rel) { EditorID = "SynthBgsLSCR" });
        bgs.Quests.Add(new Quest(new FormKey(bgsKey, 0x000810), rel)
        {
            EditorID = "SynthCreationSgeQuest",
            Data = new QuestData { Flags = Quest.Flag.StartGameEnabled },
        });
        bgs.Quests.Add(new Quest(new FormKey(bgsKey, 0x000811), rel)
        {
            EditorID = "SynthCreationNonSgeQuest",
        });
        bgs.BeginWrite.ToPath(Path.Combine(sfData, bgsKey.FileName)).WithNoLoadOrder().NoCheckIfLowerRangeDisallowed().Write();

        // 3. Synthetic FO4Port.esm: interior cell 0011F3 + NAVI override (1 port row, 0 vanilla rows)
        var port = new StarfieldMod(portKey, rel);
        port.ModHeader.Flags |= StarfieldModHeader.HeaderFlag.Master;
        var vcell = new Cell(new FormKey(portKey, 0x0011F3), rel)
        {
            EditorID = "FO4Port_Vault111Cryo",
            Flags = Cell.Flag.IsInteriorCell,
        };
        vcell.Persistent.Add(new PlacedObject(new FormKey(portKey, 0x001618), rel)
        {
            EditorID = "FO4Port_ExitLiftRef",
            Base = new FormLinkNullable<IPlaceableObjectGetter>(new FormKey(sfKey, 0x00003B)),
            Position = new P3Float(1, 2, 3),
        });
        port.Cells.Records.Add(new CellBlock { BlockNumber = 0, SubBlocks = { new CellSubBlock { BlockNumber = 0, Cells = { vcell } } } });
        port.NavigationMeshInfoMaps.Add(new NavigationMeshInfoMap(new FormKey(sfKey, 0x000FF1), rel)
        {
            MapInfos =
            {
                new NavigationMapInfo { NavigationMesh = new FormLink<INavigationMeshGetter>(new FormKey(portKey, 0x00EFA8)) },
            },
        });
        string portPath = Path.Combine(root, portKey.FileName);
        port.BeginWrite.ToPath(portPath).WithLoadOrder(new[] { sfKey })
            .WithKnownMasters(new[] { new KeyedMasterStyle(sfKey, MasterStyle.Full) })
            .WithExtraIncludedMasters(new[] { sfKey }).Write();

        // 4. Synthetic FO4TerrainCore.esm:
        //    - WRLD 000803 + LCTN 000802 (1 LCSR row) + TopCell 001805 (3 persistent refs across 3 coord boxes for fix (g))
        //    - Activator 0A2D4B (cog base) for fix (a) helper-return lookup
        //    - NAVI 00000FF1 override (3 own rows, 0 vanilla rows) for fix (e)
        var core = new StarfieldMod(coreKey, rel);
        core.ModHeader.Flags |= StarfieldModHeader.HeaderFlag.Master;
        var cogBase = new Mutagen.Bethesda.Starfield.Activator(new FormKey(coreKey, 0x0A2D4B), rel) { EditorID = "SynthCogBase" };
        core.Activators.Add(cogBase);
        var cwLoc = new Location(new FormKey(coreKey, 0x000802), rel)
        {
            EditorID = "FO4Core_CommonwealthLocation",
            Name = "SynthWorldLoc",
            MasterSpecialReferences = new ExtendedList<LocationCellStaticReference>
            {
                new LocationCellStaticReference
                {
                    LocationRefType = new FormLink<ILocationReferenceTypeGetter>(new FormKey(sfKey, 0x000100)),
                    Marker = new FormLink<IPlacedGetter>(new FormKey(coreKey, 0x0A775B)),
                    Location = new FormLink<IComplexLocationGetter>(new FormKey(coreKey, 0x000803)),
                    Grid = new P2Int16(0, 0),
                },
            },
        };
        core.Locations.Add(cwLoc);

        var cw = new Worldspace(new FormKey(coreKey, 0x000803), rel)
        {
            EditorID = "FO4Core_Commonwealth",
            Name = "SynthWorld",
            Flags = Worldspace.Flag.SmallWorld,
            Location = new FormLinkNullable<ILocationGetter>(cwLoc.FormKey),
            HNAM = new MemorySlice<byte>(new byte[] { 0 }),
        };
        // Raw-only box (-1275, 1305)
        var markerV111 = new PlacedObject(new FormKey(coreKey, 0x0A775B), rel)
        {
            EditorID = "FO4Core_CommonwealthMapMarkerVault111",
            Base = new FormLinkNullable<IPlaceableObjectGetter>(new FormKey(sfKey, 0x000010)),
            Position = new P3Float(-1275.31f, 1305.28f, 127.21f),
            MapMarker = new PlacedObjectMapMarker { Name = "Vault 111" },
        };
        // Overlap box (-1000, -1000)
        var anchor = new PlacedObject(new FormKey(coreKey, 0x000800), rel)
        {
            EditorID = "FO4Core_CommonwealthAnchor",
            Base = new FormLinkNullable<IPlaceableObjectGetter>(new FormKey(sfKey, 0x00003B)),
            Position = new P3Float(-1000.0f, -1000.0f, 100.0f),
        };
        // Merged-only box (-2475, -3500) INSIDE FO4TerrainCore.esm — proves fix (g) does NOT label by plugin name!
        var mergedOnlyRef = new PlacedObject(new FormKey(coreKey, 0x000801), rel)
        {
            EditorID = "SynthCoreMergedCoordRef",
            Base = new FormLinkNullable<IPlaceableObjectGetter>(new FormKey(sfKey, 0x00003B)),
            Position = new P3Float(-2475.0f, -3500.0f, 100.0f),
        };
        cw.TopCell = new Cell(new FormKey(coreKey, 0x001805), rel)
        {
            Flags = Cell.Flag.HasWater,
            Persistent = { anchor, mergedOnlyRef, markerV111 },
        };
        core.Worldspaces.Add(cw);
        core.NavigationMeshInfoMaps.Add(new NavigationMeshInfoMap(new FormKey(sfKey, 0x000FF1), rel)
        {
            MapInfos =
            {
                new NavigationMapInfo { NavigationMesh = new FormLink<INavigationMeshGetter>(new FormKey(coreKey, 0x002001)) },
                new NavigationMapInfo { NavigationMesh = new FormLink<INavigationMeshGetter>(new FormKey(coreKey, 0x002002)) },
                new NavigationMapInfo { NavigationMesh = new FormLink<INavigationMeshGetter>(new FormKey(coreKey, 0x002003)) },
            },
        });
        core.BeginWrite.ToPath(Path.Combine(bundleDir, coreKey.FileName)).WithLoadOrder(new[] { sfKey })
            .WithKnownMasters(new[] { new KeyedMasterStyle(sfKey, MasterStyle.Full) })
            .WithExtraIncludedMasters(new[] { sfKey }).Write();

        // 5. Synthetic FO4SFNewGame.esm:
        //    - Discovery marker 000827 in interior cell 00081C (fix a)
        //    - Override of FO4Port cell 0011F3 with modified cell flags (proves fix (f) detects real CELL header diffs!)
        //    - StartupQuest_DO override + StartGameEnabled QUST with VMAD exercising (a) and (d)
        var unloadedKey = ModKey.FromFileName("FO4UnloadedMaster.esm");
        var ng = new StarfieldMod(ngKey, rel);
        ng.ModHeader.Flags |= StarfieldModHeader.HeaderFlag.Master;
        var startCell = new Cell(new FormKey(ngKey, 0x00081C), rel)
        {
            EditorID = "SynthStartCell",
            Flags = Cell.Flag.IsInteriorCell,
            Persistent =
            {
                new PlacedObject(new FormKey(ngKey, 0x000827), rel)
                {
                    EditorID = "SynthDiscoveryMarker",
                    Base = new FormLinkNullable<IPlaceableObjectGetter>(new FormKey(sfKey, 0x000010)),
                    Position = new P3Float(0, 0, -10),
                    MapMarker = new PlacedObjectMapMarker { Name = "SynthArrival" },
                },
            },
        };
        var modPortCell = new Cell(vcell.FormKey, rel)
        {
            EditorID = vcell.EditorID,
            Flags = Cell.Flag.IsInteriorCell | Cell.Flag.HasWater,
        };
        ng.Cells.Records.Add(new CellBlock
        {
            BlockNumber = 0,
            SubBlocks = { new CellSubBlock { BlockNumber = 0, Cells = { startCell, modPortCell } } },
        });
        var ngQuest = new Quest(new FormKey(ngKey, 0x000800), rel)
        {
            EditorID = "FO4SF_NewGame",
            Data = new QuestData { Flags = Quest.Flag.StartGameEnabled },
        };
        var msg = new Message(new FormKey(ngKey, 0x000801), rel) { EditorID = "FO4SF_NewGameElevator", Name = "SynthPrompt" };
        ng.Messages.Add(msg);
        ngQuest.VirtualMachineAdapter = new QuestAdapter
        {
            Scripts =
            {
                new ScriptEntry
                {
                    Name = "SynthNewGameScript",
                    Properties =
                    {
                        new ScriptObjectProperty { Name = "NoneProp", Object = new FormLink<IStarfieldMajorRecordGetter>(FormKey.Null) },
                        new ScriptObjectProperty { Name = "CrossAnchor", Object = new FormLink<IStarfieldMajorRecordGetter>(markerV111.FormKey) },
                        new ScriptObjectProperty { Name = "UnloadedMasterProp", Object = new FormLink<IStarfieldMajorRecordGetter>(new FormKey(unloadedKey, 0x000800)) },
                        new ScriptObjectProperty { Name = "WrongTypeProp", Object = new FormLink<IStarfieldMajorRecordGetter>(msg.FormKey) },
                        new ScriptIntProperty { Name = "DiscoveryId", Data = 0x000827 },
                        new ScriptStringProperty { Name = "DiscoveryPlugin", Data = ngKey.FileName.String },
                        new ScriptIntListProperty { Name = "CogBaseIds", Data = { 0x0A2D4B } },
                    },
                },
                new ScriptEntry
                {
                    Name = "SynthExternalUntypedScript",
                    Properties =
                    {
                        new ScriptObjectProperty { Name = "UntypedRef", Object = new FormLink<IStarfieldMajorRecordGetter>(msg.FormKey) },
                    },
                },
            },
        };
        ng.Quests.Add(ngQuest);
        ng.DefaultObjects.Add(new DefaultObject(new FormKey(sfKey, 0x00562D), rel)
        {
            EditorID = "StartupQuest_DO",
            Object = new FormLinkNullable<IStarfieldMajorRecordGetter>(ngQuest.FormKey),
        });
        ng.BeginWrite.ToPath(Path.Combine(bundleDir, ngKey.FileName))
            .WithLoadOrder(new[] { sfKey, portKey, coreKey, unloadedKey })
            .WithKnownMasters(new[]
            {
                new KeyedMasterStyle(sfKey, MasterStyle.Full),
                new KeyedMasterStyle(portKey, MasterStyle.Full),
                new KeyedMasterStyle(coreKey, MasterStyle.Full),
                new KeyedMasterStyle(unloadedKey, MasterStyle.Full),
            })
            .WithExtraIncludedMasters(new[] { sfKey, portKey, coreKey, unloadedKey }).Write();

        // 6. Synthetic FO4SFMapMarkers.esm:
        //    - Byte-identical WRLD & TopCell header copy (fix f)
        //    - LCTN override differing ONLY in LCSR (1 -> 2 rows, 20 -> 40 bytes) (fix f)
        //    - Overrides markerV111 (persistent ref deduplication test: fix e)
        //    - Adds own non-MapMarker PlacedObject 0008F0 (XMarker base 00003B) into Markers[1] (fix e!)
        var mm = new StarfieldMod(mmKey, rel);
        mm.ModHeader.Flags |= StarfieldModHeader.HeaderFlag.Master;
        var mmLoc = cwLoc.DeepCopy();
        mmLoc.MasterSpecialReferences!.Add(new LocationCellStaticReference
        {
            LocationRefType = new FormLink<ILocationReferenceTypeGetter>(new FormKey(sfKey, 0x000100)),
            Marker = new FormLink<IPlacedGetter>(new FormKey(mmKey, 0x0008F0)),
            Location = new FormLink<IComplexLocationGetter>(new FormKey(coreKey, 0x000803)),
            Grid = new P2Int16(1, 1),
        });
        mm.Locations.Add(mmLoc);

        var mmLandingPad = new PlacedObject(new FormKey(mmKey, 0x0008F0), rel)
        {
            EditorID = "SynthLandingPad",
            Base = new FormLinkNullable<IPlaceableObjectGetter>(new FormKey(sfKey, 0x00003B)),
            Position = new P3Float(-759.5f, 2196.0f, 61.8f),
        };
        var mmCw = new Worldspace(cw.FormKey, rel)
        {
            EditorID = cw.EditorID,
            Name = cw.Name?.String,
            Flags = cw.Flags,
            Location = new FormLinkNullable<ILocationGetter>(cw.Location.FormKey),
            HNAM = new MemorySlice<byte>(new byte[] { 0 }),
            TopCell = new Cell(cw.TopCell.FormKey, rel)
            {
                Flags = cw.TopCell.Flags,
                Persistent =
                {
                    new PlacedObject(markerV111.FormKey, rel)
                    {
                        EditorID = markerV111.EditorID,
                        Base = new FormLinkNullable<IPlaceableObjectGetter>(new FormKey(sfKey, 0x000010)),
                        Position = new P3Float(-1275.31f, 1305.28f, 129.71f),
                        MapMarker = new PlacedObjectMapMarker { Name = "Vault 111" },
                    },
                    mmLandingPad,
                },
            },
        };
        mm.Worldspaces.Add(mmCw);
        mm.Quests.Add(new Quest(new FormKey(mmKey, 0x000800), rel)
        {
            EditorID = "FO4SF_MapMarkersQuest",
            Data = new QuestData { Flags = Quest.Flag.StartGameEnabled },
            VirtualMachineAdapter = new QuestAdapter
            {
                Scripts =
                {
                    new ScriptEntry
                    {
                        Name = "FO4SF_MapMarkers",
                        Properties =
                        {
                            new ScriptObjectListProperty
                            {
                                Name = "Markers",
                                Objects =
                                {
                                    new ScriptObjectProperty { Object = new FormLink<IStarfieldMajorRecordGetter>(markerV111.FormKey) },
                                    new ScriptObjectProperty { Object = new FormLink<IStarfieldMajorRecordGetter>(mmLandingPad.FormKey) },
                                },
                            },
                        },
                    },
                },
            },
        });
        string mmPath = Path.Combine(mmDir, mmKey.FileName);
        mm.BeginWrite.ToPath(mmPath).WithLoadOrder(new[] { sfKey, coreKey })
            .WithKnownMasters(new[] { new KeyedMasterStyle(sfKey, MasterStyle.Full), new KeyedMasterStyle(coreKey, MasterStyle.Full) })
            .WithExtraIncludedMasters(new[] { sfKey, coreKey }).Write();

        // 7. Synthetic Plugins.txt (fix c): active plugins + one inactive plugin
        string pluginsTxt = Path.Combine(root, "Plugins.txt");
        File.WriteAllText(pluginsTxt,
            "# Synthetic Plugins.txt\n" +
            $"*{portKey.FileName}\n" +
            $"{inactiveKey.FileName}\n" +
            $"*{coreKey.FileName}\n" +
            $"*{ngKey.FileName}\n" +
            $"*{mmKey.FileName}\n");

        // 8. Synthetic SFSE plugins directory (fix c)
        File.WriteAllBytes(Path.Combine(sfseDir, "SynthBorder.dll"), new byte[] { 0x4D, 0x5A, 0x90, 0x00 });
        File.WriteAllText(Path.Combine(sfseDir, "SynthBorder.ini"), "[General]\nMode=2\n");
        File.WriteAllText(Path.Combine(sfseDir, "SynthMarkers.tsv"), "id\tname\n0A775B\tVault 111\n");

        // 9. Synthetic .psc files (fixes a, b, d)
        string ngPscPath = Path.Combine(scriptsDir, "SynthNewGameScript.psc");
        File.WriteAllText(ngPscPath,
            "Scriptname SynthNewGameScript extends Quest\n" +
            "ObjectReference Property NoneProp Auto\n" +
            "ObjectReference Property CrossAnchor Auto\n" +
            "ObjectReference Property UnloadedMasterProp Auto\n" +
            "Actor Property WrongTypeProp Auto\n" +
            "ObjectReference Property UnboundOptional Auto\n" +
            "float Property UnboundDefault = 1.5 Auto Const\n" +
            "int Property DiscoveryId = 0 Auto\n" +
            "string Property DiscoveryPlugin = \"\" Auto\n" +
            "int[] Property CogBaseIds Auto\n" +
            "string CorePlugin = \"FO4TerrainCore.esm\"\n" +
            "string Function ActiveCorePlugin()\n" +
            "    return CorePlugin\n" +
            "EndFunction\n" +
            "int Function PairCogBaseId(string pairId)\n" +
            "    int idx = 0\n" +
            "    return CogBaseIds[idx]\n" +
            "EndFunction\n" +
            "Event OnQuestInit()\n" +
            "    StartTimer(1.0, 1)\n" +
            "    string discPlugin = DiscoveryPlugin\n" +
            "    if discPlugin == \"\"\n" +
            "        discPlugin = CorePlugin\n" +
            "    endif\n" +
            "    Form d = Game.GetFormFromFile(DiscoveryId, discPlugin)\n" +
            "    int baseId = PairCogBaseId(\"p0\")\n" +
            "    string cp = ActiveCorePlugin()\n" +
            "    Form c = Game.GetFormFromFile(baseId, cp)\n" +
            "    Form m = Game.GetFormFromFile(0x0A775B, cp)\n" +
            "EndEvent\n" +
            "Form Function DynamicLookup(int dynamicId)\n" +
            "    return Game.GetFormFromFile(dynamicId, \"FO4TerrainCore.esm\")\n" +
            "EndFunction\n");
        string stalePscPath = Path.Combine(scriptsDir, "SynthStaleScript.psc");
        File.WriteAllText(stalePscPath,
            "Scriptname SynthStaleScript extends ObjectReference\n" +
            "float Property KeptProp Auto\n" +
            "int Property AddedInPscOnly Auto\n");
        string mmPscPath = Path.Combine(scriptsDir, "FO4SF_MapMarkers.psc");
        File.WriteAllText(mmPscPath,
            "Scriptname FO4SF_MapMarkers extends Quest\n" +
            "ObjectReference[] Property Markers Auto\n");
        File.SetLastWriteTimeUtc(ngPscPath, new DateTime(2026, 11, 27, 22, 0, 0, DateTimeKind.Utc));
        File.SetLastWriteTimeUtc(stalePscPath, new DateTime(2026, 11, 27, 22, 0, 0, DateTimeKind.Utc));
        File.SetLastWriteTimeUtc(mmPscPath, new DateTime(2026, 11, 27, 22, 0, 0, DateTimeKind.Utc));

        // 10. Synthetic BA2 archives with compiled .pex files (fix b: raw, zlib, stale+mismatch, inactive archive)
        long freshTs = new DateTimeOffset(2026, 11, 27, 22, 10, 0, TimeSpan.Zero).ToUnixTimeSeconds();
        long staleTs = new DateTimeOffset(2026, 10, 15, 12, 0, 0, TimeSpan.Zero).ToUnixTimeSeconds();
        byte[] freshPex = BinaryInspectors.BuildSyntheticPex(
            "SynthNewGameScript", "Quest", "SynthNewGameScript.psc", freshTs,
            new[]
            {
                ("NoneProp", "ObjectReference"),
                ("CrossAnchor", "ObjectReference"),
                ("UnloadedMasterProp", "ObjectReference"),
                ("WrongTypeProp", "Actor"),
                ("UnboundOptional", "ObjectReference"),
                ("UnboundDefault", "Float"),
                ("DiscoveryId", "Int"),
                ("DiscoveryPlugin", "String"),
                ("CogBaseIds", "Int[]"),
            });
        byte[] staleMismatchPex = BinaryInspectors.BuildSyntheticPex(
            "SynthStaleScript", "ObjectReference", "SynthStaleScript.psc", staleTs,
            new[] { ("KeptProp", "Float") }); // intentionally missing AddedInPscOnly!

        BinaryInspectors.WriteSyntheticBa2(
            Path.Combine(sfData, "FO4TerrainCore - Main.ba2"),
            new[] { ("scripts/synthnewgamescript.pex", freshPex, false) });
        BinaryInspectors.WriteSyntheticBa2(
            Path.Combine(sfData, "FO4Port - Main.ba2"),
            new[] { ("scripts/synthstalescript.pex", staleMismatchPex, true) });
        BinaryInspectors.WriteSyntheticBa2(
            Path.Combine(sfData, "SynthInactive - Main.ba2"),
            new[] { ("scripts/synthinactive.pex", staleMismatchPex, false) });

        // Synthetic bundle_plan.json
        File.WriteAllText(Path.Combine(bundleDir, "bundle_plan.json"), JsonSerializer.Serialize(new
        {
            plugins = new[] { coreKey.FileName.String, ngKey.FileName.String },
        }));

        string outJson = Path.Combine(root, "audit_out.json");
        var report = BundleAuditor.Run(bundleDir, portPath, outJson, sfData, mmPath, scriptsDir, pluginsTxt, sfseDir);
        File.WriteAllText(outJson, JsonSerializer.Serialize(report, new JsonSerializerOptions { WriteIndented = true }));

        static void Require(bool cond, string msg)
        {
            if (!cond) throw new InvalidOperationException("selftest failed: " + msg);
        }

        // Core checks
        Require(report.Overrides.OfficialOverrideCount == 3, $"expected 3 official overrides (2 NAVI + 1 DFOB), got {report.Overrides.OfficialOverrideCount}");
        Require(report.StarfieldLeftovers.OfficialLscrTotal == 3, $"expected 3 official LSCRs, got {report.StarfieldLeftovers.OfficialLscrTotal}");
        Require(report.StarfieldLeftovers.Messages.Count == 1, "expected 1 message");

        // (a) Local variable + helper return GetFormFromFile + explicit unresolved tracking
        var discFocus = report.SharedRecords.FocusForms.Single(f => f.FormKey == "000827:FO4SFNewGame.esm");
        Require(discFocus.ReferenceSites.Any(s => s.Contains("0x000827") && s.Contains("SynthNewGameScript.psc")),
            "fix (a) failed: 0B000827 local-var GetFormFromFile site not resolved");
        var cogFocus = report.SharedRecords.FocusForms.Single(f => f.FormKey == "0A2D4B:FO4TerrainCore.esm");
        Require(cogFocus.PluginTouchCount == 2 && cogFocus.ReferenceSites.Any(s => s.Contains("0x0A2D4B")),
            $"fix (a) failed: 040A2D4B helper-return GetFormFromFile not resolved (touches={cogFocus.PluginTouchCount})");
        var v111Focus = report.SharedRecords.FocusForms.Single(f => f.FormKey == "0A775B:FO4TerrainCore.esm");
        Require(v111Focus.ReferenceSites.Any(s => s.Contains("0x0A775B") && s.Contains("SynthNewGameScript.psc")),
            "fix (a) failed: 040A775B ActiveCorePlugin() GetFormFromFile not resolved");
        Require(report.ScriptBindings.UnresolvedGetFormCount == 1
                && report.ScriptBindings.UnresolvedGetFormCalls.Any(u => u.IdExpr == "dynamicId"),
            $"fix (a) failed: expected 1 unresolved dynamic GetFormFromFile call, got {report.ScriptBindings.UnresolvedGetFormCount}");

        // (b) Installed .pex & BA2 inspection (raw + zlib + stale + property mismatch + inactive archive)
        Require(report.InstalledScripts.PexCount == 3, $"fix (b) failed: expected 3 installed .pex, got {report.InstalledScripts.PexCount}");
        Require(report.InstalledScripts.StaleCount >= 1, $"fix (b) failed: expected >= 1 stale .pex, got {report.InstalledScripts.StaleCount}");
        Require(report.InstalledScripts.PropertyMismatchCount >= 1, $"fix (b) failed: expected >= 1 property mismatch, got {report.InstalledScripts.PropertyMismatchCount}");
        Require(report.InstalledScripts.InactiveArchivePexCount == 1, $"fix (b) failed: expected 1 inactive archive .pex, got {report.InstalledScripts.InactiveArchivePexCount}");
        var staleEntry = report.InstalledScripts.Scripts.Single(s => s.Archive == "FO4Port - Main.ba2");
        Require(staleEntry.PscOnlyProperties.Contains("AddedInPscOnly") && staleEntry.StaleAgainstPsc,
            "fix (b) failed: zlib BA2 stale/property mismatch not detected on FO4Port - Main.ba2");

        // (c) Real Plugins.txt + Data\SFSE\Plugins inventory
        Require(report.LoadOrderSource == "plugins_txt", $"fix (c) failed: expected plugins_txt load order, got {report.LoadOrderSource}");
        Require(report.PluginsTxtEntries.Count == 5 && report.PluginsTxtEntries.Count(e => !e.Active) == 1,
            "fix (c) failed: expected 5 Plugins.txt entries with 1 inactive");
        Require(report.SfsePlugins.Count == 3 && report.SfsePlugins.Any(f => f.Name == "SynthBorder.dll" && f.Sha256.Length == 64),
            $"fix (c) failed: expected 3 SFSE files with sha256, got {report.SfsePlugins.Count}");

        // (d) Unbound declared Auto properties + untyped VMAD object properties
        Require(report.ScriptBindings.NonePropertyCount == 1, $"fix (d) failed: expected 1 None property, got {report.ScriptBindings.NonePropertyCount}");
        Require(report.ScriptBindings.UnboundAutoPropertyCount == 2,
            $"fix (d) failed: expected 2 unbound Auto properties, got {report.ScriptBindings.UnboundAutoPropertyCount}");
        Require(report.ScriptBindings.UntypedObjectPropertyCount == 1,
            $"fix (d) failed: expected 1 untyped object property, got {report.ScriptBindings.UntypedObjectPropertyCount}");
        Require(report.ScriptBindings.WrongTypeCount == 1, $"expected 1 wrong_type binding, got {report.ScriptBindings.WrongTypeCount}");

        // (e) Deduplicated persistent ref counts + non_map_markers_in_quest_arrays + numeric nvmi_count
        Require(report.PersistentReferences.TotalPersistentRefs == 6,
            $"fix (e) failed: expected 6 distinct persistent refs, got {report.PersistentReferences.TotalPersistentRefs}");
        Require(report.PersistentReferences.TotalPersistentRecordsIncludingOverrides == 7
                && report.PersistentReferences.OverridePersistentRefCount == 1,
            "fix (e) failed: override deduplication counts mismatch");
        Require(report.PersistentReferences.ByCellDistinct.GetValueOrDefault("001805:FO4TerrainCore.esm") == 4,
            $"fix (e) failed: expected 4 distinct refs in 04001805 (not 5), got {report.PersistentReferences.ByCellDistinct.GetValueOrDefault("001805:FO4TerrainCore.esm")}");
        Require(report.SharedRecords.MapMarkerInventory.NonMapMarkersInQuestArrays.Count == 1
                && report.SharedRecords.MapMarkerInventory.NonMapMarkersInQuestArrays[0].Contains("SynthLandingPad"),
            "fix (e) failed: non-MapMarker PlacedObject missing from non_map_markers_in_quest_arrays");
        var portNaviOvr = report.Overrides.OfficialOverrides.Single(o => o.Plugin == "FO4Port.esm" && o.RecordType == "NavigationMeshInfoMap");
        var coreNaviOvr = report.Overrides.OfficialOverrides.Single(o => o.Plugin == "FO4TerrainCore.esm" && o.RecordType == "NavigationMeshInfoMap");
        Require(portNaviOvr.NaviSummary != null && portNaviOvr.NaviSummary.NvmiCountBefore == 2 && portNaviOvr.NaviSummary.NvmiCountAfter == 1 && portNaviOvr.NaviSummary.VanillaRowsRetained == 0,
            "fix (e) failed: FO4Port NAVI numeric nvmi_count mismatch");
        Require(coreNaviOvr.NaviSummary != null && coreNaviOvr.NaviSummary.NvmiCountBefore == 2 && coreNaviOvr.NaviSummary.NvmiCountAfter == 3 && coreNaviOvr.NaviSummary.VanillaRowsRetained == 0,
            "fix (e) failed: FO4TerrainCore NAVI numeric nvmi_count mismatch");
        Require(!portNaviOvr.Changes.Any(c => c.Contains("BinaryOverlay")),
            "fix (e) failed: C# BinaryOverlay type name leaked into NAVI changes");

        // (f) Full raw subrecord diff for WRLD, CELL, LCTN
        var wrldOvr = report.Overrides.OurCrossPluginOverrides.Single(o => o.Plugin == "FO4SFMapMarkers.esm" && o.RecordType == "Worldspace");
        var cellIdentOvr = report.Overrides.OurCrossPluginOverrides.Single(o => o.Plugin == "FO4SFMapMarkers.esm" && o.RecordType == "Cell");
        var cellModOvr = report.Overrides.OurCrossPluginOverrides.Single(o => o.Plugin == "FO4SFNewGame.esm" && o.RecordType == "Cell");
        var lctnOvr = report.Overrides.OurCrossPluginOverrides.Single(o => o.Plugin == "FO4SFMapMarkers.esm" && o.RecordType == "Location");
        Require(wrldOvr.HeaderSubrecordsByteIdentical == true && wrldOvr.ChildCountChanges?.Count > 0,
            "fix (f) failed: expected byte-identical WRLD copy with separate child_count_changes");
        Require(cellIdentOvr.HeaderSubrecordsByteIdentical == true && cellIdentOvr.ChildCountChanges?.Count > 0,
            "fix (f) failed: expected byte-identical 04001805 CELL header with separate child_count_changes");
        Require(cellModOvr.HeaderSubrecordsByteIdentical == false
                && cellModOvr.SubrecordDiffs!.Any(d => d.Tag == "DATA" && d.Status == "modified"),
            "fix (f) failed: expected modified DATA detected on FO4SFNewGame CELL override");
        Require(lctnOvr.HeaderSubrecordsByteIdentical == false
                && lctnOvr.SubrecordDiffs!.Count(d => d.Status != "identical") == 1
                && lctnOvr.SubrecordDiffs!.Any(d => d.Tag == "LCSR" && d.Status == "modified" && d.BeforeBytes == 20 && d.AfterBytes == 40),
            "fix (f) failed: expected LCTN override to differ ONLY in LCSR (20B -> 40B)");

        // (g) Drop plugin-name frame label (pure geometry classification)
        Require(!report.PersistentReferences.Refs.Any(r => r.Frame.Contains("raw_authored") || r.Frame.Contains("merged_authored")),
            "fix (g) failed: plugin-name inferred raw_authored/merged_authored frame label still present");
        var mergedCoreRefEntry = report.PersistentReferences.Refs.Single(r => r.EditorId == "SynthCoreMergedCoordRef");
        Require(mergedCoreRefEntry.Frame == "exterior_coords_in_merged_box_only",
            $"fix (g) failed: FO4TerrainCore ref at merged coords misclassified as {mergedCoreRefEntry.Frame}");

        // Official ESM StartGameEnabled quest counts
        Require(report.UnpromptedExecution.OfficialSgeQuestTotal == 2
                && report.UnpromptedExecution.OfficialSgeByPlugin.Single(p => p.Plugin == "Starfield.esm").SgeQuests == 1
                && report.UnpromptedExecution.OfficialSgeByPlugin.Single(p => p.Plugin == "SFBGS004.esm").SgeQuests == 1,
            $"official SGE quest count failed: got total={report.UnpromptedExecution.OfficialSgeQuestTotal}");

        Console.WriteLine($"audit-bundle selftest OK: official_overrides={report.Overrides.OfficialOverrideCount}, " +
                          $"shared={report.SharedRecords.AllSharedCount}, none_props={report.ScriptBindings.NonePropertyCount}, " +
                          $"unbound_auto={report.ScriptBindings.UnboundAutoPropertyCount}, untyped_obj={report.ScriptBindings.UntypedObjectPropertyCount}, " +
                          $"unresolved_getform={report.ScriptBindings.UnresolvedGetFormCount}, " +
                          $"persistent_distinct={report.PersistentReferences.TotalPersistentRefs}, " +
                          $"installed_pex={report.InstalledScripts.PexCount}, sfse={report.SfsePlugins.Count}, " +
                          $"official_sge={report.UnpromptedExecution.OfficialSgeQuestTotal}, lscr_official={report.StarfieldLeftovers.OfficialLscrTotal}");
        return 0;
    }
}
