"""Native update status, selection and session events with isolated CLI fixtures."""

from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from embercade.update_preferences import load_preferences, preset, save_preferences
from embercade.updates import update_service


PROJECT = Path(__file__).resolve().parents[1]


class NativeUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("c++") or not shutil.which("git"):
            raise unittest.SkipTest("The frontend bridge needs c++ and git")
        cls.work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.work.cleanup)
        root = Path(cls.work.name)
        for number, name in (("0017", "EmbercadeEmulatorMenu"), ("0018", "EmbercadeUpdates"),
                             ("0022", "EmbercadeUpdates"), ("0023", "EmbercadeUpdates"),
                             ("0026", "EmbercadeUpdates"), ("0023", "EmbercadeXenia")):
            source, = (PROJECT / "patches/emulationstation").glob(number + "-*.patch")
            subprocess.run(["git", "apply", "--no-index", "--include=es-app/src/" + name + ".h",
                            source], cwd=root, check=True,
                           env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.parent)))
        subprocess.run(["git", "apply", "--no-index", "--include=es-core/src/EmbercadeSystemFile.h",
                        source], cwd=root, check=True,
                       env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.parent)))
        probe = root / "probe.cpp"
        probe.write_text(r'''
#include "EmbercadeUpdates.h"
#include "EmbercadeXenia.h"
#include "es-core/src/EmbercadeSystemFile.h"
#include <csignal>
#include <sys/resource.h>
#include <iostream>

struct Settings {
    std::map<std::string, std::string> values;
    bool writable = true;
    std::string get(const std::string& key) { return values[key]; }
    void set(const std::string& key, const std::string& value) { values[key] = value; }
    bool saveSystemConf() { return writable; }
};

int main(int argc, char** argv)
{
    if (argc == 5 && std::string(argv[2]) == "save")
    {
        if (std::string(argv[4]) == "full") {
            signal(SIGXFSZ, SIG_IGN);
            const struct rlimit limit = {5, 5};
            if (setrlimit(RLIMIT_FSIZE, &limit)) return 3;
        }
        const std::string value = "xbox360.emulator=xenia-canary";
        return EmbercadeSystemFile::save(argv[3], {"removed", value}, "removed") ? 0 : 1;
    }
    if (argc == 5 && std::string(argv[2]) == "xbox")
    {
        Settings conf;
        if (!EmbercadeXenia::select(conf, "", "xenia-edge")) return 1;
        const auto key = EmbercadeXenia::section(argv[3]);
        if (key.empty() || !EmbercadeXenia::select(conf, argv[3], "xenia-canary")) return 2;
        const auto original = conf.values;
        conf.writable = std::string(argv[4]) != "refuse";
        const auto option = conf.writable ? argv[4] : "xenia-edge";
        if (EmbercadeXenia::select(conf, argv[3], option) != conf.writable) return 3;
        if (!conf.writable && original != conf.values) return 4;
        for (const auto& pair : conf.values)
            if (!pair.second.empty()) std::cout << pair.first << "=" << pair.second << "\n";
        return 0;
    }
    if (argc > 2 && std::string(argv[2]) != "inspect-emulators")
        return EmbercadeUpdates::command(argv[2], argc > 3 ? argv[3] : "", argv[1]) ? 0 : 1;
    auto status = EmbercadeUpdates::readStatus(argv[1]);
    if (status.empty())
        return 2;
    if (argc > 2)
    {
        EmbercadeUpdates::Monitor monitor;
        monitor.data = status;
        std::cout << monitor.automatic() << " " << monitor.busy() << "\n";
        for (auto id : { "edge", "ps", "canary" })
        {
            auto row = EmbercadeUpdates::emulator(status, id);
            if (row.empty()) continue;
            std::cout << id << " " << row["version"] << " "
                      << EmbercadeUpdates::canCheck(row["state"]) << " "
                      << EmbercadeUpdates::batchDownload(row) << "\n";
        }
        return 0;
    }
    std::cout << EmbercadeUpdates::preset(status) << "\n"
              << status["state"] << "\n" << status["notes"] << "\n";
}
''')
        cls.probe = root / "probe"
        subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-I", root / "es-app/src", probe, "-o", cls.probe], check=True)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.client = root / "launcher with spaces"
        self.env = {
            "PATH": os.defpath, "HOME": str(root), "PYTHONPATH": str(PROJECT / "src"),
            "PYTHON_EXE": sys.executable, "EMBERCADE_UPDATE_SOCKET": "/unused",
        }
        self.script('exec "$PYTHON_EXE" -B -m embercade "$@"')

    def script(self, body):
        self.client.write_text("#!/bin/sh\n" + body + "\n")
        self.client.chmod(0o755)

    def run_client(self, *args):
        return subprocess.run([self.probe, self.client, *args], env=self.env, text=True,
                              capture_output=True, timeout=10)

    def test_choice_writer_keeps_compatibility_link_and_survives_full_disk(self):
        target = self.client.parent / "config/batocera.conf"
        target.parent.mkdir()
        target.write_text("xbox360.emulator=xenia-edge\n")
        link = self.client.parent / "batocera.conf"
        link.symlink_to(target)
        self.assertEqual(self.run_client("save", link, "full").returncode, 1)
        self.assertEqual(target.read_text(), "xbox360.emulator=xenia-edge\n")
        self.assertEqual(self.run_client("save", link, "ok").returncode, 0)
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_text(), "xbox360.emulator=xenia-canary\n")
        self.assertEqual(list(target.parent.iterdir()), [target])

    def test_native_presets_and_custom_settings_use_real_host_without_network(self):
        save_preferences(preset("manual"), self.env)
        with patch("embercade.updates.releases.latest") as network, update_service(self.env) as directory:
            self.assertIsNotNone(directory)
            self.env["EMBERCADE_UPDATE_SOCKET"] = str(directory / "command")
            # No ready event in this test, so changing policy cannot start the worker.
            for profile in ("notify", "download", "automatic", "manual"):
                with self.subTest(profile=profile):
                    result = self.run_client("set-preset", profile)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(load_preferences(self.env), preset(profile))
                    self.assertEqual(self.run_client().stdout.splitlines()[:2], [profile, "unsupported"])
            self.assertEqual(self.run_client("set-interval", "weekly").returncode, 0)
            self.assertEqual(self.run_client("set-download", "auto").returncode, 0)
            self.assertEqual(self.run_client("set-install", "startup").returncode, 0)
            self.assertEqual(self.run_client().stdout.splitlines()[0], "custom")
            self.assertEqual(load_preferences(self.env),
                             {"interval": "weekly", "download": "auto", "install": "startup"})
            self.assertNotEqual(self.run_client("restart").returncode, 0)
            network.assert_not_called()

    def test_lifecycle_and_confirmation_actions_forward_exact_arguments(self):
        self.script('test "$1" = updates && test "$#" -eq 2 || exit 9\nprintf "%s" "$2"')
        for action in ("ready", "playing", "idle", "quit", "ack", "check", "check-all", "fetch",
                       "pause", "cancel", "skip", "later", "on-exit", "on-startup", "restart", "rollback"):
            with self.subTest(action=action):
                result = self.run_client(action)
                self.assertEqual((result.returncode, result.stdout), (0, action))
        self.script("exit 7")
        self.assertNotEqual(self.run_client("restart").returncode, 0)

    def test_invalid_or_incomplete_status_never_becomes_a_usable_menu(self):
        valid = ("state\tready\nversion\t1.0.3\ninterval\tdaily\ndownload\task\n"
                 "install\task\nnotes\tÄnderungen für Controller\n")
        self.script("printf '%s' '" + valid + "'")
        result = self.run_client()
        self.assertEqual(result.stdout.splitlines(), ["notify", "ready", "Änderungen für Controller"])
        for text, code in ((valid, 1), ("state\tready\n", 0), (valid + "bad row\n", 0),
                           (valid + "notes\t" + "x" * 70000, 0)):
            self.script("printf '%s' '" + text + "'\nexit " + str(code))
            result = self.run_client()
            self.assertEqual((result.returncode, result.stdout), (2, ""))

    def test_independent_emulator_activity_and_batch_eligibility(self):
        base = ("state\tcurrent\nversion\t1.0.8\ninterval\tmanual\ndownload\task\ninstall\task\n"
                "edge_version\t77f2cca\nps_version\t0.19.0\nps_confirm\t0\n")
        for extra, expected in (
            ("core_state\tchecking\ncore_count\t0\n",
             ["0 1", "edge 77f2cca 0 0", "ps 0.19.0 0 0"]),
            ("emulator_auto\t1\nedge_state\tchecking\nps_state\tavailable\n",
             ["1 1", "edge 77f2cca 0 0", "ps 0.19.0 1 1"]),
            ("emulator_auto\t0\nedge_state\tpaused\nedge_confirm\t0\nps_state\tdownloading\n",
             ["0 1", "edge 77f2cca 0 1", "ps 0.19.0 0 0"]),
            ("emulator_auto\t0\nedge_state\tavailable\nedge_confirm\t1\nps_state\tskipped\n",
             ["0 0", "edge 77f2cca 1 0", "ps 0.19.0 1 0"]),
            ("emulator_auto\t1\nedge_state\tavailable\nps_state\texternal\n",
             ["1 0", "edge 77f2cca 1 0", "ps 0.19.0 0 0"]),
            ("emulator_auto\t1\ncanary_state\tdownloading\ncanary_version\tabc1234\n",
             ["1 1", "edge 77f2cca 0 0", "ps 0.19.0 0 0", "canary abc1234 0 0"]),
        ):
            with self.subTest(extra=extra):
                self.script("printf '%s' '" + base + extra + "'")
                result = self.run_client("inspect-emulators")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), expected)

    def test_emulator_commands_select_the_requested_target(self):
        self.script('test "$1" = updates && test "$#" -eq 3 || exit 9\nprintf "%s %s" "$2" "$3"')
        for command, value in (("check", "all"), ("fetch", "edge"), ("pause", "ps"),
                               ("restart", "edge"), ("exit", "ps"), ("restore", "ps"),
                               ("mode", "ps-manual"), ("mode", "edge-automatic"),
                               ("mode", "canary-automatic"), ("fetch", "canary")):
            with self.subTest(command=command, value=value):
                result = self.run_client("emu-" + command, value)
                self.assertEqual((result.returncode, result.stdout), (0, f"emu-{command} {value}"))

    def test_xbox_selection_persists_paired_keys_and_inherits_after_reset(self):
        standard = {"xbox360.emulator=xenia-edge", "xbox360.core=xenia-edge"}
        for rel in ('Disc 1/default.xex', 'Disc 2/default.xex', 'Ä 😀 #=\n"[]/Title.iso', 'a' * 244 + '.iso'):
            path = '/userdata/roms/xbox360/' + rel
            prefix = f'xbox360["{rel.encode().hex()}"]'
            for value in ("xenia-canary", "xenia-edge", "", "refuse"):
                with self.subTest(path=path, value=value):
                    result = self.run_client("xbox", path, value)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    selected = "xenia-canary" if value == "refuse" else value
                    overrides = {f"{prefix}.{k}={selected}" for k in ("emulator", "core")} if selected else set()
                    self.assertEqual(set(result.stdout.splitlines()), standard | overrides)

    def test_xbox_selection_rejects_non_games_and_unknown_emulators(self):
        for path in ("", "outside.iso", "/userdata/roms/ps4/X", "/userdata/roms/xbox360/",
                     "/userdata/roms/xbox360/../X", "/userdata/roms/xbox360//X"):
            self.assertEqual(self.run_client("xbox", path, "xenia-edge").returncode, 2)
        self.assertEqual(self.run_client("xbox", "/userdata/roms/xbox360/X", "shadps4").returncode, 3)

    def test_no_helper_is_spawned_if_the_service_is_not_present(self):
        self.env.pop("EMBERCADE_UPDATE_SOCKET")
        self.script("echo invoked")
        for args in ([], ["ready"], ["quit"]):
            result = self.run_client(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
