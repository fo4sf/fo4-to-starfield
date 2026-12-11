// WeaponsEarly: builds and verifies FO4SFWeaponsEarly.esm from an extracted Fallout4.esm JSON spec.
//
// FO4SFWeaponsEarly.esm is an additive, Master-flagged plugin mastering only Starfield.esm (zero WRLD/CELL
// overrides, crash-T1 safe per D-RULE-11) containing:
//   - KYWD: attachment-point (ap_*) and mod-association (ma_*) keywords for early-game weapon families
//   - EXPL & PROJ: early-game thrown explosive records (Frag Grenade, Molotov Cocktail)
//   - AMMO: early-game ammunition records with runtime-extracted value, weight, name, short name, and NIF path
//   - WEAP: early-game weapon records with runtime-extracted physical/energy damage, fire rate, range, reach,
//           AP cost, weight, value, ammo capacity, attach slots, ma_* keyword, and converted BS-173 NIF path
//   - OMOD: default and craftable WeaponModification attachments linked to AttachPoint and TargetOmodKeywords
//   - COBJ: Weapons Workbench ConstructibleObject recipes for craftable attachments mapped to Starfield IRES
//   - LVLI: Vault 111 & Concord Raider, Boss, Melee, Citizen/Settler, and Minuteman weapon LeveledItem lists
//
// usage:
//   WeaponsEarly build <Starfield.esm> <spec.json> <out_dir>
//   WeaponsEarly check <FO4SFWeaponsEarly.esm> <Starfield.esm> <spec.json>
//   WeaponsEarly selftest <scratch_dir>

using System.Globalization;
using System.Text.Json;
using System.Text.Json.Serialization;
using Mutagen.Bethesda;
using Mutagen.Bethesda.Plugins;
using Mutagen.Bethesda.Plugins.Binary.Parameters;
using Mutagen.Bethesda.Plugins.Masters;
using Mutagen.Bethesda.Plugins.Records;
using Mutagen.Bethesda.Starfield;
using Noggog;

try
{
    if (args.Length == 4 && args[0] == "build")
        return WeaponsEarlyWriter.Build(args[1], args[2], args[3]);
    if (args.Length == 4 && args[0] == "check")
        return WeaponsEarlyWriter.Check(args[1], args[2], args[3]);
    if (args.Length == 2 && args[0] == "selftest")
        return WeaponsEarlyWriter.SelfTest(args[1]);
}
catch (WeaponsEarlyWriter.Refusal r)
{
    Console.Error.WriteLine("refused: " + r.Message);
    return 1;
}

Console.Error.WriteLine(
    "usage:\n" +
    "  WeaponsEarly build <Starfield.esm> <spec.json> <out_dir>\n" +
    "  WeaponsEarly check <FO4SFWeaponsEarly.esm> <Starfield.esm> <spec.json>\n" +
    "  WeaponsEarly selftest <scratch_dir>");
return 2;

public static class WeaponsEarlyWriter
{
    public sealed class Refusal(string m) : Exception(m);

    static readonly ModKey SfEsm = ModKey.FromFileName("Starfield.esm");
    static readonly ModKey PluginKey = ModKey.FromFileName("FO4SFWeaponsEarly.esm");

    // Starfield.esm system damage type, animation grip keywords, and impact data sets
    static readonly FormKey DtEnergyKey = new(SfEsm, 0x00060A81);
    static readonly FormKey AnimGripPistolKwKey = new(SfEsm, 0x0000E6C5);
    static readonly FormKey AnimM1919KwKey = new(SfEsm, 0x0019A60E);
    static readonly FormKey AnimOneHandedKwKey = new(SfEsm, 0x000143AA);
    static readonly FormKey AnimGripExtendedLowKwKey = new(SfEsm, 0x00042AD4);
    static readonly FormKey AnimOrionKwKey = new(SfEsm, 0x002773C7);
    static readonly FormKey AnimGripHeavyKwKey = new(SfEsm, 0x00016759);
    static readonly FormKey AnimMicrogunKwKey = new(SfEsm, 0x001C4C33);
    static readonly FormKey TeammateDontUseAmmoKwKey = new(SfEsm, 0x0023F1CA);
    static readonly FormKey SfSpelCritLaserDisintKey = new(SfEsm, 0x0024EF1F);
    static readonly FormKey WorkbenchWeaponKwKey = new(SfEsm, 0x002CE1C0);

    static readonly FormKey IpdsBulletKey = new(SfEsm, 0x0000D02C);
    static readonly FormKey IpdsMeleeBladeSmallKey = new(SfEsm, 0x00055DC3);
    static readonly FormKey IpdsMeleeBladeMediumKey = new(SfEsm, 0x0005C498);
    static readonly FormKey IpdsOrionLaserKey = new(SfEsm, 0x001C1162);
    static readonly FormKey IpdsExplosiveKey = new(SfEsm, 0x0015CCFD);
    static readonly FormKey IpdsUnarmedBashKey = new(SfEsm, 0x00252B4C);
    static readonly FormKey IpdsCoachmanShotgunKey = new(SfEsm, 0x001D7FEC);

    public sealed class EarlySpec
    {
        [JsonPropertyName("plugin_name")] public string PluginName { get; set; } = "FO4SFWeaponsEarly.esm";
        [JsonPropertyName("keywords")] public List<KeywordSpec> Keywords { get; set; } = new();
        [JsonPropertyName("ammos")] public List<AmmoSpec> Ammos { get; set; } = new();
        [JsonPropertyName("weapons")] public List<WeaponSpec> Weapons { get; set; } = new();
        [JsonPropertyName("omods")] public List<OmodSpec> Omods { get; set; } = new();
        [JsonPropertyName("cobjs")] public List<CobjSpec> Cobjs { get; set; } = new();
        [JsonPropertyName("lvlis")] public List<LvliSpec> Lvlis { get; set; } = new();
    }

    public sealed class KeywordSpec
    {
        [JsonPropertyName("edid_out")] public string EdidOut { get; set; } = "";
        [JsonPropertyName("kind")] public string Kind { get; set; } = "";
    }

