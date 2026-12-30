# 智慧手勢控制簡報系統（整合版）

用筆電鏡頭辨識手勢，控制 PowerPoint 翻頁、雷射筆與畫筆，並在網頁控制台即時顯示狀態。

## 安裝（Windows、Python 3.11 64-bit）

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
```

以下指令的 `python` 都是指 `.\.venv\Scripts\python`。

## 執行

```powershell
python main.py --dry-run     # 演練：只辨識，不控制電腦。第一次請先跑這個
python main.py               # 正式：會送出鍵盤與滑鼠事件
```

瀏覽器會自動開啟控制台 http://127.0.0.1:5000 。正式模式啟動後，在**主要螢幕**放映 PowerPoint，並點一下放映畫面取得焦點。

| 手勢 | 模式 | 動作 |
|---|---|---|
| 握拳、其他手勢、沒有手、兩隻手 | LOCKED | 鎖定，不送出任何事件 |
| 五指張開，向右揮 | SWIPE | 下一頁（PageDown） |
| 五指張開，向左揮 | SWIPE | 上一頁（PageUp） |
| 只伸食指 | POINTER | 移動雷射筆或畫筆 |

揮手時影像容易模糊，因此翻頁模式容許 0.4 秒內短暫認不出手勢；握拳、比食指或出現第二隻手仍會立即中斷。

| 熱鍵（Windows，不必切換視窗） | 作用 |
|---|---|
| F8 | 切換雷射筆／畫筆 |
| 按住 F9 | 畫筆落筆，放開就抬筆 |
| F10 | 結束程式 |
| 滑鼠推到螢幕角落 | 緊急停止 |

**揮手訣竅：** 綠燈亮後停約 1 秒再揮（FPS 越低，要停越久）；揮完先握拳，再把手收回來。張著手收回，冷卻 1 秒後可能被當成反方向翻頁。

常用參數：`--camera 1` 換鏡頭、`--port 5050` 換連接埠、`--swipe-threshold 0.12` 讓翻頁更靈敏、`--preview` 另開預覽視窗（會搶走 PowerPoint 焦點，只在演練時用）。

## 教室實境測試

每種情境約 3 分鐘，共 6 種。照視窗的英文提示做動作，全程不會控制電腦。

```powershell
python field_test.py run --distance 1   --light normal
python field_test.py run --distance 1.5 --light normal
python field_test.py run --distance 2   --light normal
python field_test.py run --distance 1   --light dim
python field_test.py run --distance 1.5 --light dim
python field_test.py run --distance 2   --light dim
python field_test.py report
```

`report` 會產生 `results/summary.md`（表格）與 `results/chart.png`（圖表），用來填簡報第 9 頁。

- **靜態手勢辨識率**：每種手勢維持 5 秒，辨識正確的幀數比例。
- **揮手翻頁成功率**：左右各 10 次，3 秒內觸發且方向正確才算成功。
- **處理時間**：從取得影像到送出事件的中位數，**不含**鏡頭曝光、傳輸與 PowerPoint 反應時間。報告時請說「處理時間」。
- **誤觸**：自然說話比手勢 30 秒，每分鐘翻頁幾次。

翻頁門檻是「8 幀內移動畫面寬度的 18%」。站得越遠，同樣的手臂動作在畫面上越小，所以 2 m 可能揮不動。成功率偏低時，可加 `--swipe-threshold 0.12` 重測，並記下用了哪個值；`main.py` 也要用同一個值。

## 上台前檢查

1. 關閉 Teams、Zoom 等會占用鏡頭的程式。
2. 鏡頭只拍到講者一人的手；入鏡第二隻手會鎖定。
3. 用目前這台電腦與 PowerPoint 確認：左右揮、雷射筆連續開關三次、F8／F9 畫線、握拳停止。
4. 備案影片用螢幕錄影工具錄 1080p，存在本機，不依賴網路。

## 測試

```powershell
python -B -m unittest test_gate test_member2 test_app test_main
```

共 34 項：組員一 3、組員二 11、組員三 7、整合 13。

## 檔案

| 檔案 | 負責 |
|---|---|
| `src/finger_utils.py`、`demo.py`、`test_gate.py` | 組員一（門檻由組員四校正，見 `docs/門檻校正紀錄.md`） |
| `src/swipe_detector.py`、`src/overlay.py`、`test_member2.py` | 組員二（翻頁方向改為右揮下一頁，其餘未修改） |
| `app.py`、`templates/index.html`、`test_app.py` | 組員三，未修改 |
| `main.py`、`field_test.py`、`test_main.py` | 組員四 |
