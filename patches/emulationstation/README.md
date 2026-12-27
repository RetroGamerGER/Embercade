# EmulationStation patches

`0001-embercade-desktop-policy.patch` is intentionally limited to four policy
boundaries that Batocera's resource/config model cannot express:

- hide the appliance-oriented System Settings tree in desktop mode;
- replace reboot, suspend and shutdown with a normal exit branded as
  `Quit Embercade`;
- keep the fullscreen startup/reload splash independent of theme XML in
  Embercade desktop-policy mode. The installed branding image is supplied by
  Production; neither theme `splash.xml` nor the builtin splash XML can override
  its image, layout, progress styling or extras. Normal game-art loading panels
  and system/gamelist/menu theme styling retain upstream behavior;
- use the centrally supplied Embercade product label for `GuiMenu`'s global
  version footer/subtitle, the information menu and the visible frontend
  window title. `scripts/ui-build` supplies the
  compile-time `EMBERCADE_FRONTEND_PRODUCT_LABEL` from `src/embercade/version.py`,
  currently `EMBERCADE 1.0`, to both the app and core targets. The existing splash
  preserves its embedded logo, native loading text and lifecycle without an
  additional generated version line. `SDL_SetWindowTitle` runs after creation, preserving the original
  window class/app-id. Without the build definition the upstream display branch
  remains intact. Upstream API and scraper versions are unchanged; packaging
  uses the independent release version from `src/embercade/version.py`.

The patch is applied only to a disposable source archive of the pinned
EmulationStation commit under `.work/ui`. The sibling reference clone remains
read-only. Feature menus, emulator/core selection and all game options continue
to use Batocera's upstream data model.

`0002-embercade-screenscraper.patch` enables the existing provider through a
secret-free build flag. The copied `EmbercadeScreenScraper.h` reads only the
private runtime credentials file. It preserves upstream requests, settings,
system mapping, media and quota behavior while securing credential-bearing
HTTPS requests, suppressing unsafe error/URL logging and process dumps, and
restricting personal-account settings-file permissions. Debug credentials are
separately parsed, never transmitted in the normal path. All three inputs are
part of the disposable source identity. See `docs/SCREENSCRAPER.md`; real
Garuda and interactive second-host Steam/Gamescope acceptance pass.

`0005-embercade-launch-notices.patch` consumes only whitelisted, bounded shader
notice codes from the external state path, clears stale notices before launch,
and shows a specific native dialog after return. Patched German catalogue
entries are compiled by `ui-build`; no generic installer warning is introduced.

`0018-embercade-software-updates.patch` adds **Software Updates** to the
Embercade settings page when the desktop session supplies an update socket.
The native frontend displays status and sends actions, including frontend
readiness, game start and return, and explicit quit. See
[Software updates](../../docs/SOFTWARE_UPDATES.md) for the host service,
standalone starter and release requirements.

`0019-embercade-system-check.patch` adds **System Check** to Embercade settings.
The frontend passes loaded source system IDs to an on-demand, read-only CLI
and drains its progress pipe without blocking the frame loop. Only completed
reports replace the session cache. The page supports cancellation, retries,
collection filters and optional startup notifications. A game-start failure
can open the matching check with that game's effective settings. The existing
one-shot notice file carries only recognized reason codes. Neither raw logs
nor user-supplied error messages are displayed. Opening setup requires a
separate confirmation.

`0021-embercade-settings-diagnostics.patch` builds on the system check worker
and adds controller access to individual setup sections, the last launch
failure per system and system information. Display values never become
commands. The host validates section names again after a normal frontend
exit. Removing one entry or the complete history needs a separate confirmed
action. Independent readers leave the library check and its results intact.

`0022-embercade-emulator-updates.patch` adds a controller-operated submenu
to Software Updates. The overview, per-emulator status and notifications
share a single asynchronous poll. The host accepts fixed action and provider
names. Online release text is only displayed. File selection hands control
to the existing section editor after the frontend closes.

Patch 0023 adds the Xbox 360 default and game choice, Xenia Canary updates
and the backup editor. Set the default in **Advanced System Options**.
Hold **A** on an Xbox 360 game to override it or return to the system default.
Program rollback stays in **Emulator Updates**.
The settings writer checks the temporary file before replacing the target
of the desktop compatibility link. The frontend never installs an emulator
or restores player files directly.

## Single-game scraping and controller dialogs

Patch 0029 adapts upstream work on
[saving individual scrapes](https://github.com/batocera-linux/batocera-emulationstation/commit/48b823f46972dc87f9d27e0b2d34f9a4b32c56fc),
[long dialog choices](https://github.com/batocera-linux/batocera-emulationstation/commit/96f5461384035321d0c8ca3e5bf84b1066ee4989),
[ArcadeDB misses](https://github.com/batocera-linux/batocera-emulationstation/commit/1917f6e6fa55c79658c6c0fd4bc75b1eddb289e8)
and [request limits](https://github.com/batocera-linux/batocera-emulationstation/commit/8daf3899f3037261ad6a3b79982cf0aa41e3ad2e).
It uses the existing loading indicator, commit queue and controller grid.
The desktop revision guard checks the list loaded into memory and the
commit queue checks the destination again before publication.

## Library and launch changes in 1.0.18

Patch 0030 groups versions and disc sets in filtered system lists. The
controller menus select original game files and store preferences locally.
Named discs retain their labels. The grouping and selection tests compile
the same library header directly from the patch.

Patch 0031 omits the launch command from the frontend log and stops
unsupported netplay requests before adding any lobby credentials.

## Game management in 1.0.19

- 0032 projects collection and search results with shared preferences, last-played ordering and controller-readable version details.
- 0033 offers the verified previous core in the game check and displays optional core notices.
- 0034 passes exact cartridge games to the existing backup editor.
- 0035 passes ordered disc basenames from the original folder as one hex-encoded argument. The launcher checks the files and active core before preparing any playlist.