    public sealed class AmmoSpec
    {
        [JsonPropertyName("edid_out")] public string EdidOut { get; set; } = "";
        [JsonPropertyName("full_name")] public string FullName { get; set; } = "";
        [JsonPropertyName("short_name")] public string ShortName { get; set; } = "";
        [JsonPropertyName("value")] public uint Value { get; set; }
        [JsonPropertyName("weight")] public float Weight { get; set; }
        [JsonPropertyName("non_playable")] public bool NonPlayable { get; set; }
        [JsonPropertyName("model")] public string Model { get; set; } = "";
        [JsonPropertyName("sf_donor_edid")] public string SfDonorEdid { get; set; } = "";
    }

    public sealed class EffectiveStats
    {
        [JsonPropertyName("effective_weight")] public float Weight { get; set; }
        [JsonPropertyName("effective_value")] public uint Value { get; set; }
        [JsonPropertyName("effective_physical_damage")] public float PhysicalDamage { get; set; }
        [JsonPropertyName("effective_energy_damage")] public ushort EnergyDamage { get; set; }
        [JsonPropertyName("effective_capacity")] public ushort Capacity { get; set; }
        [JsonPropertyName("effective_speed")] public float Speed { get; set; } = 1.0f;
        [JsonPropertyName("effective_attack_delay_sec")] public float AttackDelaySec { get; set; }
        [JsonPropertyName("effective_ap_cost")] public float ApCost { get; set; }
        [JsonPropertyName("effective_min_range_m")] public float MinRangeM { get; set; }
        [JsonPropertyName("effective_max_range_m")] public float MaxRangeM { get; set; }
    }

    public sealed class BaseDnamSpec
    {
        [JsonPropertyName("reach")] public float Reach { get; set; } = 1.0f;
    }

    public sealed class ExplSpec
    {
        [JsonPropertyName("edid_out")] public string EdidOut { get; set; } = "";
        [JsonPropertyName("full_name")] public string FullName { get; set; } = "";
        [JsonPropertyName("damage")] public float Damage { get; set; }
        [JsonPropertyName("force")] public float Force { get; set; }
        [JsonPropertyName("inner_radius_m")] public float InnerRadiusM { get; set; }
        [JsonPropertyName("outer_radius_m")] public float OuterRadiusM { get; set; }
    }

    public sealed class ProjSpec
    {
        [JsonPropertyName("edid_out")] public string EdidOut { get; set; } = "";
        [JsonPropertyName("model")] public string Model { get; set; } = "";
        [JsonPropertyName("speed_m_s")] public float SpeedMS { get; set; }
        [JsonPropertyName("gravity")] public float Gravity { get; set; } = 1.0f;
    }

    public sealed class WeaponSpec
    {
        [JsonPropertyName("config_key")] public string ConfigKey { get; set; } = "";
        [JsonPropertyName("edid_out")] public string EdidOut { get; set; } = "";
        [JsonPropertyName("display_name")] public string DisplayName { get; set; } = "";
        [JsonPropertyName("model")] public string Model { get; set; } = "";
        [JsonPropertyName("sf_donor_edid")] public string SfDonorEdid { get; set; } = "";
        [JsonPropertyName("sf_impact_kind")] public string SfImpactKind { get; set; } = "bullet";
        [JsonPropertyName("anim_grip")] public string AnimGrip { get; set; } = "donor_default";
        [JsonPropertyName("non_playable")] public bool NonPlayable { get; set; }
        [JsonPropertyName("ammo_edid_out")] public string AmmoEdidOut { get; set; } = "";
        [JsonPropertyName("ma_keyword_edid")] public string MaKeywordEdid { get; set; } = "";
        [JsonPropertyName("attach_point_edids")] public List<string> AttachPointEdids { get; set; } = new();
        [JsonPropertyName("base_dnam")] public BaseDnamSpec BaseDnam { get; set; } = new();
        [JsonPropertyName("effective")] public EffectiveStats Effective { get; set; } = new();
        [JsonPropertyName("explosion")] public ExplSpec? Explosion { get; set; }
        [JsonPropertyName("projectile")] public ProjSpec? Projectile { get; set; }
    }

    public sealed class OmodSpec
    {
        [JsonPropertyName("edid_out")] public string EdidOut { get; set; } = "";
        [JsonPropertyName("full_name")] public string FullName { get; set; } = "";
        [JsonPropertyName("desc")] public string Desc { get; set; } = "";
        [JsonPropertyName("attach_point_edid")] public string AttachPointEdid { get; set; } = "";
        [JsonPropertyName("target_ma_edids")] public List<string> TargetMaEdids { get; set; } = new();
    }

    public sealed class CobjCompSpec
    {
        [JsonPropertyName("sf_ires_edid")] public string SfIresEdid { get; set; } = "";
        [JsonPropertyName("count")] public uint Count { get; set; }
    }

    public sealed class CobjSpec
    {
        [JsonPropertyName("edid_out")] public string EdidOut { get; set; } = "";
        [JsonPropertyName("created_omod_edid_out")] public string CreatedOmodEdidOut { get; set; } = "";
        [JsonPropertyName("created_count")] public ushort CreatedCount { get; set; } = 1;
        [JsonPropertyName("components")] public List<CobjCompSpec> Components { get; set; } = new();
    }

    public sealed class LvliEntrySpec
    {
        [JsonPropertyName("level")] public short Level { get; set; } = 1;
        [JsonPropertyName("count")] public short Count { get; set; } = 1;
        [JsonPropertyName("chance_none")] public byte ChanceNone { get; set; }
        [JsonPropertyName("target_kind")] public string TargetKind { get; set; } = "WEAP";
        [JsonPropertyName("target_edid_out")] public string TargetEdidOut { get; set; } = "";
    }

    public sealed class LvliSpec
    {
        [JsonPropertyName("edid_out")] public string EdidOut { get; set; } = "";
        [JsonPropertyName("chance_none")] public byte ChanceNone { get; set; }
        [JsonPropertyName("lvlf")] public byte Lvlf { get; set; }
        [JsonPropertyName("entries")] public List<LvliEntrySpec> Entries { get; set; } = new();
    }

