"""Host-side updates for configured AppImages. No emulator runs during inspection."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
import errno
import json
from pathlib import Path
import queue
import re
import threading
import time

from embercade import emulator_install as files, emulator_release as github, imports
from embercade.executables import ProviderType
from embercade.runtime import emulator_provider_config, executable_config, load_config
from embercade.update_starter import _lock, _safe, _write_json

KEYS = {"edge": "xenia-edge", "canary": "xenia-canary", "ps": "shadps4"}
MODES = ("manual", "notify", "download", "automatic")
DAY = 86400
# Published Linux images verified against official release assets. shadPS4's
# inner hash differs from the GitHub ZIP digest. These are identification
# hints for pre-receipt installations, never a download trust root.
BASELINES = {
    "xenia-edge": {
        "3b63d3fa53378deb3dbedfd2bfd3bb1e059c7069d54f7f1a72325b053dba79c5": ("77f2cca", 1790317395),
        "ad3834d55ac133de6291e881567926641900626dacfd632507a42c7731d73d4a": ("20261219.8", 1797704723),
    },
    "xenia-canary": {
        "d6c1a18cca701c0caa3eafe74e7ae933bce608ff1f6201ac377e4b0a0737ecf4": ("c9e339c", 1797625852),
        "891749372571841e3190d66449bb0674614c966e45cea4897d840f5de702f38e": ("1abdb0b", 1797706060),
    },
    "shadps4": {
        "c6979d6b150f0486e48a61911d4241bbf1cfd07a0adf684e93e2c829bfbc5e4e": ("v.0.19.0", 1790949825),
        "ad66a0d148e6737142f63316ea645ad4c7307666f41a2e859624f15f4f705774": ("v.0.21.0", 1793367525),
    },
}


@dataclass
class LibraryExit:
    """Only a successful close may activate a pending package."""
    closed: bool = False
    reopen: bool = False


def configured(config, key):
    if key in executable_config(config):
        return None
    provider = emulator_provider_config(config).get(key)
    if provider and provider.provider_type is ProviderType.APPIMAGE and provider.executable:
        return Path(provider.executable).expanduser()
    return None


def _read(path):
    _safe(path)
    if not path.exists():
        return {}
    if not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("Invalid emulator update state")
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError("Invalid emulator update state")
    return value


def _save(path, value):
    _safe(path)
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    _write_json(path, value)


def installed_version(paths, key, image):
    """Look up the selected file without starting update workers or recovering a transaction."""
    try:
        digest = files.sha256(image)
        known = BASELINES[key].get(digest)
        if known:
            return known[0]
        record = _read(paths.state / "emulator-updates" / (key + ".json"))
        history = record.get("receipts")
        if isinstance(history, dict) and digest in history:
            release = github.from_dict(history[digest])
            if release.key == key and (key == "shadps4" or release.digest == digest):
                return release.tag
    except (ValueError, RecursionError, OSError, files.InstallError, imports.ImportError):
        pass
    return ""


def _problem(exc):
    if isinstance(exc, files.BackupFailed):
        return "backup"
    if isinstance(exc, github.NetworkError):
        return "network"
    if isinstance(exc, (files.Busy, BlockingIOError)):
        return "busy"
    if isinstance(exc, OSError) or getattr(exc.__cause__, "errno", None) in (errno.ENOSPC, errno.EACCES, errno.EROFS):
        return "storage"
    return "verification"


def _number(tag):
    return tuple(map(int, tag.removeprefix("v.").removeprefix("v").split(".")))


def _newer(key, tag, published, candidate):
    if not tag or candidate.published <= published or candidate.tag == tag:
        return False
    if key == "shadps4" or ("." in tag and "." in candidate.tag):
        return _number(candidate.tag) > _number(tag)
    return True


def _timestamp(value):
    return value if type(value) is int and 0 <= value <= time.time() + DAY else 0


class Emulator:
    """Mutable state belongs to the socket event loop. Workers only post results."""

    def __init__(self, paths, config, key):
        self.paths, self.key = paths, key
        self.cache = paths.cache / "emulator-updates" / key
        self.record = paths.state / "emulator-updates" / (key + ".json")
        self.preference = paths.config / "emulator-updates" / (key + ".json")
        self.mode = "notify"
        self.blocked = "missing"
        self.target = None
        self.digest = self.backup = self.staged = self.etag = self.skip = self.rejected = ""
        self.error = self.notice = self.request = self.task = self.review_tag = ""
        self.paused = self.resume = self.scheduled = False
        self.progress = self.last = self.retry = self.limited = self.silent = self.ack = 0
        self.release = self.worker = None
        self.receipts = {}
        self.events = queue.SimpleQueue()
        self.stop = threading.Event()
        try:
            self.target = configured(config, key)
            if self.target is None:
                if key in executable_config(config) or key in emulator_provider_config(config):
                    self.blocked = "external"
                return
            self.blocked = "external"
            if not files.managed(paths, key, self.target):
                if not self.target.exists():
                    self.blocked = "missing"
                return
            files.recover(paths, key, self.target)
            imports.inspect_provider(self.target, provider=key, require_executable=True)
            self.digest = files.sha256(self.target)
            self.backup = files.backup_digest(paths, key)
            self.blocked = ""
            self._load()
        except (ValueError, RecursionError, OSError, files.InstallError, imports.ImportError) as exc:
            self.mode = "manual"
            self.error = _problem(exc)
            self.release = None
            self.scheduled = self.resume = False

    def _release(self, data):
        release = github.from_dict(data)
        if release.key != self.key:
            raise ValueError("Emulator mismatch")
        return release

    def _load(self):
        mode = _read(self.preference).get("mode", "notify")
        self.mode = mode if mode in MODES else "manual"
        record = _read(self.record)
        history = record.get("receipts", {})
        if isinstance(history, dict):
            for digest in (self.digest, self.backup):
                if digest and digest in history:
                    self.receipts[digest] = self._release(history[digest])
        if record.get("installed") != self.digest:
            return  # Local replacement invalidates pending plans and partial transfers.
        self.last = _timestamp(record.get("last"))
        self.ack = _timestamp(record.get("ack"))
        self.retry = _timestamp(record.get("retry"))
        self.limited = _timestamp(record.get("limited"))
        self.silent = _timestamp(record.get("silent"))
        rejected = record.get("rejected")
        if isinstance(rejected, str) and re.fullmatch("[0-9a-f]{64}", rejected):
            self.rejected = rejected
        review = record.get("review_tag")
        if isinstance(review, str) and re.fullmatch(r"[a-z0-9.]{1,40}", review):
            self.review_tag = review
        notice = record.get("notice")
        if notice in ("installed", "rollback", "failed", "deferred"):
            self.notice = notice
        if not record.get("release"):
            return
        self.release = self._release(record["release"])
        if isinstance(record.get("etag"), str):
            self.etag = record["etag"]
        if record.get("skip") == self.release.digest:
            self.skip = self.release.digest
        staged = record.get("staged")
        if (isinstance(staged, str) and re.fullmatch("[0-9a-f]{64}", staged)
                and self.candidate.is_file() and not self.skip and self.digest != staged):
            self.staged, self.progress = staged, 100
            self.scheduled = record.get("scheduled") is True and self.mode == record.get("mode")
        elif record.get("paused") or record.get("resume"):
            self.resume = bool(record.get("resume") and self.automatic)
            self.paused = not self.resume

    def save(self):
        _save(self.record, dict(
            installed=self.digest, receipts={k: asdict(v) for k, v in self.receipts.items()},
            release=asdict(self.release) if self.release else None, etag=self.etag,
            staged=self.staged, scheduled=self.scheduled, paused=self.paused, resume=self.resume,
            last=self.last, retry=self.retry, limited=self.limited, ack=self.ack, silent=self.silent,
            skip=self.skip, notice=self.notice, mode=self.mode, rejected=self.rejected,
            review_tag=self.review_tag,
        ))

    @property
    def candidate(self):
        return self.cache / (self.release.digest + ".AppImage")

    def version(self, digest):
        known = self.receipts.get(digest)
        if known:
            return known.tag, known.published
        return BASELINES[self.key].get(digest, ("", 0))

    @property
    def current(self):
        if not self.release:
            return False
        if self.key in ("xenia-edge", "xenia-canary") and self.digest == self.release.digest:
            return True
        if self.digest in self.receipts:
            return self.receipts[self.digest] == self.release
        if self.key == "shadps4":
            # Never mistake an archive hash for the inner AppImage hash.
            return self.digest in BASELINES[self.key] and self.release.digest == {
                "v.0.19.0": "a6e3b83fd6c9ea7b29c37e77e1aa687802d4ecd98c2ea794ca9e1d97b24a0cf9",
                "v.0.21.0": "7c41c58254461d742b5edf564e23795697b63e9e46de11d0e1ed67bd2cbaae68",
            }.get(self.version(self.digest)[0])
        return False

    @property
    def confirm(self):
        return bool(self.release and not self.current and
                    (self.review_tag == self.release.tag or
                     not _newer(self.key, *self.version(self.digest), self.release)))

    @property
    def automatic(self):
        return (self.mode in ("download", "automatic") and self.release is not None
                and not (self.confirm or self.current or self.skip or self.paused)
                and time.time() >= self.silent)

    @property
    def state(self):
        if self.blocked:
            return self.blocked
        if self.worker and not self.stop.is_set():
            return self.task
        if self.staged:
            return "ready"
        if self.paused:
            return "paused"
        if self.error:
            return "failed"
        if not self.release:
            return "idle"
        if self.current:
            return "current"
        return "skipped" if self.skip else "available"

    def status(self, now, playing):
        found = self.release if not self.current else None
        show = self.notice or (self.mode != "manual" and self.state in ("available", "ready")
                               and not self.scheduled and self.silent <= now and now - self.ack >= DAY)
        return dict(state=self.state, mode=self.mode, version=self.version(self.digest)[0],
                    available=found.tag if found else "", progress=self.progress,
                    previous=(self.version(self.backup)[0] or "unknown") if self.backup else "",
                    planned="exit" if self.scheduled else "none", confirm=int(self.confirm),
                    size=round(found.size / 1_000_000, 1) if found else "",
                    notes=found.notes if found else "", error=self.error, notice=self.notice,
                    last_check=datetime.fromtimestamp(self.last).strftime("%Y-%m-%d %H:%M") if self.last else "",
                    notify=int(bool(show and not playing and not self.worker)))

    def _discard(self):
        if self.release:
            _safe(self.cache)
            for ext in (".part", ".AppImage", ".zip"):
                (self.cache / (self.release.digest + ext)).unlink(missing_ok=True)
        self.progress, self.staged = 0, ""
        self.paused = self.scheduled = self.resume = False

    def _start(self, task):
        self.task, self.error = task, ""
        found, etag = self.release, self.etag
        stop = self.stop = threading.Event()

        def run():
            try:
                if task == "checking":
                    result = github.latest(self.key, etag)
                else:
                    _safe(self.cache)
                    self.cache.mkdir(mode=0o700, parents=True, exist_ok=True)
                    with _lock(self.cache / "transfer.lock"):
                        github.download(found, self.cache, lambda n: self.events.put(("progress", n)), stop.is_set)
                        result = github.verify_staged(found, self.cache)
                self.events.put(("done", result))
            except Exception as exc:
                self.events.put(("error", exc))

        self.worker = threading.Thread(target=run, daemon=True, name=self.key + "-" + task)
        self.worker.start()

    def _complete(self, event, result, now):
        self.worker = None
        if self.stop.is_set():
            if self.task == "downloading" and not self.resume and not self.paused:
                self._discard()
        elif event == "error":
            self.error = _problem(result)
            self.limited = getattr(result, "retry_after", 0)
            self.retry = max(now + 1800, self.limited)
            self.resume = False
        elif self.task == "checking":
            release, etag = result
            if release and release != self.release:
                # GitHub allows replacing an asset without changing its tag.
                # A later automatic poll must not silently approve the replacement.
                if self.release and self.release.tag == release.tag:
                    self.review_tag = release.tag
                elif release.tag != self.review_tag:
                    self.review_tag = ""
                self._discard()
                self.skip = ""
            if release:
                self.release = release
            if not self.release:
                raise ValueError("Missing cached release")
            self.etag, self.last, self.retry, self.limited = etag, now, 0, 0
            if self.current:
                self.receipts[self.digest] = self.release
            elif self.rejected == self.release.digest:
                self.skip = self.release.digest
            self.resume = self.automatic
        else:
            self.resume = False
            if result == self.digest:
                self.receipts[self.digest] = self.release
                self._discard()
            elif result == self.rejected:
                self.skip = self.release.digest
                self._discard()
            else:
                self.staged = result
                self.scheduled = self.mode == "automatic" and self.automatic
        self.save()

    def tick(self, active, now):
        while self.worker:
            try:
                event, result = self.events.get_nowait()
            except queue.Empty:
                return
            if event == "progress":
                self.progress = result
            else:
                self._complete(event, result, now)
        if not active or self.blocked or self.staged or self.request or now < self.retry:
            return
        if self.resume:
            self._start("downloading")
        elif (self.mode != "manual" and not self.paused
              and (not self.last or self.last > now or now - self.last >= DAY)):
            self._start("checking")

    def command(self, action, mode="", *, batch=False):
        if self.blocked or self.request:
            return False
        now = int(time.time())
        if action == "ack":
            self.notice = ""
            self.ack = now
        elif action == "mode" and mode in MODES:
            _save(self.preference, {"mode": mode})
            self.mode = mode
            self.scheduled = False
            if mode == "manual" or (mode == "notify" and self.resume):
                self.stop.set()
                if self.resume:
                    self.paused, self.resume = True, False
            if self.automatic and not self.worker:
                if self.staged:
                    self.scheduled = mode == "automatic"
                else:
                    self.resume = True
        elif action == "check" and not self.worker and not self.staged and not self.paused:
            if now < self.limited:
                return False
            self.resume = False
            self._start("checking")
            return True
        elif (action == "fetch" and not self.worker and self.release and not self.current
              and not self.staged and not (batch and (self.skip or self.confirm or self.error))):
            if now < self.limited:
                return False
            if self.skip:
                self.rejected = ""
                self.silent = now + DAY
            self.paused, self.resume, self.skip = False, True, ""
            self.progress, self.retry = 0, 0
            self.save()
            self._start("downloading")
            return True
        elif action == "pause" and self.resume:
            self.stop.set()
            self.paused, self.resume = True, False
        elif action in ("cancel", "skip", "later") and self.release and not self.current:
            self.notice = self.error = ""
            self.scheduled = self.resume = False
            self.silent = now + DAY
            if action != "later":
                self.stop.set()
                self.skip = self.release.digest if action == "skip" else ""
                self.paused = False
                if not self.worker:
                    self._discard()
        elif action == "exit" and self.staged and not self.worker:
            self.scheduled, self.error = True, ""
            try:
                self.save()
            except (OSError, ValueError):
                self.scheduled = False
                raise
            return True
        elif action == "restart" and self.staged and not self.worker:
            self.request = "install"
            return True
        elif action == "restore" and self.backup and not self.worker:
            self.request = "restore"
            return True
        else:
            return False
        self.save()
        return True

    def apply(self, config_path):
        """Called only after the frontend has released all read-only mounts."""
        if config_path is not None and configured(load_config(config_path), self.key) != self.target:
            raise ValueError("Selected emulator changed")
        if self.request == "restore":
            old = self.receipts.get(self.digest)
            files.restore(self.paths, self.key, self.target, self.digest)
            self.rejected = self.digest
            self.digest, self.backup = self.backup, ""
            self.notice = "rollback"
            if old:
                self.release, self.etag = old, ""
            if self.release:
                self.skip = self.release.digest
        else:
            try:
                github.verify_current(self.release)
                digest = github.verify_staged(self.release, self.cache)
                if digest != self.staged:
                    raise ValueError("Staged image changed")
            except (ValueError, FileNotFoundError):
                self.review_tag = self.release.tag
                self._discard()
                self.release = None
                self.etag = ""
                self.last = 0
                self.retry = int(time.time()) + 1800
                raise
            self.receipts[digest] = self.release
            self.save()
            files.install(self.paths, self.key, self.target, self.candidate, self.digest, digest)
            self.rejected = ""
            self.backup, self.digest = self.digest, digest
            self.notice = "installed"
        self.error = ""
        self.scheduled = False
        self.staged = ""
        self.save()
        self._discard()


class EmulatorUpdates:
    def __init__(self, paths, config, config_path, lifecycle):
        if any(root.status.startswith("OVERLAPS") for root in paths.validate_collection_roots()):
            raise ValueError("Emulator updates would overlap game or BIOS files")
        self.items = {name: Emulator(paths, config, key) for name, key in KEYS.items()}
        self.config_path, self.lifecycle = config_path, lifecycle

    def status(self, playing):
        out = {"emulator_auto": int(any(e.mode != "manual" and not e.blocked for e in self.items.values()))}
        for name, item in self.items.items():
            for field, value in item.status(int(time.time()), playing).items():
                out[f"{name}_{field}"] = value
        return out

    def command(self, action, value):
        action = action.removeprefix("emu-")
        if value == "all" and action in ("check", "fetch"):
            results = [item.command(action, batch=True) for item in self.items.values()]
            if any(results):
                return
        else:
            name, sep, mode = value.partition("-")
            if (name in self.items and (bool(sep) == (action == "mode"))
                    and self.items[name].command(action, mode)):
                return
        raise ValueError("Unavailable emulator update action")

    def tick(self, active):
        for item in self.items.values():
            try:
                item.tick(active, int(time.time()))
            except (ValueError, OSError, files.InstallError):
                item.error = "storage"
                item.retry = int(time.time()) + 1800
                item.resume = item.scheduled = False

    def interrupt(self):
        for item in self.items.values():
            if item.worker:
                item.stop.set()

    def finish(self, quitting, playing):
        self.interrupt()
        for item in self.items.values():
            if item.worker:
                item.worker.join(.3)
            if not self.lifecycle.closed or playing or item.worker:
                continue
            if not (item.request or (quitting and item.scheduled)):
                continue
            self.lifecycle.reopen |= bool(item.request)
            try:
                item.apply(self.config_path)
            except (ValueError, OSError, github.NetworkError, files.InstallError, imports.ImportError) as exc:
                item.error = _problem(exc)
                item.notice = "deferred" if item.error in ("network", "busy") else "failed"
                item.scheduled = False
                try:
                    item.save()
                except (OSError, ValueError):
                    pass
