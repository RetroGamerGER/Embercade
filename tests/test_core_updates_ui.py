"""Drive the core manager's real actions without GTK, a network or installed cores."""
from dataclasses import replace
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from embercade import core_updates as cores, core_updates_ui as ui
from embercade.paths import EmbercadePaths


MAME = cores.CoreRow("mame2003_plus", ("MAME", "Neo-Geo"), "aa000000", size=1024**2)
FBNEO = cores.CoreRow("fbneo", ("MAME",), "bb000000", backup=True)
SNES = cores.CoreRow("snes9x", ("Super Nintendo",), "cc000000", size=1024**2)
CHANGED = replace(MAME, remote_crc="dd000000", date="2026-03-05")


class CoreWindowTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.paths = EmbercadePaths.from_environment({"HOME": str(self.home)})
        (self.paths.data / "cores").mkdir(parents=True)
        self.config = self.home / "other.toml"
        self.scan = self.enterContext(patch.object(cores, "scan", return_value=[SNES, FBNEO, MAME]))
        self.update = self.enterContext(patch.object(cores, "update"))
        self.restore = self.enterContext(patch.object(cores, "restore"))
        self.enterContext(patch.object(ui, "branding_icon", return_value=None))
        self.pad = self.enterContext(patch.object(ui, "Gamepad")).return_value
        self.pad.generation = 1
        self.pad.previous = set()
        self.pad.poll.return_value = set()
        # The worker posts results to the main loop. Dispatch them explicitly,
        # without sleeping or calling UI code from the worker thread.
        self.pending = Queue()
        self.glib, self.gtk = Mock(), Mock()
        self.glib.idle_add.side_effect = lambda *args: self.pending.put(args)
        self.focus = None
        self.gtk.Window.return_value.get_focus.side_effect = lambda: self.focus
        self.gtk.Button.side_effect = self.button
        self.gtk.Box.return_value.get_children.return_value = []

    def button(self, label):
        button = Mock(label=label)
        button.grab_focus.side_effect = lambda: setattr(self, "focus", button)
        button.connect.side_effect = lambda signal, handler: setattr(button, signal, lambda: handler(button))
        return button

    def finish(self):
        callback, *args = self.pending.get(timeout=3)
        callback(*args)

    def open(self, language="de"):
        self.w = ui.CoreUpdatesWindow(self.paths, language, self.glib, self.gtk, self.config)
        self.finish()

    def labels(self):
        return [button.label for button in self.w.buttons]

    def press(self, *buttons):
        for key in buttons:
            # Release before a new press, including across page transitions.
            self.pad.poll.return_value = self.pad.previous = set()
            self.w._poll()
            self.pad.poll.return_value = self.pad.previous = {key}
            self.w._poll()

    def test_open_only_reads_local_inventory_and_preserves_profile(self):
        self.open()
        self.assertEqual(self.scan.call_count, 1)
        self.assertFalse(self.scan.call_args.kwargs["online"])
        self.assertEqual(self.scan.call_args.kwargs["config_path"], self.config)
        self.assertEqual(self.focus.label, "Nach Updates suchen")
        self.w.buttons[-2].clicked()
        self.assertEqual([x.split("   ·")[0] for x in self.labels()],
                         ["MAME 2003-Plus", "FinalBurn Neo", "Snes9x", "Zurück"])
        self.focus.clicked()
        self.w.back()
        self.assertEqual(self.scan.call_count, 1)
        self.update.assert_not_called()
        self.restore.assert_not_called()

    def test_compare_filters_unchanged_cores_and_requires_explicit_approval(self):
        self.open("en")
        self.scan.return_value = [replace(SNES, remote_crc=SNES.crc), CHANGED, FBNEO]
        self.focus.clicked()
        self.finish()
        self.assertTrue(self.scan.call_args.kwargs["online"])
        self.assertEqual(len(self.labels()), 2)
        self.assertIn("MAME, Neo-Geo", self.focus.label)
        self.focus.clicked()
        self.assertEqual(self.focus.label, "Cancel")
        self.focus.clicked()
        self.update.assert_not_called()
        self.focus.clicked()
        self.assertEqual(self.labels(), ["Cancel", "Download and install", "Keep this version"])
        self.scan.return_value = [replace(MAME, backup=True)]
        self.w.buttons[1].clicked()
        self.finish()
        self.finish()
        self.assertEqual(self.update.call_args.args, (self.paths, CHANGED))
        self.assertEqual(self.update.call_args.kwargs["config_path"], self.config)
        self.assertFalse(self.scan.call_args.kwargs["online"])
        self.assertTrue(any("Restore" in text for text in self.labels()))

    def test_batch_controller_cancel_first_partial_result_and_retry(self):
        self.open()
        other = replace(SNES, remote_crc="ab123456", date=CHANGED.date)
        self.scan.return_value = [other, CHANGED, replace(FBNEO, remote_crc="12345678", pinned=True)]
        with patch.object(cores, "update_all", return_value=cores.BatchResult(
                (CHANGED.id,), ((other.id, "incompatible"),))) as batch:
            self.focus.clicked()
            self.finish()
            self.assertEqual(self.focus.label, "Alle aktualisieren  ·  2")
            self.focus.clicked()
            self.assertEqual(self.focus.label, "Abbrechen")
            self.focus.clicked()
            batch.assert_not_called()
            self.focus.clicked()
            self.w.buttons[1].clicked()
            self.finish()
            self.assertEqual(batch.call_args.args[1], (CHANGED, other))
            self.assertEqual(self.labels(), ["Zurück", "Offene Updates erneut prüfen"])
            self.scan.return_value = [other, replace(FBNEO, remote_crc="ab123456"), MAME]
            self.w.buttons[1].clicked()
            self.finish()
            self.assertTrue(self.focus.label.startswith("Snes9x"))
            self.assertEqual(len(self.labels()), 2)
            self.assertTrue(self.scan.call_args.kwargs["online"])
            batch.assert_called_once()

    def test_hold_and_release_keep_focus_when_batch_action_disappears(self):
        self.open("en")
        self.scan.return_value = [CHANGED, replace(SNES, remote_crc="12345678", date=CHANGED.date)]
        self.focus.clicked()
        self.finish()
        with patch.object(cores, "set_pinned") as hold:
            self.w.buttons[2].clicked()
            self.w.buttons[-1].clicked()
            self.finish()
            self.assertTrue(self.focus.label.startswith("MAME"))
            self.assertNotIn("Snes9x", " ".join(self.labels()))
            self.assertTrue(hold.call_args.args[2])
            self.w.back()
            self.w.buttons[-2].clicked()
            self.assertTrue(self.labels()[1].startswith("Snes9x  ·  Held"))
            self.w.buttons[1].clicked()
            self.assertEqual(self.labels(), ["Back", "Allow updates"])
            self.w.buttons[-1].clicked()
            self.finish()
            self.assertFalse(hold.call_args.args[2])
            self.assertTrue(self.focus.label.startswith("Snes9x"))
            self.w.back()
            self.w.buttons[1].clicked()
            self.assertTrue(self.labels()[0].startswith("Update all"))
        self.update.assert_not_called()

    def test_relaunch_offers_local_reminders_only_and_rechecks_before_confirmation(self):
        self.scan.return_value = [replace(MAME, pending=True), replace(SNES, pending=True), FBNEO]
        self.open()
        self.assertFalse(self.scan.call_args.kwargs["online"])
        self.assertEqual(self.labels()[1], "Offene Updates erneut prüfen  ·  2")
        other = replace(SNES, remote_crc="ab123456", date=CHANGED.date)
        self.scan.return_value = [CHANGED, other, replace(FBNEO, remote_crc="ab123456")]
        with patch.object(cores, "update_all") as batch:
            self.w.buttons[1].clicked()
            self.finish()
            self.assertTrue(self.scan.call_args.kwargs["online"])
            self.assertTrue(self.scan.call_args.kwargs["reconcile"])
            self.assertEqual(self.focus.label, "Alle aktualisieren  ·  2")
            self.assertNotIn("FinalBurn", " ".join(self.labels()))
            self.focus.clicked()
            self.assertEqual(self.focus.label, "Abbrechen")
            self.focus.clicked()
            batch.assert_not_called()

    def test_retry_ignores_holds_rollback_downgrades_and_changed_local_files(self):
        self.open("en")
        for variant in (replace(CHANGED, pinned=True), replace(CHANGED, skipped=True),
                        replace(CHANGED, installed_date="2027-01-01"), replace(CHANGED, sha256="f" * 64)):
            self.w._result([CHANGED], cores.BatchResult(stopped="cancelled"))
            self.scan.return_value = [variant, replace(SNES, remote_crc="01234567")]
            self.w.buttons[1].clicked()
            self.finish()
            self.assertEqual(self.focus.label, "Check for updates")
            self.assertFalse(self.w.pending)
            self.update.assert_not_called()

    def test_free_space_summary_and_no_confirmation_on_low_space(self):
        self.open("en")
        rows = (CHANGED, replace(SNES, remote_crc="01234567"))
        with patch.object(cores, "available_space", return_value=1024**2) as free:
            self.w._confirm_all(rows)
            self.assertEqual(self.labels(), ["Back"])
            texts = [c.kwargs.get("label", "") for c in self.gtk.Label.call_args_list]
            self.assertTrue(any("MiB needed" in t and "1 MiB available" in t for t in texts))
            free.return_value = cores.estimated_space(rows)
            self.w._confirm_all(rows)
            self.assertEqual(self.labels(), ["Cancel", "Download and install"])
            self.assertEqual(self.focus.label, "Cancel")
            free.side_effect = OSError()
            self.w._confirm_all(rows)
            self.assertEqual(self.labels(), ["Back"])

    def test_backup_restore_offline_and_cancel_is_default(self):
        self.open()
        self.w.buttons[1].clicked()
        self.assertIn("FinalBurn Neo", self.focus.label)
        self.focus.clicked()
        self.assertEqual(self.focus.label, "Abbrechen")
        self.focus.clicked()
        self.restore.assert_not_called()
        self.focus.clicked()
        self.w.buttons[1].clicked()
        self.finish()
        self.finish()
        self.assertEqual(self.restore.call_args.args, (self.paths, FBNEO))
        self.assertEqual(self.restore.call_args.kwargs["config_path"], self.config)
        self.assertFalse(any(call.kwargs["online"] for call in self.scan.call_args_list))
        self.update.assert_not_called()

    def test_individual_check_stays_with_selected_core_even_if_others_differ(self):
        self.open("en")
        self.w.buttons[-2].clicked()
        self.w.buttons[2].clicked()
        self.scan.return_value = [CHANGED, replace(SNES, remote_crc=SNES.crc)]
        self.focus.clicked()
        self.finish()
        self.assertEqual(self.labels(), ["Back", "Keep this version"])
        self.w.back()
        self.assertIn("Snes9x", self.focus.label)
        self.update.assert_not_called()

    def test_no_eligible_cores_cannot_request_an_online_scan(self):
        self.scan.return_value = []
        self.open("en")
        self.assertEqual(self.labels(), ["Reload installed cores", "Back"])
        self.focus.clicked()
        self.finish()
        self.assertFalse(self.scan.call_args.kwargs["online"])

    def test_failed_check_keeps_offline_restore(self):
        self.open()
        self.scan.side_effect = cores.CoreUpdateError("network")
        self.focus.clicked()
        self.finish()
        self.assertIn("wiederherstellen", self.labels()[1])
        self.assertIsNone(self.w.cancel)
        self.update.assert_not_called()

    def test_failed_recheck_does_not_offer_stale_build(self):
        self.open("en")
        self.scan.return_value = [CHANGED]
        self.focus.clicked()
        self.finish()
        self.w.back()
        self.scan.side_effect = cores.CoreUpdateError("network")
        self.w.buttons[0].clicked()
        self.finish()
        self.assertFalse(any("Available updates" in text for text in self.labels()))
        self.w.buttons[-2].clicked()
        self.focus.clicked()
        self.assertEqual(self.labels(), ["Check for updates", "Back", "Keep this version"])

    def test_changed_during_install_requires_new_check(self):
        self.open("en")
        self.scan.return_value = [CHANGED]
        self.focus.clicked()
        self.finish()
        self.focus.clicked()
        self.scan.return_value = [MAME]
        self.update.side_effect = cores.CoreUpdateError("changed")
        self.w.buttons[1].clicked()
        self.finish()
        self.finish()
        self.update.assert_called_once()
        self.assertFalse(self.scan.call_args.kwargs["online"])
        self.assertEqual(self.focus.label, "Check for updates")
        self.assertFalse(self.w.checked)

    def test_window_close_waits_for_cancellation(self):
        self.open()
        self.scan.side_effect = cores.CoreUpdateError("cancelled")
        self.focus.clicked()
        self.w._close()
        self.assertTrue(self.w.cancel.is_set())
        self.gtk.main_quit.assert_not_called()
        self.finish()
        self.gtk.main_quit.assert_called_once()
        self.assertTrue(self.scan.call_args.kwargs["cancel"]())

    def test_available_only_keeps_older_skipped_and_held_under_installed(self):
        self.open("en")
        self.scan.return_value = [replace(CHANGED, installed_date="2026-03-04"),
                                  replace(SNES, remote_crc="ab123456", skipped=True),
                                  replace(FBNEO, remote_crc="aa123456", installed_date="2027-01-01",
                                          date="2026-02-01"),
                                  replace(CHANGED, id="held", pinned=True)]
        self.focus.clicked()
        self.finish()
        self.assertEqual(len(self.labels()), 2)
        self.assertIn("2026-03-04 → 2026-03-05", self.focus.label)
        self.w.back()
        self.assertEqual(self.focus.label, "Available updates  ·  1")
        self.w.buttons[-2].clicked()
        self.assertEqual(len(self.labels()), 5)
        for mark in ("Older", "Skipped", "Held"):
            self.assertIn(mark, " ".join(self.labels()))
        self.w.buttons[1].clicked()
        self.assertIn("Download and install", self.labels())
        self.assertEqual(self.focus.label, "Cancel")

    def test_startup_is_opt_in_and_toggle_keeps_focus_without_network(self):
        # Keep this independent of the installed RetroArch cores and of the
        # staged ES catalog. Import discovery has its own integration tests.
        with (patch.dict(ui.os.environ, {"HOME": str(self.home)}, clear=True),
              patch.object(ui.core_adoption, "preview", return_value=())):
            self.open()
            self.press("down", "down")
            self.assertEqual(self.focus.label, "Beim Start prüfen  ·  Aus")
            self.press("a")
            self.assertEqual(self.focus.label, "Beim Start prüfen  ·  Ein")
            self.assertTrue(cores.check_on_startup(self.paths))
            self.open("en")
            self.press("down", "down")
            self.assertEqual(self.focus.label, "Check at startup  ·  On")
            self.press("a")
            self.assertEqual(self.focus.label, "Check at startup  ·  Off")
            self.assertFalse(cores.check_on_startup(self.paths))
            self.assertFalse(any(c.kwargs["online"] for c in self.scan.call_args_list))

    def test_rollback_dates_and_focus_on_repeat_visit(self):
        self.scan.return_value = [replace(MAME, backup=True), replace(
            FBNEO, installed_date="2026-03-07", previous_date="2026-03-02")]
        self.open("en")
        self.w.buttons[1].clicked()
        self.w.buttons[1].clicked()
        text = " ".join(c.kwargs.get("label", "") for c in self.gtk.Label.call_args_list)
        self.assertIn("2026-03-07", text)
        self.assertIn("2026-03-02", text)
        self.assertEqual(self.focus.label, "Cancel")
        self.w.back()
        self.w.back()
        self.assertIn("Restore previous", self.focus.label)
        self.focus.clicked()
        self.assertIn("FinalBurn", self.focus.label)
        self.restore.assert_not_called()

    def test_held_confirm_and_controller_reconnect_do_not_install(self):
        self.open()
        self.w.checked = True
        self.w._details(CHANGED, "changes", 0)
        self.w._move(1)
        self.pad.poll.return_value = self.pad.previous = {"a"}
        self.w._poll()
        self.assertIsNone(self.w.cancel)
        self.pad.poll.return_value = self.pad.previous = set()
        self.w._poll()

        def reconnect():
            self.pad.generation += 1
            self.pad.previous = {"a"}
            return self.pad.previous

        self.pad.poll.side_effect = reconnect
        self.w._poll()
        self.assertIsNone(self.w.cancel)
        self.update.assert_not_called()

    def test_module_entry_uses_selected_config_and_language(self):
        self.config.write_text('[paths]\nroms="/example/roms"\n')
        with (patch.dict(ui.os.environ, {"HOME": str(self.home)}, clear=True),
              patch.object(ui, "run_core_updates", return_value=0) as run):
            self.assertEqual(ui.main(["--config", str(self.config), "--language", "de"]), 0)
        paths, language, config = run.call_args.args
        self.assertEqual((paths.roms, language, config), (Path("/example/roms"), "de", self.config))
