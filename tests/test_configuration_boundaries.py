import os
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from embercade import cli
from embercade.paths import EmbercadePaths
from embercade.setup_flow import SetupError, configure


class ConfigurationBoundaries(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = {"HOME": str(self.root), "PATH": ""}
        self.config = self.root / "settings.toml"
        self.rom = self.root / "roms"
        self.bios = self.root / "bios"
        self.rom.mkdir()
        self.bios.mkdir()

    def apply(self):
        return configure(self.config, roms_value=str(self.rom), bios_value=str(self.bios), environment=self.env)

    def test_overlap_in_both_directions_and_alias(self):
        alias = self.root / "alias"
        alias.symlink_to(self.rom)
        for data in (alias, alias / "state", self.root):
            with self.subTest(data=data):
                self.env["EMBERCADE_DATA_HOME"] = str(data)
                paths = EmbercadePaths.from_environment(self.env, config={"paths": {"roms": str(self.rom)}})
                self.assertFalse(paths.validate_collection_roots()[0].ok)
                with self.assertRaises(SetupError):
                    self.apply()
                self.assertFalse(self.config.exists())

    def test_commented_tables(self):
        self.config.write_text('[paths] # chosen\nroms="old"\n[other] # retain\nroms="example"\n')
        self.apply()
        self.assertEqual(tomllib.loads(self.config.read_text())["other"], {"roms": "example"})

    def test_import_failure_preserves_existing_config(self):
        original = '[installer]\nlanguage="de"\n'
        self.config.write_text(original)
        with patch.dict(os.environ, self.env, clear=True), self.assertRaises(SystemExit):
            cli.main(["--config", str(self.config), "setup", "--roms", str(self.rom), "--bios", str(self.bios), "--cores-from", str(self.root / "absent")])
        self.assertEqual(self.config.read_text(), original)

    def test_blank_collection_and_relative_xdg(self):
        paths = EmbercadePaths.from_environment({**self.env, "XDG_DATA_HOME": "relative"}, config={"paths": {"roms": " "}})
        self.assertFalse(paths.roms_configured)
        self.assertEqual(paths.data, self.root / ".local/share/embercade")

    def test_preference_saved_during_setup_survives(self):
        from embercade.installer_preferences import save_language
        from embercade import setup_flow
        original_update = setup_flow.update_config_text

        def change_preference(*args, **kwargs):
            save_language(self.config, "de")
            return original_update(*args, **kwargs)

        with patch.object(setup_flow, "update_config_text", side_effect=change_preference):
            with self.assertRaisesRegex(SetupError, "changed"):
                self.apply()
        self.assertEqual(tomllib.loads(self.config.read_text()), {"installer": {"language": "de"}})

    def test_production_refuses_overlap_before_launch_preparation(self):
        from embercade.production import production_command, ProductionError
        from unittest.mock import Mock
        paths = EmbercadePaths.from_environment({**self.env, "EMBERCADE_CACHE_HOME": str(self.bios)},
                                                config={"paths": {"roms": str(self.rom), "bios": str(self.bios)}})
        layout = Mock(prefix=self.root / "app")
        layout.validate.return_value = []
        with self.assertRaisesRegex(ProductionError, "OVERLAPS WRITABLE CACHE"):
            production_command(layout, paths, {}, environment=self.env)
        self.assertFalse(paths.state.exists())

    def test_runtime_submount_must_be_disjoint(self):
        from embercade.production import production_command, ProductionError
        from unittest.mock import Mock
        paths = EmbercadePaths.from_environment(self.env, config={"paths": {"roms": str(self.rom), "bios": str(self.bios)}})
        paths.runtime.mkdir(parents=True)
        (paths.runtime / "session").symlink_to(self.rom)
        layout = Mock(prefix=self.root / "app")
        layout.validate.return_value = []
        with self.assertRaisesRegex(ProductionError, "OVERLAPS WRITABLE"):
            production_command(layout, paths, {}, environment=self.env)
