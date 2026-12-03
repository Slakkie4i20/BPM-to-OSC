"""Tempo lock: keeps false tempo readings (typically in breakdowns) away from Resolume.

Used only with sync on. Every detected beat's tempo reading goes through
TempoLock.update(), which returns the tempo to send:

ACQUIRING  every reading is sent, exactly as without the lock. After LOCK_BEATS
           consecutive readings within +-STABLE_BPM of their median it locks.
LOCKED     readings are folded to the lock's octave first (x2 or x0.5 if that
           brings them within max_jump, so 74 / 296 count as 148). Readings within
           +-max_jump of the reference (the median of the last LOCK_BEATS accepted
           readings) are sent as normal: pitch drift is followed, a single
           borderline reading can't drag the reference.
HOLDING    a reading further away: the last good tempo keeps being sent and the
           reading becomes the candidate. The candidate is accepted (locked onto)
           once its readings stayed within +-STABLE_BPM for hold_seconds, with at
           least MIN_MATCHES matching readings, no gap over MAX_GAP seconds and never
           MAX_MISSES non-matching readings in a row. Otherwise it is dropped.

release() accepts a held candidate at once and goes back to ACQUIRING.
Pure logic: the time of each reading is passed in, nothing here is thread safe.
"""
from collections import deque
from dataclasses import dataclass
from statistics import median

LOCK_BEATS = 8       # consistent readings needed to lock, and size of the reference window
STABLE_BPM = 2.0     # "consistent": within this of the median / the candidate
MIN_MATCHES = 8      # a candidate needs at least this many matching readings
MAX_GAP = 4.0        # seconds without a matching reading drop the candidate
MAX_MISSES = 2       # this many non-matching readings in a row drop the candidate

MAX_JUMP_DEFAULT = 10
HOLD_SECONDS_DEFAULT = 90

OFF, ACQUIRING, LOCKED, HOLDING = "off", "acquiring", "locked", "holding"


def fold(reading: float, target: float, tolerance: float = float("inf")) -> float:
    """reading, x2 or x0.5, whichever is closest to target, if that one is within tolerance"""
    best = min((reading, reading * 2, reading / 2), key=lambda r: abs(r - target))
    return best if abs(best - target) <= tolerance else reading


def consistent_suffix(readings) -> tuple:
    """Longest run at the end of readings that is within +-STABLE_BPM of its median,
    octave-folded to the latest reading. Returns (length, folded values of that run).
    """
    readings = list(readings)
    for n in range(len(readings), 0, -1):
        run = readings[-n:]
        folded = [fold(r, run[-1]) for r in run]
        m = median(folded)
        if all(abs(f - m) <= STABLE_BPM for f in folded):
            return n, folded
    return 0, []


@dataclass
class Candidate:
    """A tempo that differs from the lock and might be a real change"""
    mean: float
    start: float
    last_match: float
    matches: int = 1
    misses: int = 0  # non-matching readings in a row

    def matches_reading(self, reading: float):
        """the reading folded to the candidate, or None if it doesn't match"""
        folded = fold(reading, self.mean, STABLE_BPM)
        return folded if abs(folded - self.mean) <= STABLE_BPM else None

    def add(self, folded: float, now: float):
        self.mean += (folded - self.mean) / (self.matches + 1)
        self.matches += 1
        self.last_match = now
        self.misses = 0


@dataclass
class LockState:
    """Snapshot for the UI"""
    status: str                 # OFF, ACQUIRING, LOCKED or HOLDING
    locked_bpm: int = None      # LOCKED / HOLDING: the tempo being held
    candidate_bpm: int = None   # HOLDING: the different tempo held back
    held_for: float = 0.0       # HOLDING: seconds the candidate has been stable
    hold_seconds: int = HOLD_SECONDS_DEFAULT
    acquire_count: int = 0      # ACQUIRING: consistent readings so far (of LOCK_BEATS)


