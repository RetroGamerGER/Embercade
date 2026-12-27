"""Exact cartridge saves for one game. No matching by scraped title or prefix."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import zipfile

from embercade import backups
from embercade.paths import EmbercadePaths
from embercade.update_starter import _safe

# Only systems with a per-ROM RetroArch save directory and no shared cards.
# The same list gates the game menu. Disc systems and standalone profiles use
# the existing, explicit file picker in the general backup settings.
_CARTRIDGES = {
    "atari2600": ".a26 .bin", "atari7800": ".a78 .bin", "fds": ".fds",
    "gamegear": ".bin .gg", "gb": ".gb", "gba": ".gba .rar .tar", "gbc": ".gbc",
    "lynx": ".bll .lnx .lyx .o", "mastersystem": ".bin .sms",
    "megadrive": ".bin .gen .md .sg .smd", "n64": ".n64 .v64 .z64",
    "nds": ".bin .nds", "nes": ".nes .unf .unif", "ngp": ".ngp", "ngpc": ".ngc",
    "pcengine": ".bin .pce", "pico": ".bin .md", "pokemini": ".min",
    "satellaview": ".bs .sfc .smc .squashfs", "sega32x": ".32x .bin .chd .md .smd",
    "sg1000": ".bin .sg", "sgb": ".gb .gbc", "snes": ".bsx .dx2 .fig .gd3 .gd7 .sfc .smc .swc",
    "virtualboy": ".vb", "wswan": ".ws", "wswanc": ".wsc",
}
SYSTEMS = {key: frozenset(values.split() + [".zip", ".7z"]) for key, values in _CARTRIDGES.items()}
_ROOT = Path("/userdata/roms")
# Match the asset directories skipped by EmulationStation's SystemData.
_ASSETS = {"artwork", "media", "medias", "images", "manuals", "videos", "assets", "html_arrm",
           "bezels", "fonts", "logs", "screenshots"}


@dataclass(frozen=True)
class Game:
    system: str
    rom: str

    def __post_init__(self):
        # The frontend may request only a game within its read-only mount.
        # Neither the backup location nor a writable path crosses this boundary.
        if (self.system not in SYSTEMS or not isinstance(self.rom, str)
                or len(self.rom.encode()) > 4096 or not self.rom.isprintable() or "\\" in self.rom):
            raise ValueError("Invalid game")
        relative = Path(self.rom).relative_to(_ROOT / self.system)
        if (self.rom != str(_ROOT / self.system / relative) or not relative.parts
                or any(part.startswith(".") for part in relative.parts)
                or relative.suffix.lower() not in SYSTEMS[self.system]):
            raise ValueError("Invalid game")

    @property
    def stem(self):
        return Path(self.rom).stem

    @property
    def key(self):
        return self.system + "/" + self.stem

    @property
    def names(self):
        suffixes = [".srm", ".sav", ".rtc"]
        if self.system == "n64":
            suffixes.extend((".eep", ".fla", ".sra"))
        if self.system == "nds":
            suffixes.append(".dsv")
        return frozenset(self.key + suffix for suffix in suffixes)


def requested(section, system, rom) -> Game | None:
    if system is None and rom is None:
        return None
    if section != "backups":
        raise ValueError("A selected game is valid only for backups")
    return Game(system, rom)


def _unique(paths, game):
    """Check only the requested system, never at library/menu startup."""
    directory = paths.rom_root / game.system
    selected = paths.rom_root / Path(game.rom).relative_to(_ROOT)
    _safe(selected)
    if not selected.is_file():
        raise backups.BackupError("Game unavailable")

    def fail(error):
        raise error

    stem = game.stem.casefold()
    extensions = SYSTEMS[game.system]
    found = False
    for folder, dirs, files in os.walk(directory, onerror=fail):
        dirs[:] = [d for d in dirs if not d.lower().startswith((".", "downloaded_")) and d.lower() not in _ASSETS]
        if any((Path(folder) / d).is_symlink() for d in dirs):
            raise backups.BackupError("Cannot check linked game folders")
        for name in files:
            base, ext = os.path.splitext(name)
            if base.casefold() == stem and ext.lower() in extensions:
                if Path(folder) / name != selected:
                    raise backups.BackupError("Several games share this save name")
                found = True
    if not found:
        raise backups.BackupError("Game unavailable")


def _current(paths, game):
    current = {}
    for name in game.names:
        path = paths.saves / name
        try:
            with backups._regular(path) as stream:
                current[path] = os.fstat(stream.fileno())
        except FileNotFoundError:
            continue
    return current


def has_game_saves(paths: EmbercadePaths, system: str, rom: str | Path) -> bool | None:
    """Read-only game check. None means unsupported, unsafe or ambiguous."""
    try:
        path = Path(rom)
        if path.is_relative_to(paths.rom_root):
            path = _ROOT / path.relative_to(paths.rom_root)
        game = Game(system, str(path))
        if not _current(paths, game):
            return False
        _unique(paths, game)
        return True
    except backups.FAILURES:
        return None


@dataclass(frozen=True)
class Copy:
    item: backups.Snapshot
    names: frozenset[str]


@dataclass(frozen=True)
class Overview:
    modified: float | None
    size: int
    copies: tuple[Copy, ...]
    incomplete: bool


def overview(paths: EmbercadePaths, game: Game) -> Overview:
    """Read only central directories. Restore revalidates the full archive and its payload."""
    _unique(paths, game)
    current = _current(paths, game)
    copies = []
    incomplete = False
    wanted = {"saves/" + name for name in game.names}
    try:
        items = backups.snapshots(paths)
    except backups.FAILURES:
        items = ()
        incomplete = True
    for item in items:
        if item.scope not in ("all", "saves"):
            continue
        try:
            with backups._regular(item.file) as stream, zipfile.ZipFile(stream) as archive:
                matches = wanted.intersection(archive.namelist())
                if matches:
                    copies.append(Copy(item, frozenset(m.removeprefix("saves/") for m in matches)))
        except backups.FAILURES:
            incomplete = True
    return Overview(max((s.st_mtime for s in current.values()), default=None),
                    sum(s.st_size for s in current.values()), tuple(copies), incomplete)


def create(paths: EmbercadePaths, game: Game):
    with backups._exclusive(paths):
        _unique(paths, game)
        current = _current(paths, game)
        return backups._archive(paths, "saves", "game", backups.preferences(paths),
                                selected=current, game_key=game.key)


def restore(paths: EmbercadePaths, game: Game, copy: Copy):
    if copy.item.scope not in ("saves", "all") or not copy.names or not copy.names <= game.names:
        raise backups.BackupError("Invalid game save selection")
    _unique(paths, game)
    return backups.restore(paths, copy.item, saves=copy.names, game_key=game.key)
