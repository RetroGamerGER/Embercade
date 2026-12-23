<p align="center">
  <img src="resources/branding/icon/embercade-256.png" width="112" alt="Embercade logo">
</p>

<h1 align="center">Embercade</h1>

![Embercade – classic consoles against an orange sunset](docs/images/embercade-poster.jpg)

<p align="center"><strong>Your retro games. Your Linux desktop.</strong></p>

Embercade brings the console-style experience of Batocera and RetroBat to your existing Linux desktop. Browse your collection with a controller, launch a game and return to your library or desktop when you're done. No separate gaming operating system or dual boot required.

**[Download Embercade](https://github.com/RetroGamerGER/Embercade/releases/latest)** · [Getting started](docs/GETTING_STARTED.md) · [Supported systems](docs/COMPATIBILITY_1_0.md)

## Why I created Embercade

After switching from Windows to Linux, there was one thing I really missed: **RetroBat**.

I loved having my games, artwork, videos and emulators together in one place. Batocera offered much of that experience, but I wanted to use it without leaving my regular Linux desktop.

So I started building Embercade.

What began as something I wanted for my own computer eventually became a project I wanted to share with other Linux users.

**Embercade isn't intended to replace Batocera, RetroBat or ES-DE.** It's another way to enjoy retro gaming on Linux, built on work from the communities behind these projects.

## What Embercade offers

### 🎮 Your games in one place

Browse your collection through Batocera's EmulationStation frontend using a controller. Embercade supports RetroArch/Libretro and a range of standalone emulator routes, including Dolphin, PCSX2, RPCS3 and Xemu. Actual compatibility depends on the game, emulator and your installed software.

### 🖼️ ScreenScraper integration

A game library feels better when it's more than a list of filenames. ScreenScraper can add artwork, descriptions, screenshots, videos and other information right from the frontend.

Already using RetroBat or Batocera? Embercade can reuse compatible `gamelist.xml` files and their existing media, provided the referenced paths remain accessible on Linux. **You don't have to scrape everything again.**

### 🏆 RetroAchievements

Sign in with your RetroAchievements account to earn achievements in supported emulators. You can also view your profile, achievement lists and progress directly in the frontend by entering your **own optional Web API key**.

Emulator achievements continue to use the normal player login; a Web API key is only needed for the additional frontend views. Embercade doesn't distribute a shared personal key.

### 🎨 Themes, bezels and shaders

- **Theme Downloader:** Browse, preview and install community themes from within EmulationStation.
- **Console decorations:** Select from the official RetroBat bezel collection where supported.
- **Shaders:** Choose optional effects from your host's `libretro-shaders-slang` package. Effects are off by default.

Embercade includes **Carbon** as its default theme. You can download another look whenever you like.

### 🖥️ Stay on your Linux desktop

Start Embercade from your desktop or add it to Steam, complete with library artwork. Play with a controller and return to EmulationStation when you're done. Embercade keeps its managed settings and saves separate from your normal emulator profiles where supported.

### 🛠️ Guided setup

The English/German setup wizard helps you configure game and BIOS folders, controller shortcuts, optional host software and desktop integration. Bring your own legally obtained games and system files. Embercade bundles no games, BIOS files, firmware, emulators or Libretro cores.

**Version 1.0.13** introduces [guided setup](docs/GETTING_STARTED.md#setting-up-embercade). Choose a collection on this device, a USB drive or your home network. Review the matching emulators and cores, then choose **Set up and start**. You can import trusted existing cores for updates, download missing programs or finish offline.

**Version 1.0.12** brings Embercade, emulator and [core updates](docs/GETTING_STARTED.md#updating-retroarch-cores) together in **Updates & Downloads**. Download missing AppImages and cores from this menu or [change a single setting](docs/GETTING_STARTED.md#change-one-setting) without repeating setup. You can update eligible cores together or keep a working version. Try another core for one launch and opt into [automatic save backups](docs/GETTING_STARTED.md#backups).

**Version 1.0.11** adds [RetroArch core updates](docs/GETTING_STARTED.md#updating-retroarch-cores) with a backup for each core. [MAME Auto](docs/GETTING_STARTED.md#choosing-a-mame-core) checks arcade ZIPs against the installed cores. You can still choose a core for one game or the whole system.

**Version 1.0.10** adds an optional [Install emulators](docs/GETTING_STARTED.md#8-install-emulators-optional) step for Xenia Edge, Xenia Canary and shadPS4. Choose with your controller, review the GitHub versions and download sizes, then confirm. You can also use your own files or add a missing emulator later under **Embercade Settings → Change Setup**. Existing installations stay in place.

Embercade focuses on older systems. Consoles still sold new at retail are outside its scope.

### Check a system before playing

Open **Embercade Settings → System Check** to find missing emulators, cores, libraries and system files. Start with systems in your library, show only issues or include all supported systems. Select a result for the expected file and suggested next step. If a game fails to start, open the check from the error message to include that game's settings. [How to use System Check](docs/GETTING_STARTED.md#system-check)

**Version 1.0.9** adds [Xenia Canary and per-game selection](docs/GETTING_STARTED.md#choosing-an-xbox-360-emulator). Hold **A** on an Xbox 360 game to choose Edge or Canary. They share your existing profiles and saves. Open **Embercade Settings → [Backups](docs/GETTING_STARTED.md#backups)** to protect or recover saves and emulator settings.

**Version 1.0.8** adds [Emulator Updates](docs/GETTING_STARTED.md#updating-emulators) for your managed Xenia Edge and shadPS4 AppImages. Select the emulator under **Updates & Downloads**. Set a different update mode for each emulator, install when you quit or return to the previous version with your controller.

**Version 1.0.7** adds [Change Setup](docs/GETTING_STARTED.md#change-one-setting), **Recent Launch Errors** and **System Information** to Embercade Settings. Use your controller to change a folder or exit shortcut and return to the library. You can also check an affected system directly from its last error.

[Changes in 1.0.5](docs/RELEASE_1_0_5.md) cover profile recovery, controller reconnection, display changes and catalog corrections. Older installations can [switch to the update starter](docs/SOFTWARE_UPDATES.md#one-time-setup-for-older-installations) once and keep their Steam shortcuts.

## Screenshots

These are screenshots from a real Embercade 1.0 installation — not mockups.

**Theme shown:** Most frontend screenshots use **AI-Hypertocera**, an optional community theme available through Embercade's built-in **Theme Downloader**. The included default theme is **Carbon**.

### Browse consoles and games

![Mega Drive system selection using AI-Hypertocera](docs/images/showcase/console-selection.jpg)

*Choose a system with your controller.*

![Super Nintendo game library with information and a video preview](docs/images/showcase/game-library.jpg)

*Browse your games with artwork, descriptions, videos and metadata.*

### Console decorations

![Great Giana Sisters running with a Commodore 64 bezel](docs/images/showcase/c64-gameplay.jpg)

*Great Giana Sisters with a Commodore 64 decoration from the RetroBat collection.*

### Themes and achievements

| Theme Downloader | RetroAchievements |
| --- | --- |
| <img src="docs/images/showcase/theme-downloader.jpg" alt="Embercade Theme Downloader" width="470"> | <img src="docs/images/showcase/retroachievements.jpg" alt="RetroAchievements settings with personal Web API key" width="470"> |
| Download and switch community themes. | Use your account and optionally add your own Web API key for frontend progress views. |

### Setup wizard

| Host-software checks | Optional Xbox setup |
| --- | --- |
| <img src="docs/images/showcase/host-software.jpg" alt="Host software readiness checks" width="470"> | <img src="docs/images/showcase/xbox-setup.jpg" alt="Xbox setup options in the Embercade wizard" width="470"> |
| Check host requirements and offer optional software. | Configure a separate Xbox profile and import or create EEPROM data. |

## Download and installation

**[Get the latest AppImage and matching sources](https://github.com/RetroGamerGER/Embercade/releases/latest)**

Embercade targets **x86-64 Linux**. **Installer supports Arch-based Linux distributions.**

Optional host software uses your configured Pacman repositories and is installed only after your confirmation.

PSP and Xbox system files are optional during general setup. Leave their fields empty or choose **Skip for now**; add complete system-specific files later when you want to use those systems. Existing working settings are kept.

The tested environments include **Garuda KDE Plasma/Wayland** and **CachyOS Handheld Edition with Steam/Gamescope**. This is not a guarantee of compatibility with every GPU, distribution or game.

The AppImage requires **CPython 3.14 at `/usr/bin/python`** and compatible host libraries. Please check the [system requirements](docs/APPIMAGE.md#bundle-and-host-boundary) before starting.

Under **Assets**, download the file ending in `-x86_64.AppImage`. In your file manager, open **Properties → Permissions**, allow the file to run as a program and double-click it.

See [Getting Started](docs/GETTING_STARTED.md) for the setup wizard and [Advanced usage](docs/ADVANCED_USAGE.md) for checksums, updates and removal.

Manage application updates under **Updates & Downloads → Embercade**. First setup selects **Notify me only**. A managed official AppImage can also download updates automatically and install them on exit. Existing downloads through v1.0.2 need a [first manual upgrade](docs/GETTING_STARTED.md#updating-embercade).

### Known limitation: 16:10 bezels

Some decorations designed for 16:9 displays may be cropped or incorrectly aligned on 16:10 screens. This was observed on the test laptop in both RetroArch and standalone emulators. The issue is documented and isn't yet fixed. You can disable the decoration using **Decoration → None**.

For detailed system coverage, see [Compatibility 1.0](docs/COMPATIBILITY_1_0.md).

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

Embercade is a **free, non-commercial, source-available community project**. Its independently developed client code uses **PolyForm Noncommercial 1.0.0**. Original Embercade documentation and branding use **CC BY-NC-SA 4.0** for rights held by the project owner.

Third-party software and artwork retain their own licenses and permissions. The AppImage does not have a single blanket non-commercial license, and the project's terms do not change the commercial-use rights granted by GPL, LGPL, MIT or other upstream licenses. PolyForm Noncommercial is **not** an OSI-approved open-source license.

The complete matching source and third-party notice archive is available alongside the AppImage download.

- [License assignment](docs/LICENSING_1_0.md)
- [Third-party credits and notices](THIRD_PARTY_NOTICES.md)
- [Sources and rebuild information](docs/SOURCE_ACCESS.md)
- [Development roadmap](ROADMAP.md)

Embercade is independent and is not affiliated with or officially endorsed by Batocera, RetroBat, RetroAchievements or the other projects mentioned here.

---

*Made with a love for retro gaming and Linux.* 🐧
