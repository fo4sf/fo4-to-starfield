# Starfield 1.16.244.0 Registered Map & Scanner Menus

Offline interface-archive and menu-name measurement for blocking Starfield's galaxy, planet, and surface map menus and hand scanner during Fallout 4 play (`FO4SFPipboyMenu` + `FO4SF_NewGameQuest`).

## 1. Hand Scanner (`MonocleMenu`)

- **Registered menu name:** `MonocleMenu` (registered by `Starfield.exe` 1.16.244.0; movie `monoclemenu.swf`).
- **Chosen lever (one path only):** `FO4SF_NewGameQuest.DisableHandScanner()` creates an `InputEnableLayer` and calls `EnableHandscanner(false)` once at new-game fade-in, logging:
  ```text
  FO4SF_NEWGAME rt=<t> blocked input=handscanner
  ```
- **Blocking-menu hotkey guard:** `MonocleMenu` is also included in `sfse/common/blocking_menus.h` (`fo4sf::kBlockingMenus`) so `F7`, `M`, `V`, and `N` ignore presses with `ignored=menu_open menu=MonocleMenu` if opened via console before a new game runs.

## 2. Starfield Map Menus (`Starfield.exe` 1.16.244.0 Evidence)

Matching the menu names the game registers (`UI::RegisterMenu`, `REL::ID 130463`) against `Starfield - Interface.ba2` yields three registered map menu names:

| Menu Name | Interface Movie | Role |
|---|---|---|
| `GalaxyStarMapMenu` | `galaxystarmapmenu.swf` | Galaxy, system, AND planet inspect/scan views (`StarMapMenuPlanetInspectData`, `StarMapMenu_ScanPlanet`) |
| `SurfaceMap` | `surfacemap.swf` | Local/planetary surface map (`G` from star map or surface map binding) |
| `MapMenu` | — | Legacy `UIStringHolder` map menu slot |

### Non-Existent / Non-Menu Names Checked Offline

- **`PlanetMapMenu`**: `0` occurrences in `Starfield.exe` and `0` occurrences in `Starfield - Interface.ba2`. Planet inspection and scanning live inside `GalaxyStarMapMenu`.
- **`SurfaceMapMenu`**: Not a standalone registered menu name. `SurfaceMapMenu_*` appears only inside C++ `BSTGlobalEvent` template RTTI names (for example `SurfaceMapMenu_EnablePointCloud`); the registered menu string itself is **`SurfaceMap`**.

## 3. Native Creation & Fallback Block (`FO4SFPipboyMenu`)

- `sfse/FO4SFPipboyMenu/src/pipboy_map.cpp` raises `kMaxMapMenus` from `8` to `16` and installs per-slot `BlockedStarMapCreateSlot<0..15>` creators on every matching entry in `RE::UI::menuMap`.
- Generated stage INI (`scripts/ui/make_pipboy_stage_ini.py`) sets:
  ```ini
  MapMenus=GalaxyStarMapMenu,SurfaceMap,MapMenu
  MapBlockStarMap=1
  ```
- When any caller attempts to instantiate a menu in `MapMenus=`, the replacement creator constructs an empty `RE::Scaleform::Ptr<RE::IMenu>` and logs:
  ```text
  step=starmap_blocked n=<k> blocked menu=<MenuName> route=create
  ```
- As a secondary safety net on the main thread, `SuppressVanillaMapMenus()` sends `kHide` if any menu in `MapMenus=` reports `IsMenuOpen` (`step=map_suppress n=<k> name=<MenuName> sent=hide`) without reopening `FO4SF_PipboyMenu`.
- **Verification status (`LEAD`):** Returning an empty `Ptr<IMenu>` from `route=create` is built offline and must be verified in game by pressing each map key once and confirming zero crash before shipping as proven. Starfield's `InventoryMenu`, `StatusMenu`, `BSMissionMenu`, and `SkillsMenu` remain unblocked until Pip-Boy `INV` and `DATA` pass in game so the player never loses access.
