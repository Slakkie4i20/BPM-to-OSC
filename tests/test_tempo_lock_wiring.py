"""Tempo lock wiring: readings through the real beat detector callback, filter_tempo and
send_tempo, with a fake OSC client and fake tempo readings. Opens no window and no audio
stream; the config goes to a temporary folder. Run from the repo root:
.venv/bin/python -m unittest discover tests"""
import tempfile
import unittest
from collections import deque
from pathlib import Path

try:
    import numpy as np
    import wx
    import beatfinder
    import main_gui
    import tempo_lock
    RealBeatDetector = beatfinder.BeatDetector  # before the test patches it
except ImportError:  # no GUI dependencies
    wx = None

BPM_ADDRESS = '/composition/tempocontroller/tempo'


class FakeOSC:
    def __init__(self, ip, port):
        self.sent = []

    def send_osc(self, address, value, map_to_resolume=False):
        self.sent.append((address, value))


class FakeTempo:
    """aubio tempo stand-in: every buffer is a beat with the reading set by the test"""
    reading = 0.0

    def __call__(self, signal):
        return [1.0]

    def get_bpm(self):
        return self.reading


def fake_detector(client, device_index, parent=None):
    """the real BeatDetector and its callback, without an audio stream"""
    detector = RealBeatDetector.__new__(RealBeatDetector)
    detector.client, detector.parent = client, parent
    detector.beat_counter, detector.bpm, detector.p = 0, 0, None
    detector.level_queue = deque(maxlen=20)
    detector.tempo = FakeTempo()
    return detector


@unittest.skipIf(wx is None, "needs wxPython, numpy and aubio")
class TempoLockWiringTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.patches = [(main_gui.Main_Frame, 'CONF_PATH', Path(cls.tmp.name, 'lastsession.ini')),
                       (main_gui.osc_client, 'OSCclient', FakeOSC),
                       (main_gui.beatfinder, 'BeatDetector', fake_detector)]
        cls.saved = [(obj, name, getattr(obj, name)) for obj, name, _ in cls.patches]
        for obj, name, value in cls.patches:
            setattr(obj, name, value)
        cls.app = wx.App.Get() or wx.App(0)

    @classmethod
    def tearDownClass(cls):
        for obj, name, value in cls.saved:
            setattr(obj, name, value)
        cls.tmp.cleanup()

    def setUp(self):
        self.frame = main_gui.Main_Frame(None)
        self.start()

    def tearDown(self):
        if self.frame.running:
            self.stop()
        self.frame.Close()  # the app's own close: stops threads and timers, saves the config

    def start(self):
        self.frame.button_startstop.SetValue(True)
        self.frame.on_button_startstop(None)
        if not self.frame.running:
            self.skipTest("no audio input device to select")

    def stop(self):
        self.frame.button_startstop.SetValue(False)
        self.frame.on_button_startstop(None)

    def beat(self, reading, count=1):
        detector = self.frame.beatfinder
        detector.tempo.reading = reading
        for _ in range(count):
            detector._GUI_callback(np.zeros(128, np.float32).tobytes(), 128, None, 0)

    def last_sent(self):
        return [v for a, v in self.frame.osc_client.sent if a == BPM_ADDRESS][-1]

    def status(self):
        return self.frame.tempo_lock.state(0).status

    def test_breakdown_reading_is_held_for_osc_bar_clock_and_send_bpm(self):
        self.beat(148, 8)
        self.assertEqual(self.status(), tempo_lock.LOCKED)
        self.beat(120, 4)
        self.assertEqual(self.status(), tempo_lock.HOLDING)
        self.assertEqual(self.last_sent(), 148)                    # Resolume
        self.assertEqual(self.frame.bar_runner.clock.bpm, 148)     # bar trigger clock
        self.assertEqual(self.frame.send_bpm, 148)                 # held when sync goes off
        self.assertEqual(self.frame.beatfinder.bpm, 120)           # LIVE shows the raw tempo

    def test_release_sends_the_held_tempo_at_once(self):
        self.beat(148, 8)
        self.beat(128, 4)
        sends = len(self.frame.osc_client.sent)
        self.frame.release_tempo_lock()
        self.assertEqual(len(self.frame.osc_client.sent), sends + 1)  # without waiting for a beat
        self.assertEqual(self.last_sent(), 128)
        self.assertEqual(self.frame.bar_runner.clock.bpm, 128)
        self.assertEqual(self.status(), tempo_lock.ACQUIRING)

    def test_halftime_halves_after_the_lock(self):
        self.beat(148, 8)
        self.frame.button_halftime.SetValue(True)
        self.frame.on_button_halftime(None)
        self.beat(120, 2)                                          # held: 148 / 2, not 120 / 2
        self.assertEqual(self.last_sent(), 74)
        self.assertEqual(self.frame.bar_runner.clock.bpm, 74)

    def test_start_stop_and_sync_on_reset_the_lock(self):
        self.beat(148, 8)
        self.frame.switch_sync(False)
        self.beat(120, 3)                                         # sync off: not fed
        self.assertEqual(self.status(), tempo_lock.LOCKED)
        self.frame.switch_sync(True)
        self.assertEqual(self.status(), tempo_lock.ACQUIRING)
        self.beat(148, 8)
        self.stop()
        self.assertEqual(self.status(), tempo_lock.ACQUIRING)
        self.start()
        self.beat(120)                                            # passed through after START
        self.assertEqual(self.last_sent(), 120)

    def test_disabled_lock_sends_every_reading(self):
        self.frame.tempo_lock.configure(False, 10, 90)
        self.beat(148, 8)
        self.beat(120)
        self.assertEqual(self.last_sent(), 120)


if __name__ == "__main__":
    unittest.main()
