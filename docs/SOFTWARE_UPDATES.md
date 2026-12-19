# Embercade software updates

The 1.0.3 release adds a setup step and **Embercade Settings → Software Updates**.
The menu shows the installed package version, last check, available version,
download size and release notes. The product label remains EMBERCADE 1.0.

## Verifying the first download

Use a trusted copy of the following SHA-256 fingerprint for the stable Ed25519
public key (exact PEM file). Keep this fingerprint independently of the files
being checked. It identifies the public key embedded in the official 1.0.4
AppImage.

```text
44dad14edfa3bf5a282ebe8759daf0c8469f4e29a23029d981677fcef5636637
```

Download the AppImage, `embercade-update-key.pem`, `BUILD_INFO.json` and
`BUILD_INFO.json.sig` to an empty folder. Run these commands there and stop on
any failure. For 1.0.4 the final check reads the expected hash from the signed
metadata and compares it with the local AppImage.

```sh
(
  set -eu
  printf '%s  %s\n' 44dad14edfa3bf5a282ebe8759daf0c8469f4e29a23029d981677fcef5636637 embercade-update-key.pem | sha256sum --check
  openssl pkeyutl -verify -pubin -inkey embercade-update-key.pem -rawin -in BUILD_INFO.json -sigfile BUILD_INFO.json.sig
  python -I - <<'PY'
import hashlib, json, pathlib
info = json.loads(pathlib.Path("BUILD_INFO.json").read_bytes())
image = pathlib.Path("Embercade-1.0.4-x86_64.AppImage")
with image.open("rb") as stream:
    identity = dict(filename=image.name, size=image.stat().st_size,
                    sha256=hashlib.file_digest(stream, "sha256").hexdigest())
if info["channel"] != "stable" or info["version"] != "1.0.4" or info["image"] != identity:
    raise SystemExit("Incorrect release or image")
print("Verified", image)
PY
)
```

## Switching an existing installation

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
   Keep the output directory separate from earlier releases. For 1.0.4 the
   local preparation commands are

```sh
pub=/path/to/embercade-update-key.pem
image=dist/Embercade-1.0.4-x86_64.AppImage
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

5. Prepare a stable release tagged `v1.0.4` for this example. Attach exactly
   one `Embercade-1.0.4-x86_64.AppImage`, `BUILD_INFO.json` and
   `BUILD_INFO.json.sig` using these exact names. Also supply the matching
   `embercade-update-key.pem` for first-time verification. Include the usual
   build manifest, checksums, [sources and notices](SOURCE_ACCESS.md). Put
   the user-facing changes in the release body. Keep it a draft until all
   files are present and checked. Both scripts operate locally. Publication
   remains a separate release decision.
6. For every subsequent release use its own matching, strictly higher
   `X.Y.Z` version in the source, tag and asset names. Smoke-test migration
   from the preceding managed build and recovery with a disposable profile.
