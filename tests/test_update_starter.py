"""Offline cross-process tests for the installed standalone update launcher."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from embercade import update_starter as starter
from embercade.desktop_integration import integrate
from embercade.version import __version__
from tests import test_desktop_integration as desktop

OPENSSL = '/usr/bin/openssl'
NEW = '9.0.0'


def _dummy_image(path, version):
    # A disposable interpreter copy dispatches "start" to the fixture in cwd.
    # No AppImage mount, download, desktop, game, or host installation is involved.
    shutil.copyfile(sys.executable, path)
    with path.open('r+b') as stream:
        stream.seek(8)
        stream.write(b'AI\x02')
        stream.seek(0, 2)
        stream.write(version.encode())
    path.chmod(0o755)


@unittest.skipUnless(Path(OPENSSL).is_file() and sys.version_info[:2] == (3, 14),
                     'The production launcher needs OpenSSL and CPython 3.14')
class StarterTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='Managed AppImage ')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        env = desktop.DesktopIntegrationTests().environment(self.root)
        self.paths = starter._Installation(env)
        self.source = Path(env['APPIMAGE'])
        _dummy_image(self.source, __version__)
        self.key = self.root/'test-secret'
        self.pub = Path(env['APPDIR'])/starter.KEY
        self.openssl('genpkey', '-algorithm', 'ED25519', '-out', self.key)
        self.openssl('pkey', '-in', self.key, '-pubout', '-out', self.pub)
        self.desktop_env = env
        self.launcher = Path(integrate(env)['launcher'])
        self.env = dict(env, APPIMAGE=str(self.paths.image))
        self.marker = self.root/'events.jsonl'
        (self.root/'start').write_text(f"""
import json, os, sys
from pathlib import Path
sys.path.insert(0, {str(Path(starter.__file__).resolve().parents[1])!r})
from embercade import update_starter as starter
os.environ['APPIMAGE'] = sys.executable
version = starter.managed_version()
with open('events.jsonl', 'a') as out:
    print(json.dumps([version, os.environ.get('EMBERCADE_UPDATE_NOTICE'), Path(sys.executable).name]), file=out)
if os.environ.get('FAIL_VERSION') == version:
    sys.exit(1)
starter.signal_session('ready')
if os.environ.get('NO_QUIT') != '1':
    starter.signal_session('quit')
