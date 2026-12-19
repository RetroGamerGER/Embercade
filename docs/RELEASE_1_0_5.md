# Embercade 1.0.5 stability update

This source revision keeps the upstream versions in [upstream.lock](../upstream.lock).
Existing game, BIOS, emulator and update preferences stay in their current locations.
The native product label remains Embercade 1.0.

## What changes for players

- **One-time setup for in-app updates.** Open the new official AppImage with
  `wizard` and choose [Set up update starter](SOFTWARE_UPDATES.md#one-time-setup-for-older-installations).
  Verified older installations can switch the Games menu and desktop shortcuts
  once. A separate confirmation moves the existing Steam entry while preserving
  its AppID and artwork. You can finish that step later after closing Steam.
- **Manual AppImage updates.** Open the new download with `wizard` and choose
  **Update local AppImage**. The wizard shows the installed version and path,
  checks the saved Steam target and recognizes [older menu entries](SOFTWARE_UPDATES.md#older-menu-entries)
  that open a versioned AppImage. After confirmation it backs up and replaces
  the verified file at its existing path. The shortcut keeps its Steam identity.
  The quick update leaves your update schedule unchanged.

- **PS3 saves and firmware.** RPCS3 keeps using an existing save tree when the
  other folder is empty. With data in both places, it follows a valid existing
  selection. If the selection is ambiguous, launch stops and System Check
  identifies the conflict. Keep both copies until you have verified the saves.
  Firmware imports stage all three folders before activation. A failed copy
  can be retried. Pre-existing partial installations require inspection.
- **Profiles.** RPCS3 retains its disk cache preferences. Xenia Edge preserves
  unrelated settings and applies texture cache limits in GPU.Debug. Invalid
  profiles are left in place. If System Check reports that frontend changes
  cannot be saved, close Embercade, back up es_settings.cfg and repair or
  restore that file before restarting.
- **Controllers.** A missing player-one device stops a monitored launch before
  the emulator starts. On reconnection, identification must be unambiguous.
  Release both shortcut buttons before pressing them again. If a device has
  no reliable identity, use the emulator's normal exit and reconnect before
  the next launch. PS2 multitap order and Wii profile handling were corrected.
- **Video.** RetroArch regenerates artwork when the design or screen changes.
  The viewport and messages follow the artwork. Invalid layouts are skipped.
  PCSX2 uses the selected overscan crop and TV shader.
- **Update confirmation.** Scheduling an installation or restoring the
  previous version allows up to ten seconds for disk synchronization.
  The client sends the request once. Status checks keep their shorter timeout.
- **Catalog and frontend.** System Check recognizes both listed revisions of
  scph1001.bin. For MAME 2003-Plus, use compatible ZIP sets. For a 7z game
  choose a core that supports it. Embercade retains the selected core.
  MSX Turbo R scraping, enabled logo detection, random system selection,
  hidden help and background file caching also received corrections.

## Integration and attribution

The following changes are selected adaptations. Original upstream terms
continue to apply to the respective sources. See the [component map](LICENSE_COMPONENT_MAP.csv)
and [source instructions](SOURCE_ACCESS.md).

| Area | Source changes |
|---|---|
| Controller slots and Wii profiles | [PCSX2](https://github.com/batocera-linux/batocera.linux/commit/be4bdadafce2804b044bb61d340e0ca516daa925), [Dolphin profiles](https://github.com/batocera-linux/batocera.linux/commit/5c8db78d1d7d729e8e4c5b259e3ff4691da248f7), [Classic Pro](https://github.com/batocera-linux/batocera.linux/commit/04d6d486d7f5c9598d07291322cd422ad162a83d) |
| Profile settings | [RPCS3 VFS](https://github.com/batocera-linux/batocera.linux/commit/bcdc6ad91ed32cfdb9bd0a8204b0acd1d33231c3), [Xenia GPU.Debug](https://github.com/batocera-linux/batocera.linux/commit/c529b03bd58ac026695b677cb98e9bcceaf691f4), [XML fallback](https://github.com/batocera-linux/batocera.linux/commit/3fa4350d226243e3c27307b90fbc9d84691df5c9) |
| Graphics | [RetroArch custom ratio](https://github.com/batocera-linux/batocera.linux/commit/1019bc3a70aedeafeda0f1a4f8291275b8a402cb), [frame without layout](https://github.com/batocera-linux/batocera.linux/commit/79b2e1e7efdd6e46be13a9eb4d91fe7e9065e131), [PCSX2 options](https://github.com/batocera-linux/batocera.linux/commit/d894d3e14a474a41f1bcaacf825a998b8239b69a) |
| Catalog | [MSX Turbo R](https://github.com/batocera-linux/batocera.linux/commit/d4e3d3b1c311cbbf1cc9ae2331a4b623f76cb147), [MAME archive support](https://github.com/batocera-linux/batocera.linux/commit/ba81cdd45e5f92e5de88a0fd05f81c40bbd60ed4), [Xenia Edge limit](https://github.com/batocera-linux/batocera.linux/commit/8077fb671ef56db964e1210aeb0cc59d30052a5e), [BIOS revisions](https://github.com/batocera-linux/batocera.linux/commit/6b08b8730b0036849ccb5acc0a930e44f7b3b423) |
| EmulationStation | [File cache and animation lifetime](https://github.com/batocera-linux/batocera-emulationstation/commit/ab218fba131a1382c808ff6617155291f089749f), [help](https://github.com/batocera-linux/batocera-emulationstation/commit/9dbd4b9bfea5998d07b829ce40cd3895ee2cfc9e), [logos](https://github.com/batocera-linux/batocera-emulationstation/commit/12f06f30297831b87d9e52d1f7ff6d62a4cfc83b), [visible systems](https://github.com/batocera-linux/batocera-emulationstation/commit/13e21d4205aed48591e8036349797a9ff612fbdf) |

The desktop launcher continues to use the pinned Configgen adapter for
Libretro. Batocera's [launcher framework](https://github.com/batocera-linux/batocera.linux/pull/15795)
and [Libretro port](https://github.com/batocera-linux/batocera.linux/pull/16761)
provide a migration path for a separate compatibility project.

## Rebuilding and verification

Refresh the runtime, system catalog and native frontend before staging this
version. Both catalog generation scripts apply the same YAML corrections.
The launcher reads the new profile and display helpers from the prepared
runtime. Run the full tests against this runtime and frontend, including the
system structure checks, before building the AppImage. The setup in
[Production](PRODUCTION.md) describes the required upstream inputs.
