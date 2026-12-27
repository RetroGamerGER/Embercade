"""Private, controller-managed snapshots of Embercade saves and emulator settings.

Archive paths are logical names. Neither a source link nor an archive member
can select a host path. Restores verify and stage everything before committing.
"""
from __future__ import annotations

from contextlib import contextmanager, ExitStack, suppress
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
import time
import uuid
import zipfile

from embercade.paths import EmbercadePaths
from embercade.update_starter import _safe, _lock, _sync_directory, _write_json

XENIA = ("xenia-edge", "xenia-canary")
FAILURES = (OSError, ValueError, RuntimeError, zipfile.BadZipFile, zipfile.LargeZipFile)
LIMITS = (3, 5, 10)
# Single-system snapshots never displace a manual collection backup.
MANUAL = ("all", "saves", "settings")
SCOPES = (*MANUAL, "xbox360", "shadps4")
SCHEDULES = ("off", "daily", "weekly", "core")
_INCREMENTAL = ("scheduled", "core")
# Keep partial recovery copies separate so they cannot retire a full one.
_RECOVERY = ("safety", "selection")
_ACTIONS = ("manual", "game", "switch", "update", *_RECOVERY, *_INCREMENTAL)
_NAME = re.compile(r"embercade-(\d{19})-([a-f0-9]{32})-([a-z0-9]+)-([a-z]+)-([a-f0-9]{64})\.zip")
_SETTINGS = {"Xenia", "XeniaCanary", "shadPS4", "dolphin-emu", "PCSX2", "retroarch", "rpcs3", "xemu"}
_SUFFIXES = {".cfg", ".ini", ".toml", ".json", ".yml", ".yaml", ".xml", ".rmp", ".opt", ".conf"}
_SKIP = {"cache", "caches", "dev_flash", "dev_hdd0", "dev_hdd1", "logs", "temp", "tmp",
         "bios", "firmware", "secrets", "keys", "sys_modules", "shaders", "content", "shader_cache"}
_PRIVATE = re.compile(rb"password|passwd|secret|token|api[_-]?key|web[_-]?key|screenscraper|"
                      rb"cheevos[._]|retroachievements|authorization|credential", re.I)
_CONFIG_LIMIT = 16 * 1024**2
_HEADROOM = 8 * 1024**2
_MAX_FILES = 200000


class BackupError(ValueError):
    """The snapshot or requested recovery could not be completed safely."""


@dataclass(frozen=True)
class Preferences:
    directory: Path | None = None
    automatic: bool = True
    keep: int = 5
    schedule: str = "off"


@dataclass(frozen=True)
class Snapshot:
    file: Path
    created: int
    owner: str
    scope: str
    reason: str
    digest: str
    size: int


@dataclass(frozen=True)
class SavedFile:
    # Relative to the saves folder even for Xbox 360 and shadPS4 snapshots.
    path: str
    size: int


def _read(path):
    _safe(path)
    if not path.exists():
        return {}
    with _regular(path) as stream:
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise BackupError("Invalid backup state")
    try:
        value = json.loads(raw)
    except RecursionError as exc:
        raise BackupError("Invalid backup state") from exc
    if not isinstance(value, dict):
        raise BackupError("Invalid backup state")
    return value


