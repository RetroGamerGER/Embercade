"""Compile the relevant routines from the prepared native frontend with small test doubles."""
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / ".work/ui/es-source"
PUGI = Path(os.environ.get("EMBERCADE_TEST_PUGIXML_SOURCE", ROOT / ".work/pugixml/src"))


def routine(file, declaration):
    source = (SOURCE / file).read_text()
    start = source.index(declaration)
    return source[start:source.index("\n}", start) + 2]


@unittest.skipUnless((SOURCE / "es-core/src/Settings.cpp").is_file(), "Prepared frontend required")
class FrontendStabilityTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("g++"), "C++ compiler required")
    def test_netplay_options_never_reach_the_desktop_launch_command_or_log(self):
        source = (SOURCE / "es-app/src/FileData.cpp").read_text()
        if "Never send lobby data" not in source:
            patch = (ROOT / "patches/emulationstation/0031-embercade-private-launch.patch").read_text()
            with TemporaryDirectory() as work:
                target = Path(work) / "FileData.cpp"
                target.write_text(source)
                subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", target],
                               input=patch.split("--- a/locale/", 1)[0], text=True, check=True,
                               stdout=subprocess.DEVNULL)
                source = target.read_text()
        launch = source.split("bool FileData::launchGame(", 1)[1].split("\n}", 1)[0]
        self.assertNotRegex(launch, r"LOG\(.*\bcommand\b")
        command = source.split("std::string command = system->getLaunchCommand(emulator, core);", 1)[1]
        guard = command.split("if (forceCore)", 1)[0]
        with TemporaryDirectory() as work:
            Path(work, "test.cpp").write_text(r'''
#include <cassert>
#include <string>
enum Mode { DISABLED, CLIENT, SPECTATOR, SERVER };
struct Options { Mode netPlayMode; };
std::string build(Options options) {
    std::string command = "\"/app/bin/embercade\" launch --system snes --rom sample.sfc";
''' + guard + r'''
    if (options.netPlayMode != DISABLED)
        command += " -netplaysession test_session -netplaypass test_password";
    return command;
}
int main() {
    assert(!build({DISABLED}).empty());
    for (auto mode : {CLIENT, SPECTATOR, SERVER})
        assert(build({mode}).empty());
}
''')
            subprocess.run(["g++", "-std=c++17", "test.cpp", "-o", "test"], cwd=work, check=True, timeout=30)
            subprocess.run(["./test"], cwd=work, check=True, timeout=5)

    def test_detached_preload_copies_the_save_state_flag(self):
        cache = (SOURCE / "es-core/src/utils/FileSystemUtil.cpp").read_text()
        worker = cache.split("void preloadFileSystemCache(")[1].split("thread.detach();")[0]
        self.assertIn("auto doWork = [trySaveStates]", worker)

    @unittest.skipUnless(shutil.which("g++") and (PUGI / "pugixml.cpp").is_file(),
                         "C++ compiler and pugixml sources required")
    def test_native_config_help_scraper_random_system_and_animation(self):
        scraper = routine("es-app/src/scrapers/Scraper.cpp", "bool Scraper::hasAnyMedia(FileData* file)")
        enums = []
        for name in ("ScraperMediaSource", "MetaDataId"):
            values = sorted(set(re.findall(name + r"::(\w+)", scraper)))
            enums.append("enum class " + name + " { " + ",".join(values) + " };")
        settings = "es-core/src/Settings.cpp"
        save = routine(settings, "bool Settings::saveFile()")
        # Only the early return is relevant. The normal writer would require private credentials.
        guard = save[:save.index("LOG(LogDebug)")] + "return true;\n}"
        code = "\n".join([
            '#include "pugixml.hpp"', '#include "animations/Animation.h"',
            *enums, Path(__file__).with_name("native").joinpath("stability.cpp.in").read_text(),
            scraper, guard, routine(settings, "void Settings::loadFile()"),
            routine("es-app/src/SystemData.cpp", "SystemData* SystemData::getRandomSystem()"),
            routine("es-core/src/components/HelpComponent.cpp", "void HelpComponent::setOpacity("),
        ])
        with TemporaryDirectory() as work:
            Path(work, "test.cpp").write_text(code)
            subprocess.run(["g++", "-std=c++17", "-I", PUGI, "-I", SOURCE / "es-core/src",
                            "test.cpp", PUGI / "pugixml.cpp", "-o", "test"], cwd=work, check=True, timeout=60)
            subprocess.run(["./test"], cwd=work, check=True, timeout=10)
