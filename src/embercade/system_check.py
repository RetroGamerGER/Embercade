"""Read-only, session-scoped checks for Embercade's actual desktop launch paths.

Each scan owns a fresh instance. Files, fingerprints and probes are shared
within that scan only. A successful result describes prerequisites, never
playability. Nothing in this module invokes setup or prepares a launch.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import replace
from datetime import datetime
from functools import cached_property, partial
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET

from embercade import pcsx2, rpcs3, xemu
from embercade.batocera_config import CheckChoice, check_choices, check_ps3_storage
from embercade.bios_inventory import (
    BATOCERA_COMMIT, MATCHED_STATUSES, OPERA_BIOS_HASHES, BiosInventoryError,
    BiosRequirement, RequirementEvaluator, inspect_opera_bios, scan_bios_root,
)
from embercade.cores import CORE_SUFFIX, CoreResolutionError, LibretroCoreResolver, game_core_ids
from embercade.elf_runtime import inspect_elf_runtime
from embercade.emulator_settings import PROVIDERS
from embercade.emulator_updates import installed_version
from embercade.executables import ExecutableResolutionError, ExecutableResolver, ProviderType
from embercade.game_media import game_files, parent_check
from embercade.host_requirements import CORE_ARCH_PACKAGES, appimage_host_dependencies, inspect_appimage_provider
from embercade.imports import ImportError as AppImageError
from embercade.launcher import (
    LaunchError, SIMPLE_LIBRETRO_SYSTEMS, SUPPORTED_LAUNCH_SYSTEMS, system_provider, validate_game_file,
)
from embercade.paths import EmbercadePaths
from embercade.ppsspp import PpssppAssetsError, resolve_ppsspp_assets
from embercade.production import ProductionLayout
from embercade.rom_inventory import load_batocera_systems
from embercade.runtime import ProjectRuntime, emulator_provider_config, executable_config, probe_runtime
from embercade.system_coverage import inspect_core
from embercade.system_probes import Check, EnvironmentChecks
from embercade.wii import discover_wii_hid


def worst_state(checks: Iterable[Check]) -> str:
    return max((c.state for c in checks), key=("good", "info", "unknown", "bad").index, default="unknown")


def _settings_readable(path: Path) -> bool:
    """Mirror the frontend's read-only fallback, including legacy sibling nodes."""
    try:
        if not path.is_file():
            return not path.exists() and not path.is_symlink()
        data = path.read_bytes()
        try:
            root = ET.fromstring(data)
        except ET.ParseError:
            # EmulationStation historically wrote XML fragments without a wrapper.
            fragment = re.sub(rb"^\s*<\?xml\s+.*?\?>", b"", data, count=1)
            root = ET.fromstring(b"<legacy>" + fragment + b"</legacy>")
            if not len(root):
                return False
        else:
            if root.tag != "config":
                root = (root,)
        return all(node.tag in {"string", "bool", "float", "int"} and node.get("name")
                   and "value" in node.attrib and not len(node) and not (node.text or "").strip()
                   for node in root)
    except (OSError, ET.ParseError, ValueError, LookupError):
        return False


def _writable(path: Path) -> bool:
    # Uncreated subdirectories are normal on first run. Check whether creation
    # would be possible without actually writing a test file or making a folder.
    while not path.exists() and not path.is_symlink() and path.parent != path:
        path = path.parent
    return path.is_dir() and os.access(path, os.R_OK | os.W_OK | os.X_OK)


# Only look up configuration keys. Values and inheritance are resolved by
# Batocera itself. No ROM tree traversal or game list export is needed.
_OVERRIDE = re.compile(
    r'^([a-z0-9+_-]+)(\.folder)?\["(.+)"\]\.(?:emulator|core|emulatedwiimotes|gpgx_region)\s*='
)

# Batocera's broad catalog includes alternate hardware, regional variants and
# optional native replacements. A missing entry in such a list is actionable
# but does not, on its own, prove that all games on a system are blocked.
_VARIANT_BIOS = frozenset({
    "amiga1200", "amiga500", "atari800", "atarist", "bk", "channelf", "dreamcast",
    "gba", "msx1", "msx2", "msx2+", "msxturbor", "nds", "neogeo", "neogeocd",
    "odyssey2", "pc88", "pc98", "pcengine", "psx", "saturn",
    "sgb", "supergrafx", "tvc", "videopacplus", "x1",
})


def _amiga_aliases(rules: list[BiosRequirement]) -> list[BiosRequirement]:
    # Batocera 44 lists the Kickstart and Amiga Forever names for identical
    # images. CDTV and CD32 each still need both the base and extended image.
    by_digest = {}
    for rule in rules:
        if rule.expected_md5 in by_digest and rule.expected_md5 and rule.relative_path:
            first = by_digest[rule.expected_md5]
            by_digest[rule.expected_md5] = replace(first, alternatives=(*first.alternatives, rule.relative_path))
        else:
            by_digest[rule.expected_md5 or rule.relative_path] = rule
    return list(by_digest.values())


