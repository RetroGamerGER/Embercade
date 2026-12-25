"""Launch-scoped configured controller chord to desktop-window exit bridge."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from threading import Event, Thread
from time import monotonic
from typing import Any, Callable, Iterator, Mapping
import logging
import os
import select
import sys

from embercade.controller import ControllerDevice
from embercade.exit_hotkey import ExitHotkey, EXIT_HOTKEYS


SDL_CONTROLLER_BUTTON_BACK = 4
SDL_CONTROLLER_BUTTON_GUIDE = 5
SDL_CONTROLLER_BUTTON_START = 6

_logger = logging.getLogger(__name__)
_STEAM_VIRTUAL_GAMEPAD = (0x28DE, 0x11FF)
_INPUT_SYSFS = Path("/sys/class/input")
_RETRY_SECONDS = 0.5


class ControllerExitError(RuntimeError):
    """The temporary controller-to-window exit bridge could not start."""


def load_host_evdev() -> object:
    """Load host evdev without exposing every host package to the runtime."""
    try:
        return import_module("evdev")
    except ImportError as direct_error:
        host_packages = (
            Path(sys.base_prefix)
            / "lib"
            / f"python{sys.version_info.major}.{sys.version_info.minor}"
            / "site-packages"
        )
        if not host_packages.is_dir():
            raise direct_error
        value = str(host_packages)
        sys.path.insert(0, value)
        try:
            return import_module("evdev")
        except ImportError as host_error:
            raise direct_error from host_error
        finally:
            if sys.path[:1] == [value]:
                del sys.path[0]


def _exit_chord_pressed(
    sdl: object, handle: object, exit_button: int = SDL_CONTROLLER_BUTTON_BACK
) -> bool:
    """Refresh SDL's snapshot before reading the two controller buttons."""
    sdl.SDL_GameControllerUpdate()
    return bool(
        sdl.SDL_GameControllerGetButton(handle, exit_button)
        and sdl.SDL_GameControllerGetButton(handle, SDL_CONTROLLER_BUTTON_START)
    )


def _emit_alt_f4(keyboard: object, ecodes: object) -> None:
    keyboard.write(ecodes.EV_KEY, ecodes.KEY_LEFTALT, 1)
    keyboard.write(ecodes.EV_KEY, ecodes.KEY_F4, 1)
    keyboard.syn()
    keyboard.write(ecodes.EV_KEY, ecodes.KEY_F4, 0)
    keyboard.write(ecodes.EV_KEY, ecodes.KEY_LEFTALT, 0)
    keyboard.syn()


def _evdev_exit_button_codes(ecodes: object, hotkey: ExitHotkey) -> tuple[int, int]:
    exit_button = (
        ecodes.BTN_MODE
        if hotkey.sdl_button == SDL_CONTROLLER_BUTTON_GUIDE
        else ecodes.BTN_SELECT
    )
    return exit_button, ecodes.BTN_START


# Steam's virtual pad can have a different button order, or no paddles at
# all. Only forward known SDL button identities, never a physical index.
_FORWARDED_KEYS = {
    "a": "BTN_SOUTH", "b": "BTN_EAST", "x": "BTN_NORTH", "y": "BTN_WEST",
    "start": "BTN_START", "guide": "BTN_MODE", "back": "BTN_SELECT",
    "leftstick": "BTN_THUMBL", "rightstick": "BTN_THUMBR",
    "leftshoulder": "BTN_TL", "rightshoulder": "BTN_TR",
}


def forwarded_chord(controller: ControllerDevice, bindings: Mapping[str, str]) -> str:
    fields = dict(item.split(":", 1) for item in controller.mapping.split(",")[2:] if ":" in item)
    names = []
    for role in ("modifier", "start"):
        matched = [name for name in _FORWARDED_KEYS if fields.get(name) == bindings.get(role, "")]
        if len(matched) != 1:
            return "off"
        names.append(matched[0])
    return ",".join(names) if names[0] != names[1] else "off"


def _forwarded_codes(ecodes: Any, chord: str) -> set[int]:
    names = chord.split(",")
    if len(names) != 2 or not all(name in _FORWARDED_KEYS for name in names):
        return set()
    codes = {getattr(ecodes, _FORWARDED_KEYS[name]) for name in names}
    return codes if len(codes) == 2 else set()


def _physical_codes(device: Any, ecodes: Any, count: int, pair: tuple[int, int]) -> set[int]:
    # The Linux SDL joystick backend enumerates BTN_JOYSTICK and above
    # before lower keys. KDE's paddle labels are logical, not evdev indices.
    keys = sorted(device.capabilities().get(ecodes.EV_KEY, ()),
                  key=lambda code: (code < ecodes.BTN_JOYSTICK, code))
    if len(keys) != count or len(set(pair)) != 2 or min(pair) < 0 or max(pair) >= count:
        raise ControllerExitError("Controller button layout changed. Check Player 1 in Controller Settings.")
    return {keys[index] for index in pair}


