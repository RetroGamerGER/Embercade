import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from embercade.native_inputs import settings_changes
from embercade.paths import EmbercadePaths
from embercade.runtime import ProjectRuntime
from embercade.setup_flow import SetupError


class NativeInputTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.paths = EmbercadePaths.from_environment({"HOME": temporary.name})
        self.runtime = ProjectRuntime(Path(__file__).resolve().parents[1])

    def config(self, relative, value):
        path = self.paths.emulator_configs / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)
        return path

    def test_pcsx2_remembers_only_edited_bindings(self):
        old = "[UI]\nLanguage = en\n[Pad1]\nType = DualShock2\nCross = SDL-0/FaceSouth\nStart = SDL-0/Start\n"
        pad = self.config("PCSX2/inis/PCSX2.ini", old)
        override = pad.with_name("embercade-native-pads.ini")
        with settings_changes("pcsx2", self.paths, self.runtime):
            pad.write_text(old.replace("en\n", "de\n"))
        self.assertFalse(override.exists())
        with settings_changes("pcsx2", self.paths, self.runtime):
            pad.write_text(old.replace("FaceSouth", "FaceNorth"))
        self.assertEqual(override.read_text().strip(), "[Pad1]\nCross = SDL-0/FaceNorth")
        with settings_changes("pcsx2", self.paths, self.runtime):
            pad.write_text(pad.read_text().replace("Start = SDL-0/Start\n", ""))
        self.assertIn("Start = \n", override.read_text())
        self.assertIn("FaceNorth", override.read_text())

    def test_rpcs3_preserves_only_edited_fields_and_explicitly_cleared_binding(self):
        old = 'Player 1 Input:\n  Handler: SDL\n  Device: MyPad 1\n  Config:\n    Cross: A\n    Square: X\n'
        pad = self.config("rpcs3/input_configs/global/Default.yml", old)
        with settings_changes("rpcs3", self.paths, self.runtime):
            pad.write_text(old.replace("Cross: A", 'Cross: ""') + "Player 3 Input:\n  Handler: Null\n")
        changed = json.loads(pad.with_name("embercade-native-pads.json").read_text())
        self.assertEqual(changed, {"Player 1 Input": {"Config": {"Cross": ""}}})
        with settings_changes("rpcs3", self.paths, self.runtime):
            pad.write_text(pad.read_text().replace('    Cross: ""\n', ""))
        cleared = json.loads(pad.with_name("embercade-native-pads.json").read_text())
        self.assertNotIn("Cross", cleared["Player 1 Input"]["Config"])

    def test_retroarch_uses_real_config_and_commits_explicit_save(self):
        old = '# my comment\ninput_player1_b_btn = "2"\nuser_language = "0"\nvideo_smooth = "false"\n'
        config = self.config("retroarch/retroarchcustom.cfg", old)
        override = config.with_name("embercade-native-inputs.cfg")
        with settings_changes("retroarch", self.paths, self.runtime) as args:
            self.assertEqual(args[:2], ("--menu", "--config"))
            scratch = Path(args[2])
            self.assertEqual(scratch.stat().st_mode & 0o777, 0o600)
            self.assertIn(old, scratch.read_text())
        self.assertEqual(config.read_text(), old)
        self.assertFalse(scratch.exists())
        self.assertFalse(override.exists())

        with settings_changes("retroarch", self.paths, self.runtime) as args:
            scratch = Path(args[2])
            saved = scratch.read_text().replace('b_btn = "2"', 'b_btn = "0"').replace('language = "0"', 'language = "4"')
            saved = saved.replace('video_smooth = "false"', 'video_smooth = "true"')
            scratch.write_text(saved + 'input_player2_joypad_index = "1"\n')
        self.assertEqual(override.read_text(), 'input_player1_b_btn = "0"\nuser_language = "4"\n')
        self.assertEqual(config.read_text(), old.replace('smooth = "false"', 'smooth = "true"'))
        with settings_changes("retroarch", self.paths, self.runtime) as args:
            self.assertIn('input_player1_b_btn = "0"', Path(args[2]).read_text())

    def test_retroarch_accepts_english_and_no_device_from_fresh_or_existing_config(self):
        for initial in ("", 'user_language = 4\ninput_libretro_device_p1 = 1\n'):
            with self.subTest(initial=initial):
                cfg = self.config("retroarch/retroarchcustom.cfg", initial)
                override = cfg.with_name("embercade-native-inputs.cfg")
                override.unlink(missing_ok=True)
                with settings_changes("retroarch", self.paths, self.runtime) as args:
                    Path(args[2]).write_text('user_language = "0"\ninput_libretro_device_p1 = "0"\n')
                self.assertEqual(override.read_text(), 'input_libretro_device_p1 = "0"\nuser_language = "0"\n')

    def test_retroarch_native_serialization_leaves_unchanged_automatic_controller_defaults_alone(self):
        cfg = self.config("retroarch/retroarchcustom.cfg", 'input_player1_joypad_index = 2\nuser_language = 4\n')
        with settings_changes("retroarch", self.paths, self.runtime) as args:
            Path(args[2]).write_text(
                'user_language = "4"\ninput_player1_joypad_index = "2"\n'
                'input_libretro_device_p1 = "1"\ninput_player2_mouse_index = "1"\n'
                'input_player1_a = "x"\ninput_player2_b_btn = "nul"\n'
                'input_player1_gun_trigger_mbtn = "1"\ninput_player2_analog_dpad_mode = "0"\n'
            )
        self.assertFalse(cfg.with_name("embercade-native-inputs.cfg").exists())

    def test_retroarch_concurrent_base_change_is_kept(self):
        base = self.config("retroarch/retroarchcustom.cfg", 'video_smooth = "false"\n')
        with self.assertRaises(SetupError):
            with settings_changes("retroarch", self.paths, self.runtime) as args:
                scratch = Path(args[2])
                scratch.write_text(scratch.read_text().replace('smooth = "false"', 'smooth = "true"'))
                base.write_text("# concurrent edit\n")
        self.assertEqual(base.read_text(), "# concurrent edit\n")

    def test_symlink_directory_or_config_is_refused_before_ui(self):
        source = self.config("PCSX2/inis/PCSX2.ini", "[UI]\n")
        target = source.with_suffix(".untouched")
        source.rename(target)
        source.symlink_to(target)
        with self.assertRaises(ValueError), settings_changes("pcsx2", self.paths, self.runtime):
            self.fail("UI was opened on a symlink")
        self.assertEqual(target.read_text(), "[UI]\n")
