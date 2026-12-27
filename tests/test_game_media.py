"""Offline selected-game checks with no writes to the collection."""
from pathlib import Path
import tempfile
import unittest
import zipfile
import zlib

from embercade.game_media import game_files, parent_check
from embercade.paths import EmbercadePaths


def tr(en, de):
    return de


class MediaTests(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.paths = EmbercadePaths.from_environment(
            {"HOME": home, "EMBERCADE_ROMS_ROOT": home + "/games", "EMBERCADE_BIOS_ROOT": home + "/bios"})
        self.folder = self.paths.rom_root / "psx"
        self.folder.mkdir(parents=True)

    def check(self, name):
        return list(game_files(self.paths, "psx", self.folder / name, tr))

    def test_playlist_cue_and_missing_bin(self):
        playlist = self.folder / "Example.m3u"
        playlist.write_text("\ufeff#EXTM3U\r\n#EXTINF:12,Disc\r\nGame.cue\r\n")
        self.assertIn("Game.cue", self.check(playlist)[0].advice)
        cue = self.folder / "Game.cue"
        cue.write_text('file "Track one.bin" BINARY\n    TRACK 01 MODE1/2352\n FILE Track2.bin BINARY\n')
        (self.folder / "Track one.bin").touch()
        self.assertIn("Track2.bin", self.check(playlist)[0].advice)
        self.assertEqual("bad", self.check(cue)[0].state)
        (self.folder / "Track2.bin").touch()
        self.assertEqual("good", self.check(playlist)[0].state)
        self.assertEqual("good", self.check(cue)[0].state)

    def test_untrusted_or_oversized_descriptors(self):
        file = self.folder / "User.m3u"
        for text in ("https://example.org/x", "/etc/passwd", "\x00", "", "a" * 262145, "../..\\file"):
            file.write_text(text)
            self.assertEqual(self.check(file)[0].state, "unknown")
        cue = self.folder / "Bad.cue"
        cue.write_text("REM not a file")
        self.assertEqual(self.check(cue)[0].state, "unknown")

    def test_missing_disc_numbers_letters_and_roman(self):
        for marker, start, end, gap in (("CD", "1", "3", "2"), ("Disc", "A", "C", "B"),
                                        ("Disk", "I", "III", "II")):
            a = self.folder / f"Game ({marker} {start}).chd"
            b = self.folder / f"Game ({marker} {end}) (Bonus).chd"
            a.touch()
            b.touch()
            self.assertEqual(self.check(a)[0].detail, f"CD {gap} fehlt")
            (self.folder / f"Game ({marker} {gap}).chd").touch()
            self.assertFalse(self.check(b))

    def test_declared_total_and_different_edition(self):
        a = self.folder / "Example (Europe) (Disc 1 of 2).chd"
        a.touch()
        (self.folder / "Example (USA) (Disc 2 of 2).chd").touch()
        (self.folder / "Example (Europe) (Disc 2 of 2).iso").touch()
        self.assertEqual("CD 2 von 2 fehlt", self.check(a)[0].detail)
        self.assertFalse(self.check("Example 3.chd"))

    def test_arcade_catalog_explicit_dependency_and_non_merged_set(self):
        dat = self.paths.bios_root / "mame2003-plus/mame2003-plus.xml"
        dat.parent.mkdir(parents=True)
        rom = self.folder / "child.zip"
        with zipfile.ZipFile(rom, "w") as archive:
            archive.writestr("unique", b"child")
        def result():
            return parent_check(self.paths, rom, "mame078plus", tr)
        self.assertIsNone(result())
        dat.write_text('<mame><game name="child" cloneof="base" romof="base">'
                       f'<rom merge="shared" size="4" crc="{zlib.crc32(b"test"):08x}"/></game></mame>')
        self.assertIn("base.zip", result().detail)
        (self.folder / "base.7z").touch()
        self.assertIsNone(result())
        (self.folder / "base.7z").unlink()
        with zipfile.ZipFile(rom, "a") as archive:
            archive.writestr("shared", b"test")
        self.assertIsNone(result())
        # A partial copy can end in the middle of the ZIP directory footer.
        original = rom.read_bytes()
        for missing in (1, 18):
            with self.subTest(missing=missing):
                rom.write_bytes(original[:-missing])
                self.assertIsNone(result())
        rom.write_bytes(original)
        dat.write_text('<!DOCTYPE x [<!ENTITY x "x">]><mame/>')
        self.assertIsNone(result())
