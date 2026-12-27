"""Desktop hotkey generation for the prepared Batocera runtime, without starting emulators."""

import asyncio
from configparser import ConfigParser
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch


class _Config(dict):
    use_guns = False
    use_wheels = False

    def get_bool(self, key, default=False, return_values=(True, False)):
        return return_values[0 if self.get(key, default) else 1]


class HotkeyGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        project = Path(__file__).resolve().parents[1]
        packages = next((project / ".work/runtime/venv/lib").glob("python*/site-packages"), None)
        if packages is None:
            raise unittest.SkipTest("Prepare the pinned emulator runtime first")
        cls.enterClassContext(patch.object(sys, "path", [str(packages), *sys.path]))
        cls.enterClassContext(patch.dict(sys.modules))
        from batocera_launch.devices import controller, desktop_hotkeys
        from batocera_launch_dolphin import emulator as dolphin
        from batocera_launch_pcsx2 import emulator as pcsx2
        from configgen.generators.libretro import libretroControllers

        cls.pad_api = controller
        cls.hotkeys = desktop_hotkeys
        cls.dolphin = dolphin
        cls.ps2 = pcsx2
        cls.retroarch = libretroControllers

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {
            "EMBERCADE_DESKTOP": "1", "EMBERCADE_PCSX2_BIOS_DIR": str(self.home / "bios"),
        }))
        self.enterContext(patch.object(self.ps2, "CACHE", self.home / "cache"))
        self.enterContext(patch.object(self.ps2, "get_vulkan_info", AsyncMock(return_value=None)))
        inputs = {}
        for name, kind, number, value in [
            ("hotkey", "button", 5, 1), ("select", "button", 4, 1), ("start", "button", 6, 1),
            ("b", "button", 0, 1), ("a", "button", 1, 1), ("x", "button", 3, 1), ("y", "button", 2, 1),
            ("r3", "button", 8, 1), ("pageup", "button", 9, 1),
            ("up", "hat", 0, 1), ("right", "hat", 0, 2), ("down", "hat", 0, 4), ("left", "hat", 0, 8),
            ("l2", "axis", 2, 1), ("r2", "axis", 5, -1),
        ]:
            inputs[name] = self.pad_api.Input(name=name, type=kind, id=str(number), value=str(value))
        self.pad = self.pad_api.Controller(
            name="Pad", real_name="Pad", type="joystick", device_path="test", button_count=17,
            axis_count=6, hat_count=1, guid="03000000111100002222000000010000", index=3, player_number=1,
            inputs_=inputs,
        )
        self.layout = {
            "modifier": "b4", "start": "b6", "save": "b2", "load": "b3", "menu": "b0",
            "slot_next": "h0.1", "slot_prev": "h0.4", "fast_forward": "h0.2", "rewind": "h0.8",
            "screenshot": "b8", "disk_eject": "b9", "disk_prev": "+a2", "disk_next": "-a5",
        }
        self._profile()

    def _profile(self, **changes):
        os.environ["EMBERCADE_HOTKEYS"] = json.dumps(self.layout | changes)
        return self.hotkeys.profile(self.pad)

    def _retro(self):
        values = {}
        self.retroarch.writeHotKeyConfig(SimpleNamespace(save=values.__setitem__), [self.pad])
        return values

    def _ini(self):
        emulator = SimpleNamespace(
            config_dir=self.home, config=_Config(), metadata={}, guns=[], wheels={},
            roms_dir=self.home / "roms", _wheel_type="", _use_emulator_wheels=False,
            controllers=[self.pad],
        )
        asyncio.run(self.ps2.Pcsx2._configure_ini(emulator))
        ini = ConfigParser(interpolation=None)
        ini.read(self.home / "inis" / "PCSX2.ini")
        return ini

    def test_retroarch_standard_layout_uses_sdl_buttons_and_signed_triggers(self):
        values = self._retro()
        for key, number in {
            "enable_hotkey": "4", "exit_emulator": "6", "menu_toggle": "0", "save_state": "2",
            "load_state": "3", "state_slot_increase": "11", "state_slot_decrease": "12",
            "rewind": "13", "hold_fast_forward": "14", "screenshot": "8", "disk_eject_toggle": "9",
        }.items():
            self.assertEqual(values[f"input_{key}_btn"], number)
        self.assertEqual(values["input_disk_prev_axis"], "+4")
        self.assertEqual(values["input_disk_next_axis"], "+5")
        self.assertEqual(values["input_quit_gamepad_combo"], "0")
        self.assertEqual(values["input_hotkey_follows_player1"], "false")

    def test_four_extra_buttons_get_distinct_sdl_bindings_only_for_matching_guid(self):
        self._profile(save="b12", load="b11", menu="b14", screenshot="b13")
        twin = self.pad.replace(index=0, player_number=2)
        other = self.pad.replace(index=1, player_number=3, guid="1" * 32)
        original = self.pad_api.generate_sdl_game_controller_config([self.pad, twin, other])
        config = self.hotkeys.with_extra_buttons(original, self.pad)
        lines = config.splitlines()
        self.assertEqual(lines[0], lines[1])
        self.assertEqual(lines[2], original.splitlines()[2])
        self.assertIn("paddle1:b14,paddle2:b12,paddle3:b11,paddle4:b13,", lines[0])
        self.assertIn("a:b0,", lines[0])
        self.assertIn("lefttrigger:a2,", lines[0])
        self.assertIsNone(self.hotkeys.profile(other).get("modifier"))
        values = self._retro()
        self.assertEqual(values["input_menu_toggle_btn"], "16")
        self.assertEqual(values["input_save_state_btn"], "17")
        self.assertEqual(values["input_load_state_btn"], "18")
        self.assertEqual(values["input_screenshot_btn"], "19")
        section = self._ini()["Hotkeys"]
        self.assertEqual(section["SaveStateToSlot"], "SDL-3/Back & SDL-3/Paddle2")
        self.assertEqual(section["Screenshot"], "SDL-3/Back & SDL-3/Paddle4")

    def test_pcsx2_reuses_live_slot_keeps_game_controls_and_clears_old_chord(self):
        self.pad.inputs["hotkey"].id = "8"
        self._profile(modifier="b8", screenshot="b12")
        ini = self._ini()
        section = ini["Hotkeys"]
        self.assertEqual(section["ShutdownVM"], "SDL-3/RightStick & SDL-3/Start")
        self.assertEqual(section["NextSaveStateSlot"], "SDL-3/RightStick & SDL-3/DPadUp")
        self.assertEqual(section["HoldTurbo"], "SDL-3/RightStick & SDL-3/DPadRight")
        self.assertEqual(section["OpenPauseMenu"], "Keyboard/Escape")
        self.assertEqual(ini["Pad1"]["R3"], "SDL-3/RightStick")
        self.pad.index = 1
        self.assertEqual(self._ini()["Hotkeys"]["ShutdownVM"], "SDL-1/RightStick & SDL-1/Start")
        os.environ["EMBERCADE_HOTKEYS"] = "{}"
        section = self._ini()["Hotkeys"]
        self.assertNotIn("ShutdownVM", section)
        self.assertEqual(section["SaveStateToSlot"], "Keyboard/F1")

    def test_native_ps2_binding_survives_generated_defaults(self):
        folder = self.home / "inis"
        folder.mkdir()
        (folder / "PCSX2.ini").write_text("[Hotkeys]\nSaveStateToSlot = Keyboard/Home\n")
        self.assertEqual(self._ini()["Hotkeys"]["SaveStateToSlot"], "Keyboard/Home")

    def test_gamescope_ps2_native_shutdown_retains_control_while_card_is_busy(self):
        """A child simulates a delayed card write without a BIOS or game."""
        from embercade.launcher import LaunchPlan, run_launch

        os.environ["GAMESCOPE_WAYLAND_DISPLAY"] = "gamescope-test"
        card = self.home / "test-card"
        for confirm in (False, True):
            with self.subTest(confirm=confirm):
                folder = self.home / "inis"
                folder.mkdir(exist_ok=True)
                (folder / "PCSX2.ini").write_text(f"[UI]\nConfirmShutdown = {str(confirm).lower()}\n")
                ini = self._ini()
                self.assertEqual(ini.getboolean("UI", "ConfirmShutdown"), confirm)
                self.assertEqual(ini["Hotkeys"]["ShutdownVM"], "SDL-3/Back & SDL-3/Start")
                command = (sys.executable, "-IB", "-c",
                           "import time\nwith open('test-card', 'wb') as card:\n"
                           "    card.write(b'busy')\n    card.flush()\n    time.sleep(0.1)\n"
                           "    card.write(b'-complete')\n")
                plan = LaunchPlan(command, dict(os.environ), Path(sys.executable), None, self.home / "absent",
                                  controller=self.pad, system="ps2", emulator="pcsx2", working_directory=self.home)
                with patch("embercade.standalone_decoration.resolve_decoration", return_value=None), \
                        patch("embercade.launcher.controller_exit_bridge") as bridge, \
                        patch("embercade.launcher._request_process_exit") as interrupt:
                    self.assertEqual(run_launch(plan), 0)
                    bridge.assert_not_called()
                    interrupt.assert_not_called()
                self.assertEqual(card.read_bytes(), b"busy-complete")
                card.unlink()

    def test_dolphin_extra_button_translation_and_hat_axes(self):
        profile = self._profile(modifier="b12", screenshot="b13")
        config = ConfigParser(interpolation=None)
        config.add_section("Hotkeys")
        with patch.object(self.dolphin.controllers, "_sdl_to_dolphin_evdev_buttons", return_value={12: 14, 6: 8}):
            self.dolphin._desktop_hotkeys(config, self.pad, profile)
        hotkeys = config["Hotkeys"]
        self.assertEqual(hotkeys["Device"], "evdev/0/Pad")
        self.assertEqual(hotkeys["General/Exit"], "`Button 14` & `Button 8`")
        self.assertEqual(hotkeys["General/Take Screenshot"], "`Button 14` & `Button 13`")
        self.assertEqual(hotkeys["Other State Hotkeys/Increase Selected State Slot"], "`Button 14` & `Axis 7-`")
        self.assertEqual(hotkeys["Emulation Speed/Disable Emulation Speed Limit"], "`Button 14` & `Axis 6+`")

    def test_invalid_or_disabled_never_produces_single_button_exit(self):
        for raw in ("{}", "[]", "invalid", '{"modifier":"b6","start":"b6"}',
                    '{"modifier":"b17","start":"b6"}', '{"modifier":"b4","start":"h0.1"}'):
            with self.subTest(raw=raw):
                os.environ["EMBERCADE_HOTKEYS"] = raw
                values = self._retro()
                self.assertEqual(values["input_exit_emulator_btn"], '"nul"')
                self.assertEqual(values["input_enable_hotkey_btn"], '"nul"')
                self.assertNotIn("ShutdownVM", self._ini()["Hotkeys"])

    def test_existing_modifier_and_action_collisions_do_not_overwrite_each_other(self):
        profile = self._profile(modifier="b8", save="b6", load="b6")
        self.assertNotIn("screenshot", profile)
        self.assertNotIn("save", profile)
        self.assertNotIn("load", profile)
        self.assertEqual(self._retro()["input_exit_emulator_btn"], "6")

    def test_missing_environment_preserves_legacy_presets(self):
        os.environ.pop("EMBERCADE_HOTKEYS")
        os.environ["EMBERCADE_EXIT_HOTKEY"] = "guide-start"
        self.assertEqual(self._retro()["input_enable_hotkey_btn"], "5")
        self.assertEqual(self._ini()["Hotkeys"]["ShutdownVM"], "SDL-3/Guide & SDL-3/Start")
        self.assertIsNone(self.hotkeys.profile(self.pad))

    def test_button_that_shares_select_maps_to_back_not_guide(self):
        self.pad.inputs["hotkey"].id = self.pad.inputs["select"].id
        self.assertEqual(self._retro()["input_enable_hotkey_btn"], "4")
        self.assertEqual(self._ini()["Hotkeys"]["ShutdownVM"], "SDL-3/Back & SDL-3/Start")
