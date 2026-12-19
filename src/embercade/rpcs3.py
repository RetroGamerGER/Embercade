"""Prepare an isolated RPCS3 firmware tree from an existing read-only profile."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
import fcntl
import json
import os
import re
import shutil
import subprocess
import tempfile

from embercade.paths import EmbercadePaths


class Rpcs3RuntimeError(RuntimeError):
    """The isolated RPCS3 runtime cannot be prepared safely."""


@dataclass(frozen=True, slots=True)
class Rpcs3Runtime:
    config_dir: Path
    firmware_source: Path
    firmware_version: str
    icons_dir: Path | None

    def as_environment(self) -> dict[str, str]:
        environment = {
            "EMBERCADE_RPCS3_FIRMWARE_SOURCE": str(self.firmware_source),
        }
        if self.icons_dir is not None:
            environment["EMBERCADE_RPCS3_ICONS"] = str(self.icons_dir)
        return environment


def _configured_path(
    config: Mapping[str, Any], key: str, environment: Mapping[str, str], env_key: str
) -> Path | None:
    section = config.get("rpcs3", {})
    if not isinstance(section, Mapping):
        raise Rpcs3RuntimeError("[rpcs3] must be a TOML table")
    value = section.get(key, environment.get(env_key))
    if value is None:
        return None
    if not isinstance(value, (str, os.PathLike)):
        raise Rpcs3RuntimeError(f"[rpcs3].{key} must be a path string")
    return Path(value).expanduser().absolute()


FIRMWARE_COMPONENTS = ("dev_flash", "dev_flash2", "dev_flash3")


def firmware_version(root: Path) -> str | None:
    """Only a complete firmware tree can be installed or imported."""
    for name in FIRMWARE_COMPONENTS:
        component = root / name
        if component.is_symlink() or not component.is_dir() or not os.access(component, os.R_OK | os.X_OK):
            return None
    version_file = root / "dev_flash" / "vsh" / "etc" / "version.txt"
    if not version_file.is_file() or any(
        p.is_symlink() for p in (version_file, version_file.parent, version_file.parent.parent)
    ):
        return None
    try:
        for line in version_file.read_text(encoding="utf-8").splitlines():
            if match := re.match(r"^release:([^:]+):", line):
                return match.group(1)
    except (OSError, UnicodeError):
        return None
    return None


def firmware_conflict(root: Path) -> str | None:
    """Identify remnants without deleting an existing profile or reusing its files."""
    if any(p.is_symlink() for p in (root, *root.parents)):
        return "rpcs3"
    if firmware_version(root):
        return None
    names = (*FIRMWARE_COMPONENTS, *(f".{name}.embercade-new" for name in FIRMWARE_COMPONENTS),
             "embercade-firmware.json")
    return next((name for name in names if os.path.lexists(root / name)), None)


@dataclass(frozen=True, slots=True)
class Rpcs3FirmwareStatus:
    installed: bool
    version: str | None
    detail: str


def inspect_rpcs3_firmware(
    paths: EmbercadePaths,
    config: Mapping[str, Any],
    environment: Mapping[str, str],
) -> Rpcs3FirmwareStatus:
    isolated = paths.emulator_configs / "rpcs3"
    if conflict := firmware_conflict(isolated):
        return Rpcs3FirmwareStatus(False, None, f"Incomplete isolated RPCS3 profile: {conflict}")
    if version := firmware_version(isolated):
        return Rpcs3FirmwareStatus(True, version, f"installed in {isolated}")
    source = _firmware_source(paths, config, environment)
    if source is not None and (version := firmware_version(source)):
        return Rpcs3FirmwareStatus(
            True, version, f"installed host profile ready to import from {source}"
        )
    return Rpcs3FirmwareStatus(
        False,
        None,
        "not installed (a PS3UPDAT.PUP file alone is not installed firmware)",
    )


def _firmware_source(paths: EmbercadePaths, config: Mapping[str, Any],
                     environment: Mapping[str, str]) -> Path | None:
    isolated = paths.emulator_configs / "rpcs3"
    # The launcher exposes a configured external profile at this read-only
    # mount point only until the isolated copy is installed.
    if environment.get("EMBERCADE_PREFIX") == "/app":
        if environment.get("EMBERCADE_RPCS3_FIRMWARE_SOURCE") == "/host-rpcs3-profile":
            return Path("/host-rpcs3-profile")
        if firmware_version(isolated) is not None:
            return isolated
    source = _configured_path(config, "firmware_source", environment, "EMBERCADE_RPCS3_FIRMWARE_SOURCE")
    if source is not None:
        return source
    if firmware_version(isolated) is not None:
        return isolated
    home = Path(environment.get("HOME", str(Path.home()))).expanduser().absolute()
    candidate = Path(environment.get("XDG_CONFIG_HOME", home / ".config")) / "rpcs3"
    return candidate if firmware_version(candidate) is not None else None


def existing_firmware_package(bios_root: Path) -> Path | None:
    """Find only the conventional user-supplied PUP in the selected BIOS root."""
    for candidate in (bios_root / "PS3UPDAT.PUP", bios_root / "ps3" / "PS3UPDAT.PUP"):
        if candidate.is_file() and not candidate.is_symlink() and os.access(candidate, os.R_OK):
            return candidate
    return None


def open_firmware_installer(
    executable: Path,
    paths: EmbercadePaths,
    config: Mapping[str, Any],
    environment: Mapping[str, str],
    *,
    runner=subprocess.run,
    pup: Path | None = None,
) -> Rpcs3FirmwareStatus:
    """Open RPCS3's UI with only Embercade-owned writable XDG locations."""
    private_home = paths.data / "rpcs3-first-run-home"
    for directory in (paths.emulator_configs, paths.data, paths.cache, paths.state, private_home):
        directory.mkdir(parents=True, exist_ok=True)
    isolated_env = dict(environment)
    isolated_env.update({
        "HOME": str(private_home),
        "XDG_CONFIG_HOME": str(paths.emulator_configs),
        "XDG_DATA_HOME": str(paths.data),
        "XDG_CACHE_HOME": str(paths.cache),
        "XDG_STATE_HOME": str(paths.state),
    })
    command = [str(executable)]
    if pup is not None:
        command.extend(('--installfw', str(pup)))
    result = runner(command, check=False, env=isolated_env)
    if result.returncode:
        raise Rpcs3RuntimeError('RPCS3 firmware installer failed or was cancelled')
    return inspect_rpcs3_firmware(paths, config, environment)


