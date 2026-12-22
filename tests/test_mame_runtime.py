"""Exercise the pinned MAME generators without loading a core or a game."""

import os
from pathlib import Path
import shlex
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from embercade.batocera_config import check_choices, resolve_system_choice
from embercade.controller import ControllerDevice
from embercade.launcher import create_launch_plan, prepare_launch_layout
from embercade.paths import EmbercadePaths
from embercade.runtime import ProjectRuntime
from graphics_helpers import with_graphics_probe


class MameRuntimeTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="mame test ")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        project = Path(__file__).resolve().parents[1]
        self.runtime = ProjectRuntime(project)
        cores = root / "cores"
        cores.mkdir()
        for filename in ("mame", "mame2003_plus"):
            (cores / f"{filename}_libretro.so").write_bytes(b"\x7fELFfixture")
        binary = root / "retroarch"
        binary.write_text("#!/bin/sh\nexit 99\n")
        binary.chmod(0o700)
        self.environment = {
            "PATH": f"{root}:{os.environ['PATH']}",
            "HOME": str(root / "home"),
            "EMBERCADE_DISPLAY_WIDTH": "1280",
            "EMBERCADE_DISPLAY_HEIGHT": "720",
        }
        self.config = {
            "paths": {"bios": str(root / "BIOS"), "roms": str(root / "ROMs")},
            "libretro": {"cores": str(cores)},
        }
        self.paths = EmbercadePaths.from_environment(self.environment, config=self.config)
        self.paths.bios.mkdir()
        prepare_launch_layout(self.paths, project)
        self.pad = ControllerDevice(
            index=0, guid="030081b85e0400008e02000010010000", name="Xbox 360 Controller",
            device_path=Path("/dev/input/event23"), buttons=11, hats=1, axes=6,
            mapping="test mapping", real_name="Microsoft X-Box 360 pad",
            usb_vendor="045e", usb_product="028e", kernel_driver="xpad",
        )
        self.retroarch = self.paths.emulator_configs / "retroarch"

    def test_auto_and_explicit_choices_use_the_same_pinned_config_and_launcher(self):
        rom = self.paths.roms / "mame" / "sample.zip"
        rom.parent.mkdir(parents=True, exist_ok=True)
        rom.touch()
        (Path(self.config["libretro"]["cores"]) / "fbneo_libretro.so").write_bytes(b"\x7fELFfixture")
        system = 'mame.emulator=libretro\nmame.core=mame078plus\n'
        folder = f'mame.folder["{rom.parent}"].core=mame\n'
        game = 'mame["sample.zip"].emulator=libretro\nmame["sample.zip"].core=fbneo\n'
        for settings, expected in (("", "fbneo"), (system, "mame078plus"), (folder, "mame"),
                                   (system + folder + game, "fbneo"), (system + game, "fbneo"),
                                   ("mame.core=auto\n", "fbneo")):
            with self.subTest(settings=settings), patch("embercade.mame.select_core", return_value="fbneo") as select:
                self.paths.batocera_conf.write_text(settings)
                plan = create_launch_plan(system="mame", rom=rom, paths=self.paths, runtime=self.runtime,
                                          config=self.config, environment=self.environment, dry_run=True,
                                          controller=self.pad)
                self.assertEqual(plan.core_name, expected)
                self.assertEqual(plan.environment["EMBERCADE_LIBRETRO_CORE_NAME"], expected)
                self.assertEqual(select.called, settings in ("", "mame.core=auto\n"))
                route, = check_choices([("mame", rom)], self.paths, self.runtime, self.environment)
                self.assertEqual(route.core_forced, not select.called)
                self.assertEqual(self.paths.batocera_conf.read_text(), settings)

    def launch(self, system, name, core="mame", *, fails=False):
        rom = self.paths.roms / system / name
        rom.parent.mkdir(parents=True, exist_ok=True)
        rom.touch()
        self.paths.batocera_conf.write_text(
            f'{system}.folder["{rom.parent}"].emulator=libretro\n'
            f'{system}.folder["{rom.parent}"].core={core}\n'
        )
        choice = resolve_system_choice(
            system=system, rom=rom, paths=self.paths, runtime=self.runtime,
            environment=self.environment,
        )
        self.assertEqual(choice.core, core)
        self.assertTrue(choice.emulator_forced and choice.core_forced)
        plan = with_graphics_probe(create_launch_plan(
            system=system, rom=rom, paths=self.paths, runtime=self.runtime,
            config=self.config, environment=self.environment, dry_run=True,
            controller=self.pad, batocera_choice=choice,
        ))
        result = subprocess.run(
            plan.command, env=dict(plan.environment), text=True, capture_output=True, timeout=30
        )
        if fails:
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("EMBERCADE_FINAL_COMMAND=", result.stdout)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        command = next(line.partition("=")[2] for line in result.stdout.splitlines()
                       if line.startswith("EMBERCADE_FINAL_COMMAND="))
        return Path(shlex.split(command)[-1])

    def test_commands_use_pinned_tables_controller_and_private_cache(self):
        for system, name, driver, media in (
            ("mame", "rdft.zip", "rdft", None),
            ("neogeo", "mslug.zip", "mslug", None),
            ("gameandwatch", "gnw_dkong.zip", "gnw_dkong", None),
            ("bk", "Blank Tape.bin", "bk001001", "-cass"),
            ("tvc", "Blank Tape.cas", "tvc64p", "-cass"),
            ("uzebox", "Sample Game.uze", "uzebox", "-cart"),
        ):
            with self.subTest(system=system):
                rom = self.paths.roms / system / name
                rom.parent.mkdir(parents=True)
                sidecar = Path(f"{rom}.cmd")
                sidecar.write_text("untrusted -plugin unwanted")
                target = self.paths.cache / "lr-mame" / system / f"{rom.stem}.cmd"
                target.parent.mkdir(parents=True)
                other = target.parent / "other.cmd"
                other.write_text("keep")
                target.symlink_to(sidecar)
                self.assertEqual(self.launch(system, name), target)
                self.assertFalse(target.is_symlink())
                args = shlex.split(target.read_text())
                self.assertEqual(args[0], driver)
                self.assertNotIn("-plugin", args)
                self.assertEqual(sidecar.read_text(), "untrusted -plugin unwanted")
                self.assertEqual(other.read_text(), "keep")
                self.assertIn(str(self.paths.bios), args[args.index("-rompath") + 1].split(";"))
                if media:
                    self.assertEqual(args[args.index(media) + 1], str(rom))
                cfg = Path(args[args.index("-cfg_directory") + 1]) / "default.cfg"
                controls = ElementTree.parse(cfg)
                self.assertTrue(controls.findall(".//input/port"))
                if system == "mame":
                    self.assertIn("JOYCODE_1_SELECT", controls.findtext(".//port[@type='COIN1']/newseq"))
                    self.assertIn("JOYCODE_1_START", controls.findtext(".//port[@type='START1']/newseq"))
                self.assertEqual(list(self.paths.bios.iterdir()), [])

    def test_invalid_driver_and_quoted_media_do_not_become_commands(self):
        self.launch("mame", "rdft -plugin bad.zip", fails=True)
        self.launch("uzebox", 'sample" -plugin bad.uze', fails=True)
        self.assertFalse(list(self.paths.cache.rglob("*.cmd")))

    def test_existing_links_cannot_redirect_writes_to_bios(self):
        (self.paths.cache / "lr-mame").symlink_to(self.paths.bios)
        self.launch("mame", "rdft.zip", fails=True)
        (self.retroarch / "mame2003-system").symlink_to(self.paths.bios)
        self.launch("mame", "rdft.zip", "mame078plus", fails=True)
        self.assertEqual(list(self.paths.bios.iterdir()), [])

    def test_mame2003_plus_writable_system_is_private_and_core_specific(self):
        private = self.retroarch / "mame2003-system"
        directory = private / "mame2003-plus"
        settings = self.retroarch / "retroarchcustom.cfg"
        rom = self.launch("mame", "rdft.zip", "mame078plus")
        self.assertEqual(rom, self.paths.roms / "mame/rdft.zip")
        self.assertIn(f'system_directory = "{private}"', settings.read_text())
        self.assertTrue(directory.is_dir())
        self.assertEqual(list(self.paths.bios.iterdir()), [])
        original = self.paths.bios / "mame2003-plus"
        (original / "samples").mkdir(parents=True)
        (original / "hiscore.dat").write_text("first")
        self.launch("mame", "rdft.zip", "mame078plus")
        scores = directory / "hiscore.dat"
        self.assertEqual(scores.read_text(), "first")
        self.assertFalse(scores.is_symlink())
        self.assertTrue((directory / "samples").samefile(original / "samples"))
        scores.write_text("preserved")
        self.launch("mame", "rdft.zip", "mame078plus")
        self.assertEqual(scores.read_text(), "preserved")
        self.assertEqual((original / "hiscore.dat").read_text(), "first")
        self.launch("mame", "rdft.zip")
        self.assertIn(f'system_directory = "{self.paths.bios}"', settings.read_text())
