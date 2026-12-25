"""Player-one hotkey resolution across reconnects, native ES edits and upgrades."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

from embercade.controller import ControllerDevice, write_es_input_override
from embercade.controller_exit import (
    ControllerExitError, _physical_codes, _forwarded_codes, forwarded_chord, watch_forwarded_exit,
)
from embercade.exit_hotkey import ACTIONS, launch_hotkeys, profile_buttons
from embercade.setup_flow import configure


class HotkeyProfileTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.home / "es_input.cfg"
        self.db = self.home / "db.xml"
        self.db.write_text("<inputList/>")
        guid = "0123456789abcdef0123456789abcdef"
        mapping = (guid + ",Pad,a:b0,b:b1,x:b2,y:b3,leftshoulder:b4,rightshoulder:b5,"
                   "back:b6,start:b7,guide:b8,leftstick:b9,rightstick:b10,dpup:h0.1,"
                   "dpdown:h0.4,dpleft:h0.8,dpright:h0.2,lefttrigger:a2,righttrigger:a5,"
                   "paddle1:b12,paddle2:b11,paddle3:b14,paddle4:b13,")
        self.pad = ControllerDevice(3, guid, "Pad", self.home / "pad", 17, 1, 6, mapping)
        write_es_input_override(self.pad, self.db, self.path)
        self.doc = ET.parse(self.path)
        self.padxml = self.doc.find("inputConfig")

    def bind(self, choices="", *, modifier=8, start=7):
        self.padxml.set("embercadeHotkeys", "1")
        self.padxml.set("embercadeActions", choices)
        for key, value in (("hotkey", modifier), ("start", start)):
            self.padxml.find(f"input[@name='{key}']").set("id", str(value))
        self.doc.write(self.path)

    def inputs(self, preset="auto", *, external=False):
        return launch_hotkeys(self.path, self.pad, preset, external=external)

    def test_existing_install_preserved_until_user_edits_current_profile(self):
        for preset, expected in (("back-start", "b6"), ("guide-start", "b8")):
            before = self.path.read_bytes()
            self.assertEqual(self.inputs(preset)["modifier"], expected)
            self.assertIsNone(self.inputs(preset, external=True))
            self.assertEqual(self.path.read_bytes(), before)
        self.bind(modifier=14)
        for preset in ("auto", "back-start", "guide-start"):
            for external in (True, False):
                self.assertEqual(self.inputs(preset, external=external)["modifier"], "b14")

    def test_automatic_setup_preserves_earlier_value(self):
        config = self.home / "embercade.toml"
        for option in ("back-start", "guide-start", "auto"):
            config.write_text(f'[controller]\nexit_hotkey="{option}"\n')
            games = self.home / "games"
            games.mkdir(exist_ok=True)
            result = configure(config, roms_value=str(games), bios_value=str(games))
            self.assertEqual(result.exit_hotkey, option)

    def test_unmarked_1013_paddle_four_mapping_beats_legacy_preset_without_writing(self):
        self.padxml.find("input[@name='hotkey']").set("id", "13")
        self.doc.write(self.path)
        before = self.path.read_bytes()
        for legacy in ("back-start", "guide-start"):
            self.assertEqual(profile_buttons(self.path, self.pad.guid, self.pad.name, legacy,
                                             raw_names={13: "paddle4"}), (13, 7))
            for external in (True, False):
                self.assertEqual(self.inputs(legacy, external=external)["modifier"], "b13")
        self.assertEqual(before, self.path.read_bytes())

    def test_unmarked_disabled_hotkey_and_start_collision_do_not_reenable_old_preset(self):
        for kind, number in (("key", "0"), ("button", "7")):
            key = self.padxml.find("input[@name='hotkey']")
            key.set("type", kind)
            key.set("id", number)
            self.doc.write(self.path)
            self.assertEqual(self.inputs("back-start", external=True), {})
            self.assertEqual(self.inputs("guide-start"), {})

    def test_all_standard_inputs_use_controller_positions(self):
        self.assertEqual(self.inputs(), {
            "modifier": "b8", "start": "b7", "menu": "b0", "save": "b2", "load": "b3",
            "slot_next": "h0.1", "slot_prev": "h0.4", "rewind": "h0.8", "fast_forward": "h0.2",
            "screenshot": "b10", "disk_eject": "b4", "disk_prev": "+a2", "disk_next": "+a5",
        })

    def test_four_paddles_survive_reenumeration_without_touching_original_controls(self):
        self.bind("menu=b12,save=b11,load=b14,screenshot=b13")
        before = self.path.read_bytes()
        pad = replace(self.pad, index=2, device_path=self.home / "new")
        write_es_input_override(pad, self.db, self.path)
        self.assertEqual(before, self.path.read_bytes())
        bindings = launch_hotkeys(self.path, pad, "auto", external=False)
        self.assertEqual(set(bindings), set(ACTIONS) | {"modifier", "start"})
        self.assertEqual([bindings[k] for k in ("menu", "save", "load", "screenshot")],
                         ["b12", "b11", "b14", "b13"])
        self.assertEqual(len(set(bindings.values())), len(bindings))

    def test_shared_button_and_custom_actions_win_without_firing_two_actions(self):
        self.bind("menu=b2,load=off,slot_next=b7", modifier=10)
        values = self.inputs()
        self.assertEqual(values["menu"], "b2")
        for action in ("load", "save", "slot_next", "screenshot"):
            self.assertNotIn(action, values)
        self.bind(modifier=6)
        self.assertEqual(self.inputs()["screenshot"], "b10")
        self.assertEqual(self.inputs()["save"], "b2")

    def test_missing_is_different_from_explicit_disable_or_unusable_mapping(self):
        with self.assertRaises(LookupError):
            profile_buttons(self.path, "absent", self.pad.name, None)
        for modifier in (7, -1, "x", "999999999"):
            self.bind(modifier=modifier)
            self.assertEqual(self.inputs("back-start"), {})
            self.assertIsNone(profile_buttons(self.path, self.pad.guid, self.pad.name, "back-start"))
        self.bind(modifier=17)
        self.assertEqual(self.inputs("back-start"), {})
        self.bind(modifier=0)
        self.padxml.find("input[@name='hotkey']").set("type", "key")
        self.doc.write(self.path)
        self.assertIsNone(profile_buttons(self.path, self.pad.guid, self.pad.name, "guide-start"))
        self.assertEqual(self.inputs("guide-start", external=True), {})
        self.path.write_text("<broken")
        self.assertEqual(self.inputs(), {})

    def test_no_guessing_unknown_or_duplicate_actions(self):
        for actions in ("save=b11,save=b12", "exit=b1", "menu=b999", "save=b12,load=x", "save=b01"):
            self.bind(actions)
            self.assertEqual(self.inputs(), {"modifier": "b8", "start": "b7"})

    def test_joystick_alias_and_multiple_pad_profiles(self):
        self.padxml.set("deviceName", "Actual")
        self.bind(modifier=13)
        write_es_input_override(self.pad, self.db, self.path)
        primary = replace(self.pad, joystick_name="Actual")
        self.assertEqual(launch_hotkeys(self.path, primary, "back-start", external=True)["modifier"], "b13")
        self.assertEqual(profile_buttons(self.path, self.pad.guid, "Pad", "back-start", "Actual"), (13, 7))
        self.assertEqual(profile_buttons(self.path, self.pad.guid, "Pad", "back-start"), (6, 7))
        self.assertIsNone(self.inputs("back-start", external=True))

    def test_evdev_order_uses_live_buttons_and_rejects_changed_layout(self):
        caps = SimpleNamespace(EV_KEY=1, BTN_JOYSTICK=288)
        device = Mock()
        device.capabilities.return_value = {1: [167, 304, 305, 307, 308, 310, 311, 314, 315, 316,
                                              317, 318, 704, 705, 706, 707, 708]}
        for index in range(11, 15):
            self.assertEqual(_physical_codes(device, caps, 17, (index, 7)), {704 + index - 11, 315})
        for count, pair in ((16, (15, 7)), (17, (7, 7)), (17, (18, 7)), (17, (-1, 7))):
            with self.assertRaises(ControllerExitError):
                _physical_codes(device, caps, count, pair)

    def test_forwarded_pad_translates_logical_buttons_only(self):
        self.bind(modifier=9, start=4)
        chord = forwarded_chord(self.pad, self.inputs())
        self.assertEqual(chord, "leftstick,leftshoulder")
        self.assertEqual(_forwarded_codes(SimpleNamespace(BTN_THUMBL=317, BTN_TL=310), chord), {317, 310})
        for extra in (11, 12, 13, 14):
            self.bind(modifier=extra)
            self.assertEqual(forwarded_chord(self.pad, self.inputs()), "off")
        with patch("embercade.controller_exit._open_forwarded_pad") as opened:
            for chord in ("off", "guide,guide", "bogus,start"):
                watch_forwarded_exit({"EMBERCADE_FORWARDED_EXIT": chord}, Mock(), Mock(), Mock())
            opened.assert_not_called()