class SystemCheck:
    def __init__(self, *, paths: EmbercadePaths, config: Mapping, runtime: ProjectRuntime,
                 catalog_root: Path, environment: Mapping[str, str], locale: str = "en"):
        self.paths, self.config, self.runtime = paths, config, runtime
        self.env = environment
        self.german = locale.lower().startswith("de")
        self.catalog_root = catalog_root
        self.catalog = {s.system: s for s in load_batocera_systems(catalog_root / "es_systems.cfg")
                        if s.system in SUPPORTED_LAUNCH_SYSTEMS}
        self._choices: dict[str, list[CheckChoice | None]] = {}
        self._providers: dict[str, tuple[Check, ...]] = {}
        self._cores: dict[str, Check] = {}
        self.probes = EnvironmentChecks(self.env, self.tr)

    def tr(self, english: str, german: str) -> str:
        return german if self.german else english

    def information(self) -> tuple[Check, ...]:
        return self.probes.information()

    def general(self) -> tuple[Check, ...]:
        tr = self.tr
        result = []
        if not _settings_readable(self.paths.emulationstation_config / "es_settings.cfg"):
            result.append(Check("info", tr("Frontend settings", "Oberflächeneinstellungen"),
                                tr("Cannot save changes", "Änderungen werden nicht gespeichert"),
                                tr("Back up and repair es_settings.cfg, then restart Embercade.",
                                   "Sichere und repariere es_settings.cfg und starte Embercade neu.")))
        for root, name in zip(self.paths.validate_collection_roots(), (
            tr("Games folder", "Spieleordner"), tr("BIOS folder", "BIOS-Ordner"),
        )):
            if root.ok:
                result.append(Check("good", name, str(root.path)))
                continue
            if not root.configured:
                detail = tr("Not configured", "Nicht eingerichtet")
            elif root.status.startswith("OVERLAPS"):
                detail = tr("Overlaps writable data", "Überlappt mit beschreibbaren Daten")
            elif root.status == "MISSING":
                detail = tr("Folder missing", "Ordner fehlt")
            else:
                detail = tr("Folder inaccessible", "Ordner nicht lesbar")
            result.append(Check("bad", name, detail,
                                tr("Check the path in setup", "Pfad in der Einrichtung prüfen") +
                                f" · {root.path}", "folders"))
        for path, label in ((self.paths.config, tr("Settings", "Einstellungen")),
                            (self.paths.emulator_configs, tr("Emulator profiles", "Emulatorprofile")),
                            (self.paths.saves, tr("Saved games", "Spielstände"))):
            if _writable(path):
                result.append(Check("good", label, tr("Writable", "Beschreibbar")))
            else:
                result.append(Check("bad", label, tr("Not writable", "Nicht beschreibbar"),
                                    tr("Check write access", "Schreibrechte prüfen") + f" · {path}", "folders"))
        label = tr("Runtime", "Laufzeitumgebung")
        repair = tr("Check your Embercade installation.", "Prüfe deine Embercade-Installation.")
        runtime = probe_runtime(self.runtime)
        if runtime.healthy:
            result.append(Check("good", label, f"Python {runtime.python_version}"))
        else:
            result.append(Check("bad", label, tr("Launcher unavailable", "Starter nicht verfügbar"), repair))
        layout = ProductionLayout.from_environment(self.env)
        if layout is not None:
            report = layout.frontend_runtime()
            label = tr("Frontend libraries", "Frontend-Bibliotheken")
            if report.healthy:
                result.append(Check("good", label, tr("Available", "Vorhanden")))
            elif report.closure.missing:
                result.append(Check("bad", label, ", ".join(report.closure.missing), repair, "setup"))
            else:
                result.append(Check("unknown", label, tr("Check incomplete", "Prüfung unvollständig"), repair))
        if self.env.get("DISPLAY") or self.env.get("WAYLAND_DISPLAY"):
            result.extend((self.probes.vulkan[0], self.probes.opengl[0]))
        if self.env.get("EMBERCADE_UPDATE_SOCKET"):
            result.append(self.probes.starter)
        return tuple(result)

    def prefetch(self, system_ids: Iterable[str]) -> None:
        """Resolve default and explicitly configured variants in one adapter call."""
        selected = {s for s in system_ids if s in self.catalog and s not in self._choices
                    and (s in SIMPLE_LIBRETRO_SYSTEMS or s in ("wii", "xbox360"))}
        if "xbox360" in selected and not self.paths.batocera_conf.exists():
            # Match create_launch_plan on a new profile. An existing, unreadable
            # configuration must still go through the adapter and report failure.
            selected.remove("xbox360")
            default = system_provider("xbox360")
            self._choices["xbox360"] = [CheckChoice(default, default)]
        if not selected:
            return
        folders = {s: Path("/userdata/roms") / self.catalog[s].path_name for s in sorted(selected)}
        if "xbox360" in selected:
            folders["xbox360"] = self.paths.rom_root / self.catalog["xbox360"].path_name
        # A non-game name allows the adapter to apply global and folder settings.
        probe = ".embercade-system-check"
        requests = {(s, directory / probe): None for s, directory in folders.items()}
        truncated = set()
        if self.paths.batocera_conf.is_file():
            with self.paths.batocera_conf.open(encoding="utf-8", errors="replace") as stream:
                for line in stream:
                    match = _OVERRIDE.match(line.strip())
                    if not match or match[1] not in selected:
                        continue
                    system, folder, name = match.groups()
                    if len(requests) >= 512 or len(name) > 1024:
                        truncated.add(system)
                        continue
                    rom = Path(name) / probe if folder else folders[system] / Path(name).name
                    if system == "xbox360" and not folder and re.fullmatch(r"[a-f0-9]+", name):
                        # The native Xbox selection stores a UTF-8 relative path
                        # as hex so two games with the same basename stay distinct.
                        try:
                            relative = Path(bytes.fromhex(name).decode("utf-8"))
                        except ValueError:
                            truncated.add(system)
                            continue
                        if relative.is_absolute() or ".." in relative.parts or "\0" in str(relative):
                            truncated.add(system)
                            continue
                        rom = folders[system] / relative
                    requests[system, rom] = None
        routes = check_choices(list(requests), self.paths, self.runtime, self.env)
        for (system, _), route in zip(requests, routes):
            variants = self._choices.setdefault(system, [])
            if route not in variants:
                variants.append(route)
        for system in truncated:
            self._choices[system].append(None)

    def libretro_choices(self, systems: list[str]) -> dict[str, tuple[str, ...]]:
        """Group configured cores including explicit folder and game overrides."""
        self.prefetch(systems)
        return {sid: tuple(choice.core for choice in self._choices.get(sid, ())
                           if choice and choice.emulator == "libretro")
                for sid in systems if any(self._choices.get(sid, ()))}

    def system(self, system_id: str, rom: Path | None = None, *, once_core: str | None = None) -> tuple[Check, ...]:
        if system_id not in self.catalog:
            raise ValueError("Unsupported system")
        if once_core is not None and (rom is None or system_id not in SIMPLE_LIBRETRO_SYSTEMS):
            raise ValueError("A one-time core requires a Libretro game")
        tr = self.tr
        result = []
        if rom is not None:
            try:
                validate_game_file(system_id, rom)
            except LaunchError:
                result.append(Check("bad", tr("Game file", "Spieldatei"),
                                    tr("Missing or unreadable", "Fehlt oder nicht lesbar"),
                                    tr("Check the selected game and its files.", "Prüfe das Spiel und seine Dateien."),
                                    "folders"))
            else:
                result.extend(game_files(self.paths, system_id, rom, tr))
        if system_id != "xbox360":
            result.extend(self._program(system_provider(system_id)))

        if system_id in SIMPLE_LIBRETRO_SYSTEMS or system_id in ("wii", "xbox360"):
            if rom is not None and (system_id != "xbox360" or self.paths.batocera_conf.exists()):
                choices = check_choices([(system_id, rom)], self.paths, self.runtime, self.env)
            else:
                self.prefetch((system_id,))
                choices = self._choices[system_id]
            for index, choice in enumerate(choices):
                if choice is None:
                    result.append(Check("unknown", tr("Configuration", "Konfiguration"),
                                        tr("Could not verify settings", "Einstellungen nicht prüfbar"),
                                        tr("Check the emulator and core selection.",
                                           "Prüfe die Auswahl von Emulator und Core."), "emulator"))
                    continue
                details = []
                if rom is not None and choice.emulator == "libretro" and system_id in SIMPLE_LIBRETRO_SYSTEMS:
                    choice, details = self._game_core(system_id, rom, choice, once_core)
                    if choice is None:
                        result.extend(details)
                        continue
                    if system_id in ("mame", "fbneo", "neogeo"):
                        if parent := parent_check(self.paths, rom, choice.core, tr):
                            result.append(parent)
                if (rom is not None and choice.emulator == "libretro"
                        and choice.core == "mame078plus" and rom.suffix.lower() == ".7z"):
                    result.append(Check("bad", tr("Game format", "Spielformat"),
                                        tr("MAME 2003-Plus requires ZIP", "MAME 2003-Plus benötigt ZIP"),
                                        tr("Select a compatible core or use a matching ZIP set.",
                                           "Wähle einen passenden Core oder ein passendes ZIP-Set."), "emulator"))
                route = self._route(system_id, choice)
                if details:
                    # Replace the raw ID with the explained choice on success.
                    # Preserve the specific recovery action when the core fails.
                    if route[0].state == "good":
                        route[:1] = details
                    else:
                        route[1:1] = details[1:]
                if not index:
                    result.extend(route)
                else:
                    # An individual override cannot block every game on a system.
                    severity = worst_state(route)
                    issue = next(item for item in route if item.state == severity)
                    state = "info" if severity == "bad" else severity
                    result.append(Check(state, tr("Game or folder", "Spiel oder Ordner"),
                                        issue.detail if issue.label in ("Core", "Emulator") else f"{choice.core} · {issue.detail}",
                                        issue.advice, issue.action))
            if system_id == "xbox360" and rom is None:
                # Surface the installed alternative without blocking a working default.
                selected = {c.emulator for c in choices if c is not None}
                for key in ("xenia-edge", "xenia-canary"):
                    if key not in selected and (key in self.resolver.providers or key in self.resolver.configured):
                        row, *_ = self._program(key)
                        result.append(row._replace(label="Alternative", state="info" if row.state != "good" else "good"))
        if system_id == "psp":
            result.append(self._psp())
        elif system_id == "xbox":
            result.extend(self._xbox())
        elif system_id == "ps2":
            result.extend(self._ps2())
        elif system_id == "ps3":
            result.append(self._ps3())
            if storage := self._ps3_saves():
                result.append(storage)
        return tuple(result)

    def _game_core(self, system: str, rom: Path, choice: CheckChoice,
                   once_core: str | None) -> tuple[CheckChoice | None, list[Check]]:
        """Resolve the same per-game route as the launcher, without starting it."""
        from embercade.core_updates import installed_versions, is_managed, split_trial
        from embercade.mame import matching_core

        tr = self.tr
        names = {"mame078plus": "MAME 2003-Plus", "fbneo": "FinalBurn Neo", "mame": "MAME",
                 "imame4all": "MAME 2000", "mame2016": "MAME 2016", "mame2010": "MAME 2010",
                 "mame2003": "MAME 2003"}
        candidates = game_core_ids(self.catalog_root / "es_systems.cfg", system, rom)
        key = choice.core
        trial_digest = ""
        if once_core is not None:
            key, trial_digest = split_trial(once_core)
            if key not in candidates:
                return None, [Check("bad", "Core", tr("Unavailable for this game", "Für dieses Spiel ungeeignet"),
                                    tr("Choose a different core.", "Wähle einen anderen Core."), "emulator")]
            reason = (tr("Previous version for one launch", "Vorherige Version für einen Start")
                      if trial_digest else tr("One-time selection", "Einmalige Auswahl"))
        elif choice.core_forced:
            reason = tr("Saved selection", "Gespeicherte Auswahl")
        elif system == "mame":
            match = matching_core(rom, key, self.core_resolver)
            if match:
                key = match
                reason = tr("Auto · driver and ZIP checksums match", "Auto · Treiber und ZIP-Prüfsummen passen")
            else:
                reason = tr("Auto · no clear match, using default", "Auto · kein eindeutiger Treffer, Standard aktiv")
        else:
            reason = tr("System default", "Systemvorgabe")

        rows = [Check("good", tr("Core selection", "Core-Auswahl"), names.get(key, key), reason)]
        alternatives = []
        for candidate in candidates:
            if candidate != key and inspect_core(self.core_resolver, candidate)["available"]:
                alternatives.append(names.get(candidate, candidate))
        if alternatives:
            rows.append(Check("good", tr("Other installed cores", "Weitere installierte Cores"),
                              ", ".join(alternatives)))
        if not re.fullmatch(r"[a-zA-Z0-9_+.-]+", key):
            return choice, rows
        try:
            resolved = self.core_resolver.resolve(key)
        except CoreResolutionError:
            pass  # The normal route check reports missing cores and recovery actions.
        else:
            rows.insert(1, Check("good", tr("Core source", "Core-Quelle"),
                                 *self._core_source(resolved.source, resolved.path)))
            if trial_digest and not is_managed(self.paths, resolved.source, resolved.path):
                rows.append(Check("bad", "Core", tr("Backup unavailable", "Sicherung nicht verfügbar")))
            elif resolved.source == "embercade-managed":
                versions = installed_versions(self.paths, resolved.path.name.removesuffix(CORE_SUFFIX))
                date, timestamp = versions.date, versions.installed_at
                if trial_digest and trial_digest != versions.previous_sha256:
                    rows.append(Check("bad", "Core", tr("Backup unavailable", "Sicherung nicht verfügbar")))
                elif versions.previous_sha256 and key in candidates and is_managed(
                        self.paths, resolved.source, resolved.path):
                    unknown = tr("unknown", "unbekannt")
                    comparison = tr(f"Installed {date or unknown} · Previous {versions.previous_date or unknown}",
                                    f"Installiert {date or unknown} · Vorher {versions.previous_date or unknown}")
                    rows.append(Check("good", tr("Core versions", "Core-Versionen"), comparison,
                                      tr("A trial uses normal in-game saves. No save state is loaded automatically.",
                                         "Der Test nutzt die normalen Spielstände. Kein Speicherstand wird automatisch geladen."),
                                      f"_previous_{versions.previous_sha256}_{key}"))
                if timestamp:
                    try:
                        date = datetime.fromtimestamp(timestamp).strftime("%d.%m.%Y" if self.german else "%Y-%m-%d")
                    except (ValueError, OverflowError, OSError):
                        timestamp = 0
                if date:
                    label = (tr("Last core installation", "Letzte Core-Installation") if timestamp else
                             tr("Core build date", "Core-Builddatum"))
                    rows.append(Check("good", label, date))
        return choice._replace(core=key), rows

    @cached_property
    def resolver(self) -> ExecutableResolver:
        return ExecutableResolver(executable_config(self.config),
                                  providers=emulator_provider_config(self.config), environment=self.env)

    @cached_property
    def core_resolver(self) -> LibretroCoreResolver:
        return LibretroCoreResolver.from_host(self.config, self.env)

    def _program(self, provider: str) -> tuple[Check, ...]:
        if provider not in self._providers:
            self._providers[provider] = self._provider(provider)
        return self._providers[provider]

    def _provider(self, provider: str) -> tuple[Check, ...]:
        tr = self.tr
        name = PROVIDERS[provider]
        advice = tr(f"Set up {name} or check its executable path.",
                    f"Richte {name} ein oder prüfe den Programmpfad.")
        action = {"xenia-edge": "xenia", "xenia-canary": "canary", "shadps4": "shadps4"}.get(provider, "software")
        if action != "software":
            status = inspect_appimage_provider(self.resolver, self.env, needed=True, provider_name=provider)
            if not status.available:
                detail = {
                    "RUNTIME_DEPENDENCY_MISSING": tr("Missing dependencies", "Fehlende Abhängigkeiten"),
                    "INVALID": tr("Invalid AppImage", "Ungültiges AppImage"),
                    "AMBIGUOUS": tr("Several AppImages found", "Mehrere AppImages gefunden"),
                    "UNSELECTED": tr("Select an AppImage", "AppImage auswählen"),
                    "UNVERIFIED": tr("Check incomplete", "Prüfung unvollständig"),
                }.get(status.status, tr("Unavailable", "Nicht verfügbar"))
                if status.status == "RUNTIME_DEPENDENCY_MISSING":
                    advice = status.detail
                    action = "software"
                return (Check("unknown" if status.status == "UNVERIFIED" else "bad", "Emulator",
                              f"{name} · {detail}", advice, action),)
        try:
            resolved = self.resolver.resolve(provider)
        except ExecutableResolutionError:
            return (Check("bad", "Emulator", name + tr(" unavailable", " nicht verfügbar"), advice, action),)
        found = Check("good", "Emulator", name)
        if resolved.provider_type == ProviderType.APPIMAGE or resolved.path.suffix.lower() == ".appimage":
            if provider in ("xenia-edge", "xenia-canary", "shadps4"):
                version = installed_version(self.paths, provider, resolved.path)
                found = found._replace(detail=name + " · " + (version or tr("Version unknown", "Version unbekannt")))
            # The Canary and shadPS4 probes already check their outer runtime.
            if provider not in ("xenia-canary", "shadps4"):
                try:
                    missing = appimage_host_dependencies(resolved.path, self.env)
                except (AppImageError, OSError, subprocess.TimeoutExpired):
                    return (found, Check("unknown", "AppImage", tr("Check incomplete", "Prüfung unvollständig"),
                                         advice, action))
                if missing:
                    return (found, Check("bad", "AppImage", ", ".join(missing), advice, "software"))
            if resolved.provider_type is ProviderType.APPIMAGE and provider in ("xenia-edge", "xenia-canary", "shadps4"):
                return (found, self.probes.host_child, self.probes.vulkan[0])
            return (found,)
        # Distribution packages may expose scripts instead of an ELF. Never run
        # a wrapper to inspect it. ldd checks only the resolved native binary.
        with resolved.path.open("rb") as binary:
            if binary.read(4) != b"\x7fELF":
                return (found,)
        label = tr("Emulator libraries", "Emulator-Bibliotheken")
        try:
            closure = inspect_elf_runtime(resolved.path, environment=self.env,
                                          runner=partial(subprocess.run, timeout=10))
        except subprocess.TimeoutExpired:
            closure = None
        if closure and closure.missing:
            return (found, Check("bad", label, ", ".join(closure.missing), advice, "software"))
        if closure is None or closure.error:
            return (found, Check("unknown", label, tr("Check incomplete", "Prüfung unvollständig"), advice))
        return (found, Check("good", label, tr("Available", "Vorhanden")))

    def _core_source(self, source: str, path: Path) -> tuple[str, str]:
        from embercade.core_updates import is_managed
        tr = self.tr
        if is_managed(self.paths, source, path):
            return (tr("Managed by Embercade", "Von Embercade verwaltet"),
                    tr("Updates & Downloads → RetroArch Core Updates",
                       "Updates & Downloads → RetroArch-Core-Updates"))
        if source == "embercade-override":
            return (tr("Custom core file", "Manuell festgelegte Core-Datei"),
                    tr("Update the selected file at its source.",
                       "Aktualisiere die gewählte Datei an ihrem Speicherort."))
        if source in ("system-fallback", "retroarch-system-config"):
            return (tr("System installation", "Systeminstallation"),
                    tr("Check for updates in your system's package manager.",
                       "Prüfe die Paketverwaltung deines Systems auf Updates."))
        return (tr("External folder or NAS", "Externer Ordner oder NAS"),
                tr("Update in the original folder or import a copy under RetroArch Core Updates.",
                   "Im Originalordner aktualisieren oder unter RetroArch-Core-Updates eine Kopie übernehmen."))

    def _core(self, core: str) -> Check:
        tr = self.tr
        if not re.fullmatch(r"[a-zA-Z0-9_+.-]+", core):
            return Check("unknown", "Core", tr("Invalid name", "Ungültiger Name"),
                         tr("Check the core selection.", "Prüfe den gewählten Core."), "emulator")
        status = inspect_core(self.core_resolver, core)
        if status["available"]:
            source = self._core_source(status["source"], Path(status["path"]))[0] if status.get("path") else ""
            return Check("good", "Core", core, source)
        reason = status["reason"]
        if reason == "CORE_MISSING":
            filenames = ", ".join(self.core_resolver.expected_binary(n)
                                  for n in self.core_resolver.binary_candidates(core))
            advice = tr("Check for a Libretro download or import a matching core.",
                        "Prüfe, ob der Core bei Libretro verfügbar ist, oder importiere ihn.")
            if package := CORE_ARCH_PACKAGES.get(core):
                advice += f" Arch · {package}"
            return Check("bad", "Core", core + tr(" missing", " fehlt"), f"{advice} · {filenames}", "core")
        if reason == "CORE_DEPENDENCIES_MISSING":
            missing = ", ".join(status["missing"])
            return Check("bad", "Core", core + tr(" · missing libraries", " · fehlende Bibliotheken"), missing, "core")
        if reason == "CORE_INSPECTION_UNAVAILABLE":
            return Check("unknown", "Core", core + tr(" · check incomplete", " · Prüfung unvollständig"),
                         tr("Check readelf and ldd, then try again.", "Prüfe readelf und ldd und versuche es erneut."))
        return Check("bad", "Core", core + tr(" · invalid core", " · ungültiger Core"),
                     tr("Select a compatible Libretro core.", "Wähle einen passenden Libretro-Core."), "core")

    def _route(self, system: str, choice: CheckChoice) -> list[Check]:
        tr = self.tr
        if system == "xbox360":
            if choice.emulator in ("xenia-edge", "xenia-canary"):
                return list(self._program(choice.emulator))
            return [Check("bad", tr("Selection", "Auswahl"), tr("Unknown emulator", "Unbekannter Emulator"),
                          tr("Select Xenia Edge or Xenia Canary.", "Wähle Xenia Edge oder Xenia Canary."), "emulator")]
        if system == "wii":
            return [self._wii(choice.wii_mode)]
        if choice.emulator != "libretro":
            return [Check("bad", tr("Selection", "Auswahl"), choice.emulator,
                          tr("Select a Libretro core for this system.",
                             "Wähle für dieses System einen Libretro-Core."), "emulator")]
        core = choice.core
        if core not in self._cores:
            self._cores[core] = self._core(core)
        return [self._cores[core], *self._bios(system, choice)]

    def _wii(self, mode: str) -> Check:
        tr = self.tr
        label = tr("Wii controls", "Wii-Steuerung")
        if mode == "gamepad":
            return Check("good", label, "Gamepad")
        # A DolphinBar exposes several slots even with no remote connected.
        # Use the USB descriptor for advice only. Dolphin owns the extensions.
        devices = [d for d in discover_wii_hid() if d.usable]
        if any(d.dolphinbar for d in devices):
            detail = (tr("Automatic · DolphinBar or gamepad", "Automatisch · DolphinBar oder Gamepad")
                      if mode == "auto" else tr("DolphinBar detected", "DolphinBar erkannt"))
            return Check("good", label, detail, tr(
                "Use mode 4. Leave the Nunchuk connected. If MotionPlus stops responding, restart the game. "
                "If needed, unplug only the Nunchuk, press A and reconnect when prompted with the stick centered.",
                "Nutze Modus 4 und lass den Nunchuk eingesteckt. Reagiert MotionPlus nicht, starte das Spiel neu. "
                "Falls nötig, zieh nur den Nunchuk ab, drücke A und steck ihn auf Aufforderung mit losgelassenem Stick wieder ein."))
        if mode == "auto":
            return Check("good", label, tr("Automatic · Wii Remote or gamepad",
                                           "Automatisch · Wii-Fernbedienung oder Gamepad"))
        if not devices:
            return Check("info", label, tr("Wii Remote selected", "Wii-Fernbedienung gewählt"),
                         tr("No accessible receiver. Connect one or select gamepad mode.",
                            "Kein Empfänger verfügbar. Verbinde ihn oder wähle den Gamepad-Modus."), "emulator")
        return Check("good", label, tr("Wii receiver detected", "Wii-Empfänger erkannt"),
                     tr("Test the remote in a game.", "Prüfe die Fernbedienung im Spiel."))

    @cached_property
    def _requirements(self) -> dict[str, list[BiosRequirement]] | None:
        try:
            metadata = json.loads((self.catalog_root / "bios-requirements.json").read_text())
            if not isinstance(metadata, dict) or metadata.get("batocera_commit") != BATOCERA_COMMIT:
                return None
            requirements = defaultdict(list)
            for record in metadata["requirements"]:
                rule = BiosRequirement(**record)
                requirements[rule.system].append(rule)
            return requirements
        except (OSError, KeyError, TypeError, ValueError):
            return None

    @cached_property
    def _evaluator(self) -> RequirementEvaluator | None:
        try:
            return RequirementEvaluator(scan_bios_root(self.paths.bios_root))
        except BiosInventoryError:
            return None

    def _bios(self, system: str, choice: CheckChoice) -> list[Check]:
        tr = self.tr
        root = self.paths.bios_root
        if system == "3do" and choice.core == "opera":
            status = inspect_opera_bios(root, evaluator=self._evaluator)
            if status.available:
                return [Check("good", "BIOS", status.files[0].name + tr(" verified", " geprüft"),
                              tr("One matching system BIOS is sufficient.", "Ein passendes System-BIOS genügt."))]
            hint = tr("Place one supported BIOS directly in", "Lege ein passendes BIOS direkt hier ab")
            detail = {
                "MISSING": tr("No supported BIOS", "Kein unterstütztes BIOS"),
                "PATH_UNAVAILABLE": tr("Not readable", "Nicht lesbar"),
            }.get(status.status, tr("Check name, path and checksum", "Name, Pfad und Prüfsumme prüfen"))
            problems = [Check("bad", "BIOS", detail,
                              f"{hint} · {root} · " + ", ".join(OPERA_BIOS_HASHES), "bios")]
            if status.status == "INVALID_OR_WRONG_PATH" and self._evaluator is not None:
                for name, digest in OPERA_BIOS_HASHES.items():
                    rule = BiosRequirement("3do", "3DO", f"bios/{name}", name, digest)
                    row = self._evaluator.evaluate(rule)
                    if row["status"] != "MISSING":
                        problems.append(self._bios_detail(rule, row, mandatory=True))
            return problems
        if self._requirements is None:
            return [Check("unknown", "BIOS", tr("Requirements unavailable", "Prüfdaten nicht verfügbar"),
                          tr("Check the installed Embercade version.", "Prüfe deine Embercade-Installation."))]
        # Batocera lists the system card under the console, not its CD alias.
        key = "pcengine" if system == "pcenginecd" else system
        rules = [r for r in self._requirements.get(key, ())
                 if (not r.emulator or r.emulator == choice.emulator)
                 and (not r.core or r.core == choice.core)]
        if not rules:
            return [Check("good", "BIOS", tr("No requirement listed", "Keine Pflichtdatei gelistet"))]
        if self._evaluator is None:
            return [Check("unknown", "BIOS", tr("Folder not fully readable", "Ordner nicht vollständig lesbar"),
                          str(root), "folders")]

        if system in {"amiga1200", "amiga500", "amigacd32", "amigacdtv"}:
            rules = _amiga_aliases(rules)
        mandatory = system not in _VARIANT_BIOS
        if system == "megacd":
            # Genesis Plus GX's gpgx_region is resolved in the same game and
            # folder scope as the core. Never guess a region from a ROM name.
            region = {"ntsc-u": "U", "ntsc-j": "J", "pal": "E"}.get(choice.region)
            if region and choice.core == "genesisplusgx":
                rules = [r for r in rules if r.relative_path == f"bios_CD_{region}.bin"]
                if not rules:
                    return [Check("unknown", "BIOS", tr("Unknown region data", "Region nicht prüfbar"))]
            else:
                # With automatic region detection at least one must be present.
                mandatory = not any(r.relative_path in self._evaluator.tree.files for r in rules)
        checks = []
        for rule in rules:
            try:
                row = self._evaluator.evaluate(rule)
            except RuntimeError:
                checks.append(Check("unknown", rule.relative_path or "BIOS",
                                    tr("Not readable", "Nicht lesbar"), str(root), "bios"))
                continue
            # The presence of a ZIP does not imply that every board revision
            # referenced by its catalog is required by the selected game.
            required = mandatory and not rule.optional and not (system == "naomi2" and rule.zipped_file)
            checks.append(self._bios_detail(rule, row, required))
        return checks

    def _bios_detail(self, rule: BiosRequirement, row: Mapping, mandatory: bool) -> Check:
        tr = self.tr
        status = row["status"]
        label = rule.relative_path or rule.source_path
        if rule.zipped_file:
            label += " / " + rule.zipped_file
        hint = str(self.paths.bios_root)
        if status in MATCHED_STATUSES:
            if status == "ALTERNATIVE_MATCH":
                return Check("good", label, tr("Valid alternative", "Gültige Alternative") +
                             " · " + row["matched_path"], hint)
            if status == "HASH_MATCH":
                return Check("good", label, tr("Checksum verified", "Prüfsumme korrekt"), hint)
            return Check("good", label, tr("Found · no checksum listed", "Vorhanden · keine Prüfsumme gelistet"),
                         hint)
        if status == "HASH_MISMATCH":
            # Other dumps may be usable. The strict Opera rule is handled above.
            return Check("info", label, tr("Checksum differs", "Prüfsumme abweichend"),
                         f"{hint} · MD5 {' / '.join(rule.accepted_md5)}", "bios")
        if status == "UNKNOWN":
            return Check("unknown", label, tr("Could not verify file", "Datei nicht prüfbar"), hint, "bios")
        if status in ("WRONG_LOCATION", "CASE_MISMATCH"):
            detail = (tr("Check capitalization", "Groß-/Kleinschreibung prüfen")
                      if status == "CASE_MISMATCH" else tr("Unexpected folder", "Falscher Ordner"))
            if row["candidates"]:
                hint += " · " + tr("Found", "Gefunden") + " · " + row["candidates"][0]
        elif mandatory:
            detail = tr("Required file missing", "Pflichtdatei fehlt")
        elif rule.optional:
            detail = tr("Optional file missing", "Optionale Datei fehlt")
        else:
            detail = tr("Missing · may depend on game or region", "Fehlt · abhängig von Spiel oder Region")
        return Check("bad" if mandatory else "info", label, detail, hint, "bios")

    def _image(self, system: str, label: str, image: Path, *, source: bool = False) -> Check:
        """Check only the small ROM image selected by the native emulator route."""
        tr = self.tr
        action = tr("Available for import", "Zum Import verfügbar") if source else tr("Found", "Vorhanden")
        rules = (self._requirements or {}).get(system, ())
        rule = next((r for r in rules if r.relative_path and
                     Path(r.relative_path).name.casefold() == image.name.casefold() and r.expected_md5), None)
        if not rule:
            return Check("info", label, action + tr(" · checksum unknown", " · Prüfsumme unbekannt"),
                         str(image), "bios")
        if image.stat().st_size > 32 * 1024**2:
            return Check("unknown", label, tr("Unexpected image size", "Unerwartete Größe"), str(image), "bios")
        try:
            with image.open("rb") as stream:
                digest = hashlib.file_digest(stream, "md5").hexdigest()
        except OSError:
            return Check("bad", label, tr("Not readable", "Nicht lesbar"), str(image), "bios")
        if digest not in rule.accepted_md5:
            return Check("info", label, tr("Checksum differs", "Prüfsumme abweichend"),
                         f"{image} · MD5 {rule.expected_md5}", "bios")
        return Check("info" if source else "good", label,
                     action + tr(" · checksum verified", " · Prüfsumme korrekt"), str(image))

    def _psp(self) -> Check:
        tr = self.tr
        label = tr("PPSSPP assets", "PPSSPP-Ressourcen")
        try:
            resolve_ppsspp_assets(self.paths, self.config, self.env)
        except PpssppAssetsError:
            return Check("bad", label, tr("Incomplete", "Unvollständig"),
                         tr("Select the folder with ppge_atlas.zim, lang/ and flash0/ in setup.",
                            "Wähle in der Einrichtung den Ordner mit ppge_atlas.zim, lang/ und flash0/."), "psp")
        target = self.paths.isolated_bios / "psp/PPSSPP"
        if target.exists() and not target.is_symlink():
            return Check("bad", label, tr("Target in use", "Ziel bereits belegt"), str(target), "folders")
        return Check("good", label, tr("Available", "Vorhanden"))

    def _ps2(self) -> list[Check]:
        tr = self.tr
        source = pcsx2.pcsx2_bios_source(self.paths, self.config, self.env)
        try:
            images = pcsx2.readable_bios_images(source)
        except OSError:
            images = ()
        workspace = self.paths.isolated_bios / "ps2"
        if not images:
            checks = [Check("bad", "BIOS", tr("Missing or unreadable", "Fehlt oder nicht lesbar"),
                            f"{source} · .bin / .rom", "bios")]
        elif workspace.is_symlink() or any((workspace / p.name).exists()
                                           and not (workspace / p.name).is_symlink() for p in images):
            checks = [Check("bad", "BIOS", tr("Workspace conflict", "Konflikt im Arbeitsordner"),
                            str(workspace), "folders")]
        else:
            # One usable image is enough. Never force a specific regional dump.
            statuses = (self._image("ps2", "BIOS", p) for p in sorted(images))
            candidate = next(statuses)
            for item in statuses:
                if item.state == "good":
                    candidate = item
                    break
            checks = [candidate]
        resources = pcsx2.resolve_resources_dir(self.config, self.env)
        label = tr("PCSX2 resources", "PCSX2-Ressourcen")
        if pcsx2.resources_complete(resources):
            checks.append(Check("good", label, tr("Available", "Vorhanden")))
        else:
            checks.append(Check("bad", label, tr("Incomplete", "Unvollständig"),
                                f"{resources} · GameIndex.yaml, patches.zip", "software"))
        return checks

    def _ps3(self) -> Check:
        tr = self.tr
        label = tr("PS3 firmware", "PS3-Firmware")
        if conflict := rpcs3.firmware_conflict(self.paths.emulator_configs / "rpcs3"):
            return Check("bad", label, tr("Incomplete profile", "Unvollständiges Profil"),
                         tr("Check the existing RPCS3 firmware folders before trying again.",
                            "Prüfe vor einem neuen Versuch die vorhandenen RPCS3-Firmwareordner.")
                         + f" · {conflict}", "ps3")
        try:
            fw = rpcs3.resolve_rpcs3_runtime(self.paths, self.config, self.env, require_isolated_firmware=False)
        except rpcs3.Rpcs3RuntimeError:
            package = rpcs3.existing_firmware_package(self.paths.bios_root)
            detail = (tr("Package found, not installed", "Paket vorhanden, nicht installiert")
                      if package else tr("No usable installation", "Keine nutzbare Installation"))
            return Check("bad", label, detail,
                         tr("Check RPCS3 settings and install your PS3 firmware in setup.",
                            "Prüfe die RPCS3-Einstellungen und installiere deine PS3-Firmware in der Einrichtung."),
                         "ps3")
        current = rpcs3.firmware_version(fw.config_dir)
        if current == fw.firmware_version:
            return Check("good", label, tr("Installed", "Installiert") + f" · {current}")
        if current:
            return Check("bad", label, tr("Version conflict", "Versionskonflikt"),
                         f"Embercade {current} · " + tr("Source", "Quelle") + f" {fw.firmware_version}", "ps3")
        return Check("info", label, tr("Ready to import", "Zum Import verfügbar") + f" · {fw.firmware_version}",
                     tr("Embercade can import this firmware on first launch.",
                        "Embercade kann diese Firmware beim ersten Spielstart übernehmen."))

    def _ps3_saves(self) -> Check | None:
        tr = self.tr
        label = tr("PS3 storage", "PS3-Speicher")
        profile = self.paths.emulator_configs / "rpcs3"
        legacy = profile / "dev_hdd0"
        current = self.paths.saves / "ps3/rpcs3/dev_hdd0"
        try:
            for path in (legacy, current):
                if any(p.is_symlink() for p in (path, *path.parents)) or (path.exists() and not path.is_dir()):
                    return Check("bad", label, tr("Invalid folder", "Ungültiger Ordner"), str(path), "folders")
            if not legacy.exists() or not any(legacy.iterdir()):
                return None
            if not current.exists() or not any(current.iterdir()):
                return Check("info", label, tr("Using previous folder", "Bisheriger Ordner wird verwendet"),
                             str(legacy))
            choice = check_ps3_storage(self.paths, self.runtime, self.env)
            if choice in ("current", "legacy"):
                return Check("info", label, tr("Two data folders", "Zwei Datenordner"),
                             tr("Active folder", "Aktiver Ordner") + " · " +
                             str(legacy if choice == "legacy" else current))
            return Check("unknown" if choice is None else "bad", label,
                         tr("Two data folders", "Zwei Datenordner"),
                         tr("Check /dev_hdd0/ in vfs.yml. Keep both folders until you verify your saves.",
                            "Prüfe /dev_hdd0/ in vfs.yml. Behalte beide Ordner, bis du die Spielstände geprüft hast."))
        except OSError:
            return Check("unknown", label, tr("Cannot read save folders", "Speicherordner nicht lesbar"))

    def _xbox(self) -> list[Check]:
        tr = self.tr
        files = xemu.isolated_xemu_files(self.paths)
        checks = []
        for field, label in (("flashrom", "Flash-ROM"), ("bootrom", "MCPX"),
                             ("hdd", tr("Disk image", "Festplattenabbild")), ("eeprom", "EEPROM")):
            action = "xbox" if field == "eeprom" else "xemu"
            target = getattr(files, field)
            try:
                present = xemu.existing_workfile(target, field)
            except xemu.XemuRuntimeError:
                checks.append(Check("bad", label, tr("Profile file unavailable", "Profildatei nicht nutzbar"),
                                    str(target), "folders"))
                continue
            candidate = target if present else xemu.xemu_source(self.paths, field, self.env)
            if field == "eeprom" and not candidate.exists() and not candidate.is_symlink() and not self.env.get(
                "EMBERCADE_XEMU_EEPROM_SOURCE"
            ):
                checks.append(Check("good", label, tr("Created on first launch", "Wird beim ersten Start angelegt")))
            elif not candidate.is_file() or not os.access(candidate, os.R_OK):
                checks.append(Check("bad", label, tr("Missing or unreadable", "Fehlt oder nicht lesbar"),
                                    str(candidate), action))
            elif field in ("flashrom", "bootrom"):
                checks.append(self._image("xbox", label, candidate, source=not present))
            elif present:
                checks.append(Check("good", label, tr("Available", "Vorhanden")))
            else:
                checks.append(Check("info", label, tr("Ready to import", "Zum Import verfügbar"), str(candidate)))
        return checks
