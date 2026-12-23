"""Software Updates wizard coverage with a private XDG profile and simulated input."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from embercade.first_run_ui import DESKTOP_ERRORS, UPDATE_CHOICES, Wizard, _gtk
from embercade.i18n import GERMAN, Translator
from embercade.update_preferences import load_preferences, preference_path, preset, save_preferences
from embercade.version import __version__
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


class WizardLocalImageTests(unittest.TestCase):
    def setUp(self):
        self.source = "/fixture/Downloads/Embercade.AppImage"
        self.target = Path("/fixture/Applications/Embercade/Embercade-1.0-x86_64.AppImage")
        self.enterContext(patch.dict(os.environ, {
            "EMBERCADE_APPIMAGE": "1", "APPIMAGE": self.source, "EMBERCADE_PREFIX": "/fixture/AppDir/usr",
        }))
        self.legacy = self.enterContext(patch(
            "embercade.desktop_integration.legacy_menu_image", return_value=self.target,
        ))
        w = self.w = Wizard.__new__(Wizard)
        w.state = Mock(config_path=Path("/fixture/config.toml"), configured=True)
        w.language = "de"
        w._remember_visible_fields = Mock()
        w._question = Mock(return_value=True)
        w._run_arguments = Mock()
        w._go = Mock()
        w._message = Mock()
        w.window = Mock()
        w.integration_launcher = None
        w.menu_enabled, w.local_image_enabled = False, True
        w.shortcut_enabled, w.steam_enabled = True, True
        self.result = {
            "launcher": str(self.target), "image_status": "updated", "version": __version__,
            "image": str(self.target), "backup": "/fixture/Backup folder", "steam_target": "different",
        }

    def test_both_routes_require_confirmation_before_replacing_a_different_image(self):
        w = self.w
        w._question.return_value = False
        for quick in (False, True):
            with self.subTest(quick=quick):
                w._question.reset_mock()
                w._save_desktop(quick=quick)
                w._question.assert_called_once()
                text = w._question.call_args.args[1]
                self.assertIn(str(self.target), text)
                self.assertIn(__version__, text)
                self.assertIn("ersetzen", text)
                w._run_arguments.assert_not_called()
                w._go.assert_not_called()

    def test_quick_update_confirms_exact_target_then_starts_it_without_changing_preferences(self):
        w = self.w
        w._save_desktop(quick=True)
        args, done = w._run_arguments.call_args.args
        self.assertEqual(args, (
            "--config", "/fixture/config.toml", "installer", "desktop", "--replace-legacy", str(self.target),
        ))
        done(Mock(returncode=0, stdout=json.dumps(self.result)))
        w._go.assert_called_once_with("image_done")
        w._run_arguments.assert_called_once()  # Steam was selected on a previous visit.
        summary = w._image_result_text(w.desktop_result)
        for value in (str(self.target), __version__, "aktualisiert", "Backup folder", "Steam"):
            self.assertIn(value, summary)
        w._launch()
        self.assertEqual(w.command, (str(self.target),))
        w.window.destroy.assert_called_once()

    def test_normal_installation_keeps_original_choices_and_shows_result(self):
        w = self.w
        w.steam_enabled = False
        w._save_desktop()
        args, done = w._run_arguments.call_args.args
        self.assertEqual(args[-4:], ("--no-menu", "--shortcut", "--replace-legacy", str(self.target)))
        done(Mock(returncode=0, stdout=json.dumps(self.result)))
        w._go.assert_called_once_with("updates")
        self.assertIn(str(self.target), w._message.call_args.args[1])

    def test_same_image_and_new_installations_skip_the_legacy_confirmation(self):
        for previous in (None, Path(self.source)):
            self.legacy.return_value = previous
            self.w._save_desktop(quick=True)
            self.w._question.assert_not_called()
            self.assertNotIn("--replace-legacy", self.w._run_arguments.call_args.args[0])

    def test_original_image_does_not_attempt_a_legacy_replacement(self):
        self.w.local_image_enabled = False
        self.w._save_desktop()
        self.legacy.assert_not_called()
        self.assertIn("--original-image", self.w._run_arguments.call_args.args[0])

    def test_failed_or_unconfirmed_installation_stays_on_the_current_page(self):
        for result in (Mock(returncode=2), Mock(returncode=0, stdout='{"launcher":"/old"}')):
            self.w._desktop_done(result, quick=True)
            self.w._go.assert_not_called()
            self.assertTrue(self.w._message.call_args.kwargs["error"])
            self.assertIsNone(self.w.integration_launcher)

    def test_quick_update_does_not_report_success_for_a_protected_classic_installation(self):
        data = dict(self.result, image_status="kept", image="", backup="", launcher="/fixture/classic")
        self.w._desktop_done(Mock(returncode=0, stdout=json.dumps(data)), quick=True)
        self.w._go.assert_not_called()
        self.assertIn("geschützt", self.w._message.call_args.args[1])
        self.assertIsNone(self.w.integration_launcher)

    def test_desktop_failures_show_localized_guidance_and_do_not_advance(self):
        for language in ("de", "en"):
            self.w.language = language
            for error, hint in DESKTOP_ERRORS.items():
                with self.subTest(language=language, error=error):
                    self.assertIn(hint, GERMAN)
                    self.w._desktop_done(Mock(returncode=2, stderr=f"error: {error}\n"), quick=True)
                    self.assertEqual(self.w._message.call_args.args[1], Translator(language)(hint))
            self.w._desktop_done(Mock(returncode=2, stderr="unknown failure"), quick=True)
            self.assertIn("Speicherplatz" if language == "de" else "free space", self.w._message.call_args.args[1])
            self.w._go.assert_not_called()

    def test_feedback_distinguishes_kept_classic_installation_and_steam_warnings(self):
        for language, words in (("de", ("installiert", "bereits", "geschützt", "eindeutig", "lesen")),
                                ("en", ("Installed", "already", "protected", "unclear", "read"))):
            self.w.language = language
            for status, word in zip(("installed", "current", "kept"), words[:3]):
                data = dict(self.result, image_status=status, backup="", steam_target="")
                if status == "kept":
                    data.update(launcher="/fixture/classic", image="")
                text = self.w._image_result_text(data)
                self.assertIn(word, text)
                self.assertIn(data["launcher"], text)
                if status == "kept":
                    self.assertNotIn(__version__, text)
                self.assertNotIn("Steam", text)
            for status, word in zip(("ambiguous", "unreadable"), words[3:]):
                self.assertIn(word, self.w._image_result_text(dict(self.result, steam_target=status)))


STARTER_OFFER = dict(old="/fixture/Previous copy/Embercade.AppImage",
                     launcher="/fixture/Local copy/embercade-start", steam="ready", pending=False)
STARTER_RESULT = dict(launcher=STARTER_OFFER["launcher"], image="/fixture/Local copy/Embercade.AppImage",
                      image_status="migrated", version=__version__, backup="/fixture/Backup folder",
                      steam_migrated=False, steam_target="ready")


class WizardMigrationTests(unittest.TestCase):
    def setUp(self):
        self.offer = self.enterContext(patch("embercade.desktop_integration.migration_offer",
                                             return_value=STARTER_OFFER))
        w = self.w = Wizard.__new__(Wizard)
        w.state = Mock(config_path=Path("/fixture/config.toml"), configured=True)
        w.language = "de"
        w.integration_launcher = None
        w.steam_enabled = True  # A previous choice must never register a new Steam entry here.
        w._question = Mock(return_value=True)
        w._run_arguments = Mock()
        w._remember_visible_fields = Mock()
        w._go, w._message, w._steam, w.window = Mock(), Mock(), Mock(), Mock()
        self.args = ("--config", "/fixture/config.toml", "installer", "desktop",
                     "--migrate-to-starter", STARTER_OFFER["old"])

    def test_setup_and_steam_need_separate_consent_in_both_languages(self):
        w = self.w
        for language, words in (("de", ("sichert", "Zeitplan")), ("en", ("back up", "schedule"))):
            w.language = language
            w._question.side_effect = [False, True, False]
            w._migrate(quick=True, pending=False)
            w._run_arguments.assert_not_called()
            text = w._question.call_args.args[1]
            for value in (*words, STARTER_OFFER["old"], STARTER_OFFER["launcher"]):
                self.assertIn(value, text)
            w._migrate(quick=True, pending=False)
            self.assertEqual(w._run_arguments.call_args.args[0], self.args)
            text = w._question.call_args.args[1]
            for value in ("AppID", "artwork", STARTER_OFFER["old"], STARTER_OFFER["launcher"]):
                self.assertIn(value.lower(), text.lower())
            w._run_arguments.reset_mock()

    def test_regular_route_confirms_steam_and_goes_to_updates_without_registering(self):
        w = self.w
        w._migrate(quick=False, pending=False)
        args, done = w._run_arguments.call_args.args
        self.assertEqual(args, (*self.args, "--migrate-steam"))
        data = dict(STARTER_RESULT, steam_migrated=True, steam_target="", steam_backup="/fixture/shortcuts.vdf")
        done(Mock(returncode=0, stdout=json.dumps(data)))
        w._go.assert_called_once_with("updates")
        w._steam.assert_not_called()
        self.assertIn("AppID", w._message.call_args.args[1])
        self.assertIn(data["steam_backup"], w._message.call_args.args[1])
        self.assertTrue(w._uses_update_starter())
        w._launch()
        self.assertEqual(w.command, (STARTER_OFFER["launcher"],))

    def test_no_steam_changes_for_missing_running_or_unmatched_shortcuts(self):
        w = self.w
        for status in ("", "running", "different", "ambiguous", "unreadable"):
            self.offer.return_value = dict(STARTER_OFFER, steam=status)
            w._question.reset_mock()
            w._migrate(quick=True, pending=False)
            w._question.assert_called_once()
            self.assertEqual(w._run_arguments.call_args.args[0], self.args)
            if status:
                self.assertIn("Steam", w._question.call_args.args[1])

    def test_pending_never_reinstalls_or_switches_without_permission(self):
        w = self.w
        w._question.return_value = False
        for status in ("running", "different", "ambiguous", "unreadable", "", "ready"):
            self.offer.return_value = dict(STARTER_OFFER, pending=True, steam=status)
            w._migrate(quick=True, pending=True)
        w._question.assert_called_once()
        self.offer.return_value = STARTER_OFFER  # No longer a pending installation.
        w._migrate(quick=True, pending=True)
        self.offer.return_value = None
        w._migrate(quick=True, pending=True)
        self.assertIn("Steam", w._message.call_args.args[1])
        w._run_arguments.assert_not_called()
        w._go.assert_not_called()

    def test_incomplete_or_contradictory_results_never_claim_success(self):
        w = self.w
        w._migrate(quick=True, pending=False)
        done = w._run_arguments.call_args.args[1]
        for changed in (dict(image=""), dict(launcher="/other"), dict(image_status="installed"), dict(backup=""),
                        dict(steam_migrated=True, steam_target="failed"), dict(steam_migrated="yes")):
            done(Mock(returncode=0, stdout=json.dumps(dict(STARTER_RESULT, **changed))))
            self.assertTrue(w._message.call_args.kwargs["error"])
            self.assertIsNone(w.integration_launcher)
        w._go.assert_not_called()
        done(Mock(returncode=0, stdout=json.dumps(dict(STARTER_RESULT, steam_target="failed"))))
        w._go.assert_called_once_with("image_done")
        self.assertIn("nicht umstellen", w._image_result_text(w.desktop_result))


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

    def test_configured_appimage_has_a_short_update_route_in_both_languages(self):
        w = self.wizard
        w.state = Mock(configured=True, config_path=Path("/fixture/embercade.toml"))
        for locale, button, check in (
            ("de", "Lokale AppImage aktualisieren", "Vorhandene Einrichtung prüfen"),
            ("en", "Update local AppImage", "Check existing setup"),
        ):
            w.language = locale
            w._go("welcome")
            self.assertNotIn(button, [item.get_label() for item in w.focusables])
            with patch.dict(os.environ, {"EMBERCADE_APPIMAGE": "1", "APPIMAGE": "/fixture/new.AppImage"}):
                w._go("welcome")
                choices = {item.get_label(): item for item in w.focusables}
                self.assertIn(check, choices)
                with patch.object(w, "_save_desktop") as save:
                    choices[button].clicked()
                    save.assert_called_once_with(quick=True)
                image = "/fixture/" + "a" * 170 + ".AppImage"
                data = dict(launcher=image, image_status="updated", version=__version__, image=image,
                            backup=image + ".backup", steam_target="different")
                w._desktop_done(Mock(returncode=0, stdout=json.dumps(data)), quick=True)
                self.assertEqual(w.page, "image_done")
                self.assertIn(image, w.root.get_children()[0].get_text())
                self.assertLessEqual(w.window.get_preferred_width()[0], 1280)
                self.assertLessEqual(w.window.get_preferred_height()[0], 720)
                self.assertEqual(w.window.get_focus().get_label(), Translator(locale)("Start Embercade"))
                w._back()
                self.assertEqual(w.page, "welcome")
                self.assertFalse(preference_path().exists())

    def test_migration_remains_optional_and_can_finish_steam_after_closing_it(self):
        w = self.wizard
        w.state = Mock(configured=True, config_path=Path("/fixture/config.toml"))
        w._question = Mock(return_value=True)
        w._run_arguments = Mock()
        self.enterContext(patch.dict(os.environ, {"EMBERCADE_APPIMAGE": "1", "APPIMAGE": "/fixture/new.AppImage"}))
        offer = self.enterContext(patch("embercade.desktop_integration.migration_offer"))

        def choices():
            self.assertLessEqual(w.window.get_preferred_width()[0], 1280)
            self.assertLessEqual(w.window.get_preferred_height()[0], 720)
            return {item.get_label(): item for item in w.focusables}

        for language in ("de", "en"):
            w.language = language
            setup = w._t("Set up update starter")
            switch = w._t("Switch Steam shortcut")
            offer.return_value = None
            w._go("welcome")
            self.assertNotIn(setup, choices())
            offer.return_value = dict(STARTER_OFFER, steam="running")
            w._go("desktop")
            self.assertIn(setup, choices())
            w._go("welcome")
            self.assertIn(w._t("Update local AppImage"), choices())
            choices()[setup].clicked()
            args, done = w._run_arguments.call_args.args
            self.assertNotIn("--migrate-steam", args)
            done(Mock(returncode=0, stdout=json.dumps(dict(STARTER_RESULT, steam_target="running"))))
            self.assertEqual(w.page, "image_done")
            self.assertIn(STARTER_OFFER["launcher"], w.root.get_children()[0].get_text())
            offer.return_value = dict(STARTER_OFFER, pending=True)
            choices()[switch].clicked()
            args, done = w._run_arguments.call_args.args
            self.assertEqual(args[-3:], ("--migrate-to-starter", STARTER_OFFER["old"], "--migrate-steam"))
            done(Mock(returncode=0, stdout=json.dumps(dict(STARTER_RESULT, image_status="current",
                                                          steam_migrated=True, steam_target="", backup=""))))
            self.assertNotIn(switch, choices())
            self.assertIn(STARTER_RESULT["backup"], w.root.get_children()[0].get_text())
            self.assertEqual(w.window.get_focus().get_label(), w._t("Start Embercade"))
            w._back()
            self.assertIn(switch, choices())
            self.assertFalse(preference_path().exists())

    def test_controller_choice_and_unsubmitted_navigation(self):
        w = self.wizard
        w._go("desktop")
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
