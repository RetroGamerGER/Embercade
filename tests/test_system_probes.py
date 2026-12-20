"""Exercise the diagnostic path with private sessions and no emulator or hardware."""
from __future__ import annotations

import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from embercade import provider_runner, system_probes
from embercade.host_requirements import DistroInfo, XeniaProviderStatus
from embercade.paths import EmbercadePaths
from embercade.runtime import ProjectRuntime
from embercade.system_check import Check, SystemCheck
from embercade.version import __version__


VULKAN = """Vulkan Instance Version: 1.4.320
Devices:
========
GPU0:
    apiVersion     = 1.3.292
    driverVersion  = 1.2.3
    deviceType     = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU
    deviceName     = Example GPU
    driverName     = radv
    driverInfo     = Mesa 25.0
GPU1:
    apiVersion     = 1.4.0
    deviceName     = Software Device
    deviceType     = PHYSICAL_DEVICE_TYPE_CPU
"""
GLX = """OpenGL renderer string: Example Graphics
OpenGL core profile version string: 4.6 (Core Profile) Mesa 25.0
OpenGL version string: 4.5 (Compatibility Profile) Mesa 25.0
"""
EGL = """Wayland platform:
OpenGL core profile renderer: llvmpipe (LLVM)
OpenGL core profile version: 4.6 (Core Profile) Mesa 25.0
"""


class SystemProbesTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.env = {"HOME": str(self.root), "PATH": str(self.bin),
                    "EMBERCADE_ROMS_ROOT": str(self.root / "roms"),
                    "EMBERCADE_BIOS_ROOT": str(self.root / "bios")}
        self.paths = EmbercadePaths.from_environment(self.env)
        names = ("xbox360", "ps4", "psp", "xbox", "ps3", "ps2")
        (self.root / "es_systems.cfg").write_text("<systemList>" + "".join(
            f"<system><name>{s}</name><path>/userdata/roms/{s}</path></system>" for s in names
        ) + "</systemList>")
        self.config = {}
        self.counts = self.enterContext(patch.object(system_probes, "_controller_counts", return_value=(2, 1)))
        self.enterContext(patch.object(system_probes, "read_os_release",
                                       return_value=DistroInfo("test", "Example Linux", ())))

    def check(self, language="en"):
        return SystemCheck(paths=self.paths, environment=self.env, config=self.config,
                           catalog_root=self.root, runtime=ProjectRuntime(self.root), locale=language)

    def executable(self, name, body="exit 1"):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o700)
        return path

    def install_runner(self):
        runner = self.executable("embercade-provider-runner")
        app = self.root / "share/embercade"
        python = app / "runtime/venv/bin/python"
        python.parent.mkdir(parents=True)
        python.symlink_to(sys.executable)
        (app / "app").mkdir()
        (app / "app/embercade").symlink_to(Path(provider_runner.__file__).parent)
        self.env.update(EMBERCADE_HOST_PROVIDER_RUNNER=str(runner),
                        EMBERCADE_HOST_SESSION_RUNTIME_ROOT="/run/user/123",
                        XDG_RUNTIME_DIR="/private",
                        EMBERCADE_EXTERNAL_PROVIDER_UNIT="must-not-touch",
                        EMBERCADE_EXTERNAL_PROVIDER_EXECUTABLE=str(self.executable("Game", 'echo run > "$HOME/bad"')))

    def test_isolated_host_child_executes_by_file_without_provider_or_session_side_effects(self):
        self.install_runner()
        systemd = self.executable("systemd-run")
        systemd.write_text("""#!/usr/bin/python -I
import os, sys
assert os.environ["XDG_RUNTIME_DIR"] == "/run/user/123"
assert "EMBERCADE_EXTERNAL_PROVIDER_EXECUTABLE" not in os.environ
assert {"--wait", "--user", "--collect", "--pipe", "--expand-environment=no", "--service-type=exec",
        "--property=RuntimeMaxSec=3s", "--property=TimeoutStopSec=1s"}.issubset(sys.argv)
assert not any(s.startswith(("--unit=", "--setenv=")) for s in sys.argv)
cmd = sys.argv[sys.argv.index("--") + 1:]
assert cmd[-2:] == ["--host-child", "--self-check"]
assert cmd[1:3] == ["-I", "-B"]
os.execve(cmd[0], cmd, {})
""")
        self.assertEqual(provider_runner.probe_host_child(self.env), "ready")
        self.assertFalse((self.root / "bad").exists())

    def test_host_probe_rejects_mismatched_runtime_and_missing_or_unusable_service(self):
        self.assertEqual(provider_runner.probe_host_child(self.env), "outside")
        self.install_runner()
        self.assertEqual(provider_runner.probe_host_child(self.env), "missing")
        self.executable("systemd-run")
        for diagnostic, status in (
            ("Failed to connect to user scope bus", "session"),
            ("unrecognized option '--expand-environment=no'", "options"),
            ("ModuleNotFoundError: No module named embercade", "runner"),
            ("random failure", "failed"),
        ):
            with self.subTest(diagnostic=diagnostic), patch.object(subprocess, "run",
                    return_value=subprocess.CompletedProcess([], 1, "", diagnostic + "/private/path")) as run:
                self.assertEqual(provider_runner.probe_host_child(self.env), status)
                row = self.check("de").probes.host_child
                self.assertEqual(row.state, "bad")
                self.assertNotIn("/private/path", str(row))
                self.assertLessEqual(run.call_args.kwargs["timeout"], 5)
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("service", 5)):
            self.assertEqual(self.check().probes.host_child.state, "unknown")
        with patch.object(subprocess, "run") as run:
            (self.root / "share/embercade/app/embercade").unlink()
            self.assertEqual(provider_runner.probe_host_child(self.env), "runner")
            run.assert_not_called()

    def test_self_check_never_launches_an_emulator_or_controller_watcher(self):
        with patch.object(provider_runner, "run_host_provider") as run, patch("builtins.print"):
            self.assertEqual(provider_runner.main(("--host-child", "--self-check")), 0)
            self.assertEqual(provider_runner.main(("--host-child", "--self-check", "game")), 2)
            run.assert_not_called()

    def test_production_provider_checks_are_shared_between_both_systems(self):
        game = self.executable("Game.AppImage", 'echo run > "$HOME/bad"')
        self.config = {"emulators": {key: {"provider": "appimage", "executable": str(game)}
                                       for key in ("xenia-edge", "shadps4")}}
        self.executable("vulkaninfo")
        with patch("embercade.system_check.inspect_appimage_provider",
                   return_value=XeniaProviderStatus("FOUND", "")), \
             patch("embercade.system_check.appimage_host_dependencies", return_value=()), \
             patch.object(system_probes, "probe_host_child", return_value="ready") as probe, \
             patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, VULKAN)) as run:
            check = self.check()
            for name in ("ps4", "xbox360"):
                rows = check.system(name)
                self.assertEqual([r.label for r in rows], ["Emulator", "AppImage launch", "Vulkan"])
                self.assertEqual([r.state for r in rows], ["good"] * 3)
            probe.assert_called_once()
            run.assert_called_once()
            self.assertEqual(Path(run.call_args.args[0][0]).name, "vulkaninfo")
            self.check().system("ps4")
            self.assertEqual(probe.call_count, 2)
        self.assertFalse((self.root / "bad").exists())

    def test_information_reports_graphics_drivers_and_shares_probes_with_general(self):
        self.env.update(DISPLAY=":50", WAYLAND_DISPLAY="wayland-7", GAMESCOPE_WAYLAND_DISPLAY="gamescope-0")
        for name in ("vulkaninfo", "glxinfo"):
            self.executable(name)
        with patch.object(subprocess, "run", side_effect=[
                subprocess.CompletedProcess([], 0, VULKAN),
                subprocess.CompletedProcess([], 0, GLX)]) as execute, \
             patch("embercade.system_check.probe_runtime", return_value=SimpleNamespace(healthy=True, python_version="3.14")):
            check = self.check("de")
            rows = check.information()
            general = check.general()
            self.assertEqual(execute.call_count, 2)
            for call in execute.call_args_list:
                self.assertLessEqual(call.kwargs["timeout"], 5)
                self.assertEqual(call.kwargs["env"]["MESA_SHADER_CACHE_DISABLE"], "true")
            self.assertTrue(all(isinstance(row, Check) for row in rows))
            values = {row.label: row.detail for row in rows}
            self.assertEqual(values["Embercade"], __version__)
            self.assertEqual(values["Distribution"], "Example Linux")
            self.assertEqual(values["Sitzung"], "Wayland + X11")
            self.assertEqual(values["Gamescope"], "Erkannt")
            self.assertEqual(values["Vulkan"], "1.3.292")
            self.assertEqual(values["OpenGL"], "4.6")
            self.assertIn("1 von 2", values["Controller"])
            self.assertEqual(values["GPU · Vulkan 1"], "Example GPU")
            self.assertEqual(values["Treiber · Vulkan 1"], "radv · Mesa 25.0")
            self.assertEqual(values["GPU · OpenGL"], "Example Graphics")
            self.assertEqual(values["Treiber · OpenGL"], "Mesa 25.0")
            self.assertNotIn("wayland-7", str(rows))
            self.assertEqual([r.label for r in general[-2:]], ["Vulkan", "OpenGL"])

    def test_no_display_no_tool_timeout_invalid_output_and_software_only(self):
        check = self.check()
        self.assertEqual(check.probes.opengl[0].state, "unknown")
        self.assertEqual(check.probes.vulkan[0].state, "unknown")
        self.env.update(WAYLAND_DISPLAY="wayland-7")
        self.executable("eglinfo")
        self.executable("vulkaninfo")
        with patch.object(subprocess, "run", side_effect=[
                subprocess.CompletedProcess([], 0, EGL), subprocess.TimeoutExpired("vulkaninfo", 4),
                subprocess.CompletedProcess([], 0, "Vulkan Instance Version: 1.4.320"),
                subprocess.CompletedProcess([], 1, VULKAN),
                subprocess.CompletedProcess([], 0, VULKAN[VULKAN.index("GPU1:"):])]) as run:
            self.assertEqual(self.check().probes.opengl[0].state, "info")
            self.assertEqual(run.call_args.args[0][-2:], ["-p", "wayland"])
            for state in ("unknown", "unknown", "unknown", "info"):
                self.assertEqual(self.check().probes.vulkan[0].state, state)
        self.counts.return_value = None
        self.assertEqual(self.check().probes.controllers.state, "unknown")
        self.counts.return_value = (0, 0)
        self.assertEqual(self.check().probes.controllers.state, "info")

    def test_update_launcher_uses_only_current_session_status(self):
        with socket.socket(socket.AF_UNIX) as server:
            # Abstract addresses avoid the Linux 107-byte path limit in long build trees.
            endpoint = f"\0embercade-test-{os.getpid()}-{id(server)}"
            server.bind(endpoint)
            server.settimeout(2)
            server.listen()
            self.env["EMBERCADE_UPDATE_SOCKET"] = endpoint
            for value, expected in (("1", "good"), ("0", "info"), ("unknown", "unknown")):
                commands = []
                def respond():
                    with server.accept()[0] as client:
                        commands.append(client.recv(64))
                        client.sendall(f"OK\nversion\t{__version__}\nmanaged\t{value}\n".encode())
                thread = Thread(target=respond)
                thread.start()
                check = self.check()
                self.assertEqual(check.probes.starter.state, expected)
                self.assertEqual(check.probes.starter.state, expected)
                thread.join(2)
                self.assertEqual(commands, [b"status\n"])
        self.assertEqual(self.check().probes.starter.state, "unknown")

    def test_missing_frontend_socket_cannot_be_mistaken_for_direct_launch(self):
        self.env.update(EMBERCADE_PREFIX="/app", APPIMAGE="/apps/Embercade.AppImage")
        self.assertEqual(self.check().probes.starter.state, "unknown")
        self.env.pop("EMBERCADE_PREFIX")
        self.assertEqual(self.check().probes.starter.state, "info")

    def test_native_emulator_does_not_trigger_transient_service(self):
        self.executable("xenia_edge", 'echo run > "$HOME/bad"')
        with patch.object(system_probes, "probe_host_child") as probe:
            results = self.check().system("xbox360")
        self.assertEqual([row.label for row in results], ["Emulator"])
        self.assertEqual(results[0].state, "good")
        probe.assert_not_called()
        self.assertFalse((self.root / "bad").exists())

    def test_missing_software_and_system_files_target_the_correct_setup_section(self):
        self.env["EMBERCADE_XEMU_EEPROM_SOURCE"] = str(self.root / "absent.bin")
        check = self.check()
        for system, expected in (("xbox360", {"xenia"}), ("ps4", {"shadps4"}),
                                 ("ps3", {"software", "ps3"}), ("psp", {"software", "psp"}),
                                 ("xbox", {"software", "xemu", "xbox"})):
            with self.subTest(system=system):
                self.assertEqual({row.action for row in check.system(system) if row.state == "bad"}, expected)


if __name__ == "__main__":
    unittest.main()
