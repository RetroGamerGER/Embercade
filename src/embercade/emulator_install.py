"""Install and transactionally replace Embercade-managed emulators.

The configured filename never changes. A journal is durable before staging.
After an interruption the digest at the active name identifies which side of
the atomic rename survived. Recovery never writes to that name.
"""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
import errno
import fcntl
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import uuid

from embercade import backups, imports, update_starter
from embercade.elf_runtime import direct_elf_sonames
from embercade.emulator_release import MAX_SIZE
from embercade.emulator_settings import PROVIDERS, ProfileBusy, profile_session, session_key
from embercade.paths import EmbercadePaths


class InstallError(RuntimeError):
    """The operation could not safely complete."""


class BackupFailed(InstallError):
    """The requested data backup could not be completed before the switch."""


class Busy(InstallError):
    """A game, settings window or another update has the profile open."""


class MissingDependency(InstallError):
    """The host cannot inspect or run the emulator yet."""


_KEYS = ("xenia-edge", "xenia-canary", "shadps4")
_HASH = re.compile(r"[a-f0-9]{64}")
_PREVIOUS = "previous.AppImage"
_RECEIPT = "previous.json"
_PENDING = "pending.json"
_DIRECTORY = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
_TOOLS = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "C"}


def inspection_available() -> bool:
    """Use the same tool paths as AppImage inspection and the host ELF probe."""
    return (any(shutil.which(name) for name in imports.APPIMAGE_READERS)
            and all(shutil.which(name, path=_TOOLS["PATH"]) for name in ("readelf", "ldconfig")))


def _check_path(path: Path) -> None:
    if not path.is_absolute() or ".." in path.parts or path.resolve() != path:
        raise InstallError("Unsafe emulator update path")


