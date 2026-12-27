"""Backup page for the existing bilingual GTK settings editor."""
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from embercade import backups, game_saves
from embercade.paths import EmbercadePaths
from embercade.runtime import load_config


_SCOPES = {"all": "Saves and settings", "settings": "Emulator settings",
           "saves": "Saved games", "xbox360": "Xbox 360", "shadps4": "shadPS4"}
_REASONS = {"manual": "Manual backup", "game": "Game backup", "scheduled": "Scheduled", "update": "Before update",
            "core": "Before core updates", "switch": "Before switching",
            "safety": "Before restore", "selection": "Before selective restore"}
_SCHEDULES = {"off": "Disabled", "daily": "Daily", "weekly": "Weekly", "core": "Before core updates"}
_ROWS = 12


def _size(n):
    if n < 1024:
        return f"{n} B"
    if n < 1024**2:
        return f"{round(n / 1024)} KiB"
    return f"{n / 1024**2:.1f} MiB" if n < 1024**3 else f"{n / 1024**3:.1f} GiB"


def _display(name):
    # Keep control characters out of the list and the confirmation dialog.
    return "".join(c if c.isprintable() else f"\\u{ord(c):04x}" for c in name)


def _groups(files, prefix):
    """Split large folders into alphabetic ranges before creating GTK buttons."""
    groups = {}
    for saved in files:
        child = saved.path[len(prefix):].split("/", 1)[0]
        groups.setdefault(child, []).append(saved)
    keys = sorted(groups, key=lambda value: (value.casefold(), value))
    if len(keys) <= _ROWS:
        for child in keys:
            yield child, groups[child], False
    else:
        step = (len(keys) + _ROWS - 1) // _ROWS
        for start in range(0, len(keys), step):
            part = keys[start:start + step]
            if len(part) == 1:
                yield part[0], groups[part[0]], False
            else:
                yield (part[0] + " … " + part[-1], [save for key in part for save in groups[key]], True)


