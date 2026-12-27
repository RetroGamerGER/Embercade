from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import os
import tomllib
import unittest

from embercade.cli import main
from embercade.launcher import LaunchError
from embercade.paths import EmbercadePaths
from embercade.rpcs3 import Rpcs3RuntimeError
from tests.test_imports import elf, XENIA_METADATA


class ProviderConfigurationCliTests(unittest.TestCase):
    def test_legacy_netplay_arguments_are_rejected_without_echoing_credentials(self):
        token = "synthetic lobby token"
        for option in ("-netplaypass", "-netplaysession", "--netplaypass", "--netplaysession"):
            for arguments in ([option, token], [f"{option}={token}"]):
                error = StringIO()
                with self.subTest(option=option), redirect_stderr(error), self.assertRaises(SystemExit) as exc:
                    main(["launch", "--system", "snes", "--rom", "fixture.sfc", *arguments])
                self.assertEqual(exc.exception.code, 2)
                self.assertIn("Netplay is unavailable", error.getvalue())
                self.assertNotIn(token, error.getvalue())

    def test_frontend_child_uses_selected_config_with_explicit_override(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            session = root / "frontend.toml"
            override = root / "override.toml"
            for config in (session, override):
                config.write_text(f'[executables]\nretroarch = "/{config.stem}/retroarch"\n')
            with (
                patch.dict(os.environ, {"HOME": directory, "EMBERCADE_SESSION_CONFIG": str(session)}, clear=True),
                patch("embercade.cli.prepare_launch_layout"),
                patch("embercade.cli.create_launch_plan") as plan,
                patch("embercade.cli.run_launch", return_value=0),
            ):
                for args, selected in (([], session), (["--config", str(override)], override)):
                    with self.subTest(selected=selected):
                        self.assertEqual(main([*args, "launch", "--system", "nes", "--rom", "fixture.nes",
                                               "--no-controller", "--dry-run"]), 0)
                        self.assertEqual(plan.call_args.kwargs["config"]["executables"]["retroarch"],
                                         f"/{selected.stem}/retroarch")

    def test_setup_reports_invalid_provider_type_and_preserves_its_settings(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            collection = root / "collection"
            collection.mkdir()
            config = root / "embercade.toml"
            provider = {"provider": "typo", "executable": "/external/Provider.AppImage"}
            config.write_text(
                '[emulators.xenia-edge]\nprovider="typo"\nexecutable="/external/Provider.AppImage"\n',
            )
            output, errors = StringIO(), StringIO()
            with (
                patch.dict(os.environ, {"HOME": str(root / "home"), "PATH": ""}, clear=True),
                redirect_stdout(output), redirect_stderr(errors),
                self.assertRaises(SystemExit) as exit_status,
            ):
                main(["--config", str(config), "setup", "--roms", str(collection), "--bios", str(collection)])
            self.assertEqual(exit_status.exception.code, 2)
            self.assertIn("existing provider needs attention; settings kept", output.getvalue())
            self.assertIn("invalid Embercade configuration", errors.getvalue())
            self.assertIn("provider must be one of", errors.getvalue())
            self.assertNotIn("Traceback", output.getvalue() + errors.getvalue())
            self.assertEqual(tomllib.loads(config.read_text())["emulators"]["xenia-edge"], provider)

    def test_doctor_reports_invalid_provider_type_without_traceback_or_writes(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "embercade.toml"
            original = '[emulators.xenia-edge]\nprovider="typo"\nexecutable="/external/Provider.AppImage"\n'
            config.write_text(original)
            before = config.stat().st_mtime_ns
            for flags in ([], ["--verbose"]):
                with self.subTest(flags=flags):
                    errors = StringIO()
                    with (
                        patch.dict(os.environ, {"HOME": str(root / "home"), "PATH": ""}, clear=True),
                        redirect_stderr(errors),
                        self.assertRaises(SystemExit) as exit_status,
                    ):
                        main(["--config", str(config), "doctor", *flags])
                    self.assertEqual(exit_status.exception.code, 2)
                    self.assertIn("provider must be one of", errors.getvalue())
                    self.assertNotIn("Traceback", errors.getvalue())
                    self.assertEqual((config.read_text(), config.stat().st_mtime_ns), (original, before))
                    self.assertFalse((root / "home").exists())

    def test_explicit_setup_selection_reports_invalid_override_values(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "embercade.toml"
            original = '[executables]\nxenia-edge=42\n'
            config.write_text(original)
            provider = root / "Provider.AppImage"
            provider.write_bytes(elf(appimage=True))
            provider.chmod(0o700)
            output, errors = StringIO(), StringIO()
            with (
                patch("embercade.imports._provider_metadata", return_value=XENIA_METADATA),
                patch.dict(os.environ, {"HOME": str(root / "home"), "PATH": ""}, clear=True),
                redirect_stdout(output), redirect_stderr(errors),
                self.assertRaises(SystemExit) as exit_status,
            ):
                main([
                    "--config", str(config), "setup", "--roms", directory, "--bios", directory,
                    "--xenia-edge", str(provider),
                ])
            self.assertEqual(exit_status.exception.code, 2)
            self.assertIn("Every [executables] value must be a string", errors.getvalue())
            self.assertNotIn("Traceback", output.getvalue() + errors.getvalue())
            self.assertEqual(config.read_text(), original)


class Rpcs3LaunchCliTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        environment = {"HOME": str(self.root / "home"), "PATH": ""}
        patcher = patch.dict(os.environ, environment, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = self.root / "embercade.toml"
        self.config.write_text("")
        self.paths = EmbercadePaths.from_environment()

    def _installed_firmware(self) -> dict[Path, bytes]:
        profile = self.paths.emulator_configs / "rpcs3"
        for name in ("dev_flash/vsh/etc", "dev_flash2", "dev_flash3"):
            (profile / name).mkdir(parents=True)
        (profile / "dev_flash/vsh/etc/version.txt").write_text("release:04.9000:build:test\n")
        return {p: p.read_bytes() for p in profile.rglob("*") if p.is_file()}

    def test_ps3_launch_prepares_existing_firmware_and_reaches_launch_runner(self) -> None:
        original = self._installed_firmware()
        plan = object()
        with (
            patch("embercade.cli.prepare_launch_layout"),
            patch("embercade.cli.create_launch_plan", return_value=plan) as create,
            patch("embercade.cli.run_launch", return_value=0) as run,
        ):
            result = main(["--config", str(self.config), "launch", "--system", "ps3",
                           "--rom", str(self.root / "Game.ps3"), "--dry-run", "--no-controller"])
        self.assertEqual(result, 0)
        self.assertEqual(create.call_args.kwargs["system"], "ps3")
        self.assertEqual(create.call_args.kwargs["controllers"], ())
        run.assert_called_once_with(plan)
        self.assertEqual({p: p.read_bytes() for p in original}, original)

    def test_ps3_firmware_error_is_reported_before_emulator_launch(self) -> None:
        errors = StringIO()
        with (
            patch("embercade.cli.prepare_launch_layout"),
            patch("embercade.cli.prepare_rpcs3_firmware",
                  side_effect=Rpcs3RuntimeError("RPCS3 firmware source is unavailable")),
            patch("embercade.cli.create_launch_plan") as create,
            patch("embercade.cli.run_launch") as run,
            redirect_stderr(errors),
            self.assertRaises(SystemExit) as status,
        ):
            main(["--config", str(self.config), "launch", "--system", "ps3",
                  "--rom", str(self.root / "Game.ps3"), "--dry-run", "--no-controller"])
        self.assertEqual(status.exception.code, 2)
        self.assertIn("RPCS3 firmware source is unavailable", errors.getvalue())
        self.assertNotIn("Traceback", errors.getvalue())
        create.assert_not_called()
        run.assert_not_called()

    def test_other_emulator_launch_error_keeps_its_original_diagnostic(self) -> None:
        errors = StringIO()
        with (
            patch("embercade.cli.prepare_launch_layout"),
            patch("embercade.cli.create_launch_plan",
                  side_effect=LaunchError("Selected ROM is not readable")),
            patch("embercade.cli.run_launch") as run,
            redirect_stderr(errors),
            self.assertRaises(SystemExit) as status,
        ):
            main(["--config", str(self.config), "launch", "--system", "nes",
                  "--rom", str(self.root / "Game.nes"), "--dry-run", "--no-controller"])
        self.assertEqual(status.exception.code, 2)
        self.assertIn("Selected ROM is not readable", errors.getvalue())
        self.assertNotIn("Traceback", errors.getvalue())
        run.assert_not_called()

    def test_installer_reuses_installed_firmware_without_opening_emulator(self) -> None:
        original = self._installed_firmware()
        with patch("embercade.cli.open_firmware_installer") as open_installer:
            result = main(["--config", str(self.config), "installer", "firmware"])
        self.assertEqual(result, 0)
        open_installer.assert_not_called()
        self.assertEqual({p: p.read_bytes() for p in original}, original)


if __name__ == "__main__":
    unittest.main()
