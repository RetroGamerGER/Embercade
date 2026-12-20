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
        page.folder.set_text(str(self.root))
        for action in ("down", "down", "down", "a"):
            self.press(action)
        self.assertEqual(page.view, "home")
        self.assertEqual(backups.preferences(page.paths), backups.Preferences(self.root, False, 10))
        self.assertEqual(self.config.read_text(), self.original)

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
