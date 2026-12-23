"""Fresh and existing profiles, offline media and the confirmed setup transaction."""
from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import tomllib
import unittest
from unittest.mock import patch, Mock

from embercade import core_release, guided_setup as guide
from embercade.bios_inventory import BATOCERA_COMMIT
from embercade.collection_search import search
from embercade.cores import LibretroCoreResolver
from embercade.first_run import read_state
from embercade.paths import EmbercadePaths
from tests.test_core_install import system
from tests.test_core_updates import DATE, NEW, archive, crc


class GuidedSetupTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        project = self.home / "application"
        self.enterContext(patch.dict(os.environ, {
            "HOME": str(self.home), "PATH": "/usr/bin", "EMBERCADE_PROJECT_ROOT": str(project),
            "EMBERCADE_RETROARCH_SYSTEM_CONFIG": str(self.home / "unused.cfg")
        }, clear=True))
        self.config = self.home / "config" / "wizard.toml"
        self.state = read_state(self.config)
        catalog = project / "resources/emulationstation"
        catalog.mkdir(parents=True)
        (catalog / "es_systems.cfg").write_text("<systemList>" + system("snes", "snes9x")
                                                 + system("megadrive", "genesisplusgx") + "</systemList>")
        (catalog / "bios-requirements.json").write_text('{"batocera_commit":"' + BATOCERA_COMMIT
                                                       + '","requirements":[]}')
        defaults = project / "resources/defaults/batocera.conf"
        defaults.parent.mkdir()
        defaults.touch()
        self.share = self.home / "Network storage"
        self.roms = self.share / "collection"
        for sid in ("snes", "megadrive"):
            (self.roms / sid).mkdir(parents=True)
            (self.roms / sid / "test.ZIP").write_bytes(b"fixture")
        self.paths = EmbercadePaths.from_environment()
        self.cores = self.paths.data / "cores"
        original = LibretroCoreResolver.from_host
        self.enterContext(patch.object(LibretroCoreResolver, "from_host", side_effect=lambda config, env:
                                       original(config, env, fallback_core_directories=(self.home / "empty",))))
        self.install = self.enterContext(patch("embercade.guided_packages.install", return_value=0))
        self.packages = self.enterContext(patch("embercade.guided_packages.recommendations", return_value=()))
        self.transfer = self.enterContext(patch.object(core_release, "_transfer", side_effect=self.download))
        self.enterContext(patch.object(core_release, "inspect"))
        self.enterContext(patch("embercade.emulator_release._open", side_effect=AssertionError("Unexpected GitHub")))
        self.selection = guide.Selection(search(self.share), self.roms)

    def download(self, name, stream, limit, cancel, progress=None):
        if name == ".index-extended":
            for key in ("genesis_plus_gx", "snes9x"):
                stream.write(f"{DATE} {crc(NEW)} {key}_libretro.so.zip\n".encode())
        else:
            stream.write(archive(name.removesuffix(".zip"), NEW))

    def apply(self, item, cancel=lambda: False):
        return guide.apply(self.config, item, cancel=cancel, progress=Mock())

    def test_collection_only_to_verified_downloads(self):
        before = set(self.share.rglob("*"))
        item = guide.review(self.state, self.selection)
        self.assertEqual(item.missing, 2)
        self.assertEqual(set(item.systems), {"SNES", "MEGADRIVE"})
        self.assertFalse(item.plan.ready)
        self.assertFalse(item.bios.exists())
        self.transfer.assert_not_called()
        online = guide.review(self.state, self.selection, online=True)
        self.assertEqual(self.transfer.call_count, 1)
        self.assertFalse(self.config.exists())
        self.assertFalse(self.cores.exists())
        self.assertTrue(online.plan.ready)
        result = self.apply(online)
        self.assertEqual(result.failures, ())
        self.assertEqual(set(result.installed), {"snes9x", "genesis_plus_gx"})
        self.assertEqual(set(self.share.rglob("*")), before)
        # One index on preview, a fresh index on approval and two archives.
        self.assertEqual(self.transfer.call_count, 4)
        self.assertTrue(read_state(self.config).configured)
        self.assertTrue(item.bios.is_dir())
        self.install.assert_not_called()
        second = guide.review(read_state(self.config), guide.Selection(existing=True))
        self.assertEqual(second.missing, 0)
        self.assertFalse(second.imports)

    def test_chosen_network_path_copies_only_confirmed_sources(self):
        folder = self.share / "Emulators"
        folder.mkdir()
        core = folder / "snes9x_libretro.so"
        core.write_bytes(NEW)
        selection = replace(self.selection, collection=search(self.share), downloads=False)
        item = guide.review(self.state, selection)
        self.assertEqual([offer.path for offer in item.imports], [core])
        self.assertEqual(item.missing, 1)
        keep = guide.review(self.state, replace(selection, import_cores=False), online=True)
        self.assertFalse(keep.imports)
        self.assertEqual(keep.missing, 2)
        self.assertEqual(self.apply(keep).installed, ())
        self.assertFalse(self.cores.exists())
        item = guide.review(read_state(self.config), selection)
        self.assertEqual(self.apply(item).installed, ("snes9x",))
        self.assertEqual((self.cores / core.name).read_bytes(), core.read_bytes())
        self.assertFalse((self.cores / core.name).samefile(core))
        self.transfer.assert_not_called()

    def test_later_is_offline_and_creates_only_local_folders(self):
        item = guide.review(self.state, guide.Selection(import_cores=False))
        self.assertFalse(item.systems)
        self.assertFalse(item.roms.exists())
        self.assertFalse(item.bios.exists())
        with self.assertRaises(core_release.CoreUpdateError):
            self.apply(item, lambda: True)
        self.assertFalse(self.config.exists())
        self.apply(item)
        self.assertTrue(item.roms.is_dir() and item.bios.is_dir())
        self.assertEqual(guide.current(self.config)[0].roms, str(item.roms))
        self.transfer.assert_not_called()

    def test_defaults_beside_library_and_invalid_override(self):
        path = self.home / "Games" / "Embercade" / "roms"
        path.parent.mkdir(parents=True)
        self.roms.rename(path)
        root = search(self.home / "Games")
        selection = guide.Selection(root, path)
        self.assertEqual(guide.review(self.state, selection).bios, path.parent / "bios")
        with patch.dict(os.environ, EMBERCADE_ROMS_ROOT=str(self.home)):
            with self.assertRaises(core_release.CoreUpdateError):
                guide.review(self.state, selection)
        self.assertFalse(self.config.exists())

    def test_empty_folder_and_symlink_are_not_repurposed(self):
        dest = self.home / "Games"
        dest.symlink_to(self.share, target_is_directory=True)
        with self.assertRaises(core_release.CoreUpdateError):
            guide.review(self.state, guide.Selection())
        self.assertFalse((self.share / "Embercade").exists())
        with self.assertRaises(core_release.CoreUpdateError):
            guide.review(self.state, guide.Selection(library=self.home))

    def test_unplug_and_concurrent_edit_fail_before_installation(self):
        item = guide.review(self.state, self.selection)
        self.roms.rename(self.share / "offline")
        with self.assertRaises(core_release.CoreUpdateError):
            self.apply(item)
        self.assertFalse(self.config.exists())
        self.assertFalse(item.bios.exists())
        self.config.parent.mkdir()
        self.config.write_text('note = "new"\n')
        with self.assertRaises(core_release.CoreUpdateError):
            self.apply(item)
        self.assertEqual(self.config.read_text(), 'note = "new"\n')
        self.install.assert_not_called()

    def test_existing_paths_no_write_and_package_opt_out(self):
        self.config.parent.mkdir()
        bios = self.share / "BIOS"
        bios.mkdir()
        text = f'# keep\n[paths]\nroms="{self.roms}"\nbios="{bios}"\n[installer]\nlanguage="de"\n'
        self.config.write_text(text)
        stamp = self.config.stat().st_mtime_ns
        self.packages.return_value = ("retroarch",)
        state = read_state(self.config)
        item = guide.review(state, guide.Selection(existing=True, packages=False, downloads=False))
        self.assertFalse(item.packages)
        self.apply(item)
        self.install.assert_not_called()
        self.assertEqual(self.config.stat().st_mtime_ns, stamp)
        self.assertEqual(tomllib.loads(self.config.read_text()), tomllib.loads(text))
        item = guide.review(state, guide.Selection(existing=True))
        self.install.return_value = 126
        self.assertEqual(self.apply(item).failures, (("System software", "cancelled"),))
        self.install.assert_called_once_with(("retroarch",))
        self.transfer.assert_not_called()
