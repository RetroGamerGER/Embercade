"""Simulated repository and authentication responses only. Never invoke a host tool."""
from dataclasses import replace
import os
import subprocess
import unittest
from unittest.mock import patch

from embercade import guided_packages as guided, host_requirements as host
from embercade.host_platform import DistroInfo


ARCH = DistroInfo("arch", "Arch", ())
OTHER = DistroInfo("ubuntu", "Ubuntu", ("debian",))
TOOLS = {"/usr/bin/pkexec", "/usr/bin/pacman"}


class GuidedPackages(unittest.TestCase):
    def setUp(self):
        self.run = self.enterContext(patch.object(subprocess, "run", side_effect=self.respond))
        self.os_release = self.enterContext(patch.object(guided, "read_os_release", return_value=ARCH))
        self.tools = set(TOOLS)
        self.enterContext(patch.object(os.path, "isfile", side_effect=lambda path: path in self.tools))
        self.enterContext(patch.object(os, "access", side_effect=lambda path, mode: path in self.tools))
        self.available = {"retroarch", "dolphin-emu", "pcsx2", "pcsx2-git", "python", "fuse2",
                          "xorg-xrandr", "squashfs-tools", "xemu-git", "systemd", "kscreen"}
        self.present = set()
        self.status = 0

    def respond(self, argv, **kwargs):
        self.assertEqual(kwargs["cwd"], "/")
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertFalse(kwargs.get("shell"))
        if argv[0] == "/usr/bin/pkexec":
            return subprocess.CompletedProcess(argv, self.status)
        program, mode, end, name = argv
        self.assertEqual(program, "/usr/bin/pacman")
        self.assertEqual(end, "--")
        self.assertIn(mode, ("-Q", "-Si"))
        found = name in (self.present if mode == "-Q" else self.available)
        return subprocess.CompletedProcess(argv, 0 if found else 1)

    def report(self, *systems, missing=(), programs=()):
        requirements = (*host.HOST_REQUIREMENTS, host.XRANDR_REQUIREMENT,
                        host.XENIA_FUSE_REQUIREMENT, host.XENIA_SCOPE_REQUIREMENT)
        return host.HostAssessment(
            ARCH, tuple(host.RequirementStatus(item, item.key not in missing, "") for item in requirements),
            (host.CoreRequirementStatus("nestopia", False, "", "libretro-nestopia"),),
            systems, active_emulators=programs,
        )

    def test_collection_selects_only_required_packages_and_never_asks_for_auth(self):
        report = self.report("snes", "megadrive", missing=(
            "retroarch", "xemu", "dolphin", "python", "appimage-reader",
            "vulkan-tools", "libretro-shaders", "display-query", "systemd-run", "fuse2",
        ))
        self.assertEqual(guided.recommendations(report), ("python", "retroarch", "xorg-xrandr"))
        self.assertEqual({call.args[0][-1] for call in self.run.call_args_list},
                         {"python", "retroarch", "xorg-xrandr"})

    def test_readers_and_xbox_runtime_only_for_relevant_systems(self):
        missing = ("appimage-reader", "dolphin", "systemd-run", "fuse2")
        self.assertEqual(guided.recommendations(self.report("ps4", missing=missing)), ("squashfs-tools",))
        self.assertEqual(guided.recommendations(self.report("xbox360", missing=missing)),
                         ("fuse2", "squashfs-tools", "systemd"))
        self.assertEqual(guided.recommendations(self.report("wii", "gamecube", missing=missing)), ("dolphin-emu",))
        self.assertEqual(guided.recommendations(self.report("wii", missing=missing, programs=("other",))), ())

    def test_missing_library_unsupported_host_or_missing_tool_never_probes(self):
        for systems in ((), ("ps5", "switch")):
            self.assertFalse(guided.recommendations(self.report(*systems, missing=("python",))))
        report = self.report("snes", missing=("retroarch",))
        self.assertFalse(guided.recommendations(replace(report, distro=OTHER)))
        self.os_release.return_value = OTHER
        self.assertEqual(guided.install(("retroarch",)), 2)
        self.os_release.return_value = ARCH
        for missing in TOOLS:
            self.tools = TOOLS - {missing}
            self.assertFalse(guided.recommendations(report))
            self.assertEqual(guided.install(("retroarch",)), 2)
        self.run.assert_not_called()

    def test_uses_existing_sources_and_never_upgrades_or_switches_an_installed_build(self):
        report = replace(self.report("xbox", "ps2", "ps3", missing=("xemu", "pcsx2", "rpcs3")),
                         distro=DistroInfo("derivative", "Derivative", ("arch",)))
        self.assertEqual(guided.recommendations(report), ("pcsx2", "xemu-git"))
        self.available.remove("pcsx2")
        self.assertEqual(guided.recommendations(report), ("pcsx2-git", "xemu-git"))
        self.present.update({"xemu", "pcsx2-git"})
        self.assertFalse(guided.recommendations(report))
        self.assertEqual(guided.install(("xemu-git",)), 2)
        self.assertEqual({call.args[0][0] for call in self.run.call_args_list}, {"/usr/bin/pacman"})

    def test_invalid_packages_core_packages_and_optional_features_never_reach_subprocess(self):
        for value in (("xemu", "xemu-git"), ("retroarch", "retroarch"), ("retroarch", "--overwrite"),
                      ("other",), ("libretro-nestopia",), ("python\n",), ("vulkan-tools",), ["python"], (None,)):
            self.assertEqual(guided.install(value), 2)
        self.assertEqual(guided.install(()), 0)
        injected = host.HostRequirement("python", "Python", "unlisted-package")
        fake = replace(self.report("snes"), requirements=(host.RequirementStatus(injected, False, ""),))
        self.assertFalse(guided.recommendations(fake))
        self.run.assert_not_called()

    def test_confirmed_install_is_one_fixed_command_with_clean_environment_and_real_exit_status(self):
        approved = ("dolphin-emu", "pcsx2")
        for code in (0, 1, 126, 127):
            self.status = code
            self.run.reset_mock()
            with patch.dict(os.environ, {"PATH": "/unsafe", "LD_PRELOAD": "/unsafe/library.so",
                                         "PYTHONPATH": "/unsafe", "DISPLAY": ":1"}, clear=True):
                self.assertEqual(guided.install(approved), code)
            calls = [call for call in self.run.call_args_list if call.args[0][0] == "/usr/bin/pkexec"]
            self.assertEqual(len(calls), 1)
            call, = calls
            self.assertEqual(call.args[0], ["/usr/bin/pkexec", "--disable-internal-agent", "/usr/bin/pacman",
                                            "-S", "--needed", "--noconfirm", "--", *approved])
            self.assertNotIn("timeout", call.kwargs)
            self.assertEqual(call.kwargs["env"]["DISPLAY"], ":1")
            self.assertNotIn("/unsafe", repr(call.kwargs["env"]))

    def test_unavailable_or_stale_plan_is_not_partially_executed(self):
        report = self.report("ps2", "snes", missing=("retroarch", "pcsx2"))
        approved = guided.recommendations(report)
        self.available.remove("pcsx2")
        self.assertEqual(guided.install(approved), 2)
        self.assertNotIn("pcsx2-git", {call.args[0][-1] for call in self.run.call_args_list
                                      if call.args[0][1] == "-Si"})
        self.assertEqual({call.args[0][0] for call in self.run.call_args_list}, {"/usr/bin/pacman"})
        self.run.side_effect = subprocess.TimeoutExpired("probe", 5)
        self.assertFalse(guided.recommendations(report))
        self.assertEqual(guided.install(approved), 2)
