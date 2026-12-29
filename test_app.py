"""Unit tests for Member 3 Flask backend and Web Console (app.py)."""

import threading
import unittest

from app import ConsoleState, MockSimulator, create_app


class TestMember3Console(unittest.TestCase):
    def setUp(self):
        self.state = ConsoleState()
        self.mock = MockSimulator(self.state, interval_sec=60.0)
        self.app = create_app(shared_state=self.state, mock_simulator=self.mock)
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def test_index_renders_console(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("智慧手勢控制簡報系統", html)
        self.assertIn("/api/status", html)
        self.assertIn("/video_feed", html)

    def test_default_status_schema_and_no_cache(self):
        res = self.client.get("/api/status")
        self.assertEqual(res.status_code, 200)
        self.assertIn("no-store", res.headers.get("Cache-Control", ""))
        data = res.get_json()
        self.assertEqual(data["gesture"], "No_Hand")
        self.assertEqual(data["mode"], "LOCKED")
        self.assertIsNone(data["confidence"])
        self.assertEqual(data["fingers"], [])
        self.assertEqual(data["gate"], {"frames_required": 3, "frames_held": 0})
        self.assertFalse(data["camera_connected"])
        self.assertEqual(
            set(data["probabilities"].keys()),
            {"Closed_Fist", "Open_Palm", "Pointing_Up", "Unknown"},
        )

    def test_update_status_aligns_with_member1_outputs(self):
        # Member 1 rule-based mode: confidence is None, fingers has 5 booleans
        self.state.update_status(
            gesture="Open_Palm",
            mode="SWIPE",
            confidence=None,
            probabilities=None,
            fingers=[True, True, True, True, True],
            gate_count=3,
            gate_frames=3,
            last_event="PageDown",
            fps=29.5,
            latency_ms=11.2,
            source="live",
            score_type="unavailable",
        )
        data = self.client.get("/api/status").get_json()
        self.assertEqual(data["gesture"], "Open_Palm")
        self.assertEqual(data["mode"], "SWIPE")
        self.assertIsNone(data["confidence"])
        self.assertEqual(data["fingers"], [True, True, True, True, True])
        self.assertEqual(data["gate"]["frames_held"], 3)
        self.assertEqual(data["last_event"], "PageDown")
        self.assertEqual(data["score_type"], "unavailable")

    def test_post_status_valid_and_invalid(self):
        res = self.client.post(
            "/api/status",
            json={
                "gesture": "Pointing_Up",
                "mode": "POINTER",
                "confidence": 0.91,
                "probabilities": {
                    "Closed_Fist": 0.03,
                    "Open_Palm": 0.04,
                    "Pointing_Up": 0.91,
                    "Unknown": 0.02,
                },
                "fingers": [False, True, False, False, False],
                "gate_count": 3,
                "score_type": "calibrated",
            },
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["gesture"], "Pointing_Up")
        self.assertEqual(data["mode"], "POINTER")
        self.assertAlmostEqual(data["confidence"], 0.91, places=4)
        self.assertAlmostEqual(data["probabilities"]["Pointing_Up"], 0.91, places=4)

        bad = self.client.post("/api/status", json={"gesture": "Peace_Sign", "mode": "SWIPE"})
        self.assertEqual(bad.status_code, 400)

        missing = self.client.post("/api/status", json={"gesture": "Open_Palm"})
        self.assertEqual(missing.status_code, 400)

    def test_mock_control_switches_scenarios(self):
        res = self.client.post(
            "/api/mock", json={"gesture": "Closed_Fist", "auto_cycle": False}
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["gesture"], "Closed_Fist")
        self.assertEqual(data["mode"], "LOCKED")
        self.assertFalse(data["mock_auto_cycle"])

    def test_video_feed_no_frame_returns_204_and_streams_when_pushed(self):
        res_empty = self.client.get("/video_feed")
        self.assertEqual(res_empty.status_code, 204)

        fake_jpeg = b"\xff\xd8\xff\xe0TESTJPEG\xff\xd9"
        self.state.update_frame_jpeg(fake_jpeg)
        res_stream = self.client.get("/video_feed", buffered=False)
        self.assertEqual(res_stream.status_code, 200)
        self.assertIn("multipart/x-mixed-replace", res_stream.content_type)
        first_chunk = next(res_stream.response)
        self.assertIn(fake_jpeg, first_chunk)
        res_stream.close()

    def test_concurrent_reads_and_writes(self):
        errors = []

        def writer():
            try:
                for i in range(100):
                    g = "Open_Palm" if i % 2 == 0 else "Closed_Fist"
                    m = "SWIPE" if i % 2 == 0 else "LOCKED"
                    self.state.update_status(gesture=g, mode=m, fps=30.0)
            except Exception as exc:
                errors.append(exc)

        def reader():
            try:
                for _ in range(100):
                    snap = self.state.get_status()
                    self.assertIn(snap["mode"], ("LOCKED", "SWIPE", "POINTER"))
            except Exception as exc:
                errors.append(exc)

        t1 = threading.Thread(target=writer)
        t2 = threading.Thread(target=reader)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
