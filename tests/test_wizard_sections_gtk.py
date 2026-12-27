"""Opt-in controller navigation on a private GTK display with disposable files."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import tomllib
import unittest
from unittest.mock import Mock, patch

from embercade.first_run import SETTINGS_SECTIONS
from embercade.first_run_ui import Wizard, _gtk


@unittest.skipUnless(os.environ.get("EMBERCADE_TEST_GTK") == "1", "opt-in GTK test display required")
class SectionGtkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.GLib, cls.Gtk = _gtk()

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(TemporaryDirectory()))
        self.games = self.root / "games"
        self.bios = self.root / "bios"
        self.games.mkdir()
        self.bios.mkdir()
        self.config = self.root / "settings.toml"
        self.original = (f'[paths]\nroms="{self.games}"\nbios="{self.bios}"\n'
                         '[controller]\nexit_hotkey="guide-start"\n[installer]\nlanguage="de"\n')
        self.config.write_text(self.original)
        env = {"HOME": str(self.root), "PATH": "/usr/bin", "LANG": "C.UTF-8",
               "GSETTINGS_BACKEND": "memory", "GTK_USE_PORTAL": "0"}
        self.stack.enter_context(patch.dict(os.environ, env, clear=True))
        self.pad = Mock(previous=set(), generation=1, controller=1)
        self.pad.poll.return_value = set()
        self.stack.enter_context(patch("embercade.first_run_ui.Gamepad", return_value=self.pad))
        self.stack.enter_context(patch("embercade.first_run_ui.controller_compat.status", return_value={}))
        self.backend = self.stack.enter_context(patch.object(Wizard, "_run_arguments"))
        self.wizard = None

    def tearDown(self):
        if self.wizard and not self.wizard.closed:
            self.wizard.window.destroy()
        self.flush()

    def flush(self):
        while self.Gtk.events_pending():
            self.Gtk.main_iteration_do(False)

    def open(self, section, *, game=None):
        self.wizard = wizard = Wizard(self.config, self.GLib, self.Gtk, section=section, game=game)
        self.GLib.source_remove(wizard.pad_source)
        wizard.pad_source = self.GLib.timeout_add(60000, lambda: True)
        wizard._message = Mock()
        self.flush()
        self.button(None)
        return wizard

    def button(self, button):
        self.pad.poll.return_value = {button} if button is not None else set()
        self.wizard._poll_gamepad()
        self.pad.poll.return_value = set()

    def press(self, button):
        self.button(button)
        self.flush()
        until = time.monotonic() + 6
        while self.wizard.busy and time.monotonic() < until:
            time.sleep(.01)
            self.flush()
        self.assertFalse(self.wizard.busy)

    def test_direct_core_download_from_empty_profile_offline_then_success(self):
        from embercade import core_release
        from embercade.cores import LibretroCoreResolver
        from embercade.paths import EmbercadePaths
        from tests.test_core_install import system
        from tests.test_core_updates import DATE, NAME, NEW, archive, crc

        project = self.root / "project"
        catalog = project / "resources/emulationstation/es_systems.cfg"
        catalog.parent.mkdir(parents=True)
        catalog.write_text("<systemList>" + system("mame", "mame078plus") + "</systemList>")
        os.environ.update(EMBERCADE_PROJECT_ROOT=str(project),
                          EMBERCADE_RETROARCH_SYSTEM_CONFIG=str(self.root / "unused.cfg"))
        original = LibretroCoreResolver.from_host
        self.enterContext(patch.object(LibretroCoreResolver, "from_host", side_effect=lambda config, env:
                                      original(config, env, fallback_core_directories=(self.root / "empty",))))
        target = EmbercadePaths.from_environment().data / "cores" / NAME
        offline = True

        def transfer(name, stream, *_args, **_kwargs):
            if offline:
                raise core_release.CoreUpdateError("network")
            stream.write(f"{DATE} {crc(NEW)} {NAME}.zip\n".encode() if name == ".index-extended" else archive())

        with patch.object(core_release, "_transfer", side_effect=transfer) as network, \
                patch.object(core_release, "inspect"):
            wizard = self.open("core-downloads")
            self.assertFalse(target.parent.exists())
            self.assertFalse(wizard.steps_box.get_visible())
            self.assertNotIn("cores", vars(wizard).get("section_entries", {}))
            self.press("a")  # Empty library: no remote lookup until other systems are included.
            network.assert_not_called()
            self.assertEqual(wizard._focused_control().get_label(), "Systeme ohne Spiele einbeziehen")
            self.press("a")
            self.assertIn("nicht erreichbar", wizard._message.call_args.args[1])
            self.assertFalse(wizard.closed)
            offline = False
            self.press("a")
            self.assertFalse(wizard.core_page.install_button.get_sensitive())
            self.press("a")
            self.press("up")
            wizard._question = Mock(return_value=False)
            self.press("a")
            self.assertFalse(target.exists())
            wizard._question.return_value = True
            self.press("a")
            self.assertEqual(target.read_bytes(), NEW)
            self.assertTrue(wizard.section_saved and wizard.closed)
            self.assertEqual(self.config.read_text(), self.original)

    def test_direct_appimage_download_uses_controller_and_one_confirmation_for_multiple_programs(self):
        from embercade import emulator_release as github
        from tests.test_emulator_install import metadata as desktop_metadata
        from tests.test_emulator_release import EDGE, CANARY, IMAGE, Response, metadata

        images = [IMAGE + key.encode() for key in (EDGE, CANARY)]
        info = [json.dumps(metadata(key, image)).encode() for key, image in zip((EDGE, CANARY), images)]
        responses = [github.NetworkError(), *map(Response, info)]
        for data, image in zip(info, images):
            responses.extend((Response(data), Response(image)))
        with patch.object(github, "_open", side_effect=responses) as network, \
                patch("embercade.imports._provider_metadata", side_effect=desktop_metadata), \
                patch("embercade.emulator_install._check_payload"), \
                patch("embercade.emulator_install.inspection_available", return_value=True), \
                patch("embercade.wizard_sections.seed_canary_default") as change_default:
            wizard = self.open("emulator-downloads")
            report = dict(requirements=[], cores=[dict(label="MAME", available=False)], active_systems=["xbox360"],
                          rpcs3=False, xemu_firmware=False, xemu_hdd=False, xemu_eeprom=False)
            self.backend.call_args.args[1](Mock(stdout=json.dumps(report), returncode=0))
            page = wizard.emulator_page
            self.assertIsNone(page.proceed_button)
            self.assertIs(wizard._focused_control(), page.toggles["xenia"])
            self.assertEqual(page.checked, {"xenia": True, "canary": False, "shadps4": False})
            self.press("down")
            self.press("down")
            self.press("a")
            self.assertTrue(page.checked["canary"])
            for _ in range(4):
                self.press("down")
            self.assertIs(wizard._focused_control(), page.install_button)
            network.assert_not_called()
            wizard._question = Mock(return_value=True)
            self.press("a")
            self.assertIn("nicht erreichbar", wizard._message.call_args.args[1])
            self.assertIs(wizard._focused_control(), page.install_button)
            self.assertEqual(self.config.read_text(), self.original)
            self.press("a")
            wizard._question.assert_called_once()
            prompt = wizard._question.call_args.args[1]
            self.assertIn("Xenia Edge", prompt)
            self.assertIn("Xenia Canary", prompt)
            self.assertNotIn("shadPS4", prompt)
            self.assertIn("Download von GitHub insgesamt", prompt)
            installed = tomllib.loads(self.config.read_text())["emulators"]
            self.assertEqual(set(installed), {EDGE, CANARY})
            for key, image in zip((EDGE, CANARY), images):
                self.assertEqual(Path(installed[key]["executable"]).read_bytes(), image)
            self.assertTrue(wizard.section_saved and wizard.closed)
            change_default.assert_not_called()

    def test_direct_local_appimages_retry_only_the_failed_install_even_without_host_status(self):
        from tests.test_emulator_install import metadata
        from tests.test_emulator_release import IMAGE, PS_FILE, archive
        wizard = self.open("emulator-downloads")
        page = wizard.emulator_page
        sources = {"canary": self.root / "Canary.AppImage", "shadps4": self.root / "emulator.zip"}
        sources["canary"].write_bytes(IMAGE + b"xenia-canary")
        sources["shadps4"].write_bytes(b"invalid")
        with patch("embercade.emulator_release._open") as network, \
                patch("embercade.imports._provider_metadata", side_effect=metadata), \
                patch("embercade.wizard_sections.seed_canary_default") as change_default, \
                patch.object(wizard, "_question", return_value=True) as consent:
            for key, path in sources.items():
                with patch.object(wizard, "_choose_directory", side_effect=lambda e, file: e.set_text(str(path))):
                    page.toggles[key].grab_focus()
                    self.press("down")
                    self.press("a")
            page.install_button.grab_focus()
            self.press("a")
            self.assertTrue(wizard.section_saved)
            self.assertFalse(wizard.closed)
            self.assertNotIn("canary", page.toggles)
            self.assertEqual(page.local, {"shadps4": sources["shadps4"]})
            installed = tomllib.loads(self.config.read_text())["emulators"]
            self.assertEqual(set(installed), {"xenia-canary"})
            canary = Path(installed["xenia-canary"]["executable"])
            stamp = canary.stat().st_mtime_ns
            sources["shadps4"].write_bytes(archive((PS_FILE, IMAGE + b"shadps4")))
            page.install_button.grab_focus()
            self.press("a")
            self.assertNotIn("Canary", consent.call_args.args[1])
            self.assertEqual(set(tomllib.loads(self.config.read_text())["emulators"]), {"xenia-canary", "shadps4"})
            self.assertEqual(canary.stat().st_mtime_ns, stamp)
            self.assertTrue(wizard.closed)
            change_default.assert_not_called()
            network.assert_not_called()

    def test_cores_editor_uses_controller_preview_confirmation_and_return(self):
        from embercade.core_install import Offer, Result
        from embercade.core_release import Build
        offer = Offer("mame2003_plus", ("mame078plus",), ("MAME",), Build("2026-12-20", "12345678"))
        with patch("embercade.core_install.preview", return_value=(offer,)) as preview, \
                patch("embercade.core_install.install", return_value=Result((offer.id,), ())) as install:
            wizard = self.open("cores")
            wizard.section_entries["cores"].set_text("/chosen/folder")
            preview.assert_not_called()
            self.assertEqual(wizard._focused_control().get_label(), "Fehlende Cores bei Libretro suchen")
            self.press("a")
            self.assertEqual(wizard._focused_control().get_label(), "Fehlende Cores installieren  ·  1")
            self.press("down")
            self.press("a")
            self.assertFalse(wizard.core_page.install_button.get_sensitive())
            self.press("a")
            other = Offer("fbneo", ("fbneo",), ("Neo Geo",), offer.build)
            preview.return_value = (offer, other)
            self.press("down")
            self.press("a")
            self.assertTrue(preview.call_args.kwargs["include_empty"])
            self.assertTrue(wizard.core_page.toggles[offer].get_active())
            self.assertFalse(wizard.core_page.toggles[other].get_active())
            preview.return_value = (offer,)
            self.press("b")
            self.assertIsNone(wizard.core_page)
            self.assertEqual(wizard.section_entries["cores"].get_text(), "/chosen/folder")
            self.press("a")
            wizard._question = Mock(return_value=False)
            self.press("a")
            install.assert_not_called()
            wizard._question.return_value = True
            self.press("a")
            self.assertEqual(install.call_args.args, (self.config, (offer,)))
            self.assertTrue(wizard.section_saved)
            self.assertEqual(self.config.read_text(), self.original)

    def test_first_run_missing_cores_can_be_reviewed_without_losing_emulator_choices(self):
        from embercade.core_install import Offer
        from embercade.core_release import Build
        wizard = self.open(None)
        wizard.language = "en"
        wizard.last_report = {"active_systems": ["xbox360", "mame"], "requirements": [],
                              "cores": [{"label": "mame078plus", "available": False}]}
        offers = tuple(Offer(f"test{i}", (f"test{i}",), ("MAME",), Build("2026-12-20", "12345678"))
                       for i in range(67))
        with patch("embercade.core_install.preview", return_value=offers) as preview, \
                patch("embercade.core_install.install") as install:
            wizard._go("emulators")
            preview.assert_not_called()
            self.assertEqual(wizard._focused_control().get_label(), "Check missing cores on Libretro")
            self.press("down")
            self.press("a")
            self.assertFalse(wizard.emulator_page.checked["xenia"])
            self.press("up")
            self.press("a")
            self.assertEqual(wizard._focused_control().get_label(), "Install missing cores  ·  67")
            self.assertLessEqual(wizard.window.get_preferred_height()[0], 720)
            self.assertLessEqual(wizard.window.get_preferred_width()[0], 1280)
            self.press("b")
            self.assertIsNone(wizard.core_page)
            self.assertFalse(wizard.emulator_page.checked["xenia"])
            install.assert_not_called()

    def test_initial_language_and_download_choices_are_reachable_with_the_dpad(self):
        wizard = self.open(None)
        self.press("up")
        self.assertEqual(wizard._focused_control().get_label(), wizard._t("Language"))
        self.press("a")
        self.assertEqual(wizard.page, "language")
        self.press("a")
        self.assertEqual(wizard.language, "en")
        self.press("down")
        self.assertEqual(wizard._focused_control().get_label(), "Save language and continue")
        with patch("embercade.emulator_download.query") as query:
            wizard.last_report = {"active_systems": ["xbox360", "ps4"], "requirements": []}
            wizard._go("emulators")
            page = wizard.emulator_page
            self.assertEqual(page.checked, {"xenia": True, "canary": False, "shadps4": True})
            self.assertLessEqual(wizard.window.get_preferred_height()[0], 720)
            self.assertLessEqual(wizard.window.get_preferred_width()[0], 1280)
            self.press("a")
            self.assertFalse(page.checked["xenia"])
            self.press("down")
            self.press("down")
            self.assertIs(wizard._focused_control(), page.toggles["canary"])
            self.press("a")
            self.assertTrue(page.checked["canary"])
            page.proceed_button.grab_focus()
            self.press("a")
            self.assertEqual(wizard.page, "host")
            self.press("b")
            self.assertEqual(page.checked, {"xenia": False, "canary": True, "shadps4": True})
            query.assert_not_called()
        self.assertEqual(self.config.read_text(), self.original)

    def test_wizard_back_forward_preserves_unsubmitted_appimages_and_local_install_stays_offline(self):
        from tests.test_emulator_install import metadata
        from tests.test_emulator_release import IMAGE, PS_FILE, archive
        wizard = self.open(None)
        wizard._go("assets")
        wizard._go("emulators")
        page = wizard.emulator_page
        self.assertFalse(page.install_button.get_sensitive())
        self.assertNotIn(page.install_button, wizard.focusables)
        local = {"canary": self.root / "Canary.AppImage", "shadps4": self.root / "chosen file.zip"}
        local["canary"].write_bytes(IMAGE + b"xenia-canary")
        local["shadps4"].write_bytes(archive((PS_FILE, IMAGE + b"shadps4")))
        saved = {k: p.read_bytes() for k, p in local.items()}
        with patch("embercade.emulator_release._open") as network, \
             patch("embercade.imports._provider_metadata", side_effect=metadata):
            for section, path in local.items():
                with patch.object(wizard, "_choose_directory", side_effect=lambda e, file: e.set_text(str(path))):
                    page.toggles[section].grab_focus()
                    self.press("down")
                    self.press("a")
            self.press("b")
            self.assertEqual(wizard.page, "assets")
            wizard._go("emulators")
            self.assertEqual(page.local, local)
            self.assertTrue(page.install_button.get_sensitive())
            page.install_button.grab_focus()
            with patch.object(wizard, "_question", return_value=True) as consent:
                self.press("a")
            self.assertIn(str(local["shadps4"]), consent.call_args.args[1])
            self.assertEqual(set(tomllib.loads(self.config.read_text())["emulators"]), {"xenia-canary", "shadps4"})
            self.assertEqual({k: p.read_bytes() for k, p in local.items()}, saved)
            network.assert_not_called()

    def test_preview_cancel_retry_and_missing_tools_keep_controller_focus(self):
        from embercade import emulator_release as github
        from tests.test_emulator_release import metadata, EDGE
        wizard = self.open("xenia")
        download = wizard._focused_control()
        self.assertEqual(download.get_label(), "Herunterladen und installieren")
        release = github._parse(EDGE, metadata())
        with patch("embercade.emulator_install.inspection_available", return_value=False), \
             patch("embercade.emulator_download.query") as query:
            self.press("a")
            query.assert_not_called()
            self.assertIn("AppImage-Prüfung", wizard._message.call_args.args[1])
        with patch("embercade.emulator_install.inspection_available", return_value=True), \
             patch("embercade.emulator_download.query", side_effect=[github.NetworkError(), release]) as query, \
             patch.object(wizard, "_question", return_value=False) as consent, \
             patch("embercade.emulator_download.stage") as stage:
            self.press("a")
            self.assertIs(wizard._focused_control(), download)
            self.assertIn("nicht erreichbar", wizard._message.call_args.args[1])
            self.press("a")
            self.assertEqual(query.call_count, 2)
            self.assertIs(wizard._focused_control(), download)
            self.assertIn(release.tag, consent.call_args.args[1])
            self.assertIn("MB", consent.call_args.args[1])
            stage.assert_not_called()
        self.assertEqual(self.config.read_text(), self.original)

    def test_b_during_second_transfer_discards_the_whole_uncommitted_selection(self):
        from threading import Event
        from embercade import emulator_release as github
        from tests.test_emulator_release import metadata
        wizard = self.open(None)
        wizard.last_report = {"active_systems": ["xbox360", "ps4"], "requirements": []}
        wizard._go("emulators")
        page = wizard.emulator_page
        page.install_button.grab_focus()
        folders, blocked = [], Event()

        def stage(release, folder, progress, interrupted):
            folders.append(folder)
            (folder / release.key).write_bytes(b"fixture")
            progress(1)
            if release.key == "shadps4":
                blocked.set()
                until = time.monotonic() + 4
                while not interrupted() and time.monotonic() < until:
                    time.sleep(.005)
            return folder / release.key

        with patch("embercade.emulator_install.inspection_available", return_value=True), \
             patch("embercade.emulator_download.query", side_effect=lambda k, stop: github._parse(k, metadata(k))), \
             patch.object(wizard, "_question", return_value=True), \
             patch("embercade.emulator_download.stage", side_effect=stage), \
             patch("embercade.emulator_setup.install") as install:
            self.button("a")
            until = time.monotonic() + 3
            while not blocked.is_set() and time.monotonic() < until:
                self.flush()
                time.sleep(.005)
            self.assertTrue(blocked.is_set())
            self.press("b")
            install.assert_not_called()
        self.assertIs(wizard._focused_control(), page.install_button)
        self.assertFalse(any(folder.exists() for folder in folders))
        self.assertEqual(self.config.read_text(), self.original)
        self.assertEqual(wizard.page, "emulators")
        wizard._message.assert_not_called()

    def test_completed_canary_install_does_not_repeat_if_default_or_host_check_fails(self):
        from embercade.first_run import read_state
        from tests.test_emulator_install import metadata
        from tests.test_emulator_release import IMAGE
        wizard = self.open(None)
        wizard._go("emulators")
        page = wizard.emulator_page
        original = self.root / "Canary.AppImage"
        original.write_bytes(IMAGE + b"xenia-canary")
        page.local["canary"] = original
        page.toggles["canary"].set_active(True)
        page.install_button.grab_focus()
        with patch("embercade.imports._provider_metadata", side_effect=metadata), \
             patch("embercade.wizard_sections.seed_canary_default", side_effect=OSError()), \
             patch.object(wizard, "_question", return_value=True), \
             patch("embercade.emulator_download.query") as query:
            self.press("a")
            self.assertIn("Installiert.", wizard._message.call_args.args[1])
            self.assertTrue(Path(read_state(self.config).canary).is_file())
            self.assertNotIn("canary", page.toggles)
            self.assertFalse(page.install_button.get_sensitive())
            wizard._refresh_page(Mock(returncode=1))
            self.assertNotIn("canary", page.toggles)
            query.assert_not_called()

    def test_a_program_configured_in_another_window_blocks_even_the_preview(self):
        wizard = self.open("shadps4")
        self.config.write_text(self.original + '[executables]\nshadps4="/my/program"\n')
        with patch("embercade.emulator_download.query") as query:
            self.press("a")
            query.assert_not_called()
        self.assertTrue(wizard._message.call_args.kwargs["error"])
        self.assertFalse(wizard.section_saved)

    def test_backup_creation_cancel_and_restore_from_controller(self):
        from embercade import backups
        wizard = self.open("backups")
        page = wizard.backup_page
        path = page.paths.saves / "xbox360/Player/save.bin"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"test progress")
        self.assertEqual(wizard._focused_control().get_label(), "Sicherung erstellen")
        self.press("a")
        self.assertEqual(page.view, "create")
        self.press("a")
        self.assertEqual(page.view, "home")
        self.assertEqual(len(backups.snapshots(page.paths)), 1)
        path.write_bytes(b"next level")
        self.press("down")
        self.press("a")
        self.assertEqual(page.view, "restore")
        with patch.object(wizard, "_question", return_value=False) as confirm:
            self.press("a")
            confirm.assert_called_once()
            self.assertEqual(path.read_bytes(), b"next level")
        with patch.object(wizard, "_question", return_value=True):
            self.press("a")
        self.assertEqual(path.read_bytes(), b"test progress")
        self.assertEqual(backups.snapshots(page.paths)[0].reason, "safety")
        self.assertEqual(self.config.read_text(), self.original)
        self.press("b")
        self.assertTrue(wizard.closed)

    def test_backup_controller_drills_down_one_save_returns_focus_and_can_undo(self):
        from embercade import backups
        wizard = self.open("backups")
        page = wizard.backup_page
        key = "snes/Adventure/A.srm"
        root = page.paths.saves
        for path in (root / key, root / "snes/Adventure/B.srm", root / "snes/Game.srm", root / "wii/Data"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"old")
        backups.create(page.paths, "saves")
        (root / key).write_bytes(b"new")
        (root / "snes/Adventure/B.srm").write_bytes(b"later")
        for action in ("down", "a", "a"):
            self.press(action)
        self.assertEqual(page.view, "saves")
        self.assertEqual(wizard._focused_control().get_label(), "Ganze Sicherung wiederherstellen")
        for action in ("down", "a", "down", "a", "b"):
            self.press(action)
        self.assertIn("Adventure  ·  2 Dateien", wizard._focused_control().get_label())
        self.press("a")
        self.assertEqual(wizard._focused_control().get_label(), "Ordner wiederherstellen · 2 Dateien")
        self.press("down")
        self.assertIn("A.srm  ·  3 B", wizard._focused_control().get_label())
        with patch.object(wizard, "_question", return_value=False) as confirm:
            self.press("a")
            self.assertIn(key, confirm.call_args.args[1])
            self.assertIn("Ausgewählte Dateien · 1 · 3 B", confirm.call_args.args[1])
            self.assertEqual((root / key).read_bytes(), b"new")
            self.assertEqual(len(backups.snapshots(page.paths)), 1)
            confirm.return_value = True
            self.press("a")
            self.assertEqual(page.view, "home")
            self.assertEqual((root / key).read_bytes(), b"old")
            self.assertEqual((root / "snes/Adventure/B.srm").read_bytes(), b"later")
            self.press("a")
            self.assertIn("Vor der Teilwiederherstellung", wizard._focused_control().get_label())
            self.press("a")
            self.assertEqual((root / key).read_bytes(), b"new")
            self.assertEqual((root / "snes/Adventure/B.srm").read_bytes(), b"later")
        self.assertEqual(self.config.read_text(), self.original)

    def test_backup_controller_folder_restore_and_cancel_in_english(self):
        from embercade import backups
        self.config.write_text(self.original.replace('"de"', '"en"'))
        wizard = self.open("backups")
        page = wizard.backup_page
        backups.save_preferences(page.paths, backups.Preferences(schedule="core"))
        root = page.paths.saves
        paths = (root / "psx/Slot A", root / "psx/Slot B", root / "snes/Slot A")
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"a" * 2048)
        backups.before_core_update(page.paths)
        for path in paths:
            path.write_bytes(b"current")
        for action in ("down", "a", "a"):
            self.press(action)
        self.assertIn("6 KiB", page.caption)
        self.assertEqual(wizard._focused_control().get_label(), "Restore entire backup")
        self.press("b")
        self.assertEqual(page.view, "restore")
        with patch.object(wizard, "_question", return_value=True) as confirm:
            for action in ("a", "down", "a", "a"):
                self.press(action)
            self.assertEqual(confirm.call_args.args[0], "Restore selected saves?")
            self.assertIn("Selected files · 2 · 4 KiB", confirm.call_args.args[1])
        self.assertEqual([path.read_bytes() for path in paths], [b"a" * 2048, b"a" * 2048, b"current"])

    def test_backup_controller_preferences_cancel_then_save(self):
        from embercade import backups
        wizard = self.open("backups")
        page = wizard.backup_page
        for action in ("down", "down", "a", "a", "b"):
            self.press(action)
        self.assertEqual(page.view, "home")
        self.assertTrue(backups.preferences(page.paths).automatic)
        for action in ("a", "a", "down", "a"):
            self.press(action)
        self.assertEqual(page.view, "options")
        self.assertFalse(page.auto.get_active())
        self.assertEqual(page.count.get_active_id(), "10")
        self.press("down")
        self.assertIs(wizard._focused_control(), page.schedule)
        self.assertEqual(page.schedule.get_active_id(), "off")
        for label in ("Täglich", "Wöchentlich", "Vor Core-Updates"):
            self.press("a")
            self.assertIn(label, page.schedule.get_active_text())
        self.assertLessEqual(wizard.window.get_preferred_height()[0], 720)
        self.assertLessEqual(wizard.window.get_preferred_width()[0], 1280)
        page.folder.set_text(str(self.root))
        for action in ("down", "down", "down", "a"):
            self.press(action)
        self.assertEqual(page.view, "home")
        self.assertEqual(backups.preferences(page.paths), backups.Preferences(self.root, False, 10, "core"))
        self.assertEqual(self.config.read_text(), self.original)

    def test_backup_reason_filter_cycles_present_reasons_and_remembers_nested_selection(self):
        from gi.repository import Gdk
        from embercade import backups
        wizard = self.open("backups")
        page = wizard.backup_page
        root = page.paths.saves / "xbox360"
        root.mkdir(parents=True)
        for name in ("A", "B"):
            (root / name).write_bytes(b"old")
        backups.create(page.paths, "saves")
        backups.create(page.paths)
        backups.save_preferences(page.paths, backups.Preferences(schedule="daily"))
        backups.on_library_exit(page.paths)
        backups.before_update(page.paths, "xenia-edge")
        backups.save_preferences(page.paths, backups.Preferences(schedule="core"))
        backups.before_core_update(page.paths)
        (root / "A").write_bytes(b"new")

        def verify(reason, count):
            self.assertEqual(page.view, "restore")
            self.assertEqual(len(wizard.focusables), count + 1)
            self.assertIs(wizard._focused_control(), wizard.focusables[0])
            labels = [child.get_text() for child in wizard.root.get_children() if isinstance(child, self.Gtk.Label)]
            self.assertIn("←  Filter  ·  " + reason + "  →", labels)
            if count < 5:
                self.assertTrue(all(reason in button.get_label() for button in wizard.focusables[:-1]))

        self.press("down")
        self.press("a")
        verify("Alle Sicherungen", 5)
        self.press("left")
        verify("Vor Core-Updates", 1)
        self.assertTrue(wizard._key(None, Mock(keyval=Gdk.KEY_Left)))
        verify("Vor dem Update", 1)
        self.assertTrue(wizard._key(None, Mock(keyval=Gdk.KEY_Right)))
        verify("Vor Core-Updates", 1)
        self.press("right")
        verify("Alle Sicherungen", 5)
        self.press("right")
        verify("Manuelle Sicherung", 2)
        self.press("right")
        verify("Zeitgesteuert", 1)
        self.press("a")
        self.assertEqual(page.view, "saves")
        with patch.object(wizard, "_question", return_value=False) as confirm:
            self.press("a")
            confirm.assert_called_once()
        self.press("b")
        verify("Zeitgesteuert", 1)
        self.press("b")
        self.press("a")
        verify("Alle Sicherungen", 5)
        self.assertEqual((root / "A").read_bytes(), b"new")
        self.assertEqual(len(backups.snapshots(page.paths)), 5)

    def test_single_backup_reason_does_not_add_controls_or_steal_navigation(self):
        from embercade import backups
        self.config.write_text(self.original.replace('"de"', '"en"'))
        wizard = self.open("backups")
        page = wizard.backup_page
        page.paths.saves.mkdir(parents=True)
        (page.paths.saves / "Game.srm").write_bytes(b"save")
        for _ in range(2):
            backups.create(page.paths, "saves")
        self.press("down")
        self.press("a")
        self.assertEqual(len(wizard.focusables), 3)
        self.assertFalse(any("Filter" in child.get_text() for child in wizard.root.get_children()
                             if isinstance(child, self.Gtk.Label)))
        with patch.object(wizard, "_question", return_value=False) as confirm:
            self.press("right")
            confirm.assert_called_once()
        self.press("left")
        self.assertEqual(page.view, "home")

    def test_game_saves_controller_focus_cancel_restore_and_recovery(self):
        from embercade.game_saves import Game
        from embercade.paths import EmbercadePaths
        game = Game("snes", "/userdata/roms/snes/" + "Ü" * 100 + " (USA).sfc")
        rom = self.games / "snes" / Path(game.rom).name
        rom.parent.mkdir()
        rom.write_bytes(b"game")
        save = EmbercadePaths.from_environment().saves / (game.key + ".srm")
        save.parent.mkdir(parents=True)
        save.write_bytes(b"earlier")
        wizard = self.open("backups", game=game)
        self.press(None)
        self.assertEqual(wizard._focused_control().get_label(), "Spielstand sichern")
        labels = [child.get_text() for child in wizard.root.get_children() if isinstance(child, self.Gtk.Label)]
        self.assertTrue(any("Zuletzt geändert" in text for text in labels))
        self.assertLessEqual(wizard.window.get_size().width, 1280)
        self.press("a")
        self.assertEqual(wizard._focused_control().get_label(), "Spielstand sichern")
        save.write_bytes(b"later")
        self.press("down")
        self.assertIn("Spielsicherung", wizard._focused_control().get_label())
        with patch.object(wizard, "_question", return_value=False) as confirm:
            self.press("a")
            confirm.assert_called_once()
            self.assertEqual(save.read_bytes(), b"later")
            self.assertIn("Spielsicherung", wizard._focused_control().get_label())
            confirm.return_value = True
            self.press("a")
            self.assertEqual(save.read_bytes(), b"earlier")
        self.assertEqual(wizard.backup_page.overview.copies[0].item.reason, "selection")
        self.press("b")
        self.assertTrue(wizard.closed)

        self.config.write_text(self.original.replace('"de"', '"en"'))
        save.unlink()
        wizard = self.open("backups", game=game)
        self.press(None)
        self.assertIn("Before selective restore", wizard._focused_control().get_label())
        with patch.object(wizard, "_question", return_value=True):
            self.press("a")
        self.assertEqual(save.read_bytes(), b"later")
        self.assertEqual(wizard._focused_control().get_label(), "Back up this game")
        self.press("b")
        self.assertTrue(wizard.closed)
        self.assertEqual(rom.read_bytes(), b"game")

    def test_backup_controller_scheduled_restore_in_english(self):
        from embercade import backups
        self.config.write_text(self.original.replace('"de"', '"en"'))
        wizard = self.open("backups")
        page = wizard.backup_page
        for action in ("down", "down", "a", "down", "down", "a"):
            self.press(action)
        self.assertEqual(page.schedule.get_active_text(), "Automatic save backups · Daily")
        self.press("b")
        self.assertEqual(backups.preferences(page.paths).schedule, "off")
        for action in ("a", "down", "down", "a", "down", "down", "down", "a"):
            self.press(action)
        self.assertEqual(backups.preferences(page.paths).schedule, "daily")
        save = page.paths.saves / "test.sav"
        save.parent.mkdir(parents=True)
        save.write_bytes(b"earlier")
        self.assertIsNotNone(backups.on_library_exit(page.paths))
        save.write_bytes(b"later")
        self.press("up")
        self.press("a")
        self.assertIn("Saved games  ·  Scheduled", wizard._focused_control().get_label())
        with patch.object(wizard, "_question", return_value=True):
            self.press("a")
        self.assertEqual(save.read_bytes(), b"earlier")
        self.assertEqual(backups.snapshots(page.paths)[0].reason, "safety")

    def test_back_from_every_page_preserves_the_original_profile_in_both_languages(self):
        for language in ("de", "en"):
            text = self.original.replace('"de"', f'"{language}"')
            self.config.write_text(text)
            stamp = self.config.stat().st_mtime_ns
            for section in SETTINGS_SECTIONS:
                with self.subTest(section=section, language=language):
                    self.backend.reset_mock()
                    wizard = self.open(section)
                    self.assertEqual(wizard.language, language)
                    self.assertFalse(wizard.steps_box.get_visible())
                    self.assertFalse(wizard.launch_after_close)
                    self.assertEqual(wizard.state.exit_hotkey, "guide-start")
                    if section in ("folders", "bios"):
                        entry = wizard.section_entries["bios"]
                        self.assertEqual(entry.get_text(), str(self.bios))
                        entry.set_text(str(self.games))
                    if section == "controller":
                        self.assertFalse(any(isinstance(widget, self.Gtk.ComboBox)
                                             for widget in wizard.focusables))
                        self.assertEqual(wizard.focusables[0].get_label(), wizard._t("Test exit combination"))
                    if section in ("software", "xbox", "ps3", "emulator-downloads"):
                        self.assertEqual(self.backend.call_args.args[0][-2:], ("installer", "status"))
                    else:
                        self.backend.assert_not_called()
                    self.button("b")
                    self.assertTrue(wizard.closed)
                    self.assertFalse(wizard.section_saved)
                    self.flush()
                    self.assertEqual(self.config.read_text(), text)
                    self.assertEqual(self.config.stat().st_mtime_ns, stamp)

    def test_installer_language_is_independent_and_returns_directly_to_library(self):
        from embercade.installer_preferences import save_language
        with patch("embercade.first_run_ui.frontend_language", return_value="en"):
            wizard = self.open("language")
        self.assertEqual(wizard.language_choice.get_active_id(), "de")
        self.assertIn("Sprache der Einrichtung", wizard.window.get_title())
        self.press("a")
        self.assertEqual(wizard.language_choice.get_active_id(), "en")
        self.press("down")
        self.assertEqual(wizard._focused_control().get_label(), "Save and return")
        self.press("a")
        args, done = self.backend.call_args.args
        self.assertEqual(args, ("--config", str(self.config), "installer", "language", "--language", "en"))
        done(Mock(returncode=1))
        self.assertFalse(wizard.closed)
        self.assertEqual(self.config.read_text(), self.original)
        save_language(self.config, "en")
        done(Mock(returncode=0))
        self.assertTrue(wizard.section_saved and wizard.closed)
        self.assertEqual(wizard.page, "language")
        expected = tomllib.loads(self.original)
        expected["installer"]["language"] = "en"
        self.assertEqual(tomllib.loads(self.config.read_text()), expected)

    def test_managed_shortcuts_use_the_starter_without_wizard_or_nested_launch(self):
        import json
        with patch("embercade.first_run_ui.update_starter.managed_version", return_value="1.0.12"):
            wizard = self.open("desktop")
        self.assertIn("Desktop und Steam", wizard.window.get_title())
        self.assertNotIn("local_image_enabled", wizard.desktop_toggles)
        wizard._question = Mock(return_value=True)
        with patch.dict(os.environ, {"EMBERCADE_PREFIX": "/fixture/usr"}):
            for action in ("down", "a", "down", "a", "down", "a"):
                self.press(action)
        args, done = self.backend.call_args.args
        self.assertEqual(args[-4:], ("installer", "desktop", "--shortcut", "--shortcuts-only"))
        launcher = "/fixture/application/embercade-start"
        done(Mock(returncode=0, stdout=json.dumps({"launcher": launcher})))
        self.assertFalse(wizard.closed)
        self.assertEqual(self.backend.call_args.kwargs["command"], (launcher,))
        self.assertIn("--dry-run", self.backend.call_args.args[0])
        self.backend.call_args.args[1](Mock(returncode=0))
        wizard._question.assert_called_once()
        self.assertIn("--yes", self.backend.call_args.args[0])
        self.backend.call_args.args[1](Mock(returncode=0))
        self.assertTrue(wizard.section_saved and wizard.closed)
        self.assertFalse(wizard.launch_after_close)
        self.assertEqual(wizard.page, "desktop")
        self.assertEqual(self.config.read_text(), self.original)

    def test_steam_only_can_be_declined_without_saving_or_entering_wizard(self):
        wizard = self.open("desktop")
        wizard._question = Mock(return_value=False)
        with patch.dict(os.environ, {"EMBERCADE_PREFIX": "/fixture/usr"}):
            for action in ("a", "down", "down", "a", "down", "a"):
                self.press(action)
        self.backend.assert_called_once()
        self.assertIn("--dry-run", self.backend.call_args.args[0])
        self.backend.call_args.args[1](Mock(returncode=0))
        wizard._question.assert_called_once()
        self.backend.assert_called_once()
        self.assertFalse(wizard.closed or wizard.section_saved)
        self.assertEqual(wizard.page, "desktop")
        self.press("b")
        self.assertTrue(wizard.closed)

    def test_explicit_frontend_language_overrides_setup_only_for_individual_sections(self):
        path = self.root / ".config/embercade/emulators/emulationstation/es_settings.cfg"
        path.parent.mkdir(parents=True)
        for saved, choice, expected in ((None, "de", "de"), ("en", "de", "de"),
                                        ("de", "en_US", "en"), ("de", "en_GB", "en"),
                                        ("de", "", "de"), ("de", "unknown", "de")):
            with self.subTest(saved=saved, frontend=choice):
                text = f'[installer]\nlanguage="{saved}"\n' if saved else ""
                self.config.write_text(text)
                xml = f'<config><string name="EmbercadeInterfaceLanguage" value="{choice}"/></config>'
                path.write_text(xml)
                wizard = self.open("folders")
                self.assertEqual(wizard.language, expected)
                self.assertEqual(wizard.focusables[-2].get_label(),
                                 "Speichern und zurück" if expected == "de" else "Save and return")
                self.button("b")
                full = self.open(None)
                self.assertEqual(full.language, saved or "en")
                self.assertEqual(full.page, "quick")
                self.button("b")
                self.assertEqual(path.read_text(), xml)
                self.assertEqual(self.config.read_text(), text)
        path.write_text("<invalid")
        self.assertEqual(self.open("folders").language, "de")
        self.assertEqual(path.read_text(), "<invalid")

    def test_first_selection_and_dpad_target_remain_visible_without_keyboard_focus(self):
        wizard = self.open("controller")
        wizard.window.set_focus_visible(False)
        first = wizard.focusables[0]
        self.assertTrue(first.get_style_context().has_class("current-control"))
        self.assertIn("A Bestätigen", wizard.controls_hint.get_text())
        self.button("down")
        self.assertFalse(first.get_style_context().has_class("current-control"))
        self.assertTrue(wizard.focusables[1].get_style_context().has_class("current-control"))
        self.assertIn("A Bestätigen", wizard.controls_hint.get_text())
        self.assertFalse(wizard.step_progress.get_visible())
        self.button("b")

    def test_reconnected_drive_accepts_existing_folders_without_rewriting_settings(self):
        self.games.rmdir()
        stamp = self.config.stat().st_mtime_ns
        wizard = self.open("folders")
        self.assertFalse(wizard.state.configured)
        self.games.mkdir()
        self.button("up")
        self.button("up")
        self.assertEqual(wizard.window.get_focus().get_label(), "Speichern und zurück")
        self.button("a")
        timeout = self.GLib.timeout_add(3500, self.Gtk.main_quit)
        self.Gtk.main()
        self.assertTrue(wizard.section_saved)
        self.GLib.source_remove(timeout)
        self.assertEqual(self.config.stat().st_mtime_ns, stamp)
        self.assertEqual(self.config.read_text(), self.original)

    def test_dpad_opens_folder_accepts_choice_and_saves_only_bios(self):
        destination = self.bios / "external BIOS"
        destination.mkdir()
        wizard = self.open("bios")
        entry = wizard.section_entries["bios"]
        self.assertEqual(wizard.window.get_focus(), entry.browse_button)
        errors = []

        def select():
            try:
                self.assertIsNotNone(wizard.folder_dialog)
                self.button("down")
                self.assertEqual(wizard.folder_dialog.get_filename(), str(destination))
                self.button("x")
            except Exception as error:
                errors.append(error)
                if wizard.folder_dialog:
                    self.button("b")
            return False

        self.GLib.timeout_add(380, select)
        self.button("a")
        self.flush()
        if errors:
            raise errors[0]
        self.assertEqual(entry.get_text(), str(destination))
        self.assertEqual(self.config.read_text(), self.original)
        self.assertEqual(wizard.window.get_focus(), entry.browse_button)
        self.button("down")
        self.assertEqual(wizard.window.get_focus().get_label(), "Speichern und zurück")
        self.button("a")
        timeout = self.GLib.timeout_add(3500, self.Gtk.main_quit)
        self.Gtk.main()
        self.assertTrue(wizard.closed)
        self.GLib.source_remove(timeout)
        self.assertTrue(wizard.section_saved)
        expected = tomllib.loads(self.original)
        expected["paths"]["bios"] = str(destination)
        self.assertEqual(tomllib.loads(self.config.read_text()), expected)
        self.backend.assert_not_called()

    def test_picker_cancel_and_unapproved_program_changes_do_not_write(self):
        wizard = self.open("programs")
        entry = wizard.section_entries["dolphin"]
        fixture = self.root / "program"
        fixture.write_bytes(b"fixture")
        entry.set_text(str(fixture))
        self.GLib.timeout_add(320, lambda: self.button("b"))
        wizard._choose_directory(entry, file=True)
        self.assertEqual(entry.get_text(), str(fixture))
        self.assertFalse(wizard.closed)
        with patch.object(wizard, "_question", return_value=False), patch.object(wizard, "_run_job") as runner:
            wizard._save_fields()
            runner.assert_not_called()
        self.button("b")
        self.assertTrue(wizard.closed)
        self.assertEqual(self.config.read_text(), self.original)
        self.backend.assert_not_called()

    def test_mouse_prefers_portal_and_controller_uses_navigable_gtk_picker(self):
        wizard = self.open("bios")
        entry = wizard.section_entries["bios"]
        pickers = []

        def cancel():
            pickers.append(type(wizard.folder_dialog))
            self.button("b")
            return False

        with patch("embercade.first_run_ui.native_portal_available", return_value=True) as portal:
            self.GLib.timeout_add(300, cancel)
            entry.browse_button.clicked()
            self.GLib.timeout_add(300, cancel)
            self.button("a")
            self.flush()
        self.assertEqual(pickers, [self.Gtk.FileChooserNative, self.Gtk.FileChooserDialog])
        portal.assert_called_once_with(file=False)
        self.assertFalse(wizard._controller_activation)
        self.assertEqual(entry.get_text(), str(self.bios))
        self.assertEqual(self.config.read_text(), self.original)
