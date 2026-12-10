"""Compile and run the publication regression fixture against this build's ES source."""
from pathlib import Path
import errno
import os
import shlex
import struct
import subprocess
import sys
import tempfile
import zipfile


def section(source, first, after):
    start = source.index(first)
    return source[start:source.index(after, start)]


def main(source_root):
    http = (source_root / "es-core/src/HttpReq.cpp").read_text()
    api = (source_root / "es-app/src/ApiSystem.cpp").read_text()
    before_add = http.split("//add the handle to our multi", 1)[0]
    init = before_add[before_add.rindex("if (!mFilePath.empty())"):]
    result = http.split("if (!req->mFilePath.empty())", 1)[1]
    close = section(http, "void HttpReq::closeStream()", "HttpReq::~HttpReq()")
    zip_code = (source_root / "es-core/src/utils/ZipFile.cpp").read_text()
    pugixml = source_root / "external/pugixml/src"
    parser_code = section(api, "static bool validThemeDocument", "static bool usableStagedTheme")
    parser_code = '#include <pugixml.hpp>\n' + parser_code
    deps = os.environ.get("EMBERCADE_TEST_DEPS")
    includes = ["-I", str(pugixml)]
    if deps:
        includes += ["-I", str(Path(deps) / "include/pugixml/src"), "-L", str(Path(deps) / "lib")]
    includes += shlex.split(os.environ.get("CPPFLAGS", ""))
    parser_link = ([str(pugixml / "pugixml.cpp")] if (pugixml / "pugixml.cpp").is_file()
                   else shlex.split(os.environ.get("EMBERCADE_TEST_PUGI_LIB", "-lpugixml")))
    snippets = {
        "// THEME_VALIDATION": parser_code + section(api, "static bool usableStagedTheme",
                                                      "std::pair<std::string, int> ApiSystem::installBatoceraTheme"),
        "// THEME_EXTRACT": section(zip_code, "bool ZipFile::extractTheme", "struct OpaqueWrapper"),
        "// MEDIA_OPEN": init,
        "// MEDIA_CLOSE": close.replace("HttpReq::", "Request::"),
        "// MEDIA_COMMIT": section(result, "{", "\n\t\t\t\t\t\telse"),
        "// MEDIA_CLEANUP": section(http.split("HttpReq::~HttpReq()", 1)[1],
                                    "if (!mTempStreamPath.empty())", "if(mHandle)"),
        "// THEME_INSTALL": section(api, "std::pair<std::string, int> ApiSystem::installBatoceraTheme",
                                   "std::pair<std::string, int> ApiSystem::uninstallBatoceraTheme"),
    }
    fixture = Path(__file__).with_name("frontend_publication.cpp.in").read_text()
    for marker, snippet in snippets.items():
        if fixture.count(marker) != 1:
            raise ValueError(marker)
        fixture = fixture.replace(marker, snippet)
    with tempfile.TemporaryDirectory(prefix="embercade-publication-") as directory:
        work = Path(directory)
        src = work / "publication.cpp"
        src.write_text(fixture)
        for name in ("finished", "missing", "partial"):
            archive = work / (name + ".zip")
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as fixture_zip:
                fixture_zip.writestr("repo-main/member", name)
                if name != "missing":
                    fixture_zip.writestr("repo-main/theme.xml",
                                         "<theme><formatVersion>6</formatVersion></theme>")
            if name == "partial":
                # A damaged member in transit. The central directory still opens.
                data = archive.read_bytes()
                archive.write_bytes(data.replace(b"<theme>", b"<Theme>", 1))
        compiler = shlex.split(os.environ.get("CXX", "c++"))
        subprocess.run([*compiler, "-std=c++17", "-pthread", "-I" + str(source_root / "es-core/src"),
                        "-I" + str(source_root / "es-core/src/utils"), *includes, str(src),
                        *shlex.split(os.environ.get("LDFLAGS", "")), *parser_link, "-o", "check"],
                       cwd=work, check=True)
        cover = work / "cover"
        cover.touch(mode=0o640)
        # Linux POSIX ACL xattr, owner rw, named user r, group r, mask r, other -.
        entries = [(1, 6, 0xffffffff), (2, 4, os.getuid()), (4, 4, 0xffffffff),
                   (16, 4, 0xffffffff), (32, 0, 0xffffffff)]
        acl = struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *entry) for entry in entries)
        try:
            os.setxattr(cover, "system.posix_acl_access", acl)
        except OSError as error:
            if error.errno != errno.ENOTSUP:
                raise
            print("Fixture filesystem without POSIX ACL support.", flush=True)
            acl = None
        for directory in ("normal", "shared"):
            (work / directory).mkdir()
        if acl:
            os.setxattr(work / "shared", "system.posix_acl_default", acl)
        subprocess.run(["./check"], cwd=work, check=True, timeout=20, umask=0o022)
        for directory in ("normal", "shared"):
            reference = work / directory / "reference"
            candidate = work / directory / "fresh"
            if reference.stat().st_mode != candidate.stat().st_mode:
                raise AssertionError(f"{directory}: new media mode differs from normal creation")
            if directory == "shared" and acl:
                key = "system.posix_acl_access"
                if os.getxattr(reference, key) != os.getxattr(candidate, key):
                    raise AssertionError("new media did not inherit the directory ACL")
        if acl is not None and os.getxattr(cover, "system.posix_acl_access") != acl:
            raise AssertionError("media replacement lost the previous access ACL")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
