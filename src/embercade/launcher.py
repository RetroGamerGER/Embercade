"""Minimal synchronous desktop bridge to the pinned Batocera launcher."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Event
from typing import Any, Mapping
import json
import os
import signal
import shutil
import subprocess
import tempfile

from embercade.azahar import AzaharConfigError, sync_azahar_system_language
from embercade.batocera_config import BatoceraConfigError, BatoceraSystemChoice, resolve_system_choice
from embercade.bios_inventory import inspect_opera_bios
from embercade.controller import ControllerDevice
from embercade.controller_exit import ControllerExitError, controller_exit_bridge, forwarded_chord
from embercade.exit_hotkey import EXIT_HOTKEYS, launch_hotkeys, resolve_exit_hotkey
from embercade.cores import CORE_SUFFIX, CoreResolutionError, LibretroCoreResolver, game_core_ids
from embercade.display import DisplayResolutionError, current_resolution
from embercade.executables import ExecutableResolutionError, ExecutableResolver, ProviderType
from embercade.paths import EmbercadePaths
from embercade.ppsspp import PpssppAssetsError, resolve_ppsspp_assets
from embercade.provider_runner import service_control_environment
from embercade.pcsx2 import pcsx2_writable_directories, resolve_pcsx2_runtime
from embercade.rpcs3 import resolve_rpcs3_runtime, rpcs3_writable_directories
from embercade.resources import BatoceraResources, ResourceError
from embercade.runtime import ProjectRuntime, emulator_provider_config, executable_config
from embercade.xemu import isolated_xemu_files
from embercade.xenia import XENIA_DIRS
from embercade.standalone_decoration import standalone_decoration
from embercade.imports import ImportError as ManagedImportError, inspect_provider


class LaunchError(RuntimeError):
    """A launch prerequisite is missing or unsafe."""

    def __init__(self, message: str, *, reason: str = "config", provider: str | None = None):
        super().__init__(message)
        self.reason = reason
        self.provider = provider


SIMPLE_LIBRETRO_SYSTEMS = frozenset(
    {
        "3do",
        "3ds",
        "amiga1200",
        "amigacd32",
        "atari2600",
        "atari5200",
        "atari7800",
        "c64",
        "dreamcast",
        "dos",
        "gamegear",
        "gb",
        "gba",
        "gbc",
        "jaguar",
        "mastersystem",
        "mame",
        "megacd",
        "megadrive",
        "mrboom",
        "neogeo",
        "neogeocd",
        "nes",
        "n64",
        "nds",
        "ngpc",
        "pcengine",
        "pcenginecd",
        "prboom",
        "psp",
        "psx",
        "saturn",
        "sega32x",
        "snes",
        "wiiu",
        # Reviewed classical systems using the same pinned Libretro generator.
        # This is a capability boundary, not a replacement emulator/core table.
        "amiga500", "amigacdtv", "amstradcpc",
        "atari800", "atarist", "atomiswave", "bk", "cassettevision",
        "channelf", "colecovision", "dice", "fbneo", "fds", "gameandwatch", "gx4000",
        "intellivision", "lynx", "msx1", "msx2", "msx2+",
        "msxturbor", "multivision", "naomi", "naomi2", "ngp", "odyssey2",
        "pc88", "pc98", "pcfx", "pico", "pokemini", "satellaview", "scv",
        "sg1000", "sgb", "sufami", "supergrafx", "supervision",
        "systemsp", "thomson", "tvc", "uzebox", "vectrex",
        "videopacplus", "virtualboy", "wswan", "wswanc", "x1",
        "zx81", "zxspectrum",
    }
)
_STANDALONE_PROVIDERS = {
    "gamecube": "dolphin", "wii": "dolphin", "ps2": "pcsx2", "ps3": "rpcs3",
    "ps4": "shadps4", "xbox": "xemu", "xbox360": "xenia-edge",
}
STANDALONE_LAUNCH_SYSTEMS = frozenset(_STANDALONE_PROVIDERS)
_BRIDGED_SYSTEMS = {"xbox", "xbox360", "ps3", "ps4"}
SUPPORTED_LAUNCH_SYSTEMS = SIMPLE_LIBRETRO_SYSTEMS | STANDALONE_LAUNCH_SYSTEMS


def system_provider(system: str) -> str:
    if system in SIMPLE_LIBRETRO_SYSTEMS:
        return "retroarch"
    try:
        return _STANDALONE_PROVIDERS[system]
    except KeyError:
        raise LaunchError(f"Embercade has no implemented launch path for system '{system}'") from None


@dataclass(frozen=True, slots=True)
class LaunchPlan:
    command: tuple[str, ...]
    environment: Mapping[str, str]
    executable: Path
    core: Path | None
    rom: Path
    controller: ControllerDevice | None = None
    controllers: tuple[ControllerDevice, ...] = ()
    system: str = "nes"
    dry_run: bool = False
    emulator: str | None = None
    core_name: str | None = None
    provider_type: ProviderType | None = None
    working_directory: Path | None = None
    controller_hotkeys: Mapping[str, str] | None = None
    core_trial: tuple[EmbercadePaths, str] | None = None
    once_core: bool = False

    @property
    def retroarch(self) -> Path:
        """Compatibility name retained for the original NES-only callers."""
        return self.executable


def _configured_path(config: Mapping[str, Any], key: str, default: Path) -> Path:
    section = config.get("libretro", {})
    if not isinstance(section, Mapping):
        raise LaunchError("[libretro] must be a TOML table")
    value = section.get(key, default)
    if not isinstance(value, (str, os.PathLike)):
        raise LaunchError(f"[libretro].{key} must be a path string")
    return Path(value).expanduser().absolute()


def _prepare_ppsspp_system_directory(
    paths: EmbercadePaths,
    config: Mapping[str, Any],
    environment: Mapping[str, str],
) -> Path:
    """Expose user-provided PPSSPP assets below an isolated system directory."""
    try:
        source = resolve_ppsspp_assets(paths, config, environment)
    except PpssppAssetsError as error:
        raise LaunchError(str(error), reason="firmware") from error

    system_directory = paths.isolated_bios / "psp"
    system_directory.mkdir(parents=True, exist_ok=True)
    target = system_directory / "PPSSPP"
    if target.is_symlink():
        if target.resolve(strict=False) != source.resolve(strict=False):
            target.unlink()
            target.symlink_to(source, target_is_directory=True)
    elif target.exists():
        raise LaunchError(f"Refusing non-symlink PPSSPP asset target: {target}")
    else:
        target.symlink_to(source, target_is_directory=True)
    return system_directory


def _required_directories(paths: EmbercadePaths) -> tuple[Path, ...]:
    return (
        paths.config,
        paths.data,
        paths.cache,
        paths.state,
        paths.runtime,
        paths.runtime / "appimage-tmp",
        paths.emulator_configs,
        paths.emulationstation_config,
        paths.isolated_bios,
        paths.data / "system",
        paths.isolated_bios / "xemu",
        paths.saves / "gamecube",
        paths.saves / "wii",
        paths.saves / "xbox",
        paths.saves / "xbox360",
        *(paths.emulator_configs / directory for directory in XENIA_DIRS.values()),
        paths.emulator_configs / "shadPS4",
        paths.saves / "shadps4",
        paths.data / "shadps4-addons",
        paths.screenshots,
        paths.recordings,
        paths.overlays,
        paths.cheats / "cht",
        paths.cheats / "saves",
        paths.extractions,
        paths.logs,
        paths.shaders,
    ) + tuple(
        paths.saves / system for system in sorted(SIMPLE_LIBRETRO_SYSTEMS)
    ) + pcsx2_writable_directories(paths) + rpcs3_writable_directories(paths)


def prepare_launch_layout(paths: EmbercadePaths, project_root: Path) -> None:
    """Create only Embercade-owned launch directories and a first-run config."""
    for directory in _required_directories(paths):
        directory.mkdir(parents=True, exist_ok=True)

    retroarch_config = paths.emulator_configs / "retroarch"
    # Seed the tested SDL2 profile only when absent. Never replace user mappings.
    profile = project_root / "resources/retroarch/autoconfig/sdl2/Embercade GameSir G7 Pro.cfg"
    if profile.is_file():
        target = retroarch_config / "inputs/sdl2" / profile.name
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with target.open("xb") as output:
                output.write(profile.read_bytes())
        except FileExistsError:
            pass
    (retroarch_config / "cores").mkdir(parents=True, exist_ok=True)
    (retroarch_config / "retroarchcustom.cfg").touch(exist_ok=True)
    (retroarch_config / "cores" / "retroarch-core-options.cfg").touch(exist_ok=True)

    if not paths.batocera_conf.exists():
        source = project_root / "resources" / "defaults" / "batocera.conf"
        shutil.copyfile(source, paths.batocera_conf)

    es_settings = paths.emulationstation_config / "es_settings.cfg"
    if not es_settings.exists():
        source = project_root / "resources" / "defaults" / "es_settings.cfg"
        shutil.copyfile(source, es_settings)


def emulator_environment(paths: EmbercadePaths, source_env: Mapping[str, str]) -> dict[str, str]:
    """Keep desktop sockets reachable when switching to the emulator XDG roots."""
    launch_env = dict(source_env)
    launch_env.pop("EMBERCADE_DISC_PLAYLIST", None)
    launch_env.pop("PYTHONPATH", None)
    host_runtime_dir = launch_env.get("XDG_RUNTIME_DIR")
    if host_runtime_dir and Path(host_runtime_dir).is_absolute():
        launch_env.setdefault("EMBERCADE_HOST_SESSION_RUNTIME_ROOT", host_runtime_dir)
    if wayland_display := launch_env.get("WAYLAND_DISPLAY"):
        wayland_socket = Path(wayland_display)
        if not wayland_socket.is_absolute():
            if not host_runtime_dir:
                raise LaunchError("WAYLAND_DISPLAY requires the host XDG_RUNTIME_DIR")
            wayland_socket = Path(host_runtime_dir) / wayland_socket
        if not wayland_socket.is_socket():
            raise LaunchError(f"Desktop Wayland socket is unavailable: {wayland_socket}")
        launch_env["WAYLAND_DISPLAY"] = str(wayland_socket)
    if not launch_env.get("PULSE_SERVER") and host_runtime_dir:
        pulse_socket = Path(host_runtime_dir) / "pulse" / "native"
        if not pulse_socket.is_socket():
            raise LaunchError(f"Desktop PulseAudio compatibility socket is unavailable: {pulse_socket}")
        launch_env["PULSE_SERVER"] = f"unix:{pulse_socket}"
    launch_env.update(
        {
            "PYTHONNOUSERSITE": "1",
            "XDG_CONFIG_HOME": str(paths.config),
            "XDG_DATA_HOME": str(paths.data),
            "XDG_CACHE_HOME": str(paths.cache),
            "XDG_STATE_HOME": str(paths.state),
            "XDG_RUNTIME_DIR": str(paths.runtime),
            "EMBERCADE_DESKTOP": "1",
            "SDL_JOYSTICK_HIDAPI_WII": "0",
        }
    )
    return launch_env


def validate_game_file(system: str, rom: Path) -> None:
    """Check only the selected game's launch file, without preparing a profile."""
    rom = rom.expanduser().absolute()
    if system == "ps3":
        eboot = rom / "PS3_GAME" / "USRDIR" / "EBOOT.BIN"
        if not rom.is_dir() or not os.access(rom, os.R_OK) or not eboot.is_file() or not os.access(eboot, os.R_OK):
            raise LaunchError(f"PS3 game directory is missing a readable EBOOT.BIN: {rom}", reason="game")
    elif system == "ps4":
        eboot = rom / "eboot.bin" if rom.is_dir() else rom
        valid_layout = (rom.suffix == ".ps4" and rom.is_dir()) or (rom.suffix == ".zar" and rom.is_file())
        if not valid_layout or not eboot.is_file() or not os.access(eboot, os.R_OK):
            raise LaunchError(f"PS4 content needs a readable eboot.bin directory or ZAR archive: {rom}", reason="game")
    elif not rom.is_file() or not os.access(rom, os.R_OK):
        raise LaunchError(f"ROM is not a readable file: {rom}", reason="game")