def _write(path, data):
    _safe(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_json(path, data)


def preferences(paths):
    data = _read(paths.config / "backups.json")
    folder, keep, automatic = data.get("directory"), data.get("keep", 5), data.get("automatic", True)
    schedule = data.get("schedule", "off")
    if (folder is not None and (not isinstance(folder, str) or not Path(folder).is_absolute())
            or type(keep) is not int or keep not in LIMITS or type(automatic) is not bool
            or schedule not in SCHEDULES):
        raise BackupError("Invalid backup preferences")
    return Preferences(Path(folder) if folder else None, automatic, keep, schedule)


def destination(paths, policy):
    if policy.directory is None:
        return paths.data / "backups"
    return policy.directory / "Embercade Backups"


def _folder(paths, policy, *, create=False):
    target = destination(paths, policy)
    if not target.is_absolute() or ".." in target.parts:
        raise BackupError("Invalid backup folder")
    _safe(target)
    paths.validate_application_boundary(os.environ, targets=(target,))
    if policy.directory is not None:
        # Never silently create a substitute for a disconnected volume.
        if not policy.directory.is_dir():
            raise BackupError("Backup volume unavailable")
        for root in (paths.config, paths.data, paths.state, paths.cache, paths.runtime):
            if target.is_relative_to(root.resolve()) or root.resolve().is_relative_to(target):
                raise BackupError("Backup inside a profile")
    for root in (paths.roms, paths.bios):
        if target.is_relative_to(root.resolve()) or root.resolve().is_relative_to(target):
            raise BackupError("Backup overlaps a collection")
    if policy.directory is not None and not create and not target.is_dir():
        raise BackupError("Reconnect the backup drive")
    if create:
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
    if target.exists():
        info = target.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise BackupError("Backup folder must be private")
    return target


def save_preferences(paths, policy):
    if (type(policy.automatic) is not bool or type(policy.keep) is not int or policy.keep not in LIMITS
            or policy.schedule not in SCHEDULES):
        raise BackupError("Invalid backup preferences")
    with _exclusive(paths):
        folder = _folder(paths, policy, create=True)
        with tempfile.TemporaryFile(dir=folder):
            pass
        _write(paths.config / "backups.json", {
            "directory": str(policy.directory) if policy.directory is not None else None,
            "automatic": policy.automatic, "keep": policy.keep, "schedule": policy.schedule,
        })


def _regular(path):
    _safe(path)
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
        os.close(fd)
        raise BackupError("Unexpected backup file")
    return os.fdopen(fd, "rb")


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns


def _hash(stream):
    stream.seek(0)
    return hashlib.file_digest(stream, "sha256").hexdigest()


def _describe(file):
    match = _NAME.fullmatch(file.name)
    if not match or match[3] not in SCOPES or match[4] not in _ACTIONS:
        return None
    info = file.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
        return None
    return Snapshot(file, int(match[1]), *match.groups()[1:], info.st_size)


def snapshots(paths):
    folder = _folder(paths, preferences(paths))
    if not folder.exists():
        return []
    entries = [item for f in folder.iterdir() if (item := _describe(f))]
    return sorted(entries, key=lambda item: item.created, reverse=True)


def _validate_profile(paths):
    paths.validate_application_boundary(os.environ)
    if any(r.status.startswith("OVERLAPS") for r in paths.validate_collection_roots()):
        raise BackupError("Collection overlaps a backup source")


@contextmanager
def _exclusive(paths):
    """Run after the frontend has released all its mounts."""
    from embercade.emulator_settings import PROVIDERS, ProfileBusy, profile_session, session_key
    _validate_profile(paths)
    _safe(paths.state)
    paths.state.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        with ExitStack() as locks:
            locks.enter_context(_lock(paths.state / "emulator-library.lock"))
            for key in sorted({session_key(p) for p in PROVIDERS}):
                _safe(paths.state / "emulator-sessions" / key)
                locks.enter_context(profile_session(paths, key, editing=True))
            yield
    except (BlockingIOError, ProfileBusy) as exc:
        raise BackupError("Embercade is busy") from exc


def _roots(paths, scope):
    if scope not in SCOPES:
        raise BackupError("Unknown backup scope")
    _validate_profile(paths)
    roots = {}
    if scope != "settings":
        roots["saves"] = paths.saves / scope if scope in ("xbox360", "shadps4") else paths.saves
    if scope != "saves":
        names = _SETTINGS
        if scope == "xbox360":
            names = {"Xenia", "XeniaCanary"}
        elif scope == "shadps4":
            names = {"shadPS4"}
        else:
            roots["batocera"] = paths.batocera_conf
        for name in sorted(names):
            roots[name] = paths.emulator_configs / name
    for root in roots.values():
        _safe(root)
    return roots


def _allowed(key, parts):
    if key == "batocera":
        return parts == ("batocera.conf",)
    if not parts or any(part in ("", ".", "..") or "\\" in part or "\0" in part for part in parts):
        return False
    if key == "saves":
        return True
    if any(p.lower() in _SKIP for p in parts[:-1]):
        return False
    return (Path(parts[-1]).suffix.lower() in _SUFFIXES
            and not re.search("password|passwd|secret|token|account|credential|keychain|cookie|auth[._-]", parts[-1], re.I))


def _sources(roots):
    for key, root in roots.items():
        if not root.exists():
            continue
        if key == "batocera":
            yield key + "/batocera.conf", root
            continue
        if not root.is_dir():
            raise BackupError("Invalid source folder")
        def failed(exc):
            raise exc
        for parent, directories, files in root.walk(on_error=failed):
            directories[:] = sorted(n for n in directories if key == "saves" or n.lower() not in _SKIP)
            for name in sorted(files):
                path = parent / name
                parts = path.relative_to(root).parts
                if key == "saves" and (path.is_symlink() or not _allowed(key, parts)):
                    raise BackupError("Cannot safely include a save file")
                if path.is_symlink() or not _allowed(key, parts):
                    continue
                yield "/".join((key, *parts)), path


def _private(stream):
    # Config files may contain account values supplied directly to an emulator.
    if os.fstat(stream.fileno()).st_size > _CONFIG_LIMIT:
        return True
    raw = stream.read()
    stream.seek(0)
    # Both Xenia builds describe a GPU query with the words "VIZ token".
    # Suppress only this documented phrase, never a complete line or file.
    raw = raw.replace(b"draws with a VIZ token. VIZ is the 360", b"")
    return bool(_PRIVATE.search(raw))


def _batocera_lines(stream, *, private):
    """Keep local account lines in place, even when restoring game choices."""
    if os.fstat(stream.fileno()).st_size > _CONFIG_LIMIT:
        raise BackupError("Invalid system configuration")
    stream.seek(0)
    return b"".join(line for line in stream.read().splitlines(keepends=True)
                    if bool(_PRIVATE.search(line)) == private)


def _prune(paths, latest, keep):
    # Retain independent sets for manual, switch, update and recovery copies.
    group = [s for s in snapshots(paths)
             if (s.owner, s.reason, s.scope) == (latest.owner, latest.reason, latest.scope)]
    retired = set()
    if len(group) <= keep:
        return retired
    # Corrupt files stay available for manual recovery, but cannot displace
    # intact copies. Recheck each archive before counting or deleting it.
    retained = 0
    for old in group:
        with suppress(*FAILURES):
            with _regular(old.file) as stream:
                if _hash(stream) != old.digest:
                    continue
                objects = ()
                if old.reason in _INCREMENTAL:
                    with zipfile.ZipFile(stream) as archive:
                        objects = _index(archive).values()
                if not os.path.samestat(old.file.lstat(), os.fstat(stream.fileno())):
                    continue
                if retained < keep or old.file == latest.file:
                    retained += 1
                else:
                    old.file.unlink()
                    retired.update(objects)
    return retired


def _owner(paths):
    owner_path = paths.state / "backup-owner.json"
    owner = _read(owner_path).get("id")
    if owner is None:
        owner = uuid.uuid4().hex
        _write(owner_path, {"id": owner})
    if not isinstance(owner, str) or not re.fullmatch("[a-f0-9]{32}", owner):
        raise BackupError("Invalid backup owner")
    return owner


def _publish(folder, owner, scope, reason, count, write):
    output = tempfile.NamedTemporaryFile(dir=folder, prefix=".pending-", delete=False)
    temporary = Path(output.name)
    try:
        with output:
            with zipfile.ZipFile(output, "w", allowZip64=True) as archive:
                write(archive)
            output.flush()
            os.fsync(output.fileno())
            digest = _hash(output)
            output.seek(0)
            with zipfile.ZipFile(output) as archive:
                if archive.testzip() is not None or len(archive.infolist()) != count:
                    raise BackupError("Incomplete backup")
        file = folder / f"embercade-{time.time_ns()}-{owner}-{scope}-{reason}-{digest}.zip"
        os.replace(temporary, file)
        _sync_directory(folder)
    finally:
        temporary.unlink(missing_ok=True)
    snapshot = _describe(file)
    if not snapshot:
        raise BackupError("Incomplete backup")
    return snapshot


def _archive(paths, scope, reason, policy, *, selected=None, game_key=None):
    if reason not in _ACTIONS:
        raise BackupError("Invalid backup reason")
    roots = _roots(paths, scope)
    if selected is None:
        candidates = _sources(roots)
    else:
        if scope != "saves" or reason not in ("selection", "game"):
            raise BackupError("Invalid recovery copy")
        # Exact existing targets from a validated snapshot or game selection.
        candidates = (("saves/" + file.relative_to(roots["saves"]).as_posix(), file) for file in selected)
    sources = []
    total = 0
    for name, file in candidates:
        with _regular(file) as stream:
            info = os.fstat(stream.fileno())
            if not name.startswith(("saves/", "batocera/")) and _private(stream):
                continue
        sources.append((name, file, _stamp(info)))
        total += info.st_size
        if len(sources) > _MAX_FILES:
            raise BackupError("Too many files")
    if not sources:
        return None
    folder = _folder(paths, policy, create=policy.directory is None)
    if shutil.disk_usage(folder).free < total + _HEADROOM + 512 * len(sources):
        raise BackupError("Insufficient backup space")

    def write(archive):
        archive.comment = f"embercade/1/{scope}".encode("ascii")
        for name, file, stamp in sources:
            with _regular(file) as src, archive.open(name, "w", force_zip64=True) as dest:
                if _stamp(os.fstat(src.fileno())) != stamp:
                    raise BackupError("Source changed during backup")
                if name.startswith("batocera/"):
                    dest.write(_batocera_lines(src, private=False))
                else:
                    shutil.copyfileobj(src, dest, length=1024**2)
                if _stamp(file.lstat()) != stamp:
                    raise BackupError("Source changed during backup")

    owner = _owner(paths)
    if game_key is not None:
        # Keep each game's retention independent of every other game, full
        # manual snapshots and the general selective restore history.
        owner = uuid.uuid5(uuid.UUID(hex=owner), "game/" + game_key).hex
    snapshot = _publish(folder, owner, scope, reason, len(sources), write)
    if reason not in _RECOVERY:
        _prune(paths, snapshot, policy.keep)
    return snapshot


def create(paths: EmbercadePaths, scope="all"):
    if scope not in MANUAL:
        raise BackupError("Invalid manual backup")
    with _exclusive(paths):
        return _archive(paths, scope, "manual", preferences(paths))


def before_update(paths, provider):
    """Caller owns the exclusive library and emulator locks."""
    if provider not in (*XENIA, "shadps4"):
        raise BackupError("Unsupported emulator")
    policy = preferences(paths)
    if policy.automatic:
        return _archive(paths, "xbox360" if provider in XENIA else "shadps4", "update", policy)
    return None


def _check_cancel(cancel):
    if cancel and cancel():
        raise BackupError("Backup cancelled")


def _save_digest(source, cancel=None, output=None):
    digest = hashlib.sha256()
    while True:
        _check_cancel(cancel)
        chunk = source.read(1024**2)
        if not chunk:
            return digest.hexdigest()
        if output is not None:
            output.write(chunk)
        digest.update(chunk)


def _data_folder(folder, owner, *, create=False):
    data = folder / ("save-data-" + owner)
    _safe(data)
    if create:
        data.mkdir(mode=0o700, exist_ok=True)
    info = data.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise BackupError("Invalid save data folder")
    return data


def _index(archive):
    """Each point in time names all its saves, independent of older indexes."""
    if archive.comment != b"embercade/2/saves" or not 1 <= len(archive.infolist()) <= _MAX_FILES:
        raise BackupError("Invalid save index")
    result = {}
    for info in archive.infolist():
        if (info.filename in result or info.file_size != 64 or info.compress_size != 64
                or info.compress_type != zipfile.ZIP_STORED or info.flag_bits & 1):
            raise BackupError("Invalid save index")
        digest = archive.read(info).decode("ascii")
        if not re.fullmatch("[a-f0-9]{64}", digest):
            raise BackupError("Invalid save identifier")
        result[info.filename] = digest
    return result


def _read_index(snapshot):
    with _regular(snapshot.file) as stream:
        if _hash(stream) != snapshot.digest:
            raise BackupError("Damaged save index")
        with zipfile.ZipFile(stream) as archive:
            return _index(archive)


def _collect_unused(paths, owner, data, candidates):
    # Scheduled and pre-core copies share data. Only remove verified objects
    # when all surviving indexes for this profile were read successfully.
    for snapshot in snapshots(paths):
        if snapshot.owner == owner and snapshot.reason in _INCREMENTAL:
            candidates.difference_update(_read_index(snapshot).values())
            if not candidates:
                return
    for digest in candidates:
        file = data / digest
        with _regular(file) as stream:
            if _hash(stream) == digest and os.path.samestat(file.lstat(), os.fstat(stream.fileno())):
                file.unlink()


def _store_save(source, data, digest, cancel, pending):
    target = data / digest
    if not target.exists():
        source.seek(0)
        with tempfile.NamedTemporaryFile(dir=data) as temporary:
            if _save_digest(source, cancel, temporary) != digest:
                raise BackupError("Save changed during backup")
            temporary.flush()
            os.fsync(temporary.fileno())
            _check_cancel(cancel)
            os.link(temporary.name, target)
            pending.add(digest)
    with _regular(target) as saved:
        if _save_digest(saved, cancel) != digest:
            raise BackupError("Damaged save data")


def _incremental(paths, policy, reason, cancel=None) -> tuple[Snapshot | None, bool]:
    """Return a new snapshot, if any, and whether this profile has protected saves."""
    roots = _roots(paths, "saves")
    if not roots["saves"].exists():
        return None, False
    folder = _folder(paths, policy, create=policy.directory is None)
    owner = _owner(paths)
    data = _data_folder(folder, owner, create=True)
    with _lock(data, directory=True):
        recent = next((s for s in snapshots(paths)
                       if s.owner == owner and s.reason == reason and s.scope == "saves"), None)
        entries = {}
        sources = {}
        stamps = {}
        needed = 0
        for name, file in _sources(roots):
            with _regular(file) as source:
                stamp = _stamp(os.fstat(source.fileno()))
                digest = _save_digest(source, cancel)
                if stamp != _stamp(file.lstat()):
                    raise BackupError("Save changed during backup")
            entries[name] = digest
            stamps[file] = stamp
            if digest not in sources:
                sources[digest] = file
                if not (data / digest).exists():
                    needed += stamp[2]
            if len(entries) > _MAX_FILES:
                raise BackupError("Too many files")
        if not entries:
            return None, False
        # A damaged index cannot establish equality. Publish a fresh index
        # and leave the old file untouched. Collection stays conservative.
        unchanged = False
        if recent:
            with suppress(*FAILURES):
                unchanged = _read_index(recent) == entries
        if (not unchanged or needed) and shutil.disk_usage(folder).free < needed + _HEADROOM + 512 * len(entries):
            raise BackupError("Insufficient backup space")
        pending = set()
        try:
            for digest, file in sources.items():
                with _regular(file) as source:
                    _store_save(source, data, digest, cancel, pending)
            _sync_directory(data)
            # Reused or duplicate files are not recopied. A concurrent sync
            # must not silently turn the confirmed snapshot into stale data.
            for file, stamp in stamps.items():
                _check_cancel(cancel)
                if _stamp(file.lstat()) != stamp:
                    raise BackupError("Save changed during backup")
            if unchanged:
                return None, True

            def write(archive):
                archive.comment = b"embercade/2/saves"
                for name, digest in entries.items():
                    _check_cancel(cancel)
                    archive.writestr(zipfile.ZipInfo(name), digest)

            snapshot = _publish(folder, owner, "saves", reason, len(entries), write)
            pending = _prune(paths, snapshot, policy.keep)
            return snapshot, True
        finally:
            # Only consider newly staged contents or retired index entries.
            if pending:
                with suppress(*FAILURES):
                    _collect_unused(paths, owner, data, pending)


def before_core_update(paths, cancel=None):
    """Call once per confirmed update batch, before acquiring the core lock."""
    if preferences(paths).schedule == "core":
        _check_cancel(cancel)
        with _exclusive(paths):
            policy = preferences(paths)
            if policy.schedule == "core":
                item, _ = _incremental(paths, policy, "core", cancel)
                return item
    return None


def schedule_failed(paths):
    with suppress(*FAILURES):
        return _read(paths.state / "backup-schedule.json").get("failed") is True
    return False


def on_library_exit(paths):
    """Try due daily/weekly backups only after a normal exit, without blocking a future launch on failure."""
    record = paths.state / "backup-schedule.json"
    try:
        if preferences(paths).schedule not in ("daily", "weekly"):
            return None
    except FAILURES:
        # The options page reports damaged preferences. No implicit opt-in.
        return None
    try:
        with _exclusive(paths):
            policy = preferences(paths)
            if policy.schedule not in ("daily", "weekly"):
                return None
            state = _read(record)
            target = hashlib.sha256(os.fsencode(destination(paths, policy))).hexdigest()
            interval = (1 if policy.schedule == "daily" else 7) * 86400
            now, last = int(time.time()), state.get("checked")
            if type(last) is int and state.get("target") == target and 0 <= now - last < interval:
                return None
            item, protected = _incremental(paths, policy, "scheduled")
            # A shared drive may already contain other profiles' snapshots.
            # Only this profile's verified saves can start its next interval.
            if protected:
                _write(record, {"checked": now, "target": target})
            elif state:
                _write(record, {})
            return item
    except FAILURES:
        # A disconnected drive or a busy profile must never block closing.
        with suppress(*FAILURES):
            _validate_profile(paths)
            _write(record, {"failed": True})
        return None


def _member_target(roots, info):
    name = info.orig_filename
    logical, sep, relative = name.partition("/")
    parts = PurePosixPath(relative).parts
    if (not sep or logical not in roots or name != info.filename or info.is_dir()
            or "/".join(parts) != relative or relative.startswith("/")
            or not _allowed(logical, parts) or info.compress_type != zipfile.ZIP_STORED
            or info.file_size != info.compress_size or info.flag_bits & 1
            or stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG)):
        raise BackupError("Unexpected archive member")
    dest = roots[logical] if logical == "batocera" else roots[logical].joinpath(*parts)
    _safe(dest)
    return dest


