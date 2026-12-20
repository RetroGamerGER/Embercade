"""One-page edits must leave unrelated settings, imports and shortcuts alone."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import tomllib
import unittest
from unittest.mock import Mock, patch

from embercade.executables import ExecutableResolver
from embercade.first_run import WIZARD_SECTIONS, read_state
from embercade.first_run_ui import Wizard, main
from embercade.paths import EmbercadePaths
from embercade.setup_flow import SetupError
from embercade.wizard_sections import FIELD_SECTIONS, PROGRAMS, SectionError, save_fields, section_values
from embercade.xemu import XemuRuntimeError, isolated_xemu_files
from tests.test_imports import elf, XENIA_METADATA


class WizardSectionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = {"HOME": str(self.root), "PATH": ""}
        self.config = self.root / "embercade.toml"
        self.games = self.root / "ROMs"
        self.bios = self.root / "BIOS"
        for folder in (self.games, self.bios):
            folder.mkdir()
        self.original = (f'[paths]\nroms="{self.games}"\nbios="{self.bios}"\n'
                         '[controller]\nexit_hotkey="guide-start"\n[installer]\nlanguage="de"\n'
                         '# unrelated table\n[other]\nunknown = [1,2]\n')
        self.config.write_text(self.original)
        self.paths = EmbercadePaths.from_environment(self.env)
        self.receipt = self.paths.state / "desktop-integration.json"
        self.receipt.parent.mkdir(parents=True)
        self.receipt.write_text("untouched")
        self.before = self.receipt.stat().st_mtime_ns

    def tearDown(self):
        self.assertEqual(self.receipt.stat().st_mtime_ns, self.before)
        self.assertEqual(self.receipt.read_text(), "untouched")

    def save(self, section, **values):
        return save_fields(self.config, self.config.read_text(), section, values, self.env)

    def test_api_forwards_section_and_separates_cancel_save_and_regular_setup(self):
        self.assertEqual(set(WIZARD_SECTIONS), set(FIELD_SECTIONS) | {"software", "controller", "ps3", "xbox", "backups"})
        for section in (*WIZARD_SECTIONS, None):
            with self.subTest(section=section), patch("embercade.first_run_ui._gtk", return_value=(Mock(), Mock())), \
                    patch("embercade.first_run_ui.Wizard") as cls:
                wizard = cls.return_value
                wizard.launch_after_close = wizard.section_saved = False
                argv = ["--config", str(self.config)]
                self.assertEqual(main(argv, section=section), 3 if section else 0)
                self.assertEqual(cls.call_args.kwargs["section"], section)
                wizard.section_saved = True
                self.assertEqual(main(argv + (["--section", section] if section else [])), 0)
                self.assertEqual(cls.call_args.kwargs["section"], section)

    def test_bios_only_with_unmounted_games_and_unchanged_unsupported_psp(self):
        self.games.rmdir()
        source = self.root / "BIOS {new}"
        source.mkdir()
        self.config.write_text(self.original + '[libretro]\nppsspp_assets = "/detached"\n')
        expected = tomllib.loads(self.config.read_text())
        expected["paths"]["bios"] = str(source)
        self.save("bios", bios=str(source))
        self.assertEqual(tomllib.loads(self.config.read_text()), expected)
        self.assertIn("# unrelated table", self.config.read_text())
        self.assertEqual(list(source.iterdir()), [])

    def test_folder_pair_is_atomic_and_refuses_overlap_and_stale_edits(self):
        new = self.root / 'games "1"'
        new.mkdir()
        for bad in (self.root / "missing", self.paths.state, self.root):
            with self.assertRaises((SectionError, SetupError)):
                self.save("folders", roms=str(new), bios=str(bad))
            self.assertEqual(self.config.read_text(), self.original)
        self.assertIsNone(self.save("folders", roms=str(self.games), bios=str(self.bios)))
        self.save("folders", roms=str(new), bios=str(self.bios))
        changed = self.config.read_bytes()
        with self.assertRaises(SectionError):
            save_fields(self.config, self.original, "bios", {"bios": str(new)}, self.env)
        self.assertEqual(self.config.read_bytes(), changed)
        with self.assertRaises(ValueError):
            self.save("bios", bios=str(new), roms=str(self.games))
        with self.assertRaises(ValueError):
            save_fields(self.config, self.config.read_text(), "bios", {"bios": str(new)},
                        dict(self.env, EMBERCADE_PREFIX=str(self.root)))
        self.assertEqual(self.config.read_bytes(), changed)

    def test_program_selection_keeps_other_overrides_and_never_executes(self):
        program = self.root / "PCSX2 (test)"
        program.write_text("synthetic program, never launched")
        vals = dict.fromkeys(PROGRAMS, "")
        vals["pcsx2"] = str(program)
        with self.assertRaises(SectionError):
            self.save("programs", **vals)
        self.assertEqual(self.config.read_text(), self.original)
        program.chmod(0o700)
        vals["dolphin"] = str(program)
        with patch("subprocess.Popen", side_effect=AssertionError("Must not launch selected files")):
            self.save("programs", **vals)
        state = read_state(self.config, self.env)
        self.assertEqual(section_values("programs", state, self.config.read_text()), vals)
        vals["dolphin"] = ""
        self.save("programs", **vals)
        overrides = tomllib.loads(self.config.read_text())["executables"]
        self.assertEqual(ExecutableResolver(overrides).resolve("pcsx2").path, program)
        self.assertFalse(overrides.get("dolphin"))

    def test_cores_are_imported_without_configuration_or_source_changes(self):
        source = self.root / "cores"
        source.mkdir()
        core = source / "temp_libretro.so"
        core.write_bytes(elf())
        self.assertEqual(self.save("cores", cores=str(source)), ("cores", 1, 0, 0))
        self.assertEqual(self.save("cores", cores=str(source)), ("cores", 0, 1, 0))
        core.write_bytes(elf() + b"changed")
        with self.assertRaises(SectionError):
            self.save("cores", cores=str(source))
        self.assertEqual((self.paths.data / "cores" / core.name).read_bytes(), elf())
        self.assertEqual(core.read_bytes(), elf() + b"changed")
        self.assertEqual(self.config.read_text(), self.original)

    def test_xenia_and_shadps4_use_verified_copies_and_never_overwrite(self):
        for page, key, identity in (
            ("xenia", "xenia-edge", XENIA_METADATA),
            ("canary", "xenia-canary", {"Name": "Xenia Canary", "Exec": "xenia_canary %f", "StartupWMClass": "xenia_canary"}),
            ("shadps4", "shadps4", {"Name": "shadPS4", "Exec": "shadps4", "StartupWMClass": "shadps4;"}),
        ):
            with self.subTest(section=page), patch("embercade.imports._provider_metadata", return_value=identity):
                source = self.root / (page + ".AppImage")
                data = elf(appimage=True, symbols=False)
                source.write_bytes(data)
                self.save(page, **{page: str(source)})
                parsed = tomllib.loads(self.config.read_text())
                stored = Path(parsed["emulators"][key]["executable"])
                self.assertNotEqual(source, stored)
                self.assertEqual(stored.read_bytes(), data)
                self.assertTrue(os.access(stored, os.X_OK))
                self.assertFalse(os.access(source, os.X_OK))
                self.assertEqual(section_values(page, read_state(self.config, self.env), self.config.read_text()),
                                 {page: str(stored)})
                source.write_bytes(data + b"different")
                with self.assertRaises(SectionError):
                    self.save(page, **{page: str(source)})
                self.assertEqual(stored.read_bytes(), data)
                self.assertEqual(tomllib.loads(self.config.read_text()), parsed)
        self.assertEqual(set(parsed["emulators"]), {"xenia-edge", "xenia-canary", "shadps4"})

    def test_provider_override_and_invalid_file_leave_no_import(self):
        self.config.write_text(self.original + '[executables]\nxenia-edge="/some/executable"\n')
        source = self.root / "xenia.AppImage"
        source.write_bytes(b"not an AppImage")
        for page in ("xenia", "shadps4"):
            with self.assertRaises(SectionError):
                self.save(page, **{page: str(source)})
        self.assertFalse((self.paths.data / "providers").exists())

    def test_psp_assets_and_xbox_preserve_existing_working_files(self):
        psp = self.root / "psp"
        psp.mkdir()
        with self.assertRaises(ValueError):
            self.save("psp", psp=str(psp))
        self.assertEqual(self.config.read_text(), self.original)
        (psp / "ppge_atlas.zim").write_bytes(b"test")
        for sub in ("lang", "flash0"):
            (psp / sub).mkdir()
        self.save("psp", psp=str(psp))
        expected = tomllib.loads(self.original)
        expected["libretro"] = {"ppsspp_assets": str(psp)}
        xbox = self.root / "xbox"
        xbox.mkdir()
        with self.assertRaises(XemuRuntimeError):
            self.save("xemu", xemu=str(xbox))
        files = isolated_xemu_files(self.paths)
        self.assertFalse(files.hdd.exists())
        for path in (files.flashrom, files.bootrom, files.hdd):
            (xbox / path.name).write_bytes(b"fixture")
        files.eeprom.parent.mkdir(parents=True)
        files.eeprom.write_bytes(b"keep")
        files.hdd.write_bytes(b"save")
        self.save("xemu", xemu=str(xbox))
        self.assertEqual(files.flashrom.read_bytes(), b"fixture")
        self.assertEqual(files.eeprom.read_bytes(), b"keep")
        self.assertEqual(files.hdd.read_bytes(), b"save")
        self.assertEqual(tomllib.loads(self.config.read_text()), expected)

    def test_installation_requires_explicit_consent(self):
        wizard = Wizard.__new__(Wizard)
        wizard.section = "software"
        wizard.busy = False
        wizard.message_dialog = None
        wizard._question = Mock(return_value=False)
        with patch("embercade.first_run_ui.read_os_release"), \
                patch("embercade.first_run_ui.Pacman.is_available", return_value=True), \
                patch("embercade.first_run_ui.TerminalInstallation.start") as launch:
            wizard._bootstrap()
        wizard._question.assert_called_once()
        launch.assert_not_called()
