"""Offline GitHub, AppImage and ZIP tests. No emulator or release is executed."""
from dataclasses import asdict, replace
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch
from urllib.error import HTTPError
from urllib.request import Request
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from embercade import emulator_release as releases
from tests.test_imports import XENIA_METADATA, elf


EDGE = "xenia-edge"
PS = "shadps4"
CANARY = "xenia-canary"
EDGE_FILE = "xenia_edge_20261219.8_linux.AppImage"
PS_FILE = "Shadps4-sdl.AppImage"
PS_IDENTITY = {"Name": "shadPS4", "Exec": "shadps4", "StartupWMClass": "shadps4;"}
IMAGE = elf(appimage=True, symbols=False)


def metadata(key=EDGE, payload=IMAGE):
    tag, name = {
        EDGE: ("20261219.8", EDGE_FILE),
        CANARY: ("1abdb0b", "xenia_canary_linux.AppImage"),
        PS: ("v.0.21.0", "shadps4-linux-sdl-0.21.0.zip"),
    }[key]
    url = f"https://github.com/{releases.PROJECTS[key]}/releases/download/{tag}/{name}"
    asset = dict(id=204, name=name, size=len(payload), state="uploaded", browser_download_url=url,
                 digest="sha256:" + hashlib.sha256(payload).hexdigest())
    return dict(tag_name=tag, published_at="2026-12-19T18:25:23Z", id=103, assets=[asset],
                draft=False, prerelease=False, body="Test\x00\t\nNotes")


def archive(*entries):
    stream = BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as output:
        for name, content in entries or [(PS_FILE, IMAGE)]:
            output.writestr(name, content)
    return stream.getvalue()


class Response(BytesIO):
    def __init__(self, data, status=200, **headers):
        super().__init__(data)
        self.status = status
        self.headers = headers


