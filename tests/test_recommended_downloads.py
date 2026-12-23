"""One private setup profile, synthetic shares and simulated GitHub and Libretro replies."""
from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from embercade import core_release, emulator_install, emulator_release as github
from embercade import emulator_updates, recommended_downloads as wizard
from embercade.core_release import CoreUpdateError
from embercade.cores import LibretroCoreResolver
from embercade.paths import EmbercadePaths
from embercade.runtime import load_config
from tests.test_core_install import system
from tests.test_core_updates import DATE, KEY, NAME, NEW, archive as core_archive, crc
from tests.test_emulator_install import metadata as desktop_metadata
from tests.test_emulator_release import CANARY, EDGE, IMAGE, PS, PS_FILE, Response, archive, metadata


XBOX = {"active_systems": ["xbox360"]}
BOTH = {"active_systems": ["xbox360", "ps4"]}


class RecommendedDownloads(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        project = self.home / "project"
        self.enterContext(patch.dict(os.environ, {
            "HOME": str(self.home), "PATH": "", "EMBERCADE_PROJECT_ROOT": str(project),
            "EMBERCADE_ROMS_ROOT": str(self.home / "collection"),
            "EMBERCADE_BIOS_ROOT": str(self.home / "bios"),
            "EMBERCADE_RETROARCH_SYSTEM_CONFIG": str(self.home / "unused.cfg")
        }, clear=True))
        self.paths = EmbercadePaths.from_environment()
        self.paths.config.mkdir(parents=True)
        self.paths.rom_root.mkdir()
        self.paths.bios_root.mkdir()
        self.config = self.paths.config / "embercade.toml"
        self.share = self.home / "NAS"
        self.share.mkdir()
        catalog = project / "resources/emulationstation/es_systems.cfg"
        catalog.parent.mkdir(parents=True)
        catalog.write_text("<systemList>" + system("mame", "mame078plus") + "</systemList>")
        defaults = project / "resources/defaults/batocera.conf"
        defaults.parent.mkdir()
        defaults.write_text("xbox360.emulator=xenia-edge\nxbox360.core=xenia-edge\n")
        host = LibretroCoreResolver.from_host
        self.enterContext(patch.object(LibretroCoreResolver, "from_host", side_effect=lambda config, env:
                                       host(config, env, fallback_core_directories=())))
        self.transfer = self.enterContext(patch.object(core_release, "_transfer", side_effect=self.libretro))
        self.enterContext(patch.object(core_release, "inspect"))
        self.http = self.enterContext(patch.object(github, "_open"))
        self.enterContext(patch.object(github.imports, "_provider_metadata", side_effect=desktop_metadata))
        self.enterContext(patch.object(emulator_install, "_check_payload"))
        self.tools = self.enterContext(patch.object(emulator_install, "inspection_available", return_value=True))

    def mame(self):
        directory = self.paths.rom_root / "mame"
        directory.mkdir()
        (directory / "A.ZIP").touch()

    def libretro(self, name, stream, limit, cancel, progress=None):
        if name == ".index-extended":
            stream.write(f"{DATE} {crc(NEW)} {NAME}.zip\n".encode())
        else:
            self.assertEqual(name, NAME + ".zip")
            stream.write(core_archive())

    def provider(self, key):
        return emulator_updates.configured(load_config(self.config), key)

    def test_offline_preview_counts_missing_never_fetches_and_excludes_adoption_aliases(self):
        self.mame()
        plan = wizard.preview(self.config, BOTH)
        self.assertFalse(plan.ready)
        self.assertEqual([app.name for app in plan.apps], ["Xenia Edge", "shadPS4"])
        self.assertEqual([core.logical for core in plan.cores], [("mame078plus",)])
        self.assertFalse(wizard.install(self.config, plan).installed)
        adopting = [SimpleNamespace(id=KEY, logical=("mame078plus",))]
        plan = wizard.preview(self.config, {}, adopting=adopting, online=True)
        self.assertFalse(plan.apps or plan.cores or plan.issues)
        self.assertFalse(self.config.exists())
        self.http.assert_not_called()
        self.transfer.assert_not_called()

    def test_local_identity_ignores_filename_links_nested_files_and_unneeded_apps(self):
        self.mame()
        image = self.share / "Something.AppImage"
        payload = IMAGE + b"xenia-edge"
        image.write_bytes(payload)
        (self.share / "duplicate.APPIMAGE").write_bytes(payload)
        (self.share / "xenia_edge.AppImage").write_bytes(b"not an AppImage")
        (self.share / "owned").mkdir()
        other = self.share / "owned/shadps4.AppImage"
        other.write_bytes(IMAGE + b"shadps4")
        (self.share / "link.AppImage").symlink_to(other)
        plan = wizard.preview(self.config, BOTH, app_dirs=[self.share])
        self.assertTrue(plan.ready)
        self.assertEqual(len(plan.apps), 2)
        self.assertEqual(plan.apps[0].size, len(payload))
        self.assertIsNone(plan.apps[1].local)
        self.assertFalse(self.config.exists())
        result = wizard.install(self.config, plan)
        self.assertEqual(result.installed, ("xenia",))
        self.assertEqual(self.provider(EDGE).read_bytes(), payload)
        self.assertFalse(self.provider(PS))
        self.assertEqual(image.read_bytes(), payload)
        self.assertFalse(os.access(image, os.X_OK))
        self.assertFalse(wizard.preview(self.config, XBOX, app_dirs=[self.share], online=True).apps)
        self.http.assert_not_called()

    def test_canary_only_share_for_a_fresh_xbox_profile(self):
        (self.share / "Canary.AppImage").write_bytes(IMAGE + CANARY.encode())
        plan = wizard.preview(self.config, XBOX, app_dirs=[self.share], online=True)
        self.assertEqual([item.section for item in plan.apps], ["canary"])
        self.assertEqual(wizard.install(self.config, plan).installed, ("canary",))
        self.assertIn("xbox360.core=xenia-canary", self.paths.batocera_conf.read_text())
        self.http.assert_not_called()

    def test_existing_choices_and_unsupported_consoles_are_preserved(self):
        self.config.write_text('[executables]\nxenia-edge="/offline/emulator"\n')
        report = {"active_systems": ["xbox360", "ps4", "ps5", "switch"], "shadps4": "MANAGED"}
        plan = wizard.preview(self.config, report, online=True)
        self.assertFalse(plan.apps)
        self.http.assert_not_called()
        self.transfer.assert_not_called()

    def test_conflicting_versions_and_source_changed_after_confirmation(self):
        selected = self.share / "A.AppImage"
        selected.write_bytes(IMAGE + b"A")
        plan = wizard.preview(self.config, XBOX, app_dirs=[self.share])
        self.assertTrue(plan.ready)
        selected.write_bytes(IMAGE + b"B")
        result = wizard.install(self.config, plan)
        self.assertEqual(result.failures, (("Xenia Edge", "changed"),))
        self.assertFalse(self.config.exists())
        (self.share / "B.AppImage").write_bytes(IMAGE + b"C")
        plan = wizard.preview(self.config, XBOX, app_dirs=[self.share])
        self.assertFalse(plan.ready)
        self.assertIn(("Xenia Edge", "ambiguous"), plan.issues)
        self.http.assert_not_called()

    def test_preview_in_temporary_profile_then_install_confirmed_zip_and_core(self):
        self.mame()
        image = IMAGE + PS.encode()
        asset = archive((PS_FILE, image))
        data = json.dumps(metadata(PS, asset)).encode()
        self.http.side_effect = [Response(data), Response(data), Response(asset)]
        temporary = self.paths.state / "wizard.toml"
        temporary.parent.mkdir(parents=True)
        temporary.write_text('# wizard\n')
        plan = wizard.preview(temporary, {"active_systems": ["ps4"]}, online=True)
        self.assertTrue(plan.ready)
        self.assertFalse(plan.issues)
        self.assertEqual(self.http.call_count, 1)
        self.assertEqual(self.transfer.call_count, 1)
        self.assertEqual(plan.cores[0].id, KEY)
        self.assertEqual(plan.apps[0].size, len(asset))
        self.assertEqual(plan.apps[0].version, metadata(PS, asset)["tag_name"])
        self.assertFalse(self.config.exists())
        self.config.write_text(temporary.read_text())
        progress = []
        result = wizard.install(self.config, plan, progress=lambda *args: progress.append(args))
        self.assertEqual(result, wizard.core_install.Result(("shadps4", KEY), ()))
        self.assertEqual(progress[0], (1, 2, "shadPS4", 0))
        self.assertEqual(progress[-1], (2, 2, KEY, 100))
        self.assertEqual(self.provider(PS).read_bytes(), image)
        self.assertEqual((self.paths.data / "cores" / NAME).read_bytes(), NEW)
        self.assertTrue((self.paths.state / "emulator-updates" / "shadps4.json").is_file())
        self.assertFalse(wizard.preview(self.config, {"active_systems": ["ps4"]}, online=True).ready)

    def test_network_failure_does_not_remove_local_offers_or_missing_counts(self):
        self.mame()
        (self.share / "A.AppImage").write_bytes(IMAGE)
        self.transfer.side_effect = CoreUpdateError("network")
        self.http.side_effect = github.NetworkError()
        plan = wizard.preview(self.config, BOTH, app_dirs=[self.share], online=True)
        self.assertEqual(plan.issues, (("RetroArch", "network"), ("shadPS4", "network")))
        self.assertEqual((len(plan.cores), len(plan.apps)), (1, 2))
        self.assertEqual(wizard.install(self.config, plan).installed, ("xenia",))
        self.assertEqual(self.http.call_count, 1)
        self.assertEqual(self.transfer.call_count, 1)

    def test_failed_emulator_download_keeps_working_core_install(self):
        self.mame()
        self.http.side_effect = [Response(json.dumps(metadata()).encode()), github.NetworkError()]
        plan = wizard.preview(self.config, XBOX, online=True)
        result = wizard.install(self.config, plan)
        self.assertEqual(result.installed, (KEY,))
        self.assertEqual(result.failures, (("Xenia Edge", "network"),))
        self.assertFalse(self.config.exists())

    def test_preflight_invalid_profile_and_cancellation(self):
        self.tools.return_value = False
        plan = wizard.preview(self.config, XBOX, online=True)
        self.assertFalse(plan.ready)
        self.assertEqual(plan.issues, (("Xenia Edge", "tools"),))
        self.mame()
        with self.assertRaisesRegex(CoreUpdateError, "cancelled"):
            wizard.preview(self.config, XBOX, online=True, cancel=lambda: True)
        plan = wizard.preview(self.config, {}, online=True)
        self.assertEqual(wizard.install(self.config, plan, cancel=lambda: True).stopped, "cancelled")
        other = replace(plan, paths=replace(plan.paths, data=self.home / "another"))
        self.assertEqual(wizard.install(self.config, other).stopped, "changed")
        self.transfer.assert_called_once()
        self.http.assert_not_called()

    def test_planned_inspection_tools_enable_only_metadata_until_the_tools_are_present(self):
        self.tools.return_value = False
        report = dict(XBOX, packages=["squashfs-tools"])
        self.assertFalse(wizard.preview(self.config, report, online=True).ready)
        self.assertFalse(wizard.preview(self.config, report, online=True, installing=("python",)).ready)
        self.assertFalse(wizard.preview(self.config, report, installing=("squashfs-tools",)).ready)
        self.http.assert_not_called()
        data = json.dumps(metadata()).encode()
        self.http.side_effect = [Response(data), Response(data), Response(IMAGE)]
        plan = wizard.preview(self.config, report, online=True, installing=("squashfs-tools",))
        self.assertTrue(plan.ready)
        result = wizard.install(self.config, plan)
        self.assertEqual(result.failures, (("Xenia Edge", "tools"),))
        self.assertEqual(self.http.call_count, 1)
        self.assertFalse(self.config.exists())
        self.tools.return_value = True
        self.assertEqual(wizard.install(self.config, plan).installed, ("xenia",))
        self.assertEqual(self.http.call_count, 3)
