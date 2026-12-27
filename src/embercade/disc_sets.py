"""Supply an already grouped disc set to RetroArch for one launch only."""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
from dataclasses import replace
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

# Catalog IDs. Do not infer playlist support from the console alone.
_FORMATS = {
    "psx": {"mednafen_psx": {"chd", "cue", "ccd", "toc", "iso"},
            "swanstation": {"chd", "cue", "ccd", "iso"}},
    "saturn": {"beetle-saturn": {"chd", "cue", "ccd"}, "yabause": {"chd", "cue", "ccd", "iso"}},
    "dreamcast": {"flycast": {"chd", "gdi", "cdi", "cue"}},
    "megacd": {key: {"chd", "cue", "iso"} for key in
               ("genesisplusgx", "genesisplusgx-expanded", "genesisplusgx-wide", "picodrive")},
}
_ENV = "EMBERCADE_DISC_PLAYLIST"
_FOLDER = re.compile(r"(.+?)\(disc (\d{1,2}) of (\d{1,2})\)(?:\[!\])?", re.I)


def _folder_set(rom: Path) -> list[Path]:
    # Dreamcast track dumps often use one numbered directory per GDI.
    # Require the exact directory template, a declared total and a unique GDI.
    match = _FOLDER.fullmatch(rom.parent.name)
    if not match or int(match[2]) != 1 or not 2 <= int(match[3]) <= 16:
        return []
    parts = []
    for i in range(1, int(match[3]) + 1):
        name = match.string[:match.start(2)] + str(i).zfill(len(match[2])) + match.string[match.end(2):]
        folder = rom.parent.parent / name
        if folder.is_symlink() or not folder.is_dir():
            return []
        files = [p for p in folder.iterdir() if p.suffix.lower() == ".gdi"]
        if len(files) != 1:
            return []
        parts.extend(files)
    return parts


def _members(rom: Path, token: str) -> list[Path]:
    if len(token) > 16384:
        return []
    if token == "folders" and rom.suffix.lower() == ".gdi":
        parts = _folder_set(rom)
    else:
        parts = []
        for field in token.split(","):
            if not re.fullmatch("[0-9a-f]{2,510}", field):
                return []
            name = bytes.fromhex(field).decode("utf-8")
            if name != Path(name).name or name in (".", "..") or "\\" in name:
                return []
            parts.append(rom.parent / name)
    if not 2 <= len(parts) <= 32 or parts[0] != rom or len(set(parts)) != len(parts):
        return []
    for part in parts:
        if (part.suffix.lower() != rom.suffix.lower() or not part.is_absolute()
                or any(ord(c) < 32 or c in "#|" for c in str(part)) or part.name != part.name.strip()
                or len(os.fsencode(part)) >= 1024 or part.is_symlink()
                or not part.is_file() or not os.access(part, os.R_OK)):
            return []
    return parts


@contextmanager
def with_disc_set(plan, runtime: Path, token: str | None):
    """Only substitute RetroArch's final argument. Preserve per-game settings and save stem."""
    if not token:
        yield plan
        return
    env = dict(plan.environment)
    env.pop(_ENV, None)
    rom = plan.rom
    with ExitStack() as stack:
        formats = _FORMATS.get(plan.system, {}).get(plan.core_name, ())
        if plan.emulator == "libretro" and rom.suffix[1:].lower() in formats:
            try:
                parts = _members(rom, token)
                if parts:
                    runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
                    directory = stack.enter_context(TemporaryDirectory(prefix="discs-", dir=runtime))
                    playlist = Path(directory) / rom.with_suffix(".m3u").name
                    # Genesis Plus GX prepends the playlist directory even to
                    # absolute paths. Link the directory (not each CUE file),
                    # keeping relative BIN tracks accessible in the same folder.
                    if plan.system == "megacd":
                        (Path(directory) / "media").symlink_to(rom.parent, target_is_directory=True)
                        parts = [Path("media") / p.name for p in parts]
                    playlist.write_text("".join(f"{part}\n" for part in parts), encoding="utf-8")
                    env[_ENV] = str(playlist)
            except (OSError, ValueError):
                # If media disappeared or we cannot prepare a private list, leave
                # the original, individually playable first disc untouched.
                pass
        yield replace(plan, environment=env)
