"""Manual Nightly updates for Embercade's own Libretro directory.

One durable rollback slot is active at a time. Write the other slot and
its receipt *before* replacing the core. The SHA-256 of the live file then
identifies the correct slot even if power is lost during the rename.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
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
                if (match.source != "embercade-managed" or match.path.parent != directory
                        or not match.probably_loadable or not files._owned(match.path.lstat())):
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


def installed_info(paths, key: str) -> tuple[str, int]:
    """Return build date and local activation time only for the matching binary."""
    if not core_release.CORE_ID.fullmatch(key):
        return "", 0
    try:
        with (files._directory(_storage(paths, key)) as store,
              files._directory(paths.data / "cores") as active,
              files._open(active, key + CORE_SUFFIX) as current):
            _, receipt = _slot(store, key, _copy(current, None)[0])
            return receipt.get("date", ""), _timestamp(receipt)
    except (OSError, CoreUpdateError, files.InstallError):
        return "", 0


def _pinned(store, digest):
    try:
        with files._open(store, "hold") as marker:
            return marker.read(65) == digest.encode("ascii")
    except FileNotFoundError:
        return False


def _local(paths, active, key, systems, build, cancel):
    name = key + CORE_SUFFIX
    with files._open(active, name) as stream:
        stamp = files._stamp(os.fstat(stream.fileno()))
        digest, crc = _copy(stream, cancel)
        if stamp != files._stamp_at(active, name):
            raise CoreUpdateError("changed")
    try:
        with files._directory(_storage(paths, key)) as store:
            slot, receipt = _slot(store, key, digest)
            pinned = _pinned(store, digest)
    except FileNotFoundError:
        slot, receipt, pinned = "", {}, False
    return CoreRow(key, systems, crc, build.date, build.crc, bool(slot), receipt.get("date", ""),
                   digest, receipt.get("before", "") if slot else "", _timestamp(receipt), pinned,
                   bool(build.crc and receipt.get("skip_crc") == build.crc))


def scan(paths: EmbercadePaths, *, online=False, cancel=None, progress=None,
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
                rows.append(_local(paths, active, key, systems, builds.get(key, Build("", "")), cancel))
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
        if _pinned(store, row.sha256) or (skipped and (builds is not None or not row.skipped)):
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


def _change(paths, row, restoring, cancel, progress, config_path, *, builds=None, pin=None):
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
                if pin is not None:
                    with files._open(active, row.id + CORE_SUFFIX) as current:
                        if _copy(current, cancel)[0] != row.sha256:
                            raise CoreUpdateError("changed")
                    check(cancel)
                    if pin:
                        _discard(store, "hold.new")
                        try:
                            with files._new(store, "hold.new") as marker:
                                marker.write(row.sha256.encode("ascii"))
                                marker.flush()
                                os.fsync(marker.fileno())
                            os.replace("hold.new", "hold", src_dir_fd=store, dst_dir_fd=store)
                        finally:
                            _discard(store, "hold.new")
                    else:
                        _discard(store, "hold")
                    os.fsync(store)
                    return
                _switch(active, store, row, restoring, cancel, progress, builds)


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
            _change(paths, row, False, cancel, report, config_path, builds=builds)
        except CoreUpdateError as exc:
            if exc.code in ("cancelled", "storage", "busy"):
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
