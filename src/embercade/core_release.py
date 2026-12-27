"""Bounded, opt-in downloads of Linux x86-64 Libretro Nightlies.

The Buildbot index has CRC32, not signed hashes. TLS authenticates the
source. CRC detects a changed build during transfer. SHA-256 binds the
staged bytes to the subsequent install and rollback.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import hashlib
import http.client
import io
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import time
import zipfile
import zlib

from embercade import emulator_install, imports
from embercade.cores import CORE_SUFFIX
from embercade.elf_runtime import direct_elf_sonames
from embercade.version import __version__


_HOST = "buildbot.libretro.com"
_BASE = "/nightly/linux/x86_64/latest/"
_INDEX = ".index-extended"
CORE_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_+-]{0,80}")
MAX_SIZE = 640 * 1024**2
MAX_ZIP = 256 * 1024**2
_CHUNK = 256 * 1024
SPACE_RESERVE = 8 * 1024**2
_LIBRETRO_EXPORTS = {
    "retro_init", "retro_deinit", "retro_api_version", "retro_reset", "retro_run",
    "retro_set_environment", "retro_set_video_refresh", "retro_set_audio_sample",
    "retro_set_audio_sample_batch", "retro_set_input_poll", "retro_set_input_state",
    "retro_set_controller_port_device", "retro_get_system_info", "retro_get_system_av_info",
    "retro_load_game", "retro_load_game_special", "retro_unload_game", "retro_get_region",
    "retro_serialize_size", "retro_serialize", "retro_unserialize", "retro_cheat_reset",
    "retro_cheat_set", "retro_get_memory_data", "retro_get_memory_size",
}


class CoreUpdateError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Build:
    date: str
    crc: str


def check(cancel):
    if cancel and cancel():
        raise CoreUpdateError("cancelled")


def available(fd):
    space = os.fstatvfs(fd)
    return space.f_bavail * space.f_frsize


def require_space(stream, size):
    """Measure the actual output volume. In-memory index reads use no disk."""
    try:
        fd = stream.fileno()
    except io.UnsupportedOperation:
        return
    if available(fd) < size + SPACE_RESERVE:
        raise CoreUpdateError("space")


def _transfer(name, stream, limit, cancel, progress=None):
    """Use one TLS origin. No redirects, server-supplied paths or resumptions."""
    check(cancel)
    connection = http.client.HTTPSConnection(_HOST, timeout=12)
    deadline = time.monotonic() + (30 if name == _INDEX else 900)
    try:
        try:
            connection.request("GET", _BASE + name, headers={"User-Agent": f"Embercade/{__version__}"})
            response = connection.getresponse()
        except (OSError, http.client.HTTPException) as error:
            raise CoreUpdateError("network") from error
        if response.status != 200:
            raise CoreUpdateError("network")
        length = response.getheader("Content-Length")
        if length is not None and (not re.fullmatch(r"[0-9]{1,10}", length) or not 0 < int(length) <= limit):
            raise CoreUpdateError("invalid")
        total = int(length) if length else 0
        count = 0
        checkpoint = 0
        while True:
            check(cancel)
            if count >= checkpoint and name != _INDEX:
                # The index has no sizes. Check the actual ZIP length as soon
                # as the server supplies it and again during large transfers.
                require_space(stream, total - count if total else _CHUNK)
                checkpoint = count + (8 * 1024**2 if total else _CHUNK)
            if time.monotonic() > deadline:
                raise CoreUpdateError("network")
            try:
                block = response.read1(min(_CHUNK, limit - count + 1))
            except (OSError, http.client.HTTPException) as error:
                raise CoreUpdateError("network") from error
            if not block:
                break
            count += len(block)
            if count > limit:
                raise CoreUpdateError("invalid")
            stream.write(block)
            if progress and total:
                progress(5 + count * 55 // total)
        if not count or (total and count != total):
            raise CoreUpdateError("network")
    finally:
        connection.close()


def index(cancel=None) -> dict[str, Build]:
    stream = io.BytesIO()
    _transfer(_INDEX, stream, 1024**2, cancel)
    result = {}
    try:
        for line in stream.getvalue().decode("ascii").splitlines():
            # The live index can contain an extra '.zip' line.
            if not line.strip() or line.strip() == ".zip":
                continue
            stamp, crc, filename = line.split()
            suffix = CORE_SUFFIX + ".zip"
            key = filename.removesuffix(suffix)
            if (not filename.endswith(suffix) or not CORE_ID.fullmatch(key)
                    or not re.fullmatch(r"[0-9a-fA-F]{8}", crc)
                    or date.fromisoformat(stamp).isoformat() != stamp or key in result):
                raise CoreUpdateError("invalid")
            result[key] = Build(stamp, crc.lower())
    except ValueError as error:
        raise CoreUpdateError("invalid") from error
    if not result:
        raise CoreUpdateError("invalid")
    return result


def _extract(stream, key, build, target, cancel=None, progress=None) -> str:
    """Bound ZIP metadata before parsing. Never extract a filesystem path."""
    size = stream.seek(0, os.SEEK_END)
    end = struct.Struct("<4s4H2LH")
    if not end.size + 20 <= size <= MAX_ZIP:
        raise CoreUpdateError("invalid")
    # Reject a ZIP64 locator that could replace the bounded size and offset.
    stream.seek(-end.size - 20, os.SEEK_END)
    if stream.read(4) == b"PK\x06\x07":
        raise CoreUpdateError("invalid")
    stream.seek(-end.size, os.SEEK_END)
    signature, disk, start, count, total, length, offset, comment = end.unpack(stream.read(end.size))
    if (signature != b"PK\x05\x06" or disk or start or count != 1 or total != 1 or comment
            or length > 8192 or offset + length + end.size != size):
        raise CoreUpdateError("invalid")
    digest = hashlib.sha256()
    try:
        with zipfile.ZipFile(stream) as archive:
            item, = archive.infolist()
            if (item.orig_filename != key + CORE_SUFFIX or item.flag_bits & 1 or item.header_offset
                    or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                    or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG)
                    or item.external_attr & 0x10 or not 0 < item.file_size <= MAX_SIZE):
                raise CoreUpdateError("invalid")
            if f"{item.CRC:08x}" != build.crc:
                raise CoreUpdateError("changed")
            # The ZIP still occupies space while this member is unpacked.
            require_space(target, item.file_size)
            with archive.open(item) as source:
                while block := source.read(_CHUNK):  # ZipExtFile checks CRC at EOF
                    check(cancel)
                    digest.update(block)
                    target.write(block)
                    if progress:
                        progress(60 + target.tell() * 20 // item.file_size)
            if target.tell() != item.file_size:
                raise CoreUpdateError("invalid")
    except (zipfile.BadZipFile, NotImplementedError, zlib.error, ValueError, EOFError, struct.error) as error:
        raise CoreUpdateError("invalid") from error
    return digest.hexdigest()


def download(key, build, archive, target, cancel=None, progress=None, *, builds=None) -> str:
    if not CORE_ID.fullmatch(key) or (index(cancel) if builds is None else builds).get(key) != build:
        raise CoreUpdateError("changed")
    _transfer(key + CORE_SUFFIX + ".zip", archive, MAX_ZIP, cancel, progress)
    return _extract(archive, key, build, target, cancel, progress)


def inspect(stream) -> None:
    """Inspect defined dynamic exports and direct dependencies without loading the core."""
    fd = stream.fileno()
    if imports._elf_header(stream, os.fstat(fd).st_size):
        raise CoreUpdateError("incompatible")
    path = Path(f"/proc/self/fd/{fd}")

    def readelf(command, **options):
        return subprocess.run(command, env=emulator_install._TOOLS, pass_fds=(fd,), timeout=15,
                              errors="replace", **options)

    try:
        required, error = direct_elf_sonames(path, runner=readelf)
        if error or len(required) > 256 or set(required) - emulator_install._host_libraries(required):
            raise CoreUpdateError("incompatible")
        result = readelf(["readelf", "--dyn-syms", "--wide", str(path)], capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError, emulator_install.InstallError) as error:
        raise CoreUpdateError("incompatible") from error
    symbols = set()
    for line in result.stdout.splitlines():
        fields = line.split()
        if (len(fields) >= 8 and fields[3] == "FUNC" and fields[4] in ("GLOBAL", "WEAK")
                and fields[5] in ("DEFAULT", "PROTECTED") and fields[6].isdigit()):
            symbols.add(fields[7].split("@@", 1)[0])
    if result.returncode or not _LIBRETRO_EXPORTS <= symbols:
        raise CoreUpdateError("incompatible")