class ReleaseTests(unittest.TestCase):
    def test_exact_repository_names_and_conditional_get(self):
        for key, project in ((EDGE, "has207/xenia-edge"), (CANARY, "xenia-canary/xenia-canary"),
                             (PS, "shadps4-emu/shadPS4")):
            data = metadata(key)
            response = Response(json.dumps(data).encode(), ETag='W/"new"')
            with self.subTest(key=key), patch.object(releases, "_open", return_value=response) as request:
                release, etag = releases.latest(key, '"prior"')
                request.assert_called_once_with(f"https://api.github.com/repos/{project}/releases/latest",
                                                {"Accept": "application/vnd.github+json", "If-None-Match": '"prior"'})
                self.assertEqual(etag, 'W/"new"')
                self.assertEqual(release.url, data["assets"][0]["browser_download_url"])
                self.assertEqual(release.notes, "Test Notes")
                self.assertEqual(release.published, 1797704723)
                self.assertEqual(releases.from_dict(asdict(release)), release)

    def test_legacy_edge_release_and_pinned_lookup(self):
        row = metadata()
        row["tag_name"] = "77f2cca"
        asset = row["assets"][0]
        asset["name"] = "xenia_edge_linux.AppImage"
        asset["browser_download_url"] = "https://github.com/has207/xenia-edge/releases/download/77f2cca/" + asset["name"]
        with patch.object(releases, "_open", return_value=Response(json.dumps(row).encode())) as request:
            self.assertEqual(releases.by_tag(EDGE, "77f2cca").tag, "77f2cca")
            self.assertEqual(request.call_args.args[0],
                             "https://api.github.com/repos/has207/xenia-edge/releases/tags/77f2cca")
        with patch.object(releases, "_open", return_value=Response(json.dumps(row).encode())):
            with self.assertRaises(ValueError):
                releases.by_tag(EDGE, "839284a")

    def test_unknown_sources_and_path_traversal_rejected_before_request(self):
        with patch.object(releases, "_open") as request:
            for key, tag in ((EDGE, "../latest"), ("other", "abcdeff"), (PS, "v.1.0.0?param"),
                             (CANARY, "20261219.8"), (PS, "v.0.23.0-rc.1")):
                with self.subTest(tag=tag), self.assertRaises(ValueError):
                    releases.by_tag(key, tag)
            request.assert_not_called()

    def test_invalid_cached_release(self):
        row = asdict(releases._parse(EDGE, metadata()))
        for value in (None, [], {}, {"unknown": "ignored"}):
            with self.assertRaises(ValueError):
                releases.from_dict(value)
        for key, bad in (("tag", "../x"), ("key", ["invalid"]), ("name", None), ("release_id", True),
                         ("size", -1), ("asset_id", "55"), ("digest", "a" * 63), ("digest", "../file"),
                         ("notes", "a\tb"), ("notes", 7), ("published", 0), ("url", "https://elsewhere")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                releases.from_dict({**row, key: bad})

    def test_long_release_notes_are_bounded_without_splitting_utf8(self):
        release = releases._parse(EDGE, dict(metadata(), body="更新" * 2500))
        self.assertLessEqual(len(release.notes.encode()), 2500)
        self.assertTrue(("更新" * 2500).startswith(release.notes))
        self.assertEqual(releases.from_dict(asdict(release)).notes, release.notes)
        self.assertEqual(releases._parse(EDGE, dict(metadata(), body=None)).notes, "")

    def test_only_one_complete_linux_asset_with_exact_digest(self):
        row = metadata()
        a, = row["assets"]
        wrong_assets = [
            dict(a, **change) for change in (
                {"state": "starter"}, {"name": "xenia_edge_20261219.7_linux.AppImage"},
                {"size": 0}, {"size": releases.MAX_SIZE + 1}, {"digest": "SHA256:" + "1" * 64},
                {"digest": None}, {"digest": "sha256:0123"}, {"digest": "sha1:" + "a" * 40},
                {"browser_download_url": "https://github.com/elsewhere/" + a["name"]},
            )
        ]
        for change in [{"prerelease": True}, {"draft": True}, {"assets": []}, {"assets": [a, a]},
                       {"published_at": "yesterday"}, {"assets": [a, dict(a, name="xenia_edge_linux.AppImage")]},
                       *({"assets": [bad]} for bad in wrong_assets)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                releases._parse(EDGE, dict(row, **change))

    def test_oversized_json_and_untrusted_etags(self):
        with patch.object(releases, "_open", return_value=Response(b" " * (1024**2 + 1))) as opened:
            with self.assertRaises(ValueError):
                releases.latest(EDGE, '"tag"\r\nInjected: true')
            self.assertNotIn("If-None-Match", opened.call_args.args[1])

    def test_github_rate_limit_etag_and_unavailable_release(self):
        def error(code, **headers):
            return HTTPError("https://api.github.com/", code, "test", headers, BytesIO())
        with patch("urllib.request.build_opener") as client, patch.object(releases.time, "time", return_value=30):
            client.return_value.open.side_effect = [
                error(304), error(304), error(429, **{"Retry-After": "120"}),
                error(403, **{"X-RateLimit-Reset": "300", "X-RateLimit-Remaining": "0"}), error(404)]
            self.assertEqual(releases.latest(EDGE, '"hash"'), (None, '"hash"'))
            with self.assertRaises(releases.NetworkError):
                releases.latest(EDGE)
            for when in (150, 300):
                with self.assertRaises(releases.RateLimited) as result:
                    releases.latest(PS)
                self.assertEqual(result.exception.retry_after, when)
            with self.assertRaises(releases.NetworkError):
                releases.latest(PS)

    def test_redirects_only_for_github_asset_storage_over_https(self):
        request = Request("https://github.com/file")
        redirect = releases._Redirects().redirect_request
        valid = "https://release-assets.githubusercontent.com/download"
        self.assertEqual(redirect(request, None, 302, "Found", {}, valid).full_url, valid)
        for url in ("http://github.com/file", "file:///tmp/file", "https://github.com@outside.invalid/",
                    "https://release-assets.githubusercontent.com.outside.invalid/path"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                redirect(request, None, 302, "Found", {}, url)
        with self.assertRaises(ValueError):
            redirect(Request("https://api.github.com/listing"), None, 302, "Found", {}, valid)


class DownloadTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.folder = self.root / "staging"
        self.folder.mkdir()
        self.payload = IMAGE + b"a" * 320000
        self.edge = releases._parse(EDGE, metadata(EDGE, self.payload))
        self.part = self.folder / (self.edge.digest + ".part")
        self.progress = []
        self.by_tag = self.enterContext(patch.object(releases, "by_tag", return_value=self.edge))
        self.identity = self.enterContext(patch.object(releases.imports, "_provider_metadata",
                                                       return_value=XENIA_METADATA))
        self.opener = self.enterContext(patch.object(releases, "_open"))

    def fetch(self, interrupted=lambda: False):
        return releases.download(self.edge, self.folder, self.progress.append, interrupted)

    def test_hash_pinned_resume_after_pause(self):
        self.opener.return_value = Response(self.payload)
        with self.assertRaises(releases.Interrupted):
            self.fetch(lambda: bool(self.progress))
        offset = self.part.stat().st_size
        self.assertEqual(list(self.folder.iterdir()), [self.part])
        self.assertGreater(offset, 0)
        self.assertLess(offset, len(self.payload))
        self.assertFalse(os.access(self.part, os.X_OK))
        self.opener.return_value = Response(self.payload[offset:], 206, **{
            "Content-Range": f"bytes {offset}-{self.edge.size - 1}/{self.edge.size}"})
        result = self.fetch()
        self.assertEqual(self.opener.call_args_list,
                         [call(self.edge.url, {}), call(self.edge.url, {"Range": f"bytes={offset}-"})])
        self.assertEqual(result.read_bytes(), self.payload)
        self.assertEqual(releases.verify_staged(self.edge, self.folder), self.edge.digest)
        self.assertEqual(self.progress[-1], 100)
        self.assertFalse(self.part.exists())
        self.assertFalse(os.access(result, os.X_OK))
        result.write_bytes(self.payload[:-1] + b"b")
        with self.assertRaises(ValueError):
            releases.verify_staged(self.edge, self.folder)

    def test_short_response_resumes_with_full_response(self):
        self.opener.return_value = Response(self.payload[:12])
        with self.assertRaises(releases.NetworkError):
            self.fetch()
        self.assertEqual(self.part.read_bytes(), self.payload[:12])
        self.opener.return_value = Response(self.payload)
        self.assertEqual(self.fetch().read_bytes(), self.payload)

    def test_full_partial_file_still_needs_digest_and_identity_check(self):
        self.part.write_bytes(b"b" * len(self.payload))
        with self.assertRaises(ValueError):
            self.fetch()
        self.assertFalse(self.part.exists())
        self.part.write_bytes(self.payload)
        self.part.chmod(0o755)
        self.assertEqual(self.fetch().stat().st_mode & 0o777, 0o600)
        self.identity.assert_called_once()
        self.opener.assert_not_called()

    def test_invalid_range_digest_and_trailing_bytes_remove_unusable_download(self):
        for response in (Response(b"invalid range", 206), Response(self.payload + b"suffix"),
                         Response(self.payload[:-1] + b"b")):
            with self.subTest(response=response):
                self.part.write_bytes(self.payload[:12])
                self.opener.return_value = response
                with self.assertRaises(ValueError):
                    self.fetch()
                self.assertEqual(list(self.folder.iterdir()), [])
                self.identity.assert_not_called()

    def test_check_pinned_asset_before_download(self):
        for change in ({"asset_id": 34}, {"release_id": 77}, {"digest": "b" * 64}, {"size": 12}):
            self.by_tag.return_value = replace(self.edge, **change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.fetch()
        self.by_tag.return_value = replace(self.edge, notes="Edited release description")
        releases.verify_current(self.edge)
        self.opener.assert_not_called()
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_canary_requires_its_own_identity_and_digest(self):
        release = releases._parse(CANARY, metadata(CANARY, self.payload))
        self.by_tag.return_value = release
        self.opener.return_value = Response(self.payload)
        with self.assertRaisesRegex(ValueError, "Unrecognized"):
            releases.download(release, self.folder, self.progress.append, lambda: False)
        self.assertFalse(list(self.folder.iterdir()))
        self.identity.return_value = {"Name": "Xenia Canary", "Exec": "xenia_canary %f",
                                      "StartupWMClass": "xenia_canary"}
        self.opener.return_value = Response(self.payload)
        path = releases.download(release, self.folder, self.progress.append, lambda: False)
        self.assertEqual(path.read_bytes(), self.payload)
        self.assertEqual(releases.verify_staged(release, self.folder), release.digest)
        self.by_tag.assert_called_with(CANARY, release.tag)

    def test_cancelled_job_skips_network(self):
        with self.assertRaises(releases.Interrupted):
            self.fetch(lambda: True)
        self.by_tag.assert_not_called()
        self.opener.assert_not_called()

    def test_wrong_provider_and_low_disk_space(self):
        with patch.object(releases.shutil, "disk_usage", return_value=SimpleNamespace(free=0)):
            with self.assertRaises(OSError):
                self.fetch()
            self.opener.assert_not_called()
        self.opener.return_value = Response(self.payload)
        self.identity.return_value = PS_IDENTITY
        with self.assertRaises(ValueError):
            self.fetch()
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_reject_unsafe_staging_paths(self):
        foreign = self.root / "foreign"
        foreign.write_bytes(b"untouched")
        self.part.symlink_to(foreign)
        with self.assertRaises(ValueError):
            self.fetch()
        self.part.unlink()
        os.link(foreign, self.part)
        with self.assertRaises(ValueError):
            self.fetch()
        self.assertEqual(foreign.read_bytes(), b"untouched")
        linked = self.root / "linked"
        linked.symlink_to(self.folder)
        self.folder = linked
        with self.assertRaises(ValueError):
            self.fetch()
        self.opener.assert_not_called()

    def test_shadps4_container_and_inner_image_checked_again_before_activation(self):
        package = archive()
        release = releases._parse(PS, metadata(PS, package))
        self.by_tag.return_value = release
        self.opener.return_value = Response(package)
        self.identity.return_value = PS_IDENTITY
        staged = releases.download(release, self.folder, self.progress.append, lambda: False)
        self.assertEqual(staged.read_bytes(), IMAGE)
        self.assertEqual(staged.with_suffix(".zip").read_bytes(), package)
        self.assertEqual(releases.verify_staged(release, self.folder), hashlib.sha256(IMAGE).hexdigest())
        staged.write_bytes(b"x" * len(IMAGE))
        with self.assertRaises(ValueError):
            releases.verify_staged(release, self.folder)
        staged.write_bytes(IMAGE)
        staged.with_suffix(".zip").write_bytes(b"x" * len(package))
        with self.assertRaises(ValueError):
            releases.verify_staged(release, self.folder)

    def test_shadps4_bad_digest_blocks_archive_parser(self):
        package = archive()
        release = releases._parse(PS, metadata(PS, package))
        self.by_tag.return_value = release
        self.opener.return_value = Response(package[:-1] + b"!")
        with patch.object(releases, "_extract") as extract, self.assertRaises(ValueError):
            releases.download(release, self.folder, self.progress.append, lambda: False)
        extract.assert_not_called()
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_shadps4_interrupted_extraction_resumes_only_from_verified_payload(self):
        package = archive()
        release = releases._parse(PS, metadata(PS, package))
        self.by_tag.return_value = release
        self.opener.return_value = Response(package)
        self.identity.return_value = PS_IDENTITY
        def pause():
            return bool(list(self.folder.glob("*.AppImage")))
        with self.assertRaises(releases.Interrupted):
            releases.download(release, self.folder, self.progress.append, pause)
        self.assertEqual(list(self.folder.iterdir()), [self.folder / f"{release.digest}.part"])
        staged = releases.download(release, self.folder, self.progress.append, lambda: False)
        self.assertEqual(staged.read_bytes(), IMAGE)
        self.opener.assert_called_once()

    def test_manual_archive_preserves_source_and_never_uses_member_as_path(self):
        source = self.root / "local.zip"
        blob = archive()
        source.write_bytes(blob)
        self.identity.return_value = PS_IDENTITY
        candidate = releases.extract_local(source, self.folder)
        self.assertNotEqual(candidate.name, PS_FILE)
        self.assertEqual(candidate.read_bytes(), IMAGE)
        self.assertFalse(os.access(candidate, os.X_OK))
        self.assertEqual(source.read_bytes(), blob)
        self.opener.assert_not_called()

    def test_archive_rejects_bad_names_extra_members_links_truncation_and_invalid_format(self):
        symlink = ZipInfo(PS_FILE)
        symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
        source = self.root / "release.zip"
        for blob in (archive(("../" + PS_FILE, IMAGE)), archive(("launcher.AppImage", IMAGE)),
                     archive((symlink, IMAGE)), archive((PS_FILE, IMAGE), ("extra", IMAGE)),
                     archive((PS_FILE, b"wrong format")), archive()[:-1], b"not a zip"):
            source.write_bytes(blob)
            with self.subTest(size=len(blob)), self.assertRaises(ValueError):
                releases.extract_local(source, self.folder)
            self.assertEqual(list(self.folder.iterdir()), [])
            self.assertEqual(source.read_bytes(), blob)

    def test_archive_rejects_oversized_member_before_extraction(self):
        source = self.root / "release.zip"
        source.write_bytes(archive((PS_FILE, b"0" * 65536)))
        with patch.object(releases, "MAX_SIZE", 16384), self.assertRaises(ValueError):
            releases.extract_local(source, self.folder)
        self.assertEqual(list(self.folder.iterdir()), [])
        self.identity.assert_not_called()
