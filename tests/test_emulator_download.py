"""Offline tests of the first-install download path. No emulator runs."""
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from embercade import emulator_download as wizard, emulator_release as github
from tests.test_emulator_install import metadata as desktop_metadata
from tests.test_emulator_release import CANARY, EDGE, IMAGE, PS, PS_FILE, Response, archive, metadata


class SuggestionTests(unittest.TestCase):
    def test_local_recommendations_respect_games_availability_and_existing_choices(self):
        from embercade.emulator_setup import recommendations
        all_choices = {"xenia", "canary", "shadps4"}
        active = {"active_systems": ["xbox360", "ps4"]}
        self.assertEqual(recommendations({}, all_choices), set())
        self.assertEqual(recommendations(active, all_choices), {"xenia", "shadps4"})
        self.assertEqual(recommendations(active, {"canary"}), set())
        self.assertEqual(recommendations(dict(active, xbox360_default="canary"), all_choices), {"canary", "shadps4"})
        self.assertEqual(recommendations(dict(active, canary="MANAGED"), {"xenia", "shadps4"}), {"shadps4"})

    def test_mismatched_selection_cannot_start_a_download(self):
        from embercade.emulator_setup import Selection, Confirmed
        release = github._parse(EDGE, metadata())
        choice = Confirmed(Selection("canary"), release)
        with patch.object(wizard, "stage") as stage, self.assertRaises(ValueError):
            choice.prepare(Path("/unused"), lambda _: None, lambda: False)
        stage.assert_not_called()


class FirstDownloadTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.http = self.enterContext(patch.object(github, "_open"))
        self.inspect = self.enterContext(patch.object(github.imports, "_provider_metadata",
                                                      side_effect=desktop_metadata))
        self.progress = []
        self.payload = IMAGE + b"a" * 300000
        self.edge = github._parse(EDGE, metadata(EDGE, self.payload))

    def stage(self, release, interrupted=lambda: False):
        return wizard.stage(release, self.folder, self.progress.append, interrupted)

    def test_explicit_query_and_confirmed_download_for_each_provider(self):
        for key in (EDGE, CANARY, PS):
            with self.subTest(key=key):
                image = self.payload + key.encode()
                asset = archive((PS_FILE, image)) if key == PS else image
                data = json.dumps(metadata(key, asset)).encode()
                self.http.reset_mock()
                self.http.side_effect = [Response(data), Response(data), Response(asset)]
                release = wizard.query(key)
                self.assertEqual(self.http.call_count, 1)
                self.assertEqual(release.size, len(asset))
                self.progress.clear()
                path = self.stage(release)
                api = f"https://api.github.com/repos/{github.PROJECTS[key]}/releases"
                self.assertEqual([call.args[0] for call in self.http.call_args_list],
                                 [f"{api}/latest", f"{api}/tags/{release.tag}", release.url])
                self.assertEqual(self.progress, [*range(0, len(asset), github._CHUNK), len(asset)])
                self.assertEqual(path.parent.parent, self.folder)
                self.assertEqual(path.parent.stat().st_mode & 0o077, 0)
                self.assertFalse(os.access(path, os.X_OK))
                self.assertEqual(path.read_bytes(), image)
                self.assertEqual(github.verify_staged(release, path.parent), hashlib.sha256(image).hexdigest())

    def test_unknown_provider_and_pre_cancelled_jobs_make_no_requests(self):
        for key in ("ps5", "../xenia-edge", "https://github.com/example/download"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                wizard.query(key)
        with self.assertRaises(github.Interrupted):
            wizard.query(EDGE, lambda: True)
        with self.assertRaises(github.Interrupted):
            self.stage(self.edge, lambda: True)
        self.http.assert_not_called()
        self.assertFalse(list(self.folder.iterdir()))

    def test_cancellation_while_waiting_for_metadata_discards_offer(self):
        self.http.return_value = Response(json.dumps(metadata()).encode())
        with self.assertRaises(github.Interrupted):
            wizard.query(EDGE, lambda: self.http.called)
        self.assertEqual(self.http.call_count, 1)

    def test_changed_release_is_rejected_before_fetching_payload(self):
        with patch.object(github, "by_tag", return_value=replace(self.edge, asset_id=207)):
            with self.assertRaises(ValueError):
                self.stage(self.edge)
        self.http.assert_not_called()
        self.assertFalse(list(self.folder.iterdir()))

    def test_cancel_during_or_after_transfer_preserves_earlier_selection(self):
        with patch.object(github, "by_tag", return_value=self.edge):
            self.http.side_effect = [Response(self.payload) for _ in range(3)]
            earlier = self.stage(self.edge)
            for stop in (lambda: bool(self.progress), lambda: self.edge.size in self.progress):
                self.progress.clear()
                with self.assertRaises(github.Interrupted):
                    self.stage(self.edge, stop)
                self.assertEqual(list(self.folder.iterdir()), [earlier.parent])
                self.assertEqual(earlier.read_bytes(), self.payload)

    def test_offline_truncated_corrupt_and_wrong_identity_leave_no_files(self):
        for response, error in ((github.NetworkError(), github.NetworkError),
                                (Response(self.payload[:100]), github.NetworkError),
                                (Response(self.payload[:-1] + b"!"), ValueError),
                                (Response(self.payload), ValueError)):
            with self.subTest(response=response), patch.object(github, "by_tag", return_value=self.edge):
                self.http.side_effect = [response]
                self.inspect.side_effect = lambda *args: {"Name": "Unknown"}
                with self.assertRaises(error):
                    self.stage(self.edge)
                self.assertFalse(list(self.folder.iterdir()))

    def test_unsafe_zip_member_never_reaches_activation(self):
        asset = archive(("../" + PS_FILE, IMAGE))
        release = github._parse(PS, metadata(PS, asset))
        self.http.return_value = Response(asset)
        with patch.object(github, "by_tag", return_value=release), self.assertRaises(ValueError):
            self.stage(release)
        self.inspect.assert_not_called()
        self.assertFalse(list(self.folder.iterdir()))

    def test_symlinked_session_folder_is_rejected_before_transfer(self):
        link = self.folder / "link"
        link.symlink_to(self.folder)
        with self.assertRaises(ValueError):
            wizard.stage(self.edge, link, self.progress.append, lambda: False)
        self.http.assert_not_called()
        self.assertEqual(list(self.folder.iterdir()), [link])
