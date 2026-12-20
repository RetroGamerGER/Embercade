"""Offline update lifecycle tests. No network, host profiles or games."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from embercade import emulator_updates as updates
from embercade import emulator_release as github
from embercade import emulator_install as files
from embercade import imports
from embercade.paths import EmbercadePaths
from embercade.runtime import load_config
from embercade.wizard_sections import save_fields, SectionError
from tests.test_emulator_install import metadata as desktop_metadata
from tests.test_emulator_release import CANARY, EDGE, PS, IMAGE, PS_FILE, archive, metadata


def digest(b):
    return hashlib.sha256(b).hexdigest()


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.env = {"HOME": str(self.home)}
        self.paths = EmbercadePaths.from_environment(self.env)
        self.cfg = self.home / "embercade.toml"
        self.cfg.write_text('[controller]\nexit_hotkey="guide-start"\n')
        self.enterContext(patch.object(imports, "_provider_metadata", side_effect=desktop_metadata))
        self.enterContext(patch.object(files, "_check_payload"))
        self.latest = self.enterContext(patch.object(github, "latest", side_effect=self.lookup))
        self.verify = self.enterContext(patch.object(github, "verify_current"))
        self.download = self.enterContext(patch.object(github, "download", side_effect=self.transfer))
        self.images, self.releases, self.targets, self.initial = {}, {}, {}, {}
        known = {CANARY: {}}
        for page, key in (("xenia", EDGE), ("shadps4", PS)):
            before = self.initial[key] = IMAGE + key.encode()
            source = self.home / (page + ".AppImage")
            source.write_bytes(before)
            self.edit(page, source)
            self.targets[key] = Path(load_config(self.cfg)["emulators"][key]["executable"])
            after = self.images[key] = before + b"-update"
            asset = after if key == EDGE else archive((PS_FILE, after))
            if key == PS:
                self.ps_archive = asset
            self.releases[key] = github._parse(key, metadata(key, asset))
            known[key] = {digest(before): ("77f2cca" if key == EDGE else "v.0.19.0", 1)}
        self.enterContext(patch.object(updates, "BASELINES", known))
        self.before = self.cfg.read_bytes()
        self.start()

    def edit(self, page, source, confirm=False):
        save_fields(self.cfg, self.cfg.read_text(), page, {page: str(source)}, self.env,
                    replace_managed=confirm)

    def start(self):
        self.lifecycle = updates.LibraryExit(closed=True)
        self.session = updates.EmulatorUpdates(self.paths, load_config(self.cfg), self.cfg, self.lifecycle)
        self.edge, self.ps = self.session.items["edge"], self.session.items["ps"]

    def lookup(self, key, etag):
        return self.releases[key], '"etag"'

    def transfer(self, release, folder, progress, interrupted):
        self.assertFalse(interrupted())
        image = self.images[release.key]
        if release.key == PS:
            (folder / (release.digest + ".zip")).write_bytes(self.ps_archive)
        path = folder / (release.digest + ".AppImage")
        path.write_bytes(image)
        progress(100)
        return path

    def wait(self):
        for _ in range(500):
            self.session.tick(True)
            if not any(item.worker or item.resume for item in self.session.items.values()):
                return
            time.sleep(.005)
        self.fail("Worker did not finish")

    def cmd(self, op, name="edge"):
        self.session.command("emu-" + op, name)

    def ready(self):
        self.wait()
        self.cmd("fetch")
        self.wait()
        self.assertEqual(self.edge.state, "ready")

    def test_notify_by_default_once_per_day_and_etag_after_relaunch(self):
        self.session.tick(False)
        self.latest.assert_not_called()
        self.wait()
        self.assertEqual(self.latest.call_count, 2)
        self.assertEqual(self.edge.mode, "notify")
        self.assertEqual(self.session.status(False)["edge_notify"], 1)
        self.assertEqual(self.session.status(True)["edge_notify"], 0)
        self.cmd("ack")
        self.start()
        self.wait()
        self.assertEqual(self.session.status(False)["edge_notify"], 0)
        self.assertEqual(self.latest.call_count, 2)
        self.latest.side_effect = lambda key, etag: (None, etag)
        self.cmd("check")
        self.wait()
        self.latest.assert_called_with(EDGE, '"etag"')
        self.assertEqual(self.edge.release, self.releases[EDGE])
        self.download.assert_not_called()

    def test_batch_selection_and_independent_preferences(self):
        self.cmd("mode", "ps-manual")
        self.start()
        self.wait()
        self.latest.assert_called_once_with(EDGE, "")
        self.cmd("check", "all")
        self.wait()
        self.cmd("fetch", "all")
        self.wait()
        self.assertEqual([self.edge.state, self.ps.state], ["ready", "ready"])
        self.assertEqual(self.ps.mode, "manual")
        self.assertFalse(self.ps.scheduled)

    def test_canary_uses_publication_date_and_independent_backup(self):
        source = self.home / "canary.AppImage"
        original = IMAGE + b"xenia-canary"
        source.write_bytes(original)
        self.edit("canary", source)
        active = Path(load_config(self.cfg)["emulators"][CANARY]["executable"])
        self.images[CANARY] = original + b"-update"
        release = self.releases[CANARY] = github._parse(CANARY, metadata(CANARY, self.images[CANARY]))
        updates.BASELINES[CANARY][digest(original)] = ("c9e339c", release.published - 1)
        self.assertFalse(updates._newer(CANARY, "0000000", release.published, release))
        self.start()
        self.cmd("mode", "canary-automatic")
        self.wait()
        self.assertEqual(self.session.status(False)["canary_planned"], "exit")
        self.assertEqual(self.download.call_count, 1)
        self.assertEqual(active.read_bytes(), original)
        self.session.finish(True, False)
        self.start()
        self.assertEqual(updates.installed_version(self.paths, CANARY, active), release.tag)
        self.assertEqual(self.session.status(False)["canary_state"], "current")
        self.assertEqual(active.read_bytes(), self.images[CANARY])
        self.cmd("restore", "canary")
        self.session.finish(False, False)
        self.start()
        self.assertEqual(self.session.status(False)["canary_state"], "skipped")
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(active.read_bytes(), original)
        self.assertEqual(self.targets[EDGE].read_bytes(), self.initial[EDGE])
        self.assertFalse(self.edge.backup)

    def test_manual_review_for_unknown_installations_and_possible_downgrades(self):
        updates.BASELINES[EDGE].clear()
        self.cmd("mode", "edge-automatic")
        self.cmd("mode", "ps-manual")
        self.wait()
        self.assertTrue(self.edge.confirm)
        with self.assertRaises(ValueError):
            self.cmd("fetch", "all")
        self.cmd("fetch")
        self.wait()
        self.assertFalse(self.edge.scheduled)
        self.assertTrue(self.edge.staged)
        self.assertFalse(updates._newer(PS, "v.0.22.0", 1, self.releases[PS]))
        self.assertFalse(updates._newer(EDGE, "20261219.10", 1, self.releases[EDGE]))
        self.assertFalse(updates._newer(EDGE, "20261219.8", 1, self.releases[EDGE]))

    def test_reuploaded_asset_needs_manual_review_even_after_relaunch(self):
        self.wait()
        original = self.releases[EDGE]
        self.releases[EDGE] = replace(original, asset_id=original.asset_id + 1)
        self.cmd("check")
        self.wait()
        self.cmd("mode", "edge-automatic")
        self.start()
        self.wait()
        self.assertTrue(self.edge.confirm)
        self.download.assert_not_called()
        self.cmd("fetch")
        self.wait()
        self.assertTrue(self.edge.staged)
        self.assertFalse(self.edge.scheduled)
        self.session.finish(True, False)
        self.assertEqual(self.targets[EDGE].read_bytes(), self.initial[EDGE])

    def test_exit_installs_only_automatic_and_restore_suppresses_reinstall(self):
        self.cmd("mode", "edge-automatic")
        self.cmd("mode", "ps-download")
        self.wait()
        self.assertTrue(self.edge.scheduled)
        self.assertFalse(self.ps.scheduled)
        self.session.finish(True, False)
        self.assertEqual(self.targets[EDGE].read_bytes(), self.images[EDGE])
        self.assertEqual(self.targets[PS].read_bytes(), self.initial[PS])
        self.start()
        self.assertEqual(self.edge.state, "current")
        self.assertEqual(self.session.status(False)["edge_previous"], "77f2cca")
        self.cmd("restore")
        self.session.finish(False, False)
        self.assertTrue(self.lifecycle.reopen)
        self.start()
        self.wait()
        self.assertEqual(self.targets[EDGE].read_bytes(), self.initial[EDGE])
        self.assertEqual(self.edge.state, "skipped")
        self.assertEqual(self.cfg.read_bytes(), self.before)
        self.assertEqual(self.download.call_count, 2)

    def test_failed_data_backup_keeps_old_program_for_both_install_routes(self):
        self.ready()
        with patch.object(files.backups, "before_update", side_effect=files.backups.BackupError("no space")):
            self.cmd("restart")
            self.session.finish(False, False)
            self.assertEqual(self.edge.error, "backup")
            source = self.home / "replacement.AppImage"
            source.write_bytes(self.images[EDGE])
            with self.assertRaisesRegex(SectionError, "Backup failed"):
                self.edit("xenia", source, True)
        self.assertEqual(self.targets[EDGE].read_bytes(), self.initial[EDGE])
        self.assertEqual(self.cfg.read_bytes(), self.before)

    def test_schedule_can_be_revoked_and_no_activation_when_playing_or_crashed(self):
        self.ready()
        self.cmd("exit")
        self.lifecycle.closed = False
        self.session.finish(True, False)
        self.start()
        self.assertTrue(self.edge.scheduled)
        self.session.finish(True, True)
        self.session.finish(False, False)
        self.cmd("later")
        self.start()
        self.assertFalse(self.edge.scheduled)
        self.assertEqual(self.edge.state, "ready")
        self.session.finish(True, False)
        self.assertEqual(self.targets[EDGE].read_bytes(), self.initial[EDGE])

    def test_changing_mode_cancels_the_existing_plan(self):
        self.ready()
        self.cmd("mode", "edge-automatic")
        self.assertTrue(self.edge.scheduled)
        self.cmd("mode", "edge-manual")
        self.start()
        self.assertFalse(self.edge.scheduled)
        self.assertEqual(self.edge.mode, "manual")

    def test_rejected_plan_must_not_run_on_later_exit(self):
        self.ready()
        with patch.object(self.edge, "save", side_effect=OSError):
            with self.assertRaises(OSError):
                self.cmd("exit")
        self.session.finish(True, False)
        self.assertEqual(self.targets[EDGE].read_bytes(), self.initial[EDGE])

    def test_corrupt_candidate_or_changed_asset_no_install_can_check_again(self):
        self.ready()
        self.edge.candidate.write_bytes(b"modified")
        self.cmd("restart")
        self.session.finish(False, False)
        self.assertTrue(self.lifecycle.reopen)
        self.assertEqual(self.edge.notice, "failed")
        self.assertEqual(self.targets[EDGE].read_bytes(), self.initial[EDGE])
        self.start()
        self.assertFalse(self.edge.staged)
        self.cmd("check")
        self.ready()
        self.assertTrue(self.edge.confirm)
        self.verify.side_effect = ValueError()
        self.cmd("restart")
        self.session.finish(False, False)
        self.assertEqual(self.targets[EDGE].read_bytes(), self.initial[EDGE])
        self.assertFalse(self.edge.staged)

    def test_offline_activation_keeps_verified_candidate_for_manual_retry(self):
        self.ready()
        self.verify.side_effect = github.NetworkError()
        self.cmd("restart")
        self.session.finish(False, False)
        self.start()
        self.assertEqual(self.edge.state, "ready")
        self.assertEqual(self.edge.notice, "deferred")
        self.verify.side_effect = None
        self.cmd("restart")
        self.session.finish(False, False)
        self.assertEqual(self.targets[EDGE].read_bytes(), self.images[EDGE])

    def test_configuration_changed_while_pending(self):
        self.ready()
        self.cfg.write_text("")
        self.cmd("restart")
        self.session.finish(False, False)
        self.assertEqual(self.targets[EDGE].read_bytes(), self.initial[EDGE])

    def test_skip_cancel_and_manual_review(self):
        self.ready()
        self.cmd("skip")
        self.cmd("mode", "edge-automatic")
        self.start()
        self.wait()
        self.assertEqual(self.edge.state, "skipped")
        self.cmd("fetch")
        self.wait()
        self.assertFalse(self.edge.scheduled)
        self.cmd("cancel")
        self.assertFalse(self.edge.candidate.exists())
        self.assertFalse(self.edge.staged)

    def test_gameplay_interrupts_and_explicit_pause_survives_restart(self):
        signal = threading.Event()
        def block(release, folder, progress, interrupted):
            signal.set()
            for _ in range(500):
                if interrupted():
                    raise github.Interrupted()
                time.sleep(.005)
            self.fail("Transfer not interrupted")
        self.wait()
        self.download.side_effect = block
        self.cmd("fetch")
        self.assertTrue(signal.wait(2))
        self.session.interrupt()
        self.edge.worker.join(2)
        self.session.tick(False)
        self.assertTrue(self.edge.resume)
        self.download.side_effect = self.transfer
        self.wait()
        self.assertEqual(self.edge.state, "ready")
        self.cmd("cancel")
        self.cmd("fetch")
        self.cmd("pause")
        self.wait()
        self.start()
        self.assertEqual(self.edge.state, "paused")

    def test_managed_local_replacement_needs_confirmation_and_supports_official_zip(self):
        source = self.home / "release.zip"
        source.write_bytes(self.ps_archive)
        with self.assertRaises(SectionError):
            self.edit("shadps4", source)
        self.edit("shadps4", source, True)
        self.assertEqual(self.cfg.read_bytes(), self.before)
        self.assertEqual(self.targets[PS].read_bytes(), self.images[PS])
        self.assertEqual(files.backup_digest(self.paths, PS), digest(self.initial[PS]))
        self.assertEqual(source.read_bytes(), self.ps_archive)
        self.assertFalse(files.backup_digest(self.paths, EDGE))

    def test_external_missing_override_and_malformed_commands(self):
        path = self.home / "external.AppImage"
        path.write_bytes(self.initial[EDGE])
        self.cfg.write_text(f'[executables]\nxenia-edge="{path}"\n')
        self.start()
        self.wait()
        self.latest.assert_not_called()
        self.assertEqual((self.edge.state, self.ps.state), ("external", "missing"))
        for action, name in (("mode", "edge-automatic"), ("fetch", "all"), ("check", "all"),
                             ("restart", "canary"), ("restore", "ps"), ("pause", "edge-foo")):
            with self.assertRaises(ValueError):
                self.cmd(action, name)

    def test_invalid_cached_key_and_wrong_managed_file_disable_automatic_install(self):
        self.ready()
        record = json.loads(self.edge.record.read_text())
        record["release"]["key"] = PS
        self.edge.record.write_text(json.dumps(record))
        self.start()
        self.assertEqual(self.edge.mode, "manual")
        self.assertFalse(self.edge.scheduled)
        self.assertFalse(self.edge.release)

    def test_rate_limit_delays_automatic_and_manual_check(self):
        self.latest.side_effect = github.RateLimited({"Retry-After": "100"})
        self.wait()
        self.start()
        self.wait()
        self.assertEqual(self.latest.call_count, 2)
        with self.assertRaises(ValueError):
            self.cmd("check")

    def test_identical_edge_asset_does_not_download(self):
        self.releases[EDGE] = replace(self.releases[EDGE], digest=digest(self.initial[EDGE]))
        self.cmd("mode", "edge-automatic")
        self.wait()
        self.assertEqual(self.edge.state, "current")
        self.download.assert_not_called()
