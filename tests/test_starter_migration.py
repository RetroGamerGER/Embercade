"""One-time handoff to the managed launcher with real desktop receipts."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from embercade import steam
from embercade.desktop_integration import DesktopError, integrate, migration_offer
from embercade.installer import UserInstallPaths, install_user
from embercade.update_starter import KEY, _Installation, _hash, shared_session
from embercade.version import __version__
from tests import test_desktop_integration as desktop
from tests.test_installer import _write_payload


class StarterMigrationTests(unittest.TestCase):
    def setUp(self):
        fixture = desktop.DesktopIntegrationTests()
        self.env, self.paths, self.old, self.sha, self.meta = fixture._legacy_install()
        self.addCleanup(fixture.doCleanups)
        self.app = _Installation(self.env)
        self.source = Path(self.env['APPIMAGE'])
        self.shortcut = self.paths.home / 'Schreibtisch/embercade.desktop'
        self.shortcut.parent.mkdir()
        self.shortcut.write_bytes(self.paths.desktop_entry.read_bytes())
        self.shortcut.chmod(0o755)
        self.app.receipt.write_text(json.dumps(dict(
            format=1, launcher=str(self.paths.launcher), files={str(self.shortcut): _hash(self.shortcut)},
        )))
        self.proof = Path(self.env['APPDIR']) / KEY
        self.proof.write_bytes(b'-----BEGIN PUBLIC KEY-----\nMCowBQYDK2VwAyEA' + b'A'*43 +
                               b'=\n-----END PUBLIC KEY-----\n')
        self.prefs = self.paths.config_root / 'update-preferences.json'
        self.prefs.parent.mkdir(parents=True, exist_ok=True)
        self.prefs.write_text('{"preset":"manual"}')
        self.vdf = Path(self.env['XDG_DATA_HOME']) / 'Steam/userdata/456/config/shortcuts.vdf'
        self.vdf.parent.mkdir(parents=True)
        self.vdf.write_bytes(steam.update_shortcut(None, self.old, self.paths.icon)[0])
        self.running = self.enterContext(patch.object(steam, 'steam_running', return_value=False))

    def migrate(self, switch=True):
        return integrate(self.env, migrate_to_starter=self.old, migrate_steam=switch)

    def snapshot(self):
        files = (self.old, self.sha, self.meta, self.paths.manifest, self.paths.launcher,
                 self.paths.icon, self.paths.desktop_entry, self.shortcut, self.prefs,
                 self.vdf, self.app.receipt, self.app.starter, self.app.key, self.app.image)
        return desktop.DesktopIntegrationTests._snapshot(*files)

    def test_move_once_and_keep_originals_preferences_and_steam_identity(self):
        before = self.snapshot()
        self.assertEqual(migration_offer(self.env), dict(old=str(self.old), launcher=str(self.app.starter),
                                                        steam='ready', pending=False))
        self.assertEqual(self.snapshot(), before)
        result = self.migrate()
        self.assertEqual(result['image_status'], 'migrated')
        self.assertTrue(result['steam_migrated'])
        self.assertEqual(result['steam_target'], '')
        self.assertFalse(self.paths.manifest.exists())
        self.assertEqual(self.app.registered(verify=True)['updates']['version'], __version__)
        self.assertEqual(_hash(self.source), _hash(self.app.image))
        self.assertFalse(self.source.samefile(self.app.image))
        self.assertIn(str(self.app.starter).encode(), self.vdf.read_bytes())
        self.assertEqual(self.paths.desktop_entry.read_bytes(), self.shortcut.read_bytes())
        self.assertIn(f'Exec="{self.app.starter}"', self.shortcut.read_text())
        backup = Path(result['backup'])
        for record in json.loads((backup/'restore.json').read_text())['originals']:
            self.assertEqual(before[Path(record['path'])][0], (backup/record['file']).read_bytes())
        self.assertEqual(Path(result['steam_backup']).read_bytes(), before[self.vdf][0])
        after = self.snapshot()
        for path in (self.old, self.sha, self.meta, self.paths.launcher, self.prefs):
            self.assertEqual(after[path], before[path])
        self.assertIsNone(migration_offer(self.env))
        repeated = self.migrate()
        self.assertEqual(repeated['image_status'], 'current')
        self.assertFalse(repeated['steam_migrated'])
        self.assertEqual(repeated['backup'], result['backup'])
        self.assertEqual(after, self.snapshot())

    def test_steam_can_be_switched_after_exit_and_after_an_intervening_install(self):
        self.running.return_value = True
        original = self.vdf.read_bytes()
        first = self.migrate()
        self.assertEqual(first['steam_target'], 'running')
        self.assertFalse(first['steam_migrated'])
        self.assertEqual(self.vdf.read_bytes(), original)
        self.assertTrue(migration_offer(self.env)['pending'])
        self.running.return_value = False
        self.source.write_bytes(self.source.read_bytes() + b'later build')
        integrate(self.env)
        self.assertEqual(migration_offer(self.env)['steam'], 'ready')
        before = self.snapshot()
        result = self.migrate()
        self.assertTrue(result['steam_migrated'])
        self.assertEqual(result['backup'], first['backup'])
        for path, state in self.snapshot().items():
            if path != self.vdf:
                self.assertEqual(state, before[path])
        self.assertIsNone(migration_offer(self.env))

    def test_deferred_steam_shortcut_can_finish_from_the_running_library(self):
        self.assertEqual(self.migrate(False)['steam_target'], 'ready')
        env = dict(self.env, APPIMAGE=str(self.app.image), EMBERCADE_START_TOKEN='a'*32)
        _Installation(env).session().write_text(json.dumps({'transaction': self.app.registered()['transaction']}))
        before = self.snapshot()
        with shared_session(env):
            result = integrate(env, migrate_to_starter=self.old, migrate_steam=True, shortcuts_only=True)
        self.assertTrue(result['steam_migrated'])
        self.assertIn(str(self.app.starter).encode(), self.vdf.read_bytes())
        for path, state in self.snapshot().items():
            if path != self.vdf:
                self.assertEqual(state, before[path])

    def test_steam_needs_explicit_consent_and_can_retry_on_failure(self):
        original = self.vdf.read_bytes()
        self.assertEqual(self.migrate(False)['steam_target'], 'ready')
        with patch.object(steam, 'migrate_shortcut', side_effect=steam.SteamError('conflict')):
            self.assertEqual(self.migrate()['steam_target'], 'failed')
        self.assertEqual(original, self.vdf.read_bytes())
        self.assertTrue(self.migrate()['steam_migrated'])

    def test_no_steam_shortcut_created_for_a_desktop_only_installation(self):
        self.vdf.unlink()
        self.assertEqual(self.migrate()['steam_target'], '')
        self.assertFalse(self.vdf.exists())

    def test_refuse_missing_key_wrong_consent_and_active_session(self):
        before = self.snapshot()
        for kwargs in (dict(migrate_to_starter=self.source), dict(migrate_steam=True),
                       dict(migrate_to_starter=self.old, replace_legacy=self.old),
                       dict(migrate_to_starter=self.old, local_image=False)):
            with self.assertRaises(DesktopError):
                integrate(self.env, **kwargs)
        with shared_session(self.env), self.assertRaisesRegex(DesktopError, 'Close Embercade'):
            self.migrate()
        self.proof.unlink()
        self.assertIsNone(migration_offer(self.env))
        with self.assertRaisesRegex(DesktopError, 'official AppImage'):
            self.migrate()
        self.assertEqual(self.snapshot(), before)

    def test_refuse_modified_targets_and_symlinked_backups(self):
        for path in (self.shortcut, self.paths.desktop_entry, self.paths.icon, self.sha, self.old):
            original = path.read_bytes()
            path.write_bytes(original + b'edit')
            before = self.snapshot()
            with self.subTest(path=path), self.assertRaises(DesktopError):
                self.migrate()
            self.assertEqual(before, self.snapshot())
            path.write_bytes(original)
        (self.paths.state_root / 'starter-migrations').symlink_to(self.paths.home)
        with self.assertRaises(DesktopError):
            self.migrate()

    def test_disk_failure_keeps_classic_ownership_and_all_links(self):
        before = self.snapshot()
        replace = os.replace

        def fail_receipt(src, dst):
            if Path(dst) == self.app.receipt:
                raise OSError('disk full')
            replace(src, dst)

        with patch('os.replace', side_effect=fail_receipt), self.assertRaises(OSError):
            self.migrate()
        self.assertEqual(before, self.snapshot())
        self.assertFalse(self.app.journal.exists())
        self.assertEqual(self.migrate()['image_status'], 'migrated')

    def test_power_loss_after_receipt_recovers_before_retry(self):
        script = """
