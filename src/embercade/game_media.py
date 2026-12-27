"""Bounded read-only checks requested from an individual game's menu."""
from __future__ import annotations

import os
from pathlib import Path
import re
from xml.parsers import expat
import zipfile

from embercade.system_probes import Check

_MAX_BYTES = 256 * 1024
_CUE = re.compile(r'^FILE\s+(?:"([^"]+)"|(.+?))\s+\S+\s*$', re.I)
_MARKER = re.compile(r"(?<=[ ._-])(\(?|\[)(?:disc|disk|cd)[ _-]*(\d{1,2}|[a-h]|[ivx]{1,5})"
                     r"(?:[ _-]+of[ _-]+(\d{1,2}))?([)\]]?)(?=$|\s+[\[(])", re.I)
_ROMAN = "I II III IV V VI VII VIII IX X XI XII XIII XIV XV XVI XVII XVIII XIX XX".split()


def _references(path: Path) -> list[str]:
    with path.open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES or b"\0" in raw:
        raise ValueError
    refs = []
    cue = path.suffix.lower() == ".cue"
    for line in raw.decode("utf-8-sig").splitlines():
        line = line.strip()
        if cue:
            if not re.match(r"^FILE\b", line, re.I):
                continue
            match = _CUE.fullmatch(line)
            if not match:
                raise ValueError
            line = match[1] or match[2]
        elif not line or line.startswith("#"):
            continue
        if not line or "://" in line or len(refs) >= 128 or re.match("^[a-zA-Z]:", line):
            raise ValueError
        refs.append(line.replace("\\", "/"))
    if not refs:
        raise ValueError
    return refs


def _check_links(rom, library, tr):
    label = tr("CUE tracks", "CUE-Spuren") if rom.suffix.lower() == ".cue" else tr("Playlist", "CD-Liste")
    try:
        # Keep absolute and relative references inside this collection. A playlist
        # can refer to a CUE, but never recursively open another playlist.
        root = library.resolve()
        if not rom.resolve().is_relative_to(root):
            root = rom.resolve().parent
        files = [rom]
        count = 0
        for descriptor in files:
            for name in _references(descriptor):
                target = (descriptor.parent / name).resolve()
                if not target.is_relative_to(root) or count >= 256:
                    raise ValueError
                if not target.is_file() or not os.access(target, os.R_OK):
                    return Check("bad", label, tr("File missing or unreadable", "Datei fehlt oder ist nicht lesbar"),
                                 tr(f"Check the entry for {target.name}.", f"Prüfe den Eintrag für {target.name}."))
                count += 1
                if descriptor == rom and rom.suffix.lower() != ".cue" and target.suffix.lower() == ".cue":
                    files.append(target)
        return Check("good", label, tr(f"{count} referenced files found", f"{count} verknüpfte Dateien gefunden"))
    except (OSError, ValueError, RuntimeError):
        return Check("unknown", label, tr("Could not check every entry", "Nicht alle Einträge prüfbar"),
                     tr("Check local filenames and text encoding.", "Prüfe lokale Dateinamen und Textkodierung."))


def _number(stem: str):
    marker = _MARKER.search(stem)
    if marker is None or marker[1] + marker[4] not in ("()", "[]", ""):
        return None
    token = marker[2].upper()
    if not marker[1] and (marker.end() != len(stem) or not token.isdecimal()):
        return None
    if token.isdecimal():
        series, index = "1", int(token)
    elif token in _ROMAN:
        series, index = "I", _ROMAN.index(token) + 1
    elif len(token) == 1 and "A" <= token <= "H":
        series, index = "A", ord(token) - 64
    else:
        return None
    # Caption differences after the number may denote bonus CDs. Do not
    # infer completeness across releases when two files claim the same slot.
    return (stem[:marker.start()], series), index, int(marker[3] or 0)


def _missing_disc(rom: Path, tr):
    prefix = _number(rom.stem)
    if not prefix or not prefix[1]:
        return None
    numbers = set()
    total = prefix[2]
    for i, sibling in enumerate(rom.parent.iterdir()):
        if i >= 20000:
            return None
        if sibling.suffix.lower() != rom.suffix.lower() or not sibling.name.startswith(prefix[0][0]):
            continue
        part = _number(sibling.stem)
        if not part or part[0] != prefix[0] or not part[1] or not sibling.is_file():
            continue
        if part[1] in numbers or part[2] != total:
            return None
        numbers.add(part[1])
    end = total or max(numbers, default=0)
    missing = next((i for i in range(1, end + 1) if i not in numbers), None)
    if missing is None:
        return None
    number = str(missing)
    if prefix[0][1] == "I" and missing <= len(_ROMAN):
        number = _ROMAN[missing - 1]
    elif prefix[0][1] == "A" and missing <= 8:
        number = chr(missing + 64)
    detail = tr(f"Disc {number} of {total} missing", f"CD {number} von {total} fehlt") if total else tr(
        f"Disc {number} missing", f"CD {number} fehlt")
    return Check("info", tr("Disc set", "CD-Satz"), detail,
                 tr("Check this edition in the same folder.", "Prüfe diese Fassung im selben Ordner."))


