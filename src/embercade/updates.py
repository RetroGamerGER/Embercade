"""Desktop-side update service. Runs only for the lifetime of an Embercade frontend."""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
from dataclasses import asdict
from datetime import datetime
import json
import os
from pathlib import Path
import queue
import re
import socket
import tempfile
import threading
import time

from embercade import update_release as releases, update_starter as starter
from embercade.paths import EmbercadePaths
from embercade.update_preferences import CHOICES, load_preferences, preset, save_preferences
from embercade.version import __version__


def due(interval: str, now: float, last: float, first: bool) -> bool:
    if interval == "manual":
        return False
    if interval == "startup":
        return first
    return not last or last > now or now - last >= (86400 if interval == "daily" else 604800)


class CoreCheck:
    """Read-only comparison, started manually or once when the library is ready."""

    def __init__(self, paths, config_path):
        self.paths, self.config_path = paths, config_path
        self.snapshot = ("idle", 0)
        self.notify = False
        self.worker = None
        self.stop = threading.Event()

    def start(self, *, automatic=False):
        self.notify = automatic
        if self.worker and self.worker.is_alive():
            return
        self.stop.clear()
        self.snapshot = ("checking", 0)
        self.worker = threading.Thread(target=self._check, daemon=True)
        self.worker.start()

    def _check(self):
        from embercade import core_updates
        try:
            rows = core_updates.scan(self.paths, online=True, config_path=self.config_path,
                                     cancel=self.stop.is_set)
            count = len(core_updates.batch_candidates(rows))
            if count:
                state = "available"
            elif any(row.changed for row in rows):
                state = "held"
            elif rows and not any(row.remote_crc for row in rows):
                state = "unavailable"
            elif any(not row.remote_crc for row in rows):
                state = "held"
            else:
                state = "current" if rows else "missing"
            self.snapshot = ("idle", 0) if self.stop.is_set() else (state, count)
        except core_updates.CoreUpdateError as exc:
            self.snapshot = ("idle" if exc.code == "cancelled" else "failed", 0)
        except Exception:
            self.snapshot = ("failed", 0)


