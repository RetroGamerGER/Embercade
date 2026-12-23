"""Plan the short wizard without writing the user's profile. Apply only the reviewed plan."""
from __future__ import annotations

from dataclasses import dataclass, replace
import os
from pathlib import Path
import tempfile
import tomllib

from embercade import core_adoption, core_updates, recommended_downloads, setup_flow, xemu
from embercade.collection_search import Collection
from embercade.core_release import CoreUpdateError, check
from embercade.first_run import FirstRunState, read_state
from embercade.paths import EmbercadePaths


@dataclass(frozen=True)
class Selection:
    collection: Collection | None = None
    library: Path | None = None
    extra: Collection | None = None
    bios: Path | None = None
    import_cores: bool = True
    local_apps: bool = True
    downloads: bool = True
    packages: bool = True
    desktop: bool = False
    xbox_files: bool = True
    psp_files: bool = True
    existing: bool = False

    def sources(self, name):
        return tuple(dict.fromkeys(folder for group in (self.extra, self.collection) if group
                                   for folder in getattr(group, name)))

    def source(self, name):
        return next((getattr(group, name) for group in (self.extra, self.collection)
                     if group and getattr(group, name)), None)


@dataclass(frozen=True)
class Review:
    selection: Selection
    original: str | None
    text: str
    roms: Path
    bios: Path
    create: tuple[Path, ...]
    report: dict
    systems: tuple[str, ...]
    offers: tuple[core_adoption.Offer, ...]
    plan: recommended_downloads.Plan
    online: bool
    xbox: Path | None
    psp: Path | None
    xbox_size: int

    @property
    def imports(self):
        return self.offers if self.selection.import_cores else ()

    @property
    def missing(self):
        return len(self.plan.cores) + sum(not app.local for app in self.plan.apps)

    @property
    def chosen(self):
        return replace(self.plan, cores=self.plan.cores if self.selection.downloads else (),
                       apps=tuple(app for app in self.plan.apps if app.local or self.selection.downloads))

    @property
    def packages(self):
        return tuple(self.report["packages"]) if self.selection.packages else ()


def assess(paths, config):
    """No AUR helper or publisher queries during local discovery."""
    from embercade.cli import _assess_host, _project_root
    from embercade.guided_packages import recommendations
    from embercade.host_requirements import BootstrapPlan
    from embercade.installer_preferences import status_report

    project = _project_root()
    assessment = _assess_host(paths, config, project)
    plan = BootstrapPlan(assessment, recommendations(assessment))
    return status_report(paths, config, assessment, plan, project)


def current(config_path: Path):
    state = read_state(config_path)
    config = tomllib.loads(setup_flow.SetupDraft.read(config_path).text)
    return state, assess(EmbercadePaths.from_environment(config=config), config)


def _xbox_size(paths, folder):
    if not folder:
        return 0
    destination = xemu.isolated_xemu_files(paths)
    size = 0
    for field, name in xemu._BIOS_SOURCE_NAMES.items():
        path = folder / name
        if path.is_symlink() or folder.resolve() != folder:
            raise CoreUpdateError("changed")
        if not getattr(destination, field).exists() and path.is_file():
            size += path.stat().st_size
    return size


def _defaults(roms=None):
    base = Path.home() / "Games" / "Embercade"
    bios = base / "bios"
    if roms and bios.is_relative_to(roms):
        bios = Path.home() / ".local" / "share" / "embercade-library" / "bios"
    return base / "roms", bios


def _paths(state, selection):
    roms = selection.library or (Path(state.roms) if state.roms else None)
    bios = selection.bios or (Path(state.bios) if state.bios else selection.source("bios"))
    default_roms, default_bios = _defaults(roms)
    create = []
    for path in (roms, bios):
        if path:
            setup_flow.validate_collection_path(str(path), "Collection")
    if roms is None:
        roms = default_roms
        create.append(roms)
    if bios is None:
        bios = default_bios
        create.append(bios)
    for path in create:
        if path.resolve() != path or (path == bios and path.is_relative_to(roms) and not path.is_dir()):
            raise CoreUpdateError("invalid")
    return roms, bios, tuple(create)


def _validate(config, config_path, roms, bios, create):
    paths = EmbercadePaths.from_environment(config=config)
    if paths.roms != roms or paths.bios != bios:
        raise CoreUpdateError("override")
    paths.validate_application_boundary(os.environ, targets=(config_path, *create))
    for row in paths.validate_collection_roots(extra_writable=(config_path,)):
        if not row.ok and not (row.path in create and row.status == "MISSING"):
            raise CoreUpdateError("invalid")
    return paths


