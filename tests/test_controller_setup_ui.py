"""Controller-page decisions use mocked backends and never touch host drivers."""
import ctypes
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from embercade.first_run_ui import Gamepad, Wizard


class FakePad:
    def __init__(self):
        self.previous = set()
        self.pressed = set()
        self.controller = object()
        self.generation = 1
        self.name = "Synthetic controller"
        self.joystick_name = "Synthetic joystick"
        self.guid = "11" * 16
        self.raw_count = 21
        self.raw_names = {1: "b", 6: "start", 8: "rightstick"}
        self.raw = set()

    def raw_pressed(self):
        return self.raw

    def sample(self, pressed, *, connected=True, generation=None):
        self.pressed = set(pressed)
        self.controller = object() if connected else None
        if generation is not None:
            self.generation = generation

    def poll(self):
        pressed = self.pressed if self.controller else set()
        edges = pressed - self.previous
        self.previous = set(pressed)
        return edges

    def close(self):
        self.controller = None


REPORT = {"driver_present": True, "shift_disabled": False, "can_enable": True,
          "can_undo": False, "devices": [{"name": "Synthetic controller"}], "code": "ready"}


class ControllerSetupUiTests(unittest.TestCase):
    def setUp(self):
        status = patch("embercade.first_run_ui.controller_compat.status", return_value=dict(REPORT))
        apply = patch("embercade.first_run_ui.controller_compat.apply",
                      side_effect=AssertionError("host adjustment forbidden in UI test"))
        self.status, self.apply = status.start(), apply.start()
        self.addCleanup(status.stop)
        self.addCleanup(apply.stop)
        self.wizard = Wizard.__new__(Wizard)
        self.wizard.language = "en"
        self.wizard.page = "controller"
        self.wizard.busy = False
        self.wizard.message_dialog = self.wizard.folder_dialog = None
        self.wizard.pad = FakePad()
        self.wizard.state = SimpleNamespace(config_path=Path("/synthetic/settings.toml"), exit_hotkey="back-start")
        self.wizard.controller_test_result = None
        self.wizard._render = Mock()
        self.wizard._run_arguments = Mock()
        self.wizard._question = Mock(return_value=False)
        self.wizard._message = Mock()
        self.wizard.window = Mock()
        self.wizard._go = Mock()

    def test_sdl_paddles_use_the_actual_binding_and_unmapped_raw_buttons_remain_testable(self):
        pad = Gamepad.__new__(Gamepad)
        pad.lib, pad.controller, pad.raw_names = Mock(), object(), {}
        pad.lib.SDL_JoystickName.return_value = b"Joystick name"
        pad.lib.SDL_JoystickNumButtons.return_value = 27
        def guid(_value, dest, _length):
            dest.value = b"1" * 32
        pad.lib.SDL_JoystickGetGUIDString.side_effect = guid
        mapping = ctypes.create_string_buffer(b"guid,name,paddle1:b20,paddle4:b18,start:b6,dpup:h0.1,")
        pad.lib.SDL_GameControllerMapping.return_value = ctypes.addressof(mapping)
        pad.lib.SDL_JoystickGetButton.side_effect = lambda joy, index: index in {6, 18, 26}
        pad._read_button_map(2)
        self.assertEqual(pad.guid, "1" * 32)
        self.assertEqual(pad.joystick_name, "Joystick name")
        self.assertEqual(pad.raw_names, {20: "paddle1", 18: "paddle4", 6: "start"})
        self.assertEqual(pad.raw_pressed(), {"b6", "b18", "b26"})
        pad.lib.SDL_free.assert_called_once_with(ctypes.addressof(mapping))

    def test_real_profile_replaces_the_fallback_in_the_exercise_only(self):
        with patch("embercade.first_run_ui.profile_buttons", return_value=(17, 6)) as profile:
            exercise = self.wizard._test_chord()
        self.assertEqual(profile.call_args.args[1:], (self.wizard.pad.guid, self.wizard.pad.name,
                                                      "back-start", self.wizard.pad.joystick_name,
                                                      self.wizard.pad.raw_names))
        self.assertEqual(exercise.hotkey, (17, 6))
        self.wizard.controller_test = exercise
        self.assertEqual(self.wizard._test_shortcut_label(), "Button 17 + Start")
        self.wizard.language = "de"
        self.assertEqual(self.wizard._test_shortcut_label(), "Taste 17 + Start")
        for binding, name in (("dpup", "↑"), ("leftstick", "L3"), ("rightshoulder", "R1")):
            self.wizard.pad.raw_names[17] = binding
            self.assertEqual(self.wizard._test_shortcut_label(), f"{name} + Start")
        for paddle in range(1, 5):
            self.wizard.pad.raw_names[17] = f"paddle{paddle}"
            self.assertEqual(self.wizard._test_shortcut_label(), f"Paddle {paddle} + Start")
        self.assertEqual(self.wizard.state.exit_hotkey, "back-start")
        self.wizard._run_arguments.assert_not_called()
        self.apply.assert_not_called()

    def test_missing_profile_can_probe_sdl_buttons_but_disabled_profile_never_falls_back(self):
        self.wizard.state.exit_hotkey = "auto"
        with patch("embercade.first_run_ui.profile_buttons", side_effect=LookupError):
            self.assertEqual(self.wizard._test_chord().hotkey, "back-start")
        for unavailable in (None, (55, 6)):
            with self.subTest(unavailable=unavailable), patch(
                    "embercade.first_run_ui.profile_buttons", return_value=unavailable):
                self.assertIsNone(self.wizard._test_chord())
        self.wizard._run_arguments.assert_not_called()

    def test_first_run_also_looks_up_the_bundled_profile(self):
        self.wizard.state.exit_hotkey = "auto"
        with patch.dict("os.environ", {"EMBERCADE_PROJECT_ROOT": "/example"}), patch(
                "embercade.first_run_ui.profile_buttons", side_effect=[LookupError(), (8, 6)]) as lookup:
            self.wizard.controller_test = self.wizard._test_chord()
        self.assertEqual(self.wizard._test_shortcut_label(), "R3 + Start")
        self.assertEqual(lookup.call_args.args[0], Path("/example/resources/emulationstation/es_input.cfg"))
        self.assertIsNone(lookup.call_args.args[3])

    def test_refusing_driver_confirmation_never_calls_backend(self):
        for operation in ("enable", "undo"):
            with self.subTest(operation=operation):
                self.wizard._adjust_controller(operation)
                self.assertFalse(self.wizard.busy)
                self.wizard.window.set_sensitive.assert_not_called()
                self.apply.assert_not_called()
        self.assertEqual(self.wizard._question.call_count, 2)

    def test_busy_or_modal_state_does_not_open_another_driver_confirmation(self):
        for busy, modal in ((True, None), (False, object())):
            self.wizard.busy, self.wizard.message_dialog = busy, modal
            self.wizard._adjust_controller("enable")
        self.wizard._question.assert_not_called()
        self.apply.assert_not_called()

    def test_pending_reconnect_reports_need_for_live_retest(self):
        self.wizard.busy = True
        self.wizard._controller_adjusted({"ok": False, "code": "reconnect_pending"})
        self.assertFalse(self.wizard.busy)
        self.assertTrue(self.wizard._controller_release_pending)
        self.wizard._go.assert_called_once_with("controller")
        self.assertIn("has not reconnected", self.wizard._message.call_args.args[1])
        self.assertTrue(self.wizard._message.call_args.kwargs["error"])

    def test_remaining_tick_edges_do_not_reactivate_button_after_modal_returns(self):
        class Button:
            def get_ancestor(button, kind):
                return None
            def clicked(button):
                clicked()
                self.wizard._controller_release_pending = True
            def get_toplevel(button):
                return self.wizard.window
        self.wizard.Gtk = SimpleNamespace(Button=Button, CheckButton=type("Check", (), {}),
                                         ComboBox=type("Combo", (), {}))
        self.wizard.GLib = SimpleNamespace(idle_add=Mock())
        clicked = Mock()
        self.wizard.window.get_focus.return_value = Button()
        self.wizard.pad.sample({"a", "start"})
        self.wizard._poll_gamepad()
        clicked.assert_not_called()
        self.wizard.GLib.idle_add.assert_called_once()
        callback, focused = self.wizard.GLib.idle_add.call_args.args
        self.assertFalse(callback(focused))
        clicked.assert_called_once_with()
        self.assertTrue(self.wizard._controller_release_pending)

    def test_reconnect_invalidates_previous_result_and_its_visible_status(self):
        self.wizard.controller_test_result = ("back-start", 1)
        self.wizard.controller_test_summary = Mock()
        self.wizard.pad.sample(set(), generation=2)
        self.wizard._poll_gamepad()
        self.assertIsNone(self.wizard.controller_test_result)
        self.wizard.controller_test_summary.set_text.assert_called_once_with(
            "The exit combination has not been tested in this session.")


if __name__ == "__main__":
    unittest.main()