    static EarlySpec LoadSpec(string jsonPath)
    {
        if (!File.Exists(jsonPath))
            throw new Refusal($"spec JSON does not exist: {jsonPath}");
        var spec = JsonSerializer.Deserialize<EarlySpec>(File.ReadAllText(jsonPath))
            ?? throw new Refusal($"failed to deserialize spec JSON: {jsonPath}");
        if (spec.Weapons.Count == 0 || spec.Ammos.Count == 0)
            throw new Refusal("spec JSON must contain non-empty weapons and ammos lists");
        return spec;
    }

    static IStarfieldModDisposableGetter OpenMod(string path)
    {
        if (!File.Exists(path))
            throw new Refusal($"missing plugin: {path}");
        var styles = new Cache<IModMasterStyledGetter, ModKey>(x => x.ModKey);
        styles.Set(new KeyedMasterStyle(SfEsm, MasterStyle.Full));
        styles.Set(new KeyedMasterStyle(PluginKey, MasterStyle.Full));
        return StarfieldMod.CreateFromBinaryOverlay(path, StarfieldRelease.Starfield, new BinaryReadParameters { MasterFlagsLookup = styles });
    }

    static void RefuseUnsafeOutDir(string outDir)
    {
        var full = Path.GetFullPath(outDir);
        for (var cur = new DirectoryInfo(full); cur != null; cur = cur.Parent)
        {
            if (Directory.Exists(Path.Combine(cur.FullName, ".git")))
                throw new Refusal($"refusing to write ESM inside Git worktree: {full}");
            if (File.Exists(Path.Combine(cur.FullName, "Starfield.exe")) ||
                (string.Equals(cur.Name, "Data", StringComparison.OrdinalIgnoreCase) &&
                 File.Exists(Path.Combine(cur.FullName, "Starfield.esm"))))
                throw new Refusal($"refusing to write ESM directly into Starfield install folder: {full}");
        }
    }

    static FormKey ImpactKeyFor(string kind) => kind switch
    {
        "melee_small" => IpdsMeleeBladeSmallKey,
        "melee_medium" => IpdsMeleeBladeMediumKey,
        "laser_orion" => IpdsOrionLaserKey,
        "explosive" => IpdsExplosiveKey,
        "unarmed_bash" => IpdsUnarmedBashKey,
        "shotgun_coachman" => IpdsCoachmanShotgunKey,
        _ => IpdsBulletKey,
    };

    static bool IsDonorBrandingOrSlotKeyword(string? edid)
    {
        if (string.IsNullOrEmpty(edid)) return false;
        return edid.StartsWith("ma_", StringComparison.OrdinalIgnoreCase)
            || edid.StartsWith("ap_", StringComparison.OrdinalIgnoreCase)
            || edid.StartsWith("dn_", StringComparison.OrdinalIgnoreCase)
            || edid.StartsWith("WeaponBrand_", StringComparison.OrdinalIgnoreCase);
    }

    static void StripDonorWeaponKeywords(IStarfieldModGetter sf, Weapon weap, bool keepTeammateDontUseAmmo)
    {
        if (weap.Keywords == null) return;
        for (int i = weap.Keywords.Count - 1; i >= 0; i--)
        {
            var kfk = weap.Keywords[i].FormKey;
            if (!keepTeammateDontUseAmmo && kfk == TeammateDontUseAmmoKwKey)
            {
                weap.Keywords.RemoveAt(i);
                continue;
            }
            if (sf.Keywords.TryGetValue(kfk, out var kw) && IsDonorBrandingOrSlotKeyword(kw.EditorID))
                weap.Keywords.RemoveAt(i);
        }
    }

    static void SetWeaponDamage(Weapon weap, float physDmg, ushort energyDmg)
    {
        weap.AttackDamage = physDmg;
        weap.DamageTypes ??= new ExtendedList<WeaponDamageType>();
        weap.DamageTypes.Clear();
        if (energyDmg > 0)
        {
            weap.DamageTypes.Add(new WeaponDamageType
            {
                DamageType = new FormLink<IDamageTypeGetter>(DtEnergyKey),
                Value = energyDmg,
            });
        }
    }

    static string NormModel(string? p) => (p ?? string.Empty).Trim().Replace('/', '\\').TrimStart('\\');

