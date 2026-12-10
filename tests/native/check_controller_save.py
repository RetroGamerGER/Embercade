"""Exercise the pinned native input writer and dialog callback with synthetic mappings."""
import os
from pathlib import Path
import shlex
import subprocess
import sys
import struct
import tempfile


def main(source):
    core = source / "es-core/src"
    impl = (core / "InputManager.cpp").read_text()
    method = impl.index("InputManager::writeDeviceConfig(")
    start = impl.rindex("\n", 0, method) + 1
    native = impl[start:impl.index("void InputManager::doOnFinish", method)]
    gui = (core / "guis/GuiInputConfig.cpp").read_text()
    callback = gui.split("std::function<void()> okFunction = ", 1)[1].split(
        "buttons.push_back", 1)[0]
    fixture = Path(__file__).with_name("controller_save.cpp.in").read_text()
    fixture = fixture.replace("// NATIVE_METHOD", native).replace("// GUI_CALLBACK", callback)
    fixture = fixture.replace("RETURN_TYPE", native.split()[0])
    with tempfile.TemporaryDirectory(prefix="embercade-controller-save-") as directory:
        root = Path(directory)
        cpp = root / "test.cpp"
        cpp.write_text(fixture)
        pugi = source / "external/pugixml/src/pugixml.cpp"
        dependency = [str(pugi)] if pugi.exists() else shlex.split(
            os.environ.get("EMBERCADE_TEST_PUGI_LIB", "-lpugixml"))
        shim = root / "pugixml/src"
        shim.mkdir(parents=True)
        (shim / "pugixml.hpp").write_text("#include <pugixml.hpp>\n")
        dep_flags = []
        if os.environ.get("EMBERCADE_TEST_DEPS"):
            deps = Path(os.environ["EMBERCADE_TEST_DEPS"])
            dep_flags = ["-I", str(deps / "include"), "-L", str(deps / "lib")]
        cmd = [*shlex.split(os.environ.get("CXX", "c++")), "-std=c++17",
               *dep_flags, "-I", str(core), "-I", str(source / "external"), "-I", str(root),
               *shlex.split(os.environ.get("CPPFLAGS", "")), str(cpp),
               *shlex.split(os.environ.get("LDFLAGS", "")),
               *dependency, "-Wl,--wrap=fsync", "-o", str(root / "check")]
        subprocess.run(cmd, check=True)
        failures = []
        for case in ("merge", "malformed", "sidecar", "concurrent", "permissions", "readonly", "ioerror"):
            folder = root / case
            folder.mkdir()
            profile = folder / "es_input.cfg"
            acl = None
            if case in ("permissions", "readonly"):
                profile.write_text("<inputList/>")
            if case == "permissions":
                # Linux POSIX ACL with a named, read-only user.
                entries = [(1, 6, -1), (2, 4, os.getuid()), (4, 0, -1), (16, 4, -1), (32, 0, -1)]
                acl = struct.pack("<I", 2) + b"".join(
                    struct.pack("<HHi", *entry) for entry in entries)
                os.setxattr(profile, "system.posix_acl_access", acl)
            if case == "readonly":
                profile.chmod(0o400)
                if os.access(profile, os.W_OK):
                    continue  # A privileged process still has write access.
            result = subprocess.run([str(root / "check"), case], cwd=folder, timeout=10)
            if result.returncode:
                failures.append(case)
            elif acl is not None and os.getxattr(profile, "system.posix_acl_access") != acl:
                failures.append(case)
        if failures:
            raise RuntimeError(f"Failed controller save cases: {', '.join(failures)}")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
