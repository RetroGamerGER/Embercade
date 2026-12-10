"""Retain input choices explicitly saved from the native settings screens."""

from __future__ import annotations

import configparser
from contextlib import contextmanager
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

from embercade.paths import EmbercadePaths
from embercade.runtime import ProjectRuntime
from embercade.setup_flow import write_config_atomic


def _read(path: Path) -> str:
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise ValueError(f"Refusing a symlinked emulator settings path: {path}")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, encoding="utf-8", newline="") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError(f"Emulator settings must be a regular file: {path}")
            return stream.read()
    except FileNotFoundError:
        return ""


def _ini(text: str) -> configparser.ConfigParser:
    ini = configparser.ConfigParser(interpolation=None, strict=False)
    ini.optionxform = str
    try:
        ini.read_string(text.removeprefix("\ufeff"))
    except configparser.Error as error:
        raise ValueError("Unable to read the saved PCSX2 controller settings") from error
    return ini


def _store_pcsx2(source: Path, original: str, updated: str) -> None:
    previous, current = _ini(original), _ini(updated)
    override = source.parent / "embercade-native-pads.ini"
    saved_text = _read(override)
    expected = saved_text if override.exists() else None
    saved = _ini(saved_text)
    changed = False
    for index in range(1, 9):
        pad = f"Pad{index}"
        old = dict(previous[pad]) if previous.has_section(pad) else {}
        new = dict(current[pad]) if current.has_section(pad) else {}
        if old and not new:
            changed = saved.remove_section(pad) or changed
            continue
        # A Qt settings save writes complete default sections for unused slots.
        if not old and new.get("Type") in (None, "None", "NotConnected"):
            continue
        for key in old.keys() | new.keys():
            if old.get(key) == new.get(key):
                continue
            if not saved.has_section(pad):
                saved.add_section(pad)
            saved.set(pad, key, new.get(key, ""))
            changed = True
    if changed:
        output = io.StringIO()
        saved.write(output)
        write_config_atomic(override, output.getvalue(), expected=expected)


def _yaml_profiles(runtime: ProjectRuntime, before: str, after: str) -> list[dict]:
    # The installed CLI and the dev checkout may use different Python environments.
    # Parse the native format with the same pinned YAML 1.2 reader as the RPCS3 generator.
    parser = (
        "import json, sys\n"
        "from ruamel.yaml import YAML\n"
        "reader = YAML(typ='safe', pure=True)\n"
        "print(json.dumps([reader.load(s) or {} for s in json.load(sys.stdin)]))"
    )
    parsed = subprocess.run(
        [str(runtime.python), "-I", "-B", "-c", parser], input=json.dumps([before, after]),
        text=True, capture_output=True, check=False,
    )
    if parsed.returncode:
        raise ValueError("Unable to read RPCS3's saved controller profile")
    result = json.loads(parsed.stdout)
    if not all(isinstance(item, dict) for item in result):
        raise ValueError("RPCS3 controller profile must be a mapping")
    return result


def _merge_edits(saved: dict, old: dict, new: dict) -> bool:
    changed = False
    for key in old.keys() - new.keys():
        if key in saved:
            del saved[key]
            changed = True
    for key, value in new.items():
        if old.get(key) == value:
            continue
        if isinstance(value, dict) and isinstance(old.get(key), dict):
            existing = saved.get(key, {})
            if not isinstance(existing, dict):
                existing = {}
            if not _merge_edits(existing, old[key], value):
                continue
            saved[key] = existing
        else:
            saved[key] = value
        changed = True
    return changed


def _store_rpcs3(runtime: ProjectRuntime, source: Path, original: str, updated: str) -> None:
    previous, current = _yaml_profiles(runtime, original, updated)
    override = source.parent / "embercade-native-pads.json"
    saved_text = _read(override)
    expected = saved_text if override.exists() else None
    stored = json.loads(saved_text or "{}")
    if not isinstance(stored, dict):
        raise ValueError("Saved RPCS3 controller overrides must be a mapping")
    # RPCS3 also serializes unused slots. Leave those slots under automatic control.
    players = {
        k: v for k, v in current.items()
        if re.fullmatch(r"Player [1-7] Input", k) and isinstance(v, dict)
        and (k in previous or v.get("Handler") not in ("Null", None))
    }
    if _merge_edits(stored, previous, players):
        write_config_atomic(override, json.dumps(stored, ensure_ascii=False, indent=2) + "\n", expected=expected)


def _ra_values(text: str) -> dict[str, str]:
    values = {}
    for line in text.splitlines():
        match = re.fullmatch(r'\s*(\w+)\s*=\s*(".*"|[^#\s]+)\s*', line)
        if match:
            values[match[1]] = match[2]
    return values


