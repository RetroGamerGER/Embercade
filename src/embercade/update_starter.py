#!/usr/bin/python -I
"""The managed AppImage launcher and atomic file transaction.

Desktop integration installs this file verbatim. It must remain host-stdlib
only: a damaged replacement may fail before its runtime can be mounted.
"""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid


class DesktopError(ValueError):
    pass


def _safe(path: Path):
    if any(p.is_symlink() for p in (path,*path.parents)):
        raise DesktopError('Desktop integration target is symlinked')


def _hash(path: Path) -> str:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise DesktopError('Integration requires regular files')
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _sync_directory(directory: Path) -> None:
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_json(path: Path, data: dict) -> None:
    fd, name = tempfile.mkstemp(prefix='.desktop-manifest-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(data, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        _sync_directory(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def _manifest(state: Path) -> dict:
    _safe(state)
    data = json.loads(state.read_text()) if state.is_file() else {'files': {}}
    if (not isinstance(data, dict) or data.get('format', 1) != 1
            or not isinstance(data.get('files'), dict)):
        raise DesktopError('Invalid desktop integration manifest')
    return data


def _staging_paths(target: Path, transaction: str) -> tuple[Path, Path]:
    temporary = target.with_name(f'.embercade-integration-{transaction}-{target.name}')
    return temporary, temporary.with_name(temporary.name + '.previous')


def _classic_handoff(paths, migration):
    """Validate the saved owner of the two files shared with the classic installer."""
    identifier = migration.get('id') if isinstance(migration, dict) else None
    if not isinstance(identifier, str) or not re.fullmatch('[a-f0-9]{32}', identifier):
        raise DesktopError('Invalid starter migration')
    saved = paths.state_root / 'starter-migrations' / identifier / 'install-manifest.json'
    original = paths.state_root / 'install-manifest.json'
    _safe(saved)
    _safe(original)
    expected = migration.get('classic_sha256')
    if _hash(saved) != expected or (original.exists() and _hash(original) != expected):
        raise DesktopError('The previous installation could not be verified')
    data = json.loads(saved.read_bytes())
    if (not isinstance(data, dict) or data.get('format') != 1
            or data.get('desktop_entry') != str(paths.desktop_entry)):
        raise DesktopError('The previous installation could not be verified')
    owned = {str(paths.desktop_entry): data.get('desktop_entry_sha256')}
    if data.get('icon_path') == str(paths.icon):
        owned[str(paths.icon)] = data.get('icon_sha256')
    return original, owned


def _finish(paths, state: Path, journal: Path, *, resume=False) -> None:
    """Resolve a pending transaction under desktop.lock, including after process death."""
    _safe(journal)
    if not journal.exists():
        return
    pending = json.loads(journal.read_text())
    token = pending.get('transaction') if isinstance(pending, dict) else None
    if (not isinstance(token, str) or len(token) != 32 or uuid.UUID(token).hex != token
            or not isinstance(pending.get('changes'), dict)
            or not isinstance(pending.get('files'), dict)):
        raise DesktopError('Invalid pending desktop integration')
    changes = pending.pop('changes')
    consumed = pending.pop('consumed', None)
    prior = _manifest(state)
    committed = prior.get('transaction') == token
    retire = pending.pop('retire_classic', False)
    previous_files = prior['files']
    if retire:
        original, owned = _classic_handoff(paths, pending.get('migration'))
        previous_files = {**owned, **previous_files}
    folder = paths.data_root / 'application'
    allowed = {paths.icon, paths.desktop_entry, folder / IMAGE, folder / STARTER,
               folder / PREVIOUS, folder / KEY}
    for name, change in changes.items():
        target = Path(name)
        # The user may have reconfigured XDG_DESKTOP_DIR since the crash.
        if target not in allowed and not _is_shortcut(target, paths.home):
            raise DesktopError('Pending desktop integration belongs to a different location')
        _safe(target)
        if (not isinstance(change, dict) or change.get('mode') not in (0o644, 0o755)
                or change.get('after') != pending['files'].get(name) or 'before' not in change
                or (not committed and change['before'] is not None
                    and previous_files.get(name) != change['before'])):
            raise DesktopError('Pending desktop integration does not match the installation')

    # Files are published in journal order, with the local image last.
    # A matching last change proves publication reached the end. Earlier
    # entries may have been edited since then; keep their original receipts
    # so these edits cannot be mistaken for managed data.
    if resume and not committed and changes:
        last = next(reversed(changes))
        final = changes[last]
        if (Path(last).is_file() and _hash(Path(last)) == final['after']
                and (final['mode'] == 0o644 or os.access(last, os.X_OK))):
            _write_json(state, pending)
            committed = True

    for name, change in reversed(changes.items()):
        target = Path(name)
        temporary, backup = _staging_paths(target, token)
        _safe(backup)
        if not committed:
            # Never undo an unrelated edit made after the interruption.
            if backup.exists():
                if not target.exists() or _hash(target) == change['after']:
                    if _hash(backup) != change['before']:
                        raise DesktopError('Desktop integration backup has changed')
                    os.replace(backup, target)
            elif (change['before'] is None and not temporary.exists()
                  and target.exists() and _hash(target) == change['after']):
                target.unlink()
        temporary.unlink(missing_ok=True)
        backup.with_suffix('.partial').unlink(missing_ok=True)
        temporary.with_suffix('.partial').unlink(missing_ok=True)
        backup.unlink(missing_ok=True)
        if target.parent.is_dir():
            _sync_directory(target.parent)
    if committed and retire:
        # A registered starter must never compete with the classic installer.
        # The hash-verified backup remains available even after a power loss.
        original.unlink(missing_ok=True)
        _sync_directory(paths.state_root)
    if committed and consumed in (NEXT, PREVIOUS):
        # A crash can land between publishing the image and discarding the
        # staging name. In particular never leave the active file aliased to a
        # writable download or a no-longer-advertised rollback copy.
        source = folder / consumed
        _safe(source)
        if source.is_file() and (source.samefile(folder / IMAGE)
                                 or _hash(source) == pending['files'][str(folder / IMAGE)]):
            source.unlink()
            if consumed == NEXT:
                source.with_suffix('.json').unlink(missing_ok=True)
                source.with_suffix('.json.sig').unlink(missing_ok=True)
            _sync_directory(folder)
    journal.unlink()
    _sync_directory(journal.parent)


def _stage(target: Path, source: Path | bytes, expected: str, mode: int) -> None:
    with target.open('xb') as stream:
        if isinstance(source, bytes):
            stream.write(source)
        else:
            with source.open('rb') as original:
                shutil.copyfileobj(original, stream)
        stream.flush()
        os.fchmod(stream.fileno(), mode)
        os.fsync(stream.fileno())
    if _hash(target) != expected:
        raise DesktopError('Source changed while copying; retry integration')
    if mode & 0o100 and not os.access(target, os.X_OK):
        raise DesktopError('Desktop integration destination does not allow execution')


def _backup(target: Path, backup: Path, expected: str) -> None:
    """Keep the live path intact, including on volumes without hard links."""
    try:
        os.link(target, backup, follow_symlinks=False)
    except OSError as error:
        if error.errno not in (errno.EOPNOTSUPP, errno.EPERM, errno.EMLINK, errno.ENOSYS):
            raise
        partial = backup.with_suffix('.partial')
        _stage(partial, target, expected, target.stat().st_mode & 0o777)
        os.replace(partial, backup)
    else:
        if _hash(backup) != expected:
            raise DesktopError('Integration file changed during installation')
    _sync_directory(target.parent)


def _is_shortcut(target: Path, home: Path) -> bool:
    return (target.name == 'embercade.desktop' and target.parent != home
            and target.is_relative_to(home) and '..' not in target.parts)


def _commit(paths, targets, launcher, prior, *, updates=None, verified=None, legacy_image=None,
            migration=None):
    state = paths.state_root / 'desktop-integration.json'
    journal = paths.state_root / 'desktop-integration.pending'
    files = dict(prior['files'])
    retire = migration is not None and 'classic_sha256' in migration
    if retire:
        _, owned = _classic_handoff(paths, migration)
        files = {**owned, **files}
    changes = {}
    for target, source in targets.items():
        _safe(target)
        current = _hash(target) if target.exists() else None
        expected = hashlib.sha256(source).hexdigest() if isinstance(source, bytes) else _hash(source)
        previous = files.get(str(target))
        files[str(target)] = expected
        expected_digest = (verified or {}).get(target)
        if expected_digest is not None and expected_digest != expected:
            raise DesktopError('The verified update changed before installation')
        executable = target == launcher or target.suffix in ('.desktop', '.AppImage')
        if current == expected and (not executable or os.access(target, os.X_OK)):
            continue
        if current is not None and previous != current:
            raise DesktopError('An integration file already exists and is not managed or has changed; nothing overwritten')
        changes[str(target)] = dict(before=current, after=expected, mode=0o755 if executable else 0o644)

    if (migration is not None or changes or files != prior['files'] or prior.get('launcher') != str(launcher)
            or prior.get('updates') != updates or prior.get('legacy_image') != legacy_image):
        token = uuid.uuid4().hex
        for name in changes:
            Path(name).parent.mkdir(parents=True, exist_ok=True)
        receipt = dict(format=1, files=files, launcher=str(launcher), transaction=token)
        if updates is not None:
            receipt['updates'] = updates
        if legacy_image is not None:
            receipt['legacy_image'] = legacy_image
        if migration is not None or 'migration' in prior:
            receipt['migration'] = migration if migration is not None else prior['migration']
        pending = dict(receipt, changes=changes)
        if retire:
            pending['retire_classic'] = True
        if verified:
            consumed = targets[paths.image]
            pending['consumed'] = consumed.name
            files.pop(str(consumed), None)
        _write_json(journal, pending)
        try:
            for name, change in changes.items():
                target = Path(name)
                temporary, backup = _staging_paths(target, token)
                source = targets[target]
                if verified and target in verified and stat.S_IMODE(source.stat().st_mode) == change['mode']:
                    # Both verified images are already local, so avoid a second full copy.
                    _backup(source, temporary, change['after'])
                else:
                    _stage(temporary, source, change['after'], change['mode'])
                if change['before'] is not None:
                    _backup(target, backup, change['before'])
                elif target.exists():
                    raise DesktopError('Integration file appeared during installation')
                os.replace(temporary, target)
                _sync_directory(target.parent)
            # This atomic receipt replacement is the commit point.
            _write_json(state, receipt)
        finally:
            _finish(paths, state, journal)


IMAGE = 'Embercade.AppImage'
STARTER = 'embercade-start'
PREVIOUS = 'Embercade.previous.AppImage'
NEXT = 'Embercade.next.AppImage'
KEY = 'embercade-update-key.pem'
MAX_METADATA = 64 * 1024
MAX_IMAGE = 2 * 1024**3
ACTIONS = {'exit', 'startup', 'restart', 'rollback'}
TOKEN = 'EMBERCADE_START_TOKEN'


def starter_source() -> bytes:
    return Path(__file__).read_bytes()


def version_tuple(value):
    if not isinstance(value, str) or not re.fullmatch(r'(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}', value):
        raise DesktopError('Invalid stable release version')
    return tuple(map(int, value.split('.')))


def public_key(path: Path) -> bytes:
    """Only accept Ed25519 SubjectPublicKeyInfo, including its type and size."""
    _safe(path)
    if not path.is_file() or path.stat().st_size > 512:
        raise DesktopError('Missing update verification key')
    data = path.read_bytes()
    if not re.fullmatch(rb'-----BEGIN PUBLIC KEY-----\r?\nMCowBQYDK2VwAyEA[A-Za-z0-9+/]{43}=\r?\n-----END PUBLIC KEY-----\r?\n?', data):
        raise DesktopError('Invalid Ed25519 update verification key')
    return data


def verify_metadata(raw: bytes, signature: bytes, key: Path) -> dict:
    """Verify the exact downloaded bytes using the previously installed trust key."""
    if len(raw) > MAX_METADATA or len(signature) != 64:
        raise DesktopError('Invalid release metadata or signature size')
    try:
        # Ed25519 verification in OpenSSL needs a seekable input with a known size.
        with tempfile.TemporaryDirectory(prefix='embercade-verify-') as name:
            folder = Path(name)
            (folder/'key').write_bytes(public_key(key))
            (folder/'manifest').write_bytes(raw)
            (folder/'sig').write_bytes(signature)
            subprocess.run(
                ['/usr/bin/openssl', 'pkeyutl', '-verify', '-pubin', '-inkey', 'key',
                 '-rawin', '-in', 'manifest', '-sigfile', 'sig'],
                cwd=folder, env={'PATH': '/usr/bin'}, capture_output=True, timeout=10, check=True,
            )
        data = json.loads(raw)
        version = data['version']
        version_tuple(version)
        image = data['image']
        if (data['architecture'] != 'x86_64' or data['channel'] != 'stable' or data['python'] != '3.14'
                or image['filename'] != f'Embercade-{version}-x86_64.AppImage'
                or type(image['size']) is not int or not 0 < image['size'] <= MAX_IMAGE
                or not re.fullmatch('[a-f0-9]{64}', image['sha256'])):
            raise DesktopError('Release metadata does not match this installation')
        return data
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, json.JSONDecodeError,
            UnicodeDecodeError, RecursionError) as error:
        raise DesktopError('Cannot verify release metadata or signature') from error


