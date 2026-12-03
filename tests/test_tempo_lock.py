"""Tests for tempo_lock with simulated reading sequences.
Run from the repo root: .venv/bin/python -m unittest discover tests"""
import unittest

from tempo_lock import ACQUIRING, HOLDING, LOCKED, OFF, LOCK_BEATS, TempoLock


class Feed:
    """Feeds readings into a TempoLock at the beat interval of the music, keeps the clock"""

    def __init__(self, lock: TempoLock, now: float = 0.0):
        self.lock = lock
        self.now = now
        self.sent = []

    def beats(self, reading, count=1, beat_bpm=None):
        """count readings of `reading`, one per beat (the music's tempo beat_bpm, default the reading)"""
        interval = 60 / (beat_bpm or reading)
        for _ in range(count):
            self.now += interval
            self.sent.append(self.lock.update(reading, self.now))
        return self.sent[-count:]

    def seconds(self, reading, seconds, beat_bpm=None):
        """readings of `reading` for that many seconds"""
        return self.beats(reading, int(seconds * (beat_bpm or reading) / 60), beat_bpm)

    def series(self, readings, beat_bpm=148):
        for r in readings:
            self.now += 60 / beat_bpm
            self.sent.append(self.lock.update(r, self.now))
        return self.sent[-len(readings):]

    @property
    def state(self):
        return self.lock.state(self.now)


def locked_at(bpm=148, **settings):
    feed = Feed(TempoLock(**settings))
    feed.beats(bpm, LOCK_BEATS)
    assert feed.state.status == LOCKED, feed.state
    return feed


class AcquireTest(unittest.TestCase):

    def test_acquiring_sends_every_reading_and_locks_after_8(self):
        feed = Feed(TempoLock())
        sent = feed.series([148.2, 147.6, 148.4, 147.9, 148.1, 148.3, 147.7])
        self.assertEqual(sent, [148, 148, 148, 148, 148, 148, 148])
        self.assertEqual(feed.state.status, ACQUIRING)
        self.assertEqual(feed.state.acquire_count, 7)
        feed.series([148.0])
        self.assertEqual(feed.state.status, LOCKED)
        self.assertEqual(feed.state.locked_bpm, 148)

    def test_acquiring_passes_jumps_through_and_restarts_the_count(self):
        feed = Feed(TempoLock())
        sent = feed.series([148, 148, 148, 120, 148, 148])
        self.assertEqual(sent, [148, 148, 148, 120, 148, 148])  # exactly like without the lock
        self.assertEqual(feed.state.status, ACQUIRING)
        self.assertEqual(feed.state.acquire_count, 2)

    def test_half_and_double_readings_count_while_acquiring(self):
        feed = Feed(TempoLock())
        feed.series([148, 74, 148, 296, 148, 74.2, 148, 147.8])
        self.assertEqual(feed.state.status, LOCKED)
        self.assertEqual(feed.state.locked_bpm, 148)

    def test_disabled_passes_everything_through(self):
        feed = Feed(TempoLock(enabled=False))
        readings = [148] * 10 + [120, 74, 296, 128]
        self.assertEqual(feed.series(readings), readings)
        self.assertEqual(feed.state.status, OFF)


class LockedTest(unittest.TestCase):

    def test_breakdown_reading_of_120_is_held(self):
        feed = locked_at(148)
        sent = feed.seconds(120, 10, beat_bpm=148)
        self.assertEqual(set(sent), {148})
        self.assertEqual(feed.state.status, HOLDING)
        self.assertEqual(feed.state.candidate_bpm, 120)
        self.assertEqual(feed.state.locked_bpm, 148)

    def test_half_and_double_readings_are_the_same_tempo(self):
        feed = locked_at(148)
        sent = feed.series([74, 296, 148, 74.2, 147.6, 296.4, 73.9])
        self.assertEqual(sent, [148, 148, 148, 148, 148, 148, 148])
        self.assertEqual(feed.state.status, LOCKED)

    def test_dj_pitch_drift_is_followed(self):
        feed = locked_at(148)
        up = [148 + 0.25 * i for i in range(1, 13)]      # to 151
        down = [151 - 0.25 * i for i in range(1, 25)]   # to 145
        for r in up + down:
            self.assertEqual(feed.series([r])[0], round(r))
            self.assertEqual(feed.state.status, LOCKED, r)

    def test_max_jump_boundary(self):
        self.assertEqual(locked_at(148).series([158])[0], 158)  # exactly max_jump: sent
        feed = locked_at(148)
        self.assertEqual(feed.series([158.5])[0], 148)          # beyond: held
        self.assertEqual(feed.state.status, HOLDING)
        feed = locked_at(148, max_jump=5)
        self.assertEqual(feed.series([154])[0], 148)            # setting respected

    def test_median_reference_resists_being_dragged(self):
        feed = locked_at(148)
        self.assertEqual(feed.series([140])[0], 140)  # within 10: sent as normal
        self.assertEqual(feed.series([132])[0], 140)  # 16 from the median 148: held
        self.assertEqual(feed.state.status, HOLDING)


