# Advanced installation, diagnostics and maintenance

For the graphical first-time walkthrough, start with [Getting Started](GETTING_STARTED.md).
This page keeps the existing command-line, development and maintenance instructions.

## Change the interface language or configure an emulator

Open the main menu and choose **Embercade Settings → Interface Language**.
Select **System Default**, **Deutsch**, **English (US)** or **English (UK)**.
Leave the menu with **Back**, then restart Embercade. This choice applies to
the frontend. Each emulator has its own language options.

To configure an emulator without starting a game, choose **Embercade Settings
→ Open Emulator Settings**. You can also open **Advanced System Options** from
the game list and choose **Open Emulator Settings** for that system. Embercade
shows the available emulators for its desktop launch routes and uses the same
isolated profiles as the game launcher.

Save changes in the emulator and close its window to return to Embercade.
In RetroArch, choose **Configuration File → Save Current Configuration**
before closing. All systems that use that emulator's base profile share its
settings. A system or game may also have its own overrides.

For shadPS4, this opens Big Picture. Choose **Settings** there.

Dolphin initializes a new Wii profile in English. If Embercade normally
launches Wii games in another language and you want English, first launch
a Wii game once. Then open Dolphin from Embercade and select English.

In Xenia Edge, the console language under **Configuration → Main → Language**
persists. The **Controllers → Slot** assignment lasts for the current Xenia
session. For a persistent SDL mapping, use **Configuration → HID/SDL**.

## Verify a download

