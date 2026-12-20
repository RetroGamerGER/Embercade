"""Open native emulator preferences in the profile used by Embercade's game launcher."""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import ExitStack, contextmanager
from pathlib import Path
import fcntl
import json
import os
import subprocess
from tempfile import TemporaryDirectory
from typing import Any

from embercade.executables import ExecutableResolutionError, ExecutableResolver, ProviderType
from embercade.imports import ImportError as ProviderError, inspect_provider
from embercade.launcher import SUPPORTED_LAUNCH_SYSTEMS, emulator_environment, system_provider
from embercade.paths import EmbercadePaths
from embercade.runtime import ProjectRuntime, executable_config, emulator_provider_config
from embercade.setup_flow import write_config_atomic
from embercade.xemu import isolated_xemu_files
from embercade.xenia import XENIA_DIRS


PROVIDERS = {
    "retroarch": "RetroArch",
    "dolphin": "Dolphin",
    "pcsx2": "PCSX2",
    "rpcs3": "RPCS3",
    "shadps4": "shadPS4",
    "xemu": "xemu",
    "xenia-edge": "Xenia Edge",
    "xenia-canary": "Xenia Canary",
}


class SettingsUnavailable(RuntimeError):
    """The configured emulator does not have a usable settings application."""


class ProfileBusy(RuntimeError):
    """A settings editor or game already owns this profile."""


def _resolver(config: Mapping[str, Any], environment: Mapping[str, str]) -> ExecutableResolver:
    return ExecutableResolver(
        executable_config(config), providers=emulator_provider_config(config), environment=environment
    )


def available_emulators(
    config: Mapping[str, Any], environment: Mapping[str, str]
) -> Iterator[tuple[str, str, str]]:
    resolver = _resolver(config, environment)
    for provider, label in PROVIDERS.items():
        try:
            resolver.resolve(provider)
        except ExecutableResolutionError:
            continue
        systems = sorted(s for s in SUPPORTED_LAUNCH_SYSTEMS if system_provider(s) == provider)
        if provider in XENIA_DIRS:
            systems = ["xbox360"]
        yield provider, label, ",".join(systems)


def _xemu_settings_arguments(paths: EmbercadePaths) -> tuple[str, ...]:
    profile = paths.emulator_configs / "xemu" / "xemu.toml"
    profile.parent.mkdir(mode=0o700, exist_ok=True)
    files = isolated_xemu_files(paths)
    if not profile.exists() and all(path.is_file() for path in (files.bootrom, files.flashrom, files.hdd)):
        # The installer can have prepared the firmware and disk before the
        # first game has run its generator. Use the same isolated copies.
        fields = {"bootrom_path": files.bootrom, "flashrom_path": files.flashrom,
                  "hdd_path": files.hdd, "eeprom_path": files.eeprom}
        text = "[sys.files]\n" + "".join(
            f"{name} = {json.dumps(str(path), ensure_ascii=False)}\n" for name, path in fields.items()
        )
        write_config_atomic(profile, text, expected=None)
    # A previous game can leave its disc selected in the profile.
    # Open an empty drive and pause the guest while editing.
    return ("-config_path", str(profile), "-dvd_path", "", "-S")


def session_key(provider: str) -> str:
    """Keep the original Edge lock for every writer of shared Xbox 360 data."""
    return "xenia-edge" if provider in XENIA_DIRS else provider


