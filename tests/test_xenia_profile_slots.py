"""Pass controller slots through the native Xbox 360 generators without starting Xenia."""
import asyncio
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import tomllib
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from embercade.controller import ControllerDevice
from embercade.provider_runner import translate_provider_argument


class XeniaProfileSlotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[1]
        packages = next((root / ".work/runtime/venv/lib").glob("python*/site-packages"), None)
        if packages is None:
            raise unittest.SkipTest("Prepare the patched Batocera launcher first")
        cls.enterClassContext(patch.object(sys, "path", [str(packages), *sys.path]))
        cls.enterClassContext(patch.dict(sys.modules))
        from batocera_launch.cli.arguments import Arguments
        from batocera_launch.config.config import Config
        from batocera_launch.devices import controller
        from batocera_launch.emulators import xenia_canary, xenia_edge

        cls.arguments, cls.settings, cls.controller = Arguments, Config, controller
        cls.generators = {
            "xenia-edge": xenia_edge.XeniaEdge,
            "xenia-canary": xenia_canary.XeniaCanary,
        }
        cls.edge, cls.canary = xenia_edge, xenia_canary

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.saves = self.home / "saves" / "xbox360"
        self.game = self.home / "Game With Spaces.iso"
        self.enterContext(patch.dict(os.environ, {
            "HOME": str(self.home),
            "EMBERCADE_XENIA_CANARY_BIN": "/nonexistent/xenia-canary",
            "EMBERCADE_XENIA_EDGE_BIN": "/nonexistent/xenia-edge",
        }, clear=True))
        self.enterContext(patch.object(self.controller, "USER_ES_DIR", self.home))
        self.enterContext(patch.object(self.controller, "SYSTEM_ES_DIR", self.home / "unused"))
        self.enterContext(patch.object(self.edge, "_XBOX360_SAVES", self.saves))
        self.enterContext(patch.object(self.canary, "SAVES", self.saves.parent))
        for module in (self.edge, self.canary):
            self.enterContext(patch.object(module, "CACHE", self.home / "cache"))
            self.enterContext(patch.object(module, "get_vulkan_info",
                                           AsyncMock(return_value=SimpleNamespace(version="1.4"))))
        (self.home / "es_input.cfg").write_text(
            '<inputList><inputConfig type="joystick" deviceName="Pad" deviceGUID="abc"/></inputList>'
        )

    def generate(self, provider, count, rom, **settings):
        argv = ["batocera-launch", "-system", "xbox360", "-rom", str(rom)]
        for slot in range(1, count + 1):
            device = ControllerDevice(slot + 3, "abc", "Pad", self.home / f"event{slot}", 12, 1, 6, "")
            argv.extend(device.player_arguments(slot))
        with patch.object(sys, "argv", argv):
            parsed = self.arguments.parse(8)
        pads = self.controller.Controller.load_for_players(parsed.players)
        self.assertEqual(len(pads), count)
        session = SimpleNamespace(rom=parsed.rom, controllers=pads, config=self.settings(settings),
                                  config_dir=self.home / provider)
        command = asyncio.run(self.generators[provider].configure(session))
        return [translate_provider_argument(str(arg), {}) for arg in command.args]

    def test_edge_vertical_and_legacy_scales_change_rendering_only(self):
        profile = self.home / "xenia-edge/xenia-edge.config.toml"
        for value, pair in ((None, (1, 1)), ("1x2", (1, 2)), ("1x3", (1, 3)),
                            ("2", (2, 2)), ("3", (3, 3)), ("1", (1, 1)),
                            ("4", (4, 4)), ("1x", (1, 1)), ("0", (1, 1))):
            with self.subTest(value=value):
                settings = {} if value is None else {"xenia_edge_resolution_scale": value}
                self.generate("xenia-edge", 1, self.game, **settings)
                config = tomllib.loads(profile.read_text())
                self.assertEqual(config["Console"]["internal_display_resolution"], 8)
                self.assertEqual(tuple(config["GPU"]["draw_resolution_scale_" + axis]
                                       for axis in "xy"), pair)

    def test_only_unused_slots_are_suppressed_for_each_game_launch(self):
        profiles = {f"logged_profile_slot_{i}_xuid": f"E00000000000000{i}" for i in range(4)}
        for provider in self.generators:
            profile = self.home / provider / f"{provider}.config.toml"
            profile.parent.mkdir()
            profile.write_text("[Profiles]\n" + "".join(f'{k} = "{v}"\n' for k, v in profiles.items()))
            save = self.saves / profiles["logged_profile_slot_3_xuid"] / "save"
            save.parent.mkdir(parents=True, exist_ok=True)
            save.write_bytes(b"player four")
            for count, unused in ((0, (1, 2, 3)), (1, (1, 2, 3)), (2, (2, 3)),
                                  (3, (3,)), (4, ()), (8, ()), (1, (1, 2, 3)), (4, ())):
                with self.subTest(provider=provider, controllers=count):
                    args = self.generate(provider, count, self.game)
                    self.assertEqual(args[-1], str(self.game))
                    self.assertEqual([arg for arg in args if arg.startswith("--logged_profile_")],
                                     [f"--logged_profile_slot_{slot}_xuid=" for slot in unused])
                    self.assertEqual(tomllib.loads(profile.read_text())["Profiles"], profiles)
                    self.assertEqual(save.read_bytes(), b"player four")

    def test_emulator_settings_keep_all_slots_visible(self):
        for provider in self.generators:
            with self.subTest(provider=provider):
                args = self.generate(provider, 0, Path("config"))
                self.assertFalse(any(arg.startswith("--logged_profile_") for arg in args))
