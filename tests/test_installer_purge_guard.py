"""Purge planning with synthetic paths only."""
import contextlib
import io
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from embercade.cli import main
from embercade.installer import InstallationError, uninstall_user


class PurgeGuardTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.env = {"HOME": str(self.home)}
        self.data = self.home / ".local/share/embercade"
        self.data.mkdir(parents=True)
        self.config = self.home / "selected.toml"

    def plan(self, **kwargs):
        return uninstall_user(environment=self.env, dry_run=True, purge=True,
                              purge_confirmed=True, **kwargs)

    def test_selected_config_cli(self):
        self.config.write_text(f'[paths]\nbios = "{self.data}/archive"\n')
        with patch.dict(os.environ, self.env, clear=True), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            main(["--config", str(self.config), "uninstall", "--purge", "--yes", "--dry-run"])
        self.assertEqual(error.exception.code, 2)

    def test_environment_overlap_and_alias(self):
        alias = self.home / "catalog"
        alias.symlink_to(self.data, target_is_directory=True)
        for key in ("EMBERCADE_BIOS_ROOT", "EMBERCADE_ROMS_ROOT"):
            for value in (alias / "collection", self.data.parent, self.data):
                with self.subTest(key=key, value=value), patch.dict(self.env, {key: str(value)}), self.assertRaises(InstallationError):
                    self.plan()

    def test_provider_and_asset_references(self):
        for section, key in (("emulators.ps2", "executable"), ("libretro", "ppsspp_assets"),
                             ("rpcs3", "firmware_source"), ("pcsx2", "bios")):
            with self.subTest(section=section), self.assertRaises(InstallationError):
                self.config.write_text(f'[{section}]\n{key} = "{self.data}/reference"\n')
                self.plan(config_path=self.config)

    def test_missing_explicit_invalid_and_relative(self):
        with self.assertRaises(InstallationError):
            self.plan(config_path=self.config)
        for value in ('[broken', '[paths]\nroms = "relative"', '[executables]\nx = 1'):
            with self.subTest(value=value), self.assertRaises(InstallationError):
                self.config.write_text(value)
                self.plan(config_path=self.config)

    def test_disjoint_and_ordinary_uninstall(self):
        self.config.write_text(f'[paths]\nroms = "{self.home}/archive"\n')
        self.assertTrue(self.plan(config_path=self.config).operations)
        self.config.write_text('[broken')
        self.assertTrue(uninstall_user(environment=self.env, dry_run=True, config_path=self.config).operations)

    def test_active_config_home_and_overridden_collection(self):
        config_home = self.home / "active"
        config_home.mkdir()
        (config_home / "embercade.toml").write_text(f'[paths]\nroms = "{self.data}/library"\n')
        self.env.update(EMBERCADE_CONFIG_HOME=str(config_home), EMBERCADE_ROMS_ROOT=str(self.home / "external"))
        with self.assertRaises(InstallationError):
            self.plan()

    def test_dangling_reference_and_config(self):
        missing = self.home / "missing"
        alias = self.home / "alias"
        alias.symlink_to(missing)
        with patch.dict(self.env, {"EMBERCADE_BIOS_ROOT": str(alias / "sub")}), self.assertRaises(InstallationError):
            self.plan()
        self.config.symlink_to(missing)
        with self.assertRaises(InstallationError):
            self.plan(config_path=self.config)

    def test_managed_provider_exception_respects_actual_destination(self):
        managed = self.data / "providers/xenia"
        managed.mkdir(parents=True)
        executable = managed / "Xenia.Edge.AppImage"
        self.config.write_text(f'[emulators.xenia-edge]\nprovider = "appimage"\nexecutable = "{executable}"\n')
        self.assertTrue(self.plan(config_path=self.config).operations)
        target = self.data / "collection"
        target.touch()
        executable.symlink_to(target)
        with self.assertRaises(InstallationError):
            self.plan(config_path=self.config)

    def test_relative_ownership_base_fails_closed(self):
        with patch.dict(self.env, {"XDG_CACHE_HOME": "relative"}), self.assertRaises(InstallationError):
            self.plan()

    def test_explicit_read_only_sources_overlap(self):
        for key in (
            "EMBERCADE_XEMU_FLASHROM_SOURCE", "EMBERCADE_XEMU_BOOTROM_SOURCE",
            "EMBERCADE_XEMU_EEPROM_SOURCE", "EMBERCADE_XEMU_HDD_SOURCE",
            "EMBERCADE_RETROARCH_USER_CONFIG", "EMBERCADE_RETROARCH_SYSTEM_CONFIG",
            "EMBERCADE_HOST_SLANG_ROOT", "EMBERCADE_SHADER_RESOURCES",
            "EMBERCADE_DECORATION_RESOURCES",
        ):
            source = self.data / "source"
            source.touch()
            with self.subTest(key=key), patch.dict(self.env, {key: str(source)}), self.assertRaises(InstallationError):
                self.plan()

    def test_retroarch_referenced_directories(self):
        config = self.home / "retroarch.cfg"
        self.env["EMBERCADE_RETROARCH_USER_CONFIG"] = str(config)
        for setting in ("libretro_directory", "core_info_path", "assets_directory", "system_directory"):
            config.write_text(f'{setting} = "{self.data}/directory"\n')
            with self.subTest(setting=setting), self.assertRaises(InstallationError):
                self.plan()
        config.write_text('libretro_directory = "external"\n')
        self.assertTrue(self.plan().operations)

    def test_ordinary_executable_inside_provider_directory_is_protected(self):
        path = self.data / "providers/xenia/launcher"
        self.config.write_text(f'[executables]\npcsx2 = "{path}"\n')
        with self.assertRaises(InstallationError):
            self.plan(config_path=self.config)

    def test_managed_provider_symlink_is_not_an_imported_file(self):
        directory = self.data / "providers/shadps4"
        directory.mkdir(parents=True)
        reference = directory / "alias.AppImage"
        source = directory / "source.AppImage"
        source.touch()
        reference.symlink_to(source)
        self.config.write_text(f'[emulators.shadps4]\nprovider = "appimage"\nexecutable = "{reference}"\n')
        with self.assertRaises(InstallationError):
            self.plan(config_path=self.config)