def _steam_virtual_gamepad_paths(
    evdev: object,
    environment: Mapping[str, str],
) -> tuple[Path, ...]:
    """Find Steam's forwarded Xbox pad only inside a Steam/Gamescope session."""
    if not (
        environment.get("SteamAppId")
        or environment.get("GAMESCOPE_WAYLAND_DISPLAY")
    ):
        return ()
    result: list[Path] = []
    for candidate in evdev.list_devices():
        try:
            device = evdev.InputDevice(candidate)
        except OSError:
            continue
        try:
            identity = (device.info.vendor, device.info.product)
            if identity == _STEAM_VIRTUAL_GAMEPAD:
                result.append(Path(candidate))
        finally:
            device.close()
    return tuple(result)


@dataclass(frozen=True)
class _PadIdentity:
    """Keep the live evdev identity for this launch only, never the event number."""

    name: str
    info: Any
    uniq: str
    phys: str

    @classmethod
    def from_device(cls, device: Any) -> _PadIdentity:
        return cls(device.name, device.info, device.uniq or "", device.phys or "")

    def replacement(self, evdev: Any) -> Any | None:
        # A model name or VID:PID alone can just as easily belong to player 2.
        # On Bluetooth the physical path may identify only the adapter.
        if not self.uniq and (not self.phys or self.info.bustype == evdev.ecodes.BUS_BLUETOOTH):
            return None
        candidates = []
        for node in _INPUT_SYSFS.glob("event*"):
            directory = node / "device"
            try:
                if all(
                    (directory / key).read_text(errors="replace").rstrip("\n") == value
                    for key, value in (("name", self.name), ("uniq", self.uniq), ("phys", self.phys))
                ):
                    candidates.append(node.name)
            except OSError:
                continue
        if len(candidates) != 1:
            return None
        # The device may have been replaced again between the scan and open.
        device = evdev.InputDevice(f"/dev/input/{candidates[0]}")
        if self == self.from_device(device):
            return device
        device.close()
        return None


@dataclass
class _ExitPad:
    identity: _PadIdentity
    device: Any | None = None
    held: set[int] = field(default_factory=set)
    armed: bool = False
    syncing: bool = False
    buttons: set[int] = field(default_factory=set)

    def _snapshot(self, device: Any, buttons: set[int]) -> None:
        self.held = buttons.intersection(device.active_keys())
        self.armed = not self.held
        self.syncing = False

    def connect(self, device: Any, buttons: set[int]) -> None:
        try:
            self._snapshot(device, buttons)
        except OSError:
            device.close()
            raise
        self.buttons = buttons
        self.device = device

    def disconnect(self) -> None:
        if self.device is not None:
            self.device.close()
            self.device = None
        self.held.clear()
        self.armed = False

    def pressed(self, buttons: set[int], ecodes: Any) -> bool:
        for event in self.device.read():
            if event.type == ecodes.EV_SYN:
                # The evdev queue overflowed. Discard the incomplete frame,
                # including any missed releases, then re-arm as on reconnect.
                if event.code == ecodes.SYN_DROPPED:
                    self.syncing = True
                elif self.syncing and event.code == ecodes.SYN_REPORT:
                    self._snapshot(self.device, buttons)
                continue
            if self.syncing or event.type != ecodes.EV_KEY or event.code not in buttons:
                continue
            if event.value == 0:
                self.held.discard(event.code)
                if not self.held:
                    self.armed = True
            elif event.value == 1:
                self.held.add(event.code)
                if self.armed and self.held == buttons:
                    return True
        return False


def _watch_chord(
    pads: list[_ExitPad], evdev: Any, stop: Event, on_exit: Callable[[], None]
) -> None:
    poller = select.poll()
    active = {pad.device.fd: pad for pad in pads}
    for fd in active:
        poller.register(fd, select.POLLIN)
    next_retry = 0.0
    while not stop.is_set():
        if len(active) < len(pads) and monotonic() >= next_retry:
            next_retry = monotonic() + _RETRY_SECONDS
            for pad in pads:
                if pad.device is None:
                    try:
                        replacement = pad.identity.replacement(evdev)
                        if replacement is not None:
                            pad.connect(replacement, pad.buttons)
                            active[replacement.fd] = pad
                            poller.register(replacement.fd, select.POLLIN)
                    except OSError:
                        continue  # Device still disappearing or permissions not ready.
        if not active:
            stop.wait(_RETRY_SECONDS)
            continue
        for fd, flags in poller.poll(50):
            pad = active[fd]
            if not flags & (select.POLLERR | select.POLLHUP | select.POLLNVAL):
                try:
                    pressed = pad.pressed(pad.buttons, evdev.ecodes)
                except BlockingIOError:
                    continue
                except OSError:
                    pass
                else:
                    if pressed and not stop.is_set():
                        on_exit()
                        return
                    continue
            poller.unregister(fd)
            del active[fd]
            pad.disconnect()


