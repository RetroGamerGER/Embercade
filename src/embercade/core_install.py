"""Optional first installation of missing Libretro cores for supported systems."""
from __future__ import annotations

from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import tempfile
import time
import uuid

from embercade import core_release, core_updates, emulator_install as files
from embercade.core_release import Build, CoreUpdateError, check
from embercade.cores import CORE_SUFFIX, CoreResolutionError, LibretroCoreResolver
from embercade.emulator_settings import profile_session
from embercade.host_requirements import _read_batocera_values, _system_has_content
from embercade.launcher import SIMPLE_LIBRETRO_SYSTEMS
from embercade.paths import EmbercadePaths
from embercade.runtime import load_config
from embercade.system_check import SystemCheck


@dataclass(frozen=True)
class Offer:
    id: str
    logical: tuple[str, ...]
    systems: tuple[str, ...]
    build: Build | None


@dataclass(frozen=True)
class Result:
    installed: tuple[str, ...]
    failures: tuple[tuple[str, str], ...]
    stopped: str = ""


def _allowed():
    return {
        system.findtext("name"): {
            key for node in system.findall('./emulators/emulator[@name="libretro"]/cores/core')
            if core_release.CORE_ID.fullmatch(key := (node.text or "").strip())
        }
        for system in core_updates._catalog() if system.findtext("name") in SIMPLE_LIBRETRO_SYSTEMS
    }


def _missing(resolver, logical):
    # A user override, even a broken one, would continue to win on the next launch.
    if logical in resolver.overrides:
        return False
    try:
        resolver.resolve(logical)
    except CoreResolutionError:
        # Never shadow unreadable entries or dangling links with a managed core.
        return not any(os.path.lexists(directory.path / (name + CORE_SUFFIX))
                       for name in resolver.binary_candidates(logical)
                       for directory in resolver.core_directories)
    return False


def _profile(config_path):
    config = load_config(config_path)
    return EmbercadePaths.from_environment(config=config), config


def _recommendations(paths, config, cancel, include_empty):
    # Use the same shipped catalog and choice resolver as the system check.
    from embercade.cli import _project_root, _project_runtime, _systems_config

    root = _project_root()
    probe = SystemCheck(paths=paths, config=config, runtime=_project_runtime(root),
                        catalog_root=_systems_config(root).parent, environment=os.environ)
    allowed = _allowed()
    systems = []
    for sid, spec in probe.catalog.items():
        check(cancel)
        if sid in allowed and (include_empty or _system_has_content(paths.rom_root, spec)):
            systems.append(sid)
    # First run happens before any frontend session has created batocera.conf.
    # Respect the shipped overrides (including PSP, N64 and Beetle PSX HW).
    defaults = _read_batocera_values((root / "resources/defaults/batocera.conf", paths.batocera_conf))
    configured = probe.libretro_choices(systems) if paths.batocera_conf.is_file() else {}
    result = {}
    for sid in systems:
        check(cancel)
        spec = probe.catalog[sid]
        if sid in configured:
            choices = configured[sid]
        elif defaults.get(sid + ".emulator", spec.default_emulator) == "libretro":
            choices = (defaults.get(sid + ".core", spec.default_core),)
        else:
            continue
        for logical in choices:
            if logical in allowed[sid] and _missing(probe.core_resolver, logical):
                result.setdefault(logical, set()).add("MAME" if sid == "mame" else spec.fullname)
    return result, probe.core_resolver


def preview(config_path: Path, *, include_empty=False, cancel=None) -> tuple[Offer, ...]:
    """Resolve the offers only after an explicit request. No missing core means no HTTP."""
    paths, config = _profile(config_path)
    with core_updates._operation(paths, cancel, None):
        missing, resolver = _recommendations(paths, config, cancel, include_empty)
        if not missing:
            return ()
        return _offers(missing, resolver, core_release.index(cancel))


def _offers(missing, resolver, builds):
    """Group logical aliases, even before a wizard user requests the build list."""
    combined = {}
    for logical, systems in missing.items():
        names = resolver.binary_candidates(logical)
        key = next((name for name in names if name in builds), names[0])
        keys, titles = combined.setdefault(key, (set(), set()))
        keys.add(logical)
        titles.update(systems)
    return tuple(Offer(key, tuple(sorted(keys)), tuple(sorted(titles)), builds.get(key))
                 for key, (keys, titles) in sorted(combined.items()))


