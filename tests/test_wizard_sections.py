"""One-page edits must leave unrelated settings, imports and shortcuts alone."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import tomllib
import unittest
from unittest.mock import Mock, patch

from embercade import emulator_install as files, emulator_release as github, emulator_updates as updates
from embercade.emulator_settings import profile_session
from embercade.executables import ExecutableResolver
from embercade.first_run import SETTINGS_SECTIONS, WIZARD_SECTIONS, read_state, run_action, setup_arguments
from embercade.first_run_ui import Wizard, main
from embercade.host_requirements import _active_routes
from embercade.paths import EmbercadePaths
from embercade.setup_flow import SetupDraft, SetupError
from embercade.wizard_sections import (
    FIELD_SECTIONS, PROGRAMS, PROVIDERS, SectionError, download_available, install_download,
    require_download_tools, save_fields, section_values, seed_canary_default,
)
from embercade.xemu import XemuRuntimeError, isolated_xemu_files
from tests.test_emulator_install import metadata as desktop_metadata
from tests.test_emulator_release import EDGE, IMAGE, PS, PS_FILE, archive, metadata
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
        self.assertEqual(set(WIZARD_SECTIONS), set(FIELD_SECTIONS) | {
            "software", "controller", "ps3", "xbox", "backups", "desktop", "language",
        })
        self.assertEqual(set(SETTINGS_SECTIONS) - set(WIZARD_SECTIONS), {"core-downloads", "emulator-downloads"})
        for section in (*SETTINGS_SECTIONS, None):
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


class FirstDownloadTests(unittest.TestCase):
    """Verified first acquisitions in a fresh profile, without network or emulator launches."""

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.env = {"HOME": str(self.root), "PATH": ""}
        self.paths = EmbercadePaths.from_environment(self.env)
        self.config = self.root / "settings.toml"
        self.config.write_text('# unrelated\n[installer]\nlanguage="de"\n')
        self.enterContext(patch("embercade.imports._provider_metadata", side_effect=desktop_metadata))
        self.preflight = self.enterContext(patch.object(files, "_check_payload"))

    def stage(self, page="xenia"):
        key = PROVIDERS[page]
        content = IMAGE + key.encode()
        asset = archive((PS_FILE, content)) if key == PS else content
        release = github._parse(key, metadata(key, asset))
        if key == PS:
            (self.root / (release.digest + ".zip")).write_bytes(asset)
        image = self.root / (release.digest + ".AppImage")
        image.write_bytes(content)
        return image, release

    def install(self, page, *staged):
        return install_download(self.config, self.config.read_text(), page,
                                *(staged or self.stage(page)), self.env)

    def available(self, page="xenia"):
        return download_available(self.config, self.config.read_text(), page, self.env)

    def test_setup_then_only_canary_uses_native_defaults_without_an_edge_import(self):
        games, bios = self.root / "My Games", self.root / "BIOS"
        bios.mkdir()
        (games / "xbox360").mkdir(parents=True)
        (games / "xbox360/test.iso").touch()
        arguments = setup_arguments(self.config, roms=str(games), bios=str(bios), exit_hotkey="guide-start")
        self.assertFalse(any(flag.endswith("-from") for flag in arguments))
        project = Path(__file__).resolve().parents[1]
        result = run_action((sys.executable, "-B", "-m", "embercade"), arguments,
                            environment={**self.env, "PYTHONPATH": str(project / "src"), "PATH": "/usr/bin:/bin"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.paths.batocera_conf.exists())
        self.assertTrue(self.available("canary"))
        target = self.install("canary")
        self.assertEqual(read_state(self.config, self.env).canary, str(target))
        self.assertTrue(seed_canary_default(self.config, self.env))
        systems = self.root / "systems.xml"
        systems.write_text("<systemList><system><name>xbox360</name><path>/userdata/roms/xbox360</path>"
                           "<extension>.iso</extension></system></systemList>")
        defaults = project / "resources/defaults/batocera.conf"
        self.assertEqual(_active_routes(games, systems, defaults, self.paths.batocera_conf),
                         (("xbox360",), (), ("xenia-canary",)))
        self.assertEqual(self.paths.batocera_conf.read_text().replace("xenia-canary", EDGE), defaults.read_text())
        self.install("xenia")
        self.assertFalse(seed_canary_default(self.config, self.env))
        self.assertIn("xbox360.core=xenia-canary", self.paths.batocera_conf.read_text())

    def test_all_providers_install_once_with_real_receipts_and_no_new_update_policy(self):
        for page, key in PROVIDERS.items():
            with self.subTest(key=key):
                image, release = self.stage(page)
                self.assertTrue(self.available(page))
                pref = self.paths.config / "emulator-updates" / (key + ".json")
                pref.parent.mkdir(parents=True, exist_ok=True)
                pref.write_text('{"mode":"manual"}')
                target = self.install(page, image, release)
                self.assertEqual(target.read_bytes(), image.read_bytes())
                self.assertFalse(os.access(image, os.X_OK))
                self.assertTrue(files.managed(self.paths, key, target))
                self.assertFalse(self.available(page))
                self.assertEqual(updates.installed_version(self.paths, key, target), release.tag)
                item = updates.Emulator(self.paths, tomllib.loads(self.config.read_text()), key)
                self.assertTrue(item.current)
                self.assertEqual(item.mode, "manual")
                self.assertEqual(item.backup, "")
                before = target.stat()
                with self.assertRaises(SectionError):
                    self.install(page, image, release)
                self.assertEqual(target.stat(), before)
        self.assertFalse(seed_canary_default(self.config, self.env))
        self.assertFalse(self.paths.batocera_conf.exists())
        self.assertIn('# unrelated\n[installer]\nlanguage="de"', self.config.read_text())
        self.assertEqual(self.preflight.call_count, len(PROVIDERS))

    def test_existing_batocera_conf_and_external_providers_are_never_replaced(self):
        self.install("canary")
        self.paths.config.mkdir(parents=True)
        before = b"xbox360.emulator=xenia-edge\nxbox360.game.41.core=xenia-canary\n"
        self.paths.batocera_conf.write_bytes(before)
        self.assertFalse(seed_canary_default(self.config, self.env))
        self.assertEqual(self.paths.batocera_conf.read_bytes(), before)
        for prefix in ('[executables]\nxenia-edge="/missing"',
                       '[emulators.xenia-edge]\nexecutable="/external.AppImage"',
                       '[emulators.xenia-edge]\nprovider="native"'):
            self.config.write_text(prefix)
            self.assertFalse(self.available())
            with self.assertRaises(SectionError):
                self.install("xenia")
            self.assertEqual(self.config.read_text(), prefix)
        self.config.write_text("")
        native = self.root / "xenia_edge"
        native.write_bytes(b"keep")
        native.chmod(0o700)
        self.env["PATH"] = str(self.root)
        self.assertFalse(self.available())
        with self.assertRaises(SectionError):
            self.install("xenia")
        self.assertEqual(native.read_bytes(), b"keep")
        self.assertFalse((self.paths.data / "providers/xenia").exists())

    def test_changed_release_file_or_config_fails_before_publication(self):
        original = self.config.read_text()
        image, release = self.stage()
        with self.assertRaises(SectionError):
            self.install("canary", image, release)
        image.write_bytes(image.read_bytes() + b"changed")
        with self.assertRaises(SectionError):
            self.install("xenia", image, release)
        image, release = self.stage("shadps4")
        image.with_suffix(".zip").unlink()
        with self.assertRaises(SectionError):
            self.install("shadps4", image, release)
        self.config.write_text("# newer edit")
        with self.assertRaises(SectionError):
            install_download(self.config, original, "xenia", *self.stage(), self.env)
        self.assertEqual(self.config.read_text(), "# newer edit")
        self.assertFalse(self.paths.data.exists())

    def test_conflicts_before_and_during_publication_are_preserved(self):
        target = files.first_target(self.paths, EDGE)
        target.parent.mkdir(parents=True)
        legacy = target.with_name("Legacy.APPIMAGE")
        legacy.write_bytes(b"older")
        self.assertFalse(self.available())
        with self.assertRaises(SectionError):
            self.install("xenia")
        self.assertEqual(legacy.read_bytes(), b"older")
        legacy.unlink()
        original_link = os.link

        def race(*args, **kwargs):
            target.write_bytes(b"concurrent")
            original_link(*args, **kwargs)

        with patch.object(files.os, "link", race), self.assertRaises(SectionError):
            self.install("xenia")
        self.assertEqual(target.read_bytes(), b"concurrent")
        self.assertEqual(list(target.parent.iterdir()), [target])

    def test_busy_or_failed_second_install_keeps_first_and_can_be_retried(self):
        first = self.install("xenia")
        inode = first.stat().st_ino
        image, release = self.stage("canary")
        with profile_session(self.paths, EDGE, editing=True), self.assertRaises(SectionError):
            self.install("canary", image, release)
        with patch.object(SetupDraft, "commit", side_effect=SetupError("stale")), self.assertRaises(SectionError):
            self.install("canary", image, release)
        self.assertFalse((self.paths.state / "emulator-updates/xenia-canary.json").exists())
        self.assertTrue(self.available("canary"))
        self.assertFalse(self.available("xenia"))
        self.assertEqual(first.stat().st_ino, inode)
        self.assertEqual(self.install("canary", image, release).read_bytes(), image.read_bytes())
        self.assertEqual(len(list((self.paths.data / "providers").rglob("*.AppImage"))), 2)

    def test_config_conflict_preserves_later_file_edit_and_previous_receipt(self):
        target = files.first_target(self.paths, EDGE)
        receipt = self.paths.state / "emulator-updates/xenia-edge.json"
        previous = {"last": 123}
        updates._save(receipt, previous)
        original = self.config.read_text()

        def concurrent_edit(*_):
            target.unlink()
            target.write_bytes(b"later edit")
            raise SetupError("changed")

        with patch.object(SetupDraft, "commit", concurrent_edit), self.assertRaises(SectionError):
            self.install("xenia")
        self.assertEqual(target.read_bytes(), b"later edit")
        self.assertEqual(updates._read(receipt), previous)
        self.assertEqual(self.config.read_text(), original)

    def test_receipt_write_interrupted_after_publication_can_be_retried(self):
        receipt = self.paths.state / "emulator-updates/xenia-edge.json"
        save = updates._save

        def interrupted(path, data):
            save(path, data)
            raise OSError("directory sync failed")

        with patch.object(updates, "_save", side_effect=interrupted), self.assertRaisesRegex(SectionError, "disk space"):
            self.install("xenia")
        self.assertFalse(receipt.exists())
        self.assertTrue(self.available())
        self.assertTrue(self.install("xenia").is_file())

    def test_missing_system_tools_or_libraries_have_a_specific_action(self):
        available = {"readelf", "ldconfig"}
        with patch.object(files.shutil, "which", side_effect=lambda name, **_: name in available):
            with self.assertRaisesRegex(SectionError, "system tools and libraries"):
                require_download_tools()
            available.add("7zz")
            require_download_tools()
            available.remove("readelf")
            with self.assertRaisesRegex(SectionError, "system tools and libraries"):
                require_download_tools()
        self.preflight.side_effect = files.MissingDependency("library missing")
        with self.assertRaisesRegex(SectionError, "system tools and libraries"):
            self.install("xenia")
        self.assertTrue(self.available())

    def test_failed_checks_leave_no_executable_or_writes_outside_the_profile(self):
        self.preflight.side_effect = files.InstallError("required library missing")
        with self.assertRaises(SectionError):
            self.install("xenia")
        target = files.first_target(self.paths, EDGE)
        self.assertEqual(list(target.parent.iterdir()), [])
        target.parent.rmdir()
        target.parent.symlink_to(self.root)
        self.assertFalse(self.available())
        with self.assertRaises(SectionError):
            self.install("xenia")
        self.assertFalse(target.exists())
        target.parent.unlink()
        self.env["EMBERCADE_ROMS_ROOT"] = str(self.paths.data)
        self.assertFalse(self.available())
        with self.assertRaises(SectionError):
            self.install("xenia")
        self.assertFalse(target.exists())
