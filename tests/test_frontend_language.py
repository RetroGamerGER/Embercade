"""The frontend's gettext override must not change a game's or editor's preferred language."""
import os
import runpy
import unittest
from unittest.mock import patch


class FrontendLanguageTests(unittest.TestCase):
    def test_launcher_restores_host_language_for_games_and_editor(self):
        cases = (("=de_DE:de", "de_DE:de"), ("=", ""), ("", None), (None, "en_GB"))
        for marker, expected in cases:
            with self.subTest(marker=marker):
                env = {"LANGUAGE": "en_GB", "LC_ALL": "C.UTF-8"}
                if marker is not None:
                    env["EMBERCADE_FRONTEND_PARENT_LANGUAGE"] = marker
                with patch.dict(os.environ, env, clear=True), patch("embercade.cli.main", return_value=0):
                    with self.assertRaises(SystemExit):
                        runpy.run_module("embercade.__main__", run_name="__main__")
                    self.assertEqual(os.environ.get("LANGUAGE"), expected)
                    self.assertNotIn("EMBERCADE_FRONTEND_PARENT_LANGUAGE", os.environ)
                    self.assertEqual(os.environ["LC_ALL"], "C.UTF-8")