""")
        self.prepare()

    @staticmethod
    def openssl(*args):
        subprocess.run([OPENSSL, *args], capture_output=True, timeout=5, check=True)

    def prepare(self):
        candidate = self.paths.candidate
        _dummy_image(candidate, NEW)
        self.digest = starter._hash(candidate)
        self.metadata = candidate.with_suffix('.json')
        self.signature = candidate.with_suffix('.json.sig')
        self.info = dict(version=NEW, channel='stable', python='3.14', architecture='x86_64',
                         image=dict(filename=f'Embercade-{NEW}-x86_64.AppImage',
                                    size=candidate.stat().st_size, sha256=self.digest))
        self.sign()

    def sign(self):
        self.metadata.write_text(json.dumps(self.info))
        self.openssl('pkeyutl', '-sign', '-inkey', self.key, '-rawin',
                     '-in', self.metadata, '-out', self.signature)

    def session(self):
        env = dict(self.env, EMBERCADE_START_TOKEN='a'*32)
        starter._write_json(starter._Installation(env).session(),
                            {'transaction': self.paths.registered()['transaction']})
        return env

    def plan(self, action):
        starter.schedule(action, NEW, self.digest, self.session())

    def launch(self, *args, **changes):
        result = subprocess.run([self.launcher, *(args or ('start',))], cwd=self.root,
                                env=dict(self.env, **changes), capture_output=True, text=True, timeout=10)
        return result

    def events(self):
        return [json.loads(line) for line in self.marker.read_text().splitlines()]

    def test_only_new_managed_builds_use_the_external_starter(self):
        self.assertEqual(self.launcher, self.paths.starter)
        self.assertEqual(self.launcher.read_bytes(), starter.starter_source())
        self.assertEqual(self.paths.key.read_bytes(), self.pub.read_bytes())
        self.assertIn(f'Exec="{self.launcher}"', self.paths.desktop_entry.read_text())
        self.assertEqual(starter.managed_launcher(self.env), self.launcher)
        self.assertFalse(starter.managed_version(self.env))
        self.assertEqual(starter.managed_version(self.session()), __version__)
        self.assertFalse(starter.managed_version(dict(self.session(), APPIMAGE=str(self.source))))

    def test_setup_protects_managed_updates_and_refuses_older_images(self):
        prior = self.paths.receipt.read_bytes()
        with self.assertRaisesRegex(starter.DesktopError, 'official AppImage'):
            integrate(self.desktop_env, local_image=False)
        with patch('embercade.desktop_integration.__version__', '1.0.2'):
            with self.assertRaisesRegex(starter.DesktopError, 'newer'):
                integrate(self.desktop_env)
        with patch('embercade.desktop_integration.__version__', NEW):
            with self.assertRaisesRegex(starter.DesktopError, 'running wizard'):
                integrate(self.desktop_env)
        self.pub.unlink()
        with self.assertRaisesRegex(starter.DesktopError, 'official AppImage'):
            integrate(self.desktop_env)
        self.assertEqual(self.paths.receipt.read_bytes(), prior)
        self.assertEqual(starter.managed_launcher(self.env), self.launcher)

    def test_managed_shortcuts_preserve_active_session_and_scheduled_upgrade(self):
        env = self.session()
        self.plan('exit')
        shortcut = self.root/'home/Schreibtisch/embercade.desktop'
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in
                  (self.paths.image, self.paths.starter, self.paths.key, self.paths.plan)}
        self.paths.desktop_entry.unlink()
        with starter.shared_session(env):
            result = integrate(env, menu=False, shortcut=True, shortcuts_only=True)
            self.assertFalse(self.paths.desktop_entry.exists())
            self.assertEqual(result['launcher'], str(self.launcher))
            self.assertIn(f'Exec="{self.launcher}"', shortcut.read_text())
            integrate(env, shortcuts_only=True)
            self.assertEqual(self.paths.desktop_entry.read_bytes(), shortcut.read_bytes())
            self.assertEqual(starter.managed_version(env), __version__)
            self.assertEqual(starter.planned_action(env), 'exit')
            self.assertEqual(before, {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in before})
            shortcut.write_text('custom entry')
            with self.assertRaises(starter.DesktopError):
                integrate(env, shortcut=True, shortcuts_only=True)
            self.assertEqual(shortcut.read_text(), 'custom entry')
        self.assertEqual(self.launch().returncode, 0)
        self.assertEqual(self.paths.registered(verify=True)['updates']['version'], NEW)

    def test_interrupted_shortcut_edit_retries_without_losing_the_update_plan(self):
        env = self.session()
        self.plan('exit')
        shortcut = self.root/'home/Schreibtisch/embercade.desktop'
        with patch('embercade.desktop_integration.os.link', side_effect=OSError('interrupted')):
            with self.assertRaisesRegex(OSError, 'interrupted'):
                integrate(env, shortcut=True, shortcuts_only=True)
        self.assertFalse(shortcut.exists())
        self.assertFalse(self.paths.journal.exists())
        self.assertEqual(starter.managed_version(env), __version__)
        self.assertEqual(starter.planned_action(env), 'exit')
        self.assertEqual(self.launch().returncode, 0)
        self.assertEqual(self.paths.registered(verify=True)['updates']['version'], NEW)
        with patch('embercade.desktop_integration.__version__', NEW):
            integrate(self.session(), shortcut=True, shortcuts_only=True)
        self.assertEqual(self.paths.registered()['files'][str(shortcut)], starter._hash(shortcut))

    def test_managed_shortcuts_refuse_unverified_or_interrupted_installs(self):
        env = self.session()
        before = self.paths.receipt.read_bytes()
        for data in (self.env, self.desktop_env, dict(env, APPIMAGE=str(self.source))):
            with self.assertRaises(starter.DesktopError):
                integrate(data, shortcut=True, shortcuts_only=True)
        self.paths.journal.write_text('{}')
        with self.assertRaises(starter.DesktopError):
            integrate(env, shortcut=True, shortcuts_only=True)
        self.assertEqual(self.paths.journal.read_text(), '{}')
        self.paths.journal.unlink()
        self.paths.image.write_bytes(self.paths.image.read_bytes() + b'unverified')
        with self.assertRaises(starter.DesktopError):
            integrate(env, shortcut=True, shortcuts_only=True)
        self.assertEqual(before, self.paths.receipt.read_bytes())
        self.assertFalse((self.root/'home/Schreibtisch/embercade.desktop').exists())

    def test_setup_respects_a_running_emulator_session(self):
        profile = self.paths.state_root / 'emulator-sessions/xemu'
        profile.mkdir(parents=True)
        with starter._lock(profile, directory=True):
            with self.assertRaisesRegex(starter.DesktopError, 'Close Embercade'):
                integrate(self.desktop_env)
        self.assertEqual(integrate(self.desktop_env)['image_status'], 'current')

    def test_startup_installs_before_run_and_manual_rollback_rejects_problematic_release(self):
        from embercade.steam import update_shortcut

        integrate(self.desktop_env, shortcut=True)
        shortcut = self.paths.home / 'Schreibtisch/embercade.desktop'
        steam_file = self.paths.home / '.local/share/Steam/userdata/456/config/shortcuts.vdf'
        steam_file.parent.mkdir(parents=True)
        steam_file.write_bytes(update_shortcut(None, self.launcher, self.paths.icon)[0])
        self.assertIn(f'Exec="{self.launcher}"', shortcut.read_text())
        self.assertIn(f'"{self.launcher}"'.encode(), steam_file.read_bytes())

        def shortcuts():
            return [(path.read_bytes(), path.stat().st_mtime_ns)
                    for path in (self.paths.desktop_entry, shortcut, steam_file, self.launcher)]

        before = shortcuts()
        self.plan('startup')
        self.assertEqual(self.launch('--version').returncode, 0)
        self.assertEqual(starter.planned_action(self.env), 'startup')
        self.assertEqual(self.launch().returncode, 0)
        self.assertEqual(self.events(), [[NEW, 'installed', starter.IMAGE]])
        self.assertFalse(self.paths.candidate.exists())
        self.assertEqual(starter.previous_version(self.env), __version__)
        self.assertEqual(starter._hash(self.paths.previous), starter._hash(self.source))
        self.assertEqual(starter._hash(self.paths.image), self.digest)
        self.assertNotIn('trial', self.paths.registered()['updates'])
        self.assertEqual(shortcuts(), before)
        self.plan('rollback')
        self.assertEqual(self.launch().returncode, 0)
        self.assertEqual(self.events()[-1], [__version__, 'rollback', starter.IMAGE])
        self.assertEqual(starter.previous_version(self.env), '')
        self.assertFalse(self.paths.previous.exists())
        self.assertEqual(starter.rejected_version(self.env), NEW)
        self.assertEqual(starter._hash(self.paths.image), starter._hash(self.source))
        self.assertEqual(shortcuts(), before)

    def test_exit_requires_both_success_and_a_normal_quit(self):
        self.plan('exit')
        self.assertEqual(self.launch(NO_QUIT='1').returncode, 0)
        self.assertEqual(starter.planned_action(self.env), 'exit')
        self.assertEqual(self.launch(FAIL_VERSION=__version__).returncode, 1)
        self.assertEqual(starter.planned_action(self.env), 'exit')
        self.assertEqual(self.launch().returncode, 0)
        self.assertEqual(starter._hash(self.paths.image), self.digest)
        self.assertTrue(self.paths.registered()['updates']['trial'])
        self.assertEqual([e[0] for e in self.events()], [__version__]*3)

    def test_failed_trial_after_restart_runs_previous_once(self):
        self.plan('restart')
        self.assertEqual(self.launch(FAIL_VERSION=NEW).returncode, 0)
        self.assertEqual(self.events(), [[__version__, None, starter.IMAGE],
                                         [NEW, 'installed', starter.IMAGE],
                                         [__version__, 'rollback', starter.IMAGE]])
        self.assertEqual(starter.rejected_version(self.env), NEW)
        self.assertEqual(starter.planned_action(self.env), 'none')
        self.assertEqual(starter._hash(self.paths.image), starter._hash(self.source))

    def test_user_change_after_install_is_preserved_and_previous_runs_unmanaged(self):
        self.plan('exit')
        self.assertEqual(self.launch().returncode, 0)
        self.paths.image.write_bytes(b'changed manually')
        self.assertEqual(self.launch().returncode, 0)
        self.assertEqual(self.paths.image.read_bytes(), b'changed manually')
        self.assertEqual(self.events()[-1], ['', 'rollback', starter.PREVIOUS])

    def test_parallel_frontend_or_active_emulator_prevents_replacement(self):
        profile = self.paths.state_root/'emulator-sessions'/'retroarch'
        profile.mkdir(parents=True)
        self.plan('startup')
        for lock in (starter.shared_session(self.env), starter._lock(profile, directory=True)):
            with lock:
                self.assertEqual(self.launch().returncode, 0)
            self.assertEqual(self.events()[-1], [__version__, 'deferred', starter.IMAGE])
            self.assertEqual(starter.planned_action(self.env), 'startup')
        self.assertEqual(self.launch().returncode, 0)
        self.assertEqual(self.events()[-1][0], NEW)

    def test_wizard_can_cancel_plan_without_active_supervised_session(self):
        self.plan('startup')
        starter.schedule('none', env=self.env)
        self.assertEqual(starter.planned_action(self.env), 'none')
        self.assertEqual(self.launch().returncode, 0)
        self.assertEqual(self.events()[0][0], __version__)
        with self.assertRaises(starter.DesktopError):
            starter.schedule('startup', NEW, self.digest, self.env)

    def test_failed_verification_cancels_the_plan_without_overwriting_the_installation(self):
        for problem in ('changed image', 'signature', 'architecture', 'channel', 'python', 'version'):
            with self.subTest(problem=problem):
                self.prepare()
                self.plan('startup')
                if problem == 'changed image':
                    with self.paths.candidate.open('r+b') as stream:
                        stream.seek(-1, 2)
                        stream.write(b'!')
                elif problem == 'signature':
                    self.signature.write_bytes(bytes(64))
                else:
                    self.info[problem] = 'invalid'
                    self.sign()
                self.assertEqual(self.launch().returncode, 0)
                self.assertEqual(self.events()[-1], [__version__, 'failed', starter.IMAGE])
                self.assertEqual(starter.planned_action(self.env), 'none')
                self.assertFalse(self.paths.previous.exists())
                self.assertFalse(self.paths.journal.exists())
                self.assertEqual(starter._hash(self.paths.image), starter._hash(self.source))

    def test_receipt_write_error_restores_current_and_leaves_no_temporary_artifacts(self):
        self.plan('startup')
        original = os.replace

        def fail_receipt(source, target):
            if Path(target) == self.paths.receipt:
                raise OSError('disk full')
            return original(source, target)

        with patch.object(os, 'replace', side_effect=fail_receipt):
            with self.assertRaisesRegex(OSError, 'disk full'):
                starter._transition(self.paths, 'startup')
        self.assertEqual(starter._hash(self.paths.image), starter._hash(self.source))
        self.assertFalse(self.paths.previous.exists())
        self.assertFalse(self.paths.journal.exists())
        self.assertFalse(list(self.paths.folder.glob('.embercade-integration-*')))

    def test_block_downgrade_and_do_not_reuse_stale_plan_after_reinstall(self):
        with self.assertRaises(starter.DesktopError):
            starter.schedule('startup', '1.0.0', self.digest, self.session())
        self.plan('startup')
        with self.source.open('ab') as stream:
            stream.write(b'new build')
        integrate(self.desktop_env)
        self.assertEqual(starter.planned_action(self.env), 'none')
        self.assertEqual(self.launch().returncode, 0)
        self.assertEqual(starter._hash(self.paths.image), starter._hash(self.source))

    def test_crash_replay_keeps_a_consistent_receipt_and_one_working_previous_image(self):
        code = """
