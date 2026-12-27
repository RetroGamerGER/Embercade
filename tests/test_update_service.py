"""No user profile, real release credentials, internet access or games."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import hashlib
import json
import os
import subprocess
import sys
import time
import unittest

from embercade import update_preferences as prefs, update_release as releases, update_starter as starter
from embercade.desktop_integration import integrate
from embercade.updates import UpdateSession, due, update_service
from embercade.version import __version__
from tests import test_desktop_integration as desktop


ROOT = Path(__file__).resolve().parents[1]
NEXT = ".".join([*__version__.split(".")[:2], str(int(__version__.split(".")[2]) + 1)])


class Reply(BytesIO):
    def __init__(self, data, offset=0):
        super().__init__(data[offset:])
        self.status = 206 if offset else 200
        self.headers = {"Content-Range": f"bytes {offset}-{len(data)-1}/{len(data)}"}


class UpdatePolicyTests(unittest.TestCase):
    def test_long_temporary_path_keeps_the_update_socket_available(self):
        with TemporaryDirectory() as home:
            long_tmp = Path(home) / ("long-directory-" * 8)
            long_tmp.mkdir()
            with patch("tempfile.tempdir", str(long_tmp)), update_service({"HOME": home}) as directory:
                self.assertIsNotNone(directory)
                self.assertTrue((directory / "command").is_socket())
                self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
            self.assertFalse(directory.exists())
            self.assertFalse(list(long_tmp.iterdir()))

    def test_allowed_values_and_corrupt_preferences(self):
        with TemporaryDirectory() as home:
            env = {"HOME": home}
            self.assertEqual(prefs.load_preferences(env), prefs.preset("notify"))
            for name in ("notify", "manual", "automatic", "download"):
                prefs.save_preferences(prefs.preset(name), env)
                self.assertEqual(prefs.load_preferences(env), prefs.preset(name))
            with self.assertRaises(ValueError):
                prefs.save_preferences({"install": "never"}, env)
            prefs.preference_path(env).write_text("{")
            self.assertEqual(prefs.load_preferences(env), prefs.preset("manual"))

    def test_opt_in_core_check_once_on_ready_no_download_or_stale_notice(self):
        from embercade import core_updates as cores, updates

        row = cores.CoreRow("fbneo", (), "12345678", "2026-01-15", "00000001")
        with (TemporaryDirectory() as home, patch.dict(os.environ, {"HOME": home}, clear=True),
              patch.object(cores, "scan", return_value=[row]) as scan,
              patch.object(cores, "update_all") as batch, patch.object(cores, "update") as single):
            paths = updates.EmbercadePaths.from_environment()
            self.assertFalse(cores.check_on_startup(paths))
            prefs.save_preferences(prefs.preset("manual"))
            cores.set_check_on_startup(paths, True)
            session = UpdateSession(os.environ)
            session.core_check = updates.CoreCheck(paths, None)
            session.tick()
            scan.assert_not_called()
            session.command("ready")
            session.core_check.worker.join(5)
            session.command("ready")
            session.tick()
            scan.assert_called_once()
            self.assertTrue(scan.call_args.kwargs["online"])
            self.assertEqual(session.status()["core_notify"], 1)
            session.command("playing")
            self.assertEqual(session.status()["core_notify"], 0)
            self.assertEqual(session.status()["interval"], "manual")
            single.assert_not_called()
            batch.assert_not_called()
            for value in ("{", '{"startup":"yes"}', '{"startup":1}'):
                (paths.config / "core-updates.json").write_text(value)
                self.assertFalse(cores.check_on_startup(paths))

    def test_check_all_is_explicit_and_counts_only_eligible_cores(self):
        from embercade import core_updates as cores, updates
        from unittest.mock import Mock

        row = cores.CoreRow("fbneo", (), "12345678", "2026-01-15", "00000001")
        held = cores.CoreRow("snes9x", (), "11223344", "2026-01-15", "11111111", pinned=True)
        with (TemporaryDirectory() as home, patch.object(releases, "latest", return_value=None) as latest,
              patch.object(cores, "scan", return_value=[row, held]) as scan,
              patch.object(cores, "update_all") as apply):
            env = {"HOME": home}
            prefs.save_preferences(prefs.preset("manual"), env)
            session = UpdateSession(env)
            session.core_check = updates.CoreCheck(updates.EmbercadePaths.from_environment(env), None)
            session.emulators = Mock()
            session.emulators.status.return_value = {"edge_state": "current"}
            session.command("ready")
            session.tick()
            self.assertEqual(session.status()["core_state"], "idle")
            scan.assert_not_called()
            session.command("check-all")
            session.worker.join(5)
            session.core_check.worker.join(5)
            session.tick()
            status = session.status()
            self.assertEqual((status["state"], status["edge_state"]), ("current", "current"))
            self.assertEqual((status["core_state"], status["core_count"]), ("available", 1))
            self.assertEqual(status["interval"], "manual")
            session.emulators.command.assert_called_once_with("emu-check", "all")
            latest.assert_called_once()
            self.assertTrue(scan.call_args.kwargs["online"])
            scan.return_value = [held]
            session.paused = True
            session.command("check-all")
            session.core_check.worker.join(5)
            self.assertEqual(session.status()["core_state"], "held")
            latest.assert_called_once()
            scan.side_effect = cores.CoreUpdateError("network")
            session.command("check-all")
            session.core_check.worker.join(5)
            self.assertEqual(session.status()["core_state"], "failed")
            self.assertEqual(session.status()["core_count"], 0)
            self.assertTrue(session.paused)
            session.command("playing")
            with self.assertRaises(ValueError):
                session.command("check-all")
            apply.assert_not_called()

    def test_check_all_does_not_repeat_or_let_playing_continue_a_core_scan(self):
        import threading
        from embercade import core_updates as cores, updates
        ready = threading.Event()
        release = threading.Event()

        def scan(*args, **kwargs):
            ready.set()
            release.wait(5)
            cores.check(kwargs["cancel"])
            return []

        with TemporaryDirectory() as home, patch.object(cores, "scan", side_effect=scan) as calls:
            env = {"HOME": home}
            session = UpdateSession(env)
            session.digest = "existing staged download"
            session.core_check = updates.CoreCheck(updates.EmbercadePaths.from_environment(env), None)
            session.command("check-all")
            self.assertTrue(ready.wait(5))
            session.command("check-all")
            self.assertEqual(session.status()["core_state"], "checking")
            session.command("playing")
            release.set()
            session.core_check.worker.join(5)
            calls.assert_called_once()
            self.assertEqual(session.status()["core_state"], "idle")
            self.assertEqual(session.digest, "existing staged download")

    def test_check_intervals(self):
        for interval, delay in (("daily", 86400), ("weekly", 604800)):
            self.assertTrue(due(interval, delay + 1, 1, False))
            self.assertFalse(due(interval, delay, 1, True))
        self.assertTrue(due("startup", 100, 99, True))
        self.assertFalse(due("startup", 100, 0, False))
        self.assertFalse(due("manual", 100, 0, True))

    def test_stable_releases_only_and_numeric_comparison(self):
        self.assertGreater(releases.version_tuple("1.0.10"), releases.version_tuple("1.0.9"))
        for bad in ("v1.0.4", "1.02.4", "1.0.4-rc1", "../latest", "", 4):
            with self.assertRaises(ValueError):
                releases.version_tuple(bad)
        base = dict(tag_name="v"+NEXT, draft=False, prerelease=False, assets=[])
        for diff in ({"draft": True}, {"prerelease": True}, {"tag_name": "nightly"}, {}):
            with patch.object(releases, "_small", return_value=json.dumps({**base, **diff}).encode()):
                with self.assertRaises(ValueError):
                    releases.latest()
        for version in ("0.1.0", __version__):
            with patch.object(releases, "_small", return_value=json.dumps(dict(base, tag_name="v"+version)).encode()):
                self.assertIsNone(releases.latest())

    def test_manual_only_no_network_even_after_reopening(self):
        with TemporaryDirectory() as home, patch.object(releases, "latest") as query:
            env = {"HOME": home}
            UpdateSession(env).command("set-preset", "manual")
            session = UpdateSession(env)
            session.command("ready")
            session.tick()
            self.assertIsNone(session.worker)
            query.assert_not_called()
            self.assertEqual(session.status()["managed"], 0)
            with self.assertRaises(ValueError):
                session.command("fetch")

    def test_portable_check_shows_current_without_enabling_installation(self):
        with TemporaryDirectory() as home, patch.object(releases, "latest", return_value=None):
            env = {"HOME": home}
            session = UpdateSession(env)
            session.command("ready")
            session.tick()
            session.worker.join(5)
            session.tick()
            self.assertEqual(session.status()["state"], "current")
            self.assertEqual(UpdateSession(env).status()["state"], "current")
            self.assertEqual(session.status()["managed"], 0)
            with self.assertRaises(ValueError):
                session.command("restart")


class UpdateServiceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = desktop.DesktopIntegrationTests().environment(self.root)
        self.key = Path(env["APPDIR"]) / starter.KEY
        self.private = self.root / "ephemeral.pem"
        self.sign("genpkey", "-algorithm", "Ed25519", "-out", self.private)
        self.sign("pkey", "-in", self.private, "-pubout", "-out", self.key)
        integrate(env)
        self.install = starter._Installation(env)
        self.env = dict(env, APPIMAGE=str(self.install.image), EMBERCADE_START_TOKEN="a"*32)
        self.token = starter._Installation(self.env).session()
        self.transaction = self.install.registered()["transaction"]
        self.token.write_text(json.dumps({"transaction": self.transaction}))
        self.old = self.install.image.read_bytes()
        self.image = self.old + b"Y"*530000
        self.release = releases.Release(NEXT, len(self.image), "Notes for everyone")
        self.raw = self.root / "BUILD_INFO.json"
        self.sig = self.root / "BUILD_INFO.json.sig"
        self.digest = hashlib.sha256(self.image).hexdigest()
        self.raw.write_text(json.dumps(dict(version=NEXT, channel="stable", architecture="x86_64",
            python="3.14", image=dict(filename=self.release.filename, size=len(self.image), sha256=self.digest))))
        self.sign("pkeyutl", "-sign", "-rawin", "-inkey", self.private, "-in", self.raw, "-out", self.sig)
        self.calls = []
        mock = patch.object(releases, "_open", side_effect=self.open)
        mock.start()
        self.addCleanup(mock.stop)

    def sign(self, *args):
        subprocess.run(["/usr/bin/openssl", *args], check=True, capture_output=True, timeout=10)

    def open(self, url, offset=0):
        self.calls.append((url, offset))
        if url == releases.LATEST:
            asset = dict(state="uploaded", name=self.release.filename, size=self.release.size)
            return Reply(json.dumps(dict(tag_name="v"+NEXT, draft=False, prerelease=False,
                                         assets=[asset], body="Notes\tfor\neveryone")).encode())
        for path in (self.raw, self.sig):
            if url == self.release.asset(path.name):
                return Reply(path.read_bytes())
        self.assertEqual(url, self.release.asset(self.release.filename))
        return Reply(self.image, offset)

    def start(self, mode="notify"):
        prefs.save_preferences(prefs.preset(mode), self.env)
        session = UpdateSession(self.env)
        self.assertTrue(session.managed)
        session.command("ready")
        self.settle(session)
        return session

    def settle(self, session):
        for _ in range(5):
            session.tick()
            if session.worker is None:
                return
            session.worker.join(5)
        self.fail("Update worker did not finish")

    def test_notify_never_downloads_without_permission_and_daily_cache_works(self):
        session = self.start()
        self.assertEqual(session.status()["notify"], 1)
        self.assertEqual(session.status()["notes"], self.release.notes)
        self.assertEqual(session.status()["state"], "available")
        self.assertEqual(self.calls, [(releases.LATEST, 0)])
        session.command("later")
        self.assertEqual(session.status()["notify"], 0)
        session = self.start()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(session.status()["notify"], 1)
        session.command("skip")
        self.assertEqual(self.start().status()["notify"], 0)

    def test_manual_check_only_and_separate_download_and_install(self):
        session = self.start("manual")
        self.assertFalse(self.calls)
        session.command("check")
        self.settle(session)
        self.assertEqual(self.calls, [(releases.LATEST, 0)])
        session.command("fetch")
        self.settle(session)
        self.assertEqual(session.status()["state"], "ready")
        self.assertEqual(self.install.candidate.read_bytes(), self.image)
        self.assertEqual(self.install.image.read_bytes(), self.old)
        for action, expected in (("on-exit", "exit"), ("on-startup", "startup"),
                                 ("later", "none"), ("restart", "restart")):
            session.command(action)
            self.assertEqual(starter.planned_action(self.env), expected)
        session.command("set-preset", "manual")
        self.assertEqual(starter.planned_action(self.env), "none")

    def test_auto_download_waits_for_approval_and_remains_available_offline(self):
        session = self.start("download")
        self.assertEqual(session.status()["state"], "ready")
        self.assertEqual(session.status()["planned"], "none")
        session = self.start("download")
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(session.status()["state"], "ready")
        session.command("set-install", "startup")
        self.assertEqual(starter.planned_action(self.env), "startup")
        session.command("cancel")
        self.assertFalse(self.install.candidate.exists())
        self.assertEqual(starter.planned_action(self.env), "none")

    def test_direct_launch_can_revoke_but_not_create_a_pending_install(self):
        self.start("automatic")
        self.assertEqual(starter.planned_action(self.env), "exit")
        direct = UpdateSession(dict(self.env, EMBERCADE_START_TOKEN=""))
        self.assertFalse(direct.managed)
        direct.command("set-preset", "manual")
        self.assertEqual(starter.planned_action(self.env), "none")
        self.assertEqual(direct.status()["notify"], 0)
        direct.command("set-preset", "automatic")
        self.assertEqual(starter.planned_action(self.env), "none")

    def test_check_now_uses_the_selected_download_rule_and_respects_skips(self):
        session = self.start("manual")
        session.command("set-download", "auto")
        self.settle(session)
        self.assertFalse(self.calls)
        session.command("check")
        self.settle(session)
        self.assertEqual(session.status()["state"], "ready")
        self.assertEqual(session.plan, "none")
        session.command("cancel")
        session.command("skip")
        session.command("set-preset", "automatic")
        session.command("check")
        self.settle(session)
        self.assertEqual(session.status()["state"], "available")
        self.assertEqual(session.plan, "none")
        self.assertFalse(self.install.candidate.exists())

    def test_signed_automatic_update_and_recovery(self):
        session = self.start("automatic")
        self.assertEqual(session.status()["planned"], "exit")
        with starter.shared_session(self.env):
            self.assertIsNone(starter._attempt(self.install, "exit", self.transaction))
            self.assertEqual(self.install.image.read_bytes(), self.old)
        self.assertEqual(starter._transition(self.install, "exit", self.transaction), "exit")
        self.assertEqual(self.install.image.read_bytes(), self.image)
        self.assertEqual(self.install.previous.read_bytes(), self.old)
        tx = self.install.registered()["transaction"]
        starter._transition(self.install, "failure", tx)
        self.assertEqual(self.install.image.read_bytes(), self.old)
        self.assertEqual(starter.rejected_version(self.env), NEXT)

    def test_no_download_while_playing_and_manual_cancels_the_plan(self):
        session = UpdateSession(self.env)
        session.command("set-preset", "automatic")
        session.command("ready")
        session.command("playing")
        session.tick()
        self.assertFalse(self.calls)
        session.command("quit")
        self.assertFalse(session.quitting)
        session.command("idle")
        self.settle(session)
        self.assertEqual(session.plan, "exit")
        session.command("set-preset", "manual")
        self.assertEqual(starter.planned_action(self.env), "none")
        self.assertEqual(prefs.load_preferences(self.env), prefs.preset("manual"))

    def test_interrupted_download_resumes_at_verified_file_offset(self):
        def stop(percent):
            if percent > 0:
                raise releases.Interrupted()
        with self.assertRaises(releases.Interrupted):
            releases.download(self.release, self.key, self.install.candidate, stop)
        self.assertFalse(self.install.candidate.exists())
        releases.download(self.release, self.key, self.install.candidate, lambda _: None)
        self.assertEqual(self.calls[-1][1], 256*1024)
        self.assertEqual(self.install.candidate.read_bytes(), self.image)

    def test_bad_signature_stops_before_image_download(self):
        self.raw.write_bytes(self.raw.read_bytes() + b" ")
        session = self.start("automatic")
        self.assertEqual(session.error, "verification")
        self.assertEqual(len(self.calls), 3)
        self.assertFalse(self.install.plan.exists())
        self.assertFalse(self.install.candidate.exists())

    def test_bad_content_is_not_published_or_scheduled(self):
        self.image = self.image[:-1] + b"X"
        session = self.start("automatic")
        self.assertEqual(session.error, "verification")
        self.assertFalse(self.install.candidate.exists())
        self.assertFalse(self.install.plan.exists())
        self.assertFalse(list(self.install.folder.glob("*.part")))

    def test_insufficient_space_and_offline(self):
        with patch.object(releases.shutil, "disk_usage", return_value=SimpleNamespace(free=0)):
            session = self.start("automatic")
        self.assertEqual(session.error, "storage")
        with patch.object(releases, "latest", side_effect=releases.NetworkError):
            session.command("check")
            self.settle(session)
        self.assertEqual(session.error, "network")
        self.assertEqual(self.install.image.read_bytes(), self.old)
        self.assertFalse(self.install.plan.exists())

    def test_rollback_waits_for_durable_plan_before_confirming(self):
        from embercade import update_client

        receipt = self.install.registered()
        receipt["updates"]["previous"] = "1.0.4"
        self.install.previous.write_bytes(self.old)
        starter._write_json(self.install.receipt, receipt)
        sync = starter._sync_directory

        def delayed_sync(path):
            if path == self.install.state_root:
                time.sleep(2.2)  # Longer than the status query timeout.
            sync(path)

        with update_service(self.env) as directory, \
                patch.dict(os.environ, {"EMBERCADE_UPDATE_SOCKET": str(directory / "command")}), \
                patch.object(starter, "_sync_directory", side_effect=delayed_sync), \
                patch.object(starter, "schedule", wraps=starter.schedule) as schedule:
            self.assertEqual(update_client.request(["rollback"]), 0)
            schedule.assert_called_once()
            self.assertEqual(starter.planned_action(self.env), "rollback")
            self.assertEqual(self.install.image.read_bytes(), self.old)

    def test_real_cli_socket_approval_and_clean_shutdown(self):
        prefs.save_preferences(prefs.preset("manual"), self.env)
        with update_service(self.env) as directory:
            self.assertIsNotNone(directory)
            def cli(*args):
                result = subprocess.run([sys.executable, "-m", "embercade", "updates", *args],
                    env=dict(self.env, PYTHONPATH=str(ROOT/"src"), EMBERCADE_UPDATE_SOCKET=str(directory/"command")),
                    timeout=5, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                return dict(row.split("\t", 1) for row in result.stdout.splitlines())
            cli("ready")
            self.assertEqual(cli("status")["interval"], "manual")
            self.assertFalse(self.calls)
            cli("set-preset", "automatic")
            for _ in range(40):
                status = cli("status")
                if status["state"] == "ready":
                    break
                time.sleep(.05)
            self.assertEqual(status["planned"], "exit", status)
            cli("quit")
        self.assertTrue(json.loads(self.token.read_bytes())["quit"])
        self.assertFalse(directory.exists())

    def test_signed_build_tool_and_public_image_have_matching_trust_key(self):
        from tests import test_appimage as images
        from embercade.appimage import AppImageError, build_appimage, prepare_appdir
        project = images._project(self.root)
        stage = images._stage(project)
        options = dict(project_root=project, stage_root=stage, source_commit="a"*40, source_date_epoch=1700000000)
        dest = project / ".work/New.AppDir"
        with self.assertRaises(AppImageError):
            prepare_appdir(**options, appdir=dest, update_public_key=self.key)
        with self.assertRaises(ValueError):
            prepare_appdir(**options, appdir=dest, public_candidate=True, update_public_key=self.private)
        prepare_appdir(**options, appdir=dest, public_candidate=True, update_public_key=self.key)
        self.assertEqual((dest / starter.KEY).read_bytes(), self.key.read_bytes())
        if not (ROOT / ".work/tools/appimage/appimagetool-1.9.1-x86_64.AppImage").is_file():
            return
        target = project / ".work/tools/appimage"
        target.mkdir(parents=True)
        for tool in images.verify_tools(ROOT, images.load_build_lock(ROOT)).values():
            images.shutil.copy2(tool, target / tool.name)
        image = project / "dist" / f"Embercade-{__version__}-x86_64.AppImage"
        build_appimage(**options, output=image, public_candidate=True, update_public_key=self.key)
        cmd = [ROOT / "scripts/update-release", image, "--public-key", self.key]
        extra = image.parent / "source-kit.json"
        extra.write_text(json.dumps({"notes": "x" * starter.MAX_METADATA}))
        self.assertNotEqual(subprocess.run([*cmd, "--base", extra], capture_output=True).returncode, 0)
        self.assertFalse((image.parent / "BUILD_INFO.json").exists())
        subprocess.run(cmd, check=True, capture_output=True)
        raw = image.parent / "BUILD_INFO.json"
        sig = image.parent / "BUILD_INFO.json.sig"
        self.sign("pkeyutl", "-sign", "-rawin", "-inkey", self.private, "-in", raw, "-out", sig)
        subprocess.run([*cmd, "--verify"], check=True, capture_output=True)
        raw.write_bytes(raw.read_bytes() + b"\n")
        self.assertNotEqual(subprocess.run([*cmd, "--verify"], capture_output=True).returncode, 0)

    def test_no_silent_resume_after_manual_choice_or_failed_install(self):
        session = self.start("notify")
        session.resume = True
        session._save()
        self.calls.clear()
        session = self.start("manual")
        self.assertEqual(session.status()["state"], "paused")
        self.assertFalse(self.calls)
        session.command("fetch")
        self.settle(session)
        self.assertTrue(session.digest)
        retry = UpdateSession(dict(self.env, EMBERCADE_UPDATE_NOTICE="failed"))
        retry.command("ready")
        self.assertEqual(retry.status()["state"], "failed")
        self.assertFalse(retry.digest)
        self.assertFalse(UpdateSession(self.env).digest)

    def test_switching_presets_applies_to_the_current_offer(self):
        session = self.start("notify")
        session.command("set-preset", "download")
        self.settle(session)
        self.assertEqual(session.status()["state"], "ready")
        self.assertEqual(session.plan, "none")
        session.command("set-preset", "automatic")
        self.assertEqual(session.plan, "exit")
        session.command("set-preset", "notify")
        self.assertEqual(session.plan, "none")

    def test_pause_resume_and_cancel_with_game_events(self):
        session = self.start("notify")
        from threading import Event
        blocked, proceed = Event(), Event()
        original = self.open

        def slow(url, offset=0):
            if url.endswith(".AppImage"):
                blocked.set()
                proceed.wait(3)
            return original(url, offset)

        with patch.object(releases, "_open", side_effect=slow):
            session.command("fetch")
            self.assertTrue(blocked.wait(3))
            session.command("pause")
            proceed.set()
            self.settle(session)
            self.assertEqual(session.status()["state"], "paused")
            self.assertFalse(self.install.candidate.exists())
            blocked.clear()
            proceed.clear()
            session.command("fetch")
            self.assertTrue(blocked.wait(3))
            session.command("playing")
            proceed.set()
            self.settle(session)
            self.assertFalse(self.install.candidate.exists())
            session.command("idle")
            self.settle(session)
            self.assertEqual(session.status()["state"], "ready")
            session.command("cancel")
            self.assertFalse(self.install.candidate.exists())