def _check_destination(path, settings):
    if not path.exists():
        return None
    with _regular(path) as old:
        if settings and _private(old):
            raise BackupError("Restore would replace private settings")
        return _stamp(os.fstat(old.fileno()))


def _replace(staged):
    committed = []
    try:
        for path, (temp, old, stamp) in staged.items():
            _safe(path)
            if stamp is None:
                # A new file appearing after validation must not be overwritten.
                os.link(temp, path)
            else:
                if _stamp(path.lstat()) != stamp:
                    raise BackupError("Profile changed during restore")
                os.link(path, old, follow_symlinks=False)
                os.replace(temp, path)
            committed.append((path, old if stamp is not None else None))
            _sync_directory(path.parent)
    except BaseException:
        for path, old in reversed(committed):
            if old:
                os.replace(old, path)
            else:
                path.unlink()
        raise


@contextmanager
def _contents(paths, snapshot):
    """Use the same archive identity, member and path checks for browsing and restoring."""
    if snapshot not in snapshots(paths) or (snapshot.reason == "selection" and snapshot.scope != "saves"):
        raise BackupError("Unknown backup")
    roots = _roots(paths, snapshot.scope)
    with _regular(snapshot.file) as stream, ExitStack() as cleanup:
        original = _stamp(os.fstat(stream.fileno()))
        if _hash(stream) != snapshot.digest:
            raise BackupError("Damaged backup")
        archive = cleanup.enter_context(zipfile.ZipFile(stream))
        index = {}
        if snapshot.reason in _INCREMENTAL:
            if snapshot.scope != "saves":
                raise BackupError("Unexpected save scope")
            data = _data_folder(snapshot.file.parent, snapshot.owner)
            cleanup.enter_context(_lock(data, directory=True))
            index = _index(archive)
        elif (archive.comment != f"embercade/1/{snapshot.scope}".encode("ascii")
                or not 1 <= len(archive.infolist()) <= _MAX_FILES):
            raise BackupError("Unexpected archive format")
        files, blobs = {}, {}
        for info in archive.infolist():
            path = _member_target(roots, info)
            if path in files:
                raise BackupError("Duplicate backup member")
            files[path] = info
            if index:
                blobs[path] = data / index[info.filename]
        yield archive, files, blobs
        if _stamp(os.fstat(stream.fileno())) != original:
            raise BackupError("Backup changed")


