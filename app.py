"""Flask backend and Web Console server for the Smart Hand-Gesture Presentation System.

Member 3 (Flask Backend & Web Console)
--------------------------------------
Provides:
- GET  /            : Responsive HTML5/CSS3/JS control console (templates/index.html)
- GET  /api/status  : Real-time JSON telemetry (gesture, confidence, mode, probabilities, fingers, gate)
- POST /api/status  : Optional HTTP state push (for decoupled processes or local testing)
- GET  /video_feed  : MJPEG live video stream fed by main.py or --camera mode
- POST /api/mock    : Mock simulator controls (active only when running in --mock mode)

Integration for Member 4 (main.py):
    import app as web_console
    web_console.start_server_background(host="127.0.0.1", port=5000)

    # Inside your OpenCV/MediaPipe frame loop:
    web_console.update_status(
        gesture=gesture,
        mode=mode,
        fingers=fingers,
        confidence=None,          # Rule-based classifier: keep None unless calibrated
        gate_count=gate.count,
        gate_frames=gate.frames,
        last_event=event_name,    # e.g. "PageDown", "PageUp", "Ctrl+L", or None
        fps=current_fps,
        latency_ms=frame_ms,
        source="live",
        score_type="unavailable",
    )
    web_console.update_frame(frame)
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from typing import Any

from flask import Flask, Response, jsonify, render_template, request

VALID_GESTURES = ("Closed_Fist", "Open_Palm", "Pointing_Up", "Unknown", "No_Hand")
DISPLAY_GESTURES = ("Closed_Fist", "Open_Palm", "Pointing_Up", "Unknown")
VALID_MODES = ("LOCKED", "SWIPE", "POINTER")
VALID_SCORE_TYPES = ("calibrated", "geometric_match", "mock", "unavailable")


def _clamp_unit(value: Any) -> float | None:
    if value is None:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if numeric != numeric:  # NaN check
        return None
    return round(max(0.0, min(1.0, numeric)), 4)


def _normalize_probabilities(raw: dict[str, Any] | None) -> dict[str, float | None]:
    if not isinstance(raw, dict):
        return {name: None for name in DISPLAY_GESTURES}
    return {name: _clamp_unit(raw.get(name)) for name in DISPLAY_GESTURES}


def _normalize_fingers(raw: Any) -> list[bool]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 5:
        return []
    return [bool(item) for item in raw]


class ConsoleState:
    """Thread-safe shared state between the CV/MediaPipe loop and Flask HTTP threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._frame_cond = threading.Condition(self._lock)
        self._frame_jpeg: bytes | None = None
        self._frame_seq: int = 0
        self._status: dict[str, Any] = {
            "gesture": "No_Hand",
            "confidence": None,
            "mode": "LOCKED",
            "probabilities": {name: None for name in DISPLAY_GESTURES},
            "fingers": [],
            "gate": {
                "frames_required": 3,
                "frames_held": 0,
            },
            "last_event": None,
            "fps": 0.0,
            "latency_ms": 0.0,
            "source": "idle",
            "score_type": "unavailable",
            "camera_connected": False,
            "updated_at": time.time(),
        }

    def update_status(
        self,
        *,
        gesture: str,
        mode: str,
        confidence: float | None = None,
        probabilities: dict[str, float | None] | None = None,
        fingers: list[bool] | tuple[bool, ...] | None = None,
        gate_count: int | None = None,
        gate_frames: int = 3,
        last_event: str | None = None,
        fps: float | None = None,
        latency_ms: float | None = None,
        source: str | None = None,
        score_type: str | None = None,
        camera_connected: bool | None = None,
    ) -> dict[str, Any]:
        if gesture not in VALID_GESTURES:
            raise ValueError(f"Unsupported gesture: {gesture!r}. Expected one of {VALID_GESTURES}")
        if mode not in VALID_MODES:
            raise ValueError(f"Unsupported mode: {mode!r}. Expected one of {VALID_MODES}")

        normalized_probs = _normalize_probabilities(probabilities)
        normalized_conf = _clamp_unit(confidence)
        if normalized_conf is None and probabilities is not None and gesture in normalized_probs:
            normalized_conf = normalized_probs[gesture]

        safe_frames_required = max(1, int(gate_frames))
        if gate_count is None:
            safe_frames_held = safe_frames_required if mode in ("SWIPE", "POINTER") else 0
        else:
            safe_frames_held = max(0, min(safe_frames_required, int(gate_count)))

        with self._lock:
            self._status["gesture"] = gesture
            self._status["mode"] = mode
            self._status["confidence"] = normalized_conf
            self._status["probabilities"] = normalized_probs
            self._status["fingers"] = _normalize_fingers(fingers)
            self._status["gate"] = {
                "frames_required": safe_frames_required,
                "frames_held": safe_frames_held,
            }
            if last_event is not None:
                self._status["last_event"] = str(last_event) if last_event != "" else None
            if fps is not None:
                self._status["fps"] = round(max(0.0, float(fps)), 1)
            if latency_ms is not None:
                self._status["latency_ms"] = round(max(0.0, float(latency_ms)), 1)
            if source is not None:
                self._status["source"] = str(source)
            if score_type is not None:
                if score_type not in VALID_SCORE_TYPES:
                    raise ValueError(f"Unsupported score_type: {score_type!r}")
                self._status["score_type"] = score_type
            if camera_connected is not None:
                self._status["camera_connected"] = bool(camera_connected)
            self._status["updated_at"] = round(time.time(), 3)
            return self._snapshot_unlocked()

    def set_camera_connected(self, connected: bool) -> None:
        with self._lock:
            self._status["camera_connected"] = bool(connected)
            if not connected:
                self._frame_jpeg = None
            self._status["updated_at"] = round(time.time(), 3)

    def update_frame_jpeg(self, jpeg_bytes: bytes) -> None:
        if not isinstance(jpeg_bytes, (bytes, bytearray)):
            raise TypeError("jpeg_bytes must be bytes or bytearray")
        with self._frame_cond:
            self._frame_jpeg = bytes(jpeg_bytes)
            self._frame_seq += 1
            self._status["camera_connected"] = True
            self._frame_cond.notify_all()

    def update_frame(self, frame: Any, jpeg_quality: int = 80) -> bool:
        """Accept either raw JPEG bytes or an OpenCV BGR numpy ndarray."""
        if frame is None:
            return False
        if isinstance(frame, (bytes, bytearray)):
            self.update_frame_jpeg(frame)
            return True

        try:
            import cv2  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "opencv-python is required to encode numpy frames; pass JPEG bytes instead."
            ) from exc

        ok, encoded = cv2.imencode(
            ".jpg",
            frame,
            [int(cv2.IMWRITE_JPEG_QUALITY), max(30, min(95, int(jpeg_quality)))],
        )
        if not ok:
            return False
        self.update_frame_jpeg(encoded.tobytes())
        return True

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot_unlocked()

    def wait_for_frame(self, last_seq: int, timeout: float = 1.0) -> tuple[bytes | None, int]:
        with self._frame_cond:
            if self._frame_seq == last_seq:
                self._frame_cond.wait(timeout=timeout)
            return self._frame_jpeg, self._frame_seq

    def _snapshot_unlocked(self) -> dict[str, Any]:
        snap = dict(self._status)
        snap["probabilities"] = dict(self._status["probabilities"])
        snap["fingers"] = list(self._status["fingers"])
        snap["gate"] = dict(self._status["gate"])
        return snap


