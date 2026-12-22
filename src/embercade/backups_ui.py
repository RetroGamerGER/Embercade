"""Backup page for the existing bilingual GTK settings editor."""
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from embercade import backups
from embercade.paths import EmbercadePaths
from embercade.runtime import load_config


_SCOPES = {"all": "Saves and settings", "settings": "Emulator settings",
           "saves": "Saved games", "xbox360": "Xbox 360", "shadps4": "shadPS4"}
_REASONS = {"manual": "Manual backup", "switch": "Before switching", "update": "Before update",
            "safety": "Before restore", "scheduled": "Scheduled", "core": "Before core updates"}
_SCHEDULES = {"off": "Disabled", "daily": "Daily", "weekly": "Weekly", "core": "Before core updates"}


def _size(n):
    if n < 1024**2:
        return f"{max(1, round(n / 1024))} KiB"
    return f"{n / 1024**2:.1f} MiB" if n < 1024**3 else f"{n / 1024**3:.1f} GiB"


class BackupPage:
    def __init__(self, wizard):
        self.wizard = wizard
        self.view = "home"
        self.paths = EmbercadePaths.from_environment(config=load_config(wizard.state.config_path))

    def show(self, view="home", focus=0):
        self.view = view
        self.wizard._render()
        if focus and focus < len(self.wizard.focusables):
            self.wizard.focusables[focus].grab_focus()

    def back(self):
        if self.view == "home":
            return False
        self.show(focus={"restore": 1, "options": 2}.get(self.view, 0))
        return True

    def _caption(self, item):
        tr = self.wizard._t
        stamp = datetime.fromtimestamp(item.created / 1e9).strftime("%Y-%m-%d  %H:%M:%S")
        parts = [stamp, tr(_SCOPES[item.scope]), tr(_REASONS[item.reason])]
        # A shared-data index size is not the size of the saved files.
        if item.reason not in ("scheduled", "core"):
            parts.append(_size(item.size))
        return "  ·  ".join(parts)

    def render(self):
        ui = self.wizard
        try:
            self.policy = backups.preferences(self.paths)
        except backups.FAILURES:
            self.policy = backups.Preferences()
            ui._label("Backup preferences could not be read. Check the options and save them again.")
        if self.view == "options":
            self._options()
        elif self.view == "create":
            ui._label("Choose what to back up.", title=True)
            ui._label("Saves include both Xenia versions. Emulator settings include game choices. "
                      "ROMs, BIOS folders and Embercade account files are excluded.", muted=True)
            for scope in backups.MANUAL:
                ui._button(_SCOPES[scope], lambda name=scope: self._create(name))
        else:
            try:
                items = backups.snapshots(self.paths)
            except backups.FAILURES:
                items = None
                ui._label("The backup folder is unavailable. Reconnect the drive or change the folder in Backup options.")
            if self.view == "restore":
                ui._label("Choose a backup to restore.", title=True)
                if items == []:
                    ui._label("No backups in this folder yet.")
                for item in items or []:
                    ui._button(self._caption(item), lambda choice=item: self._restore(choice))
            else:
                if items:
                    ui._label(ui._t("Latest backup · {info}", info=self._caption(items[0])))
                elif items == []:
                    ui._label("No backups in this folder yet.")
                if self.policy.schedule in ("daily", "weekly") and backups.schedule_failed(self.paths):
                    ui._label("Scheduled backup failed. Check the drive and free space. Embercade will retry on exit.")
                ui._button("Create backup", lambda: self.show("create")).get_style_context().add_class("primary")
                ui._button("Restore backup", lambda: self.show("restore"))
                ui._button("Backup options", lambda: self.show("options"))
                status = ui._t("Enabled") if self.policy.automatic else ui._t("Disabled")
                ui._label(ui._t("Before emulator updates · {status}", status=status), muted=True)
                if self.policy.schedule != "off":
                    ui._label(self._schedule_label(self.policy.schedule), muted=True)
                ui._label(ui._t("Backup folder · {folder}", folder=backups.destination(self.paths, self.policy)),
                          muted=True)
        ui._button("Back", ui._back)

    def _schedule_label(self, value):
        return self.wizard._t("Automatic save backups · {schedule}", schedule=self.wizard._t(_SCHEDULES[value]))

    def _options(self):
        ui, policy = self.wizard, self.policy
        self.auto = ui.Gtk.CheckButton(label=ui._t("Back up saves and settings before emulator updates"))
        self.auto.set_active(policy.automatic)
        ui.root.pack_start(self.auto, False, False, 0)
        ui.focusables.append(self.auto)
        self.count = ui.Gtk.ComboBoxText()
        for limit in backups.LIMITS:
            self.count.append(str(limit), ui._t("Keep {count} backups per type", count=limit))
        self.count.set_active_id(str(policy.keep))
        ui.root.pack_start(self.count, False, False, 0)
        ui.focusables.append(self.count)
        self.schedule = ui.Gtk.ComboBoxText()
        for value in backups.SCHEDULES:
            self.schedule.append(value, self._schedule_label(value))
        self.schedule.set_active_id(policy.schedule)
        ui.root.pack_start(self.schedule, False, False, 0)
        ui.focusables.append(self.schedule)
        ui._label("Daily and weekly backups run on normal exit when due. Only changed saves are copied.", muted=True)
        self.folder = ui._field("Storage location", str(policy.directory or ""), directory=True)
        self.folder.set_placeholder_text(ui._t("Default Embercade folder"))
        ui._button("Use default folder", lambda: self.folder.set_text(""))
        ui._label("Use a trusted folder outside your game and BIOS folders. Backups are unencrypted. "
                  "To move automatic backups, copy the entire folder.", muted=True)
        ui._button("Save and return", self._save_options)

    def _save_options(self):
        value = self.folder.get_text()
        policy = replace(self.policy, directory=Path(value) if value else None, automatic=self.auto.get_active(),
                         keep=int(self.count.get_active_id()), schedule=self.schedule.get_active_id())
        self._job(lambda: backups.save_preferences(self.paths, policy), lambda _: self.show(focus=2))

    def _create(self, scope):
        def done(item):
            self.show()
            if item is None:
                self.wizard._message("Nothing to back up", "This selection contains no eligible files yet.")
            else:
                self.wizard._message("Backup verified", self._caption(item))
        self._job(lambda: backups.create(self.paths, scope), done)

    def _restore(self, item):
        ui = self.wizard
        if not ui._question("Restore this backup?", self._caption(item) + "\n\n" + ui._t(
                "Embercade will first back up the current files, then replace matching files. "
                "Other files stay in place. Only restore trusted backups.")):
            return

        def done(safety):
            self.show(focus=1)
            ui._message("Backup restored", ui._t("Previous files saved · {info}", info=self._caption(safety))
                        if safety else "No previous files needed a safety copy.")
        self._job(lambda: backups.restore(self.paths, item), done)

    def _job(self, action, success):
        def run():
            try:
                return True, action()
            except backups.FAILURES:
                return False, None

        def completed(result):
            if result[0]:
                success(result[1])
            else:
                self.wizard._message("Backup action unavailable",
                                     "Close other games and settings. Check the backup folder, file permissions, "
                                     "available space and backup integrity.", error=True)

        self.wizard._run_job(run, completed)
