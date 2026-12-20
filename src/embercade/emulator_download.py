"""On-demand GitHub downloads for setup. No activation or persistent updater state."""
from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
from typing import Callable

from embercade import emulator_release as github


def query(key: str, interrupted: Callable[[], bool] = lambda: False) -> github.Release:
    """Look up one approved Linux asset for display before confirmation."""
    github._check(interrupted)
    release, _ = github.latest(key)
    github._check(interrupted)
    if release is None or release.key != key:
        raise ValueError("Missing or unexpected emulator release")
    return release


def stage(release: github.Release, folder: Path, progress: Callable[[int], None],
          interrupted: Callable[[], bool]) -> Path:
    """Download a confirmed release into the caller's temporary session folder.

    The shared downloader rechecks the pinned GitHub asset, size, SHA-256 and
    embedded identity. Progress counts asset bytes, including for ZIP files.
    Keep the ZIP beside the image for verify_staged() at install time.
    """
    github._check(interrupted)
    github._prepare(folder)
    # Each attempt owns only its own files. A cancelled retry must not remove
    # an earlier selection or a resumable background update.
    attempt = Path(tempfile.mkdtemp(dir=folder))
    try:
        image = github.download(release, attempt, progress, interrupted, byte_progress=True)
        github._check(interrupted)
        return image
    except BaseException:
        shutil.rmtree(attempt)
        raise
