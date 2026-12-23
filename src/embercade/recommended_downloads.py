"""Collection-based first installs. Only an explicit online preview contacts publishers."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import tempfile

from embercade import core_install, core_release, core_updates, emulator_setup, imports
from embercade import emulator_release as github, wizard_sections as sections
from embercade.core_release import CoreUpdateError, check
from embercade.paths import EmbercadePaths
from embercade.setup_flow import SetupDraft


@dataclass(frozen=True)
class App:
    section: str
    local: Path | None = None
    size: int = 0
    digest: str = ""
    release: github.Release | None = None

    @property
    def name(self):
        return emulator_setup.NAMES[self.section]

    @property
    def version(self):
        return self.release.tag if self.release else ""


@dataclass(frozen=True)
class Plan:
    cores: tuple[core_install.Offer, ...] = ()
    apps: tuple[App, ...] = ()
    issues: tuple[tuple[str, str], ...] = ()
    paths: EmbercadePaths | None = None

    @property
    def ready(self):
        return (any(item.local or item.release for item in self.apps)
                or any(item.build for item in self.cores))


def _images(app_dirs, cancel):
    # Only the supplied folders, never a recursive walk over a network share.
    seen = set()
    for folder in dict.fromkeys(map(Path, app_dirs)):
        check(cancel)
        try:
            if not folder.is_absolute() or folder.resolve(strict=True) != folder:
                continue
            with os.scandir(folder) as entries:
                for index, entry in enumerate(entries):
                    check(cancel)
                    if index >= 4096 or len(seen) >= 32:
                        raise CoreUpdateError("limit")
                    if (not entry.name.casefold().endswith(".appimage")
                            or entry.name.startswith(".") or not entry.name.isprintable()):
                        continue
                    if entry.is_file(follow_symlinks=False) and entry.path not in seen:
                        seen.add(entry.path)
                        yield Path(entry.path)
        except OSError:
            continue


def _local_apps(app_dirs, sections_needed, cancel):
    """Recognize providers without executing files or trusting their filenames."""
    found = {section: {} for section in sections_needed}
    for path in _images(app_dirs, cancel):
        try:
            with imports._open_regular(path) as source:
                if not 0 < os.fstat(source.fileno()).st_size <= github.MAX_SIZE:
                    continue
                for section in sections_needed:
                    check(cancel)
                    source.seek(0)
                    try:
                        info = imports._inspect_provider_stream(
                            source, require_executable=False, provider=sections.PROVIDERS[section])
                    except imports.ImportError:
                        continue
                    digest, _ = core_updates._copy(source, cancel)
                    if imports._inspection_stamp(os.fstat(source.fileno())) == imports._inspection_stamp(info):
                        found[section].setdefault(digest, App(section, path, info.st_size, digest))
                    break
        except (OSError, imports.ImportError):
            continue
        except CoreUpdateError as error:
            if error.code == "cancelled":
                raise
    return found


def _apps(config_path, paths, report, app_dirs, online, installing, cancel, issues):
    original = SetupDraft.read(config_path).original
    wanted = emulator_setup.recommendations(report, set(sections.PROVIDERS))
    wanted = {key for key in wanted if report.get(key) not in emulator_setup.READY
              and sections.download_available(config_path, original, key)}
    if not wanted:
        return ()
    inspect = set(wanted)
    # A fresh Xbox installation can also use an existing Canary image. Never
    # switch a saved selection, nor download both Xbox builds for the same games.
    if ("xenia" in wanted and not os.path.lexists(paths.batocera_conf)
            and sections.download_available(config_path, original, "canary")):
        inspect.add("canary")
    try:
        local = _local_apps(app_dirs, sorted(inspect), cancel)
    except CoreUpdateError as error:
        if error.code != "limit":
            raise
        # A partial scan cannot tell whether there are conflicting versions.
        local = {}
        issues.append(("AppImages", "limit"))
    if "xenia" in wanted and not local.get("xenia") and len(local.get("canary", ())) == 1:
        wanted.remove("xenia")
        wanted.add("canary")

    result = []
    for section in emulator_setup.NAMES:
        if section not in wanted:
            continue
        check(cancel)
        matches = local.get(section, {})
        if len(matches) == 1:
            result.extend(matches.values())
            continue
        item = App(section)
        if matches:
            issues.append((item.name, "ambiguous"))
        if online:
            try:
                # The wizard can install the explicitly selected inspection
                # tools before downloading. Only release metadata is read here.
                if {"squashfs-tools", "binutils"}.isdisjoint(installing):
                    sections.require_download_tools()
                release = emulator_setup.Selection(section).preview(cancel)
                item = App(section, size=release.size, digest=release.digest, release=release)
            except github.Interrupted as error:
                raise CoreUpdateError("cancelled") from error
            except sections.SectionError:
                issues.append((item.name, "tools"))
            except github.NetworkError:
                issues.append((item.name, "network"))
            except (OSError, ValueError):
                issues.append((item.name, "invalid"))
        result.append(item)
    return tuple(result)


def preview(config_path: Path, report: dict, *, app_dirs=(), adopting=(), online=False,
            installing=(), cancel=None) -> Plan:
    """Return local offers and missing items. Only online previews pin remote builds."""
    cancel = cancel or (lambda: False)
    check(cancel)
    paths, config = core_install._profile(config_path)
    issues = []
    cores = ()
    try:
        with core_updates._operation(paths, cancel, None):
            missing, resolver = core_install._recommendations(paths, config, cancel, False)
            for item in adopting:
                for key in item.logical:
                    missing.pop(key, None)
            if missing:
                cores = core_install._offers(missing, resolver, {})
                if online:
                    cores = core_install._offers(missing, resolver, core_release.index(cancel))
                    issues.extend((item.id, "unavailable") for item in cores if not item.build)
    except CoreUpdateError as error:
        if error.code == "cancelled":
            raise
        issues.append(("RetroArch", error.code))
    check(cancel)
    apps = _apps(config_path, paths, report, app_dirs, online, installing, cancel, issues)
    check(cancel)
    return Plan(cores, apps, tuple(issues), paths)


def _install_app(config_path, item, folder, cancel, progress):
    original = SetupDraft.read(config_path).original
    if not sections.download_available(config_path, original, item.section):
        raise CoreUpdateError("changed")
    if item.local:
        # Keep the exact image the user approved. Do not have the importer
        # reopen a mutable share between rechecking the digest and activation.
        source = folder / "selected.AppImage"
        with imports._open_regular(item.local) as stream, source.open("xb") as target:
            if os.fstat(stream.fileno()).st_size != item.size:
                raise CoreUpdateError("changed")
            digest, _ = core_updates._copy(stream, cancel, target)
            if digest != item.digest:
                raise CoreUpdateError("changed")
        choice = emulator_setup.Confirmed(emulator_setup.Selection(item.section, source), None)
    else:
        try:
            sections.require_download_tools()
        except sections.SectionError as error:
            raise CoreUpdateError("tools") from error
        choice = emulator_setup.Confirmed(emulator_setup.Selection(item.section), item.release)
        source = choice.prepare(folder, lambda n: progress(min(90, 90 * n // item.release.size)), cancel)
    progress(95)
    check(cancel)
    result = emulator_setup.install(config_path, original, [(choice, source)], first_run=True)
    if result[item.section]:
        raise result[item.section]


def install(config_path: Path, plan: Plan, *, cancel=None, progress=None) -> core_install.Result:
    """Apply confirmed items only. An offline plan can never download anything."""
    cancel = cancel or (lambda: False)
    installed, failures = [], []
    apps = sorted((item for item in plan.apps if item.local or item.release),
                  key=lambda item: item.local is None)
    cores = tuple(item for item in plan.cores if item.build)
    total = len(apps) + len(cores)
    if not total:
        return core_install.Result((), ())

    def report(number, name, percent):
        if progress:
            progress(number, total, name, percent)

    try:
        check(cancel)
        if core_install._profile(config_path)[0] != plan.paths:
            raise CoreUpdateError("changed")
        for number, item in enumerate(apps, 1):
            check(cancel)
            report(number, item.name, 0)
            try:
                with tempfile.TemporaryDirectory(prefix="embercade-setup-") as work:
                    _install_app(config_path, item, Path(work), cancel,
                                 lambda percent: report(number, item.name, percent))
            except CoreUpdateError as error:
                if error.code == "cancelled":
                    raise
                failures.append((item.name, error.code))
            except github.Interrupted as error:
                raise CoreUpdateError("cancelled") from error
            except github.NetworkError:
                failures.append((item.name, "network"))
            except OSError:
                failures.append((item.name, "storage"))
            except (ValueError, RuntimeError):
                failures.append((item.name, "invalid"))
            else:
                installed.append(item.section)
            report(number, item.name, 100)
        if cores:
            result = core_install.install(
                config_path, cores, cancel=cancel,
                progress=lambda n, _, item, percent: report(len(apps) + n, item.id, percent))
            return core_install.Result(tuple(installed) + result.installed,
                                       tuple(failures) + result.failures, result.stopped)
    except CoreUpdateError as error:
        return core_install.Result(tuple(installed), tuple(failures), error.code)
    return core_install.Result(tuple(installed), tuple(failures))
