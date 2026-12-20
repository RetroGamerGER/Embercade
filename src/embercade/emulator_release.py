"""Public GitHub metadata and bounded downloads for external emulators.

This module only writes a caller-owned staging directory. It does not activate
files, infer providers from filenames, or use Embercade's own signing key.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import tempfile
import time
from typing import Callable
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib

from embercade import imports
from embercade.update_release import Interrupted, NetworkError, _read
from embercade.update_starter import _safe, _sync_directory
from embercade.version import __version__


PROJECTS = {
    "xenia-edge": "has207/xenia-edge",
    "xenia-canary": "xenia-canary/xenia-canary",
    "shadps4": "shadps4-emu/shadPS4",
}
MAX_SIZE = 128 * 1024**2
_MAX_JSON = 1024**2
_MAX_NOTES = 2500
_CHUNK = 256 * 1024
_ETAG = re.compile(r'(?:W/)?"[!#-~]{1,200}"')
_GITHUB_ASSETS = {"github.com", "release-assets.githubusercontent.com",
                  "objects.githubusercontent.com", "github-releases.githubusercontent.com"}


def _names(key: str, tag: str) -> set[str]:
    if isinstance(tag, str):
        if key == "shadps4" and (match := re.fullmatch(r"v\.?([0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5})", tag)):
            return {f"shadps4-linux-sdl-{match[1]}.zip"}
        if key == "xenia-edge" and re.fullmatch(r"[a-f0-9]{7,40}|[0-9]{8}\.[0-9]{1,6}", tag):
            return {"xenia_edge_linux.AppImage", f"xenia_edge_{tag}_linux.AppImage"}
        if key == "xenia-canary" and re.fullmatch(r"[a-f0-9]{7,40}", tag):
            return {"xenia_canary_linux.AppImage"}
    raise ValueError("Unsupported GitHub release")


@dataclass(frozen=True)
class Release:
    key: str
    tag: str
    published: int
    release_id: int
    asset_id: int
    name: str
    size: int
    digest: str
    notes: str = field(default="", compare=False)

    def __post_init__(self):
        if (not isinstance(self.name, str) or self.name not in _names(self.key, self.tag)
                or not all(type(v) is int and 0 < v < 2**63 for v in (self.release_id, self.asset_id))
                or type(self.published) is not int or not 0 < self.published < 253402300800
                or type(self.size) is not int or not 0 < self.size <= MAX_SIZE
                or not isinstance(self.digest, str) or not re.fullmatch("[0-9a-f]{64}", self.digest)
                or not isinstance(self.notes, str) or not self.notes.isprintable()
                or len(self.notes.encode("utf-8")) > _MAX_NOTES):
            raise ValueError("Invalid emulator release")

    @classmethod
    def from_dict(cls, data: dict) -> Release:
        try:
            return cls(**data)
        except TypeError as error:
            raise ValueError("Invalid cached emulator release") from error

    @property
    def url(self) -> str:
        return f"https://github.com/{PROJECTS[self.key]}/releases/download/{self.tag}/{self.name}"


from_dict = Release.from_dict


def _parse(key: str, data: dict) -> Release:
    if (not isinstance(data, dict) or data.get("draft") is not False
            or data.get("prerelease") is not False or not isinstance(data.get("assets"), list)):
        raise ValueError("Not a public full release")
    tag = data.get("tag_name")
    names = _names(key, tag)
    matches = [a for a in data["assets"] if isinstance(a, dict)
               and isinstance(a.get("name"), str) and a["name"] in names]
    if len(matches) != 1 or matches[0].get("state") != "uploaded":
        raise ValueError("Missing or ambiguous Linux download")
    asset = matches[0]
    digest = asset.get("digest")
    stamp = data.get("published_at")
    if (not isinstance(digest, str) or not digest.startswith("sha256:")
            or not isinstance(stamp, str) or not stamp.endswith("Z")):
        raise ValueError("Missing release timestamp or SHA-256")
    published = int(datetime.fromisoformat(stamp).timestamp())
    # Keep both the status socket and persisted history bounded in bytes.
    notes = " ".join(str(data.get("body") or "").split())[:_MAX_NOTES]
    notes = "".join(c for c in notes if c.isprintable()).encode("utf-8")[:_MAX_NOTES].decode("utf-8", "ignore")
    release = Release(key, tag, published, data.get("id"), asset.get("id"), asset["name"],
                      asset.get("size"), digest[7:], notes)
    if asset.get("browser_download_url") != release.url:
        raise ValueError("Unexpected GitHub asset URL")
    return release


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urllib.parse.urlsplit(newurl)
        if req.host not in _GITHUB_ASSETS or url.scheme != "https" or url.netloc not in _GITHUB_ASSETS:
            raise ValueError("Unexpected GitHub redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class RateLimited(NetworkError):
    def __init__(self, headers):
        super().__init__("GitHub requested a delay")
        now = int(time.time())
        retry, reset = headers.get("Retry-After", ""), headers.get("X-RateLimit-Reset", "")
        self.retry_after = now + (int(retry) if re.fullmatch("[0-9]{1,9}", retry) else 60)
        if headers.get("X-RateLimit-Remaining") == "0" and re.fullmatch("[0-9]{1,12}", reset):
            self.retry_after = max(self.retry_after, int(reset))


def _open(url, headers):
    request = urllib.request.Request(url, headers={
        "User-Agent": f"Embercade/{__version__}", "Accept-Encoding": "identity", **headers,
    })
    try:
        return urllib.request.build_opener(_Redirects()).open(request, timeout=12)
    except urllib.error.HTTPError as error:
        with error:
            if error.code == 304 and "If-None-Match" in headers:
                return None
            if error.code in (403, 429):
                raise RateLimited(error.headers or {}) from error
            raise NetworkError("GitHub release unavailable") from error
    except (OSError, http.client.HTTPException) as error:
        raise NetworkError("GitHub unavailable") from error


def _query(key: str, route: str, etag: str) -> tuple[Release | None, str]:
    if not isinstance(key, str) or key not in PROJECTS:
        raise ValueError("Unknown emulator")
    headers = {"Accept": "application/vnd.github+json"}
    if isinstance(etag, str) and _ETAG.fullmatch(etag):
        headers["If-None-Match"] = etag
    response = _open(f"https://api.github.com/repos/{PROJECTS[key]}/releases/{route}", headers)
    if response is None:
        return None, etag
    with response:
        body = _read(response, _MAX_JSON + 1)
        if response.status != 200 or len(body) > _MAX_JSON:
            raise ValueError("Invalid GitHub response")
        token = response.headers.get("ETag", "")
        try:
            release = _parse(key, json.loads(body))
        except RecursionError as error:
            raise ValueError("Invalid GitHub metadata") from error
        return release, token if _ETAG.fullmatch(token) else ""


def latest(key: str, etag: str = "") -> tuple[Release | None, str]:
    """Return None only if GitHub confirmed the cached ETag."""
    return _query(key, "latest", etag)


def by_tag(key: str, tag: str) -> Release:
    _names(key, tag)
    result, _ = _query(key, f"tags/{tag}", "")
    if result is None or result.tag != tag:
        raise ValueError("Unexpected GitHub tag")
    return result


def verify_current(release: Release) -> None:
    if by_tag(release.key, release.tag) != release:
        raise ValueError("GitHub release changed")


def _prepare(folder: Path) -> None:
    if not folder.is_absolute() or ".." in folder.parts:
        raise ValueError("Unsafe update path")
    _safe(folder)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError("Unsafe update directory")


def _space(folder: Path, size: int):
    if shutil.disk_usage(folder).free < size + 8 * 1024**2:
        raise OSError("Not enough disk space for emulator update")


def _check(interrupted):
    if interrupted():
        raise Interrupted()


def _inspect(path: Path, key: str):
    try:
        imports.inspect_provider(path, provider=key)
    except imports.ImportError as error:
        raise ValueError("Unrecognized emulator AppImage") from error


@contextmanager
def _member(stream):
    # Bound central-directory allocation before zipfile parses untrusted data.
    # Upstream packages a single regular file in a plain, non-ZIP64 archive.
    size = os.fstat(stream.fileno()).st_size
    end = struct.Struct("<4s4H2LH")
    if not end.size <= size <= MAX_SIZE:
        raise ValueError("Invalid archive size")
    stream.seek(-end.size, os.SEEK_END)
    data = stream.read(end.size)
    if len(data) != end.size:
        raise ValueError("Truncated archive")
    signature, disk, start, count, total, length, offset, comment = end.unpack(data)
    if (signature != b"PK\x05\x06" or disk or start or count != 1 or total != 1 or comment
            or length > 8192 or offset + length + end.size != size):
        raise ValueError("Not a single-file emulator archive")
    try:
        with zipfile.ZipFile(stream) as archive:
            item, = archive.infolist()
            if (item.orig_filename != "Shadps4-sdl.AppImage" or item.flag_bits & 1
                    or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                    or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG)
                    or item.external_attr & 0x10 or not 0 < item.file_size <= MAX_SIZE):
                raise ValueError("Unexpected shadPS4 archive entry")
            with archive.open(item) as source:
                yield source, item.file_size
    except (zipfile.BadZipFile, NotImplementedError, zlib.error, EOFError, struct.error) as error:
        raise ValueError("Invalid shadPS4 archive") from error


def _extract(stream, folder, interrupted) -> Path:
    with _member(stream) as (source, size):
        _space(folder, size)
        # Never use an archive member path as a destination.
        fd, name = tempfile.mkstemp(suffix=".AppImage", dir=folder)
        path = Path(name)
        try:
            with os.fdopen(fd, "wb") as target:
                while chunk := source.read(_CHUNK):
                    _check(interrupted)
                    target.write(chunk)
                if target.tell() != size:
                    raise ValueError("Incomplete AppImage in archive")
                target.flush()
                os.fsync(fd)
            _inspect(path, "shadps4")
            return path
        except BaseException:
            path.unlink(missing_ok=True)
            raise


def extract_local(source: Path, folder: Path) -> Path:
    _prepare(folder)
    try:
        with imports._open_regular(source) as stream:
            return _extract(stream, folder, lambda: False)
    except imports.ImportError as error:
        raise ValueError("Invalid local ZIP") from error


def _regular_size(stream) -> int:
    info = os.fstat(stream.fileno())
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
        raise ValueError("Unsafe staged download")
    return info.st_size


def verify_staged(release: Release, folder: Path) -> str:
    """Re-establish the inner digest from freshly checked GitHub metadata."""
    if release.key not in PROJECTS:
        raise ValueError("No updater for this emulator")
    _safe(folder)
    expected, size = release.digest, release.size
    try:
        if release.key == "shadps4":
            with imports._open_regular(folder / f"{release.digest}.zip") as archive:
                before = os.fstat(archive.fileno())
                if _regular_size(archive) != size or imports._digest(archive) != expected:
                    raise ValueError("Modified shadPS4 archive")
                with _member(archive) as (image, size):
                    expected = hashlib.file_digest(image, "sha256").hexdigest()
                if os.fstat(archive.fileno()).st_ctime_ns != before.st_ctime_ns:
                    raise ValueError("Archive changed during inspection")
        with imports._open_regular(folder / f"{release.digest}.AppImage") as candidate:
            if _regular_size(candidate) != size or imports._digest(candidate) != expected:
                raise ValueError("Modified staged AppImage")
    except imports.ImportError as error:
        raise ValueError("Invalid staged emulator") from error
    return expected


def _transfer(release, output, offset, progress, interrupted):
    size = release.size
    if offset > size:
        raise ValueError("Oversized partial download")
    if offset == size:
        return
    headers = {"Range": f"bytes={offset}-"} if offset else {}
    with _open(release.url, headers) as response:
        if response.status == 200:
            offset = 0
            output.truncate(0)
        elif not (offset and response.status == 206 and response.headers.get("Content-Range")
                  == f"bytes {offset}-{size - 1}/{size}"):
            raise ValueError("Unexpected download range")
        output.seek(offset)
        while offset < size:
            _check(interrupted)
            progress(offset)
            chunk = _read(response, min(_CHUNK, size - offset))
            if not chunk:
                raise NetworkError("Incomplete emulator download")
            output.write(chunk)
            offset += len(chunk)
        if _read(response, 1):
            raise ValueError("Unexpected trailing bytes")


def download(release: Release, folder: Path, progress: Callable[[int], None],
             interrupted: Callable[[], bool], *, byte_progress: bool = False) -> Path:
    """Stage an identified AppImage, reporting percent or exact asset bytes."""
    if release.key not in PROJECTS:
        raise ValueError("No updater for this emulator")

    def report(offset: int) -> None:
        progress(offset if byte_progress else offset * 100 // release.size)

    _check(interrupted)
    verify_current(release)
    _check(interrupted)
    _prepare(folder)
    part = folder / f"{release.digest}.part"
    candidate = folder / f"{release.digest}.AppImage"
    _safe(part)
    _safe(candidate)
    fd = os.open(part, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "r+b") as output:
        offset = _regular_size(output)
        os.fchmod(fd, 0o600)
        _space(folder, max(0, release.size - offset))
        try:
            _transfer(release, output, offset, report, interrupted)
            output.flush()
            output.seek(0)
            if hashlib.file_digest(output, "sha256").hexdigest() != release.digest:
                raise ValueError("Incorrect GitHub download digest")
            _check(interrupted)
            os.fsync(fd)
            if release.key == "shadps4":
                archive = folder / f"{release.digest}.zip"
                _safe(archive)
                image = _extract(output, folder, interrupted)
            else:
                image = part
        except ValueError:
            part.unlink(missing_ok=True)
            raise
    try:
        if release.key == "shadps4":
            os.replace(part, archive)
        os.replace(image, candidate)
    except OSError:
        image.unlink(missing_ok=True)
        raise
    try:
        if release.key != "shadps4":
            _inspect(candidate, release.key)
        _sync_directory(folder)
    except ValueError:
        candidate.unlink(missing_ok=True)
        raise
    report(release.size)
    return candidate
