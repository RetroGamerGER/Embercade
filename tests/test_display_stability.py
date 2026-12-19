"""Generate real RetroArch overlay settings in an isolated runtime and profile."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from PIL import Image, ImageChops

from embercade.runtime import ProjectRuntime


_GENERATE = """
import json, sys
from pathlib import Path
from types import SimpleNamespace
from configgen.generators.libretro.libretroConfig import writeBezelConfig

class Options(dict):
    def get_bool(self, key, default=False):
        return bool(self.get(key, default))

theme, width, height, options = json.loads(sys.argv[1])
system = SimpleNamespace(name='snes', config=Options(options), es_game_info={})
settings = {'aspect_ratio_index': '22'}
writeBezelConfig(object(), theme, False, settings, Path('Test.sfc'),
                 {'width': width, 'height': height}, system, None, None)
print(json.dumps(settings))
"""


class RetroArchDisplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime = ProjectRuntime(Path(__file__).resolve().parents[1])
        if not cls.runtime.python.is_file():
            raise unittest.SkipTest("Prepare the pinned emulator runtime first")

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.decorations = self.root / "system decorations"
        self.config = self.root / "configs/retroarch"
        self.config.mkdir(parents=True)
        self.adapted = self.config / "overlays/snes_adapted.png"
        self.png = self.artwork("red", (231, 30, 40))
        self.info = self.png.with_suffix(".info")

    def artwork(self, theme, color, *, palette=False):
        png = self.decorations / theme / "systems/snes.png"
        png.parent.mkdir(parents=True, exist_ok=True)
        if palette:
            image = Image.new("P", (192, 108), 1)
            image.putpalette([0, 0, 0, *color])
            image.info["transparency"] = 0
            image.paste(0, (24, 0, 168, 108))
        else:
            image = Image.new("RGBA", (192, 108), (*color, 255))
            image.paste((0, 0, 0, 0), (24, 0, 168, 108))
        image.save(png)
        png.with_suffix(".info").write_text(json.dumps({
            "width": 192, "height": 108, "left": 24, "right": 24,
            "top": 0, "bottom": 0, "messagex": 0.22, "messagey": 0.12,
        }))
        return png

    def render(self, size=(192, 108), theme="red", **options):
        env = dict(os.environ, HOME=str(self.root), EMBERCADE_DESKTOP="1",
                   EMBERCADE_CONFIGS=str(self.root / "configs"),
                   EMBERCADE_USERDATA=str(self.root / "data"),
                   EMBERCADE_SYSTEM_DECORATIONS=str(self.decorations))
        result = subprocess.run(
            [self.runtime.python, "-IB", "-c", _GENERATE, json.dumps([theme, *size, options])],
            env=env, cwd=self.root, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_explicit_custom_matches_automatic_layout_and_keeps_fixed_ratios_centered(self):
        for options in ({}, {"ratio": "custom"}, {"ratio": "4/3"}):
            with self.subTest(options=options):
                settings = self.render(**options)
                fixed = options.get("ratio") == "4/3"
                self.assertEqual(int(settings["aspect_ratio_index"]), 0 if fixed else 23)
                for axis in ("x", "y"):
                    self.assertEqual(float(settings["video_viewport_bias_" + axis]), 0.5 if fixed else 0)

    def test_no_layout_uses_core_at_native_size_and_keeps_explicit_choice(self):
        self.info.unlink()
        self.assertEqual(int(self.render()["aspect_ratio_index"]), 22)
        self.assertEqual(int(self.render(ratio="4/3")["aspect_ratio_index"]), 0)
        self.assertEqual(int(self.render((384, 216))["aspect_ratio_index"]), 23)

    def test_cache_tracks_display_theme_file_and_layout_changes(self):
        blue = self.artwork("blue", (10, 20, 200))
        original = blue.read_bytes()
        self.render((384, 216))
        initial = self.adapted.read_bytes()
        os.utime(self.adapted, (10, 10))
        self.render((384, 216))
        self.assertEqual(self.adapted.stat().st_mtime, 10)
        self.render((384, 240))
        with Image.open(self.adapted) as image:
            self.assertEqual(image.size, (384, 240))
            self.assertEqual(image.getpixel((0, 120))[:3], (231, 30, 40))
        self.render((384, 240), "blue")
        with Image.open(self.adapted) as image:
            self.assertEqual(image.getpixel((0, 120))[:3], (10, 20, 200))
        self.assertEqual(blue.read_bytes(), original)
        blue.write_bytes(self.png.read_bytes())
        self.render((384, 240), "blue")
        with Image.open(self.adapted) as image:
            self.assertEqual(image.getpixel((0, 120))[:3], (231, 30, 40))
        self.info.write_text(self.info.read_text().replace('"left": 24', '"left": 26'))
        self.assertEqual(self.render((384, 240))["custom_viewport_x"], 52)
        self.adapted.write_bytes(initial[:42])
        self.render((384, 216))
        with Image.open(self.adapted) as repaired:
            repaired.verify()

    def test_palette_and_rgba_use_the_same_geometry_for_16_10_and_16_9(self):
        self.artwork("palette", (231, 30, 40), palette=True)
        for width, height in ((320, 200), (128, 80), (384, 216)):
            with self.subTest(size=(width, height)):
                rgba = self.render((width, height))
                with Image.open(self.adapted) as image:
                    reference = image.copy()
                pal = self.render((width, height), "palette")
                with Image.open(self.adapted) as image:
                    self.assertIsNone(ImageChops.difference(image, reference).getbbox(alpha_only=False))
                self.assertEqual(pal, rgba)
                y = (height - width * 9 // 16) // 2
                self.assertEqual(pal["custom_viewport_x"], width // 8)
                self.assertEqual(pal["custom_viewport_y"], y)
                self.assertEqual(pal["custom_viewport_width"], width * 3 // 4)
                self.assertEqual(pal["custom_viewport_height"], height - 2 * y)
                self.assertAlmostEqual(pal["video_message_pos_y"], 0.158 if y else 0.12)

    def test_explicit_stretch_replaces_padded_image_and_aligns_aperture(self):
        self.render((320, 200))
        padded = self.adapted.read_bytes()
        settings = self.render((320, 200), bezel_stretch=True)
        self.assertNotEqual(self.adapted.read_bytes(), padded)
        self.assertEqual(settings["custom_viewport_height"], 200)
        self.assertEqual(settings["custom_viewport_y"], 0)
        self.assertEqual(settings["custom_viewport_x"], 27)
        self.assertEqual(settings["custom_viewport_width"], 267)

    def test_bad_image_or_layout_disables_decoration_even_with_a_warm_cache(self):
        self.render((320, 200))
        good = self.png.read_bytes()
        layout = self.info.read_text()
        for content, metadata in (
            (b"not an image", layout), (good[:45], layout),
            (good, layout.replace('"left": 24', '"left": 192')),
            (good, layout.replace('"messagey": 0.12', '"messagey": 42')),
            (good, "{"), (good, "[]"),
        ):
            with self.subTest(length=len(content), metadata=metadata):
                self.png.write_bytes(content)
                self.info.write_text(metadata)
                settings = self.render((320, 200))
                self.assertEqual(settings["input_overlay_enable"], "false")
                self.assertNotIn("custom_viewport_width", settings)
                self.assertEqual(int(settings["aspect_ratio_index"]), 22)
                self.assertEqual(self.png.read_bytes(), content)