class BackupPage:
    def __init__(self, wizard):
        self.wizard = wizard
        self.view = "home"
        self.game = getattr(wizard, "game", None)
        self.overview = None
        self.loading = False
        self.unavailable = False
        self.trail = []
        self.reason = None
        self.reasons = ()
        self.paths = EmbercadePaths.from_environment(config=load_config(wizard.state.config_path))

    def show(self, view="home", focus=0):
        if view == "home":
            self.reason = None
        self.view = view
        self.wizard._render()
        if focus and focus < len(self.wizard.focusables):
            self.wizard.focusables[focus].grab_focus()

    def back(self):
        if self.view == "home":
            return False
        if self.view == "saves":
            if self.trail:
                self.save_group, focus = self.trail.pop()
                self.show("saves", focus)
            else:
                self.save_group = None
                self.show("restore", self.restore_focus)
            return True
        self.show(focus={"restore": 1, "options": 2}.get(self.view, 0))
        return True

    def filter_by_reason(self, direction):
        if self.view != "restore" or not self.reasons:
            return False
        index = (self.reasons.index(self.reason) + direction) % len(self.reasons)
        self.reason = self.reasons[index]
        self.show("restore")
        return True

    def _caption(self, item, files=None):
        tr = self.wizard._t
        stamp = datetime.fromtimestamp(item.created / 1e9).strftime("%Y-%m-%d  %H:%M:%S")
        parts = [stamp, tr(_SCOPES[item.scope]), tr(_REASONS[item.reason])]
        # A shared-data index size is not the size of the saved files.
        if item.reason not in ("scheduled", "core"):
            parts.append(_size(item.size))
        elif files is not None:
            parts.append(_size(sum(file.size for file in files)))
        return "  ·  ".join(parts)

    def render(self):
        ui = self.wizard
        if self.game:
            self._game()
            ui._button("Back", ui._back)
            return
        try:
            self.policy = backups.preferences(self.paths)
        except backups.FAILURES:
            self.policy = backups.Preferences()
            ui._label("Backup preferences could not be read. Check the options and save them again.")
        if self.view == "options":
            self._options()
        elif self.view == "saves":
            self._saves()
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
                available = {item.reason for item in items or []}
                self.reasons = (None, *(key for key in _REASONS if key in available)) if len(available) > 1 else ()
                if self.reason not in self.reasons:
                    self.reason = None
                if self.reasons:
                    label = ui._t(_REASONS.get(self.reason, "All backups"))
                    ui._label(ui._t("←  Filter  ·  {reason}  →", reason=label), muted=True)
                matches = (item for item in items or [] if not self.reason or item.reason == self.reason)
                for index, item in enumerate(matches):
                    self._row(self._caption(item), lambda choice=item, focus=index: self._open(choice, focus))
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

    def _load_game(self):
        ui = self.wizard
        if ui.closed:
            return False

        def load():
            try:
                return game_saves.overview(self.paths, self.game)
            except backups.FAILURES:
                return None

        def done(result):
            self.loading = False
            self.unavailable = result is None
            self.overview = result
            self.show()

        ui._run_job(load, done)
        return False

    def _game(self):
        from gi.repository import Pango
        ui = self.wizard
        # A filename can happen to be an interface string. Never translate it.
        title = ui._label("", title=True)
        title.set_text(_display(self.game.stem))
        title.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        if self.unavailable:
            ui._label("This save cannot be matched safely. Check for duplicate game names or use Backups.")
            return
        if self.overview is None:
            if not self.loading:
                self.loading = True
                ui.GLib.idle_add(self._load_game)
            return
        overview = self.overview
        if overview.modified is None:
            ui._label("No matching save yet.")
        else:
            stamp = datetime.fromtimestamp(overview.modified).strftime("%Y-%m-%d  %H:%M:%S")
            ui._label(ui._t("Last changed · {date} · {size}", date=stamp, size=_size(overview.size)))
            ui._button("Back up this game", self._save_game).get_style_context().add_class("primary")
        if overview.incomplete:
            ui._label("Some backups could not be read. Check your backup drive.")
        if overview.copies:
            ui._label("Choose a backup to restore.", muted=True)
            for copy in overview.copies:
                stamp = datetime.fromtimestamp(copy.item.created / 1e9).strftime("%Y-%m-%d  %H:%M:%S")
                self._row(stamp + "  ·  " + ui._t(_REASONS[copy.item.reason]),
                          lambda selected=copy: self._restore_game(selected))
        elif not overview.incomplete:
            ui._label("No backups for this game yet.", muted=True)

    def _save_game(self):
        def done(item):
            self.overview = None
            if item is None:
                self.wizard._message("Nothing to back up", "This selection contains no eligible files yet.")
            else:
                self.wizard._message("Backup verified", self._caption(item))
            self.show()
        self._job(lambda: game_saves.create(self.paths, self.game), done)

    def _restore_game(self, copy):
        ui = self.wizard
        body = _display(self.game.stem) + "\n" + self._caption(copy.item) + "\n\n" + ui._t(
            "Only this game's matching save files will be replaced. Embercade will back up the current files first.")
        if not ui._question("Restore this game's save?", body):
            return

        def done(safety):
            self.overview = None
            ui._message("Backup restored", ui._t("Previous files saved · {info}", info=self._caption(safety))
                        if safety else "No previous files needed a safety copy.")
            self.show()
        self._job(lambda: game_saves.restore(self.paths, self.game, copy), done)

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

    def _row(self, text, action):
        from gi.repository import Pango
        label = self.wizard._button(text, action).get_child()
        label.set_xalign(0)
        label.set_line_wrap(True)
        label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_max_width_chars(72)

    def _open(self, item, focus):
        if item.scope == "settings":
            self._restore(item)
            return

        def loaded(contents):
            files, settings = contents
            if not files:
                self._restore(item)
            elif len(files) == 1 and not settings:
                name = _display(files[0].path) + "  ·  " + _size(files[0].size)
                self._restore(item, files if item.reason in ("selection", "game") else None, name)
            else:
                self.item = item
                self.caption = self._caption(item, files)
                self.restore_focus = focus
                self.trail.clear()
                self.save_group = ("", files, False)
                self.show("saves")
        self._job(lambda: backups.browse(self.paths, item), loaded)

    def _enter(self, folder, focus):
        self.trail.append((self.save_group, focus))
        self.save_group = folder
        self.show("saves")

    def _saves(self):
        ui = self.wizard
        prefix, files, subset = self.save_group
        ui._label("Choose a system, folder or save.", title=True)
        ui._label(self.caption, muted=True)
        if prefix:
            from gi.repository import Pango
            ui._label(_display(prefix.rstrip("/"))).set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        if not subset:
            if prefix:
                name = _display(prefix.rstrip("/"))
                self._row(ui._t("Restore folder · {count} files", count=len(files)),
                          lambda: self._restore(self.item, files, name))
            else:
                self._row("Restore entire backup", lambda: self._restore(self.item))
        for child, group, bucket in _groups(files, prefix):
            size = _size(sum(file.size for file in group))
            if len(group) == 1:
                full = _display(group[0].path)
                text = _display(group[0].path[len(prefix):]) + "  ·  " + size
                self._row(text, lambda saved=group, name=full: self._restore(self.item, saved, name))
            else:
                name = _SCOPES[child] if not prefix and child in ("xbox360", "shadps4") else child
                text = ui._t("{name}  ·  {count} files  ·  {size}  ›", name=_display(name),
                             count=len(group), size=size)
                folder = (prefix if bucket else prefix + child + "/", group, bucket)
                self._row(text, lambda choice=folder, focus=len(ui.focusables): self._enter(choice, focus))

    def _restore(self, item, files=None, name=""):
        ui = self.wizard
        title = "Restore this backup?"
        body = self.caption if self.view == "saves" else self._caption(item)
        selection = None
        if files is not None:
            title = "Restore selected saves?"
            selection = {file.path for file in files}
            body += "\n" + ui._t("Selected files · {count} · {size}", count=len(files),
                                 size=_size(sum(file.size for file in files)))
        if name:
            body += "\n" + name + "\n\n" + ui._t("A memory card file may contain saves for several games.")
        if not ui._question(title, body + "\n\n" + ui._t(
                "Embercade will first back up the current files, then replace matching files. "
                "Other files stay in place. Only restore trusted backups.")):
            return

        def done(safety):
            self.save_group = None
            self.trail.clear()
            self.show(focus=1)
            ui._message("Backup restored", ui._t("Previous files saved · {info}", info=self._caption(safety))
                        if safety else "No previous files needed a safety copy.")
        self._job(lambda: backups.restore(self.paths, item, saves=selection), done)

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
