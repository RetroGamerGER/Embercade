"""Read the host distribution independently of package and emulator probes."""
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class DistroInfo:
    distro_id: str
    name: str
    id_like: tuple[str, ...]

    @property
    def supports_automatic_install(self) -> bool:
        return self.distro_id == "arch" or "arch" in self.id_like


def read_os_release(path: Path = Path("/etc/os-release")) -> DistroInfo:
    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return DistroInfo("unknown", "Unknown Linux", ())
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        values[key] = value
    distro_id = values.get("ID", "unknown").casefold()
    return DistroInfo(
        distro_id,
        values.get("PRETTY_NAME", values.get("NAME", distro_id)),
        tuple(value.casefold() for value in values.get("ID_LIKE", "").split()),
    )