from embercade import update_starter as starter
from unittest.mock import patch
import os, sys
from pathlib import Path
paths = starter._Installation()
replace = os.replace
def interrupt(src, dst):
    replace(src, dst)
    if Path(dst).name == sys.argv[1]:
        os._exit(42)
with patch.object(os, 'replace', side_effect=interrupt):
    starter._transition(paths, 'startup')
"""
        self.plan('startup')
        for stop in (starter.PREVIOUS, starter.IMAGE):
            with self.subTest(stop=stop):
                result = subprocess.run(
                    [sys.executable, '-c', code, stop],
                    env=dict(self.env, PYTHONPATH=str(Path(starter.__file__).resolve().parents[1])),
                    capture_output=True, timeout=10,
                )
                self.assertEqual(result.returncode, 42, result.stderr)
                self.assertTrue(self.paths.image.exists())
                self.assertTrue(self.paths.journal.is_file())
                # After the first crash, resuming from the journal rolls back the
                # unfinished previous-image link, then retries the same update.
        self.assertEqual(self.launch().returncode, 0)
        self.assertEqual(self.events()[-1], [NEW, 'installed', starter.IMAGE])
        self.assertFalse(self.paths.candidate.exists())
        self.assertFalse(self.signature.exists())
        self.assertFalse(self.metadata.exists())
        self.assertEqual(starter._hash(self.paths.previous), starter._hash(self.source))
        self.assertEqual(starter._hash(self.paths.image), self.digest)
        self.assertFalse(self.paths.journal.exists())
        self.assertFalse(list(self.paths.folder.glob('.embercade-integration-*')))

    def test_defective_backup_cannot_replace_the_working_release(self):
        self.plan('startup')
        self.assertEqual(self.launch().returncode, 0)
        self.paths.previous.write_bytes(b'unmanaged file')
        self.plan('rollback')
        self.assertEqual(self.launch().returncode, 0)
        self.assertEqual(starter.planned_action(self.env), 'none')
        self.assertEqual(starter._hash(self.paths.image), self.digest)
        self.assertEqual(self.paths.previous.read_bytes(), b'unmanaged file')
