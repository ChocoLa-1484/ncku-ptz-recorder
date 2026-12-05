import sys
import os
import time
import multiprocessing as mp


def _run():
    from PyQt5.QtWidgets import QApplication, QMainWindow, QMessageBox
    from PyQt5.QtGui import QIcon

    from ui.main_window_ui import Ui_MainWindow
    from ui.single_camera_tab import PtzTabControl
    from ui.multi_camera_tab import MultiCameraTab
    from ui.playback_tab import PlaybackTab
    from utils.icons_utils import resource_path
    from recording.stream_thread import maybe_start_go2rtc, stop_go2rtc, wait_go2rtc_ready

    class Main(QMainWindow):
        def __init__(self):
            super().__init__()
            # 若 USE_GO2RTC=True：先啟動本機 go2rtc restream，再連相機（相機只被連一次）。
            # USE_GO2RTC=False 時 maybe_start_go2rtc() 直接回 None，等於沒這段。
            self._go2rtc_proc = maybe_start_go2rtc()
            if self._go2rtc_proc is not None:
                wait_go2rtc_ready(self._go2rtc_proc)   # 等 go2rtc 綁好 RTSP port 再連
            self.ui = Ui_MainWindow()
            self.ui.setupUi(self)
            # 選單列 / 狀態列都沒在用，藏起來把高度（約 40px）讓給畫面，小筆電比較塞得下
            self.ui.menubar.hide()
            self.ui.statusbar.hide()
            self.init_tabs()
            self.set_window_icon()

        def init_tabs(self):
            ptz_ips   = ["10.30.3.27", "10.30.3.28", "10.30.3.29", "10.30.3.30",
                         "10.30.3.31", "10.30.3.32", "10.30.3.33", "10.30.3.34"]
            ptz_names = [f"Ptz{i:02d}" for i in range(1, 9)]

            self.ptz_tab = PtzTabControl()
            self.ui.Two_d_Tab.addTab(self.ptz_tab, "單機攝影機")

            self.main_tab = MultiCameraTab(camera_ips=ptz_ips, camera_names=ptz_names)
            multi_idx = self.ui.Two_d_Tab.addTab(self.main_tab, "多機攝影機")

            self.playback_tab = PlaybackTab(camera_names=ptz_names)
            self.ui.Two_d_Tab.addTab(self.playback_tab, "同步播放")

            # 錄完不自動載入到同步播放分頁；使用者要看回放自己進 playback 按「選擇影片資料夾…」
            # 多機分頁點格子 → 跳到單機分頁並連線那台（可直接操作 PTZ）
            self.main_tab.cameraClicked.connect(self.open_camera_tab)
            # 啟動預設停在「多隻攝影機」（使用者關心的是多攝預覽，不是單機 PTZ 操作）
            self.ui.Two_d_Tab.setCurrentIndex(multi_idx)

            # 只在 playback 真的在「載入 + 等第一幀」期間暫停 live preview，避免那段
            # 8 路 ffmpeg 同時 QSV decoder init 撞爆 iGPU → CPU 軟解 fallback → 100%。
            # 載入完成、seek 完成、clear 之後立即恢復 live preview。
            self.playback_tab.previewsShouldPause.connect(
                lambda *_: self.main_tab.pause_previews("playback"))
            self.playback_tab.previewsShouldResume.connect(
                lambda *_: self.main_tab.resume_previews("playback"))

            # 只有眼前這個分頁的預覽連著（看不到的分頁斷開，省 iGPU / 網路 / 相機連線）：
            #   離開多機分頁 → 8 台的預覽斷開，切回來分批連回來
            #   離開單機分頁 → 單機那台的預覽斷開，切回來再連
            # 正在錄影的相機不受影響。放在 setCurrentIndex 之後才接，避免啟動時多跑一次暫停 / 恢復。
            self._closing = False
            self.ptz_tab.set_tab_active(self.ui.Two_d_Tab.currentWidget() is self.ptz_tab)
            self.ui.Two_d_Tab.currentChanged.connect(self._on_tab_changed)

        def _on_tab_changed(self, _index):
            cur = self.ui.Two_d_Tab.currentWidget()
            # 先斷要離開的、再連要進來的，避免兩邊同時佔著解碼器 / 連線
            if cur is not self.ptz_tab:
                self.ptz_tab.set_tab_active(False)
            if cur is not self.main_tab:
                self.main_tab.pause_previews("hidden")
            if cur is self.ptz_tab:
                self.ptz_tab.set_tab_active(True)
            if cur is self.main_tab:
                self.main_tab.resume_previews("hidden")

        def open_camera_tab(self, src, name):
            self.ui.Two_d_Tab.setCurrentWidget(self.ptz_tab)
            self.ptz_tab.show_camera(name)

        def set_window_icon(self):
            self.setWindowIcon(QIcon(resource_path('ui/icons/video-camera.png')))

        def _confirm_close_while_busy(self) -> bool:
            """錄影中 / 複製到 NAS 中按了關閉 → 先確認，避免誤關。回傳 True = 可以關。"""
            busy = [r for r in (self.main_tab.busy_reason(), self.ptz_tab.busy_reason()) if r]
            if not busy:
                return True
            ans = QMessageBox.question(
                self, "確定要關閉？",
                "\n".join(busy) + "\n\n"
                "關閉時會停止錄影，等錄影檔寫完、上傳到 NAS 後才關閉"
                "（等待時可按「強制關閉」）。\n\n確定要關閉嗎？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            return ans == QMessageBox.Yes

        def _all_stream_threads(self):
            ts = [t for t in self.main_tab.threads if t is not None]
            ts += list(getattr(self.main_tab, "_background_threads", []))
            if self.ptz_tab.stream_thread is not None:
                ts.append(self.ptz_tab.stream_thread)
            ts += list(self.ptz_tab._background_threads)
            return ts

        def _wait_for_finishing_workers(self):
            """關 App 前等錄過影的 worker 寫完檔尾、上傳完 NAS。worker 是 daemon 行程，
            不等的話 App 一結束就被收掉，上傳會中斷。可按「強制關閉」不等
            （沒上傳完的檔案下次啟動會搬到本機 PTZ recordings）。"""
            from PyQt5.QtCore import Qt
            from PyQt5.QtWidgets import QProgressDialog
            pending = [t for t in self._all_stream_threads() if t.finishing()]
            if not pending:
                return
            dlg = QProgressDialog(self)
            dlg.setWindowTitle("等待上傳完成")
            dlg.setCancelButtonText("強制關閉")
            dlg.setRange(0, 0)                      # 忙碌指示（不知道還要多久）
            dlg.setWindowModality(Qt.WindowModal)
            dlg.setMinimumDuration(0)
            dlg.setAutoClose(False)
            dlg.show()
            while pending and not dlg.wasCanceled():
                dlg.setLabelText(f"正在寫完錄影檔、上傳到 NAS，還有 {len(pending)} 台相機…\n"
                                 "完成後會自動關閉。")
                QApplication.processEvents()
                time.sleep(0.1)
                pending = [t for t in pending if t.finishing()]
            dlg.close()
            for t in pending:                        # 按了「強制關閉」
                print(f"[{t.camera_name}] 強制結束，未完成的上傳下次啟動會搬到本機 PTZ recordings")
                t.force_stop()

        def closeEvent(self, event):
            if self._closing:                        # 等待上傳時又按了關閉
                event.ignore()
                return
            if not self._confirm_close_while_busy():
                event.ignore()
                return
            self._closing = True
            if hasattr(self.ptz_tab, "stop_stream"):
                self.ptz_tab.stop_stream()
            if hasattr(self.main_tab, "close"):
                self.main_tab.close()
            if hasattr(self.playback_tab, "closeEvent"):
                self.playback_tab.closeEvent(None)
            self._wait_for_finishing_workers()
            for t in self._all_stream_threads():    # run() 都結束才放掉 QThread，避免結束時 crash
                t.wait(2000)
            stop_go2rtc(getattr(self, "_go2rtc_proc", None))
            super().closeEvent(event)

    _install_excepthook()
    _enable_high_dpi_scaling()
    app = QApplication(sys.argv)
    _warn_if_credentials_unset()
    window = Main()
    # cell 跟視窗寬高等比縮放（utils.ui_utils.fit_grid_cell_size），視窗最小可以很小。
    # 原本 1200×700 比小筆電的可用區域還大（1366×768 開 125% 縮放 ≈ 1093×614），
    # 視窗會超出螢幕、內容被擠壓 → 改成 960×540。
    window.setMinimumSize(960, 540)
    window.showMaximized()

    # 降低 Python GC 週期性 stop-the-world 造成的預覽抖動：8 路每秒配置數百個
    # QImage/QPixmap → cyclic GC 每隔幾秒做一次 full collection、暫停所有執行緒
    # ~60-90ms（= 順幾秒卡一下）。對策（業界常見、已驗證）：凍結啟動物件 +
    # 大幅拉高觸發門檻，讓 full GC 變很罕見。refcount 仍即時回收，不會漏記憶體。
    import gc
    gc.collect()
    gc.freeze()
    gc.set_threshold(50000, 500, 500)   # 預設 (700, 10, 10) → full GC 罕見很多

    sys.exit(app.exec_())


def _setup_utf8_console():
    """讓終端機的中文 log 不變亂碼。

    Windows 終端機預設字碼頁是 cp950（Big5），但 VS Code / 重導向 / 子行程
    各自用不同編碼輸出 → 中文變亂碼。統一成 UTF-8：
      1. 主控台字碼頁設 65001（UTF-8），程式結束時還原原本的字碼頁。
      2. 本行程 stdout/stderr 改用 UTF-8。
      3. PYTHONIOENCODING 寫進環境變數，multiprocessing spawn 出來的相機
         worker 行程會繼承，print 也是 UTF-8。
    """
    os.environ["PYTHONIOENCODING"] = "utf-8"
    if sys.platform == "win32":
        try:
            import ctypes, atexit
            k32 = ctypes.windll.kernel32
            old_cp = k32.GetConsoleOutputCP()
            if old_cp and old_cp != 65001 and k32.SetConsoleOutputCP(65001):
                atexit.register(k32.SetConsoleOutputCP, old_cp)
        except Exception:
            pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass   # 打包成 --noconsole 時 stream 可能是 None


def _enable_high_dpi_scaling():
    """筆電常把 Windows 顯示縮放設成 125% / 150%。Qt5 預設只放大字、不放大用像素寫死的
    寬高（錄影框 280px、radio 46px、瀏覽鈕 62px、單機右側面板…）→ 字被切掉、框被擠壓。
    開啟 Qt 的高 DPI 縮放，整個 UI 照 Windows 縮放比例等比放大。
    PassThrough：125% 就是 1.25 倍（預設 Round 會把 1.25 變 1、1.5 變 2）。
    必須在建立 QApplication 之前設定。"""
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QGuiApplication
    QGuiApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QGuiApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)   # 圖示不糊
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)


