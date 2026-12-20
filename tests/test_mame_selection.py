"""Small synthetic ZIPs and driver records. Never distribute game data."""

import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zipfile

from embercade import mame
from embercade.cores import LibretroCoreResolver, SearchDirectory
from embercade.ui_data import customize_production_systems, session_systems
from tests.test_imports import elf


class ArcadeChoiceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.rom = self.root / "sample.ZIP"
        with zipfile.ZipFile(self.rom, "w") as archive:
            archive.comment = b"collection"
            archive.writestr("a.bin", b"first")
            archive.writestr("b.bin", b"second")
            archive.writestr("clone/c.bin", b"third")
        self.records = mame._signatures(self.rom)
        self.assertEqual(len(self.records), 2)
        self.marker = b"\0sample\0"
        self.crc = b"".join(f"c:{crc:08x}#".encode() for _, crc in self.records)
        self.burn = b"".join(struct.pack("<II", size, crc) for size, crc in self.records)
        self.environment = {"HOME": str(self.root), "PATH": os.environ["PATH"]}
        self.config = {"libretro": {"cores": str(self.root)}}
        self.resolver = LibretroCoreResolver(core_directories=[SearchDirectory(self.root, "fixture", "user", True)])
        self.default = self.root / "mame2003_plus_libretro.so"
        self.alternative = self.root / "fbneo_libretro.so"
        self.default.write_bytes(elf() + b"\0other\0" + self.crc)
        self.alternative.write_bytes(elf() + self.marker + self.burn)

    def select(self):
        return mame.select_core(self.rom, "mame078plus", self.resolver)

    def test_driver_in_new_binary_replaces_fallback_without_changing_settings(self):
        before = self.rom.read_bytes()
        with patch("embercade.core_release.inspect") as inspect:
            self.assertEqual(self.select(), "fbneo")
            self.default.write_bytes(elf() + self.marker + self.crc)
            self.assertEqual(self.select(), "mame078plus")
            self.assertEqual(inspect.call_count, 2)
        self.assertEqual(self.rom.read_bytes(), before)

    def test_crc_or_name_alone_does_not_trigger_a_switch(self):
        with patch("embercade.core_release.inspect") as inspect:
            for body in (self.marker, self.burn, self.marker + self.burn[:-1],
                         b"\0sample2\0" + self.burn, b"\0notsample\0" + self.burn):
                self.alternative.write_bytes(elf() + body)
                self.assertEqual(self.select(), "mame078plus")
            inspect.assert_not_called()

    def test_reject_incompatible_alternative_and_support_mame_hashes(self):
        with patch("embercade.core_release.inspect", side_effect=mame.core_release.CoreUpdateError("incompatible")):
            self.assertEqual(self.select(), "mame078plus")
        self.alternative.unlink()
        modern = self.root / "mame_libretro.so"
        with patch("embercade.core_release.inspect"):
            modern.write_bytes(elf() + self.marker + self.crc.replace(b"c:", b"R"))
            self.assertEqual(self.select(), "mame")
            modern.unlink()
            (self.root / "mame2010_libretro.so").write_bytes(elf() + self.marker + self.crc)
            self.assertEqual(self.select(), "mame2010")

    def test_zip64_locator_never_overrides_directory_bounds(self):
        data = bytearray(self.rom.read_bytes())
        pos = data.rfind(b"PK\x05\x06") - 20
        data[pos:pos + 4] = b"PK\x06\x07"
        self.rom.write_bytes(data)
        with patch("zipfile.ZipFile", side_effect=AssertionError):
            self.assertEqual(self.select(), "mame078plus")

    def test_nondestructive_fallback_for_bad_small_or_unsupported_archives(self):
        with patch.object(self.resolver, "resolve", side_effect=AssertionError):
            for value in (b"", b"bad", b"PK\x05\x06", self.rom.read_bytes()[:-1]):
                self.rom.write_bytes(value)
                self.assertEqual(self.select(), "mame078plus")
            with zipfile.ZipFile(self.rom, "w") as archive:
                archive.writestr("only", b"one")
            self.assertEqual(self.select(), "mame078plus")
            for name in ("sample.7z", "sample.chd", "not a driver.zip"):
                self.assertEqual(mame.select_core(self.root / name, "mame", self.resolver), "mame")

    def test_session_keeps_full_packaged_catalog_and_filters_missing_cores(self):
        source, target = self.root / "package.cfg", self.root / "session.cfg"
        source.write_text('<systemList><system><name>mame</name><command/><path/>'
                          '<emulators><emulator name="mame"/></emulators></system></systemList>')
        customize_production_systems(source, systems=frozenset({"mame"}))
        original = source.read_bytes()
        self.assertEqual([x.text for x in ET.parse(source).iter("core")], list(mame.MAME_CORES))
        def available():
            with patch.object(LibretroCoreResolver, "from_host", return_value=self.resolver):
                session_systems(source, target, self.config, self.environment)
            tree = ET.parse(target)
            self.assertEqual(tree.findtext("system/name"), "mame")
            self.assertIsNone(tree.find(".//emulator[@name='mame']"))
            return [x.text for x in tree.iter("core")]
        self.assertEqual(available(), ["mame078plus", "fbneo"])
        self.default.write_bytes(b"\x7fELF")
        self.alternative.unlink()
        self.assertEqual(available(), [])
        self.assertEqual(source.read_bytes(), original)
