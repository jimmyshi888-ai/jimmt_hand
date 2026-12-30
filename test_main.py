import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

import numpy as np

import app as web_console
import field_test
import main
from src.overlay import PresentationController

FRAME = np.zeros((72, 128, 3), np.uint8)


def hand(palm_x=0.5):
    return NS(landmark=[NS(x=palm_x, y=0.5, z=0.0) for _ in range(21)])


def detection(*hands):
    return NS(multi_hand_landmarks=list(hands) or None, multi_hand_world_landmarks=list(hands) or None)


class Base(unittest.TestCase):
    def setUp(self):
        self.backend = MagicMock()
        self.backend.size.return_value = (1920, 1080)
        self.hands = MagicMock()
        self.pipeline = main.GesturePipeline(
            self.hands, PresentationController(backend=self.backend))
        patcher = patch("main.classify", side_effect=lambda p: (
            (self.gesture, [True] * 5) if p else ("No_Hand", [])))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.gesture = "Open_Palm"

    def feed(self, *hands, **kwargs):
        self.hands.process.return_value = detection(*hands)
        return self.pipeline.process(FRAME, **kwargs)


class PipelineTests(Base):
    def test_right_swipe_sends_one_pagedown(self):
        events = [self.feed(hand(0.1 + i * 0.04)).event for i in range(12)]
        self.assertEqual([e for e in events if e], ["PageDown"])
        self.backend.press.assert_called_once_with("pagedown", _pause=False)

    def swipe_with_gap(self, gap_seconds=0.0):
        """揮到一半漏認兩幀（一幀 Unknown、一幀沒有手），再繼續揮。"""
        with patch("main.time.monotonic") as clock:
            clock.return_value = 100.0
            for _ in range(10):
                self.feed(hand(0.3))
            clock.return_value += gap_seconds
            self.gesture = "Unknown"
            events = [self.feed(hand(0.4)).event, self.feed().event]
            self.gesture = "Open_Palm"
            return events + [self.feed(hand(0.55)).event]

    def test_blurred_frames_do_not_cancel_swipe(self):
        self.assertEqual(self.swipe_with_gap(), [None, None, "PageDown"])

    def test_long_gap_cancels_swipe(self):
        self.assertEqual(self.swipe_with_gap(0.5), [None, None, None])

    def test_fist_locks_immediately_during_swipe(self):
        for _ in range(10):
            self.feed(hand(0.3))
        self.gesture = "Closed_Fist"
        self.assertEqual(self.feed(hand(0.3)).mode, "LOCKED")
        self.gesture = "Unknown"
        self.assertEqual(self.feed(hand(0.6)).mode, "LOCKED")

    def test_two_hands_lock(self):
        for _ in range(5):
            self.feed(hand())
        self.assertEqual(self.feed(hand(), hand()).mode, "LOCKED")

    def test_fist_stops_pen(self):
        self.gesture = "Pointing_Up"
        for _ in range(3):
            self.feed(hand(), tool="pen", draw=True)
        self.backend.mouseDown.assert_called_once()
        self.gesture = "Closed_Fist"
        self.assertEqual(self.feed(hand(), tool="pen", draw=True).mode, "LOCKED")
        self.backend.mouseUp.assert_called_once()


class PowerPointBackendTests(unittest.TestCase):
    def test_laser_always_starts_from_arrow(self):
        gui = MagicMock()
        backend = main.PowerPointBackend(gui)
        backend.hotkey("ctrl", "l", _pause=False)
        self.assertEqual([c.args for c in gui.hotkey.call_args_list], [("ctrl", "a"), ("ctrl", "l")])

    def test_failsafe_reaches_pyautogui(self):
        gui = MagicMock()
        main.PowerPointBackend(gui).FAILSAFE = False
        self.assertIs(gui.FAILSAFE, False)


class LoopTests(Base):
    def loop(self, reads, reopen=None):
        cap = MagicMock()
        cap.read.side_effect = reads
        hotkeys = MagicMock()
        hotkeys.poll.return_value = ("pen", True, False)
        with patch("main.draw_hud"):
            main.run(self.pipeline, cap, reopen, hotkeys=hotkeys)
        return cap

    def test_camera_loss_locks_releases_and_updates_console(self):
        self.gesture = "Pointing_Up"
        self.hands.process.return_value = detection(hand())
        cap = self.loop([(True, FRAME)] * 4 + [(False, None)])
        self.backend.mouseUp.assert_called_once()
        cap.release.assert_called()
        status = web_console.state.get_status()
        self.assertEqual((status["gesture"], status["mode"], status["camera_connected"]),
                         ("No_Hand", "LOCKED", False))
        self.assertIsNone(status["confidence"])
        self.assertEqual(status["last_event"], "Ctrl+P")

    def test_camera_reconnects(self):
        self.hands.process.return_value = detection(hand())
        replacement = MagicMock()
        replacement.isOpened.return_value = True
        replacement.read.side_effect = [(True, FRAME), (True, FRAME), KeyboardInterrupt]
        with self.assertRaises(KeyboardInterrupt):
            self.loop([(False, None)], reopen=lambda: replacement)
        replacement.release.assert_called()

    def test_error_in_loop_still_releases_mouse(self):
        self.gesture = "Pointing_Up"
        self.hands.process.side_effect = [detection(hand())] * 3 + [RuntimeError]
        with self.assertRaises(RuntimeError):
            self.loop([(True, FRAME)] * 4)
        self.backend.mouseUp.assert_called_once()


class FieldTestTests(unittest.TestCase):
    def test_save_and_summarize(self):
        common = dict(time="t", tester="A", distance="1.5", light="dim", latency_ms=20, fps=30)
        rows = [{**common, "item": i, "ok": ok, "total": n} for i, ok, n in (
            ("Closed_Fist", 100, 100), ("Open_Palm", 50, 100), ("Swipe_Left", 9, 10),
            ("Swipe_Right", 7, 10), ("False_Page", 1, 30))]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "raw.csv"
            field_test.save(rows[:2], path)
            field_test.save(rows[2:], path)
            with path.open(encoding="utf-8-sig") as handle:
                result, = field_test.summarize(field_test.csv.DictReader(handle))
        self.assertEqual((result["static"], result["swipe"], result["false_per_min"]), (75, 80, 2))


class ClassifierCalibrationTests(unittest.TestCase):
    """真實照片的 MediaPipe 關鍵點：校正前張手會被判成 Unknown。"""

    def test_real_hand_landmarks(self):
        import json
        from src.finger_utils import classify
        samples = json.loads(Path("test_landmarks.json").read_text(encoding="utf-8"))
        for expected, hands in samples.items():
            for points in hands:
                landmarks = [NS(x=x, y=y, z=z) for x, y, z in points]
                self.assertEqual(classify(landmarks)[0], expected)


if __name__ == "__main__":
    unittest.main()
