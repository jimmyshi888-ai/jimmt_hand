"""教室實境測試（組員四）：量測、記錄並產生簡報第 9 頁的圖表。

    python field_test.py run --distance 1.5 --light normal    量一種情境（約 3 分鐘）
    python field_test.py report                               彙整全部結果

距離：1 / 1.5 / 2（公尺）　光線：normal（正常照明）/ dim（微暗簡報室）
測試全程不會控制電腦。照畫面英文提示做動作，Esc 可中止（該次不存檔）。
"""

from __future__ import annotations

import argparse
import csv
import statistics
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

RESULTS = Path("results")
RAW = RESULTS / "field_test.csv"
FIELDS = ["time", "tester", "distance", "light", "item", "ok", "total", "latency_ms", "fps"]
STATIC = [("Closed_Fist", "MAKE A FIST"), ("Open_Palm", "OPEN PALM, HOLD STILL"),
          ("Pointing_Up", "POINT WITH INDEX FINGER")]
LIGHTS = {"normal": "正常照明", "dim": "微暗簡報室"}


class Aborted(Exception):
    pass


class Session:
    def __init__(self, cap, pipeline):
        self.cap, self.pipeline = cap, pipeline

    def phase(self, title, seconds, color=(255, 255, 255), stop_on_event=False):
        """顯示提示並辨識 seconds 秒，回傳 (每幀結果, fps)。"""
        import cv2
        from main import draw_hud

        results, start = [], time.perf_counter()
        while (elapsed := time.perf_counter() - start) < seconds:
            ok, frame = self.cap.read()
            if not ok:
                raise RuntimeError("攝影機讀取失敗")
            frame = cv2.flip(frame, 1)
            result = self.pipeline.process(frame)
            results.append(result)
            fps = len(results) / max(1e-6, time.perf_counter() - start)
            draw_hud(frame, self.pipeline.landmarks, result, fps)
            cv2.putText(frame, f"{title}  {seconds - elapsed:.0f}s", (20, frame.shape[0] - 30),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.1, color, 3, cv2.LINE_AA)
            cv2.imshow("Field Test", frame)
            if cv2.waitKey(1) & 255 == 27:
                raise Aborted
            if stop_on_event and result.event:
                break
        return results, len(results) / max(1e-6, time.perf_counter() - start)


def measure(session, swipes, idle_seconds):
    rows = []

    def record(item, ok, total, results, fps):
        latency = statistics.median(r.latency_ms for r in results)
        rows.append(dict(item=item, ok=ok, total=total,
                         latency_ms=round(latency, 1), fps=round(fps, 1)))
        print(f"  {item:<12} {ok}/{total}")

    for gesture, prompt in STATIC:
        session.phase(f"READY: {prompt}", 3)
        results, fps = session.phase(prompt, 5, (90, 220, 90))
        record(gesture, sum(r.gesture == gesture for r in results), len(results), results, fps)

    for item, expected, prompt in (("Swipe_Left", "PageUp", "SWIPE LEFT"),
                                   ("Swipe_Right", "PageDown", "SWIPE RIGHT")):
        hits, frames, rates = 0, [], []
        for number in range(1, swipes + 1):
            session.phase(f"FIST, THEN OPEN PALM ({number}/{swipes})", 2.5)
            session.pipeline.lock()
            results, fps = session.phase(prompt, 3, (90, 220, 90), stop_on_event=True)
            hits += results[-1].event == expected  # 沒觸發或方向相反都算失敗
            frames += results
            rates.append(fps)
        record(item, hits, swipes, frames, statistics.mean(rates))

    session.phase("READY: TALK AND GESTURE NATURALLY", 3)
    results, fps = session.phase("TALK AND GESTURE NATURALLY", idle_seconds, (60, 160, 255))
    # ok = 誤觸次數，total = 觀察秒數
    record("False_Page", sum(r.event in ("PageDown", "PageUp") for r in results),
           idle_seconds, results, fps)
    return rows


def run(args):
    import cv2
    from main import DryRunBackend, GesturePipeline, create_hands, open_camera
    from src.overlay import PresentationController

    cap = open_camera(args.camera)
    if not cap.isOpened():
        sys.exit("無法開啟攝影機")
    print(f"情境：{args.distance:g} m／{LIGHTS[args.light]}")
    try:
        with create_hands() as hands:
            controller = PresentationController(
                swipe_threshold=args.swipe_threshold, backend=DryRunBackend())
            rows = measure(Session(cap, GesturePipeline(hands, controller)),
                           args.swipes, args.idle)
    except Aborted:
        sys.exit("已中止，本次未存檔")
    finally:
        cap.release()
        cv2.destroyAllWindows()

    common = dict(time=datetime.now().isoformat(timespec="seconds"), tester=args.tester,
                  distance=f"{args.distance:g}", light=args.light)
    save([{**common, **row} for row in rows])
    print(f"已存到 {RAW}")


