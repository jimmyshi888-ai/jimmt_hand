"""智慧手勢控制簡報系統：主程式（組員四，系統整合）

    python main.py                  正式模式：手勢會送出鍵盤／滑鼠事件
    python main.py --dry-run        演練模式：只辨識、不控制電腦
    python main.py --video a.mp4    用影片代替攝影機（自動為演練模式）

正式模式熱鍵（Windows，不需要切換視窗焦點）：
    F8 切換雷射筆／畫筆    按住 F9 落筆    F10 結束程式
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
import time
import webbrowser
from dataclasses import dataclass, field

import cv2

import app as web_console
from src.finger_utils import (
    MIN_DETECTION_CONFIDENCE,
    MIN_TRACKING_CONFIDENCE,
    SafetyGate,
    classify,
)
from src.overlay import PresentationController

MODE_COLORS = {"LOCKED": (60, 60, 220), "SWIPE": (90, 190, 60), "POINTER": (230, 150, 40)}
RECONNECT_SECONDS = 10.0
SWIPE_GRACE_SECONDS = 0.4  # 揮手模糊時，容許短暫認不出手勢


class DryRunBackend:
    """與 PyAutoGUI 介面相同，但不碰作業系統。"""

    FAILSAFE = True

    class FailSafeException(Exception):
        pass

    def size(self):
        return 1920, 1080

    def press(self, *args, **kwargs):
        pass

    hotkey = moveTo = mouseDown = mouseUp = press


class PowerPointBackend:
    """PyAutoGUI 加上一項修正：Ctrl+L 在 PowerPoint 是開關鍵，重新進入 POINTER
    再送一次可能反而關掉雷射筆。先送 Ctrl+A 回到箭頭，結果就固定是「開啟」。"""

    def __init__(self, gui=None):
        if gui is None:
            import pyautogui as gui
        self._gui = gui

    def __getattr__(self, name):
        return getattr(self._gui, name)

    @property
    def FAILSAFE(self):
        return self._gui.FAILSAFE

    @FAILSAFE.setter
    def FAILSAFE(self, value):
        self._gui.FAILSAFE = value

    def hotkey(self, *keys, **kwargs):
        if keys == ("ctrl", "l"):
            self._gui.hotkey("ctrl", "a", **kwargs)
        self._gui.hotkey(*keys, **kwargs)


@dataclass
class FrameResult:
    gesture: str
    mode: str
    fingers: list = field(default_factory=list)
    event: str | None = None
    latency_ms: float = 0.0  # 從取得影像到事件送出；不含攝影機曝光與傳輸


class GesturePipeline:
    """一幀影像進、一個 FrameResult 出。main.py 和 field_test.py 共用。"""

    def __init__(self, hands, controller):
        self.hands = hands
        self.gate = SafetyGate(frames=3)
        self.controls = controller
        self.landmarks = []
        self._swipe_until = 0.0

    def process(self, frame, *, tool="laser", draw=False) -> FrameResult:
        """frame 必須是已鏡像的 BGR 影像。"""
        start = time.perf_counter()
        result = self.hands.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        image_hands = result.multi_hand_landmarks or []
        world_hands = result.multi_hand_world_landmarks or []
        self.landmarks = image_hands

        # 剛好一隻手才算有效；沒有手或兩隻手都會鎖定。
        single = len(image_hands) == len(world_hands) == 1
        gesture, fingers = classify(world_hands[0].landmark if single else None)

        # 揮手中的模糊影像常變成 Unknown 或 No_Hand。短時間內保留翻頁軌跡，
        # 否則漏認一幀就得從頭累積。握拳、比食指或第二隻手仍會立即中斷。
        now = time.monotonic()
        blurred = (gesture in ("Unknown", "No_Hand") and len(image_hands) <= 1
                   and now < self._swipe_until)
        if blurred:
            mode = "SWIPE"
        else:
            mode = self.gate.update(gesture)
            self._swipe_until = now + SWIPE_GRACE_SECONDS if mode == "SWIPE" else 0.0

        event = None
        if single or not blurred:
            event = self.controls.update(
                mode, image_hands[0].landmark if single else None, tool=tool, draw=draw
            )
        latency = (time.perf_counter() - start) * 1000
        return FrameResult(gesture, mode, fingers, event, latency)

    def lock(self):
        """攝影機中斷或程式結束：回到鎖定並放開滑鼠鍵。"""
        self.gate.update("No_Hand")
        self._swipe_until = 0.0
        self.controls.reset()


class Hotkeys:
    """直接讀取按鍵狀態，所以 PowerPoint 在前景時也有效（僅 Windows）。"""

    F8, F9, F10 = 0x77, 0x78, 0x79

    def __init__(self):
        self.tool = "laser"
        self._f8_was_down = False
        self._user32 = None
        if os.name == "nt":
            import ctypes

            self._user32 = ctypes.windll.user32

    def _down(self, key):
        return bool(self._user32 and self._user32.GetAsyncKeyState(key) & 0x8000)

    def poll(self):
        """回傳 (tool, draw, quit)。"""
        f8 = self._down(self.F8)
        if f8 and not self._f8_was_down:
            self.tool = "pen" if self.tool == "laser" else "laser"
            print(f"[工具] {'畫筆' if self.tool == 'pen' else '雷射筆'}")
        self._f8_was_down = f8
        return self.tool, self._down(self.F9), self._down(self.F10)


def create_hands():
    import mediapipe as mp

    return mp.solutions.hands.Hands(
        max_num_hands=2,
        min_detection_confidence=MIN_DETECTION_CONFIDENCE,
        min_tracking_confidence=MIN_TRACKING_CONFIDENCE,
    )


def open_camera(index, width=640, height=480):
    # 許多筆電鏡頭在 1280x720 未壓縮時只有約 10 FPS；640x480 加 MJPG 較順暢。
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY)
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap


def draw_hud(frame, landmarks, result, fps, *, text=True):
    import mediapipe as mp

    for hand in landmarks:
        mp.solutions.drawing_utils.draw_landmarks(
            frame, hand, mp.solutions.hands.HAND_CONNECTIONS
        )
    if not text:
        return
    label = f"{result.mode} | {result.gesture} | {fps:.0f} FPS"
    font, scale = cv2.FONT_HERSHEY_SIMPLEX, frame.shape[1] / 1280
    cv2.putText(frame, label, (20, int(45 * scale)), font, scale, (0, 0, 0), 5, cv2.LINE_AA)
    cv2.putText(frame, label, (20, int(45 * scale)), font, scale,
                MODE_COLORS[result.mode], 2, cv2.LINE_AA)


def publish(result, gate, *, last_event, fps):
    web_console.update_status(
        gesture=result.gesture,
        mode=result.mode,
        fingers=result.fingers,
        confidence=None,  # 幾何規則沒有機率，不拿 MediaPipe 門檻充數
        probabilities=None,
        score_type="unavailable",
        gate_count=gate.count,
        gate_frames=gate.frames,
        last_event=last_event,
        fps=fps,
        latency_ms=result.latency_ms,
        source="live",
    )


def run(pipeline, cap, reopen, *, hotkeys, preview=False, frame_interval=0.0):
    """主迴圈。reopen 為 None 時（影片來源）讀到結尾就停止。"""
    fps, previous, last_event = 0.0, time.perf_counter(), None
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                pipeline.lock()
                web_console.set_camera_connected(False)
                publish(FrameResult("No_Hand", "LOCKED"), pipeline.gate,
                        last_event=last_event, fps=0.0)
                if reopen is None:
                    return
                cap.release()
                cap = reconnect(reopen, hotkeys)
                if cap is None:
                    return
                previous = time.perf_counter()
                continue

            frame = cv2.flip(frame, 1)
            tool, draw, quit_requested = hotkeys.poll()
            if quit_requested:
                return
            result = pipeline.process(frame, tool=tool, draw=draw)
            if result.event:
                last_event = result.event
                print(f"[事件] {result.event}（處理 {result.latency_ms:.0f} ms）")

            draw_hud(frame, pipeline.landmarks, result, fps, text=preview)  # 控制台網頁已有文字
            publish(result, pipeline.gate, last_event=last_event, fps=fps)
            web_console.update_frame(frame)
            if preview:
                cv2.imshow("Gesture Preview", frame)
                if cv2.waitKey(1) & 255 in (27, ord("q")):
                    return

            if frame_interval:
                time.sleep(max(0.0, frame_interval - (time.perf_counter() - previous)))
            now = time.perf_counter()
            instant = 1 / max(1e-6, now - previous)
            fps = instant if fps == 0 else 0.9 * fps + 0.1 * instant
            previous = now
    finally:
        pipeline.lock()
        web_console.set_camera_connected(False)
        cap.release()


def reconnect(reopen, hotkeys):
    print("[攝影機] 訊號中斷，已鎖定並嘗試重新連線…")
    deadline = time.monotonic() + RECONNECT_SECONDS
    while time.monotonic() < deadline:
        if hotkeys.poll()[2]:
            return None
        cap = reopen()
        if cap.isOpened() and cap.read()[0]:
            print("[攝影機] 已恢復")
            return cap
        cap.release()
        time.sleep(0.5)
    print("[攝影機] 無法恢復，程式結束")
    return None


def port_is_free(port):
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) != 0


def main():
    parser = argparse.ArgumentParser(description="智慧手勢控制簡報系統")
    parser.add_argument("--camera", type=int, default=0, help="攝影機編號（預設 0）")
    parser.add_argument("--video", help="用影片檔代替攝影機")
    parser.add_argument("--dry-run", action="store_true", help="只辨識，不控制鍵盤滑鼠")
    parser.add_argument("--preview", action="store_true", help="另開預覽視窗（會搶走 PowerPoint 焦點）")
    parser.add_argument("--no-browser", action="store_true", help="不自動開啟控制台網頁")
    parser.add_argument("--port", type=int, default=5000, help="控制台連接埠（預設 5000）")
    parser.add_argument("--swipe-threshold", type=float, default=0.18, help="翻頁位移門檻（畫面寬度比例）")
    args = parser.parse_args()

    if not port_is_free(args.port):
        sys.exit(f"連接埠 {args.port} 已被占用，請改用 --port 5050")
    if args.video:
        cap, reopen = cv2.VideoCapture(args.video), None
        interval = 1 / (cap.get(cv2.CAP_PROP_FPS) or 30)
    else:
        def reopen():
            return open_camera(args.camera)

        cap, interval = reopen(), 0.0
    if not cap.isOpened():
        sys.exit("無法開啟影像來源。請確認攝影機權限，並關閉 Teams、Zoom 等占用鏡頭的程式。")

    dry_run = args.dry_run or bool(args.video)
    controller = PresentationController(
        swipe_threshold=args.swipe_threshold, backend=DryRunBackend() if dry_run else PowerPointBackend()
    )
    web_console.start_server_background(host="127.0.0.1", port=args.port)
    url = f"http://127.0.0.1:{args.port}"
    print(f"[啟動] {'演練模式（不控制電腦）' if dry_run else '正式模式'}，控制台：{url}")
    print("[啟動] 結束請按 F10（Windows）或在此視窗按 Ctrl+C")
    if not args.no_browser:
        webbrowser.open(url)

    try:
        with create_hands() as hands:
            run(GesturePipeline(hands, controller), cap, reopen, hotkeys=Hotkeys(),
                preview=args.preview, frame_interval=interval)
    except KeyboardInterrupt:
        pass
    except controller._backend.FailSafeException:
        print("[緊急停止] 滑鼠移到螢幕角落，已停止控制")
    finally:
        controller.reset()
        cv2.destroyAllWindows()
        print("[結束] 已鎖定並釋放滑鼠")


if __name__ == "__main__":
    main()
