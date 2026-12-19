"""Software Updates wizard coverage with a private XDG profile and simulated input."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from embercade.first_run_ui import UPDATE_CHOICES, Wizard, _gtk
from embercade.i18n import GERMAN, Translator
from embercade.update_preferences import load_preferences, preference_path, preset, save_preferences
from tests.test_controller_setup_ui import FakePad


class WizardUpdateChoicesTests(unittest.TestCase):
    def test_preset_labels_and_descriptions_are_localized(self):
        for key, title, description in UPDATE_CHOICES:
            with self.subTest(key=key):
                self.assertIn(title, GERMAN)
                self.assertIn(description, GERMAN)
                self.assertIn(preset(key)["interval"], ("manual", "daily"))

    def test_integrated_starter_is_used_for_steam_and_the_first_launch(self):
        wizard = Wizard.__new__(Wizard)
        wizard.state = Mock(config_path=Path("/fixture/config.toml"))
        wizard.command = ("/fixture/AppDir/usr/bin/embercade",)
        wizard.window = Mock()
        wizard._go = Mock()
        wizard._run_arguments = Mock()
        wizard._question = Mock(return_value=True)
        wizard.steam_enabled = True
        launcher = "/fixture/local copy/application/embercade-start"
        wizard._desktop_done(Mock(returncode=0, stdout=json.dumps({"launcher": launcher})))
        wizard._go.assert_called_once_with("updates")
        preview = wizard._run_arguments.call_args
        self.assertIn("--dry-run", preview.args[0])
        self.assertEqual(preview.kwargs["command"], (launcher,))
        preview.args[1](Mock(returncode=0))
        wizard._question.assert_called_once()
        register = wizard._run_arguments.call_args
        self.assertIn("--replace-existing", register.args[0])
        self.assertIn("--yes", register.args[0])
        self.assertEqual(register.kwargs["command"], (launcher,))
        wizard._launch()
        self.assertTrue(wizard.launch_after_close)
        self.assertEqual(wizard.command, (launcher,))


@unittest.skipUnless(os.environ.get("EMBERCADE_TEST_GTK") == "1", "opt-in GTK test display required")
class WizardUpdatesGtkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.GLib, cls.Gtk = _gtk()

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        env = {key: value for key, value in os.environ.items() if not key.startswith("EMBERCADE_")}
        env.update(HOME=str(root), XDG_CONFIG_HOME=str(root / "config"), XDG_DATA_HOME=str(root / "data"),
                   XDG_CACHE_HOME=str(root / "cache"), XDG_STATE_HOME=str(root / "state"))
        stack.enter_context(patch.dict(os.environ, env, clear=True))
        self.pad = FakePad()
        stack.enter_context(patch("embercade.first_run_ui.Gamepad", return_value=self.pad))
        self.wizard = Wizard(root / "config/embercade.toml", self.GLib, self.Gtk)
        self.wizard._message = Mock()
        self.wizard._run_arguments = Mock(side_effect=AssertionError("Unexpected setup action"))

    def tearDown(self):
        self.GLib.idle_add(self.wizard.window.destroy)
        self.Gtk.main()
        while self.Gtk.events_pending():
            self.Gtk.main_iteration_do(False)
        self.wizard.window.get_display().sync()

    def press(self, button):
        self.pad.sample({button})
        self.wizard._poll_gamepad()
        self.pad.sample(set())
        self.wizard._poll_gamepad()

    def test_controller_choice_and_unsubmitted_navigation(self):
        w = self.wizard
        w._go("updates")
        self.assertTrue(w.update_buttons["notify"].get_active())
        self.press("down")
        self.assertEqual(w.window.get_focus(), w.update_buttons["download"])
        self.assertTrue(w.window.get_focus_visible())
        self.press("a")
        self.press("a")
        self.assertTrue(w.update_buttons["download"].get_active())
        self.press("b")
        self.assertEqual(w.page, "desktop")
        w._save_desktop()
        self.assertTrue(w.update_buttons["download"].get_active())
        w._language_settings()
        w.language_choice.set_active_id("de")
        w._back()
        self.assertEqual(w.page, "updates")
        self.assertTrue(w.update_buttons["download"].get_active())
        self.assertFalse(preference_path().exists())
        w._save_updates()
        self.assertEqual(w.page, "checks")
        self.assertEqual(load_preferences(), preset("download"))
        w._back()
        self.assertEqual(w.window.get_focus(), w.update_buttons["download"])

    def test_all_presets_in_both_languages(self):
        w = self.wizard
        for language in ("de", "en"):
            w.language = language
            w._go("updates")
            for key, title, description in UPDATE_CHOICES:
                with self.subTest(language=language, key=key):
                    button = w.update_buttons[key]
                    self.assertEqual(button.get_accessible().get_name(), Translator(language)(title))
                    self.assertEqual(button.get_accessible().get_description(), Translator(language)(description))
                    button.set_active(True)
                    w._save_updates()
                    self.assertEqual(load_preferences(), preset(key))
                    self.assertEqual(w.page, "checks")
                    w._back()
                    self.assertEqual(w.page, "updates")
                    self.assertTrue(w.update_buttons[key].get_active())

    def test_custom_schedule_kept_until_a_preset_is_explicitly_saved(self):
        w = self.wizard
        custom = {"interval": "weekly", "download": "auto", "install": "startup"}
        save_preferences(custom)
        w._go("updates")
        self.assertTrue(w.update_buttons["custom"].get_active())
        with patch("embercade.update_preferences.save_preferences") as write:
            w._save_updates()
            write.assert_not_called()
        self.assertEqual(load_preferences(), custom)
        w._back()
        w.update_buttons["manual"].set_active(True)
        w._save_updates()
        self.assertEqual(load_preferences(), preset("manual"))
        w._back()
        self.assertNotIn("custom", w.update_buttons)

    def test_only_changing_the_preset_cancels_an_existing_plan(self):
        w = self.wizard
        save_preferences(preset("automatic"))
        with patch("embercade.update_starter.planned_action", return_value="exit"), \
                patch("embercade.update_starter.schedule") as schedule:
            w._go("updates")
            w._save_updates()
            schedule.assert_not_called()
            w._back()
            w.update_buttons["manual"].set_active(True)
            w._save_updates()
            schedule.assert_called_once_with("none", env=os.environ)
        self.assertEqual(load_preferences(), preset("manual"))

    def test_failed_plan_cancellation_does_not_confirm_a_policy_change(self):
        w = self.wizard
        save_preferences(preset("automatic"))
        w._go("updates")
        w.update_buttons["notify"].set_active(True)
        with patch("embercade.update_starter.planned_action", return_value="startup"), \
                patch("embercade.update_starter.schedule", side_effect=OSError("locked")):
            w._save_updates()
        self.assertEqual(w.page, "updates")
        self.assertTrue(w._message.call_args.kwargs["error"])
        self.assertEqual(load_preferences(), preset("automatic"))

    def test_save_failure_preserves_previous_policy_and_allows_retry(self):
        w = self.wizard
        save_preferences(preset("manual"))
        w._go("updates")
        w.update_buttons["automatic"].set_active(True)
        with patch("embercade.update_preferences.save_preferences", side_effect=OSError("read-only")):
            w._save_updates()
        self.assertEqual(w.page, "updates")
        self.assertTrue(w._message.call_args.kwargs["error"])
        self.assertEqual(load_preferences(), preset("manual"))
        w._save_updates()
        self.assertEqual(load_preferences(), preset("automatic"))
