# Getting Started with Embercade 🎮

Welcome to Embercade!

This guide will help you download, set up and start Embercade on your Linux desktop.

**You don't need to be a Linux expert.** You can use a controller or mouse for most steps in the setup wizard.

We'll use KDE Plasma and the Dolphin file manager for the examples. Other desktop environments have similar options.

---

## 1. Before you begin

**Installer supports Arch-based Linux distributions.**

It uses Pacman to install missing system software. You don't need to configure additional repositories just to start the setup wizard.

Before downloading, make sure you have:

- A 64-bit Linux computer (x86-64).
- An Arch-based Linux distribution with Pacman.
- Python 3.14 available as `/usr/bin/python`.
- A working graphical desktop.
- Your own games, if you want to add them now. You can add games and BIOS files later.

Embercade also needs some Linux system libraries. Graphical setup needs GTK3/PyGObject; the runtime uses Bubblewrap. See the [full host requirements](APPIMAGE.md#bundle-and-host-boundary). The wizard can check many additional components once it opens.

**Important:** Python 3.14 is required to start the current AppImage. If your system has a different Python version, Embercade may not launch. Python is not included in the AppImage.

Bring your own legally obtained games, BIOS files and firmware. Emulators are separate programs. You can [install Xenia Edge, Xenia Canary and shadPS4](#8-install-emulators-optional) directly from the wizard.

## 2. Download Embercade

Open the [latest Embercade release on GitHub](https://github.com/RetroGamerGER/Embercade/releases/latest). Under **Assets**, download the file ending in `-x86_64.AppImage`. An example filename is `Embercade-1.0.19-x86_64.AppImage`. Use the version shown on your release page.

Save it in your **Downloads** folder or another location you can easily find.

An AppImage is a portable Linux application. You don't have to extract it or run a traditional installer before opening it.

For your first installation, follow the [signed download verification steps](SOFTWARE_UPDATES.md#verifying-the-first-download). The matching `.AppImage.sha256` file also lets you [check for download errors](ADVANCED_USAGE.md#verify-a-download).

## 3. Allow the AppImage to run

Linux may require you to mark a downloaded AppImage as executable before opening it.

### Using Dolphin (KDE Plasma)

1. Open Dolphin and find your downloaded Embercade AppImage.
2. Right-click the file and choose **Properties**.
3. Open the **Permissions** tab.
4. Enable **Allow executing file as program**.
5. Click **OK**.

[![Dolphin permissions: allow executing the AppImage as a program](images/getting-started/dolphin-permissions.png)](images/getting-started/dolphin-permissions.png)

That's it! You can now start Embercade by double-clicking the AppImage.

### Using GNOME or another desktop?

In GNOME Files (Nautilus), right-click the AppImage, open **Properties** and look for the permission to execute the file as a program.

Other Linux file managers provide similar settings. Their exact labels may differ.

**Prefer the terminal?** You'll find the command-line alternative at the end of this guide.

---

# Setting up Embercade

## 4. Where are your games?

Starting in 1.0.13, the wizard uses your saved setup language or the system language. **Language** switches between English and German. Use **↑/↓** to select, **A** to confirm and **B** to go back. In the folder picker, **A** opens a folder, **←** goes up one level and **X** accepts the folder.

1. Choose **On this device or a USB drive** or **On my home network (NAS)**. Select the folder containing your system folders, for example `snes` and `megadrive`. You can also select a parent folder containing `roms`, `bios` and emulator files. Choose **Add games later** to start with local folders under `~/Games/Embercade`.
2. Review **Your setup**. Open **Details** to see paths and individual programs. **Customize** lets you skip imports, choose another program or BIOS folder, disable downloads or change desktop integration. For an existing setup, **Check existing setup** runs the check immediately and links to the relevant settings.
3. If programs are missing, **Check available downloads** requests version information for the detected systems. **Set up and start** applies the displayed choices. Only import programs from trusted sources. You can **Continue without downloads** and install missing programs later in **Updates & Downloads**.

For example, a fresh collection with only SNES and Mega Drive games can use two recommended Libretro cores. Embercade can also offer RetroArch itself on supported systems. Libretro provides test builds. Their download size becomes known during transfer. Supported emulator AppImages come from GitHub. Downloads exclude games, BIOS and firmware.

The wizard reads the selected collection and keeps the games there. It offers local copies of eligible cores and AppImages. Existing managed copies and manual overrides stay in place. If a required file is missing, the completion page links to the relevant setting. **Other systems** opens additional downloads and setup pages even with an empty library.

### Using a network folder

Connected folders appear first. Select a familiar server to browse its SMB shares or use **Enter a server name**, for example `NAS/Games`. Sign in through the desktop prompt if asked. Never put passwords in the server name. Discovery depends on local network services. Opening a new share requires a desktop SMB connection that exposes a local folder through GVfs or KIO-Fuse. A folder already mounted by Linux, including CIFS or NFS, can be used directly.

For Gamescope, prefer a folder accessible in the gaming session. A desktop connection can disappear after logout. Reconnect it and select **Try again** to keep your saved paths. If discovery misses a collection, choose a more specific folder. The search skips links, hidden folders and backup folders and limits how much it reads.

### Manual setup

Choose **Manual setup** to use the individual steps below. On older versions, choose the language first and select **Begin setup**. You can return to [individual settings](#change-one-setting) at any time.

## 5. Choose your games and BIOS folders

[![Choose your games and BIOS directories with the graphical file picker](images/getting-started/games-and-bios-folder-picker.png)](images/getting-started/games-and-bios-folder-picker.png)

Embercade needs to know where your games and system files are stored.

Click **Choose folder** next to each field:

**Games folder**

Select the main folder containing your retro game collection. This can be on an internal drive, external SSD or another accessible location.

**BIOS folder**

Select the folder containing your BIOS and firmware files.

If you haven't created these folders yet, you can create them using your file manager. Both folders must exist and be readable, but they don't need to contain files for every console.

**Your collection stays where it is.** Embercade doesn't copy your games or BIOS files during this step.

If you already have a collection from RetroBat or Batocera, Embercade can reuse compatible `gamelist.xml` files and existing artwork, as long as their paths work on Linux.

Embercade won't rewrite your ROM or BIOS contents. However, its scraping features can update `gamelist.xml` and save downloaded media in the selected game collection.

Click **Continue**.

## 6. RetroArch cores (optional)

On **More emulator files**, select a folder of trusted RetroArch cores if you want to import them. Embercade keeps existing cores and leaves your original files in place. Otherwise, leave the field empty and choose **Continue**. You can download missing cores in step 8.

## 7. PSP and Xbox system files (optional)

[![Optional PSP and Xbox files: Skip for now](images/getting-started/optional-psp-xbox.png)](images/getting-started/optional-psp-xbox.png)

Some systems require additional files before their games can run.

For example:

**PSP:** Requires the appropriate PPSSPP assets folder.

**Original Xbox:** Requires compatible system files for Xemu.

You don't need to configure these systems unless you want to use them.

If you already have the correct files, choose their folders. Make sure you select the appropriate system-specific folder, not simply a general BIOS directory.

Otherwise, select **Skip for now**.

You can add the missing files later. Skipping this step doesn't prevent you from playing games on other systems or remove existing settings.

## 8. Install emulators (optional)

Starting in 1.0.12, if setup detects missing cores, choose **Check missing cores on Libretro**. Review the cores, systems and build dates. Use **A** to deselect anything you want to skip. Choose **Install missing cores** and confirm. These Linux x86-64 nightlies are test builds. If no download is available, you can still import your own files. Press **B** to stop. Finished installations stay in place.

**Install emulators** follows **Additional system files**. Existing installations stay in place. To move on without installing anything, choose **Skip for now** or **Continue** if no boxes are checked.

On a new setup, the wizard preselects **Xenia Edge** for Xbox 360 games and **shadPS4** for PlayStation 4 games when it finds them in your collection. **Xenia Canary** is optional. If you already chose Canary as your Xbox 360 default, the wizard respects that choice.

1. Use **↑/↓** on the D-pad to move and **A** to check or uncheck each emulator. Selecting a checkbox starts no download.
2. If you already have a trusted copy, choose **Use own file** for that emulator. Select the matching Linux x86-64 AppImage or, for shadPS4, the official Linux SDL ZIP. Embercade extracts the ZIP and keeps your original file. Choose **Use GitHub** to switch back.
3. Choose **Install selected emulators**. Review your local files, GitHub versions and download sizes. Confirm to start. Press **B** to cancel while checking GitHub or downloading.
4. Review the result for each emulator. After a successful installation, the wizard moves on to host software. You can retry a failed installation later.

**Adding one later?** Open **Embercade Settings → Change Setup**, choose **Xenia Edge**, **Xenia Canary** or **shadPS4**, then select **Download and install**. That option is available for a missing emulator. To change an existing copy, use [Emulator Updates](#updating-emulators) or confirm a manual replacement.

If the wizard cannot inspect AppImages, skip this step and check **Host software**.
Embercade can use an existing 7-Zip tool or `unsquashfs`. On supported hosts
it can offer [squashfs-tools](https://archlinux.org/packages/extra/x86_64/squashfs-tools/files/)
when your package sources provide it. Review the proposed packages before
confirming. Press **B** to return and retry.

In guided setup, missing system software can be installed from the computer's existing package sources. Review the package names and approve the system prompt. Packages that need manual attention remain listed after the check. The advanced installation route below can open a terminal.

## 9. Check your system software

[![Checks for available host software and emulators](images/getting-started/host-software.png)](images/getting-started/host-software.png)

Embercade now checks the software needed for your game collection.

You'll see different status labels:

- **Ready:** The component was found.
- **Optional:** The component isn't required for your current setup.
- **Setup required:** Something needed for a selected function is missing.

Click **Refresh checks** if you've installed new software.

If required software is missing, choose **Install optional host software** to review the available installation options.

Embercade checks your existing Pacman repositories and can use supported existing AUR helpers.

**Nothing is installed without your confirmation.** A terminal window may appear to show the package installation and request your approval or administrator password. You don't need to enter package installation commands yourself.

### Optional tip: Chaotic-AUR

If you use [Chaotic-AUR](https://aur.chaotic.cx/), some community packages are available as prebuilt binaries.

This can save installation time because those packages don't need to be compiled locally.

Chaotic-AUR is completely optional. Embercade doesn't install or configure additional repositories or AUR helpers automatically.

Packages unavailable through your configured sources will be reported instead of silently installed from somewhere else.

Click **Continue** when you're ready.

## 10. Set up your controller

Starting with 1.0.14, the library handles controller shortcuts. The wizard can test your controller and check for driver issues. You can skip the test and come back to **Embercade Settings → Change Setup → Controller Test** later.

1. In the main menu, open the controller settings and choose **Hotkeys**. Select the controller if prompted. Identical devices with the same name and device ID share a profile.
2. Select **Hotkey**, then tap the button you want to hold. You can use a separate paddle if the driver exposes it as a button. If Steam intercepts Guide, try Select or a paddle.
3. To quit a game, Player 1 holds **Hotkey** and presses **Start**. The first two rows show your active combination.
4. To change another shortcut, select its action, then choose **Assign button**, **Default** or **Off**. A short press assigns a button. Hold the button to cancel while assigning. Changes apply to the next game.

For example, set Paddle 4 as the hotkey and assign Paddle 1 to **Save state**. Hold Paddle 4 and tap Paddle 1 to save. Keep save and load on different buttons to avoid replacing progress accidentally.

The controller mapping screen also sets your hotkey. Choosing to leave it unassigned disables controller shortcuts. You can always return to **Hotkeys** to enable them again.

| Hold Hotkey and press | Action where supported |
| --- | --- |
| Start | Return to the library |
| Bottom face button (Xbox A) | Emulator menu or pause |
| Left / top face button (Xbox X / Y) | Save / load state |
| D-pad up / down | Next / previous state slot |
| D-pad left / right | Rewind / fast forward |
| Right stick click | Screenshot |
| Left shoulder | Eject / insert disc |
| Left / right trigger | Previous / next disc |

RetroArch supports these shortcuts when the core and game allow the action. Rewind must be enabled. Dolphin and PCSX2 support exit, pause, state slots, save, load, fast forward and screenshots. Xemu, RPCS3, Xenia Edge, Xenia Canary and shadPS4 use the exit combination. Your emulator's existing custom shortcuts can take priority.

On upgrade, Embercade keeps the old wizard choice for ordinary automatic mappings. It recognizes custom hotkeys such as already assigned paddles when SDL identifies the button separately. See [Controller setup](CONTROLLER_SETUP.md) for details.

**Wii Remote Plus**

Set the DolphinBar to mode 4 and turn on the remote before launching the game. Leave the Nunchuk connected. The [Wii Remote Plus startup fix](WII_CONTROLLERS.md#wii-remote-plus-with-a-dolphinbar) works across Wii games. Keep **Emulate Wiimote** on **Auto** for gamepad fallback or set it to **Off** in Wii system options to use real remotes even if you connect them later.

## 11. Xbox and PlayStation 3 setup (optional)

These pages are only important if you want to play games for those systems.

**Original Xbox**

[![Xbox EEPROM and regional settings](images/getting-started/xbox-settings.png)](images/getting-started/xbox-settings.png)

Embercade offers options for an isolated Xbox EEPROM, console language, game region and video standard.

You can configure the Xbox environment later if you don't need it right now.

**PlayStation 3**

[![PS3 firmware installation options](images/getting-started/ps3-firmware.png)](images/getting-started/ps3-firmware.png)

PS3 emulation requires compatible official firmware.

The wizard can help you install the official PS3 firmware through the supported RPCS3 setup, or you can select an appropriate firmware file you already have.

You don't need to complete these optional system-specific steps to use Embercade for other platforms.

Click **Continue**.

## 12. Desktop and Steam integration

[![Desktop, application-menu and Steam integration](images/getting-started/desktop-integration.png)](images/getting-started/desktop-integration.png)

This page controls how you'll launch Embercade in the future.

You can select:

**Application menu**

Adds Embercade to your desktop's application menu.

**Keep a stable local AppImage copy**

Keeps an application copy at a permanent local location, so moving or disconnecting the original download won't break the shortcut.

**Desktop shortcut**

Creates an additional desktop shortcut if you prefer one.

**Add to Steam**

Optionally adds Embercade to your Steam library with matching artwork.

Close Steam completely before applying Steam integration changes.

For most desktop users, keeping the application-menu entry and stable local copy enabled is a sensible choice.

Click **Continue**.

## 13. Choose how Embercade updates

The **Software Updates** page is new in the 1.0.3 release. Users of v1.0.2 or earlier can skip to the next step. On newer builds, choose how Embercade handles stable releases from GitHub.

- **Notify me only** is selected on first setup. Embercade checks daily while running. You decide when to download and install.
- **Download automatically** checks daily and downloads updates in the background. You decide when to install.
- **Install automatically on exit** checks daily, downloads updates and installs a verified update when you close Embercade.
- **Manual** checks for updates only when you request it.

Automatic updates require a managed local copy of the official AppImage. Other installations can check for releases and follow the [manual update instructions](#updating-embercade).

Select **Continue** to save. You can change your choice anytime in **Updates & Downloads → Embercade**. If you already set a custom schedule there, the wizard offers **Keep my custom settings**.

## 14. Review your setup

[![Final Embercade setup and host checks](images/getting-started/system-checks.png)](images/getting-started/system-checks.png)

Before finishing, Embercade shows your selected folders and checks the available system components.

Click **Save and check setup**.

Embercade checks the configuration, software and additional system requirements.

Don't worry if optional systems such as Xbox, PSP or PlayStation 3 still show missing files. They can be configured later.

If something required for your setup is missing, the wizard will tell you what needs attention.

## 15. Start Embercade!

[![Completed setup with Start Embercade button](images/getting-started/setup-complete.png)](images/getting-started/setup-complete.png)

**Setup complete! 🎉**

Review the result shown by the wizard. It distinguishes a complete setup from components that still need attention.

You can now click **Start Embercade** to open your game library.

Optional systems may need additional files or configuration before their games can start. You can return to those settings later.

Enjoy your games!

The screenshots show the v1.0.1 setup wizard with empty example folders. Older versions showed [emulator file imports](images/getting-started/extra-emulator-files.png) and [shadPS4 selection](images/getting-started/optional-shadps4.png) on separate pages. Some labels may differ in newer releases.

---

# After your first start

## Add artwork and videos with ScreenScraper

Embercade integrates ScreenScraper directly into EmulationStation.

You can use it to download game descriptions, cover artwork, screenshots, videos and other metadata.

If you already have a compatible RetroBat or Batocera collection, existing metadata and media can be reused where their paths are valid.

For additional ScreenScraper features, configure your own ScreenScraper account in the frontend.

[More about ScreenScraper](SCREENSCRAPER.md)

## Enable RetroAchievements

Want to earn achievements while playing supported classic games?

Open **Game Settings → RetroAchievements Settings** and sign in with your RetroAchievements account.

Achievements in supported emulators use your normal player login.

If you also want to view your profile, achievement lists and progress inside Embercade's frontend, you can enter your own optional **Personal Web API key**.

You can obtain your key from your RetroAchievements account control panel.

[RetroAchievements setup](RETROACHIEVEMENTS_USER_KEYS.md)

## Change your theme

Embercade includes **Carbon** by default.

You can use the built-in Theme Downloader to discover and install additional community themes.

The **AI-Hypertocera** theme shown in many of our GitHub screenshots is available there as an optional download.

Other themes, console decorations and compatible shaders can also be selected through the frontend.

---

# Change one setting

Open **Embercade Settings → Change Setup**. Choose a setting and confirm. Embercade closes the library while you edit. **Save and Return** applies the change and reopens the library. **Back** leaves unsaved choices alone. A completed install or import stays in place. Choose **Full Setup Wizard** if you want to go through the entire process again.

| To change | Choose |
| --- | --- |
| Application menu, desktop shortcut or Steam entry | **Desktop and Steam**. A managed installation keeps its update starter and any scheduled update. Close Steam before changing its shortcut. |
| Language for setup | **Setup Language**. This leaves your library language unchanged. |
| Games or BIOS location | **Games and BIOS Folders** |
| Controller | **Controller Test** checks the current shortcut. Change it in the main menu under controller settings → **Hotkeys**. |
| A program that is already installed | **Emulator Programs**. Choose **Automatic** to clear a manual selection. |
| Missing host software | **Install Missing Software**. Review the proposed packages before confirming. |
| Xenia Edge, Xenia Canary or shadPS4 | Choose the emulator's entry. Select **Download and install** if missing, or select a local file. Confirm a replacement to keep the previous managed version as a backup. |
| BIOS only, RetroArch cores, PSP assets, PS3 firmware or Xbox files and EEPROM | **System Files and Cores** |

Use **↑/↓** to move, **A** to select and **B** to go back. In the controller file chooser, open a folder with **A**, go up one level with **←**, select with **X** and show or hide hidden files with **Y**. If an external games drive is missing at startup, reconnect it and save the current folder choices or select a different location.

Change the interface language or open emulator settings in **Embercade Settings**. Individual editors use the interface language. The setup wizard has a separate language preference.

For new installations, open **Updates & Downloads** from the main menu. Choose **Download Emulator AppImages** or **Download RetroArch Cores**. Review the selection and confirm the download. You can also use **Change Setup** to import your own files.

# System Check

From version 1.0.4 onward, open **Embercade Settings → System Check**. The first visit in a session checks the general installation and systems with games in your library. You can leave the page while Embercade checks. The scan runs locally. It leaves files and settings in place.

Change **View** with left or right on your controller. **My Systems** puts problems first. **Issues Only** hides successful results. **All Supported** adds a separate group for systems without games. Those systems do not count towards issues in your library.

| Result | What to do |
| --- | --- |
| **Start blocked** | Select the system and inspect the first missing or unusable requirement. |
| **Unverified** | Embercade could not complete a check. Retry after checking folder access and your installation. |
| **Notice** | Review an optional file, an alternative BIOS, a regional requirement or an individual game setting. |
| **Requirements met** | The checked prerequisites are present. Start a game to confirm gameplay. |

Select an item for details. Check the exact filename, including upper and lower case. Some systems accept alternatives. For example, 3DO with Opera needs one supported system BIOS. Xemu creates a missing EEPROM on first launch. A PS3 firmware package still needs installation. The page can also identify an existing RPCS3 installation that Embercade can import.

Choose a suggested action, such as **BIOS Folder** or **Install or Import RetroArch Cores**, to open the relevant setting after confirmation. **Open Emulator Settings** opens the selected emulator's configuration when available. For a missing core, choose **Check missing cores on Libretro**. Embercade checks the installed file after downloading. The editor can also show systems without games. Supply your own firmware and system files. The check never downloads them.

Use **Check This Item Again** after a fix, or **Check List Again** to repeat the scan. **Cancel Check** keeps the last completed results. Under **Run Check**, choose **When Opened** (default), **On Startup** or **Manually**. Startup notifications are optional. In manual mode use **Check Now** to begin.

Hold confirm on a game and choose **System Check** to inspect that title. The check can report gaps in numbered disc sets, missing CUE tracks and missing local M3U targets. A matching local arcade catalog can indicate that a ZIP needs a parent set. Catalog hints are advisory because ROM sets vary. The check also identifies exact cartridge saves and verified previous core copies when available. These per-game checks do not run during a general library scan.

If a game fails to launch, choose **System Check** in the message to inspect the selected game, including its launch file and individual emulator or core settings. This result is separate from the rest of the system.

From 1.0.7 onward, **Embercade Settings → Recent Launch Errors** shows the last failed launch for each system, newest first. Select an entry for its time, possible cause and suggestions. **Check System** runs a new check without starting a game. **Delete Entry** and **Clear History** both ask for confirmation. The local history contains a system ID, a time and a reason code that can identify the selected Xbox 360 emulator. It omits filenames, paths and log output. A later successful launch leaves the record available until you delete it or a new error replaces it.

**Embercade Settings → System Information** shows Embercade, Linux and Python versions where available, the desktop session, Gamescope, graphics devices and drivers, controller access and the update launcher. Use **Refresh** after reconnecting a device. Optional Vulkan and OpenGL tools can be unavailable. An unverified graphics check alone does not establish that a game will fail. For configured Xenia Edge, Xenia Canary and shadPS4 AppImages, System Check also tests the Embercade helper in the desktop user service without starting an emulator.

From 1.0.5 onward, System Check also flags damaged frontend settings and conflicting PS3 save folders. If saving is disabled, close Embercade and back up your settings file before repairing it. Keep both PS3 folders until you have checked which one contains your saves. [More on the 1.0.5 changes](RELEASE_1_0_5.md)

---

# Updating Embercade

Open **Updates & Downloads** from the main menu. On 1.0.11, start with **Embercade Settings → Software Updates** to get this release.

**Check all for updates** checks Embercade, configured managed emulators and managed RetroArch cores. Select a row to see its actions. Your existing automatic update preferences still apply. Core installation always needs confirmation.

Select **Embercade** to change your mode at any time. You can also set how often Embercade checks (manually, at every start, daily or weekly), whether it downloads automatically and when to install. **Notify me only** is the default.

Use **Check now** to look for a release and **View changes** to see its notes. You can skip a version or ask for a reminder. A managed AppImage supports pausing, resuming and cancelling downloads. Once an update is ready, you can install and restart Embercade, schedule it for the next normal exit or next start, or postpone it. Use **Quit Embercade** to complete a scheduled exit update. Downloads pause during games.

After a successful update, **Restore previous version** lets you return to the last installed AppImage. Embercade also attempts to restore that copy if a new version fails before the frontend is ready.

## Choosing an Xbox 360 emulator

1. [Install Edge, Canary or both](#8-install-emulators-optional) in the wizard or later under **Embercade Settings → Change Setup**. Each has its own update mode and previous version.
2. On a fresh setup, Edge is the default unless you install only Canary. Adding an emulator leaves an existing choice unchanged. To change it, open the Xbox 360 game list and tap **Select/Back**. In **View Options**, open **Advanced System Options → Choose Emulator**.
3. To override the default for one game, highlight it, hold **A** and open **Choose Emulator**. Select **Xenia Edge** or **Xenia Canary**. Choose **System Default** to follow the system setting again. Moving or renaming the game within the Xbox 360 folder changes its selection key.
4. Start the game normally. If it fails to launch, return to its menu to try the other emulator. To restore a previous program version, open [Emulator Updates](#updating-emulators).

Both programs use the existing `saves/xbox360` folder, including the same local player profiles. The first time you use the other emulator, Embercade protects existing data before opening it. It carries over valid signed-in profile IDs when creating a new configuration. Graphics settings and caches remain independent. You can only use one Xbox 360 session at a time. If you have multiple profiles, check that you selected the same player in each emulator. Individual games and emulator builds can differ in save compatibility.

If Embercade finds an additional profile with saves in a legacy `content` folder, keep both folders and check their contents before switching. Embercade will not merge or delete conflicting progress automatically.

## Versions and discs

Open **User Interface Settings → Gamelist Options → Versions and Discs** to change how games appear in system lists, Favorites, Recently Played, custom collections and search results. Groups use the entries in the current view. Collection membership stays unchanged. Hold confirm to see individual filenames, including long names and available region and language information.

- **Group multi-disc games** is on by default. For example, `Example (Japan) (Disc 1).chd` and `Example (Japan) (Disc 2) (Special CD-ROM).chd` appear as one game. Press confirm to start disc 1. Hold confirm and select **Choose disc** to see the disc numbers, subtitles and original filenames. Select a different disc to start it once.
- **Group game versions** is on by default. For example, `Example (Europe)`, `Example (USA) (Anniversary Edition)` and `Example (Demo)` appear together. The group can also include prototypes, hacks, translations, reissues and other editions in parentheses or brackets. Hold confirm and open **Choose game version** to see each filename. Choose **Play once** or **Set as preferred version**. **Use region setting** clears a saved choice.
- **Preferred region** defaults to **Auto**. A saved choice takes priority. Otherwise Embercade uses the last played version in the group. For unplayed titles it favors regular releases over recognized demos, prototypes and modifications, then applies the region preference. **Auto** prefers Germany, then Europe, then the USA. Combined regions such as `(USA, Europe)` match either region. Within the same region Embercade prefers the original release over a reissue.

Embercade compares the base filenames within each system and folder, including across file formats. It keeps sequel numbers, disc sides and numbered parts distinct. Identical names may refer to different games, and releases with different base titles can remain separate even if their scraped names match. Arcade groups require a matching catalog title and driver family. A filter can change which files are visible together. Turn off either grouping option to see the individual entries.

Each disc set needs a continuous sequence starting at 1, A or I. Letter and Roman markers use brackets or parentheses, such as `(Disc A)` or `[Disc II]`. An explicitly labeled opening disc such as `(Disc 0) (Opening Disc)` appears after the game discs and is optional at launch. Numbers must be unique within a set. If a total is given, it must match. A subtitle after a disc number can vary from one disc to the next. Embercade keeps region, revision and file format separate when assembling discs. Complete editions can then appear in the same version menu even when one uses CHD and another uses CUE.

Embercade keeps the original files, game settings, favorites, metadata and play history. It stores preferences locally, even for a network library. The emulator still determines which save files a version uses. Selecting a later disc starts that file directly for one launch.

### Changing discs during play

Start disc 1 with **Group multi-disc games** enabled. On compatible RetroArch cores, Embercade passes a temporary local M3U playlist to the emulator. It keeps the first disc’s filename stem for saves and settings and removes the list on exit. Existing M3U files remain unchanged. Automatic selection prefers an existing matching playlist for the same edition. An explicit choice still takes priority.

When the game asks for the next disc, hold your **Hotkey**, tap **LB** to eject, **RT** for the next disc or **LT** for the previous one, then **LB** to insert. These are the default Xbox-style labels. Custom bindings take priority. The game decides when you need to change discs.

The tested routes are PlayStation with Beetle PSX, Saturn with Beetle Saturn, Dreamcast with Flycast and Mega-CD with Genesis Plus GX. A Dreamcast GDI in a numbered folder such as `Game (Disc 1 of 2)` can also use its matching sibling folders when each contains exactly one GDI. With an unsupported core, incomplete set or disabled grouping, the original single-file launch remains available. Keep manual playlists for special layouts.

## Backups

For one supported cartridge game, hold confirm in the library and choose **Saved Games**. Review the last change and available backups. Choose **Back up this game** or select a dated copy and confirm the restore. Embercade makes a safety copy of existing matching files. The list includes matching files from larger backups. **Save States** opens the separate emulator snapshots. For shared memory cards, duplicate names and other ambiguous cases, review the files under **Backups**.

Open **Embercade Settings → Backups**. Use the D-pad to move, **A** to confirm and **B** to return. Close games and emulator settings first.

- **Create backup** offers **Saves and settings**, **Saved games** and **Emulator settings**. The first two include files in Embercade's saves folder. Settings include Xbox 360 game choices and eligible emulator configuration files. Separate ROM, BIOS and firmware folders, emulator programs and Embercade account files are outside this selection.
- **Restore backup** lists the newest copies first with the date, contents, reason and size. When there are several reasons, use **Left/Right** to filter. Choose the entire backup or browse saved games by system, folder and file. Some games use numeric folder names. A shared memory card can contain progress for several games.
- Check the selection and confirm. Embercade verifies the backup, saves existing matching files and replaces only the selected files. Additional files stay in place. To recover the previous contents, choose **Before restore** or **Before selective restore**. Only restore trusted backups.
- **Backup options** lets you keep 3, 5 (default) or 10 copies per type and reason, change the destination, or turn off automatic backups before emulator updates. The first Xbox 360 switch and the safety copy before restore remain protected.

In **Backup options**, set **Automatic save backups** to **Disabled** (default), **Daily**, **Weekly** or **Before core updates**. Daily and weekly checks run when you quit Embercade normally and the interval has passed. A core batch needs only one check. A required backup failure stops the update. If a scheduled backup fails, open **Backups** to check the destination. Embercade retries on the next normal exit.

Only changed save data needs extra storage. Each automatic backup references its own set of files in the shared data folder. **Copy the entire backup folder when moving automatic backups.** Manual ZIP backups still contain their own data.

The default location is `~/.local/share/embercade/backups` with standard Linux paths. A custom destination uses an **Embercade Backups** subfolder. Choose a trusted drive with private file permissions and enough free space. ZIP files are unencrypted and use roughly the original file sizes. A different destination leaves old copies where they were. Select that drive again to see them. Reconnect a missing drive or change the location if a required backup blocks an update or a switch.

## Updating RetroArch cores

In 1.0.13 **Import existing cores** appears here when RetroArch already uses compatible external cores. Review the count, space and folders, then choose **Import**. The update list refreshes after copying. **Keep using external cores** leaves your current setup alone. Games can run from an external copy, while Embercade updates only its managed copies.

Open **Updates & Downloads → RetroArch Core Updates**.
The library briefly closes and returns when you leave this page. You can
review your installed cores and restore a backup offline.

Optionally turn on **Check at startup**. The default is off. A short notice shows the number of eligible updates. Downloads still need confirmation. The updates list excludes held, previously rejected and known older builds. Use **Installed cores** to review them individually.

1. Choose **Check for updates** to compare managed cores with Libretro's Linux x86-64 nightlies. A different build can be older or less stable.
2. With two or more eligible updates, choose **Update all**. Review the count and estimated free space needed for downloads, extraction and rollback copies. Confirm **Download and install**. Embercade checks space again as actual sizes become available. Imported cores can have unknown dates. The batch skips known older builds, held versions and builds you rolled back.
3. Press **B** to stop. Finished updates stay installed. Even after restarting Embercade, **Recheck pending updates** limits the next check to unfinished cores. Confirm the new selection before downloading.
4. To update one core, select it in the list. Review its build date, last installation time when known and affected systems. **LB/RB** moves through long lists. One core can serve several systems.
5. Under **Installed cores**, select **Keep this version** to exclude a core from updates. Choose **Allow updates** to release it.
6. If a game regresses, select **Restore previous core** and confirm. The current build becomes the backup. Embercade skips that build in future batches. You can still reinstall it individually.

After a batch, review the counts of completed, failed, pending and skipped updates. If a game regresses, hold confirm on it and open **System Check → Try previous core once**. Compare the build dates when known. Embercade uses a verified temporary copy for this launch only and disables automatic state loading and saving. Normal in-game saves still work. The next launch uses the installed core. To roll back for every system using this core, confirm **Restore previous core** in the updater.

Open **System Check** for a game to see which core it uses, where it comes from and how to update it. Existing files supplied by your distribution or managed outside Embercade stay in place.
Consider a [save backup](#backups) before testing new builds. Save states may be version-specific.
See [how downloads are checked](SOFTWARE_UPDATES.md#retroarch-core-updates).

## Choosing a MAME core

In the MAME game list, open **View Options → Advanced System Options →
Emulator** and leave it on **Auto**. For a single game, hold the confirm
button, open **Advanced Game Options → Emulator**, and choose the core.
**System Default** clears the game override. Use left and right or open the
list and confirm. These are the existing context menus.

To try another installed RetroArch core, hold **A** on a game and select **Launch once with core**. Choose a core for this launch only. Your normal game and system choices apply again next time. The menu appears when an alternative is available. The trial skips automatic loading of save states and starts locally. Regular in-game saves still use the game's usual storage.

Hold the confirm button on a game and open **System Check** to see the proposed core, the reason for the choice, alternatives and the last installation date when known. The check is also available when only one MAME core is installed.

For ordinary arcade ZIPs, Auto checks the short name and ROM checksums in
the ZIP directory against the installed cores, starting with the default.
This happens locally without unpacking the game. Keep original arcade set
names and any required parent, BIOS or CHD files. For other formats or
uncertain matches the normal default still applies. You can select a core
manually at any time.

Some arcade games initialize their own storage on first boot. If the
machine asks for a restart after initialization, leave the game normally
and launch it again. A different core may use a different save format.

## Updating emulators

Open **Updates & Downloads**. Use the D-pad to move, **A** to choose and **B** to return. You can leave the menu during a download.

1. Choose **Xenia Edge**, **Xenia Canary** or **shadPS4**. If the emulator is missing, choose **Download Emulator AppImages** or [import your own file](#8-install-emulators-optional). Embercade only updates a single configured AppImage that it manages. Programs stored elsewhere remain untouched.
2. Select **Check now** or use **Check all emulators** on the overview. Open **View changes** to see release notes. An unknown installed version needs manual review. Check the version and source before continuing.
3. Choose **Download update**. You can pause, resume or cancel. **Download emulator updates** on the overview leaves skipped versions and installations needing review alone.
4. Choose **Install and reopen library** or **Install on exit**. For the latter, select **Quit Embercade** when finished. No Steam restart is needed. A running game or open emulator settings can postpone a switch.
5. If a new build causes problems, choose **Restore previous version**. Confirm to reopen your library with the previous program. This skips the returned build. A program backup cannot undo changes an emulator makes to its settings or saves. Use [Backups](#backups) to recover saved data separately. By default Embercade protects the affected system before it replaces a managed emulator.

**Update mode** can be changed at any time for each emulator. **Notify me only** checks daily and asks before downloading. **Download automatically** lets you choose when to install. **Install automatically on exit** downloads eligible builds in the background and activates them on a normal exit. **Manual** checks only when asked. Embercade's own update policy is separate.

For an offline replacement, use **Choose local file**. Supply a trusted Linux AppImage or the official shadPS4 Linux SDL ZIP. The same action is available under **Change Setup**. Your source stays in place. If download verification fails, retry the check. If another session is open, close it before trying the installation again.

Updates come directly from the official GitHub projects. [How verification and backups work](SOFTWARE_UPDATES.md#external-emulator-updates)

## First upgrade from v1.0.2 or earlier and manual updates

Existing downloads through v1.0.2 require one manual upgrade to an official release with the new updater. Portable files and builds without the release verification key also use these steps.

**For future in-app updates**, open the new official AppImage with the `wizard` argument. Starting in 1.0.5, choose **Set up update starter** when offered. Confirm the paths. Steam has a [separate confirmation](SOFTWARE_UPDATES.md#one-time-setup-for-older-installations) that you can complete later. Start Embercade from the updated shortcut. Your existing update schedule stays the same.

To update manually, follow these steps.

1. Close Embercade completely.
2. Download the new AppImage from the [latest GitHub release](https://github.com/RetroGamerGER/Embercade/releases/latest).
3. [Verify your download](SOFTWARE_UPDATES.md#verifying-the-first-download) and make the AppImage executable if needed.
4. Open the **new download** with the [setup wizard](#optional-using-the-terminal) using the `wizard` argument. To keep the current layout, choose **Update local AppImage** on the welcome page (1.0.5 or later). **Check existing setup** runs checks only. The full setup also offers **Keep a stable local AppImage copy** under **Desktop integration**.
5. Check the version and destination shown by the wizard. For a recognized older AppImage, confirm the exact file to replace. The wizard keeps a backup and reuses the existing filename so Steam and the Games menu can keep opening it. The filename may still contain `1.0`. Check the package version in **Updates & Downloads**.

The quick update keeps your Steam shortcuts and update preferences. If Steam points elsewhere, check its target before starting Embercade. [Older installations that open an AppImage directly](SOFTWARE_UPDATES.md#older-menu-entries) continue to use manual updates. If you prefer a portable file, keep it in your chosen location and update shortcuts yourself.

Keep your previous working AppImage until you've confirmed the update runs correctly.

Your normal Embercade configuration, saved games, downloaded themes and managed user data are stored separately from the AppImage and are preserved by normal updates.

For automatic updates, start the managed copy through the new application menu entry or shortcut. If you already use Steam, close it completely and [update the shortcut once](SOFTWARE_UPDATES.md#switching-an-existing-installation) to use the new starter. Future updates keep that target.

---

# Having trouble?

**The AppImage doesn't start**

Check that the file is executable. Also verify that your system has the required Python 3.14 runtime and compatible host libraries.

**Embercade can't find my games**

Check the folder you selected during setup. Make sure the drive is connected, your user can access the files, and the game folders follow supported system names.

**A game won't start**

The required emulator, core or BIOS might be missing. Open Embercade's system checks to see what is available. Not every game or emulator is supported on every computer.

**PSP, Xbox or PS3 shows missing files**

These systems have additional requirements. You can leave them unconfigured until you're ready to use them.

**My console bezel doesn't fit the screen**

On 16:10 displays, Embercade fits standalone side panels into the available space. In 1.0.18, RetroArch also fits compatible 16:9 artwork around a 4:3 game on these displays. This can leave gaps above and below the artwork. Custom layouts can still misalign. Choose **Decoration → None** to hide the bezel.

For more technical help, see the [AppImage documentation](APPIMAGE.md), [controller guide](CONTROLLER_SETUP.md) and [compatibility notes](COMPATIBILITY_1_0.md).

---

# Optional: Using the terminal

If you prefer the terminal, you can also make the AppImage executable and start it with commands.

Open a terminal in the download folder. These examples use version 1.0.19. Substitute the exact filename you downloaded, especially if you have several versions in the same folder.

```bash
chmod +x Embercade-1.0.19-x86_64.AppImage
./Embercade-1.0.19-x86_64.AppImage
```

To reopen the setup wizard on an existing installation, run the following command.

```bash
./Embercade-1.0.19-x86_64.AppImage wizard
```

To run Embercade's built-in diagnostic check, use the AppImage's `doctor` command:

```bash
./Embercade-1.0.19-x86_64.AppImage doctor
```

For checkout installation, checksum verification, CLI diagnostics, updates, removal and development checks, see [Advanced usage](ADVANCED_USAGE.md).

---

**Need help or found a bug?**

You can [open an issue on GitHub](https://github.com/RetroGamerGER/Embercade/issues) and describe what happened.

Please include your Linux distribution, what you were trying to do and any error message you received. Never include passwords or API keys in a bug report.

**Have fun with Embercade! 🎮🐧**
