"""Exercise the prepared PCSX2 and Dolphin generators without launching games."""

import asyncio
from configparser import ConfigParser
from itertools import permutations
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch


class _Config(dict):
    use_guns = False
    use_wheels = False

    def get_bool(self, key, default=False, return_values=(True, False)):
        return return_values[0 if self.get(key, default) else 1]


def _read(path):
    settings = ConfigParser(interpolation=None)
    with path.open(encoding="utf-8-sig") as stream:
        settings.read_file(stream)
    return settings


class ControllerAssignmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        project = Path(__file__).resolve().parents[1]
        packages = next((project / ".work/runtime/venv/lib").glob("python*/site-packages"), None)
        if packages is None:
            raise unittest.SkipTest("Prepare the pinned emulator runtime first")
        cls.enterClassContext(patch.object(sys, "path", [str(packages), *sys.path]))
        cls.enterClassContext(patch.dict(sys.modules))
        from batocera_launch_dolphin import controllers
        from batocera_launch_pcsx2 import emulator

        cls.dolphin = controllers
        cls.pcsx2 = emulator

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {
            "EMBERCADE_DESKTOP": "1",
            "EMBERCADE_PCSX2_BIOS_DIR": str(self.root / "bios"),
            "EMBERCADE_EXIT_HOTKEY": "back-start",
        }))
        self.enterContext(patch.object(self.pcsx2, "CACHE", self.root / "cache"))
        self.enterContext(patch.object(self.pcsx2, "get_vulkan_info", AsyncMock(return_value=None)))
        self.enterContext(patch.object(self.dolphin, "DOLPHIN_CONFIG", self.root))
        self.emulator = SimpleNamespace(
            config_dir=self.root, config=_Config(), metadata={}, guns=[], wheels={},
            roms_dir=self.root / "roms", _wheel_type="", _use_emulator_wheels=False,
        )
        self.pads = [
            SimpleNamespace(real_name=f"Pad {n}", device_path=f"fixture-{n}", inputs={})
            for n in range(1, 5)
        ]

    def _ps2(self, order, maximum):
        self.emulator.controllers = [
            SimpleNamespace(index=index, guid="0" * 32, inputs={"start": True}) for index in order
        ]
        self.emulator.config["pcsx2_multitap"] = str(maximum)
        asyncio.run(self.pcsx2.Pcsx2._configure_ini(self.emulator))
        return _read(self.root / "inis/PCSX2.ini")

    def test_pcsx2_multitap_follows_player_order_independent_of_sdl_indices(self):
        for count in (2, 3, 4):
            for maximum in (2, 4, 8):
                for order in permutations(range(count)):
                    with self.subTest(order=order, maximum=maximum):
                        ini = self._ps2(order, maximum)
                        # A single multitap occupies port 1, with Pad2 left for port 2.
                        slots = (1, 3, 4, 5) if count > 2 and maximum > 2 else (1, 2)
                        self.assertEqual(
                            {s: ini[s]["Start"] for s in ini if s.startswith("Pad") and s != "Pad"},
                            {f"Pad{s}": f"SDL-{i}/Start" for s, i in zip(slots, order)},
                        )
                        self.assertEqual(ini["Hotkeys"]["ShutdownVM"],
                                         f"SDL-{order[0]}/Back & SDL-{order[0]}/Start")

    def test_pcsx2_native_overrides_and_both_multitaps_remain_available(self):
        (self.root / "inis").mkdir()
        (self.root / "inis/embercade-native-pads.ini").write_text("[Pad3]\nCross = Keyboard/X\n")
        os.environ["EMBERCADE_EXIT_HOTKEY"] = "guide-start"
        ini = self._ps2((2, 0, 1, 3), 4)
        self.assertEqual(ini["Pad3"]["Cross"], "Keyboard/X")
        self.assertEqual(ini["Pad3"]["Start"], "SDL-0/Start")
        self.assertEqual(ini["Hotkeys"]["ShutdownVM"], "SDL-2/Guide & SDL-2/Start")
        ini = self._ps2((4, 0, 2, 1, 3, 7, 6, 5), 8)
        self.assertEqual(ini["Pad2"]["Start"], "SDL-0/Start")
        self.assertEqual(ini["Pad8"]["Start"], "SDL-5/Start")

    def _wiimotes(self, filename="sample.iso"):
        self.emulator.system = "wii"
        self.dolphin.generate_controller_config_emulatedwiimotes(
            self.emulator, self.pads, {}, self.root / filename
        )
        return _read(self.root / "WiimoteNew.ini")

    def test_wii_pad_profiles_fill_missing_options_but_keep_explicit_values(self):
        self.emulator.config["use_pad_profiles"] = True
        profiles = self.root / "Profiles/Wiimote"
        profiles.mkdir(parents=True)
        for n in (1, 2, 3):  # P4 has no profile and uses automatic defaults.
            (profiles / f"pad{n}.ini").write_text(
                f"[Profile]\nDevice = evdev/0/Pad {n}\nButtons/A = `Button {n}`\n"
                + ("Source = 2\nOptions/Sideways Wiimote = 0\n" if n == 1 else "")
            )
        ini = self._wiimotes("sample.side.iso")
        self.assertEqual(ini["Wiimote1"]["Source"], "2")
        self.assertEqual(ini["Wiimote1"]["Options/Sideways Wiimote"], "0")
        for n in (2, 3, 4):
            self.assertEqual(ini[f"Wiimote{n}"]["Source"], "1")
            self.assertEqual(ini[f"Wiimote{n}"]["Options/Sideways Wiimote"], "1")
        self.assertEqual(ini["Wiimote2"]["Buttons/A"], "`Button 2`")

    def test_wii_classic_pro_does_not_select_sideways_mode(self):
        for mode in ("cc", "pro"):
            self.emulator.config["controller_mode"] = mode
            ini = self._wiimotes()
            self.assertEqual(ini["Wiimote1"]["Extension"], "Classic")
            self.assertNotIn("Options/Sideways Wiimote", ini["Wiimote1"])
        self.assertEqual(self._wiimotes("sample.side.iso")["Wiimote1"]["Options/Sideways Wiimote"], "1")

    def test_real_wiimote_and_gamecube_profiles_keep_their_own_sources(self):
        self.dolphin.generate_controller_config_realwiimotes("WiimoteNew.ini", "Wiimote")
        ini = _read(self.root / "WiimoteNew.ini")
        self.assertEqual([ini[f"Wiimote{n}"]["Source"] for n in range(1, 5)], ["2"] * 4)
        self.emulator.system = "gamecube"
        self.emulator.config["use_pad_profiles"] = True
        profiles = self.root / "Profiles/GCPad"
        profiles.mkdir(parents=True)
        (profiles / "gamecube.ini").write_text("[Profile]\nDevice = evdev/0/Pad 1\nButtons/A = `Button 3`\n")
        self.dolphin.generate_controller_config_gamecube(self.emulator, self.pads[:1], {}, self.root / "sample.iso")
        gamecube = _read(self.root / "GCPadNew.ini")
        self.assertEqual(gamecube["GCPad1"]["Buttons/A"], "`Button 3`")
        self.assertNotIn("Source", gamecube["GCPad1"])
