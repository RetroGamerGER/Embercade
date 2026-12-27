"""Nightly comparisons and user-confirmed updates for managed Libretro cores.

One durable rollback slot is active at a time. Write the other slot and
its receipt *before* replacing the core. The SHA-256 of the live file then
identifies the correct slot even if power is lost during the rename.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
import xml.etree.ElementTree as ET
import zlib

from embercade import core_release, emulator_install as files, imports
from embercade.core_release import Build, CoreUpdateError, check
from embercade.cores import CORE_SUFFIX, CoreResolutionError, LibretroCoreResolver
from embercade.emulator_settings import ProfileBusy, profile_session
from embercade.launcher import SIMPLE_LIBRETRO_SYSTEMS
from embercade.paths import EmbercadePaths
from embercade.runtime import load_config


@dataclass(frozen=True)
class CoreRow:
    id: str
    systems: tuple[str, ...]
    crc: str
    date: str = ""
    remote_crc: str = ""
    backup: bool = False
    installed_date: str = ""
    sha256: str = ""
    backup_sha256: str = ""
    installed_at: int = 0
    pinned: bool = False
    skipped: bool = False
    size: int = 0
    previous_size: int = 0
    pending: bool = False
    previous_date: str = ""

    @property
    def changed(self) -> bool:
        return bool(self.remote_crc and self.remote_crc != self.crc)


@dataclass(frozen=True)
class BatchResult:
    updated: tuple[str, ...] = ()
    failures: tuple[tuple[str, str], ...] = ()
    stopped: str = ""


def batch_candidates(rows) -> tuple[CoreRow, ...]:
    """One download per managed file, excluding known downgrades and held versions."""
    selected = {}
    for row in rows:
        if (row.changed and not row.pinned and not row.skipped
                and (not row.installed_date or row.date >= row.installed_date)):
            selected.setdefault(row.id, row)
    return tuple(selected.values())


def check_on_startup(paths: EmbercadePaths) -> bool:
    """Only explicit opt-in permits a background Libretro index request."""
    try:
        with (files._directory(paths.config) as folder,
              files._open(folder, "core-updates.json") as source):
            if os.fstat(source.fileno()).st_size <= 1024:
                data = json.loads(source.read(1025))
                return isinstance(data, dict) and data.get("startup") is True
    except (OSError, ValueError, RecursionError, files.InstallError):
        pass
    return False


def set_check_on_startup(paths: EmbercadePaths, enabled: bool) -> None:
    from embercade.update_starter import _safe, _write_json

    path = paths.config / "core-updates.json"
    with _operation(paths, None, None):
        _safe(path)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write_json(path, {"startup": enabled})


def estimated_space(rows):
    """Peak additional bytes for sequential switches, not all ZIPs at once.

    The index provides no sizes. Allow 10% growth over each installed file.
    Only one ZIP and unpacked copy coexist. Before creating the new rollback
    copy we close the ZIP, but retain the old rollback until activation.
    """
    retained = peak = 0
    for row in rows:
        candidate = min(core_release.MAX_SIZE, (row.size * 11 + 9) // 10)
        archive = min(core_release.MAX_ZIP, candidate + 4096)
        peak = max(peak, retained + candidate + max(archive, row.size))
        retained += max(0, candidate - row.previous_size)
    return peak + core_release.SPACE_RESERVE


def available_space(paths):
    with files._directory(paths.data / "cores") as active:
        return core_release.available(active)


@contextmanager
def _operation(paths, cancel, progress):
    check(cancel)
    if progress:
        progress(0)
    try:
        paths.validate_application_boundary(os.environ)
        if any(root.status.startswith("OVERLAPS") for root in paths.validate_collection_roots()):
            raise CoreUpdateError("invalid")
        yield
    except (ProfileBusy, BlockingIOError) as error:
        raise CoreUpdateError("busy") from error
    except (files.InstallError, ValueError, RecursionError, ET.ParseError) as error:
        raise CoreUpdateError("invalid") from error
    except OSError as error:
        if error.errno in (errno.ENOSPC, errno.EDQUOT):
            raise CoreUpdateError("space") from error
        raise CoreUpdateError("storage") from error
    if progress:
        progress(100)


def _catalog():
    root = Path(os.environ.get("EMBERCADE_PROJECT_ROOT", Path(__file__).resolve().parents[2]))
    relative = Path("resources/emulationstation/es_systems.cfg")
    path = root / relative
    if not path.is_file() and not os.environ.get("EMBERCADE_PREFIX"):
        path = root / ".work/stage/share/embercade" / relative
    return ET.parse(path).findall("./system")


def is_managed(paths, source, path):
    """Keep diagnostics and updater ownership checks aligned even for links."""
    try:
        return (source == "embercade-managed" and path.parent == paths.data / "cores"
                and path.parent.resolve() == path.parent and files._owned(path.lstat()))
    except (OSError, RuntimeError):
        return False


def _inventory(paths, cancel, config_path):
    directory = paths.data / "cores"
    if not directory.is_dir() or directory.resolve() != directory:
        return {}
    config = load_config(config_path or paths.config / "embercade.toml")
    env = dict(os.environ, EMBERCADE_DATA_HOME=str(paths.data), XDG_CONFIG_HOME=str(paths.config.parent))
    resolver = LibretroCoreResolver.from_host(config, env)
    result: dict[str, set[str]] = {}
    for system in _catalog():
        check(cancel)
        name = system.findtext("name")
        if name not in SIMPLE_LIBRETRO_SYSTEMS:
            continue
        for core in system.findall('./emulators/emulator[@name="libretro"]/cores/core'):
            logical = (core.text or "").strip()
            if not core_release.CORE_ID.fullmatch(logical):
                continue
            try:
                match = resolver.resolve(logical)
                if not match.probably_loadable or not is_managed(paths, match.source, match.path):
                    continue
            except (CoreResolutionError, OSError):
                continue
            key = match.path.name.removesuffix(CORE_SUFFIX)
            if core_release.CORE_ID.fullmatch(key):
                title = "MAME" if name == "mame" else system.findtext("fullname") or name
                result.setdefault(key, set()).add(title)
    # Apply the same architecture filter as the frontend, once per physical core.
    usable = {}
    with files._directory(directory) as active:
        for key, systems in sorted(result.items()):
            check(cancel)
            try:
                with files._open(active, key + CORE_SUFFIX) as stream:
                    size = os.fstat(stream.fileno()).st_size
                    if size <= core_release.MAX_SIZE and not imports._elf_header(stream, size):
                        usable[key] = tuple(sorted(systems))
            except (OSError, files.InstallError):
                continue
    return usable


def _copy(source, cancel, output=None):
    info = os.fstat(source.fileno())
    if not 0 < info.st_size <= core_release.MAX_SIZE:
        raise CoreUpdateError("invalid")
    source.seek(0)
    digest = hashlib.sha256()
    crc = 0
    remaining = info.st_size
    while remaining:
        check(cancel)
        block = source.read(min(remaining, 1024**2))
        if not block:
            raise CoreUpdateError("changed")
        digest.update(block)
        crc = zlib.crc32(block, crc)
        if output:
            output.write(block)
        remaining -= len(block)
    if files._stamp(os.fstat(source.fileno())) != files._stamp(info):
        raise CoreUpdateError("changed")
    return digest.hexdigest(), f"{crc:08x}"


def _storage(paths, key):
    return paths.data / "cores" / ".embercade-updates" / key


def _slot(store, key, digest):
    for slot in ("a", "b"):
        try:
            data = files._record(store, slot + ".json")
            if not data or data["after"] != digest or data["name"] != key + CORE_SUFFIX:
                continue
            if any(not isinstance(data.get(field), str)
                   or not re.fullmatch(r"(?:[0-9]{4}-[0-9]{2}-[0-9]{2})?", data[field])
                   for field in ("date", "previous_date")):
                continue
            with files._open(store, slot + ".bin"):
                return slot, data
        except (FileNotFoundError, files.InstallError, ValueError, RecursionError):
            # A damaged or incomplete slot must not hide an intact one.
            continue
    try:
        initial = files._record(store, "installed.json")
        if (initial and initial["name"] == key + CORE_SUFFIX and initial["after"] == digest
                and isinstance(initial.get("date"), str)
                and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", initial["date"])):
            return "", initial
    except (files.InstallError, ValueError, RecursionError):
        pass
    return "", {}


def _timestamp(receipt):
    value = receipt.get("installed_at")
    return value if type(value) is int and 0 < value <= 253402300799 else 0


@dataclass(frozen=True)
class CoreVersions:
    date: str = ""
    installed_at: int = 0
    previous_date: str = ""
    previous_sha256: str = ""


def installed_versions(paths, key: str) -> CoreVersions:
    """Offer a trial only after checking both files against the same receipt."""
    if not core_release.CORE_ID.fullmatch(key):
        return CoreVersions()
    versions = CoreVersions()
    try:
        with (files._directory(_storage(paths, key)) as store,
              files._directory(paths.data / "cores") as active,
              files._open(active, key + CORE_SUFFIX) as current):
            slot, receipt = _slot(store, key, _copy(current, None)[0])
            versions = CoreVersions(receipt.get("date", ""), _timestamp(receipt))
            if slot:
                with files._open(store, slot + ".bin") as previous:
                    if _copy(previous, None)[0] == receipt["before"]:
                        core_release.inspect(previous)
                        return replace(versions, previous_date=receipt["previous_date"],
                                       previous_sha256=receipt["before"])
    except (OSError, CoreUpdateError, files.InstallError):
        pass
    return versions


def installed_info(paths, key: str) -> tuple[str, int]:
    versions = installed_versions(paths, key)
    return versions.date, versions.installed_at


def split_trial(selection: str) -> tuple[str, str]:
    # A leading underscore is outside Libretro's core ID alphabet at position 0.
    # Carry the exact digest the user saw through the existing one-shot channel.
    match = re.fullmatch(r"_previous_([0-9a-f]{64})_(.+)", selection)
    if match and core_release.CORE_ID.fullmatch(match[2]):
        return match[2], match[1]
    return selection, ""


@contextmanager
def trial_copy(paths, core: Path, expected: str):
    """Supply one private, verified RetroArch -L target. Never swap the live file."""
    key = core.name.removesuffix(CORE_SUFFIX)
    if not core_release.CORE_ID.fullmatch(key) or core != paths.data / "cores" / (key + CORE_SUFFIX):
        raise CoreUpdateError("backup")
    storage = _storage(paths, key)
    with (files._directory(core.parent) as active, files._directory(storage) as store,
          files._open(active, core.name) as current):
        # A second user state directory can point at the same managed cores.
        fcntl.flock(active, fcntl.LOCK_SH | fcntl.LOCK_NB)
        stamp = files._stamp(os.fstat(current.fileno()))
        slot, receipt = _slot(store, key, _copy(current, None)[0])
        if not slot or receipt["before"] != expected:
            raise CoreUpdateError("backup")
        with tempfile.TemporaryDirectory(prefix="trial-", dir=f"/proc/self/fd/{store}") as temp:
            directory = storage / Path(temp).name
            with (files._directory(directory) as folder,
                  files._open(store, slot + ".bin") as previous,
                  files._new(folder, core.name) as target):
                core_release.require_space(target, os.fstat(previous.fileno()).st_size)
                if _copy(previous, None, target)[0] != expected:
                    raise CoreUpdateError("backup")
                copied = _verify(target, expected, None)
                core_release.inspect(target)
                if files._stamp_at(active, core.name) != stamp or files._stamp_at(folder, core.name) != copied:
                    raise CoreUpdateError("changed")
            yield directory / core.name


def _marked(store, name, digest):
    try:
        with files._open(store, name) as marker:
            return marker.read(65) == digest.encode("ascii")
    except FileNotFoundError:
        return False
    except (OSError, files.InstallError):
        if name == "pending":
            # Damaged optional reminders must not block scans or rollback.
            return None
        raise


def _mark(store, name, digest):
    temporary = name + ".new"
    _discard(store, temporary)
    try:
        with files._new(store, temporary) as marker:
            marker.write(digest.encode("ascii"))
            marker.flush()
            os.fsync(marker.fileno())
        os.replace(temporary, name, src_dir_fd=store, dst_dir_fd=store)
    finally:
        _discard(store, temporary)
    os.fsync(store)


def _forget(store):
    # A stale reminder must never turn a committed update into a failure.
    try:
        _discard(store, "pending")
        os.fsync(store)
    except (OSError, CoreUpdateError):
        pass


def _remember(paths, rows, cancel, config_path):
    """Remember only local identities, never a URL or permission to install."""
    inventory = _inventory(paths, cancel, config_path)
    with files._directory(paths.data / "cores") as active:
        fcntl.flock(active, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for row in rows:
            if row.id not in inventory or not re.fullmatch(r"[a-f0-9]{64}", row.sha256):
                continue
            with files._directory(_storage(paths, row.id), create=True) as store:
                _, receipt = _slot(store, row.id, row.sha256)
                if (_marked(store, "hold", row.sha256) or receipt.get("skip_crc") == row.remote_crc
                        or _marked(store, "pending", row.sha256) is not False):
                    continue
                _mark(store, "pending", row.sha256)


def _local(paths, active, key, systems, build, cancel):
    name = key + CORE_SUFFIX
    with files._open(active, name) as stream:
        stamp = files._stamp(os.fstat(stream.fileno()))
        digest, crc = _copy(stream, cancel)
        if stamp != files._stamp_at(active, name):
            raise CoreUpdateError("changed")
    previous_size = 0
    try:
        with files._directory(_storage(paths, key)) as store:
            slot, receipt = _slot(store, key, digest)
            if slot:
                with files._open(store, slot + ".bin") as previous:
                    info = os.fstat(previous.fileno())
                    previous_size = min(info.st_size, info.st_blocks * 512)
            pinned = _marked(store, "hold", digest)
            pending = not pinned and bool(_marked(store, "pending", digest))
    except FileNotFoundError:
        slot, receipt, pinned, pending = "", {}, False, False
    return CoreRow(key, systems, crc, build.date, build.crc, bool(slot), receipt.get("date", ""),
                   digest, receipt.get("before", "") if slot else "", _timestamp(receipt), pinned,
                   bool(build.crc and receipt.get("skip_crc") == build.crc),
                   size=stamp[2], previous_size=previous_size, pending=pending,
                   previous_date=receipt.get("previous_date", ""))


def scan(paths: EmbercadePaths, *, online=False, reconcile=False, cancel=None, progress=None,
         config_path: Path | None = None) -> list[CoreRow]:
    """Inventory is offline unless the user specifically requests a comparison."""
    rows = []
    with _operation(paths, cancel, progress):
        inventory = _inventory(paths, cancel, config_path)
        if not inventory:
            return []
        builds = core_release.index(cancel) if online else {}
        with files._directory(paths.data / "cores") as active:
            for key, systems in inventory.items():
                row = _local(paths, active, key, systems, builds.get(key, Build("", "")), cancel)
                if online and row.pending and not batch_candidates((row,)):
                    row = replace(row, pending=False)
                    if reconcile:
                        # Only an explicit check in the core manager may retire
                        # resolved reminders. The overview remains read-only.
                        try:
                            fcntl.flock(active, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            with files._directory(_storage(paths, key)) as store:
                                if _marked(store, "pending", row.sha256):
                                    _forget(store)
                        except (OSError, files.InstallError):
                            pass
                        finally:
                            fcntl.flock(active, fcntl.LOCK_UN)
                rows.append(row)
                if progress:
                    progress(len(rows) * 99 // len(inventory))
    return rows


def _discard(store, name):
    try:
        info = os.stat(name, dir_fd=store, follow_symlinks=False)
    except FileNotFoundError:
        return
    if not files._owned(info):
        raise CoreUpdateError("backup")
    files._discard(store, name)


def _clear_slot(store, slot):
    _discard(store, slot + ".json")
    _discard(store, slot + ".bin")


def _verify(file, expected, cancel):
    file.flush()
    os.fsync(file.fileno())
    if _copy(file, cancel)[0] != expected:
        raise CoreUpdateError("changed")
    return files._stamp(os.fstat(file.fileno()))


def _candidate(store, row, target, slot, receipt, restoring, cancel, progress, builds):
    if restoring:
        if not slot or row.backup_sha256 != receipt["before"]:
            raise CoreUpdateError("backup")
        with files._open(store, slot + ".bin") as previous:
            digest, _ = _copy(previous, cancel, target)
            if digest != receipt["before"]:
                raise CoreUpdateError("backup")
        return digest, receipt["previous_date"]
    # Keep the ZIP anonymous even on interruption.
    with tempfile.TemporaryFile(dir=f"/proc/self/fd/{store}") as archive:
        digest = core_release.download(row.id, Build(row.date, row.remote_crc), archive, target, cancel, progress,
                                       builds=builds)
    return digest, row.date


@contextmanager
def _prepare_backup(store, pending, current, record, cancel):
    """Keep the other slot intact until the rename is known to have succeeded."""
    _clear_slot(store, pending)
    try:
        with files._new(store, pending + ".bin") as backup:
            if _copy(current, cancel, backup)[0] != record["before"]:
                raise CoreUpdateError("changed")
            saved = _verify(backup, record["before"], cancel)
        files._write(store, pending + ".json", record)
        manifest = files._stamp_at(store, pending + ".json")
        yield
        if (files._stamp_at(store, pending + ".bin") != saved
                or files._stamp_at(store, pending + ".json") != manifest):
            raise CoreUpdateError("backup")
    except (CoreUpdateError, OSError):
        _clear_slot(store, pending)
        raise


def _switch(active, store, row, restoring, cancel, progress, builds):
    name = row.id + CORE_SUFFIX
    slot, receipt = _slot(store, row.id, row.sha256)
    if not restoring:
        skipped = receipt.get("skip_crc") == row.remote_crc
        if _marked(store, "hold", row.sha256) or (skipped and (builds is not None or not row.skipped)):
            raise CoreUpdateError("changed")
    pending = "b" if slot == "a" else "a"
    staged = "candidate.bin"
    _discard(store, staged)
    with files._open(active, name) as current, files._new(store, staged) as candidate:
        try:
            before = files._stamp(os.fstat(current.fileno()))
            if _copy(current, cancel) != (row.sha256, row.crc):
                raise CoreUpdateError("changed")
            if progress:
                progress(5)
            digest, date = _candidate(store, row, candidate, slot, receipt, restoring, cancel, progress, builds)
            if digest == row.sha256:
                raise CoreUpdateError("changed")
            after = _verify(candidate, digest, cancel)
            core_release.inspect(candidate)
            if progress:
                progress(85)
            check(cancel)
            record = {"name": name, "before": row.sha256, "after": digest,
                      "date": date, "previous_date": receipt.get("date", ""),
                      "installed_at": int(time.time()), "skip_crc": row.crc if restoring else ""}
            core_release.require_space(candidate, os.fstat(current.fileno()).st_size)
            with _prepare_backup(store, pending, current, record, cancel):
                if progress:
                    progress(98)
                check(cancel)
                if files._stamp_at(active, name) != before or files._stamp_at(store, staged) != after:
                    raise CoreUpdateError("changed")
            os.replace(staged, name, src_dir_fd=store, dst_dir_fd=active)
            os.fsync(active)
            os.fsync(store)
            if slot:
                _clear_slot(store, slot)
        finally:
            _discard(store, staged)


def _change(paths, row, restoring, cancel, progress, config_path, *, builds=None, pin=None, remaining=()):
    with _operation(paths, cancel, progress):
        if not isinstance(row, CoreRow) or not row.sha256 or (pin is None and not restoring and not row.changed):
            raise CoreUpdateError("changed")
        files._check_path(paths.state / "emulator-sessions" / "retroarch")
        with profile_session(paths, "retroarch", editing=True):
            if row.id not in _inventory(paths, cancel, config_path):
                raise CoreUpdateError("changed")
            with (files._directory(paths.data / "cores") as active,
                  files._directory(_storage(paths, row.id), create=True) as store):
                # Distinct state profiles may share the same managed files.
                fcntl.flock(active, fcntl.LOCK_EX | fcntl.LOCK_NB)
                # Account for the optional save backup and changes between cores.
                if remaining and core_release.available(active) < estimated_space(remaining):
                    raise CoreUpdateError("space")
                if pin is not None:
                    with files._open(active, row.id + CORE_SUFFIX) as current:
                        if _copy(current, cancel)[0] != row.sha256:
                            raise CoreUpdateError("changed")
                    check(cancel)
                    if pin:
                        _mark(store, "hold", row.sha256)
                        _forget(store)
                    else:
                        _discard(store, "hold")
                        os.fsync(store)
                    return
                _switch(active, store, row, restoring, cancel, progress, builds)
                _forget(store)


def set_pinned(paths, row, pinned: bool, *, cancel=None, config_path=None):
    """A hold belongs to the exact local copy the user selected."""
    _change(paths, row, False, cancel, None, config_path, pin=pinned)


def _protect_saves(paths, cancel):
    from embercade import backups
    check(cancel)
    try:
        backups.before_core_update(paths, cancel=cancel)
    except backups.FAILURES as exc:
        check(cancel)
        raise CoreUpdateError("save_backup") from exc
    check(cancel)


def update_all(paths, rows, *, cancel=None, progress=None, config_path=None) -> BatchResult:
    """Revalidate the confirmed offers once, then switch each file independently."""
    candidates = batch_candidates(rows)
    if not candidates:
        return BatchResult()
    try:
        with _operation(paths, cancel, None):
            _remember(paths, candidates, cancel, config_path)
            check(cancel)
            if available_space(paths) < estimated_space(candidates):
                raise CoreUpdateError("space")
            builds = core_release.index(cancel)
            _protect_saves(paths, cancel)
    except CoreUpdateError as exc:
        return BatchResult(stopped=exc.code)

    updated, failures = [], []
    stopped = ""
    offline = 0
    for index, row in enumerate(candidates, 1):
        def report(percent):
            if progress:
                progress(index, len(candidates), row, percent)
        try:
            _change(paths, row, False, cancel, report, config_path, builds=builds, remaining=candidates[index - 1:])
        except CoreUpdateError as exc:
            if exc.code in ("cancelled", "storage", "space", "busy"):
                stopped = exc.code
                break
            failures.append((row.id, exc.code))
            offline = offline + 1 if exc.code == "network" else 0
            if offline == 3 and index < len(candidates):
                stopped = "network"
                break
        else:
            offline = 0
            updated.append(row.id)
    return BatchResult(tuple(updated), tuple(failures), stopped)


def update(paths: EmbercadePaths, row: CoreRow, *, cancel=None, progress=None,
           config_path: Path | None = None) -> None:
    """Install exactly the individual build confirmed from an online scan."""
    with _operation(paths, cancel, None):
        _protect_saves(paths, cancel)
    _change(paths, row, False, cancel, progress, config_path)


def restore(paths: EmbercadePaths, row: CoreRow, *, cancel=None, progress=None,
            config_path: Path | None = None) -> None:
    """Swap the current core and its last known copy, entirely offline."""
    _change(paths, row, True, cancel, progress, config_path)
