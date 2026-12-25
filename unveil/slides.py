"""The order of a slideshow (no GUI): which photo comes next, with shuffle, repeat and
photos that can't be opened."""
from __future__ import annotations

import random

SECONDS = (2, 3, 5, 8, 10, 15, 30, 60)
DEFAULTS = {"seconds": 5, "fade": True, "shuffle": False, "repeat": True, "names": False}


def options(saved):
    """The saved choices, with the usual ones for anything missing or damaged."""
    out = dict(DEFAULTS)
    if isinstance(saved, dict):
        out.update({k: saved[k] for k, v in DEFAULTS.items() if type(saved.get(k)) is type(v)})
    if out["seconds"] not in SECONDS:
        out["seconds"] = DEFAULTS["seconds"]
    return out


class Slides:
    """Photos are numbers, 0 to n - 1. `order` holds whole rounds of n photos; with repeat on,
    another round is added when one end is reached, so going back shows what was shown."""

    def __init__(self, n, start=0, shuffle=False, repeat=True, rng=None):
        self.n, self.repeat, self.rng = n, repeat, rng or random.Random()
        self.bad = set()                      # photos that can't be opened: passed over
        self.set_shuffle(shuffle, start)

    @property
    def now(self):
        return self.order[self.pos]

    def place(self):
        """How many photos of this round have been shown, this one included."""
        return self.pos % self.n + 1

    def set_shuffle(self, on, start=None):
        """A new order from the photo shown now: shuffled, or as in the Library."""
        first = self.now if start is None else start
        self.shuffle = on
        self.order = list(range(self.n))
        self.pos = first
        if on:
            self.order.remove(first)
            self.rng.shuffle(self.order)
            self.order.insert(0, first)
            self.pos = 0

    def _round(self, end, beside):
        """One more round. Its photo at `end` (0 or -1) touches `beside`, so is another one."""
        r = list(range(self.n))
        if self.shuffle:
            self.rng.shuffle(r)
            if self.n > 1 and r[end] == beside:
                r[0], r[-1] = r[-1], r[0]
        return r

    def _find(self, d):
        """Where the next photo (d = 1) or the one before (-1) is, or None at an end."""
        if not set(range(self.n)) - self.bad - {self.now}:
            return None
        i = self.pos
        while True:
            i += d
            if self.repeat:
                if i < 0:
                    self.order[:0] = self._round(-1, self.order[0])
                    self.pos += self.n
                    i += self.n
                elif i >= len(self.order):
                    self.order += self._round(0, self.order[-1])
            elif i // self.n != self.pos // self.n:
                return None
            if self.order[i] not in self.bad:
                return i

    def peek(self, d):
        i = self._find(d)
        return None if i is None else self.order[i]

    def step(self, d):
        """Go to the next photo or the one before. Returns it, or None (and stays) at an end."""
        i = self._find(d)
        if i is None:
            return None
        self.pos = i
        return self.now

    def restart(self):
        """Back to the first photo of this round, after the last one."""
        self.pos = self.pos // self.n * self.n
        if self.now in self.bad:
            self.step(1)
        return self.now
