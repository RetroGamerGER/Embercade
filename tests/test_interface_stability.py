# SPDX-License-Identifier: MIT
"""Compile the actual ES single-scrape and message-box paths with offline doubles."""
from pathlib import Path
import os
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / ".work/ui/es-source"
PUGI = Path(os.environ.get("EMBERCADE_TEST_PUGIXML_SOURCE", ROOT / ".work/pugixml/src"))
PATCH = ROOT / "patches/emulationstation/0029-embercade-interface-stability.patch"


def routine(source, signature):
    start = source.index(signature)
    return source[start:source.index("\n}", start) + 2]


def prepare_sources(folder):
    # A developer's working UI can still be on the previous patch series.
    # Apply the new hunks to private copies only, without invoking the builder.
    prepared = "bool updateGamelist(" in (UI / "es-app/src/Gamelist.cpp").read_text()
    sources = {}
    for hunk in re.split(r"(?=^--- a/)", PATCH.read_text(), flags=re.M)[1:]:
        rel = Path(hunk.splitlines()[0].removeprefix("--- a/"))
        if rel.suffix == ".po":
            continue
        target = folder / rel.name
        shutil.copyfile(UI / rel, target)
        if not prepared:
            subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", target],
                           input=hunk, text=True, check=True, stdout=subprocess.DEVNULL)
        sources[rel.name] = target.read_text()
    return sources


@unittest.skipUnless((UI / "es-core/src/components/ComponentGrid.cpp").is_file() and
                     (PUGI / "pugixml.cpp").is_file() and shutil.which("c++") and shutil.which("patch"),
                     "Prepared UI, pugixml sources, patch and C++ compiler required")
class InterfaceStabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.work = Path(temp.name)
        s = cls.sources = prepare_sources(cls.work)
        grid = (UI / "es-core/src/components/ComponentGrid.cpp").read_text()
        writer = (UI / "es-app/src/EmbercadeGamelistSave.h").read_text()
        parts = {
            "REVISION": writer[writer.index("inline std::string revision("):writer.index("class Writer")],
            "UPDATE": routine(s["Gamelist.cpp"], "bool updateGamelist("),
            "SAVE": s["GuiGameOptions.cpp"].split("// Keep the controller UI responsive", 1)[1]
                    .split("\n", 1)[1].split("\n\t\t\t});", 1)[0],
            "LIMIT": routine(s["Scraper.cpp"], "std::string scrapeLimitMessage("),
            "NORMAL": next(x for x in s["Scraper.h"].splitlines() if "virtual bool isNoMatch" in x),
            "ARCADE": s["ArcadeDBJSONScraper.h"].split("// ArcadeDB also", 1)[1]
                      .split("\n", 1)[1].split("bool isGameRequest", 1)[0],
            "FILTERS": routine(s["ScreenScraper.cpp"], "void ScreenScraperScraper::generateRequests(")
                       .split("std::vector<unsigned short> p_ids;", 1)[1][:-1],
            "DIALOG": s["GuiMsgBox.cpp"].split("// Keep short choices", 1)[1]
                      .split("\n", 1)[1].split("mGrid.setEntry(mButtonGrid", 1)[0],
            "MOVE": routine(grid, "bool ComponentGrid::moveCursor("),
            "INPUT": routine(grid, "bool ComponentGrid::input("),
        }
        code = Path(__file__).with_suffix(".cpp.in").read_text()
        for key, body in parts.items():
            code = code.replace("// INSERT " + key, body)
        (cls.work / "probe.cpp").write_text(code)
        build = subprocess.run(["c++", "-std=c++17", "-I", PUGI, "probe.cpp", PUGI / "pugixml.cpp",
                                "-o", "probe"], cwd=cls.work, text=True, capture_output=True, timeout=60)
        if build.returncode:
            raise AssertionError(build.stderr)

    def probe(self, scenario):
        with tempfile.TemporaryDirectory(dir=self.work) as profile:
            subprocess.run([self.work / "probe", scenario], cwd=profile, check=True, timeout=10)

    def test_single_scrape_saved_immediately_without_losing_other_entries(self):
        self.probe("saved")

    def test_refused_or_corrupt_gamelist_keeps_recovery_and_warns(self):
        self.probe("refused")
        self.probe("corrupt")

    def test_disabled_persistence_never_writes(self):
        self.probe("disabled")
        self.probe("ignore")

    def test_another_client_replacing_a_same_size_list_or_removing_it_blocks_stale_writes(self):
        self.probe("replaced")
        self.probe("removed")
        source = self.sources["Gamelist.cpp"]
        self.assertIn("system->setGamelistRevision(EmbercadeGamelist::revision(xmlpath))", source)
        self.assertIn('root.append_attribute("parentRevision")', source)
        self.assertIn("system->getGamelistRevision() != parent.value()", source)

    def test_active_batch_keeps_its_pending_edits(self):
        self.probe("batch")

    def test_only_arcadedb_treats_400_as_no_match(self):
        self.probe("arcade")

    def test_rate_limits_and_manually_selected_media(self):
        self.probe("limits")
        scraper = self.sources["Scraper.cpp"]
        self.assertIn("req.mInteractiveRequest = mManual", scraper)
        self.assertIn("scrapeLimitMessage(status, mInteractiveRequest)", scraper)
        self.assertIn("getErrorCode() != HttpReq::REQ_429_TOOMANYREQUESTS", scraper)
        self.assertNotIn("isNoMatch(status) || status == HttpReq::REQ_IO_ERROR", scraper)
        self.assertNotIn("mRequest->getErrorMsg()", routine(scraper, "void ScraperHttpRequest::update()"))
        self.assertIn("new MDResolveHandle(*this, search, search.isManualScrape)", scraper)
        ui = self.sources["ScraperSearchComponent.cpp"]
        self.assertIn("mInitialSearch.isManualScrape = true", ui)
        self.assertIn("scrapeLimitMessage(mMDResolveHandle->getErrorCode(), true)", ui)
        self.assertLess(ui.index("if (engine->limited)"), ui.index('_("NO GAMES FOUND - SKIP")'))
        self.assertNotIn("Scraper::getScraper(ss->name)->search", ui)
        self.assertIn("No active scraper supports this system.", ui)

    def test_screenscraper_separate_system_filters_with_one_fallback(self):
        self.probe("systems")

    def test_long_dialogs_stack_only_when_needed_and_all_buttons_remain_selectable(self):
        self.probe("buttons")
