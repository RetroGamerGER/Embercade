import errno
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from embercade.desktop_integration import integrate, DesktopError
from embercade.installer import UserInstallPaths


class DesktopIntegrationTests(unittest.TestCase):
    def environment(self,root):
        image=root/'source drive/Embercade.AppImage';image.parent.mkdir();image.write_bytes(b'\x7fELF'+b'\0'*4+b'AI\x02'+b'\0'*32);image.chmod(0o755)
        appdir=root/'mount';prefix=appdir/'usr'
        icon=prefix/'share/embercade/resources/branding/icon/embercade-512.png';icon.parent.mkdir(parents=True);icon.write_bytes(b'original test icon')
        env=dict(HOME=str(root/'home'),XDG_DATA_HOME=str(root/'data'),XDG_STATE_HOME=str(root/'state'),XDG_CONFIG_HOME=str(root/'config'),PATH='',
                 EMBERCADE_APPIMAGE='1',APPIMAGE=str(image),APPDIR=str(appdir),EMBERCADE_PREFIX=str(prefix))
        config=root/'config';config.mkdir();(config/'user-dirs.dirs').write_text('XDG_DESKTOP_DIR="$HOME/Schreibtisch"\n')
        return env

    def test_local_copy_menu_shortcut_and_reinstall_are_idempotent(self):
        with TemporaryDirectory(prefix='desktop space ') as directory:
            root=Path(directory);env=self.environment(root);paths=UserInstallPaths.from_environment(env)
            result=integrate(env,shortcut=True)
            launcher=Path(result['launcher']);self.assertNotEqual(launcher,Path(env['APPIMAGE']))
            self.assertEqual(launcher.read_bytes(),Path(env['APPIMAGE']).read_bytes())
            self.assertIn('Categories=Game;Emulator;',paths.desktop_entry.read_text())
            self.assertIn('Exec="'+str(launcher)+'"', paths.desktop_entry.read_text())
            self.assertIn('Icon=embercade',paths.desktop_entry.read_text())
            desktop=root/'home/Schreibtisch/embercade.desktop'
            self.assertEqual(desktop.read_bytes(),paths.desktop_entry.read_bytes())
            files=(launcher,paths.desktop_entry,paths.icon,desktop)
            before=[(p.read_bytes(),p.stat().st_mtime_ns) for p in files]
            integrate(env,shortcut=True)
            self.assertEqual(before,[(p.read_bytes(),p.stat().st_mtime_ns) for p in files])
            self.assertEqual(launcher.stat().st_mode&0o777,0o755)
            self.assertFalse(list(root.rglob('*.previous')))

    def _interrupt(self, env, point):
        # Terminate a separate interpreter without unwinding finally blocks.
        code = """
import json, os, sys
from pathlib import Path
from unittest.mock import patch
from embercade.desktop_integration import integrate

env, point = json.loads(sys.argv[1]), sys.argv[2]
replace = os.replace
def interrupt(src, dst):
    name = Path(dst).name
    if point == 'before-image' and name == 'Embercade.AppImage':
        os._exit(42)
    replace(src, dst)
    if point == name:
        os._exit(42)

with patch('embercade.desktop_integration.os.replace', side_effect=interrupt):
    integrate(env, shortcut=True)
"""
        result = subprocess.run([sys.executable, '-c', code, json.dumps(env), point],
                                env=dict(env, PYTHONPATH=str(Path(__file__).resolve().parents[1]/'src')),
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 42, result.stderr)

    def test_crash_before_or_after_replacement_never_loses_the_launcher(self):
        for point in ('before-image', 'Embercade.AppImage', 'desktop-integration.json'):
            with self.subTest(point=point), TemporaryDirectory() as directory:
                root = Path(directory)
                env = self.environment(root)
                source = Path(env['APPIMAGE'])
                launcher = Path(integrate(env, shortcut=True)['launcher'])
                old = launcher.read_bytes()
                source.write_bytes(old + b'new')
                self._interrupt(env, point)
                self.assertEqual(launcher.read_bytes(), old if point == 'before-image' else source.read_bytes())
                self.assertTrue(os.access(launcher, os.X_OK))
                # Skip straight to a third version, without reinstalling the interrupted one.
                source.write_bytes(old + b'next')
                integrate(env, shortcut=True)
                self.assertEqual(launcher.read_bytes(), source.read_bytes())
                state = UserInstallPaths.from_environment(env).state_root
                receipt = json.loads((state/'desktop-integration.json').read_text())
                self.assertEqual(receipt['files'][str(launcher)], hashlib.sha256(source.read_bytes()).hexdigest())
                self.assertFalse((state/'desktop-integration.pending').exists())
                self.assertFalse(list(root.rglob('.embercade-integration-*')))

    def test_first_install_can_resume_from_the_local_copy_after_a_crash(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            env = self.environment(root)
            self._interrupt(env, 'Embercade.AppImage')
            paths = UserInstallPaths.from_environment(env)
            launcher = paths.data_root/'application/Embercade.AppImage'
            integrate(dict(env, APPIMAGE=str(launcher)), shortcut=True)
            self.assertEqual(launcher.read_bytes(), Path(env['APPIMAGE']).read_bytes())
            self.assertTrue((paths.state_root/'desktop-integration.json').is_file())

    def test_resume_from_local_copy_preserves_later_shortcut_changes(self):
        for action in ('edit', 'remove', 'move-desktop'):
            with self.subTest(action=action), TemporaryDirectory() as directory:
                root = Path(directory)
                env = self.environment(root)
                self._interrupt(env, 'Embercade.AppImage')
                launcher = UserInstallPaths.from_environment(env).data_root/'application/Embercade.AppImage'
                shortcut = root/'home/Schreibtisch/embercade.desktop'
                if action == 'edit':
                    shortcut.write_text('custom entry')
                else:
                    shortcut.unlink()
                    if action == 'move-desktop':
                        shortcut.parent.rmdir()
                        (root/'config/user-dirs.dirs').write_text('XDG_DESKTOP_DIR="$HOME/Desktop"')
                local = dict(env, APPIMAGE=str(launcher))
                integrate(local)
                self.assertEqual(launcher.read_bytes(), Path(env['APPIMAGE']).read_bytes())
                if action == 'edit':
                    with self.assertRaises(DesktopError):
                        integrate(local, shortcut=True)
                    self.assertEqual(shortcut.read_text(), 'custom entry')
                else:
                    self.assertFalse(shortcut.exists())

    def test_incomplete_install_rolls_back_even_when_shortcut_is_now_disabled(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            env = self.environment(root)
            paths = UserInstallPaths.from_environment(env)
            launcher = Path(integrate(env)['launcher'])
            source = Path(env['APPIMAGE'])
            source.write_bytes(source.read_bytes() + b'new')
            self._interrupt(env, 'before-image')
            shortcut = root/'home/Schreibtisch/embercade.desktop'
            self.assertTrue(shortcut.exists())
            integrate(env)
            self.assertFalse(shortcut.exists())
            self.assertEqual(launcher.read_bytes(), source.read_bytes())
            self.assertTrue(paths.desktop_entry.exists())

    def test_recovery_keeps_later_user_edits(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            env = self.environment(root)
            launcher = Path(integrate(env)['launcher'])
            source = Path(env['APPIMAGE'])
            source.write_bytes(source.read_bytes() + b'new')
            self._interrupt(env, 'Embercade.AppImage')
            launcher.write_bytes(b'changed manually')
            with self.assertRaises(DesktopError):
                integrate(env)
            self.assertEqual(launcher.read_bytes(), b'changed manually')

    def test_missing_execute_permission_is_repaired_only_for_owned_copies(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            env = self.environment(root)
            paths = UserInstallPaths.from_environment(env)
            launcher = Path(integrate(env, shortcut=True)['launcher'])
            shortcut = root/'home/Schreibtisch/embercade.desktop'
            for path in (launcher, paths.desktop_entry, shortcut):
                path.chmod(0o644)
            integrate(env, shortcut=True)
            for path in (launcher, paths.desktop_entry, shortcut):
                self.assertTrue(os.access(path, os.X_OK))
            self.assertEqual(launcher.read_bytes(), Path(env['APPIMAGE']).read_bytes())
            (paths.state_root/'desktop-integration.json').unlink()
            launcher.chmod(0o644)
            with self.assertRaises(DesktopError):
                integrate(env)
            self.assertFalse(os.access(launcher, os.X_OK))

    def test_replacement_on_a_filesystem_without_hard_links(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            env = self.environment(root)
            launcher = Path(integrate(env)['launcher'])
            source = Path(env['APPIMAGE'])
            source.write_bytes(source.read_bytes() + b'new')
            with patch('embercade.desktop_integration.os.link',
                       side_effect=OSError(errno.EOPNOTSUPP, 'hard links unavailable')):
                integrate(env)
            self.assertEqual(launcher.read_bytes(), source.read_bytes())
            self.assertFalse(list(root.rglob('.embercade-integration-*')))

    def test_failed_manifest_write_restores_previous_image_and_permissions(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            env = self.environment(root)
            launcher = Path(integrate(env)['launcher'])
            launcher.chmod(0o644)
            old = launcher.read_bytes()
            Path(env['APPIMAGE']).write_bytes(old + b'new')
            replace = os.replace

            def fail_receipt(src, dst):
                if Path(dst).name == 'desktop-integration.json':
                    raise OSError('disk full')
                return replace(src, dst)

            with patch('embercade.desktop_integration.os.replace', side_effect=fail_receipt):
                with self.assertRaises(OSError):
                    integrate(env, shortcut=True)
            self.assertEqual(launcher.read_bytes(), old)
            self.assertFalse(os.access(launcher, os.X_OK))
            self.assertFalse((root/'home/Schreibtisch/embercade.desktop').exists())
            self.assertFalse(list(root.rglob('.embercade-integration-*')))

    def test_unmanaged_or_modified_files_are_preserved_before_any_copy(self):
        with TemporaryDirectory() as directory:
            root=Path(directory);env=self.environment(root);paths=UserInstallPaths.from_environment(env)
            paths.desktop_entry.parent.mkdir(parents=True);paths.desktop_entry.write_text('user entry')
            with self.assertRaises(DesktopError):integrate(env)
            self.assertEqual(paths.desktop_entry.read_text(),'user entry')
            self.assertFalse(paths.icon.exists());self.assertFalse((paths.data_root/'application').exists())
            paths.desktop_entry.unlink();integrate(env)
            paths.desktop_entry.write_text('edited later')
            with self.assertRaises(DesktopError):integrate(env)
            self.assertEqual(paths.desktop_entry.read_text(),'edited later')

    def test_failure_rolls_back_new_files_and_existing_owned_update(self):
        with TemporaryDirectory() as directory:
            root=Path(directory);env=self.environment(root);paths=UserInstallPaths.from_environment(env)
            integrate(env);before=paths.icon.read_bytes()
            source=Path(env['EMBERCADE_PREFIX'])/'share/embercade/resources/branding/icon/embercade-512.png';source.write_bytes(b'updated icon')
            original=os.replace
            def failure(source,target):
                if Path(target).name=='desktop-integration.json':raise OSError('disk full')
                return original(source,target)
            with patch('embercade.desktop_integration.os.replace',side_effect=failure):
                with self.assertRaises(OSError):integrate(env)
            self.assertEqual(paths.icon.read_bytes(),before)
            self.assertFalse(list(root.rglob('*.previous')))
            self.assertFalse(list(root.rglob('.embercade-integration-*')))

    def test_symlink_and_unconfigured_desktop_refuse_writes(self):
        with TemporaryDirectory() as directory:
            root=Path(directory);env=self.environment(root);paths=UserInstallPaths.from_environment(env)
            (root/'config/user-dirs.dirs').unlink()
            with self.assertRaises(DesktopError):integrate(env,shortcut=True)
            self.assertFalse(paths.icon.exists())
            paths.icon.parent.mkdir(parents=True);paths.icon.symlink_to(root/'other')
            with self.assertRaises(DesktopError):integrate(env)
            self.assertFalse((root/'other').exists())

    def test_classic_owned_menu_is_not_replaced_by_appimage(self):
        with TemporaryDirectory() as directory:
            root=Path(directory);env=self.environment(root);paths=UserInstallPaths.from_environment(env)
            paths.manifest.parent.mkdir(parents=True);paths.manifest.write_text('{}')
            paths.desktop_entry.parent.mkdir(parents=True);paths.desktop_entry.write_text('verified classic menu')
            with patch('embercade.desktop_integration.install_user') as verify:
                result=integrate(env,shortcut=True)
                verify.assert_called_once_with(paths.prefix,environment=env,dry_run=True)
            self.assertEqual(result['launcher'],str(paths.launcher))
            self.assertFalse(result['local_image'])
            self.assertEqual(paths.desktop_entry.read_text(),'verified classic menu')
            self.assertEqual((root/'home/Schreibtisch/embercade.desktop').read_text(),'verified classic menu')
            self.assertFalse((paths.data_root/'application').exists())
