"""Narrow filesystem access for the existing frontend scraper, not a scraper."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path
import fcntl
import secrets
import shutil
import select
import tempfile
import threading
import os
import stat
import xml.etree.ElementTree as ET

from embercade.paths import EmbercadePaths

SECRET_KEYS = frozenset((
    "SCREENSCRAPER_DEV_ID", "SCREENSCRAPER_DEV_PASSWORD",
    "SCREENSCRAPER_DEV_DEBUG_PASSWORD",
))
USER_SECRET_KEYS = frozenset(("SCREENSCRAPER_USER", "SCREENSCRAPER_PASSWORD"))
MEDIA_DIRECTORIES = ("images", "videos", "manuals", "magazines")


def _private_file_status(source: Path, keys: frozenset[str], required: tuple[str, ...]) -> str:
    """Validate a local credential file without returning contents or errors."""
    try:
        parent = source.parent.lstat()
        if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid()
                or parent.st_mode & 0o077):
            return "UNSAFE PERMISSIONS"
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077 or info.st_size > 16384):
                return "UNSAFE PERMISSIONS"
            raw = stream.read(16385)
        if len(raw) > 16384 or b"\0" in raw:
            return "INVALID FORMAT"
        values: dict[str, str] = {}
        for line in raw.decode("utf-8").splitlines():
            if not line or line.startswith("#"):
                continue
            key, separator, value = line.partition("=")
            if not separator or key not in keys or key in values:
                return "INVALID FORMAT"
            values[key] = value
        if any(not values.get(key) for key in required):
            return "INCOMPLETE"
        return "CONFIGURED (NOT AUTHENTICATED)"
    except FileNotFoundError:
        return "NOT CONFIGURED"
    except (OSError, UnicodeError):
        return "UNREADABLE OR INVALID"


def secret_status(paths: EmbercadePaths) -> str:
    """Developer-secret status only; no credential values leave this function."""
    return _private_file_status(
        paths.secrets / "screenscraper.conf", SECRET_KEYS,
        ("SCREENSCRAPER_DEV_ID", "SCREENSCRAPER_DEV_PASSWORD"),
    )


def _legacy_user_status(paths: EmbercadePaths) -> str:
    settings = paths.emulationstation_config / "es_settings.cfg"
    try:
        info = settings.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            return "LEGACY SETTINGS UNREADABLE OR INVALID"
        if info.st_size > 1024 * 1024:
            return "LEGACY SETTINGS UNREADABLE OR INVALID"
        root = ET.fromstring(settings.read_bytes())
        names = {node.get("name") for node in root.iter("string")}
        if "ScreenScraperUser" in names or "ScreenScraperPass" in names:
            if info.st_mode & 0o077:
                return "LEGACY SETTINGS INSECURE"
            return "LEGACY PRIVATE SETTINGS (MIGRATION PENDING)"
    except FileNotFoundError:
        pass
    except (OSError, ET.ParseError):
        return "LEGACY SETTINGS UNREADABLE OR INVALID"
    return "NOT CONFIGURED"


def user_secret_status(paths: EmbercadePaths) -> str:
    """Personal scraper account status, including the pre-migration ES file."""
    current = _private_file_status(
        paths.secrets / "screenscraper-user.conf", USER_SECRET_KEYS,
        ("SCREENSCRAPER_USER", "SCREENSCRAPER_PASSWORD"),
    )
    legacy = _legacy_user_status(paths)
    if current == "NOT CONFIGURED":
        return legacy
    if legacy == "LEGACY PRIVATE SETTINGS (MIGRATION PENDING)":
        return current + "; LEGACY COPY PENDING REMOVAL"
    if legacy == "LEGACY SETTINGS INSECURE":
        return current + "; LEGACY SETTINGS INSECURE"
    return current


def secret_mounts(paths: EmbercadePaths) -> tuple[list[str], list[str]]:
    """Freeze the developer file read-only; leave the personal account writable."""
    if secret_status(paths) != "CONFIGURED (NOT AUTHENTICATED)":
        return [], []
    destination = "/userdata/system/xdg/config/embercade/secrets/screenscraper.conf"
    return (
        ["--ro-bind", str(paths.secrets / "screenscraper.conf"), destination],
        ["--setenv", "EMBERCADE_SCREENSCRAPER_SECRET_FILE", destination],
    )


def metadata_mounts(paths: EmbercadePaths, systems_file: Path, *,
                    gamelists: dict[str, Path] | None = None) -> tuple[list[str], tuple[str, ...]]:
    """Bind only gamelist.xml and four upstream media directories into a RO library.

    With a commit queue, both read-only ROM aliases observe host-side atomic XML
    replacement. Standalone compatibility callers retain the single-file bind.
    Media are published within their respective writable directories.
    """
    mounts: list[str] = []
    unavailable: list[str] = []
    root = paths.rom_root.resolve()
    seen: set[Path] = set()
    for system in ET.parse(systems_file).getroot().findall("system"):
        raw_path = system.findtext("path", "").strip()
        try:
            relative = Path(raw_path).relative_to("/userdata/roms")
        except ValueError:
            continue
        if not relative.parts or ".." in relative.parts:
            continue
        directory = paths.rom_root / relative
        if not directory.is_dir() or directory in seen:
            continue
        seen.add(directory)
        if directory.is_symlink() or not directory.resolve().is_relative_to(root):
            unavailable.append(str(relative))
            continue
        targets = [directory / "gamelist.xml", *(directory / name for name in MEDIA_DIRECTORIES)]
        try:
            if gamelists is not None and not os.access(directory, os.W_OK | os.X_OK):
                raise OSError("atomic metadata replacement requires writable system directory")
            # Reject all unsafe existing targets before creating anything.
            for target in targets:
                if target.is_symlink():
                    raise OSError("symlinked metadata destination")
                if target.exists() and (target.is_file() != (target.name == "gamelist.xml")):
                    raise OSError("unexpected metadata destination type")
            if not targets[0].exists():
                # Upstream may previously have read a fallback gamelist from
                # ES config when the collection was entirely read-only.
                name = system.findtext("name", "")
                legacy = paths.emulationstation_config / "gamelists" / name / "gamelist.xml"
                initial = b'<?xml version="1.0"?>\n<gameList />\n'
                if name and Path(name).name == name and legacy.is_file() and not legacy.is_symlink():
                    initial = legacy.read_bytes()
                fd = os.open(targets[0], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
                with os.fdopen(fd, "wb") as stream:
                    stream.write(initial)
            for target in targets[1:]:
                target.mkdir(exist_ok=True)
            if any(not os.access(target, os.W_OK) for target in targets):
                raise OSError("metadata destination not writable")
        except OSError:
            unavailable.append(str(relative))
            continue
        for target in targets:
            if target.name == "gamelist.xml" and gamelists is not None:
                # Directory binds show atomic host replacements immediately.
                canonical = directory.resolve(strict=True) / target.name
                gamelists[str(target)] = canonical
                gamelists[str(Path("/userdata/roms") / relative / target.name)] = canonical
                continue
            # Both aliases must have identical protection; standalone emulator
            # ROM content remains under the surrounding read-only root.
            mounts += ["--bind", str(target), str(target)]
            mounts += ["--bind", str(target), str(Path("/userdata/roms") / relative / target.name)]
    return mounts, tuple(unavailable)


@contextmanager
def gamelist_commit_queue(targets: dict[str, Path], rom_root: Path, backup_root: Path):
    """Accept only catalogued gamelist saves from this frontend session."""
    rom_root = rom_root.resolve()
    with tempfile.TemporaryDirectory(prefix="embercade-gamelist-") as private, ExitStack() as stack:
        directory = Path(private)
        notify = directory / "notify"
        os.mkfifo(notify, 0o600)
        reader = os.open(notify, os.O_RDWR | os.O_NONBLOCK)
        stack.callback(os.close, reader)
        stop = threading.Event()

        def process(name: bytes):
            if len(name) != 11 or not name.startswith(b"save-") or not name[5:].isalnum():
                return
            with ExitStack() as handles:
                folder = os.open(directory / os.fsdecode(name), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                handles.callback(os.close, folder)
                flags = os.O_NOFOLLOW | os.O_NONBLOCK
                receipt = os.open("receipt", os.O_WRONLY | flags, dir_fd=folder)
                handles.callback(os.close, receipt)
                if not stat.S_ISFIFO(os.fstat(receipt).st_mode):
                    return
                @contextmanager
                def publish():
                    # A timeout withdraws the request under the same short publication lock.
                    fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    try:
                        if stop.is_set() or os.stat("request", dir_fd=folder).st_ino != info.st_ino:
                            raise ValueError("request withdrawn")
                        yield
                        os.write(receipt, b"1")
                    finally:
                        fcntl.flock(folder, fcntl.LOCK_UN)

                try:
                    fd = os.open("request", os.O_RDONLY | flags, dir_fd=folder)
                    with os.fdopen(fd, "rb") as request:
                        info = os.fstat(fd)
                        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                                or info.st_nlink != 1 or info.st_size > 512 * 1024**2):
                            raise ValueError("invalid request file")
                        action = request.read(1)
                        target_name = request.readline(4097)
                        if len(target_name) > 4096 or not target_name.endswith(b"\n"):
                            raise ValueError("invalid target")
                        target = targets[os.fsdecode(target_name[:-1])]
                        revision = request.readline(161)
                        if len(revision) > 160 or not revision.endswith(b"\n"):
                            raise ValueError("invalid gamelist revision")
                        _commit_gamelist(action, request, target, rom_root, backup_root,
                                         revision[:-1], publish)
                except (KeyError, ValueError, OSError, ET.ParseError, EOFError):
                    os.write(receipt, b"0")

        def serve():
            pending = b""
            while not stop.is_set():
                select.select([reader], [], [])
                pending += os.read(reader, 4096)
                lines = pending.split(b"\n")
                pending = lines.pop()
                if len(pending) > 11:
                    pending = b""
                for name in lines:
                    try:
                        process(name)
                    except (KeyError, ValueError, OSError, ET.ParseError, EOFError):
                        continue

        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        try:
            yield directory
        finally:
            stop.set()
            try:
                os.write(reader, b"\n")
            except BlockingIOError:
                pass
            worker.join()


def _gamelist_revision(info: os.stat_result) -> bytes:
    seconds, nanoseconds = divmod(info.st_ctime_ns, 1_000_000_000)
    return f"{info.st_dev}:{info.st_ino}:{info.st_size}:{seconds}:{nanoseconds}".encode("ascii")


def _commit_gamelist(action, request, target: Path, rom_root: Path, backup_root: Path,
                     expected: bytes, publish=nullcontext):
    relative = target.relative_to(rom_root)
    with ExitStack() as stack:
        def open_directory(name, parent=None):
            fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            stack.callback(os.close, fd)
            return fd

        directory = open_directory(rom_root)
        for component in relative.parent.parts:
            directory = open_directory(component, directory)
        access = os.O_RDWR if action == b"S" else os.O_RDONLY
        original = os.open("gamelist.xml", access | os.O_NOFOLLOW | os.O_NONBLOCK,
                           dir_fd=directory)
        source = stack.enter_context(os.fdopen(original, "rb"))
        info = os.fstat(original)
        if not stat.S_ISREG(info.st_mode) or _gamelist_revision(info) != expected:
            raise ValueError("existing gamelist changed since load")

        @contextmanager
        def unchanged():
            # All Embercade sessions use the same system directory inode for this check.
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                current = os.stat("gamelist.xml", dir_fd=directory, follow_symlinks=False)
                if _gamelist_revision(current) != expected:
                    raise ValueError("gamelist changed since load")
                with publish():
                    yield
            finally:
                fcntl.flock(directory, fcntl.LOCK_UN)

        if action == b"B":
            backup_root.parent.mkdir(parents=True, exist_ok=True)
            folder_fd = open_directory(backup_root.parent)
            for component in (backup_root.name, *relative.parent.parts):
                try:
                    os.mkdir(component, 0o700, dir_fd=folder_fd)
                except FileExistsError:
                    pass
                folder_fd = open_directory(component, folder_fd)
            name = "gamelist-" + secrets.token_hex(16) + ".xml"
            stage = "." + name
            fd = os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=folder_fd)
            try:
                with os.fdopen(fd, "wb") as output:
                    shutil.copyfileobj(source, output)
                    output.flush()
                    os.fsync(output.fileno())
                with unchanged():
                    os.rename(stage, name, src_dir_fd=folder_fd, dst_dir_fd=folder_fd)
                    os.fsync(folder_fd)
            finally:
                try:
                    os.unlink(stage, dir_fd=folder_fd)
                except FileNotFoundError:
                    pass
            return
        if action != b"S":
            raise ValueError("unknown gamelist operation")
        # Create and publish relative to the verified directory handle.
        name = ".embercade-gamelist-" + secrets.token_hex(16)
        fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "w+b") as output:
                shutil.copyfileobj(request, output)
                output.flush()
                output.seek(0)
                elements = ET.iterparse(output, events=("start", "end"))
                _, root = next(elements)
                if root.tag != "gameList":
                    raise ValueError("invalid gamelist")
                for event, element in elements:
                    if event == "end":
                        element.clear()
                        if element.tag in ("game", "folder"):
                            root.clear()
                replacement = os.fstat(fd)
                if (replacement.st_uid, replacement.st_gid) != (info.st_uid, info.st_gid):
                    os.fchown(fd, info.st_uid, info.st_gid)
                os.fchmod(fd, stat.S_IMODE(info.st_mode))
                attributes = {key: os.getxattr(original, key) for key in os.listxattr(original)}
                current_keys = set(os.listxattr(fd))
                for key in current_keys:
                    if key not in attributes:
                        os.removexattr(fd, key)
                for key, value in attributes.items():
                    if key not in current_keys or os.getxattr(fd, key) != value:
                        os.setxattr(fd, key, value)
                if stat.S_IMODE(os.fstat(fd).st_mode) != stat.S_IMODE(info.st_mode):
                    raise OSError("gamelist mode could not be preserved")
                os.fsync(fd)
            with unchanged():
                os.replace(name, "gamelist.xml", src_dir_fd=directory, dst_dir_fd=directory)
            os.fsync(directory)
        finally:
            try:
                os.unlink(name, dir_fd=directory)
            except FileNotFoundError:
                pass
