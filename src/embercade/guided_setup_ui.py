"""First-run paths, recommendations and repairs using the shared controller controls."""
from __future__ import annotations

from dataclasses import replace
import os
from pathlib import Path

from embercade import collection_search, guided_setup as setup
from embercade.emulator_setup_ui import Transfer
from embercade.first_run import read_state


GUIDE_PAGES = {
    "quick": "Where are your games?", "network": "Home network", "local": "On this device or a USB drive",
    "libraries": "Choose a collection", "review": "Your setup", "customize": "Customize",
    "details": "Setup details", "ready": "Complete", "other": "Other systems",
}
GUIDE_STEPS = (("Games", {"welcome", "quick", "local", "network", "libraries"}),
               ("Your setup", {"review", "customize", "details"}), ("Complete", {"ready", "other"}))


def _short(text, limit=68):
    text = "".join(c if c.isprintable() else " " for c in str(text))
    return text if len(text) <= limit else text[:limit // 3] + "…" + text[-(limit * 2 // 3):]


def _size(count):
    return f"{count / (1024**2):.1f} MiB" if count < 1024**3 else f"{count / (1024**3):.2f} GiB"


def _repairs(report):
    """Match only the current collection, never block setup on absent optional consoles."""
    active = set(report["active_systems"])
    issues = {}
    for entry in report["requirements"]:
        if entry["required"] and not entry["available"]:
            issues.setdefault("software", []).append(entry["label"])
    cores = {entry["label"] for entry in report["cores"]}
    for entry in report["cores"] + report["checks"]:
        if entry["available"] or not entry.get("required", True):
            continue
        name = entry["label"]
        section = ("core-downloads" if name in cores else "psp" if name == "PSP assets" else
                   "software" if name == "Application runtime" else "bios")
        if name not in issues.setdefault(section, []):
            issues[section].append(name)
    if "ps3" in active and not report["rpcs3"]:
        issues["ps3"] = ["PlayStation 3"]
    if "xbox" in active:
        if not (report["xemu_firmware"] and report["xemu_hdd"]):
            issues["xemu"] = ["Xbox"]
        if report["eeprom"].get("invalid"):
            issues["xbox"] = ["Xbox"]
    if "3do" in active and report.get("opera_bios") != "OK":
        issues.setdefault("bios", []).append("3DO")
    for system, key in (("xbox360", report["xbox360_default"]), ("ps4", "shadps4")):
        if system in active and report[key] not in {"MANAGED", "FOUND", "OVERRIDE"}:
            issues.setdefault("emulator-downloads", []).append("Xbox 360" if system == "xbox360" else "PS4")
    return issues


LINKS = {"software": "System software", "core-downloads": "Download RetroArch cores", "bios": "BIOS folder",
         "psp": "PSP system files", "ps3": "PlayStation 3 firmware", "xemu": "Xbox system files",
         "xbox": "Xbox console settings", "emulator-downloads": "Download emulator AppImages",
         "folders": "Games and BIOS", "desktop": "Desktop and Steam", "programs": "Emulator programs"}


class Guide:
    def __init__(self, wizard):
        self.ui = wizard
        self.item = self.outcome = None

    def render(self):
        getattr(self, self.ui.page)()

    def _primary(self, title, action):
        self.ui._button(title, action).get_style_context().add_class("primary")

    def _back(self):
        self.ui._button("Back", self.ui._back)

    def quick(self):
        ui = self.ui
        if not ui.state.configured and (ui.state.roms or ui.state.bios):
            ui._label("Reconnect your drive or network folder, then try again.")
            self._primary("Try again", self.retry)
        else:
            ui._label("Choose one folder. Embercade will find your games and the programs they need.")
        self._primary("On this device or a USB drive", lambda: ui._go("local"))
        ui._button("On my home network (NAS)", self._network)
        if not (ui.state.roms or ui.state.bios):
            ui._button("Add games later", self.later)
        ui._button("Manual setup", lambda: ui._go("paths"))
        ui._label("Your games stay where they are. You can change every setting later.", muted=True)
        ui._label("Installer supports Arch-based Linux distributions.", muted=True)
        self._back()

    def retry(self):
        ui = self.ui

        def done(state):
            if not state.configured:
                ui._message("Location unavailable", "Reconnect your drive or network folder, then try again.")
            elif ui.section:
                ui._section_done()
            else:
                ui.state = state
                ui._go("welcome")
        ui._run_job(lambda: read_state(ui.state.config_path), done)

    def local(self):
        from gi.repository import Gio
        ui = self.ui
        ui._label("Choose the folder containing your systems, for example snes and megadrive.")
        self._primary("Choose folder", lambda: self._choose(ui.state.roms, self.scan))
        # The controller picker can start directly on a removable volume.
        for mount in Gio.VolumeMonitor.get().get_mounts():
            folder = mount.get_root().get_path()
            if folder and folder.startswith(("/run/media/", "/media/", "/mnt/")):
                ui._button(_short(mount.get_name()), lambda p=folder: self._choose(p, self.scan))
        self._back()

    def _choose(self, initial, action):
        ui = self.ui
        entry = ui.Gtk.Entry()
        entry.set_text(str(initial or Path.home()))
        entry.browse_button = ui._focused_control() or entry
        selected = ui._choose_directory(entry)
        if selected:
            action(Path(selected))

    def _network(self):
        from embercade.network_setup_ui import NetworkPage
        ui = self.ui
        later = None if ui.state.roms or ui.state.bios else self.later
        ui.network_page = NetworkPage(ui, self.scan, ui._previous, on_later=later)
        ui._go("network")

    def network(self):
        self.ui.network_page.render()

    def _selection(self, **kw):
        ui = self.ui
        desktop = not ui.state.configured and os.environ.get("EMBERCADE_APPIMAGE") == "1"
        return setup.Selection(desktop=desktop, **kw)

    def check(self):
        self._preview(setup.Selection(existing=True))

    def later(self):
        self._preview(self._selection(import_cores=False))

    def _task(self, title, action, callback, *, installing=False):
        ui = self.ui
        if ui.busy:
            return

        def work(task):
            try:
                return action(task)
            except (OSError, ValueError, RuntimeError) as error:
                return error

        def done(result):
            ui._controller_release_pending = True
            if isinstance(result, Exception):
                code = getattr(result, "code", "")
                if code == "cancelled":
                    return
                message = ("Settings changed. Check your selection again." if code == "changed" else
                           "A launch setting overrides this folder. Change that setting first." if code == "override" else
                           "Check your folders and reconnect the drive if needed. You can try again or choose another folder.")
                ui._message("Setup needs attention", message, error=True)
                return
            callback(result)

        Transfer(ui, title).run(work, done, report_cancel=installing)

    def scan(self, root, *, extra=False):
        def found(collection):
            if extra:
                self._preview(replace(self.selection, extra=collection))
            elif len(collection.libraries) > 1:
                self.collection = collection
                self.ui._go("libraries")
            else:
                self._library(collection, collection.libraries[0])

        self._task("Looking for games and programs…",
                   lambda task: collection_search.search(root, task.cancelled.is_set), found)

    def libraries(self):
        for path in self.collection.libraries:
            self.ui._button(_short(path.relative_to(self.collection.root)) if path != self.collection.root
                            else _short(path.name), lambda p=path: self._library(self.collection, p))
        self._back()

    def _library(self, collection, path):
        self._preview(self._selection(collection=collection, library=path))

    def _preview(self, selection, online=False):
        ui = self.ui

        def done(item):
            self.item = item
            if ui.page == "customize":
                ui.history.pop()
                ui._show_page("review")
            else:
                ui._go("review")
        self._task("Checking downloads…" if online else "Checking your collection…",
                   lambda task: setup.review(ui.state, selection, online=online, cancel=task.cancelled.is_set), done)

    def refresh(self):
        self._preview(self.item.selection)

    def review(self):
        ui, item = self.ui, self.item
        t = ui._t
        if item.systems:
            ui._label(t("Systems found · {count}   {systems}", count=len(item.systems),
                        systems=_short(", ".join(item.systems))))
        elif not item.selection.library and not ui.state.roms:
            ui._label(t("Add games later in {path}", path=_short(item.roms)))
        else:
            ui._label("No supported games found here. Choose a different folder or add games later.")
            ui._button("Choose another folder", (lambda: ui._go("quick")) if item.selection.existing else ui._back)
        if item.selection.collection and item.selection.collection.limited:
            ui._label("Only part of this folder could be checked. Choose a more specific folder.", muted=True)
        if item.imports:
            ui._label(t("Import for updates · {count} cores · {size}", count=len(item.imports),
                        size=_size(sum(offer.size for offer in item.imports))))
        local = [app for app in item.plan.apps if app.local]
        for app in local:
            ui._label(t("Copy {name} · {size} · {file}", name=app.name, file=_short(app.local.name),
                        size=_size(app.size)))
        if item.imports or local:
            ui._label("Only import programs you trust. See the sources under Details.", muted=True)
        if item.psp and item.selection.psp_files:
            ui._label("Use the detected PSP system files.")
        if item.xbox and item.selection.xbox_files:
            ui._label(t("Copy missing Xbox files · {size}", size=_size(item.xbox_size)))
        checking = item.missing and item.selection.downloads and not item.online
        if item.missing and item.selection.downloads:
            remote = [app for app in item.plan.apps if not app.local]
            cores = sum(bool(offer.build) or not item.online for offer in item.plan.cores)
            names = [t("Libretro cores · {count}", count=cores)] if cores else []
            names += [f"{app.name} (GitHub)" + (f" · {_size(app.size)}" if app.size else "")
                      for app in remote if app.release or not item.online]
            if names:
                ui._label(t("Downloads · {items}", items="  ·  ".join(names)))
            if cores:
                ui._label("Libretro provides test builds. Their size is unknown until download.", muted=True)
        if item.packages:
            ui._label(t("Install with system approval · {packages}", packages=", ".join(item.packages)))
        if item.selection.desktop:
            ui._label("Install Embercade locally and add it to the Games menu.", muted=True)
        if item.plan.issues:
            ui._label("Some programs are unavailable. See Details or continue with the rest.")
        issues = _repairs(item.report)
        pending = set(issues)
        covered = {key for offer in (*item.imports, *item.chosen.cores) for key in offer.logical}
        if covered.issuperset(issues.get("core-downloads", ())):
            pending.discard("core-downloads")
        if item.chosen.apps:
            pending.discard("emulator-downloads")
        if item.psp and item.selection.psp_files:
            pending.discard("psp")
        if item.xbox and item.selection.xbox_files:
            pending.discard("xemu")
        if pending:
            ui._label(t("Needs attention · {items}", items=_short(", ".join(
                t(LINKS[key]) for key in issues if key in pending))), muted=True)
        elif item.systems and not issues:
            ui._label("All required checks passed.")
        if checking:
            self._primary("Check available downloads", lambda: self._preview(item.selection, online=True))
            ui._button("Continue without downloads", lambda: self._preview(
                replace(item.selection, downloads=False, packages=False)))
        elif (item.selection.existing and item.text == item.original and not item.selection.desktop
              and not (item.imports or item.chosen.ready or item.packages or (item.xbox and item.selection.xbox_files))):
            self._primary("Start Embercade", ui._launch)
        else:
            self._primary("Set up and start", self._apply)
        ui._button("Customize", self._customize)
        ui._button("Details", lambda: ui._go("details"))
        if item.online and item.plan.issues:
            ui._button("Try again", lambda: self._preview(item.selection, online=True))
        if item.selection.existing:
            self._links(issues)
        self._back()

    def _customize(self):
        self.selection = self.item.selection
        self.ui._go("customize")

    def _switch(self, key, label):
        ui = self.ui
        button = ui.Gtk.CheckButton(label=ui._t(label))
        button.get_style_context().add_class("emulator")
        button.set_active(getattr(self.selection, key))
        button.connect("toggled", lambda widget: setattr(
            self, "selection", replace(self.selection, **{key: widget.get_active()})))
        ui.root.pack_start(button, False, False, 0)
        ui.focusables.append(button)

    def customize(self):
        ui, item = self.ui, self.item
        self._primary("Review choices", lambda: self._preview(self.selection))
        if item.offers:
            self._switch("import_cores", "Import cores for updates (recommended)")
            ui._label("Turn off to keep using external cores already found by RetroArch. Originals are preserved.", muted=True)
        if item.selection.sources("apps"):
            self._switch("local_apps", "Use local emulator files")
        self._switch("downloads", "Download missing emulators and cores")
        if item.report["packages"]:
            self._switch("packages", "Install required system software")
        if item.psp:
            self._switch("psp_files", "Use the detected PSP system files.")
        if item.xbox:
            self._switch("xbox_files", "Copy missing Xbox files and keep existing saves.")
        if os.environ.get("EMBERCADE_APPIMAGE") == "1" and not ui.state.configured:
            self._switch("desktop", "Install Embercade locally and add it to the Games menu.")
        ui._button("Choose another program folder", lambda: self._choose(
            "", lambda root: self.scan(root, extra=True)))
        ui._button("BIOS folder", lambda: self._choose(
            item.bios if item.bios not in item.create else "", lambda path: self._preview(replace(self.selection, bios=path))))
        ui._button("Manual setup", self._manual)
        self._back()

    def _manual(self):
        ui = self.ui
        ui.roms = str(self.item.roms) if self.item.roms not in self.item.create else ""
        ui.bios = str(self.item.bios) if self.item.bios not in self.item.create else ""
        ui.ppsspp = str(self.item.psp or ui.ppsspp)
        ui.xemu = str(self.item.xbox or "")
        ui.pup_source = str(self.item.selection.source("pup") or "")
        ui._go("paths")

    def details(self):
        ui, item = self.ui, self.item
        t = ui._t
        ui._label(t("Games: {path}", path=item.roms))
        ui._label(t("BIOS: {path}", path=item.bios))
        if item.psp:
            ui._label(t("PSP assets: {path}", path=item.psp))
        if item.xbox:
            ui._label(t("Xemu system files: {path}", path=item.xbox))
        if item.systems:
            self._rows(item.systems)
        for section, labels in _repairs(item.report).items():
            ui._label(t(LINKS[section]))
            self._rows(labels)
        if item.imports:
            for folder in dict.fromkeys(offer.path.parent for offer in item.imports):
                ui._label(str(folder))
                self._rows([offer.id for offer in item.imports if offer.path.parent == folder])
        for app in item.chosen.apps:
            ui._label(f"{app.name}  ·  " + str(app.local or f"GitHub {app.version}"))
        for offer in item.chosen.cores:
            ui._label(f"Libretro  ·  {offer.id}  ·  " + ", ".join(offer.systems))
        for name, code in item.plan.issues:
            ui._label(name + "  ·  " + self._error(code))
        # GTK scrolls focused rows into view. Split long lists so every line
        # can be reached with a D-pad, even with extensive libraries.
        for label in ui.root.get_children():
            label.set_can_focus(True)
            ui.focusables.append(label)
        self._back()

    def _rows(self, names):
        for start in range(0, len(names), 6):
            self.ui._label(", ".join(self.ui._t(name) for name in names[start:start + 6]), muted=True)

    def _error(self, code):
        return self.ui._t({
            "network": "Check your Internet connection and try again.",
            "space": "Free up space and try again.",
            "ambiguous": "Multiple local versions found. Choose one in manual setup.",
            "tools": "Install required system software",
            "changed": "Settings changed. Check your selection again.",
            "cancelled": "Cancelled", "busy": "Close the emulator and try again.",
        }.get(code, "Could not verify or install this item. Try again later."))

    def _apply(self):
        ui, item = self.ui, self.item
        if item.packages and not ui._question("Install missing host software?", ui._t(
                "Your system will install these packages and their dependencies after authorization.\n{packages}",
                packages=", ".join(item.packages))):
            return

        def work(task):
            def progress(n, total, name, percent):
                task.current = (f"{n}/{total}  ·  " if total else "") + ui._t(name)
                task.size = total * 100
                task.received = max(0, n - 1) * 100 + percent
            result = setup.apply(ui.state.config_path, item, cancel=task.cancelled.is_set, progress=progress)
            task.current, task.size = ui._t("Checking your collection…"), 0
            return result, self._status()

        def done(response):
            self.outcome, (state, report) = response
            if self.outcome.launcher:
                ui.integration_launcher = self.outcome.launcher
            self._update(state, report)
            ui.history.clear()
            if (state.configured and report["active_systems"] and not _repairs(report)
                    and not self.outcome.failures and not self.outcome.stopped):
                ui._launch()
            else:
                ui._show_page("ready")

        self._task("Setting up Embercade…", work, done, installing=True)

    def _status(self):
        return setup.current(self.ui.state.config_path)

    def _update(self, state, report):
        ui = self.ui
        ui.state, ui.last_report = state, report
        ui.roms, ui.bios, ui.ppsspp = state.roms, state.bios, state.ppsspp_assets

    def _again(self):
        def refreshed(response):
            self._update(*response)
            self.outcome = None
            self.ui._show_page("ready")
        self.ui._run_job(self._status, refreshed)

    def _edit(self, section):
        ui = self.ui

        def done(result):
            ui._controller_release_pending = True
            if result.returncode == 0:
                if ui.page == "review":
                    ui.state = read_state(ui.state.config_path)
                    self.check()
                else:
                    self._again()
            elif result.returncode != 3:
                ui._message("Setup needs attention", ui._failure(result), error=True)

        ui._run_arguments(("--config", str(ui.state.config_path), "settings", "--section", section), done)

    def _links(self, issues):
        for section, labels in issues.items():
            caption = self.ui._t(LINKS[section])
            if labels:
                caption += "  ·  " + _short(", ".join(self.ui._t(name) for name in labels), 42)
            self.ui._button(caption, lambda page=section: self._edit(page))

    def ready(self):
        ui = self.ui
        if self.outcome:
            if self.outcome.stopped:
                ui._label(self._error(self.outcome.stopped))
            for name, code in self.outcome.failures:
                ui._label(ui._t(name) + "  ·  " + self._error(code))
            if self.outcome.installed:
                ui._label(ui._t("Installed · {count}", count=len(self.outcome.installed)))
        issues = _repairs(ui.last_report)
        if not ui.state.configured:
            issues["folders"] = []
        interrupted = self.outcome and (self.outcome.failures or self.outcome.stopped)
        if issues or interrupted:
            ui._label("Some items need attention. You can set them up later.")
        elif not ui.last_report["active_systems"]:
            ui._label(ui._t("Add games later in {path}", path=_short(ui.state.roms)))
        else:
            ui._label("All required checks passed.")
        if ui.state.configured:
            ui._button("Start Embercade", ui._launch)
        self._links(issues)
        if ui.state.configured and interrupted:
            desktop = any(name == "Desktop integration" for name, _ in self.outcome.failures)
            retry = replace(self.item.selection, existing=True, desktop=desktop)
            ui._button("Try again", lambda: self._preview(retry))
        ui._button("Other systems", lambda: ui._go("other"))
        ui._button("Check again", self._again)
        ui._button("Finish", ui.window.destroy)

    def other(self):
        self._links({key: [] for key in ("core-downloads", "emulator-downloads", "software",
                                         "folders", "psp", "xemu", "ps3", "desktop")})
        self._back()
