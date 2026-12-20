"""Last failed game launch per system, independent of the menu language."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import fcntl
import json
import os
import shutil
import stat
import tempfile
import time

from embercade.display import DisplayResolutionError
from embercade.emulator_settings import PROVIDERS
from embercade.executables import ExecutableResolutionError, ProviderType
from embercade.imports import ImportError as AppImageError
from embercade.launcher import LaunchError, LaunchPlan, SUPPORTED_LAUNCH_SYSTEMS, system_provider
from embercade.paths import EmbercadePaths


_FILE = "launch-history.json"
_LIMIT = 64 * 1024

# Only these codes, a supported system ID and a timestamp may enter the file.
# Format placeholders always come from Embercade's own provider table.
_MESSAGES = {
    "backup": (
        ("Backup failed", "Check the selected backup folder and the available space."),
        ("Sicherung fehlgeschlagen", "Prüfe den gewählten Sicherungsordner und den freien Speicherplatz."),
    ),
    "xenia-profile": (
        ("Xbox 360 profile unavailable", "Check the Xenia profile folders and saves/xbox360 before switching."),
        ("Xbox-360-Profil nicht verfügbar", "Prüfe vor dem Wechsel die Xenia-Profilordner und saves/xbox360."),
    ),
    "game": (
        ("Game missing or unreadable", "Check the game files and access to the games folder."),
        ("Spiel fehlt oder ist nicht lesbar", "Prüfe die Spieldateien und den Zugriff auf den Spieleordner."),
    ),
    "emulator": (
        ("Emulator unavailable", "Check the emulator selection and executable in setup."),
        ("Emulator nicht verfügbar", "Prüfe die Emulatorauswahl und die Programmdatei in der Einrichtung."),
    ),
    "executable": (
        ("{name} unavailable", "Check that {name} is configured and can be executed."),
        ("{name} nicht verfügbar", "Prüfe, ob {name} eingerichtet und ausführbar ist."),
    ),
    "appimage": (
        ("{name} AppImage could not be verified", "Select a compatible, executable AppImage in setup."),
        ("AppImage für {name} nicht prüfbar", "Wähle in der Einrichtung eine passende, ausführbare AppImage aus."),
    ),
    "runner": (
        ("Embercade helper unavailable", "Check the Embercade installation and update it if needed."),
        ("Embercade-Starthilfe nicht verfügbar", "Prüfe die Embercade-Installation und suche nach Updates."),
    ),
    "systemd": (
        ("systemd-run unavailable", "Check the system requirements for the {name} AppImage in setup."),
        ("systemd-run nicht verfügbar", "Prüfe in der Einrichtung die Voraussetzungen für die {name}-AppImage."),
    ),
    "external": (
        ("Error while running {name} via AppImage", "Run System Check for {name} and check the selected AppImage."),
        ("Fehler beim Start über die {name}-AppImage", "Führe die Systemprüfung für {name} aus und prüfe die gewählte AppImage."),
    ),
    "core": (
        ("Selected core unavailable", "Check the selected Libretro core and its libraries in System Check."),
        ("Gewählter Core nicht verfügbar", "Prüfe den gewählten Libretro-Core und seine Bibliotheken in der Systemprüfung."),
    ),
    "bios": (
        ("No usable BIOS found", "Use System Check to check the required files in your BIOS folder."),
        ("Kein passendes BIOS gefunden", "Prüfe die benötigten Dateien im BIOS-Ordner mit der Systemprüfung."),
    ),
    "firmware": (
        ("Problem with system files", "Check the firmware and system files for this console in System Check."),
        ("Problem mit Systemdateien", "Prüfe Firmware und Systemdateien dieser Konsole in der Systemprüfung."),
    ),
    "busy": (
        ("Emulator profile in use", "Close the other game or settings window and try again."),
        ("Emulatorprofil in Benutzung", "Schließe das andere Spiel oder Einstellungsfenster und versuche es erneut."),
    ),
    "controller": (
        ("Controller setup failed", "Reconnect your controller and check the player assignments."),
        ("Controller konnte nicht eingerichtet werden", "Verbinde den Controller neu und prüfe die Spielerzuordnung."),
    ),
    "config": (
        ("Problem with launch settings", "Check the settings for this system and game."),
        ("Fehler in den Starteinstellungen", "Prüfe die Einstellungen für dieses System und das Spiel."),
    ),
    "display": (
        ("Display resolution unavailable", "Check the active display and its resolution."),
        ("Auflösung nicht ermittelbar", "Prüfe den aktiven Bildschirm und seine Auflösung."),
    ),
    "runtime": (
        ("Runtime unavailable", "Run the general installation check and check for updates."),
        ("Laufzeitumgebung nicht verfügbar", "Prüfe die allgemeine Installation und suche nach Updates."),
    ),
    "unexpected": (
        ("Emulator exited unexpectedly", "Check the emulator settings and try another game."),
        ("Emulator unerwartet beendet", "Prüfe die Emulatoreinstellungen und teste ein anderes Spiel."),
    ),
    "failed": (
        ("Launch failed for an unknown reason", "Run System Check for this system and try another game."),
        ("Startfehler mit unbekannter Ursache", "Führe die Systemprüfung für dieses System aus und teste ein anderes Spiel."),
    ),
}


# Store only allowlisted reason codes, including the selected Xbox 360 variant.
for _reason in ("executable", "appimage", "external", "systemd"):
    _MESSAGES["canary-" + _reason] = _MESSAGES[_reason]


def _diagnosis(
    system: str, reason: str, error: Exception | None, status: int | None, plan: LaunchPlan | None,
) -> str:
    if isinstance(error, LaunchError):
        if isinstance(error.__cause__, ExecutableResolutionError):
            return "executable"
        if isinstance(error.__cause__, AppImageError):
            return "appimage"
        if isinstance(error.__cause__, DisplayResolutionError):
            return "display"
        if system in {"ps4", "xbox360"} and str(error).startswith("Configured host provider runner is unavailable:"):
            return "runner"
    if status == 200:
        return "unexpected"
    if (reason == "failed" and system in {"ps4", "xbox360"} and plan is not None
            and plan.provider_type is ProviderType.APPIMAGE):
        # A provider may itself return 127. Confirm both the host route and
        # the missing prerequisite before attributing it to the runner.
        if (status == 127 and plan.environment.get("EMBERCADE_EXTERNAL_PROVIDER_UNIT")
                and not shutil.which("systemd-run", path=plan.environment.get("PATH"))):
            return "systemd"
        return "external"
    return reason if reason in _MESSAGES else "failed"


def _read(path: Path) -> dict[str, tuple[int, str]]:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return {}
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError("Invalid launch history file")
        raw = stream.read(_LIMIT + 1)
    if len(raw) > _LIMIT:
        return {}
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    result = {}
    if isinstance(data, dict):
        for system, row in data.items():
            if system not in SUPPORTED_LAUNCH_SYSTEMS or not isinstance(row, list) or len(row) != 2:
                continue
            stamp, code = row
            if type(stamp) is int and 0 < stamp < 2**63 and isinstance(code, str) and code in _MESSAGES:
                result[system] = (stamp, code)
    return result


def _change(paths: EmbercadePaths, system: str | None, code: str | None) -> None:
    path = paths.state / _FILE
    if code is not None:
        paths.state.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        directory = os.open(paths.state, os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        if code is None:
            return
        raise
    try:
        # Lock the directory, as publishing a replacement changes the inode.
        fcntl.flock(directory, fcntl.LOCK_EX)
        data = _read(path)
        if system is None:
            data.clear()
        elif code is not None:
            data[system] = (time.time_ns(), code)
        elif data.pop(system, None) is None:
            return
        if not data:
            path.unlink(missing_ok=True)
            return
        fd, pending = tempfile.mkstemp(dir=paths.state, prefix=".launch-history-")
        try:
            with os.fdopen(fd, "w", encoding="ascii") as stream:
                json.dump(data, stream, sort_keys=True)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(pending, path)
        finally:
            Path(pending).unlink(missing_ok=True)
    finally:
        os.close(directory)


def record_failure(
    paths: EmbercadePaths, system: str, reason: str, *, error: Exception | None = None,
    status: int | None = None, plan: LaunchPlan | None = None,
) -> None:
    """Best effort. A failed history write must never mask the launch error."""
    if system not in SUPPORTED_LAUNCH_SYSTEMS:
        return
    try:
        code = _diagnosis(system, reason, error, status, plan)
        provider = plan.emulator if plan else getattr(error, "provider", None)
        if system == "xbox360" and provider == "xenia-canary" and "canary-" + code in _MESSAGES:
            code = "canary-" + code
        _change(paths, system, code)
    except (OSError, ValueError):
        pass


def clear_history(paths: EmbercadePaths, system: str | None = None) -> None:
    if system is not None and system not in SUPPORTED_LAUNCH_SYSTEMS:
        raise ValueError("Unknown system")
    _change(paths, system, None)


def history_rows(paths: EmbercadePaths, language: str) -> tuple[tuple[str, str, str, str], ...]:
    """Newest first. Readers see either the old or the complete new file."""
    if paths.state.is_symlink():
        return ()
    records = _read(paths.state / _FILE)
    german = language == "de"
    result = []
    for system, (stamp, reason) in sorted(records.items(), key=lambda row: row[1][0], reverse=True):
        date = datetime.fromtimestamp(stamp // 1_000_000_000)
        local = date.strftime("%d.%m.%Y %H:%M:%S" if german else "%Y-%m-%d %H:%M:%S")
        cause, advice = _MESSAGES[reason][int(german)]
        name = PROVIDERS["xenia-canary" if reason.startswith("canary-") else system_provider(system)]
        result.append((system, local, cause.format(name=name), advice.format(name=name)))
    return tuple(result)
