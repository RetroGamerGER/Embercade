from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import fcntl
import hashlib
import os
import json
import shutil
import unittest

from embercade import steam
from embercade.cli import main
from embercade.version import FRONTEND_PRODUCT_LABEL


class SteamIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name) / "User with spaces"
        self.env = {"HOME": str(self.home), "PATH": ""}
        self.paths = steam.UserInstallPaths.from_environment(self.env)
        binary = self.paths.prefix / "bin/embercade"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"#!/bin/sh\n")
        binary.chmod(0o755)
        self.paths.launcher.parent.mkdir(parents=True)
        self.paths.launcher.symlink_to(binary)
        self.branding = self.paths.prefix / "share/embercade/resources/branding"
        for relative, content in (
            ("icon/embercade-512.png", b"icon"),
            ("steam/embercade-grid-900x1800.jpg", b"portrait"),
            ("splash/embercade-splash-3840x2160.jpg", b"landscape"),
        ):
            path = self.branding / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        (self.branding / "steam/embercade-hero.jpg").symlink_to("../splash/embercade-splash-3840x2160.jpg")
        self.profile = self.home / ".local/share/Steam/userdata/42/config"
        self.profile.mkdir(parents=True)
        self.file = self.profile / "shortcuts.vdf"

    def register(self, **kwargs):
        return steam.register(self.profile, environment=self.env, running=lambda: False, **kwargs)

    def entries(self):
        return steam.parse_vdf(self.file.read_bytes())[0].value

    def existing(self, *, appid=4059814080, exe=None, name="Embercade", key="0"):
        return steam._node(key, tuple(steam._node(k, v) for k, v in {
            "appid": appid, "AppName": name, "Exe": exe or f'"{self.paths.launcher}"',
            "StartDir": '"/old path"', "icon": "old-icon",
            "LaunchOptions": "start --windowed", "tags": (steam._node("0", "Favorite"),),
            "LastPlayTime": 100,
        }.items()))

    def write_entries(self, *entries):
        self.file.write_bytes(steam._node("shortcuts", tuple(entries)).raw + b"\x08")

    def tree(self):
        return {str(p.relative_to(self.home)): p.read_bytes() for p in self.home.rglob("*") if p.is_file()}

    def test_no_steam_profile_is_optional_and_makes_no_changes(self):
        self.profile.rmdir()
        before = self.tree()
        output = StringIO()
        result = steam.offer_integration(environment=self.env, output=output, input_function=lambda _: self.fail("unexpected prompt"))
        self.assertIsNone(result)
        self.assertIn("no initialized Steam profile", output.getvalue())
        self.assertEqual(before, self.tree())

    def test_declining_makes_no_changes(self):
        before = self.tree()
        result = steam.offer_integration(environment=self.env, output=StringIO(), input_function=lambda _: "n")
        self.assertIsNone(result)
        self.assertEqual(before, self.tree())

    def test_first_shortcut_uses_installed_launcher_and_expected_artwork(self):
        result = self.register()
        fields = steam._fields(self.entries()[0].value)
        self.assertTrue(result.created)
        self.assertEqual(steam._text(fields, "exe"), f'"{self.paths.launcher}"')
        self.assertEqual(steam._text(fields, "launchoptions"), "")
        self.assertEqual(result.appid, steam.shortcut_id(f'"{self.paths.launcher}"'))
        grid = self.profile / "grid"
        self.assertEqual((grid / f"{result.appid}p.jpg").read_bytes(), b"portrait")
        for suffix in ("", "_hero", "_logo"):
            self.assertEqual((grid / f"{result.appid}{suffix}.jpg").read_bytes(), b"landscape")
        self.assertEqual((grid / f"{result.appid}_icon.png").read_bytes(), b"icon")
        self.assertEqual(steam._text(fields, "icon"), str(grid / f"{result.appid}_icon.png"))
        self.assertTrue((result.backup / "restore.json").is_file())

    def test_repeat_is_byte_identical_no_duplicate_or_new_backup(self):
        first = self.register()
        before = self.tree()
        second = self.register()
        self.assertFalse(second.created)
        self.assertFalse(second.changed)
        self.assertIsNone(second.backup)
        self.assertEqual(first.appid, second.appid)
        self.assertEqual(len(self.entries()), 1)
        self.assertEqual(self.tree(), before)

    def appimage_environment(self):
        image = self.home / "Applications/Embercade.AppImage"
        image.parent.mkdir(parents=True)
        image.write_bytes(b"\x7fELF\x02\x01\x01\x00AI\x02" + b"\x00" * 5)
        image.chmod(0o755)
        appdir = self.home / "mount"
        prefix = appdir / "usr"
        shutil.copytree(self.paths.prefix, prefix)
        return {**self.env, "EMBERCADE_APPIMAGE": "1", "APPIMAGE": str(image),
                "APPDIR": str(appdir), "EMBERCADE_PREFIX": str(prefix)}

    def test_appimage_retargets_existing_identity_only_when_explicit(self):
        self.write_entries(self.existing())
        env = self.appimage_environment()
        with self.assertRaisesRegex(steam.SteamError, "another executable"):
            steam.register(self.profile, environment=env, running=lambda: False)
        result = steam.register(self.profile, environment=env, running=lambda: False, replace_existing=True)
        fields = steam._fields(self.entries()[0].value)
        self.assertEqual(result.appid, 4059814080)
        self.assertEqual(len(self.entries()), 1)
        self.assertEqual(steam._text(fields, "exe"), f'"{env["APPIMAGE"]}"')
        self.assertEqual(steam._text(fields, "appname"), FRONTEND_PRODUCT_LABEL)
        self.assertEqual(steam._text(fields, "launchoptions"), "start --windowed")
        self.assertFalse(steam.register(self.profile, environment=env, running=lambda: False).changed)
        restored = self.register(replace_existing=True)
        self.assertEqual(restored.appid, result.appid)
        self.assertEqual(steam._text(steam._fields(self.entries()[0].value), "exe"), f'"{self.paths.launcher}"')

    def test_managed_appimage_registration_moves_only_the_approved_steam_entry_to_the_starter(self):
        from embercade.desktop_integration import integrate
        from embercade.update_starter import IMAGE, KEY, STARTER

        env = self.appimage_environment()
        self.write_entries(self.existing(exe=f'"{env["APPIMAGE"]}"'))
        public_key = Path(env["APPDIR"]) / KEY
        public_key.write_bytes(b"-----BEGIN PUBLIC KEY-----\nMCowBQYDK2VwAyEA" +
                               b"A" * 43 + b"=\n-----END PUBLIC KEY-----\n")
        result = integrate(env)
        target = self.paths.data_root / "application"
        self.assertEqual(result["launcher"], str(target / STARTER))
        env["APPIMAGE"] = str(target / IMAGE)
        before = self.tree()
        with self.assertRaisesRegex(steam.SteamError, "another executable"):
            steam.register(self.profile, environment=env, running=lambda: False)
        self.assertEqual(self.tree(), before)
        registered = steam.register(self.profile, environment=env, running=lambda: False, replace_existing=True)
        self.assertEqual(registered.appid, 4059814080)
        self.assertEqual(len(self.entries()), 1)
        fields = steam._fields(self.entries()[0].value)
        self.assertEqual(steam._text(fields, "exe"), f'"{target / STARTER}"')
        self.assertEqual(steam._text(fields, "launchoptions"), "start --windowed")
        self.assertFalse(steam.register(self.profile, environment=env, running=lambda: False).changed)

    def test_extracted_appdir_cannot_register_transient_mount(self):
        env = self.appimage_environment()
        del env["APPIMAGE"]
        before = self.tree()
        with self.assertRaisesRegex(steam.SteamError, "mounted"):
            steam.register(self.profile, environment=env, running=lambda: False)
        self.assertEqual(self.tree(), before)

    def test_appimage_wrong_root_fails_without_writes(self):
        env = self.appimage_environment()
        env["EMBERCADE_PREFIX"] = str(self.paths.prefix)
        before = self.tree()
        with self.assertRaisesRegex(steam.SteamError, "root"):
            steam.register(self.profile, environment=env, running=lambda: False)
        self.assertEqual(self.tree(), before)

    def test_appimage_symlink_is_not_registered(self):
        env = self.appimage_environment()
        alias = self.home / "alias.AppImage"
        alias.symlink_to(env["APPIMAGE"])
        env["APPIMAGE"] = str(alias)
        with self.assertRaisesRegex(steam.SteamError, "user-owned"):
            steam.register(self.profile, environment=env, running=lambda: False)

    def test_legacy_product_name_upgrade_preserves_appid_and_is_idempotent(self):
        self.write_entries(self.existing(name="Embercade 0.5"))
        result = self.register()
        self.assertEqual(result.appid, 4059814080)
        self.assertEqual(steam._text(steam._fields(self.entries()[0].value), "appname"), FRONTEND_PRODUCT_LABEL)
        self.assertFalse(self.register().changed)

    def test_target_status_only_reads_saved_shortcuts_even_with_steam_running(self):
        target = self.paths.data_root / "application/embercade-start"
        with patch.object(steam, "steam_running", return_value=True) as running, \
                patch.object(steam, "_atomic_write", side_effect=AssertionError("unexpected write")):
            self.assertEqual(steam.steam_target_status(self.env, target), "")
            self.assertFalse(self.file.exists())
            self.write_entries(self.existing(name="Other", exe='"/games/Other.AppImage"'))
            self.assertEqual(steam.steam_target_status(self.env, target), "")
            for exe, expected in (
                (f'"{target}"', ""), (str(target), ""),
                (f'"{self.paths.launcher}"', "different"),
                (f'"{target.parent}/Embercade.AppImage"', "different"),
                ('"~/Applications/Embercade/Embercade-1.0-x86_64.AppImage"', "different"),
                ('"/unknown/wrapper"', "ambiguous"),
            ):
                with self.subTest(exe=exe):
                    self.write_entries(self.existing(name="EMBERCADE 1.0", exe=exe))
                    before = self.tree()
                    self.assertEqual(steam.steam_target_status(self.env, target), expected)
                    self.assertEqual(self.tree(), before)
            running.assert_not_called()

    def test_versioned_shortcuts_need_explicit_replacement_and_keep_steam_identity(self):
        for title, image in (
            ("EMBERCADE 1.0.4", "Embercade-1.0.4-x86_64.AppImage"),
            ("Embercade-1.0-x86_64.AppImage", "Embercade-1.0-x86_64.AppImage"),
            ("Embercade-1.0.3-x86_64", "Embercade.AppImage"),
            ("Embercade.AppImage", "Embercade.AppImage"),
        ):
            with self.subTest(title=title):
                old = self.home / "Applications/Embercade" / image
                self.write_entries(self.existing(name=title, exe=f'"{old}"'))
                before = self.tree()
                self.assertEqual(steam.steam_target_status(self.env, self.paths.launcher), "different")
                with self.assertRaisesRegex(steam.SteamError, "replace-existing"):
                    self.register()
                self.assertEqual(self.tree(), before)
                result = self.register(replace_existing=True)
                self.assertFalse(result.created)
                self.assertEqual(result.appid, 4059814080)
                self.assertEqual(len(self.entries()), 1)
                fields = steam._fields(self.entries()[0].value)
                self.assertEqual(steam._text(fields, "exe"), f'"{self.paths.launcher}"')
                self.assertEqual(steam._text(fields, "LaunchOptions"), "start --windowed")
                self.assertEqual(steam.steam_target_status(self.env, self.paths.launcher), "")

    def test_custom_steam_title_survives_registration_for_the_same_launcher(self):
        self.write_entries(self.existing(name="Wohnzimmer"))
        self.assertEqual(steam.steam_target_status(self.env, self.paths.launcher), "")
        self.register(replace_existing=True)
        self.assertEqual(len(self.entries()), 1)
        self.assertEqual(steam._text(steam._fields(self.entries()[0].value), "appname"), "Wohnzimmer")

    def test_unclear_title_or_executable_prevents_replacement_and_duplicates(self):
        for title, exe in (
            ("Wohnzimmer", '"/games/Embercade-1.0-x86_64.AppImage"'),
            ("Embercade 1.0.4 Beta", '"/games/Embercade.AppImage"'),
            ("Embercade 1.0.4", '"/games/Other.AppImage"'),
            ("Embercade", '"/games/Embercade.AppImage.bak"'),
            ("Embercade 1.0", '"/bin/bash" "/games/Embercade.AppImage"'),
            ("Wohnzimmer", "/bin/sh /games/Embercade.AppImage"),
        ):
            with self.subTest(title=title, exe=exe):
                self.write_entries(self.existing(name=title, exe=exe))
                before = self.tree()
                self.assertEqual(steam.steam_target_status(self.env, self.paths.launcher), "ambiguous")
                with self.assertRaises(steam.SteamError):
                    self.register(replace_existing=True)
                self.assertEqual(self.tree(), before)

    def test_target_status_checks_all_profiles_and_does_not_choose_between_entries(self):
        second = self.home / ".local/share/Steam/userdata/99/config"
        second.mkdir(parents=True)
        self.write_entries(self.existing())
        (second / "shortcuts.vdf").write_bytes(self.file.read_bytes())
        self.assertEqual(steam.steam_target_status(self.env, self.paths.launcher), "ambiguous")
        (second / "shortcuts.vdf").unlink()
        self.write_entries(self.existing(), self.existing(
            name="Embercade 1.0.3", exe='"/games/Embercade.AppImage"', key="1", appid=3000000000,
        ))
        before = self.tree()
        self.assertEqual(steam.steam_target_status(self.env, self.paths.launcher), "ambiguous")
        with self.assertRaisesRegex(steam.SteamError, "Multiple Embercade"):
            self.register(replace_existing=True)
        self.assertEqual(self.tree(), before)

    def test_target_status_reports_unreadable_data_without_blocking_installation(self):
        self.file.write_bytes(b"partial Steam write")
        before = self.tree()
        self.assertEqual(steam.steam_target_status(self.env, self.paths.launcher), "unreadable")
        with patch.object(steam, "discover_profiles", side_effect=PermissionError()):
            self.assertEqual(steam.steam_target_status(self.env, self.paths.launcher), "unreadable")
        self.assertEqual(self.tree(), before)
        self.write_entries(self.existing())
        with patch.object(steam, "_MAX_SHORTCUT_BYTES", 32):
            self.assertEqual(steam.steam_target_status(self.env, self.paths.launcher), "unreadable")

    def migration_fixture(self):
        self.running = self.enterContext(patch.object(steam, "steam_running", return_value=False))
        self.old = self.home / "Applications/Embercade/Embercade-1.0-x86_64.AppImage"
        self.starter = self.paths.data_root / "application/embercade-start"
        self.starter.parent.mkdir(parents=True)
        self.starter.write_bytes(b"#!/bin/sh\n")
        self.starter.chmod(0o755)
        self.write_entries(self.existing(exe=f'"{self.old}"'))

    def test_migration_only_rewrites_exe_and_startdir_and_is_idempotent(self):
        self.migration_fixture()
        foreign = self.existing(name="Other", exe='"/other"', key="7", appid=77)
        custom = self.existing(name="Mein Wohnzimmer", exe=f'"{self.old}"')
        self.write_entries(foreign, custom)
        self.file.chmod(0o640)
        grid = self.profile / "grid"
        grid.mkdir()
        artwork = grid / "4059814080p.jpg"
        artwork.write_bytes(b"personal artwork")
        original = self.file.read_bytes()
        before = self.tree()
        self.assertEqual(steam.steam_migration_status(self.env, self.old), "ready")
        self.assertEqual(self.tree(), before)
        backup = steam.migrate_shortcut(self.env, self.old)
        self.assertEqual(backup.read_bytes(), original)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        digest = hashlib.sha256(original).hexdigest()
        self.assertEqual(backup.with_suffix(".vdf.sha256").read_text(), f"{digest}  shortcuts.vdf\n")
        record, = json.loads((backup.parent / "restore.json").read_text())
        self.assertEqual(record["path"], str(self.file))
        self.assertEqual(record["mode"], 0o640)
        self.assertEqual(record["sha256"], digest)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o640)
        other, migrated = self.entries()
        self.assertEqual(other.raw, foreign.raw)
        fields = steam._fields(migrated.value)
        self.assertEqual(steam._text(fields, "exe"), f'"{self.starter}"')
        self.assertEqual(steam._text(fields, "startdir"), f'"{self.starter.parent}"')
        for field in custom.value:
            if field.key.casefold() not in ("exe", "startdir"):
                self.assertEqual(fields[field.key.casefold()].raw, field.raw)
        self.assertEqual(list(grid.iterdir()), [artwork])
        self.assertEqual(artwork.read_bytes(), b"personal artwork")
        after = self.tree()
        self.running.return_value = True
        self.assertEqual(steam.steam_migration_status(self.env, self.old), "")
        self.assertIsNone(steam.migrate_shortcut(self.env, self.old))
        self.assertEqual(self.tree(), after)

    def test_migration_accepts_classic_and_managed_image_targets(self):
        self.migration_fixture()
        for old in (self.paths.launcher, self.starter.parent / "Embercade.AppImage"):
            with self.subTest(old=old):
                self.write_entries(self.existing(exe=str(old)))
                backup = steam.migrate_shortcut(self.env, old)
                self.assertTrue(backup.is_file())
                self.assertEqual(steam.steam_target_status(self.env, self.starter), "")
                self.assertEqual(len(self.entries()), 1)

    def test_existing_embercade_registration_migrates_without_new_artwork(self):
        self.migration_fixture()
        self.file.unlink()
        registered = self.register()
        grid = self.profile / "grid"
        files = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in grid.iterdir()}
        self.assertEqual(steam.steam_migration_status(self.env, self.paths.launcher), "ready")
        steam.migrate_shortcut(self.env, self.paths.launcher)
        fields = steam._fields(self.entries()[0].value)
        self.assertEqual(steam._appid(fields), registered.appid)
        self.assertEqual(steam._text(fields, "exe"), f'"{self.starter}"')
        self.assertEqual({path: (path.read_bytes(), path.stat().st_mtime_ns) for path in grid.iterdir()}, files)

    def test_migration_never_adds_entries_or_artwork(self):
        self.migration_fixture()
        self.file.unlink()
        for existing in (False, True):
            if existing:
                self.write_entries(self.existing(name="Other", exe="/games/Other"))
            before = self.tree()
            self.assertEqual(steam.steam_migration_status(self.env, self.old), "")
            self.assertIsNone(steam.migrate_shortcut(self.env, self.old))
            self.assertEqual(self.tree(), before)

    def assert_migration_deferred(self, expected):
        before = self.tree()
        self.assertEqual(steam.steam_migration_status(self.env, self.old), expected)
        with self.assertRaises(steam.SteamError):
            steam.migrate_shortcut(self.env, self.old)
        self.assertEqual(self.tree(), before)

    def test_migration_rejects_modified_launch_semantics(self):
        self.migration_fixture()
        old = self.existing(exe=f'"{self.old}"')
        for key, value in (("LaunchOptions", "%command% -unsafe"), ("ShortcutPath", "extra"),
                           ("FlatpakAppID", "test"), ("Devkit", 1), ("StartDir", 2),
                           ("UnknownCommand", "/other/launcher")):
            with self.subTest(field=key):
                fields = tuple(field for field in old.value if field.key != key)
                self.write_entries(steam._node("0", (*fields, steam._node(key, value))))
                self.assert_migration_deferred("ambiguous")

    def test_migration_keeps_steam_originating_desktop_entry(self):
        self.migration_fixture()
        old = self.existing(exe=f'"{self.old}"')
        fields = tuple(field for field in old.value if field.key.casefold() != "shortcutpath")
        entry = steam._node("ShortcutPath", str(self.paths.desktop_entry))
        self.write_entries(steam._node("0", (*fields, entry)))
        self.assertEqual(steam.steam_migration_status(self.env, self.old), "ready")
        self.assertIsNotNone(steam.migrate_shortcut(self.env, self.old))
        self.assertIn(entry.raw, self.file.read_bytes())
        self.assertIn(f'"{self.starter}"'.encode(), self.file.read_bytes())

    def test_migration_requires_one_exact_native_match_across_accounts(self):
        self.migration_fixture()
        self.running.return_value = True
        self.assert_migration_deferred("running")
        self.running.return_value = False
        self.write_entries(self.existing(exe="/other/Embercade.AppImage"))
        self.assert_migration_deferred("different")
        self.write_entries(self.existing(exe=str(self.old)), self.existing(
            exe=str(self.starter), appid=7, key="1",
        ))
        self.assert_migration_deferred("ambiguous")
        self.write_entries(self.existing(exe=str(self.old)))
        second = self.home / ".local/share/Steam/userdata/99/config/shortcuts.vdf"
        second.parent.mkdir(parents=True)
        second.write_bytes(self.file.read_bytes())
        self.assert_migration_deferred("ambiguous")
        second.unlink()
        flatpak = self.home / ".var/app/com.valvesoftware.Steam/data/Steam/userdata/42/config"
        flatpak.mkdir(parents=True)
        self.file.rename(flatpak / "shortcuts.vdf")
        self.assert_migration_deferred("ambiguous")

    def test_migration_fails_closed_for_partial_and_symlinked_vdf_files(self):
        self.migration_fixture()
        external = self.home / "foreign.vdf"
        self.file.rename(external)
        self.file.symlink_to(external)
        self.assert_migration_deferred("unreadable")
        self.file.unlink()
        self.file.write_bytes(b"partial")
        self.assert_migration_deferred("unreadable")

    def test_migration_respects_registration_and_file_locks(self):
        self.migration_fixture()
        self.paths.state_root.mkdir(parents=True)
        for path in (self.paths.state_root / "steam-integration.lock", self.file):
            with self.subTest(path=path), path.open("a+b") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                before = self.tree()
                with self.assertRaises(steam.SteamError):
                    steam.migrate_shortcut(self.env, self.old)
                self.assertEqual(self.tree(), before)

    def test_migration_rechecks_steam_after_backup_before_publication(self):
        self.migration_fixture()
        original = self.file.read_bytes()
        self.running.side_effect = (False, False, True)
        with self.assertRaises(steam.SteamError):
            steam.migrate_shortcut(self.env, self.old)
        self.assertEqual(self.file.read_bytes(), original)
        self.assertEqual(list(self.profile.iterdir()), [self.file])

    def test_migration_does_not_overwrite_a_concurrent_save_or_failed_backup(self):
        self.migration_fixture()
        original = self.file.read_bytes()
        with patch.object(steam, "_migration_backup", side_effect=OSError("disk full")):
            with self.assertRaises(steam.SteamError):
                steam.migrate_shortcut(self.env, self.old)
        self.assertEqual(self.file.read_bytes(), original)
        backup = steam._migration_backup

        def concurrent_save(*args):
            result = backup(*args)
            self.file.write_bytes(b"changed by Steam")
            return result

        with patch.object(steam, "_migration_backup", side_effect=concurrent_save):
            with self.assertRaises(steam.SteamError):
                steam.migrate_shortcut(self.env, self.old)
        self.assertEqual(self.file.read_bytes(), b"changed by Steam")

    def test_migration_requires_the_installed_starter_before_publication(self):
        self.migration_fixture()
        original = self.file.read_bytes()
        self.starter.unlink()
        with self.assertRaises(steam.SteamError):
            steam.migrate_shortcut(self.env, self.old)
        self.assertEqual(self.file.read_bytes(), original)
        self.starter.symlink_to(self.paths.launcher)
        with self.assertRaises(steam.SteamError):
            steam.migrate_shortcut(self.env, self.old)
        self.assertEqual(self.file.read_bytes(), original)

    def test_migration_preserves_external_changes_immediately_after_publication(self):
        self.migration_fixture()
        original = self.file.read_bytes()
        write = steam._atomic_write

        def external_save(path, *args, **kwargs):
            write(path, *args, **kwargs)
            if path == self.file:
                path.write_bytes(b"saved again by Steam")

        with patch.object(steam, "_atomic_write", side_effect=external_save):
            with self.assertRaisesRegex(steam.SteamError, "original file"):
                steam.migrate_shortcut(self.env, self.old)
        self.assertEqual(self.file.read_bytes(), b"saved again by Steam")
        backup, = (self.paths.state_root / "steam-backups").glob("migration-*/shortcuts.vdf")
        self.assertEqual(backup.read_bytes(), original)

    def test_existing_steam_identity_options_tags_and_permissions_survive(self):
        self.write_entries(self.existing())
        self.file.chmod(0o640)
        result = self.register()
        fields = steam._fields(self.entries()[0].value)
        self.assertFalse(result.created)
        self.assertEqual(result.appid, 4059814080)
        self.assertEqual(steam._text(fields, "LaunchOptions"), "start --windowed")
        self.assertEqual(fields["tags"].raw, steam._fields(self.existing().value)["tags"].raw)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o640)
        self.assertEqual((result.backup / "0.original").read_bytes(), steam._node("shortcuts", (self.existing(),)).raw + b"\x08")

    def test_foreign_shortcuts_unknown_fields_and_artwork_are_byte_preserved(self):
        foreign = self.existing(appid=1234, exe='"/other/🎮"', name="Other", key="7")
        foreign = steam._node("7", (*foreign.value, steam.Node(3, "float", b"\x00\x00\x80\x3f", b"\x03float\0\x00\x00\x80\x3f")))
        self.write_entries(foreign)
        grid = self.profile / "grid"
        grid.mkdir()
        unrelated = grid / "1234_hero.png"
        unrelated.write_bytes(b"untouched")
        self.register()
        self.assertEqual(self.entries()[0].raw, foreign.raw)
        self.assertEqual(unrelated.read_bytes(), b"untouched")
        self.assertEqual(self.entries()[1].key, "8")

    def test_case_variant_keys_preserved_without_duplicate_fields(self):
        existing = self.existing()
        lower = steam._node("0", tuple(steam.Node(n.kind, n.key.lower(), n.value, bytes((n.kind,)) + steam._cstring(n.key.lower()) + n.raw[len(steam._cstring(n.key)) + 1:]) for n in existing.value))
        self.write_entries(lower)
        self.register()
        self.assertEqual(len(steam._fields(self.entries()[0].value)), len(existing.value))

    def test_multiple_accounts_require_selection_and_only_selected_account_changes(self):
        second = self.home / ".local/share/Steam/userdata/99/config"
        second.mkdir(parents=True)
        answers = iter(("y", "2"))
        with patch("embercade.steam.steam_running", return_value=False):
            result = steam.offer_integration(environment=self.env, output=StringIO(), input_function=lambda _: next(answers))
        self.assertEqual(result.profile, second)
        self.assertFalse(self.file.exists())
        self.assertTrue((second / "shortcuts.vdf").is_file())

    def test_noninteractive_multiple_accounts_do_not_guess(self):
        (self.home / ".local/share/Steam/userdata/99/config").mkdir(parents=True)
        before = self.tree()
        output = StringIO()
        result = steam.offer_integration(environment=self.env, output=output, accepted=True, interactive=False)
        self.assertIsNone(result)
        self.assertIn("--profile", output.getvalue())
        self.assertEqual(before, self.tree())

    def test_native_aliases_deduplicated_and_xdg_path_discovered(self):
        aliases = self.home / ".steam"
        aliases.mkdir()
        (aliases / "steam").symlink_to(self.home / ".local/share/Steam")
        (aliases / "root").symlink_to(self.home / ".local/share/Steam")
        self.assertEqual(steam.discover_profiles(self.env), (self.profile,))
        data = self.home / "custom-data"
        custom = data / "Steam/userdata/100/config"
        custom.mkdir(parents=True)
        self.assertEqual(set(steam.discover_profiles({**self.env, "XDG_DATA_HOME": str(data)})), {custom, self.profile})

    def test_flatpak_profile_detected_but_unvalidated_host_bridge_is_not_guessed(self):
        self.profile.rmdir()
        flatpak = self.home / ".var/app/com.valvesoftware.Steam/data/Steam/userdata/42/config"
        flatpak.mkdir(parents=True)
        self.assertEqual(steam.discover_profiles(self.env), (flatpak,))
        with self.assertRaisesRegex(steam.SteamError, "Flatpak"):
            steam.register(flatpak, environment=self.env, running=lambda: False)
        self.assertFalse((flatpak / "shortcuts.vdf").exists())

    def test_running_steam_defers_without_writes(self):
        before = self.tree()
        with self.assertRaisesRegex(steam.SteamError, "Close Steam"):
            steam.register(self.profile, environment=self.env, running=lambda: True)
        self.assertEqual(before, self.tree())

    def test_process_probe_recognizes_steam_and_webhelper(self):
        proc = self.home / "fake-proc"
        for comm in ("steam", "steamwebhelper", "other"):
            path = proc / "100"
            path.mkdir(parents=True, exist_ok=True)
            (path / "comm").write_text(comm + "\n")
            self.assertEqual(steam.steam_running(proc), comm != "other")

    def test_dry_run_has_no_side_effects(self):
        before = self.tree()
        result = self.register(dry_run=True)
        self.assertTrue(result.changed)
        self.assertEqual(before, self.tree())

    def test_missing_branding_is_optional_and_does_not_mutate_steam(self):
        (self.branding / "steam/embercade-grid-900x1800.jpg").unlink()
        before = self.tree()
        with self.assertRaisesRegex(steam.SteamError, "branding resource"):
            self.register()
        self.assertEqual(before, self.tree())

    def test_malformed_vdf_is_never_overwritten(self):
        for data in (b"", b"\x00shortcuts\0", b"\x00shortcuts\0\x08\x08trailing", b"\x00shortcuts\0\x09unknown\0\x08\x08"):
            self.file.write_bytes(data)
            before = self.tree()
            with self.assertRaises(steam.SteamError):
                self.register()
            self.assertEqual(before, self.tree())

    def test_duplicate_matching_shortcuts_fail_closed(self):
        self.write_entries(self.existing(), self.existing(appid=3000000000, key="1"))
        before = self.tree()
        with self.assertRaisesRegex(steam.SteamError, "Multiple Embercade"):
            self.register()
        self.assertEqual(before, self.tree())

    def test_duplicate_appids_are_rejected_before_artwork_changes(self):
        self.write_entries(self.existing(), self.existing(exe="elsewhere", name="Other", key="1"))
        with self.assertRaisesRegex(steam.SteamError, "Duplicate Steam appid"):
            self.register()

    def test_same_name_different_executable_is_not_duplicated(self):
        self.write_entries(self.existing(exe='"/some/development-launcher"'))
        before = self.tree()
        with self.assertRaisesRegex(steam.SteamError, "another executable"):
            self.register()
        self.assertEqual(before, self.tree())

    def test_new_id_collision_with_foreign_shortcut_is_rejected(self):
        appid = steam.shortcut_id(f'"{self.paths.launcher}"')
        self.write_entries(self.existing(appid=appid, exe="another", name="Other"))
        with self.assertRaisesRegex(steam.SteamError, "collides"):
            self.register()

    def test_new_id_collision_with_orphan_artwork_is_rejected(self):
        appid = steam.shortcut_id(f'"{self.paths.launcher}"')
        (self.profile / "grid").mkdir()
        (self.profile / "grid" / f"{appid}_hero.png").write_bytes(b"not owned")
        with self.assertRaisesRegex(steam.SteamError, "collides"):
            self.register()
        self.assertFalse(self.file.exists())

    def test_only_matching_app_stale_format_is_backed_up_and_removed(self):
        self.write_entries(self.existing())
        grid = self.profile / "grid"
        grid.mkdir()
        old = grid / "4059814080_hero.png"
        old.write_bytes(b"old hero")
        old.chmod(0o640)
        result = self.register()
        self.assertFalse(old.exists())
        records = json.loads((result.backup / "restore.json").read_text())
        record = next(r for r in records if r["path"] == str(old))
        self.assertEqual((result.backup / record["original"]).read_bytes(), b"old hero")

    def test_symlinked_grid_cannot_redirect_writes(self):
        external = self.home / "foreign"
        external.mkdir()
        (self.profile / "grid").symlink_to(external)
        with self.assertRaisesRegex(steam.SteamError, "symlinked"):
            self.register()
        self.assertEqual(list(external.iterdir()), [])

    def test_symlinked_shortcuts_cannot_redirect_writes(self):
        external = self.home / "foreign.vdf"
        external.write_bytes(b"foreign")
        self.file.symlink_to(external)
        with self.assertRaisesRegex(steam.SteamError, "symlinked"):
            self.register()
        self.assertEqual(external.read_bytes(), b"foreign")

    def test_missing_installed_launcher_is_rejected(self):
        self.paths.launcher.unlink()
        with self.assertRaisesRegex(steam.SteamError, "Install Embercade first"):
            self.register()
        self.assertFalse(self.file.exists())

    def test_failure_mid_activation_rolls_back_original_bytes_and_modes(self):
        self.write_entries(self.existing())
        before = self.file.read_bytes()
        self.file.chmod(0o640)
        actual_write = steam._atomic_write
        def fail_once(path, data, mode):
            if path.name == "4059814080p.jpg":
                raise OSError("injected disk failure")
            return actual_write(path, data, mode)
        with patch("embercade.steam._atomic_write", side_effect=fail_once):
            with self.assertRaisesRegex(OSError, "injected"):
                self.register()
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o640)
        self.assertFalse((self.profile / "grid").exists())
        self.assertTrue(list((self.paths.state_root / "steam-backups").glob("*/restore.json")))

    def test_steam_starting_before_activation_leaves_original_intact(self):
        self.write_entries(self.existing())
        before = self.file.read_bytes()
        calls = iter((False, True))
        with self.assertRaisesRegex(steam.SteamError, "started"):
            steam.register(self.profile, environment=self.env, running=lambda: next(calls))
        self.assertEqual(before, self.file.read_bytes())

    def test_explicit_cli_dry_run_does_not_need_collection_config(self):
        before = self.tree()
        with patch.dict(os.environ, self.env, clear=True), patch("embercade.steam.steam_running", return_value=False), redirect_stdout(StringIO()):
            self.assertEqual(main(["steam", "--dry-run"]), 0)
        self.assertEqual(before, self.tree())

    def test_optional_failure_does_not_fail_setup(self):
        output = StringIO()
        with patch("embercade.steam.steam_running", return_value=True):
            result = steam.offer_integration(environment=self.env, output=output, input_function=lambda _: "y")
        self.assertIsNone(result)
        self.assertIn("Close Steam", output.getvalue())
        self.assertFalse(self.file.exists())

    def test_resource_update_reuses_identity_and_preserves_artwork_mode(self):
        first = self.register()
        icon = self.profile / "grid" / f"{first.appid}_icon.png"
        icon.chmod(0o644)
        (self.branding / "icon/embercade-512.png").write_bytes(b"updated icon")
        second = self.register()
        self.assertTrue(second.changed)
        self.assertEqual(first.appid, second.appid)
        self.assertEqual(len(self.entries()), 1)
        self.assertEqual(icon.read_bytes(), b"updated icon")
        self.assertEqual(icon.stat().st_mode & 0o777, 0o644)

    def test_cli_noninteractive_write_requires_explicit_opt_in(self):
        before = self.tree()
        with patch.dict(os.environ, self.env, clear=True), patch("embercade.cli.sys.stdin", type("Input", (), {"isatty": lambda _: False})()), redirect_stdout(StringIO()):
            self.assertEqual(main(["steam"]), 2)
        self.assertEqual(before, self.tree())

    def test_explicit_cli_reports_failure_but_optional_setup_can_continue(self):
        output = StringIO()
        with patch.dict(os.environ, self.env, clear=True), patch("embercade.steam.steam_running", return_value=True), redirect_stdout(output):
            self.assertEqual(main(["steam", "--yes"]), 2)
        self.assertIn("Close Steam", output.getvalue())
        self.assertFalse(self.file.exists())


if __name__ == "__main__":
    unittest.main()
