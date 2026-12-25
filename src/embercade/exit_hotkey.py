"""Resolve player one’s EmulationStation profile once per game launch."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from typing import TYPE_CHECKING, Any, Mapping

if TYPE_CHECKING:
    from embercade.controller import ControllerDevice


@dataclass(frozen=True, slots=True)
class ExitHotkey:
    key: str
    label: str
    sdl_button: int
    sdl_name: str
    batocera_input: str


EXIT_HOTKEYS: Mapping[str, ExitHotkey] = {
    "auto": ExitHotkey("auto", "Controller Settings (Hotkey + Start)", -1, "", "hotkey"),
    "back-start": ExitHotkey(
        "back-start", "Back/Select + Start", 4, "Back", "select"
    ),
    "guide-start": ExitHotkey(
        "guide-start", "Guide + Start", 5, "Guide", "hotkey"
    ),
}
DEFAULT_EXIT_HOTKEY = "auto"


def resolve_exit_hotkey(config: Mapping[str, Any]) -> ExitHotkey:
    section = config.get("controller", {})
    if not isinstance(section, Mapping):
        raise ValueError("[controller] must be a TOML table")
    value = section.get("exit_hotkey", DEFAULT_EXIT_HOTKEY)
    if not isinstance(value, str) or value not in EXIT_HOTKEYS:
        choices = ", ".join(EXIT_HOTKEYS)
        raise ValueError(f"[controller].exit_hotkey must be one of: {choices}")
    return EXIT_HOTKEYS[value]


# EmulationStation uses Nintendo positions. The defaults are also shown in
# its native hotkey editor. Only per-profile exceptions are stored on disk.
ACTIONS = {
    "menu": "b", "save": "y", "load": "x", "slot_next": "up", "slot_prev": "down",
    "rewind": "left", "fast_forward": "right", "screenshot": "r3",
    "disk_eject": "pageup", "disk_prev": "l2", "disk_next": "r2",
}


def _profile(path: Path, guid: str, *names: str | None) -> ET.Element | None:
    """Missing is distinct from a deliberate 'no hotkey' or unreadable profile."""
    try:
        root = ET.parse(path).getroot()
    except FileNotFoundError as error:
        raise LookupError(guid) from error
    except (OSError, ET.ParseError):
        return None
    profiles = [node for node in root.findall("inputConfig")
                if node.get("deviceGUID") == guid and node.get("type") == "joystick"]
    # ES uses the joystick name, which can differ from SDL's controller name.
    # An edited joystick entry takes precedence over an auto-generated alias.
    matches = [node for node in profiles if node.get("deviceName") and node.get("deviceName") in names]
    edited = [node for node in matches if node.get("embercadeHotkeys") == "1"]
    for candidate in (edited, matches):
        for name in names:
            named = [node for node in candidate if node.get("deviceName") == name]
            if named:
                return named[0] if len(named) == 1 else None
    if len(profiles) == 1:
        return profiles[0]
    raise LookupError(guid)


def _binding(node: ET.Element | None) -> str | None:
    if node is None or not re.fullmatch(r"[0-9]{1,3}", node.get("id", "")):
        return None
    index = int(node.get("id"))
    if index > 255:
        return None
    kind, direction = node.get("type"), node.get("value")
    if kind == "button":
        return f"b{index}"
    if kind == "hat" and direction in ("1", "2", "4", "8"):
        return f"h{index}.{direction}"
    if kind == "axis" and direction in ("-1", "1"):
        return ("-" if direction == "-1" else "+") + f"a{index}"
    return None


def raw_button_names(mapping: str) -> dict[int, str]:
    """Use SDL labels from this connection, preferring Guide/Back on aliasing devices."""
    names: dict[int, str] = {}
    for entry in mapping.split(",")[2:]:
        name, _, binding = entry.partition(":")
        if not re.fullmatch(r"b[0-9]{1,3}", binding):
            continue
        index = int(binding[1:])
        if names.get(index) not in ("guide", "back"):
            names[index] = name
    return names


def _inherit_preset(
    profile: ET.Element, legacy: str | None, raw_names: Mapping[int, str] | None,
) -> bool:
    # Old ES profiles predate the opt-in flag. A mapped paddle (or another
    # nonstandard SDL button) is an intentional choice, not a Guide default.
    if legacy not in ("back-start", "guide-start") or profile.get("embercadeHotkeys") == "1":
        return False
    node = profile.find("input[@name='hotkey']")
    if node is None:
        return True
    if node.get("type") == "key" and node.get("id") == "0":
        return False
    binding = _binding(node)
    if not binding or not binding.startswith("b"):
        return True
    if binding == _binding(profile.find("input[@name='start']")):
        return False
    if not raw_names or binding == _binding(profile.find("input[@name='select']")):
        return True
    return raw_names.get(int(binding[1:])) not in {
        "paddle1", "paddle2", "paddle3", "paddle4", "misc1", "leftstick", "rightstick",
        "leftshoulder", "rightshoulder", "a", "b", "x", "y",
    }


def _buttons(profile: ET.Element, modifier: str) -> tuple[int, int] | None:
    pair = []
    for name in (modifier, "start"):
        matched = profile.findall(f"input[@name='{name}']")
        binding = _binding(matched[0]) if len(matched) == 1 else None
        if not binding or not binding.startswith("b"):
            return None
        pair.append(int(binding[1:]))
    if pair[0] == pair[1]:
        return None  # Never collapse the chord to Start alone.
    return pair[0], pair[1]


def profile_buttons(
    path: Path, guid: str, name: str, legacy: str | None, joystick_name: str | None = None,
    raw_names: Mapping[int, str] | None = None,
) -> tuple[int, int] | None:
    """Raw joystick buttons for the installer test. Raise LookupError before first mapping."""
    profile = _profile(path, guid, joystick_name, name)
    if profile is None:
        return None
    inherited = _inherit_preset(profile, legacy, raw_names)
    return _buttons(profile, "select" if inherited and legacy == "back-start" else "hotkey")


def _overrides(text: str) -> dict[str, str] | None:
    result: dict[str, str] = {}
    if text:
        for entry in text.split(","):
            key, _, binding = entry.partition("=")
            if key not in ACTIONS or key in result:
                return None
            if binding != "off" and (
                not re.fullmatch(r"b(0|[1-9][0-9]{0,2})", binding) or int(binding[1:]) > 255
            ):
                return None
            result[key] = binding
    return result


def launch_hotkeys(path: Path, controller: ControllerDevice, preset: str, *, external: bool) -> dict[str, str] | None:
    """Resolve physical P1 bindings without ever editing the controller file.

    None preserves compatibility mode, {} explicitly disables controller
    shortcuts. The profile's opt-in flag is per pad, never a global migration.
    """
    try:
        profile = _profile(path, controller.guid, controller.joystick_name, controller.real_name, controller.name)
    except LookupError:
        return None
    if profile is None:
        return {}
    raw_names = raw_button_names(controller.mapping)
    inherited = _inherit_preset(profile, preset, raw_names)
    if inherited and external:
        # External emulators historically used the physical Back/Guide and
        # Start regardless of the ES mapping. Preserve that until explicit edit.
        return None
    pair = _buttons(profile, "select" if inherited and preset == "back-start" else "hotkey")
    if pair is None or max(pair) >= controller.buttons:
        return None if inherited else {}
    bindings = {"modifier": f"b{pair[0]}", "start": f"b{pair[1]}"}
    custom = _overrides(profile.get("embercadeActions", ""))
    if custom is None:
        return bindings
    # Custom shortcuts win over defaults. Reject collisions after a controller
    # remap, especially collisions between save, load and exit.
    for action in sorted(ACTIONS, key=lambda key: key not in custom):
        binding = custom.get(action) or _binding(profile.find(f"input[@name='{ACTIONS[action]}']"))
        if binding is None or binding == "off" or binding in bindings.values():
            continue
        if binding.startswith("b") and int(binding[1:]) >= controller.buttons:
            continue
        if binding.startswith("h") and int(binding[1:].split(".")[0]) >= controller.hats:
            continue
        if binding[0] in "+-" and int(binding[2:]) >= controller.axes:
            continue
        bindings[action] = binding
    return bindings
