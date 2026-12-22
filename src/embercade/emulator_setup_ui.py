"""Controller-first emulator setup shared by first run, downloads and individual editors."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from embercade import emulator_setup as setup, wizard_sections as sections
from embercade.emulator_release import Interrupted, NetworkError, RateLimited
from embercade.first_run import FirstRunError, read_state
from embercade.setup_flow import SetupDraft, SetupError


class EmulatorPage:
    def __init__(self, wizard):
        self.ui = wizard
        self.path = wizard.state.config_path
        self.local = {}
        self.checked = {}
        self.collection = None

    def offer_download(self, section):
        self.original = self.ui._original
        if sections.download_available(self.path, self.original, section):
            self.ui._button("Download and install", lambda: self.start([setup.Selection(section)]))
            self.ui._label("Check the GitHub version and download size before confirming.", muted=True)

    def render(self):
        ui = self.ui
        try:
            self.original = SetupDraft.read(self.path).original
            available = {section for section in sections.PROVIDERS
                         if sections.download_available(self.path, self.original, section)}
        except (ValueError, SetupError, OSError):
            available = set()
        report = ui.last_report or {}
        suggested = setup.recommendations(report, available)
        if self.collection != ui.roms:
            self.checked.clear()
            self.collection = ui.roms
        if available:
            if ui.section:
                ui._label("Select GitHub downloads or use your own files. Review versions and sizes before installing.")
            else:
                ui._label("Select a GitHub download or use your own file. You can also install later in Updates & Downloads.")
        else:
            ui._label("Existing programs are kept. Manage them in Change Setup or Updates & Downloads.")
        self.toggles = {}
        for section, name in setup.NAMES.items():
            system = "PlayStation 4" if section == "shadps4" else "Xbox 360"
            title = f"{name}  ·  {system}"
            if section not in available:
                self.local.pop(section, None)
                self.checked.pop(section, None)
                status = "Already installed" if report.get(section) in setup.READY else "Check in Change Setup"
                ui._label(f"{title}  ·  {ui._t(status)}", muted=True)
                continue
            # The direct editor first opens while the local collection check is pending.
            if not ui.section or ui.last_report is not None:
                self.checked.setdefault(section, section in suggested)
            row = ui.Gtk.Box(orientation=ui.Gtk.Orientation.HORIZONTAL, spacing=12)
            toggle = ui.Gtk.CheckButton()
            toggle.get_style_context().add_class("emulator")
            label = ui.Gtk.Label()
            label.set_xalign(0)
            label.set_line_wrap(True)
            label.set_max_width_chars(55)
            toggle.add(label)
            toggle.set_active(self.checked.get(section, False))
            toggle.connect("toggled", self._changed, section)
            self.toggles[section] = toggle
            row.pack_start(toggle, True, True, 0)
            ui.focusables.append(toggle)
            button = ui.Gtk.Button()
            button.connect("clicked", self._choose, section)
            row.pack_start(button, False, False, 0)
            ui.focusables.append(button)
            ui.root.pack_start(row, False, False, 0)
            if section in self.local:
                caption, action = "Own file", "Use GitHub"
            else:
                caption = "Recommended" if section in suggested else "Optional"
                action = "Use own file"
            label.set_text(f"{title}  ·  {ui._t(caption)}")
            button.set_label(ui._t(action))
        ui._label("Edge and Canary share your Xbox 360 profiles and saves.", muted=True)
        if available:
            self.install_button = ui._button("Install selected emulators", self._install_selected)
        self.proceed_button = None if ui.section else ui._button("Continue", self.proceed)
        self.back_button = ui._button("Back", ui._back)
        self._refresh()

    def _refresh(self):
        selected = any(self.checked.get(key) for key in self.toggles)
        if self.toggles:
            self.install_button.set_sensitive(selected)
            style = self.install_button.get_style_context()
            (style.add_class if selected else style.remove_class)("primary")
            controls = self.ui.focusables
            if selected and self.install_button not in controls:
                controls.insert(controls.index(self.proceed_button or self.back_button), self.install_button)
            elif not selected and self.install_button in controls:
                controls.remove(self.install_button)
        if self.proceed_button is None:
            return
        self.proceed_button.set_label(self.ui._t("Skip for now" if selected else "Continue"))
        style = self.proceed_button.get_style_context()
        (style.remove_class if selected else style.add_class)("primary")

    def _changed(self, toggle, section):
        self.checked[section] = toggle.get_active()
        self._refresh()

    def _choose(self, button, section):
        ui = self.ui
        if section in self.local:
            del self.local[section]
            self.checked[section] = False
        else:
            entry = ui.Gtk.Entry()
            entry.browse_button = button
            ui._choose_directory(entry, file=True)
            if not entry.get_text() or ui.closed:
                return
            self.local[section] = Path(entry.get_text())
            self.checked[section] = True
        ui._render()
        if section in self.toggles:
            self.toggles[section].grab_focus()

    def proceed(self):
        self.ui._go("host")

    def _install_selected(self):
        self.start([setup.Selection(k, self.local.get(k)) for k in self.toggles if self.checked.get(k)])

    def start(self, selected):
        if not selected or self.ui.busy:
            return
        if not all(sections.download_available(self.path, self.original, item.section) for item in selected):
            self.ui._message("Setup needs attention",
                             "Settings changed while this page was open. Reopen it and try again.", error=True)
            return
        if all(item.local for item in selected):
            self._confirm([setup.Confirmed(item, None) for item in selected])
            return

        try:
            sections.require_download_tools()
        except sections.SectionError as error:
            self.ui._message("Setup needs attention", self.ui._t(str(error)), error=True)
            return

        def lookup(task):
            result = []
            for item in selected:
                task.current = item.name
                result.append(setup.Confirmed(item, item.preview(task.cancelled.is_set)))
            return result

        Transfer(self.ui, "Checking GitHub versions…").run(lookup, self._confirm)

    def _size(self, size):
        value = f"{size / 1_000_000:.1f}"
        return (value.replace(".", ",") if self.ui.language == "de" else value) + " MB"

    def _confirm(self, choices):
        ui = self.ui
        lines = []
        total = 0
        for item in choices:
            release = item.release
            if release:
                total += release.size
                detail = f"{release.tag}  ·  {self._size(release.size)}"
            else:
                detail = str(item.selection.local)
            lines.append(f"{item.selection.name}  ·  {detail}")
        if total:
            lines.append(ui._t("Total from GitHub · {size}", size=self._size(total)))
        if any(item.selection.local for item in choices):
            lines.append(ui._t("Only install files you trust. Your originals are kept."))
        if not ui._question("Install these emulators?", "\n".join(lines)):
            return
        try:
            temp = TemporaryDirectory(prefix="embercade-setup-")
        except OSError:
            ui._message("Setup needs attention", "Check folder permissions and available disk space.", error=True)
            return

        def prepare(task):
            prepared = []
            for item in choices:
                task.current = item.selection.name
                task.size = item.release.size if item.release else 0
                task.received = 0
                source = item.prepare(Path(temp.name), task.progress, task.cancelled.is_set)
                prepared.append((item, source))
            return prepared

        def apply(prepared):
            def install():
                with temp:
                    return setup.install(self.path, self.original, prepared, first_run=not ui.section)
            ui._run_job(install, self._installed)

        if total:
            Transfer(ui, "Downloading and verifying…").run(prepare, apply, temp.cleanup)
        else:
            apply([(item, item.selection.local) for item in choices])

    def _installed(self, results):
        ui = self.ui
        lines = []
        for section, error in results.items():
            if error is None:
                status = ui._t("Installed")
            elif isinstance(error, sections.SectionError):
                status = ui._t(str(error))
            else:
                status = ui._t("Check the file, permissions and free space.")
            lines.append(f"{setup.NAMES[section]}  ·  {status}")
        failed = any(results.values())
        ui._message("Setup needs attention" if failed else "Installation complete", "\n".join(lines), error=failed)
        if ui.section:
            if not failed:
                ui._section_done()
            elif ui.section == "emulator-downloads":
                # Each install commits separately. Refresh the snapshot and only
                # offer still-missing programs for retry after a partial success.
                for section, error in results.items():
                    if error is None:
                        ui.section_saved = True
                        if ui.last_report is not None:
                            ui.last_report[section] = "MANAGED"
                ui._render()
            return
        # Do not keep an old download action live if the subsequent host probe fails.
        try:
            ui.state = read_state(self.path)
        except FirstRunError:
            ui._message("Setup needs attention",
                        "Your settings file could not be read. It has not been changed. Please check it or use terminal setup.",
                        error=True)
            ui._render()
            return
        ui._go("emulators" if failed else "host")
        ui._run("host-status", ui._refresh_page)


class Transfer:
    """Let B cancel metadata or staging. Only the GTK thread can start activation."""

    def __init__(self, ui, title):
        self.ui = ui
        self.current = ""
        self.received = self.size = 0
        self.cancelled = Event()
        self.dialog = ui.Gtk.Dialog(title=ui._t(title), transient_for=ui.window, modal=True,
                                    destroy_with_parent=True)
        self.dialog.set_default_size(420, -1)
        box = self.dialog.get_content_area()
        box.set_border_width(18)
        box.set_spacing(12)
        box.add(ui.Gtk.Label(label=ui._t(title)))
        self.label = ui.Gtk.Label()
        box.add(self.label)
        self.bar = ui.Gtk.ProgressBar()
        box.add(self.bar)
        self.cancel = self.dialog.add_button(ui._t("Cancel"), ui.Gtk.ResponseType.CANCEL)
        self.dialog.connect("response", self._cancel)
        self.dialog.connect("delete-event", self._cancel)

    def _cancel(self, *_):
        self.cancelled.set()
        self.cancel.set_sensitive(False)
        self.label.set_text(self.ui._t("Cancelling…"))
        return True

    def progress(self, received):
        self.received = received

    def _tick(self):
        if not self.cancelled.is_set():
            size = self.size
            text = self.current
            if size:
                fraction = min(self.received / size, 1)
                self.bar.set_fraction(fraction)
                text += f"  ·  {fraction:.0%}"
            else:
                self.bar.pulse()
            self.label.set_text(text)
        return True

    def run(self, action, callback, cleanup=None, *, report_cancel=False):
        ui = self.ui
        ui.message_dialog = self.dialog
        self.dialog.show_all()
        self.cancel.grab_focus()
        timer = ui.GLib.timeout_add(100, self._tick)

        def worker():
            try:
                return action(self), None
            except (Interrupted, NetworkError, ValueError, RuntimeError, OSError) as error:
                return None, error

        def finish(result):
            ui.GLib.source_remove(timer)
            ui.message_dialog = None
            self.dialog.destroy()
            value, error = result
            # A core batch may already have activated some of its files.
            if (report_cancel or not self.cancelled.is_set()) and error is None:
                callback(value)
                return
            if cleanup:
                cleanup()
            if self.cancelled.is_set() or isinstance(error, Interrupted):
                return
            if isinstance(error, RateLimited):
                message = "GitHub is limiting requests. Try again later or use your own file."
            elif isinstance(error, NetworkError):
                message = "GitHub is unavailable. Check your connection, use your own file or try again later."
            elif isinstance(error, OSError):
                message = "Check folder permissions and available disk space."
            else:
                message = "The release or download could not be verified. No emulator was installed."
            ui._message("Download unavailable", f"{self.current}\n{ui._t(message)}", error=True)

        ui._run_job(worker, finish)
