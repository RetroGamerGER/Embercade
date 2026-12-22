"""User-local AppImage/menu integration with explicit ownership and rollback.

Classic installations continue to use install_user and its existing manifest.
An AppImage can be retained at a stable local filename independent of its source.
"""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from embercade.installer import (
    InstallationError, UserInstallPaths, install_user, _desktop_exec_quote, _load_install_manifest,
)
from embercade.paths import EmbercadePaths
from embercade.update_starter import (
    KEY, STARTER, DesktopError, _commit, _finish, _hash, _is_shortcut,
    _backup, _lock, _lock_emulators, _manifest, _safe, _stage, _sync_directory,
    _Installation, _write_json, managed_version, public_key, starter_source, version_tuple,
)
from embercade.version import FRONTEND_PRODUCT_LABEL, __version__


def _desktop_folder(env):
    home = Path(env.get('HOME',str(Path.home()))).expanduser().absolute()
    executable = shutil.which('xdg-user-dir', path=env.get('PATH',''))
    if executable:
        result = subprocess.run([executable,'DESKTOP'], env=dict(env), capture_output=True, text=True, timeout=5)
        if result.returncode == 0 and result.stdout.strip():
            folder = Path(result.stdout.strip())
            if _is_shortcut(folder/'embercade.desktop', home):
                return folder
    # No assumption about a translated Desktop directory when xdg-user-dir is
    # unavailable: its existing per-user configuration remains authoritative.
    config = Path(env.get('XDG_CONFIG_HOME',home/'.config'))/'user-dirs.dirs'
    if config.is_file():
        for line in config.read_text().splitlines():
            if line.startswith('XDG_DESKTOP_DIR="') and line.endswith('"'):
                text = line[len('XDG_DESKTOP_DIR="'):-1].replace('$HOME',str(home))
                folder = Path(text)
                if _is_shortcut(folder/'embercade.desktop', home):
                    return folder
    raise DesktopError('No Desktop folder is configured; use the application menu or configure it in your desktop settings')


def _owned_file(path: Path) -> None:
    _safe(path)
    if not path.is_file() or path.stat().st_uid != os.getuid():
        raise DesktopError('Expected a user-owned Embercade file')


def legacy_menu_image(environment) -> Path | None:
    """Only recognize a direct, receipted classic menu entry, never scan downloads."""
    paths = UserInstallPaths.from_environment(environment)
    if not paths.manifest.is_file():
        return None
    _owned_file(paths.desktop_entry)
    text = paths.desktop_entry.read_bytes()
    commands = [line for line in text.decode().splitlines() if line.startswith('Exec=')]
    if len(commands) != 1:
        return None
    match = re.search(r'/(Embercade-[0-9]+(?:\.[0-9]+){1,2}-x86_64\.AppImage)"$', commands[0])
    if not match:
        return None
    target = paths.home / 'Applications/Embercade' / match[1]
    if commands[0] != 'Exec=' + _desktop_exec_quote(target):
        return None
    _owned_file(paths.manifest)
    try:
        receipt = _load_install_manifest(paths)
    except InstallationError as error:
        raise DesktopError('The previous AppImage could not be verified') from error
    if not receipt or receipt.get('desktop_entry_sha256') != hashlib.sha256(text).hexdigest():
        raise DesktopError('The previous AppImage could not be verified')
    _owned_file(target)
    return target


def _check_image(path: Path) -> None:
    _owned_file(path)
    with path.open('rb') as stream:
        header = stream.read(16)
    if header[:4] != b'\x7fELF' or header[8:11] != b'AI\x02' or not os.access(path, os.X_OK):
        raise DesktopError('Use the user-owned executable Embercade AppImage')