class MockSimulator:
    """Offline gesture simulator for standalone UI verification and Slide 7/8 screenshots."""

    SCENARIOS: list[dict[str, Any]] = [
        {
            "gesture": "Closed_Fist",
            "mode": "LOCKED",
            "confidence": 0.94,
            "probabilities": {
                "Closed_Fist": 0.94,
                "Open_Palm": 0.02,
                "Pointing_Up": 0.02,
                "Unknown": 0.02,
            },
            "fingers": [False, False, False, False, False],
            "gate_count": 0,
            "last_event": "系統鎖定待機",
        },
        {
            "gesture": "Open_Palm",
            "mode": "SWIPE",
            "confidence": 0.92,
            "probabilities": {
                "Closed_Fist": 0.03,
                "Open_Palm": 0.92,
                "Pointing_Up": 0.03,
                "Unknown": 0.02,
            },
            "fingers": [True, True, True, True, True],
            "gate_count": 3,
            "last_event": "PageDown（下一頁）",
        },
        {
            "gesture": "Pointing_Up",
            "mode": "POINTER",
            "confidence": 0.89,
            "probabilities": {
                "Closed_Fist": 0.04,
                "Open_Palm": 0.04,
                "Pointing_Up": 0.89,
                "Unknown": 0.03,
            },
            "fingers": [False, True, False, False, False],
            "gate_count": 3,
            "last_event": "Ctrl+L（雷射筆定位）",
        },
        {
            "gesture": "Unknown",
            "mode": "LOCKED",
            "confidence": 0.61,
            "probabilities": {
                "Closed_Fist": 0.14,
                "Open_Palm": 0.15,
                "Pointing_Up": 0.10,
                "Unknown": 0.61,
            },
            "fingers": [False, True, True, False, False],
            "gate_count": 0,
            "last_event": "非指令手勢，已鎖定",
        },
        {
            "gesture": "No_Hand",
            "mode": "LOCKED",
            "confidence": None,
            "probabilities": {
                "Closed_Fist": 0.0,
                "Open_Palm": 0.0,
                "Pointing_Up": 0.0,
                "Unknown": 0.0,
            },
            "fingers": [],
            "gate_count": 0,
            "last_event": "無有效單手，安全鎖定",
        },
    ]

    def __init__(self, target_state: ConsoleState, interval_sec: float = 3.2) -> None:
        self.state = target_state
        self.interval_sec = interval_sec
        self._lock = threading.Lock()
        self._auto_cycle = True
        self._index = 1  # Start on Open_Palm (SWIPE) for clear initial presentation demo
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def auto_cycle(self) -> bool:
        with self._lock:
            return self._auto_cycle

    def apply_gesture(self, gesture: str) -> dict[str, Any]:
        for idx, scenario in enumerate(self.SCENARIOS):
            if scenario["gesture"] == gesture:
                with self._lock:
                    self._index = idx
                return self._push_scenario(scenario)
        raise ValueError(f"Unknown mock gesture: {gesture!r}")

    def set_auto_cycle(self, enabled: bool) -> bool:
        with self._lock:
            self._auto_cycle = bool(enabled)
            return self._auto_cycle

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._push_scenario(self.SCENARIOS[self._index])
        self._thread = threading.Thread(target=self._run, name="mock-simulator", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _push_scenario(self, scenario: dict[str, Any]) -> dict[str, Any]:
        return self.state.update_status(
            gesture=scenario["gesture"],
            mode=scenario["mode"],
            confidence=scenario["confidence"],
            probabilities=scenario["probabilities"],
            fingers=scenario["fingers"],
            gate_count=scenario["gate_count"],
            gate_frames=3,
            last_event=scenario["last_event"],
            fps=30.0,
            latency_ms=12.4,
            source="mock",
            score_type="mock",
            camera_connected=False,
        )

    def _run(self) -> None:
        while not self._stop_event.wait(self.interval_sec):
            with self._lock:
                if not self._auto_cycle:
                    continue
                self._index = (self._index + 1) % len(self.SCENARIOS)
                scenario = self.SCENARIOS[self._index]
            self._push_scenario(scenario)


def _start_member1_camera_loop(
    target_state: ConsoleState,
    camera_index: int = 0,
    member1_dir: str | None = None,
) -> threading.Event:
    """Optional standalone live-camera mode integrating Member 1's src/finger_utils.py directly."""
    if member1_dir:
        resolved = os.path.abspath(member1_dir)
        if resolved not in sys.path:
            sys.path.insert(0, resolved)

    try:
        import cv2  # type: ignore
        import mediapipe as mp  # type: ignore
        from src.finger_utils import (  # type: ignore
            MIN_DETECTION_CONFIDENCE,
            MIN_TRACKING_CONFIDENCE,
            SafetyGate,
            classify,
        )
    except ImportError as exc:
        raise RuntimeError(
            "Camera mode requires opencv-contrib-python, mediapipe==0.10.21, and Member 1's "
            "src/finger_utils.py (pass --member1-dir <path> if located elsewhere)."
        ) from exc

    stop_event = threading.Event()

    def _worker() -> None:
        cap = cv2.VideoCapture(camera_index)
        gate = SafetyGate(frames=3)
        prev_time = time.perf_counter()
        try:
            with mp.solutions.hands.Hands(
                max_num_hands=2,
                min_detection_confidence=MIN_DETECTION_CONFIDENCE,
                min_tracking_confidence=MIN_TRACKING_CONFIDENCE,
            ) as hands:
                while not stop_event.is_set() and cap.isOpened():
                    t0 = time.perf_counter()
                    ok, frame = cap.read()
                    if not ok:
                        target_state.set_camera_connected(False)
                        target_state.update_status(
                            gesture="No_Hand",
                            mode="LOCKED",
                            confidence=None,
                            probabilities=None,
                            fingers=[],
                            gate_count=0,
                            gate_frames=gate.frames,
                            last_event="攝影機讀取失敗，已鎖定",
                            source="camera_member1",
                            score_type="unavailable",
                            camera_connected=False,
                        )
                        break

                    frame = cv2.flip(frame, 1)
                    result = hands.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                    detected = result.multi_hand_landmarks or []
                    world = result.multi_hand_world_landmarks or []
                    landmarks = world[0].landmark if len(world) == 1 and len(detected) == 1 else None
                    gesture, fingers = classify(landmarks)
                    mode = gate.update(gesture)

                    for hand in detected:
                        mp.solutions.drawing_utils.draw_landmarks(
                            frame, hand, mp.solutions.hands.HAND_CONNECTIONS
                        )

                    badge_color = (50, 58, 198) if mode == "LOCKED" else (90, 122, 18)
                    cv2.putText(
                        frame,
                        f"{gesture} | {mode}",
                        (16, 36),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.85,
                        badge_color,
                        2,
                        cv2.LINE_AA,
                    )

                    now = time.perf_counter()
                    elapsed_ms = (now - t0) * 1000.0
                    fps = 1.0 / max(1e-6, now - prev_time)
                    prev_time = now

                    # Honor Member 1's rule: never treat MediaPipe handedness score as gesture confidence.
                    target_state.update_status(
                        gesture=gesture,
                        mode=mode,
                        confidence=None,
                        probabilities=None,
                        fingers=fingers,
                        gate_count=gate.count,
                        gate_frames=gate.frames,
                        fps=fps,
                        latency_ms=elapsed_ms,
                        source="camera_member1",
                        score_type="unavailable",
                        camera_connected=True,
                    )
                    target_state.update_frame(frame)
        finally:
            cap.release()
            target_state.set_camera_connected(False)

    thread = threading.Thread(target=_worker, name="member1-camera-loop", daemon=True)
    thread.start()
    return stop_event


def create_app(
    shared_state: ConsoleState | None = None,
    mock_simulator: MockSimulator | None = None,
) -> Flask:
    """Application factory for testability and clean integration."""
    flask_app = Flask(__name__, template_folder="templates")
    console_state = shared_state or ConsoleState()
    flask_app.config["CONSOLE_STATE"] = console_state
    flask_app.config["MOCK_SIMULATOR"] = mock_simulator

    @flask_app.route("/")
    def index() -> str:
        return render_template("index.html", mock_enabled=mock_simulator is not None)

    @flask_app.route("/api/status", methods=["GET"])
    def get_status() -> Response:
        payload = console_state.get_status()
        payload["mock_enabled"] = mock_simulator is not None
        if mock_simulator is not None:
            payload["mock_auto_cycle"] = mock_simulator.auto_cycle
        resp = jsonify(payload)
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        return resp

    @flask_app.route("/api/status", methods=["POST"])
    def post_status() -> tuple[Response, int] | Response:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "JSON object payload is required."}), 400
        if "gesture" not in data or "mode" not in data:
            return jsonify({"error": "Fields 'gesture' and 'mode' are required."}), 400
        try:
            updated = console_state.update_status(
                gesture=data["gesture"],
                mode=data["mode"],
                confidence=data.get("confidence"),
                probabilities=data.get("probabilities"),
                fingers=data.get("fingers"),
                gate_count=data.get("gate_count"),
                gate_frames=data.get("gate_frames", 3),
                last_event=data.get("last_event"),
                fps=data.get("fps"),
                latency_ms=data.get("latency_ms"),
                source=data.get("source", "api_push"),
                score_type=data.get("score_type", "unavailable"),
                camera_connected=data.get("camera_connected"),
            )
        except (ValueError, TypeError) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(updated)

    @flask_app.route("/api/mock", methods=["POST"])
    def control_mock() -> tuple[Response, int] | Response:
        if mock_simulator is None:
            return jsonify({"error": "Mock mode is not enabled on this server."}), 404
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            return jsonify({"error": "JSON object payload is required."}), 400

        if "auto_cycle" in data:
            mock_simulator.set_auto_cycle(bool(data["auto_cycle"]))

        if "gesture" in data:
            try:
                mock_simulator.apply_gesture(str(data["gesture"]))
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400

        payload = console_state.get_status()
        payload["mock_enabled"] = True
        payload["mock_auto_cycle"] = mock_simulator.auto_cycle
        return jsonify(payload)

    @flask_app.route("/video_feed", methods=["GET"])
    def video_feed() -> Response:
        def _generate():
            last_seq = -1
            while True:
                jpeg_bytes, last_seq = console_state.wait_for_frame(last_seq, timeout=1.0)
                if jpeg_bytes is None:
                    break
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n\r\n" + jpeg_bytes + b"\r\n"
                )

        # If no frame exists yet, return 204 so the UI cleanly displays standby/mock viewport.
        frame_now, _ = console_state.wait_for_frame(last_seq=-1, timeout=0.01)
        if frame_now is None:
            return Response(status=204)

        return Response(
            _generate(),
            mimetype="multipart/x-mixed-replace; boundary=frame",
            headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
        )

    @flask_app.route("/health", methods=["GET"])
    def health() -> Response:
        return jsonify({"ok": True, "service": "gesture-presentation-console"})

    return flask_app


