"""Exercise the native ES hotkey editor with isolated profiles and synthetic input."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from xml.etree import ElementTree as ET

from embercade.exit_hotkey import ACTIONS, profile_buttons

PATCHES = Path(__file__).resolve().parents[1] / "patches/emulationstation"


@unittest.skipUnless(shutil.which("c++") and shutil.which("git"), "Needs c++ and git")
class HotkeyMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name)
        for number in ("0014", "0028"):
            source, = PATCHES.glob(number + "-*.patch")
            subprocess.run(
                ["git", "apply", "--no-index",
                 "--include=es-core/src/EmbercadeControllerSave.h",
                 "--include=es-core/src/EmbercadeHotkeys.h",
                 "--include=es-app/src/guis/GuiEmbercadeHotkeys.h", source],
                cwd=root, check=True, env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.parent)),
            )
        shim = root / "pugixml/src"
        shim.mkdir(parents=True)
        (shim / "pugixml.hpp").write_text("#include <pugixml.hpp>\n")
        gui = (root / "es-app/src/guis/GuiEmbercadeHotkeys.h").read_text()
        capture = gui[gui.index("class Capture :"):gui.index("inline std::string label(")]
        cpp = root / "probe.cpp"
        cpp.write_text(PROBE.replace("// NATIVE_CAPTURE", capture))
        cls.probe = root / "probe"
        subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                        "-I", root / "es-core/src", "-I", root, cpp, "-lpugixml",
                        "-o", cls.probe], check=True)

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = self.home / "es_input.cfg"
        self.file.write_text("""<inputList>
<!--library metadata--><extension/>
<inputConfig type="joystick" deviceGUID="0001" deviceName="Other"/>
<inputConfig type="joystick" deviceGUID="0001" deviceName="Pad" aux="yes">
  <input name="hotkey" type="button" id="5" value="1" note="keep"/>
  <input name="start" type="button" id="6" value="1"/>
  <input name="select" type="button" id="4" value="1"/>
  <extra/>
</inputConfig></inputList>""")

    def run_probe(self, *args, ok=True):
        result = subprocess.run([self.probe, *args], cwd=self.home, text=True,
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0 if ok else 1, result.stderr)
        return result.stdout

    def test_native_defaults_agree_with_the_launcher(self):
        result = self.run_probe("defaults")
        self.assertEqual(dict(line.split() for line in result.splitlines()), ACTIONS)

    def test_raw_capture_uses_selected_pad_release_timeout_and_disconnect(self):
        self.run_probe("capture")

    def test_modifiers_and_custom_actions_win_without_changing_defaults(self):
        self.run_probe("conflicts")

    def test_legacy_profiles_keep_custom_buttons_and_explicit_disable(self):
        self.run_probe("legacy")

    def test_paddle_names_come_from_live_mapping(self):
        self.run_probe("labels")

    def test_malformed_overrides_are_not_silently_discarded(self):
        self.run_probe("parse")

    def test_one_pad_edit_preserves_siblings_metadata_and_overrides_on_remap(self):
        self.assertEqual(profile_buttons(self.file, "0001", "Pad", "back-start"), (4, 6))
        self.run_probe("edit")
        self.assertEqual(profile_buttons(self.file, "0001", "Pad", "back-start"), (15, 6))
        self.assertEqual(profile_buttons(self.home / "es_last_input.cfg", "0001", "Pad", None), (15, 6))
        self.assertIn("library metadata", self.file.read_text())
        profile = ET.parse(self.file).find("inputConfig[@deviceName='Pad']")
        self.assertIsNotNone(profile.find("input[@name='select']"))
        self.assertEqual(profile.find("input[@name='hotkey']").get("note"), "keep")
        self.run_probe("remap")
        root = ET.parse(self.file)
        self.assertIsNotNone(root.find("extension"))
        self.assertIsNone(root.find("inputConfig[@deviceName='Other']").get("embercadeHotkeys"))
        profile = root.find("inputConfig[@deviceName='Pad']")
        self.assertEqual(profile.get("embercadeActions"), "menu=off,save=b14,load=b17")
        self.assertEqual(profile.get("aux"), "yes")
        self.assertIsNotNone(profile.find("extra"))
        self.assertEqual(profile_buttons(self.file, "0001", "Pad", "back-start"), (9, 6))

    def test_automatic_profile_stays_legacy_until_remapped(self):
        self.file.unlink()
        self.run_probe("automatic")
        self.assertIsNone(ET.parse(self.file).find("inputConfig").get("embercadeHotkeys"))
        self.run_probe("remap")
        self.assertEqual(ET.parse(self.file).find("inputConfig").get("embercadeHotkeys"), "1")
        self.run_probe("disabled")
        self.assertIsNone(profile_buttons(self.file, "0001", "Pad", "back-start"))

    def test_stale_and_ambiguous_edits_do_not_overwrite_newer_choices(self):
        self.run_probe("edit")
        original = self.file.read_bytes()
        self.run_probe("edit", ok=False)
        self.assertEqual(self.file.read_bytes(), original)
        self.file.write_text(self.file.read_text().replace('deviceName="Other"', 'deviceName="Pad"'))
        original = self.file.read_bytes()
        self.run_probe("remap", ok=False)
        self.assertEqual(self.file.read_bytes(), original)


PROBE = r"""
#include "EmbercadeControllerSave.h"
#include <cassert>
#include <functional>
#include <iostream>

