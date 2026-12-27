"""Exercise the prepared Dolphin generator with isolated gamepad profiles."""

import configparser
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


PROJECT = Path(__file__).resolve().parents[1]
RUNTIME_PYTHON = PROJECT / ".work/runtime/venv/bin/python"
PAD = "USB Pad (A+B)"

GENERATE = """
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from batocera_launch_dolphin import controllers

system, section, names, profiles = json.loads(sys.argv[1])
controllers.DOLPHIN_CONFIG = Path.cwd()

class Config(dict):
    def get_bool(self, key, default=False):
        return self.get(key, default)

emulator = SimpleNamespace(system=system, config=Config(use_pad_profiles=profiles))
pads = [
    SimpleNamespace(real_name=name, device_path=f'virtual-{i}', axis_count=6,
                    inputs={'a': SimpleNamespace(name='a', type='button', id='9', value='1')})
    for i, name in enumerate(names)
]
controllers.generate_controller_config_any(
    emulator, pads, {}, 'output.ini', section, {'a': 'Buttons/A'}, {}, None,
    {'Source': '1'} if system == 'wii' else {},
)
"""


@unittest.skipUnless(RUNTIME_PYTHON.is_file(), "prepared compatibility runtime required")
class DolphinProfileTests(unittest.TestCase):
    def generate(self, system, profiles, names=(PAD, PAD), *, enabled=True):
        section = "Wiimote" if system == "wii" else "GCPad"
        with TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "Profiles" / section
            folder.mkdir(parents=True)
            for filename, text in profiles.items():
                (folder / filename).write_text(text, encoding="utf-8")
            result = subprocess.run(
                [RUNTIME_PYTHON, "-IB", "-c", GENERATE, json.dumps([system, section, names, enabled])],
                cwd=root, env={"HOME": directory, "EMBERCADE_DESKTOP": "1", "PATH": "/usr/bin"},
                text=True, capture_output=True, timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                {p.name: p.read_text(encoding="utf-8") for p in folder.iterdir()}, profiles
            )
            output = configparser.ConfigParser(interpolation=None)
            output.optionxform = str
            output.read(root / "output.ini", encoding="utf-8-sig")
            return [output[f"{section}{n}"] for n in range(1, len(names) + 1)]

    def test_exact_profile_wins_by_model_index_even_with_another_pad_between(self):
        profiles = {
            "a.ini": f"[Profile]\nDevice = evdev/1/{PAD}\nButtons/A = `Button 4`\n",
            "b.ini": f"[Profile]\nDevice = evdev/0/{PAD}\nButtons/A = `Button 7`\n",
        }
        for system in ("gamecube", "wii"):
            with self.subTest(system=system):
                rows = self.generate(system, profiles, (PAD, "Other", PAD))
                self.assertEqual([r["Device"] for r in rows], [
                    f"evdev/0/{PAD}", "evdev/0/Other", f"evdev/1/{PAD}",
                ])
                self.assertEqual([r["Buttons/A"] for r in rows], [
                    "`Button 7`", "`Button 9`", "`Button 4`",
                ])
                if system == "wii":
                    self.assertTrue(all(r["Source"] == "1" for r in rows))

    def test_shared_profile_rebinds_buttons_and_motion_but_leaves_other_devices_alone(self):
        saved = f"evdev/0/{PAD}"
        profile = (
            f"[Profile]\nDevice = {saved}\n"
            f"Buttons/A = `{saved}:Button 2` | `{saved} Pro:Button 4`\n"
            f"IMUAccelerometer/Up = `{saved} Motion Sensors:Accel Y+`\n"
            "Buttons/B = `Button 3`\n"
        )
        for system in ("gamecube", "wii"):
            with self.subTest(system=system):
                rows = self.generate(system, {"common.ini": profile})
                for index, row in enumerate(rows):
                    device = f"evdev/{index}/{PAD}"
                    self.assertEqual(row["Device"], device)
                    self.assertEqual(row["Buttons/A"], f"`{device}:Button 2` | `{saved} Pro:Button 4`")
                    self.assertEqual(row["IMUAccelerometer/Up"], f"`{device} Motion Sensors:Accel Y+`")
                    self.assertEqual(row["Buttons/B"], "`Button 3`")

    def test_saved_wii_source_and_nonzero_shared_index_are_preserved(self):
        profile = f"[Profile]\nDevice = evdev/1/{PAD}\nSource = 2\nButtons/A = `evdev/1/{PAD}:Button 3`\n"
        rows = self.generate("wii", {"second.ini": profile})
        for index, row in enumerate(rows):
            self.assertEqual(row["Source"], "2")
            self.assertEqual(row["Buttons/A"], f"`evdev/{index}/{PAD}:Button 3`")

    def test_invalid_or_unrelated_profiles_fall_back_to_automatic_mapping(self):
        profiles = {
            "broken.ini": "not a profile\n",
            "wrong-backend.ini": f"[Profile]\nDevice = SDL/0/{PAD}\nButtons/A = `Button 1`\n",
            "wrong-name.ini": f"[Profile]\nDevice = evdev/0/{PAD} Pro\nButtons/A = `Button 1`\n",
        }
        for system in ("gamecube", "wii"):
            with self.subTest(system=system):
                rows = self.generate(system, profiles)
                self.assertEqual([r["Buttons/A"] for r in rows], ["`Button 9`", "`Button 9`"])

    def test_disabled_profiles_still_use_automatic_mapping(self):
        profiles = {"own.ini": f"[Profile]\nDevice = evdev/0/{PAD}\nButtons/A = `Button 1`\n"}
        for system in ("gamecube", "wii"):
            with self.subTest(system=system):
                rows = self.generate(system, profiles, enabled=False)
                self.assertEqual([r["Buttons/A"] for r in rows], ["`Button 9`", "`Button 9`"])


if __name__ == "__main__":
    unittest.main()
