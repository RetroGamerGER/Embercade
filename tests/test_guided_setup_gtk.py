"""Drive the quick wizard through real GTK callbacks on the private test display."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

from embercade import core_install, guided_setup, recommended_downloads
from embercade.first_run_ui import Wizard, _gtk
from embercade.guided_setup_ui import _repairs
from tests.test_core_install import system


def status(*_):
    return dict(active_systems=["snes"], requirements=[], cores=[], checks=[], xbox360_default="xenia",
                configured=True, packages=[])


@unittest.skipUnless(os.environ.get("EMBERCADE_TEST_GTK") == "1", "opt-in GTK test display required")
class GuideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.GLib, cls.Gtk = _gtk()

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        project = self.home / "project"
        catalog = project / "resources/emulationstation/es_systems.cfg"
        catalog.parent.mkdir(parents=True)
        catalog.write_text("<systemList>" + system("snes", "snes9x") + "</systemList>")
        env = {key: value for key, value in os.environ.items() if not key.startswith("EMBERCADE_")}
        env.update(HOME=str(self.home), EMBERCADE_PROJECT_ROOT=str(project), XDG_CONFIG_HOME=str(self.home / "config"),
                   XDG_DATA_HOME=str(self.home / "data"), XDG_STATE_HOME=str(self.home / "state"))
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.config = self.home / "config/test.toml"
        self.library = self.home / "USB/Game folder"
        (self.library / "snes").mkdir(parents=True)
        (self.library / "snes/test.zip").touch()
        self.pad = Mock(previous=set(), generation=1, controller=1)
        self.pad.poll.return_value = set()
        self.enterContext(patch("embercade.first_run_ui.Gamepad", return_value=self.pad))
        self.enterContext(patch("embercade.first_run_ui.controller_compat.status", return_value={}))
        self.enterContext(patch("embercade.core_adoption.preview", return_value=()))
        self.assess = self.enterContext(patch.object(guided_setup, "assess", side_effect=status))
        self.packages = self.enterContext(patch("embercade.guided_packages.install", return_value=0))
        self.downloads = self.enterContext(patch.object(recommended_downloads, "preview",
            side_effect=lambda config, *a, **k: recommended_downloads.Plan(
                paths=core_install._profile(config)[0])))

    def open(self, section=None):
        ui = self.ui = Wizard(self.config, self.GLib, self.Gtk, section=section)
        self.addCleanup(ui.window.destroy)
        ui._message = Mock()
        ui._question = Mock(return_value=False)
        ui._choose_directory = Mock(return_value=str(self.library.parent))
        ui._run_arguments = Mock()
        ui._launch = Mock()
        self.GLib.source_remove(ui.pad_source)
        ui.pad_source = self.GLib.timeout_add(60000, lambda: True)
        ui._controller_release_pending = False
        return ui

    def press(self, *buttons):
        ui = self.ui
        for button in buttons:
            self.pad.poll.return_value = {button}
            ui._poll_gamepad()
            self.pad.poll.return_value = set()
            end = time.monotonic() + 4
            while True:
                while self.Gtk.events_pending():
                    self.Gtk.main_iteration_do(False)
                ui._poll_gamepad()
                if not ui.busy and not getattr(ui, "_gamepad_activation_pending", False):
                    break
                if time.monotonic() > end:
                    self.fail("Setup did not settle")
                time.sleep(.005)

    def test_from_one_folder_through_customization_and_back_to_start(self):
        ui = self.open()
        self.assertEqual(ui.page, "quick")
        self.press("a", "a")
        self.assertEqual(ui.page, "review")
        self.assertFalse(self.downloads.call_args.kwargs["online"])
        self.assertEqual(ui.guide.item.roms, self.library)
        self.assertFalse(self.config.exists())
        self.press("down", "a")
        self.assertEqual(ui.page, "customize")
        self.press("down", "a", "up", "a")
        self.assertFalse(ui.guide.item.selection.downloads)
        self.assertEqual(ui.page, "review")
        self.press("down", "down", "a", "down", "b")
        self.assertEqual(ui._focused_control().get_label(), ui._t("Details"))
        self.assertLessEqual(ui.window.get_preferred_height()[0], 720)
        self.assertLessEqual(ui.window.get_preferred_width()[0], 1280)
        self.press("up", "up", "a")
        ui._launch.assert_called_once()
        ui._message.assert_not_called()
        self.assertTrue(ui.state.configured)
        self.packages.assert_not_called()
        self.assertEqual(len(ui.history), 0)

    def test_approval_is_required_before_any_system_change(self):
        self.assess.side_effect = lambda *_: dict(status(), packages=["retroarch"])
        ui = self.open()
        self.press("a", "a", "a")
        self.assertEqual(ui.page, "review")
        self.assertIn("retroarch", ui._question.call_args.args[1])
        self.assertFalse(self.config.exists())
        self.packages.assert_not_called()
        ui._question.return_value = True
        self.press("a")
        self.packages.assert_called_once_with(("retroarch",))

    def saved(self):
        self.config.parent.mkdir()
        self.config.write_text(f'[paths]\nroms="{self.library}"\nbios="{self.home / "bios"}"\n')

    def test_direct_check_and_controller_return_to_their_own_shortcut(self):
        self.saved()
        (self.home / "bios").mkdir()
        ui = self.open()
        stamp = self.config.stat().st_mtime_ns
        self.assertEqual(ui.page, "welcome")
        self.press("a")
        self.assertEqual(ui.page, "review")
        self.assess.assert_called_once()
        self.press("b")
        self.assertEqual(ui.page, "welcome")
        self.assertEqual(ui._focused_control().get_label(), ui._t("Check existing setup"))
        self.press("down", "down", "down", "a")
        self.assertEqual(ui.page, "controller")
        self.press("b")
        self.assertEqual(ui.page, "welcome")
        self.assertEqual(ui._focused_control().get_label(), ui._t("Controller & Hotkeys"))
        self.assertEqual(self.config.stat().st_mtime_ns, stamp)

    def test_custom_bios_from_an_existing_check_is_saved_only_on_confirmation(self):
        self.saved()
        (self.home / "bios").mkdir()
        new = self.home / "New BIOS"
        new.mkdir()
        ui = self.open()
        self.press("a", "down", "a")
        ui._choose_directory.return_value = str(new)
        self.press("down", "down", "down")
        self.assertEqual(ui._focused_control().get_label(), ui._t("BIOS folder"))
        self.press("a")
        self.assertEqual(ui.page, "review")
        self.assertEqual(ui._focused_control().get_label(), ui._t("Set up and start"))
        self.assertNotIn(str(new), self.config.read_text())
        self.press("a")
        self.assertEqual(ui.state.bios, str(new))
        ui._launch.assert_called_once()

    def test_retry_after_reconnect_preserves_settings(self):
        self.saved()
        ui = self.open("folders")
        stamp = self.config.stat().st_mtime_ns
        self.assertEqual(ui._focused_control().get_label(), ui._t("Try again"))
        self.press("a")
        ui._message.assert_called_once()
        self.assertFalse(ui.closed)
        (self.home / "bios").mkdir()
        self.press("a")
        self.assertTrue(ui.closed and ui.section_saved)
        self.assertEqual(self.config.stat().st_mtime_ns, stamp)

    def test_missing_files_only_offer_relevant_repairs(self):
        self.assertFalse(_repairs(status()))
        report = dict(status(), checks=[dict(available=False, required=True, label="PlayStation: BIOS"),
                                       dict(available=False, required=False, label="Optional")])
        self.assertEqual(_repairs(report), {"bios": ["PlayStation: BIOS"]})
        report.update(active_systems=["ps3", "xbox360"], rpcs3=False, xenia="MISSING", checks=[])
        self.assertEqual(set(_repairs(report)), {"ps3", "emulator-downloads"})