def _check_sidecars(image: Path, digest: str, *, installed: bool) -> tuple[dict, dict | None]:
    """Record the exact bytes we verified, so later edits cannot be adopted."""
    error = 'The previous AppImage could not be verified' if installed else 'Invalid source AppImage metadata'
    checksums = {}
    metadata = None
    checksum = image.with_suffix('.AppImage.sha256')
    manifest = image.with_suffix('.manifest.json')
    for path in (checksum, manifest):
        _safe(path)
        if not path.exists():
            continue
        _owned_file(path)
        if path.stat().st_size > (4096 if path == checksum else 16 * 1024**2):
            raise DesktopError(error)
        raw = path.read_bytes()
        checksums[path] = hashlib.sha256(raw).hexdigest()
        if path == checksum:
            if raw.rstrip(b'\r\n') != f'{digest}  {image.name}'.encode():
                raise DesktopError(error)
        else:
            try:
                metadata = json.loads(raw)
            except ValueError as exc:
                raise DesktopError(error) from exc
            expected = dict(filename=image.name, sha256=digest, size=image.stat().st_size)
            if not isinstance(metadata, dict) or metadata.get('image') != expected:
                raise DesktopError(error)
            version = metadata.get('package_version')
            # The original private 1.0 build predates stable package versions.
            if installed:
                if version != '0.1.dev0' and version_tuple(version) > version_tuple(__version__):
                    raise DesktopError('The installed version is newer than this AppImage')
            elif version != __version__:
                raise DesktopError(error)
    if installed and not checksums:
        raise DesktopError(error)
    return checksums, metadata


@contextmanager
def _replace_legacy(paths, env, target, source, current, incoming):
    """Preserve the Steam path. Roll back the image if shortcut registration fails."""
    old, _ = _check_sidecars(target, current, installed=True)
    _, metadata = _check_sidecars(source, incoming, installed=False)
    checksum = target.with_suffix('.AppImage.sha256')
    manifest = target.with_suffix('.manifest.json')
    replacements = {checksum: f'{incoming}  {target.name}\n'.encode()}
    if metadata:
        metadata['image']['filename'] = target.name
        replacements[manifest] = (json.dumps(metadata, indent=2, sort_keys=True) + '\n').encode()
    old[target] = current
    base = paths.state_root / 'image-backups'
    _safe(base)
    base.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix='.embercade-update-') as name:
        work = Path(name)
        _stage(work / target.name, source, incoming, 0o700)
        for path, data in replacements.items():
            _stage(work / path.name, data, hashlib.sha256(data).hexdigest(), 0o600)
        # Keep a separate, verified copy even after a successful update.
        backup = Path(tempfile.mkdtemp(dir=base, prefix='wizard-'))
        try:
            for path, digest in old.items():
                _stage(backup / path.name, path, digest, 0o700 if path == target else 0o600)
            _sync_directory(backup)
            _sync_directory(base)
        except BaseException:
            shutil.rmtree(backup)
            raise
        # Same-volume rollback is possible even when XDG_STATE_HOME is on another disk.
        if legacy_menu_image(env) != target:
            raise DesktopError('The previous AppImage could not be verified')
        for path in (checksum, manifest, target):
            _safe(path)
            if (_hash(path) if path.exists() else None) != old.get(path):
                raise DesktopError('The previous AppImage could not be verified')
            if path in old:
                _backup(path, work / ('old-' + path.name), old[path])
        changed = []
        try:
            for path in (checksum, manifest, target):
                staged = work / path.name
                if staged.exists():
                    os.replace(staged, path)
                elif path in old:
                    # Only the previous release had an external manifest.
                    path.unlink()
                else:
                    continue
                changed.append(path)
            _sync_directory(target.parent)
            if _hash(target) != incoming:
                raise DesktopError('Installed AppImage verification failed')
            yield backup
        except BaseException:
            for path in reversed(changed):
                if path in old:
                    os.replace(work / ('old-' + path.name), path)
                else:
                    path.unlink(missing_ok=True)
            _sync_directory(target.parent)
            raise


def _menu_text(launcher: Path) -> bytes:
    return ('[Desktop Entry]\nType=Application\nName=' + FRONTEND_PRODUCT_LABEL + '\n'
            'Exec=' + _desktop_exec_quote(launcher) + '\nIcon=embercade\n'
            'Categories=Game;Emulator;\nTerminal=false\nStartupNotify=true\nStartupWMClass=embercade\n'
            'X-Embercade-Managed=appimage\n').encode()


def migration_offer(environment) -> dict | None:
    from embercade.starter_migration import preview
    return preview(environment)


