from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from datetime import datetime
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import os
import unittest

from embercade.cli import main
from embercade.executables import ProviderType
from embercade.launch_history import clear_history, history_rows, record_failure
from embercade.launcher import LaunchError, LaunchPlan, SUPPORTED_LAUNCH_SYSTEMS
from embercade.paths import EmbercadePaths


class LaunchHistoryTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.enterContext(patch.dict(os.environ, {"HOME": root.name, "PATH": ""}, clear=True))
        self.paths = EmbercadePaths.from_environment()
        self.file = self.paths.state / "launch-history.json"

    def test_latest_failure_per_system_local_time_and_language_at_read_time(self):
        now = 1_777_777_777
        with patch("embercade.launch_history.time.time_ns", side_effect=[t * 10**9 for t in (now-2, now-1, now)]):
            record_failure(self.paths, "nes", "game")
            record_failure(self.paths, "ps2", "bios")
            record_failure(self.paths, "nes", "core")
        before = self.file.read_bytes()
        en = history_rows(self.paths, "en")
        de = history_rows(self.paths, "de")
        self.assertEqual([r[0] for r in en], ["nes", "ps2"])
        self.assertEqual(en[0][1], datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S"))
        self.assertEqual(de[0][1], datetime.fromtimestamp(now).strftime("%d.%m.%Y %H:%M:%S"))
        self.assertIn("core", en[0][2])
        self.assertIn("Core", de[0][2])
        self.assertIn("BIOS", de[1][2])
        for english, german in zip(en, de):
            self.assertNotEqual(english[2], german[2])
            self.assertNotEqual(english[3], german[3])
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)

    def test_selective_and_complete_clear_only_touch_history(self):
        clear_history(self.paths)
        self.assertEqual(history_rows(self.paths, "de"), ())
        self.assertFalse(self.paths.state.exists())
        record_failure(self.paths, "ps3", "firmware")
        record_failure(self.paths, "msx2+", "busy")
        other = self.paths.state / "keep"
        other.write_text("unchanged")
        for bad in ("", "all", "../keep"):
            with self.assertRaises(ValueError):
                clear_history(self.paths, bad)
        self.assertEqual(len(history_rows(self.paths, "en")), 2)
        clear_history(self.paths, "ps3")
        clear_history(self.paths, "ps3")
        self.assertEqual([r[0] for r in history_rows(self.paths, "en")], ["msx2+"])
        clear_history(self.paths)
        self.assertFalse(self.file.exists())
        self.assertEqual(other.read_text(), "unchanged")

    def test_concurrent_record_and_clear_preserve_other_systems(self):
        systems = sorted(SUPPORTED_LAUNCH_SYSTEMS)
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda sid: record_failure(self.paths, sid, "controller"), systems))
            self.assertEqual({row[0] for row in history_rows(self.paths, "de")}, set(systems))
            def change(sid):
                if sid in systems[::2]:
                    clear_history(self.paths, sid)
                else:
                    record_failure(self.paths, sid, "game")
            list(pool.map(change, systems))
        self.assertEqual({r[0] for r in history_rows(self.paths, "de")}, set(systems[1::2]))

    def test_corrupt_rows_cannot_supply_display_text_or_actions(self):
        self.paths.state.mkdir(parents=True)
        self.file.write_text(json.dumps({
            "nes": [1_800_000_000_000_000_000, "game"],
            "ps3": [1, "private\tname\nsetup"], "ps4": [1, ["failed"]],
            "xbox": [True, "game"], "ps2": [10**24, "bios"], "wii": [0, "core"],
            "gamecube": None, "../private": [1, "failed"],
        }))
        self.assertEqual([r[0] for r in history_rows(self.paths, "de")], ["nes"])
        record_failure(self.paths, "ps2", "private/custom")
        stored = json.loads(self.file.read_bytes())
        self.assertEqual(set(stored), {"nes", "ps2"})
        self.assertEqual(stored["ps2"][1], "failed")
        self.assertNotIn("private", self.file.read_text())

    def test_damaged_file_recovers_on_next_record(self):
        self.paths.state.mkdir(parents=True)
        for contents in (b'{', b'\xff', b'[]', b'[' * 5000, b' ' * 70000):
            self.file.write_bytes(contents)
            self.assertFalse(history_rows(self.paths, "en"))
            self.assertEqual(self.file.read_bytes(), contents)
            record_failure(self.paths, "nes", "game")
            self.assertEqual(len(history_rows(self.paths, "de")), 1)

    def test_symlink_is_never_followed_or_replaced(self):
        self.paths.state.mkdir(parents=True)
        other = self.root / "other"
        other.write_text("keep")
        self.file.symlink_to(other)
        record_failure(self.paths, "nes", "core")
        with self.assertRaises(OSError):
            clear_history(self.paths)
        self.assertTrue(self.file.is_symlink())
        self.assertEqual(other.read_text(), "keep")

    def test_write_failure_preserves_previous_data_and_reports_failed_clear(self):
        record_failure(self.paths, "nes", "core")
        record_failure(self.paths, "wii", "controller")
        before = self.file.read_bytes()
        with patch("embercade.launch_history.os.replace", side_effect=OSError):
            record_failure(self.paths, "nes", "game")
            with self.assertRaises(OSError):
                clear_history(self.paths, "wii")
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(list(self.paths.state.iterdir()), [self.file])

    def _args(self, system="nes", game="private game.nes"):
        return ["launch", "--no-controller", "--system", system, "--rom", str(self.root / game)]

    def test_cli_game_error_without_menu_saves_no_paths_or_log_text(self):
        with redirect_stderr(StringIO()) as errors, self.assertRaises(SystemExit):
            main(self._args())
        self.assertIn("private game", errors.getvalue())
        self.assertEqual(json.loads(self.file.read_bytes())["nes"][1], "game")
        for text in (self.file.read_text(), str(history_rows(self.paths, "en"))):
            self.assertNotIn(str(self.root), text)
            self.assertNotIn("private", text)
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            main(self._args(system="private"))
        self.assertEqual(set(json.loads(self.file.read_text())), {"nes"})

    def test_broken_configuration_before_launch_records_only_real_attempts(self):
        config = self.root / "broken.toml"
        args = ["--config", str(config), *self._args()]
        for value in ("[broken", "paths = 42"):
            config.write_text(value)
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                main([*args, "--dry-run"])
            self.assertFalse(self.file.exists())
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                main(args)
            self.assertEqual(json.loads(self.file.read_text())["nes"][1], "config")
            clear_history(self.paths)

    def test_success_controller_exits_and_dry_runs_preserve_last_failure(self):
        record_failure(self.paths, "nes", "core")
        before = self.file.read_bytes()
        with patch("embercade.cli.create_launch_plan"), patch("embercade.cli.run_launch") as run:
            for status in (0, 130, 137, 143, -2, -9, -15):
                run.return_value = status
                self.assertEqual(main(self._args()), status)
            run.return_value = 205
            self.assertEqual(main([*self._args(), "--dry-run"]), 205)
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            main([*self._args(), "--dry-run"])
        self.assertEqual(self.file.read_bytes(), before)

    def test_known_process_failures_and_unknown_exit(self):
        codes = {200: "unexpected", 201: "config", 202: "config", 203: "emulator",
                 204: "emulator", 205: "core", 1: "failed"}
        with patch("embercade.cli.create_launch_plan"), patch("embercade.cli.run_launch") as run:
            for status, expected in codes.items():
                run.return_value = status
                self.assertEqual(main(self._args()), status)
                self.assertEqual(json.loads(self.file.read_bytes())["nes"][1], expected)

    def test_provider_selection_and_inspection_failures_are_distinct(self):
        game = self.root / "private.zar"
        game.touch()
        config = self.root / "test.toml"
        executable = self.root / "private.AppImage"
        args = ["--config", str(config), *self._args("ps4", game.name)]
        with (patch("embercade.cli._project_runtime") as runtime,
              patch("embercade.launcher.current_resolution"), patch("embercade.cli.run_launch") as run):
            runtime.return_value.launcher = self.root / "launcher"
            runtime.return_value.launcher.touch(mode=0o700)
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                main(args)
            self.assertIn("shadPS4", history_rows(self.paths, "en")[0][2])
            self.assertEqual(json.loads(self.file.read_bytes())["ps4"][1], "executable")
            executable.touch(mode=0o700)
            config.write_text(f'[emulators.shadps4]\nexecutable = "{executable}"\n')
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                main(args)
            self.assertIn("AppImage", history_rows(self.paths, "de")[0][2])
            self.assertEqual(json.loads(self.file.read_bytes())["ps4"][1], "appimage")
            self.assertNotIn("private", self.file.read_text())
            run.assert_not_called()

    def test_exit_127_alone_does_not_identify_a_missing_host_dependency(self):
        env = {"PATH": str(self.root), "EMBERCADE_EXTERNAL_PROVIDER_UNIT": "embercade-xenia"}
        plan = LaunchPlan((), env, self.root / "private.AppImage", None, self.root / "private.iso",
                          system="xbox360", emulator="xenia-edge", provider_type=ProviderType.APPIMAGE)
        with patch("embercade.cli.create_launch_plan", return_value=plan), patch("embercade.cli.run_launch", return_value=127):
            args = self._args("xbox360")
            self.assertEqual(main(args), 127)
            self.assertIn("systemd-run", history_rows(self.paths, "de")[0][2])
            (self.root / "systemd-run").touch(mode=0o700)
            self.assertEqual(main(args), 127)
            row = history_rows(self.paths, "en")[0]
            self.assertNotIn("systemd-run", str(row))
            self.assertIn("Xenia Edge", row[2])

    def test_selected_xbox360_provider_and_shared_profile_warnings(self):
        plan = LaunchPlan((), {}, self.root / "private.AppImage", None, self.root / "private.iso",
                          system="xbox360", emulator="xenia-canary", provider_type=ProviderType.APPIMAGE)
        record_failure(self.paths, "xbox360", "failed", status=127, plan=plan)
        self.assertIn("Xenia Canary", history_rows(self.paths, "de")[0][2])
        self.assertNotIn("private", self.file.read_text())
        record_failure(self.paths, "xbox360", "backup")
        self.assertIn("Sicherung", history_rows(self.paths, "de")[0][2])
        record_failure(self.paths, "xbox360", "xenia-profile")
        self.assertIn("saves/xbox360", history_rows(self.paths, "en")[0][3])

    def test_history_unwritable_does_not_hide_terminal_or_menu_error(self):
        self.paths.logs.mkdir(parents=True)
        notice = self.paths.logs / "launch-notice.txt"
        os.environ["EMBERCADE_LAUNCH_NOTICE_PATH"] = str(notice)
        self.file.mkdir()
        with (redirect_stderr(StringIO()) as errors, self.assertRaises(SystemExit),
              patch("embercade.cli.create_launch_plan", side_effect=LaunchError("private text", reason="game"))):
            main(self._args())
        self.assertIn("private text", errors.getvalue())
        self.assertEqual(notice.read_text(), "start-game\n")
