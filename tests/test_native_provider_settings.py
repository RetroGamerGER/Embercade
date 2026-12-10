import json
from tempfile import TemporaryDirectory
import unittest

from embercade.native_provider_settings import settings_changes
from embercade.paths import EmbercadePaths


class NativeProviderPreferencesTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = EmbercadePaths.from_environment({"HOME": tmp.name})

    def test_dolphin_captures_only_edited_inputs_and_console_languages(self):
        root = self.paths.emulator_configs / "dolphin-emu"
        root.mkdir(parents=True)
        ini = root / "Dolphin.ini"
        ini.write_text("[Core]\nSelectedLanguage=1\nSIDevice0=6\n[Display]\nFullscreen=False\n")
        pad = root / "GCPadNew.ini"
        pad.write_text("[GCPad1]\nDevice=SDL/0/Test\nButtons/A=A\nButtons/B=B\n[GCPad2]\nDevice=SDL/1/Other\n")
        sysconf = self.paths.saves / "dolphin-emu/Wii/shared2/sys/SYSCONF"
        sysconf.parent.mkdir(parents=True)
        prefix = b"SCv0\x00\x01\x00\x0a\x00\x13\x66IPL.LNG"
        sysconf.write_bytes(prefix + b"\x01")
        with settings_changes("dolphin", self.paths):
            pad.write_text("[GCPad1]\nDevice=SDL/0/Test\nButtons/A=X\n[GCPad2]\nDevice=SDL/1/Other\n")
            ini.write_text("[Core]\nSelectedLanguage=2\nSIDevice0=6\n[Display]\nFullscreen=True\n")
            sysconf.write_bytes(prefix + b"\x03")
        saved = root / "embercade-native-settings.json"
        self.assertEqual(json.loads(saved.read_bytes()), {
            "GCPad1": {"Buttons/A": "X", "Buttons/B": None}, "SelectedLanguage": 2, "wii_language": 3,
        })
        previous = saved.stat().st_mtime_ns
        with settings_changes("dolphin", self.paths):
            # Updating the native file's presentation has no semantic effect.
            ini.write_text(ini.read_text() + "\n")
        self.assertEqual(saved.stat().st_mtime_ns, previous)

    def test_xenia_language_retained_and_returning_to_default_is_an_edit(self):
        root = self.paths.emulator_configs / "Xenia"
        root.mkdir(parents=True)
        ini = root / "xenia-edge.config.toml"
        ini.write_text("[Console]\nuser_language=1\n")
        for value in (3, 1):
            with settings_changes("xenia-edge", self.paths):
                ini.write_text(f"[Console]\nuser_language={value}\n[Display]\nfullscreen=false\n")
            self.assertEqual(json.loads((root / "embercade-native-settings.json").read_bytes()),
                             {"xenia_language": value})

    def test_xemu_captures_port_selection_and_explicit_disconnect(self):
        root = self.paths.emulator_configs / "xemu"
        root.mkdir(parents=True)
        profile = root / "xemu.toml"
        profile.write_text('[input.bindings]\nport1="A"\nport2="B"\n')
        with settings_changes("xemu", self.paths):
            profile.write_text('[input.bindings]\nport2="C"\n')
        self.assertEqual(json.loads((root / "embercade-native-settings.json").read_bytes()),
                         {"port1": None, "port2": "C"})

    def test_no_changes_no_override_and_symlinked_input_is_rejected(self):
        root = self.paths.emulator_configs / "dolphin-emu"
        root.mkdir(parents=True)
        with settings_changes("dolphin", self.paths):
            pass
        self.assertEqual(list(root.iterdir()), [])
        (root / "Dolphin.ini").symlink_to("/dev/null")
        with self.assertRaises((OSError, ValueError)), settings_changes("dolphin", self.paths):
            self.fail("symlink accepted")

    def test_aborted_session_does_not_promote_partial_settings(self):
        root = self.paths.emulator_configs / "Xenia"
        root.mkdir(parents=True)
        with self.assertRaises(RuntimeError), settings_changes("xenia-edge", self.paths):
            (root / "xenia-edge.config.toml").write_text("[Console]\nuser_language=5\n")
            raise RuntimeError("closed by signal")
        self.assertFalse((root / "embercade-native-settings.json").exists())

    def test_invalid_native_values_return_a_diagnostic_without_profile_contents(self):
        for provider, name, data in [
            ("dolphin", "dolphin-emu/Dolphin.ini", "[Core]\nSelectedLanguage=PRIVATE"),
            ("dolphin", "dolphin-emu/Dolphin.ini", "PRIVATE"),
            ("xemu", "xemu/xemu.toml", 'input="PRIVATE"'),
            ("xemu", "xemu/xemu.toml", '[input]\nbindings="PRIVATE"'),
            ("xemu", "xemu/xemu.toml", "[input.bindings]\nport2=4"),
            ("xenia-edge", "Xenia/xenia-edge.config.toml", "Console=3"),
            ("xenia-edge", "Xenia/xenia-edge.config.toml", '[Console]\nuser_language="PRIVATE"'),
        ]:
            with self.subTest(provider=provider, data=data):
                profile = self.paths.emulator_configs / name
                profile.parent.mkdir(parents=True, exist_ok=True)
                profile.write_text(data)
                with self.assertRaises(ValueError) as error, settings_changes(provider, self.paths):
                    self.fail("invalid profile accepted")
                self.assertNotIn("PRIVATE", str(error.exception))

    def test_initial_empty_xbox_ports_leave_generator_autodetection_enabled(self):
        root = self.paths.emulator_configs / "xemu"
        root.mkdir(parents=True)
        with settings_changes("xemu", self.paths):
            (root / "xemu.toml").write_text('[input.bindings]\nport1=""\nport2=""\n')
        self.assertFalse((root / "embercade-native-settings.json").exists())

    def test_initial_dolphin_defaults_do_not_preempt_locale_but_edit_to_english_is_kept(self):
        root = self.paths.emulator_configs / "dolphin-emu"
        root.mkdir(parents=True)
        sysconf = self.paths.saves / "dolphin-emu/Wii/shared2/sys/SYSCONF"
        sysconf.parent.mkdir(parents=True)
        prefix = b"SCv0\x00\x01\x00\x0a\x00\x13\x66IPL.LNG"
        with settings_changes("dolphin", self.paths):
            sysconf.write_bytes(prefix + b"\x01")
            (root / "Dolphin.ini").write_text("[Core]\nSelectedLanguage=0\n")
        saved = root / "embercade-native-settings.json"
        self.assertFalse(saved.exists())
        sysconf.write_bytes(prefix + b"\x02")
        with settings_changes("dolphin", self.paths):
            sysconf.write_bytes(prefix + b"\x01")
        self.assertEqual(json.loads(saved.read_bytes()), {"wii_language": 1})