Before installing Embercade for the first time, [verify the signed metadata and image](SOFTWARE_UPDATES.md#verifying-the-first-download).
The following checksum is also available for checking a download for corruption.

Download the AppImage and its matching `.AppImage.sha256` file from the
[same release](https://github.com/RetroGamerGER/Embercade/releases/latest).
Keep both original filenames. In the download folder, run the command below
using your checksum filename. This example uses version 1.0.10.

```sh
sha256sum -c Embercade-1.0.10-x86_64.AppImage.sha256
```

Wait for `OK` before launching the AppImage. If verification fails, check
that you downloaded both files for the same version and download them again.

## Reuse a RetroBat or Batocera library

Select your existing game collection in setup. For recognized system folders,
Embercade reads compatible `gamelist.xml` files and uses their supported game
metadata and artwork references. You do not need to scrape those entries again
when the referenced files are accessible to Embercade on Linux. Setup preserves existing
game lists and media rather than replacing them with an empty library.

Keep each system's game list and media with its games. Relative references such
as `./images/game.png` can remain valid when that folder moves together.
Windows drive letters and old absolute paths may need adjusting, and the system
folder names and game formats must match Embercade's supported catalog. This
does not promise automatic Windows-path conversion or compatibility with every
RetroBat-specific metadata field or setting. Check a representative system
before moving a whole collection. See [system compatibility](COMPATIBILITY_1_0.md).

The ROM and BIOS files themselves are not modified. The frontend can update
`gamelist.xml`, including metadata changes, and save scraped media in `images/`,
`videos/`, `manuals/` and `magazines/` where storage permissions allow it. Those
are the writable collection destinations; the surrounding game folders stay
read-only inside Embercade. See [metadata and media writes](SCREENSCRAPER.md#metadata-and-media-writes).


## Install from a checkout

This is the development installation path. It needs the pinned build inputs
and reference sources described in [upstream documentation](UPSTREAM.md).
Production builds also need the private ScreenScraper build input described
in the [production-build notes](SCREENSCRAPER_PRODUCTION_FIX.md). That is a
builder requirement, not something an AppImage user needs to configure.

From the repository root:

```sh
./scripts/stage-build
./scripts/install-user --dry-run
./scripts/install-user
```

The dry run checks the verified stage and previews the install. The installer
does not use sudo. Application files go under `$HOME/.local/lib/embercade`,
with the launcher in `$HOME/.local/bin` and desktop integration in your XDG
data directory. Follow the installer's PATH guidance if `embercade` is not
found by your shell.

After installation:

```sh
embercade wizard
embercade doctor
embercade
```

The first interactive install opens the wizard automatically. `embercade setup`
is the terminal alternative. For private AppImage packaging, use the separate
[build instructions](APPIMAGE.md#build-verify-and-reproduce).


## System-specific files and setup commands

The English/German wizard records your existing game and BIOS locations,
offers core/provider imports and a controller test, and checks the
result. It can also help with Xbox system files, isolated PS3 firmware setup
and optional desktop/Steam entries. The [installer guide](FINAL_POLISH.md#installer-and-state-contracts)
describes those steps and their limits.

- PSP and Xbox system files are optional for general setup. Leave the fields
  empty or choose **Skip for now**. A selected incomplete folder is rejected
  with a correction/skip hint, without replacing existing working settings.
- For PSP games, supply the complete official PPSSPP `assets/` folder. The
  general BIOS folder is not automatically used as a PSP/Xbox source.
- For Xemu, supply your flash/MCPX and HDD files. A pre-existing EEPROM is not
  required; Xemu can initialize Embercade's isolated copy.
- In 1.0.10, [Install emulators](GETTING_STARTED.md#8-install-emulators-optional)
  offers direct GitHub downloads for Xenia Edge, Xenia Canary and shadPS4.
  You can also use a trusted Linux x86-64 AppImage or the official shadPS4
  Linux SDL ZIP. To install one later, open **Embercade Settings → Change Setup**,
  select the missing emulator and choose **Download and install**.
- [Emulator Updates](GETTING_STARTED.md#updating-emulators) handles each managed
  copy independently. A first installation leaves existing programs and
  preferences alone. Edge and Canary share the Xbox 360 content folder.
  [Backups](GETTING_STARTED.md#backups) covers that folder and selected
  settings for both programs.
- Enter an optional personal ScreenScraper account in the frontend Accounts
  menu. Installation and game launch do not require an account or developer file.
- Close Steam fully before registering or retargeting its shortcut. See
  [Steam integration](STEAM_INTEGRATION.md) for previews, backups and limits.

ROM and BIOS files stay read-only. Game lists and media can be updated in the
designated destinations described under [library reuse](#reuse-a-retrobat-or-batocera-library).
Generated settings and saves use Embercade's own directories, separate from
your usual emulator profiles. See [state and account storage](STATE_AND_SECRETS.md)
and [scraper writes](SCREENSCRAPER.md#metadata-and-media-writes).

On an eligible Arch-based system with Pacman, you can preview and request a host package plan:

```sh
embercade bootstrap --dry-run
embercade bootstrap
```

This is separate from installing Embercade. It asks before changing packages,
does not run a system upgrade, enable repositories or install an AUR helper.
On other distributions it provides diagnostics only.


## Configuration and diagnostics

For controller-based diagnostics see [System Check](GETTING_STARTED.md#system-check).
The following read-only commands use the same checks as the menu and emit
tab-separated results. The output may include local paths. Review it before sharing.

```sh
embercade system-check run --scope mine
embercade system-check run --scope all --language de
embercade system-check run --scope general
embercade system-check run --scope information
embercade system-check run --scope history
embercade system-check run --scope nes --rom "/absolute/path/to/game.nes"
```

In the menu, EmulationStation supplies the loaded system IDs. The terminal
uses the game folders when the list is omitted. Individual results describe
the current host and the selected launch configuration. The separate
`system-coverage` report records catalog coverage and gameplay evidence.

Open a single editor with `embercade wizard --section folders`. Use `embercade wizard --help` for the other sections. The section editor returns 0 after applying changes and 3 when dismissed without saving. The full wizard keeps its original launch flow.

The optional commands `embercade system-check clear-history --system nes` and `embercade system-check clear-history --all` delete history immediately and print the remaining entries. The menu asks for confirmation. The history file is `$XDG_STATE_HOME/embercade/launch-history.json`, with `~/.local/state` as the default state directory.

The configuration file is `$XDG_CONFIG_HOME/embercade/embercade.toml`, or
`~/.config/embercade/embercade.toml` when `XDG_CONFIG_HOME` is unset. A minimal
example is:

```toml
[paths]
roms = "/path/to/roms"
bios = "/path/to/bios"

[controller]
exit_hotkey = "auto"
```

The controller profile selected for Player 1 supplies the [game shortcuts](CONTROLLER_SETUP.md).
The older `back-start` and `guide-start` values remain supported during upgrades.

Use Doctor to check the runtime, collection paths, controllers, cores and
emulators. Optional systems can be missing without the application itself
being damaged.

```sh
embercade doctor
embercade doctor --verbose
embercade system-coverage --output system-coverage.json
```

Coverage inspects the pinned catalog and host runtime without launching games.
`PREPARED` describes a structurally checked route; only real gameplay and
exit/return evidence establishes `READY`. See [compatibility](COMPATIBILITY_1_0.md).
The [ScreenScraper production fix](SCREENSCRAPER_PRODUCTION_FIX.md) and
[RetroArch startup fix](RETROARCH_STARTUP_FIX.md) document the latest repairs
and the difference between automated probes and user-confirmed results.


## Updates and removal

Choose **Updates & Downloads → Embercade** to change your update preferences. The first
setup defaults to daily notifications. See [Software updates](SOFTWARE_UPDATES.md)
for schedules, signed AppImage installation, recovery and release preparation.
For a [manual AppImage upgrade](GETTING_STARTED.md#updating-embercade), close
Embercade first and keep the previous AppImage and its checksums for rollback.
See [Steam and update](APPIMAGE.md#steam-and-update) for Steam shortcuts.

For a checkout installation, build the new stage, preview and apply it:

```sh
./scripts/stage-build
./scripts/install-user --dry-run
./scripts/install-user
embercade doctor
```

An offline bundle uses `./install --dry-run` and `./install`. An identical
verified payload is a no-op. Normal updates preserve configuration, saves,
themes, imported cores/providers and external collection references. They do
not repeat first-run setup. The product label stays `EMBERCADE 1.0`.
New builds report the full package version with `--version`. Published
AppImages through v1.0.2 still report `0.1.dev0`. Identify those downloads
by matching their SHA-256 to the AppImage checksum in the release's
`BUILD_INFO.json`.
See [installation and update internals](PRODUCTION.md#user-local-installation).

For a classic installation:

```sh
embercade uninstall --dry-run
embercade uninstall
```

Normal uninstall removes managed program files and retains user data.
`embercade uninstall --purge --yes` is a separate destructive operation on
Embercade-owned XDG data; external collections and host packages are not its
targets. See [Production](PRODUCTION.md) for ownership and refusal rules.


## Development checks

With the runtime prepared, run these from the repository root:

```sh
PYTHONPATH=src python -m unittest discover -s tests -v
./scripts/runtime-smoke
git diff --check
```

For the isolated development frontend, copy `config/dev-roms.example.tsv` to
`.work/dev-roms.tsv` and replace its placeholders with your own content paths:

```sh
./scripts/dev-prepare
./scripts/dev-run
```

Host inventories, logs and development reports belong under ignored `.work/`;
they are not public compatibility claims. The [desktop UI](DESKTOP_UI.md),
[launcher runtime](RUNTIME.md) and [technical state](PROJECT_STATE.md) explain
the implementation. License and asset clearance remain separate from these
checks; see the [public-release audit](PUBLIC_RELEASE_AUDIT.md).
