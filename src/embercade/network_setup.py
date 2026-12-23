"""Network storage for the graphical wizard. Discover metadata before opening a share."""
from __future__ import annotations

import ipaddress
import os
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import quote, unquote, urlsplit

from embercade.file_chooser import validate_selection

_NETWORK_TYPES = frozenset({"cifs", "smb3", "nfs", "nfs4", "fuse.sshfs", "davfs", "fuse.davfs"})
_LIMIT = 128


def local_folder(name: str) -> Path | None:
    if not name.startswith("/") or name.startswith("//") or not name.isprintable():
        return None
    if re.search(r"(?i)(?:password=|pass=|/[^/]+:(?!(?:server|host|domain)=)[^/]+@|://)", unquote(name)):
        return None
    path = Path(name)
    return path if path.name and ".." not in path.parts else None


def _mount_point(value):
    return local_folder(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), value))


def _lines(filename):
    try:
        return Path(filename).read_text(errors="replace").splitlines()
    except OSError:
        return ()


def _mounts():
    for line in _lines("/proc/self/mountinfo"):
        prefix, _, suffix = line.partition(" - ")
        fields, metadata = prefix.split(), suffix.split()
        if len(fields) < 5 or not metadata:
            continue
        if folder := _mount_point(fields[4]):
            yield metadata[0], folder


def mounted_folders() -> tuple[Path, ...]:
    """Read mount names without waking drives or requesting credentials."""
    mounted, automatic, configured = set(), set(), set()
    for kind, folder in _mounts():
        if kind in _NETWORK_TYPES:
            mounted.add(folder)
        elif kind == "autofs":
            automatic.add(folder)
    if automatic:
        for line in _lines("/etc/fstab"):
            fields = line.split("#", 1)[0].split()
            if len(fields) >= 3 and fields[2] in _NETWORK_TYPES:
                configured.add(_mount_point(fields[1]))
    return tuple(sorted(mounted | (automatic & configured)))[:_LIMIT]


def connected_folders() -> tuple[Path, ...]:
    """Snapshot desktop mounts on GTK's main thread, as required by GVolumeMonitor."""
    from gi.repository import Gio, GLib

    folders = set(mounted_folders())
    network = {"smb", "sftp", "dav", "davs"}
    if network.intersection(Gio.Vfs.get_default().get_supported_uri_schemes()):
        try:
            for mount in Gio.VolumeMonitor.get().get_mounts():
                root = mount.get_root()
                if root.get_uri_scheme() in network:
                    if folder := local_folder(root.get_path() or ""):
                        folders.add(folder)
        except GLib.Error:
            pass
    return tuple(sorted(folders))[:_LIMIT]


def is_kde_root(folder: Path) -> bool:
    return folder.name == "smb" and folder.parent.name.startswith("kio-fuse-")


def display_name(path: Path) -> str:
    """Desktop paths may include user/domain fields. Only show the server and share."""
    if is_kde_root(path):
        return "KDE · SMB"
    if is_kde_root(path.parent):
        try:
            return server_name(path.name.rsplit("@", 1)[-1])
        except ValueError:
            return "KDE · SMB"
    if path.parent.name == "gvfs":
        scheme, _, options = path.name.partition(":")
        fields = dict(item.split("=", 1) for item in options.split(",") if "=" in item)
        try:
            host = server_name(unquote(fields.get("server") or fields.get("host", "")).rsplit("@", 1)[-1])
        except ValueError:
            return "SMB" if scheme == "smb-share" else "GVfs"
        share = unquote(fields.get("share", ""))
        return f"{host} / {share}" if valid_share(share) else host
    return path.name


def _entries(folder, cancel):
    with os.scandir(folder) as entries:
        for index, entry in enumerate(entries):
            if cancel.is_cancelled() or index >= _LIMIT:
                break
            yield entry


def desktop_locations(cancel):
    """List virtual roots only, never inspect a host or its shares during discovery."""
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    for kind, root in _mounts():
        if root.parent != runtime or cancel.is_cancelled():
            continue
        kde = kind == "fuse.kio-fuse" and root.name.startswith("kio-fuse-")
        if not kde and not (kind == "fuse.gvfsd-fuse" and root.name == "gvfs"):
            continue
        try:
            for entry in _entries(root, cancel):
                if (kde and entry.name == "smb") or (not kde and entry.name.startswith("smb-share:")):
                    if folder := local_folder(entry.path):
                        yield folder
        except OSError:
            continue


def server_name(value: str) -> str:
    """Parse a name or literal address, never URL user information or options."""
    address = value.strip().rstrip(".")
    if len(address) > 253 or not address.isascii() or "%" in address:
        raise ValueError
    try:
        return str(ipaddress.ip_address(address))
    except ValueError:
        pass
    if not all(re.fullmatch(r"[a-zA-Z0-9_](?:[a-zA-Z0-9_-]{0,61}[a-zA-Z0-9_])?", part)
               for part in address.split(".")):
        raise ValueError
    return address.lower()