class UpdateSession:
    """One event loop owns policy and scheduling. A worker only handles network and file I/O."""

    def __init__(self, env):
        self.env = env
        self.emulators = None
        self.core_check = None
        self.policy = load_preferences(env)
        self.cache = EmbercadePaths.from_environment(env).state / "update-status.json"
        self.managed = starter.managed_version(env) == __version__
        self.previous = starter.previous_version(env) if self.managed else ""
        self.rejected = starter.rejected_version(env) if self.managed else ""
        self.plan = starter.planned_action(env) if self.managed else "none"
        self.candidate = starter.candidate_path(env)
        notice = env.get("EMBERCADE_UPDATE_NOTICE", "")
        self.notice = notice if notice in ("installed", "rollback", "failed", "deferred") else ""
        self.active = self.playing = self.quitting = self.dismissed = False
        self.first = True
        self.retry_after = self.last = self.progress = 0
        self.release = None
        self.digest = self.skipped = self.error = ""
        self.paused = self.resume = False
        self.events = queue.SimpleQueue()
        self.worker = None
        self.stop = threading.Event()
        self._restore()
        if self.notice == "failed":
            # Never keep advertising a candidate refused by the independent starter.
            self.digest, self.progress, self.error = "", 0, "verification"
            self.resume = False
            self.retry_after = time.time() + 1800

    def _restore(self):
        try:
            starter._safe(self.cache)
            if not self.cache.is_file() or self.cache.stat().st_size > 32768:
                return
            data = json.loads(self.cache.read_text())
            if not isinstance(data, dict) or data.get("installed") != __version__:
                return
            self.skipped = data.get("skip", "")
            self.last = int(data["last"])
            if not 0 <= self.last <= time.time():
                self.last = 0
            if data.get("release"):
                found = releases.Release(**data["release"])
                if releases.version_tuple(found.version) <= releases.version_tuple(__version__):
                    return
                self.release = found
                digest = data.get("digest")
                if self.managed and re.fullmatch("[0-9a-f]{64}", digest or "") and self.candidate.is_file():
                    self.digest = digest
                    self.progress = 100
                elif self.managed:
                    self.paused = data.get("paused") is True
                    if data.get("resume") is True and not self.paused:
                        self.resume = self.policy["interval"] != "manual" and self.policy["download"] == "auto"
                        self.paused = not self.resume
        except (OSError, KeyError, TypeError, ValueError, OverflowError):
            self.last = 0

    def _save(self):
        starter._safe(self.cache)
        self.cache.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        starter._write_json(self.cache, {
            "installed": __version__, "last": int(self.last), "skip": self.skipped,
            "release": asdict(self.release) if self.release else None,
            "digest": self.digest, "paused": self.paused, "resume": self.resume,
        })

    def status(self):
        if self.error:
            state = "failed"
        elif self.worker and not self.stop.is_set():
            state = self.worker.name
        elif not self.managed and (self.release or not self.last):
            state = "unsupported"
        elif self.digest:
            state = "ready"
        elif self.paused:
            state = "paused"
        elif self.release:
            state = "available"
        else:
            state = "current" if self.last else "idle"
        core_state, core_count = self.core_check.snapshot if self.core_check else ("idle", 0)
        found = self.release
        notify = self.notice or (found and self.policy["interval"] != "manual"
                                and not self.dismissed and not self.playing
                                and not self.paused and not self.worker and not self.error
                                and found.version not in (self.skipped, self.rejected))
        return dict(self.policy, **(self.emulators.status(self.playing) if self.emulators else {}),
                    core_state=core_state, core_count=core_count,
                    core_notify=int(bool(core_count and self.core_check.notify and not self.playing
                                         and not self.quitting)),
                    version=__version__, available=found.version if found else "",
                    size=round(found.size / 1_000_000, 1) if found else "", progress=self.progress,
                    state=state, planned=self.plan, notes=found.notes if found else "",
                    previous=self.previous, managed=int(self.managed), error=self.error,
                    last_check=datetime.fromtimestamp(self.last).strftime("%Y-%m-%d %H:%M") if self.last else "",
                    notice=self.notice, notify=int(bool(notify)))

    def _schedule(self, plan):
        if not self.managed or (plan not in ("none", "rollback") and not self.digest):
            raise ValueError("No verified candidate")
        if plan == "rollback" and not self.previous:
            raise ValueError("No rollback available")
        if plan not in ("none", "rollback"):
            starter.schedule(plan, self.release.version, self.digest, self.env)
        else:
            starter.schedule(plan, env=self.env)
        self.plan = plan
        self.dismissed = True

    def _settings(self, key, value):
        if key == "preset" and value in ("manual", "notify", "download", "automatic"):
            updated = preset(value)
        elif key in CHOICES and value in CHOICES[key]:
            updated = {**self.policy, key: value}
        else:
            raise ValueError("Invalid setting")
        # A direct launch can change the same account's preferences. As in the
        # wizard it may revoke an existing plan, but cannot create one.
        if key in ("preset", "install") or updated["interval"] == "manual":
            if self.plan != "none":
                self._schedule("none")
            elif not self.managed and starter.planned_action(self.env) != "none":
                starter.schedule("none", env=self.env)
        save_preferences(updated, self.env)
        self.policy = updated
        if updated["interval"] == "manual" or updated["download"] == "ask":
            if self.resume:
                self.paused, self.resume = True, False
                self.stop.set()
            if updated["interval"] == "manual":
                self.stop.set()
        if (key in ("preset", "download") and updated["download"] == "auto"
                and updated["interval"] != "manual" and self.managed and self.release
                and not self.worker and not self.digest and not self.paused
                and self.release.version not in (self.skipped, self.rejected)):
            self.resume = True
        if self.digest and key in ("preset", "install") and updated["install"] != "ask":
            self._schedule(updated["install"])
        if key in ("preset", "interval"):
            self.first = True
        self._save()

    def command(self, action, value=""):
        if action == "status":
            return self.status()
        if action == "protect-xenia" and not value and self.emulators and not self.quitting:
            from embercade import backups
            try:
                backups.protect_shared_saves(self.emulators.items["edge"].paths)
            except backups.FAILURES as exc:
                raise ValueError("Cannot protect Xbox 360 data") from exc
            return {}
        if action.startswith("set-"):
            self._settings(action[4:], value)
        elif action == "ready":
            if not self.active:
                if self.managed:
                    starter.signal_session("ready", self.env)
                self.active = True
                if self.core_check and not self.playing and not self.quitting:
                    from embercade.core_updates import check_on_startup
                    if check_on_startup(self.core_check.paths):
                        self.core_check.start(automatic=True)
                if self.notice == "failed":
                    self._save()
        elif action == "playing":
            self.playing = True
            if self.core_check:
                self.core_check.stop.set()
            if self.emulators:
                self.emulators.interrupt()
            if self.worker and self.worker.name == "downloading":
                self.stop.set()
        elif action == "idle":
            self.playing = False
        elif action == "quit":
            if not self.playing and self.active:
                self.quitting = True
                self.stop.set()
        elif action == "ack":
            self.dismissed = not self.notice
            self.notice = ""
        elif self.playing or self.quitting:
            raise ValueError("Updates unavailable during gameplay or shutdown")
        elif action == "check-all" and not value and self.core_check:
            # Leave pending installations, paused downloads and individual policies intact.
            self.core_check.start()
            if self.emulators:
                try:
                    self.emulators.command("emu-check", "all")
                except ValueError:
                    pass  # All emulators missing, already busy or managed externally.
            if not self.worker and not self.digest and not self.paused:
                self._start("checking", manual=True)
        elif action.startswith("emu-") and self.emulators:
            self.emulators.command(action, value)
        elif action == "check" and not self.worker and not self.digest:
            self._start("checking", manual=True)
        elif action == "fetch" and self.managed and self.release and not self.digest and not self.worker:
            self.paused = False
            self.skipped = ""
            self._start("downloading")
        elif action == "pause" and self.resume:
            self.stop.set()
            self.paused, self.resume = True, False
            self._save()
        elif action in ("cancel", "skip", "later") and self.release:
            if self.plan != "none":
                self._schedule("none")
            self.dismissed = True
            if action != "later":
                self.stop.set()
                if action == "skip":
                    self.skipped = self.release.version
                self.paused = self.resume = False
                self.progress, self.digest, self.error = 0, "", ""
                if self.managed and not self.worker:
                    self._discard()
                self._save()
        elif action in ("on-exit", "on-startup", "restart", "rollback") and not self.worker:
            self._schedule(action.removeprefix("on-"))
        else:
            raise ValueError("Unavailable update action")
        return {}

    def _discard(self):
        starter._safe(self.candidate)
        for file in (self.candidate, self.candidate.with_suffix(".json"), self.candidate.with_suffix(".json.sig")):
            file.unlink(missing_ok=True)
        for path in self.candidate.parent.glob(".embercade-*.part"):
            if re.fullmatch(r"\.embercade-[a-f0-9]{64}\.part", path.name):
                path.unlink(missing_ok=True)

    def _start(self, task, *, manual=False):
        self.stop = threading.Event()
        self.error = ""
        self.first = False
        if task == "downloading":
            self.resume = True
            self._save()

        def report(percent):
            if self.stop.is_set():
                raise releases.Interrupted()
            self.progress = percent

        def run():
            try:
                if task == "checking":
                    result = releases.latest()
                else:
                    key = Path(self.env["APPDIR"]) / starter.KEY
                    result = releases.download(self.release, key, self.candidate, report)
                self.events.put((result, "", manual))
            except releases.Interrupted:
                self.events.put((None, "", manual))
            except releases.NetworkError:
                self.events.put((None, "network", manual))
            except OSError:
                self.events.put((None, "storage", manual))
            except (ValueError, KeyError, TypeError, RecursionError):
                self.events.put((None, "verification", manual))

        self.worker = threading.Thread(target=run, name=task, daemon=True)
        self.worker.start()

    def _complete(self, result, error, manual):
        task = self.worker.name
        self.worker = None
        if self.stop.is_set():
            if task == "downloading" and not self.resume and not self.paused:
                self._discard()
            return
        if error:
            self.error = error
            self.retry_after = time.time() + 1800
            self.resume = False
            self._save()
            return
        if task == "checking":
            self.last = time.time()
            self.retry_after = 0
            if self.release != result:
                self.progress, self.paused = 0, False
            self.release = result
            self.dismissed = False
            self._save()
            if (result and self.managed and not self.paused
                    and self.policy["download"] == "auto"
                    and (manual or self.policy["interval"] != "manual")
                    and result.version not in (self.skipped, self.rejected)):
                self.resume = True
        else:
            self.digest, self.progress, self.resume = result, 100, False
            self.dismissed = False
            self._save()
            if self.policy["install"] != "ask" and self.release.version != self.rejected:
                self._schedule(self.policy["install"])

    def tick(self):
        if self.emulators:
            self.emulators.tick(self.active and not self.playing and not self.quitting)
        if self.worker:
            try:
                self._complete(*self.events.get_nowait())
            except queue.Empty:
                return
        if self.worker or not self.active or self.playing or self.quitting or self.digest:
            return
        now = time.time()
        if self.resume and self.managed and self.release:
            self._start("downloading")
        elif (now >= self.retry_after and not self.paused
              and due(self.policy["interval"], now, self.last, self.first)):
            self._start("checking")


