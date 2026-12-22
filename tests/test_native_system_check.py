"""Compile the native system check bridge and exercise the real pipe protocol."""

import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
PATCHES = PROJECT / "patches/emulationstation"
VALID = (
    "plan\t2\n"
    "progress\tgeneral\tInstallation\n"
    "check\tgood\tRuntime\tOK\t\t\n"
    "result\tgeneral\tInstallation\tgood\t\t1\n"
    "progress\tmsx2+\tMSX2+\n"
    "check\tbad\tBIOS\tFehlt\tDatei prüfen\tbios\n"
    "result\tmsx2+\tMSX2+\tbad\tFehlt\t0\n"
    "done\n"
)


@unittest.skipUnless(shutil.which("c++") and shutil.which("git"), "Needs c++ and git")
class NativeSystemCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name)
        for number, name in (("0017", "EmbercadeEmulatorMenu"), ("0019", "EmbercadeSystemCheck"),
                             ("0021", "EmbercadeSystemCheck"), ("0025", "EmbercadeSystemCheck")):
            source, = PATCHES.glob(number + "-*.patch")
            subprocess.run(
                ["git", "apply", "--no-index", "--include=es-app/src/" + name + ".h", source],
                cwd=root, check=True, env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.parent)),
            )
        cls.probe = root / "probe"
        source = root / "probe.cpp"
        source.write_text(r'''
#include "EmbercadeSystemCheck.h"
#include "EmbercadeLaunchNotice.h"
#include <iostream>

using namespace EmbercadeChecks;
int main(int argc, char** argv)
{
    std::string mode(argv[1]);
    if (mode == "notice")
    {
        auto reason = EmbercadeLaunchNotice::consume(argv[2]);
        return reason >= EmbercadeLaunchNotice::Reason::Game ? 0 : 1;
    }
    Worker worker;
    if (mode == "clear") worker.start(0, "de", "history", "", "", argv[2], argv[3]);
    else if (mode == "once") worker.start(0, "de", "mame", "", argv[3], argv[2], {}, "fbneo");
    else worker.start(0, "de", "msx2+", "msx2+,nes", argc > 3 ? argv[3] : "", argv[2]);
    for (unsigned tick = 0; tick < 5000 && worker.busy(); ++tick)
    {
        if (mode == "cancel" && worker.report.count) worker.cancel(tick);
        worker.poll(tick + (mode == "timeout" ? 100000 : 0));
        if (worker.busy()) usleep(1000);
    }
    if (worker.phase == Phase::Canceled) return 7;
    if (worker.phase != Phase::Complete) return 1;
    for (const auto& pair : worker.report.results)
    {
        auto& row = pair.second;
        std::cout << row.id << " " << rank(row.state) << " " << row.games << std::endl;
        for (auto& f : row.checks)
            std::cout << f.detail << ":" << f.advice << ":" << f.action << std::endl;
    }
    return 0;
}
''')
        subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                        "-I", root / "es-app/src", "-I", PATCHES, source,
                        "-o", cls.probe], check=True)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cli = self.root / "launcher with spaces"

    def run_worker(self, body, *, mode="run", game=None):
        self.cli.write_text("#!/bin/sh\n" + body + "\n")
        self.cli.chmod(0o755)
        return subprocess.run(
            [self.probe, mode, self.cli] + ([game] if game else []),
            text=True, capture_output=True, timeout=7, cwd=self.root, env={"PATH": os.defpath},
        )

    def test_game_check_transmits_temporary_core_only_for_that_game(self):
        body = "printf '%s\\n' \"$@\" > args\nprintf '%s' '" + VALID + "'"
        game = "/my game/sample.zip"
        self.assertEqual(self.run_worker(body, mode="once", game=game).returncode, 0)
        self.assertEqual((self.root / "args").read_text().splitlines()[-4:],
                         ["--rom", game, "--once-core", "fbneo"])
        self.assertEqual(self.run_worker(body, game=game).returncode, 0)
        self.assertNotIn("--once-core", (self.root / "args").read_text())

    def test_history_clear_targets_are_separate_from_read_only_checks(self):
        body = "printf '%s\\n' \"$@\" > args\nprintf '%s' '" + VALID + "'"
        self.assertEqual(self.run_worker(body, mode="clear", game="../anything").returncode, 1)
        self.assertFalse((self.root / "args").exists())
        for sid, arguments in (("msx2+", ["--system", "msx2+"]), ("*", ["--all"])):
            result = self.run_worker(body, mode="clear", game=sid)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((self.root / "args").read_text().splitlines(),
                             ["system-check", "clear-history", "--language", "de", *arguments])

    def test_native_editors_match_cli_allowlist_and_catalogs(self):
        from embercade.first_run import WIZARD_SECTIONS
        source, = PATCHES.glob("0021-*.patch")
        additions, = PATCHES.glob("0023-*.patch")
        # 0023 also changes the update page. Only the system-check catalog
        # uses the local tr() shorthand in GuiEmbercadeSystemCheck.cpp.
        sections = additions.read_text().split("diff --git ")
        text = source.read_text() + "\n".join(section for section in sections
                                            if not section.startswith("a/es-app/src/guis/GuiEmbercadeUpdates.h"))
        direct, = PATCHES.glob("0027-*.patch")
        text += direct.read_text().split("--- a/es-app/src/guis/GuiEmbercadeSystemCheck.cpp")[1]
        destinations = re.findall(r'^\+\s*\{ "(\w+)", "([^"]+)", (?:false|true) \},?$', text, re.M)
        self.assertCountEqual([row[0] for row in destinations], WIZARD_SECTIONS)
        labels = {row[1] for row in destinations}
        labels.update(re.findall(r'^\+.*?(?:tr\(|pgettext\("embercade-check", )"([^"]+)"', text, re.M))
        previous, = PATCHES.glob("0019-*.patch")
        catalog = previous.read_text() + text
        for label in labels:
            self.assertEqual(catalog.count(f'+msgid "{label}"'), 2, label)

    def test_updates_and_downloads_share_the_main_menu_and_keep_existing_downloads(self):
        from embercade.first_run import DOWNLOAD_SECTIONS
        direct, = PATCHES.glob("0027-*.patch")
        diff = direct.read_text()
        added = "\n".join(line[1:] for line in diff.splitlines() if line.startswith("+"))
        self.assertIn('-\t\ts->addEntry(_("SOFTWARE UPDATES")', diff)
        self.assertIn('id.empty() ? _("UPDATES & DOWNLOADS")', added)
        self.assertIn("addDownloadEntries(menu);", added)
        self.assertIn("if (addDownloads) addDownloads(this);", added)
        self.assertIn("if (!page.empty()) return;", added)
        self.assertIn("if (!EmbercadeUpdates::enabled())", added)
        self.assertEqual(added.count("isUIModeFull()"), 3)
        self.assertCountEqual(re.findall(r'requestSetup\(window, "([a-z-]+)"\)', added), DOWNLOAD_SECTIONS)
        for label in ("DOWNLOAD EMULATOR APPIMAGES", "DOWNLOAD RETROARCH CORES"):
            self.assertIn(f'tr("{label}")', added)
            self.assertEqual(added.count(f'msgid "{label}"'), 2)

    def test_xbox_choice_is_limited_to_system_and_game_context_menus(self):
        patch, = PATCHES.glob("0023-*.patch")
        changes = {}
        for section in patch.read_text().split("diff --git ")[1:]:
            path = Path(section.split()[0])
            changes[path.name] = "\n".join(line[1:] for line in section.splitlines()
                                           if line.startswith("+") and not line.startswith("+++"))
        menu = changes["GuiMenu.cpp"]
        game = changes["GuiGameOptions.cpp"]
        self.assertNotIn('s->addEntry(pgettext("embercade-check", "XBOX 360 EMULATOR")', menu)
        self.assertIn("!fileData", menu)
        self.assertIn("EmbercadeChecks::openXboxChoice(mWindow);", menu)
        self.assertIn("EmbercadeChecks::openXboxChoice(window, rom);", game)
        self.assertEqual(sum(body.count("EmbercadeChecks::openXboxChoice(")
                             for body in changes.values()), 2)
        check = changes["GuiEmbercadeSystemCheck.cpp"]
        self.assertNotIn('tr("CHOOSE EMULATOR")', check)
        self.assertNotIn("RESTORE PREVIOUS VERSION", check)

    def test_exact_arguments_and_complete_records_including_empty_final_columns(self):
        game = "/userdata/roms/msx2+/A; touch touched $(false).rom"
        body = "printf '%s\\n' \"$@\" > args\nprintf '%s' '" + VALID + "'"
        for rom in (None, game):
            result = self.run_worker(body, game=rom)
            self.assertEqual(result.returncode, 0, result.stderr)
            expected = ["system-check", "run", "--language", "de", "--scope", "msx2+",
                        "--systems", "msx2+,nes"]
            self.assertEqual((self.root / "args").read_text().splitlines(),
                             expected + (["--rom", game] if rom else []))
            self.assertFalse((self.root / "touched").exists())
            self.assertEqual(result.stdout, "general 3 1\nOK::\nmsx2+ 0 0\nFehlt:Datei prüfen:bios\n")

    def test_truncated_oversized_and_out_of_sequence_records_are_never_committed(self):
        for text in (
            VALID.removesuffix("done\n"), VALID.rstrip(), VALID + "done\n",
            VALID.replace("plan\t2", "plan\t3"), VALID.replace("bad", "perfect"),
            VALID.replace("result\tmsx2+", "result\tsnes"),
            VALID.replace("msx2+", "../../profile"), VALID.replace("Fehlt", "x" * 32769),
            VALID.replace("Fehlt", "extra\tcolumn"), VALID.replace("msx2+", "general"),
            VALID.replace("progress\tmsx2+\tMSX2+\n", ""),
        ):
            with self.subTest(prefix=text[:30], length=len(text)):
                result = self.run_worker("printf '%s' '" + text + "'")
                self.assertEqual((result.returncode, result.stdout), (1, ""))
        result = self.run_worker("printf '%s' '" + VALID + "'\nexit 1")
        self.assertEqual((result.returncode, result.stdout), (1, ""))

    def test_cancel_and_timeout_stop_only_the_owned_worker(self):
        result = self.run_worker("trap '' TERM\nprintf 'plan\\t1\\n'\nsleep 25", mode="cancel")
        self.assertEqual(result.returncode, 7)
        self.assertEqual(self.run_worker("sleep 25", mode="timeout").returncode, 1)
        self.assertEqual(self.run_worker("printf '%s' '" + VALID + "'").returncode, 0)

    def test_launch_failures_are_single_use_whitelisted_codes(self):
        path = self.root / "launch notice"
        for reason in ("game", "emulator", "core", "bios", "firmware", "busy", "controller",
                       "config", "runtime", "failed", "backup", "xenia-profile", "unrecognized", "x" * 256):
            path.write_text("start-" + reason + "\n")
            result = subprocess.run([self.probe, "notice", path], timeout=3)
            self.assertEqual(result.returncode, int(reason in ("unrecognized", "x" * 256)))
            self.assertFalse(path.exists())
