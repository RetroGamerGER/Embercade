"""Read Batocera's effective system emulator/core choice without launching it."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, NamedTuple
import json
import os
import subprocess

from embercade.backend import backend_command
from embercade.paths import EmbercadePaths
from embercade.runtime import ProjectRuntime


class BatoceraConfigError(RuntimeError):
    """Batocera's pinned configuration could not resolve a launch choice."""


@dataclass(frozen=True, slots=True)
class BatoceraSystemChoice:
    system: str
    emulator: str
    core: str
    emulator_forced: bool
    core_forced: bool


class CheckChoice(NamedTuple):
    emulator: str
    core: str
    wii_mode: str = ""
    region: str = ""
    core_forced: bool = False


def _probe_environment(
    paths: EmbercadePaths,
    runtime: ProjectRuntime,
    environment: Mapping[str, str],
) -> dict[str, str]:
    result = dict(environment)
    result.pop("PYTHONPATH", None)
    result.update(
        {
            "PYTHONNOUSERSITE": "1",
            "HOME": str(runtime.root / "home"),
            "EMBERCADE_BATOCERA_SHARE_DIR": str(runtime.share / "batocera"),
            "EMBERCADE_USERDATA": str(paths.data),
            "EMBERCADE_ROMS": str(paths.rom_root),
            "EMBERCADE_HOME": str(paths.data / "system"),
            "EMBERCADE_CONFIGS": str(paths.emulator_configs),
            "EMBERCADE_BATOCERA_CONF": str(paths.batocera_conf),
            "EMBERCADE_SYSTEM_ES_DIR": str(runtime.share / "emulationstation"),
        }
    )
    return result


def check_ps3_storage(paths: EmbercadePaths, runtime: ProjectRuntime,
                      environment: Mapping[str, str]) -> str | None:
    """Resolve competing save trees without loading a game or generating a profile."""
    profile = paths.emulator_configs / "rpcs3"
    current = paths.saves / "ps3/rpcs3/dev_hdd0"
    try:
        result = subprocess.run(
            backend_command(runtime.python, "check-ps3-storage", str(profile), str(current)),
            capture_output=True, text=True, timeout=10, check=True,
            env=_probe_environment(paths, runtime, environment),
        )
        choice = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return choice if choice in ("current", "legacy", "conflict") else None


def check_choices(
    requests: list[tuple[str, Path]], paths: EmbercadePaths,
    runtime: ProjectRuntime, environment: Mapping[str, str],
) -> list[CheckChoice | None]:
    """Keep Batocera's default, folder, and game precedence for bulk diagnostics."""
    failed = [None] * len(requests)
    if not requests or not paths.batocera_conf.is_file() or not os.access(paths.batocera_conf, os.R_OK):
        return failed
    try:
        completed = subprocess.run(
            backend_command(runtime.python, "check-choices"),
            input=json.dumps([(system, str(rom)) for system, rom in requests]),
            capture_output=True, text=True, timeout=15, check=False,
            env=_probe_environment(paths, runtime, environment),
        )
        if completed.returncode:
            return failed
        rows = json.loads(completed.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return failed
    if not isinstance(rows, list) or len(rows) != len(requests):
        return failed
    return [
        CheckChoice(*row)
        if isinstance(row, list) and len(row) == 5 and isinstance(row[4], bool)
        and all(isinstance(s, str) and len(s) <= 128 for s in row[:4])
        and row[0] and row[1] and row[2] in ("", "auto", "gamepad", "remote") else None
        for row in rows
    ]


def resolve_system_choice(
    *,
    system: str,
    rom: Path,
    paths: EmbercadePaths,
    runtime: ProjectRuntime,
    environment: Mapping[str, str] | None = None,
) -> BatoceraSystemChoice:
    """Ask the prepared pinned runtime to apply Batocera's real config layers."""
    if not runtime.python.is_file() or not os.access(runtime.python, os.X_OK):
        raise BatoceraConfigError("Embercade runtime is not prepared; run scripts/runtime-prepare")
    if not paths.batocera_conf.is_file() or not os.access(paths.batocera_conf, os.R_OK):
        raise BatoceraConfigError(f"Batocera configuration is unavailable: {paths.batocera_conf}")

    source_environment = os.environ if environment is None else environment
    try:
        completed = subprocess.run(
            backend_command(runtime.python, "resolve-system", "--", system, str(rom)),
            check=False,
            capture_output=True,
            env=_probe_environment(paths, runtime, source_environment),
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise BatoceraConfigError(f"Batocera configuration probe failed: {error}") from error
    if completed.returncode != 0:
        detail = completed.stderr.strip() or f"exit {completed.returncode}"
        raise BatoceraConfigError(f"Batocera configuration probe failed: {detail}")
    try:
        payload = json.loads(completed.stdout)
        choice = BatoceraSystemChoice(
            system=str(payload["system"]),
            emulator=str(payload["emulator"]),
            core=str(payload["core"]),
            emulator_forced=bool(payload["emulator_forced"]),
            core_forced=bool(payload["core_forced"]),
        )
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise BatoceraConfigError("Batocera configuration probe returned invalid data") from error
    if choice.system != system or not choice.emulator or not choice.core:
        raise BatoceraConfigError(f"Batocera returned an incomplete choice for system '{system}'")
    return choice
