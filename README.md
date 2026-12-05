# NCKU PTZ 錄影 / 同步播放 App

成大體育場多路 PTZ 網路攝影機的**即時預覽 + 同步錄影 + 多路同步回放**桌面程式。
PyQt5 GUI，錄影與解碼交給 ffmpeg 子行程，可選用 go2rtc 做本機 restream。

> 交接筆記（2026-09）：YOLO 偵測**尚未接上**，`playback_tab.py` 只留了 hook 接口
> （見[下方](#yolo-預留接口)）。目前打包版是「純錄影版」。

---

## 1. 需求

| 項目 | 版本 / 說明 |
|---|---|
| OS | Windows 10/11 |
| Python | **3.14**，裝在專案根目錄的 `.venv\`。建議用 [uv](https://docs.astral.sh/uv/) 建立（會自動下載 Python 3.14，不用另外安裝）。早期的 conda `ptz` 3.9 環境已棄用 |
| GPU | Intel iGPU（Iris Xe 等），預覽/回放解碼走 QSV（`h264_qsv`）。建議在 Windows 圖形設定把 `python.exe` / 打包後 exe 設「省電」強制走 iGPU。沒有 Intel iGPU 時 `recording/hwaccel.py` 會自動改用 NVIDIA CUDA（NVDEC），再不行才用 CPU 軟解；可用環境變數 `PTZ_HWACCEL=qsv/cuda/sw` 強制指定 |
| 網路 | **接場館區網**，與相機同網段（預設 `10.30.3.0/24`），RTSP 走 TCP。8 台 1080p120 合計約 50~65 Mbps；經 VPN / 校園路由（ping > 5 ms）實測只撐約 2 台，8 台同時錄每台只收到 2~5 成的幀。`check.bat` 第 7 項會檢查 |
| 硬碟 | 錄影檔很大（1080p120，~1.5 GB/分/路）；NAS 模式先寫本機 TEMP 再背景複製 |

外部執行檔（**很大、不進版控**；`start.bat` 第一次執行會自動下載，見 [2-2](#2-2-一鍵安裝)）：

| 檔案 | 版本 | 用途 |
|---|---|---|
| `ffmpeg.exe` | FFmpeg 8.1.1 essentials（gyan.dev） | 預覽解碼 + 錄影（`-c copy`） |
| `ffprobe.exe` | 同上 | 同步播放分頁探測影片長度 / fps |
| `go2rtc.exe` | go2rtc 1.9.14 | `USE_GO2RTC=True` 時的本機 restream |

---

## 2. 安裝

### 2-1. 取得程式碼

```bat
git clone https://github.com/ZhengMo1220/ncku-ptz-recorder.git
cd ncku-ptz-recorder
```

### 2-2. 一鍵安裝

**直接雙擊 `start.bat`**（或在終端機執行 `.\start.bat`）。第一次執行會自動完成全部安裝，然後開啟 App：

1. 建立 `.venv`（Python 3.14）：有 [uv](https://docs.astral.sh/uv/) 就用 uv（會自己下載 Python 3.14）；沒有 uv 但有 `py -3.14` 就用它；兩者都沒有會**自動安裝 uv**。
2. 安裝 `requirements.txt` 的套件。
3. 下載 `ffmpeg.exe` / `ffprobe.exe` / `go2rtc.exe`（[2-3](#2-3-外部執行檔必要) 的固定版本，下載後檢查 SHA-256）放到專案根目錄。
4. 沒有 `config.ini` 就從範本複製一份（**帳密還是要自己填**，見 [2-4](#2-4-相機帳密必要)）。

需要網路，大約 1~3 分鐘（主要是 ffmpeg 的 109 MB）。之後每次執行只做快速檢查（約 0.2 秒、**不需要網路**，現場沒外網也能啟動）：缺什麼才補什麼，`requirements.txt` 有改才重新安裝套件。

- 只想安裝、不開 App：執行 `install.bat`（可重複執行，只補缺的部分）。
- 實際的檢查 / 安裝邏輯在 `tools/setup_env.py`（只用標準函式庫）；要升級 ffmpeg / go2rtc 版本時改這個檔的網址和 SHA-256。
- `.venv` 壞掉或想重裝：刪掉 `.venv` 資料夾再執行 `start.bat`。

手動版：

```bat
uv venv --python 3.14 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```

> conda 也能用（`conda create -n ptz -c conda-forge python=3.14 pip`，`conda activate ptz` 後 `pip install -r requirements.txt`，再 `python main.py`）。`start.bat` 一律使用 `.venv`；`check.bat` / `tools\packing.bat` 在沒有 `.venv` 時會使用目前已啟用的 conda 環境。

### 2-3. 外部執行檔（必要）

這三個 exe 太大（ffmpeg/ffprobe 各約 100 MB），**不放在 GitHub**。`start.bat` / `install.bat` 會自動下載，以下是手動下載的備案（例如公司 / 學校網路擋自動下載時）。連結都是**已測試過的固定版本**（與開發機上的檔案逐位元組相同），請不要換成最新版：程式裡有針對 ffmpeg 8.x 的 QSV 行為做處理，新版未經測試。

| 步驟 | 下載（點了直接下載 zip） | 從 zip 裡取出 |
|---|---|---|
| ① | [ffmpeg-8.1.1-essentials_build.zip](https://github.com/GyanD/codexffmpeg/releases/download/8.1.1/ffmpeg-8.1.1-essentials_build.zip)（約 105 MB，gyan.dev 官方 GitHub 鏡像） | `ffmpeg-8.1.1-essentials_build\bin\` 裡的 **`ffmpeg.exe`**、**`ffprobe.exe`**（`ffplay.exe` 用不到） |
| ② | [go2rtc_win64.zip（v1.9.14）](https://github.com/AlexxIT/go2rtc/releases/download/v1.9.14/go2rtc_win64.zip)（約 7 MB） | 裡面唯一的 **`go2rtc.exe`** |

**放到專案根目錄**，也就是和 `main.py` 同一層：

```
ncku-ptz-recorder\
├─ main.py
├─ ffmpeg.exe      ← ①
├─ ffprobe.exe     ← ①
├─ go2rtc.exe      ← ②
├─ config.ini      ← 2-4 建立
├─ go2rtc.yaml
└─ ...
```

> 這三個檔名已列在 `.gitignore`，放進來也不會被 commit。
> 少了 `ffmpeg.exe` 會退回使用 PATH 上的 `ffmpeg`（版本不一定對）；少了 `go2rtc.exe` 終端機會印 `[go2rtc] 找不到 ...`，相機會連不上。
> 原始下載頁：[gyan.dev/ffmpeg/builds](https://www.gyan.dev/ffmpeg/builds/)、[go2rtc releases](https://github.com/AlexxIT/go2rtc/releases)。

### 2-4. 相機帳密（必要）

帳密**不進版控**。`start.bat` / `install.bat` 會從範本建立 `config.ini`（或手動 `copy config.example.ini config.ini`），用記事本打開填入實際帳密：

```ini
[camera]
username = 相機帳號
password = 相機密碼
```

- `config.ini` 已在 `.gitignore`，不會被 commit。
- 也可改用環境變數 `PTZ_CAMERA_USER` / `PTZ_CAMERA_PASS`（優先於 `config.ini`）。
- 這組帳密同時用在 RTSP 直連、ONVIF（PTZ / 起錄同步）以及 `go2rtc.yaml`（App 啟動 go2rtc 時以環境變數 `${PTZ_CAMERA_USER}` / `${PTZ_CAMERA_PASS}` 帶入）。
- 密碼若含 `@ : /` 等字元會讓 RTSP URL 解析錯誤，請避免。

> ⚠️ `wsdl/` 裡的 `xmlmime`、`envelope`、`include`、`addressing` **本來就沒有副檔名**，不要改名。
> 從 Google Drive 下載時這些檔可能被自動加上 `.xml`，會導致 ONVIF 報 `No such file or directory: ...\wsdl\xmlmime`，把副檔名拿掉即可。

---

### 2-5. 環境自我檢查（新電腦 / 到現場必跑）

```bat
.\check.bat
```

逐項檢查 Python 套件、三個 exe、`config.ini` 帳密、wsdl、**8 台 PTZ 直連（網路 + 帳密）**、go2rtc 轉流、**8 台同時收流（頻寬）**、解碼後端、NAS，每項印 `[ OK ]` / `[FAIL]` / `[WARN]` 和修正方式。最後一行顯示「全部通過」，App 開起來 8 台才會有畫面、錄影才不會掉幀。

> 單台連得上不代表 8 台能同時錄：第 7 項同時收 8 路 8 秒，任一台收到的幀 < 95% 就是頻寬不足（通常是沒接場館區網、走 VPN 或 Wi-Fi）。

**常見狀況：只有 Ptz02、Ptz06 有畫面，其他顯示「連線失敗」** → 這兩台相機不需要帳密，其他 6 台需要。代表 `config.ini` 沒建立、仍是範本值，或帳密打錯，不是網路問題。App 啟動時會跳「相機帳密未設定」視窗；連線失敗的格子也會用黃字寫出原因，例如「帳密錯誤（401）」或「網路不通」。

## 3. 執行

**終端機**（要在專案根目錄執行；`ui/icons/`、`wsdl/`、`ffmpeg.exe` 等都是相對於工作目錄找的）：

| 終端機 | 指令 |
|---|---|
| PowerShell（VS Code 預設） | `.\start.bat` 或 `.\.venv\Scripts\python.exe main.py` |
| 命令提示字元 cmd | `start.bat` 或 `.venv\Scripts\python.exe main.py` |
| 任何終端機（用 uv） | `uv run python main.py`（會自動使用專案的 `.venv`） |

> PowerShell 不會執行目前資料夾的檔案，所以要加 `.\`（打 `start.bat` 會說無法辨識）。
> 想先啟用環境再用 `python`：PowerShell 用 `.\.venv\Scripts\Activate.ps1`，cmd 用 `.venv\Scripts\activate.bat`。
終端機會印出每台相機的連線、錄影、NAS 複製 log，除錯時很有用。`start.bat` 會先做 [2-2](#2-2-一鍵安裝) 的快速檢查，再用 `.venv\` 啟動；App 異常結束時視窗會停住讓你看錯誤訊息。啟動預設停在「多機攝影機」分頁。

Windows 顯示縮放（125% / 150%，筆電常見）下整個 UI 等比放大（`main.py` 的 `_enable_high_dpi_scaling`）；以前只有字放大、框的寬度不變，按鈕和存檔位置的字會被切掉。

錄影中或還在複製到 NAS 時按關閉，會先跳確認視窗。確定關閉後會停止錄影，並跳「等待上傳完成」視窗等錄影檔寫完、上傳到 NAS 才真的關閉（`main.py` 的 `_wait_for_finishing_workers`）；NAS 卡住時可按「強制關閉」，沒上傳完的檔案下次開 App 會搬到本機 `PTZ recordings\`。

**VS Code**：

1. 安裝 Python 擴充套件（開啟資料夾時會依 `.vscode/extensions.json` 提示）。
2. `.vscode/settings.json` 已把直譯器預設為 `${workspaceFolder}\.venv`；右下角若沒顯示 `.venv`，`Ctrl+Shift+P` → **Python: Select Interpreter** 手動選。
3. `F5` 選 **Run PTZ Recorder (main.py)**（`.vscode/launch.json`，已把 `cwd` 設為專案根目錄）。

> 所有 `.bat` 檔刻意**只用 ASCII（英文）**。cmd 在 `chcp 65001` 下讀含中文的 bat 會切錯行、把半行字當指令執行（實測會誤跑 `ffmpeg`），修改時請勿加入中文。

> 不在相機網段（`10.30.3.0/24`）時程式仍可開啟，但預覽會是黑畫面、ONVIF 會印連線失敗，屬正常現象。

---

## 4. 三個分頁

| 分頁 | 檔案 | 功能 |
|---|---|---|
| 單機攝影機 | `ui/single_camera_tab.py` | 選一台相機看大畫面、ONVIF PTZ 方向/zoom 控制（限 `Ptz*`）、單路錄影。錄影中會顯示紅點 `recording_status_label`。「影像設定…」可直接調相機畫面（見下方「相機影像設定」）。切到別的分頁時這台的預覽會斷線（PTZ 連線保留），切回來再連；錄影中不斷 |
| 多機攝影機 | `ui/multi_camera_tab.py` | 2×4 格線同時預覽 8 台 `Ptz01~Ptz08`、勾選多台同步錄影、可勾選要不要連線（壓力測試承載上限）。點格子會跳到「單機攝影機」分頁並連線那台（可直接操作 PTZ）。切到其他分頁時 8 台的預覽會斷線，切回來後每台隔 0.3 秒連回來（見下方「預覽暫停」） |
| 同步播放 | `playback_tab.py` | 選一個錄影資料夾，依相機名前綴配對 mp4，8 路同步回放。依各檔第一幀的時間戳記（PTS `start_time`）對齊（`ALIGN_MODE = "pts"`），見下方「多路同步」 |

### 相機影像設定（單機分頁「影像設定…」）

連上 `Ptz*` 相機後按「影像設定…」，用 ONVIF Imaging 直接調相機本身的參數，大畫面立即看到效果，不必再開相機網頁：

- 亮度 / 對比 / 飽和度（0~100）、銳利度（0~31）、寬動態（WDR）、白平衡（自動 / 手動 + 紅藍增益 1~255）。**曝光**沒有透過 ONVIF 開放，要到相機網頁調。
- 寫入是 `ForcePersistence`：**存在相機裡、重開機也保留，使用這台相機的其他系統（轉播等）也會看到變化**。
- 某台相機第一次被 App 修改前，原始值會自動備份到 `camera_imaging_backup.json`（exe 或專案根目錄，已 gitignore），之後不會被覆蓋 →「還原成原始備份」永遠回得去。「復原本次修改」回到打開視窗時的值。
- 「從其他相機複製」可把某台的設定整組套到這台，方便 8 台統一色調。
- 韌體怪癖：數值必須以整數送出。送 `144.0` 時相機會讀回 `144.0.0`（無法解析），`camera/camera_imaging.py` 已一律送整數。

App 本身不改顏色：預覽 / 回放依串流標示的全幅 BT.709 轉 RGB（實測與標準轉換平均差 < 1 色階），8 台看起來不同是相機設定不同。

---

## 5. 架構概觀

### 預覽資料流（每路一份）

```
相機 RTSP ──> ffmpeg 子行程（-hwaccel qsv -c:v h264_qsv，iGPU 解碼）
           ──> -vf fps=N,hwdownload,format=nv12,scale=W:H ──> bgr24 rawvideo pipe
           ──> worker reader thread：cv2.imencode JPEG ──> mp.Queue（有界 jitter buffer）
           ──> StreamThread.run()：固定節拍器取最舊一張 ──> image_signal ──> QGraphicsView
```

- `recording/stream_thread.py`
  - `camera_worker_process`：獨立 **process**（`mp.Process`），跑 ffmpeg 預覽 + ffmpeg 錄影，靠三個 `mp.Queue`（frame / cmd / result）與主行程溝通。
  - `StreamThread(QThread)`：UI 端代理，把 worker 的 JPEG 幀丟上 GUI，並轉發 `start_recording` / `pause_preview` / `resume_preview` / `stop` 等指令。
- 錄影管線是 **`ffmpeg -i rtsp ... -c:v copy out.mp4`**（零解碼零編碼，直接抄 H.264 packet）。所以 `start_recording()` 的 `target_fps` / `frame_size` / `fourcc` 參數目前**沒有作用**，錄的是相機原生串流。

**預覽暫停**：只有眼前這個分頁的預覽連著（`main.py` 的 `_on_tab_changed`）。worker 收到 `pause_preview` 會結束預覽 ffmpeg，RTSP 連線跟著斷開（go2rtc 模式下沒人看的相機，go2rtc 也會斷開跟相機的連線）；worker 行程保留，恢復時只重開 ffmpeg。

- 單機分頁：離開時 `PtzTabControl.set_tab_active(False)` 暫停那台的預覽，切回來恢復。不在分頁時不自動重連；串流在這期間斷了，切回來馬上重連。
- 多機分頁：`MultiCameraTab.pause_previews(reason)` / `resume_previews(reason)`，兩個來源，全部解除才恢復，恢復時每台隔 0.3 秒：
  - `"hidden"`：切到其他分頁（單機 / 同步播放，`main.py` 的 `_on_tab_changed`）。多機畫面反正看不到，斷開可把 iGPU 解碼、網路頻寬留給眼前的分頁。
  - `"playback"`：同步播放分頁載入 / seek 等第一幀期間（避免 8 路回放 + 8 路預覽同時初始化 QSV 解碼器）。

兩個分頁都一樣：正在錄影的相機不受影響（錄影時預覽要不要開，照「錄影時保留預覽」）。多機分頁暫停期間不會連還沒連上的相機、也不會自動重連。

### go2rtc 模式（`USE_GO2RTC`，預設 `True`）

`recording/stream_thread.py` 頂端的 `USE_GO2RTC`：

- `True`：`main.py` 啟動時跑 `go2rtc.exe -config go2rtc.yaml`，所有 RTSP 改連 `rtsp://127.0.0.1:8554/<camera_name>`。每台相機只被 go2rtc 連**一次**再分流給預覽+錄影 → 錄影時開預覽較不掉幀。除錯頁：`http://127.0.0.1:1984`。
- `False`：直連相機（`rtsp://user:pwd@ip:554/stream0`），錄影時強制暫停預覽（相機被連兩次會掉幀）。

go2rtc 用 Windows Job Object 綁在 App 上（`utils/proc_utils.kill_with_this_process`）：App 當掉、被工作管理員結束、VS Code 停止除錯時，go2rtc 會跟著結束，錄影的 ffmpeg 收不到串流會在 1 秒內自己正常收尾（檔案完整），不會一直錄到硬碟滿。沒複製到 NAS 的錄影檔下次開 App 時會被移到本機 `PTZ recordings`（見 NAS staging）。直連模式（`USE_GO2RTC=False`）沒有這層保護。

錄影中某台出錯（起錄失敗、錄影 ffmpeg 中途結束）時，多機分頁會在那一格左上角標紅字「● 錄影中斷」，所有錯誤彙整在同一個視窗，不會每台各跳一個。標示在下次開始錄影時清掉。

go2rtc 模式下起錄時，`camera/onvif_sync.py` 的 `KeyframeSyncer` 會用 ONVIF `SetSynchronizationPoint` 命令 8 台同時送 I-frame。**實測（2026-11）這批相機會回應成功但不會真的插 I-frame**（關鍵幀仍固定每 1.000 s 一個），所以起錄仍會散 0~1 s（GOP 1 s），由回放對齊處理，見下方。

### 多路同步（錄影 → 回放）

- 多機分頁按「開始選取錄影」後，8 個錄影 ffmpeg 在同一時刻（`start_at − 2s` spin-wait）啟動；各檔的 PTS=0 就是這一刻。
- `-c copy` 會丟掉第一個 keyframe 之前的封包，所以每支檔的第一幀 PTS（`start_time`）= 該台等到 keyframe 的時間，0~1 s 不等。
- 同步播放以 PTS 為共同時間軸：從最晚開始的那支起播，各支往後跳 `共同起點 − 自己的 start_time`。
- 驗證方式：把同一段畫面推成 8 路（keyframe 相位各自錯開 0.13 s）、用 App 錄影，再逐幀比對回放畫面 → 8 路對齊誤差 ≤ 33 ms（回放 60 fps 的 1~2 格）。
- 舊作法「時長差 = 起錄差」（假設同時停錄）已棄用：實測 8 個 ffmpeg 同一毫秒收到 `q`，最後一幀仍差到 ~0.4 s，回放誤差最大 ~0.33 s。可在 `playback_tab.py` 把 `ALIGN_MODE` 改回 `"duration"`。

### NAS staging

NAS 模式錄影先寫 `%TEMP%\PTZ_staging\<session>\`，**停錄後**才由 daemon thread `shutil.copy2` 到 NAS（預設 `Z:\PTZ recordings`）。理由：8 路 1080p120 直寫 SMB 會掉 2~3% 幀。NAS 連不到時檔案改存本機。

**本機位置**一律是程式資料夾裡的 `PTZ recordings\`（開發版 = `ncku-ptz-recorder\PTZ recordings\`，打包版 = exe 旁邊；已 gitignore），見 `recording/save_location.py` 的 `LOCAL_RECORDINGS_DIR`。

**開始錄影前**會先檢查 NAS 路徑的根（如 `Z:\` 或 `\\server\share\`）是否存在（`recording/save_location.py`）；不存在就跳一次對話框，讓使用者選「改存本機」/「選擇資料夾…」/「取消錄影」，並自動把存檔位置切到「自訂」。若錄影途中 NAS 才斷線，停錄後所有相機的複製失敗會彙整成**一個**視窗（不再每台各跳一次）。

複製到 NAS 時先寫 `<檔名>.part`、完成才改名，中斷時 NAS 上不會留下看起來完整的半截檔。App 在錄影 / 複製途中被關閉或當掉時，staging 裡沒進 NAS 的檔案會在下次啟動時由 `rescue_staging_files()` 移到本機 `PTZ recordings\<session>\` 並跳視窗提示（舊版是 >24h 直接刪掉）。

勾「上傳 NAS 後本機也留一份」（多機、單機的存檔位置都有）：複製到 NAS 成功後，staging 檔不刪，改搬到本機 `PTZ recordings\<session>\`（TEMP 跟程式資料夾同一顆磁碟時只是改名，不多花時間）。只在 NAS 模式有效。

上傳進度和結果顯示在錄影時間的位置（多機分頁左上角、單機分頁錄影框）：上傳中顯示「上傳 NAS 中：x/8」，完成顯示綠色「✔ NAS 上傳完成 HH:MM（8 支）」，有失敗顯示紅色並跳一個彙整視窗。結果會一直留著，到下次開始錄影才清掉。

上傳時間參考（2026-11 實測）：每台 1080p120 約 7.2 Mbps ≈ **每分鐘 54 MB**，8 台 ≈ **每分鐘 430 MB**。1 Gbps 有線網路讀 NAS 約 108 MB/s，寫入抓 80~100 MB/s 估算：8 台錄 10 分鐘 ≈ 4.3 GB ≈ 45~55 秒，錄 1 小時 ≈ 26 GB ≈ 4.5~5.5 分鐘。筆電用 Wi-Fi 或 100 Mbps 網路會慢 3~10 倍。

---

## 6. 重要設定點

| 要改什麼 | 在哪 |
|---|---|
| go2rtc 開關 | `recording/stream_thread.py` → `USE_GO2RTC` |
| 相機 IP ↔ 名稱對應 | `main.py`（`Ptz01~08`）、`ui/single_camera_tab.py` → `_init_camera_map`（另有 `Rot01~20` / `Sti01~06`）、`go2rtc.yaml`（三處要一致） |
| RTSP / ONVIF 帳密 | `config.ini`（或環境變數 `PTZ_CAMERA_USER` / `PTZ_CAMERA_PASS`），由 `utils/app_config.py` 統一讀取；見 [2-4](#2-4-相機帳密必要) |
| 預設 NAS 路徑 | UI 上「存檔位置」欄位；預設字串在 `ui/multi_camera_tab.py` / `ui/single_camera_tab.py` 的 `r"Z:\PTZ recordings"` |
| 預覽 fps / 尺寸 | 建 `StreamThread` 時的 `ui_fps` / `preview_size` / `use_substream` |
| 回放顯示 fps | `playback_tab.py` → `DISPLAY_FPS` |

---

## 7. 打包

**用途**：把程式包成單一 `dist\PtzRecorder.exe`（約 178 MB，內含 Python、所有套件、ffmpeg/ffprobe/go2rtc、wsdl、圖示），複製到**沒有開發環境的電腦**（例如場館錄影機）雙擊即可執行。自己開發測試用 F5 / `start.bat` 即可，不需要打包；改了程式碼要重新打包，目標電腦上的 exe 才會更新。

```bat
.\tools\packing.bat   REM = (.venv / 已啟用的 conda 環境 / py -3.14) -m PyInstaller --clean --noconfirm main.spec
```

- 約 2 分鐘。需要 Python 3.14 環境且已裝 `pyinstaller`（`requirements.txt` 已包含）。
- 若專案根目錄有 `config.ini`，會一併打包進 exe；執行時也會**優先讀 exe 旁邊的 `config.ini`**，所以換帳密不用重新打包。⚠️ 打包進帳密的 exe 不要公開散布。
- `main.spec` 是 **onefile**（單一 `dist\PtzRecorder.exe`，執行時自解壓到暫存）。
- **打包前** `ffmpeg.exe` / `ffprobe.exe` / `go2rtc.exe` 要先放在專案根目錄（`main.spec` 的 `datas` 會把它們塞進 exe）。
- `main.spec` 明確 `excludes` 掉 `torch` / `ultralytics` / `tensorflow` 等（純錄影版）。之後要打包含 YOLO 的版本要改這裡。
- exe 圖示用 `ui/icons/video-camera.ico`（由 `video-camera.png` 轉出，含 16~256px）。不要改回 `.png`：PyInstaller 需要另裝 Pillow 才能轉 png，沒裝會直接打包失敗。
- `WARNING: Hidden import "sip" not found!` 可忽略（PyQt5 用的是 `PyQt5.sip`）。
- 已驗證（2026-11）：exe 複製到空資料夾單獨執行，8 台相機經內建 go2rtc 正常連線。

---

## 8. UI 檔維護（重要）

| 檔案 | 能否用 pyuic5 重生 |
|---|---|
| `ui/main_window_ui.py` | ✅ 可以（`tools\compile.bat` 會從 `ui/main_window.ui` 重生） |
| `ui/ptz_control_ui.py` | ❌ **不行，已改成手動維護** |

`ptz_control_ui.py` 原本是 pyuic5 產生的，但之後大量手改（`right_layout`、`record_layout`、錄影紅點、存檔面板掛載點…），對應的 `ptz_control.ui` 已與它脫節並移除。**要改這個版面直接編輯 `.py`**，跑 `pyuic5` 會把手加的東西全部蓋掉。

---

## 9. YOLO 預留接口

`playback_tab.py`：

```python
tab.set_annotate_hook(fn)   # fn: (frame_bgr: np.ndarray, cam_name: str) -> np.ndarray
```

每幀顯示前會呼叫 `fn`，回傳的 frame 取代原 frame 畫上 UI。目前沒有任何地方 set，所以不會跑。要接 YOLO：實作一個 hook（載模型、`model.predict`、畫框），在 `main.py` 建好 `playback_tab` 後呼叫 `set_annotate_hook`。dGPU/CUDA 與否取決於你裝的 `torch` build。

---

## 10. 已知限制 / TODO

- YOLO 尚未實作（見上）。
- 錄影參數 `target_fps` / `frame_size` / `fourcc` 在 `-c copy` 下無效，簽名待精簡。
- 相機清單 `Rot* / Sti* / Ptz*` 寫死在多個檔。

---

## 11. 檔案結構

```
── 根目錄：平常會用到的 ─────────────────────────────────────────────
main.py                     進入點；建三個分頁、啟動/收 go2rtc、GC 調校、關閉時等 NAS 上傳
start.bat                   一鍵啟動：先跑 install.bat /auto（快速檢查 / 自動安裝）再開 App
install.bat                 建 .venv (Python 3.14)、裝套件、下載 ffmpeg/ffprobe/go2rtc、建 config.ini
check.bat                   環境自我檢查（exe、帳密、8 台相機、go2rtc）
config.example.ini          相機帳密範本 → 複製成 config.ini（不進版控）
go2rtc.yaml                 go2rtc restream 設定（相機名 ↔ RTSP URL；帳密用 ${PTZ_CAMERA_USER}/${PTZ_CAMERA_PASS}）
requirements.txt            Python 套件
main.spec                   PyInstaller onefile 打包設定（tools\packing.bat 使用）
PTZ recordings\             本機錄影位置（執行後才出現，不進版控）
.vscode/                    VS Code 啟動設定（launch.json）與建議擴充套件

ui/                         畫面（PyQt 分頁、對話框、版面）
  main_window.ui / _ui.py   外框（QTabWidget），可 pyuic5 重生（tools\compile.bat）
  single_camera_tab.py      單機攝影機分頁
  multi_camera_tab.py       多機攝影機分頁
  playback_tab.py           同步播放分頁（含 _CameraDecoder：每路一支解碼 ffmpeg）
  imaging_dialog.py         「影像設定」視窗（亮度 / 對比 / 白平衡…）
  ptz_control_ui.py         單機分頁版面（手動維護！）
  ui_utils.py               _ensure_pixitem、格線大小計算
  icons/                    按鈕 / 視窗圖示（exe 圖示用 video-camera.ico）

recording/                  串流與錄影核心
  stream_thread.py          StreamThread + camera_worker_process + go2rtc 啟停 + NAS staging
  save_location.py          NAS 是否可用、本機錄影位置 LOCAL_RECORDINGS_DIR
  hwaccel.py                解碼硬體加速選擇（QSV / CUDA / 軟解）

camera/                     ONVIF 相機控制
  ptz_control.py            ONVIF PTZ 控制（AbsoluteMove）
  camera_imaging.py         ONVIF Imaging 讀寫 + 原始值備份（camera_imaging_backup.json）
  onvif_sync.py             go2rtc 模式的多相機起錄同步（SetSynchronizationPoint）
  camera_check.py           連線失敗時繞過 go2rtc 直連相機，判斷是帳密錯誤還是網路不通

utils/                      共用小工具（不依賴畫面）
  app_config.py             讀 config.ini / 環境變數取得相機帳密
  icons_utils.py            resource_path（開發 / PyInstaller 兩用）
  proc_utils.py             程序 / 埠工具、Job Object（go2rtc 跟 App 一起結束）

tools/                      安裝 / 檢查 / 打包腳本（從根目錄的 bat 呼叫，或直接雙擊）
  setup_env.py              install.bat 的實際邏輯（只用標準函式庫）
  check_env.py              check.bat 的實際邏輯
  compile.bat               只重生 ui\main_window_ui.py（勿碰 ptz_control_ui.py）
  packing.bat               打包成 dist\PtzRecorder.exe

wsdl/                       ONVIF WSDL（onvif_zeep 需要，路徑顯式指過去）
```