using namespace EmbercadeHotkeys;

// Only the window and SDL event source are simulated. Compile the actual modal.
using Uint32 = unsigned;
static Uint32 now = 0;
Uint32 SDL_GetTicks() { return now; }
constexpr int DEVICE_KEYBOARD = -1, SDLK_ESCAPE = 27, TYPE_BUTTON = 1;
struct Window {};
struct HelpPrompt {};
struct Input { int device, type, id, value; };
struct InputConfig { int getDeviceNbButtons() { return 18; } } pad;
struct InputManager {
    bool connected = true;
    static InputManager* getInstance() { static InputManager manager; return &manager; }
    InputConfig* getInputConfigByDevice(int id) { return connected && id == 12 ? &pad : nullptr; }
};
std::string tr(const char* label) { return label; }
#define _(x) x
enum GuiMsgBoxIcon { ICON_INFORMATION };
struct GuiMsgBox {
    GuiMsgBox(Window*, std::string, const char*, void*, GuiMsgBoxIcon) {}
    virtual ~GuiMsgBox() = default;
    virtual std::string getValue() const = 0;
    virtual std::vector<HelpPrompt> getHelpPrompts() = 0;
    virtual bool input(InputConfig*, Input) = 0;
    virtual void update(int) {}
};
// NATIVE_CAPTURE