class _Installation:
    """Subset of UserInstallPaths available even when no AppImage can run."""

    def __init__(self, env=None):
        self.env = os.environ if env is None else env
        self.home = Path(self.env.get('HOME', str(Path.home()))).expanduser().absolute()
        data = Path(self.env.get('XDG_DATA_HOME', self.home/'.local/share')).expanduser().absolute()
        state = Path(self.env.get('XDG_STATE_HOME', self.home/'.local/state')).expanduser().absolute()
        self.icon = data/'icons/hicolor/512x512/apps/embercade.png'
        self.desktop_entry = data/'applications/embercade.desktop'
        self.data_root = data/'embercade'
        self.state_root = state/'embercade'
        self.receipt = self.state_root/'desktop-integration.json'
        self.journal = self.state_root/'desktop-integration.pending'
        self.plan = self.state_root/'update-plan.json'
        self.notice = self.state_root/'update-notice.json'
        self.folder = self.data_root/'application'
        self.image = self.folder/IMAGE
        self.starter = self.folder/STARTER
        self.key = self.folder/KEY
        self.previous = self.folder/PREVIOUS
        self.candidate = self.folder/NEXT

    def registered(self, *, verify=False, fallback=False):
        receipt = _manifest(self.receipt)
        updates = receipt.get('updates')
        if (receipt.get('launcher') != str(self.starter)
                or (self.state_root/'install-manifest.json').exists()
                or not isinstance(updates, dict) or updates.get('channel') != 'stable'):
            raise DesktopError('Run setup from the official AppImage to enable managed updates')
        version_tuple(updates.get('version'))
        if fallback:
            if not updates.get('trial'):
                raise DesktopError('No unconfirmed upgrade')
            version_tuple(updates.get('previous'))
        for target in (self.previous if fallback else self.image, self.starter, self.key):
            _safe(target)
            if (not target.is_file() or target.stat().st_uid != os.getuid()
                    or (target != self.key and not os.access(target, os.X_OK))
                    or not receipt['files'].get(str(target))
                    or (verify and receipt['files'][str(target)] != _hash(target))):
                raise DesktopError('Managed installation was modified outside Embercade')
        return receipt

    def session(self):
        token = self.env.get(TOKEN, '')
        if not re.fullmatch('[a-f0-9]{32}', token):
            raise DesktopError('No supervised AppImage session')
        return self.state_root/f'.appimage-session-{token}.json'


