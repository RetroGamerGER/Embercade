"""Isolated Libretro Nightly lifecycle. No host profiles, network or actual games."""
from dataclasses import replace
import errno
import fcntl
import hashlib
import io
import os
from pathlib import Path
import stat
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile
import zlib

from embercade import core_release as source, core_updates as updates
from embercade.emulator_settings import profile_session
from embercade.paths import EmbercadePaths
from tests.test_imports import elf


KEY = "mame2003_plus"
NAME = KEY + "_libretro.so"
OLD = elf() + b"-original"
NEW = elf() + b"-nightly"
DATE = "2026-12-20"


def crc(payload):
    return f"{zlib.crc32(payload):08x}"


def archive(name=NAME, data=NEW, extra=False, kind=stat.S_IFREG):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as package:
        info = zipfile.ZipInfo(name)
        info.external_attr = (kind | 0o600) << 16
        package.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
        if extra:
            package.writestr("extra", b"a")
    return stream.getvalue()


def system(name, title, logical):
    return f"""<system><name>{name}</name><fullname>{title}</fullname>
               <emulators><emulator name="libretro"><cores><core>{logical}</core></cores></emulator>
               <emulator name="mame"><cores><core>unrelated</core></cores></emulator>
               </emulators></system>"""


class CoreUpdates(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {
            "HOME": str(self.home),
            "EMBERCADE_PROJECT_ROOT": str(self.home / "project"),
            "EMBERCADE_RETROARCH_SYSTEM_CONFIG": str(self.home / "unused.cfg"),
        }, clear=True))
        self.paths = EmbercadePaths.from_environment()
        self.cores = self.paths.data / "cores"
        self.cores.mkdir(parents=True)
        self.active = self.cores / NAME
        self.active.write_bytes(OLD)
        self.storage = updates._storage(self.paths, KEY)
        self.catalog = self.home / "project/resources/emulationstation/es_systems.cfg"
        self.catalog.parent.mkdir(parents=True)
        self.catalog.write_text(
            "<systemList>" + system("neogeo", "Neo Geo", "mame078plus")
            + system("mame", "MAME", "mame078plus")
            + system("unsupported", "Other", "excluded") + "</systemList>"
        )
        self.body = NEW
        self.transfer = self.enterContext(patch.object(source, "_transfer", side_effect=self.mock_transfer))
        self.inspect = self.enterContext(patch.object(source, "inspect"))

    def mock_transfer(self, name, stream, limit, cancel, progress=None):
        if name == ".index-extended":
            stream.write(f"{DATE} {crc(self.body)} {NAME}.zip\n.zip\n".encode())
        else:
            self.assertEqual(name, NAME + ".zip")
            stream.write(archive(data=self.body))

    def scan(self, online=False, **kwargs):
        row, = updates.scan(self.paths, online=online, **kwargs)
        return row

    def test_trial_uses_verified_backup_once_even_after_failed_game_start(self):
        from embercade.launcher import LaunchError, LaunchPlan, run_launch

        updates.update(self.paths, self.scan(True))
        after = self.scan()
        versions = updates.installed_versions(self.paths, KEY)
        digest = hashlib.sha256(OLD).hexdigest()
        self.assertEqual(versions.previous_sha256, digest)
        self.assertEqual(versions.date, DATE)
        self.assertEqual(updates.split_trial(f"_previous_{digest}_mame078plus"), ("mame078plus", digest))
        self.transfer.reset_mock()
        plan = LaunchPlan(("fixture",), {}, Path("/retroarch"), self.active, Path("/sample.zip"),
                          system="mame", core_name="mame078plus", once_core=True, core_trial=(self.paths, digest))
        trial_files = []

        def verify_trial(trial):
            self.assertEqual(trial.core.read_bytes(), OLD)
            self.assertEqual(trial.core.name, NAME)
            self.assertEqual(trial.environment["EMBERCADE_LIBRETRO_CORE"], str(trial.core))
            self.assertEqual(self.active.read_bytes(), NEW)
            override = Path(trial.environment["EMBERCADE_TRIAL_CONFIG"])
            self.assertIn('savestate_auto_load = "false"', override.read_text())
            self.assertIn('savestate_auto_save = "false"', override.read_text())
            trial_files.extend((trial.core, override))
            raise LaunchError("Simulated launch failure")

        with patch("embercade.launcher._run_launch", side_effect=verify_trial):
            with self.assertRaisesRegex(LaunchError, "Simulated"):
                run_launch(plan)
        self.assertEqual(len(trial_files), 2)
        self.assertFalse(any(path.exists() for path in trial_files))
        self.assertEqual(self.active.read_bytes(), NEW)
        self.assertEqual(self.scan(), after)
        self.transfer.assert_not_called()
        updates.restore(self.paths, after)
        self.assertEqual(self.scan().previous_date, DATE)
        with patch("embercade.launcher._run_launch") as runner, self.assertRaises(LaunchError):
            run_launch(plan)
        runner.assert_not_called()
        self.assertEqual(self.active.read_bytes(), OLD)

    def test_trial_refuses_wrong_digest_link_changed_core_and_damaged_backup(self):
        updates.update(self.paths, self.scan(True))
        digest = hashlib.sha256(OLD).hexdigest()
        with self.assertRaisesRegex(updates.CoreUpdateError, "backup"):
            with updates.trial_copy(self.paths, self.active, "a" * 64):
                self.fail("stale selection was accepted")
        self.active.write_bytes(OLD)
        self.assertFalse(updates.installed_versions(self.paths, KEY).previous_sha256)
        with self.assertRaises(updates.CoreUpdateError):
            with updates.trial_copy(self.paths, self.active, digest):
                self.fail("changed core was accepted")
        self.active.write_bytes(NEW)
        previous, = self.storage.glob("*.bin")
        previous.write_bytes(OLD + b"bad")
        self.assertFalse(updates.installed_versions(self.paths, KEY).previous_sha256)
        with self.assertRaises(updates.CoreUpdateError):
            with updates.trial_copy(self.paths, self.active, digest):
                self.fail("damaged backup was accepted")
        previous.unlink()
        previous.symlink_to(self.active)
        self.assertFalse(updates.installed_versions(self.paths, KEY).previous_sha256)
        with self.assertRaises(OSError) as error:
            with updates.trial_copy(self.paths, self.active, digest):
                self.fail("symlink was accepted")
        self.assertEqual(error.exception.errno, errno.ELOOP)
        self.assertFalse(list(self.storage.glob("trial-*")))
        self.assertEqual(self.active.read_bytes(), NEW)

    def test_only_effective_managed_core_aliases_and_supported_systems(self):
        for other in ("unrelated", "excluded", "unused"):
            (self.cores / f"{other}_libretro.so").write_bytes(OLD)
        row = self.scan()
        self.assertEqual(row.id, KEY)
        self.assertEqual(row.systems, ("MAME", "Neo Geo"))
        self.assertEqual(row.sha256, hashlib.sha256(OLD).hexdigest())
        self.assertEqual((row.crc, row.changed, row.backup), (crc(OLD), False, False))
        self.transfer.assert_not_called()
        self.assertFalse(self.storage.exists())
        self.assertTrue(self.scan(True).changed)
        self.assertEqual(self.transfer.call_count, 1)
        self.assertEqual(self.active.read_bytes(), OLD)
        self.assertFalse(self.storage.exists())

    def test_external_overrides_and_profile_changes_are_respected(self):
        row = self.scan(True)
        foreign = self.home / ".config/retroarch/cores" / NAME
        foreign.parent.mkdir(parents=True)
        foreign.write_bytes(elf() + b"-other")
        custom = self.home / "other-config.toml"
        custom.write_text(f'[libretro.core_overrides]\nmame078plus="{foreign}"\n')
        self.assertEqual(updates.scan(self.paths, config_path=custom), [])
        with self.assertRaisesRegex(updates.CoreUpdateError, "changed"):
            updates.update(self.paths, row, config_path=custom)
        self.paths.config.mkdir(parents=True)
        (self.paths.config / "embercade.toml").write_text(f'[libretro]\ncores="{foreign.parent}"\n')
        self.assertEqual(updates.scan(self.paths), [])
        self.assertEqual(self.active.read_bytes(), OLD)
        self.assertEqual(foreign.read_bytes(), elf() + b"-other")

    def test_rejects_symlink_and_hardlink_and_symlinked_directory(self):
        row = self.scan(True)
        other = self.home / "unmanaged"
        self.active.rename(other)
        self.active.symlink_to(other)
        self.assertEqual(updates.scan(self.paths), [])
        with self.assertRaisesRegex(updates.CoreUpdateError, "changed"):
            updates.update(self.paths, row)
        self.active.unlink()
        self.active.hardlink_to(other)
        self.assertEqual(updates.scan(self.paths), [])
        self.active.unlink()
        self.active.write_bytes(OLD)
        self.cores.rename(self.home / "unmanaged-folder")
        self.cores.symlink_to(self.home / "unmanaged-folder")
        self.assertEqual(updates.scan(self.paths), [])
        self.assertEqual(other.read_bytes(), OLD)

    def test_orphan_or_unsupported_core_never_requests_index(self):
        self.active.unlink()
        (self.cores / "excluded_libretro.so").write_bytes(OLD)
        self.assertEqual(updates.scan(self.paths, online=True), [])
        self.transfer.assert_not_called()

    def test_broken_and_wrong_architecture_cores_excluded(self):
        for broken in (b"\x7fELF", elf(machine=183)):
            self.active.write_bytes(broken)
            self.assertEqual(updates.scan(self.paths, online=True), [])
        self.transfer.assert_not_called()

    def test_receipt_is_not_redirectable(self):
        row = self.scan(True)
        other = self.home / "other"
        other.mkdir()
        self.storage.parent.symlink_to(other)
        with self.assertRaises(updates.CoreUpdateError):
            updates.update(self.paths, row)
        self.assertEqual(list(other.iterdir()), [])
        self.assertEqual(self.active.read_bytes(), OLD)

    def test_collection_and_application_overlap_rejected(self):
        with self.assertRaisesRegex(updates.CoreUpdateError, "invalid"):
            updates.scan(replace(self.paths, roms=self.cores, roms_configured=True))
        with patch.dict(os.environ, {"APPDIR": str(self.paths.data)}):
            with self.assertRaisesRegex(updates.CoreUpdateError, "invalid"):
                updates.scan(self.paths)

    def test_only_explicit_online_difference_can_be_installed(self):
        offline = self.scan()
        self.body = OLD
        identical = self.scan(True)
        changed = replace(identical, id="../unmanaged", remote_crc="abcdef12")
        for row in (offline, identical, changed):
            with self.assertRaisesRegex(updates.CoreUpdateError, "changed"):
                updates.update(self.paths, row)
        self.assertEqual(self.transfer.call_count, 1)
        self.assertEqual(self.active.read_bytes(), OLD)

    def test_revalidate_both_index_and_local_copy(self):
        row = self.scan(True)
        self.body = elf() + b"-another-nightly"
        with self.assertRaisesRegex(updates.CoreUpdateError, "changed"):
            updates.update(self.paths, row)
        self.assertEqual(self.transfer.call_count, 2)
        self.body = NEW
        self.active.write_bytes(elf() + b"-user")
        with self.assertRaisesRegex(updates.CoreUpdateError, "changed"):
            updates.update(self.paths, row)
        self.assertEqual(self.transfer.call_count, 2)
        self.assertEqual(self.active.read_bytes(), elf() + b"-user")

    def test_session_lock_blocks_updates_and_rollback(self):
        row = self.scan(True)
        with profile_session(self.paths, "retroarch", editing=False):
            for op in (updates.update, updates.restore):
                with self.assertRaisesRegex(updates.CoreUpdateError, "busy"):
                    op(self.paths, row)
        self.assertFalse(self.storage.exists())
        self.assertEqual(self.active.read_bytes(), OLD)

    def test_two_state_profiles_cannot_replace_shared_core_together(self):
        fd = os.open(self.cores, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        with self.assertRaisesRegex(updates.CoreUpdateError, "busy"):
            updates.update(self.paths, self.scan(True))
        self.assertEqual(self.active.read_bytes(), OLD)

    def test_swap_twice_offline_preserves_saves_and_dates(self):
        save = self.paths.saves / "mame/game.sav"
        save.parent.mkdir(parents=True)
        save.write_bytes(b"no changes")
        progress = []
        updates.update(self.paths, self.scan(True), progress=progress.append)
        self.assertEqual(progress, sorted(progress))
        self.assertEqual((progress[0], progress[-1]), (0, 100))
        self.assertEqual(self.active.read_bytes(), NEW)
        row = self.scan(True)
        self.assertEqual((row.backup, row.installed_date, row.changed), (True, DATE, False))
        self.transfer.reset_mock()
        updates.restore(self.paths, row)
        self.assertEqual(self.active.read_bytes(), OLD)
        self.assertEqual(self.scan().installed_date, "")
        updates.restore(self.paths, self.scan())
        self.assertEqual(self.active.read_bytes(), NEW)
        self.assertEqual(self.scan().installed_date, DATE)
        self.transfer.assert_not_called()
        self.assertEqual(save.read_bytes(), b"no changes")
        self.assertEqual(len(list(self.storage.glob("*.bin"))), 1)
        self.assertEqual(self.inspect.call_count, 3)

    def test_second_update_replaces_only_previous_rollback(self):
        updates.update(self.paths, self.scan(True))
        self.body = elf() + b"-newer"
        updates.update(self.paths, self.scan(True))
        self.assertEqual(self.active.read_bytes(), self.body)
        self.assertEqual(len(list(self.storage.glob("*.bin"))), 1)
        updates.restore(self.paths, self.scan())
        self.assertEqual(self.active.read_bytes(), NEW)

    def test_tampered_backup_cannot_be_activated(self):
        updates.update(self.paths, self.scan(True))
        row = self.scan()
        backup, = self.storage.glob("*.bin")
        backup.write_bytes(elf() + b"-tampered")
        with self.assertRaisesRegex(updates.CoreUpdateError, "backup"):
            updates.restore(self.paths, row)
        self.assertEqual(self.active.read_bytes(), NEW)

    def test_restore_cannot_silently_change_confirmed_backup(self):
        updates.update(self.paths, self.scan(True))
        first = self.scan()
        self.body = elf() + b"-third"
        updates.update(self.paths, self.scan(True))
        updates.restore(self.paths, self.scan())
        self.assertEqual(self.active.read_bytes(), NEW)
        with self.assertRaisesRegex(updates.CoreUpdateError, "backup"):
            updates.restore(self.paths, first)
        self.assertEqual(self.active.read_bytes(), NEW)

    def test_cannot_save_receipt_keeps_last_backup(self):
        updates.update(self.paths, self.scan(True))
        self.body = elf() + b"-another"
        with patch.object(updates.files, "_write", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(updates.CoreUpdateError, "storage"):
                updates.update(self.paths, self.scan(True))
        self.assertEqual(self.active.read_bytes(), NEW)
        self.assertEqual(len(list(self.storage.glob("*.bin"))), 1)
        updates.restore(self.paths, self.scan())
        self.assertEqual(self.active.read_bytes(), OLD)

    def test_cancel_before_commit_keeps_last_backup(self):
        updates.update(self.paths, self.scan(True))
        self.body = elf() + b"-another"
        progress = []
        with self.assertRaisesRegex(updates.CoreUpdateError, "cancelled"):
            updates.update(self.paths, self.scan(True), cancel=lambda: 98 in progress, progress=progress.append)
        self.assertFalse((self.storage / "candidate.bin").exists())
        self.assertEqual(len(list(self.storage.glob("*.bin"))), 1)
        self.assertEqual(self.active.read_bytes(), NEW)
        updates.restore(self.paths, self.scan())
        self.assertEqual(self.active.read_bytes(), OLD)

    def test_integrity_rechecked_between_validation_and_rename(self):
        row = self.scan(True)

        def tamper(percent):
            if percent == 98:
                (self.storage / "candidate.bin").write_bytes(b"not checked")

        with self.assertRaisesRegex(updates.CoreUpdateError, "changed"):
            updates.update(self.paths, row, progress=tamper)
        self.assertEqual(self.active.read_bytes(), OLD)

    def test_new_backup_must_still_match_at_commit(self):
        row = self.scan(True)

        def tamper(percent):
            if percent == 98:
                (self.storage / "a.bin").write_bytes(b"not checked")

        with self.assertRaisesRegex(updates.CoreUpdateError, "backup"):
            updates.update(self.paths, row, progress=tamper)
        self.assertEqual(self.active.read_bytes(), OLD)

    def test_reject_incompatible_build_before_replacement(self):
        self.inspect.side_effect = updates.CoreUpdateError("incompatible")
        with self.assertRaisesRegex(updates.CoreUpdateError, "incompatible"):
            updates.update(self.paths, self.scan(True))
        self.assertEqual(self.active.read_bytes(), OLD)
        self.assertFalse(self.scan().backup)

    def test_crash_before_or_after_atomic_switch_recovers_from_live_hash(self):
        original = os.replace
        updates.update(self.paths, self.scan(True))
        self.body = elf() + b"-another"
        for committed in (False, True):
            def crash(src, dst, **kwargs):
                if dst != NAME:
                    return original(src, dst, **kwargs)
                if committed:
                    original(src, dst, **kwargs)
                raise SystemExit
            with patch.object(os, "replace", side_effect=crash):
                with self.assertRaises(SystemExit):
                    updates.update(self.paths, self.scan(True))
            self.assertEqual(self.active.read_bytes(), self.body if committed else NEW)
            updates.restore(self.paths, self.scan())
            self.assertEqual(self.active.read_bytes(), NEW if committed else OLD)
            updates.restore(self.paths, self.scan())


    def _batch(self, count=3):
        entries = [f"example{i:02}" for i in range(count)]
        self.catalog.write_text("<systemList>" + "".join(system("mame", "MAME", entry)
                                                         for entry in entries) + "</systemList>")
        for entry in entries:
            (self.cores / (entry + updates.CORE_SUFFIX)).write_bytes(OLD)
        self.failed = set()
        self.offers = {entry: crc(NEW) for entry in entries}

        def transfer(name, stream, limit, cancel, progress=None):
            if name == ".index-extended":
                for entry, digest in self.offers.items():
                    stream.write(f"{DATE} {digest} {entry}_libretro.so.zip\n".encode())
                return
            key = name.removesuffix("_libretro.so.zip")
            self.assertIn(key, entries)
            stream.write(b"broken" if key in self.failed else archive(name.removesuffix(".zip"), NEW))

        self.transfer.side_effect = transfer
        rows = updates.scan(self.paths, online=True)
        self.assertEqual([row.id for row in rows], entries)
        self.transfer.reset_mock()
        return rows

    def test_batch_67_one_index_one_saves_check_verified_individual_backups(self):
        rows = self._batch(67)
        events = []
        with patch("embercade.backups.before_core_update") as backup:
            result = updates.update_all(self.paths, [*rows, rows[0]],
                                        progress=lambda i, n, row, pct: events.append((i, pct)))
        self.assertEqual(result, updates.BatchResult(tuple(row.id for row in rows)))
        backup.assert_called_once()
        self.assertEqual(self.transfer.call_count, 68)
        self.assertEqual(events, sorted(events))
        self.assertEqual(events[-1], (67, 100))
        current = updates.scan(self.paths)
        self.assertTrue(all(row.backup and row.crc == crc(NEW) and row.installed_at for row in current))
        self.assertFalse(any(row.pending for row in current))
        self.assertFalse(any(self.cores.rglob("pending")))
        self.transfer.reset_mock()
        updates.restore(self.paths, current[0])
        self.assertEqual([row.crc for row in updates.scan(self.paths)], [crc(OLD)] + [crc(NEW)] * 66)
        self.transfer.assert_not_called()

    def test_estimate_counts_temporary_zip_or_rollback_and_completed_updates(self):
        row = self.scan(True)
        self.assertEqual((row.size, row.previous_size), (len(OLD), 0))
        size = 10 * 1024**2
        fresh = replace(row, size=size)
        previous = replace(fresh, previous_size=size)
        new = 11 * 1024**2
        peak = source.SPACE_RESERVE + new * 2 + 4096
        self.assertEqual(updates.estimated_space((fresh,)), peak)
        self.assertEqual(updates.estimated_space((fresh, previous)), peak + new)
        self.assertEqual(updates.estimated_space((previous, fresh)), peak + new - size)
        huge = replace(fresh, size=source.MAX_SIZE)
        self.assertEqual(updates.estimated_space((huge,)), source.SPACE_RESERVE + source.MAX_SIZE * 2)
        updates.update(self.paths, row)
        after = self.scan()
        self.assertEqual((after.size, after.previous_size), (len(NEW), len(OLD)))

    def test_insufficient_space_before_batch_or_after_save_backup(self):
        rows = self._batch()
        need = updates.estimated_space(rows)
        with patch.object(source, "available", return_value=need - 1), patch("embercade.backups.before_core_update") as save:
            self.assertEqual(updates.update_all(self.paths, rows), updates.BatchResult(stopped="space"))
            save.assert_not_called()
        self.transfer.assert_not_called()
        with patch.object(source, "available", side_effect=[need, need - 1]):
            self.assertEqual(updates.update_all(self.paths, rows), updates.BatchResult(stopped="space"))
        self.assertEqual(self.transfer.call_count, 1)  # index only
        self.assertTrue(all(r.pending and not r.backup and r.crc == crc(OLD) for r in updates.scan(self.paths)))

    def test_low_space_between_cores_keeps_completed_updates_and_pending(self):
        rows = self._batch()
        with patch.object(source, "available", return_value=10**9) as free:
            def progress(index, count, row, percent):
                if percent == 100:
                    free.return_value = 0
            result = updates.update_all(self.paths, rows, progress=progress)
        self.assertEqual(result, updates.BatchResult((rows[0].id,), (), "space"))
        offline = updates.scan(self.paths)
        self.assertEqual([(r.pending, r.backup) for r in offline], [(False, True), (True, False), (True, False)])
        self.assertEqual(self.transfer.call_count, 2)
        retry = [r for r in updates.scan(self.paths, online=True, reconcile=True) if r.pending]
        self.assertEqual(updates.update_all(self.paths, retry).updated, tuple(r.id for r in rows[1:]))
        self.assertFalse(any(r.pending for r in updates.scan(self.paths)))

    def test_low_space_during_extraction_or_rollback_keeps_previous_versions(self):
        updates.update(self.paths, self.scan(True))
        self.body = elf() + b"-next"
        row = self.scan(True)
        for budgets in ([0], [10**9, 0]):
            with patch.object(source, "available", side_effect=budgets):
                with self.assertRaisesRegex(updates.CoreUpdateError, "space"):
                    updates.update(self.paths, row)
            self.assertEqual(self.active.read_bytes(), NEW)
            self.assertFalse((self.storage / "candidate.bin").exists())
            self.assertEqual(self.scan(True), row)
        updates.restore(self.paths, row)
        self.assertEqual(self.active.read_bytes(), OLD)

    def test_real_disk_full_error_stops_batch_without_damaging_old_files(self):
        rows = self._batch()
        with patch.object(source, "download", side_effect=OSError(errno.ENOSPC, "full")) as download:
            self.assertEqual(updates.update_all(self.paths, rows), updates.BatchResult(stopped="space"))
            download.assert_called_once()
        self.assertTrue(all(r.pending and r.crc == crc(OLD) for r in updates.scan(self.paths)))

    def test_offline_restart_after_interrupted_batch_and_explicit_recheck(self):
        rows = self._batch(4)
        self.failed.add(rows[0].id)
        def interrupt(index, total, row, percent):
            if index == 3 and percent == 5:
                raise SystemExit
        with self.assertRaises(SystemExit):
            updates.update_all(self.paths, rows, progress=interrupt)
        self.transfer.reset_mock()
        offline = updates.scan(self.paths)
        self.transfer.assert_not_called()
        self.assertEqual([r.pending for r in offline], [True, False, True, True])
        updates.set_pinned(self.paths, offline[0], True)
        updates.restore(self.paths, offline[1])
        (self.cores / (offline[2].id + updates.CORE_SUFFIX)).write_bytes(NEW)
        self.offers[rows[3].id] = crc(OLD)
        # A check in the general overview must not write to the core directory.
        self.assertFalse(any(r.pending for r in updates.scan(self.paths, online=True)))
        self.assertTrue(updates.scan(self.paths)[3].pending)
        verified = updates.scan(self.paths, online=True, reconcile=True)
        self.assertTrue(verified[0].pinned)
        self.assertTrue(verified[1].skipped)
        self.assertEqual(updates.batch_candidates(verified), ())
        updates.set_pinned(self.paths, verified[0], False)
        self.assertFalse(any(r.pending for r in updates.scan(self.paths)))
        self.assertEqual(self.transfer.call_count, 2)

    def test_pending_marker_cannot_redirect_updates_or_block_rollback(self):
        row = self.scan(True)
        self.storage.mkdir(parents=True)
        outside = self.home / "other"
        outside.write_bytes(row.sha256.encode())
        marker = self.storage / "pending"
        marker.symlink_to(outside)
        self.assertFalse(self.scan().pending)
        self.assertEqual(updates.update_all(self.paths, [row]).updated, (KEY,))
        updates.restore(self.paths, self.scan())
        self.assertEqual(outside.read_bytes(), row.sha256.encode())
        self.assertTrue(marker.is_symlink())

    def test_batch_bad_download_and_changed_offer_do_not_block_later_updates(self):
        rows = self._batch()
        self.failed.add(rows[0].id)
        self.offers[rows[1].id] = crc(OLD)
        result = updates.update_all(self.paths, rows)
        self.assertEqual(result.failures, ((rows[0].id, "invalid"), (rows[1].id, "changed")))
        self.assertEqual(result.updated, (rows[2].id,))
        self.assertEqual([r.crc for r in updates.scan(self.paths)], [crc(OLD), crc(OLD), crc(NEW)])
        self.failed.clear()
        retry = updates.scan(self.paths, online=True)
        self.assertEqual(updates.update_all(self.paths, retry).updated, (rows[0].id,))

    def test_batch_stops_after_repeated_network_loss(self):
        rows = self._batch(10)
        with patch.object(source, "download", side_effect=source.CoreUpdateError("network")) as download:
            result = updates.update_all(self.paths, rows)
        self.assertEqual((download.call_count, len(result.failures), result.stopped), (3, 3, "network"))
        self.assertTrue(all(not row.backup for row in updates.scan(self.paths)))
        self.assertTrue(all(row.pending for row in updates.scan(self.paths)))

    def test_old_confirmation_cannot_reapply_a_recently_restored_build(self):
        first = self.scan(True)
        updates.update(self.paths, first)
        updates.restore(self.paths, self.scan())
        with self.assertRaisesRegex(updates.CoreUpdateError, "changed"):
            updates.update(self.paths, first)
        updates.update(self.paths, self.scan(True))
        self.assertEqual(self.active.read_bytes(), NEW)

    def test_batch_cancel_and_profile_lock(self):
        rows = self._batch()
        self.assertEqual(updates.update_all(self.paths, rows, cancel=lambda: True).stopped, "cancelled")
        self.transfer.assert_not_called()
        with profile_session(self.paths, "retroarch", editing=False):
            self.assertEqual(updates.update_all(self.paths, rows).stopped, "busy")
        events = []
        result = updates.update_all(self.paths, rows, cancel=lambda: (2, 98) in events,
                                    progress=lambda i, n, row, pct: events.append((i, pct)))
        self.assertEqual(result, updates.BatchResult((rows[0].id,), (), "cancelled"))
        self.assertEqual([r.backup for r in updates.scan(self.paths)], [True, False, False])
        self.assertEqual(len(updates.batch_candidates(updates.scan(self.paths, online=True))), 2)

    def test_failed_saves_backup_blocks_the_batch_and_single_update(self):
        rows = self._batch()
        with patch("embercade.backups.before_core_update", side_effect=OSError):
            self.assertEqual(updates.update_all(self.paths, rows).stopped, "save_backup")
            with self.assertRaisesRegex(updates.CoreUpdateError, "save_backup"):
                updates.update(self.paths, rows[0])
        self.assertFalse(any(row.backup or row.crc != crc(OLD) for row in updates.scan(self.paths)))

    def test_hold_is_checked_again_and_reversible_offline(self):
        row = self.scan(True)
        self.transfer.reset_mock()
        updates.set_pinned(self.paths, row, True)
        self.assertTrue(self.scan().pinned)
        self.assertEqual(updates.batch_candidates([replace(row, pinned=True),
                                                   replace(row, installed_date="2027-01-01")]), ())
        self.assertEqual(updates.update_all(self.paths, [self.scan()]), updates.BatchResult())
        self.transfer.assert_not_called()
        self.assertEqual(updates.update_all(self.paths, [row]).failures, ((KEY, "changed"),))
        self.assertEqual(self.active.read_bytes(), OLD)
        updates.set_pinned(self.paths, self.scan(), False)
        self.assertFalse(self.scan().pinned)
        self.assertEqual(updates.update_all(self.paths, [row]).updated, (KEY,))

    def test_restore_skips_only_that_build_and_reports_last_activation(self):
        updates.update(self.paths, self.scan(True))
        row = self.scan()
        self.assertEqual(updates.installed_info(self.paths, KEY), (DATE, row.installed_at))
        updates.restore(self.paths, row)
        restored = self.scan(True)
        self.assertTrue(restored.skipped)
        self.assertEqual(updates.batch_candidates([restored]), ())
        self.body = elf() + b"-next"
        self.assertEqual(len(updates.batch_candidates([self.scan(True)])), 1)
        self.active.write_bytes(NEW)
        self.assertEqual(updates.installed_info(self.paths, KEY), ("", 0))


class CoreRelease(unittest.TestCase):
    def setUp(self):
        self.connection = self.enterContext(patch.object(source.http.client, "HTTPSConnection"))
        self.response = self.connection.return_value.getresponse.return_value
        self.response.status = 200
        self.response.getheader.return_value = None

    def test_tls_only_origin_fixed_routes_no_redirects(self):
        self.response.read1.side_effect = [f"{DATE} {crc(NEW)} {NAME}.zip\n".encode(), b""]
        self.assertEqual(source.index()[KEY], source.Build(DATE, crc(NEW)))
        self.connection.assert_called_once_with("buildbot.libretro.com", timeout=12)
        self.assertEqual(self.connection.return_value.request.call_args.args,
                         ("GET", "/nightly/linux/x86_64/latest/.index-extended"))
        self.response.status = 302
        with self.assertRaisesRegex(updates.CoreUpdateError, "network"):
            source.index()
        self.assertEqual(self.connection.call_count, 2)

    def test_index_rejects_ambiguous_names_dates_and_crc(self):
        line = f"{DATE} {crc(NEW)} {NAME}.zip\n"
        for bad in ("", line + line, line.replace(NAME, "../" + NAME),
                    line.replace(DATE, "2024-02-31"), line.replace(crc(NEW), "123")):
            with self.subTest(index=bad):
                self.response.read1.side_effect = [bad.encode(), b""]
                with self.assertRaises(updates.CoreUpdateError):
                    source.index()

    def test_stream_limits_and_interruption(self):
        with self.assertRaisesRegex(updates.CoreUpdateError, "cancelled"):
            source.index(lambda: True)
        self.connection.assert_not_called()
        self.response.read1.side_effect = [b"1234", b"5"]
        with self.assertRaisesRegex(updates.CoreUpdateError, "invalid"):
            source._transfer(".index-extended", io.BytesIO(), 4, None)
        self.response.getheader.return_value = "7"
        self.response.read1.side_effect = [b"1234", b""]
        with self.assertRaisesRegex(updates.CoreUpdateError, "network"):
            source._transfer(".index-extended", io.BytesIO(), 8, None)
        self.response.getheader.return_value = "99"
        with self.assertRaisesRegex(updates.CoreUpdateError, "invalid"):
            source._transfer(".index-extended", io.BytesIO(), 8, None)

    def test_zip_content_length_checked_before_read_and_while_streaming(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "download"
        with path.open("w+b") as output, patch.object(source, "available", return_value=source.SPACE_RESERVE):
            self.response.getheader.return_value = "1000"
            with self.assertRaisesRegex(source.CoreUpdateError, "space"):
                source._transfer(NAME + ".zip", output, source.MAX_ZIP, None)
            self.response.read1.assert_not_called()
        with path.open("w+b") as output, patch.object(source, "available", side_effect=[10**9, 0]):
            self.response.getheader.return_value = None
            self.response.read1.side_effect = [b"a" * source._CHUNK, b"more"]
            with self.assertRaisesRegex(source.CoreUpdateError, "space"):
                source._transfer(NAME + ".zip", output, source.MAX_ZIP, None)
            self.assertEqual(output.tell(), source._CHUNK)

    def test_single_expected_regular_member_crc_and_sha256(self):
        build = source.Build(DATE, crc(NEW))
        out = io.BytesIO()
        digest = source._extract(io.BytesIO(archive()), KEY, build, out)
        self.assertEqual(out.getvalue(), NEW)
        self.assertEqual(digest, hashlib.sha256(NEW).hexdigest())
        locator = bytearray(archive())
        locator[-42:-38] = b"PK\x06\x07"
        corrupt = bytearray(archive())
        corrupt[30 + len(NAME)] ^= 0x80  # Keep both central CRC and index CRC unchanged.
        for data in (archive(name="../" + NAME), archive(extra=True), archive(kind=stat.S_IFLNK),
                     archive(data=OLD), archive()[:-1], archive() + b"bad", archive(data=b""), locator, corrupt):
            with self.assertRaises(updates.CoreUpdateError):
                source._extract(io.BytesIO(data), KEY, build, io.BytesIO())
        with patch.object(source, "MAX_SIZE", len(NEW) - 1):
            with self.assertRaisesRegex(updates.CoreUpdateError, "invalid"):
                source._extract(io.BytesIO(archive()), KEY, build, io.BytesIO())

    def test_inspection_requires_elf_defined_exports_and_installed_sonames(self):
        path = Path(self.enterContext(TemporaryDirectory())) / NAME
        path.write_bytes(elf(machine=183))
        stream = self.enterContext(path.open("rb"))
        runner = self.enterContext(patch.object(subprocess, "run"))
        with self.assertRaisesRegex(updates.CoreUpdateError, "incompatible"):
            source.inspect(stream)
        runner.assert_not_called()
        self.enterContext(patch.object(source.imports, "_elf_header", return_value=None))
        self.enterContext(patch.object(source, "direct_elf_sonames", return_value=(("libfoo.so",), None)))
        available = self.enterContext(patch.object(source.emulator_install, "_host_libraries", return_value=set()))
        with self.assertRaisesRegex(updates.CoreUpdateError, "incompatible"):
            source.inspect(stream)
        available.return_value = {"libfoo.so"}
        runner.return_value.returncode = 0
        symbols = "".join(f"1: 000000 20 FUNC GLOBAL DEFAULT 12 {sym}\n" for sym in source._LIBRETRO_EXPORTS)
        runner.return_value.stdout = symbols.replace("12 retro_run", "UND retro_run")
        with self.assertRaisesRegex(updates.CoreUpdateError, "incompatible"):
            source.inspect(stream)
        runner.return_value.stdout = symbols
        source.inspect(stream)
        self.assertEqual(runner.call_args.args[0][0], "readelf")
