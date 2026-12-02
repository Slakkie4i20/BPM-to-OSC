"""Tests for bar_clock. Run from the repo root: .venv/bin/python -m unittest discover tests"""
import threading
import time
import unittest

from bar_clock import BarClock, BarClockRunner


def at_beat(beat, bpm=120, start=0.0):
    """time of a beat at a constant tempo"""
    return start + beat * 60 / bpm


class BarClockTest(unittest.TestCase):

    def started(self, bars=4, bpm=120, now=0.0):
        clock = BarClock(bars)
        clock.start(now)
        clock.set_bpm(bpm, now)
        return clock

    def fires_between(self, clock, t_from, t_to, step=0.01):
        """poll every step seconds, return the poll times that fired"""
        fired = []
        t = t_from
        while t <= t_to + 1e-9:
            if clock.poll(t):
                fired.append(round(t, 6))
            t += step
        return fired

    def test_fires_exactly_after_n_bars(self):
        clock = self.started(bars=4)  # 16 beats at 120 BPM = 8 s
        self.assertFalse(clock.poll(0.0))  # not at start
        self.assertFalse(clock.poll(at_beat(16) - 0.001))
        self.assertTrue(clock.poll(at_beat(16)))
        self.assertFalse(clock.poll(at_beat(16)))  # only once
        self.assertTrue(clock.poll(at_beat(32)))

    def test_bar_in_phrase_counts_1_to_n(self):
        clock = self.started(bars=4)
        bars = [clock.bar_in_phrase(at_beat(b)) for b in range(0, 20, 4)]
        self.assertEqual(bars, [1, 2, 3, 4, 1])
        self.assertEqual(clock.bar_in_phrase(at_beat(15.9)), 4)

    def test_waits_for_first_tempo(self):
        clock = BarClock(16)
        clock.start(0.0)
        self.assertIsNone(clock.bar_in_phrase(5.0))
        self.assertIsNone(clock.seconds_until_next_beat(5.0))
        self.assertFalse(clock.poll(100.0))
        clock.set_bpm(120, 10.0)  # bar 1 starts with the first tempo
        self.assertEqual(clock.bar_in_phrase(10.0), 1)
        self.assertEqual(clock.bar_in_phrase(10.0 + at_beat(4)), 2)

    def test_tempo_change_mid_bar_keeps_position(self):
        clock = self.started(bars=1)  # 4 beats per phrase
        t = at_beat(2.5)  # halfway through beat 3 at 120 BPM
        clock.set_bpm(140, t)
        self.assertAlmostEqual(clock.beats(t), 2.5)
        # the remaining 1.5 beats run at 140 BPM
        end = t + 1.5 * 60 / 140
        self.assertFalse(clock.poll(end - 0.001))
        self.assertTrue(clock.poll(end))

    def test_halftime_tempo_doubles_bar_length(self):
        # with 1/2 on, Resolume gets bpm // 2, so the clock gets the halved tempo
        full = self.started(bars=1, bpm=128)
        half = self.started(bars=1, bpm=64)
        self.assertTrue(full.poll(at_beat(4, 128)))
        self.assertFalse(half.poll(at_beat(4, 128)))
        self.assertTrue(half.poll(at_beat(4, 64)))

    def test_resync_restarts_at_bar_1_without_firing(self):
        clock = self.started(bars=4)
        t = at_beat(10.5)  # bar 3
        self.assertEqual(clock.bar_in_phrase(t), 3)
        clock.resync(t)
        self.assertEqual(clock.bar_in_phrase(t), 1)
        self.assertFalse(clock.poll(t))
        self.assertFalse(clock.poll(t + at_beat(16) - 0.001))
        self.assertTrue(clock.poll(t + at_beat(16)))  # a full phrase after the resync

    def test_resync_before_first_tempo(self):
        clock = BarClock(4)
        clock.start(0.0)
        clock.resync(3.0)
        self.assertIsNone(clock.bar_in_phrase(4.0))
        clock.set_bpm(120, 5.0)
        self.assertTrue(clock.poll(5.0 + at_beat(16)))

    def test_set_bars_remaps_without_firing(self):
        clock = self.started(bars=16)
        self.assertTrue(clock.poll(at_beat(16 * 4)))  # end of bar 16, as polled by the runner
        t = at_beat(19 * 4 + 1)  # bar 20 since the start
        self.assertEqual(clock.bar_in_phrase(t), 4)
        self.assertFalse(clock.poll(t))
        clock.set_bars(32, t)
        self.assertEqual(clock.bar_in_phrase(t), 20)
        self.assertFalse(clock.poll(t))
        clock.set_bars(8, t)  # already in the 3rd phrase of 8: no catch-up fire
        self.assertEqual(clock.bar_in_phrase(t), 4)
        self.assertFalse(clock.poll(t))
        self.assertTrue(clock.poll(at_beat(24 * 4)))  # end of bar 24

    def test_at_most_one_fire_after_a_long_gap(self):
        clock = self.started(bars=1)
        self.assertTrue(clock.poll(at_beat(4 * 10)))  # 10 phrases missed
        self.assertFalse(clock.poll(at_beat(4 * 10 + 1)))
        self.assertTrue(clock.poll(at_beat(4 * 11)))

    def test_seconds_until_next_beat_across_tempo_change(self):
        clock = self.started(bpm=120)
        self.assertAlmostEqual(clock.seconds_until_next_beat(0.0), 0.5)
        self.assertAlmostEqual(clock.seconds_until_next_beat(0.2), 0.3)
        clock.set_bpm(60, 0.25)  # half a beat left, now 1 s per beat
        self.assertAlmostEqual(clock.seconds_until_next_beat(0.25), 0.5)
        # exactly on a beat (float error included): wait a whole beat, not ~0
        self.assertAlmostEqual(clock.seconds_until_next_beat(0.75), 1.0)

    def test_polling_on_the_beat_grid_fires_once_per_phrase(self):
        clock = self.started(bars=2, bpm=123)  # odd tempo, float error on boundaries
        t, fired = 0.0, 0
        for _ in range(8 * 5):  # 5 phrases, waking like the runner does
            t += clock.seconds_until_next_beat(t)
            fired += clock.poll(t)
        self.assertEqual(fired, 5)
        self.assertEqual(clock.bar_in_phrase(t), 1)


