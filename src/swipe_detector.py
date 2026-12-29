"""Detect horizontal swipes from normalized, mirrored palm coordinates."""

from collections import deque
from math import isfinite
from time import monotonic


class SwipeDetector:
    WINDOW_FRAMES = 8
    COOLDOWN_SECONDS = 1.0

    def __init__(self, threshold=0.18):
        if not 0 < threshold <= 1:
            raise ValueError("threshold must be a fraction of the image width in (0, 1]")
        self.threshold = threshold
        self._samples = deque(maxlen=self.WINDOW_FRAMES)
        self._ready_at = 0.0

    def reset(self):
        """Discard the current trajectory and preserve the flip cooldown."""
        self._samples.clear()

    def update(self, palm_x):
        """Return PageDown, PageUp, or None for the current frame."""
        if not isfinite(palm_x):
            self.reset()
            return None

        now = monotonic()
        if now < self._ready_at:
            return None

        self._samples.append(palm_x)
        if len(self._samples) < self.WINDOW_FRAMES:
            return None

        displacement = self._samples[-1] - self._samples[0]
        if abs(displacement) <= self.threshold:
            return None

        self.reset()
        self._ready_at = now + self.COOLDOWN_SECONDS
        return "PageDown" if displacement > 0 else "PageUp"
