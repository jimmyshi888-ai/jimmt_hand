import unittest
from types import SimpleNamespace
from unittest.mock import call, patch, Mock

from src.overlay import PresentationController
from src.swipe_detector import SwipeDetector


def landmarks(palm_x=0.5, tip=(0.5, 0.5)):
    points = [SimpleNamespace(x=0.5, y=0.5) for _ in range(21)]
    points[0].x = palm_x - 0.05
    points[9].x = palm_x + 0.05
    points[8].x, points[8].y = tip
    return points


class SwipeDetectorTests(unittest.TestCase):
    def test_eight_frames_are_required_and_direction_matches_mirror(self):
        for start, step, action in ((0.75, -0.04, "PageUp"), (0.25, 0.04, "PageDown")):
            with self.subTest(action=action):
                detector = SwipeDetector()
                for frame in range(7):
                    self.assertIsNone(detector.update(start + frame * step))
                self.assertEqual(detector.update(start + 7 * step), action)

    def test_stationary_and_small_jitter_do_not_turn_pages(self):
        detector = SwipeDetector()
        for palm_x in [0.48, 0.5, 0.53, 0.47] * 8:
            self.assertIsNone(detector.update(palm_x))

    @patch("src.swipe_detector.monotonic")
    def test_cooldown_survives_reset_and_requires_fresh_frames(self, clock):
        clock.return_value = 10.0
        detector = SwipeDetector()
        for frame in range(7):
            detector.update(0.75 - frame * 0.04)
        self.assertEqual(detector.update(0.47), "PageUp")
        detector.reset()

        clock.return_value = 10.99
        for frame in range(8):
            self.assertIsNone(detector.update(0.25 + frame * 0.04))
        clock.return_value = 11.0
        for frame in range(7):
            self.assertIsNone(detector.update(0.25 + frame * 0.04))
        self.assertEqual(detector.update(0.53), "PageDown")


class PresentationControllerTests(unittest.TestCase):
    def setUp(self):
        self.mouse = Mock()
        self.mouse.size.return_value = (1001, 1001)
        self.controller = PresentationController(backend=self.mouse)

    def test_swipe_dispatch_uses_palm_center_and_returns_sent_key(self):
        for frame in range(7):
            result = self.controller.update("SWIPE", landmarks(palm_x=0.75 - frame * 0.04))
            self.assertIsNone(result)
        self.assertEqual(self.controller.update("SWIPE", landmarks(palm_x=0.47)), "PageUp")
        self.mouse.press.assert_called_once_with("pageup", _pause=False)

    def test_lock_discards_swipe_history(self):
        for frame in range(7):
            self.controller.update("SWIPE", landmarks(palm_x=0.75 - frame * 0.04))
        self.controller.update("LOCKED", landmarks())
        self.assertIsNone(self.controller.update("SWIPE", landmarks(palm_x=0.47)))
        self.mouse.press.assert_not_called()

    def test_pointer_smooths_positions_and_selects_tool_once(self):
        self.assertEqual(self.controller.update("POINTER", landmarks()), "Ctrl+L")
        self.assertIsNone(self.controller.update("POINTER", landmarks(tip=(0.9, 0.1))))
        self.mouse.hotkey.assert_called_once_with("ctrl", "l", _pause=False)
        self.assertEqual(
            self.mouse.moveTo.call_args_list,
            [call(500, 500, _pause=False), call(600, 400, _pause=False)],
        )

    def test_lock_resets_smoothing_and_clamps_out_of_range_coordinates(self):
        self.controller.update("POINTER", landmarks())
        self.controller.update("LOCKED", None)
        self.mouse.moveTo.assert_called_once()
        self.assertEqual(
            self.controller.update("POINTER", landmarks(tip=(-0.3, 1.2))), "Ctrl+L"
        )
        self.mouse.moveTo.assert_called_with(1, 1000, _pause=False)

    def test_pen_uses_explicit_draw_signal_and_releases_before_moving(self):
        points = landmarks()
        self.assertEqual(self.controller.update("POINTER", points, tool="pen"), "Ctrl+P")
        self.mouse.mouseDown.assert_not_called()
        self.controller.update("POINTER", points, tool="pen", draw=True)
        self.controller.update("POINTER", points, tool="pen", draw=True)
        self.mouse.mouseDown.assert_called_once_with(button="left", _pause=False)
        self.mouse.reset_mock()
        self.controller.update("POINTER", landmarks(tip=(0.6, 0.6)), tool="pen")
        self.assertEqual(
            self.mouse.method_calls,
            [call.mouseUp(button="left", _pause=False), call.size(),
             call.moveTo(525, 525, _pause=False)],
        )

    def test_losing_hand_while_drawing_releases_once(self):
        self.controller.update("POINTER", landmarks(), tool="pen", draw=True)
        self.mouse.reset_mock()
        self.controller.update("POINTER", None, tool="pen", draw=True)
        self.controller.update("LOCKED", None)
        self.assertEqual(self.mouse.method_calls, [call.mouseUp(button="left", _pause=False)])

    def test_invalid_tip_resets_and_never_moves_pointer(self):
        self.assertIsNone(self.controller.update("POINTER", landmarks(tip=(float("nan"), 0.5))))
        self.assertEqual(self.mouse.method_calls, [])

    def test_reset_can_release_pen_when_failsafe_is_triggered(self):
        class FailSafeError(Exception):
            pass

        self.mouse.FailSafeException = FailSafeError
        self.mouse.FAILSAFE = True
        self.controller.update("POINTER", landmarks(), tool="pen", draw=True)

        def release(**kwargs):
            if self.mouse.FAILSAFE:
                raise FailSafeError

        self.mouse.mouseUp.side_effect = release
        self.controller.reset()
        self.assertEqual(self.mouse.mouseUp.call_count, 2)
        self.assertTrue(self.mouse.FAILSAFE)


if __name__ == "__main__":
    unittest.main()