def create_launch_plan(
    *,
    system: str,
    rom: Path,
    paths: EmbercadePaths,
    runtime: ProjectRuntime,
    config: Mapping[str, Any],
    environment: Mapping[str, str] | None = None,
    dry_run: bool = False,
    controller: ControllerDevice | None = None,
    controllers: tuple[ControllerDevice, ...] | None = None,
    batocera_choice: BatoceraSystemChoice | None = None,
    once_core: str | None = None,
) -> LaunchPlan:
    if controllers is not None and controller is not None:
        raise LaunchError("Pass either controller or controllers, not both", reason="controller")
    active_controllers = (controller,) if controllers is None and controller is not None else (controllers or ())
    if len(active_controllers) > 8:
        raise LaunchError("Batocera supports at most eight controller player slots", reason="controller")
    controller = active_controllers[0] if active_controllers else None
    if system not in SUPPORTED_LAUNCH_SYSTEMS:
        raise LaunchError(f"Embercade has no implemented launch path for system '{system}'")
    if once_core is not None and system not in SIMPLE_LIBRETRO_SYSTEMS:
        raise LaunchError("One-time core selection requires a Libretro system", reason="core")

    rom = rom.expanduser().absolute()
    validate_game_file(system, rom)

    if not runtime.launcher.is_file() or not os.access(runtime.launcher, os.X_OK):
        raise LaunchError("Embercade runtime is not prepared; run scripts/runtime-prepare", reason="runtime")

    source_env = os.environ if environment is None else environment
    system_directory = (
        _prepare_ppsspp_system_directory(paths, config, source_env)
        if system == "psp"
        else paths.bios_root
    )
    try:
        display_resolution = current_resolution(source_env)
    except DisplayResolutionError as error:
        raise LaunchError(str(error), reason="runtime") from error
    resolver = ExecutableResolver(
        executable_config(config),
        providers=emulator_provider_config(config),
        environment=source_env,
    )
    executable_name = system_provider(system)
    if system == "xbox360" and (batocera_choice is not None or paths.batocera_conf.exists()):
        # Use the same pinned system/folder/game precedence as the generator.
        # The host must bind and validate the selected binary, never guess a
        # replacement when a configured provider is missing.
        try:
            choice = batocera_choice or resolve_system_choice(
                system=system, rom=rom, paths=paths, runtime=runtime, environment=source_env,
            )
        except BatoceraConfigError as error:
            raise LaunchError(str(error), reason="config") from error
        if choice.system != system or choice.emulator not in XENIA_DIRS:
            raise LaunchError("Choose Xenia Edge or Xenia Canary for Xbox 360", reason="config")
        executable_name = choice.emulator
    try:
        executable_resolution = resolver.resolve(executable_name)
        executable = executable_resolution.path
    except ExecutableResolutionError as error:
        raise LaunchError(str(error), reason="emulator", provider=executable_name) from error
    if system == "ps4" or (
        executable_name in XENIA_DIRS and executable_resolution.provider_type is ProviderType.APPIMAGE
        and not dry_run
    ):
        try:
            inspect_provider(executable, provider=executable_name, require_executable=True)
        except ManagedImportError as error:
            label = "shadPS4" if system == "ps4" else executable_name
            raise LaunchError(f"{label} AppImage: {error}", reason="emulator", provider=executable_name) from error
    host_provider_runner: Path | None = None
    if executable_resolution.provider_type is ProviderType.APPIMAGE:
        runner_text = source_env.get("EMBERCADE_HOST_PROVIDER_RUNNER")
        if runner_text:
            host_provider_runner = Path(runner_text)
            if (
                not host_provider_runner.is_absolute()
                or not host_provider_runner.is_file()
                or not os.access(host_provider_runner, os.R_OK | os.X_OK)
            ):
                raise LaunchError(
                    f"Configured host provider runner is unavailable: {host_provider_runner}"
                )
    core: Path | None = None
    core_name: str | None = None
    core_dir = Path("/usr/lib/libretro")
    trial_digest = ""
    libretro_share = _configured_path(config, "share", runtime.share / "libretro")
    effective_emulator = executable_name
    if system in SIMPLE_LIBRETRO_SYSTEMS:
        try:
            choice = batocera_choice or resolve_system_choice(
                system=system,
                rom=rom,
                paths=paths,
                runtime=runtime,
                environment=source_env,
            )
        except BatoceraConfigError as error:
            raise LaunchError(str(error)) from error
        if choice.system != system:
            raise LaunchError(
                f"Batocera configuration choice is for '{choice.system}', expected '{system}'"
            )
        if choice.emulator != "libretro":
            raise LaunchError(
                f"Batocera selected emulator '{choice.emulator}' for '{system}'; "
                "this generic path accepts only libretro"
            )
        effective_emulator = choice.emulator
        core_name = choice.core
        try:
            resolver = LibretroCoreResolver.from_host(config, source_env)
            if once_core is not None:
                # The menu may be stale. Recheck the packaged allowlist and the
                # resolved binary without modifying any Batocera preferences.
                from embercade import core_release, core_updates

                relative = Path("resources/emulationstation/es_systems.cfg")
                catalog = runtime.project_root / relative
                if runtime.installed_root is None and not catalog.is_file():
                    catalog = runtime.project_root / ".work/stage/share/embercade" / relative
                requested, trial_digest = core_updates.split_trial(once_core)
                if requested not in game_core_ids(catalog, system, rom):
                    raise CoreResolutionError("Core not supported for this game")
                core_name = requested
            elif system == "mame" and not choice.core_forced:
                from embercade.mame import select_core

                core_name = select_core(rom, core_name, resolver)
            resolved = resolver.resolve(core_name)
            core = resolved.path
            if trial_digest:
                if not core_updates.is_managed(paths, resolved.source, core):
                    raise CoreResolutionError("Core trial requires a managed copy")
                if dry_run:
                    versions = core_updates.installed_versions(paths, core.name.removesuffix(CORE_SUFFIX))
                    if trial_digest != versions.previous_sha256:
                        raise CoreResolutionError("Previous core is unavailable")
            elif once_core is not None:
                try:
                    with core.open("rb") as stream:
                        core_release.inspect(stream)
                except (OSError, core_release.CoreUpdateError) as error:
                    raise CoreResolutionError("Selected core is no longer usable") from error
        except (CoreResolutionError, ValueError) as error:
            raise LaunchError(str(error), reason="core") from error
        core_dir = core.parent
        if system == "3do" and core_name == "opera":
            firmware = inspect_opera_bios(paths.bios_root)
            if not firmware.available:
                raise LaunchError(f"3DO BIOS {firmware.status}: {firmware.detail}", reason="bios")
    xemu_files = isolated_xemu_files(paths) if system == "xbox" else None
    pcsx2_runtime = resolve_pcsx2_runtime(paths, config, source_env) if system == "ps2" else None
    rpcs3_runtime = resolve_rpcs3_runtime(paths, config, source_env) if system == "ps3" else None
    if xemu_files is not None:
        for label, path in (
            ("flash ROM", xemu_files.flashrom),
            ("MCPX ROM", xemu_files.bootrom),
            ("EEPROM", xemu_files.eeprom),
            ("HDD", xemu_files.hdd),
        ):
            if label == "EEPROM" and not path.exists() and not path.is_symlink():
                continue  # Xemu generates it at this isolated, configured path.
            if not path.is_file() or not os.access(path, os.R_OK):
                raise LaunchError(f"Isolated Xemu {label} is unavailable: {path}", reason="firmware")
    try:
        resources = BatoceraResources.for_project(runtime.project_root, source_env)
        from embercade.shaders import prepare_host_runtime

        resources = BatoceraResources(
            prepare_host_runtime(resources.shaders, paths.runtime, source_env),
            resources.decorations,
        )
        # Standalone decoration is optional polish, even if the whole image
        # directory is unavailable. Keep other providers' validation unchanged.
        if system not in {"ps2", "xbox", "gamecube", "wii"}:
            resources.validate()
    except ResourceError as error:
        raise LaunchError(str(error), reason="runtime") from error
    launch_env = emulator_environment(paths, source_env)
    launch_env.pop("EMBERCADE_TRIAL_CONFIG", None)
    # Never accept a parent process' stale P1 selection. The frontend can
    # have edited a mapping or changed player order since the previous game.
    launch_env.pop("EMBERCADE_HOTKEYS", None)
    launch_env.pop("EMBERCADE_FORWARDED_EXIT", None)
    preset = resolve_exit_hotkey(config).key
    bindings = None
    if len(active_controllers) != 1:
        launch_env["EMBERCADE_FORWARDED_EXIT"] = "off"
    if controller is not None:
        bindings = launch_hotkeys(paths.emulationstation_config / "es_input.cfg", controller, preset,
                                  external=system in _BRIDGED_SYSTEMS)
        if bindings is not None:
            launch_env["EMBERCADE_HOTKEYS"] = json.dumps(bindings, separators=(",", ":"))
            if len(active_controllers) == 1 and system in _BRIDGED_SYSTEMS:
                launch_env["EMBERCADE_FORWARDED_EXIT"] = forwarded_chord(controller, bindings)
    host_runtime_dir = source_env.get("XDG_RUNTIME_DIR")
    if system in {"ps2", "xbox", "gamecube", "wii"} and host_runtime_dir:
        launch_env["EMBERCADE_DECORATION_SESSION_RUNTIME"] = host_runtime_dir
    launch_env.update(
        {
            "EMBERCADE_EXIT_HOTKEY": preset,
            "EMBERCADE_DISPLAY_WIDTH": str(display_resolution.width),
            "EMBERCADE_DISPLAY_HEIGHT": str(display_resolution.height),
            "EMBERCADE_BATOCERA_SHARE_DIR": str(runtime.share / "batocera"),
            "EMBERCADE_BATOCERA_SHADERS": str(resources.shaders),
            "EMBERCADE_SYSTEM_DECORATIONS": str(resources.decorations),
            "EMBERCADE_SYSTEM_ES_DIR": str(runtime.share / "emulationstation"),
            "EMBERCADE_EVMAPY_SHARE_DIR": str(runtime.share / "evmapy"),
            "EMBERCADE_USERDATA": str(paths.data),
            "EMBERCADE_HOME": str(paths.data / "system"),
            "EMBERCADE_CONFIGS": str(paths.emulator_configs),
            "EMBERCADE_SAVES": str(paths.saves),
            "EMBERCADE_SCREENSHOTS": str(paths.screenshots),
            "EMBERCADE_RECORDINGS": str(paths.recordings),
            "EMBERCADE_BIOS": str(system_directory),
            "EMBERCADE_OVERLAYS": str(paths.overlays),
            "EMBERCADE_CACHE": str(paths.cache),
            "EMBERCADE_ROMS": str(paths.rom_root),
            "EMBERCADE_CHEATS": str(paths.cheats),
            "EMBERCADE_LOGS": str(paths.logs),
            "EMBERCADE_BATOCERA_CONF": str(paths.batocera_conf),
            "EMBERCADE_SQUASHFS_DIR": str(paths.runtime / "squashfs"),
            "EMBERCADE_ROM_OVERLAY_DIR": str(paths.runtime / "rom-overlays"),
            "EMBERCADE_PROFILER_PATH": str(paths.runtime / "batocera-launch.perf"),
            "EMBERCADE_LAUNCH_ERROR_PATH": str(paths.logs / "launch_error.log"),
            "EMBERCADE_LAUNCH_NOTICE_PATH": str(paths.logs / "launch-notice.txt"),
            "EMBERCADE_RETROARCH_BIN": str(
                executable if system in SIMPLE_LIBRETRO_SYSTEMS else "/usr/bin/retroarch"
            ),
            "EMBERCADE_DOLPHIN_BIN": str(
                executable if system in {"gamecube", "wii"} else "/usr/bin/dolphin-emu"
            ),
            "EMBERCADE_XEMU_BIN": str(executable if system == "xbox" else "xemu"),
            "EMBERCADE_PCSX2_BIN": str(executable if system == "ps2" else "pcsx2-qt"),
            "EMBERCADE_RPCS3_BIN": str(executable if system == "ps3" else "rpcs3"),
            "EMBERCADE_XENIA_EDGE_BIN": str(
                (host_provider_runner or executable) if executable_name == "xenia-edge" else "xenia_edge"
            ),
            "EMBERCADE_XENIA_EDGE_LOG": str(paths.logs / "xenia-edge.log"),
            "EMBERCADE_SHADPS4_BIN": str((host_provider_runner or executable) if system == "ps4" else "shadps4"),
            "EMBERCADE_LIBRETRO_CORES": str(core_dir),
            "EMBERCADE_LIBRETRO_SHARE": str(libretro_share),
        }
    )
    if system == "ps3":
        # Current RPCS3 builds abort inside Gamescope's optional Vulkan WSI
        # bypass layer.  Keep the normal X11/Vulkan presentation path while
        # leaving Gamescope WSI enabled for compatible emulators such as PCSX2.
        launch_env["ENABLE_GAMESCOPE_WSI"] = "0"
    launch_env.pop("EMBERCADE_WII_MOTIONPLUS_LIB", None)
    if system == "wii":
        from embercade.wii import motionplus_library, real_wiimote_connected

        # Structural dry runs must not send output reports to live hardware.
        connected = not dry_run and real_wiimote_connected()
        launch_env["EMBERCADE_WII_REAL_CONNECTED"] = "1" if connected else "0"
        if not dry_run and (library := motionplus_library(runtime.project_root)):
            launch_env["EMBERCADE_WII_MOTIONPLUS_LIB"] = str(library)
    else:
        launch_env.pop("EMBERCADE_WII_REAL_CONNECTED", None)
    if executable_name == "xenia-canary":
        launch_env.update(
            EMBERCADE_XENIA_CANARY_BIN=str(host_provider_runner or executable),
            EMBERCADE_XENIA_CANARY_LOG=str(paths.logs / "xenia-canary.log"),
        )
    if executable_name == "xenia-edge":
        # Edge also writes these paths into its native TOML. Persistent config
        # must contain the host spelling when running via the external runner.
        storage, data, cache = paths.config, paths.data, paths.cache
        if host_provider_runner is not None:
            storage = Path(source_env.get("EMBERCADE_HOST_CONFIG_ROOT", storage))
            data = Path(source_env.get("EMBERCADE_HOST_DATA_ROOT", data))
            cache = Path(source_env.get("EMBERCADE_HOST_CACHE_ROOT", cache))
        launch_env.update(
            EMBERCADE_XENIA_EDGE_STORAGE_ROOT=str(storage / "emulators/Xenia"),
            EMBERCADE_XENIA_EDGE_CONTENT_ROOT=str(data / "saves/xbox360"),
            EMBERCADE_XENIA_EDGE_CACHE_ROOT=str(cache / "xenia-edge"),
        )
    if host_provider_runner is not None and system == "xbox360":
        launch_env.update(
            {
                "EMBERCADE_EXTERNAL_PROVIDER_ID": executable_name,
                "EMBERCADE_EXTERNAL_PROVIDER_EXECUTABLE": str(executable),
                "EMBERCADE_EXTERNAL_PROVIDER_UNIT": "embercade-xenia",
                "EMBERCADE_EXTERNAL_PROVIDER_HOME": str(paths.data / "system"),
                "EMBERCADE_EXTERNAL_PROVIDER_TMPDIR": str(paths.runtime / "appimage-tmp"),
            }
        )
    if system == "ps4":
        host_data = Path(source_env.get("EMBERCADE_HOST_DATA_ROOT", paths.data))
        host_roms = Path(source_env.get("EMBERCADE_HOST_ROMS_ROOT", paths.rom_root))
        launch_env.update({
            "EMBERCADE_SHADPS4_SAVES": str(host_data / "saves/shadps4"),
            "EMBERCADE_SHADPS4_ADDONS": str(host_data / "shadps4-addons"),
            "EMBERCADE_SHADPS4_ROMS": str(host_roms / "ps4"),
        })
        if host_provider_runner is not None:
            launch_env.update({
                "EMBERCADE_EXTERNAL_PROVIDER_EXECUTABLE": str(executable),
                "EMBERCADE_EXTERNAL_PROVIDER_ID": "shadps4",
                "EMBERCADE_EXTERNAL_PROVIDER_UNIT": "embercade-shadps4",
                "EMBERCADE_EXTERNAL_PROVIDER_HOME": str(paths.data / "system"),
                "EMBERCADE_EXTERNAL_PROVIDER_TMPDIR": str(paths.runtime / "appimage-tmp"),
            })
    if core is not None and core_name is not None:
        launch_env["EMBERCADE_LIBRETRO_CORE"] = str(core)
        launch_env["EMBERCADE_LIBRETRO_CORE_NAME"] = core_name
    if xemu_files is not None:
        launch_env.update(xemu_files.as_environment())
    if pcsx2_runtime is not None:
        launch_env.update(pcsx2_runtime.as_environment())
    if rpcs3_runtime is not None:
        launch_env.update(rpcs3_runtime.as_environment())
    if dry_run:
        launch_env["EMBERCADE_DRY_RUN"] = "1"
    else:
        launch_env.pop("EMBERCADE_DRY_RUN", None)

    command = (
        str(runtime.launcher),
        "-system",
        system,
        "-rom",
        str(rom),
    )
    if system in SIMPLE_LIBRETRO_SYSTEMS:
        command += ("-emulator", "libretro", "-core", core_name or "")
    elif system == "xbox360":
        # Keep the inspected binary and actual generator together, even if a
        # second frontend edits the system default between plan and launch.
        command += ("-emulator", executable_name, "-core", executable_name)
    for slot, device in enumerate(active_controllers, start=1):
        # RPCS3's SDL3 handler matches its live SDL device name.  The other
        # Batocera generators currently require the evdev/kernel name here.
        controller_name = device.name if system == "ps3" else None
        command += device.player_arguments(slot, device_name=controller_name)
    return LaunchPlan(
        command,
        launch_env,
        executable,
        core,
        rom,
        controller,
        active_controllers,
        system=system,
        dry_run=dry_run,
        emulator=effective_emulator,
        core_name=core_name,
        core_trial=(paths, trial_digest) if trial_digest else None,
        once_core=once_core is not None,
        controller_hotkeys=bindings,
        provider_type=executable_resolution.provider_type,
        working_directory=(
            paths.emulator_configs / XENIA_DIRS[executable_name] if system == "xbox360"
            else paths.emulator_configs if system == "ps4" else None
        ),
    )