def integrate(environment, *, menu=True, shortcut=False, local_image=True, replace_legacy=None,
              migrate_to_starter=None, migrate_steam=False, shortcuts_only=False) -> dict:
    from embercade.steam import steam_target_status

    if shortcuts_only and (not local_image or replace_legacy is not None
                           or (migrate_to_starter is not None and not migrate_steam)):
        raise DesktopError('Cannot change the installed AppImage while editing shortcuts')
    if migrate_to_starter is not None:
        if not menu or not local_image or shortcut or replace_legacy is not None:
            raise DesktopError('Choose starter migration separately from manual installation')
    elif migrate_steam:
        raise DesktopError('Confirm the previous installation before switching Steam')
    paths = UserInstallPaths.from_environment(environment)
    EmbercadePaths.from_environment(environment).validate_application_boundary(environment,
        targets=(paths.state_root, paths.icon, paths.desktop_entry, paths.data_root))
    _safe(paths.state_root)
    paths.state_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        with ExitStack() as locks:
            installing = not shortcuts_only and local_image and environment.get('EMBERCADE_APPIMAGE') == '1'
            if installing:
                locks.enter_context(_lock(paths.state_root / 'appimage.lock'))
            locks.enter_context(_lock(paths.state_root / 'desktop.lock'))
            if installing:
                _lock_emulators(paths, locks)
            if shortcuts_only:
                # The update starter holds appimage.lock for the whole session.
                # Never replace its image or replay an interrupted install here.
                app = _Installation(environment)
                _safe(app.journal)
                if (environment.get('EMBERCADE_APPIMAGE') != '1' or app.journal.exists()
                        or managed_version(environment) != __version__):
                    raise DesktopError('This installation needs an official AppImage with its update starter')
                prior = app.registered(verify=True)
                if migrate_to_starter is None:
                    result = _refresh_shortcuts(environment, paths, app, prior, menu, shortcut)
            if migrate_to_starter is not None:
                from embercade.starter_migration import migrate
                return migrate(environment, paths, Path(migrate_to_starter), migrate_steam)
            if not shortcuts_only:
                result = _integrate(environment, paths, menu, shortcut, local_image, replace_legacy)
    except BlockingIOError as error:
        raise DesktopError('Close Embercade and all running games before updating') from error

    launcher = Path(result['launcher'])
    result.update(menu=menu, shortcut=shortcut, version=__version__,
                  steam_target=steam_target_status(environment, launcher))
    return result


def _refresh_shortcuts(env, paths, app, prior, menu, shortcut):
    """Only update selected launcher entries for the already verified installation."""
    text = _menu_text(app.starter)
    digest = hashlib.sha256(text).hexdigest()
    targets = set()
    if menu:
        targets.add(paths.desktop_entry)
    if shortcut:
        targets.add(_desktop_folder(env)/'embercade.desktop')
    EmbercadePaths.from_environment(env).validate_application_boundary(env, targets=tuple(targets))
    with ExitStack() as staged:
        missing = {}
        for target in targets:
            _safe(target)
            if target.exists():
                _owned_file(target)
                if _hash(target) != digest or not os.access(target, os.X_OK):
                    raise DesktopError('An integration file already exists and is not managed or has changed; nothing overwritten')
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            folder = staged.enter_context(tempfile.TemporaryDirectory(dir=target.parent, prefix='.embercade-link-'))
            missing[target] = Path(folder) / target.name
            _stage(missing[target], text, digest, 0o755)
        # The installed starter can predate this editor. Keep the existing
        # receipt format and transaction, including any scheduled update. Record
        # missing entries before publication, so an interruption is equivalent
        # to a deleted shortcut and a retry is safe. Never replace a racing file.
        files = {**prior['files'], **{str(path): digest for path in missing}}
        if files != prior['files']:
            _write_json(app.receipt, dict(prior, files=files))
        for target, source in missing.items():
            os.link(source, target)
            _sync_directory(target.parent)
    return dict(launcher=str(app.starter), local_image=True, image=str(app.image),
                image_status='', backup='')


