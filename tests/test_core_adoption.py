"""Existing RetroArch cores in isolated profiles, including mounted-folder hints."""
from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from embercade import core_adoption as adoption, core_install, core_release, core_updates
from embercade.cores import CORE_SUFFIX, LibretroCoreResolver
from embercade.emulator_settings import profile_session
from embercade.paths import EmbercadePaths
from tests import test_core_updates_ui as manager
from tests.test_core_install import system
from tests.test_core_updates import KEY, NAME, NEW, OLD
from tests.test_imports import elf


class CoreAdoption(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        project = self.home / "project"
        self.enterContext(patch.dict(os.environ, {
            "HOME": str(self.home), "EMBERCADE_PROJECT_ROOT": str(project),
            "EMBERCADE_RETROARCH_SYSTEM_CONFIG": str(self.home / "unused.cfg"),
            "XDG_STATE_HOME": str(self.home / "state"),
        }, clear=True))
        self.paths = EmbercadePaths.from_environment()
        self.config = self.paths.state / "wizard.toml"
        self.config.parent.mkdir(parents=True)
        self.external = self.home / ".config/retroarch/cores"
        self.external.mkdir(parents=True)
        self.source = self.external / NAME
        self.source.write_bytes(OLD)
        self.cores = self.paths.data / "cores"
        self.active = self.cores / NAME
        self.nas = self.home / "Network storage/cores"
        self.nas.mkdir(parents=True)
        catalog = project / "resources/emulationstation/es_systems.cfg"
        catalog.parent.mkdir(parents=True)
        catalog.write_text(
            "<systemList>" + system("mame", "mame078plus", ["fbneo"])
            + system("neogeo", "fbneo") + system("psx", "mednafen_psx")
            + system("dreamcast", "flycast", ["flycastvl"])
            + system("unsupported", "wrong") + "</systemList>"
        )
        original = LibretroCoreResolver.from_host
        self.enterContext(patch.object(LibretroCoreResolver, "from_host", side_effect=lambda config, env:
                                       original(config, env, fallback_core_directories=(self.external,))))
        self.inspect = self.enterContext(patch.object(core_release, "inspect"))
        self.transfer = self.enterContext(patch.object(core_release, "_transfer", side_effect=AssertionError))
        self.addCleanup(self.transfer.assert_not_called)

    def test_preview_in_temporary_wizard_profile_then_copy_and_scan(self):
        self.config.write_text(f'[paths]\nroms="{self.home}/library"\n[libretro]\ncores="{self.cores}"\n')
        (self.external / ("fbneo" + CORE_SUFFIX)).write_bytes(NEW)
        (self.external / ("wrong" + CORE_SUFFIX)).write_bytes(OLD)
        (self.external / ("arbitrary" + CORE_SUFFIX)).write_bytes(OLD)
        before = self.source.stat()
        fbneo, mame = adoption.preview(self.config)
        self.assertEqual(fbneo.systems, ("MAME", "NEOGEO"))
        self.assertEqual((mame.id, mame.logical, mame.size), (KEY, ("mame078plus",), len(OLD)))
        self.assertEqual(mame.path, self.source)
        self.assertFalse(self.paths.data.exists())
        self.assertFalse(self.paths.config.exists())
        self.inspect.assert_not_called()
        result = adoption.adopt(self.config, (mame,))
        self.assertEqual(result, core_install.Result((KEY,), ()))
        self.assertEqual(self.inspect.call_count, 1)
        self.assertEqual(self.active.read_bytes(), OLD)
        self.assertEqual(self.active.stat().st_nlink, 1)
        self.assertFalse(self.active.samefile(self.source))
        self.assertEqual(self.source.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(self.source.read_bytes(), OLD)
        self.assertEqual(adoption.preview(self.config), (fbneo,))
        row, = core_updates.scan(self.paths, config_path=self.config)
        self.assertEqual((row.id, row.installed_date, row.backup), (KEY, "", False))
        self.config.unlink()
        self.assertEqual(core_updates.scan(self.paths), [row])

    def test_external_retroarch_setting_has_priority_and_nas_hints_are_optional(self):
        other = self.home / "retroarch"
        other.mkdir()
        (other / NAME).write_bytes(NEW)
        (self.external.parent / "retroarch.cfg").write_text(f'libretro_directory = "{other}"\n')
        (self.nas / NAME).write_bytes(OLD)
        psx = self.nas / ("mednafen_psx_hw" + CORE_SUFFIX)
        psx.write_bytes(NEW)
        local, = adoption.preview(self.config)
        self.assertEqual(local.path, other / NAME)
        self.assertEqual(adoption.preview(self.config, extra_dirs=(self.nas,))[0], local)
        _, offer = adoption.preview(self.config, extra_dirs=(self.nas,))
        self.assertEqual(offer.path, psx)
        self.assertEqual(adoption.adopt(self.config, (offer,)).failures, ((offer.id, "changed"),))
        result = adoption.adopt(self.config, (offer,), extra_dirs=(self.nas,))
        self.assertEqual(result.installed, ("mednafen_psx_hw",))
        self.assertEqual(psx.read_bytes(), NEW)
        self.assertEqual((self.cores / psx.name).read_bytes(), NEW)

    def test_ambiguous_mounted_folders_do_not_choose_a_random_build(self):
        self.source.unlink()
        (self.nas / NAME).write_bytes(OLD)
        (self.home / NAME).write_bytes(NEW)
        self.assertEqual(adoption.preview(self.config, extra_dirs=(self.nas, self.home)), ())

    def test_exact_matches_remain_active_when_importing_their_fallback_together(self):
        self.source.unlink()
        (self.external / ("flycast" + CORE_SUFFIX)).write_bytes(OLD)
        shared, = adoption.preview(self.config)
        self.assertEqual(shared.logical, ("flycast", "flycastvl"))
        (self.external / ("flycastvl" + CORE_SUFFIX)).write_bytes(NEW)
        selected = adoption.preview(self.config)
        self.assertEqual([offer.id for offer in selected], ["flycast", "flycastvl"])
        result = adoption.adopt(self.config, selected)
        self.assertCountEqual(result.installed, ["flycast", "flycastvl"])
        self.assertEqual({row.id for row in core_updates.scan(self.paths)}, set(result.installed))
        self.assertEqual((self.cores / ("flycastvl" + CORE_SUFFIX)).read_bytes(), NEW)

    def test_overrides_configured_external_paths_and_managed_links_stay_protected(self):
        for config in (f'[libretro]\ncores="{self.external}"',
                       f'[libretro.core_overrides]\nmame078plus="{self.source}"',
                       f'[libretro.core_overrides]\nother="{self.active}"',
                       '[libretro.core_overrides]\nmame078plus="/missing"'):
            self.config.write_text(config)
            self.assertEqual(adoption.preview(self.config), ())
        self.config.unlink()
        self.cores.mkdir(parents=True)
        self.active.symlink_to(self.home / "missing")
        self.assertEqual(adoption.preview(self.config), ())
        self.active.unlink()
        self.active.write_bytes(NEW)
        self.assertEqual(adoption.preview(self.config), ())
        alias = self.home / "alias"
        alias.symlink_to(self.cores)
        self.config.write_text(f'[libretro]\ncores="{alias}"')
        self.assertEqual(core_updates.scan(self.paths, config_path=self.config), [])
        self.active.unlink()
        self.assertEqual(adoption.preview(self.config), ())
        self.config.unlink()
        self.cores.rmdir()
        self.cores.symlink_to(self.nas)
        self.assertEqual(adoption.preview(self.config), ())

    def test_incompatible_links_and_nonregular_sources_are_not_offered(self):
        for data in (b"not a core", elf(machine=183), elf(symbols=False)):
            self.source.write_bytes(data)
            self.assertEqual(adoption.preview(self.config), ())
        self.source.unlink()
        (self.nas / NAME).write_bytes(OLD)
        self.source.symlink_to(self.nas / NAME)
        self.assertEqual(adoption.preview(self.config), ())
        self.source.unlink()
        self.source.hardlink_to(self.nas / NAME)
        self.assertEqual(adoption.preview(self.config), ())
        self.source.unlink()
        os.mkfifo(self.source)
        self.assertEqual(adoption.preview(self.config), ())
        self.source.unlink()
        self.external.rmdir()
        self.external.symlink_to(self.nas)
        self.assertEqual(adoption.preview(self.config), ())

    def test_share_preview_can_cancel_between_blocks_and_find_late_symbols(self):
        self.source.unlink()
        # Split an export name across a 64 KiB network read boundary.
        content = elf(symbols=False).ljust(3 * 65536 - 3, b"\0") + elf()[120:]
        (self.nas / NAME).write_bytes(content)
        item, = adoption.preview(self.config, extra_dirs=(self.nas,))
        self.assertEqual(item.size, len(content))
        poll = False
        original = adoption.imports._has_libretro_symbols

        def delayed(stream):
            nonlocal poll
            poll = True
            return original(stream)

        with patch.object(adoption.imports, "_has_libretro_symbols", side_effect=delayed):
            with self.assertRaisesRegex(core_release.CoreUpdateError, "cancelled"):
                adoption.preview(self.config, extra_dirs=(self.nas,), cancel=lambda: poll)
        self.assertFalse(self.cores.exists())

    def test_selection_validation_cancellation_busy_and_space(self):
        offer, = adoption.preview(self.config)
        self.assertEqual(adoption.adopt(self.config, ()), core_install.Result((), ()))
        for group in ((offer, offer), (replace(offer, logical=("unsupported",)),), (replace(offer, id="../test"),)):
            self.assertEqual(adoption.adopt(self.config, group).stopped, "invalid")
        with self.assertRaisesRegex(core_release.CoreUpdateError, "cancelled"):
            adoption.preview(self.config, cancel=lambda: True)
        self.assertEqual(adoption.adopt(self.config, (offer,), cancel=lambda: True).stopped, "cancelled")
        with profile_session(self.paths, "retroarch", editing=True):
            self.assertEqual(adoption.adopt(self.config, (offer,)).stopped, "busy")
        with patch.object(adoption.shutil, "disk_usage") as space:
            space.return_value.free = offer.size - 1
            self.assertEqual(adoption.adopt(self.config, (offer,)).stopped, "space")
        self.inspect.assert_not_called()
        self.assertFalse(self.active.exists())

    def test_cancellation_keeps_completed_copies_and_cleans_staging(self):
        (self.external / ("fbneo" + CORE_SUFFIX)).write_bytes(NEW)
        selected = adoption.preview(self.config)
        stop = False

        def progress(index, total, offer, percent):
            nonlocal stop
            stop = index == 2 and percent == 60

        result = adoption.adopt(self.config, selected, cancel=lambda: stop, progress=progress)
        self.assertEqual(result, core_install.Result(("fbneo",), (), "cancelled"))
        self.assertEqual([path.name for path in self.cores.iterdir()], ["fbneo" + CORE_SUFFIX])
        self.assertEqual(self.source.read_bytes(), OLD)

    def test_source_and_profile_changes_and_failed_inspection_never_activate_a_copy(self):
        selected = adoption.preview(self.config)
        self.source.write_bytes(NEW)
        self.assertEqual(adoption.adopt(self.config, selected).failures, ((KEY, "changed"),))
        selected = adoption.preview(self.config)

        def changed(index, total, offer, percent):
            if percent == 95:
                self.config.write_text('[libretro.core_overrides]\nmame078plus="/other"')

        self.assertEqual(adoption.adopt(self.config, selected, progress=changed).failures, ((KEY, "changed"),))
        self.config.unlink()
        self.inspect.side_effect = core_release.CoreUpdateError("incompatible")
        self.assertEqual(adoption.adopt(self.config, selected).failures, ((KEY, "incompatible"),))
        self.assertEqual(list(self.cores.iterdir()), [])
        self.assertEqual(self.source.read_bytes(), NEW)

    def test_activation_cannot_replace_a_new_file(self):
        selected = adoption.preview(self.config)
        original = os.link

        def racing_link(*args, **kwargs):
            self.active.write_bytes(NEW)
            return original(*args, **kwargs)

        with patch.object(os, "link", side_effect=racing_link):
            self.assertEqual(adoption.adopt(self.config, selected).failures, ((KEY, "changed"),))
        self.assertEqual(self.active.read_bytes(), NEW)
        self.assertEqual(self.source.read_bytes(), OLD)
        self.assertEqual(list(self.cores.iterdir()), [self.active])

    def test_controller_action_is_conditional_cancel_first_and_refreshes(self):
        ui = manager.CoreWindowTests()
        self.addCleanup(ui.doCleanups)
        ui.setUp()
        ui.paths, ui.config = self.paths, self.config
        ui.scan.return_value = []
        ui.open("de")
        self.assertEqual(ui.focus.label, "Vorhandene Kerne übernehmen  ·  1")
        ui.focus.clicked()
        self.assertEqual(ui.focus.label, "Externe Kerne weiter nutzen")
        ui.focus.clicked()
        self.assertFalse(self.active.exists())
        ui.focus.clicked()
        ui.w._move(1)
        ui.pad.poll.return_value = ui.pad.previous = {"a"}
        ui.w._poll()
        self.assertFalse(self.active.exists())
        ui.pad.poll.return_value = ui.pad.previous = set()
        ui.w._poll()
        ui.scan.return_value = [manager.MAME]
        ui.pad.poll.return_value = {"a"}
        ui.w._poll()
        ui.finish()
        ui.finish()
        self.assertEqual(self.active.read_bytes(), OLD)
        self.assertEqual(ui.labels(), ["Nach Updates suchen", "Beim Start prüfen  ·  Aus",
                                       "Installierte Kerne  ·  1", "Zurück"])
        self.assertEqual(ui.focus.label, "Nach Updates suchen")
        self.assertEqual(ui.scan.call_count, 2)
        self.assertFalse(ui.scan.call_args.kwargs["online"])

    def test_controller_back_restores_import_focus_with_managed_cores(self):
        ui = manager.CoreWindowTests()
        self.addCleanup(ui.doCleanups)
        ui.setUp()
        ui.paths, ui.config = self.paths, self.config
        ui.scan.return_value = [manager.FBNEO]
        ui.open("en")
        self.assertEqual(ui.focus.label, "Check for updates")
        ui.press("down", "a")
        self.assertEqual(ui.focus.label, "Keep using external cores")
        ui.press("b")
        self.assertEqual(ui.focus.label, "Import existing cores  ·  1")
        ui.press("down", "a")
        self.assertIn("FinalBurn Neo", ui.focus.label)
        ui.press("b")
        self.assertEqual(ui.focus.label, "Restore previous core  ·  1")
        self.assertFalse(core_updates.check_on_startup(ui.paths))
        self.assertFalse(self.active.exists())
        self.source.unlink()
        ui.w.buttons[0].clicked()
        ui.finish()
        self.assertFalse(any("Import" in label for label in ui.labels()))
