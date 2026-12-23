"""Network storage page of the controller-friendly setup wizard."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import threading
from urllib.parse import unquote, urlsplit

from embercade import network_setup as network


@lru_cache(maxsize=1)
def _mount_type():
    from gi.repository import Gio, Gtk

    class SessionMount(Gtk.MountOperation):
        def do_ask_password(self, message, default_user, default_domain, flags):
            # Leave credentials with the desktop. Do not offer to save them.
            flags = Gio.AskPasswordFlags(flags & ~Gio.AskPasswordFlags.SAVING_SUPPORTED)
            Gtk.MountOperation.do_ask_password(self, message, default_user, default_domain, flags)

    return SessionMount


class NetworkPage:
    def __init__(self, wizard, on_select, on_back, on_later=None):
        self.ui = wizard
        self.on_select, self.on_back, self.on_later = on_select, on_back, on_later
        self.view = "list"
        self.folders = network.connected_folders()
        self.hosts = None
        self.shares = ()
        self.kde_servers = ()
        self.kde_server = None
        self.server = ""
        self.address = ""
        self.folder = ""
        self.error = ""
        self.cancel_token = self.operation = self.timer = None
        self.waiting = False

    def render(self):
        ui = self.ui
        if self.waiting:
            ui._label("Opening the folder… Sign in if your computer asks.")
            ui._button("Cancel", self.back)
            return
        if self.error:
            ui._label(self.error)
        if self.view == "folder":
            if self.folder.startswith("/run/user/"):
                ui._label("You may need to reconnect this folder after signing in again.", muted=True)
            ui._label("Folder with your collection")
            ui._label(network.display_name(Path(self.folder)))
            ui._button("Use this folder", self._accept).get_style_context().add_class("primary")
            ui._button("Choose another folder", self._browse)
        elif self.view == "manual":
            ui._label("Enter a name such as NAS or NAS/Games. Leave out your username and password.")
            self.entry = ui._field("Server or server/folder", self.address)
            self.entry.connect("activate", lambda *_: self._connect(self.entry.get_text()))
            ui._button("Connect", lambda: self._connect(self.entry.get_text()))
        elif self.view == "servers":
            ui._label("Connect only to a server you know.")
            for path in self.kde_servers:
                self._choice(ui._t("Server · {name}", name=network.display_name(path)),
                             lambda p=path: self._server(p))
        elif self.view == "shares":
            ui._label(ui._t("Choose a shared folder on {server}.", server=self.server))
            for share in self.shares:
                self._choice(ui._t("Folder · {name}", name=share), lambda name=share: self._share(name))
        else:
            if self.folders:
                ui._label("Already connected")
                for path in self.folders:
                    name = network.display_name(path)
                    self._choice(ui._t("Folder · {name}", name=name), lambda p=path: self._open(p))
            if self.hosts is None:
                ui._label("Looking for network storage…", muted=True)
                self._start(network.discover, self._found, seconds=8, search=True)
            elif self.hosts:
                ui._label("Connect only to a server you know.")
                for host in self.hosts:
                    self._choice(ui._t("Server · {name}", name=host), lambda h=host: self._connect(h))
            elif not self.folders:
                ui._label("No server found. Check your home network or enter a name.")
            ui._button("Enter a server name", lambda: self._show("manual"))
            ui._button("Choose a connected folder", self._browse)
            if self.hosts is not None:
                ui._button("Search again", self._refresh)
        if self.on_later and (self.view == "list" or self.error):
            ui._button("Later", self._later)
        ui._button("Back", self.back)

    def _choice(self, caption, action):
        from gi.repository import Pango
        label = self.ui._button(caption, action).get_child()
        label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        label.set_max_width_chars(60)

    def _show(self, view, error=""):
        self.cancel()
        self.view, self.error = view, error
        self.ui._render()

    def _later(self):
        self.cancel()
        if self.hosts is None:
            self.hosts = ()
            self.ui._render()
        self.on_later()

    def back(self):
        if self.waiting:
            self._show(self.view)
        elif self.view == "list":
            self.cancel()
            self.on_back()
        elif self.view == "folder" and self.shares:
            self.folder = ""
            self._show("shares")
        elif self.view == "shares" and self.kde_server:
            self.shares = ()
            self._show("servers")
        else:
            self.shares, self.folder, self.server, self.address = (), "", "", ""
            self.kde_servers, self.kde_server = (), None
            self._show("list")

    def _refresh(self):
        self.hosts = None
        self.folders = network.connected_folders()
        self._show("list")

    def _found(self, result):
        folders, self.hosts = result or ((), ())
        self.folders = tuple(dict.fromkeys((*self.folders, *folders)))
        focused = self.ui.window.get_focus()
        caption = focused.get_label() if isinstance(focused, self.ui.Gtk.Button) else None
        initial = self.ui.focusables[0] == focused
        self.ui._render()
        if initial:
            return
        for button in self.ui.focusables:
            if isinstance(button, self.ui.Gtk.Button) and button.get_label() == caption:
                button.grab_focus()
                break

    def _open(self, folder):
        if network.is_kde_root(folder):
            self._start(lambda c: network.kde_servers(folder, c), self._connected)
            return
        self._start(lambda _: network.readable(folder), self._connected)

    def _server(self, path):
        self.kde_server = path
        self.server = network.display_name(path)
        self._start(lambda c: network.kde_shares(path, c), self._connected)

    def _share(self, name):
        if self.kde_server:
            self._open(self.kde_server / name)
        else:
            self._connect(f"{self.server}/{name}")

    def _browse(self):
        # Freeze the list while the nested desktop chooser owns focus.
        if self.hosts is None:
            self.cancel()
            self.hosts = ()
        self.ui.guide._choose(self.folder, self._open)
        if not self.waiting and not self.ui.closed:
            self.ui._render()

    def _accept(self):
        folder = Path(self.folder)
        def accepted(path):
            if not path:
                self._failed()
                return
            # The next scan can itself be cancelled. Restore a usable page first.
            self._show("folder")
            self.on_select(path)
        self._start(lambda _: network.readable(folder), accepted)

    def _connect(self, address):
        from gi.repository import Gio, GLib

        try:
            uri = network.smb_uri(address)
        except ValueError:
            self._show("manual", "Check the name. For example, enter NAS/Games.")
            return
        if self.view != "shares":
            self.server = urlsplit(uri).hostname
            self.address = unquote(uri[6:].rstrip("/"))
        if "smb" not in Gio.Vfs.get_default().get_supported_uri_schemes():
            self._start(lambda token: network.kde_result(uri, token), self._connected, seconds=90)
            return
        token = self._start(None, self._connected, seconds=90)
        self.operation = _mount_type()(parent=self.ui.window)
        self.operation.set_password_save(Gio.PasswordSave.NEVER)

        def mounted(file, result):
            try:
                file.mount_enclosing_volume_finish(result)
            except GLib.Error as exc:
                if not exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.ALREADY_MOUNTED):
                    self._finish(token, self._connected, None)
                    return
            if token is self.cancel_token:
                self.operation = None
                self._worker(token, lambda c: network.gio_result(file, c), self._connected)

        try:
            Gio.File.new_for_uri(uri).mount_enclosing_volume(
                Gio.MountMountFlags.NONE, self.operation, token, mounted)
        except GLib.Error:
            self._finish(token, self._connected, None)

    def _connected(self, result):
        if isinstance(result, Path):
            self.folder = str(result)
            self._show("folder")
        elif result and isinstance(result[0], Path):
            self.kde_servers = result
            self._show("servers")
        elif result:
            self.shares = result
            self._show("shares")
        else:
            self._failed()

    def _failed(self):
        self._show(self.view, "Cannot open the folder. Try NAS/Games or connect it in your file manager first.")

    def dialog_input(self, buttons):
        if not self.operation or not self.operation.is_showing():
            return False
        Gtk = self.ui.Gtk
        for dialog in Gtk.Window.list_toplevels():
            if (isinstance(dialog, Gtk.Dialog) and dialog.get_transient_for() == self.ui.window
                    and dialog.get_visible()):
                if "b" in buttons:
                    dialog.response(Gtk.ResponseType.CANCEL)
                    if self.waiting:
                        self.back()
                elif buttons & {"up", "left", "down", "right"}:
                    dialog.child_focus(Gtk.DirectionType.TAB_BACKWARD if buttons & {"up", "left"}
                                       else Gtk.DirectionType.TAB_FORWARD)
                elif buttons & {"a", "start"} and dialog.get_focus():
                    dialog.get_focus().activate()
                break
        else:
            if "b" in buttons:
                self.back()
        return True

    def _start(self, task, callback, *, seconds=12, search=False):
        from gi.repository import Gio

        self.cancel()
        token = self.cancel_token = Gio.Cancellable.new()
        self.timer = self.ui.GLib.timeout_add_seconds(seconds, self._timeout, token, callback)
        if not search:
            self.waiting = True
            self.ui._render()
        if task:
            self._worker(token, task, callback)
        return token

    def _worker(self, token, task, callback):
        def run():
            from gi.repository import GLib
            try:
                result = task(token)
            except (OSError, GLib.Error, ValueError, RuntimeError):
                result = None
            if not token.is_cancelled():
                GLib.idle_add(self._finish, token, callback, result)

        threading.Thread(target=run, daemon=True).start()

    def _timeout(self, token, callback):
        self.timer = None
        return self._finish(token, callback, None)

    def _finish(self, token, callback, result):
        if token is self.cancel_token:
            self.cancel()
            if not self.ui.closed and self.ui.page == "network":
                callback(result)
        return False

    def cancel(self):
        token, self.cancel_token = self.cancel_token, None
        if self.timer:
            self.ui.GLib.source_remove(self.timer)
            self.timer = None
        if token:
            token.cancel()
        if self.operation and self.operation.is_showing():
            self.operation.emit("aborted")
        self.operation = None
        self.waiting = False
