"""One exact cartridge title in disposable Embercade profiles."""
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from embercade import backups, game_saves
from embercade.cli import main
from embercade.game_saves import Game, has_game_saves
from embercade.paths import EmbercadePaths
from embercade.production import _setup_target, request_setup


class GameSaveTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.games = self.home / "roms"
        self.env = {"HOME": str(self.home), "EMBERCADE_ROMS_ROOT": str(self.games)}
        self.paths = EmbercadePaths.from_environment(self.env)
        self.game = Game("snes", "/userdata/roms/snes/Europa/Ärger (EU).sfc")
        self.rom = self.put(self.games / "snes/Europa/Ärger (EU).sfc", b"rom")
        self.save = self.paths.saves / "snes/Ärger (EU).srm"
        self.rtc = self.save.with_suffix(".rtc")

    @staticmethod
    def put(path, data=b"first"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_controller_entry_matches_supported_systems(self):
        patch_file = (Path(__file__).parents[1] /
                      "patches/emulationstation/0034-embercade-game-saves.patch").read_text()
        self.assertIn('" ' + " ".join(game_saves.SYSTEMS) + ' "', patch_file)
        self.assertEqual(patch_file.count('menu.addEntry(tr("SAVED GAMES")'), 1)
        self.assertIn('msgstr "SPIELSTÄNDE"', patch_file)
        self.assertIn('msgstr "SCHNELLSPEICHERSTÄNDE"', patch_file)
        self.assertIn('msgstr "SAVE STATES"', patch_file)
        self.assertIn('msgstr "SAVED GAMES"', patch_file)
        self.assertIn("getSourceFileData()", patch_file)
        self.assertIn("isUIModeFull()", patch_file)

    def test_read_only_probe_and_no_backup_directories(self):
        with patch("embercade.game_saves._unique", side_effect=AssertionError):
            self.assertFalse(has_game_saves(self.paths, "snes", self.rom))
        self.assertFalse(self.paths.saves.exists())
        self.put(self.save)
        for rom in (self.rom, self.game.rom):
            self.assertTrue(has_game_saves(self.paths, "snes", rom))
        info = game_saves.overview(self.paths, self.game)
        self.assertEqual((info.size, info.modified, info.copies), (5, self.save.stat().st_mtime, ()))
        self.assertFalse(self.paths.state.exists())
        self.assertFalse((self.paths.data / "backups").exists())

    def test_save_uses_exact_stem_and_does_not_back_up_states_or_cards(self):
        self.put(self.save)
        self.put(self.rtc)
        for other in ("snes/Ärger (EU) 2.srm", "snes/Ärger.srm", "snes/Ärger (EU).state",
                      "snes/Ärger (EU).mcd", "snes/Ärger (EU).cfg", "gb/Ärger (EU).sav"):
            self.put(self.paths.saves / other)
        item = game_saves.create(self.paths, self.game)
        self.assertEqual(item.reason, "game")
        with zipfile.ZipFile(item.file) as archive:
            self.assertEqual(set(archive.namelist()), {"saves/snes/Ärger (EU).srm", "saves/snes/Ärger (EU).rtc"})
        self.assertEqual(self.rom.read_bytes(), b"rom")

    def test_restore_one_title_and_undo_safety_copy(self):
        self.put(self.save)
        self.put(self.rtc)
        other = self.put(self.save.with_name("Other.srm"))
        item = backups.create(self.paths, "all")
        self.save.write_bytes(b"second")
        self.rtc.unlink()
        other.write_bytes(b"unrelated")
        copy, = game_saves.overview(self.paths, self.game).copies
        self.assertEqual(item, copy.item)
        safety = game_saves.restore(self.paths, self.game, copy)
        self.assertEqual(safety.reason, "selection")
        self.assertEqual((self.save.read_bytes(), self.rtc.read_bytes()), (b"first", b"first"))
        self.assertEqual(other.read_bytes(), b"unrelated")
        undo = game_saves.overview(self.paths, self.game).copies[0]
        self.assertEqual(undo.item, safety)
        self.assertEqual(undo.names, {"snes/Ärger (EU).srm"})
        game_saves.restore(self.paths, self.game, undo)
        self.assertEqual(self.save.read_bytes(), b"second")

    def test_incremental_snapshot_and_deleted_save(self):
        self.put(self.save)
        self.put(self.save.with_name("Other.srm"))
        backups.save_preferences(self.paths, backups.Preferences(schedule="core"))
        backups.before_core_update(self.paths)
        self.save.unlink()
        overview = game_saves.overview(self.paths, self.game)
        self.assertIsNone(overview.modified)
        copy, = overview.copies
        self.assertEqual(copy.item.reason, "core")
        self.assertIsNone(game_saves.restore(self.paths, self.game, copy))
        self.assertEqual(self.save.read_bytes(), b"first")

    def test_cannot_restore_another_save_or_use_unsafe_paths(self):
        self.put(self.save)
        other = self.put(self.save.with_name("Other.srm"))
        item = backups.create(self.paths, "all")
        other.write_bytes(b"unchanged")
        for name in ("snes/Other.srm", "../snes/Ärger (EU).srm", "snes/Ärger (EU).state"):
            with self.assertRaises(backups.BackupError):
                game_saves.restore(self.paths, self.game, game_saves.Copy(item, frozenset([name])))
        self.assertEqual(other.read_bytes(), b"unchanged")
        for rom in ("/tmp/snes/Game.sfc", "/userdata/roms/gb/Game.sfc", "/userdata/roms/snes/.hidden/Game.sfc",
                    "/userdata/roms/snes/../snes/Game.sfc", "/userdata/roms/snes/Game.sh",
                    "/userdata/roms/snes/Game\n.sfc", "/userdata/roms/snes/Game\\.sfc"):
            with self.assertRaises(ValueError):
                Game("snes", rom)
        for system in ("psx", "ps2", "gamecube", "dreamcast", "xbox360", "saturn", "wii", "3do"):
            self.assertIsNone(has_game_saves(self.paths, system, "/userdata/roms/" + system + "/Game.zip"))

    def test_duplicate_and_missing_rom_refuse_create_and_restore(self):
        self.put(self.save)
        game_saves.create(self.paths, self.game)
        copy, = game_saves.overview(self.paths, self.game).copies
        self.save.write_bytes(b"current")
        other = self.put(self.games / "snes/sub/ÄRGER (eu).zip")
        for missing in (False, True):
            if missing:
                other.unlink()
                self.rom.unlink()
            self.assertIsNone(has_game_saves(self.paths, "snes", self.rom))
            with self.assertRaises(backups.BackupError):
                game_saves.create(self.paths, self.game)
            with self.assertRaises(backups.BackupError):
                game_saves.restore(self.paths, self.game, copy)
            self.assertEqual(self.save.read_bytes(), b"current")

    def test_symlink_hardlink_and_corrupted_archive(self):
        self.put(self.save)
        item = game_saves.create(self.paths, self.game)
        copy, = game_saves.overview(self.paths, self.game).copies
        outside = self.put(self.home / "outside", b"unrelated")
        for method in (self.save.symlink_to, self.save.hardlink_to):
            self.save.unlink()
            method(outside)
            self.assertIsNone(has_game_saves(self.paths, "snes", self.rom))
            with self.assertRaises(backups.FAILURES):
                game_saves.restore(self.paths, self.game, copy)
            with self.assertRaises(backups.FAILURES):
                game_saves.create(self.paths, self.game)
            self.assertEqual(outside.read_bytes(), b"unrelated")
        self.save.unlink()
        self.put(self.save, b"unchanged")
        item.file.write_bytes(b"damaged")
        self.assertTrue(game_saves.overview(self.paths, self.game).incomplete)
        with self.assertRaises(backups.BackupError):
            game_saves.restore(self.paths, self.game, copy)
        self.assertEqual(self.save.read_bytes(), b"unchanged")

    def test_skip_artwork_but_refuse_unchecked_linked_game_folders(self):
        self.put(self.save)
        art = self.put(self.games / "snes/Images" / self.rom.name)
        self.assertTrue(has_game_saves(self.paths, "snes", self.rom))
        self.assertIsNone(has_game_saves(self.paths, "snes", art))
        outside = self.put(self.home / "other" / self.rom.name)
        (self.games / "snes/More").symlink_to(outside.parent, target_is_directory=True)
        self.assertIsNone(has_game_saves(self.paths, "snes", self.rom))
        with self.assertRaises(backups.BackupError):
            game_saves.create(self.paths, self.game)
        self.assertEqual(outside.read_bytes(), b"first")

    def test_retention_separate_per_game_and_manual_backup(self):
        self.put(self.save)
        second = Game("snes", "/userdata/roms/snes/Other.sfc")
        self.put(self.games / "snes/Other.sfc")
        self.put(self.save.with_name("Other.srm"))
        backups.save_preferences(self.paths, backups.Preferences(keep=3))
        original = backups.create(self.paths, "saves")
        other = game_saves.create(self.paths, second)
        for i in range(5):
            self.save.write_bytes(str(i).encode())
            game_saves.create(self.paths, self.game)
        self.assertEqual(len(backups.snapshots(self.paths)), 5)
        self.assertTrue(original.file.exists() and other.file.exists())
        self.assertEqual(len(game_saves.overview(self.paths, self.game).copies), 4)

    def test_safety_copy_failure_blocks_overwrite_even_if_automatic_off(self):
        self.put(self.save)
        backups.save_preferences(self.paths, backups.Preferences(automatic=False))
        game_saves.create(self.paths, self.game)
        copy, = game_saves.overview(self.paths, self.game).copies
        self.put(self.save, b"new")
        with patch("embercade.backups._publish", side_effect=OSError), self.assertRaises(OSError):
            game_saves.restore(self.paths, self.game, copy)
        self.assertEqual(self.save.read_bytes(), b"new")

    def test_cli_marker_validated_both_ends_and_host_ui_receives_selected_game(self):
        self.paths.runtime.mkdir(parents=True)
        marker = self.paths.runtime / ("setup-" + "0" * 32)
        env = dict(self.env, EMBERCADE_SETUP_REQUEST=marker.name, DISPLAY=":0")
        args = ["--section", "backups", "--game-system", "snes", "--game-rom", self.game.rom]
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(main(["system-check", "setup", *args]), 0)
            self.assertEqual(_setup_target(marker), self.game)
            self.assertNotEqual(request_setup(self.paths, "backups", game=self.game), 0)
            marker.unlink()
            self.assertEqual(request_setup(self.paths, "cores", game=self.game), 2)
            self.assertEqual(main(["system-check", "setup", *args[:-2]]), 2)
            self.assertFalse(marker.exists())
            for payload in (b"backups\0snes\0/tmp/Game.sfc", b"backups\0snes\0/userdata/roms/snes/../Game.sfc",
                            b"backups\0psx\0/userdata/roms/psx/Game.zip", b"backups\0snes\0bad\0extra"):
                marker.write_bytes(payload)
                self.assertIsNone(_setup_target(marker))
            with patch("embercade.cli.subprocess.run") as run:
                run.return_value.returncode = 0
                self.assertEqual(main(["settings", *args]), 0)
                self.assertEqual(run.call_args.args[0][-6:], args)

    def test_return_from_save_page_reopens_same_library(self):
        bios = self.home / "bios"
        bios.mkdir()
        cfg = self.home / "settings.toml"
        original = f'[paths]\nroms="{self.games}"\nbios="{bios}"\n'
        cfg.write_text(original)
        visits = []

        def frontend(_layout, paths, _config, *, config_path, frontend_arguments, open_setup):
            visits.append((paths.rom_root, config_path, frontend_arguments))
            return open_setup(self.game) if len(visits) == 1 else 0

        with patch.dict(os.environ, dict(self.env, DISPLAY=":0"), clear=True), \
                patch("embercade.cli.run_production", side_effect=frontend), \
                patch("embercade.cli.ProductionLayout.from_environment"), \
                patch("embercade.cli.subprocess.run") as editor:
            editor.return_value.returncode = 3  # Back
            self.assertEqual(main(["--config", str(cfg), "start", "--windowed"]), 0)
            editor.assert_called_once()
            self.assertEqual(editor.call_args.args[0][-8:], [
                "--config", str(cfg), "--section", "backups", "--game-system", "snes", "--game-rom", self.game.rom])
        self.assertEqual(visits, [(self.games, cfg, ("--windowed",))] * 2)
        self.assertEqual(cfg.read_text(), original)
