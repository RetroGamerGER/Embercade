"""Offer managed copies of supported external Libretro cores without changing the originals."""
from __future__ import annotations

from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import shutil
import uuid

from embercade import core_install, core_release, core_updates, emulator_install as files, imports
from embercade.core_release import CoreUpdateError, check
from embercade.cores import CORE_SUFFIX, CoreResolutionError, LibretroCoreResolver
from embercade.emulator_settings import profile_session
from embercade.launcher import SIMPLE_LIBRETRO_SYSTEMS


@dataclass(frozen=True)
class Offer:
    id: str
    logical: tuple[str, ...]
    systems: tuple[str, ...]
    path: Path
    size: int
    stamp: tuple[int, ...]
    destination: Path


class _Probe:
    """Keep the shared ELF checks cancellable and reads small on mounted shares."""

    def __init__(self, stream, size, cancel):
        self.stream, self.size, self.cancel = stream, size, cancel
        self.seek = stream.seek

    def read(self, size):
        check(self.cancel)
        remaining = max(0, self.size - self.stream.tell())
        return self.stream.read(min(size, remaining, 64 * 1024))


def _catalog():
    titles = {}
    for system in core_updates._catalog():
        sid = system.findtext("name")
        if sid not in SIMPLE_LIBRETRO_SYSTEMS:
            continue
        title = "MAME" if sid == "mame" else system.findtext("fullname") or sid
        for node in system.findall('./emulators/emulator[@name="libretro"]/cores/core'):
            logical = (node.text or "").strip()
            if core_release.CORE_ID.fullmatch(logical):
                titles.setdefault(logical, set()).add(title)
    return titles


def _additional_files(extra_dirs, cancel):
    # One bounded listing per share rather than a network stat for every
    # combination of directory and catalog entry. Never walk subdirectories.
    found = {}
    for folder in dict.fromkeys(map(Path, extra_dirs)):
        check(cancel)
        try:
            with files._directory(folder) as fd, os.scandir(fd) as entries:
                for index, entry in enumerate(entries):
                    check(cancel)
                    if index >= 4096:
                        break
                    if entry.name.endswith(CORE_SUFFIX) and entry.is_file(follow_symlinks=False):
                        found.setdefault(folder, set()).add(entry.name)
        except (OSError, files.InstallError):
            continue
    return found


def _source(resolver, logical, additional):
    # Explicit Embercade settings take precedence even over a managed copy.
    # Never shadow existing or broken entries in either of those directories.
    if logical in resolver.overrides:
        return None
    names = tuple(key + CORE_SUFFIX for key in resolver.binary_candidates(logical))
    managed = next((entry.path for entry in resolver.core_directories if entry.source == "embercade-managed"), None)
    if managed is None or any(managed / name in resolver.overrides.values() for name in names):
        return None
    for directory in resolver.core_directories:
        if directory.source in ("embercade-config", "embercade-managed"):
            if any(os.path.lexists(directory.path / name) for name in names):
                return None
    try:
        match = resolver.resolve(logical)
    except CoreResolutionError:
        if not additional or any(os.path.lexists(directory.path / name)
                                 for directory in resolver.core_directories for name in names):
            return None
        # Additional folders are discovery hints, not a new search order for
        # games. Do not guess between two different sources on network shares.
        candidates = set()
        for folder, files_found in additional.items():
            for name in names:
                if name in files_found:
                    candidates.add(folder / name)
                    break
        return candidates.pop() if len(candidates) == 1 else None
    if match.probably_loadable and match.source not in ("embercade-config", "embercade-managed"):
        return match.path
    return None


def preview(config_path: Path, *, extra_dirs=(), cancel=None, expected_paths=None) -> tuple[Offer, ...]:
    """Read only the shipped catalog and existing files. Never launch a core or contact Buildbot."""
    paths, config = core_install._profile(config_path)
    if expected_paths is not None and paths != expected_paths:
        return ()
    destination = paths.data / "cores"
    offers = []
    with core_updates._operation(paths, cancel, None):
        if destination.resolve() != destination:
            return ()
        resolver = LibretroCoreResolver.from_host(config, os.environ)
        additional = _additional_files(extra_dirs, cancel)
        grouped = {}
        for logical, systems in _catalog().items():
            check(cancel)
            path = _source(resolver, logical, additional)
            if path is not None:
                keys, titles = grouped.setdefault(path, (set(), set()))
                keys.add(logical)
                titles.update(systems)
        for path, (keys, titles) in grouped.items():
            check(cancel)
            key = path.name.removesuffix(CORE_SUFFIX)
            if not core_release.CORE_ID.fullmatch(key):
                continue
            try:
                with (files._directory(path.parent) as folder,
                      files._open(folder, path.name, private=False) as stream):
                    info = os.fstat(stream.fileno())
                    probe = _Probe(stream, info.st_size, cancel)
                    if (info.st_nlink != 1 or info.st_size > core_release.MAX_SIZE
                            or imports._elf_header(probe, info.st_size)
                            or not imports._has_libretro_symbols(probe)):
                        continue
            except (OSError, files.InstallError):
                continue
            offers.append(Offer(key, tuple(sorted(keys)), tuple(sorted(titles)), path,
                                info.st_size, files._stamp(info), destination))
    return tuple(sorted(offers, key=lambda offer: offer.id))