def _integrate(environment, paths, menu, shortcut, local_image, replace_legacy) -> dict:
    env = dict(environment)
    if not env.get('EMBERCADE_PREFIX'):
        raise DesktopError('Desktop integration requires an installed Embercade or its AppImage')
    prefix = Path(env['EMBERCADE_PREFIX'])
    mounted = env.get('EMBERCADE_APPIMAGE') == '1'
    if mounted:
        image = Path(env.get('APPIMAGE', ''))
        appdir = Path(env.get('APPDIR', ''))
        if not image.is_absolute() or prefix.resolve() != (appdir/'usr').resolve():
            raise DesktopError('Invalid mounted AppImage environment')
        _check_image(image)
    elif prefix.resolve() != paths.prefix.resolve():
        raise DesktopError('Use the installed application for desktop integration')

    state = paths.state_root / 'desktop-integration.json'
    journal = paths.state_root / 'desktop-integration.pending'
    _finish(paths, state, journal, resume=True)
    prior = _manifest(state)
    existing = prior.get('updates')
    if existing is not None and (not mounted or not local_image or paths.manifest.is_file()
                                 or not (appdir / KEY).is_file()):
        raise DesktopError('This installation needs an official AppImage with its update starter')
    legacy = legacy_menu_image(env) if mounted and local_image else None
    if replace_legacy is not None and (not legacy or Path(replace_legacy) != legacy):
        raise DesktopError('The previous AppImage could not be verified')

    if paths.manifest.is_file():
        # A classic menu can reference a separate AppImage. The classic prefix,
        # launcher, menu and their installer receipt stay under install_user.
        if not legacy:
            install_user(paths.prefix, environment=env, dry_run=True)
        targets = {}
        if shortcut:
            targets[_desktop_folder(env)/'embercade.desktop'] = paths.desktop_entry.read_bytes()
        if not legacy:
            _commit(paths, targets, paths.launcher, prior)
            return dict(launcher=str(paths.launcher), local_image=False, image='', backup='',
                        image_status='kept' if mounted and local_image else '')
        EmbercadePaths.from_environment(env).validate_application_boundary(env, targets=(legacy,))
        _check_image(legacy)
        current = _hash(legacy)
        incoming = current if legacy == image else _hash(image)
        # A standalone download often has no release manifest. Remember the
        # actual version with its digest, never infer it from the old alias.
        recorded = prior.get('legacy_image')
        if (isinstance(recorded, dict) and prior.get('launcher') == str(legacy)
                and recorded.get('sha256') == current
                and version_tuple(recorded.get('version')) > version_tuple(__version__)):
            raise DesktopError('The installed version is newer than this AppImage')
        identity = dict(version=__version__, sha256=incoming)
        result = dict(launcher=str(legacy), local_image=True, image=str(legacy),
                      image_status='current', backup='')
        if current == incoming:
            _commit(paths, targets, legacy, prior, legacy_image=identity)
        else:
            if replace_legacy is None:
                raise DesktopError('Confirm the previous AppImage path before replacing it')
            with _replace_legacy(paths, env, legacy, image, current, incoming) as backup:
                _commit(paths, targets, legacy, prior, legacy_image=identity)
                result.update(image_status='updated', backup=str(backup))
        return result

    if not mounted:
        raise DesktopError('No verified classic installation was found')
    icon_source = prefix / 'share/embercade/resources/branding/icon/embercade-512.png'
    if not icon_source.is_file():
        raise DesktopError('Original Embercade icon is unavailable')

    launcher, status, updates = image, '', None
    local_target = paths.data_root / 'application/Embercade.AppImage'
    if local_image:
        launcher = local_target
        incoming = _hash(image)
        _safe(local_target)
        status = 'installed'
        if local_target.is_file():
            status = 'current' if _hash(local_target) == incoming else 'updated'
        marker = appdir / KEY
        if marker.is_file():
            key = public_key(marker)
            launcher = local_target.parent / STARTER
            updates = dict(channel='stable', version=__version__)
            if isinstance(existing, dict):
                if version_tuple(existing.get('version')) > version_tuple(__version__):
                    raise DesktopError('The installed version is newer than this AppImage')
                if prior['files'].get(str(local_target)) == incoming:
                    if existing.get('version') != __version__:
                        raise DesktopError('The selected AppImage does not match the running wizard')
                    updates = existing

    text = _menu_text(launcher)
    targets = {paths.icon: icon_source}
    if menu:
        targets[paths.desktop_entry] = text
    if shortcut:
        targets[_desktop_folder(env)/'embercade.desktop'] = text
    if updates:
        targets[launcher] = starter_source()
        targets[launcher.parent / KEY] = key
    if local_image:
        targets[local_target] = image
    _commit(paths, targets, launcher, prior, updates=updates)
    updater = shutil.which('update-desktop-database', path=env.get('PATH',''))
    if updater and menu:
        subprocess.run([updater, str(paths.desktop_entry.parent)], env=env, capture_output=True, check=False)
    return dict(launcher=str(launcher), local_image=local_image, image_status=status, backup='',
                image=str(local_target if local_image else image))
