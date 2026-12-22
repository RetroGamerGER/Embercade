"""One optional controller page shared by setup and the system check's core editor."""
from __future__ import annotations

from embercade import core_install
from embercade.core_release import CoreUpdateError
from embercade.core_updates_ui import _ERRORS, _name
from embercade.emulator_setup_ui import Transfer
from embercade.first_run import FirstRunError, read_state


class CorePage:
    def __init__(self, wizard):
        self.ui = wizard
        self.path = wizard.state.config_path
        self.all_systems = False
        self.offers = ()
        self.entry = ""

    def start(self, include_empty=False):
        ui = self.ui
        if ui.busy:
            return
        if ui.section == "cores" and ui.core_page is None:
            self.entry = ui.section_entries["cores"].get_text()

        def request(task):
            try:
                return core_install.preview(self.path, include_empty=include_empty, cancel=task.cancelled.is_set)
            except CoreUpdateError as error:
                return error

        def ready(offers):
            if isinstance(offers, CoreUpdateError):
                ui._message("Download unavailable", self._error(offers.code), error=True)
                return
            self.offers = offers
            self.all_systems = include_empty
            ui.core_page = self
            ui._render()

        Transfer(ui, "Checking Libretro cores…").run(request, ready)

    def back(self):
        ui = self.ui
        ui.core_page = None
        ui._render()
        if ui.section == "cores":
            ui.section_entries["cores"].set_text(self.entry)

    def render(self):
        ui = self.ui
        if not self.offers:
            ui._label("No missing cores suitable for download were found. Existing files and overrides are kept.")
        else:
            ui._label("Libretro Nightlies are test builds. Select the missing cores to install. Existing files are kept.")
        # Adding systems without games should not undo the current selection.
        checked = {(row.id, row.build) for row, button in getattr(self, "toggles", {}).items()
                   if button.get_active()}
        self.toggles = {}
        self.install_button = None
        if any(offer.build for offer in self.offers):
            self.install_button = ui._button("Install missing cores", self._confirm)
        for offer in self.offers:
            name = _name(offer)
            systems = ", ".join(offer.systems)
            if not offer.build:
                ui._label(f"{name}  ·  {systems}  ·  {ui._t('No download available')}", muted=True)
                continue
            toggle = ui.Gtk.CheckButton()
            toggle.get_style_context().add_class("emulator")
            label = ui.Gtk.Label(label=f"{name}  ·  {systems}  ·  {offer.build.date}")
            label.set_xalign(0)
            label.set_line_wrap(True)
            label.set_max_width_chars(55)
            toggle.add(label)
            toggle.set_active(not self.all_systems or (offer.id, offer.build) in checked)
            toggle.connect("toggled", self._refresh)
            self.toggles[offer] = toggle
            ui.root.pack_start(toggle, False, False, 0)
            ui.focusables.append(toggle)
        if ui.section and not self.all_systems:
            ui._button("Include systems without games", lambda: self.start(True))
        ui._button("Back", self.back)
        self._refresh()

    def _refresh(self, *_):
        if self.install_button is None:
            return
        count = sum(button.get_active() for button in self.toggles.values())
        button = self.install_button
        button.set_label(self.ui._t("Install missing cores") + f"  ·  {count}")
        button.set_sensitive(bool(count))
        controls = self.ui.focusables
        if count and button not in controls:
            controls.insert(0, button)
        elif not count and button in controls:
            controls.remove(button)

    def _confirm(self):
        ui = self.ui
        selected = tuple(offer for offer, button in self.toggles.items() if button.get_active())
        if ui.busy or not selected or not ui._question(
            "Install missing cores",
            ui._t("Download and install the selected Libretro test builds? ({count})", count=len(selected)),
        ):
            return

        def install(task):
            def progress(index, total, offer, percent):
                task.current = f"{index}/{total}  ·  {_name(offer)}"
                task.size = total * 100
                task.received = (index - 1) * 100 + percent
            return core_install.install(self.path, selected, cancel=task.cancelled.is_set, progress=progress)

        Transfer(ui, "Installing and checking cores…").run(install, self._installed, report_cancel=True)

    def _error(self, code):
        english, german = _ERRORS.get(code, _ERRORS["failed"])
        return german if self.ui.language == "de" else english

    def _installed(self, result):
        ui = self.ui
        rows = [ui._t("Installed and checked · {count}", count=len(result.installed))]
        names = {offer.id: _name(offer) for offer in self.offers}
        for key, reason in result.failures[:3]:
            rows.append(f"{names[key]}  ·  {self._error(reason)}")
        if len(result.failures) > 3:
            rows.append(ui._t("More unsuccessful downloads · {count}", count=len(result.failures) - 3))
        if result.stopped:
            rows.append(self._error(result.stopped))
        failed = bool(result.failures or result.stopped)
        ui._message("Setup needs attention" if failed else "Installation complete", "\n".join(rows),
                    error=bool(result.failures or result.stopped not in ("", "cancelled")))
        if ui.section and not failed:
            ui._section_done()
            return
        if result.installed:
            if ui.section:
                # A cancelled or failed batch can still have committed some cores.
                ui.section_saved = True
            try:
                ui.state = read_state(self.path)
            except FirstRunError:
                ui._message("Setup needs attention", self._error("invalid"), error=True)
            self.back()
            if not ui.section:
                ui._run("host-status", ui._refresh_page)
