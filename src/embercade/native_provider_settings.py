"""Remember edits to native options that the Batocera generators regenerate."""

from __future__ import annotations

import configparser
from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
import tomllib

from embercade.paths import EmbercadePaths
from embercade.setup_flow import write_config_atomic


def _read(path: Path) -> bytes:
    if any(parent.is_symlink() for parent in path.parents):
        raise ValueError("Refusing a symlinked emulator profile")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return b""
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Not a regular emulator profile")
        return stream.read()


def _ini(path: Path) -> configparser.RawConfigParser:
    parser = configparser.RawConfigParser(delimiters=("=",), strict=False)
    parser.optionxform = str
    try:
        parser.read_string(_read(path).decode("utf-8-sig"))
    except (UnicodeError, configparser.Error):
        raise ValueError("Invalid Dolphin INI profile") from None
    return parser


def _wii_language(path: Path) -> int | None:
    data = _read(path)
    if not data:
        return None
    count = int.from_bytes(data[4:6], "big")
    end = 6 + (count + 1) * 2
    if data[:4] != b"SCv0" or end > len(data):
        raise ValueError("Invalid Dolphin Wii SYSCONF")
    for pos in range(6, end - 2, 2):
        offset = int.from_bytes(data[pos:pos + 2], "big")
        if data[offset:offset + 8] == b"\x66IPL.LNG" and offset + 8 < len(data):
            return data[offset + 8]
    return None


def _toml_section(path: Path, *sections: str) -> dict:
    try:
        table = tomllib.loads(_read(path).decode("utf-8-sig"))
    except (UnicodeError, tomllib.TOMLDecodeError):
        raise ValueError("Invalid emulator TOML profile") from None
    for section in sections:
        table = table.get(section, {})
        if not isinstance(table, dict):
            raise ValueError("Invalid emulator TOML section")
    return table


def _snapshot(provider: str, root: Path, paths: EmbercadePaths) -> dict:
    if provider == "xenia-edge":
        console = _toml_section(root / "xenia-edge.config.toml", "Console")
        if "user_language" not in console:
            return {}
        if type(console["user_language"]) is not int:
            raise ValueError("Invalid Xenia console language")
        return {"xenia_language": console["user_language"]}
    if provider == "xemu":
        inputs = _toml_section(root / "xemu.toml", "input", "bindings")
        bindings = {k: inputs[k] for k in ("port1", "port2", "port3", "port4") if k in inputs}
        if not all(isinstance(value, str) for value in bindings.values()):
            raise ValueError("Invalid xemu controller port")
        return bindings

    ini = _ini(root / "Dolphin.ini")
    result = {}
    for key in ("SelectedLanguage", *(f"SIDevice{i}" for i in range(4))):
        if ini.has_option("Core", key):
            try:
                result[key] = ini.getint("Core", key)
            except ValueError:
                raise ValueError("Invalid Dolphin core option") from None
    wii_language = _wii_language(paths.saves / "dolphin-emu/Wii/shared2/sys/SYSCONF")
    if wii_language is not None:
        result["wii_language"] = wii_language

    for file, prefix in (("GCPadNew.ini", "GCPad"), ("WiimoteNew.ini", "Wiimote")):
        ini = _ini(root / file)
        for i in range(1, 5):
            section = f"{prefix}{i}"
            if ini.has_section(section):
                result[section] = dict(ini.items(section))
    return result


@contextmanager
def settings_changes(provider: str, paths: EmbercadePaths):
    """Record only changes made by this editing session, under its profile lock."""
    directory = {"dolphin": "dolphin-emu", "xenia-edge": "Xenia", "xemu": "xemu"}[provider]
    root = paths.emulator_configs / directory
    overrides = root / "embercade-native-settings.json"
    original = _snapshot(provider, root, paths)
    yield
    current = _snapshot(provider, root, paths)
    if current == original:
        return
    text = _read(overrides)
    saved = json.loads(text) if text else {}
    if not isinstance(saved, dict):
        raise ValueError("Invalid saved native settings")
    first_run_defaults = {"SelectedLanguage": 0, "wii_language": 1, "xenia_language": 1}
    for key in original.keys() | current.keys():
        previous, value = original.get(key), current.get(key)
        if value == previous:
            continue
        # A new emulator profile may serialize empty ports or the default
        # language on its first close, without a user making any selection.
        if key not in original:
            if key in first_run_defaults and value == first_run_defaults[key]:
                continue
            if provider == "xemu" and value == "":
                continue
        if isinstance(previous, dict) or isinstance(value, dict):
            # A game can have a different number of devices and its own generated
            # mappings. Carry only edited fields; null explicitly clears a binding.
            old, new = previous or {}, value or {}
            changes = {k: new.get(k) for k in old.keys() | new.keys() if old.get(k) != new.get(k)}
            section = saved.setdefault(key, {})
            if not isinstance(section, dict):
                raise ValueError("Invalid saved controller settings")
            section.update(changes)
        elif value is None and provider != "xemu":
            saved.pop(key, None)
        else:
            saved[key] = value
    if not saved and not text:
        return
    write_config_atomic(overrides, json.dumps(saved, sort_keys=True) + "\n",
                        expected=text.decode() if text else None)
