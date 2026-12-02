"""Global key presses on macOS for the bar trigger.

The key goes to whichever app has keyboard focus (Quartz CGEventPost into the
HID event stream). macOS only delivers these events if the posting process is
allowed under System Settings > Privacy & Security > Accessibility; without
that they are dropped silently, so check is_trusted() and tell the user.
"""
import subprocess
import sys
import time

IS_MAC = sys.platform == "darwin"

try:
    import Quartz
    import HIServices
except ImportError:  # not macOS, or pyobjc missing (see requirements.txt)
    Quartz = HIServices = None

ACCESSIBILITY_SETTINGS_URL = "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"

# Virtual keycodes (kVK_ANSI_* / kVK_F* in Carbon's Events.h). They are physical
# key positions on a US (ANSI) layout: on other layouts (e.g. AZERTY) some
# letters land on a different key, the receiving app sees that key's character.
KEYS = {
    "a": 0x00, "s": 0x01, "d": 0x02, "f": 0x03, "h": 0x04, "g": 0x05, "z": 0x06,
    "x": 0x07, "c": 0x08, "v": 0x09, "b": 0x0B, "q": 0x0C, "w": 0x0D, "e": 0x0E,
    "r": 0x0F, "y": 0x10, "t": 0x11, "o": 0x1F, "u": 0x20, "i": 0x22, "p": 0x23,
    "l": 0x25, "j": 0x26, "k": 0x28, "n": 0x2D, "m": 0x2E,
    "1": 0x12, "2": 0x13, "3": 0x14, "4": 0x15, "5": 0x17, "6": 0x16, "7": 0x1A,
    "8": 0x1C, "9": 0x19, "0": 0x1D,
    "space": 0x31,
    "F1": 0x7A, "F2": 0x78, "F3": 0x63, "F4": 0x76, "F5": 0x60, "F6": 0x61,
    "F7": 0x62, "F8": 0x64, "F9": 0x65, "F10": 0x6D, "F11": 0x67, "F12": 0x6F,
}
# order for the settings dialog
KEY_NAMES = sorted((k for k in KEYS if len(k) == 1 and k.isalpha())) \
    + sorted(k for k in KEYS if k.isdigit()) + ["space"] + [f"F{i}" for i in range(1, 13)]
DEFAULT_KEY = "w"


def available() -> bool:
    """Key presses can be sent on this system (macOS with pyobjc)"""
    return Quartz is not None


def key_events(key: str):
    """Key down and key up event for a key from KEYS, without any modifier.
    The flags are cleared explicitly: a held Cmd would otherwise turn "w" into
    Cmd-W (close window) in the receiving app.
    """
    code = KEYS[key]
    events = []
    for down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
        Quartz.CGEventSetFlags(event, 0)
        events.append(event)
    return events


def press(key: str):
    """Presses and releases key in the app that has keyboard focus.
    Blocks ~20 ms (some apps ignore a key that is released at the same instant).
    """
    down, up = key_events(key)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
    time.sleep(0.02)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)


def is_trusted() -> bool:
    """This process may post key events (Privacy & Security > Accessibility).
    When started from a terminal or VS Code, that app's entry counts, not Python's.
    """
    return HIServices is not None and bool(HIServices.AXIsProcessTrusted())


def request_trust():
    """Lets macOS add this app to the Accessibility list and show its own prompt"""
    if HIServices is not None:
        HIServices.AXIsProcessTrustedWithOptions({HIServices.kAXTrustedCheckOptionPrompt: True})


def open_accessibility_settings():
    if IS_MAC:
        subprocess.Popen(["open", ACCESSIBILITY_SETTINGS_URL])
