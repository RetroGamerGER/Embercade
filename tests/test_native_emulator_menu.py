"""Exercise the native frontend's provider protocol and synchronous process launch."""

from pathlib import Path
import shutil
import sys
import subprocess
import tempfile
import unittest


class NativeEmulatorMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("c++") or not shutil.which("git"):
            raise unittest.SkipTest("Native emulator menu tests require c++ and git")
        cls.workspace = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.workspace.cleanup)
        root = Path(cls.workspace.name)
        repository = Path(__file__).resolve().parents[1]
        header = "es-app/src/EmbercadeEmulatorMenu.h"
        patch = repository / "patches/emulationstation/0017-embercade-native-emulator-settings.patch"
        subprocess.run(["git", "apply", "--no-index", "--include=" + header, patch],
                       cwd=root, check=True)
        probe = root / "check.cpp"
        probe.write_text('''#include "EmbercadeEmulatorMenu.h"
#include <iostream>

int main(int argc, char** argv)
{
    if (argc == 3)
        return EmbercadeEmulatorMenu::open(argv[1], argv[2]);

    auto catalog = EmbercadeEmulatorMenu::readCatalog(argv[1]);
    for (const auto& emulator : catalog.emulators)
        std::cout << emulator.id << "|" << emulator.name << "|"
                  << emulator.supports("ps2") << "|" << emulator.supports("ps3") << "\\n";
    return catalog.loaded ? 0 : 1;
}
''')
        cls.probe = root / "check"
        subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                        "-I", root / "es-app/src", probe, "-o", cls.probe], check=True)

    def setUp(self):
        self.fixture = tempfile.TemporaryDirectory()
        self.addCleanup(self.fixture.cleanup)
        self.backend = Path(self.fixture.name) / "test launcher"
        self.marker = Path(self.fixture.name) / "args"

    def script(self, body):
        self.backend.write_text("#!/bin/sh\n" + body)
        self.backend.chmod(0o755)

    def test_catalog_matches_exact_system_ids_and_keeps_display_names(self):
        self.script('test "$1" = emulator-settings && test "$2" = --list || exit 4\n'
                    "printf 'pcsx2\\tPCSX2 (Qt)\\tps2\\nrpcs3\\tRPCS3\\tps3,ps3-test\\n'\n"
                    "printf 'unsupported line\\ninvalid\\tMissing systems\\n'\n")
        result = subprocess.run([self.probe, self.backend], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.splitlines(), ["pcsx2|PCSX2 (Qt)|1|0", "rpcs3|RPCS3|0|1"])

    def test_failed_discovery_drops_partial_catalog_and_empty_catalog_is_valid(self):
        self.script("printf 'pcsx2\\tPCSX2\\tps2\\n'\nexit 1\n")
        result = subprocess.run([self.probe, self.backend], capture_output=True)
        self.assertEqual((result.returncode, result.stdout), (1, b""))
        self.script("exit 0\n")
        result = subprocess.run([self.probe, self.backend], capture_output=True)
        self.assertEqual((result.returncode, result.stdout), (0, b""))

    def test_open_waits_and_preserves_exact_arguments_and_backend_status(self):
        for status in (0, 69, 75, 1):
            with self.subTest(status=status):
                self.script(f'printf "%s\\n" "$@" > "{self.marker}"\nexit {status}\n')
                result = subprocess.run([self.probe, self.backend, "example with spaces"], check=False)
                self.assertEqual(result.returncode, status)
                self.assertEqual(self.marker.read_text().splitlines(),
                                 ["emulator-settings", "--open", "example with spaces"])
                self.marker.unlink()

    def test_native_menu_uses_the_selected_profile_through_the_real_cli(self):
        root = Path(self.fixture.name)
        provider = root / "selected PCSX2"
        provider.write_text('#!/bin/sh\nprintf "%s\\n" "$XDG_CONFIG_HOME" > "$TEST_RECORD"\n')
        provider.chmod(0o755)
        config = root / "selected.toml"
        config.write_text(f'[executables]\npcsx2 = "{provider}"\n')
        self.script('exec "$PYTHON_EXE" -B -m embercade "$@"\n')
        env = {
            "HOME": str(root / "home"), "PATH": str(root / "empty-path"),
            "PYTHON_EXE": sys.executable, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
            "EMBERCADE_SESSION_CONFIG": str(config), "TEST_RECORD": str(self.marker),
        }
        listed = subprocess.run([self.probe, self.backend], env=env,
                                capture_output=True, text=True, check=True)
        self.assertEqual(listed.stdout.splitlines(), ["pcsx2|PCSX2|1|0"])
        opened = subprocess.run([self.probe, self.backend, "pcsx2"], env=env,
                                capture_output=True, text=True)
        self.assertEqual(opened.returncode, 0, opened.stderr)
        self.assertEqual(Path(self.marker.read_text().strip()), root / "home/.config/embercade/emulators")

    def test_missing_executable_is_a_reported_failure(self):
        for args in ([self.backend], [self.backend, "dolphin"]):
            with self.subTest(args=args):
                result = subprocess.run([self.probe, *args], capture_output=True)
                self.assertNotEqual(result.returncode, 0)