@contextmanager
def _directory(path: Path, *, create: bool = False):
    """Pin each component, including newly created backup directories."""
    if not path.is_absolute() or ".." in path.parts:
        raise InstallError("Unsafe emulator directory")
    fd = os.open("/", _DIRECTORY)
    try:
        for part in path.parts[1:]:
            try:
                child = os.open(part, _DIRECTORY, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                else:
                    os.fsync(fd)
                child = os.open(part, _DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns


def _owned(info) -> bool:
    return stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1


def managed(paths: EmbercadePaths, key: str, target: Path) -> bool:
    """Only update a single unambiguous managed copy, including legacy names."""
    if key not in _KEYS or target.suffix.casefold() != ".appimage":
        return False
    if target.parent != paths.data / "providers" / imports.KNOWN_APPIMAGES[key][0]:
        return False
    try:
        with _directory(target.parent) as folder:
            info = os.stat(target.name, dir_fd=folder, follow_symlinks=False)
            return bool(_owned(info) and info.st_mode & 0o111 and info.st_mode & 0o444
                        and os.access(target.name, os.R_OK | os.X_OK, dir_fd=folder)
                        and [s for s in os.listdir(folder) if s.casefold().endswith(".appimage")] == [target.name])
    except OSError:
        return False


def sha256(path: Path) -> str:
    """Hash a regular file without following links or blocking on devices."""
    try:
        with _directory(path.parent) as folder, _open(folder, path.name, private=False) as stream:
            stamp = _stamp(os.fstat(stream.fileno()))
            digest = imports._digest(stream)
            if _stamp_at(folder, path.name) != stamp:
                raise InstallError("Emulator file changed during verification")
            return digest
    except OSError as error:
        raise InstallError("Cannot verify emulator file") from error


def _open(folder, name, *, private=True):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or (private and not _owned(info)):
        os.close(fd)
        raise InstallError("Unexpected emulator update file")
    return os.fdopen(fd, "rb")


def _new(folder, name):
    return os.fdopen(os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=folder), "w+b")


def _stamp_at(folder, name):
    return _stamp(os.stat(name, dir_fd=folder, follow_symlinks=False))


def _verify(folder, name, key, expected):
    with _open(folder, name) as image:
        before = _stamp(os.fstat(image.fileno()))
        imports._inspect_provider_stream(image, provider=key, require_executable=True)
        if imports._digest(image) != expected or _stamp_at(folder, name) != before:
            raise InstallError("Emulator content changed")
        return before


def _validate_executable(payload):
    """Require ELF64 x86-64 with an entry in an executable load segment."""
    header = struct.Struct("<16sHHIQQQIHHHHHH")
    segment = struct.Struct("<IIQQQQQQ")
    if len(payload) < header.size:
        raise InstallError("Truncated emulator binary")
    ident, kind, machine, version, entry, offset, _, _, size, stride, count, *_ = header.unpack_from(payload)
    if (ident[:7] != b"\x7fELF\x02\x01\x01" or kind not in (2, 3) or machine != 62
            or version != 1 or size != header.size or stride != segment.size or not entry
            or offset < header.size or not 1 <= count <= 1024 or offset + stride * count > len(payload)):
        raise InstallError("Expected an x86-64 Linux emulator executable")
    executable = False
    for index in range(count):
        kind, flags, start, address, _, length, memory, _ = segment.unpack_from(payload, offset + index * stride)
        if length and start + length > len(payload):
            raise InstallError("Truncated emulator segment")
        if kind == 1:  # PT_LOAD
            if length > memory:
                raise InstallError("Invalid emulator segment")
            if flags & 1 and address <= entry < address + length:
                executable = True
    if not executable:
        raise InstallError("Missing executable entry point")


def _host_libraries(required):
    # Read the host's cache, never pass the candidate to ldd or the loader.
    result = subprocess.run(["ldconfig", "-p"], env=_TOOLS, capture_output=True,
                            text=True, errors="replace", timeout=5)
    if result.returncode:
        raise InstallError("Cannot inspect host libraries")
    return {match[1] for line in result.stdout.splitlines()
            if (match := re.fullmatch(r"\s*(\S+) \([^)]*\bx86-64\b[^)]*\) => (.+)", line))
            and match[1] in required and Path(match[2]).is_file()}


def _bundled(image, size, name):
    if not re.fullmatch(r"[a-zA-Z0-9_+.-]{1,255}", name) or name in (".", ".."):
        return False
    for directory in ("usr/lib", "usr/lib64", "usr/lib/x86_64-linux-gnu", "usr/optional"):
        try:
            data = imports._appimage_read(image, size, f"{directory}/{name}", limit=MAX_SIZE)
        except imports.ImportError:
            continue
        if not imports._elf_header(io.BytesIO(data), len(data)):
            return True
    return False


def _check_payload(image, key):
    """Check direct imports without mounting, launching or resolving a guest path."""
    size = os.fstat(image.fileno()).st_size
    binary = imports.KNOWN_APPIMAGES[key][4]
    payload = imports._appimage_read(image, size, f"usr/bin/{binary}", limit=MAX_SIZE)
    _validate_executable(payload)
    with os.fdopen(os.memfd_create("embercade-elf-inspection"), "wb") as stream:
        fd = stream.fileno()
        os.fchmod(fd, 0o600)
        stream.write(payload)
        stream.flush()
        del payload

        def readelf(command, **options):
            return subprocess.run(command, env=_TOOLS, pass_fds=(fd,), timeout=5,
                                  errors="replace", **options)

        required, error = direct_elf_sonames(Path(f"/proc/self/fd/{fd}"), runner=readelf)
        if error or len(required) > 256:
            raise InstallError("Cannot inspect direct emulator dependencies")
    for name in sorted(set(required) - _host_libraries(required)):
        if not _bundled(image, size, name):
            raise MissingDependency("Missing a required emulator library")


def _stage(folder, name, source, key, digest):
    # The source may be on another filesystem. Only the staged copy receives
    # executable permissions, and only after its content has been verified.
    info = os.fstat(source.fileno())
    space = os.fstatvfs(folder)
    if not 0 < info.st_size <= MAX_SIZE:
        raise InstallError("Invalid emulator update size")
    if space.f_bavail * space.f_frsize < info.st_size + 8 * 1024**2:
        raise OSError(errno.ENOSPC, "Insufficient space for emulator update")
    with _new(folder, name) as out:
        remaining = info.st_size
        while remaining:
            block = source.read(min(remaining, 1024 * 1024))
            if not block:
                raise InstallError("Truncated emulator file")
            out.write(block)
            remaining -= len(block)
        out.flush()
        if _stamp(os.fstat(source.fileno())) != _stamp(info) or imports._digest(out) != digest:
            raise InstallError("Source changed during copy")
        imports._inspect_provider_stream(out, provider=key, require_executable=False)
        os.fchmod(out.fileno(), 0o700)
        os.fsync(out.fileno())
        stamp = _stamp(os.fstat(out.fileno()))
    os.fsync(folder)
    return stamp


def _record(folder, name):
    try:
        with _open(folder, name) as stream:
            if os.fstat(stream.fileno()).st_size > 4096:
                raise InstallError("Oversized emulator update record")
            data = json.loads(stream.read(4096))
    except FileNotFoundError:
        return None
    if (not isinstance(data, dict) or not isinstance(data.get("name"), str)
            or Path(data["name"]).name != data["name"] or "\x00" in data["name"]
            or not all(isinstance(data.get(k), str) and _HASH.fullmatch(data[k]) for k in ("before", "after"))
            or data["before"] == data["after"]):
        raise InstallError("Invalid emulator update record")
    return data


def _write(folder, name, data):
    temporary = "." + uuid.uuid4().hex
    with _new(folder, temporary) as out:
        try:
            out.write(json.dumps(data).encode())
            out.flush()
            os.fsync(out.fileno())
            os.replace(temporary, name, src_dir_fd=folder, dst_dir_fd=folder)
            os.fsync(folder)
        finally:
            _discard(folder, temporary)


def _discard(folder, name):
    try:
        os.unlink(name, dir_fd=folder)
    except FileNotFoundError:
        pass


def _storage(paths, key):
    if key not in _KEYS:
        raise InstallError("Unknown emulator")
    return paths.data / "provider-backups" / key


def backup_digest(paths: EmbercadePaths, key: str) -> str:
    """A damaged or unrecorded file is never offered as a rollback."""
    try:
        with _directory(_storage(paths, key)) as folder:
            record = _record(folder, _RECEIPT)
            if record and not _record(folder, _PENDING):
                active = paths.data / "providers" / imports.KNOWN_APPIMAGES[key][0] / record["name"]
                if not managed(paths, key, active) or sha256(active) != record["after"]:
                    return ""
                _verify(folder, _PREVIOUS, key, record["before"])
                return record["before"]
    except (OSError, ValueError, InstallError, imports.ImportError, RecursionError):
        pass
    return ""


@contextmanager
def _session(paths, key, target, *, create=False, environment=None):
    try:
        backup = _storage(paths, key)
        paths.validate_application_boundary(os.environ if environment is None else environment,
                                            targets=(target, backup))
        if any(root.status.startswith("OVERLAPS") for root in paths.validate_collection_roots()):
            raise InstallError("Update would overlap a game or BIOS folder")
        with ExitStack() as locks:
            with _directory(paths.state, create=True):
                locks.enter_context(update_starter._lock(paths.state / "emulator-library.lock"))
            for provider in sorted({session_key(p) for p in PROVIDERS}):
                lock = paths.state / "emulator-sessions" / provider
                _check_path(lock)
                if provider == session_key(key) or lock.is_dir():
                    locks.enter_context(profile_session(paths, provider, editing=True))
            active = locks.enter_context(_directory(target.parent, create=create))
            fcntl.flock(active, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield active
    except (ProfileBusy, BlockingIOError) as error:
        raise Busy("An emulator session or update is active") from error
    except (OSError, ValueError, imports.ImportError, RecursionError, subprocess.TimeoutExpired) as error:
        raise InstallError("Could not verify or store the emulator update") from error


@contextmanager
def _transaction(paths, key, target):
    if not managed(paths, key, target):
        raise InstallError("No unique managed emulator at this path")
    with _session(paths, key, target) as active, _directory(_storage(paths, key), create=True) as store:
        _finish(active, store, key, target.name)
        yield active, store


def first_target(paths, key):
    """Canonical importer location. Offer no download over a legacy or ambiguous copy."""
    directory, name, *_ = imports.KNOWN_APPIMAGES[key]
    target = paths.data / "providers" / directory / name
    try:
        with _directory(target.parent) as active:
            if any(s.casefold().endswith(".appimage") for s in os.listdir(active)):
                raise InstallError("An emulator is already stored here")
    except FileNotFoundError:
        pass
    return target


@contextmanager
def first_install(paths, key, source, digest, environment):
    """Hold the update/session locks through publication and the settings commit.

    Unlike an update, a first install must never overwrite *any* existing file.
    Roll back only our own unchanged copy if the config commit loses a race.
    """
    target = first_target(paths, key)
    with _session(paths, key, target, create=True, environment=environment) as active:
        staging = ".install-" + uuid.uuid4().hex
        try:
            with _directory(source.parent) as folder, _open(folder, source.name) as image:
                stamp = _stage(active, staging, image, key, digest)
            with _open(active, staging) as staged:
                _check_payload(staged, key)
            if (not os.path.samestat(os.fstat(active), target.parent.lstat())
                    or _stamp_at(active, staging) != stamp
                    or not os.access(staging, os.X_OK, dir_fd=active)):
                raise InstallError("Emulator changed or cannot be executed")
            first_target(paths, key)
            os.link(staging, target.name, src_dir_fd=active, dst_dir_fd=active, follow_symlinks=False)
        finally:
            _discard(active, staging)
        published = _stamp_at(active, target.name)
        # Linking changes ctime but must preserve file identity, size and mtime.
        if published[:3] != stamp[:3] or published[4] != stamp[4]:
            raise InstallError("Emulator changed during installation")
        try:
            os.fsync(active)
            if not managed(paths, key, target):
                raise InstallError("Ambiguous emulator installation")
            yield target
        except Exception:
            try:
                if _stamp_at(active, target.name) == published:
                    _discard(active, target.name)
                    os.fsync(active)
            except FileNotFoundError:
                pass
            raise


def _finish(active, store, key, name):
    record = _record(store, _PENDING)
    if record is None:
        return
    token = record.get("token")
    if (record["name"] != name or type(record.get("restore")) is not bool
            or not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{32}", token)):
        raise InstallError("Emulator transaction does not match the configured file")
    staging = ".update-" + token
    with _open(active, name) as image:
        current = imports._digest(image)
    if current == record["after"]:
        os.fsync(active)
        if record["restore"]:
            _discard(store, _RECEIPT)
            _discard(store, _PREVIOUS)
        else:
            # Publication may have reached either side of the backup rename.
            try:
                _verify(store, staging, key, record["before"])
            except FileNotFoundError:
                _verify(store, _PREVIOUS, key, record["before"])
            else:
                os.replace(staging, _PREVIOUS, src_dir_fd=store, dst_dir_fd=store)
                os.fsync(store)
            _write(store, _RECEIPT, {k: record[k] for k in ("name", "before", "after")})
    elif current != record["before"]:
        raise InstallError("Emulator was changed outside this transaction")
    _clear(active, store, staging)


def _clear(active, store, staging):
    _discard(active, staging)
    _discard(store, staging)
    os.fsync(active)
    os.fsync(store)
    _discard(store, _PENDING)
    os.fsync(store)


def recover(paths: EmbercadePaths, key: str, target: Path) -> None:
    """Finish an interrupted switch without touching a later user edit."""
    try:
        with _directory(_storage(paths, key)) as folder:
            os.stat(_PENDING, dir_fd=folder, follow_symlinks=False)
    except FileNotFoundError:
        return
    except OSError as error:
        raise InstallError("Cannot access emulator update record") from error
    with _transaction(paths, key, target):
        pass


def _switch(paths, active, store, key, target, source, before, after, *, restoring):
    if not all(isinstance(d, str) and _HASH.fullmatch(d) for d in (before, after)):
        raise InstallError("Invalid expected checksum")
    original = _verify(active, target.name, key, before)
    if before == after:
        return
    for filename in (_PREVIOUS, _RECEIPT):
        try:
            info = os.stat(filename, dir_fd=store, follow_symlinks=False)
        except FileNotFoundError:
            continue
        if not _owned(info):
            raise InstallError("Unsafe backup location")
    token = uuid.uuid4().hex
    staging = ".update-" + token
    _write(store, _PENDING, {"name": target.name, "before": before, "after": after,
                             "token": token, "restore": restoring})
    try:
        candidate = _stage(active, staging, source, key, after)
        if not restoring:
            with _open(active, staging) as staged:
                _check_payload(staged, key)
            with _open(active, target.name) as old:
                saved = _stage(store, staging, old, key, before)
            if _stamp_at(store, staging) != saved:
                raise InstallError("Backup changed during update")
            try:
                backups.before_update(paths, key)
            except backups.FAILURES as exc:
                raise BackupFailed("Could not save emulator data before updating") from exc
        if (not os.path.samestat(os.fstat(store), _storage(paths, key).lstat())
                or not os.path.samestat(os.fstat(active), target.parent.lstat())
                or _stamp_at(active, target.name) != original
                or _stamp_at(active, staging) != candidate
                or not managed(paths, key, target)
                or not os.access(staging, os.X_OK, dir_fd=active)):
            raise InstallError("Emulator changed or cannot be executed")
    except Exception:
        # No rename has been attempted. Leave any later user edit intact,
        # without requiring that edit to match either transaction digest.
        _clear(active, store, staging)
        raise
    try:
        os.replace(staging, target.name, src_dir_fd=active, dst_dir_fd=active)
    except OSError:
        _finish(active, store, key, target.name)
        raise
    _finish(active, store, key, target.name)


def install(paths: EmbercadePaths, key: str, target: Path, source: Path,
            expected_old: str, expected_new: str) -> None:
    with _transaction(paths, key, target) as (active, store):
        with _directory(source.parent) as folder, _open(folder, source.name, private=False) as image:
            _switch(paths, active, store, key, target, image, expected_old, expected_new, restoring=False)


def restore(paths: EmbercadePaths, key: str, target: Path, expected_old: str) -> None:
    with _transaction(paths, key, target) as (active, store):
        record = _record(store, _RECEIPT)
        if not record or record["name"] != target.name or record["after"] != expected_old:
            raise InstallError("No matching previous version")
        with _open(store, _PREVIOUS) as image:
            _switch(paths, active, store, key, target, image, expected_old, record["before"], restoring=True)
