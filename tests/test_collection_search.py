"""Bounded read-only discovery in isolated game and support folders."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from embercade import collection_search as discovery
from embercade.core_release import CoreUpdateError
from embercade.setup_flow import SetupError


class CollectionSearch(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.home / "My library"
        self.root.mkdir()
        catalog = ET.fromstring("<systemList>" + "".join(
            f"<system><name>{name}</name><path>/userdata/roms/{name}</path>"
            f"<extension>{ext}</extension></system>" for name, ext in
            (("snes", ".sfc .zip"), ("megadrive", ".md"), ("psp", ".iso"), ("ps3", ".ps3"),
             ("ps4", ".ps4"), ("xbox", ".iso"), ("xbox360", ".iso .xex"))
        ) + "</systemList>")
        self.catalog = self.enterContext(patch.object(discovery.core_updates, "_catalog", return_value=catalog))

    def file(self, name):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return path

    def psp(self, name):
        folder = self.file(name + "/ppge_atlas.zim").parent
        (folder / "lang").mkdir()
        (folder / "flash0").mkdir()
        return folder

    def test_support_folders_named_like_systems_are_not_game_libraries(self):
        self.file("Cabinet/Arcade collection/snes/One.SFC")
        self.file("Cabinet/Arcade collection/megadrive/Nested/Two.md")
        self.file("Tools/ps4/emulator.AppImage")
        self.file("Emulators/xbox360/Xenia.APPIMAGE")
        self.file("Elsewhere/snes/snes9x_libretro.so")
        assets = self.psp("Data/psp")
        firmware = self.file("Downloads/ps3/PS3UPDAT.PUP")
        before = set(self.root.rglob("*"))
        result = discovery.search(self.root)
        self.assertEqual(result.libraries, (self.root / "Cabinet/Arcade collection",))
        self.assertEqual(result.apps, (self.root / "Emulators/xbox360", self.root / "Tools/ps4"))
        self.assertEqual(result.cores, (self.root / "Elsewhere/snes",))
        self.assertEqual(result.psp, assets)
        self.assertEqual(result.pup, firmware)
        self.assertFalse(result.limited)
        self.assertEqual(set(self.root.rglob("*")), before)

    def test_appimages_in_and_beside_system_folders_and_multiple_libraries(self):
        self.file("First/xbox360/Title.ISO")
        self.file("First/xbox360/Xenia.AppImage")
        self.file("First/Emulator.AppImage")
        self.file("Second/ps4/Title.ps4/eboot.bin")
        self.file("Second/ps4/ShadPS4.AppImage")
        self.file("Second/ps3/Game/PS3_GAME/FindMe.AppImage")
        result = discovery.search(self.root)
        self.assertEqual(result.libraries, (self.root / "First", self.root / "Second"))
        self.assertEqual(result.apps, (self.root / "First", self.root / "First/xbox360", self.root / "Second/ps4"))

    def test_nested_bios_is_not_a_library_and_multiple_asset_sets_are_not_guessed(self):
        self.file("roms/snes/Title.sfc")
        self.file("firmware/ps3/PS3UPDAT.PUP")
        psp = self.psp("BIOS/psp")
        for file in ("Complex_4627.bin", "mcpx_1.0.bin", "xbox_hdd.qcow2"):
            self.file("BIOS/vendor/xbox/" + file)
        result = discovery.search(self.root)
        self.assertEqual(result.bios, self.root / "BIOS")
        self.assertEqual(result.libraries, (self.root / "roms",))
        self.assertEqual(result.psp, psp)
        self.assertEqual(result.xbox, self.root / "BIOS/vendor/xbox")
        self.psp("Second/custom")
        self.assertEqual(discovery.search(self.root).psp, psp)
        self.psp("BIOS/second")
        self.file("Second/ps3updat.pup")
        ambiguous = discovery.search(self.root)
        self.assertIsNone(ambiguous.psp)
        self.assertIsNone(ambiguous.pup)

    def test_symlinks_hidden_artwork_and_game_subdirectories_are_not_followed(self):
        outside = self.home / "other"
        outside.mkdir()
        (outside / "Other.AppImage").touch()
        (self.root / "bios").symlink_to(outside, target_is_directory=True)
        (self.root / "link.AppImage").symlink_to(outside / "Other.AppImage")
        self.file("roms/snes/Games/Sample.sfc")
        self.file("roms/snes/Games/NotAProgram.AppImage")
        self.file("roms/snes/Games/nested/unknown_libretro.so")
        self.file("images/art/Unrelated.AppImage")
        self.file(".private/No.AppImage")
        assets = self.psp("Assets")
        (assets / "lang").rmdir()
        (assets / "lang").symlink_to(outside, target_is_directory=True)
        original = os.scandir
        with patch.object(os, "scandir", wraps=original) as scan:
            result = discovery.search(self.root)
        visited = {call.args[0] for call in scan.call_args_list}
        self.assertEqual(visited, {self.root, self.root / "roms", self.root / "roms/snes", assets})
        self.assertEqual(result.libraries, (self.root / "roms",))
        self.assertFalse(result.apps or result.cores or result.psp or result.bios)

    def test_empty_collection_and_cancel_before_or_during_discovery(self):
        self.assertEqual(discovery.search(self.root).libraries, (self.root,))
        folder = self.root / "Spiele"
        folder.mkdir()
        self.assertEqual(discovery.search(self.root).libraries, (folder,))
        with self.assertRaises(SetupError):
            discovery.search(self.root / "offline")
        self.catalog.reset_mock()
        with self.assertRaisesRegex(CoreUpdateError, "cancelled"):
            discovery.search(self.root, lambda: True)
        self.catalog.assert_not_called()
        calls = iter((False, False, True))
        with self.assertRaisesRegex(CoreUpdateError, "cancelled"):
            discovery.search(self.root, lambda: next(calls))

    def test_general_scan_is_bounded_and_independent_from_large_game_directories(self):
        self.file("roms/snes/One.sfc")
        self.file("roms/snes/Two.sfc")
        self.file("roms/snes/Three.sfc")
        self.file("Support/Some.AppImage")
        with patch.object(discovery, "_SYSTEM_SAMPLE", 1):
            result = discovery.search(self.root)
        self.assertEqual(result.libraries, (self.root / "roms",))
        self.assertEqual(result.apps, (self.root / "Support",))
        self.assertFalse(result.limited)
        with patch.object(discovery, "_MAX_ENTRIES", 1):
            self.assertTrue(discovery.search(self.root).limited)
        with patch.object(discovery, "_MAX_FOLDERS", 1):
            self.assertTrue(discovery.search(self.root).limited)

    def test_large_bios_tree_backups_and_unknown_consoles_do_not_hide_tools(self):
        self.file("roms/snes/One.sfc")
        for number in range(20):
            self.file(f"bios/old{number}/unused.bin")
            self.file(f"roms/not-supported{number}/irrelevant.AppImage")
        self.file("2025-backup/bios/psp/NotAProgram.AppImage")
        self.file("Sicherung/roms/ps4/Game.ps4/eboot.bin")
        self.file("Utility tools/AppImages/Emulator.AppImage")
        self.file("Utility tools/Third party cores/snes9x_libretro.so")
        self.file("Utility tools/BIOS/Complex_4627.bin")
        self.file("Utility tools/BIOS/mcpx_1.0.bin")
        self.file("Utility tools/BIOS/xbox_hdd.qcow2")
        psp = self.psp("bios/PPSSPP/assets")
        self.psp("Utility tools/Assets/PPSSPP")
        with patch.object(discovery, "_MAX_FOLDERS", 14), patch.object(os, "scandir", wraps=os.scandir) as scan:
            result = discovery.search(self.root)
        visited = [call.args[0] for call in scan.call_args_list]
        self.assertEqual(len(set(visited)), len(visited))
        self.assertFalse(any("backup" in path.name or "Sicherung" in path.name
                             or "not-supported" in path.name for path in visited))
        self.assertTrue(result.limited)
        self.assertEqual(result.libraries, (self.root / "roms",))
        self.assertEqual(result.apps, (self.root / "Utility tools/AppImages",))
        self.assertEqual(result.cores, (self.root / "Utility tools/Third party cores",))
        self.assertEqual(result.bios, self.root / "bios")
        self.assertEqual(result.psp, psp)
        self.assertEqual(result.xbox, self.root / "Utility tools/BIOS")
