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

from embercade import desktop_integration
from embercade.desktop_integration import integrate, DesktopError
from embercade.installer import UserInstallPaths, install_user
from embercade.version import __version__
from tests.test_installer import _write_payload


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

    @staticmethod
    def _image_manifest(image, version):
        return dict(format=1, architecture='x86_64', product_label='EMBERCADE 1.0',
                    product_version='1.0', package_version=version,
                    image=dict(filename=image.name, size=image.stat().st_size,
                               sha256=hashlib.sha256(image.read_bytes()).hexdigest()))

    @staticmethod
    def _record_menu(paths):
        receipt = json.loads(paths.manifest.read_text())
        receipt['desktop_entry_sha256'] = hashlib.sha256(paths.desktop_entry.read_bytes()).hexdigest()
        paths.manifest.write_text(json.dumps(receipt))

    def _legacy_install(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix='legacy desktop ')))
        env = self.environment(root)
        paths = install_user(_write_payload(root), environment=env).paths
        image = paths.home/'Applications/Embercade/Embercade-1.0-x86_64.AppImage'
        image.parent.mkdir(parents=True)
        image.write_bytes(Path(env['APPIMAGE']).read_bytes() + b'previous release')
        image.chmod(0o755)
        meta = self._image_manifest(image, '1.0.4')
        manifest = image.with_suffix('.manifest.json')
        manifest.write_text(json.dumps(meta))
        checksum = Path(str(image) + '.sha256')
        checksum.write_text(meta['image']['sha256'] + '  ' + image.name + '\n')
        menu = paths.desktop_entry.read_text()
        paths.desktop_entry.write_text(menu.replace(f'Exec="{paths.launcher}"', f'Exec="{image}"'))
        self._record_menu(paths)
        install_user(paths.prefix, environment=env, dry_run=True)
        return env, paths, image, checksum, manifest

    @staticmethod
    def _snapshot(*files):
        return {p: (p.read_bytes(), p.lstat().st_mode, p.lstat().st_mtime_ns) for p in files if p.exists()}

    def test_confirmed_legacy_update_preserves_classic_install_and_is_repeatable(self):
        env, paths, image, checksum, manifest = self._legacy_install()
        source = Path(env['APPIMAGE'])
        self.assertEqual(desktop_integration.legacy_menu_image(env), image)
        classic = self._snapshot(paths.manifest, paths.desktop_entry, paths.icon, paths.launcher, source)
        old = {p.name: p.read_bytes() for p in (image, checksum, manifest)}
        result = integrate(env, replace_legacy=image, shortcut=True)
        self.assertEqual(result['launcher'], str(image))
        self.assertEqual(result['image'], str(image))
        self.assertTrue(result['local_image'])
        self.assertEqual(result['version'], __version__)
        self.assertEqual(result['image_status'], 'updated')
        self.assertEqual(result['steam_target'], '')
        backup = Path(result['backup'])
        for name, data in old.items():
            self.assertEqual((backup/name).read_bytes(), data)
        self.assertEqual(image.read_bytes(), source.read_bytes())
        self.assertEqual(image.stat().st_mode & 0o777, 0o700)
        self.assertEqual(checksum.read_text().split(), [hashlib.sha256(source.read_bytes()).hexdigest(), image.name])
        self.assertFalse(manifest.exists())
        shortcut = paths.home/'Schreibtisch/embercade.desktop'
        self.assertEqual(shortcut.read_bytes(), paths.desktop_entry.read_bytes())
        before = self._snapshot(image, checksum, shortcut, backup/image.name)
        copies = set(paths.home.parent.rglob(image.name))
        current = integrate(env, shortcut=True)
        self.assertEqual(current['image_status'], 'current')
        self.assertFalse(current.get('backup'))
        self.assertEqual(set(paths.home.parent.rglob(image.name)), copies)
        self.assertEqual(self._snapshot(*before), before)
        self.assertEqual(self._snapshot(*classic), classic)
        self.assertFalse((paths.data_root/'application/Embercade.AppImage').exists())

    def test_either_legacy_proof_suffices_and_matching_source_manifest_follows_alias(self):
        for missing in ('checksum', 'manifest'):
            with self.subTest(missing=missing):
                env, paths, image, checksum, manifest = self._legacy_install()
                (checksum if missing == 'checksum' else manifest).unlink()
                source = Path(env['APPIMAGE'])
                meta = self._image_manifest(source, __version__)
                original = source.with_suffix('.manifest.json')
                original.write_text(json.dumps(meta))
                result = integrate(env, replace_legacy=image)
                self.assertEqual(result['image_status'], 'updated')
                self.assertEqual(json.loads(original.read_text()), meta)
                meta['image']['filename'] = image.name
                self.assertEqual(json.loads(manifest.read_text()), meta)
                self.assertEqual(checksum.read_text().split(), [meta['image']['sha256'], image.name])
                self.assertFalse((paths.home/'Schreibtisch/embercade.desktop').exists())

    def test_legacy_update_remembers_version_even_for_a_standalone_download(self):
        env, paths, image, checksum, manifest = self._legacy_install()
        integrate(env, replace_legacy=image)
        self.assertFalse(manifest.exists())
        before = self._snapshot(image, checksum, paths.state_root/'desktop-integration.json')
        with Path(env['APPIMAGE']).open('ab') as stream:
            stream.write(b'older download')
        with patch.object(desktop_integration, '__version__', '1.0.4'):
            with self.assertRaisesRegex(DesktopError, 'newer'):
                integrate(env, replace_legacy=image)
        self.assertEqual(self._snapshot(*before), before)

    def test_legacy_update_requires_exact_consent_and_consistent_evidence(self):
        for case in ('no consent', 'wrong path', 'no proof', 'checksum', 'sha256', 'size',
                     'filename', 'newer', 'source version', 'linked image', 'linked proof'):
            with self.subTest(case=case):
                env, paths, image, checksum, manifest = self._legacy_install()
                options = dict(replace_legacy=image)
                if case == 'no consent':
                    options.clear()
                elif case == 'wrong path':
                    options['replace_legacy'] = image.with_name('another.AppImage')
                elif case == 'no proof':
                    checksum.unlink()
                    manifest.unlink()
                elif case == 'checksum':
                    checksum.write_text('0' * 64 + '  ' + image.name + '\n')
                elif case.startswith('linked'):
                    path = image if case == 'linked image' else checksum
                    original = path.rename(path.with_suffix('.original'))
                    path.symlink_to(original)
                elif case == 'source version':
                    source = Path(env['APPIMAGE'])
                    wrong = self._image_manifest(source, '1.0.4')
                    source.with_suffix('.manifest.json').write_text(json.dumps(wrong))
                else:
                    meta = json.loads(manifest.read_text())
                    if case == 'newer':
                        meta['package_version'] = '99.0.0'
                    else:
                        meta['image'][case] = {'sha256': '0' * 64, 'size': 1, 'filename': 'other.AppImage'}[case]
                    manifest.write_text(json.dumps(meta))
                files = (image, checksum, manifest, paths.manifest, paths.desktop_entry, paths.launcher)
                before = self._snapshot(*files)
                with self.assertRaises(DesktopError):
                    integrate(env, **options)
                self.assertEqual(self._snapshot(*files), before)

    def test_legacy_menu_detection_requires_receipted_exact_exec(self):
        for case in ('changed', 'other path', 'arguments'):
            with self.subTest(case=case):
                env, paths, image, *_ = self._legacy_install()
                menu = paths.desktop_entry.read_text()
                if case == 'changed':
                    paths.desktop_entry.write_text(menu + '# user edit\n')
                    with self.assertRaisesRegex(DesktopError, 'could not be verified'):
                        desktop_integration.legacy_menu_image(env)
                    continue
                else:
                    command = f'"{image}" --other' if case == 'arguments' else f'"{paths.launcher}"'
                    paths.desktop_entry.write_text(menu.replace(f'Exec="{image}"', 'Exec=' + command))
                    self._record_menu(paths)
                self.assertIsNone(desktop_integration.legacy_menu_image(env))

    def test_legacy_update_rolls_back_if_shortcut_write_fails(self):
        env, paths, image, checksum, manifest = self._legacy_install()
        shortcut = paths.home / 'Schreibtisch/embercade.desktop'
        shortcut.parent.mkdir()
        shortcut.write_text('personal shortcut')
        before = self._snapshot(image, checksum, manifest, paths.desktop_entry, shortcut)
        with self.assertRaises(DesktopError):
            integrate(env, replace_legacy=image, shortcut=True)
        self.assertEqual(self._snapshot(*before), before)

    def test_legacy_update_during_a_session_does_not_touch_the_image(self):
        from embercade.update_starter import shared_session
        env, paths, image, checksum, manifest = self._legacy_install()
        before = self._snapshot(image, checksum, manifest)
        with shared_session(env), self.assertRaisesRegex(DesktopError, 'Close Embercade'):
            integrate(env, replace_legacy=image)
        self.assertEqual(self._snapshot(*before), before)
        self.assertFalse((paths.state_root / 'image-backups').exists())

    def test_failed_legacy_image_replacement_restores_active_files(self):
        env, paths, image, checksum, manifest = self._legacy_install()
        before = self._snapshot(image, checksum, manifest, paths.manifest, paths.desktop_entry, paths.launcher)
        replace = os.replace
        failed = []

        def fail_once(src, dst):
            if Path(dst) == image and not failed:
                failed.append(dst)
                raise OSError(errno.ENOSPC, 'disk full')
            return replace(src, dst)

        with patch('embercade.desktop_integration.os.replace', side_effect=fail_once):
            with self.assertRaises((OSError, DesktopError)):
                integrate(env, replace_legacy=image)
        self.assertTrue(failed)
        self.assertEqual(self._snapshot(*before), before)