class AutoAcceptTest(unittest.TestCase):

    def test_steady_false_128_for_60s_is_not_accepted(self):
        feed = locked_at(148)
        sent = feed.seconds(128, 60)
        self.assertEqual(set(sent), {148})
        self.assertEqual(feed.state.status, HOLDING)
        self.assertGreater(feed.state.held_for, 59)
        feed.series([148, 148])  # the breakdown ends: two lock readings drop the candidate
        self.assertEqual(feed.state.status, LOCKED)
        self.assertIsNone(feed.lock.candidate)

    def test_real_change_to_128_is_accepted_after_90s(self):
        feed = locked_at(148)
        start = feed.now
        sent = feed.seconds(128, 89.5)
        self.assertEqual(set(sent), {148})
        while feed.series([128], beat_bpm=128)[0] == 148:
            pass
        self.assertGreaterEqual(feed.now - start, 90)
        self.assertLess(feed.now - start, 91)
        self.assertEqual(feed.state.status, LOCKED)
        self.assertEqual(feed.state.locked_bpm, 128)
        self.assertEqual(feed.series([127.5, 129, 128.4], beat_bpm=128), [128, 129, 128])  # now follows 128

    def test_hold_seconds_setting(self):
        feed = locked_at(148, hold_seconds=30)
        feed.seconds(128, 29)
        self.assertEqual(feed.state.status, HOLDING)
        feed.seconds(128, 2)
        self.assertEqual(feed.state.status, LOCKED)
        self.assertEqual(feed.state.locked_bpm, 128)

    def test_needs_8_matching_readings_even_with_a_short_hold_time(self):
        feed = locked_at(148, hold_seconds=5)
        for i in range(1, 8):  # one 128 every 3 s: the 5 s pass after 2 readings, but only 7 matches
            feed.now += 3
            self.assertEqual(feed.lock.update(128, feed.now), 148, i)
        feed.now += 3
        self.assertEqual(feed.lock.update(128, feed.now), 128)  # the 8th
        self.assertEqual(feed.state.status, LOCKED)

    def test_sparse_false_readings_are_never_accepted(self):
        feed = locked_at(148)
        for _ in range(30):  # one 120 every 10 s for 300 s, nothing in between
            feed.now += 10
            self.assertEqual(feed.lock.update(120, feed.now), 148)
        self.assertEqual(feed.state.status, HOLDING)
        self.assertLess(feed.state.held_for, 1)  # restarted at every reading

    def test_one_stray_reading_does_not_reset_the_candidate_two_do(self):
        feed = locked_at(148)
        feed.seconds(128, 20)
        held = feed.state.held_for
        feed.series([148])                 # one stray (the old tempo)
        feed.seconds(128, 5)
        self.assertEqual(feed.state.status, HOLDING)
        self.assertGreater(feed.state.held_for, held + 4)  # still the same candidate
        feed.series([175])                 # one stray of another tempo
        feed.seconds(128, 2)
        self.assertGreater(feed.state.held_for, held + 6)
        feed.series([148, 148])            # two in a row
        self.assertEqual(feed.state.status, LOCKED)
        self.assertIsNone(feed.lock.candidate)

    def test_two_other_readings_in_a_row_start_a_new_candidate(self):
        feed = locked_at(148)
        feed.seconds(128, 20)
        feed.series([110, 110])
        self.assertEqual(feed.state.status, HOLDING)
        self.assertEqual(feed.state.candidate_bpm, 110)
        self.assertLess(feed.state.held_for, 1)

    def test_a_gap_restarts_the_hold_time(self):
        feed = locked_at(148)
        feed.seconds(128, 50)
        feed.now += 5  # no beats for 5 s
        feed.series([128])
        self.assertLess(feed.state.held_for, 1)


class ReleaseTest(unittest.TestCase):

    def test_release_during_hold_accepts_the_candidate_then_relocks(self):
        feed = locked_at(148)
        feed.seconds(128, 10)
        self.assertEqual(feed.lock.release(), 128)  # sent at once by the app
        self.assertEqual(feed.state.status, ACQUIRING)
        sent = feed.beats(128, LOCK_BEATS - 1)
        self.assertEqual(set(sent), {128})          # passed through
        self.assertEqual(feed.state.status, ACQUIRING)
        feed.beats(128)
        self.assertEqual(feed.state.status, LOCKED)
        self.assertEqual(feed.state.locked_bpm, 128)
        feed.seconds(148, 5)                        # the old tempo is now the jump
        self.assertEqual(feed.state.status, HOLDING)

    def test_release_while_locked_returns_to_acquiring(self):
        feed = locked_at(148)
        self.assertIsNone(feed.lock.release())
        self.assertEqual(feed.state.status, ACQUIRING)
        self.assertEqual(feed.series([120])[0], 120)  # passed through again

    def test_configure(self):
        lock = TempoLock()
        lock.configure(False, 10, 90)
        self.assertEqual(lock.state(0).status, OFF)
        self.assertEqual(lock.update(120, 1), 120)
        lock.configure(True, 6, 45)
        self.assertEqual(lock.state(0).status, ACQUIRING)
        self.assertEqual((lock.max_jump, lock.hold_seconds), (6, 45))


if __name__ == "__main__":
    unittest.main()
