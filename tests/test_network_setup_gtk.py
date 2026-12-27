"""Private GTK test screen, simulated controller, no network or credentials."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import Mock, patch

from embercade import network_setup as net
from embercade.first_run_ui import Wizard, _gtk
from embercade.network_setup_ui import NetworkPage


@unittest.skipUnless(os.environ.get("EMBERCADE_TEST_GTK") == "1", "opt-in GTK test display required")
class NetworkPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.GLib, cls.Gtk = _gtk()
        from gi.repository import Gio
        cls.Gio = Gio

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.games = self.home / "My Games"
        self.games.mkdir()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "GTK_USE_PORTAL": "0",
                                                 "GSETTINGS_BACKEND": "memory", "LANG": "de_DE.UTF-8"}))
        self.mounts = self.enterContext(patch.object(net, "connected_folders", return_value=(self.games,)))
        self.scan = self.enterContext(patch.object(net, "discover", return_value=((), ("box.local",))))
        self.kde = self.enterContext(patch.object(net, "kde_result"))
        self.pad = Mock(previous=set(), generation=1, controller=1)
        self.pad.poll.return_value = set()
        self.enterContext(patch("embercade.first_run_ui.Gamepad", return_value=self.pad))
        self.enterContext(patch("embercade.first_run_ui.controller_compat.status", return_value={}))
        self.enterContext(patch.object(Wizard, "_run_arguments"))
        self.ui = ui = Wizard(self.home / "config.toml", self.GLib, self.Gtk)
        self.addCleanup(ui.window.destroy)
        self.GLib.source_remove(ui.pad_source)
        ui.pad_source = self.GLib.timeout_add(60000, lambda: True)
        ui.language = "de"
        self.selected, self.left, self.later = Mock(), Mock(), Mock()
        ui.network_page = self.page = NetworkPage(ui, self.selected, self.left, self.later)
        self.addCleanup(self.page.cancel)
        self.vfs = self.enterContext(patch.object(self.Gio.Vfs, "get_default")).return_value
        self.vfs.get_supported_uri_schemes.return_value = ("file",)

    def drain(self, done=lambda: True):
        limit = time.monotonic() + 3
        while True:
            while self.Gtk.events_pending():
                self.Gtk.main_iteration_do(False)
            if done():
                return
            if time.monotonic() > limit:
                self.fail("GUI did not settle")
            time.sleep(.01)

    def press(self, button):
        self.pad.poll.return_value = {button}
        self.ui._poll_gamepad()
        self.pad.poll.return_value = set()
        self.ui._poll_gamepad()
        self.drain()

    def choose(self, label):
        for _ in range(len(self.ui.focusables)):
            focus = self.ui.window.get_focus()
            if isinstance(focus, self.Gtk.Button) and label in focus.get_label():
                self.press("a")
                return
            self.press("down")
        self.fail(f"No control for {label}")

    def open(self):
        self.ui._go("network")
        self.drain(lambda: self.page.cancel_token is None)
        self.assertLessEqual(self.ui.window.get_size()[0], 1280)
        self.assertLessEqual(self.ui.window.get_size()[1], 720)

    def test_existing_folder_first_choose_with_controller_and_confirm(self):
        self.open()
        self.assertIn(self.games.name, self.ui.window.get_focus().get_label())
        self.press("a")
        self.drain(lambda: self.page.view == "folder")
        self.selected.assert_not_called()
        self.choose("Diesen Ordner wählen")
        self.drain(lambda: self.selected.called)
        self.selected.assert_called_once_with(self.games)
        self.kde.assert_not_called()
        self.assertFalse((self.home / "config.toml").exists())

    def test_automatic_host_discovery_only_opens_the_selected_share(self):
        self.kde.side_effect = [(self.games.name,), self.games]
        self.open()
        self.kde.assert_not_called()
        self.choose("box.local")
        self.drain(lambda: self.page.view == "shares")
        self.assertEqual(self.kde.call_args.args[0], "smb://box.local/")
        self.choose(self.games.name)
        self.drain(lambda: self.page.view == "folder")
        self.assertEqual(self.kde.call_args.args[0], "smb://box.local/My%20Games")
        self.press("b")
        self.assertEqual(self.page.view, "shares")
        self.press("b")
        self.assertEqual(self.page.view, "list")
        self.press("b")
        self.left.assert_called_once_with()
        self.selected.assert_not_called()

    def test_offline_retry_invalid_address_then_later(self):
        self.mounts.return_value = ()
        self.scan.return_value = ((), ())
        self.kde.side_effect = OSError("sensitive connection details")
        self.open()
        self.choose("Erneut suchen")
        self.drain(lambda: self.page.cancel_token is None)
        self.assertEqual(self.scan.call_count, 2)
        self.choose("Servernamen eingeben")
        self.page.entry.set_text("user:secret@nas")
        self.choose("Verbinden")
        self.kde.assert_not_called()
        self.assertNotIn("secret", self.page.entry.get_text())
        self.page.entry.set_text("NAS/Games")
        self.choose("Verbinden")
        self.drain(lambda: self.page.cancel_token is None)
        self.assertTrue(self.page.error)
        self.assertNotIn("sensitive", self.page.error)
        self.press("b")
        self.choose("Später")
        self.later.assert_called_once_with()
        self.selected.assert_not_called()

    def test_cancellation_rejects_late_results(self):
        started, release = threading.Event(), threading.Event()

        def slow(token):
            started.set()
            release.wait(5)
            return ((), ("late.local",))

        self.addCleanup(release.set)
        self.scan.side_effect = slow
        self.ui._go("network")
        self.drain(started.is_set)
        token = self.page.cancel_token
        self.press("b")
        self.left.assert_called_once_with()
        self.assertTrue(token.is_cancelled())
        release.set()
        self.page._finish(token, self.page._found, ((), ("late.local",)))
        self.assertIsNone(self.page.hosts)
        self.selected.assert_not_called()

    def test_gio_operation_does_not_store_credentials(self):
        self.open()
        self.vfs.get_supported_uri_schemes.return_value = ("file", "smb")
        with patch.object(self.Gio.File, "new_for_uri") as remote:
            file = remote.return_value
            file.get_uri.return_value = "smb://box.local/Games"
            file.get_path.return_value = str(self.games)
            self.choose("Servernamen eingeben")
            self.page.entry.set_text("box.local/Games")
            self.choose("Verbinden")
            flags, operation, token, mounted = file.mount_enclosing_volume.call_args.args
            self.assertEqual(operation.get_parent(), self.ui.window)
            self.assertEqual(operation.get_password_save(), self.Gio.PasswordSave.NEVER)
            mounted(file, Mock())
            self.drain(lambda: self.page.view == "folder")
        self.choose("Diesen Ordner wählen")
        self.drain(lambda: self.selected.called)
        self.selected.assert_called_once_with(self.games)
        self.kde.assert_not_called()

    def test_graphical_login_dismissed_with_controller_before_opening_a_folder(self):
        self.open()
        self.vfs.get_supported_uri_schemes.return_value = ("smb",)
        with patch.object(self.Gio.File, "new_for_uri") as remote:
            self.choose("box.local")
            file = remote.return_value
            _, operation, token, mounted = file.mount_enclosing_volume.call_args.args
            flags = self.Gio.AskPasswordFlags
            answers = []
            operation.connect("reply", lambda _, reply: answers.append(reply))
            operation.emit("ask-password", "Test login", "", "",
                           flags.NEED_USERNAME | flags.NEED_PASSWORD | flags.SAVING_SUPPORTED)
            self.drain(operation.is_showing)
            self.press("down")
            self.press("b")
            self.drain(lambda: bool(answers))
            self.assertEqual(answers, [self.Gio.MountOperationResult.ABORTED])
            self.assertEqual(operation.get_password_save(), self.Gio.PasswordSave.NEVER)
            self.assertTrue(token.is_cancelled())
            self.assertFalse(self.page.waiting)
            self.selected.assert_not_called()

    def test_from_first_screen_into_collection_search_without_writing(self):
        (self.games / "roms" / "snes").mkdir(parents=True)
        (self.games / "cores").mkdir()
        (self.games / "cores" / "test_libretro.so").touch()
        (self.games / "bios").mkdir()
        self.assertEqual(self.ui.page, "quick")
        self.ui.guide._preview = Mock()
        # A missing staged system catalog must fail the test, not open a
        # modal error dialog on an unattended display.
        self.ui._message = Mock()
        self.choose("(NAS)")
        self.assertEqual(self.ui.page, "network")
        self.drain(lambda: self.ui.network_page.cancel_token is None)
        self.choose(self.games.name)
        self.drain(lambda: self.ui.network_page.view == "folder")
        self.choose("Diesen Ordner wählen")
        self.drain(lambda: self.ui.guide._preview.called or self.ui._message.called)
        self.ui._message.assert_not_called()
        selection = self.ui.guide._preview.call_args.args[0]
        self.assertEqual(selection.library, self.games / "roms")
        self.assertEqual(selection.collection.cores, (self.games / "cores",))
        self.assertEqual(selection.collection.bios, self.games / "bios")
        self.ui._poll_gamepad()  # Release guard after the asynchronous scan.
        self.assertFalse((self.home / "config.toml").exists())
        self.press("b")
        self.press("b")
        self.assertEqual(self.ui.page, "quick")
        self.assertIn("(NAS)", self.ui.window.get_focus().get_label())

    def test_slow_folder_timeout_preserves_choices_and_can_retry(self):
        self.open()
        with patch.object(self.page, "_worker"):
            self.choose(self.games.name)
            token = self.page.cancel_token
            self.GLib.source_remove(self.page.timer)
            self.page._timeout(token, self.page._connected)
        self.assertTrue(token.is_cancelled())
        self.assertTrue(self.page.error)
        self.choose(self.games.name)
        self.drain(lambda: self.page.view == "folder")
        self.assertFalse(self.page.error)
        self.selected.assert_not_called()

    def test_kde_connection_shows_no_account_and_opens_only_on_request(self):
        bridge = self.home / "kio-fuse-ABCD" / "smb"
        folder = bridge / "privateuser@box.local" / "Console Games"
        folder.mkdir(parents=True)
        self.scan.return_value = ((bridge,), ())
        read = self.enterContext(patch.object(net, "kde_shares", wraps=net.kde_shares))
        self.open()
        read.assert_not_called()
        for caption, view in (("KDE", "servers"), ("box.local", "shares"), ("Console Games", "folder")):
            self.choose(caption)
            self.drain(lambda: self.page.view == view)
            for item in self.ui.root.get_children():
                if isinstance(item, (self.Gtk.Label, self.Gtk.Button)):
                    self.assertNotIn("privateuser", item.get_label())
            if view == "servers":
                read.assert_not_called()
        read.assert_called_once()
        self.kde.assert_not_called()
        self.press("a")
        self.drain(lambda: self.selected.called)
        self.selected.assert_called_once_with(folder)
        for expected in ("shares", "servers", "list"):
            self.press("b")
            self.assertEqual(self.page.view, expected)
