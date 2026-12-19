"""One-time, opt-in transfer of existing desktop entries to the managed launcher."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import uuid

from embercade import steam
from embercade.desktop_integration import (
    _check_image, _check_sidecars, _menu_text, _owned_file, legacy_menu_image,
)
from embercade.installer import (
    APP_ICON_RELATIVE, InstallationError, UserInstallPaths, _desktop_exec_quote,
    _existing_installation, _load_install_manifest,
)
from embercade.paths import EmbercadePaths
from embercade.update_starter import (
    KEY, DesktopError, _Installation, _commit, _finish, _hash, _is_shortcut, _manifest,
    _safe, _stage, _sync_directory, _write_json, public_key, starter_source, version_tuple,
)
from embercade.version import __version__

INVALID = 'The previous installation could not be verified'
OFFICIAL = 'This migration needs an official AppImage'


def _entry(path, launcher, digest):
    _owned_file(path)
    text = path.read_bytes()
    commands = [line for line in text.decode().splitlines() if line.startswith('Exec=')]
    if (hashlib.sha256(text).hexdigest() != digest
            or commands != ['Exec=' + _desktop_exec_quote(launcher)]):
        raise DesktopError(INVALID)


def _recorded_target(record):
    if not isinstance(record, dict) or not re.fullmatch('[a-f0-9]{32}', str(record.get('id'))):
        raise DesktopError(INVALID)
    if not isinstance(record.get('old'), str):
        raise DesktopError(INVALID)
    old = Path(record['old'])
    if not old.is_absolute() or '..' in old.parts:
        raise DesktopError(INVALID)
    return old


def _previous(env, paths, app, prior):
    """Use receipted paths only. No file discovery or execution of older programs."""
    _safe(paths.manifest)
    if 'updates' in prior:
        if paths.manifest.exists():
            raise DesktopError(INVALID)
        record = prior.get('migration')
        return _recorded_target(record) if record else None
    if paths.manifest.exists():
        old = legacy_menu_image(env) or paths.launcher
        receipt = _load_install_manifest(paths)
        if not receipt:
            raise DesktopError(INVALID)
        digest = receipt.get('desktop_entry_sha256')
    else:
        if not prior.get('launcher'):
            return None
        if not isinstance(prior['launcher'], str):
            raise DesktopError(INVALID)
        old = Path(prior['launcher'])
        if (not old.is_absolute() or '..' in old.parts or old == app.starter
                or not re.fullmatch(r'Embercade(?:-[0-9]+(?:\.[0-9]+){1,2}(?:-x86_64)?)?\.AppImage', old.name)):
            return None
        digest = prior['files'].get(str(paths.desktop_entry))
    _entry(paths.desktop_entry, old, digest)
    return old


def _source(env):
    appdir = Path(env.get('APPDIR', ''))
    image = Path(env.get('APPIMAGE', ''))
    if (env.get('EMBERCADE_APPIMAGE') != '1' or not image.is_absolute() or not appdir.is_absolute()
            or Path(env.get('EMBERCADE_PREFIX', '')).resolve() != (appdir / 'usr').resolve()):
        raise DesktopError(OFFICIAL)
    _check_image(image)
    if not (appdir / KEY).is_file():
        raise DesktopError(OFFICIAL)
    return image, public_key(appdir / KEY)


def preview(env):
    """Keep the UI preview read-only and inexpensive. Confirm again under the locks."""
    try:
        _source(env)
        paths = UserInstallPaths.from_environment(env)
        app = _Installation(env)
        prior = _manifest(app.receipt)
        # A crash can leave the new menu and classic receipt side by side.
        # Keep a way back into setup. Only migrate() may replay the journal.
        _safe(app.journal)
        interrupted = _manifest(app.journal).get('migration') if app.journal.exists() else None
        old = _recorded_target(interrupted) if interrupted else _previous(env, paths, app, prior)
        if not old:
            return None
        status = steam.steam_migration_status(env, old)
        pending = 'updates' in prior and not interrupted
        if pending and status not in ('ready', 'running'):
            return None
        return dict(old=str(old), launcher=str(app.starter), steam=status, pending=pending)
    except (OSError, ValueError, InstallationError, TypeError):
        return None


def _verify_previous(env, paths, app, prior, old):
    """Authorize only the classic menu/icon and already managed desktop shortcuts."""
    files = {}
    if app.receipt.exists():
        files[app.receipt] = _hash(app.receipt)
    if paths.manifest.exists():
        _owned_file(paths.manifest)
        files[paths.manifest] = _hash(paths.manifest)
        classic = _load_install_manifest(paths)
        if not classic:
            raise DesktopError(INVALID)
        files[paths.desktop_entry] = classic['desktop_entry_sha256']
        if classic.get('icon_sha256'):
            if classic.get('icon_path') != str(paths.icon):
                raise DesktopError(INVALID)
            files[paths.icon] = classic['icon_sha256']
        if old == paths.launcher:
            _existing_installation(paths)
        else:
            _check_image(old)
            files[old] = _hash(old)
            sidecars, _ = _check_sidecars(old, files[old], installed=True)
            files.update(sidecars)
            identity = prior.get('legacy_image')
            if identity is not None and not isinstance(identity, dict):
                raise DesktopError(INVALID)
            if identity and identity.get('sha256') == files[old]:
                if version_tuple(identity.get('version')) > version_tuple(__version__):
                    raise DesktopError('The installed version is newer than this AppImage')
    else:
        _check_image(old)
        files[paths.desktop_entry] = prior['files'][str(paths.desktop_entry)]
        if old == app.image:
            files[old] = prior['files'].get(str(old))
        if str(paths.icon) in prior['files']:
            files[paths.icon] = prior['files'][str(paths.icon)]

    shortcuts = []
    for name, digest in prior['files'].items():
        target = Path(name)
        if target == paths.desktop_entry or not _is_shortcut(target, paths.home):
            continue
        _safe(target)
        if not target.exists():
            continue
        _entry(target, old, digest)
        files[target] = digest
        shortcuts.append(target)
    EmbercadePaths.from_environment(env).validate_application_boundary(env, targets=tuple(files))
    for target, digest in files.items():
        _owned_file(target)
        if _hash(target) != digest:
            raise DesktopError(INVALID)
    # A previous unregistered install in the managed folder needs separate review.
    for target in (app.image, app.starter, app.key, paths.icon):
        _safe(target)
        if target.exists() and target not in files:
            raise DesktopError(INVALID)
    return files, shortcuts


def _save_originals(paths, old, files):
    root = paths.state_root / 'starter-migrations'
    _safe(root)
    root.mkdir(mode=0o700, exist_ok=True)
    identifier = uuid.uuid4().hex
    backup = root / identifier
    backup.mkdir(mode=0o700)
    record = dict(id=identifier, old=str(old))
    if paths.manifest in files:
        record['classic_sha256'] = files[paths.manifest]
    try:
        originals = []
        for i, (path, digest) in enumerate(files.items()):
            # A menu and desktop shortcut have the same basename.
            name = path.name if path in (paths.manifest, paths.desktop_entry) else f'{i}-{path.name}'
            _stage(backup / name, path, digest, 0o600)
            originals.append(dict(path=str(path), file=name, sha256=digest,
                                  mode=stat.S_IMODE(path.stat().st_mode)))
        _write_json(backup / 'restore.json', dict(format=1, old=str(old), originals=originals))
        _sync_directory(root)
    except BaseException:
        shutil.rmtree(backup)
        raise
    return record


def migrate(env, paths, confirmed, migrate_steam):
    """Caller holds the desktop, AppImage and emulator-session locks."""
    source, key = _source(env)
    app = _Installation(env)
    _finish(app, app.receipt, app.journal, resume=True)
    prior = _manifest(app.receipt)
    old = _previous(env, paths, app, prior)
    if old is None or old != confirmed:
        raise DesktopError(INVALID)
    already = 'updates' in prior
    if not already:
        files, shortcuts = _verify_previous(env, paths, app, prior, old)
        _check_sidecars(source, _hash(source), installed=False)
        icon = Path(env['EMBERCADE_PREFIX']) / APP_ICON_RELATIVE
        if not icon.is_file():
            raise DesktopError(OFFICIAL)
        record = _save_originals(paths, old, files)
        text = _menu_text(app.starter)
        # Both launchers remain usable while switching the menu and shortcuts.
        targets = {app.image: source, app.key: key, app.starter: starter_source(), paths.icon: icon}
        targets.update({entry: text for entry in shortcuts})
        targets[paths.desktop_entry] = text
        _commit(paths, targets, app.starter, prior, migration=record,
                updates=dict(channel='stable', version=__version__))

    receipt = app.registered(verify=True)
    record = receipt['migration']
    _entry(paths.desktop_entry, app.starter, receipt['files'].get(str(paths.desktop_entry)))
    status = steam.steam_migration_status(env, old)
    steam_backup = None
    if migrate_steam and status == 'ready':
        try:
            steam_backup = steam.migrate_shortcut(env, old)
            status = steam.steam_migration_status(env, old)
        except steam.SteamError:
            status = steam.steam_migration_status(env, old)
            if status in ('', 'ready'):
                status = 'failed'
    return dict(launcher=str(app.starter), image=str(app.image), local_image=True, menu=True,
                shortcut=any(_is_shortcut(Path(name), paths.home) and Path(name) != paths.desktop_entry
                             for name in receipt['files']),
                version=receipt['updates']['version'], image_status='current' if already else 'migrated',
                backup=str(paths.state_root / 'starter-migrations' / record['id']),
                steam_target=status, steam_migrated=bool(steam_backup),
                steam_backup=str(steam_backup) if steam_backup else '')
