"""Run Embercade's native gettext setup against its German and British catalogs."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


def main(source):
    app = source / "es-app/src"
    core = source / "es-core/src"
    with TemporaryDirectory() as directory:
        root = Path(directory)
        program = root / "check"
        fixture = root / "check.cpp"
        fixture.write_text(
            '#include "EmbercadeInterfaceLanguage.h"\n'
            '#include <iostream>\n'
            'int main(int argc, char** argv) {\n'
            '  Embercade::initInterfaceLanguage(argv[1], argv[2], argv[3]);\n'
            '  std::cout << _("EMBERCADE SETTINGS") << "\\n" << _("FAVORITES") << "\\n";\n'
            '  const char* path = std::getenv("LOCPATH");\n'
            '  std::cout << (path ? path : "(unset)") << "\\n";\n'
            '}\n'
        )
        subprocess.run(["c++", "-std=c++11", "-DHAVE_INTL", "-ffunction-sections",
                        "-Wl,--gc-sections", "-I", app, "-I", core, fixture,
                        core / "LocaleES.cpp", "-o", program], check=True)
        for language in ("de", "en_GB"):
            subpath = Path(language) / "LC_MESSAGES"
            target = root / "catalogs" / subpath / "emulationstation2.mo"
            target.parent.mkdir(parents=True)
            subprocess.run(["msgfmt", "--check", source / "locale/lang" / subpath /
                            "emulationstation2.po", "-o", target], check=True)

        # Same glibc category and namespace layout as the frontend launch command.
        messages = root / "locales/en_US.UTF-8/LC_MESSAGES/SYS_LC_MESSAGES"
        messages.parent.mkdir(parents=True)
        shutil.copyfile("/usr/lib/locale/C.utf8/LC_MESSAGES/SYS_LC_MESSAGES", messages)
        missing = str(root / "no-host-locales")
        cases = (
            ("de", "C", "en_US", "EMBERCADE-EINSTELLUNGEN", None),
            ("de", "C.UTF-8", "en_US", "EMBERCADE-EINSTELLUNGEN", None),
            ("de", "not_installed.UTF-8", "en_US", "EMBERCADE-EINSTELLUNGEN", None),
            ("en_US", "C", "de", "EMBERCADE SETTINGS", "FAVORITES"),
            ("en_GB", "C", "de", "EMBERCADE SETTINGS", "FAVOURITES"),
            ("", "C", "", "EMBERCADE SETTINGS", "FAVORITES"),
            # System default and unrecognized stored choices preserve the host language.
            ("", "en_US.UTF-8", "de", "EMBERCADE-EINSTELLUNGEN", None),
            ("unexpected", "en_US.UTF-8", "de", "EMBERCADE-EINSTELLUNGEN", None),
        )
        for choice, locale, inherited, title, favorites in cases:
            env = dict(os.environ, LC_ALL=locale, LANGUAGE=inherited,
                       LOCPATH=str(root / "locales") if not choice or choice == "unexpected" else missing)
            result = subprocess.run([program, choice, root / "catalogs", root / "locales"],
                                    env=env, check=True, capture_output=True, text=True)
            lines = result.stdout.splitlines()
            assert lines[0] == title, (choice, locale, lines)
            if favorites is not None:
                assert lines[1] == favorites, (choice, locale, lines)
            assert lines[2] == env["LOCPATH"], lines
        print(f"Native interface language and packaged translations: {len(cases)} cases passed")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
