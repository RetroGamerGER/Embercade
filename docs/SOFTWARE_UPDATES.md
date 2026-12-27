# Embercade software updates

Choose **Updates & Downloads → Embercade** from the main menu.
The menu shows the installed package version, last check, available version,
download size and release notes. The product label remains EMBERCADE 1.0.

In 1.0.12, **Updates & Downloads** opens an overview. Select **Embercade** for
the application policy or choose a specific emulator. **Check all for updates**
requests all eligible checks together. Core results belong to the library
session. Opening the overview alone never requests a Libretro comparison.

To install a missing emulator or core, choose **Download Emulator AppImages**
or **Download RetroArch Cores** below the update actions. Downloading requires
confirmation. On 1.0.11, use **Embercade Settings → Software Updates** to
install 1.0.12.

## RetroArch core updates

**Updates & Downloads → RetroArch Core Updates** has a
separate, manual workflow for installed cores used by the Embercade catalog.
The local scan identifies the selected file for each core, including aliases.
It excludes external folders, overrides, links and unrelated binaries from updates.
Starting in 1.0.13, **Import existing cores** can copy eligible external
files after confirmation. The originals stay in place. An explicit core
directory pointing to Embercade's own managed directory also qualifies for
updates. Per-core overrides remain protected.

A manual check reads the [Libretro Linux x86-64 index](https://buildbot.libretro.com/nightly/linux/x86_64/latest/.index-extended).
Only the selected archives are downloaded after confirmation. The index lists
a build date and CRC32 for each binary. CRC32 detects differences and cannot
authenticate a publisher. Core downloads rely on HTTPS and do not carry the
Embercade release signature. Nightlies can introduce regressions.

Embercade rechecks the index, validates the single-file ZIP, checks the
binary's architecture, Libretro exports and direct library dependencies
without loading it, then verifies a local SHA-256 copy of the previous file
before an atomic replacement. A running Embercade RetroArch session prevents
the switch. The rollback copy under the managed core directory stays local
and can be restored without connecting to Libretro. Core updates leave
emulator settings, saves and the application update schedule alone.

In 1.0.12 **Update all** shares a fresh index for the confirmed batch. Each
archive must match the confirmed date and CRC. Each core has its own check,
activation and offline recovery point. Unrelated failures do not undo
successful updates. Three consecutive network errors stop a long batch.
A held version is identified by its local SHA-256. A rollback records the
rejected build's CRC for future batch checks. Only the single-core flow can
explicitly reinstall that build. A newer offer with a different CRC remains
eligible unless the installed version is held.

In 1.0.18 the confirmation shows an estimate based on local core sizes.
The index does not publish archive sizes. Embercade checks free space
again during installation for downloads, extraction and rollback copies.
Completed replacements stay active if a batch stops. Embercade remembers
unfinished cores locally across restarts. Choose **Recheck pending updates**
to fetch current offers, then confirm the selection. Holds and rejected
builds still apply. Restarting alone never resumes downloads.

The [optional setup download](GETTING_STARTED.md#8-install-emulators-optional)
uses the same validation for missing cores. It rechecks active choices and
uses a no-overwrite operation. Existing files, including external cores and
explicit configuration overrides, take precedence.

In 1.0.19 **Check at startup** optionally compares managed cores once when the library is ready. This check is off by default. **Try previous core once** revalidates the installed file, backup and selected digest before creating a private copy for that game session. Normal core selection and rollback history remain intact. Queued and automatic installations of third-party cores are not part of this option.

## External emulator updates

Starting with 1.0.8, the desktop process can update existing managed copies
of [Xenia Edge](https://github.com/has207/xenia-edge) and
[shadPS4](https://github.com/shadps4-emu/shadPS4). Version 1.0.9 adds
[Xenia Canary](https://github.com/xenia-canary/xenia-canary) with its own
import, checks and rollback. Embercade checks GitHub's latest
published full release without a login. Daily notification is the default.
Set each provider to manual to disable its background requests. A check sends
no collection, game names, local paths or installed file hashes.
[Controller instructions](GETTING_STARTED.md#updating-emulators)

Version 1.0.10 also offers [first installation](GETTING_STARTED.md#8-install-emulators-optional)
in the wizard and under **Embercade Settings → Change Setup**. Choose
**Install selected emulators** in the wizard or **Download and install** for
a missing emulator in its own setup page. Review the GitHub versions and sizes
before confirming. The wizard rechecks the selected release and asset before
downloading into a private temporary directory. It verifies the staged files
again before installation and records the version against the installed
AppImage's SHA-256. This lets **Emulator Updates** recognize the installed
version after the temporary files are gone, including for shadPS4's ZIP.
First installation never replaces an existing program or changes its update
mode. You can also supply a trusted local file or skip this step.

The emulator updater pins the repository, release and asset identities.
It accepts the corresponding Linux Edge or Canary AppImage or the Linux SDL ZIP with a single
`Shadps4-sdl.AppImage`. It checks GitHub's SHA-256, byte count, internal
desktop identity, Linux x86-64 binary and direct library requirements.
When replacing a managed copy with an update, Embercade rechecks the release
and local files before installation. Internet access is required for that
final online check. Local files rely on the user's own
source verification. The GitHub digest checks file integrity. Embercade's
Ed25519 release signature covers Embercade only.

Within the user's Embercade XDG folders, `config/emulator-updates` holds
independent preferences, `state/emulator-updates` stores digests and update
state, and `cache/emulator-updates` holds resumable downloads. The previous
program and its recovery record live under `data/provider-backups`, separate
from the active managed folder. The host checks for open profiles and
library sessions, stages a verified executable in the destination directory
and atomically switches the configured name. An interrupted switch is
reconciled on the next launch. A rollback consumes the single backup.
Embercade bundles no emulators. Updates stay with the selected emulator.

Program rollback is independent of [data backups](GETTING_STARTED.md#backups).
By default, the host snapshots the affected saves and eligible settings
before an emulator replacement. A failed backup prevents that replacement.
Both Xenia builds share the same Xbox 360 data and exclusive profile lock.
Rolling a program back leaves the current player data in place.

## Verifying the first download

Use a trusted copy of the following SHA-256 fingerprint for the stable Ed25519
public key (exact PEM file). Keep this fingerprint independently of the files
being checked. Use the stable release key for official Embercade AppImages.
The example below uses 1.0.19. Replace the filename and version in the
verification script with the exact ones from your release.

```text
44dad14edfa3bf5a282ebe8759daf0c8469f4e29a23029d981677fcef5636637
```

Download the AppImage, `embercade-update-key.pem`, `BUILD_INFO.json` and
`BUILD_INFO.json.sig` to an empty folder. Run these commands there and stop on
any failure. The final check reads the expected hash from the signed
metadata and compares it with the local AppImage.

```sh
(
  set -eu
  printf '%s  %s\n' 44dad14edfa3bf5a282ebe8759daf0c8469f4e29a23029d981677fcef5636637 embercade-update-key.pem | sha256sum --check
  openssl pkeyutl -verify -pubin -inkey embercade-update-key.pem -rawin -in BUILD_INFO.json -sigfile BUILD_INFO.json.sig
  python -I - <<'PY'
import hashlib, json, pathlib
info = json.loads(pathlib.Path("BUILD_INFO.json").read_bytes())
image = pathlib.Path("Embercade-1.0.19-x86_64.AppImage")
with image.open("rb") as stream:
    identity = dict(filename=image.name, size=image.stat().st_size,
                    sha256=hashlib.file_digest(stream, "sha256").hexdigest())
if info["channel"] != "stable" or info["version"] != "1.0.19" or info["image"] != identity:
    raise SystemExit("Incorrect release or image")
print("Verified", image)
PY
)
```

## Switching an existing installation

### One-time setup for older installations

Starting with 1.0.5, open the new, verified official AppImage with the
`wizard` argument. If Embercade recognizes your existing installation, choose
**Set up update starter** on the welcome page or under **Desktop integration**.

1. Close Embercade and any running games. Review the old and new paths, then
   confirm the switch. Embercade saves the old installation records and
   shortcuts, installs a managed copy and points the Games menu and existing
   managed desktop shortcuts at `embercade-start`. A separate old download
   and classic program directory remain in place. Your schedule is preserved.
2. Steam has a separate confirmation. Fully close Steam to switch its existing
   shortcut. If you prefer to wait, reopen the wizard later and choose
   **Switch Steam shortcut**. Only the exact matching executable and working
   directory change. The AppID, title, controller settings, artwork, favorites
   and play time stay with the entry. No new Steam entry is created.
3. Use the menu or the updated shortcut to start Embercade. Choose your
   preferred schedule under **Updates & Downloads → Embercade**.
   The one-time setup option disappears once the switch is complete.

The wizard checks the classic or earlier desktop installation receipt and
the files it owns. A modified menu, a missing proof of ownership or an active
game prevents the switch. Ambiguous Steam profiles, wrappers, custom launch
commands and Flatpak Steam require separate review. If the Steam step fails,
the managed menu still works and setup can retry the Steam step independently.
An interrupted desktop transaction is recovered on the next setup attempt.

The backup paths appear on the completion page. Under
`${XDG_STATE_HOME:-$HOME/.local/state}/embercade/`, `starter-migrations/`
contains the original files and a `restore.json` inventory of their paths,
permissions and checksums. `steam-backups/` holds the previous Steam shortcut
file. Restoring an old Steam file can replace other shortcuts added since the
backup. Review changes and close Steam before any manual restoration.

### Installing a managed copy or adding a new Steam entry

1. Close Embercade. Downloads through v1.0.2 need one manual upgrade to an
   official build containing the verification key. [Verify the new AppImage](#verifying-the-first-download)
   before starting it. Keep the old download until the new copy works.
2. Run the new AppImage with the `wizard` argument. Select **Keep a stable
   local AppImage copy**, enable the application menu entry and confirm your
   update preferences. The wizard installs a small independent starter alongside
   the managed image.
3. For an existing Steam entry, fully exit Steam and select Steam integration
   in the wizard. Alternatively, preview and confirm the switch once with the
   installed starter.

```sh
starter="${XDG_DATA_HOME:-$HOME/.local/share}/embercade/application/embercade-start"
"$starter" steam --dry-run --replace-existing
"$starter" steam --yes --replace-existing
```

Open Embercade from that launcher, the new desktop entry or the updated Steam
shortcut. Running the AppImage file directly bypasses the starter. Direct
launches, builds without a verification key and classic installations can
check for releases and save preferences. They require a [manual upgrade](GETTING_STARTED.md#updating-embercade).
Classic installations retain their [existing installer](ADVANCED_USAGE.md#updates-and-removal).

### What happens to shortcuts during an in-app update?

Steam, the desktop and the Games menu keep pointing to `embercade-start`.
Updates and rollbacks swap the AppImage behind that starter. They leave the
shortcuts and Steam AppID alone. Steam can stay open during an in-app update.
A separate shortcut to an older download will still launch that download.
Only changing the Steam shortcut itself requires closing Steam.

## Older menu entries

To keep using a direct AppImage path, run the **newly downloaded** AppImage
with the `wizard` argument and select **Update local AppImage** (1.0.5 or later).
This also works for older classic installations whose verified Games menu entry
opens a versioned file such as
`~/Applications/Embercade/Embercade-1.0-x86_64.AppImage` directly.
Check the proposed path before confirming. The wizard requires a matching
checksum file or external image manifest for the old file. A mismatch, a
modified menu entry or an active Embercade session stops the replacement.

The wizard saves a verified copy of the previous image and its accompanying
files under `$XDG_STATE_HOME/embercade/image-backups/` (by default
`~/.local/state/embercade/image-backups/`). It updates the file at the
confirmed path and refreshes the checksum. When a matching release manifest
is present beside the download, the wizard adapts its filename to the local
path. Otherwise the earlier manifest stays with the backup.

The classic launcher and existing Steam entries remain in place. Direct
AppImage launches continue to require manual upgrades. Verify the installed
package version using **Updates & Downloads** or run the displayed path with
`--version`. A warning about another Steam target means the shortcut needs
separate review. To change it, exit Steam and select Steam integration in the
full wizard.

## Choosing a schedule

| Mode | Checks | Download | Installation |
| --- | --- | --- | --- |
| **Notify me only** (initial selection) | Daily | Ask first | Ask first |
| Download automatically | Daily | Automatic | Ask first |
| Install automatically on exit | Daily | Automatic | On normal exit |
| Manual | On request | Ask first | Ask first |

Changes in the menu take effect immediately. The wizard saves the selection
with **Continue** and preserves an existing custom schedule. Set the three
controls separately to check on every start or weekly, or to install on the
next start. A preset change revokes an existing installation plan. Choosing an
automatic preset can schedule an already downloaded update.

* Checks run while Embercade is open. The first eligible start after a missed
  interval checks again. **Manual** disables background checks. **Check now**
  uses the selected download rule. There is no system service or timer.
* Choose **Remind me later** to dismiss the offer for this session. **Skip this
  version** blocks further automatic downloads of that version. A manual
  download remains available. The next newer release is considered normally.
* Downloads can be paused, resumed or discarded. Starting a game interrupts
  the download at a chunk boundary. Returning to the frontend allows it to
  continue. A user pause stays in effect.
* A verified download can be installed with a restart, when choosing **Quit
  Embercade**, or at the next start. **Postpone installation** keeps the file
  and cancels the plan. **Discard update** removes the staged update.
  Other active sessions or emulator locks defer replacement.
* **Restore previous version** restarts the previous managed AppImage. A
  failed first launch before the frontend reports readiness also triggers
  recovery on an error exit. An explicit interruption, a hang or a later
  crash does not trigger this automatic rollback. A rejected release is
  excluded from automatic download after rollback.

## Runtime and recovery

The native page talks to a per-session host process over a local Unix socket.
The host checks the [latest stable release](https://github.com/RetroGamerGER/Embercade/releases/latest)
using the GitHub API and the Embercade package version. It sends no collection
paths or account credentials. Tag, architecture, expected filenames and
numeric version are checked before offering a download. GitHub notes are
display text. They carry no installation instructions for the updater.

The host verifies the detached Ed25519 signature on the exact metadata bytes
with `/usr/bin/openssl` before downloading the image. A partial download is
identified by its signed SHA-256. The starter rechecks the signature, version,
platform, size, hash and local installation receipt before activation. It
keeps one previous AppImage and uses the desktop transaction journal for
interrupted replacements. Rollback affects the application image only.
Configuration, saves, imported content and external libraries remain separate.

| Location relative to the indicated XDG root | Purpose |
| --- | --- |
| `$XDG_CONFIG_HOME/embercade/update-preferences.json` | Saved schedule |
| `$XDG_STATE_HOME/embercade/update-status.json` | Last check, cached offer and download state |
| `$XDG_STATE_HOME/embercade/update-plan.json` | Pending action tied to one installed revision |
| `$XDG_STATE_HOME/embercade/desktop-integration.json` | Installation receipt with file hashes |
| `$XDG_DATA_HOME/embercade/application/` | Starter, public key, current, previous and staged AppImages |

If verification fails, keep the current version. Check the release assets,
available space and permissions before retrying. For a damaged installation
or a key change, use a separately verified official download and the wizard.
Retain user-modified files for review. The starter refuses to overwrite an
unrecognized image.

## Preparing a signed GitHub release

For maintainers only. Use a protected, persistent Ed25519 signing key outside
the checkout. Only its public PEM belongs in the AppImage. No production key
ships in this source tree. Establish the initial trusted installation through
a separately verified download. A change of trust key or starter protocol
requires a planned manual migration.

1. Set the release version in `src/embercade/version.py`. Use a clean,
   reviewed source revision and matching [production Stage and build inputs](APPIMAGE.md#local-public-preparation).
   Keep the output directory separate from earlier releases. For 1.0.19 the
   local preparation commands are

```sh
pub=/path/to/embercade-update-key.pem
image=dist/Embercade-1.0.19-x86_64.AppImage
./scripts/appimage-build --public-candidate --update-public-key "$pub"
./scripts/update-release "$image" --public-key "$pub"
```

2. The helper checks the build report, image and embedded public key. It
   creates `dist/BUILD_INFO.json` once. To include existing source-kit and
   notice fields, supply `--base /path/to/release-fields.json` on this first
   invocation. Conflicting fields are rejected. The metadata limit is 64 KiB
   and the image limit is 2 GiB.
3. Review the final metadata, source commit, build manifest and image digest
   before signing. On the signing machine, in the directory containing the
   exact final metadata file, produce a detached 64-byte signature.

```sh
openssl pkeyutl -sign -inkey /protected/embercade-signing-key.pem -rawin \
  -in BUILD_INFO.json -out BUILD_INFO.json.sig
```

4. Return only the signature to the release directory. Verify the signed
   metadata against the local build and public key.

```sh
./scripts/update-release "$image" --public-key "$pub" --verify
```

5. Prepare a stable release tagged `v1.0.19` for this example. Attach exactly
   one `Embercade-1.0.19-x86_64.AppImage`, `BUILD_INFO.json` and
   `BUILD_INFO.json.sig` using these exact names. Also supply the matching
   `embercade-update-key.pem` for first-time verification. Include the usual
   build manifest, checksums, [sources and notices](SOURCE_ACCESS.md). Put
   the user-facing changes in the release body. Keep it a draft until all
   files are present and checked. Both scripts operate locally. Publication
   remains a separate release decision.
6. For every subsequent release use its own matching, strictly higher
   `X.Y.Z` version in the source, tag and asset names. Smoke-test migration
   from the preceding managed build and recovery with a disposable profile.