def _ensure_current(paths, config_path, item, additional):
    current, config = core_install._profile(config_path)
    if current != paths or item.destination != paths.data / "cores":
        raise CoreUpdateError("changed")
    resolver = LibretroCoreResolver.from_host(config, os.environ)
    if not all(_source(resolver, logical, additional) == item.path for logical in item.logical):
        raise CoreUpdateError("changed")


def _copy(paths, config_path, item, additional, active, cancel, progress):
    _ensure_current(paths, config_path, item, additional)
    name = item.id + CORE_SUFFIX
    staged = "." + uuid.uuid4().hex
    with (files._directory(item.path.parent) as folder,
          files._open(folder, name, private=False) as source,
          files._new(active, staged) as candidate):
        try:
            info = os.fstat(source.fileno())
            if files._stamp(info) != item.stamp or info.st_nlink != 1 or info.st_size != item.size:
                raise CoreUpdateError("changed")
            digest, _ = core_updates._copy(source, cancel, candidate)
            progress(60)
            stamp = core_updates._verify(candidate, digest, cancel)
            core_release.inspect(candidate)
            progress(95)
            _ensure_current(paths, config_path, item, additional)
            if (files._stamp(item.path.lstat()) != item.stamp or files._stamp_at(active, staged) != stamp
                    or item.destination.resolve() != item.destination
                    or not os.path.samestat(item.destination.stat(), os.fstat(active))):
                raise CoreUpdateError("changed")
            check(cancel)
            # Atomic no-replace activation. A local copy has no Buildbot receipt.
            try:
                os.link(staged, name, src_dir_fd=active, dst_dir_fd=active, follow_symlinks=False)
            except FileExistsError as error:
                raise CoreUpdateError("changed") from error
        finally:
            files._discard(active, staged)
        os.fsync(active)


def adopt(config_path: Path, selected, *, extra_dirs=(), cancel=None, progress=None) -> core_install.Result:
    """Copy only confirmed files. Cancellation leaves completed copies usable."""
    selected = tuple(selected)
    if not selected:
        return core_install.Result((), ())
    installed, failures = [], []
    stopped = ""
    paths, config = core_install._profile(config_path)
    try:
        with core_updates._operation(paths, cancel, None):
            allowed = _catalog()
            if (not all(isinstance(item, Offer) and core_release.CORE_ID.fullmatch(item.id)
                        and item.path.name == item.id + CORE_SUFFIX and item.logical
                        and set(item.logical) <= allowed.keys() and 0 < item.size <= core_release.MAX_SIZE
                        for item in selected) or len({item.id for item in selected}) != len(selected)):
                raise CoreUpdateError("invalid")
            if any(item.destination != paths.data / "cores" for item in selected):
                raise CoreUpdateError("changed")
            # A managed fallback outranks an external exact match. When both
            # were selected, copy the exact match first (e.g. flycastvl before
            # flycast), so the first copy cannot hide the second one.
            resolver = LibretroCoreResolver.from_host(config, os.environ)
            fallbacks = {name for item in selected for logical in item.logical
                         for name in resolver.binary_candidates(logical) if name != item.id}
            selected = sorted(selected, key=lambda item: item.id in fallbacks)
            additional = _additional_files(extra_dirs, cancel)
            files._check_path(paths.state / "emulator-sessions" / "retroarch")
            with (profile_session(paths, "retroarch", editing=True),
                  files._directory(paths.data / "cores", create=True) as active):
                fcntl.flock(active, fcntl.LOCK_EX | fcntl.LOCK_NB)
                if shutil.disk_usage(active).free < sum(item.size for item in selected):
                    raise CoreUpdateError("space")
                for number, item in enumerate(selected, 1):
                    check(cancel)

                    def report(percent):
                        if progress:
                            progress(number, len(selected), item, percent)

                    report(0)
                    try:
                        _copy(paths, config_path, item, additional, active, cancel, report)
                    except (FileNotFoundError, NotADirectoryError):
                        failures.append((item.id, "changed"))
                    except CoreUpdateError as error:
                        if error.code == "cancelled":
                            raise
                        failures.append((item.id, error.code))
                    else:
                        installed.append(item.id)
                    report(100)
    except CoreUpdateError as error:
        stopped = error.code
    return core_install.Result(tuple(installed), tuple(failures), stopped)
