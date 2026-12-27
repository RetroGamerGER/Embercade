"""Run the exact C++ library projection, offline, without ES or game files."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "patches/emulationstation/0030-embercade-library.patch"
COLLECTIONS = PATCH.with_name("0032-embercade-collection-versions.patch")


@unittest.skipUnless(shutil.which("c++") and shutil.which("patch"), "C++17 compiler and patch required")
class LibraryGroupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        area = Path(temp.name)
        # Build the actual header and ES adapter with the follow-up patch.
        # Avoid stale build directories and never require a local ROM library.
        original = PATCH.read_text()
        header = original.split("+++ b/es-app/src/EmbercadeLibrary.h\n", 1)[1]
        adapter = original[original.index("+EmbercadeLibrary::Projection EmbercadeLibrary::project"):]
        for name, lines in (
            ("EmbercadeLibrary.h", header.split("\n--- ", 1)[0].splitlines()[1:]),
            ("SystemData.cpp", adapter.split(" GameCountInfo*", 1)[0].splitlines()),
        ):
            if not lines or not all(line.startswith("+") for line in lines):
                raise AssertionError(f"Expected added 0030 source for {name}")
            (area / name).write_text("".join(line[1:] + "\n" for line in lines))
            changes = COLLECTIONS.read_text().split(f"+++ b/es-app/src/{name}\n", 1)[1]
            subprocess.run(["patch", "--silent", "--batch", "--fuzz=0", name], cwd=area,
                           input=changes.split("\n--- ", 1)[0] + "\n", text=True, check=True)
        cls.probe = area / "library"
        subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror", "-I", area,
                        "-x", "c++", Path(__file__).with_suffix(".cpp.in"), "-o", cls.probe], check=True)

    def test_disc_sets_order_gaps_and_ambiguous_names(self):
        subprocess.run([self.probe, "discs"], check=True)

    def test_disc_subtitles_are_selectable_with_original_files(self):
        subprocess.run([self.probe, "captions"], check=True)

    def test_disc_subtitles_preserve_edition_and_format_boundaries(self):
        subprocess.run([self.probe, "separate_sets"], check=True)

    def test_letter_roman_and_opening_disc_labels(self):
        subprocess.run([self.probe, "numbering"], check=True)

    def test_optional_disc_languages_and_independent_localizations(self):
        subprocess.run([self.probe, "disc_languages"], check=True)

    def test_region_preference_and_original_file_identity(self):
        subprocess.run([self.probe, "versions"], check=True)

    def test_reissues_unlicensed_releases_and_sequels(self):
        subprocess.run([self.probe, "reissues"], check=True)

    def test_automatic_region_order_and_personal_preference(self):
        subprocess.run([self.probe, "priority"], check=True)

    def test_anniversary_and_all_other_versions_remain_selectable(self):
        subprocess.run([self.probe, "anniversary"], check=True)

    def test_preference_from_previous_build_across_file_formats(self):
        subprocess.run([self.probe, "legacy"], check=True)

    def test_unknown_editions_publishers_and_numbered_parts(self):
        subprocess.run([self.probe, "tags"], check=True)

    def test_include_demos_prototypes_and_hacks_but_prefer_regular_releases(self):
        subprocess.run([self.probe, "special"], check=True)

    def test_multi_disc_editions_preference_reset_and_filtered_subset(self):
        subprocess.run([self.probe, "both"], check=True)

    def test_multi_disc_formats_remain_complete_and_independent(self):
        subprocess.run([self.probe, "formats"], check=True)

    def test_arcade_catalog_requires_driver_family_and_matching_title(self):
        subprocess.run([self.probe, "arcade"], check=True)

    def test_playlist_formats_and_non_cd_systems_are_preserved(self):
        subprocess.run([self.probe, "playlists"], check=True)

    def test_favorites_recent_search_and_custom_collections(self):
        subprocess.run([self.probe, "collections"], check=True)

    def test_preference_before_last_played_then_region_and_stable_rows(self):
        subprocess.run([self.probe, "recent"], check=True)

    def test_disc_history_and_existing_playlist_precedence(self):
        subprocess.run([self.probe, "disc_history"], check=True)

    def test_compact_edition_region_language_and_long_names(self):
        subprocess.run([self.probe, "labels"], check=True)

    def test_all_views_use_original_game_objects(self):
        patch = PATCH.read_text()
        changes = COLLECTIONS.read_text()
        self.assertEqual(changes.count("+\t\tfor (auto file : mLibrary.rows(files))"), 3)
        self.assertIn("view->setCursor(cursor);", changes)
        self.assertIn("view->hasLibraryChoice(key)", changes)
        self.assertIn("i == group.selected, true);", changes)
        self.assertEqual(patch.count("mLibrary = EmbercadeLibrary::project(files,"), 3)
        self.assertIn('mBoolMap["EmbercadeGroupVersions"] = true;', patch)
        self.assertIn('mBoolMap["EmbercadeGroupDiscs"] = true;', patch)
        self.assertIn("-\tif (collection ||", changes)
        self.assertIn("view->repopulate();", patch)
        self.assertIn("settings->setString(key, previous);", patch)
        self.assertIn("tile->updateBindings(&labeled);", patch)
        self.assertIn("ViewController::get()->launch(version.discs.front());", patch)
        self.assertIn("if (invertNorthButton || states)", patch)
        additions = "\n".join(line for line in (patch + changes).splitlines() if line.startswith("+"))
        for side_effect in ("setMetadata(", "setEmulator(", "setCore(", "updateGamelist(", "deleteGameFiles("):
            self.assertNotIn(side_effect, additions)
