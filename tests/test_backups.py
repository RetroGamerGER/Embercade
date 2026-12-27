"""Private profiles, fake saved data and adversarial archives. No real games."""
from dataclasses import replace
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from embercade import backups, emulator_install, imports
from embercade.emulator_settings import profile_session
from embercade.emulator_updates import LibraryExit
from embercade.paths import EmbercadePaths
from embercade.updates import update_service
from embercade.update_starter import _lock
from tests.test_emulator_install import checksum, elf, metadata


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {"HOME": str(self.home)}
        self.paths = EmbercadePaths.from_environment(self.env)
        self.policy = backups.Preferences()
        self.edge = self.paths.emulator_configs / "Xenia/xenia-edge.config.toml"
        self.canary = self.paths.emulator_configs / "XeniaCanary/xenia-canary.config.toml"
        self.saves = self.paths.saves / "xbox360"
        self.file = self.saves / "E000000000000001/FFFE07D1/00010000/E000000000000001"
        self.drive = self.home / "external"
        self.drive.mkdir()

    def put(self, path, value=b"first"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value)
        return path

    def custom(self):
        backups.save_preferences(self.paths, backups.Preferences(directory=self.drive, keep=3))

    def test_existing_preferences_keep_scheduled_and_core_backups_disabled(self):
        self.put(self.file)
        settings = self.put(self.paths.config / "backups.json", b'{"automatic":false,"keep":3}')
        self.assertEqual(backups.preferences(self.paths), backups.Preferences(None, False, 3, "off"))
        self.assertIsNone(backups.before_core_update(self.paths))
        self.assertIsNone(backups.on_library_exit(self.paths))
        self.assertFalse((self.paths.data / "backups").exists())
        self.assertFalse((self.paths.state / "backup-schedule.json").exists())
        for value in (False, None, "always", []):
            with self.assertRaises(backups.BackupError):
                backups.save_preferences(self.paths, backups.Preferences(schedule=value))
        settings.write_text('{"schedule":"always"}')
        with self.assertRaises(backups.BackupError):
            backups.preferences(self.paths)

    def test_daily_and_weekly_due_checks_copy_only_changed_save_contents(self):
        self.put(self.file, b"one")
        self.put(self.edge)
        other = self.put(self.saves / "same.sav", b"one")
        backups.save_preferences(self.paths, backups.Preferences(schedule="daily"))
        with patch.object(backups.time, "time", return_value=2000000) as now:
            first = backups.on_library_exit(self.paths)
            self.assertEqual((first.reason, first.scope), ("scheduled", "saves"))
            data = first.file.parent / ("save-data-" + first.owner)
            shared, = data.iterdir()
            self.assertEqual(shared.read_bytes(), b"one")
            self.assertEqual(len(backups._read_index(first)), 2)
            stamp = backups._stamp(shared.stat())
            self.put(self.file, b"two")
            self.assertIsNone(backups.before_core_update(self.paths))
            now.return_value += 86399
            self.assertIsNone(backups.on_library_exit(self.paths))
            now.return_value += 1
            second = backups.on_library_exit(self.paths)
            self.assertEqual(backups._stamp(shared.stat()), stamp)
            self.assertEqual({p.read_bytes() for p in data.iterdir()}, {b"one", b"two"})
            backups.save_preferences(self.paths, backups.Preferences(schedule="weekly"))
            self.put(other, b"two")
            now.return_value += 7 * 86400 - 1
            self.assertIsNone(backups.on_library_exit(self.paths))
            now.return_value += 1
            self.assertIsNotNone(backups.on_library_exit(self.paths))
            now.return_value += 7 * 86400
            other.touch()
            self.assertIsNone(backups.on_library_exit(self.paths))
            self.assertEqual(len(backups.snapshots(self.paths)), 3)
            self.assertFalse(backups.schedule_failed(self.paths))
            self.file.unlink()
            other.unlink()
            backups.restore(self.paths, second)
            self.assertEqual((self.file.read_bytes(), other.read_bytes()), (b"two", b"one"))

    def test_empty_profile_then_first_save_and_same_day_destination_change(self):
        policy = backups.Preferences(schedule="weekly")
        backups.save_preferences(self.paths, policy)
        self.assertIsNone(backups.on_library_exit(self.paths))
        self.put(self.file)
        local = backups.on_library_exit(self.paths)
        self.assertEqual(local.file.parent, self.paths.data / "backups")
        backups.save_preferences(self.paths, replace(policy, directory=self.drive))
        moved = backups.on_library_exit(self.paths)
        self.assertEqual(moved.file.parent.parent, self.drive)
        self.assertTrue(local.file.exists())
        self.file.unlink()
        backups.restore(self.paths, moved)
        self.assertEqual(self.file.read_bytes(), b"first")

    def test_other_profiles_on_a_shared_drive_do_not_delay_the_first_save(self):
        second = EmbercadePaths.from_environment({"HOME": str(self.home / "other")})
        policy = backups.Preferences(directory=self.drive, schedule="weekly")
        backups.save_preferences(self.paths, policy)
        self.put(self.file)
        first = backups.on_library_exit(self.paths)
        backups.save_preferences(second, policy)
        self.assertIsNone(backups.on_library_exit(second))
        second.saves.mkdir(parents=True)
        self.assertIsNone(backups.on_library_exit(second))
        self.assertFalse((second.state / "backup-schedule.json").exists())
        self.put(second.saves / "new.sav")
        item = backups.on_library_exit(second)
        self.assertNotEqual(item.owner, first.owner)
        self.assertEqual(item.file.parent, first.file.parent)
        self.assertTrue(first.file.exists())

    def test_broken_latest_index_preserves_older_copies_and_allows_another_backup(self):
        backups.save_preferences(self.paths, backups.Preferences(keep=3, schedule="core"))
        items = []
        for value in (b"one", b"two", b"three"):
            self.put(self.file, value)
            items.append(backups.before_core_update(self.paths))
        corrupt = items[-1]
        corrupt.file.write_bytes(b"damaged index")
        # Even identical data deserves a new index if the current one is damaged.
        fresh = backups.before_core_update(self.paths)
        self.assertIsNotNone(fresh)
        self.assertIsNone(backups.before_core_update(self.paths))
        self.assertEqual(len(backups.snapshots(self.paths)), 4)
        self.assertTrue(all(item.file.exists() for item in items))
        self.put(self.file, b"four")
        self.assertIsNotNone(backups.before_core_update(self.paths))
        self.assertFalse(items[0].file.exists())
        self.assertEqual(corrupt.file.read_bytes(), b"damaged index")
        # The damaged index may refer to this object. Keep it until every
        # remaining save index can be checked.
        data = fresh.file.parent / ("save-data-" + fresh.owner)
        self.assertTrue((data / hashlib.sha256(b"one").hexdigest()).exists())
        backups.restore(self.paths, items[1])
        self.assertEqual(self.file.read_bytes(), b"two")
        backups.restore(self.paths, fresh)
        self.assertEqual(self.file.read_bytes(), b"three")

    def test_corrupt_manual_archive_does_not_count_toward_retention(self):
        self.custom()
        self.put(self.file)
        oldest = backups.create(self.paths)
        damaged = backups.create(self.paths)
        damaged.file.write_bytes(b"broken")
        backups.create(self.paths)
        backups.create(self.paths)
        self.assertTrue(oldest.file.exists())
        backups.create(self.paths)
        self.assertFalse(oldest.file.exists())
        self.assertEqual(damaged.file.read_bytes(), b"broken")
        self.assertEqual(len(backups.snapshots(self.paths)), 4)

    def test_scheduled_failure_never_writes_to_a_collection(self):
        backups.save_preferences(self.paths, backups.Preferences(schedule="daily"))
        self.put(self.file)
        self.paths.roms.mkdir()
        paths = replace(self.paths, state=self.paths.roms, roms_configured=True)
        self.assertIsNone(backups.on_library_exit(paths))
        self.assertEqual(list(paths.roms.iterdir()), [])

    def test_incremental_retention_keeps_complete_points_and_independent_manual_copies(self):
        self.put(self.file, b"original")
        manual = backups.create(self.paths, "saves")
        backups.save_preferences(self.paths, backups.Preferences(keep=3, schedule="daily"))
        scheduled = backups.on_library_exit(self.paths)
        data = scheduled.file.parent / ("save-data-" + scheduled.owner)
        other_file = self.put(data / hashlib.sha256(b"unrelated").hexdigest(), b"unrelated")
        backups.save_preferences(self.paths, backups.Preferences(keep=3, schedule="core"))
        self.assertIsNone(backups.on_library_exit(self.paths))
        fixed = self.put(self.saves / "fixed.sav", b"unchanged")
        for value in (b"original", b"discard", b"one", b"two", b"three"):
            self.put(self.file, value)
            self.assertIsNotNone(backups.before_core_update(self.paths))
            self.assertIsNone(backups.before_core_update(self.paths))
        self.assertTrue(other_file.exists())
        self.assertEqual({p.read_bytes() for p in data.iterdir() if p != other_file},
                         {b"original", b"unchanged", b"one", b"two", b"three"})
        self.assertTrue(manual.file.is_file())
        recent = [item for item in backups.snapshots(self.paths) if item.reason == "core"]
        self.assertEqual(len(recent), 3)
        fixed.unlink()
        safety = backups.restore(self.paths, recent[-1])
        self.assertEqual((fixed.read_bytes(), self.file.read_bytes()), (b"unchanged", b"one"))
        backups.restore(self.paths, safety)
        self.assertEqual(self.file.read_bytes(), b"three")
        backups.restore(self.paths, scheduled)
        self.assertEqual(self.file.read_bytes(), b"original")

    def test_damaged_or_redirected_automatic_data_cannot_replace_saves(self):
        self.put(self.file)
        backups.save_preferences(self.paths, backups.Preferences(schedule="core"))
        item = backups.before_core_update(self.paths)
        self.put(self.file, b"current")
        data = item.file.parent / ("save-data-" + item.owner)
        saved, = data.iterdir()
        saved.write_bytes(b"corrupt")
        with self.assertRaises(backups.BackupError):
            backups.restore(self.paths, item)
        saved.unlink()
        outside = self.put(self.home / "outside", b"first")
        saved.symlink_to(outside)
        with self.assertRaises(backups.FAILURES):
            backups.restore(self.paths, item)
        self.assertEqual(self.file.read_bytes(), b"current")
        self.assertEqual(outside.read_bytes(), b"first")
        self.assertEqual(backups.snapshots(self.paths), [item])

    def test_reused_save_changed_by_another_writer_aborts_the_whole_snapshot(self):
        self.put(self.file)
        backups.save_preferences(self.paths, backups.Preferences(schedule="core"))
        first = backups.before_core_update(self.paths)
        self.put(self.saves / "new.sav", b"new")
        store = backups._store_save

        def mutate(*args):
            store(*args)
            self.put(self.file, b"changed during backup")

        with patch.object(backups, "_store_save", side_effect=mutate), self.assertRaises(backups.BackupError):
            backups.before_core_update(self.paths)
        data = first.file.parent / ("save-data-" + first.owner)
        self.assertEqual([p.read_bytes() for p in data.iterdir()], [b"first"])
        self.assertEqual(backups.snapshots(self.paths), [first])
        self.assertEqual(self.file.read_bytes(), b"changed during backup")

    def test_unavailable_drive_and_busy_profile_retry_on_exit_and_prevent_unprotected_update(self):
        self.put(self.file)
        prefs = backups.Preferences(directory=self.drive, schedule="daily")
        backups.save_preferences(self.paths, prefs)
        with profile_session(self.paths, "retroarch", editing=False):
            self.assertIsNone(backups.on_library_exit(self.paths))
        self.assertTrue(backups.schedule_failed(self.paths))
        detached = self.drive.rename(self.home / "offline")
        self.assertIsNone(backups.on_library_exit(self.paths))
        self.assertTrue(backups.schedule_failed(self.paths))
        self.assertFalse(self.drive.exists())
        detached.rename(self.drive)
        self.assertIsNotNone(backups.on_library_exit(self.paths))
        self.assertFalse(backups.schedule_failed(self.paths))
        backups.save_preferences(self.paths, replace(prefs, schedule="core"))
        self.drive.rename(detached)
        with self.assertRaises(backups.BackupError):
            backups.before_core_update(self.paths)
        self.assertFalse(self.drive.exists())

    def test_cancel_or_low_space_before_update_preserves_previous_snapshot(self):
        self.put(self.file)
        backups.save_preferences(self.paths, backups.Preferences(schedule="core"))
        first = backups.before_core_update(self.paths)
        data = first.file.parent / ("save-data-" + first.owner)
        self.put(self.file, b"changed")
        with patch.object(backups.shutil, "disk_usage") as usage:
            usage.return_value.free = 1
            with self.assertRaises(backups.BackupError):
                backups.before_core_update(self.paths)
        with self.assertRaisesRegex(backups.BackupError, "cancelled"):
            backups.before_core_update(self.paths, cancel=lambda: len(list(data.glob("?" * 64))) > 1)
        self.assertEqual(backups.snapshots(self.paths), [first])
        self.assertEqual([p.read_bytes() for p in data.iterdir()], [b"first"])
        self.assertEqual(self.file.read_bytes(), b"changed")

    def test_confirmed_core_update_preserves_saves_and_refuses_disconnected_backup_drive(self):
        from embercade import core_updates
        from tests.test_core_updates import CoreUpdates, NEW, OLD

        # Reuse the isolated catalog and the simulated Libretro ZIP transfer.
        fixture = CoreUpdates()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        paths = fixture.paths
        save = self.put(paths.saves / "mame/level.srm", b"before")
        backups.save_preferences(paths, backups.Preferences(directory=self.drive, schedule="core"))
        row = fixture.scan(True)
        detached = self.drive.rename(self.home / "offline")
        with self.assertRaisesRegex(core_updates.CoreUpdateError, "save_backup"):
            core_updates.update(paths, row)
        self.assertEqual(fixture.active.read_bytes(), OLD)
        detached.rename(self.drive)
        core_updates.update(paths, row)
        self.assertEqual(fixture.active.read_bytes(), NEW)
        item, = backups.snapshots(paths)
        self.assertEqual((item.reason, item.scope), ("core", "saves"))
        save.write_bytes(b"after")
        core_updates.restore(paths, fixture.scan())
        self.assertEqual(save.read_bytes(), b"after")
        self.assertEqual(backups.snapshots(paths), [item])
        backups.restore(paths, item)
        self.assertEqual(save.read_bytes(), b"before")

    def test_failed_or_normal_frontend_exit_only_schedules_after_clean_shutdown(self):
        from contextlib import nullcontext
        from subprocess import CompletedProcess
        from embercade import production

        self.put(self.file)
        backups.save_preferences(self.paths, backups.Preferences(schedule="daily"))
        with (patch.object(production, "production_command", return_value=["frontend"]),
              patch("embercade.updates.update_service", return_value=nullcontext()),
              patch.object(production, "gamelist_commit_queue", return_value=nullcontext()),
              patch.object(production.subprocess, "run") as run):
            for code in (1, 0):
                run.return_value = CompletedProcess([], code)
                self.assertEqual(production.run_production(None, self.paths, {"emulators": {"ready": True}},
                                                          environment=self.env), code)
                self.assertEqual(len(backups.snapshots(self.paths)), int(code == 0))

    def test_create_restore_and_recover_current_files_without_deleting_unrelated_data(self):
        self.put(self.file)
        self.put(self.edge, b"[Options]\n")
        self.put(self.paths.batocera_conf, b"xbox360.emulator=xenia-edge")
        item = backups.create(self.paths)
        self.assertEqual(item.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(item.file.parent.stat().st_mode & 0o777, 0o700)
        self.put(self.file, b"current")
        self.edge.unlink()
        self.paths.batocera_conf.unlink()
        other = self.put(self.saves / "Another Save.bin", b"unrelated")
        safety = backups.restore(self.paths, item)
        self.assertEqual(safety.reason, "safety")
        self.assertEqual(self.file.read_bytes(), b"first")
        self.assertEqual(self.edge.read_bytes(), b"[Options]\n")
        self.assertEqual(self.paths.batocera_conf.read_bytes(), b"xbox360.emulator=xenia-edge")
        self.assertEqual(other.read_bytes(), b"unrelated")
        backups.restore(self.paths, safety)
        self.assertEqual(self.file.read_bytes(), b"current")

    def test_selective_restore_and_undo_keep_other_systems_slots_and_settings(self):
        chosen = self.put(self.paths.saves / "psx/Adventure/Slot 1.srm", b"earlier")
        other = self.put(chosen.with_name("Slot 2.srm"))
        self.put(self.file)
        self.put(self.edge)
        backups.save_preferences(self.paths, backups.Preferences(automatic=False))
        item = backups.create(self.paths)
        files, settings = backups.browse(self.paths, item)
        self.assertTrue(settings)
        key = "psx/Adventure/Slot 1.srm"
        self.assertIn(backups.SavedFile(key, 7), files)
        self.assertEqual(len(files), 3)
        for path in (chosen, other, self.file, self.edge):
            self.put(path, b"current")
        safety = backups.restore(self.paths, item, saves={key})
        self.assertEqual(chosen.read_bytes(), b"earlier")
        for path in (other, self.file, self.edge):
            self.assertEqual(path.read_bytes(), b"current")
        self.assertEqual((safety.reason, safety.scope), ("selection", "saves"))
        self.assertEqual(backups.browse(self.paths, safety), ([backups.SavedFile(key, 7)], False))
        backups.restore(self.paths, safety, saves={key})
        self.assertEqual(chosen.read_bytes(), b"current")

    def test_incremental_reports_file_sizes_and_restores_exact_folder_without_newer_files(self):
        backups.save_preferences(self.paths, backups.Preferences(schedule="core"))
        root = self.paths.saves
        a = self.put(root / "snes/Adventure/a.srm", b"x" * 2049)
        b = self.put(root / "snes/Adventure/b.srm", b"x" * 2049)
        c = self.put(root / "snes/Adventure 2/a.srm", b"")
        item = backups.before_core_update(self.paths)
        files, settings = backups.browse(self.paths, item)
        self.assertFalse(settings)
        self.assertEqual(sorted(f.size for f in files), [0, 2049, 2049])
        a.unlink()
        self.put(b, b"current")
        self.put(c, b"new")
        extra = self.put(root / "snes/Adventure/c.srm", b"later")
        safety = backups.restore(self.paths, item, saves={f.path for f in files if f.path.startswith("snes/Adventure/")})
        self.assertEqual((a.read_bytes(), b.read_bytes()), (b"x" * 2049,) * 2)
        self.assertEqual((c.read_bytes(), extra.read_bytes()), (b"new", b"later"))
        self.assertEqual(backups.browse(self.paths, safety), ([backups.SavedFile("snes/Adventure/b.srm", 7)], False))

    def test_system_snapshots_restore_only_their_own_paths_and_keep_settings(self):
        for provider, system, config in (("xenia-edge", "xbox360", self.edge),
                                         ("shadps4", "shadps4", self.paths.emulator_configs / "shadPS4/main.ini")):
            with self.subTest(system=system):
                key = system + "/user/save"
                chosen = self.put(self.paths.saves / key)
                self.put(config, b"previous")
                item = backups.before_update(self.paths, provider)
                self.assertEqual(backups.browse(self.paths, item), ([backups.SavedFile(key, 5)], True))
                self.put(chosen, b"current")
                self.put(config, b"changed")
                with self.assertRaises(backups.BackupError):
                    backups.restore(self.paths, item, saves={"user/save"})
                safety = backups.restore(self.paths, item, saves={key})
                self.assertEqual(chosen.read_bytes(), b"first")
                self.assertEqual(config.read_bytes(), b"changed")
                self.assertEqual(backups.browse(self.paths, safety), ([backups.SavedFile(key, 7)], False))

    def test_selection_rejects_unsaved_paths_partial_misses_settings_and_late_links(self):
        save = self.put(self.paths.saves / "psx/a.srm")
        self.put(self.edge)
        item = backups.create(self.paths)
        files, _ = backups.browse(self.paths, item)
        key = files[0].path
        self.put(save, b"current")
        for selection in (set(), key, [None], {"psx"}, {key, "psx/missing"}, {"psx//a.srm"}, {str(save)}, {"../a.srm"},
                          {"Xenia/" + self.edge.name}):
            with self.subTest(selection=selection), self.assertRaises(backups.BackupError):
                backups.restore(self.paths, item, saves=selection)
        self.assertEqual(backups.snapshots(self.paths), [item])
        self.assertEqual(save.read_bytes(), b"current")
        save.unlink()
        extra = self.put(self.home / "external-file", b"keep")
        save.symlink_to(extra)
        with self.assertRaises(ValueError):
            backups.restore(self.paths, item, saves={key})
        self.assertEqual(extra.read_bytes(), b"keep")

    def test_selective_restore_rolls_back_new_files_and_keeps_recovery_copy_on_failure(self):
        root = self.paths.saves
        missing = self.put(root / "psx/a")
        existing = self.put(root / "psx/b")
        other = self.put(root / "psx/c")
        item = backups.create(self.paths)
        missing.unlink()
        self.put(existing, b"current")
        self.put(other, b"unrelated")
        replace_file = os.replace

        def fail(src, dest, *args, **kwargs):
            if dest == existing:
                raise OSError("test failure")
            return replace_file(src, dest, *args, **kwargs)

        with patch.object(os, "replace", side_effect=fail), self.assertRaises(OSError):
            backups.restore(self.paths, item, saves={"psx/a", "psx/b"})
        self.assertFalse(missing.exists())
        self.assertEqual((existing.read_bytes(), other.read_bytes()), (b"current", b"unrelated"))
        safety, original = backups.snapshots(self.paths)
        self.assertEqual(original, item)
        self.assertEqual(backups.browse(self.paths, safety), ([backups.SavedFile("psx/b", 7)], False))

    def test_no_selection_write_after_low_space_changed_archive_or_busy_session(self):
        save = self.put(self.paths.saves / "snes/game.srm")
        item = backups.create(self.paths, "saves")
        key = backups.browse(self.paths, item)[0][0].path
        self.put(save, b"current")
        with profile_session(self.paths, "retroarch", editing=False):
            with self.assertRaises(backups.BackupError):
                backups.browse(self.paths, item)
            with self.assertRaises(backups.BackupError):
                backups.restore(self.paths, item, saves={key})
        with patch.object(backups.shutil, "disk_usage") as usage:
            usage.return_value.free = 1
            with self.assertRaises(backups.BackupError):
                backups.restore(self.paths, item, saves={key})
        self.assertEqual(backups.snapshots(self.paths), [item])
        item.file.write_bytes(b"changed")
        with self.assertRaises(backups.BackupError):
            backups.browse(self.paths, item)
        with self.assertRaises(backups.BackupError):
            backups.restore(self.paths, item, saves={key})
        self.assertEqual(save.read_bytes(), b"current")

    def test_partial_safety_retention_cannot_displace_full_recovery_copies(self):
        self.custom()
        save = self.put(self.paths.saves / "snes/game.srm")
        item = backups.create(self.paths, "saves")
        safety = backups.restore(self.paths, item)
        for n in range(5):
            self.put(save, str(n).encode())
            backups.restore(self.paths, item, saves={"snes/game.srm"})
        snapshots = backups.snapshots(self.paths)
        self.assertIn(safety, snapshots)
        self.assertEqual(sum(s.reason == "selection" for s in snapshots), 3)

    def test_large_save_folders_have_bounded_controller_choices_and_no_lost_files(self):
        from embercade.backups_ui import _groups, _ROWS
        files = [backups.SavedFile(f"snes/Game {index:05}.srm", index) for index in range(4000)]
        stack = [files]
        found = []
        while stack:
            rows = list(_groups(stack.pop(), "snes/"))
            self.assertLessEqual(len(rows), _ROWS)
            for name, group, bucket in rows:
                if bucket:
                    stack.append(group)
                else:
                    self.assertEqual(group[0].path, "snes/" + name)
                    found.extend(group)
        self.assertCountEqual(files, found)

    def test_manual_scopes_and_sensitive_files(self):
        self.put(self.file)
        self.put(self.edge)
        self.put(self.paths.batocera_conf)
        for file in ("secrets/account.conf", "emulators/emulationstation/es_settings.cfg",
                     "emulators/rpcs3/dev_flash/game.cfg", "emulators/xemu/cache/tmp.ini",
                     "emulators/xemu/token.ini", "emulators/xemu/credentials.json"):
            self.put(self.paths.config / file)
        self.put(self.paths.emulator_configs / "retroarch/retroarch.cfg", b'cheevos_password = "secret"')
        self.put(self.paths.emulator_configs / "dolphin-emu/user.ini", b'UserToken = "personal"')
        self.put(self.paths.emulator_configs / "shadPS4/private.json", b'{"apiKey":"private"}')
        for path in (self.paths.roms, self.paths.bios, self.paths.logs, self.paths.cache):
            self.put(path / "extra")
        with zipfile.ZipFile(backups.create(self.paths, "settings").file) as archive:
            self.assertEqual(set(archive.namelist()), {"Xenia/" + self.edge.name, "batocera/batocera.conf"})
        with zipfile.ZipFile(backups.create(self.paths, "saves").file) as archive:
            self.assertEqual(archive.namelist(), ["saves/" + str(self.file.relative_to(self.paths.saves))])

    def test_no_data_no_empty_zip_and_no_implicit_creation_of_external_drives(self):
        self.assertIsNone(backups.create(self.paths))
        self.assertEqual(backups.snapshots(self.paths), [])
        with self.assertRaises(ValueError):
            backups.save_preferences(self.paths, backups.Preferences(directory=self.home / "missing"))
        self.assertFalse((self.home / "missing").exists())

    def test_automatic_includes_both_xenia_program_settings_and_common_saves(self):
        self.put(self.file)
        self.put(self.edge)
        self.put(self.canary)
        self.put(self.paths.saves / "shadps4/user/save")
        self.put(self.paths.emulator_configs / "shadPS4/config.json")
        for provider in backups.XENIA:
            item = backups.before_update(self.paths, provider)
            self.assertEqual(item.scope, "xbox360")
            with zipfile.ZipFile(item.file) as archive:
                self.assertEqual(len(archive.namelist()), 3)
                self.assertFalse(any("shad" in p for p in archive.namelist()))
        item = backups.before_update(self.paths, "shadps4")
        with zipfile.ZipFile(item.file) as archive:
            self.assertEqual(set(archive.namelist()), {"saves/user/save", "shadPS4/config.json"})

    def test_storage_and_retention_are_independent_for_manual_and_automatic_backups(self):
        self.custom()
        self.put(self.file)
        manual = backups.create(self.paths)
        foreign = self.put(manual.file.parent / "notes.zip")
        self.assertEqual(manual.file.parent.parent, self.drive)
        for n in range(5):
            self.put(self.file, str(n).encode())
            backups.before_update(self.paths, "xenia-edge")
        items = backups.snapshots(self.paths)
        self.assertEqual([x.reason for x in items], ["update"] * 3 + ["manual"])
        self.assertTrue(foreign.exists())
        backups.save_preferences(self.paths, self.policy)
        self.assertTrue(manual.file.exists())
        self.assertEqual(backups.snapshots(self.paths), [])
        self.custom()
        self.assertIn(manual, backups.snapshots(self.paths))

    def test_restore_refuses_tampered_content_before_changing_profile(self):
        self.put(self.file)
        item = backups.create(self.paths)
        self.put(self.file, b"current")
        data = bytearray(item.file.read_bytes())
        data[15] ^= 0x11
        item.file.write_bytes(data)
        with self.assertRaises(ValueError):
            backups.restore(self.paths, item)
        self.assertEqual(self.file.read_bytes(), b"current")
        self.assertEqual(len(backups.snapshots(self.paths)), 1)

    def test_forged_records_and_traversal_links_and_secret_paths(self):
        self.put(self.file)
        original = backups.create(self.paths)
        with self.assertRaises(ValueError):
            backups.restore(self.paths, replace(original, scope="settings"))
        for bad in ("saves/../escape", "saves//abs", "batocera/evil", "secrets/api.conf",
                    "rpcs3/dev_flash/bin.cfg", "Xenia/other.sh", "saves/link"):
            with self.subTest(bad=bad):
                with zipfile.ZipFile(original.file, "w") as archive:
                    archive.comment = b"embercade/1/all"
                    entry = zipfile.ZipInfo(bad)
                    if bad == "saves/link":
                        entry.external_attr = 0o120777 << 16
                    archive.writestr(entry, b"changed")
                sha = hashlib.sha256(original.file.read_bytes()).hexdigest()
                target = original.file.with_name(original.file.name.replace(original.digest, sha))
                original.file.rename(target)
                with self.assertRaises(ValueError):
                    backups.restore(self.paths, backups._describe(target))
                target.unlink()
        self.assertEqual(self.file.read_bytes(), b"first")
        self.assertFalse((self.paths.data / "escape").exists())

    def test_symlinks_hardlinks_and_unsafe_overlaps(self):
        self.put(self.file)
        extra = self.put(self.home / "private", b"private")
        (self.saves / "alias").symlink_to(extra)
        with self.assertRaises(ValueError):
            backups.create(self.paths)
        with self.assertRaises(ValueError):
            backups.before_update(self.paths, "xenia-edge")
        (self.saves / "alias").unlink()
        os.link(extra, self.saves / "hardlink")
        with self.assertRaises(ValueError):
            backups.create(self.paths)
        self.paths.roms.mkdir()
        for folder in (self.paths.config, self.paths.roms, self.paths.saves):
            with self.assertRaises(ValueError):
                backups.save_preferences(self.paths, backups.Preferences(directory=folder))
        (self.drive / "alias").symlink_to(self.home)
        with self.assertRaises(ValueError):
            backups.save_preferences(self.paths, backups.Preferences(directory=self.drive / "alias"))

    def test_symlink_at_destination_cannot_redirect_restored_file(self):
        self.put(self.file)
        item = backups.create(self.paths)
        extra = self.put(self.home / "external-file", b"keep")
        self.file.unlink()
        self.file.symlink_to(extra)
        with self.assertRaises(ValueError):
            backups.restore(self.paths, item)
        self.assertEqual(extra.read_bytes(), b"keep")

    def test_restore_rolls_back_after_second_file_fails(self):
        a = self.put(self.saves / "a")
        b = self.put(self.saves / "b")
        item = backups.create(self.paths)
        self.put(a, b"A")
        self.put(b, b"B")
        replace_file = os.replace

        def fail(src, dest, *args, **kwargs):
            if dest == b:
                raise OSError("test failure")
            return replace_file(src, dest, *args, **kwargs)

        with patch.object(os, "replace", side_effect=fail), self.assertRaises(OSError):
            backups.restore(self.paths, item)
        self.assertEqual((a.read_bytes(), b.read_bytes()), (b"A", b"B"))
        self.assertFalse(list(self.saves.glob(".restore-*")))
        self.assertEqual(backups.snapshots(self.paths)[0].reason, "safety")

    def test_busy_game_settings_or_library_prevent_manual_backup_and_restore(self):
        self.put(self.file)
        item = backups.create(self.paths)
        for lock in (profile_session(self.paths, "xenia-canary", editing=False),
                     profile_session(self.paths, "retroarch", editing=True),
                     _lock(self.paths.state / "emulator-library.lock", shared=True)):
            with lock:
                with self.assertRaises(backups.BackupError):
                    backups.create(self.paths)
                with self.assertRaises(backups.BackupError):
                    backups.restore(self.paths, item)

    def test_low_space_and_storage_removal_keep_previous_backups(self):
        self.put(self.file)
        self.custom()
        item = backups.create(self.paths)
        with patch.object(backups.shutil, "disk_usage") as usage:
            usage.return_value.free = 1
            with self.assertRaises(ValueError):
                backups.create(self.paths)
        self.assertEqual(backups.snapshots(self.paths), [item])
        self.drive.rename(self.home / "detached")
        with self.assertRaises(ValueError):
            backups.create(self.paths)
        self.assertFalse(self.drive.exists())

    def test_unavailable_backup_prevents_real_switch_and_manual_opt_out_allows_it(self):
        self.put(self.file)
        self.custom()
        target = self.put(self.paths.data / "providers/xenia/Edge.AppImage", elf(appimage=True, symbols=False) + b"xenia-edge")
        target.chmod(0o700)
        source = self.put(self.home / "update", target.read_bytes() + b"update")
        args = (self.paths, "xenia-edge", target, source, checksum(target.read_bytes()), checksum(source.read_bytes()))
        self.enterContext(patch.object(imports, "_provider_metadata", side_effect=metadata))
        self.enterContext(patch.object(emulator_install, "_check_payload"))
        self.drive.rename(self.home / "detached")
        with self.assertRaises(emulator_install.BackupFailed):
            emulator_install.install(*args)
        self.assertEqual(checksum(target.read_bytes()), args[-2])
        backups.save_preferences(self.paths, backups.Preferences(automatic=False))
        emulator_install.install(*args)
        self.assertEqual(target.read_bytes(), source.read_bytes())
        self.assertEqual(self.file.read_bytes(), b"first")

    def test_first_switch_only_backed_up_through_host_service_even_if_automatic_off(self):
        self.put(self.file)
        self.put(self.edge, b'[Profiles]\nlogged_profile_slot_0_xuid = "E000000000000001"\n')
        backups.save_preferences(self.paths, backups.Preferences(directory=self.drive, automatic=False))
        with update_service(self.env, paths=self.paths, config={}, lifecycle=LibraryExit()) as d:
            self.assertIsNotNone(d)
            env = {"EMBERCADE_UPDATE_SOCKET": str(d / "command"), "EMBERCADE_HOST_DATA_ROOT": str(self.paths.data)}
            with patch.dict(os.environ, env):
                for provider in ("xenia-canary", "xenia-edge", "xenia-canary"):
                    with profile_session(self.paths, provider, editing=False):
                        backups.prepare_xenia_session(self.paths, provider, env)
        items = backups.snapshots(self.paths)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].reason, "switch")
        self.assertEqual(items[0].file.parent.parent, self.drive)
        self.assertIn(b"E000000000000001", self.canary.read_bytes())
        self.assertEqual(self.file.read_bytes(), b"first")

    def test_failed_first_switch_cannot_be_bypassed_on_retry(self):
        self.put(self.file)
        for _ in range(2):
            with self.assertRaises(backups.BackupError):
                backups.prepare_xenia_session(self.paths, "xenia-canary", {"EMBERCADE_HOST_DATA_ROOT": "set"})
        self.assertFalse(self.canary.exists())
        self.assertEqual(self.file.read_bytes(), b"first")
        backups.prepare_xenia_session(self.paths, "xenia-canary", self.env)
        self.assertEqual(backups.snapshots(self.paths)[0].reason, "switch")

    def test_restore_oldest_safety_copy_when_limit_reached(self):
        self.custom()
        self.put(self.file)
        manual = backups.create(self.paths)
        for value in (b"second", b"third", b"fourth"):
            self.put(self.file, value)
            backups.restore(self.paths, manual)
        safety = [s for s in backups.snapshots(self.paths) if s.reason == "safety"]
        self.assertEqual(len(safety), 3)
        with patch.object(backups, "_replace", side_effect=OSError()), self.assertRaises(OSError):
            backups.restore(self.paths, safety[-1])
        self.assertTrue(safety[-1].file.exists())
        backups.restore(self.paths, safety[-1])
        self.assertEqual(self.file.read_bytes(), b"second")
        self.assertEqual(sum(s.reason == "safety" for s in backups.snapshots(self.paths)), 3)

    def test_game_choices_round_trip_while_current_retroachievements_settings_remain_local(self):
        old = b'global.retroachievements.username=old\n'
        selection = b'xbox360.emulator=xenia-canary\n'
        current = b'global.retroachievements.username=new\nglobal.retroachievements.password=local\n'
        self.put(self.paths.batocera_conf, old + selection)
        item = backups.create(self.paths, "settings")
        self.put(self.paths.batocera_conf, current + b'xbox360.emulator=xenia-edge\n')
        backups.restore(self.paths, item)
        self.assertIn(selection, self.paths.batocera_conf.read_bytes())
        self.assertIn(current, self.paths.batocera_conf.read_bytes())
        for snapshot in backups.snapshots(self.paths):
            with zipfile.ZipFile(snapshot.file) as archive:
                self.assertNotIn(b"retroachievements", archive.read("batocera/batocera.conf"))

    def test_empty_mount_point_does_not_replace_offline_backup_drive(self):
        self.custom()
        self.put(self.file)
        self.drive.rename(self.home / "offline")
        self.drive.mkdir()
        with self.assertRaises(ValueError):
            backups.before_update(self.paths, "xenia-edge")
        self.assertEqual(list(self.drive.iterdir()), [])

    def test_graphics_comment_is_not_a_credential(self):
        option = b"occlusion_query_viz = true # visibility tests for draws with a VIZ token. VIZ is the 360's version"
        self.put(self.edge, option)
        self.put(self.canary, option + b"\naccess_token=1234\n")
        item = backups.before_update(self.paths, "xenia-canary")
        with zipfile.ZipFile(item.file) as archive:
            self.assertEqual(archive.namelist(), ["Xenia/xenia-edge.config.toml"])
            self.assertEqual(archive.read(archive.namelist()[0]), option)