def run_launch(plan: LaunchPlan) -> int:
    """Run synchronously so the frontend resumes only after launcher cleanup."""
    if not plan.dry_run and (notice := plan.environment.get("EMBERCADE_LAUNCH_NOTICE_PATH")):
        Path(notice).unlink(missing_ok=True)
    with ExitStack() as stack:
        if plan.core_trial:
            from embercade import core_updates, emulator_install

            paths, digest = plan.core_trial
            try:
                trial = stack.enter_context(core_updates.trial_copy(paths, plan.core, digest))
            except (OSError, core_updates.CoreUpdateError, emulator_install.InstallError) as error:
                raise LaunchError("Cannot verify the previous core", reason="core") from error
            plan = replace(plan, core=trial, environment=dict(plan.environment, EMBERCADE_LIBRETRO_CORE=str(trial)))
        if plan.once_core:
            # Last --appendconfig wins, including over per-game defaults. Avoid
            # loading or overwriting an auto-state written by a different build.
            override = stack.enter_context(tempfile.NamedTemporaryFile(
                mode="w", encoding="ascii", dir="/tmp", prefix="embercade-once-", suffix=".cfg"))
            override.write('savestate_auto_load = "false"\nsavestate_auto_save = "false"\n')
            override.flush()
            plan = replace(plan, environment=dict(plan.environment, EMBERCADE_TRIAL_CONFIG=override.name))
        with standalone_decoration(plan):
            return _run_launch(plan)