def _install_excepthook():
    """PyQt5 預設：slot / timer 裡沒接住的例外會呼叫 qFatal() → 整個 App 直接結束，
    錄影中也一樣（例如相機剛好斷線時按 PTZ 方向鍵）。改成只印出 traceback，App 繼續跑。"""
    import traceback

    def _hook(exc_type, exc, tb):
        print("[未處理的例外]", flush=True)
        traceback.print_exception(exc_type, exc, tb)

    sys.excepthook = _hook


def _warn_if_credentials_unset():
    """config.ini 不進版控，新 clone 的電腦常忘了填帳密。這時只有不需帳密的
    Ptz02 / Ptz06 有畫面、其他全部「連線失敗」，很容易誤以為是網路問題。
    啟動時先檢查，帳密是空的或還是範本值就直接跳視窗講清楚。"""
    from PyQt5.QtWidgets import QMessageBox
    from utils.app_config import get_camera_credentials
    from camera.camera_check import credentials_look_unset
    user, pwd = get_camera_credentials()
    if credentials_look_unset(user, pwd):
        print("[config] ⚠ 相機帳密未設定（config.ini 不存在或仍是範本值）")
        QMessageBox.warning(
            None, "相機帳密未設定",
            "config.ini 不存在，或帳密仍是範本值（your_camera_user / your_camera_password）。\n\n"
            "沒有正確帳密時，只有 Ptz02、Ptz06 會有畫面，其他相機都會連線失敗。\n\n"
            "請在程式資料夾把 config.example.ini 複製成 config.ini，填入相機帳密後重新啟動。")


def _chdir_to_app_dir():
    """ui/icons/、wsdl/、ffmpeg.exe、go2rtc.exe 都是相對工作目錄找的。
    從別的資料夾啟動（例如 python C:\\...\\main.py）會全部找不到 → 相機全連不上。
    開發模式下一律切到 main.py 所在資料夾；打包版資源在 _MEIPASS，不受影響。"""
    if not getattr(sys, "frozen", False):
        os.chdir(os.path.dirname(os.path.abspath(__file__)))


if __name__ == "__main__":
    _chdir_to_app_dir()
    _setup_utf8_console()
    os.environ.setdefault("OPENCV_VIDEOIO_TIMEOUT_MSEC", "5000")
    mp.freeze_support()
    _run()
