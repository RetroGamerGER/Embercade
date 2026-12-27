"""Regression cases for profile imports and the real desktop generators.

Only temporary profiles are used. No ROM, emulator, or firmware download.
"""
import asyncio
import fcntl
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import tomllib
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from embercade import ps3_firmware, rpcs3
from embercade.launcher import prepare_launch_layout
from embercade.paths import EmbercadePaths
from embercade.runtime import ProjectRuntime
from embercade.system_check import SystemCheck

ROOT = Path(__file__).resolve().parents[1]
VERSION = "04.9300"


class FirmwareImportTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.source = self.home / "external"
        self.env = {"HOME": str(self.home), "EMBERCADE_RPCS3_FIRMWARE_SOURCE": str(self.source)}
        self.paths = EmbercadePaths.from_environment(self.env)
        self.target = self.paths.emulator_configs / "rpcs3"
        self.target.mkdir(parents=True)
        (self.target / "config.yml").write_text("keep")
        for name in rpcs3.FIRMWARE_COMPONENTS:
            (self.source / name).mkdir(parents=True)
        version = self.source / "dev_flash/vsh/etc/version.txt"
        version.parent.mkdir(parents=True)
        version.write_text(f"release:{VERSION}:test")
        (self.source / "dev_flash2/data").write_bytes(b"untouched")

    def prepare(self):
        return rpcs3.prepare_rpcs3_firmware(self.paths, {}, self.env)

    def verify_unchanged(self):
        self.assertEqual(list(self.target.iterdir()), [self.target / "config.yml"])
        self.assertEqual((self.target / "config.yml").read_text(), "keep")
        self.assertEqual((self.source / "dev_flash2/data").read_bytes(), b"untouched")

    def test_incomplete_source_has_no_effect_and_can_be_retried(self):
        (self.source / "dev_flash3").rmdir()
        with self.assertRaises(rpcs3.Rpcs3RuntimeError):
            self.prepare()
        self.verify_unchanged()
        self.assertFalse(rpcs3.inspect_rpcs3_firmware(self.paths, {}, self.env).installed)
        (self.source / "dev_flash3").mkdir()
        self.prepare()
        self.assertEqual(rpcs3.firmware_version(self.target), VERSION)
        (self.target / "dev_flash2/data").write_text("local value")
        self.prepare()
        self.assertEqual((self.target / "dev_flash2/data").read_text(), "local value")

    def test_copy_failure_publishes_no_components(self):
        copytree = shutil.copytree

        def interrupted(src, *args, **kwargs):
            if Path(src).name == "dev_flash2":
                raise OSError("no space left")
            return copytree(src, *args, **kwargs)

        with patch.object(shutil, "copytree", interrupted), self.assertRaises(OSError):
            self.prepare()
        self.verify_unchanged()
        self.prepare()
        self.assertEqual((self.target / "dev_flash2/data").read_bytes(), b"untouched")

    def test_final_rename_failure_rolls_back_only_new_items(self):
        rename = Path.rename

        def interrupted(src, target):
            if target == self.target / "dev_flash":
                raise OSError("simulated failure")
            return rename(src, target)

        with patch.object(Path, "rename", interrupted), self.assertRaises(OSError):
            self.prepare()
        self.verify_unchanged()
        self.prepare()
        self.assertEqual(rpcs3.firmware_version(self.target), VERSION)

    def test_partial_legacy_target_and_linked_import_remain_untouched(self):
        legacy = self.target / "dev_flash"
        shutil.copytree(self.source / "dev_flash", legacy)
        with self.assertRaises(rpcs3.Rpcs3RuntimeError):
            self.prepare()
        self.assertFalse(rpcs3.inspect_rpcs3_firmware(self.paths, {}, self.env).installed)
        self.assertTrue((legacy / "vsh/etc/version.txt").exists())
        self.assertFalse((self.target / "dev_flash2").exists())
        legacy.rename(self.home / "old")
        (self.source / "dev_flash2/link").symlink_to(self.target / "config.yml")
        with self.assertRaises(rpcs3.Rpcs3RuntimeError):
            self.prepare()
        self.verify_unchanged()

    def test_import_observes_native_installer_lock(self):
        lock = self.paths.state / "installer/ps3.lock"
        lock.parent.mkdir(parents=True)
        with lock.open("w") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            with self.assertRaises(rpcs3.Rpcs3RuntimeError):
                self.prepare()
        self.verify_unchanged()
        self.assertEqual(self.prepare().firmware_version, VERSION)

    def test_native_install_and_import_protect_legacy_staging_data(self):
        leftover = self.target / ".dev_flash2.embercade-new"
        leftover.mkdir()
        (leftover / "existing").write_text("keep")
        with self.assertRaises(rpcs3.Rpcs3RuntimeError):
            self.prepare()
        with patch("embercade.xbox_eeprom._running", return_value=False), \
                patch.object(ps3_firmware, "verify_pup") as verify, \
                self.assertRaises(ps3_firmware.FirmwareError):
            ps3_firmware.install(Path("/rpcs3"), self.paths, {}, self.env, self.home / "pup")
        verify.assert_not_called()
        self.assertEqual((leftover / "existing").read_text(), "keep")
        self.assertFalse((self.target / "dev_flash").exists())


class ProfileGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        packages = next((ROOT / ".work/runtime/venv/lib").glob("python*/site-packages"), None)
        if packages is None:
            raise unittest.SkipTest("Prepare the patched Batocera launcher first")
        cls.enterClassContext(patch.object(sys, "path", [str(packages), *sys.path]))
        cls.enterClassContext(patch.dict(sys.modules))
        from batocera_launch import BatoceraException
        from batocera_launch.config.config import Config
        from batocera_launch.emulators import xenia_edge
        from batocera_launch_rpcs3 import emulator

        class Settings(Config):
            use_guns = False

        cls.settings = Settings
        cls.rpcs3 = emulator
        cls.xenia = xenia_edge
        cls.error = BatoceraException

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.env = dict(
            HOME=str(self.home), EMBERCADE_DESKTOP="1", EMBERCADE_RPCS3_ICONS=str(self.home / "unused"),
            EMBERCADE_USERDATA=str(self.home / "data"), EMBERCADE_LOGS=str(self.home / "logs"),
        )
        self.enterContext(patch.dict(os.environ, self.env, clear=True))
        self.paths = EmbercadePaths.from_environment()
        self.profile = self.paths.emulator_configs / "rpcs3"
        self.legacy = self.profile / "dev_hdd0"
        self.current = self.paths.saves / "ps3/rpcs3/dev_hdd0"
        self.vfs = self.profile / "vfs.yml"
        self.yaml = self.profile / "config.yml"
        self.toml = self.paths.emulator_configs / "Xenia/xenia-edge.config.toml"
        self.toml.parent.mkdir(parents=True)
        self.enterContext(patch.object(self.rpcs3, "generate_controllers_config"))
        self.enterContext(patch.object(self.rpcs3.vulkan, "get_vulkan_info", AsyncMock(return_value=None)))
        self.enterContext(patch.object(self.xenia, "CACHE", self.paths.cache))
        self.enterContext(patch.object(self.xenia, "_XBOX360_SAVES", self.paths.saves / "xbox360"))
        self.enterContext(patch.object(self.xenia, "get_vulkan_info",
                                       AsyncMock(return_value=SimpleNamespace(version="1.4"))))

    def configure_ps3(self):
        prepare_launch_layout(self.paths, ROOT)
        plugin = self.rpcs3.RPCS3
        trial = SimpleNamespace(
            config=self.settings({}), controllers=[], config_dir=self.profile,
            hdd0_dir=self.rpcs3._desktop_hdd0(self.profile, self.current),
            closest_screen_ratio="16:9", is_psn_squashfs=False, arcade_game_title=None,
            rom=self.home / "fixture.iso",
        )
        trial._generate_vfs_config = lambda: plugin._generate_vfs_config(trial)
        trial._generate_patch_config = lambda: plugin._generate_patch_config(trial)
        asyncio.run(plugin.configure(trial))

    def configure_xenia(self):
        trial = SimpleNamespace(
            config=self.settings({"xenia_edge_limit_hard": "2304"}), config_dir=self.toml.parent,
            rom=self.home / "fixture.iso", controllers=[],
        )
        asyncio.run(self.xenia.XeniaEdge.configure(trial))

    def test_vfs_preferences_and_unknown_fields_survive_repeated_launches(self):
        self.profile.mkdir(parents=True)
        values = {"Limit disk cache size": True, "Disk cache maximum size (MB)": 6789}
        self.rpcs3.safe_dump_yaml12({"VFS": {**values, "/dev_hdd0/": "old/", "$(EmulatorDir)": ""}}, self.yaml)
        self.rpcs3.safe_dump_yaml12({"Other": "keep"}, self.vfs)
        for _ in range(2):
            self.configure_ps3()
            self.assertEqual(self.rpcs3.safe_load_yaml12(self.yaml, dict)["VFS"], values)
            self.assertEqual(self.rpcs3.safe_load_yaml12(self.vfs, dict)["Other"], "keep")

    def test_old_saves_selected_in_place_even_with_precreated_empty_target(self):
        self.legacy.mkdir(parents=True)
        save = self.legacy / "save.dat"
        save.write_bytes(b"old")
        self.configure_ps3()
        self.assertEqual(Path(self.rpcs3.safe_load_yaml12(self.vfs, dict)["/dev_hdd0/"]), self.legacy)
        self.assertEqual(save.read_bytes(), b"old")
        self.assertEqual(list(self.current.iterdir()), [])

    def test_two_save_locations_never_merge_and_require_an_unambiguous_choice(self):
        for path, data in ((self.legacy, b"old"), (self.current, b"new")):
            path.mkdir(parents=True)
            (path / "save.dat").write_bytes(data)
        check = SimpleNamespace(paths=self.paths, tr=lambda en, de: en, runtime=ProjectRuntime(ROOT), env=self.env)
        self.assertEqual(SystemCheck._ps3_saves(check).state, "bad")
        with self.assertRaises(self.error):
            self.configure_ps3()
        self.assertFalse(self.vfs.exists())
        for invalid in ("{}", "invalid: [", "'/dev_hdd0/': /other"):
            self.vfs.write_text(invalid)
            self.assertEqual(SystemCheck._ps3_saves(check).state, "bad")
            self.assertEqual(self.vfs.read_text(), invalid)
        for choice in (self.current, self.legacy):
            self.rpcs3.safe_dump_yaml12({"/dev_hdd0/": str(choice)}, self.vfs)
            selected = SystemCheck._ps3_saves(check)
            self.assertEqual(selected.state, "info")
            self.assertIn(str(choice), selected.advice)
            self.configure_ps3()
            self.assertEqual(Path(self.rpcs3.safe_load_yaml12(self.vfs, dict)["/dev_hdd0/"]), choice)
        self.assertEqual((self.legacy / "save.dat").read_bytes(), b"old")
        self.assertEqual((self.current / "save.dat").read_bytes(), b"new")

    def test_invalid_profiles_are_not_replaced(self):
        self.profile.mkdir(parents=True)
        for path, text in ((self.toml, "[broken"), (self.toml, "GPU=7"), (self.yaml, "VFS: 4"),
                           (self.yaml, "broken: ["), (self.vfs, "broken: [")):
            with self.subTest(path=path, text=text):
                path.write_text(text)
                with self.assertRaises(self.error):
                    (self.configure_xenia if path == self.toml else self.configure_ps3)()
                self.assertEqual(path.read_text(), text)
                path.unlink()

    def test_xenia_preserves_user_tables_and_native_language_across_launches(self):
        self.toml.write_text("[GPU]\nextra=32\ntexture_cache_memory_limit_hard=123\n"
                             "[GPU.Debug]\nexample=true\n[Console]\nextra=17\n[Custom]\nentry='keep'\n")
        (self.toml.parent / "embercade-native-settings.json").write_text(json.dumps({"xenia_language": 5}))
        for _ in range(2):
            self.configure_xenia()
            result = tomllib.loads(self.toml.read_text())
            self.assertEqual(result["Custom"]["entry"], "keep")
            self.assertEqual(result["Console"]["user_language"], 5)
            self.assertEqual(result["Console"]["extra"], 17)
            self.assertEqual(result["GPU"]["extra"], 32)
            self.assertIs(result["GPU"]["Debug"]["example"], True)
            self.assertEqual(result["GPU"]["Debug"]["texture_cache_memory_limit_hard"], 2304)
            self.assertNotIn("texture_cache_memory_limit_hard", result["GPU"])

    def test_write_failures_and_symlinks_leave_original_intact(self):
        self.profile.mkdir(parents=True)
        for path, contents, generate in ((self.toml, "[Custom]\nvalue=123\n", self.configure_xenia),
                                         (self.yaml, "VFS: {}\n", self.configure_ps3)):
            with self.subTest(path=path):
                path.write_text(contents)
                replace = Path.replace

                def fail_save(temp, target):
                    if target == path:
                        raise OSError("simulated failure")
                    return replace(temp, target)

                with patch.object(Path, "replace", fail_save), self.assertRaises(OSError):
                    generate()
                self.assertEqual(path.read_text(), contents)
                self.assertEqual(list(path.parent.glob(f".{path.name}.*")), [])
                target = path.with_suffix(".original")
                path.rename(target)
                path.symlink_to(target)
                with self.assertRaises(self.error):
                    generate()
                self.assertEqual(target.read_text(), contents)
