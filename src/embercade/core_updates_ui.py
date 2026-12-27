"""Bilingual core manager. Only the host Python process needs GTK and SDL."""
from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import datetime
import os
from pathlib import Path
import sys
import threading

from embercade import core_adoption, core_updates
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
    "save_backup": ("Could not back up saves. Check your backup folder and free space.",
                    "Sicherung der Spielstände fehlgeschlagen. Prüfe den Sicherungsordner und freien Speicher."),
    "network": ("Cannot reach Libretro. Check your connection and try again.",
                "Libretro ist nicht erreichbar. Prüfe deine Verbindung und versuche es erneut."),
    "invalid": ("Core data or settings could not be verified.",
                "Embercade konnte die Kerndaten oder Einstellungen nicht überprüfen."),
    "changed": ("A core changed since the last check. Check again before installing.",
                "Ein Kern hat sich seit der Prüfung geändert. Prüfe vor dem Installieren erneut."),
    "storage": ("Check free space and write access to the core folder.",
                "Prüfe den freien Speicherplatz und die Schreibrechte für den Kernordner."),
    "space": ("Not enough disk space. Free some space and try again.",
              "Zu wenig Speicherplatz. Gib Speicherplatz frei und versuche es erneut."),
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
        self.offers = ()
        self.pending = {}
        self.checked = False
        self.startup = core_updates.check_on_startup(paths)
        self.list_focus = {}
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
        self.pending.clear()
        self._page(self.heading, self._close)
        if message:
            self._label(message, notice=True)
        if self.rows:
            self._label(t("Check Embercade’s emulator cores against the Libretro nightly builds. "
                          "Update all eligible cores together or choose individually.",
                          "Vergleiche die Emulatorkerne von Embercade mit den Nightlys von Libretro. "
                          "Aktualisiere alle passenden Kerne zusammen oder wähle sie einzeln aus."))
            self._button(t("Check for updates", "Nach Updates suchen"), lambda: self._start("check"))
            changed = len(core_updates.batch_candidates(self.rows)) if self.checked else 0
            if changed:
                self._button(t("Available updates", "Verfügbare Updates") + f"  ·  {changed}",
                             lambda: self._list("changes"))
            pending = [row for row in self.rows if row.pending]
            if pending:
                self._button(t("Recheck pending updates", "Offene Updates erneut prüfen") + f"  ·  {len(pending)}",
                             lambda: self._retry(pending))
        if self.offers:
            if not self.rows:
                self._label(t("Games can already use external cores. Embercade can update local copies.",
                              "Spiele können externe Kerne bereits nutzen. Embercade kann lokale Kopien aktualisieren."))
            index = len(self.buttons)
            self._button(t("Import existing cores", "Vorhandene Kerne übernehmen") + f"  ·  {len(self.offers)}",
                         lambda: self._confirm_import(index))
        if self.rows:
            count = sum(row.backup for row in self.rows)
            if count:
                self._button(t("Restore previous core", "Vorherigen Kern wiederherstellen") + f"  ·  {count}",
                             lambda: self._list("backups"))
        if self.rows or self.startup:
            position = len(self.buttons)
            label = t("Check at startup", "Beim Start prüfen")
            state = t("On", "Ein") if self.startup else t("Off", "Aus")
            self._button(f"{label}  ·  {state}", lambda: self._toggle_startup(position))
        if self.rows:
            self._button(t("Installed cores", "Installierte Kerne") + f"  ·  {len(self.rows)}",
                         lambda: self._list("all"))
        else:
            if not message and not self.offers:
                self._label(t("No cores managed by Embercade found.", "Keine von Embercade verwalteten Kerne gefunden."))
            self._button(t("Reload installed cores", "Installierte Kerne neu laden"), lambda: self._start("local"))
        self._button(t("Back", "Zurück"), self.back)
        self._show(focus)

    def _toggle_startup(self, index):
        try:
            core_updates.set_check_on_startup(self.paths, not self.startup)
        except core_updates.CoreUpdateError:
            self._home(self._t("Could not save your preference.", "Einstellung konnte nicht gespeichert werden."), index)
            return
        self.startup = not self.startup
        message = self._t("Embercade will notify you about updates. Downloads require confirmation.",
                          "Embercade meldet verfügbare Updates. Downloads musst du bestätigen.") if self.startup else ""
        self._home(message, index)

    def _confirm_import(self, index):
        t = self._t
        self._page(t("Import existing cores", "Vorhandene Kerne übernehmen"), lambda: self._home(focus=index))
        size = (sum(item.size for item in self.offers) + 1024**2 - 1) // 1024**2
        self._label(t("Cores", "Kerne") + f"  ·  {len(self.offers)}  ·  {size} MiB")
        self._label(t("Embercade will use these copies for games and updates. Your originals stay in place.",
                      "Embercade nutzt die Kopien für Spiele und Updates. Die Originale bleiben erhalten."))
        self._label(t("Only import cores from trusted folders.", "Übernimm nur Kerne aus vertrauenswürdigen Ordnern."), True)
        for folder in sorted({item.path.parent for item in self.offers}):
            self._label(str(folder))
        self._button(t("Keep using external cores", "Externe Kerne weiter nutzen"), self.back)
        self._button(t("Import", "Übernehmen"), lambda: self._start("adopt", self.offers))
        self._show()

    def _list(self, mode, focus=0, selected=None):
        t = self._t
        titles = {"changes": t("Available updates", "Verfügbare Updates"),
                  "backups": t("Restore previous core", "Vorherigen Kern wiederherstellen"),
                  "all": t("Installed cores", "Installierte Kerne")}
        rows = (core_updates.batch_candidates(self.rows) if mode == "changes" else
                [row for row in self.rows if mode == "all" or row.backup])
        if mode == "changes" and self.pending:
            titles[mode] = t("Pending updates", "Offene Updates")
            rows = [row for row in rows if row.id in self.pending]
        if not rows:
            self._home(self._t("No updates pending.", "Keine offenen Updates."), focus=-2 if self.rows else 0)
            return
        home_index = {"changes": 1, "backups": -4, "all": -2}[mode]
        if mode == "changes" and self.pending and any(row.pending for row in self.rows):
            home_index = 2
        self._page(f"{titles[mode]}  ·  {len(rows)}", lambda: self._home(focus=home_index))
        if mode == "changes":
            self._label(t("Nightlies are test builds. A different build is not necessarily newer.",
                          "Nightlys sind Testversionen. Eine abweichende Version ist nicht unbedingt neuer."))
            if len(rows) >= 2:
                self._button(t("Update all", "Alle aktualisieren") + f"  ·  {len(rows)}",
                             lambda: self._confirm_all(rows))
        if selected is None and not focus:
            selected = self.list_focus.get(mode)
        for index, row in enumerate(rows, start=len(self.buttons)):
            if row.id == selected:
                focus = index
            systems = ", ".join(row.systems)
            caption = _name(row)
            if row.pinned:
                caption += t("  ·  Held", "  ·  Festgehalten")
            elif mode == "all" and self.checked and row.changed and row.skipped:
                caption += t("  ·  Skipped", "  ·  Übersprungen")
            elif mode == "all" and self.checked and row.changed and row.date < row.installed_date:
                caption += t("  ·  Older", "  ·  Älter")
            elif mode == "changes" and row.installed_date:
                caption += f"  ·  {row.installed_date} → {row.date}"
            if systems:
                caption += "   ·   " + (systems[:49].rstrip(", ") + "…" if len(systems) > 50 else systems)
            self._button(caption, lambda r=row, i=index: self._details(r, mode, i))
        self._button(t("Back", "Zurück"), self.back)
        self._show(min(focus, len(self.buttons) - 2))

    def _confirm_all(self, rows):
        t = self._t
        self.list_focus.pop("changes", None)
        self._page(t("Update all", "Alle aktualisieren"), lambda: self._list("changes"))
        needed = core_updates.estimated_space(rows)
        try:
            free = core_updates.available_space(self.paths)
        except OSError:
            self._label(t(*_ERRORS["storage"]), True)
            self._button(t("Back", "Zurück"), self.back)
            self._show()
            return
        def amount(size):
            if size < 1024**3:
                return f"{size / 1024**2:.0f} MiB"
            gib = f"{size / 1024**3:.1f} GiB"
            return t(gib, gib.replace(".", ","))

        if needed <= free:
            self._label(t(f"Download and install {len(rows)} cores? Each keeps one previous version.",
                          f"{len(rows)} Kerne herunterladen und installieren? Pro Kern bleibt eine Vorgängerversion erhalten."))
        self._label(t(f"About {amount(needed)} needed for downloads, unpacking and core backups. "
                      f"{amount(free)} available.",
                      f"Etwa {amount(needed)} für Downloads, Entpacken und Core-Sicherungen benötigt. "
                      f"{amount(free)} frei."))
        if needed > free:
            self._label(t(*_ERRORS["space"]), True)
            self._button(t("Back", "Zurück"), self.back)
            self._show()
            return
        self._label(t("Nightlies are test builds. Imported cores with unknown dates may be newer.",
                      "Nightlys sind Testversionen. Importierte Kerne ohne bekanntes Datum können neuer sein."), True)
        self._label(t("Press B to stop. Finished updates stay installed.",
                      "Mit B abbrechen. Abgeschlossene Updates bleiben installiert."))
        self._button(t("Cancel", "Abbrechen"), self.back)
        self._button(t("Download and install", "Herunterladen und installieren"), lambda: self._start("batch", rows))
        self._show()

    def _retry(self, rows):
        self.pending = {row.id: row.sha256 for row in rows}
        self._start("check")

    def _result(self, rows, result):
        t = self._t
        skipped = sum(r.changed and not core_updates.batch_candidates((r,)) for r in self.rows)
        self.rows = []
        self.checked = False
        self._page(t("Core updates", "Core-Updates"), lambda: self._start("local"))
        done, failed = len(result.updated), len(result.failures)
        left = len(rows) - done - failed
        self._label(t(f"{done} installed   ·   {failed} failed   ·   {left} pending",
                      f"{done} installiert   ·   {failed} fehlgeschlagen   ·   {left} ausstehend"))
        if skipped and not self.pending:
            self._label(t(f"Skipped before download: {skipped} held, rolled back or older builds.",
                          f"Vor dem Download übersprungen: {skipped} festgehaltene, zurückgesetzte oder ältere Versionen."))
        if result.stopped:
            self._label(t(*_ERRORS.get(result.stopped, _ERRORS["failed"])), True)
        names = {r.id: _name(r) for r in rows}
        if failed:
            for key, reason in result.failures[:3]:
                self._label(names[key] + "  ·  " + t(*_ERRORS.get(reason, _ERRORS["failed"])), True)
            if failed > 3:
                self._label(t(f"Plus {failed - 3} more.", f"Und {failed - 3} weitere."))
        self._button(t("Back", "Zurück"), self.back)
        if failed or left:
            remaining = [row for row in rows if row.id not in result.updated]
            self._button(t("Recheck pending updates", "Offene Updates erneut prüfen"), lambda: self._retry(remaining))
        self._show()

    def _details(self, row, mode, index):
        t = self._t
        self.list_focus[mode] = row.id
        self._page(_name(row), lambda: self._list(mode, index))
        if row.systems:
            self._label(t("Affected systems", "Betroffene Systeme") + "  ·  " + ", ".join(row.systems))
        if row.installed_date:
            self._label(t("Installed nightly", "Installiertes Nightly") + "  ·  " + row.installed_date)
        if row.installed_at:
            stamp = datetime.fromtimestamp(row.installed_at)
            self._label(t("Last installed", "Zuletzt installiert") + stamp.strftime("  ·  %Y-%m-%d %H:%M"))
        if not row.installed_date:
            self._label(t("Installed build date unknown", "Datum der installierten Version unbekannt"))
        if row.backup:
            self._label(t("Previous version", "Vorherige Version") + "  ·  " +
                        (row.previous_date or t("Date unknown", "Datum unbekannt")))
        if mode == "backups":
            self._label(t("Restore the previous core? The current build becomes the backup and is skipped by Update all.",
                          "Vorherigen Kern wiederherstellen? Der aktuelle Build wird gesichert und bei Sammelupdates übersprungen."))
            self._button(t("Cancel", "Abbrechen"), self.back)
            self._button(t("Restore core", "Kern wiederherstellen"), lambda: self._start("restore", row))
        elif row.pinned:
            self._label(t("This version is held. Release it to allow updates.",
                          "Diese Version wird festgehalten. Gib sie für Updates wieder frei."))
            self._button(t("Back", "Zurück"), self.back)
        elif self.checked and row.changed:
            if row.skipped:
                self._label(t("Skipped after a restore. You can still install it individually.",
                              "Nach Wiederherstellung übersprungen. Eine Einzelinstallation bleibt möglich."))
            elif row.date < row.installed_date:
                self._label(t("This build is older than the installed version.",
                              "Diese Version ist älter als die installierte."), True)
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
        if mode != "backups":
            label = (t("Allow updates", "Updates wieder zulassen") if row.pinned
                     else t("Keep this version", "Diese Version festhalten"))
            self._button(label, lambda: self._start("pin", row, mode))
        self._show()

    def _start(self, action, row=None, message=""):
        if self.cancel:
            return
        t = self._t
        titles = {"batch": t("Preparing core updates", "Core-Updates werden vorbereitet"),
                  "adopt": t("Copying cores", "Kerne werden kopiert"),
                  "pin": t("Saving selection", "Auswahl wird gespeichert"),
                  "local": t("Reading installed cores", "Installierte Kerne werden gelesen"),
                  "check": t("Checking with Libretro", "Vergleich mit Libretro"),
                  "update": t("Installing core", "Kern wird installiert"),
                  "restore": t("Restoring core", "Kern wird wiederhergestellt")}
        self.current = ""
        self._page(_name(row) if row and action not in ("batch", "adopt") else self.heading, self._cancel)
        self.cancel = threading.Event()
        self.percent = 0
        self.status = self._label(titles[action])
        self.progress = self.Gtk.ProgressBar()
        self.body.pack_start(self.progress, False, False, 0)
        self._button(t("Cancel", "Abbrechen"), self._cancel)
        self._show()

        def progress(value):
            self.percent = value

        def batch_progress(index, total, current, value):
            self.current = t(f"Core {index} of {total}", f"Kern {index} von {total}") + "  ·  " + _name(current)
            self.percent = ((index - 1) * 100 + value) / total

        def worker():
            options = {"cancel": self.cancel.is_set, "progress": progress, "config_path": self.config_path}
            config = self.config_path or self.paths.config / "embercade.toml"
            offers = None
            try:
                if action == "adopt":
                    rows = core_adoption.adopt(config, row, cancel=self.cancel.is_set, progress=batch_progress)
                elif action == "batch":
                    options["progress"] = batch_progress
                    rows = core_updates.update_all(self.paths, row, **options)
                elif action == "pin":
                    core_updates.set_pinned(self.paths, row, not row.pinned, cancel=self.cancel.is_set,
                                            config_path=self.config_path)
                    rows = None
                elif action in ("local", "check"):
                    offers = core_adoption.preview(config, cancel=self.cancel.is_set, expected_paths=self.paths)
                    rows = core_updates.scan(self.paths, online=action == "check", reconcile=action == "check", **options)
                else:
                    method = core_updates.update if action == "update" else core_updates.restore
                    method(self.paths, row, **options)
                    rows = None
            except core_updates.CoreUpdateError as error:
                self.GLib.idle_add(self._finish, action, row, None, message, error.code)
            except Exception:
                self.GLib.idle_add(self._finish, action, row, None, message, "failed")
            else:
                self.GLib.idle_add(self._finish, action, row, rows, message, "", offers)

        threading.Thread(target=worker, daemon=True).start()

    def _finish(self, action, selected, rows, message, error, offers=None):
        self.cancel = None
        if self.closing:
            self._close()
            return
        if offers is not None:
            self.offers = offers
        if action == "adopt":
            self.rows, self.offers, self.checked = [], (), False
            if rows is not None:
                done, total = len(rows.installed), len(selected)
                message = self._t(f"Imported {done} of {total}.", f"{done} von {total} übernommen.")
                error = rows.stopped or (rows.failures[0][1] if rows.failures else "")
            if error:
                message += " " + self._t(*_ERRORS.get(error, _ERRORS["failed"]))
            self._start("local", message=message.strip())
            return
        if action == "batch":
            self._result(selected, core_updates.BatchResult(stopped=error) if error else rows)
            return
        if action == "pin":
            if error:
                self.checked = False
                self._start("local", message=self._t(*_ERRORS.get(error, _ERRORS["failed"])))
            else:
                self.rows = [replace(r, pinned=not r.pinned, pending=False) if r.id == selected.id else r
                             for r in self.rows]
                if message == "changes":
                    eligible = [r for r in core_updates.batch_candidates(self.rows)
                                if not self.pending or r.id in self.pending]
                    # The pinned row vanished. Prefer a neighbour over the
                    # batch button, even if the button itself has disappeared.
                    position = next((i for i, r in enumerate(eligible) if _order(r) > _order(selected)), -1)
                    self._list(message, selected=eligible[position].id if eligible else None)
                else:
                    self._list(message, selected=selected.id)
            return
        if error:
            reason = self._t(*_ERRORS.get(error, _ERRORS["failed"]))
            if action == "check" and self.pending:
                self.checked = False
                self.pending.clear()
                self._start("local", message=reason)
                return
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
            if self.checked and self.pending:
                self.pending = {r.id: r.sha256 for r in core_updates.batch_candidates(self.rows)
                                if self.pending.get(r.id) == r.sha256}
                if not self.pending:
                    self._home(self._t("No updates pending for these cores.", "Für diese Kerne sind keine Updates mehr offen."))
                    return
            if self.checked and core_updates.batch_candidates(self.rows):
                self._list("changes")
            else:
                if self.checked:
                    message = self._t("No updates available for this selection.",
                                      "Für diese Auswahl sind keine Updates verfügbar.")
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
            if self.current and not self.cancel.is_set():
                self.status.set_text(self.current)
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