def rpcs3_writable_directories(paths: EmbercadePaths) -> tuple[Path, ...]:
    config_dir = paths.emulator_configs / "rpcs3"
    return (
        config_dir,
        config_dir / "GuiConfigs",
        config_dir / "input_configs" / "global",
        paths.saves / "ps3" / "rpcs3" / "dev_hdd0",
        paths.cache / "ps3",
        paths.logs / "rpcs3",
    )


def resolve_rpcs3_runtime(
    paths: EmbercadePaths,
    config: Mapping[str, Any],
    environment: Mapping[str, str],
    *,
    require_isolated_firmware: bool = True,
) -> Rpcs3Runtime:
    config_dir = paths.emulator_configs / "rpcs3"
    source = _firmware_source(paths, config, environment)
    if source is None or not source.is_dir() or not os.access(source, os.R_OK):
        raise Rpcs3RuntimeError(
            "RPCS3 firmware source is unavailable; configure [rpcs3].firmware_source "
            "or EMBERCADE_RPCS3_FIRMWARE_SOURCE"
        )
    source_version = firmware_version(source)
    if source_version is None:
        raise Rpcs3RuntimeError(f"No installed RPCS3 firmware found in: {source}")

    if require_isolated_firmware:
        isolated_version = firmware_version(config_dir)
        if isolated_version != source_version:
            raise Rpcs3RuntimeError(
                "Isolated RPCS3 firmware is missing or does not match the configured source"
            )

    icons = _configured_path(config, "icons", environment, "EMBERCADE_RPCS3_ICONS_SOURCE")
    if icons is None:
        default_icons = Path("/usr/share/rpcs3/Icons")
        icons = default_icons if default_icons.is_dir() else None
    elif not icons.is_dir() or not os.access(icons, os.R_OK):
        raise Rpcs3RuntimeError(f"RPCS3 icon resource directory is not readable: {icons}")

    return Rpcs3Runtime(config_dir, source, source_version, icons)


