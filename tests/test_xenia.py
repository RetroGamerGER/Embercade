"""Xbox 360 profile compatibility and the pinned native launch route."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import tomllib
import unittest

from embercade.batocera_config import check_choices, resolve_system_choice
from embercade.emulator_settings import ProfileBusy, profile_session
from embercade.paths import EmbercadePaths
from embercade.runtime import ProjectRuntime
from embercade.xenia import XeniaError, prepare_profile


class XeniaTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name)
        self.env = {
            "HOME": str(home), "PATH": "/usr/bin", "LANG": "de_DE.UTF-8",
            "EMBERCADE_ROMS_ROOT": str(home / "ROMs #1"),
        }
        self.paths = EmbercadePaths.from_environment(self.env)
        self.shared = self.paths.saves / "xbox360"
        self.edge = self.paths.emulator_configs / "Xenia/xenia-edge.config.toml"
        self.canary = self.paths.emulator_configs / "XeniaCanary/xenia-canary.config.toml"
        self.user = "E00000AB00000001"

    def test_existing_edge_save_and_login_survive_both_directions(self):
        game = self.shared / self.user / "12345678/00000001/save"
        game.parent.mkdir(parents=True)
        game.write_bytes(b"completed game")
        self.edge.parent.mkdir(parents=True)
        self.edge.write_text(
            '[GPU]\nedge_only = true\n[Profiles]\n'
            f'logged_profile_slot_0_xuid = "{self.user}"\n'
            'logged_profile_slot_1_xuid = "0000000000000000"\n'
            'logged_profile_slot_2_xuid = "invalid"\n'
            'logged_profile_slot_3_xuid = "E000000000000002"\n'
        )
        original = self.edge.read_bytes()
        prepare_profile(self.paths, "xenia-canary", self.env)
        self.assertEqual(tomllib.loads(self.canary.read_text()), {
            "Profiles": {"logged_profile_slot_0_xuid": self.user},
        })
        self.assertFalse((self.canary.parent / "content").exists())
        self.canary.write_text('[GPU]\ncanary_only = true\n')
        game.write_bytes(b"next level")
        for provider in ("xenia-edge", "xenia-canary"):
            prepare_profile(self.paths, provider, self.env)
            self.assertTrue((self.paths.cache / provider).is_dir())
            self.assertEqual(game.read_bytes(), b"next level")
        self.assertEqual(self.edge.read_bytes(), original)
        self.assertEqual(self.canary.read_text(), '[GPU]\ncanary_only = true\n')

    def test_first_edge_start_inherits_existing_canary_profile(self):
        prepare_profile(self.paths, "xenia-canary", self.env)
        (self.shared / self.user).mkdir()
        self.canary.write_text(f'[Profiles]\nlogged_profile_slot_1_xuid = "{self.user}"\n')
        prepare_profile(self.paths, "xenia-edge", self.env)
        self.assertEqual(self.edge.read_bytes(), self.canary.read_bytes())

    def test_legacy_saves_block_ambiguous_switch_but_existing_edge_remains_usable(self):
        legacy = self.edge.parent / "content"
        title = legacy / self.user / "12345678"
        title.mkdir(parents=True)
        (legacy / "readme").write_text("extra file")
        (legacy / "0000000000000000/12345678/DLC").mkdir(parents=True)
        prepare_profile(self.paths, "xenia-canary", self.env)
        (title / "save").write_bytes(b"other game")
        for provider in ("xenia-edge", "xenia-canary"):
            with self.assertRaisesRegex(XeniaError, "Xenia/content"):
                prepare_profile(self.paths, provider, self.env)
        (self.shared / self.user / "12345678/00000001").mkdir(parents=True)
        prepare_profile(self.paths, "xenia-edge", self.env)
        with self.assertRaisesRegex(XeniaError, "Xenia/content"):
            prepare_profile(self.paths, "xenia-canary", self.env)
        self.assertEqual((title / "save").read_bytes(), b"other game")

    def test_redirected_and_broken_settings_do_not_get_replaced(self):
        self.canary.parent.mkdir(parents=True)
        other = self.canary.parent / "other"
        other.write_text('broken =')
        self.canary.symlink_to(other)
        with self.assertRaises(XeniaError):
            prepare_profile(self.paths, "xenia-canary", self.env)
        self.assertTrue(self.canary.is_symlink())
        self.canary.unlink()
        self.canary.write_text("invalid =[")
        with self.assertRaises(XeniaError):
            prepare_profile(self.paths, "xenia-canary", self.env)
        self.assertEqual(self.canary.read_text(), "invalid =[")
        self.assertEqual(other.read_text(), "broken =")

    def test_xenia_profile_lock_is_exclusive_for_games_and_editors(self):
        for first in ("xenia-edge", "xenia-canary"):
            for editing in (False, True):
                with profile_session(self.paths, first, editing=editing):
                    for other in ("xenia-edge", "xenia-canary"):
                        for editor in (False, True):
                            with self.assertRaises(ProfileBusy), profile_session(self.paths, other, editing=editor):
                                self.fail("Concurrent Xbox 360 access")
                    with profile_session(self.paths, "xemu", editing=True):
                        pass

    def _runtime(self):
        runtime = ProjectRuntime(Path(__file__).resolve().parents[1])
        canary = runtime.source_root / "python-src/batocera-launch/batocera_launch/emulators/xenia_canary.py"
        if not (runtime.python.is_file() and canary.is_file()):
            self.skipTest("Prepare the pinned batocera-launch runtime first")
        return runtime

    def test_config_uses_exact_relative_path_for_same_named_games_on_custom_drive(self):
        runtime = self._runtime()
        self.paths.config.mkdir(parents=True)
        base = self.paths.rom_root / "xbox360"
        relative = "A=#Ä[]/default.xex"
        game = base / relative
        other = base / "B/default.xex"
        standard = "xbox360.emulator=xenia-edge\nxbox360.core=xenia-edge\n"
        key = f'xbox360["{os.fsencode(relative).hex()}"]'
        self.paths.batocera_conf.write_text(
            standard + f"{key}.emulator=xenia-canary\n{key}.core=xenia-canary\n"
        )
        def resolve():
            return resolve_system_choice(
                system="xbox360", rom=game, paths=self.paths, runtime=runtime, environment=self.env,
            ).emulator
        self.assertEqual(resolve(), "xenia-canary")
        choices = check_choices([("xbox360", game), ("xbox360", other)], self.paths, runtime, self.env)
        self.assertEqual([item.emulator for item in choices], ["xenia-canary", "xenia-edge"])
        self.paths.batocera_conf.write_text(standard)
        self.assertEqual(resolve(), "xenia-edge")
        self.paths.batocera_conf.write_text(standard.replace("xenia-edge", "xenia-canary"))
        self.assertEqual(resolve(), "xenia-canary")

    def test_pinned_canary_generator_preserves_options_and_rejects_playlist_escape(self):
        runtime = self._runtime()
        base = self.paths.rom_root / "xbox360"
        title = base / "Title A/default.xex"
        title.parent.mkdir(parents=True)
        title.touch()
        playlist = base / "Title.xbox360"
        playlist.write_text("\ufeffTitle A/default.xex\n")
        outside = base.parent / "outside.xex"
        outside.touch()
        self.canary.parent.mkdir(parents=True)
        self.canary.write_text("[GPU]\nvsync = false\n")
        env = self.env | {
            "EMBERCADE_CONFIGS": str(self.paths.emulator_configs),
            "EMBERCADE_SAVES": str(self.paths.saves), "EMBERCADE_CACHE": str(self.paths.cache),
            "EMBERCADE_ROMS": str(self.paths.rom_root), "EMBERCADE_USERDATA": str(self.paths.data),
            "EMBERCADE_XENIA_CANARY_BIN": "/nonexistent/xenia-canary",
        }
        script = """
