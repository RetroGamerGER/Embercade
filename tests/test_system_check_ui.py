"""Contract between the read-only checker, the launcher and the native page."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from embercade.cli import main
from embercade.emulator_settings import ProfileBusy
from embercade.launcher import LaunchError, validate_game_file
from embercade.paths import EmbercadePaths
from embercade.pcsx2 import Pcsx2BiosError
from embercade.production import run_production
from embercade.system_check import Check
from embercade.system_check_ui import run_checks
from embercade.xemu import XemuRuntimeError


class CheckStreamTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.env = {"HOME": root.name}
        self.paths = EmbercadePaths.from_environment(self.env)
        factory = patch("embercade.system_check_ui.SystemCheck")
        self.factory = factory.start()
        self.addCleanup(factory.stop)
        self.engine = self.factory.return_value
        self.engine.catalog = {"msx2+": SimpleNamespace(fullname="MSX2+"),
                               "nes": SimpleNamespace(fullname="Nintendo")}
        self.engine.general.return_value = (Check("good", "Ordner", "/private/folder"),)
        self.engine.system.return_value = (Check("good", "Emulator", "RetroArch"),
                                           Check("good", "Core", "nestopia"))

    def run_page(self, scope="mine", systems="nes", rom=None):
        stream = StringIO()
        run_checks(paths=self.paths, config={}, runtime=Mock(), catalog_root=self.root,
                   environment=self.env, stream=stream, language="de", scope=scope,
                   systems=systems, rom=rom)
        return [line.split("\t") for line in stream.getvalue().splitlines()]

    def test_collection_contains_only_known_deduplicated_systems(self):
        rows = self.run_page(systems="nes,nes,all,favorites,unknown")
        self.assertEqual(rows[0], ["plan", "2"])
        self.assertEqual(rows[-1], ["done"])
        results = [r for r in rows if r[0] == "result"]
        self.assertEqual([r[1] for r in results], ["general", "nes"])
        self.assertNotIn("/private/folder", results[0][4])
        self.assertEqual(results[1][3:], ["good", "RetroArch · nestopia", "1"])
        self.engine.prefetch.assert_called_once_with(["nes"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_empty_collection_and_all_systems_are_distinct(self):
        with patch("embercade.system_check_ui._system_has_content", side_effect=AssertionError):
            self.assertEqual(self.run_page(systems="")[0], ["plan", "1"])
            rows = self.run_page("all", "msx2+")
            self.assertEqual([(r[1], r[5]) for r in rows if r[0] == "result"],
                             [("general", "1"), ("msx2+", "1"), ("nes", "0")])

    def test_a_single_game_is_checked_with_its_real_path_only(self):
        rom = self.root / "folder" / "Game one.nes"
        rows = self.run_page("nes", "", rom)
        self.engine.system.assert_called_once_with("nes", rom=rom)
        self.engine.general.assert_not_called()
        self.engine.prefetch.assert_not_called()
        self.assertEqual(rows[0], ["plan", "1"])
        self.assertEqual(rows[-2][-1], "1")
        self.assertNotIn(rom.name, repr(rows))

    def test_invalid_requests_never_check_an_unrelated_system(self):
        for scope, rom in [("all", self.root / "game"), ("../", None), ("nes", Path("relative"))]:
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                self.run_page(scope, rom=rom)
        self.engine.system.assert_not_called()

    def test_timeout_and_unusual_filenames_cannot_break_the_stream(self):
        self.engine.system.side_effect = [
            subprocess.TimeoutExpired("private path", 1),
            (Check("bad", "BIOS", "a\tfile\ndone\r\0.bin", "ä" * 10000, "bios"),),
        ]
        with redirect_stderr(StringIO()) as log:
            rows = self.run_page("all")
        self.assertNotIn("private path", log.getvalue())
        self.assertEqual([r[3] for r in rows if r[0] == "result"], ["good", "unknown", "bad"])
        self.assertEqual(rows.count(["done"]), 1)
        self.assertLess(max(len(r) for r in rows[-3]), 1025)
        self.assertTrue(all(len(r) == 6 for r in rows if r[0] in ("check", "result")))
        self.assertEqual(rows[-3][-1], "bios")

    def test_cli_uses_same_selected_config_as_game_launch(self):
        custom = self.root / "selected.toml"
        custom.write_text('[paths]\nroms="/example/roms"\nbios="/example/bios"\n')
        self.env["EMBERCADE_SESSION_CONFIG"] = str(custom)
        with patch.dict(os.environ, self.env, clear=True), redirect_stdout(StringIO()) as out:
            self.assertEqual(main(["system-check", "run", "--scope", "general", "--language", "de"]), 0)
        self.assertEqual(self.factory.call_args.kwargs["paths"].rom_root, Path("/example/roms"))
        self.assertIn("Allgemeine Installation", out.getvalue())
        self.assertEqual(list(self.root.iterdir()), [custom])


class LaunchNoticeTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        env = {"HOME": root.name}
        paths = EmbercadePaths.from_environment(env)
        paths.logs.mkdir(parents=True)
        self.notice = paths.logs / "launch-notice.txt"
        env["EMBERCADE_LAUNCH_NOTICE_PATH"] = str(self.notice)
        env_patch = patch.dict(os.environ, env, clear=True)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        self.args = ["launch", "--no-controller", "--system", "nes", "--rom", str(self.root / "Game.nes")]

    def test_missing_game_produces_a_single_code_without_paths(self):
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            main(self.args)
        self.assertEqual(self.notice.read_text(), "start-game\n")

    def test_failures_preserve_terminal_errors_and_report_stable_codes(self):
        cases = [(Pcsx2BiosError, "bios"), (XemuRuntimeError, "firmware"), (ProfileBusy, "busy")]
        for exc, reason in cases:
            with self.subTest(reason=reason), redirect_stderr(StringIO()) as error, \
                    patch("embercade.cli.create_launch_plan", side_effect=exc("diagnostic text")), \
                    self.assertRaises(SystemExit):
                main(self.args)
            self.assertIn("diagnostic text", error.getvalue())
            self.assertEqual(self.notice.read_text(), f"start-{reason}\n")

    def test_dry_runs_and_interrupted_exits_do_not_publish_failures(self):
        for status in (0, 130, 137, 143, -2, -9, -15):
            with patch("embercade.cli.create_launch_plan"), patch("embercade.cli.run_launch", return_value=status):
                self.assertEqual(main(self.args), status)
                self.assertFalse(self.notice.exists())
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            main([*self.args, "--dry-run"])
        self.assertFalse(self.notice.exists())

    def test_failed_process_takes_priority_over_a_shader_hint(self):
        for code, reason in ((200, "failed"), (202, "config"), (204, "emulator"), (205, "core"), (1, "failed")):
            self.notice.write_text("shader-unavailable")
            with patch("embercade.cli.create_launch_plan"), patch("embercade.cli.run_launch", return_value=code):
                self.assertEqual(main(self.args), code)
            self.assertEqual(self.notice.read_text(), f"start-{reason}\n")

    def test_only_the_frontend_notice_location_is_allowed(self):
        other = self.root / "other"
        os.environ["EMBERCADE_LAUNCH_NOTICE_PATH"] = str(other)
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            main(self.args)
        self.assertFalse(other.exists())

    def test_required_launch_files_use_same_rule_for_ordinary_games_and_directories(self):
        for sid, name in (("nes", "demo.nes"), ("ps4", "demo.ps4"), ("ps3", "demo.ps3")):
            target = self.root / name
            with self.assertRaises(LaunchError) as raised:
                validate_game_file(sid, target)
            self.assertEqual(raised.exception.reason, "game")
            file = {"nes": target, "ps4": target / "eboot.bin",
                    "ps3": target / "PS3_GAME/USRDIR/EBOOT.BIN"}[sid]
            file.parent.mkdir(parents=True, exist_ok=True)
            file.touch()
            validate_game_file(sid, target)


class SetupHandoffTests(unittest.TestCase):
    def test_only_confirmed_normal_quit_opens_setup_after_the_session(self):
        for code, request in ((0, False), (1, True), (0, True)):
            with self.subTest(code=code, request=request), TemporaryDirectory() as home:
                paths = EmbercadePaths.from_environment({"HOME": home})
                session = paths.runtime / "session"
                session.mkdir(parents=True)
                setup = Mock(return_value=4)
                def command(*args, setup_request, **kwargs):
                    if request:
                        env = {"HOME": home, "EMBERCADE_RUNTIME_HOME": str(session),
                               "EMBERCADE_SETUP_REQUEST": setup_request}
                        with patch.dict(os.environ, env, clear=True):
                            self.assertEqual(main(["system-check", "setup"]), 0)
                            self.assertNotEqual(main(["system-check", "setup"]), 0)
                    return ["frontend"]
                with (
                    patch("embercade.production.production_command", side_effect=command),
                    patch("embercade.production.subprocess.run", return_value=subprocess.CompletedProcess([], code)),
                    patch("embercade.updates.update_service", return_value=nullcontext()),
                    patch("embercade.production.gamelist_commit_queue", return_value=nullcontext()),
                ):
                    result = run_production(Mock(), paths, {}, environment={}, open_setup=setup)
                self.assertEqual(list(session.iterdir()), [])
                if request and code == 0:
                    setup.assert_called_once_with()
                    self.assertEqual(result, 4)
                else:
                    setup.assert_not_called()
                    self.assertEqual(result, code)

    def test_setup_action_is_unavailable_outside_frontend(self):
        with TemporaryDirectory() as home, patch.dict(os.environ, {"HOME": home}, clear=True):
            for name in ("", "../test", "setup-abc"):
                os.environ["EMBERCADE_SETUP_REQUEST"] = name
                self.assertEqual(main(["system-check", "setup"]), 2)
            self.assertEqual(list(Path(home).iterdir()), [])