def game_files(paths, system, rom, tr):
    from embercade.game_saves import has_game_saves

    if rom.suffix.lower() in (".m3u", ".m3u8", ".cue"):
        yield _check_links(rom, paths.rom_root, tr)
    if rom.suffix.lower() in (".chd", ".cue", ".ccd", ".gdi", ".iso", ".cdi", ".rvz", ".gcm",
                             ".gcz", ".cso", ".zso", ".mds", ".img", ".toc", ".mdf", ".nrg", ".pbp"):
        try:
            if gap := _missing_disc(rom, tr):
                yield gap
        except OSError:
            yield Check("unknown", tr("Disc set", "CD-Satz"), tr("Check folder access", "Ordnerzugriff prüfen"))
    if has_game_saves(paths, system, rom):
        yield Check("good", tr("Saved games", "Spielstände"), tr("Save found", "Spielstand vorhanden"))


# User-supplied catalogs only. Never infer parentage from a short-name prefix.
_CATALOGS = {
    "mame078plus": "mame2003-plus/mame2003-plus.xml", "mame2003": "mame2003/mame2003.xml",
    "mame2010": "mame2010/mame2010.xml", "mame": "mame/mame.xml",
    "fbneo": "fbneo/FinalBurn Neo (ClrMame Pro XML, Arcade only).dat",
}


def _parent_record(catalog, game):
    """Stop parsing at the selected driver. Ignore DTDs and reject custom entities."""
    class Found(Exception):
        pass

    parser = expat.ParserCreate()
    parent = None
    merged, required = set(), set()

    def start(tag, attrs):
        nonlocal parent
        if tag in ("game", "machine") and attrs.get("name") == game:
            parent = attrs.get("romof", "")
            if parent != attrs.get("cloneof") or not re.fullmatch("[a-z0-9_]{2,48}", parent):
                raise ValueError
        elif (parent and tag == "rom" and attrs.get("status") != "nodump"
              and attrs.get("optional") != "yes" and attrs.get("crc") and attrs.get("size")):
            key = int(attrs["size"]), int(attrs["crc"], 16)
            required.add(key)
            if attrs.get("merge"):
                merged.add(key)
            if len(required) > 1024:
                raise ValueError

    def stop(tag):
        if parent and tag in ("game", "machine"):
            raise Found

    def reject(*args):
        raise ValueError

    parser.StartElementHandler = start
    parser.EndElementHandler = stop
    parser.EntityDeclHandler = reject
    parser.ExternalEntityRefHandler = reject
    with catalog.open("rb") as stream:
        try:
            for _ in range(512):
                data = stream.read(256 * 1024)
                parser.Parse(data, not data)
                if not data:
                    break
        except Found:
            return parent, merged or required
    return None, set()


def parent_check(paths, rom, core, tr):
    from embercade.mame import _signatures

    if (core not in _CATALOGS or rom.suffix.lower() != ".zip"
            or not re.fullmatch("[a-z0-9_]{2,48}", rom.stem.lower())):
        return None
    try:
        catalog = paths.bios_root / _CATALOGS[core]
        if (not catalog.is_file() or not catalog.resolve().is_relative_to(paths.bios_root.resolve())
                or catalog.stat().st_size > 128 * 1024**2):
            return None
        parent, required = _parent_record(catalog, rom.stem.lower())
        if not parent or not required or any((rom.parent / (parent + suffix)).is_file()
                                          for suffix in (".zip", ".ZIP", ".7z", ".7Z")):
            return None
        signatures = _signatures(rom, minimum=1)
        if signatures and required - signatures:
            return Check("info", tr("Arcade parent", "Arcade-Basisspiel"),
                         tr(f"{parent}.zip may be required", f"{parent}.zip wird möglicherweise benötigt"),
                         tr("The local catalog lists additional ROMs. Check the parent set.",
                            "Der lokale Katalog nennt weitere ROMs. Prüfe das Basisspiel."))
    except (OSError, ValueError, RuntimeError, expat.ExpatError, zipfile.BadZipFile, NotImplementedError):
        pass
    return None
