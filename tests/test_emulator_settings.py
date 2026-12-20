from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import tomllib
import unittest
from unittest.mock import patch

from embercade.cli import main
from embercade.emulator_settings import ProfileBusy, SettingsUnavailable, open_settings, profile_session
from embercade.paths import EmbercadePaths
from embercade.runtime import ProjectRuntime
from embercade.xemu import isolated_xemu_files


class EmulatorSettingsTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        bins = self.root / "programs with spaces"
        bins.mkdir()
        self.record = self.root / "child.json"
        self.script = bins / "custom runner"
        self.script.write_text(
            "#!/usr/bin/python3\n"
            "import json, os, pathlib, sys\n"
            "keys = ('HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', "
            "'XDG_CACHE_HOME', 'LD_LIBRARY_PATH', 'ENABLE_GAMESCOPE_WSI', 'TMPDIR', "
            "'EMBERCADE_EXTERNAL_PROVIDER_EXECUTABLE')\n"
            "pathlib.Path(os.environ['TEST_RECORD']).write_text(json.dumps({"
            "'args':sys.argv[1:], 'cwd':os.getcwd(), 'env':{k:os.environ.get(k) for k in keys}}))\n"
            "sys.exit(int(os.environ.get('TEST_EXIT',0)))\n"
        )
        self.script.chmod(0o700)
        self.env = {
            "HOME": str(self.root / "host-home"), "PATH": str(bins),
            "LD_LIBRARY_PATH": "/frontend-libraries", "TEST_RECORD": str(self.record),
        }
        self.config = self.root / "selected.toml"
        self.config.write_text(f'[executables]\npcsx2 = "{self.script}"\nrpcs3 = "{self.script}"\n')
        self.paths = EmbercadePaths.from_environment(self.env)
        self.runtime = ProjectRuntime(self.root)
        patcher = patch.dict(os.environ, self.env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def cli(self, *arguments):
        return main(["--config", str(self.config), "emulator-settings", *arguments])

    def test_listing_resolves_custom_providers_and_is_read_only(self):
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(self.cli("--list"), 0)
        self.assertEqual(set(output.getvalue().splitlines()), {"pcsx2\tPCSX2\tps2", "rpcs3\tRPCS3\tps3"})
        self.assertFalse(self.record.exists())
        self.assertFalse(self.paths.state.exists())

    def test_real_pcsx2_and_rpcs3_command_entries_use_the_game_profiles_without_rom(self):
        for provider, state in (("pcsx2", self.paths.state), ("rpcs3", self.paths.logs)):
            with self.subTest(provider=provider):
                self.assertEqual(self.cli("--open", provider), 0)
                child = json.loads(self.record.read_bytes())
                self.assertEqual(child["args"], [])
                self.assertEqual(child["env"]["HOME"], str(self.paths.data / "system"))
                self.assertEqual(child["env"]["XDG_CONFIG_HOME"], str(self.paths.emulator_configs))
                self.assertEqual(child["env"]["XDG_DATA_HOME"], str(self.paths.data))
                self.assertEqual(child["env"]["XDG_CACHE_HOME"], str(self.paths.cache))
                self.assertEqual(child["env"]["XDG_STATE_HOME"], str(state))
                self.assertIsNone(child["env"]["LD_LIBRARY_PATH"])
                if provider == "rpcs3":
                    self.assertEqual(child["env"]["ENABLE_GAMESCOPE_WSI"], "0")

    def test_other_editors_open_without_a_game_and_use_the_generator_directories(self):
        for provider in ("dolphin", "retroarch", "xemu", "xenia-edge", "xenia-canary"):
            with self.subTest(provider=provider):
                config = {"executables": {provider: str(self.script)}}
                self.assertEqual(open_settings(provider, self.paths, config, self.env, self.runtime), 0)
                child = json.loads(self.record.read_bytes())
                args = child["args"]
                if provider == "dolphin":
                    self.assertEqual(args, [])
                    self.assertEqual(child["env"]["XDG_DATA_HOME"], str(self.paths.saves))
                elif provider == "xemu":
                    self.assertEqual(
                        args, ["-config_path", str(self.paths.emulator_configs / "xemu/xemu.toml"),
                               "-dvd_path", "", "-S"],
                    )
                    self.assertEqual(child["env"]["XDG_DATA_HOME"], str(self.paths.saves))
                elif provider in {"xenia-edge", "xenia-canary"}:
                    work = self.paths.emulator_configs / ("Xenia" if provider == "xenia-edge" else "XeniaCanary")
                    self.assertEqual(args, [
                        f"--log_file={self.paths.logs / (provider + '.log')}",
                        f"--storage_root={work}",
                        f"--content_root={self.paths.saves / 'xbox360'}",
                        f"--cache_root={self.paths.cache / provider}",
                    ])
                    self.assertEqual(child["cwd"], str(work))
                    self.assertEqual(child["env"]["XDG_DATA_HOME"], str(self.paths.emulator_configs))
                    self.assertTrue((self.paths.saves / "xbox360").is_dir())
                else:
                    self.assertEqual(args[:2], ["--menu", "--config"])
                    scratch = Path(args[2])
                    self.assertEqual(scratch.parent, self.paths.emulator_configs / "retroarch")
                    self.assertFalse(scratch.exists())

    def test_editor_and_game_cannot_use_same_profile_but_other_emulators_remain_independent(self):
        with profile_session(self.paths, "rpcs3", editing=False):
            with redirect_stderr(StringIO()):
                self.assertEqual(self.cli("--open", "rpcs3"), 75)
            self.assertFalse(self.record.exists())
            self.assertEqual(self.cli("--open", "pcsx2"), 0)
        with profile_session(self.paths, "rpcs3", editing=True):
            with self.assertRaises(ProfileBusy):
                with profile_session(self.paths, "rpcs3", editing=False):
                    self.fail("A game started while its editor was running")
            with (patch("embercade.cli.prepare_launch_layout") as prepare,
                  redirect_stderr(StringIO()) as diagnostics,
                  self.assertRaises(SystemExit)):
                main(["--config", str(self.config), "launch", "--system", "ps3",
                      "--rom", str(self.root / "game.ps3")])
            self.assertIn("Close the running game or settings window", diagnostics.getvalue())
            prepare.assert_not_called()
        self.assertEqual(self.cli("--open", "rpcs3"), 0)

    def test_missing_provider_or_abnormal_exit_returns_diagnostic_and_releases_profile(self):
        with redirect_stderr(StringIO()) as errors:
            self.assertEqual(self.cli("--open", "dolphin"), 69)
            with patch.dict(os.environ, TEST_EXIT="17"):
                self.assertEqual(self.cli("--open", "pcsx2"), 1)
        self.assertIn("status 17", errors.getvalue())
        self.assertEqual(self.cli("--open", "pcsx2"), 0)
        with self.assertRaises(SettingsUnavailable):
            open_settings("../../other", self.paths, {}, self.env, self.runtime)

    def test_appimage_editor_uses_existing_host_bridge_and_private_session(self):
        config = {"emulators": {"shadps4": {"provider": "appimage", "executable": str(self.script)}}}
        # Real format recognition is covered by the managed-import tests.
        with patch("embercade.emulator_settings.inspect_provider") as verify:
            env = {**self.env, "EMBERCADE_HOST_PROVIDER_RUNNER": str(self.script)}
            self.assertEqual(open_settings("shadps4", self.paths, config, env, self.runtime), 0)
            verify.assert_called_once_with(self.script, provider="shadps4", require_executable=True)
        child = json.loads(self.record.read_bytes())
        self.assertEqual(child["args"], ["-b"])
        self.assertEqual(child["cwd"], str(self.paths.emulator_configs))
        self.assertEqual(child["env"]["XDG_DATA_HOME"], str(self.paths.emulator_configs))
        self.assertEqual(child["env"]["EMBERCADE_EXTERNAL_PROVIDER_EXECUTABLE"], str(self.script))
        tmp = Path(child["env"]["TMPDIR"])
        self.assertEqual(tmp.parent, self.paths.runtime / "appimage-tmp")
        self.assertFalse(tmp.exists())

    def test_xemu_first_open_finds_installed_firmware_and_keeps_existing_profile(self):
        files = isolated_xemu_files(self.paths)
        for path in (files.bootrom, files.flashrom, files.hdd):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        config = {"executables": {"xemu": str(self.script)}}
        open_settings("xemu", self.paths, config, self.env, self.runtime)
        profile = self.paths.emulator_configs / "xemu/xemu.toml"
        native = tomllib.loads(profile.read_text())["sys"]["files"]
        self.assertEqual(native, {"bootrom_path": str(files.bootrom), "flashrom_path": str(files.flashrom),
                                  "hdd_path": str(files.hdd), "eeprom_path": str(files.eeprom)})
        existing = '[sys.files]\ndvd_path = "/old game.iso"\n'
        profile.write_text(existing)
        open_settings("xemu", self.paths, config, self.env, self.runtime)
        self.assertEqual(profile.read_text(), existing)

    def test_overlapping_collection_is_rejected_before_editor_or_profile_writes(self):
        root = self.paths.config
        root.mkdir(parents=True)
        config = {"paths": {"roms": str(root)}, "executables": {"pcsx2": str(self.script)}}
        paths = EmbercadePaths.from_environment(self.env, config=config)
        with self.assertRaisesRegex(ValueError, "OVERLAPS WRITABLE"):
            open_settings("pcsx2", paths, config, self.env, self.runtime)
        self.assertFalse(self.record.exists())
        self.assertFalse(self.paths.state.exists())