@contextmanager
def profile_session(paths: EmbercadePaths, provider: str, *, editing: bool):
    """Editing and Xbox 360 always require exclusive ownership across frontends."""
    if provider not in PROVIDERS:
        raise SettingsUnavailable(f"No settings application for {provider}")
    directory = paths.state / "emulator-sessions" / session_key(provider)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            exclusive = editing or provider in XENIA_DIRS
            fcntl.flock(descriptor, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ProfileBusy(f"Close the running game or settings window for {PROVIDERS[provider]}") from None
        yield
    finally:
        os.close(descriptor)


def open_settings(
    provider: str,
    paths: EmbercadePaths,
    config: Mapping[str, Any],
    environment: Mapping[str, str],
    runtime: ProjectRuntime,
) -> int:
    if provider not in PROVIDERS:
        raise SettingsUnavailable(f"No settings application for {provider}")
    try:
        binary = _resolver(config, environment).resolve(provider)
        if provider == "shadps4" or (provider in XENIA_DIRS and binary.provider_type is ProviderType.APPIMAGE):
            inspect_provider(binary.path, provider=provider, require_executable=True)
    except (ExecutableResolutionError, ProviderError) as error:
        raise SettingsUnavailable(str(error)) from error

    # This action can also be called by the desktop CLI, outside the frontend's
    # read-only collection mounts. Refuse an overlapping configured collection.
    for item in paths.validate_collection_roots(extra_writable=(paths.emulator_configs, paths.logs)):
        if item.configured and item.status.startswith("OVERLAPS WRITABLE"):
            raise ValueError(f"{item.label}: {item.status}")
    home = paths.data / "system"
    workdir = paths.emulator_configs / XENIA_DIRS.get(provider, "")
    env = emulator_environment(paths, environment)
    env["HOME"] = str(home)
    env["XDG_CONFIG_HOME"] = str(paths.emulator_configs)
    # The host emulator must load its own Qt/SDL libraries, independent of ES.
    for name in ("LD_LIBRARY_PATH", "APPDIR", "APPIMAGE", "ARGV0", "OWD"):
        env.pop(name, None)
    if provider in {"dolphin", "xemu"}:
        env["XDG_DATA_HOME"] = str(paths.saves)
    if provider == "rpcs3":
        env.update(XDG_STATE_HOME=str(paths.logs), ENABLE_GAMESCOPE_WSI="0")
    if provider == "shadps4" or provider in XENIA_DIRS:
        env.update(SDL_JOYSTICK_HIDAPI="0", XDG_DATA_HOME=str(paths.emulator_configs))
        env["XDG_CONFIG_HOME"] = str(paths.config)

    with profile_session(paths, provider, editing=True), ExitStack() as session:
        if provider in XENIA_DIRS:
            from embercade.backups import prepare_xenia_session
            prepare_xenia_session(paths, provider, environment)
        for directory in (home, workdir, paths.saves, paths.logs, paths.runtime, paths.cache):
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        args: tuple[str, ...] = ()
        if provider == "shadps4":
            (workdir / "shadPS4/input_config").mkdir(mode=0o700, parents=True, exist_ok=True)
            args = ("-b",)
        elif provider in XENIA_DIRS:
            args = (
                f"--log_file={paths.logs / (provider + '.log')}",
                f"--storage_root={workdir}",
                f"--content_root={paths.saves / 'xbox360'}",
                f"--cache_root={paths.cache / provider}",
            )
        elif provider == "xemu":
            env["LC_NUMERIC"] = "C"
            args = _xemu_settings_arguments(paths)
        elif provider in {"pcsx2", "rpcs3", "retroarch"}:
            from embercade.native_inputs import settings_changes
            args = session.enter_context(settings_changes(provider, paths, runtime))

        if provider in {"dolphin", "xemu", "xenia-edge"}:
            from embercade.native_provider_settings import settings_changes
            session.enter_context(settings_changes(provider, paths))

        executable = binary.path
        if binary.provider_type is ProviderType.APPIMAGE:
            tmp_root = paths.runtime / "appimage-tmp"
            tmp_root.mkdir(mode=0o700, exist_ok=True)
            temporary = session.enter_context(TemporaryDirectory(prefix=f"{provider}-settings-", dir=tmp_root))
            env["TMPDIR"] = temporary
            runner = environment.get("EMBERCADE_HOST_PROVIDER_RUNNER")
            if runner and (provider == "shadps4" or provider in XENIA_DIRS):
                executable = Path(runner)
                if not executable.is_absolute() or not executable.is_file() or not os.access(executable, os.X_OK):
                    raise SettingsUnavailable("The Embercade AppImage provider runner is unavailable")
                env.update(
                    EMBERCADE_EXTERNAL_PROVIDER_ID=provider,
                    EMBERCADE_EXTERNAL_PROVIDER_EXECUTABLE=str(binary.path),
                    EMBERCADE_EXTERNAL_PROVIDER_UNIT=f"embercade-{provider}-settings-{os.getpid()}",
                    EMBERCADE_EXTERNAL_PROVIDER_HOME=str(home),
                    EMBERCADE_EXTERNAL_PROVIDER_TMPDIR=temporary,
                )
        subprocess.run([str(executable), *args], cwd=workdir, env=env, check=True)
    return 0
