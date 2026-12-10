"""Run ImageDownloadHandle with native image/XML parsers and a local transport double."""
import base64
import os
from pathlib import Path
import shlex
import struct
import subprocess
import sys
import tempfile
import zlib


def png_fixture():
    def chunk(kind, data):
        crc = zlib.crc32(kind + data)
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    pixels = (b"\x00" + b"\xff\x80\x00" * 4) * 4
    header = struct.pack(">2I5B", 4, 4, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")


def pdf_fixture():
    objects = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
               b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 100 100]>>"]
    data = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(data)
    data.extend(b"xref\n0 4\n0000000000 65535 f \n")
    for offset in offsets:
        data.extend(f"{offset:010} 00000 n \n".encode())
    data.extend(f"trailer\n<</Root 1 0 R/Size 4>>\nstartxref\n{xref}\n%%EOF\n".encode())
    return data


def main(root, freeimage, deps):
    native = root / "es-app/src/scrapers"
    header = (native / "Scraper.h").read_text()
    code = (native / "Scraper.cpp").read_text()
    declaration = header[header.index("class ImageDownloadHandle :"):].split("\n};", 1)[0] + "\n};"
    start = code.find("static bool prepareScrapedMedia(")
    if start < 0:
        start = code.index("ImageDownloadHandle::ImageDownloadHandle(")
    methods = code[start:code.index("std::string Scraper::getSaveAsPath", start)]
    fixture = Path(__file__).with_name("scraper_publication.cpp.in").read_text()
    fixture = fixture.replace("// NATIVE_CLASS", declaration).replace("// NATIVE_METHODS", methods)
    resolver = header.split("class MDResolveHandle : ", 1)[1].split("\nclass Scraper\n", 1)[0]
    fixture = fixture.replace("// NATIVE_RESOLVER_CLASS", "class MDResolveHandle : " + resolver)
    resolver_methods = code[code.index("MDResolveHandle::MDResolveHandle("):start]
    fixture = fixture.replace("// NATIVE_RESOLVER_METHODS", resolver_methods)
    # Exercise both the original constructor and the revised one with the same cases.
    constructor = declaration.split("ImageDownloadHandle(", 1)[1].split(");", 1)[0]
    extra = ", kind" if "MetaDataId" in constructor else ""
    if "bool" in constructor:
        extra += ", overwrite"
    fixture = fixture.replace("MEDIA_KIND_ARG", extra)

    # Single-frame 16x16 MPEG-4 fixture generated with ffmpeg's color source.
    movie = base64.b64decode(MOVIE)
    with tempfile.TemporaryDirectory(prefix="embercade-scraper-") as folder:
        work = Path(folder)
        src = work / "fixture.cpp"
        src.write_text(fixture)
        pugi = root / "external/pugixml/src"
        link = ([str(pugi / "pugixml.cpp")] if (pugi / "pugixml.cpp").is_file()
                else shlex.split(os.environ.get("EMBERCADE_TEST_PUGI_LIB", "-lpugixml")))
        compiler = shlex.split(os.environ.get("CXX", "c++"))
        args = [*compiler, "-std=c++17", "-I", str(root / "es-core/src"),
                "-I", str(freeimage / "include"), "-I", str(pugi), "-I", str(deps / "include"),
                "-I", str(deps / "include/pugixml/src"), "-L", str(deps / "lib"),
                *shlex.split(os.environ.get("CPPFLAGS", "")), str(src),
                *shlex.split(os.environ.get("LDFLAGS", "")), *link, str(freeimage / "lib/libfreeimage.so.3"),
                "-Wl,-rpath," + str(freeimage / "lib"), "-Wl,--wrap=FreeImage_Save", "-o", str(work / "check")]
        subprocess.run(args, check=True)
        failed = []
        for case in ("io", "invalid", "resize-failure", "mismatch", "pdf", "video", "svg", "resize-success",
                     "keep", "keep-mismatch", "cancel", "queue-error", "new-media", "new-exclusive"):
            current = work / case
            current.mkdir()
            (current / "input.png").write_bytes(png_fixture())
            (current / "input.pdf").write_bytes(pdf_fixture())
            (current / "input.mp4").write_bytes(movie)
            result = subprocess.run([str(work / "check"), case], cwd=current, timeout=10, umask=0o022)
            print(f"{case}: {'PASS' if result.returncode == 0 else 'FAIL'}")
            if result.returncode:
                failed.append(case)
        return bool(failed)


MOVIE = (
    b"AAAAHGZ0eXBpc29tAAACAGlzb21pc28ybXA0MQAAAAhmcmVlAAAAGW1kYXQAAAGzABAHAAABthYFGCPbfgAAA0Ft"
    b"b292AAAAbG12aGQAAAAAAAAAAAAAAAAAAAPoAAAD6AABAAABAAAAAAAAAAAAAAAAAQAAAAAAAAAAAAAAAAAAAAEA"
    b"AAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAACAAACa3RyYWsAAABcdGtoZAAAAAMA"
    b"AAAAAAAAAAAAAAEAAAAAAAAD6AAAAAAAAAAAAAAAAAAAAAAAAQAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAA"
    b"AEAAAAAAEAAAABAAAAAAACRlZHRzAAAAHGVsc3QAAAAAAAAAAQAAA+gAAAAAAAEAAAAAAeNtZGlhAAAAIG1kaGQA"
    b"AAAAAAAAAAAAAAAAAEAAAABAAFXEAAAAAAAtaGRscgAAAAAAAAAAdmlkZQAAAAAAAAAAAAAAAFZpZGVvSGFuZGxl"
    b"cgAAAAGObWluZgAAABR2bWhkAAAAAQAAAAAAAAAAAAAAJGRpbmYAAAAcZHJlZgAAAAAAAAABAAAADHVybCAAAAAB"
    b"AAABTnN0YmwAAADqc3RzZAAAAAAAAAABAAAA2m1wNHYAAAAAAAAAAQAAAAAAAAAAAAAAAAAAAAAAEAAQAEgAAABI"
    b"AAAAAAAAAAETTGF2YzYzLjI0LjEwMCBtcGVnNAAAAAAAAAAAAAAAAAAY//8AAABgZXNkcwAAAAADgICATwABAASA"
    b"gIBBIBEAAAAAAw1AAAAAiAWAgIAvAAABsAEAAAG1iRMAAAEAAAABIADEjYgADQCEAhRjAAABskxhdmM2My4yNC4x"
    b"MDAGgICAAQIAAAAQcGFzcAAAAAEAAAABAAAAFGJ0cnQAAAAAAAMNQAAAAIgAAAAYc3R0cwAAAAAAAAABAAAAAQAA"
    b"QAAAAAAcc3RzYwAAAAAAAAABAAAAAQAAAAEAAAABAAAAFHN0c3oAAAAAAAAAEQAAAAEAAAAUc3RjbwAAAAAAAAAB"
    b"AAAALAAAAGJ1ZHRhAAAAWm1ldGEAAAAAAAAAIWhkbHIAAAAAAAAAAG1kaXJhcHBsAAAAAAAAAAAAAAAALWlsc3QA"
    b"AAAlqXRvbwAAAB1kYXRhAAAAAQAAAABMYXZmNjMuMTYuMTAw"
)

if __name__ == "__main__":
    sys.exit(main(*(Path(arg).resolve() for arg in sys.argv[1:])))
