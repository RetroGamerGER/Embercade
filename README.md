<p align="center">
  <img src="resources/branding/icon/embercade-256.png" width="112" alt="Embercade logo">
</p>

<h1 align="center">Embercade</h1>

<p align="center"><strong>Your retro games. Your Linux desktop.</strong></p>

Browse your collection with a controller, launch a game and come back to your library when you quit. Embercade brings Batocera’s EmulationStation frontend and your emulators together on the Linux desktop you already use.

**[Download Embercade](https://github.com/RetroGamerGER/Embercade/releases/latest)** · [First setup](#download-and-installation) · [Supported systems](docs/COMPATIBILITY_1_0.md) · [Get help](#help-and-feedback) · [AI and maintenance](#development-and-maintenance)

**Embercade 1.0.19** · x86-64 · Pacman · CPython 3.14 at `/usr/bin/python`<br>
**Installer supports Arch-based Linux distributions.**

![Embercade — classic consoles against an orange sunset](docs/images/embercade-poster.jpg)

## Why I created Embercade

When I switched from Windows to Linux, I missed **RetroBat**. I loved being able to browse my games by their covers, watch a preview and start playing from the couch. I wanted to keep that experience, right down to the artwork and videos, on my everyday Linux desktop.

I built Embercade for my own collection. Now I can launch it from my desktop or Steam and do the rest with a controller.

**Coming from RetroBat or Batocera?** You can [reuse a compatible library](docs/ADVANCED_USAGE.md#reuse-a-retrobat-or-batocera-library), including `gamelist.xml` and existing media, as long as Linux can reach the paths they reference.

## Download and installation

Bring your own legally obtained games and any required BIOS or firmware files. The AppImage bundles no games, BIOS files, firmware, emulators or Libretro cores. The wizard can help install selected emulators and download missing cores.

1. **Check your system.** You need the host Python version listed above, GTK3 with PyGObject for setup, and Bubblewrap at runtime. See the [full requirements](docs/APPIMAGE.md#bundle-and-host-boundary).
2. **Get the AppImage.** Under [Release assets](https://github.com/RetroGamerGER/Embercade/releases/latest), choose the file ending in `-x86_64.AppImage`. Follow the [first-download signature check](docs/SOFTWARE_UPDATES.md#verifying-the-first-download) before running it. That check currently uses the terminal.
3. **Allow it to run.** In Dolphin, right-click the file and choose **Properties → Permissions → Allow executing file as program**. In GNOME Files, enable execution in **Properties**. Double-click the AppImage.
4. **[Choose your collection](docs/GETTING_STARTED.md#setting-up-embercade).** Pick a folder on this device or a USB drive, choose [a home network share](docs/GETTING_STARTED.md#using-a-network-folder), or add games later. Your games stay in place.
5. **Review your setup.** Check the suggested emulators and cores. Import existing programs only from sources you trust. Choose **Check available downloads** to see what’s missing or **Continue without downloads** to finish offline. Review optional Pacman packages before confirming.
6. **Choose Set up and start.** Use **↑/↓** to select, **A** to confirm and **B** to go back in the wizard. You can [change individual settings](docs/GETTING_STARTED.md#change-one-setting) later.

[Illustrated setup guide](docs/GETTING_STARTED.md) · [Terminal alternative](docs/GETTING_STARTED.md#optional-using-the-terminal) · [Steam integration](docs/STEAM_INTEGRATION.md)

<details>
<summary>Preview the setup wizard</summary>

| Check host software | Configure Xbox when you need it |
| --- | --- |
| <img src="docs/images/showcase/host-software.jpg" alt="The wizard lists installed and missing software" width="470"> | <img src="docs/images/showcase/xbox-setup.jpg" alt="Optional Xbox profile and EEPROM settings" width="470"> |

</details>

## What Embercade offers

![Super Nintendo library showing box art, game information and a video preview](docs/images/showcase/game-library.jpg)

*From a real Embercade installation. The theme shown here is **AI-Hypertocera**, available through the Theme Downloader. Embercade ships with **Carbon**.*

- **Browse and play.** Launch games with RetroArch or standalone emulators including Dolphin, PCSX2, RPCS3 and Xemu. Hold **A** and choose **Launch once with core** to try an alternative without changing your default. [MAME Auto](docs/GETTING_STARTED.md#choosing-a-mame-core) can explain which core it chose.
- **Play Wii games with a real remote.** Set your DolphinBar to mode 4, leave the Nunchuk attached and switch on the remote before launch. See [Wii Remote Plus setup](docs/WII_CONTROLLERS.md#wii-remote-plus-with-a-dolphinbar).
- **Set your shortcuts.** Choose **Hotkeys** in **Controller & Bluetooth Settings**. Player 1 holds the assigned hotkey and presses Start to return to the library. You can also [assign extra buttons](docs/GETTING_STARTED.md#10-set-up-your-controller) for supported emulator actions.
- **Fill in missing artwork.** Use [ScreenScraper](docs/GETTING_STARTED.md#add-artwork-and-videos-with-screenscraper) to add covers, descriptions and videos. Scraping can update `gamelist.xml` and save media in your collection.
- **Earn achievements.** Sign in to [RetroAchievements](docs/GETTING_STARTED.md#enable-retroachievements) to earn achievements in supported emulators. Your own optional Web API key adds profile and progress views inside Embercade.
- **Make it yours.** Browse community themes, choose a RetroBat bezel or turn on shaders from the host’s `libretro-shaders-slang` package. Shaders are off by default.

### Screenshots

| Choose a console | Play with a console bezel |
| --- | --- |
| <img src="docs/images/showcase/console-selection.jpg" alt="Mega Drive selected in the AI-Hypertocera theme" width="470"> | <img src="docs/images/showcase/c64-gameplay.jpg" alt="Great Giana Sisters with a Commodore 64 bezel from RetroBat" width="470"> |
| **Theme Downloader** | **RetroAchievements** |
| <img src="docs/images/showcase/theme-downloader.jpg" alt="Browse community themes in the Theme Downloader" width="470"> | <img src="docs/images/showcase/retroachievements.jpg" alt="RetroAchievements settings for account and frontend progress" width="470"> |

### A simple rule

Embercade focuses on older systems. Consoles still sold new at retail are outside the project’s scope.

## Game versions and discs

Embercade groups matching releases and multi-disc games in system lists, collections and search results. Compatible RetroArch cores can switch discs during play without manual playlist setup. Hold the confirm button on a game to choose a version or starting disc. You can try another version once or save it as your preference. [Versions and Discs](docs/GETTING_STARTED.md#versions-and-discs) lets you change the preferred region or switch off either grouping option. Your original files stay in place.

## Updates and save backups

**Upgrading from 1.0.11?** Start in **Embercade Settings → Software Updates**. From 1.0.12 onward, open **Updates & Downloads** from the main menu. Versions up to 1.0.2 need a [first manual upgrade](docs/SOFTWARE_UPDATES.md#one-time-setup-for-older-installations).

| What you want to do | Where to go in 1.0.19 |
| --- | --- |
| Update Embercade | **Updates & Downloads → Embercade**. The default is **Notify me only**. A managed installation can install updates on exit. |
| Install or update Xenia Edge, Xenia Canary or shadPS4 | Choose the emulator under [Updates & Downloads](docs/GETTING_STARTED.md#updating-emulators). |
| Try the previous core once | Hold confirm on a game and open **System Check**. The option appears when a verified previous copy is available. |
| Back up one game | Hold confirm on a supported cartridge game and open **Saved Games**. |
| Keep a working core | Open [RetroArch Core Updates](docs/GETTING_STARTED.md#updating-retroarch-cores) and select **Keep this version**. You can update the rest together or restore the previous core. |
| Protect saves before changing cores | In **Embercade Settings → [Backups](docs/GETTING_STARTED.md#backups) → Backup options**, set **Automatic save backups** to **Before core updates**. The default is **Disabled**. |

The Embercade release signature covers Embercade itself. Third-party downloads have [separate checks](docs/SOFTWARE_UPDATES.md#retroarch-core-updates). Libretro nightly builds can introduce regressions.

## Help and feedback

**A game won’t launch?** Open **Embercade Settings → [System Check](docs/GETTING_STARTED.md#system-check)** or run the check from the launch error. Select a result to see which file or program is missing. You can [change one setting](docs/GETTING_STARTED.md#change-one-setting) without repeating setup.

**A bezel is cropped on a 16:10 display?** See the [display notes](docs/LAPTOP_STANDALONE_BEZELS.md#1017-follow-up-for-narrower-displays). Some RetroArch and custom layouts can still misalign. Choose **Decoration → None** to hide the frame.

[Report a problem](https://github.com/RetroGamerGER/Embercade/issues) with your Embercade version, distribution, GPU, desktop or Gamescope session, emulator or core, and steps to reproduce it. Please remove private paths and account details. Keep games, BIOS files and API keys out of reports.

## Development and maintenance

I’m [RetroGamerGER](https://github.com/RetroGamerGER). I use ChatGPT and Codex extensively to develop Embercade. Dot helps me follow issues and pull requests. Astra and Codex help reproduce bugs, prepare patches and run tests. As the maintainer, I review changes, test on my own hardware and take responsibility for what I merge and release.

I use Embercade myself and plan to maintain it for the long term. Even in quiet months, a Python update or a new graphics driver can affect a working library. My [maintenance plan](MAINTENANCE.md) covers compatibility checks, security reports and recovery tests.

| Project health | Current scope |
| --- | --- |
| Active development and maintenance | [Latest release notes](https://github.com/RetroGamerGER/Embercade/releases/latest) · [Release history](https://github.com/RetroGamerGER/Embercade/releases) |
| Tested environments | Garuda KDE Plasma on Wayland and CachyOS Handheld Edition with Steam/Gamescope. See [game and system coverage](docs/COMPATIBILITY_1_0.md). |
| Hardware check · 10 Dec 2026 | [Graphics fix for 1.0.2](https://github.com/RetroGamerGER/Embercade/issues/1#issuecomment-7593212562) tested on an RTX 4080 Laptop GPU and an RX 9070 XT. |
| Planned for 1.1 | Installation and update tests on Debian, Ubuntu, Linux Mint and Fedora. Track progress in the [roadmap](ROADMAP.md). |

## A special thank you to the community ❤️

Embercade wouldn't exist without the developers, artists and communities who have spent years making retro gaming possible. I want to give special thanks to:

**Batocera** — For EmulationStation, the launcher, the configuration system and the incredible amount of work behind the project.

**RetroBat** — For inspiring Embercade, sharing its console decoration collection and creating the experience I missed after moving to Linux.

**EmulationStation, Libretro and RetroArch** — For their contributions to bringing different emulators and classic games together.

**ScreenScraper** — For the artwork, videos and game information that bring game libraries to life.

**RetroAchievements** — For adding achievements, challenges and progress tracking to the games we grew up with.

**The artists behind the bezels 🎨** — A very special thank you to the people who created console decorations for the retro gaming community. This includes artists such as **Duimon**, along with many other talented contributors. Not every original artist can be identified by name from the available historical records, but that makes their contribution no less valuable. Embercade preserves existing credits, watermarks and applicable notices. If your work is missing proper attribution, please [open an issue](https://github.com/RetroGamerGER/Embercade/issues) so it can be reviewed and corrected.

**Theme creators, emulator developers and community contributors** — Thank you to everyone who shares themes, builds emulators, tests software, writes documentation and helps others enjoy retro gaming.

**Embercade may be my project, but it wouldn't be possible without all of you. Thank you! ❤️**

## Licensing and source code

Embercade is a **free, non-commercial, source-available community project**. The independent client uses **PolyForm Noncommercial 1.0.0**, which is not an OSI-approved open-source license. The specified original integration contributions use **MIT**. Original documentation and branding use **CC BY-NC-SA 4.0** to the extent that the project holds those rights.

Each third-party component and artwork retains its own terms. Upstream permissions, including commercial rights granted by GPL, LGPL, MIT and other licenses, remain intact. Each [release](https://github.com/RetroGamerGER/Embercade/releases) includes a matching source and notices archive.

[License assignment](docs/LICENSING_1_0.md) · [Third-party credits and notices](THIRD_PARTY_NOTICES.md) · [Sources and rebuild information](docs/SOURCE_ACCESS.md) · [Development checks](docs/ADVANCED_USAGE.md#development-checks)

Embercade is independent and is not affiliated with or officially endorsed by Batocera, RetroBat, RetroAchievements or the other projects mentioned here.

---

*Made with a love for retro gaming and Linux.* 🐧
