"""Run slide and pointer actions for the mode returned by SafetyGate."""

from math import isfinite

from .swipe_detector import SwipeDetector


class PresentationController:
    """Call update once per camera frame and reset when the session ends."""

    _POINTER_KEYS = {"laser": "l", "pen": "p"}
    _IMAGE_MIN = 0.1
    _IMAGE_MAX = 0.9
    _EMA_ALPHA = 0.2

    def __init__(self, *, swipe_threshold=0.18, backend=None):
        if backend is None:
            import pyautogui as backend

        self._backend = backend
        self._swipe = SwipeDetector(threshold=swipe_threshold)
        self._smoothed = None
        self._active_tool = None
        self._pen_down = False

    def update(self, mode, image_landmarks, *, tool="laser", draw=False):
        """Process 21 mirrored MediaPipe image landmarks, or None if unavailable.

        Return the shortcut sent this frame, or None. In pen mode, draw is an
        explicit signal from the caller to hold the left mouse button.
        """
        if mode == "LOCKED" or image_landmarks is None or len(image_landmarks) != 21:
            self.reset()
            return None

        if mode == "SWIPE":
            self._reset_pointer()
            palm_x = (image_landmarks[0].x + image_landmarks[9].x) / 2
            event = self._swipe.update(palm_x)
            if event is not None:
                self._backend.press(event.lower(), _pause=False)
            return event

        self._swipe.reset()
        if mode != "POINTER":
            self._reset_pointer()
            return None

        tip = image_landmarks[8]
        if not (isfinite(tip.x) and isfinite(tip.y)):
            self._reset_pointer()
            return None

        if tool not in self._POINTER_KEYS:
            self._reset_pointer()
            raise ValueError("tool must be 'laser' or 'pen'")

        drawing = tool == "pen" and draw
        if not drawing:
            self._release_pen()

        event = None
        if self._active_tool != tool:
            key = self._POINTER_KEYS[tool]
            self._backend.hotkey("ctrl", key, _pause=False)
            self._active_tool = tool
            event = f"Ctrl+{key.upper()}"

        x, y = self._smooth_tip(tip.x, tip.y)
        width, height = self._backend.size()
        screen_x = round(x * (width - 1))
        screen_y = round(y * (height - 1))
        # Keep all four corners available for PyAutoGUI's emergency stop.
        if width > 2 and screen_x in (0, width - 1) and screen_y in (0, height - 1):
            screen_x = 1 if screen_x == 0 else width - 2
        self._backend.moveTo(screen_x, screen_y, _pause=False)

        if drawing and not self._pen_down:
            self._backend.mouseDown(button="left", _pause=False)
            self._pen_down = True
        return event

    def reset(self):
        """Lock both controls and release any button held by this controller."""
        self._swipe.reset()
        self._reset_pointer()

    def _reset_pointer(self):
        self._smoothed = None
        self._active_tool = None
        self._release_pen()

    def _release_pen(self):
        if not self._pen_down:
            return

        try:
            self._backend.mouseUp(button="left", _pause=False)
        except self._backend.FailSafeException:
            # Even an emergency stop must release a button we pressed.
            enabled = self._backend.FAILSAFE
            self._backend.FAILSAFE = False
            try:
                self._backend.mouseUp(button="left", _pause=False)
            finally:
                self._backend.FAILSAFE = enabled
        self._pen_down = False

    def _smooth_tip(self, x, y):
        start, end = self._IMAGE_MIN, self._IMAGE_MAX
        mapped_x = (min(end, max(start, x)) - start) / (end - start)
        mapped_y = (min(end, max(start, y)) - start) / (end - start)
        if self._smoothed is None:
            self._smoothed = mapped_x, mapped_y
        else:
            old_x, old_y = self._smoothed
            alpha = self._EMA_ALPHA
            self._smoothed = (
                old_x + alpha * (mapped_x - old_x),
                old_y + alpha * (mapped_y - old_y),
            )
        return self._smoothed