def _reject_firmware_links(directory: str, names: list[str]) -> list[str]:
    if any((Path(directory) / name).is_symlink() for name in names):
        raise Rpcs3RuntimeError("Cannot import linked firmware files")
    return []


def activate_firmware(source: Path, target: Path, version: str, *, record_source: bool) -> None:
    """Copy under ps3.lock, publishing the version marker last.

    Both installers stage beside the target, so activation can use rename even
    when the source is on another disk. Never remove a pre-existing component.
    """
    if firmware_conflict(target) or firmware_version(target):
        raise Rpcs3RuntimeError("Existing isolated firmware requires inspection; nothing overwritten")
    if firmware_version(source) != version:
        raise Rpcs3RuntimeError("Incomplete or changed RPCS3 firmware source")
    for name in FIRMWARE_COMPONENTS:
        if target.resolve().is_relative_to((source / name).resolve()):
            raise Rpcs3RuntimeError("RPCS3 firmware target overlaps its source")
    with tempfile.TemporaryDirectory(prefix=".firmware-", dir=target) as staging:
        staged = Path(staging)
        for name in FIRMWARE_COMPONENTS:
            shutil.copytree(source / name, staged / name, ignore=_reject_firmware_links)
        if firmware_version(staged) != version:
            raise Rpcs3RuntimeError("Incomplete staged RPCS3 firmware")
        names = ["dev_flash2", "dev_flash3"]
        if record_source:
            marker = "embercade-firmware.json"
            (staged / marker).write_text(
                json.dumps({"source": str(source), "version": version, "components": FIRMWARE_COMPONENTS},
                           indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            names.append(marker)
        names.append("dev_flash")
        activated = []
        try:
            for name in names:
                destination = target / name
                if os.path.lexists(destination):
                    raise Rpcs3RuntimeError("Firmware target changed during installation")
                item = staged / name
                identity = item.stat()
                item.rename(destination)
                activated.append((destination, identity))
        except BaseException:
            for destination, identity in reversed(activated):
                if os.path.samestat(destination.lstat(), identity):
                    destination.rename(staged / destination.name)
            raise


def prepare_rpcs3_firmware(
    paths: EmbercadePaths,
    config: Mapping[str, Any],
    environment: Mapping[str, str],
) -> Rpcs3Runtime:
    paths.validate_application_boundary(environment)
    runtime = resolve_rpcs3_runtime(paths, config, environment, require_isolated_firmware=False)
    directory = runtime.config_dir
    if conflict := firmware_conflict(directory):
        raise Rpcs3RuntimeError(f"Incomplete isolated RPCS3 profile: {conflict}; nothing overwritten")
    current_version = firmware_version(directory)
    if current_version is not None:
        if current_version != runtime.firmware_version:
            raise Rpcs3RuntimeError(
                f"Isolated RPCS3 firmware {current_version} differs from source "
                f"{runtime.firmware_version}; refusing to overwrite it"
            )
        return runtime

    lock_dir = paths.state / "installer"
    if any(p.is_symlink() for p in (lock_dir, *lock_dir.parents)):
        raise Rpcs3RuntimeError("Unsafe firmware lock directory")
    lock_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = os.open(lock_dir / "ps3.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Rpcs3RuntimeError("RPCS3 firmware installation in progress") from exc
        activate_firmware(runtime.firmware_source, directory, runtime.firmware_version, record_source=True)
    finally:
        os.close(lock)
    return resolve_rpcs3_runtime(paths, config, environment)
