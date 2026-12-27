"""One-launch media selection and strict save/ROM isolation."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from embercade.disc_sets import with_disc_set
from embercade.launcher import LaunchPlan


def names(*paths):
    return ",".join(p.name.encode().hex() for p in paths)


class DiscSetTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.runtime = self.home / "Runtime root"
        self.folder = self.home / "ROMs"
        self.folder.mkdir()
        self.discs = [self.folder / f"L'été, 100% (Disc {n}).chd" for n in (1, 2)]
        for p in self.discs:
            p.touch()
        self.plan = LaunchPlan(("launch", str(self.discs[0])), {"X": "1"}, Path("/retroarch"), None,
                               self.discs[0], system="psx", emulator="libretro", core_name="mednafen_psx")
        self.key = "EMBERCADE_DISC_PLAYLIST"

    def test_disc_one_name_settings_saves_and_cleanup(self):
        before = list(self.folder.iterdir())
        for system, core in (("psx", "mednafen_psx"), ("psx", "swanstation"), ("saturn", "beetle-saturn"),
                             ("dreamcast", "flycast"), ("megacd", "genesisplusgx")):
            plan = replace(self.plan, system=system, core_name=core)
            with with_disc_set(plan, self.runtime, names(*self.discs)) as launched:
                playlist = Path(launched.environment[self.key])
                self.assertEqual(launched.command, plan.command)
                self.assertEqual(launched.rom.stem, playlist.stem)
                self.assertTrue(playlist.is_relative_to(self.runtime))
                lines = playlist.read_text().splitlines()
                self.assertEqual([(playlist.parent / line).resolve() for line in lines], self.discs)
                if system == "megacd":
                    self.assertFalse(any(Path(line).is_absolute() for line in lines))
                self.assertNotIn(self.key, plan.environment)
            self.assertFalse(playlist.parent.exists())
            self.assertEqual(list(self.folder.iterdir()), before)

    def test_unavailable_directory_or_launch_failure(self):
        self.runtime.touch()
        with with_disc_set(self.plan, self.runtime, names(*self.discs)) as launch:
            self.assertNotIn(self.key, launch.environment)
        self.runtime.unlink()
        with self.assertRaises(RuntimeError):
            with with_disc_set(self.plan, self.runtime, names(*self.discs)) as launch:
                playlist = Path(launch.environment[self.key])
                raise RuntimeError
        self.assertFalse(playlist.exists())

    def test_user_playlist_manual_later_disc_and_unsupported_core_stay_direct(self):
        existing = self.folder / "Collection.m3u"
        existing.write_text("#EXTM3U\n")
        for plan in (replace(self.plan, rom=existing), replace(self.plan, rom=self.discs[1]),
                     replace(self.plan, system="saturn", core_name="yabasanshiro"),
                     replace(self.plan, system="wii", emulator="dolphin")):
            with with_disc_set(plan, self.runtime, names(*self.discs)) as launch:
                self.assertNotIn(self.key, launch.environment)
                self.assertEqual(launch.rom, plan.rom)
        with with_disc_set(self.plan, self.runtime, None) as launch:
            self.assertIs(launch, self.plan)
        self.assertEqual(existing.read_text(), "#EXTM3U\n")

    def test_cross_folder_broken_or_stale_sets_fall_back(self):
        first, second = self.discs
        link = self.folder / "link.chd"
        link.symlink_to(second)
        newline = self.folder / "X\nY.chd"
        newline.touch()
        other = self.folder / "test.cue"
        other.touch()
        for token in ("xyz", "00", "ff", names(first), names(first, link), names(first, first),
                      names(first, other), names(first, newline), names(first, self.folder / "missing.chd"),
                      names(first) + "," + b"../secret.chd".hex(), "0" * 17000):
            with with_disc_set(self.plan, self.runtime, token) as launch:
                self.assertNotIn(self.key, launch.environment)
        self.assertFalse(self.runtime.exists())

    def test_dreamcast_one_unique_gdi_in_each_numbered_folder(self):
        files = []
        for n in (1, 2):
            directory = self.folder / f"Title (Disc {n} of 2)[!]"
            directory.mkdir()
            files.append(directory / f"Title Disk{n}.gdi")
            files[-1].touch()
        plan = replace(self.plan, system="dreamcast", core_name="flycast", rom=files[0])
        with with_disc_set(plan, self.runtime, "folders") as launch:
            self.assertEqual(Path(launch.environment[self.key]).read_text().splitlines(), list(map(str, files)))
        (files[1].parent / "another.gdi").touch()
        with with_disc_set(plan, self.runtime, "folders") as launch:
            self.assertNotIn(self.key, launch.environment)