class BarClockRunnerTest(unittest.TestCase):

    def test_real_time_fires_and_stops(self):
        fired = []
        runner = BarClockRunner(1, on_phrase=lambda: fired.append(time.monotonic()),
                                on_update=lambda bar: None)
        runner.start(bpm=2400)  # 25 ms per beat, 100 ms per phrase
        time.sleep(0.55)
        runner.stop()
        count = len(fired)
        self.assertGreaterEqual(count, 4)
        self.assertLessEqual(count, 6)
        time.sleep(0.25)
        self.assertEqual(len(fired), count)  # nothing after stop()
        self.assertFalse(runner.running)

    def test_waits_for_tempo_then_runs(self):
        updates = []
        got_bar = threading.Event()

        def on_update(bar):
            updates.append(bar)
            if bar is not None:
                got_bar.set()

        runner = BarClockRunner(4, on_phrase=lambda: None, on_update=on_update)
        runner.start()
        time.sleep(0.05)
        self.assertEqual(updates, [None])  # one update, then asleep until a tempo
        runner.set_bpm(120)
        self.assertTrue(got_bar.wait(1))
        self.assertEqual(runner.bar(), 1)
        runner.stop()

    def test_resync_wakes_the_thread(self):
        updates = []
        runner = BarClockRunner(4, on_phrase=lambda: None, on_update=updates.append)
        runner.start(bpm=30)  # 2 s per beat, the thread sleeps
        time.sleep(0.05)
        n = len(updates)
        runner.resync()
        time.sleep(0.05)
        self.assertEqual(len(updates), n + 1)
        runner.stop()


if __name__ == "__main__":
    unittest.main()
