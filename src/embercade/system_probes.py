"""Read-only session and graphics checks shared by the system check screens."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import cached_property
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess
from typing import NamedTuple

from embercade.host_requirements import read_os_release
from embercade.provider_runner import probe_host_child
from embercade.update_starter import managed_version
from embercade.version import __version__


class Check(NamedTuple):
    state: str
    label: str
    detail: str
    advice: str = ""
    action: str = ""


class _Device(NamedTuple):
    name: str
    version: str
    driver: str
    software: bool


def _software(name: str) -> bool:
    return any(s in name.casefold() for s in ("llvmpipe", "lavapipe", "softpipe", "swrast",
                                               "software rasterizer", "swiftshader"))


def _vulkan_devices(output: str) -> tuple[_Device, ...]:
    # The instance version alone does not demonstrate a usable device.
    devices = []
    for block in re.split(r"(?m)^[ \t]*GPU\d+:[ \t]*$", output)[1:]:
        data = dict(re.findall(r"(?m)^[ \t]*(\w+)[ \t]*=[ \t]*([^\n]+)", block))
        name = data.get("deviceName", "").strip()
        version = data.get("apiVersion", "").strip()
        if not name or not re.fullmatch(r"\d+\.\d+(?:\.\d+)?", version):
            continue
        driver = " · ".join(filter(None, (data.get("driverName"), data.get("driverInfo") or
                                          data.get("driverVersion"))))
        software = _software(name) or data.get("deviceType", "").strip().endswith("_CPU")
        devices.append(_Device(name, version, driver, software))
    return tuple(devices)


def _gl_devices(output: str) -> tuple[_Device, ...]:
    # glxinfo -B uses "renderer string", eglinfo -B uses "core profile renderer".
    name = re.search(r"(?m)^OpenGL (?:core profile )?renderer(?: string)?: (.+)$", output)
    version = re.search(r"(?m)^OpenGL (?:core profile )?version(?: string)?: (\d+\.\d+[.\d]*)(.*)$", output)
    if not name or not version:
        return ()
    device = name[1].strip()
    driver = re.sub(r"^\s*\((?:Core|Compatibility) Profile\)", "", version[2]).strip()
    return (_Device(device, version[1], driver, _software(device)),) if device else ()


def _controller_counts() -> tuple[int, int] | None:
    """Count udev gamepad interfaces without opening input devices or changing SDL state."""
    try:
        import pyudev

        if not os.access("/dev/input", os.R_OK | os.X_OK) or not Path("/run/udev/data").is_dir():
            return None
        devices = [d.device_node for d in pyudev.Context().list_devices(subsystem="input")
                   if d.device_node and d.device_node.startswith("/dev/input/event")
                   and d.properties.get("ID_INPUT_JOYSTICK") == "1"]
        return len(devices), sum(os.access(node, os.R_OK | os.W_OK) for node in devices)
    except (ImportError, OSError, ValueError):
        return None


def _starter_status(environment: Mapping[str, str]) -> str:
    # Production remaps HOME and XDG. Only the supervisor outside the frontend
    # can check the original receipt and the current session's transaction.
    endpoint = environment.get("EMBERCADE_UPDATE_SOCKET")
    if endpoint:
        try:
            with socket.socket(socket.AF_UNIX) as connection:
                connection.settimeout(1)
                connection.connect(endpoint)
                connection.sendall(b"status\n")
                with connection.makefile("rb") as stream:
                    response = stream.read(16384)
            if response.startswith(b"OK\n") and response.endswith(b"\n"):
                data = dict(row.split(b"\t", 1) for row in response.splitlines()[1:] if b"\t" in row)
                if data.get(b"version") == __version__.encode():
                    if data.get(b"managed") == b"1":
                        return "managed"
                    if data.get(b"managed") == b"0":
                        return "direct" if environment.get("APPIMAGE") else "native"
        except (OSError, ValueError):
            pass
        return "unknown"
    if environment.get("EMBERCADE_PREFIX") == "/app":
        return "unknown"
    if not environment.get("APPIMAGE"):
        return "native"
    return "managed" if managed_version(environment) == __version__ else "direct"


class EnvironmentChecks:
    """One instance per scan. Probes and failures are never cached across scans."""

    def __init__(self, environment: Mapping[str, str], translate: Callable[[str, str], str]):
        self.env = environment
        self.tr = translate

    @cached_property
    def host_child(self) -> Check:
        tr = self.tr
        label = tr("AppImage launch", "AppImage-Start")
        status = probe_host_child(self.env)
        if status == "ready":
            return Check("good", label, tr("Launcher and user service ready", "Starter und Benutzerdienst bereit"))
        if status == "outside":
            return Check("unknown", label, tr("Outside a frontend session", "Außerhalb der Spieloberfläche"),
                         tr("Run this check in Embercade.", "Starte diese Prüfung in Embercade."))
        if status == "runner":
            return Check("bad", label, tr("Embercade launcher unavailable", "Embercade-Starter nicht verfügbar"),
                         tr("Check your Embercade installation.", "Prüfe deine Embercade-Installation."))
        if status in ("missing", "options"):
            detail = (tr("systemd-run unavailable", "systemd-run nicht verfügbar") if status == "missing" else
                      tr("systemd-run lacks a required option", "systemd-run unterstützt eine nötige Option nicht"))
            return Check("bad", label, detail, tr("Check the systemd installation.", "Prüfe die systemd-Installation."))
        if status == "session":
            return Check("bad", label, tr("User service unreachable", "Benutzerdienst nicht erreichbar"),
                         tr("Check the systemd user session and sign in again.",
                            "Prüfe die systemd-Benutzersitzung und melde dich erneut an."))
        return Check("unknown" if status == "timeout" else "bad", label,
                     tr("Check timed out", "Zeitüberschreitung") if status == "timeout" else
                     tr("Launcher self-test failed", "Selbsttest des Starters fehlgeschlagen"),
                     tr("Retry in your desktop session.", "Prüfe erneut in deiner Desktop-Sitzung."))

    def _graphics(self, label: str, tool: str, *args: str) -> tuple[Check, tuple[_Device, ...]]:
        tr = self.tr
        binary = shutil.which(tool, path=self.env.get("PATH"))
        if not binary:
            return Check("unknown", label, tr(f"{tool} not found", f"{tool} nicht gefunden"),
                         tr("The test utility is optional.", "Das Prüfprogramm ist optional.")), ()
        # Leave device selection, session sockets and driver overrides intact.
        env = dict(self.env, LC_ALL="C", MESA_SHADER_CACHE_DISABLE="true", __GL_SHADER_DISK_CACHE="0")
        try:
            result = subprocess.run([binary, *args], env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
                                    text=True, errors="replace", timeout=4)
        except subprocess.TimeoutExpired:
            return Check("unknown", label, tr("Check timed out", "Zeitüberschreitung")), ()
        except OSError:
            return Check("unknown", label, tr("Cannot run check", "Prüfprogramm nicht ausführbar")), ()
        parse = _vulkan_devices if label == "Vulkan" else _gl_devices
        devices = parse(result.stdout) if result.returncode == 0 else ()
        if not devices:
            return Check("unknown", label, tr("No device confirmed", "Kein Gerät bestätigt"),
                         tr("Check the graphics driver and display session.",
                            "Prüfe Grafiktreiber und Bildschirmsitzung.")), ()
        hardware = [d for d in devices if not d.software]
        if not hardware:
            return Check("info", label, tr("Software rendering only", "Nur Software-Rendering"),
                         tr("Check hardware acceleration.", "Prüfe die Hardwarebeschleunigung.")), devices
        return Check("good", label, ", ".join(dict.fromkeys(d.version for d in hardware))), devices

    @cached_property
    def vulkan(self) -> tuple[Check, tuple[_Device, ...]]:
        return self._graphics("Vulkan", "vulkaninfo", "--summary")

    @cached_property
    def opengl(self) -> tuple[Check, tuple[_Device, ...]]:
        if self.env.get("DISPLAY"):
            if shutil.which("glxinfo", path=self.env.get("PATH")):
                return self._graphics("OpenGL", "glxinfo", "-B")
            if not self.env.get("WAYLAND_DISPLAY"):
                return self._graphics("OpenGL", "eglinfo", "-B", "-p", "x11")
        if self.env.get("WAYLAND_DISPLAY"):
            return self._graphics("OpenGL", "eglinfo", "-B", "-p", "wayland")
        return Check("unknown", "OpenGL", self.tr("No graphical session", "Keine grafische Sitzung")), ()

    @cached_property
    def controllers(self) -> Check:
        tr = self.tr
        counts = _controller_counts()
        if counts is None:
            return Check("unknown", "Controller", tr("Input data unavailable", "Eingabedaten nicht verfügbar"))
        total, accessible = counts
        if not total:
            return Check("info", "Controller", tr("No gamepad detected", "Kein Gamepad erkannt"),
                         tr("Connect a controller and check again.", "Verbinde einen Controller und prüfe erneut."))
        return Check("good" if accessible == total else "info", "Controller",
                     tr(f"{accessible} of {total} gamepad inputs accessible",
                        f"{accessible} von {total} Gamepad-Eingängen zugänglich"),
                     "" if accessible == total else tr("Check device permissions.", "Prüfe die Geräteberechtigungen."))

    @cached_property
    def starter(self) -> Check:
        tr = self.tr
        label = tr("Update launcher", "Update-Starter")
        status = _starter_status(self.env)
        if status == "managed":
            return Check("good", label, tr("Active", "Aktiv"))
        if status == "native":
            return Check("info", label, tr("No AppImage session", "Keine AppImage-Sitzung"))
        if status == "direct":
            return Check("info", label, tr("Inactive in this session", "In dieser Sitzung nicht aktiv"),
                         tr("Open Embercade via its installed launcher.",
                            "Öffne Embercade über den installierten Starter."))
        return Check("unknown", label, tr("Status unavailable", "Status nicht verfügbar"))

    def information(self) -> tuple[Check, ...]:
        tr = self.tr
        distro = read_os_release()
        session_type = self.env.get("XDG_SESSION_TYPE", "").lower()
        wayland = self.env.get("WAYLAND_DISPLAY") or session_type == "wayland"
        x11 = self.env.get("DISPLAY") or session_type == "x11"
        session = " + ".join(name for present, name in ((wayland, "Wayland"), (x11, "X11")) if present)
        gamescope = self.env.get("GAMESCOPE_WAYLAND_DISPLAY")
        missing = tr("Not detected", "Nicht erkannt")
        rows = [
            Check("good", "Embercade", __version__),
            Check("good" if distro.distro_id != "unknown" else "unknown", "Distribution",
                  distro.name if distro.distro_id != "unknown" else missing),
            Check("good", "Python", platform.python_version()),
            Check("good" if session else "unknown", tr("Session", "Sitzung"), session or missing),
            Check("good" if gamescope else "info", "Gamescope", tr("Detected", "Erkannt") if gamescope else missing),
            self.vulkan[0], self.opengl[0],
        ]
        for label, devices in (("Vulkan", self.vulkan[1]), ("OpenGL", self.opengl[1])):
            for index, device in enumerate(devices, 1):
                source = f"{label} {index}" if len(devices) > 1 else label
                rows.append(Check("info" if device.software else "good", f"GPU · {source}", device.name))
                rows.append(Check("good" if device.driver else "unknown",
                                  tr("Driver", "Treiber") + " · " + source, device.driver or missing))
        if not self.vulkan[1] and not self.opengl[1]:
            rows.append(Check("unknown", tr("GPU and driver", "GPU und Treiber"), missing))
        return (*rows, self.controllers, self.starter)