# Default singleton state & Flask app for direct import by Member 4's main.py
state = ConsoleState()
app = create_app(shared_state=state)
_server_thread: threading.Thread | None = None


def update_status(**kwargs: Any) -> dict[str, Any]:
    """Convenience wrapper for Member 4's main.py."""
    return state.update_status(**kwargs)


def update_frame(frame: Any, jpeg_quality: int = 80) -> bool:
    """Convenience wrapper for Member 4's main.py (accepts BGR ndarray or JPEG bytes)."""
    return state.update_frame(frame, jpeg_quality=jpeg_quality)


def set_camera_connected(connected: bool) -> None:
    """Convenience wrapper for Member 4's main.py."""
    state.set_camera_connected(connected)


def start_server_background(host: str = "127.0.0.1", port: int = 5000) -> threading.Thread:
    """Start Flask in a daemon thread so Member 4's OpenCV main loop stays on the main thread."""
    global _server_thread
    if _server_thread is not None and _server_thread.is_alive():
        return _server_thread

    def _run() -> None:
        app.run(host=host, port=port, debug=False, use_reloader=False, threaded=True)

    _server_thread = threading.Thread(target=_run, name="flask-console", daemon=True)
    _server_thread.start()
    return _server_thread


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Smart Hand-Gesture Presentation Control — Member 3 Flask Web Console"
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=5000, help="Bind port (default: 5000)")
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--mock",
        action="store_true",
        help="Run built-in offline gesture simulator for UI testing and presentation screenshots.",
    )
    mode_group.add_argument(
        "--camera",
        action="store_true",
        help="Run live webcam loop using Member 1's src/finger_utils.py directly.",
    )
    parser.add_argument(
        "--camera-index", type=int, default=0, help="OpenCV camera index for --camera mode"
    )
    parser.add_argument(
        "--member1-dir",
        default=None,
        help="Path to Member 1's folder containing src/finger_utils.py (for --camera mode)",
    )
    args = parser.parse_args()

    run_mock = args.mock or (not args.camera)
    simulator: MockSimulator | None = None
    camera_stop: threading.Event | None = None

    if args.camera:
        camera_stop = _start_member1_camera_loop(
            state, camera_index=args.camera_index, member1_dir=args.member1_dir
        )
        run_app = create_app(shared_state=state, mock_simulator=None)
        print(f"[Console] Live camera mode (Member 1) -> http://{args.host}:{args.port}")
    elif run_mock:
        simulator = MockSimulator(state)
        simulator.start()
        run_app = create_app(shared_state=state, mock_simulator=simulator)
        print(f"[Console] Mock simulator mode -> http://{args.host}:{args.port}")
    else:
        run_app = app
        print(f"[Console] Standby server -> http://{args.host}:{args.port}")

    try:
        run_app.run(host=args.host, port=args.port, debug=False, use_reloader=False, threaded=True)
    finally:
        if simulator is not None:
            simulator.stop()
        if camera_stop is not None:
            camera_stop.set()


if __name__ == "__main__":
    main()
