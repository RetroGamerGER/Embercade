"""Optional system packages for the guided setup. No downloads or authentication in preview."""
from __future__ import annotations

from dataclasses import replace
import os
import subprocess

from embercade import host_requirements as host
from embercade.host_platform import read_os_release
from embercade.launcher import SUPPORTED_LAUNCH_SYSTEMS, system_provider


_PKEXEC = "/usr/bin/pkexec"
_PACMAN = "/usr/bin/pacman"
_ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}
_REQUIREMENTS = tuple(item for item in host.HOST_REQUIREMENTS
                      if item.required or item.key == "appimage-reader") + (
    host.XENIA_SCOPE_REQUIREMENT, host.XENIA_FUSE_REQUIREMENT,
    host.XRANDR_REQUIREMENT, host.KSCREEN_REQUIREMENT,
)
# The chosen candidate, including any fallback, must be in the local
# repository database. No names from a game, share or configuration are used.
_CANDIDATES = {name: item for item in _REQUIREMENTS for name in (item.package, item.aur_package) if name}


def _query(option, package):
    try:
        return subprocess.run(
            [_PACMAN, option, "--", package], env=_ENV, cwd="/", stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=5,
        ).returncode
    except (OSError, subprocess.TimeoutExpired):
        return None


def _missing(requirement):
    # Avoid proposing an upgrade or replacing an installed alternate build
    # when a missing binary was caused by an override or a broken installation.
    return all(_query("-Q", name) == 1 for name in (requirement.package, requirement.aur_package) if name)


class _Repository:
    """The bootstrap planner's repository interface, with fixed tool paths."""

    @staticmethod
    def is_available():
        return all(os.path.isfile(path) and os.access(path, os.X_OK) for path in (_PACMAN, _PKEXEC))

    @staticmethod
    def available(package):
        return package in _CANDIDATES and _query("-Si", package) == 0


def recommendations(assessment: host.HostAssessment) -> tuple[str, ...]:
    """Probe only missing requirements for supported systems actually in the library."""
    systems = SUPPORTED_LAUNCH_SYSTEMS.intersection(assessment.active_systems)
    if not systems or not assessment.distro.supports_automatic_install or not _Repository.is_available():
        return ()
    programs = {system_provider(system) for system in systems}
    if assessment.active_emulators:
        programs.intersection_update(assessment.active_emulators)
    selected = []
    for status in assessment.requirements:
        item = status.requirement
        if status.installed or item not in _REQUIREMENTS:
            continue
        if item.emulator and item.emulator not in programs:
            continue
        if item.key == "appimage-reader" and systems.isdisjoint({"ps4", "xbox360"}):
            continue
        if item in (host.XENIA_SCOPE_REQUIREMENT, host.XENIA_FUSE_REQUIREMENT) and "xbox360" not in systems:
            continue
        if _missing(item):
            selected.append(status)
    narrowed = replace(assessment, requirements=tuple(selected), cores=())
    return host.create_bootstrap_plan(narrowed, pacman=_Repository()).packages


def install(packages: tuple[str, ...]) -> int:
    """After explicit UI approval, recheck and execute only that exact list once."""
    if (type(packages) is not tuple
            or any(type(name) is not str or name not in _CANDIDATES for name in packages)
            or len({_CANDIDATES[name].key for name in packages}) != len(packages)):
        return 2
    if not packages:
        return 0
    if not read_os_release().supports_automatic_install or not _Repository.is_available():
        return 2
    if any(not _missing(_CANDIDATES[name]) or not _Repository.available(name) for name in packages):
        return 2
    # No shell, external helper, terminal password prompt, DB refresh or
    # cancellation timeout. Wait for the package manager and its hooks.
    env = dict(_ENV)
    for key in ("DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "XAUTHORITY"):
        if key in os.environ:
            env[key] = os.environ[key]
    command = [_PKEXEC, "--disable-internal-agent", _PACMAN, "-S", "--needed", "--noconfirm", "--", *packages]
    try:
        return subprocess.run(command, env=env, cwd="/", stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False).returncode
    except OSError:
        return 127
