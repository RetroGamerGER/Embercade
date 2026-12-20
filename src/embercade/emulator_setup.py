"""Plan optional emulator installs locally. A selection alone never accesses the network."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from embercade import emulator_download, wizard_sections as sections
from embercade.emulator_release import Release
from embercade.setup_flow import SetupDraft

NAMES = {"xenia": "Xenia Edge", "canary": "Xenia Canary", "shadps4": "shadPS4"}
READY = {"MANAGED", "OVERRIDE", "FOUND"}


def recommendations(report: dict, available: set[str]) -> set[str]:
    """Reuse the local host assessment, including the user's existing Xbox choice."""
    systems = report.get("active_systems", ())
    result = set()
    if "ps4" in systems:
        result.add("shadps4")
    if "xbox360" in systems:
        selected = report.get("xbox360_default", "xenia")
        if selected == "canary" or report.get("canary") not in READY:
            result.add(selected)
    return result & available


@dataclass(frozen=True)
class Selection:
    section: str
    local: Path | None = None

    @property
    def name(self):
        return NAMES[self.section]

    def preview(self, interrupted: Callable[[], bool]) -> Release | None:
        if self.local is not None:
            return None
        return emulator_download.query(sections.PROVIDERS[self.section], interrupted)


@dataclass(frozen=True)
class Confirmed:
    selection: Selection
    release: Release | None

    def prepare(self, folder: Path, progress, interrupted) -> Path:
        if self.selection.local is not None:
            return self.selection.local
        if self.release is None or self.release.key != sections.PROVIDERS[self.selection.section]:
            raise ValueError("Missing or unexpected release")
        return emulator_download.stage(self.release, folder, progress, interrupted)

    def install(self, config: Path, original: str | None, source: Path) -> None:
        section = self.selection.section
        if self.release is not None:
            sections.install_download(config, original, section, source, self.release)
        else:
            if source != self.selection.local or not sections.download_available(config, original, section):
                raise sections.SectionError("Settings changed while this page was open. Reopen it and try again.")
            sections.save_fields(config, original, section, {section: str(source)}, replace_managed=False)


def install(config: Path, original: str | None, prepared: list[tuple[Confirmed, Path]],
            *, first_run: bool) -> dict[str, Exception | None]:
    """Each confirmed program commits independently. Never repeat a successful import."""
    results = {}
    committed = False
    for item, source in prepared:
        section = item.selection.section
        try:
            if committed:
                # Only advance the snapshot after our own successful commit.
                original = SetupDraft.read(config).original
            item.install(config, original, source)
        except (ValueError, RuntimeError, OSError) as error:
            committed = False
            results[section] = error
        else:
            committed = True
            results[section] = None
    if first_run and "xenia" not in results and "canary" in results and results["canary"] is None:
        try:
            sections.seed_canary_default(config)
        except (ValueError, RuntimeError, OSError):
            results["canary"] = sections.SectionError(
                "Installed. Choose Canary in the Xbox 360 system options before playing.")
    return results