def browse(paths: EmbercadePaths, snapshot: Snapshot) -> tuple[list[SavedFile], bool]:
    """List save names, logical sizes and whether the copy also contains settings."""
    with _exclusive(paths), _contents(paths, snapshot) as (_, files, blobs):
        sizes = {}
        for blob in set(blobs.values()):
            with _regular(blob) as saved:
                sizes[blob] = os.fstat(saved.fileno()).st_size
        saves = [SavedFile(path.relative_to(paths.saves).as_posix(),
                           sizes[blobs[path]] if blobs else info.file_size)
                 for path, info in files.items() if info.filename.startswith("saves/")]
        return saves, len(saves) != len(files)


def restore(paths: EmbercadePaths, snapshot: Snapshot, *, saves=None, game_key=None):
    """Restore a complete copy or exact save names from browse. Never resolve user-supplied paths."""
    if saves is not None and (not isinstance(saves, (set, frozenset, list, tuple)) or not saves
                              or not all(isinstance(name, str) for name in saves)):
        raise BackupError("Invalid save selection")
    with _exclusive(paths), ExitStack() as cleanup:
        with _contents(paths, snapshot) as (archive, files, blobs):
            selected = None if saves is None else set(saves)
            targets = {}
            for path, info in files.items():
                setting = not info.filename.startswith("saves/")
                if selected is not None and (setting or path.relative_to(paths.saves).as_posix() not in selected):
                    continue
                stamp = _check_destination(path, setting and path != paths.batocera_conf)
                targets[path] = info, stamp, setting
            if selected is not None and len(targets) != len(selected):
                raise BackupError("Unknown save selection")
            for blob in set(blobs.values()):
                with _regular(blob) as saved:
                    if _hash(saved) != blob.name:
                        raise BackupError("Damaged save data")
            if archive.testzip() is not None:
                raise BackupError("Damaged backup")
            # A safety copy is mandatory even if optional pre-update copies are off.
            policy = preferences(paths)
            if selected is None:
                safety = _archive(paths, snapshot.scope, "safety", policy)
            else:
                existing = [path for path, (_, stamp, _) in targets.items() if stamp is not None]
                safety = _archive(paths, "saves", "selection", policy, selected=existing, game_key=game_key)
            staged, staging_dirs = {}, {}
            for path, (info, stamp, setting) in targets.items():
                _safe(path)
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                if path.parent not in staging_dirs:
                    staging_dirs[path.parent] = Path(cleanup.enter_context(
                        tempfile.TemporaryDirectory(dir=path.parent, prefix=".restore-")))
                folder = staging_dirs[path.parent]
                temp, old = folder / f"{len(staged)}.new", folder / f"{len(staged)}.old"
                source = _regular(blobs[path]) if blobs else archive.open(info)
                with source as src, temp.open("x+b") as output:
                    os.fchmod(output.fileno(), 0o600)
                    if blobs:
                        if _save_digest(src, output=output) != blobs[path].name:
                            raise BackupError("Save data changed during restore")
                    else:
                        shutil.copyfileobj(src, output, length=1024**2)
                    output.flush()
                    if not blobs and output.tell() != info.file_size:
                        raise BackupError("Incomplete backup")
                    output.seek(0)
                    if setting and _private(output):
                        raise BackupError("Unexpected private settings")
                    if path == paths.batocera_conf and stamp is not None:
                        with _regular(path) as current:
                            private = _batocera_lines(current, private=True)
                        if private:
                            output.seek(0, os.SEEK_END)
                            output.write(b"\n" + private)
                            output.flush()
                    os.fsync(output.fileno())
                staged[path] = (temp, old, stamp)
        _replace(staged)
        # Pruning the selected archive before the restore changes its ctime
        # and could discard the very safety copy the user is trying to open.
        if safety:
            try:
                _prune(paths, safety, policy.keep)
            except FAILURES:
                pass  # The restore committed. Retry cleanup with the next snapshot.
        return safety