def _ensure_missing(paths, config_path, item):
    current, config = _profile(config_path)
    if current != paths:
        raise CoreUpdateError("changed")
    resolver = LibretroCoreResolver.from_host(config, os.environ)
    if not item.logical or not all(item.id in resolver.binary_candidates(logical)
                                   and _missing(resolver, logical) for logical in item.logical):
        raise CoreUpdateError("changed")
    return resolver


def _first_copy(paths, config_path, active, item, builds, cancel, progress):
    _ensure_missing(paths, config_path, item)
    name = item.id + CORE_SUFFIX
    staged = "." + uuid.uuid4().hex
    with (files._directory(core_updates._storage(paths, item.id), create=True) as store,
          files._new(store, staged) as candidate):
        try:
            with tempfile.TemporaryFile(dir=f"/proc/self/fd/{store}") as archive:
                digest = core_release.download(item.id, item.build, archive, candidate,
                                               cancel, progress, builds=builds)
            stamp = core_updates._verify(candidate, digest, cancel)
            core_release.inspect(candidate)
            if progress:
                progress(95)
            resolver = _ensure_missing(paths, config_path, item)
            check(cancel)
            # The digest binds the receipt to this build. A crash before link
            # cannot advertise a previous version or make a partial core active.
            files._write(store, "installed.json", {
                "name": name, "before": "0" * 64, "after": digest,
                "date": item.build.date, "installed_at": int(time.time()),
            })
            if files._stamp_at(store, staged) != stamp:
                raise CoreUpdateError("changed")
            check(cancel)
            try:
                os.link(staged, name, src_dir_fd=store, dst_dir_fd=active, follow_symlinks=False)
            except FileExistsError as error:
                raise CoreUpdateError("changed") from error
        finally:
            files._discard(store, staged)
        os.fsync(active)
        os.fsync(store)
    # Check what a new game will actually resolve, including logical aliases.
    try:
        for logical in item.logical:
            resolved = resolver.resolve(logical)
            if resolved.path != paths.data / "cores" / name or not resolved.probably_loadable:
                raise CoreUpdateError("changed")
    except CoreResolutionError as error:
        raise CoreUpdateError("changed") from error
    with files._open(active, name) as installed:
        if core_updates._copy(installed, None)[0] != digest:
            raise CoreUpdateError("changed")


def install(config_path: Path, selected, *, cancel=None, progress=None) -> Result:
    """Download only confirmed builds. Always use no-replace activation."""
    installed, failures = [], []
    selected = tuple(selected)
    if not selected:
        return Result((), ())
    paths, _ = _profile(config_path)
    stopped = ""
    try:
        with core_updates._operation(paths, cancel, None):
            allowed = set().union(*_allowed().values())
            if (not all(isinstance(item, Offer) and item.build and core_release.CORE_ID.fullmatch(item.id)
                        and set(item.logical) <= allowed for item in selected)
                    or len({item.id for item in selected}) != len(selected)):
                raise CoreUpdateError("invalid")
            files._check_path(paths.state / "emulator-sessions" / "retroarch")
            with (profile_session(paths, "retroarch", editing=True),
                  files._directory(paths.data / "cores", create=True) as active):
                fcntl.flock(active, fcntl.LOCK_EX | fcntl.LOCK_NB)
                builds = core_release.index(cancel)
                offline = 0
                for number, item in enumerate(selected, 1):
                    check(cancel)

                    def report(percent):
                        if progress:
                            progress(number, len(selected), item, percent)

                    report(0)
                    try:
                        _first_copy(paths, config_path, active, item, builds, cancel, report)
                    except CoreUpdateError as error:
                        if error.code in ("cancelled", "space"):
                            raise
                        failures.append((item.id, error.code))
                        offline = offline + 1 if error.code == "network" else 0
                        if offline == 3 and number < len(selected):
                            stopped = "network"
                            break
                    else:
                        offline = 0
                        installed.append(item.id)
                    report(100)
    except CoreUpdateError as error:
        stopped = error.code
    return Result(tuple(installed), tuple(failures), stopped)
