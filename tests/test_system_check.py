"""Exercise the native menu's diagnostic backend with disposable user data."""

from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zipfile

from embercade.batocera_config import CheckChoice, check_choices
from embercade.bios_inventory import BATOCERA_COMMIT, BiosRequirement
from embercade.host_requirements import XeniaProviderStatus
from embercade.launcher import SUPPORTED_LAUNCH_SYSTEMS
from embercade.paths import EmbercadePaths
from embercade.pcsx2 import Pcsx2BiosError, resolve_pcsx2_runtime
from embercade.runtime import ProjectRuntime
from embercade.system_check import Check, SystemCheck, worst_state
from embercade.wii import WiiHidDevice

PROJECT = Path(__file__).resolve().parents[1]
MODULE = "embercade.system_check."


class SystemCheckTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = root = Path(directory.name)
        self.env = {"HOME": str(root), "PATH": str(root / "bin"),
                    "EMBERCADE_ROMS_ROOT": str(root / "My games"), "EMBERCADE_BIOS_ROOT": str(root / "My files")}
        self.paths = EmbercadePaths.from_environment(self.env)
        self.roms, self.bios = self.paths.rom_root, self.paths.bios_root
        for path in (root / "bin", self.roms, self.bios, self.paths.emulationstation_config):
            path.mkdir(parents=True)
        for name in ("retroarch", "dolphin-emu", "xemu", "rpcs3", "pcsx2-qt"):
            script = root / "bin" / name
            script.write_text("#!/bin/sh\ntouch " + str(root / "launched"))
            script.chmod(0o755)
        self.catalog = root / "catalog"
        self.catalog.mkdir()
        (self.catalog / "es_systems.cfg").write_text("<systemList>" + "".join(
            f"<system><name>{s}</name><path>/userdata/roms/{'segacd' if s == 'megacd' else s}</path></system>"
            for s in SUPPORTED_LAUNCH_SYSTEMS | {"unsupported"}) + "</systemList>")
        self.set_requirements()
        self.paths.batocera_conf.write_text((PROJECT / "resources/defaults/batocera.conf").read_text())
        (self.paths.emulationstation_config / "es_settings.cfg").write_text("<config/>")
        self.config = {}
        self.args = dict(paths=self.paths, config=self.config, environment=self.env, catalog_root=self.catalog,
                         runtime=ProjectRuntime(root / "runtime"))
        self.choices = self.enterContext(patch(MODULE + "check_choices", side_effect=lambda requests, *_: [
            CheckChoice("xenia-edge", "xenia-edge") if s == "xbox360" else
            CheckChoice("libretro", {"3do": "opera", "snes": "snes9x"}.get(s, "demo"))
            for s, _ in requests
        ]))
        self.core = self.enterContext(patch(MODULE + "inspect_core", return_value={"available": True}))

    def set_requirements(self, *rules):
        (self.catalog / "bios-requirements.json").write_text(json.dumps({
            "batocera_commit": BATOCERA_COMMIT, "requirements": [asdict(r) for r in rules]}))

    def check(self, language="en"):
        return SystemCheck(**self.args, locale=language)

    def test_priorities_do_not_depend_on_order_and_empty_is_unknown(self):
        cases = [Check(s, "X", "Y") for s in ("good", "info", "unknown", "bad")]
        for n in range(len(cases)):
            self.assertEqual(worst_state(reversed(cases[:n + 1])), cases[n].state)
        self.assertEqual(worst_state([]), "unknown")

    @unittest.skipUnless(ProjectRuntime(PROJECT).python.is_file(), "Prepared pinned runtime required")
    def test_partial_settings_do_not_break_batched_choices_or_get_replaced(self):
        settings = self.paths.emulationstation_config / "es_settings.cfg"
        requests = [(s, Path("probe")) for s in ("nes", "snes", "wii", "ps2", "ps3", "xbox")]
        for content, bad in [
                (None, False), ("<config/>", False), ("<config>", True),
                ('<config><string name="UIMode"/></config>', True),
                ('<config><string name="UIMode" value="Kid"/><bool/></config>', True),
                ('<string name="Name" value=""/><bool name="Enabled" value="true"/>', False)]:
            with self.subTest(content=content):
                settings.unlink(missing_ok=True)
                if content is not None:
                    settings.write_text(content)
                rows = check_choices(requests, self.paths, ProjectRuntime(PROJECT), self.env)
                self.assertEqual(sum(r is not None for r in rows), len(requests))
                checks = self.check("de").general()
                self.assertEqual(any(c.label == "Oberflächeneinstellungen" and c.state == "info"
                                     for c in checks), bad)
                self.assertEqual(settings.read_text() if settings.exists() else None, content)

    def test_xbox360_new_profile_uses_edge_but_unreadable_selection_does_not_fall_back(self):
        rom = self.roms / "Test.iso"
        rom.touch()
        self.paths.batocera_conf.unlink()
        check = self.check()
        for game in (rom, None):
            self.assertEqual([r.action for r in check.system("xbox360", game)], ["xenia"])
        self.choices.assert_not_called()
        self.paths.batocera_conf.write_text("xbox360.emulator=invalid")
        self.choices.side_effect = lambda *a: [None]
        self.assertEqual(self.check().system("xbox360")[0].label, "Configuration")

    def test_xbox360_prefetch_checks_relative_path_and_reports_only_selected_game_as_blocked(self):
        relative = "Ä/Test [1].iso"
        rom = self.roms / "xbox360" / relative
        rom.parent.mkdir(parents=True)
        rom.touch()
        self.paths.batocera_conf.write_text(
            f'xbox360["{relative.encode().hex()}"].emulator=xenia-canary\n'
            f'xbox360["{relative.encode().hex()}"].core=xenia-canary\n')
        edge = self.root / "bin/xenia_edge"
        edge.write_text("#!/bin/sh\nexit 1\n")
        edge.chmod(0o700)
        canary = CheckChoice("xenia-canary", "xenia-canary")
        self.choices.side_effect = lambda *a: [CheckChoice("xenia-edge", "xenia-edge"), canary]
        check = self.check()
        default, override = check.system("xbox360")
        self.assertEqual(self.choices.call_args.args[0][1:], [("xbox360", rom)])
        self.assertEqual(default.state, "good")
        self.assertEqual((override.state, override.action), ("info", "canary"))
        self.choices.side_effect = lambda *a: [canary]
        self.assertEqual([(r.state, r.action) for r in check.system("xbox360", rom)], [("bad", "canary")])

    def test_versions_follow_the_actual_appimage_contents_without_network_or_profile_writes(self):
        game = self.root / "Example.AppImage"
        game.write_bytes(b"known")
        game.chmod(0o700)
        tags = {"xenia-canary": "1abdb0b", "shadps4": "v.0.19.0", "xenia-edge": "77f2cca"}
        self.config["emulators"] = {key: {"provider": "appimage", "executable": str(game)} for key in tags}
        known = {key: {hashlib.sha256(game.read_bytes()).hexdigest(): (tag, 1)} for key, tag in tags.items()}
        with patch(MODULE + "inspect_appimage_provider", return_value=XeniaProviderStatus("FOUND", "")), \
                patch(MODULE + "appimage_host_dependencies", return_value=()), \
                patch("embercade.emulator_updates.BASELINES", known), \
                patch("embercade.emulator_release.latest") as fetch:
            check = self.check()
            check.probes = SimpleNamespace(host_child=None, vulkan=(None,))
            for key, tag in tags.items():
                self.assertIn(tag, check._provider(key)[0].detail)
            game.write_bytes(b"unknown")
            for key in tags:
                self.assertIn("Version unknown", check._provider(key)[0].detail)
            fetch.assert_not_called()
            self.assertFalse((self.paths.state / "emulator-updates").exists())

    def test_mame_diagnostics_follow_launch_match_explicit_and_once_without_mutating(self):
        from embercade.core_updates import CoreVersions
        rom = self.roms / "sample.zip"
        rom.touch()
        catalog = self.catalog / "es_systems.cfg"
        catalog.write_text('<systemList><system><name>mame</name><path>/userdata/roms/mame</path>'
                           '<emulators><emulator name="libretro"><cores>'
                           '<core>mame078plus</core><core>fbneo</core><core>mame2010</core>'
                           '</cores></emulator></emulators></system></systemList>')
        before = self.paths.batocera_conf.read_bytes()
        choice = CheckChoice("libretro", "mame078plus")
        self.choices.side_effect = lambda *a: [choice]
        self.core.side_effect = lambda _, key: {"available": key != "mame2010"}
        check = self.check("de")
        with patch("embercade.mame.matching_core", return_value="fbneo") as match, \
                patch.object(check.core_resolver, "resolve", return_value=SimpleNamespace(
                    source="embercade-managed", path=Path("fbneo_libretro.so"))), \
                patch("embercade.core_updates.installed_versions", return_value=CoreVersions("2026-10-12")) as metadata:
            results = {r.label: r for r in check.system("mame", rom)}
            self.assertNotIn("Core", results)
            self.assertEqual(results["Core-Auswahl"].detail, "FinalBurn Neo")
            self.assertIn("ZIP-Prüfsummen", results["Core-Auswahl"].advice)
            self.assertEqual(results["Weitere installierte Cores"].detail, "MAME 2003-Plus")
            self.assertEqual(results["Core-Builddatum"].detail, "2026-10-12")
            metadata.assert_called_once_with(self.paths, "fbneo")
            match.return_value = None
            results = {r.label: r for r in check.system("mame", rom)}
            self.assertEqual(results["Core-Auswahl"].detail, "MAME 2003-Plus")
            self.assertIn("Standard", results["Core-Auswahl"].advice)
            match.reset_mock()
            choice = choice._replace(core_forced=True)
            results = {r.label: r for r in check.system("mame", rom)}
            self.assertEqual(results["Core-Auswahl"].advice, "Gespeicherte Auswahl")
            metadata.return_value = CoreVersions("2026-10-12", 1791806400)
            results = {r.label: r for r in check.system("mame", rom, once_core="fbneo")}
            self.assertEqual(results["Core-Auswahl"].detail, "FinalBurn Neo")
            self.assertEqual(results["Core-Auswahl"].advice, "Einmalige Auswahl")
            self.assertIn("Letzte Core-Installation", results)
            metadata.return_value = CoreVersions("2026-10-12", 1791806400, "2026-10-04", "a" * 64)
            with patch("embercade.core_updates.is_managed", return_value=True):
                game = {r.label: r for r in check.system("mame", rom, once_core="fbneo")}
                trial = game["Core-Versionen"]
                self.assertIn("2026-10-12", trial.detail)
                self.assertIn("2026-10-04", trial.detail)
                self.assertEqual(trial.action, "_previous_" + "a" * 64 + "_fbneo")
                self.assertNotEqual(worst_state(check.system("mame", rom, once_core=trial.action)), "bad")
                metadata.return_value = CoreVersions("2026-10-12")
                self.assertEqual(worst_state(check.system("mame", rom, once_core=trial.action)), "bad")
            self.assertEqual(worst_state(check.system("mame", rom, once_core="other")), "bad")
            match.assert_not_called()
        self.assertEqual(self.paths.batocera_conf.read_bytes(), before)

    def test_core_source_matches_the_selected_file_for_game_and_system(self):
        rom = self.roms / "Example.sfc"
        rom.touch()
        managed = self.paths.data / "cores/snes9x_libretro.so"
        managed.parent.mkdir(parents=True)
        managed.write_bytes(b"fixture")
        for source, expected, german in (
                ("embercade-managed", "Managed by Embercade", "Von Embercade verwaltet"),
                ("embercade-override", "Custom core file", "Manuell festgelegte Core-Datei"),
                ("system-fallback", "System installation", "Systeminstallation"),
                ("retroarch-user-config", "External folder or NAS", "Externer Ordner oder NAS"),
                ("embercade-config", "External folder or NAS", "Externer Ordner oder NAS")):
            check = self.check("de")
            self.core.return_value = {"available": True, "source": source, "path": str(managed)}
            with self.subTest(source=source), patch.object(check.core_resolver, "resolve",
                    return_value=SimpleNamespace(source=source, path=managed)):
                findings = {c.label: c for c in check.system("snes", rom)}
                self.assertEqual(findings["Core-Quelle"].detail, german)
                advice = findings["Core-Quelle"].advice
                self.assertIn({"embercade-managed": "Updates & Downloads",
                               "embercade-override": "Speicherort",
                               "system-fallback": "Paketverwaltung"}.get(source, "Originalordner"), advice)
                self.assertNotIn(str(self.root), advice)
                system = {c.label: c for c in self.check().system("snes")}
                self.assertEqual(system["Core"].advice, expected)
                self.assertNotIn(str(self.root), system["Core"].advice)
        external = self.root / "external"
        managed.rename(external)
        managed.symlink_to(external)
        self.core.return_value = {"available": True, "source": "embercade-managed", "path": str(managed)}
        self.assertEqual(next(c.advice for c in self.check().system("snes")
                              if c.label == "Core"), "External folder or NAS")

    def test_7z_warning_only_for_the_affected_game_and_core(self):
        for core, suffix, bad in (("mame078plus", ".7Z", True), ("mame078plus", ".zip", False),
                                  ("fbneo", ".7z", False)):
            self.choices.side_effect = lambda *a: [CheckChoice("libretro", core)]
            rom = self.roms / ("Game" + suffix)
            rom.touch()
            check = self.check()
            self.assertEqual(any(c.label == "Game format" and c.state == "bad"
                                 for c in check.system("mame", rom)), bad)
            self.assertFalse(any(c.label == "Game format" for c in check.system("mame")))

    @unittest.skipUnless((PROJECT / ".work/system-catalog/output/es_systems.cfg").is_file(),
                         "Prepared system catalog required")
    def test_pinned_catalog_includes_only_targeted_corrections(self):
        catalog = PROJECT / ".work/system-catalog/output"
        systems = ET.parse(catalog / "es_systems.cfg")
        msx = systems.find(".//system[name='msxturbor']")
        self.assertEqual(msx.findtext("platform"), "msx2turbor")
        mame = [node for node in systems.iter("core") if node.text == "mame078plus"]
        self.assertTrue(mame)
        self.assertTrue(all(node.get("incompatible_extensions") == ".7z" for node in mame))
        features = ET.parse(catalog / "es_features.cfg")
        choice = features.find(".//emulator[@name='xenia-edge']//choice[@name='2304MB']")
        self.assertEqual(choice.get("value"), "2304")
        self.args["catalog_root"] = catalog
        rule = next(r for r in self.check()._requirements["psx"] if r.relative_path == "scph1001.bin")
        self.assertEqual(rule.accepted_md5, ("dc2b9bf8da62ec93e868cfd29f0d067d",
                                             "924e392ed05558ffdb115408c263dccf"))

    def test_general_reads_but_never_creates_folders_or_prepares_profiles(self):
        self.paths.saves.parent.mkdir(parents=True)
        self.paths.saves.write_bytes(b"existing file where a directory should be")
        self.bios.rmdir()
        before = set(self.root.rglob("*"))
        result = self.check("de_DE").general()
        self.assertEqual({c.label for c in result if c.state == "bad"},
                         {"BIOS-Ordner", "Spielstände", "Laufzeitumgebung"})
        self.assertEqual(next(c for c in result if c.label == "BIOS-Ordner").action, "folders")
        self.assertEqual(before, set(self.root.rglob("*")))

    def test_missing_frontend_dependency_and_healthy_runtime(self):
        self.env["EMBERCADE_PREFIX"] = str(self.root / "staging")
        probe = SimpleNamespace(healthy=True, python_version="3.14")
        report = SimpleNamespace(healthy=False, closure=SimpleNamespace(missing=("test-library.so",)))
        with patch(MODULE + "probe_runtime", return_value=probe), \
             patch(MODULE + "ProductionLayout.frontend_runtime", return_value=report):
            result = self.check().general()
        self.assertEqual([c.detail for c in result if c.state != "good"], ["test-library.so"])

    def test_all_supported_paths_use_provider_resolution_and_no_emulator_opens(self):
        check = self.check()
        self.assertEqual(set(check.catalog), SUPPORTED_LAUNCH_SYSTEMS)
        check.prefetch(check.catalog)
        before = set(self.root.rglob("*"))
        for system in check.catalog:
            with self.subTest(system=system):
                results = check.system(system)
                self.assertEqual(results[0].label, "Emulator")
                self.assertIn(worst_state(results), {"good", "info", "bad", "unknown"})
                self.assertTrue(all(c.detail and c.label for c in results))
        self.assertEqual(self.choices.call_count, 1)
        self.assertEqual(before, set(self.root.rglob("*")))
        with self.assertRaises(ValueError):
            check.system("unsupported")

    def test_override_uses_batocera_paths_and_warns_without_blocking_others(self):
        self.paths.batocera_conf.write_text(
            'megacd["Example.cue"].core=missing\nmegacd.folder["/userdata/roms/segacd/US"].core=missing\n'
            'megacd["Example.cue"].emulator=libretro\nmegacd["Other.cue"].shader=none\n')
        check = self.check()

        def resolve(requests, *_):
            self.assertEqual([str(rom) for _, rom in requests], [
                "/userdata/roms/segacd/.embercade-system-check", "/userdata/roms/segacd/Example.cue",
                "/userdata/roms/segacd/US/.embercade-system-check"])
            return [CheckChoice("libretro", core) for core in ("genesisplusgx", "missing", "missing")]

        self.choices.side_effect = resolve
        self.core.side_effect = lambda _, name: {"available": name != "missing", "reason": "CORE_MISSING"}
        findings = check.system("megacd")
        self.assertEqual(worst_state(findings), "info")
        self.assertEqual([c.action for c in findings if c.state == "info"], ["core"])
        self.assertEqual(self.core.call_count, 2)

    @unittest.skipUnless(ProjectRuntime(PROJECT).python.is_file(), "Prepared pinned runtime required")
    def test_batched_adapter_uses_real_default_game_folder_and_wii_settings(self):
        self.paths.batocera_conf.write_text(
            'megacd.core=genesisplusgx\nmegacd.gpgx_region=pal\n'
            'megacd.folder["/userdata/roms/segacd/US"].gpgx_region=ntsc-u\n'
            'megacd["Special.cue"].gpgx_region=ntsc-j\nwii.emulatedwiimotes=false\n'
            'wii["Gamepad.rvz"].emulatedwiimotes=true\nwii["Default.rvz"].emulatedwiimotes=auto\n')
        folder = Path("/userdata/roms/segacd")
        requests = [("megacd", folder / path) for path in ("Base.cue", "US/Sample.cue", "US/Special.cue")]
        requests.extend(("wii", Path("/userdata/roms/wii") / name)
                        for name in ("test.wbfs", "Gamepad.rvz", "Default.rvz"))
        results = check_choices(requests, self.paths, ProjectRuntime(PROJECT), self.env)
        self.assertEqual([r.region for r in results[:3]], ["pal", "ntsc-u", "ntsc-j"])
        # Per-game Auto inherits the system choice in the pinned Batocera reader.
        self.assertEqual([r.wii_mode for r in results[3:]], ["remote", "gamepad", "remote"])
        self.paths.batocera_conf.write_text('wii.emulatedwiimotes=auto\nwii["Remote.rvz"].emulatedwiimotes=false\n')
        games = [("wii", Path("/userdata/roms/wii") / name) for name in ("Default.rvz", "Remote.rvz")]
        results = check_choices(games, self.paths, ProjectRuntime(PROJECT), self.env)
        self.assertEqual([r.wii_mode for r in results], ["auto", "remote"])

    def test_both_intellivision_files_are_required(self):
        self.set_requirements(*(BiosRequirement("intellivision", "Intellivision", f"bios/{name}", name, None)
                                for name in ("exec.bin", "grom.bin")))
        (self.bios / "exec.bin").touch()
        self.assertEqual([c.label for c in self.check().system("intellivision") if c.state == "bad"], ["grom.bin"])
        (self.bios / "grom.bin").touch()
        self.assertEqual(worst_state(self.check().system("intellivision")), "good")

    def test_megacd_region_specific_and_auto(self):
        self.set_requirements(*(BiosRequirement("megacd", "Sega CD", f"bios/{name}", name, None)
                                for name in ("bios_CD_E.bin", "bios_CD_U.bin", "bios_CD_J.bin")))
        self.assertEqual(worst_state(self.check().system("megacd")), "bad")
        (self.bios / "bios_CD_E.bin").touch()
        self.assertEqual(worst_state(self.check().system("megacd")), "info")
        self.choices.side_effect = lambda *a: [CheckChoice("libretro", "genesisplusgx", region="pal")]
        self.assertEqual(worst_state(self.check().system("megacd")), "good")
        self.choices.side_effect = lambda *a: [CheckChoice("libretro", "genesisplusgx", region="ntsc-u")]
        problems = [r for r in self.check().system("megacd") if r.state == "bad"]
        self.assertEqual([r.label for r in problems], ["bios_CD_U.bin"])

    def test_cdtv_aliases_satisfy_each_image_but_cannot_replace_the_other(self):
        self.set_requirements(*(BiosRequirement("amigacdtv", "CDTV", name, name, hashlib.md5(data).hexdigest())
                                for name, data in [("primary", b"A"), ("secondary", b"B"),
                                                   ("alt-a", b"A"), ("alt-b", b"B")]))
        (self.bios / "alt-a").write_bytes(b"A")
        problems = [r for r in self.check().system("amigacdtv") if r.state == "bad"]
        self.assertEqual([r.label for r in problems], ["secondary"])
        (self.bios / "secondary").write_bytes(b"B")
        self.assertEqual(worst_state(self.check().system("amigacdtv")), "good")

    def test_game_specific_route_blocks_only_the_selected_game(self):
        self.choices.side_effect = lambda *a: [CheckChoice("libretro", "snes9x")]
        self.core.return_value = {"available": False, "reason": "CORE_MISSING"}
        rom = self.roms / "Example.sfc"
        rom.touch()
        results = self.check("de").system("snes", rom=rom)
        self.assertEqual(self.choices.call_args.args[0], [("snes", rom)])
        self.assertEqual(worst_state(results), "bad")
        problem, = [c for c in results if c.state == "bad"]
        self.assertIn("snes9x_libretro.so", problem.advice)
        self.assertIn("libretro-snes9x", problem.advice)
        self.assertEqual(problem.detail, "snes9x fehlt")

    def test_selected_file_missing_reuses_launcher_contract(self):
        for system in ("snes", "ps3", "ps4"):
            with self.subTest(system=system):
                result = self.check().system(system, self.roms / "absent")
                self.assertEqual(result[0].state, "bad")
                self.assertEqual(result[0].label, "Game file")

    def test_config_error_and_timeout_are_not_missing_components(self):
        self.choices.side_effect = lambda *a: [None]
        self.assertEqual(worst_state(self.check().system("snes")), "unknown")
        self.core.assert_not_called()
        for bad in ("{}", "null", '[["libretro","test","bad-option"]]', '["bad"]', '[]'):
            with self.subTest(bad=bad), patch("embercade.batocera_config.subprocess.run",
                                              return_value=subprocess.CompletedProcess([], 0, stdout=bad)):
                self.assertEqual(check_choices([("snes", Path("test"))], self.paths,
                                                self.args["runtime"], self.env), [None])
        with patch("embercade.batocera_config.subprocess.run", side_effect=subprocess.TimeoutExpired([], 1)):
            self.assertEqual(check_choices([("snes", Path("test"))], self.paths,
                                            self.args["runtime"], self.env), [None])

    def test_override_changing_provider_on_unimplemented_route_blocks(self):
        self.choices.side_effect = lambda *a: [CheckChoice("unavailable", "unknown")]
        result = self.check().system("snes")
        self.assertEqual(worst_state(result), "bad")
        self.assertEqual(result[-1].action, "emulator")
        self.core.assert_not_called()

    def test_core_unverified_is_separate_from_concrete_missing_library(self):
        self.core.return_value = {"available": False, "reason": "CORE_INSPECTION_UNAVAILABLE"}
        self.assertEqual(worst_state(self.check().system("snes")), "unknown")
        self.core.return_value = {"available": False, "reason": "CORE_DEPENDENCIES_MISSING", "missing": ["xx.so"]}
        problems = [r for r in self.check().system("snes") if r.state == "bad"]
        self.assertEqual([(c.label, c.advice) for c in problems], [("Core", "xx.so")])

    def test_declared_application_override_has_priority_over_path(self):
        self.config["executables"] = {"dolphin": str(self.root / "removed")}
        self.assertEqual(worst_state(self.check().system("gamecube")), "bad")
        self.assertFalse((self.root / "launched").exists())

    def test_provider_dependency_unverified_vs_missing(self):
        for status, expected in (("UNVERIFIED", "unknown"), ("MISSING", "bad"),
                                 ("RUNTIME_DEPENDENCY_MISSING", "bad")):
            diagnosis = XeniaProviderStatus(status, "librequired.so")
            with self.subTest(status=status), patch(MODULE + "inspect_appimage_provider", return_value=diagnosis):
                result = self.check().system("ps4")
                self.assertEqual(worst_state(result), expected)
                if status == "RUNTIME_DEPENDENCY_MISSING":
                    self.assertIn("librequired.so", result[0].advice)

    def test_wii_selected_remote_no_hid_is_a_hint_without_active_probe(self):
        self.choices.side_effect = lambda *a: [CheckChoice("dolphin", "dolphin", "remote")]
        with patch(MODULE + "discover_wii_hid", return_value=()), \
             patch("embercade.wii.real_wiimote_connected", side_effect=AssertionError):
            self.assertEqual(worst_state(self.check().system("wii")), "info")
            self.choices.side_effect = lambda *a: [CheckChoice("dolphin", "dolphin", "auto")]
            self.assertEqual(worst_state(self.check().system("wii")), "good")

    def test_wii_dolphinbar_help_does_not_claim_or_probe_motionplus(self):
        slot = WiiHidDevice(Path("/dev/hidraw42"), "USB", "HJZ Mayflash Wiimote PC Adapter",
                            "hid-generic", True, 42)
        for mode in ("auto", "remote"):
            self.choices.side_effect = lambda *a: [CheckChoice("dolphin", "dolphin", mode)]
            for language, instruction in (("de", "nur den Nunchuk"), ("en", "only the Nunchuk")):
                with self.subTest(mode=mode, language=language), \
                     patch(MODULE + "discover_wii_hid", return_value=(slot,) * 4), \
                     patch("embercade.wii._remote_responds", side_effect=AssertionError):
                    rows = self.check(language).system("wii")
                    bar, = [row for row in rows if "DolphinBar" in row.detail]
                    self.assertEqual(bar.state, "good")
                    self.assertEqual("gamepad" in bar.detail.casefold(), mode == "auto")
                    self.assertNotIn("MotionPlus", bar.detail)
                    self.assertIn("MotionPlus", bar.advice)
                    self.assertIn(instruction, bar.advice)

    def test_wii_motionplus_advice_is_specific_to_usable_dolphinbar(self):
        with patch(MODULE + "discover_wii_hid", side_effect=AssertionError):
            self.assertEqual(self.check()._wii("gamepad").detail, "Gamepad")
        for transport, name, usable in (("USB", "Mayflash Wiimote PC Adapter", False),
                                        ("Bluetooth", "Mayflash Wiimote PC Adapter", True),
                                        ("USB", "Wii Remote", True)):
            device = WiiHidDevice(Path("/dev/hidraw42"), transport, name, "hid-generic", usable, 42)
            with self.subTest(device=device), patch(MODULE + "discover_wii_hid", return_value=(device,)):
                for mode in ("auto", "remote"):
                    finding = self.check()._wii(mode)
                    self.assertNotIn("DolphinBar", finding.detail)
                    self.assertNotIn("MotionPlus", finding.advice)

    def test_opera_one_correct_file_is_enough_and_case_error_explained(self):
        data = b"example firmware for checksum test"
        name = "panafz10.bin"
        with patch.dict("embercade.bios_inventory.OPERA_BIOS_HASHES",
                        {name: hashlib.md5(data).hexdigest(), "another.bin": "0" * 32}, clear=True):
            self.assertEqual(worst_state(self.check().system("3do")), "bad")
            (self.bios / name.upper()).write_bytes(data)
            states = self.check("de").system("3do")
            self.assertEqual(worst_state(states), "bad")
            self.assertIn("Groß-/Kleinschreibung", states[-1].detail)
            (self.bios / name.upper()).rename(self.bios / name)
            self.assertEqual(worst_state(self.check().system("3do")), "good")
            (self.bios / name).write_bytes(b"changed")
            self.assertEqual(worst_state(self.check().system("3do")), "bad")

    def test_pinned_rule_precedence_optional_hash_alternative_and_wrong_folder(self):
        expected = hashlib.md5(b"example").hexdigest()
        self.set_requirements(
            BiosRequirement("snes", "SNES", "bios/test", "test", expected, alternatives=("second",)),
            BiosRequirement("snes", "SNES", "bios/other", "other", None, core="other"))
        check = self.check()
        self.assertEqual(worst_state(check.system("snes")), "bad")
        (self.bios / "second").write_bytes(b"example")
        result = self.check().system("snes")
        self.assertEqual(worst_state(result), "good")
        self.assertIn("alternative", result[-1].detail)
        (self.bios / "second").rename(self.bios / "test")
        (self.bios / "test").write_bytes(b"other content")
        self.assertEqual(worst_state(self.check().system("snes")), "info")
        (self.bios / "sub").mkdir()
        (self.bios / "test").rename(self.bios / "sub/test")
        item = self.check().system("snes")[-1]
        self.assertEqual(item.state, "bad")
        self.assertIn("sub/test", item.advice)
        self.set_requirements(BiosRequirement("snes", "SNES", "bios/unneeded", "unneeded", None, optional=True))
        self.assertEqual(worst_state(self.check().system("snes")), "info")

    def test_unknown_metadata_and_unreadable_archive_are_not_success(self):
        self.set_requirements(BiosRequirement("snes", "SNES", "bios/file.zip", "file.zip", None, "file.bin"))
        target = self.bios / "file.zip"
        target.write_bytes(b"not an archive")
        self.assertEqual(worst_state(self.check().system("snes")), "unknown")
        with zipfile.ZipFile(target, "w") as archive:
            archive.writestr("file.bin", b"sample")
        self.assertEqual(worst_state(self.check().system("snes")), "good")
        (self.catalog / "bios-requirements.json").write_text('{"batocera_commit":"wrong"}')
        self.assertEqual(worst_state(self.check().system("snes")), "unknown")

    def test_ps2_accepts_another_bios_and_does_not_prepare_workspace(self):
        system = self.bios / "ps2"
        system.mkdir()
        resources = self.root / "resources"
        resources.mkdir()
        for filename in ("GameIndex.yaml", "patches.zip"):
            (resources / filename).touch()
        self.config["pcsx2"] = {"resources": str(resources)}
        self.assertEqual(worst_state(self.check().system("ps2")), "bad")
        self.assertFalse((self.paths.isolated_bios / "ps2").exists())
        (system / "other.ROM").write_bytes(b"alternative")
        self.assertEqual(worst_state(self.check().system("ps2")), "info")
        self.assertFalse((self.paths.isolated_bios / "ps2").exists())
        (system / "other.ROM").unlink()
        with self.assertRaises(Pcsx2BiosError):
            resolve_pcsx2_runtime(self.paths, self.config, self.env)

    def test_ps3_importable_is_distinct_from_installed_and_incomplete(self):
        (self.bios / "PS3UPDAT.PUP").touch()
        self.assertEqual(worst_state(self.check().system("ps3")), "bad")
        source = self.root / "existing installation"
        self.config["rpcs3"] = {"firmware_source": str(source)}
        version = Path("dev_flash/vsh/etc/version.txt")
        (source / version).parent.mkdir(parents=True)
        (source / version).write_text("release:04.9000:fake")
        self.assertEqual(worst_state(self.check().system("ps3")), "bad")
        (source / "dev_flash2").mkdir()
        (source / "dev_flash3").mkdir()
        self.assertEqual(worst_state(self.check().system("ps3")), "info")
        destination = self.paths.emulator_configs / "rpcs3"
        self.assertFalse(destination.exists())
        (destination / version).parent.mkdir(parents=True)
        (destination / version).write_text("release:04.9000:fake")
        self.assertEqual(worst_state(self.check().system("ps3")), "bad")
        (destination / "dev_flash2").mkdir()
        (destination / "dev_flash3").mkdir()
        self.assertEqual(worst_state(self.check().system("ps3")), "good")
        (destination / version).write_text("release:04.8000:fake")
        self.assertEqual(worst_state(self.check().system("ps3")), "bad")

    def test_xbox_checks_flash_mcpx_disk_and_untouched_optional_eeprom(self):
        missing = [c for c in self.check().system("xbox") if c.state == "bad"]
        self.assertEqual({Path(c.advice).name for c in missing},
                         {"Complex_4627.bin", "mcpx_1.0.bin", "xbox_hdd.qcow2"})
        for item in missing:
            Path(item.advice).write_bytes(b"fixture")
        self.assertEqual(worst_state(self.check().system("xbox")), "info")
        self.assertFalse(self.paths.saves.exists())
        self.assertFalse(self.paths.isolated_bios.exists())
        self.env["EMBERCADE_XEMU_EEPROM_SOURCE"] = str(self.root / "absent explicit seed")
        self.assertEqual(worst_state(self.check().system("xbox")), "bad")

    def test_ppsspp_assets_are_checked_without_symlinking(self):
        self.assertEqual(worst_state(self.check().system("psp")), "bad")
        source = self.root / "assets"
        (source / "lang").mkdir(parents=True)
        (source / "flash0").mkdir()
        (source / "ppge_atlas.zim").touch()
        self.env["EMBERCADE_PPSSPP_ASSETS"] = str(source)
        self.assertEqual(worst_state(self.check().system("psp")), "good")
        self.assertFalse(self.paths.isolated_bios.exists())
