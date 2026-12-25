"""Drive the launch-scoped exit bridge with real pollable descriptors and fake pads."""

from dataclasses import replace
import errno
import os
from pathlib import Path
import signal
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from embercade import controller_exit as bridge
from embercade.controller import ControllerDevice
from embercade.exit_hotkey import EXIT_HOTKEYS
from embercade.launcher import LaunchError, LaunchPlan, run_launch


_CODES = SimpleNamespace(
    EV_KEY=1, EV_SYN=0, SYN_DROPPED=3, SYN_REPORT=0,
    BTN_START=315, BTN_SELECT=314, BTN_MODE=316, BUS_BLUETOOTH=5, BTN_JOYSTICK=288,
)
_BACK = _CODES.BTN_SELECT
_GUIDE = _CODES.BTN_MODE
_START = _CODES.BTN_START


class _Device:
    def __init__(self, *, uniq="first", phys="port", held=(), steam=False):
        self.name = "same model"
        self.uniq = uniq
        self.phys = phys
        self.info = SimpleNamespace(
            bustype=3, vendor=0x28DE if steam else 1, product=0x11FF if steam else 2
        )
        self.fd, self.writer = os.pipe()
        self.held = held
        self.opened = Event()
        self.closed = Event()
        self.processed = Event()

    def active_keys(self):
        self.opened.set()
        return self.held

    def send(self, code, value=1):
        self.processed.clear()
        os.write(self.writer, bytes([code - 300, value]))
        if not self.processed.wait(2):
            raise AssertionError("The controller watcher did not consume the event")

    def read(self):
        code, value = os.read(self.fd, 2)
        try:
            if code == 0:
                raise OSError(errno.ENODEV, "simulated disconnect")
            yield SimpleNamespace(type=_CODES.EV_KEY, code=code + 300, value=value)
        finally:
            self.processed.set()

    def hangup(self):
        if self.writer >= 0:
            writer = self.writer
            self.writer = -1
            os.close(writer)

    def close(self):
        if not self.closed.is_set():
            os.close(self.fd)
            self.closed.set()
        self.hangup()


