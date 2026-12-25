"""DolphinBar staging and installed notices without downloads or compilation."""

from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from embercade import staging


PROJECT = Path(__file__).resolve().parents[1]


class LibraryStagingTests(unittest.TestCase):
    def test_frontend_and_dolphinbar_notices_share_the_license_directory(self):
        def stage_header(project, application):
            notices = application / "licenses/hidapi"
            notices.mkdir(parents=True)
            shutil.copy2(project / "integration/dolphinbar/startup.h", notices)

        with TemporaryDirectory() as temp:
            frontend = Path(temp) / "frontend"
            application = Path(temp) / "application"
            (frontend / "lib").mkdir(parents=True)
            (frontend / "licenses").mkdir()
            (frontend / "licenses/NOTICE.txt").touch()
            with patch.object(staging, "_stage_dolphinbar", side_effect=stage_header):
                staging._stage_libraries(PROJECT, frontend, application)
            self.assertTrue((application / "licenses/NOTICE.txt").is_file())
            self.assertTrue((application / "licenses/hidapi/startup.h").is_file())

    def test_installed_scope_tracks_the_relocated_header_but_not_build_patches(self):
        with TemporaryDirectory() as temp:
            application = Path(temp)
            header = application / "licenses/hidapi/startup.h"
            header.parent.mkdir(parents=True)
            for present in (False, True):
                with self.subTest(present=present):
                    if present:
                        header.touch()
                    expected = ["integration/dolphinbar/startup.h"] if present else []
                    scope, rows = staging._payload_license_scope(PROJECT, application)
                    self.assertEqual(scope["integration_contributions"]["paths"], expected)
                    self.assertEqual([row["path_or_group"] for row in rows], expected)