    public static int Build(string sfPath, string specPath, string outDir)
    {
        RefuseUnsafeOutDir(outDir);
        var spec = LoadSpec(specPath);
        using var sf = OpenMod(sfPath);

        // Index Starfield donor records by EditorID
        var sfWeapsByEdid = new Dictionary<string, IWeaponGetter>(StringComparer.OrdinalIgnoreCase);
        foreach (var w in sf.Weapons)
            if (!string.IsNullOrEmpty(w.EditorID) && !sfWeapsByEdid.ContainsKey(w.EditorID))
                sfWeapsByEdid[w.EditorID] = w;

        var sfAmmosByEdid = new Dictionary<string, IAmmunitionGetter>(StringComparer.OrdinalIgnoreCase);
        foreach (var a in sf.Ammunitions)
            if (!string.IsNullOrEmpty(a.EditorID) && !sfAmmosByEdid.ContainsKey(a.EditorID))
                sfAmmosByEdid[a.EditorID] = a;

        var sfIresByEdid = new Dictionary<string, FormKey>(StringComparer.OrdinalIgnoreCase);
        foreach (var r in sf.Resources)
            if (!string.IsNullOrEmpty(r.EditorID) && !sfIresByEdid.ContainsKey(r.EditorID))
                sfIresByEdid[r.EditorID] = r.FormKey;
        foreach (var m in sf.MiscItems)
            if (!string.IsNullOrEmpty(m.EditorID) && !sfIresByEdid.ContainsKey(m.EditorID))
                sfIresByEdid[m.EditorID] = m.FormKey;

        var explDonor = sf.Explosions.FirstOrDefault(e => string.Equals(e.EditorID, "FragGrenadeExplosion", StringComparison.OrdinalIgnoreCase))
            ?? sf.Explosions.FirstOrDefault()
            ?? throw new Refusal("Starfield.esm contains no Explosion donor template");
        var projDonor = sf.Projectiles.FirstOrDefault(p => string.Equals(p.EditorID, "FragGrenadeProjectile", StringComparison.OrdinalIgnoreCase))
            ?? sf.Projectiles.FirstOrDefault()
            ?? throw new Refusal("Starfield.esm contains no Projectile donor template");
        var omodDonor = sf.ObjectModifications.OfType<IWeaponModificationGetter>()
            .FirstOrDefault(o => string.Equals(o.EditorID, "mod_XM2311_Laser_None", StringComparison.OrdinalIgnoreCase))
            ?? sf.ObjectModifications.OfType<IWeaponModificationGetter>().FirstOrDefault()
            ?? throw new Refusal("Starfield.esm contains no WeaponModification donor template");
        var cobjDonor = sf.ConstructibleObjects
            .FirstOrDefault(c => string.Equals(c.EditorID, "co_gun_mod_XM2311_Laser_None", StringComparison.OrdinalIgnoreCase))
            ?? sf.ConstructibleObjects.FirstOrDefault();

        var wbKwKey = sf.Keywords.ContainsKey(WorkbenchWeaponKwKey)
            ? WorkbenchWeaponKwKey
            : (sf.Keywords.FirstOrDefault(k => string.Equals(k.EditorID, "WorkbenchWeaponKeyword", StringComparison.OrdinalIgnoreCase))?.FormKey
               ?? throw new Refusal("Starfield.esm lacks WorkbenchWeaponKeyword"));

        var mod = new StarfieldMod(PluginKey, StarfieldRelease.Starfield);
        mod.ModHeader.Flags |= StarfieldModHeader.HeaderFlag.Master;
        uint nextId = 0x000800;
        FormKey Own() => new(PluginKey, nextId++);

        // 1. Keywords (ap_* and ma_*)
        var kwMap = new Dictionary<string, FormKey>(StringComparer.OrdinalIgnoreCase);
        foreach (var ks in spec.Keywords)
        {
            var fk = Own();
            var kw = new Keyword(fk, StarfieldRelease.Starfield)
            {
                EditorID = ks.EdidOut,
            };
            mod.Keywords.Add(kw);
            kwMap[ks.EdidOut] = fk;
        }

        // 2. Explosions & Projectiles
        var explMap = new Dictionary<string, FormKey>(StringComparer.OrdinalIgnoreCase);
        var projMap = new Dictionary<string, FormKey>(StringComparer.OrdinalIgnoreCase);
        foreach (var ws in spec.Weapons)
        {
            if (ws.Explosion != null && !explMap.ContainsKey(ws.Explosion.EdidOut))
            {
                var efk = Own();
                var expl = (Explosion)explDonor.Duplicate(efk);
                expl.EditorID = ws.Explosion.EdidOut;
                expl.Name = ws.Explosion.FullName;
                expl.Damage = ws.Explosion.Damage;
                expl.Force = ws.Explosion.Force;
                expl.InnerRadius = ws.Explosion.InnerRadiusM;
                expl.OuterRadius = ws.Explosion.OuterRadiusM;
                expl.ISRadius = Math.Max(ws.Explosion.OuterRadiusM, 1.0f);
                if (sf.ImpactDataSets.ContainsKey(IpdsExplosiveKey))
                    expl.ImpactDataSet.SetTo(IpdsExplosiveKey);
                mod.Explosions.Add(expl);
                explMap[ws.Explosion.EdidOut] = efk;
            }
            if (ws.Projectile != null && !projMap.ContainsKey(ws.Projectile.EdidOut))
            {
                var pfk = Own();
                var proj = (Projectile)projDonor.Duplicate(pfk);
                proj.EditorID = ws.Projectile.EdidOut;
                proj.Name = null;
                proj.Model = new Model { File = NormModel(ws.Projectile.Model), LightLayer = 1 };
                if (ws.Projectile.SpeedMS > 0f) proj.Speed = ws.Projectile.SpeedMS;
                proj.Gravity = ws.Projectile.Gravity;
                if (ws.Explosion != null && explMap.TryGetValue(ws.Explosion.EdidOut, out var efk))
                    proj.Explosion.SetTo(efk);
                mod.Projectiles.Add(proj);
                projMap[ws.Projectile.EdidOut] = pfk;
            }
        }

        // 3. Ammunitions
        var ammoMap = new Dictionary<string, FormKey>(StringComparer.OrdinalIgnoreCase);
        foreach (var aSpec in spec.Ammos)
        {
            if (!sfAmmosByEdid.TryGetValue(aSpec.SfDonorEdid, out var donorAmmo))
                throw new Refusal($"Starfield.esm missing donor AMMO '{aSpec.SfDonorEdid}' for {aSpec.EdidOut}");
            var afk = Own();
            var am = (Ammunition)donorAmmo.Duplicate(afk);
            am.EditorID = aSpec.EdidOut;
            am.Name = aSpec.FullName;
            am.ShortName = aSpec.ShortName;
            am.Value = aSpec.Value;
            am.Weight = aSpec.Weight;
            am.Model = new Model { File = NormModel(aSpec.Model), LightLayer = 1 };
            if (aSpec.NonPlayable)
            {
                am.Flags |= Ammunition.Flag.NonPlayable;
                am.MajorFlags |= Ammunition.MajorFlag.NonPlayable;
            }
            else
            {
                am.Flags &= ~Ammunition.Flag.NonPlayable;
                am.MajorFlags &= ~Ammunition.MajorFlag.NonPlayable;
            }
            mod.Ammunitions.Add(am);
            ammoMap[aSpec.EdidOut] = afk;
        }

        // 4. Weapons
        var weapMap = new Dictionary<string, FormKey>(StringComparer.OrdinalIgnoreCase);
        foreach (var ws in spec.Weapons)
        {
            if (!sfWeapsByEdid.TryGetValue(ws.SfDonorEdid, out var donorWeap))
                throw new Refusal($"Starfield.esm missing donor WEAP '{ws.SfDonorEdid}' for {ws.EdidOut}");
            var wfk = Own();
            var w = (Weapon)donorWeap.Duplicate(wfk);
            w.EditorID = ws.EdidOut;
            w.Name = ws.DisplayName;
            w.VirtualMachineAdapter = null;
            w.Model = new Model { File = NormModel(ws.Model), LightLayer = 1 };
            w.FirstPersonModel = new FirstPersonModel { File = NormModel(ws.Model), LightLayer = 1 };
            w.ObjectTemplates?.Clear();
            w.ObjectTemplates = null;
            w.InstanceNaming.SetToNull();
            w.EmbeddedWeaponMod.SetToNull();

            w.AttachParentSlots = new ExtendedList<IFormLinkGetter<IKeywordGetter>>();
            foreach (var apEd in ws.AttachPointEdids)
            {
                if (kwMap.TryGetValue(apEd, out var apFk))
                    w.AttachParentSlots.Add(apFk);
            }

            if (!string.IsNullOrEmpty(ws.AmmoEdidOut) && ammoMap.TryGetValue(ws.AmmoEdidOut, out var ammoFk))
                w.AmmoType.SetTo(ammoFk);
            else
                w.AmmoType.SetToNull();
            w.AmmoList.SetToNull();
            w.AmmoCapacity = ws.Effective.Capacity;

            SetWeaponDamage(w, ws.Effective.PhysicalDamage, ws.Effective.EnergyDamage);
            if (ws.Effective.AttackDelaySec > 0f)
            {
                w.AttackDelaySeconds = ws.Effective.AttackDelaySec;
                w.WFIRUnknown7 = ws.Effective.AttackDelaySec;
                w.ShotsPerSecond = 1f / ws.Effective.AttackDelaySec;
            }
            else if (string.Equals(ws.ConfigKey, "lasermusket", StringComparison.OrdinalIgnoreCase) ||
                     string.Equals(ws.ConfigKey, "prestonlasermusket", StringComparison.OrdinalIgnoreCase))
            {
                w.AttackDelaySeconds = 0.667f;
                w.WFIRUnknown7 = 0.667f;
                w.ShotsPerSecond = 1f / 0.667f;
            }

            if (ws.Effective.Speed > 0f)
                w.BaseSpeed = ws.Effective.Speed;
            if (ws.BaseDnam.Reach > 0f)
                w.MeleeReach = ws.BaseDnam.Reach;
            if (ws.Effective.MaxRangeM > 0f)
            {
                w.MinRange = ws.Effective.MinRangeM;
                w.MaxRange = ws.Effective.MaxRangeM;
            }

            w.BaseWeight = ws.Effective.Weight;
            w.BaseValue = ws.Effective.Value;

            var ipdsKey = ImpactKeyFor(ws.SfImpactKind);
            if (sf.ImpactDataSets.ContainsKey(ipdsKey))
                w.ImpactDataSet.SetTo(ipdsKey);

            if (ws.Effective.EnergyDamage > 0 && sf.Spells.ContainsKey(SfSpelCritLaserDisintKey))
            {
                w.CriticalHitSpell.SetTo(SfSpelCritLaserDisintKey);
                w.CritEffectOnDeathOnly = true;
            }
            if (ws.Projectile != null && projMap.TryGetValue(ws.Projectile.EdidOut, out var pfk))
                w.OverrideProjectile.SetTo(pfk);

            w.NonPlayable = ws.NonPlayable;
            if (ws.NonPlayable)
                w.MajorFlags |= Weapon.MajorFlag.NonPlayable;
            else
                w.MajorFlags &= ~Weapon.MajorFlag.NonPlayable;

            w.Keywords ??= new ExtendedList<IFormLinkGetter<IKeywordGetter>>();
            StripDonorWeaponKeywords(sf, w, keepTeammateDontUseAmmo: ws.NonPlayable);
            if (!string.IsNullOrEmpty(ws.MaKeywordEdid) && kwMap.TryGetValue(ws.MaKeywordEdid, out var maFk))
            {
                if (!w.Keywords.Any(k => k.FormKey == maFk))
                    w.Keywords.Add(maFk);
            }
            if (ws.AnimGrip == "pistol_m1919")
            {
                if (sf.Keywords.ContainsKey(AnimGripPistolKwKey) && !w.Keywords.Any(k => k.FormKey == AnimGripPistolKwKey))
                    w.Keywords.Add(AnimGripPistolKwKey);
                if (sf.Keywords.ContainsKey(AnimM1919KwKey) && !w.Keywords.Any(k => k.FormKey == AnimM1919KwKey))
                    w.Keywords.Add(AnimM1919KwKey);
            }
            else if (ws.AnimGrip == "melee_1h")
            {
                if (sf.Keywords.ContainsKey(AnimOneHandedKwKey) && !w.Keywords.Any(k => k.FormKey == AnimOneHandedKwKey))
                    w.Keywords.Add(AnimOneHandedKwKey);
            }
            else if (ws.AnimGrip == "rifle_orion")
            {
                if (sf.Keywords.ContainsKey(AnimGripExtendedLowKwKey) && !w.Keywords.Any(k => k.FormKey == AnimGripExtendedLowKwKey))
                    w.Keywords.Add(AnimGripExtendedLowKwKey);
                if (sf.Keywords.ContainsKey(AnimOrionKwKey) && !w.Keywords.Any(k => k.FormKey == AnimOrionKwKey))
                    w.Keywords.Add(AnimOrionKwKey);
            }
            else if (ws.AnimGrip == "heavy_microgun")
            {
                if (sf.Keywords.ContainsKey(AnimGripHeavyKwKey) && !w.Keywords.Any(k => k.FormKey == AnimGripHeavyKwKey))
                    w.Keywords.Add(AnimGripHeavyKwKey);
                if (sf.Keywords.ContainsKey(AnimMicrogunKwKey) && !w.Keywords.Any(k => k.FormKey == AnimMicrogunKwKey))
                    w.Keywords.Add(AnimMicrogunKwKey);
            }

            mod.Weapons.Add(w);
            weapMap[ws.EdidOut] = wfk;
        }

        // 5. WeaponModification (OMOD) attachments
        var omodMap = new Dictionary<string, FormKey>(StringComparer.OrdinalIgnoreCase);
        foreach (var os in spec.Omods)
        {
            var ofk = Own();
            var om = (WeaponModification)omodDonor.Duplicate(ofk);
            om.EditorID = os.EdidOut;
            om.Name = os.FullName;
            om.Description = string.IsNullOrEmpty(os.Desc) ? os.FullName : os.Desc;
            om.VirtualMachineAdapter = null;
            om.Model = null;
            om.AttachParentSlots.Clear();
            om.Includes.Clear();
            om.Properties.Clear();
            om.FilterKeywords?.Clear();
            if (!string.IsNullOrEmpty(os.AttachPointEdid) && kwMap.TryGetValue(os.AttachPointEdid, out var apFk))
                om.AttachPoint.SetTo(apFk);
            else
                om.AttachPoint.SetToNull();

            om.TargetOmodKeywords = new ExtendedList<IFormLinkGetter<IKeywordGetter>>();
            foreach (var maEd in os.TargetMaEdids)
            {
                if (kwMap.TryGetValue(maEd, out var maFk))
                    om.TargetOmodKeywords.Add(maFk);
            }
            mod.ObjectModifications.Add(om);
            omodMap[os.EdidOut] = ofk;
        }

        // 6. ConstructibleObject (COBJ) Weapons Workbench attachment recipes
        float sortIdx = 10f;
        foreach (var cs in spec.Cobjs)
        {
            if (!omodMap.TryGetValue(cs.CreatedOmodEdidOut, out var createdOmodFk))
                throw new Refusal($"COBJ {cs.EdidOut} references missing OMOD {cs.CreatedOmodEdidOut}");
            var cfk = Own();
            ConstructibleObject cobj;
            if (cobjDonor != null)
            {
                cobj = (ConstructibleObject)cobjDonor.Duplicate(cfk, new ConstructibleObject.TranslationMask(defaultOn: true) { Description = false });
                cobj.VirtualMachineAdapter = null;
                cobj.Conditions.Clear();
                cobj.RequiredPerks?.Clear();
                cobj.RepairComponents?.Clear();
                cobj.LearnedFrom.Clear();
                cobj.MaxBuildCountGlobal.Clear();
                cobj.InstantiationFilterKeyword.Clear();
            }
            else
            {
                cobj = new ConstructibleObject(cfk, StarfieldRelease.Starfield) { FormVersion = 581 };
            }
            cobj.EditorID = cs.EdidOut;
            cobj.Description = cs.CreatedOmodEdidOut;
            cobj.AmountProduced = Math.Max((ushort)1, cs.CreatedCount);
            cobj.MenuSortOrder = sortIdx;
            sortIdx += 1f;
            cobj.Tier = 0;
            cobj.LearnMethod = ConstructibleObject.LearnMethodEnum.DefaultOrConditions;
            cobj.WorkbenchKeyword.SetTo(wbKwKey);
            cobj.RecipeFilters = new ExtendedList<IFormLinkGetter<IKeywordGetter>>();
            cobj.CreatedObject.SetTo(createdOmodFk);
            cobj.ConstructableComponents = new ExtendedList<ConstructibleObjectComponent>();
            foreach (var comp in cs.Components)
            {
                if (comp.Count == 0) continue;
                if (!sfIresByEdid.TryGetValue(comp.SfIresEdid, out var resFk))
                    throw new Refusal($"Starfield.esm missing crafting resource '{comp.SfIresEdid}' for COBJ {cs.EdidOut}");
                var cc = new ConstructibleObjectComponent { RequiredCount = comp.Count };
                cc.Component.SetTo(resFk);
                cobj.ConstructableComponents.Add(cc);
            }
            mod.ConstructibleObjects.Add(cobj);
        }

        // 7. LeveledItem (LVLI) early-game Vault 111 / Concord Raider, Citizen & Minuteman weapon lists
        var lvliMap = new Dictionary<string, FormKey>(StringComparer.OrdinalIgnoreCase);
        foreach (var ls in spec.Lvlis)
        {
            var lfk = Own();
            var lv = new LeveledItem(lfk, StarfieldRelease.Starfield)
            {
                EditorID = ls.EdidOut,
                ChanceNone = ls.ChanceNone,
                Entries = new ExtendedList<LeveledItemEntry>(),
            };
            if ((ls.Lvlf & 1) != 0) lv.Flags |= LeveledItem.Flag.CalculateFromAllLevelsLessThanOrEqualPlayer;
            if ((ls.Lvlf & 2) != 0) lv.Flags |= LeveledItem.Flag.CalculateForEachItemInCount;
            if ((ls.Lvlf & 4) != 0) lv.Flags |= LeveledItem.Flag.UseAll;

            foreach (var ent in ls.Entries)
            {
                FormKey targetFk;
                if (string.Equals(ent.TargetKind, "LVLI", StringComparison.OrdinalIgnoreCase))
                {
                    if (!lvliMap.TryGetValue(ent.TargetEdidOut, out targetFk))
                        throw new Refusal($"LVLI {ls.EdidOut} references missing child LVLI {ent.TargetEdidOut}");
                }
                else
                {
                    if (!weapMap.TryGetValue(ent.TargetEdidOut, out targetFk))
                        throw new Refusal($"LVLI {ls.EdidOut} references missing WEAP {ent.TargetEdidOut}");
                }

                var lEntry = new LeveledItemEntry
                {
                    Level = Math.Max((short)1, ent.Level),
                    Count = Math.Max((short)1, ent.Count),
                    ChanceNone = new Percent(Math.Clamp(ent.ChanceNone / 100.0, 0.0, 1.0)),
                };
                lEntry.Reference.SetTo(targetFk);
                lv.Entries.Add(lEntry);
            }
            mod.LeveledItems.Add(lv);
            lvliMap[ls.EdidOut] = lfk;
        }

        mod.ModHeader.Stats.NextFormID = nextId;
        if (!mod.ModHeader.MasterReferences.Any(m => m.Master == SfEsm))
            mod.ModHeader.MasterReferences.Add(new MasterReference { Master = SfEsm });

        Directory.CreateDirectory(outDir);
        var outPath = Path.Combine(outDir, PluginKey.FileName);
        var mastersLookup = new Cache<IModMasterStyledGetter, ModKey>(x => x.ModKey);
        mastersLookup.Set(new KeyedMasterStyle(SfEsm, MasterStyle.Full));
        mod.WriteToBinary(outPath, new BinaryWriteParameters
        {
            ModKey = ModKeyOption.NoCheck,
            MastersListOrdering = new MastersListOrderingByLoadOrder(new[] { SfEsm }),
            MasterFlagsLookup = mastersLookup,
        });

        Console.WriteLine(
            $"wrote {outPath} ({new FileInfo(outPath).Length:N0} bytes): " +
            $"WEAP={mod.Weapons.Count}, AMMO={mod.Ammunitions.Count}, OMOD={mod.ObjectModifications.Count}, " +
            $"COBJ={mod.ConstructibleObjects.Count}, LVLI={mod.LeveledItems.Count}, KYWD={mod.Keywords.Count}");
        return 0;
    }

