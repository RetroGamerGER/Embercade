"""Line-oriented, one-shot bridge from the check engine to EmulationStation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
import subprocess
import sys
from typing import TextIO

from embercade.host_requirements import _system_has_content
from embercade.paths import EmbercadePaths
from embercade.runtime import ProjectRuntime
from embercade.system_check import Check, SystemCheck, worst_state


def _column(value: str) -> str:
    # File names can contain record separators and non-UTF8 bytes. They must
    # never create a second result, action or heading in the controller menu.
    value = "".join(c if c.isprintable() else " " for c in value)
    if len(value) > 1024:
        value = value[:510] + " … " + value[-510:]
    return value


def _subtitle(checks: Sequence[Check], state: str) -> str:
    if state == "good":
        provider = " · ".join(dict.fromkeys(
            c.detail for c in checks if c.label in ("Emulator", "Core") and c.detail
        ))
        if provider:
            return provider
    first = next(c for c in checks if c.state == state)
    return " · ".join(filter(None, (first.label, first.detail)))


def run_checks(
    *, paths: EmbercadePaths, config: Mapping, runtime: ProjectRuntime,
    catalog_root: Path, environment: Mapping[str, str], language: str,
    scope: str, systems: str | None, rom: Path | None, stream: TextIO,
    once_core: str | None = None,
) -> None:
    """Run once per request. A closed pipe or SIGTERM cancels this worker."""
    def send(*columns: str) -> None:
        print("\t".join(_column(field) for field in columns), file=stream, flush=True)

    if once_core is not None and rom is None:
        raise ValueError("A one-time core check requires a game")
    german = language == "de"
    check = SystemCheck(paths=paths, config=config, runtime=runtime, catalog_root=catalog_root,
                        environment=environment, locale=language)
    catalog = check.catalog
    if scope in ("history", "information") and rom is None:
        history = scope == "history"
        name = (("Letzte Startfehler" if german else "Recent launch errors") if history else
                ("Systeminformationen" if german else "System information"))
        send("plan", "1")
        send("progress", scope, name)
        if history:
            from embercade.launch_history import history_rows
            for sid, when, reason, advice in history_rows(paths, language):
                if sid in catalog:
                    send("check", "bad", catalog[sid].fullname, f"{when} · {reason}", advice, sid)
        else:
            for item in check.information():
                send("check", item.state, item.label, item.detail, item.advice, "")
        send("result", scope, name, "good", "", "1")
        send("done")
        return
    if scope not in {"mine", "all", "general"} and scope not in catalog:
        raise ValueError("Unknown system")
    if rom is not None and (scope not in catalog or not rom.is_absolute()):
        raise ValueError("A selected game requires a single system and absolute path")
    # An explicit empty list is a valid, empty ES library. A terminal caller
    # without --systems can use the installer's read-only content detection.
    if systems is not None:
        active = catalog.keys() & set(systems.split(","))
    else:
        active = {sid for sid, spec in catalog.items()
                  if scope in ("mine", "all", sid) and _system_has_content(paths.rom_root, spec)}
    if scope in ("mine", "all"):
        ids = ["general", *(sid for sid in catalog if scope == "all" or sid in active)]
    else:
        ids = [scope]
    send("plan", str(len(ids)))
    pending = [sid for sid in ids if sid != "general"]
    for sid in ids:
        name = (("Allgemeine Installation" if german else "General installation")
                if sid == "general" else catalog[sid].fullname)
        send("progress", sid, name)
        try:
            if sid == "general":
                findings = check.general()
            else:
                if sid == pending[0] and rom is None:
                    check.prefetch(pending)
                findings = check.system(sid, rom=rom, once_core=once_core)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            # Keep completed systems visible even when a device disappears.
            # Raw exception text may contain paths or terminal output.
            print(f"System check {sid}: {type(error).__name__}", file=sys.stderr)
            findings = ()
        if not findings:
            findings = (Check(
                "unknown", "Prüfung" if german else "Check",
                "Prüfung unvollständig" if german else "Check incomplete",
                "Bitte erneut prüfen." if german else "Please check again.", "",
            ),)
        state = worst_state(findings)
        for finding in sorted(findings, key=lambda item: ("bad", "unknown", "info", "good").index(item.state)):
            send("check", finding.state, finding.label, finding.detail, finding.advice, finding.action)
        present = sid == "general" or sid in active or rom is not None
        if sid == "general" and state == "good":
            subtitle = ("Ordner, Schreibrechte und Laufzeitumgebung" if german
                        else "Folders, write access and runtime")
        else:
            subtitle = _subtitle(findings, state)
        send("result", sid, name, state, subtitle, "1" if present else "0")
    send("done")