def _respond(connection, session):
    connection.settimeout(1)
    with connection.makefile("rb") as stream:
        line = stream.readline(96)
    if not line.endswith(b"\n"):
        return
    args = line.decode("ascii").split()
    if not 1 <= len(args) <= 2:
        return
    result = session.command(*args)
    rows = ["OK\n"]
    for key, value in result.items():
        rows.append(f"{key}\t{' '.join(str(value).split())}\n")
    connection.sendall("".join(rows).encode("utf-8"))


def _serve(server, session, closing):
    while not closing.is_set():
        try:
            session.tick()
        except (OSError, ValueError):
            session.error = "storage"
            session.resume = False
            session.retry_after = time.time() + 1800
        try:
            connection, _ = server.accept()
        except TimeoutError:
            continue
        except OSError:
            return
        with connection:
            try:
                _respond(connection, session)
            except (OSError, ValueError):
                # Empty response tells the client that the action was refused.
                continue


@contextmanager
def update_service(env, *, paths=None, config=None, config_path=None, lifecycle=None):
    """Expose just this session's local socket. Failure to start it must not block play."""
    with ExitStack() as stack:
        try:
            session = UpdateSession(env)
            starter._safe(session.cache.parent)
            session.cache.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            stack.enter_context(starter._lock(session.cache.parent / "update-service.lock"))
            if lifecycle is not None:
                from embercade.emulator_updates import EmulatorUpdates
                paths.validate_application_boundary(env)
                session.emulators = EmulatorUpdates(paths, config, config_path, lifecycle)
                session.core_check = CoreCheck(paths, config_path)
            # Linux allows 107 bytes for a pathname-based Unix socket. A long
            # TMPDIR must not make the entire settings page disappear.
            directory = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="embercade-updates-")))
            if len(os.fsencode(directory / "command")) > 107:
                directory = Path(stack.enter_context(tempfile.TemporaryDirectory(
                    prefix="embercade-updates-", dir="/tmp")))
            server = stack.enter_context(socket.socket(socket.AF_UNIX))
            server.bind(str(directory / "command"))
            server.listen(8)
            server.settimeout(.25)
        except (OSError, ValueError):
            yield None
            return
        closing = threading.Event()
        thread = threading.Thread(target=_serve, args=(server, session, closing), daemon=True)
        thread.start()
        try:
            yield directory
        finally:
            closing.set()
            session.stop.set()
            if session.emulators:
                session.emulators.interrupt()
            if session.core_check:
                session.core_check.stop.set()
            thread.join(1.5)
            if session.core_check and session.core_check.worker:
                session.core_check.stop.set()
                session.core_check.worker.join(.3)
            if session.worker:
                session.stop.set()
                session.worker.join(.3)
        if session.emulators and not thread.is_alive():
            session.emulators.finish(session.quitting, session.playing)
        if session.managed and session.quitting:
            starter.signal_session("quit", env)
