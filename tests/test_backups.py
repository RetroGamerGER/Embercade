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
