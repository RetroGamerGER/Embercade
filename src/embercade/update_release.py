"""Stable GitHub releases and bounded, resumable downloads of signed AppImages."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import stat
from typing import Callable
import urllib.request

from embercade import update_starter
from embercade.update_starter import _safe, _sync_directory, version_tuple
from embercade.version import __version__


REPOSITORY = "RetroGamerGER/Embercade"
LATEST = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"


class NetworkError(Exception):
    pass


class Interrupted(Exception):
    """The user paused or cancelled, a game started, or the frontend exited."""


def _open(url: str, offset: int = 0):
    headers = {"User-Agent": f"Embercade/{__version__}", "Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    try:
        # GitHub redirects release files to its asset storage.
        response = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=12)
        if not response.url.startswith("https://"):
            response.close()
            raise ValueError("Invalid release redirect")
        return response
    except (OSError, http.client.HTTPException) as error:
        raise NetworkError from error


def _read(stream, count: int) -> bytes:
    try:
        return stream.read(count)
    except (OSError, http.client.HTTPException) as error:
        raise NetworkError from error


def _small(url: str, limit: int) -> bytes:
    with _open(url) as stream:
        data = _read(stream, limit + 1)
        if stream.status != 200 or len(data) > limit:
            raise ValueError("Unexpected release metadata")
        return data


@dataclass(frozen=True)
class Release:
    version: str
    size: int
    notes: str

    def __post_init__(self):
        version_tuple(self.version)
        if (type(self.size) is not int or not 0 < self.size <= update_starter.MAX_IMAGE
                or not isinstance(self.notes, str)):
            raise ValueError("Invalid release")

    @property
    def filename(self):
        return f"Embercade-{self.version}-x86_64.AppImage"

    def asset(self, name: str) -> str:
        return f"https://github.com/{REPOSITORY}/releases/download/v{self.version}/{name}"


def latest() -> Release | None:
    data = json.loads(_small(LATEST, 1024**2))
    if (not isinstance(data, dict) or data.get("draft") is not False
            or data.get("prerelease") is not False or not isinstance(data.get("tag_name"), str)
            or not data["tag_name"].startswith("v")):
        raise ValueError("Not a stable GitHub release")
    version = data["tag_name"][1:]
    if version_tuple(version) <= version_tuple(__version__):
        return None
    assets = data.get("assets")
    if not isinstance(assets, list):
        raise ValueError("Missing release files")
    matches = [a for a in assets if isinstance(a, dict) and a.get("state") == "uploaded"
               and a.get("name") == f"Embercade-{version}-x86_64.AppImage"]
    if len(matches) != 1:
        raise ValueError("Missing or ambiguous AppImage")
    # Only plain text crosses the frontend protocol. Asset URLs are never accepted as input.
    notes = " ".join(str(data.get("body") or "").split())[:2500]
    return Release(version, matches[0].get("size"), notes)


def metadata(release: Release, key: Path) -> tuple[bytes, bytes, str]:
    raw = _small(release.asset("BUILD_INFO.json"), update_starter.MAX_METADATA)
    signature = _small(release.asset("BUILD_INFO.json.sig"), 64)
    info = update_starter.verify_metadata(raw, signature, key)
    if info["version"] != release.version or info["image"]["size"] != release.size:
        raise ValueError("Signed release differs from GitHub listing")
    return raw, signature, info["image"]["sha256"]


def _write(path: Path, data: bytes):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.unlink(missing_ok=True)
    with temporary.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def download(release: Release, key: Path, candidate: Path,
             progress: Callable[[int], None]) -> str:
    """Only publish a complete file. progress() may raise Interrupted at chunk boundaries."""
    _safe(candidate)
    raw, signature, digest = metadata(release, key)
    # Bind partial data to the exact signed content, even if a tag is replaced.
    part = candidate.with_name(f".embercade-{digest}.part")
    _safe(part)
    progress(0)
    fd = os.open(part, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "r+b") as output:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
            raise ValueError("Unsafe update download")
        offset = info.st_size
        if offset > release.size:
            output.truncate(0)
            offset = 0
        if shutil.disk_usage(candidate.parent).free < release.size - offset + 8 * 1024**2:
            raise OSError("Not enough disk space for update")
        if offset < release.size:
            with _open(release.asset(release.filename), offset) as stream:
                if stream.status == 200:
                    offset = 0
                    output.truncate(0)
                elif not (offset and stream.status == 206 and stream.headers.get("Content-Range")
                          == f"bytes {offset}-{release.size - 1}/{release.size}"):
                    raise ValueError("Invalid partial response")
                output.seek(offset)
                while offset < release.size:
                    progress(offset * 100 // release.size)
                    chunk = _read(stream, min(256 * 1024, release.size - offset))
                    if not chunk:
                        raise NetworkError("Incomplete download")
                    output.write(chunk)
                    offset += len(chunk)
                if _read(stream, 1):
                    part.unlink()
                    raise ValueError("Unexpected trailing bytes")
        output.flush()
        output.seek(0)
        if hashlib.file_digest(output, "sha256").hexdigest() != digest:
            part.unlink()
            raise ValueError("Unexpected AppImage hash")
        progress(99)
        os.fchmod(fd, 0o755)
        os.fsync(fd)
    _write(candidate.with_suffix(".json"), raw)
    _write(candidate.with_suffix(".json.sig"), signature)
    os.replace(part, candidate)
    _sync_directory(candidate.parent)
    return digest