def _open_forwarded_pad(
    evdev: Any, environment: Mapping[str, str], buttons: set[int], primary: Path | None = None,
) -> _ExitPad | None:
    paths = _steam_virtual_gamepad_paths(evdev, environment)
    if len(paths) != 1 or paths[0] == primary:
        return None
    device = evdev.InputDevice(str(paths[0]))
    if (device.info.vendor, device.info.product) != _STEAM_VIRTUAL_GAMEPAD:
        device.close()
        return None
    pad = _ExitPad(_PadIdentity.from_device(device))
    pad.connect(device, buttons)
    return pad


def watch_forwarded_exit(
    environment: Mapping[str, str], stop: Event, on_exit: Callable[[], None], evdev: Any = None,
) -> None:
    """Apply the same P1 and button rules in the external provider process."""
    if evdev is None:
        evdev = load_host_evdev()
    hotkey = EXIT_HOTKEYS.get(environment.get("EMBERCADE_EXIT_HOTKEY", ""), EXIT_HOTKEYS["back-start"])
    forwarded = environment.get("EMBERCADE_FORWARDED_EXIT")
    buttons = (_forwarded_codes(evdev.ecodes, forwarded) if forwarded is not None
               else set(_evdev_exit_button_codes(evdev.ecodes, hotkey)))
    if not buttons:
        return
    pad = _open_forwarded_pad(evdev, environment, buttons)
    if pad is not None:
        try:
            _watch_chord([pad], evdev, stop, on_exit)
        finally:
            pad.disconnect()


@contextmanager
def controller_exit_bridge(
    controller: ControllerDevice,
    *,
    emulator: str = "emulator",
    hotkey: ExitHotkey = EXIT_HOTKEYS["back-start"],
    raw_buttons: tuple[int, int] | None = None,
    forwarded_chord: str | None = None,
    on_exit: Callable[[], None] | None = None,
) -> Iterator[None]:
    """Translate one live configured chord edge to a launch-scoped exit action."""
    pads: list[_ExitPad] = []
    keyboard = None
    thread = None
    stop = Event()
    try:
        try:
            evdev = load_host_evdev()
            ecodes = evdev.ecodes
            buttons = set(_evdev_exit_button_codes(ecodes, hotkey))

            device = evdev.InputDevice(str(controller.device_path))
            if raw_buttons is not None:
                try:
                    buttons = _physical_codes(device, ecodes, controller.buttons, raw_buttons)
                except (ControllerExitError, OSError):
                    device.close()
                    raise
            pad = _ExitPad(_PadIdentity.from_device(device))
            pad.connect(device, buttons)
            pads.append(pad)
            if controller.real_name and pads[0].identity.name.strip() != controller.real_name:
                raise OSError("Player 1 changed during launch")
            # Steam can consume all events on the physical node. Only a
            # single forwarded gamepad is unambiguous in the virtual stream.
            try:
                virtual = (_forwarded_codes(ecodes, forwarded_chord)
                           if forwarded_chord is not None else buttons)
                forwarded = (_open_forwarded_pad(evdev, os.environ, virtual, controller.device_path)
                             if virtual else None)
                if forwarded is not None:
                    pads.append(forwarded)
            except OSError as error:
                _logger.warning("Cannot open Steam virtual gamepad: %s", error)

            if on_exit is None:
                keyboard = evdev.UInput(
                    {ecodes.EV_KEY: [ecodes.KEY_LEFTALT, ecodes.KEY_F4]},
                    name=f"Embercade {emulator.upper()} Exit",
                )
                def emit_exit() -> None:
                    _emit_alt_f4(keyboard, ecodes)

                on_exit = emit_exit

            thread = Thread(
                target=_watch_chord, args=(pads, evdev, stop, on_exit),
                name=f"embercade-{emulator}-exit", daemon=True,
            )
            thread.start()
        except (ImportError, OSError, RuntimeError) as error:
            raise ControllerExitError(
                f"Cannot start the {emulator} exit bridge for {controller.device_path}: {error}"
            ) from error
        yield
    finally:
        stop.set()
        if thread is not None and thread.ident is not None:
            thread.join()
        if keyboard is not None:
            keyboard.close()
        for pad in pads:
            pad.disconnect()