def save(rows, path=RAW):
    path.parent.mkdir(exist_ok=True)
    is_new = not path.exists()
    with path.open("a", newline="", encoding="utf-8-sig" if is_new else "utf-8") as handle:
        writer = csv.DictWriter(handle, FIELDS)
        if is_new:
            writer.writeheader()
        writer.writerows(rows)


def summarize(rows):
    """依（光線, 距離）彙整。成功率以總成功數除以總次數計算。"""
    groups = defaultdict(list)
    for row in rows:
        groups[row["light"], float(row["distance"])].append(row)

    def rate(items, names):
        chosen = [r for r in items if r["item"] in names]
        total = sum(int(r["total"]) for r in chosen)
        return 100 * sum(int(r["ok"]) for r in chosen) / total if total else None

    summary = []
    for (light, distance), items in sorted(groups.items(), key=lambda g: (g[0][0] != "normal", g[0][1])):
        idle = [r for r in items if r["item"] == "False_Page"]
        minutes = sum(float(r["total"]) for r in idle) / 60
        summary.append(dict(
            light=light, distance=distance,
            static=rate(items, [name for name, _ in STATIC]),
            swipe=rate(items, ["Swipe_Left", "Swipe_Right"]),
            latency=statistics.mean(float(r["latency_ms"]) for r in items),
            fps=statistics.mean(float(r["fps"]) for r in items),
            false_per_min=sum(int(r["ok"]) for r in idle) / minutes if minutes else None,
        ))
    return summary


def report(_args):
    if not RAW.exists():
        sys.exit("還沒有測試資料，請先執行 python field_test.py run …")
    with RAW.open(encoding="utf-8-sig") as handle:
        summary = summarize(csv.DictReader(handle))

    lines = ["| 光線 | 距離 | 靜態手勢辨識率 | 揮手翻頁成功率 | 處理時間 | FPS | 誤觸 |",
             "|---|---|---|---|---|---|---|"]
    for s in summary:
        lines.append(f"| {LIGHTS[s['light']]} | {s['distance']:g} m | {s['static']:.0f}% | "
                     f"{s['swipe']:.0f}% | {s['latency']:.0f} ms | {s['fps']:.0f} | "
                     f"{s['false_per_min']:.1f} 次/分 |")
    text = "\n".join(lines)
    (RESULTS / "summary.md").write_text(text + "\n", encoding="utf-8")
    print(text)
    chart(summary, RESULTS / "chart.png")
    print(f"\n圖表：{RESULTS / 'chart.png'}　表格：{RESULTS / 'summary.md'}")


def chart(summary, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["font.sans-serif"] = ["Microsoft JhengHei", "PingFang TC", "Heiti TC",
                                       "Noto Sans CJK TC", "Noto Sans CJK JP", "sans-serif"]
    distances = sorted({s["distance"] for s in summary})
    figure, axes = plt.subplots(1, 2, figsize=(11, 4.2), sharey=True, layout="constrained")
    for axis, key, title in zip(axes, ("static", "swipe"), ("靜態手勢辨識率", "揮手翻頁成功率")):
        for offset, light, color in ((-0.19, "normal", "#2563eb"), (0.19, "dim", "#94a3b8")):
            points = [(distances.index(s["distance"]) + offset, s[key])
                      for s in summary if s["light"] == light]
            if points:
                bars = axis.bar(*zip(*points), width=0.36, color=color, label=LIGHTS[light])
                axis.bar_label(bars, fmt="%.0f%%", padding=3)
        axis.set_xticks(range(len(distances)), [f"{d:g} m" for d in distances])
        axis.set_title(title, loc="left", fontweight="bold")
        axis.set_ylim(0, 112)
        axis.set_yticks([0, 50, 100], ["0%", "50%", "100%"])
        axis.spines[["top", "right"]].set_visible(False)
    axes[0].legend(frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.1), ncols=2)
    figure.savefig(path, dpi=200)
    plt.close(figure)


def main():
    parser = argparse.ArgumentParser(description="教室實境測試")
    commands = parser.add_subparsers(dest="command", required=True)
    test = commands.add_parser("run", help="測一種情境")
    test.add_argument("--distance", type=float, required=True, choices=(1, 1.5, 2))
    test.add_argument("--light", required=True, choices=LIGHTS)
    test.add_argument("--tester", default="", help="受測者代號")
    test.add_argument("--swipes", type=int, default=10, help="左右各揮幾次（預設 10）")
    test.add_argument("--idle", type=int, default=30, help="自然說話觀察秒數（預設 30）")
    test.add_argument("--camera", type=int, default=0)
    test.add_argument("--swipe-threshold", type=float, default=0.18)
    test.set_defaults(action=run)
    commands.add_parser("report", help="彙整結果").set_defaults(action=report)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
