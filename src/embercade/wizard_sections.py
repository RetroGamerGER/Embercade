"""Small, independent edits for existing setups. Never run the whole setup to save one page."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tomllib
import tempfile
from typing import Mapping
import xml.etree.ElementTree as ET

from embercade.executables import ExecutableResolver, ExecutableResolutionError
from embercade.imports import import_cores, import_providers
from embercade.paths import EmbercadePaths
from embercade.ppsspp import validate_ppsspp_assets
from embercade.runtime import executable_config, emulator_provider_config
from embercade.setup_flow import SetupDraft, _replace_table_values, validate_collection_path
from embercade.xemu import prepare_xemu_files_from


PROGRAMS = {"retroarch": "RetroArch", "dolphin": "Dolphin", "pcsx2": "PCSX2",
            "rpcs3": "RPCS3", "xemu": "xemu"}
PROVIDERS = {"xenia": "xenia-edge", "canary": "xenia-canary", "shadps4": "shadps4"}
FIELD_SECTIONS = {
    "folders": ("roms", "bios"), "bios": ("bios",), "programs": tuple(PROGRAMS),
    "cores": ("cores",), **{section: (section,) for section in PROVIDERS},
    "psp": ("psp",), "xemu": ("xemu",),
}


class SectionError(ValueError):
    """A localizable error shown without exposing internal paths or terminal output."""


def frontend_language(environment: Mapping[str, str] | None = None) -> str | None:
    """Honor the frontend's explicit choice without changing the saved setup language."""
    settings = EmbercadePaths.from_environment(environment).emulationstation_config / "es_settings.cfg"
    try:
        if not settings.is_file():
            return None
        root = ET.parse(settings).getroot()
    except (OSError, ET.ParseError, ValueError, LookupError):
        return None
    if root.tag != "config":
        return None
    element = root.find("string[@name='EmbercadeInterfaceLanguage']")
    if element is None:
        return None
    return {"de": "de", "en_US": "en", "en_GB": "en"}.get(element.get("value"))


def program_defaults(original: str | None) -> dict[str, str]:
    """Preview fallback paths without pinning a program to the current PATH."""
    resolver = ExecutableResolver(providers=emulator_provider_config(tomllib.loads(original or "")))
    defaults = {}
    for key in PROGRAMS:
        try:
            defaults[key] = str(resolver.resolve(key).path)
        except ExecutableResolutionError:
            pass
    return defaults


def section_values(section, state, original):
    config = tomllib.loads(original or "")
    if section == "programs" or section in PROVIDERS:
        overrides = executable_config(config)
    if section == "programs":
        return {key: overrides.get(key, "") for key in PROGRAMS}
    if section in PROVIDERS:
        key = PROVIDERS[section]
        provider = emulator_provider_config(config).get(key)
        configured = overrides.get(key) or (provider.executable if provider else "")
        return {section: configured or (state.xenia if section == "xenia" and state.managed_xenia else "")}
    values = {"roms": state.roms, "bios": state.bios, "psp": state.ppsspp_assets}
    return {key: values.get(key, "") for key in FIELD_SECTIONS[section]}


def _select_image(paths, config, key, source, replace_managed):
    from embercade import emulator_install as files, emulator_release as releases
    from embercade.emulator_updates import configured
    from embercade.imports import ImportError as InvalidImage

    with tempfile.TemporaryDirectory(prefix="embercade-import-") as work:
        try:
            if key == "shadps4" and source.suffix.lower() == ".zip":
                source = releases.extract_local(source, Path(work))
            result = import_providers(source, paths.data, provider=key)
            if result.conflicts:
                target = configured(config, key)
                if not replace_managed or not target or not files.managed(paths, key, target):
                    raise SectionError("Another AppImage is already stored. Embercade kept it and did not replace any files.")
                files.install(paths, key, target, source.absolute(), files.sha256(target), files.sha256(source.absolute()))
                return target
            if result.imported_paths:
                selected, = result.imported_paths
                return selected
        except files.Busy as error:
            raise SectionError("Close the game, library and emulator settings before updating.") from error
        except files.BackupFailed as error:
            raise SectionError("Backup failed. Check the backup folder and free space.") from error
        except SectionError:
            raise
        except (OSError, InvalidImage, ValueError, files.InstallError) as error:
            raise SectionError("Embercade could not verify this AppImage. Select the matching emulator file.") from error
    raise SectionError("Embercade could not verify this AppImage. Select the matching emulator file.")