class TempoLock:

    def __init__(self, enabled=True, max_jump=MAX_JUMP_DEFAULT, hold_seconds=HOLD_SECONDS_DEFAULT):
        self.enabled = enabled
        self.max_jump = max_jump
        self.hold_seconds = hold_seconds
        self.reset()

    def configure(self, enabled: bool, max_jump: float, hold_seconds: float):
        """New settings. Switching it on or off starts over; the limits apply from the next reading."""
        changed = enabled != self.enabled
        self.enabled, self.max_jump, self.hold_seconds = enabled, max_jump, hold_seconds
        if changed:
            self.reset()

    def reset(self):
        """Back to ACQUIRING (START, STOP, sync switched back on)"""
        self.history = deque(maxlen=LOCK_BEATS)  # ACQUIRING: latest readings
        self.accepted = deque(maxlen=LOCK_BEATS)  # LOCKED: latest accepted (folded) readings
        self.candidate = None
        self.last_sent = None
        self.status = ACQUIRING

    @property
    def reference(self) -> float:
        return median(self.accepted)

    def update(self, reading: float, now: float) -> int:
        """One detected beat's tempo reading at time now (seconds). Returns the tempo to send."""
        if not self.enabled:
            return round(reading)
        if self.status == ACQUIRING:
            return self._acquire(reading)
        return self._locked(reading, now)

    def _acquire(self, reading: float) -> int:
        self.history.append(reading)
        count, folded = consistent_suffix(self.history)
        if count >= LOCK_BEATS:
            self.accepted = deque(folded, maxlen=LOCK_BEATS)
            self.status = LOCKED
        self.last_sent = round(reading)
        return self.last_sent

    def _locked(self, reading: float, now: float) -> int:
        folded = fold(reading, self.reference, self.max_jump)
        if abs(folded - self.reference) <= self.max_jump:
            # the locked tempo (or a drift of it): sent as normal
            self.accepted.append(folded)
            self.last_sent = round(folded)
            if self.candidate is not None:
                self._candidate_miss(None, now)
            return self.last_sent

        # too far away: keep sending the last good tempo, track the reading as a candidate
        self.status = HOLDING
        if self.candidate is None:
            self.candidate = Candidate(reading, now, now)
            return self.last_sent
        match = self.candidate.matches_reading(reading)
        if match is None:
            self._candidate_miss(reading, now)
            return self.last_sent
        if now - self.candidate.last_match > MAX_GAP:
            self.candidate = Candidate(reading, now, now)  # too sparse: start over
            return self.last_sent
        self.candidate.add(match, now)
        if self.candidate.matches >= MIN_MATCHES and now - self.candidate.start >= self.hold_seconds:
            self._lock_onto(self.candidate.mean)
        return self.last_sent

    def _candidate_miss(self, reading, now: float):
        """A reading that doesn't match the candidate (reading None: it matched the lock)"""
        self.candidate.misses += 1
        if self.candidate.misses < MAX_MISSES:
            return
        if reading is None:
            self.candidate = None
            self.status = LOCKED
        else:
            self.candidate = Candidate(reading, now, now)  # another different tempo: track that one

    def _lock_onto(self, bpm: float):
        self.accepted = deque([bpm] * LOCK_BEATS, maxlen=LOCK_BEATS)
        self.candidate = None
        self.status = LOCKED
        self.last_sent = round(bpm)

    def release(self):
        """Manual release: a held candidate is accepted at once. Returns the tempo to send now
        (the candidate), or None if nothing was held. Then ACQUIRING, relocks after LOCK_BEATS.
        """
        accepted = round(self.candidate.mean) if self.candidate is not None else None
        self.reset()
        if accepted is not None:
            self.last_sent = accepted
        return accepted

    def state(self, now: float) -> LockState:
        if not self.enabled:
            return LockState(OFF, hold_seconds=self.hold_seconds)
        if self.status == ACQUIRING:
            count, _ = consistent_suffix(self.history)
            return LockState(ACQUIRING, hold_seconds=self.hold_seconds, acquire_count=count)
        if self.status == HOLDING and self.candidate is not None:
            return LockState(HOLDING, self.last_sent, round(self.candidate.mean),
                             max(0.0, now - self.candidate.start), self.hold_seconds)
        return LockState(LOCKED, self.last_sent, hold_seconds=self.hold_seconds)