def _ra_controls(key: str) -> bool:
    return key == "user_language" or bool(re.fullmatch(r"input_(?:player\d+|libretro_device_p\d+)(?:_\w+)?", key))


# RetroArch's Save Current Configuration materializes unconfigured keyboard
# and mouse binds. Do not turn these fallback bindings into game overrides.
_RA_P1_KEYS = {
    "a": "x", "b": "z", "x": "s", "y": "a", "l": "q", "r": "w",
    "up": "up", "down": "down", "left": "left", "right": "right",
    "select": "rshift", "start": "enter", "gun_select": "rshift", "gun_start": "enter",
    "gun_select_mbtn": "5", "gun_start_mbtn": "4",
}


def _ra_default_input(key: str) -> str | None:
    # In particular, device 0 means no controller, and language 0 means English.
    # Neither value is a generic "unset" marker.
    if key.startswith("input_libretro_device_p"):
        return "1"
    match = re.fullmatch(r"input_player(\d+)_(\w+)", key)
    if not match:
        return None
    player, setting = int(match[1]), match[2]
    if setting in ("joypad_index", "mouse_index"):
        return str(player - 1)
    if setting in ("device_reservation_type", "analog_dpad_mode"):
        return "0"
    if setting == "reserved_device":
        return ""
    if setting in ("gun_trigger_mbtn", "gun_offscreen_shot_mbtn"):
        return "1" if setting == "gun_trigger_mbtn" else "2"
    if player == 1 and setting in _RA_P1_KEYS:
        return _RA_P1_KEYS[setting]
    return "nul"


@contextmanager
def _retroarch_settings(paths: EmbercadePaths):
    directory = paths.emulator_configs / "retroarch"
    base_path = directory / "retroarchcustom.cfg"
    base = _read(base_path)
    expected_base = base if base_path.exists() else None
    override = directory / "embercade-native-inputs.cfg"
    original = _read(override)
    expected_override = original if override.exists() else None
    retained = {k: v for k, v in _ra_values(original).items() if _ra_controls(k)}
    # Keep other game-launch options as the initial context, while editing a private
    # scratch copy. A native "Save Current Configuration" explicitly commits edits.
    replacements = {**retained, "config_save_on_exit": '"false"'}
    lines = [line for line in base.splitlines() if line.partition("=")[0].strip() not in replacements]
    lines.extend(f"{key} = {value}" for key, value in replacements.items())
    seed = "\n".join(lines) + "\n"
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=directory, suffix=".cfg", prefix=".embercade-menu-",
                                     mode="w+", encoding="utf-8") as stream:
        stream.write(seed)
        stream.flush()
        yield ("--menu", "--config", stream.name)
        updated = _read(Path(stream.name))
    if updated == seed:
        return
    before = _ra_values(seed)
    after = _ra_values(updated)
    changed = False
    base_updates = {}
    for key, value in after.items():
        # The native serializer quotes numeric values even if the generator
        # wrote them unquoted; formatting alone is not an edited preference.
        previous = before.get(key)
        unquoted = value.strip('"')
        if (previous is not None and previous.strip('"') == unquoted) or key == "config_save_on_exit":
            continue
        if not _ra_controls(key):
            base_updates[key] = value
            continue
        if previous is None and unquoted == _ra_default_input(key):
            continue
        retained[key] = value
        changed = True

    # A deliberate native save also keeps settings outside our override scope.
    # Merge into the original text to retain comments, includes and unknown keys.
    if base_updates:
        lines = []
        seen = set()
        for line in base.splitlines(keepends=True):
            key = line.partition("=")[0].strip()
            if key in base_updates:
                line = f"{key} = {base_updates[key]}\n"
                seen.add(key)
            lines.append(line)
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines.extend(f"{key} = {value}\n" for key, value in base_updates.items() if key not in seen)
        write_config_atomic(base_path, "".join(lines), expected=expected_base)
    if changed:
        write_config_atomic(override, "".join(f"{k} = {v}\n" for k, v in sorted(retained.items())),
                            expected=expected_override)


@contextmanager
def settings_changes(provider: str, paths: EmbercadePaths, runtime: ProjectRuntime):
    """Run around the native GUI. Per-system and per-game overrides still take precedence."""
    if provider == "retroarch":
        with _retroarch_settings(paths) as args:
            yield args
        return
    if provider == "pcsx2":
        profile = paths.emulator_configs / "PCSX2/inis/PCSX2.ini"
    elif provider == "rpcs3":
        profile = paths.emulator_configs / "rpcs3/input_configs/global/Default.yml"
    else:
        yield ()
        return
    baseline = _read(profile)
    yield ()
    saved = _read(profile)
    if baseline != saved and saved:
        if provider == "pcsx2":
            _store_pcsx2(profile, baseline, saved)
        else:
            _store_rpcs3(runtime, profile, baseline, saved)