def valid_share(name: str) -> bool:
    return bool(name and name not in {".", ".."} and len(name) <= 255 and name.isprintable()
                and not any(c in name for c in "/\\:?")
                and not re.search(r"(?i)pass(?:word)?=", name))


def smb_uri(address: str) -> str:
    """Accept NAS, NAS/Games or smb://NAS/Games. No passwords, queries or redirects."""
    value = address.strip()
    if value.lower().startswith("smb://"):
        if "?" in value or "#" in value:
            raise ValueError
        value = unquote(value[6:], errors="strict")
    host, _, share = value.rstrip("/").partition("/")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    host = server_name(host)
    if ":" in host:
        host = f"[{host}]"
    if share and not valid_share(share):
        raise ValueError
    return f"smb://{host}/" + quote(share, safe="")


def avahi_hosts(output: str) -> set[str]:
    hosts = set()
    for line in output.splitlines():
        # Avahi's parsable output contains an escaped display name, host, IP and TXT data.
        # Only the DNS host advertising SMB is used.
        fields = line.split(";", 9)
        if (len(fields) < 9 or fields[0] != "=" or fields[4] != "_smb._tcp"
                or fields[5] != "local" or fields[8] != "445"):
            continue
        try:
            host = server_name(fields[6])
        except ValueError:
            continue
        if host.endswith(".local"):
            hosts.add(host)
        if len(hosts) >= _LIMIT:
            break
    return hosts


def _browse_avahi(cancel) -> set[str]:
    binary = shutil.which("avahi-browse")
    if not binary:
        return set()
    try:
        with subprocess.Popen([binary, "-ptrkl", "_smb._tcp"], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
            handler = cancel.connect(process.kill)
            try:
                output, _ = process.communicate(timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()
                output, _ = process.communicate()
            finally:
                if handler:
                    cancel.disconnect(handler)
    except OSError:
        return set()
    return avahi_hosts(output.decode("utf-8", "replace"))


def _children(Gio, folder, cancel):
    entries = folder.enumerate_children("standard::name,standard::target-uri",
                                        Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, cancel)
    try:
        for _ in range(_LIMIT):
            item = entries.next_file(cancel)
            if item is None:
                break
            yield item
    finally:
        entries.close(None)


def _gio_hosts(Gio, cancel):
    # Only ask for the virtual desktop neighbourhood. Do not follow links
    # or open the listed computers until the user picks one.
    for entry in _children(Gio, Gio.File.new_for_uri("network:///"), cancel):
        try:
            uri = urlsplit(entry.get_attribute_string("standard::target-uri") or "")
            if uri.scheme == "smb" and uri.hostname and uri.username is None and uri.port in (None, 445):
                yield server_name(uri.hostname)
        except ValueError:
            continue


def discover(cancel):
    from gi.repository import Gio, GLib

    hosts = set()
    folders = tuple(desktop_locations(cancel))
    schemes = Gio.Vfs.get_default().get_supported_uri_schemes()
    if "network" in schemes and not cancel.is_cancelled():
        try:
            hosts.update(_gio_hosts(Gio, cancel))
        except GLib.Error:
            pass
    if not cancel.is_cancelled():
        hosts.update(_browse_avahi(cancel))
    return folders, tuple(sorted(hosts))[:_LIMIT]


def readable(folder: Path) -> Path:
    if local_folder(str(folder)) is None or validate_selection(str(folder)) is None:
        raise ValueError("unavailable")
    return folder


def _shares(names) -> tuple[str, ...]:
    return tuple(sorted({name for name in names if valid_share(name) and not name.endswith("$")},
                        key=str.casefold))[:_LIMIT]


def gio_result(file, cancel):
    from gi.repository import Gio

    if not urlsplit(file.get_uri()).path.strip("/"):
        return _shares(entry.get_name() for entry in _children(Gio, file, cancel))
    path = file.get_path()
    if not path:
        raise ValueError("local-path")
    return readable(Path(path))


def kde_servers(root, cancel):
    servers = []
    for entry in _entries(root, cancel):
        if folder := local_folder(entry.path):
            try:
                server_name(folder.name.rsplit("@", 1)[-1])
            except ValueError:
                continue
            servers.append(folder)
    return tuple(sorted(servers, key=display_name))


def kde_shares(folder, cancel):
    return _shares(entry.name for entry in _entries(folder, cancel)
                   if entry.is_dir(follow_symlinks=False))


def kde_result(uri, cancel):
    """Ask KIO to connect using KDE's own authentication and FUSE bridge."""
    from gi.repository import Gio, GLib

    connection = Gio.bus_get_sync(Gio.BusType.SESSION, cancel)
    result = connection.call_sync("org.kde.KIOFuse", "/org/kde/KIOFuse", "org.kde.KIOFuse.VFS",
                                  "mountUrl", GLib.Variant("(s)", (uri,)), GLib.VariantType.new("(s)"),
                                  Gio.DBusCallFlags.NONE, 90000, cancel)
    folder = local_folder(result.unpack()[0])
    if not folder:
        raise ValueError("local-path")
    if not urlsplit(uri).path.strip("/"):
        return kde_shares(folder, cancel)
    return readable(folder)