class ControllerReconnectTests(unittest.TestCase):
    def setUp(self):
        self.sysfs = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(bridge, "_INPUT_SYSFS", self.sysfs))
        self.enterContext(patch.object(bridge, "_RETRY_SECONDS", 0.02))
        self.forwarded = self.enterContext(
            patch.object(bridge, "_steam_virtual_gamepad_paths", return_value=())
        )
        self.pads = {}
        self.evdev = SimpleNamespace(ecodes=_CODES, InputDevice=Mock(side_effect=self.pads.__getitem__))
        self.enterContext(patch.object(bridge, "load_host_evdev", return_value=self.evdev))
        self.controller = ControllerDevice(
            1, "0" * 32, "SDL controller", Path("/dev/input/event1"), 10, 1, 6, "",
            real_name="same model",
        )
        self.requested = Event()

    def add_pad(self, number, **kwargs):
        pad = _Device(**kwargs)
        self.addCleanup(pad.close)
        self.pads[f"/dev/input/event{number}"] = pad
        return pad

    def publish(self, number, pad):
        directory = self.sysfs / f"event{number}/device"
        directory.mkdir(parents=True)
        for attribute in ("name", "phys", "uniq"):
            (directory / attribute).write_text(getattr(pad, attribute) + "\n")

    def plan(self, system):
        return LaunchPlan(("fixture",), {}, Path("fixture"), None, Path("sample.iso"),
                          self.controller, (self.controller,), system=system)

    def test_paddle_four_exits_only_the_child_with_the_selected_p1_buttons(self):
        for system in ("ps3", "ps4", "xbox", "xbox360"):
            with self.subTest(system=system):
                primary = self.add_pad(1)
                # Additional lower key codes follow the joystick slots in SDL.
                keys = [167, 304, 305, 307, 308, 310, 311, 314, 315, 316,
                        317, 318, 321, 322, 323, 324, 325]
                primary.capabilities = lambda: {_CODES.EV_KEY: keys}
                plan = replace(self.plan(system), controller=replace(self.controller, buttons=17),
                               controller_hotkeys={"modifier": "b13", "start": "b7"},
                               environment={"EMBERCADE_FORWARDED_EXIT": "off"})
                process = Mock()
                process.poll.side_effect = [None, None, 0]
                process.wait.return_value = 0

                def start(*args, **kwargs):
                    for key in (_BACK, _GUIDE, 322):
                        primary.send(key)
                        primary.send(_START)
                        primary.send(key, 0)
                        primary.send(_START, 0)
                    primary.send(323)
                    primary.send(_START)
                    return process

                with patch("embercade.launcher.subprocess.Popen", side_effect=start):
                    self.assertEqual(run_launch(plan), 0)
                process.send_signal.assert_called_once_with(signal.SIGINT)
                self.assertTrue(primary.closed.is_set())
                self.forwarded.assert_not_called()

    def test_deliberately_disabled_profile_does_not_watch_external_gamepad(self):
        plan = replace(self.plan("ps4"), controller_hotkeys={})
        with patch("embercade.launcher.subprocess.run", return_value=SimpleNamespace(returncode=0)):
            self.assertEqual(run_launch(plan), 0)
        self.evdev.InputDevice.assert_not_called()

    def test_virtual_and_physical_pad_track_different_button_codes_without_mixing(self):
        primary = self.add_pad(1)
        primary.capabilities = lambda: {_CODES.EV_KEY: [304, 305, 307, 308, 310, 311, 314, 315, 316, 323]}
        steam = self.add_pad(2, steam=True, uniq="valve")
        self.forwarded.return_value = (Path("/dev/input/event2"),)
        with bridge.controller_exit_bridge(self.controller, raw_buttons=(9, 7),
                                           forwarded_chord="back,start", on_exit=self.requested.set):
            primary.send(323)
            steam.send(_START)
            self.assertFalse(self.requested.is_set())
            steam.send(_BACK)
            self.assertTrue(self.requested.wait(2))

    def test_device_lost_before_start_never_spawns_a_child(self):
        self.evdev.InputDevice.side_effect = FileNotFoundError("unplugged")
        for system in ("ps3", "ps4", "xbox", "xbox360"):
            with self.subTest(system=system), patch("embercade.launcher.subprocess.Popen") as popen:
                with self.assertRaises(LaunchError) as raised:
                    run_launch(self.plan(system))
                self.assertEqual(raised.exception.reason, "controller")
                popen.assert_not_called()

    def test_opened_node_reassigned_before_launch_is_rejected(self):
        pad = self.add_pad(1)
        pad.name = "another controller"
        with patch("embercade.launcher.subprocess.Popen") as popen:
            with self.assertRaises(LaunchError):
                run_launch(self.plan("ps3"))
            popen.assert_not_called()
        self.assertTrue(pad.closed.is_set())

    def test_child_start_error_closes_input(self):
        pad = self.add_pad(1)
        with patch("embercade.launcher.subprocess.Popen", side_effect=FileNotFoundError("launcher")):
            with self.assertRaises(FileNotFoundError):
                run_launch(self.plan("ps3"))
        self.assertTrue(pad.opened.is_set())
        self.assertTrue(pad.closed.is_set())

    def test_early_exit_targets_the_launched_child_and_waits_for_cleanup(self):
        pad = self.add_pad(1)
        process = Mock()
        process.poll.side_effect = [None, None, 0]
        process.wait.return_value = 0

        def start(*args, **kwargs):
            self.assertTrue(pad.opened.is_set())
            pad.send(_BACK)
            pad.send(_START)
            return process

        with patch("embercade.launcher.subprocess.Popen", side_effect=start):
            self.assertEqual(run_launch(self.plan("ps3")), 0)
        process.send_signal.assert_called_once_with(signal.SIGINT)
        process.wait.assert_called_once_with()
        self.assertTrue(pad.closed.is_set())

    def test_hot_unplug_new_path_and_fresh_chord_for_both_presets(self):
        for preset, button in (("back-start", _BACK), ("guide-start", _GUIDE)):
            with self.subTest(preset=preset), tempfile.TemporaryDirectory() as root:
                self.sysfs = Path(root)
                self.enterContext(patch.object(bridge, "_INPUT_SYSFS", self.sysfs))
                self.requested.clear()
                old = self.add_pad(1)
                other = self.add_pad(2, uniq="second")
                self.publish(2, other)
                replacement = self.add_pad(3, held=(_START,))
                with bridge.controller_exit_bridge(
                    self.controller, hotkey=EXIT_HOTKEYS[preset], on_exit=self.requested.set
                ):
                    old.send(button)
                    old.hangup()
                    self.assertTrue(old.closed.wait(2))
                    self.publish(3, replacement)
                    self.assertTrue(replacement.opened.wait(2))
                    self.assertFalse(other.opened.is_set())
                    replacement.send(button)
                    replacement.send(_START, 2)  # Kernel repeat, not a fresh press.
                    self.assertFalse(self.requested.is_set())
                    replacement.send(_START, 0)
                    replacement.send(button, 0)
                    replacement.send(_START)
                    replacement.send(_GUIDE if button == _BACK else _BACK)
                    self.assertFalse(self.requested.is_set())
                    replacement.send(button)
                    self.assertTrue(self.requested.wait(2))
                self.assertTrue(replacement.closed.is_set())

    def test_dropped_events_ignore_partial_frame_then_read_current_state(self):
        device = self.add_pad(1)
        pad = bridge._ExitPad(bridge._PadIdentity.from_device(device))
        buttons = {_START, _BACK}
        pad.connect(device, buttons)

        def syn(code):
            return SimpleNamespace(type=_CODES.EV_SYN, code=code)

        def key(code, value=1):
            return SimpleNamespace(type=_CODES.EV_KEY, code=code, value=value)

        device.read = Mock(side_effect=[
            [key(_BACK), syn(_CODES.SYN_DROPPED)],
            [key(_START), syn(_CODES.SYN_REPORT), key(_START)],
            [syn(_CODES.SYN_DROPPED), syn(_CODES.SYN_REPORT), key(_START)],
            [key(_START, 0), key(_BACK, 0), key(_BACK), key(_START)],
        ])
        self.assertFalse(pad.pressed(buttons, _CODES))
        self.assertFalse(pad.pressed(buttons, _CODES))
        device.held = (_BACK,)
        self.assertFalse(pad.pressed(buttons, _CODES))
        self.assertTrue(pad.pressed(buttons, _CODES))

    def test_steam_input_survives_a_read_error_without_inheriting_p1_buttons(self):
        primary = self.add_pad(1)
        steam = self.add_pad(2, steam=True, uniq="valve")
        self.forwarded.return_value = (Path("/dev/input/event2"),)
        with bridge.controller_exit_bridge(self.controller, on_exit=self.requested.set):
            primary.send(_BACK)
            primary.send(300)  # Disconnect during read.
            self.assertTrue(primary.closed.wait(2))
            steam.send(_START)
            self.assertFalse(self.requested.is_set())
            steam.send(_BACK)
            self.assertTrue(self.requested.wait(2))
        self.assertTrue(steam.closed.is_set())

    def test_multiple_forwarded_devices_do_not_grant_p2_an_exit_chord(self):
        self.add_pad(1)
        self.forwarded.return_value = (Path("/dev/input/event2"), Path("/dev/input/event3"))
        with bridge.controller_exit_bridge(self.controller, on_exit=self.requested.set):
            self.evdev.InputDevice.assert_called_once_with(str(self.controller.device_path))

    def test_ambiguous_or_missing_identity_never_falls_back_to_first_matching_model(self):
        pad = self.add_pad(1)
        self.publish(2, pad)
        self.publish(3, pad)
        self.assertIsNone(bridge._PadIdentity.from_device(pad).replacement(self.evdev))
        pad.uniq = ""
        pad.info.bustype = _CODES.BUS_BLUETOOTH
        self.publish(4, pad)
        self.assertIsNone(bridge._PadIdentity.from_device(pad).replacement(self.evdev))
        pad.phys = ""
        self.publish(5, pad)
        self.assertIsNone(bridge._PadIdentity.from_device(pad).replacement(self.evdev))
        self.evdev.InputDevice.assert_not_called()

    def test_replacement_is_verified_again_after_open(self):
        pad = self.add_pad(1, uniq="")
        self.publish(2, pad)
        other = self.add_pad(2, uniq="", phys="different USB port")
        self.assertIsNone(bridge._PadIdentity.from_device(pad).replacement(self.evdev))
        self.assertTrue(other.closed.is_set())
