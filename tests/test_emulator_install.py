"""Filesystem tests for the managed-provider transaction. No emulator runs."""
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import json
import os
import struct
import subprocess
import unittest
from unittest.mock import patch

from embercade import emulator_install as install, imports, update_starter
from embercade.emulator_settings import profile_session
from embercade.paths import EmbercadePaths
from tests.test_imports import elf, XENIA_METADATA


EDGE = "xenia-edge"
PS4 = "shadps4"


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def metadata(stream, _size, _provider=EDGE):
    stream.seek(0)
    data = stream.read().lower()
    if b"xenia-canary" in data:
        return {"Name": "Xenia Canary", "Exec": "xenia_canary", "StartupWMClass": "xenia_canary"}
    if b"shadps4" in data:
        return {"Name": "shadPS4", "Exec": "shadps4", "StartupWMClass": "shadps4;"}
    return XENIA_METADATA


class Interrupted(BaseException):
    """Simulated process death, bypassing normal exception handlers."""


class EmulatorPayloadTests(unittest.TestCase):
    def setUp(self):
        executable = bytearray(elf(symbols=False))
        struct.pack_into("<Q", executable, 24, 64)  # executable entry
        struct.pack_into("<H", executable, 52, 64)  # ELF header size
        self.payload = bytes(executable)

    def test_existing_readelf_inventory_with_host_and_bundled_libraries(self):
        seen = []

        def commands(command, **options):
            self.assertEqual(options["env"]["LC_ALL"], "C")
            self.assertIn("timeout", options)
            if command[0] == "readelf":
                self.assertEqual(command[1], "-d")
                self.assertEqual(Path(command[2]).read_bytes(), self.payload)
                self.assertEqual(options["pass_fds"], (int(Path(command[2]).name),))
                output = "(NEEDED) Shared library: [liba.so.1]\n(NEEDED) Shared library: [libb.so.2]"
            else:
                self.assertEqual(command, ["ldconfig", "-p"])
                output = f"liba.so.1 (libc6,x86-64) => {Path(__file__).absolute()}"
            return subprocess.CompletedProcess(command, 0, output, "")

        def member(_stream, _size, name, **options):
            seen.append(name)
            self.assertGreater(options["limit"], 0)
            return self.payload

        with Path(__file__).open("rb") as stream, patch.object(subprocess, "run", commands), \
                patch.object(imports, "_appimage_read", member):
            install._check_payload(stream, PS4)
        self.assertEqual(seen, ["usr/bin/shadps4", "usr/lib/libb.so.2"])

    def test_malformed_wrong_architecture_and_non_executable_segment(self):
        invalid = [b"", self.payload[:110]]
        for offset, field, value in ((18, "H", 183), (16, "H", 1), (64 + 4, "I", 4),
                                     (64 + 32, "Q", 1 << 30), (64 + 40, "Q", 0)):
            payload = bytearray(self.payload)
            struct.pack_into("<" + field, payload, offset, value)
            invalid.append(bytes(payload))
        for bad in invalid:
            with self.assertRaises(install.InstallError):
                install._validate_executable(bad)

    def test_missing_direct_library_fails_before_switch(self):
        def member(_stream, _size, name, **_options):
            if name == "usr/bin/xenia_edge":
                return self.payload
            raise imports.ImportError("No matching member")

        with Path(__file__).open("rb") as stream, patch.object(imports, "_appimage_read", member), \
                patch.object(install, "direct_elf_sonames", return_value=(("libmissing.so.1",), None)), \
                patch.object(install, "_host_libraries", return_value=set()), self.assertRaises(install.InstallError):
            install._check_payload(stream, EDGE)


class EmulatorInstallTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.paths = EmbercadePaths.from_environment({"HOME": temp.name})
        self.start = elf(appimage=True, symbols=False)
        self.target = self.create(EDGE, "Legacy Edge.AppImage")
        self.source = self.root / "Download (new).AppImage"
        self.source.write_bytes(self.start + b"update")
        self.source.chmod(0o600)
        self.backups = self.paths.data / "provider-backups" / EDGE
        self.enterContext(patch.object(imports, "_provider_metadata", side_effect=metadata))
        self.preflight = self.enterContext(patch.object(install, "_check_payload"))

    def create(self, key, name):
        path = self.paths.data / "providers" / imports.KNOWN_APPIMAGES[key][0] / name
        path.parent.mkdir(mode=0o700, parents=True)
        path.write_bytes(self.start + key.encode())
        path.chmod(0o700)
        return path

    def change(self, target=None, source=None):
        target = target or self.target
        source = source or self.source
        install.install(self.paths, EDGE, target, source,
                        checksum(target.read_bytes()), checksum(source.read_bytes()))

    def test_both_providers_backup_and_restore_without_touching_setup_or_download(self):
        marker = self.paths.saves / "keep"
        marker.parent.mkdir()
        marker.write_bytes(b"untouched")
        for key, target in [(EDGE, self.target), (PS4, self.create(PS4, "shadps4.AppImage"))]:
            with self.subTest(key=key):
                before = target.read_bytes()
                other = before + b"upgrade"
                self.source.write_bytes(other)
                original = self.source.stat()
                self.assertTrue(install.managed(self.paths, key, target))
                install.install(self.paths, key, target, self.source, checksum(before), checksum(other))
                self.assertEqual(list(target.parent.iterdir()), [target])
                self.assertEqual(target.read_bytes(), other)
                self.assertEqual(target.stat().st_mode & 0o777, 0o700)
                self.assertEqual(install.backup_digest(self.paths, key), checksum(before))
                self.preflight.assert_called_once()
                install.restore(self.paths, key, target, checksum(other))
                self.preflight.assert_called_once()
                self.preflight.reset_mock()
                self.assertEqual(target.read_bytes(), before)
                self.assertEqual(install.backup_digest(self.paths, key), "")
                self.assertEqual(self.source.read_bytes(), other)
                self.assertEqual(self.source.stat().st_mtime_ns, original.st_mtime_ns)
                self.assertEqual(self.source.stat().st_mode, original.st_mode)
                self.assertEqual(marker.read_bytes(), b"untouched")

    def test_next_install_rotates_one_backup_and_identical_install_preserves_it(self):
        self.change()
        prior = install.sha256(self.target)
        self.source.write_bytes(self.start + b"second")
        self.change()
        self.change()
        self.assertEqual(install.backup_digest(self.paths, EDGE), prior)
        self.assertEqual(len(list(self.backups.glob("*.AppImage"))), 1)
        install.restore(self.paths, EDGE, self.target, install.sha256(self.target))
        self.assertEqual(install.sha256(self.target), prior)
        with self.assertRaises(install.InstallError):
            install.restore(self.paths, EDGE, self.target, prior)

    def test_recover_is_read_only_without_journal(self):
        with patch.object(install, "profile_session", side_effect=AssertionError):
            install.recover(self.paths, EDGE, self.target)
        self.assertFalse(self.paths.state.exists())
        self.assertFalse(self.backups.exists())

    def test_refuse_new_installs_other_providers_and_external_paths(self):
        for key, target in [(EDGE, self.root / "unknown.AppImage"), (EDGE, self.source),
                            ("xenia-canary", self.target), (PS4, self.target),
                            (EDGE, self.target.parent / ".." / "xenia" / self.target.name)]:
            with self.subTest(key=key, target=target):
                self.assertFalse(install.managed(self.paths, key, target))
                with self.assertRaises(install.InstallError):
                    install.install(self.paths, key, target, self.source, "0" * 64, "1" * 64)
        self.assertFalse(self.backups.exists())

    def test_refuse_symlink_hardlink_ambiguous_and_non_executable(self):
        alias = self.root / "original"
        self.target.rename(alias)
        for link in (self.target.symlink_to, self.target.hardlink_to):
            link(alias)
            self.assertFalse(install.managed(self.paths, EDGE, self.target))
            with self.assertRaises(install.InstallError):
                self.change()
            self.target.unlink()
        alias.rename(self.target)
        second = self.target.parent / "other.APPIMAGE"
        second.touch()
        self.assertFalse(install.managed(self.paths, EDGE, self.target))
        second.unlink()
        self.target.chmod(0o600)
        self.assertFalse(install.managed(self.paths, EDGE, self.target))

    def test_refuse_symlinked_provider_parent_and_source(self):
        alias = self.root / "aliased"
        alias.symlink_to(self.source)
        with self.assertRaises(install.InstallError):
            self.change(source=alias)
        with self.assertRaises(install.InstallError):
            install.sha256(alias)
        alias.unlink()
        self.target.parent.rename(alias)
        self.target.parent.symlink_to(alias, target_is_directory=True)
        with self.assertRaises(install.InstallError):
            self.change()
        self.assertEqual(self.target.read_bytes(), self.start + EDGE.encode())

    def test_refuse_redirected_state_backup_or_session_lock(self):
        for directory in (self.paths.state, self.paths.state / "emulator-sessions", self.backups.parent):
            with self.subTest(directory=directory):
                external = self.root / "external"
                external.mkdir(exist_ok=True)
                directory.parent.mkdir(exist_ok=True, parents=True)
                directory.symlink_to(external, target_is_directory=True)
                with self.assertRaises(install.InstallError):
                    self.change()
                self.assertFalse(list(external.iterdir()))
                directory.unlink()

    def test_refuse_redirected_backup_and_receipt(self):
        self.backups.mkdir(parents=True)
        original = self.target.read_bytes()
        for name in ("previous.AppImage", "previous.json", "pending.json"):
            with self.subTest(name=name):
                artifact = self.backups / name
                artifact.symlink_to(self.source)
                with self.assertRaises(install.InstallError):
                    self.change()
                self.assertTrue(artifact.is_symlink())
                artifact.unlink()
                self.assertEqual(self.target.read_bytes(), original)
                self.assertEqual(self.source.read_bytes(), self.start + b"update")

    def test_overlapping_collections_and_package_paths_not_writable(self):
        with patch.dict(os.environ, {"APPDIR": str(self.paths.data)}):
            with self.assertRaises(install.InstallError):
                self.change()
        self.paths = EmbercadePaths.from_environment(
            {"HOME": str(self.root), "EMBERCADE_ROMS_ROOT": str(self.target.parent)})
        with self.assertRaises(install.InstallError):
            self.change()
        self.assertFalse(self.backups.exists())

    def test_game_settings_or_library_in_use(self):
        for provider in (EDGE, PS4, "dolphin"):
            for editing in (False, True):
                with self.subTest(provider=provider, editing=editing):
                    with profile_session(self.paths, provider, editing=editing):
                        with self.assertRaises(install.Busy):
                            self.change()
        with update_starter._lock(self.paths.state / "emulator-library.lock", shared=True):
            with self.assertRaises(install.Busy):
                self.change()
        self.assertFalse(self.backups.exists())
        self.change()
        with profile_session(self.paths, EDGE, editing=True):
            with self.assertRaises(install.Busy):
                install.restore(self.paths, EDGE, self.target, install.sha256(self.target))

    def test_reject_stale_hash_wrong_product_invalid_executable_and_truncated_download(self):
        original = self.target.read_bytes()
        new = self.source.read_bytes()
        for before, after in [("0" * 64, checksum(new)), (checksum(original), "1" * 64),
                              ("", ""), ("not a hash", "1" * 64)]:
            with self.assertRaises(install.InstallError):
                install.install(self.paths, EDGE, self.target, self.source, before, after)
        for data in (b"truncated", self.start + b"shadPS4"):
            self.source.write_bytes(data)
            with self.assertRaises(install.InstallError):
                self.change()
        self.assertEqual(self.target.read_bytes(), original)
        self.assertFalse(list(self.backups.iterdir()))
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])
        self.target.write_bytes(b"invalid previous installation")
        self.source.write_bytes(new)
        with self.assertRaises(install.InstallError):
            self.change()

    def test_reject_tampered_backup_or_later_external_change(self):
        self.change()
        active = self.target.read_bytes()
        backup = self.backups / "previous.AppImage"
        original = backup.read_bytes()
        backup.write_bytes(b"corrupt")
        self.assertEqual(install.backup_digest(self.paths, EDGE), "")
        with self.assertRaises(install.InstallError):
            install.restore(self.paths, EDGE, self.target, checksum(active))
        self.assertEqual(self.target.read_bytes(), active)
        backup.write_bytes(original)
        self.target.write_bytes(active + b"manual change")
        self.assertEqual(install.backup_digest(self.paths, EDGE), "")
        with self.assertRaises(install.InstallError):
            install.restore(self.paths, EDGE, self.target, checksum(active))
        self.assertEqual(self.target.read_bytes(), active + b"manual change")

    def interrupt(self, name, action):
        replace = os.replace

        def interrupted(src, dst, **options):
            replace(src, dst, **options)
            if dst == name:
                raise Interrupted

        with patch.object(os, "replace", interrupted), self.assertRaises(Interrupted):
            action()

    def test_recovery_before_switch_keeps_older_backup_and_drops_partial_files(self):
        original = install.sha256(self.target)
        self.change()
        self.source.write_bytes(self.start + b"next release")
        with patch.object(install, "_stage", side_effect=Interrupted), self.assertRaises(Interrupted):
            self.change()
        install.recover(self.paths, EDGE, self.target)
        self.assertEqual(install.backup_digest(self.paths, EDGE), original)
        self.assertEqual(self.target.read_bytes(), self.start + b"update")
        self.assertFalse((self.backups / "pending.json").exists())

    def test_recover_after_rename_at_each_publication_boundary(self):
        for boundary in (self.target.name, "previous.AppImage", "previous.json"):
            with self.subTest(boundary=boundary):
                before = self.target.read_bytes()
                self.interrupt(boundary, self.change)
                self.assertEqual(self.target.read_bytes(), self.source.read_bytes())
                with profile_session(self.paths, EDGE, editing=True):
                    with self.assertRaises(install.Busy):
                        install.recover(self.paths, EDGE, self.target)
                install.recover(self.paths, EDGE, self.target)
                self.assertEqual(install.backup_digest(self.paths, EDGE), checksum(before))
                self.interrupt(self.target.name, lambda: install.restore(
                    self.paths, EDGE, self.target, install.sha256(self.target)))
                install.recover(self.paths, EDGE, self.target)
                install.recover(self.paths, EDGE, self.target)
                self.assertEqual(self.target.read_bytes(), before)
                self.assertEqual(install.backup_digest(self.paths, EDGE), "")
                self.assertFalse(list(self.backups.iterdir()))

    def test_journal_never_writes_to_a_foreign_path_or_undoes_subsequent_changes(self):
        self.interrupt(self.target.name, self.change)
        journal = self.backups / "pending.json"
        record = json.loads(journal.read_text())
        for field in ("token", "name"):
            journal.write_text(json.dumps({**record, field: str(self.source)}))
            with self.assertRaises(install.InstallError):
                install.recover(self.paths, EDGE, self.target)
            self.assertEqual(self.source.read_bytes(), self.start + b"update")
        journal.write_text(json.dumps(record))
        self.target.write_bytes(b"later edit")
        with self.assertRaises(install.InstallError):
            install.recover(self.paths, EDGE, self.target)
        self.assertEqual(self.target.read_bytes(), b"later edit")
        self.assertTrue(journal.exists())

    def test_disk_failure_keeps_previous_installation_and_backup(self):
        self.change()
        previous = install.backup_digest(self.paths, EDGE)
        active = self.target.read_bytes()
        self.source.write_bytes(self.start + b"next release")
        stage = install._stage

        def fail_second(*args):
            stamp = stage(*args)
            if args[-1] == checksum(active):
                raise OSError("no space")
            return stamp

        with patch.object(install, "_stage", fail_second), self.assertRaises(install.InstallError):
            self.change()
        self.assertEqual(self.target.read_bytes(), active)
        self.assertEqual(install.backup_digest(self.paths, EDGE), previous)
        self.assertFalse((self.backups / "pending.json").exists())
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_payload_failure_preserves_working_copy(self):
        original = self.target.read_bytes()
        self.preflight.side_effect = install.InstallError("Invalid executable")
        with self.assertRaises(install.InstallError):
            self.change()
        self.assertEqual(self.target.read_bytes(), original)
        self.assertFalse(list(self.backups.iterdir()))
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_no_space_before_copy_leaves_no_temporary_files(self):
        with patch.object(os, "fstatvfs") as check:
            check.return_value.f_bavail = 0
            check.return_value.f_frsize = 4096
            with self.assertRaises(install.InstallError):
                self.change()
        self.assertFalse(list(self.backups.iterdir()))
        self.assertEqual(self.target.read_bytes(), self.start + EDGE.encode())

    def test_change_during_final_staging_cannot_replace_the_later_edit(self):
        stage = install._stage
        expected = install.sha256(self.target)

        def intervene(*args):
            stamp = stage(*args)
            if args[-1] == expected:
                self.target.write_bytes(b"manually replaced")
            return stamp

        with patch.object(install, "_stage", intervene), self.assertRaises(install.InstallError):
            self.change()
        self.assertEqual(self.target.read_bytes(), b"manually replaced")
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])
        self.assertFalse(list(self.backups.iterdir()))

    def test_backup_changes_before_switch_keep_active_version(self):
        stage = install._stage
        expected = install.sha256(self.target)

        def intervene(*args):
            stamp = stage(*args)
            if args[-1] == expected:
                (self.backups / args[1]).write_bytes(b"damaged")
            return stamp

        with patch.object(install, "_stage", intervene), self.assertRaises(install.InstallError):
            self.change()
        self.assertEqual(install.sha256(self.target), expected)
        self.assertFalse(list(self.backups.iterdir()))
