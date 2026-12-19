"""Update policy shared by first run and the running desktop frontend."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Mapping

from embercade.update_starter import _safe, _write_json
from embercade.paths import EmbercadePaths


CHOICES = {
    "interval": ("manual", "startup", "daily", "weekly"),
    "download": ("ask", "auto"),
    "install": ("ask", "exit", "startup"),
}
_PRESETS = {
    "notify": ("daily", "ask", "ask"),
    "download": ("daily", "auto", "ask"),
    "automatic": ("daily", "auto", "exit"),
    "manual": ("manual", "ask", "ask"),
}


def preset(name: str) -> dict[str, str]:
    return dict(zip(CHOICES, _PRESETS[name], strict=True))


def preference_path(env: Mapping[str, str] | None = None) -> Path:
    return EmbercadePaths.from_environment(env).config / "update-preferences.json"


def _valid(data: object) -> bool:
    return (isinstance(data, dict) and data.keys() == CHOICES.keys()
            and all(data[key] in choices for key, choices in CHOICES.items()))


def load_preferences(env: Mapping[str, str] | None = None) -> dict[str, str]:
    path = preference_path(env)
    try:
        _safe(path)
        if path.stat().st_size <= 1024 and path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if _valid(data):
                return data
    except FileNotFoundError:
        return preset("notify")
    except (OSError, ValueError):
        pass
    # A broken policy must never silently turn networking or installation on.
    return preset("manual")


def save_preferences(values: Mapping[str, str], env: Mapping[str, str] | None = None) -> None:
    data = dict(values)
    if not _valid(data):
        raise ValueError("Invalid Embercade update preferences")
    path = preference_path(env)
    EmbercadePaths.from_environment(env).validate_application_boundary(
        os.environ if env is None else env, targets=(path,))
    _safe(path)
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    _write_json(path, data)
