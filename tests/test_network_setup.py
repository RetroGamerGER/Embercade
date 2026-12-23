"""Simulated Linux mounts, DNS-SD, GIO and the KDE FUSE bridge. No live network."""
import ast
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from embercade import network_setup as net
from embercade.i18n import GERMAN


class NetworkSetupTests(unittest.TestCase):
    def test_connected_and_automatic_folders_without_touching_a_share(self):
        mounts = [
            r"11 22 0:11 / /mnt/My\040Games rw - cifs //box/share rw,password=test",
            r"12 22 0:12 / /mnt/My\040Games rw - autofs systemd-1 rw",
            r"13 22 0:13 / /mnt/Backup rw - nfs4 10.1.1.1:/data rw",
            r"14 22 0:14 / /mnt/Later rw - autofs systemd-1 rw",
            r"15 22 0:15 / /boot rw - autofs systemd-1 rw",
            r"16 22 0:16 / /mnt/Local rw - ext4 /dev/sda1 rw",
            r"17 22 0:17 / /mnt/user:key@host rw - nfs host:/path rw",
            r"18 22 0:18 / /mnt/Bad\012Name rw - smb3 //host/path rw",
            "junk",
        ]
        config = [
            r"//server/share /mnt/Later cifs x-systemd.automount,credentials=/private",
            r"//server/share /mnt/NotMounted cifs defaults",
            r"/dev/sda1 /boot ext4 x-systemd.automount",
        ]
        with patch.object(net, "_lines", side_effect=[mounts, config]), \
                patch.object(Path, "stat", side_effect=AssertionError):
            self.assertEqual(net.mounted_folders(), (Path("/mnt/Backup"), Path("/mnt/Later"),
                                                      Path("/mnt/My Games")))

    def test_accept_only_server_or_one_share(self):
        self.assertEqual(net.smb_uri(" NAS-box "), "smb://nas-box/")
        self.assertEqual(net.smb_uri("smb://NAS.local/My Games/"), "smb://nas.local/My%20Games")
        self.assertEqual(net.smb_uri("SMB://NAS.local/My%20Games"), "smb://nas.local/My%20Games")
        self.assertEqual(net.smb_uri("192.0.2.1/Spiele"), "smb://192.0.2.1/Spiele")
        self.assertEqual(net.smb_uri("[fd00::1]/Für dich"), "smb://[fd00::1]/F%C3%BCr%20dich")
        for value in ("", "user:secret@nas", "smb://foo@bar", "https://box", "nas:1234",
                      "a/b/c", "-p", "host/..", "host/a:b", "a\\b", "host?token=abc", "host/a\nb",
                      "host/a?password=secret", "smb://user%3Apass%40host/Games", "smb://box/%2e%2e"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                net.smb_uri(value)

    def test_avahi_partial_timeout_filter_and_absent_service(self):
        item = r"=;enp0;IPv4;My\032NAS;_smb._tcp;local;Box.local;10.0.0.1;445;txt"
        output = "\n".join((item, item.replace("IPv4", "IPv6"), item.replace("Box", "user@box"),
                            item.replace("445", "1234").replace("Box", "other"),
                            item.replace("Box", "external").replace("external.local", "external.org"),
                            item.replace("_smb", "_ssh").replace("Box", "storage")))
        with patch.object(net.shutil, "which", return_value="/usr/bin/avahi-browse"), \
                patch.object(net.subprocess, "Popen") as run:
            process = run.return_value.__enter__.return_value
            process.communicate.side_effect = [subprocess.TimeoutExpired("avahi", 4), (output.encode(), None)]
            cancel = Mock()
            self.assertEqual(net._browse_avahi(cancel), {"box.local"})
            cancel.connect.assert_called_once_with(process.kill)
            cancel.disconnect.assert_called_once_with(cancel.connect.return_value)
            process.kill.assert_called_once()
        with patch.object(net.shutil, "which", return_value=None):
            self.assertEqual(net._browse_avahi(Mock()), set())

    def test_readable_local_folder_only(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            self.assertEqual(net.readable(folder), folder)
            for value in (folder / "missing", Path("/"), Path("smb://server/abc"), Path("")):
                with self.assertRaises(ValueError):
                    net.readable(value)

    def test_all_network_ui_strings_are_translated(self):
        source = Path(net.__file__).with_name("network_setup_ui.py")
        for node in ast.walk(ast.parse(source.read_text())):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in {"_label", "_field", "_button", "_t", "_show"}:
                    index = 1 if node.func.attr == "_show" else 0
                    if len(node.args) > index and isinstance(node.args[index], ast.Constant):
                        self.assertIn(node.args[index].value, GERMAN)


class NetworkBackendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from gi.repository import Gio, GLib
        except ImportError:
            raise unittest.SkipTest("GIO not installed")
        cls.Gio, cls.GLib = Gio, GLib

    def setUp(self):
        self.cancel = self.Gio.Cancellable.new()

    def test_discovery_only_enumerates_the_virtual_neighbourhood(self):
        gio = self.Gio
        vfs = self.enterContext(patch.object(gio.Vfs, "get_default")).return_value
        vfs.get_supported_uri_schemes.return_value = ("network", "smb")
        self.enterContext(patch.object(net, "mounted_folders", return_value=()))
        self.enterContext(patch.object(net, "_mounts", return_value=()))
        mount = Mock()
        mount.get_root.return_value.get_uri_scheme.return_value = "smb"
        mount.get_root.return_value.get_path.return_value = "/run/user/1010/gvfs/smb-share:server=local,share=games"
        self.enterContext(patch.object(gio.VolumeMonitor, "get")).return_value.get_mounts.return_value = [mount]
        opened = self.enterContext(patch.object(gio.File, "new_for_uri"))
        self.enterContext(patch.object(net, "_browse_avahi", return_value={"box.local", "storage.local"}))
        links = []
        for uri in ("smb://Box.local/", "smb://other/", "smb://", "smb://user:pass@bad/",
                    "smb://attack:444/", "file:///etc", "sftp://test.local/"):
            info = Mock()
            info.get_attribute_string.return_value = uri
            links.append(info)
        opened.return_value.enumerate_children.return_value.next_file.side_effect = [*links, None]
        folders = net.connected_folders()
        _, servers = net.discover(self.cancel)
        self.assertEqual(folders, (Path(mount.get_root.return_value.get_path.return_value),))
        self.assertEqual(servers, ("box.local", "other", "storage.local"))
        opened.assert_called_once_with("network:///")
        opened.return_value.mount_enclosing_volume.assert_not_called()

    def test_shares_and_missing_fuse(self):
        file = Mock()
        file.get_uri.return_value = "smb://box/"
        entries = []
        for name in ("Games", "games/test", "admin$", "..", "Bad\nname", "Backups"):
            info = Mock()
            info.get_name.return_value = name
            entries.append(info)
        file.enumerate_children.return_value.next_file.side_effect = [*entries, None]
        self.assertEqual(net.gio_result(file, self.cancel), ("Backups", "Games"))
        file.get_uri.return_value = "smb://box/Games"
        file.get_path.return_value = None
        with self.assertRaises(ValueError):
            net.gio_result(file, self.cancel)
        with TemporaryDirectory() as directory:
            file.get_path.return_value = directory
            self.assertEqual(net.gio_result(file, self.cancel), Path(directory))

    def test_kde_bridge_is_scoped_to_the_session_and_selected_server(self):
        with TemporaryDirectory() as directory, patch.object(self.Gio, "bus_get_sync") as session:
            root = Path(directory)
            share = root / "Games"
            share.mkdir()
            (root / "shortcut").symlink_to(share)
            (root / "admin$").mkdir()
            (root / "file").touch()
            mount = session.return_value.call_sync
            mount.return_value = self.GLib.Variant("(s)", (directory,))
            self.assertEqual(net.kde_result("smb://nas/", self.cancel), ("Games",))
            session.assert_called_once_with(self.Gio.BusType.SESSION, self.cancel)
            self.assertEqual(mount.call_args.args[0:4], ("org.kde.KIOFuse", "/org/kde/KIOFuse",
                                                        "org.kde.KIOFuse.VFS", "mountUrl"))
            self.assertEqual(mount.call_args.args[4].unpack(), ("smb://nas/",))
            mount.return_value = self.GLib.Variant("(s)", (str(share),))
            self.assertEqual(net.kde_result("smb://nas/Games", self.cancel), share)

    def test_desktop_roots_only_no_host_open_or_account_in_labels(self):
        with TemporaryDirectory() as directory:
            runtime = Path(directory)
            gvfs = runtime / "gvfs"
            kde = runtime / "kio-fuse-ABCD"
            share = gvfs / "smb-share:domain=office,server=box,share=My%20Games,user=alice%40office"
            share.mkdir(parents=True)
            server = kde / "smb" / "alice@nas.local"
            games = server / "Games"
            games.mkdir(parents=True)
            (kde / "smb" / "user:secret@nas.local").mkdir()
            (kde / "smb" / "user%3Asecret%40nas.local").mkdir()
            (kde / "sftp").mkdir()
            (gvfs / "smb-share:server=bad,share=Games,password=hidden").mkdir()
            self.enterContext(patch.dict(net.os.environ, {"XDG_RUNTIME_DIR": directory}))
            self.enterContext(patch.object(net, "_mounts", return_value=[
                ("fuse.kio-fuse", kde), ("fuse.gvfsd-fuse", gvfs),
                ("fuse.kio-fuse", Path("/run/user/other/kio-fuse-1234")),
            ]))
            with patch.object(net.os, "scandir", wraps=net.os.scandir) as opened:
                locations = tuple(net.desktop_locations(self.cancel))
                self.assertEqual([call.args[0] for call in opened.call_args_list], [kde, gvfs])
            self.assertEqual(locations, (kde / "smb", share))
            self.assertEqual(net.display_name(share), "box / My Games")
            self.assertEqual(net.kde_servers(kde / "smb", self.cancel), (server,))
            self.assertEqual(net.display_name(server), "nas.local")
            self.assertEqual(net.kde_shares(server, self.cancel), ("Games",))
