"""Bar counter for the bar trigger.

It models Resolume's own tempo clock instead of counting detected beats: the
position starts at START / RESYNC BAR and advances at the last tempo that was
sent to Resolume. A missed beat therefore can't make it drift, and a tempo
change (TAP, +1, 1/2, ...) only changes the speed from that moment on, the
position in the bar carries on without a jump, just like in Resolume.

BarClock is pure logic (time is passed in), BarClockRunner drives it from a
background thread.
"""
import math
import threading
import time

BEATS_PER_BAR = 4
_EPS = 1e-6  # beats, absorbs float error when a wait ends exactly on a boundary


class BarClock:
    """Position in beats since the last start / resync, at a changing tempo.

    All methods take `now` in seconds (monotonic clock).
    """

    def __init__(self, bars: int = 16):
        self.bars = bars
        self.bpm = None  # None = no tempo sent yet, the position doesn't move
        self._beats = 0.0  # position at self._t
        self._t = None
        self._phrase = 0  # phrase index at the last poll

    def start(self, now: float):
        """Bar 1, beat 1, waiting for the first tempo"""
        self.bpm = None
        self._beats = 0.0
        self._t = now
        self._phrase = 0

    def beats(self, now: float) -> float:
        if self.bpm is None or self._t is None:
            return self._beats
        return self._beats + (now - self._t) * self.bpm / 60

    def set_bpm(self, bpm: float, now: float):
        """New tempo from `now` on, the position so far is kept"""
        self._beats = self.beats(now)
        self._t = now
        self.bpm = bpm

    def resync(self, now: float):
        """Back to bar 1, beat 1 (RESYNC BAR). Doesn't count as a phrase end."""
        self._beats = 0.0
        self._t = now
        self._phrase = 0

    def set_bars(self, bars: int, now: float):
        """Phrase length in bars. Re-maps the position, never fires by itself."""
        self.bars = bars
        self._phrase = self._phrase_index(now)

    def _phrase_index(self, now: float) -> int:
        return math.floor((self.beats(now) + _EPS) / (BEATS_PER_BAR * self.bars))

    def bar_in_phrase(self, now: float):
        """Current bar 1..bars, None while waiting for the first tempo"""
        if self.bpm is None:
            return None
        bar = math.floor((self.beats(now) + _EPS) / BEATS_PER_BAR)
        return bar % self.bars + 1

    def seconds_until_next_beat(self, now: float):
        """None while waiting for the first tempo"""
        if self.bpm is None:
            return None
        beats = self.beats(now)
        return (math.floor(beats + _EPS) + 1 - beats) * 60 / self.bpm

    def poll(self, now: float) -> bool:
        """True once when a phrase (bars * 4 beats) has ended since the last poll.
        Several missed phrase ends (e.g. after sleep) still give only one True.
        """
        index = self._phrase_index(now)
        if index > self._phrase:
            self._phrase = index
            return True
        return False


class BarClockRunner:
    """Runs a BarClock in a daemon thread that wakes on every beat.

    on_phrase() is called from that thread at every phrase end (keep it short),
    on_update(bar) after every beat and every change, with bar 1..N or None.
    """

    def __init__(self, bars: int, on_phrase, on_update, clock=time.monotonic):
        self.clock = BarClock(bars)
        self._on_phrase = on_phrase
        self._on_update = on_update
        self._now = clock
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None

    def start(self, bpm=None):
        """(Re)starts at bar 1, with a known tempo or waiting for set_bpm()"""
        self.stop()
        with self._lock:
            now = self._now()
            self.clock.start(now)
            if bpm:
                self.clock.set_bpm(bpm, now)
        self._stop.clear()
        self._wake.clear()
        self._thread = threading.Thread(target=self._run, name="bar-clock", daemon=True)
        self._thread.start()

    def stop(self):
        """Stops the thread, on_phrase() is not called after this returns"""
        self._stop.set()
        self._wake.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)
        self._thread = None

    @property
    def running(self) -> bool:
        return self._thread is not None

    def set_bpm(self, bpm: float):
        with self._lock:
            if bpm == self.clock.bpm:
                return
            self.clock.set_bpm(bpm, self._now())
        self._wake.set()

    def resync(self):
        with self._lock:
            self.clock.resync(self._now())
        self._wake.set()

    def set_bars(self, bars: int):
        with self._lock:
            self.clock.set_bars(bars, self._now())
        self._wake.set()

    def bar(self):
        with self._lock:
            return self.clock.bar_in_phrase(self._now())

    def _run(self):
        while not self._stop.is_set():
            with self._lock:
                now = self._now()
                phrase_end = self.clock.poll(now)
                bar = self.clock.bar_in_phrase(now)
                wait = self.clock.seconds_until_next_beat(now)
            if phrase_end and not self._stop.is_set():
                self._on_phrase()
            self._on_update(bar)
            self._wake.wait(wait)  # None: until a tempo arrives (or stop)
            self._wake.clear()