    public static int Check(string pluginPath, string sfPath, string specPath)
    {
        var spec = LoadSpec(specPath);
        using var sf = OpenMod(sfPath);
        using var mod = OpenMod(pluginPath);

        if ((mod.ModHeader.Flags & StarfieldModHeader.HeaderFlag.Master) == 0)
            throw new Refusal("FO4SFWeaponsEarly.esm lacks Master header flag");
        var masters = mod.ModHeader.MasterReferences.Select(m => m.Master.FileName.String).ToList();
        if (masters.Count != 1 || !string.Equals(masters[0], "Starfield.esm", StringComparison.OrdinalIgnoreCase))
            throw new Refusal($"FO4SFWeaponsEarly.esm masters must be [Starfield.esm], got [{string.Join(", ", masters)}]");
        if (mod.Cells.Count > 0 || mod.Worldspaces.Count > 0)
            throw new Refusal("FO4SFWeaponsEarly.esm must contain 0 CELL/WRLD overrides (crash T1 safety)");

        // Verify zero foreign record overrides
        foreach (var rec in mod.EnumerateMajorRecords())
        {
            if (rec.FormKey.ModKey != PluginKey)
                throw new Refusal($"foreign override record prohibited in FO4SFWeaponsEarly.esm: {rec.FormKey} ({rec.EditorID})");
        }

        if (mod.Ammunitions.Count != spec.Ammos.Count)
            throw new Refusal($"AMMO count mismatch: expected {spec.Ammos.Count}, got {mod.Ammunitions.Count}");
        if (mod.Weapons.Count != spec.Weapons.Count)
            throw new Refusal($"WEAP count mismatch: expected {spec.Weapons.Count}, got {mod.Weapons.Count}");
        if (mod.ObjectModifications.Count != spec.Omods.Count)
            throw new Refusal($"OMOD count mismatch: expected {spec.Omods.Count}, got {mod.ObjectModifications.Count}");
        if (mod.ConstructibleObjects.Count != spec.Cobjs.Count)
            throw new Refusal($"COBJ count mismatch: expected {spec.Cobjs.Count}, got {mod.ConstructibleObjects.Count}");
        if (mod.LeveledItems.Count != spec.Lvlis.Count)
            throw new Refusal($"LVLI count mismatch: expected {spec.Lvlis.Count}, got {mod.LeveledItems.Count}");

        var ammosByEdid = mod.Ammunitions.ToDictionary(a => a.EditorID ?? "", StringComparer.OrdinalIgnoreCase);
        foreach (var aSpec in spec.Ammos)
        {
            if (!ammosByEdid.TryGetValue(aSpec.EdidOut, out var am))
                throw new Refusal($"missing AMMO {aSpec.EdidOut}");
            if (am.Value != aSpec.Value || Math.Abs(am.Weight - aSpec.Weight) > 1e-4f)
                throw new Refusal($"AMMO {aSpec.EdidOut} value/weight mismatch ({am.Value}/{am.Weight} vs {aSpec.Value}/{aSpec.Weight})");
            if (!string.Equals(NormModel(am.Model?.File?.GivenPath), NormModel(aSpec.Model), StringComparison.OrdinalIgnoreCase))
                throw new Refusal($"AMMO {aSpec.EdidOut} model mismatch");
        }

        var weapsByEdid = mod.Weapons.ToDictionary(w => w.EditorID ?? "", StringComparer.OrdinalIgnoreCase);
        foreach (var ws in spec.Weapons)
        {
            if (!weapsByEdid.TryGetValue(ws.EdidOut, out var w))
                throw new Refusal($"missing WEAP {ws.EdidOut}");
            if (Math.Abs(w.AttackDamage - ws.Effective.PhysicalDamage) > 1e-3f)
                throw new Refusal($"WEAP {ws.EdidOut} physical damage mismatch ({w.AttackDamage} vs {ws.Effective.PhysicalDamage})");
            if (ws.Effective.EnergyDamage > 0)
            {
                var hit = w.DamageTypes?.FirstOrDefault(d => d.DamageType.FormKey == DtEnergyKey);
                if (hit == null || Math.Abs((double)hit.Value - ws.Effective.EnergyDamage) > 1e-3)
                    throw new Refusal($"WEAP {ws.EdidOut} energy damage mismatch");
            }
            if (w.AmmoCapacity != ws.Effective.Capacity)
                throw new Refusal($"WEAP {ws.EdidOut} capacity mismatch ({w.AmmoCapacity} vs {ws.Effective.Capacity})");
            if (Math.Abs(w.BaseWeight - ws.Effective.Weight) > 1e-3f || w.BaseValue != ws.Effective.Value)
                throw new Refusal($"WEAP {ws.EdidOut} weight/value mismatch ({w.BaseWeight}/{w.BaseValue} vs {ws.Effective.Weight}/{ws.Effective.Value})");
            if (!string.Equals(NormModel(w.Model?.File?.GivenPath), NormModel(ws.Model), StringComparison.OrdinalIgnoreCase))
                throw new Refusal($"WEAP {ws.EdidOut} model mismatch");
        }

        Console.WriteLine(
            $"FO4SFWeaponsEarly.esm check: ok (WEAP={mod.Weapons.Count}, AMMO={mod.Ammunitions.Count}, " +
            $"OMOD={mod.ObjectModifications.Count}, COBJ={mod.ConstructibleObjects.Count}, LVLI={mod.LeveledItems.Count})");
        return 0;
    }