def _run_launch(plan: LaunchPlan) -> int:
    sync_azahar = (
        plan.system == "3ds"
        and plan.emulator == "libretro"
        and plan.core_name == "azahar"
        and not plan.dry_run
    )
    if sync_azahar:
        try:
            sync_azahar_system_language(
                batocera_conf=Path(plan.environment["EMBERCADE_BATOCERA_CONF"]),
                saves_root=Path(plan.environment["EMBERCADE_SAVES"]),
            )
        except (AzaharConfigError, KeyError) as error:
            raise LaunchError(str(error)) from error
    run_options: dict[str, object] = {
        "env": dict(plan.environment),
        "check": False,
    }
    if plan.working_directory is not None:
        run_options["cwd"] = plan.working_directory
    if (plan.system in _BRIDGED_SYSTEMS and plan.controller is not None and not plan.dry_run
            and plan.controller_hotkeys != {}):
        try:
            bridge_options: dict[str, object] = {"emulator": plan.system}
            preset = EXIT_HOTKEYS[
                plan.environment.get("EMBERCADE_EXIT_HOTKEY", "back-start")
            ]
            if bindings := plan.controller_hotkeys:
                bridge_options["raw_buttons"] = (int(bindings["modifier"][1:]), int(bindings["start"][1:]))
            elif preset.key == "guide-start":
                bridge_options["hotkey"] = preset
            if forwarded := plan.environment.get("EMBERCADE_FORWARDED_EXIT"):
                bridge_options["forwarded_chord"] = forwarded
            popen_options = dict(run_options)
            popen_options.pop("check", None)
            # Opening P1 can fail after SDL enumeration. Keep the child inside
            # the bridge lifetime, including chords received during startup.
            exit_requested = Event()
            with controller_exit_bridge(plan.controller, on_exit=exit_requested.set, **bridge_options):
                process = subprocess.Popen(plan.command, **popen_options)
                while process.poll() is None:
                    if exit_requested.wait(0.05):
                        _request_process_exit(process, plan.environment)
                        break
                returncode = process.wait()
            completed = subprocess.CompletedProcess(plan.command, returncode)
        except ControllerExitError as error:
            raise LaunchError(str(error), reason="controller") from error
    else:
        completed = subprocess.run(plan.command, **run_options)
    if sync_azahar:
        try:
            sync_azahar_system_language(
                batocera_conf=Path(plan.environment["EMBERCADE_BATOCERA_CONF"]),
                saves_root=Path(plan.environment["EMBERCADE_SAVES"]),
            )
        except (AzaharConfigError, KeyError) as error:
            raise LaunchError(str(error)) from error
    return completed.returncode


def _request_process_exit(process: subprocess.Popen, environment: Mapping[str, str]) -> None:
    if process.poll() is not None:
        return
    provider_unit = environment.get("EMBERCADE_EXTERNAL_PROVIDER_UNIT")
    if provider_unit:
        systemctl = shutil.which("systemctl", path=environment.get("PATH"))
        if systemctl is not None:
            try:
                stopped = subprocess.run(
                    (systemctl, "--user", "stop", f"{provider_unit}.service"),
                    env=service_control_environment(environment),
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError:
                pass  # The waiting provider also handles SIGINT for this unit.
            else:
                if stopped.returncode == 0:
                    return
    process.send_signal(signal.SIGINT)