def review(state: FirstRunState, selection: Selection, *, online=False, cancel=None) -> Review:
    check(cancel)
    draft = setup_flow.SetupDraft.read(state.config_path)
    roms, bios, create = _paths(state, selection)
    if state.configured and str(roms) == state.roms and str(bios) == state.bios:
        text = draft.text
    else:
        text = setup_flow.update_config_text(draft.text, roms=roms, bios=bios, xenia_edge=None,
                                             exit_hotkey=state.exit_hotkey)
    config = tomllib.loads(text)
    paths = _validate(config, state.config_path, roms, bios, create)
    with tempfile.TemporaryDirectory(prefix="embercade-review-") as directory:
        temp = Path(directory)
        # A fresh library may not have a BIOS directory yet. Never create it on a share.
        if bios in create and not bios.exists():
            (temp / "bios").mkdir()
            status_paths = replace(paths, bios=temp / "bios")
        else:
            status_paths = paths
        report = assess(status_paths, config)
        check(cancel)
        titles = {node.findtext("name"): node.findtext("fullname") for node in core_updates._catalog()}
        active = report["active_systems"]
        systems = tuple(titles.get(key) or key for key in active)
        psp = selection.source("psp") if "psp" in active and not state.ppsspp_assets else None
        if psp and selection.psp_files:
            text = setup_flow.update_config_text(text, roms=roms, bios=bios, xenia_edge=None,
                                                 exit_hotkey=state.exit_hotkey, ppsspp_assets=psp)
        xbox = selection.source("xbox") if "xbox" in active and not state.xemu_prepared else None
        preview_path = temp / "embercade.toml"
        preview_path.write_text(text, encoding="utf-8")
        offers = core_adoption.preview(preview_path, extra_dirs=selection.sources("cores"), cancel=cancel)
        plan = recommended_downloads.preview(
            preview_path, report, app_dirs=selection.sources("apps") if selection.local_apps else (),
            installing=report["packages"] if selection.packages else (),
            adopting=offers if selection.import_cores else (), online=online and selection.downloads, cancel=cancel)
    return Review(selection, draft.original, text, roms, bios, create, report, systems,
                  offers, plan, online, xbox, psp, _xbox_size(paths, xbox) if selection.xbox_files else 0)


@dataclass(frozen=True)
class Outcome:
    installed: tuple[str, ...]
    failures: tuple[tuple[str, str], ...]
    stopped: str
    launcher: str | None


def apply(config_path, item: Review, *, cancel, progress) -> Outcome:
    """Commit valid paths once. Do not lose successful imports if a later item fails."""
    from embercade import desktop_integration, guided_packages, emulator_install

    check(cancel)
    if setup_flow.SetupDraft.read(config_path).original != item.original:
        raise CoreUpdateError("changed")
    config = tomllib.loads(item.text)
    paths = _validate(config, config_path, item.roms, item.bios, item.create)
    if paths != item.plan.paths:
        raise CoreUpdateError("changed")
    for folder in item.create:
        if folder not in _defaults(item.roms) or folder.resolve() != folder:
            raise CoreUpdateError("invalid")
        with emulator_install._directory(folder, create=True):
            pass
    _validate(config, config_path, item.roms, item.bios, ())
    check(cancel)
    if item.text != item.original:
        setup_flow.SetupDraft(item.original, item.text).commit(config_path)
    failures, installed = [], []
    launcher = None
    if item.packages and not cancel():
        progress(0, 0, "System software", 0)
        try:
            code = guided_packages.install(item.packages)
        except (OSError, ValueError, RuntimeError):
            code = 1
        if code:
            failures.append(("System software", "cancelled" if code == 126 else "failed"))
    if item.selection.desktop and not cancel():
        progress(0, 0, "Desktop integration", 0)
        try:
            if desktop_integration.legacy_menu_image(os.environ):
                raise ValueError("Existing installation")
            result = desktop_integration.integrate(os.environ)
            launcher = result["launcher"]
        except (OSError, ValueError, RuntimeError):
            failures.append(("Desktop integration", "failed"))
    if item.xbox and item.selection.xbox_files and not cancel():
        progress(0, 0, "Xbox system files", 0)
        try:
            if _xbox_size(paths, item.xbox) != item.xbox_size:
                raise CoreUpdateError("changed")
            xemu.prepare_xemu_files_from(paths, item.xbox)
        except (OSError, ValueError, RuntimeError):
            failures.append(("Xbox system files", "failed"))
    result = core_adoption.adopt(config_path, item.imports, extra_dirs=item.selection.sources("cores"),
                                 cancel=cancel, progress=lambda n, t, offer, p: progress(n, t, offer.id, p))
    installed.extend(result.installed)
    failures.extend(result.failures)
    if not result.stopped and not cancel() and item.chosen.ready:
        result = recommended_downloads.install(config_path, item.chosen, cancel=cancel, progress=progress)
        installed.extend(result.installed)
        failures.extend(result.failures)
    return Outcome(tuple(installed), tuple(failures), result.stopped or ("cancelled" if cancel() else ""), launcher)
