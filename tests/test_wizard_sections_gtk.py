"""Opt-in controller navigation on a private GTK display with disposable files."""

from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import tomllib
import unittest
from unittest.mock import Mock, patch

from embercade.first_run import WIZARD_SECTIONS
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

    def open(self, section):
        self.wizard = wizard = Wizard(self.config, self.GLib, self.Gtk, section=section)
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
            for section in WIZARD_SECTIONS:
                with self.subTest(section=section, language=language):
                    self.backend.reset_mock()
                    wizard = self.open(section)
                    self.assertEqual(wizard.language, language)
                    self.assertFalse(wizard.steps_box.get_visible())
                    self.assertFalse(wizard.launch_after_close)
                    self.assertEqual(wizard.hotkey, "guide-start")
                    if section in ("folders", "bios"):
                        entry = wizard.section_entries["bios"]
                        self.assertEqual(entry.get_text(), str(self.bios))
                        entry.set_text(str(self.games))
                    if section == "controller":
                        self.button("a")
                        self.assertEqual(wizard.hotkey, "back-start")
                    if section in ("software", "xbox", "ps3"):
                        self.assertEqual(self.backend.call_args.args[0][-2:], ("installer", "status"))
                    else:
                        self.backend.assert_not_called()
                    self.button("b")
                    self.assertTrue(wizard.closed)
                    self.assertFalse(wizard.section_saved)
                    self.flush()
                    self.assertEqual(self.config.read_text(), text)
                    self.assertEqual(self.config.stat().st_mtime_ns, stamp)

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
                self.assertEqual(full.page, "language")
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
        self.assertIn("A Auswahl ändern", wizard.controls_hint.get_text())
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
