"""Common Xbox 360 user content, provider-specific program settings."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import re
import tomllib

from embercade.i18n import Translator, system_language
from embercade.paths import EmbercadePaths
from embercade.setup_flow import SetupError, write_config_atomic


XENIA_DIRS = {"xenia-edge": "Xenia", "xenia-canary": "XeniaCanary"}


class XeniaError(ValueError):
    """The selected profile cannot safely open the shared Xbox 360 store."""


def _read_options(path: Path) -> dict:
    if path.is_symlink() or (path.exists() and (
            not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > 4 * 1024**2)):
        raise ValueError("Unsafe Xenia configuration")
    if not path.exists():
        return {}
    with path.open("rb") as stream:
        return tomllib.load(stream)


def _has_users(root: Path) -> bool:
    """Ignore empty folders, caches and public DLC. Never follow a legacy link."""
    if root.is_symlink() or (root.exists() and not root.is_dir()):
        raise ValueError("Unsafe Xenia content path")
    if not root.is_dir():
        return False
    for user in root.iterdir():
        if not re.fullmatch(r"[a-fA-F0-9]{16}", user.name) or not int(user.name, 16):
            continue
        if user.is_symlink() or not user.is_dir():
            return True
        for title in user.iterdir():
            if title.is_symlink() or (title.is_dir() and any(title.iterdir())):
                return True
    return False


def prepare_profile(paths: EmbercadePaths, provider: str, environment: Mapping[str, str]) -> None:
    """Prepare a real session after backup, under the exclusive Xbox 360 lock.

    Edge and Canary discover users and saved games by XUID under content_root.
    On first use, retain the previous program's login choices, without copying
    games or graphics settings. Both programs own their own settings thereafter.
    """
    if provider not in XENIA_DIRS:
        raise ValueError("Unknown Xenia provider")
    tr = Translator(system_language(environment))
    shared = paths.saves / "xbox360"
    work = paths.emulator_configs / XENIA_DIRS[provider]
    cache = paths.cache / provider
    destination = work / f"{provider}.config.toml"
    try:
        paths.validate_application_boundary(environment, targets=(work, shared, cache))
        if any(root.status.startswith("OVERLAPS") for root in paths.validate_collection_roots()):
            raise ValueError("Overlapping collection")
        for directory in (shared, cache, *(paths.emulator_configs / name for name in XENIA_DIRS.values())):
            if any(p.is_symlink() for p in (directory, *directory.parents)):
                raise ValueError("Redirected Xenia folder")

        # Existing Edge sessions still use their original store even if
        # an additional copy exists. Never silently pick a new empty profile.
        if provider == "xenia-canary" or not _has_users(shared):
            for folder in XENIA_DIRS.values():
                legacy = paths.emulator_configs / folder / "content"
                if _has_users(legacy):
                    raise XeniaError(tr(
                        "Another Xbox 360 save folder exists in {folder}/content. Back up both folders and check saves/xbox360 before continuing.",
                        folder=folder,
                    ))
        _read_options(destination)
        shared.mkdir(mode=0o700, parents=True, exist_ok=True)
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        work.mkdir(mode=0o700, parents=True, exist_ok=True)
        if destination.exists():
            return

        other = next(key for key in XENIA_DIRS if key != provider)
        source = paths.emulator_configs / XENIA_DIRS[other] / f"{other}.config.toml"
        slots = _read_options(source).get("Profiles", {})
        if not isinstance(slots, dict):
            raise ValueError("Invalid Xenia profile selection")
        lines = []
        for i in range(4):
            key = f"logged_profile_slot_{i}_xuid"
            value = slots.get(key)
            if isinstance(value, str) and re.fullmatch(r"[a-fA-F0-9]{16}", value) and int(value, 16):
                user = shared / value.upper()
                if user.is_dir() and not user.is_symlink():
                    lines.append(f'{key} = "{value}"\n')
        if lines:
            write_config_atomic(destination, "[Profiles]\n" + "".join(lines), expected=None)
    except XeniaError:
        raise
    except (OSError, ValueError, SetupError, RecursionError) as error:
        raise XeniaError(tr(
            "Cannot open the shared Xbox 360 profile. Check the Xenia settings and the saves/xbox360 folder."
        )) from error