import asyncio, json, sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from batocera_launch import BatoceraException, Emulator
from batocera_launch.emulators.xenia_canary import XeniaCanary
assert Emulator._load_class('xenia-canary') is XeniaCanary
session = SimpleNamespace(rom=Path(sys.argv[1]), config_dir=Path(sys.argv[2]), controllers=[])
with patch('batocera_launch.emulators.xenia_canary.get_vulkan_info', AsyncMock(return_value=object())):
    command = asyncio.run(XeniaCanary.configure(session))
    print(json.dumps(list(map(str, command.args))))
    session.rom.write_text('../outside.xex')
    try:
        asyncio.run(XeniaCanary.configure(session))
    except BatoceraException:
        pass
    else:
        raise AssertionError('external file was accepted')
"""
        result = subprocess.run(
            [runtime.python, "-I", "-B", "-c", script, playlist, self.canary.parent],
            env=env, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        args = json.loads(result.stdout)
        self.assertEqual(args[0], env["EMBERCADE_XENIA_CANARY_BIN"])
        self.assertEqual(args[-1], str(title))
        self.assertIn(f"--storage_root={self.canary.parent}", args)
        self.assertIn(f"--content_root={self.shared}", args)
        self.assertIn(f"--cache_root={self.paths.cache / 'xenia-canary'}", args)
        self.assertIn("--fullscreen=true", args)
        self.assertEqual(self.canary.read_text(), "[GPU]\nvsync = false\n")