def protect_shared_saves(paths):
    """Host only. No path or filename is accepted from a sandbox client."""
    return _archive(paths, "xbox360", "switch", preferences(paths))


def prepare_xenia_session(paths, provider, environment):
    """First cross-provider access is backed up while the common lock is held."""
    from embercade.xenia import prepare_profile

    if provider not in XENIA:
        raise BackupError("Unknown Xbox 360 emulator")
    marker = paths.state / "shared-xenia.json"
    try:
        status = _read(marker)
        if not status:
            # 1.0.8 had only Edge. An empty profile may start on either build.
            saves = paths.saves / "xbox360"
            _safe(saves)
            first = "xenia-edge" if saves.is_dir() and any(saves.iterdir()) else provider
            status = {"first": first, "shared": False}
            _write(marker, status)
        if status["first"] not in XENIA or type(status["shared"]) is not bool:
            raise BackupError("Invalid shared profile state")
        switching = not status["shared"] and status["first"] != provider
        if switching:
            # Custom backup drives are intentionally outside the game's mounts.
            if environment.get("EMBERCADE_UPDATE_SOCKET"):
                from embercade.update_client import request
                if request(["protect-xenia"]) != 0:
                    raise BackupError("Could not protect the shared profile")
            elif environment.get("EMBERCADE_HOST_DATA_ROOT"):
                raise BackupError("Backup service unavailable")
            else:
                protect_shared_saves(paths)
    except (*FAILURES, KeyError) as exc:
        raise BackupError("Cannot create Xbox 360 backup. Check the backup folder and free space.") from exc
    prepare_profile(paths, provider, environment)
    if switching:
        _write(marker, {"first": status["first"], "shared": True})
