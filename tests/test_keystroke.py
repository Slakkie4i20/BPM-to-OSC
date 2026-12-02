"""Tests for keystroke. Only builds key events, never posts them."""
import unittest

import keystroke


@unittest.skipUnless(keystroke.available(), "macOS with pyobjc only")
class KeyEventTest(unittest.TestCase):

    def test_default_key_is_w(self):
        self.assertEqual(keystroke.DEFAULT_KEY, "w")
        self.assertEqual(keystroke.KEYS["w"], 13)  # kVK_ANSI_W

    def test_dialog_offers_every_key_once(self):
        self.assertEqual(sorted(keystroke.KEY_NAMES), sorted(keystroke.KEYS))

    def test_down_then_up_without_modifiers(self):
        Q = keystroke.Quartz
        down, up = keystroke.key_events("w")
        self.assertEqual(Q.CGEventGetType(down), Q.kCGEventKeyDown)
        self.assertEqual(Q.CGEventGetType(up), Q.kCGEventKeyUp)
        for event in (down, up):
            self.assertEqual(Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode), 13)
            self.assertEqual(Q.CGEventGetFlags(event), 0)  # no Cmd-W while Cmd is held

    def test_keycodes_type_their_character(self):
        """macOS fills in the character of the current layout; checks the table on US-like layouts"""
        Q = keystroke.Quartz

        def typed(key):
            down, _ = keystroke.key_events(key)
            return Q.CGEventKeyboardGetUnicodeString(down, 4, None, None)[1]

        if typed("a") != "a" or typed("w") != "w":
            self.skipTest("not a US-like keyboard layout")
        for key in keystroke.KEYS:
            if len(key) == 1:
                self.assertEqual(typed(key), key, key)
        self.assertEqual(typed("space"), " ")


if __name__ == "__main__":
    unittest.main()