import os, sys, json
from pathlib import Path
from unittest.mock import patch
from embercade.desktop_integration import integrate
replace = os.replace
def stop(src, dst):
    replace(src, dst)
    if Path(dst).name == 'desktop-integration.json':
        os._exit(42)
with patch('os.replace', side_effect=stop):
    integrate(json.loads(sys.argv[1]), migrate_to_starter=Path(sys.argv[2]))
"""
        result = subprocess.run([sys.executable, '-c', script, json.dumps(self.env), self.old],
                                env=dict(self.env, PYTHONPATH=str(Path(__file__).resolve().parents[1]/'src')),
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertTrue(self.paths.manifest.is_file())
        self.assertTrue(self.app.journal.is_file())
        self.assertEqual(migration_offer(self.env)['old'], str(self.old))
        self.assertTrue(self.app.journal.is_file())
        self.assertEqual(self.migrate()['image_status'], 'current')
        self.assertFalse(self.paths.manifest.exists())
        self.assertFalse(self.app.journal.exists())
        self.assertEqual(self.app.registered(verify=True)['updates']['version'], __version__)

    def test_classic_wrapper_and_pre_starter_local_copies(self):
        for classic in (True, False):
            with self.subTest(classic=classic), tempfile.TemporaryDirectory() as name:
                root = Path(name)
                env = desktop.DesktopIntegrationTests().environment(root)
                paths = UserInstallPaths.from_environment(env)
                if classic:
                    install_user(_write_payload(root), environment=env)
                    old = paths.launcher
                else:
                    old = Path(integrate(env, shortcut=True)['launcher'])
                    Path(env['APPIMAGE']).write_bytes(self.source.read_bytes() + b'new')
                (Path(env['APPDIR'])/KEY).write_bytes(self.proof.read_bytes())
                self.assertEqual(migration_offer(env)['old'], str(old))
                result = integrate(env, migrate_to_starter=old)
                self.assertEqual(result['image_status'], 'migrated')
                self.assertTrue(old.exists())
                self.assertFalse(paths.manifest.exists())
                self.assertIsNone(migration_offer(env))
                _Installation(env).registered(verify=True)
