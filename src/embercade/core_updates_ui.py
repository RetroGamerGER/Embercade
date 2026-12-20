"""Bilingual core manager. Only the host Python process needs GTK and SDL."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
import threading

from embercade import core_updates
from embercade.first_run import FirstRunError, branding_icon
from embercade.first_run_ui import Gamepad, _gtk
from embercade.paths import EmbercadePaths
from embercade.runtime import load_config


_NAMES = {
    "mame2003_plus": "MAME 2003-Plus", "fbneo": "FinalBurn Neo", "mame": "MAME",
    "mame2003": "MAME 2003", "mame2010": "MAME 2010", "mame2016": "MAME 2016",
    "mame2000": "MAME 2000", "genesis_plus_gx": "Genesis Plus GX", "snes9x": "Snes9x",
    "mupen64plus_next": "Mupen64Plus-Next", "mgba": "mGBA", "ppsspp": "PPSSPP",
    "pcsx_rearmed": "PCSX ReARMed", "mednafen_psx_hw": "Beetle PSX HW",
}
_ERRORS = {
    "network": ("Cannot reach Libretro. Check your connection and try again.",
                "Libretro ist nicht erreichbar. Prüfe deine Verbindung und versuche es erneut."),
    "invalid": ("Core data or settings could not be verified.",
                "Embercade konnte die Kerndaten oder Einstellungen nicht überprüfen."),
    "changed": ("A core changed since the last check. Check again before installing.",
                "Ein Kern hat sich seit der Prüfung geändert. Prüfe vor dem Installieren erneut."),
    "storage": ("Check free space and write access to the core folder.",
                "Prüfe den freien Speicherplatz und die Schreibrechte für den Kernordner."),
    "busy": ("The cores are in use. Try again when the other operation has finished.",
             "Die Kerne werden gerade verwendet. Versuche es nach Abschluss des Vorgangs erneut."),
    "incompatible": ("This core is incompatible with your system.",
                     "Dieser Kern ist mit deinem System nicht kompatibel."),
    "backup": ("Cannot use the backup. Check the core folder.",
               "Die Sicherung ist nicht verfügbar. Prüfe den Kernordner."),
    "cancelled": ("Cancelled.", "Abgebrochen."),
    "failed": ("Could not complete the operation. Please try again.",
               "Der Vorgang ist fehlgeschlagen. Bitte versuche es erneut."),
}
_CSS = b"""
    window { background: #121013; }
    label { color: #f6efe8; font-size: 18px; }
    label.header { padding: 18px 24px; background: #1f181b; border-bottom: 2px solid #ed6237;
                   color: #ffab66; font-size: 26px; font-weight: bold; }
    label.footer { padding: 14px 24px; background: #1f181b; color: #e4d7d1; font-size: 16px; }
    label.notice { color: #ffba72; }
    button { min-height: 36px; padding: 7px 16px; border-radius: 8px; background: #302329;
             border: 1px solid #57382f; }
    button:hover { background: #513026; }
    button.current { background: #a63e20; border-color: #ffba72; box-shadow: inset 0 0 0 2px #ffba72; }
    progressbar trough { min-height: 8px; background: #38272b; }
    progressbar progress { background: #f2713c; }
"""


def _name(row):
    return _NAMES.get(row.id, row.id.replace("_", " ").capitalize())


def _order(row):
    priority = {"mame2003_plus": 0, "fbneo": 1}
    return priority.get(row.id, 2 if row.id.startswith("mame") else 3), _name(row).casefold()


class CoreUpdatesWindow:
    def __init__(self, paths, language, GLib, Gtk, config_path=None):
        self.paths, self.language = paths, language
        self.config_path = config_path
        self.GLib, self.Gtk = GLib, Gtk
        self.rows = []
        self.checked = False
        self.cancel = None
        self.closing = False
        self.pad = Gamepad()
        self.heading = self._t("RetroArch core updates", "RetroArch-Core-Updates")
        self.window = Gtk.Window(title="Embercade · " + self.heading)
        self.window.set_default_size(1024, 620)
        self.window.set_position(Gtk.WindowPosition.CENTER)
        if os.environ.get("GAMESCOPE_WAYLAND_DISPLAY"):
            self.window.fullscreen()
        icon = branding_icon()
        if icon:
            self.window.set_icon_from_file(str(icon))
        css = Gtk.CssProvider()
        css.load_from_data(_CSS)
        Gtk.StyleContext.add_provider_for_screen(
            self.window.get_screen(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        shell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.title = Gtk.Label(xalign=0)
        self.title.get_style_context().add_class("header")
        shell.pack_start(self.title, False, False, 0)
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.body.set_border_width(24)
        self.scroll.add(self.body)
        shell.pack_start(self.scroll, True, True, 0)
        self.hint = Gtk.Label(xalign=0)
        self.hint.get_style_context().add_class("footer")
        shell.pack_start(self.hint, False, False, 0)
        self.window.add(shell)
        self.window.connect("delete-event", self._close)
        self.window.connect("key-press-event", self._key)
        self.window.connect("set-focus", self._mark)
        self._start("local")
        self.pad_source = GLib.timeout_add(60, self._poll)

    def _t(self, english, german):
        return german if self.language == "de" else english

    def _page(self, title, back):
        self.title.set_text("Embercade   /   " + title)
        self.back = back
        self.wait_release = True
        self.buttons = []
        for child in self.body.get_children():
            child.destroy()
        self.scroll.get_vadjustment().set_value(0)

    def _label(self, text, notice=False):
        label = self.Gtk.Label(label=text, xalign=0)
        label.set_line_wrap(True)
        label.set_max_width_chars(72)
        if notice:
            label.get_style_context().add_class("notice")
        self.body.pack_start(label, False, False, 0)
        return label

    def _button(self, text, action):
        button = self.Gtk.Button(label=text)
        button.get_child().set_xalign(0)
        button.get_child().set_line_wrap(True)
        button.get_child().set_max_width_chars(72)
        button.connect("clicked", lambda _: action())
        self.buttons.append(button)
        self.body.pack_start(button, False, False, 0)

    def _show(self, index=0):
        hint = self._t("↑/↓ Select     A Confirm     B Back", "↑/↓ Auswählen     A Bestätigen     B Zurück")
        if self.cancel:
            hint = self._t("B Cancel", "B Abbrechen")
        elif len(self.buttons) > 6:
            hint += self._t("     LB/RB Page", "     LB/RB Blättern")
        self.hint.set_text(hint)
        self.window.show_all()
        button = self.buttons[index]
        if index:
            # GTK can pick a focus target before the rebuilt list has a size.
            def reveal(control, allocation):
                control.disconnect(handler)
                self.scroll.get_vadjustment().clamp_page(allocation.y, allocation.y + allocation.height)

            handler = button.connect("size-allocate", reveal)
        button.grab_focus()

    def _home(self, message="", focus=0):
        t = self._t
        self._page(self.heading, self._close)
        if message:
            self._label(message, notice=True)
        if self.rows:
            self._label(t("Check Embercade’s emulator cores against the Libretro nightly builds. "
                          "You choose which cores to install.",
                          "Vergleiche die Emulatorkerne von Embercade mit den Nightlys von Libretro. "
                          "Du entscheidest für jeden Kern, ob du ihn installierst."))
            self._button(t("Check for updates", "Nach Updates suchen"), lambda: self._start("check"))
            changed = sum(row.changed for row in self.rows) if self.checked else 0
            if changed:
                self._button(t("Different builds", "Abweichende Versionen") + f"  ·  {changed}",
                             lambda: self._list("changes"))
            count = sum(row.backup for row in self.rows)
            if count:
                self._button(t("Restore previous core", "Vorherigen Kern wiederherstellen") + f"  ·  {count}",
                             lambda: self._list("backups"))
            self._button(t("Installed cores", "Installierte Kerne") + f"  ·  {len(self.rows)}",
                         lambda: self._list("all"))
        else:
            if not message:
                self._label(t("No cores managed by Embercade found.", "Keine von Embercade verwalteten Kerne gefunden."))
            self._button(t("Reload installed cores", "Installierte Kerne neu laden"), lambda: self._start("local"))
        self._button(t("Back", "Zurück"), self.back)
        self._show(focus)

    def _list(self, mode, focus=0):
        t = self._t
        titles = {"changes": t("Different builds", "Abweichende Versionen"),
                  "backups": t("Restore previous core", "Vorherigen Kern wiederherstellen"),
                  "all": t("Installed cores", "Installierte Kerne")}
        rows = [row for row in self.rows if mode == "all" or (mode == "changes" and row.changed)
                or (mode == "backups" and row.backup)]
        home_index = {"changes": 1, "backups": -3, "all": -2}[mode]
        self._page(f"{titles[mode]}  ·  {len(rows)}", lambda: self._home(focus=home_index))
        if mode == "changes":
            self._label(t("Nightlies are test builds. A different build is not necessarily newer.",
                          "Nightlys sind Testversionen. Eine abweichende Version ist nicht unbedingt neuer."))
        for index, row in enumerate(rows):
            systems = ", ".join(row.systems)
            caption = _name(row)
            if systems:
                caption += "   ·   " + (systems[:49].rstrip(", ") + "…" if len(systems) > 50 else systems)
            self._button(caption, lambda r=row, i=index: self._details(r, mode, i))
        self._button(t("Back", "Zurück"), self.back)
        self._show(focus)

    def _details(self, row, mode, index):
        t = self._t
        self._page(_name(row), lambda: self._list(mode, index))
        if row.systems:
            self._label(t("Affected systems", "Betroffene Systeme") + "  ·  " + ", ".join(row.systems))
        if row.installed_date:
            self._label(t("Installed nightly", "Installiertes Nightly") + "  ·  " + row.installed_date)
        if mode == "backups":
            self._label(t("Restore the previous core? The current core becomes the new backup.",
                          "Vorherigen Kern wiederherstellen? Der aktuelle Kern wird zur neuen Sicherung."))
            self._button(t("Cancel", "Abbrechen"), self.back)
            self._button(t("Restore core", "Kern wiederherstellen"), lambda: self._start("restore", row))
        elif self.checked and row.changed:
            self._label("Libretro Nightly  ·  " + row.date)
            self._label(t("This experimental build may be older or cause problems with your games.",
                          "Diese Testversion kann älter sein oder Probleme mit deinen Spielen verursachen."), notice=True)
            if row.backup:
                self._label(t("The current core will replace its previous backup.",
                              "Der aktuelle Kern ersetzt seine bisherige Sicherung."))
            else:
                self._label(t("Embercade will keep the current core as a backup.",
                              "Embercade behält den aktuellen Kern als Sicherung."))
            self._button(t("Cancel", "Abbrechen"), self.back)
            self._button(t("Download and install", "Herunterladen und installieren"), lambda: self._start("update", row))
        else:
            if self.checked:
                self._label(t("Identical to the Libretro nightly." if row.remote_crc else "No nightly available.",
                              "Entspricht dem Libretro-Nightly." if row.remote_crc else "Kein Nightly verfügbar."))
            else:
                self._button(t("Check for updates", "Nach Updates suchen"), lambda: self._start("check", row))
            self._button(t("Back", "Zurück"), self.back)
        self._show()

    def _start(self, action, row=None, message=""):
        if self.cancel:
            return
        t = self._t
        titles = {"local": t("Reading installed cores", "Installierte Kerne werden gelesen"),
                  "check": t("Checking with Libretro", "Vergleich mit Libretro"),
                  "update": t("Installing core", "Kern wird installiert"),
                  "restore": t("Restoring core", "Kern wird wiederhergestellt")}
        self._page(_name(row) if row else self.heading, self._cancel)
        self.cancel = threading.Event()
        self.percent = 0
        self.status = self._label(titles[action])
        self.progress = self.Gtk.ProgressBar()
        self.body.pack_start(self.progress, False, False, 0)
        self._button(t("Cancel", "Abbrechen"), self._cancel)
        self._show()

        def progress(value):
            self.percent = value

        def worker():
            options = {"cancel": self.cancel.is_set, "progress": progress, "config_path": self.config_path}
            try:
                if action in ("local", "check"):
                    rows = core_updates.scan(self.paths, online=action == "check", **options)
                else:
                    method = core_updates.update if action == "update" else core_updates.restore
                    method(self.paths, row, **options)
                    rows = None
            except core_updates.CoreUpdateError as error:
                self.GLib.idle_add(self._finish, action, row, None, message, error.code)
            except Exception:
                self.GLib.idle_add(self._finish, action, row, None, message, "failed")
            else:
                self.GLib.idle_add(self._finish, action, row, rows, message, "")

        threading.Thread(target=worker, daemon=True).start()

    def _finish(self, action, selected, rows, message, error):
        self.cancel = None
        if self.closing:
            self._close()
            return
        if error:
            reason = self._t(*_ERRORS.get(error, _ERRORS["failed"]))
            if action == "check":
                self.checked = False
            if action in ("update", "restore") and error == "changed":
                self.rows = []
                self.checked = False
                self._start("local", message=reason)
            else:
                self._home((message + " " + reason).strip())
        elif action in ("update", "restore"):
            self.rows = []
            self.checked = False
            result = self._t("Installed", "Installiert") if action == "update" else self._t("Restored", "Wiederhergestellt")
            self._start("local", message=f"{result}  ·  {_name(selected)}")
        else:
            self.rows = sorted(rows, key=_order)
            self.checked = action == "check"
            if self.checked and selected:
                for i, row in enumerate(self.rows):
                    if row.id == selected.id:
                        self._details(row, "all", i)
                        return
            if self.checked and any(row.changed for row in self.rows):
                self._list("changes")
            else:
                if self.checked:
                    message = self._t("No different builds found.", "Keine abweichenden Versionen gefunden.")
                self._home(message)

    def _cancel(self):
        if self.cancel:
            self.cancel.set()
            self.status.set_text(self._t("Cancelling…", "Abbruch läuft…"))
            self.buttons[0].set_sensitive(False)

    def _close(self, *_):
        self.closing = True
        if self.cancel:
            self._cancel()
        else:
            self.GLib.source_remove(self.pad_source)
            self.pad.close()
            self.window.destroy()
            self.Gtk.main_quit()
        return True

    def _mark(self, _window, focus):
        for button in self.buttons:
            style = button.get_style_context()
            if button == focus:
                style.add_class("current")
            else:
                style.remove_class("current")

    def _move(self, step):
        focused = self.window.get_focus()
        index = self.buttons.index(focused) if focused in self.buttons else 0
        target = index + step
        if abs(step) == 1:
            target %= len(self.buttons)
        self.buttons[max(0, min(len(self.buttons) - 1, target))].grab_focus()

    def _key(self, _window, event):
        from gi.repository import Gdk
        steps = {Gdk.KEY_Up: -1, Gdk.KEY_Down: 1, Gdk.KEY_Page_Up: -6, Gdk.KEY_Page_Down: 6}
        if event.keyval == Gdk.KEY_Escape:
            self.back()
        elif event.keyval in steps:
            self._move(steps[event.keyval])
        else:
            return False
        return True

    def _poll(self):
        if self.cancel:
            if self.percent:
                self.progress.set_fraction(self.percent / 100)
            else:
                self.progress.pulse()
        generation = self.pad.generation
        pressed = self.pad.poll()
        # A held button during setup, a page transition or hotplug must never confirm an install.
        if self.wait_release or generation != self.pad.generation:
            self.wait_release = bool(self.pad.previous)
        elif "b" in pressed:
            self.back()
        elif "up" in pressed or "down" in pressed:
            self._move(-1 if "up" in pressed else 1)
        elif "leftshoulder" in pressed or "rightshoulder" in pressed:
            self._move(-6 if "leftshoulder" in pressed else 6)
        elif "a" in pressed:
            button = self.window.get_focus()
            if button in self.buttons and button.get_sensitive():
                button.clicked()
        return True


def run_core_updates(paths: EmbercadePaths, language: str, config_path: Path | None = None) -> int:
    try:
        GLib, Gtk = _gtk()
    except (FirstRunError, ImportError, OSError, ValueError):
        print("Grafische Oberfläche nicht verfügbar." if language == "de" else "Graphical session unavailable.",
              file=sys.stderr)
        return 2
    CoreUpdatesWindow(paths, language, GLib, Gtk, config_path)
    Gtk.main()
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path)
    parser.add_argument("--language", choices=("de", "en"), default="en")
    args = parser.parse_args(argv)
    try:
        config = args.config or EmbercadePaths.from_environment().config / "embercade.toml"
        paths = EmbercadePaths.from_environment(config=load_config(config))
    except (OSError, ValueError):
        print("Einstellungen nicht lesbar." if args.language == "de" else "Cannot read settings.", file=sys.stderr)
        return 2
    return run_core_updates(paths, args.language, config)


if __name__ == "__main__":
    raise SystemExit(main())