    public static int SelfTest(string scratchDir)
    {
        RefuseUnsafeOutDir(scratchDir);
        Directory.CreateDirectory(scratchDir);
        var sfDir = Path.Combine(scratchDir, "sf_fixture");
        Directory.CreateDirectory(sfDir);
        var sfPath = Path.Combine(sfDir, "Starfield.esm");

        // Build synthetic Starfield.esm donor fixture
        var sf = new StarfieldMod(SfEsm, StarfieldRelease.Starfield);
        sf.ModHeader.Flags |= StarfieldModHeader.HeaderFlag.Master;
        sf.Keywords.Add(new Keyword(WorkbenchWeaponKwKey, StarfieldRelease.Starfield) { EditorID = "WorkbenchWeaponKeyword" });
        sf.Keywords.Add(new Keyword(AnimGripPistolKwKey, StarfieldRelease.Starfield) { EditorID = "AnimsGripPistol" });
        sf.Keywords.Add(new Keyword(AnimM1919KwKey, StarfieldRelease.Starfield) { EditorID = "AnimsM1919" });
        sf.ImpactDataSets.Add(new ImpactDataSet(IpdsBulletKey, StarfieldRelease.Starfield) { EditorID = "FXProjectileBulletImpactSet" });
        sf.Resources.Add(new Resource(new FormKey(SfEsm, 0x0057C6), StarfieldRelease.Starfield) { EditorID = "ResInorgCommonIron" });
        sf.Explosions.Add(new Explosion(new FormKey(SfEsm, 0x0E574F), StarfieldRelease.Starfield) { EditorID = "FragGrenadeExplosion" });
        sf.Projectiles.Add(new Projectile(new FormKey(SfEsm, 0x0E574E), StarfieldRelease.Starfield) { EditorID = "FragGrenadeProjectile" });
        sf.Ammunitions.Add(new Ammunition(new FormKey(SfEsm, 0x2B5598), StarfieldRelease.Starfield) { EditorID = "Ammo45Caliber" });
        sf.Weapons.Add(new Weapon(new FormKey(SfEsm, 0x24561C), StarfieldRelease.Starfield) { EditorID = "XM2311" });
        sf.ObjectModifications.Add(new WeaponModification(new FormKey(SfEsm, 0x0435BC), StarfieldRelease.Starfield) { EditorID = "mod_XM2311_Laser_None" });
        sf.ConstructibleObjects.Add(new ConstructibleObject(new FormKey(SfEsm, 0x0432D3), StarfieldRelease.Starfield) { EditorID = "co_gun_mod_XM2311_Laser_None" });
        sf.BeginWrite.ToPath(sfPath).WithNoLoadOrder().NoModKeySync().Write();

        var spec = new EarlySpec
        {
            Keywords = new List<KeywordSpec>
            {
                new() { EdidOut = "FO4_WE_ma_TestPistol", Kind = "ma" },
                new() { EdidOut = "FO4_WE_ap_gun_receiver", Kind = "ap" },
            },
            Ammos = new List<AmmoSpec>
            {
                new() { EdidOut = "FO4_WE_AmmoTest", FullName = "Test Round", ShortName = "Test", Value = 2, Weight = 0.02f, Model = @"fo4core\ammo\test.nif", SfDonorEdid = "Ammo45Caliber" },
            },
            Weapons = new List<WeaponSpec>
            {
                new()
                {
                    ConfigKey = "testpistol",
                    EdidOut = "FO4_WE_TestPistol",
                    DisplayName = "Test Pistol",
                    Model = @"fo4sf\weapons\test\test.nif",
                    SfDonorEdid = "XM2311",
                    SfImpactKind = "bullet",
                    AnimGrip = "pistol_m1919",
                    AmmoEdidOut = "FO4_WE_AmmoTest",
                    MaKeywordEdid = "FO4_WE_ma_TestPistol",
                    AttachPointEdids = new List<string> { "FO4_WE_ap_gun_receiver" },
                    Effective = new EffectiveStats { PhysicalDamage = 15f, Capacity = 10, Weight = 3.2f, Value = 40, AttackDelaySec = 0.2f, ApCost = 25f, MinRangeM = 10f, MaxRangeM = 30f },
                }
            },
            Omods = new List<OmodSpec>
            {
                new() { EdidOut = "FO4_WE_mod_TestReceiver", FullName = "Test Receiver", AttachPointEdid = "FO4_WE_ap_gun_receiver", TargetMaEdids = new List<string> { "FO4_WE_ma_TestPistol" } }
            },
            Cobjs = new List<CobjSpec>
            {
                new() { EdidOut = "FO4_WE_co_mod_TestReceiver", CreatedOmodEdidOut = "FO4_WE_mod_TestReceiver", CreatedCount = 1, Components = new List<CobjCompSpec> { new() { SfIresEdid = "ResInorgCommonIron", Count = 2 } } }
            },
            Lvlis = new List<LvliSpec>
            {
                new() { EdidOut = "FO4_WE_LL_TestPistol", ChanceNone = 0, Lvlf = 3, Entries = new List<LvliEntrySpec> { new() { Level = 1, Count = 1, TargetKind = "WEAP", TargetEdidOut = "FO4_WE_TestPistol" } } }
            }
        };

        var specPath = Path.Combine(scratchDir, "synthetic_spec.json");
        File.WriteAllText(specPath, JsonSerializer.Serialize(spec, new JsonSerializerOptions { WriteIndented = true }));
        var outDir = Path.Combine(scratchDir, "built");
        Build(sfPath, specPath, outDir);
        var builtEsm = Path.Combine(outDir, "FO4SFWeaponsEarly.esm");
        Check(builtEsm, sfPath, specPath);

        // Negative tamper check: mutate expected damage in spec and assert Check refuses
        spec.Weapons[0].Effective.PhysicalDamage = 99f;
        var badSpecPath = Path.Combine(scratchDir, "bad_spec.json");
        File.WriteAllText(badSpecPath, JsonSerializer.Serialize(spec));
        bool refused = false;
        try
        {
            Check(builtEsm, sfPath, badSpecPath);
        }
        catch (Refusal)
        {
            refused = true;
        }
        if (!refused)
            throw new Refusal("selftest expected Check to refuse tampered damage spec");

        Console.WriteLine("WeaponsEarly selftest: ok");
        return 0;
    }
}