def save_fields(path: Path, original: str | None, section: str, values: Mapping[str, str],
                environment: Mapping[str, str] | None = None, *,
                replace_managed: bool = False) -> str | tuple[str, int, int, int] | None:
    """Apply exactly one validated edit. Importers keep their existing no-overwrite rules."""
    env = os.environ if environment is None else environment
    if section not in FIELD_SECTIONS or set(values) != set(FIELD_SECTIONS[section]):
        raise ValueError("Invalid settings section or fields")
    draft = SetupDraft.read(path)
    if draft.original != original:
        raise SectionError("Settings changed while this page was open. Reopen it and try again.")
    config = tomllib.loads(draft.text)
    paths = EmbercadePaths.from_environment(env, config=config)
    paths.validate_application_boundary(env, targets=(path,))
    if section in ("cores", "xemu", *PROVIDERS):
        if not values[section].strip():
            raise SectionError("Select an existing file or folder first.")
        if any(root.status.startswith("OVERLAPS") for root in paths.validate_collection_roots()):
            raise SectionError("Choose readable folders outside Embercade's writable directories.")
    if section in ("folders", "bios"):
        fields = {}
        for key, value in values.items():
            root = validate_collection_path(value, key)
            if str(root) != str(getattr(paths, key)) or not getattr(paths, key + "_configured"):
                if "EMBERCADE_" + key.upper() + "_ROOT" in env:
                    raise SectionError("A launch setting overrides this folder. Change that setting first.")
                fields[key] = str(root)
        if not fields:
            if section == "folders" and not all(item.ok for item in paths.validate_collection_roots(extra_writable=(path,))):
                raise SectionError("Choose readable folders outside Embercade's writable directories.")
            return None
        table = "paths"
    elif section == "psp":
        if not values["psp"].strip():
            raise SectionError("Select an existing file or folder first.")
        fields = {"ppsspp_assets": str(validate_ppsspp_assets(Path(values["psp"])))}
        table = "libretro"
    elif section == "programs":
        overrides = executable_config(config)
        fields = {k: v for k, v in values.items() if v != overrides.get(k, "")}
        if not fields:
            return None
        resolver = ExecutableResolver(fields, environment=env)
        for key, value in fields.items():
            if value:
                try:
                    resolver.resolve(key)
                except ExecutableResolutionError as error:
                    raise SectionError("Choose a readable, executable program with an absolute path.") from error
        table = "executables"
    elif section in PROVIDERS:
        key = PROVIDERS[section]
        if executable_config(config).get(key):
            raise SectionError("An explicit executable takes priority. The current program has been kept.")
        source = Path(values[section]).expanduser()
        if not source.is_file():
            raise SectionError("Select the emulator's AppImage file.")
        selected = _select_image(paths, config, key, source, replace_managed)
        table = "emulators." + key
        fields = {"provider": "appimage", "executable": str(selected)}
    elif section == "cores":
        result = import_cores(Path(values["cores"]), paths.data)
        if not result.imported_paths:
            raise SectionError("No matching RetroArch cores could be imported. Existing files were kept.")
        return "cores", result.imported, result.present, len(result.skipped) + len(result.conflicts)
    else:
        prepare_xemu_files_from(paths, Path(values["xemu"]), env)
        return "saved"
    draft.text = _replace_table_values(draft.text, table, {k: json.dumps(v, ensure_ascii=False) for k, v in fields.items()})
    candidate = tomllib.loads(draft.text)
    if table == "paths":
        roots = EmbercadePaths.from_environment(env, config=candidate)
        roms, bios = roots.validate_collection_roots(extra_writable=(path,))
        if not bios.ok or (section == "folders" and not roms.ok):
            raise SectionError("Choose readable folders outside Embercade's writable directories.")
    if section in PROVIDERS:
        ExecutableResolver(providers=emulator_provider_config(candidate), environment=env).resolve(key)
    if candidate != config:
        draft.commit(path)
    return "saved"
