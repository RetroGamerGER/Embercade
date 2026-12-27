"""Conservative, offline selection for MAME arcade ZIPs.

A core's name or a separate, possibly stale DAT does not establish support.
Look for the driver's short name and a cluster of matching ROM signatures in
the installed binary, without loading it. This is a compatibility hint, not
an audit of the actual ROM bytes or of parent sets, BIOS files and CHDs.
"""
from __future__ import annotations

import mmap
from pathlib import Path
import re
import struct
import zipfile

from embercade import core_release
from embercade.cores import CoreResolutionError, LibretroCoreResolver


# Logical Batocera names. The same routes are exposed by the frontend.
MAME_CORES = ("mame078plus", "fbneo", "mame", "mame2016", "mame2010", "mame2003", "imame4all")
_MAX_FILES = 4096
_MAX_DIRECTORY = 2 * 1024 * 1024
_MAX_SIGNATURES = 128
_SIGNATURE_RANGE = 1024 * 1024


def _signatures(rom: Path, *, minimum: int = 2) -> set[tuple[int, int]]:
    """Read only the central directory of an ordinary, bounded, single-disk ZIP."""
    with rom.open("rb") as stream:
        # ZipFile otherwise accepts arbitrary directory sizes and ZIP64. Leave
        # nonstandard archives and large sets to the configured default.
        size = stream.seek(0, 2)
        # Include the 20 bytes preceding the end record, even on a ZIP
        # with a maximum-length comment. A ZIP64 locator overrides its limits.
        window = 20 + 22 + 65535
        stream.seek(max(0, size - window))
        tail = stream.read(window)
        offset = tail.rfind(b"PK\x05\x06")
        if (offset < 20 or offset + 22 > len(tail)
                or tail[offset - 20:offset - 16] == b"PK\x06\x07"):
            return set()
        _, disk, start, count, total, length, position, comment = struct.unpack_from("<4s4H2LH", tail, offset)
        if (disk or start or count != total or total > _MAX_FILES or length > _MAX_DIRECTORY
                or comment != len(tail) - offset - 22 or length + position != size - 22 - comment):
            return set()
        with zipfile.ZipFile(stream) as archive:
            if len(archive.infolist()) != total:
                return set()
            records = set()
            for item in archive.infolist():
                # Merged sets often contain extra clones in subdirectories.
                if "/" in item.filename or item.file_size == 0:
                    continue
                if item.flag_bits & 1 or not item.CRC or item.file_size > 0xffffffff:
                    return set()
                records.add((item.file_size, item.CRC))
            return records if minimum <= len(records) <= _MAX_SIGNATURES else set()


def _matches(data: mmap.mmap, name: bytes, signatures: set[tuple[int, int]], core: str) -> bool:
    driver = data.find(b"\0" + name + b"\0")
    if driver < 0:
        return False
    if core in ("fbneo", "imame4all"):
        # BurnRomInfo has adjacent little-endian length and CRC fields. Its
        # data table can be far from the driver strings in the ELF.
        markers = [struct.pack("<II", size, crc) for size, crc in sorted(signatures)]
        anchor = data.find(markers[0])
        if anchor < 0:
            return False
    else:
        # Old MAME uses c:12345678#s:..., newer releases R12345678S...
        anchor = driver
        prefix = b"c:" if core in ("mame078plus", "mame2003", "mame2010") else b"R"
        markers = [prefix + f"{crc:08x}".encode() for _, crc in signatures]
    start, stop = max(0, anchor - _SIGNATURE_RANGE), anchor + _SIGNATURE_RANGE
    return all(data.find(marker, start, stop) >= 0 for marker in markers)


def select_core(rom: Path, default: str, resolver: LibretroCoreResolver) -> str:
    """Prefer a matching default. On uncertainty keep normal launch diagnostics."""
    return matching_core(rom, default, resolver) or default


def matching_core(rom: Path, default: str, resolver: LibretroCoreResolver) -> str | None:
    """Distinguish a positive match, including the default, from a fallback."""
    if (rom.suffix.lower() != ".zip" or default not in MAME_CORES
            or not re.fullmatch(r"[a-z0-9_]{2,48}", rom.stem.lower())):
        return None
    try:
        signatures = _signatures(rom)
    except (OSError, ValueError, zipfile.BadZipFile, struct.error, NotImplementedError):
        return None
    if not signatures:
        return None
    name = rom.stem.lower().encode("ascii")
    for candidate in dict.fromkeys((default, *MAME_CORES)):
        try:
            resolved = resolver.resolve(candidate)
            if not resolved.probably_loadable:
                continue
            with resolved.path.open("rb") as stream:
                with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
                    if not _matches(data, name, signatures, candidate):
                        continue
                core_release.inspect(stream)
            return candidate
        except (CoreResolutionError, core_release.CoreUpdateError, OSError, ValueError, OverflowError):
            continue
    return None
