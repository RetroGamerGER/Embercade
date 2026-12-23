"""Look for a library and optional sources *inside* the chosen directory."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import os
from pathlib import Path

from embercade import core_updates
from embercade.core_release import check
from embercade.ppsspp import PpssppAssetsError, validate_ppsspp_assets
from embercade.setup_flow import validate_collection_path
from embercade.xemu import _BIOS_SOURCE_NAMES


@dataclass(frozen=True)
class Collection:
    root: Path
    libraries: tuple[Path, ...]
    bios: Path | None
    cores: tuple[Path, ...]
    apps: tuple[Path, ...]
    psp: Path | None
    xbox: Path | None
    pup: Path | None
    limited: bool


def _unique(items):
    return next(iter(items)) if len(items) == 1 else None


_IGNORE = {"videos", "manuals", "magazines", "images", "media", "screenshots", "downloaded_media", "saves"}
_BIOS_NAMES = {"bios", "firmware", "bios files"}
_GAME_NAMES = {"roms", "games", "spiele"}
_SUPPORT = ("emulat", "appimage", "core", "libretro", "retroarch", "asset", "firmware", "bios",
            "ppsspp", "xemu", "tool", "system file", "systemdatei")
_MAX_FOLDERS = 192
_MAX_ENTRIES = 24000
_SYSTEM_SAMPLE = 64


def _support(name):
    return name in {"xbox", "psp", "ps3"} or any(part in name for part in _SUPPORT)


def _contents(folder, limit, cancel):
    """Read immediate names only. Skip links, devices and hidden entries."""
    children, files = set(), set()
    count = 0
    with os.scandir(folder) as entries:
        for entry in entries:
            check(cancel)
            if count >= limit:
                return children, files, count, True
            count += 1
            name = entry.name
            if name.startswith(".") or not name.isprintable():
                continue
            if entry.is_dir(follow_symlinks=False):
                lower = name.casefold()
                if lower not in _IGNORE and not any(part in lower for part in ("backup", "back-up", "sicherung")):
                    children.add(name)
            elif entry.is_file(follow_symlinks=False):
                files.add(name)
    return children, files, count, False


def search(root: Path, cancel=None) -> Collection:
    """Find likely libraries and support files without walking a game's contents."""
    check(cancel)
    root = validate_collection_path(str(root), "Collection").resolve(strict=True)
    systems = {}
    for node in core_updates._catalog():
        key = Path(node.findtext("path") or node.findtext("name") or "").name
        extensions = (node.findtext("extension") or "").casefold().split()
        systems.setdefault(key, set()).update("." + ext.lstrip(".") for ext in extensions)
    priority, other = deque([(root, 0, False)]), deque()
    system_folders = []
    libraries, empty, hints = set(), set(), set()
    bios, cores, apps, psp, xbox, pup = (set() for _ in range(6))
    limited = False
    remaining = _MAX_ENTRIES

    def sources(folder, files):
        if any(name.endswith("_libretro.so") for name in files):
            cores.add(folder)
        if any(name.casefold().endswith(".appimage") for name in files):
            apps.add(folder)
        firmware = {folder / name for name in files if name.casefold() == "ps3updat.pup"}
        pup.update(firmware)
        if all(_BIOS_SOURCE_NAMES[key] in files for key in ("flashrom", "bootrom", "hdd")):
            if not (folder / _BIOS_SOURCE_NAMES["eeprom"]).is_symlink():
                xbox.add(folder)
        if "ppge_atlas.zim" in files:
            try:
                if not any((folder / name).is_symlink() for name in ("lang", "flash0", "ppge_atlas.zim")):
                    psp.add(validate_ppsspp_assets(folder))
            except (OSError, PpssppAssetsError):
                pass
        return bool(firmware or folder in cores or folder in apps or folder in psp or folder in xbox)

    for _ in range(_MAX_FOLDERS):
        check(cancel)
        if not (priority or other) or not remaining:
            break
        folder, depth, in_bios = (priority or other).popleft()
        try:
            if folder.resolve(strict=True) != folder:
                continue
            direct_system = folder == root and folder.name in systems
            cap = _SYSTEM_SAMPLE if direct_system else 4096
            children, files, count, truncated = _contents(folder, min(cap, remaining), cancel)
        except OSError:
            if folder == root:
                raise
            limited = True
            continue
        remaining -= count
        limited |= truncated
        name = folder.name.casefold()
        if name in _BIOS_NAMES:
            bios.add(folder)
            in_bios = True
        if name in _GAME_NAMES and not in_bios:
            empty.add(folder)
        sources(folder, files)
        if direct_system:
            continue
        if "ppge_atlas.zim" in files:
            children.difference_update({"lang", "flash0"})
        # Older collections can have hundreds of consoles outside Embercade's
        # catalog. Do not spend the search budget walking their game folders.
        has_systems = not in_bios and any(child in systems for child in children)
        library = has_systems and (name in _GAME_NAMES or len(children) > 32)
        below_bios = in_bios and name not in _BIOS_NAMES
        for name in sorted(children):
            child = folder / name
            lower = name.casefold()
            if name in systems and not in_bios:
                if len(system_folders) < _MAX_FOLDERS:
                    system_folders.append(child)
                else:
                    limited = True
            elif (library or below_bios) and not _support(lower):
                continue
            else:
                # Large BIOS trees must not crowd out sibling support folders.
                queue = priority if lower in _GAME_NAMES or _support(lower) else other
                if depth < 4 and len(queue) < _MAX_FOLDERS:
                    queue.append((child, depth + 1, in_bios))
                else:
                    limited = True

    # A folder named after a console can instead hold a core, an AppImage
    # or firmware. Sample just the first few entries and never open subfolders.
    for folder in system_folders:
        check(cancel)
        try:
            if folder.resolve(strict=True) != folder:
                continue
            children, files, _, truncated = _contents(folder, _SYSTEM_SAMPLE, cancel)
        except OSError:
            limited = True
            continue
        helper = sources(folder, files)
        games = any(Path(name).suffix.casefold() in systems[folder.name] for name in files)
        if games or "PS3_GAME" in children or any(name.casefold().endswith((".ps3", ".ps4")) for name in children):
            libraries.add(folder.parent)
        elif not helper and (children or truncated):
            libraries.add(folder.parent)
        elif not helper or (children and folder not in psp):
            hints.add(folder.parent)
    check(cancel)
    # A folder named 'bios' is preferable to a separate console's firmware folder.
    def score(path):
        return (path.name.casefold() != "bios", len(path.parts))
    if bios:
        closest = min(map(score, bios))
        bios = {p for p in bios if score(p) == closest}
    selected_bios = _unique(bios)

    def associated(items):
        # Prefer the set kept with this collection's BIOS over loose copies.
        # Two candidates at the same priority still require a manual choice.
        if selected_bios:
            items = {path for path in items if path.is_relative_to(selected_bios)} or items
        return _unique(items)

    return Collection(root, tuple(sorted(libraries or hints or empty or {root})), selected_bios,
                      tuple(sorted(cores)), tuple(sorted(apps)), associated(psp), associated(xbox),
                      associated(pup), limited or bool(priority or other))