def _read_record(path):
    _safe(path)
    if not path.exists():
        return {}
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise DesktopError('Invalid update record')
    return data


@contextmanager
def _lock(path, *, shared=False, directory=False):
    _safe(path)
    flags = os.O_DIRECTORY | os.O_RDONLY if directory else os.O_CREAT | os.O_RDWR
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or not (directory or stat.S_ISREG(info.st_mode)):
            raise DesktopError('Invalid Embercade session lock')
        fcntl.flock(fd, fcntl.LOCK_SH if shared else fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


@contextmanager
def shared_session(env=None):
    """Cover both supervised and direct launches, even if the starter dies."""
    paths = _Installation(env)
    if paths.env.get('EMBERCADE_APPIMAGE') != '1':
        yield
        return
    _safe(paths.state_root)
    paths.state_root.mkdir(parents=True, mode=0o700, exist_ok=True)
    with _lock(paths.state_root/'appimage.lock', shared=True):
        yield


def candidate_path(env=None) -> Path:
    return _Installation(env).candidate


def managed_launcher(env=None) -> Path | None:
    """Steam should retain the supervised path even on explicit CLI registration."""
    paths = _Installation(env)
    if paths.env.get('APPIMAGE') != str(paths.image):
        return None
    try:
        paths.registered(verify=True)
    except (OSError, ValueError):
        return None
    return paths.starter


def managed_version(env=None) -> str:
    paths = _Installation(env)
    try:
        if paths.env.get('APPIMAGE') == str(paths.image):
            session = _read_record(paths.session())
            receipt = paths.registered()
            if session.get('transaction') == receipt['transaction']:
                return receipt['updates']['version']
    except (OSError, ValueError, KeyError):
        pass
    return ''


def _status(field, env):
    paths = _Installation(env)
    try:
        return paths.registered()['updates'].get(field, '')
    except (OSError, ValueError):
        return ''


def previous_version(env=None) -> str:
    return _status('previous', env) if _Installation(env).previous.is_file() else ''


def rejected_version(env=None) -> str:
    return _status('rejected', env)


def planned_action(env=None) -> str:
    paths = _Installation(env)
    try:
        plan = _read_record(paths.plan)
        if plan.get('action') in ACTIONS and plan.get('transaction') == paths.registered()['transaction']:
            return plan['action']
    except (OSError, ValueError, KeyError):
        pass
    return 'none'


def schedule(action, version='', sha256='', env=None):
    """Record intent, never install in the UI/session process."""
    paths = _Installation(env)
    if action == 'none' and not paths.plan.exists():
        return
    with _lock(paths.state_root/'desktop.lock'):
        _safe(paths.plan)
        if action == 'none':
            paths.plan.unlink(missing_ok=True)
            _sync_directory(paths.state_root)
            return
        current = managed_version(paths.env)
        if not current or action not in ACTIONS:
            raise DesktopError('Update requires a supervised managed AppImage')
        if action == 'rollback':
            if not previous_version(paths.env):
                raise DesktopError('No previous release is available')
        elif (version_tuple(version) <= version_tuple(current)
              or not re.fullmatch('[a-f0-9]{64}', sha256)):
            raise DesktopError('Expected a verified newer release')
        _write_json(paths.plan, dict(action=action, version=version, sha256=sha256,
                                      transaction=paths.registered()['transaction']))


def signal_session(event, env=None):
    if event not in ('ready', 'quit'):
        raise DesktopError('Unknown session event')
    paths = _Installation(env)
    if not paths.env.get(TOKEN):
        return
    path = paths.session()
    session = _read_record(path)
    if session:
        if event == 'ready':
            # A ready frontend completes a trial even if the starter dies later.
            with _lock(paths.state_root/'desktop.lock'):
                receipt = paths.registered()
                updates = receipt['updates']
                if (session.get('transaction') == receipt['transaction']
                        and (updates.get('trial') or updates.get('rollback_notice'))):
                    updates.pop('trial', None)
                    updates.pop('rollback_notice', None)
                    _write_json(paths.receipt, receipt)
        session[event] = True
        _write_json(path, session)


def _check_download(paths, plan):
    candidate = paths.candidate
    manifest = candidate.with_suffix('.json')
    signature = candidate.with_suffix('.json.sig')
    for path in (candidate, manifest, signature):
        _safe(path)
        if not path.is_file() or path.stat().st_uid != os.getuid():
            raise DesktopError('Missing managed update files')
    if manifest.stat().st_size > MAX_METADATA or signature.stat().st_size != 64:
        raise DesktopError('Invalid update metadata')
    metadata = verify_metadata(manifest.read_bytes(), signature.read_bytes(), paths.key)
    image = metadata['image']
    with candidate.open('rb') as stream:
        header = stream.read(16)
    if (metadata['version'] != plan['version'] or image['sha256'] != plan['sha256']
            or candidate.stat().st_size != image['size']
            or header[:4] != b'\x7fELF' or header[8:11] != b'AI\x02'
            or not os.access(candidate, os.X_OK)
            or os.uname().machine != 'x86_64' or sys.version_info[:2] != (3, 14)):
        raise DesktopError('Incompatible update or unexpected image')


def _activate(paths, receipt, plan):
    """Use the same journal as manual setup. The live image is published last."""
    current = receipt['updates']
    files = receipt['files']
    if plan['action'] == 'rollback':
        version = current.get('previous')
        version_tuple(version)
        if not files.get(str(paths.previous)):
            raise DesktopError('No verified previous release')
        _safe(paths.previous)
        updates = dict(channel='stable', version=version, rejected=current['version'], rollback_notice=True)
        _commit(paths, {paths.image: paths.previous}, paths.starter, receipt,
                updates=updates, verified={paths.image: files[str(paths.previous)]})
    else:
        if version_tuple(plan.get('version')) <= version_tuple(current['version']):
            raise DesktopError('Only a newer stable release may be installed')
        _check_download(paths, plan)
        updates = dict(channel='stable', version=plan['version'], previous=current['version'], trial=True)
        _commit(paths, {paths.previous: paths.image, paths.image: paths.candidate},
                paths.starter, receipt, updates=updates,
                verified={paths.previous: files[str(paths.image)], paths.image: plan['sha256']})
    paths.plan.unlink(missing_ok=True)
    _sync_directory(paths.state_root)


def _lock_emulators(paths, locks):
    directory = paths.state_root/'emulator-sessions'
    _safe(directory)
    if directory.is_dir():
        for profile in sorted(directory.iterdir()):
            if profile.is_dir():
                locks.enter_context(_lock(profile, directory=True))


def _transition(paths, event, transaction=None):
    """Never wait for or interrupt a running game or another frontend."""
    with ExitStack() as locks:
        locks.enter_context(_lock(paths.state_root/'appimage.lock'))
        locks.enter_context(_lock(paths.state_root/'desktop.lock'))
        _finish(paths, paths.receipt, paths.journal, resume=True)
        receipt = paths.registered()
        if event != 'startup' and receipt['transaction'] != transaction:
            return
        if event == 'failure':
            if not receipt['updates'].get('trial'):
                return
            plan = {'action': 'rollback'}
        else:
            plan = _read_record(paths.plan)
            wanted = {'startup'} if event == 'startup' else {'exit', 'restart', 'rollback'}
            if plan.get('transaction') != receipt['transaction'] or plan.get('action') not in wanted:
                return
        _lock_emulators(paths, locks)
        try:
            _activate(paths, paths.registered(verify=True), plan)
        except (OSError, ValueError, KeyError):
            # Do not keep automatically retrying a broken or altered candidate.
            paths.plan.unlink(missing_ok=True)
            _write_json(paths.notice, {'notice': 'failed'})
            raise
        return plan['action']


def _attempt(paths, event, transaction=None):
    try:
        return _transition(paths, event, transaction)
    except BlockingIOError:
        # Keep the plan. A later clean exit/start can retry when everyone is idle.
        action = planned_action(paths.env)
        if ((event == 'startup' and action == 'startup')
                or (event == 'exit' and action in ('exit', 'restart', 'rollback'))):
            try:
                _write_json(paths.notice, {'notice': 'deferred'})
            except OSError:
                pass
        return None
    except (OSError, ValueError, KeyError) as error:
        # A failed check must not stop the current installation from starting.
        print(f'Embercade update deferred: {error}', file=sys.stderr)
        return None


def _run_child(paths, args):
    with _lock(paths.state_root/'appimage.lock', shared=True):
        try:
            receipt = paths.registered(verify=True)
        except (DesktopError, OSError):
            # A damaged or user-modified trial must never be overwritten.
            # Run the recorded working version in place, without managed updates.
            paths.registered(verify=True, fallback=True)
            env = dict(paths.env, EMBERCADE_UPDATE_NOTICE='rollback')
            env.pop(TOKEN, None)
            return subprocess.run([str(paths.previous), *args], env=env, check=False).returncode, {}
        token = uuid.uuid4().hex
        env = dict(paths.env, EMBERCADE_START_TOKEN=token)
        env.pop('EMBERCADE_UPDATE_NOTICE', None)
        notice = _read_record(paths.notice).get('notice')
        if notice in ('failed', 'deferred'):
            env['EMBERCADE_UPDATE_NOTICE'] = notice
            paths.notice.unlink(missing_ok=True)
        if receipt['updates'].get('trial'):
            env['EMBERCADE_UPDATE_NOTICE'] = 'installed'
        elif receipt['updates'].get('rollback_notice'):
            env['EMBERCADE_UPDATE_NOTICE'] = 'rollback'
        session = _Installation(env).session()
        _write_json(session, {'transaction': receipt['transaction']})
        try:
            try:
                code = subprocess.run([str(paths.image), *args], env=env, check=False).returncode
            except OSError:
                code = 126
            status = _read_record(session)
        finally:
            session.unlink(missing_ok=True)
        return code, status


def _is_start(args):
    if args[:1] == ['--config']:
        args = args[2:]
    elif args and args[0].startswith('--config='):
        args = args[1:]
    return not args or args[0] == 'start'


def main(args):
    paths = _Installation()
    if Path(__file__).absolute() != paths.starter:
        raise DesktopError('Run the managed Embercade launcher from its installed location')
    if not _is_start(args):
        # Doctor, registration and setup commands must never apply a scheduled update.
        paths.registered(verify=True)
        return subprocess.run([str(paths.image), *args], check=False).returncode
    _attempt(paths, 'startup')
    while True:
        code, status = _run_child(paths, args)
        if status.get('ready') and status.get('quit') and code == 0:
            action = _attempt(paths, 'exit', status['transaction'])
            if action in ('restart', 'rollback'):
                # Only a new explicit request from a working frontend can repeat this.
                continue
        elif (status and not status.get('ready') and not status.get('quit')
              and code not in (0, -1, -2, -9, -15, 129, 130, 137, 143)):
            # Failed trials only. The restored image is never itself marked as a trial.
            if _attempt(paths, 'failure', status['transaction']) == 'rollback':
                continue
        return code


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, KeyError) as error:
        print(f'Embercade could not start: {error}', file=sys.stderr)
        sys.exit(1)
