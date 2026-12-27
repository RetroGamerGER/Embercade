"""First-install offers from a private library and a simulated Libretro index."""

from dataclasses import replace
import fcntl
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from embercade import core_install as setup, core_release, core_updates
from embercade.batocera_config import CheckChoice
from embercade.cores import CORE_SUFFIX, LibretroCoreResolver
from embercade.emulator_settings import profile_session
from embercade.paths import EmbercadePaths
from tests.test_core_updates import DATE, KEY, NEW, OLD, archive, crc


def system(name, default, alternatives=()):
    choices = "".join(f"<core>{name}</core>" for name in alternatives)
    return (f"<system><name>{name}</name><fullname>{name.upper()}</fullname>"
            f"<path>/userdata/roms/{name}</path><extension>.zip</extension>"
            f'<emulators><emulator name="libretro"><cores><core default="true">{default}</core>'
            f"{choices}</cores></emulator></emulators></system>")


class CoreInstallation(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        project = self.home / "project"
        self.enterContext(patch.dict(os.environ, {
            "HOME": str(self.home), "EMBERCADE_PROJECT_ROOT": str(project),
            "EMBERCADE_RETROARCH_SYSTEM_CONFIG": str(self.home / "unused.cfg"),
            "EMBERCADE_ROMS_ROOT": str(self.home / "collection"),
            "EMBERCADE_BIOS_ROOT": str(self.home / "bios"),
        }, clear=True))
        self.paths = EmbercadePaths.from_environment()
        self.cores = self.paths.data / "cores"
        self.path = self.paths.config / "embercade.toml"
        self.paths.config.mkdir(parents=True)
        self.paths.bios_root.mkdir()
        catalog = project / "resources/emulationstation/es_systems.cfg"
        catalog.parent.mkdir(parents=True)
        catalog.write_text(
            "<systemList>" + system("mame", "mame078plus", ["fbneo"])
            + system("neogeo", "fbneo") + system("psx", "pcsx_rearmed", ["mednafen_psx"])
            + system("unsupported", "wrong") + "</systemList>"
        )
        defaults = project / "resources/defaults/batocera.conf"
        defaults.parent.mkdir()
        defaults.write_text("psx.core=mednafen_psx\n")
        # No discovery of the machine's system-wide packages.
        original = LibretroCoreResolver.from_host
        self.enterContext(patch.object(LibretroCoreResolver, "from_host", side_effect=lambda config, env:
                                       original(config, env, fallback_core_directories=(self.home / ".config/retroarch/cores",))))
        self.transfer = self.enterContext(patch.object(core_release, "_transfer", side_effect=self.mock_transfer))
        self.inspect = self.enterContext(patch.object(core_release, "inspect"))
        self.available = {KEY: NEW, "fbneo": NEW, "mednafen_psx_hw": NEW, "mednafen_psx": OLD}
        self.active = self.cores / (KEY + CORE_SUFFIX)

    def games(self, *systems):
        for sid in systems:
            directory = self.paths.rom_root / sid
            directory.mkdir(parents=True)
            (directory / "A.ZIP").write_bytes(b"fixture")

    def mock_transfer(self, name, stream, limit, cancel, progress=None):
        if name == ".index-extended":
            for key, data in self.available.items():
                stream.write(f"{DATE} {crc(data)} {key}{CORE_SUFFIX}.zip\n".encode())
        else:
            key = name.removesuffix(CORE_SUFFIX + ".zip")
            stream.write(archive(key + CORE_SUFFIX, self.available[key]))

    def test_collection_only_and_optional_empty_systems(self):
        self.games("unsupported")
        self.assertEqual(setup.preview(self.path), ())
        self.transfer.assert_not_called()
        offers = setup.preview(self.path, include_empty=True)
        self.assertEqual([o.id for o in offers], ["fbneo", KEY, "mednafen_psx_hw"])
        self.assertFalse(self.cores.exists())
        self.games("psx")
        offer, = setup.preview(self.path)
        self.assertEqual(offer.logical, ("mednafen_psx",))
        self.assertEqual(offer.systems, ("PSX",))
        self.assertEqual(offer.id, "mednafen_psx_hw")

    def test_system_and_game_specific_alternatives_coalesce(self):
        self.games("mame", "neogeo")
        self.paths.batocera_conf.write_text('mame["A.ZIP"].core=fbneo\n')
        with patch("embercade.system_check.check_choices", return_value=[
            CheckChoice("libretro", "mame078plus"), CheckChoice("libretro", "fbneo"),
            CheckChoice("libretro", "fbneo")
        ]):
            fbneo, mame = setup.preview(self.path)
            self.assertEqual((fbneo.id, fbneo.systems), ("fbneo", ("MAME", "NEOGEO")))
            self.assertEqual(mame.id, KEY)
        with patch("embercade.system_check.check_choices", return_value=[
            CheckChoice("libretro", "../../outside"), CheckChoice("libretro", "wrong"),
            CheckChoice("libretro", "mednafen_psx")
        ]):
            self.assertEqual(setup.preview(self.path), ())

    def test_unavailable_keeps_local_route(self):
        self.games("mame")
        del self.available[KEY]
        missing, = setup.preview(self.path)
        self.assertIsNone(missing.build)
        self.assertEqual(setup.install(self.path, (missing,)).stopped, "invalid")
        self.assertFalse(self.cores.exists())

    def test_external_configured_damaged_or_linked_files_are_never_shadowed(self):
        self.games("mame", "psx", "neogeo")
        self.path.write_text('[libretro.core_overrides]\nmame078plus="/missing/user-core.so"')
        self.cores.mkdir(parents=True)
        link = self.cores / ("fbneo" + CORE_SUFFIX)
        link.symlink_to(self.home / "missing")
        external = self.home / ".config/retroarch/cores"
        external.mkdir(parents=True)
        other = external / ("mednafen_psx_hw" + CORE_SUFFIX)
        other.write_bytes(b"damaged")
        self.assertEqual(setup.preview(self.path), ())
        self.transfer.assert_not_called()
        self.assertTrue(link.is_symlink())
        self.assertEqual(other.read_bytes(), b"damaged")

    def test_verified_copy_is_immediately_visible_to_updates_and_rollback(self):
        self.games("mame", "neogeo")
        offers = setup.preview(self.path)
        result = setup.install(self.path, offers)
        self.assertEqual(result, setup.Result(("fbneo", KEY), ()))
        self.assertEqual(self.transfer.call_count, 4)
        self.assertEqual(self.inspect.call_count, 2)
        self.assertEqual(self.active.read_bytes(), NEW)
        self.assertEqual(self.active.stat().st_nlink, 1)
        self.assertEqual(setup.preview(self.path), ())
        self.assertEqual(self.transfer.call_count, 4)
        stamp, timestamp = core_updates.installed_info(self.paths, KEY)
        self.assertEqual(stamp, DATE)
        self.assertGreater(timestamp, 0)
        self.available[KEY] = OLD
        row = next(r for r in core_updates.scan(self.paths, online=True) if r.id == KEY)
        self.assertFalse(row.backup)
        core_updates.update(self.paths, row)
        self.assertEqual(self.active.read_bytes(), OLD)
        row = next(r for r in core_updates.scan(self.paths) if r.id == KEY)
        self.assertTrue(row.backup)
        core_updates.restore(self.paths, row)
        self.assertEqual(self.active.read_bytes(), NEW)
        self.assertEqual(core_updates.installed_info(self.paths, KEY)[0], DATE)

    def test_new_index_skips_stale_core_and_continues(self):
        self.games("mame", "neogeo")
        offers = setup.preview(self.path)
        self.available["fbneo"] = OLD
        result = setup.install(self.path, offers)
        self.assertEqual(result, setup.Result((KEY,), (("fbneo", "changed"),)))
        self.assertFalse((self.cores / ("fbneo" + CORE_SUFFIX)).exists())

    def test_forged_ids_and_duplicates_rejected_before_fetching_archive(self):
        self.games("mame")
        offer, = setup.preview(self.path)
        for group in ((replace(offer, logical=("unsupported",)),), (replace(offer, id="../test"),),
                      (offer, offer)):
            self.assertEqual(setup.install(self.path, group).stopped, "invalid")
        self.assertEqual(self.transfer.call_count, 1)
        self.assertFalse(self.cores.exists())

    def test_race_at_activation_keeps_newly_existing_file(self):
        self.games("mame")
        selected = setup.preview(self.path)
        original = os.link

        def create_race(*args, **kwargs):
            self.active.write_bytes(OLD)
            return original(*args, **kwargs)

        with patch("embercade.core_install.os.link", side_effect=create_race):
            result = setup.install(self.path, selected)
        self.assertEqual(result.failures, ((KEY, "changed"),))
        self.assertEqual(self.active.read_bytes(), OLD)
        self.assertEqual(core_updates.installed_info(self.paths, KEY), ("", 0))

    def test_changed_profile_stops_activation(self):
        self.games("mame")
        selected = setup.preview(self.path)

        def changed(i, total, row, progress):
            if progress == 95:
                self.path.write_text('[libretro.core_overrides]\nmame078plus="/elsewhere/core"')

        result = setup.install(self.path, selected, progress=changed)
        self.assertEqual(result.failures, ((KEY, "changed"),))
        self.assertFalse(self.active.exists())

    def test_cancellation_keeps_completed_cores(self):
        self.games("mame", "neogeo")
        selected = setup.preview(self.path)
        stop = []

        def interrupt(i, total, item, percent):
            if i == 2 and percent == 95:
                stop.append(True)

        result = setup.install(self.path, selected, progress=interrupt, cancel=lambda: bool(stop))
        self.assertEqual(result, setup.Result(("fbneo",), (), "cancelled"))
        self.assertFalse(self.active.exists())
        self.assertEqual((self.cores / ("fbneo" + CORE_SUFFIX)).read_bytes(), NEW)

    def test_low_space_while_unpacking_stops_remaining_downloads(self):
        self.games("mame", "neogeo")
        selected = setup.preview(self.path)
        self.transfer.reset_mock()
        with patch.object(core_release, "available", return_value=0):
            self.assertEqual(setup.install(self.path, selected), setup.Result((), (), "space"))
        self.assertEqual(self.transfer.call_count, 2)
        self.assertFalse(any(self.cores.glob("*" + CORE_SUFFIX)))

    def test_invalid_binary_and_profile_lock(self):
        self.games("mame")
        selected = setup.preview(self.path)
        with profile_session(self.paths, "retroarch", editing=True):
            self.assertEqual(setup.install(self.path, selected).stopped, "busy")
        self.cores.mkdir(parents=True, exist_ok=True)
        with setup.files._directory(self.cores) as folder:
            fcntl.flock(folder, fcntl.LOCK_EX)
            self.assertEqual(setup.install(self.path, selected).stopped, "busy")
        self.inspect.side_effect = core_release.CoreUpdateError("incompatible")
        self.assertEqual(setup.install(self.path, selected).failures, ((KEY, "incompatible"),))
        self.assertFalse(self.active.exists())