int main(int argc, char** argv) {
    assert(argc == 2);
    std::string mode(argv[1]);
    if (mode == "defaults") {
        for (auto action : shortcuts) std::cout << action.key << " " << action.standard << "\n";
    } else if (mode == "labels") {
        std::string mapping = "guid,Pad,paddle2:b13,paddle1:b16,paddle4:b18,paddle3:b15,guide:b5,";
        assert(sdlLabel(mapping, 16) == "PADDLE 1" && sdlLabel(mapping, 13) == "PADDLE 2");
        assert(sdlLabel(mapping, 15) == "PADDLE 3" && sdlLabel(mapping, 18) == "PADDLE 4");
        assert(sdlLabel(mapping, 5) == "GUIDE" && sdlLabel(mapping, 1).empty());
        assert(sdlLabel("guid,Pad,paddle1:+a2,paddle3:b1bad,", 1).empty());
    } else if (mode == "legacy") {
        std::string map = "guid,Pad,paddle4:b13,back:b4,guide:b5,x:b2,rightstick:b8,";
        assert(effectiveModifier(map, 13, 4, 6, false, true) == 13);
        assert(effectiveModifier(map, 2, 4, 6, false, true) == 2);
        assert(effectiveModifier(map, 8, 4, 6, false, true) == 8);
        assert(effectiveModifier(map, 5, 4, 6, false, true) == 4);
        assert(effectiveModifier(map, 5, 4, 6, false, false) == 5);
        assert(effectiveModifier(map, -1, 4, 6, true, true) == -1);
        assert(effectiveModifier(map, 6, 4, 6, false, true) == -1);
        assert(effectiveModifier(map, 5, 6, 6, false, true) == -1);
        assert(effectiveModifier(map + "back:b13,", 13, 4, 6, false, true) == 4);
        assert(effectiveModifier(map + "guide:b13,", 13, 4, 6, false, true) == 4);
        assert(effectiveModifier("", 13, 4, 6, false, true) == 4);
        assert(effectiveModifier("", 13, 4, 6, false, false) == 13);
        assert(sdlLabel("guid,Pad,leftstick:b7,rightstick:b8,", 8) == "R3");
        assert(sdlLabel("guid,Pad,leftstick:b7,rightstick:b8,", 7) == "L3");
        assert(sdlLabel("guid,Pad,leftshoulder:b11,rightshoulder:b9,", 11) == "L1");
        assert(sdlLabel("guid,Pad,leftshoulder:b11,rightshoulder:b9,", 9) == "R1");
        assert(sdlLabel("guid,Pad,dpup:b10,dpright:b11,", 11) == "D-PAD RIGHT");
        assert(sdlLabel("guid,Pad,start:b7,back:b8,", 7) == "START");
        assert(sdlLabel("guid,Pad,start:b7,back:b8,", 8) == "SELECT");
        assert(sdlLabel("guid,Pad,a:b0,b:b1,", 0) == "SOUTH");
        assert(faceLabel("SOUTH", "SÜD", true) == "A (SÜD)");
        assert(faceLabel("SOUTH", "SÜD", false) == "SÜD");
        assert(faceLabel("WEST", "WEST", true) == "X (WEST)");
        assert(faceLabel("NORTH", "NORD", true) == "Y (NORD)");
    } else if (mode == "parse") {
        Actions a;
        for (auto bad : {"exit=b3", "save=b256", "save=b14,", "menu=off,menu=b9", "save=b02",
                         "menu=", "save=-1", "menu=b0,load=2"}) assert(!decode(bad, a));
        assert(decode("save=b255,menu=b0", a) && encode(a) == "menu=b0,save=b255");
    } else if (mode == "capture") {
        int result = -1;
        auto create = [&] { return new Capture(nullptr, 12, "Pad", [&](int id) { result = id; }); };
        auto capture = create();
        capture->input(&pad, {12, TYPE_BUTTON, 0, 0});
        capture->input(&pad, {13, TYPE_BUTTON, 16, 1});
        capture->input(&pad, {12, TYPE_BUTTON, 18, 1});
        capture->input(&pad, {12, TYPE_BUTTON, 15, 1});
        capture->input(&pad, {12, TYPE_BUTTON, 16, 0});
        assert(result == -1);
        capture->input(&pad, {12, TYPE_BUTTON, 15, 0});
        assert(result == 15);
        result = -1;
        capture = create();
        capture->input(&pad, {12, TYPE_BUTTON, 16, 1});
        now += 1300;
        capture->input(&pad, {12, TYPE_BUTTON, 16, 0});
        capture = create();
        now += 12001;
        capture->update(16);
        capture = create();
        InputManager::getInstance()->connected = false;
        capture->update(16);
        assert(result == -1);
    } else if (mode == "conflicts") {
        auto standard = [](std::string key) {
            if (key == "r3") return 8;
            if (key == "up") return -2;
            if (key == "y") return 2;
            return -1;
        };
        auto resolved = resolve({}, 8, 6, 18, standard);
        assert(!resolved.active.count("screenshot") && resolved.active.count("slot_next"));
        assert(resolved.second.empty());
        assert(resolve({}, 5, 6, 18, standard).active.count("screenshot"));
        assert(resolve({}, 6, 6, 18, standard).active.empty());
        assert(resolve({}, -1, 6, 18, standard).active.empty());
        auto other = resolve({{"load", "b2"}}, 5, 6, 18, standard);
        assert(other.active.count("load") && !other.active.count("save"));
        assert(resolve({{"load","b6"}}, 5, 6, 18, standard).first == "START");
        assert(resolve({{"load","b5"}}, 5, 6, 18, standard).first == "HOTKEY");
        assert(!resolve({{"load","b17"},{"save","b17"}}, 5, 6, 18, standard).second.empty());
    } else {
        pugi::xml_document doc;
        assert(doc.load_string(R"(<inputConfig type="joystick" deviceName="Pad" deviceGUID="0001">
          <input name="hotkey" type="button" id="9" value="1"/>
          <input name="start" type="button" id="6" value="1"/></inputConfig>)"));
        auto current = doc.child("inputConfig");
        auto key = current.child("input");
        Edit edit;
        if (mode == "edit") {
            key.attribute("id") = 15;
            edit.previousButton = 5;
            edit.actions = "menu=off,save=b14,load=b17";
        }
        if (mode == "disabled") {
            key.attribute("type") = "key";
            key.attribute("id") = 0;
        }
        return EmbercadeController::save("./es_input.cfg", "./es_last_input.cfg",
            current, mode != "automatic", mode == "edit" ? &edit : nullptr) ? 0 : 1;
    }
}
"""
