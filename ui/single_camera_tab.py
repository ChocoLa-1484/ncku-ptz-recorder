import os
import time
import datetime
from typing import Optional

from PyQt5.QtWidgets import (
    QWidget, QGraphicsScene, QGraphicsView, QMessageBox,
    QGroupBox, QVBoxLayout, QHBoxLayout, QRadioButton, QLineEdit, QPushButton,
    QButtonGroup, QFileDialog, QSizePolicy, QCheckBox, QComboBox, QLabel,
)
from PyQt5.QtGui import QIcon, QFont
from PyQt5.QtCore import Qt, QThread, pyqtSignal, QTimer

from .ptz_control_ui import Ui_ptz_control
from recording.stream_thread import StreamThread, USE_GO2RTC
from recording.save_location import nas_reachable, ask_local_dir_when_nas_missing, LOCAL_RECORDINGS_DIR
from camera.ptz_control import ptzControl
from .imaging_dialog import ImagingDialog
from utils.icons_utils import resource_path

# health_timer：串流意外斷線時自動重連。間隔拉長到 15s（原本 5s 會讓連不上的
# 相機每 5 秒洗一次 log）；連續重連失敗這麼多次就放棄，直到使用者重新按「讀取串流」
# 或切換相機才歸零。
HEALTH_CHECK_INTERVAL_MS = 15000
MAX_RECONNECT_ATTEMPTS   = 3

# 方向鍵 / 縮放每按一次移動多少（ONVIF 座標，pan/tilt 範圍 -1~1，zoom 0~1）。
PTZ_STEP_OPTIONS = [
    ("微調 (1%)",  0.01),
    ("小 (2%)",    0.02),
    ("中 (5%)",    0.05),
    ("大 (10%)",   0.10),
    ("特大 (20%)", 0.20),
]
PTZ_STEP_DEFAULT_INDEX = 2   # 中 (5%)，跟原本 movement_step_size 一樣

class CameraConnectWorker(QThread):
    finished = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, ip):
        super().__init__()
        self.ip = ip

    def run(self):
        try:
            ctrl = ptzControl(IP=self.ip)
            self.finished.emit(ctrl)
        except Exception as e:
            self.failed.emit(str(e))

class PtzTabControl(QWidget):
    def __init__(self):
        super().__init__()
        self.ui = Ui_ptz_control()
        self.ui.setupUi(self)

        self.view = self._find_first_view()
        self.scene = QGraphicsScene(self)
        if self.view:
            self.view.setScene(self.scene)
            self.scene.setSceneRect(0, 0, self.view.width(), self.view.height())

        self.streaming = False
        self.stream_thread = None
        self.ptz_control = None
        self.connect_worker = None
        self._reconnect_fails = 0   # health_timer 連續重連失敗次數；達上限就停止重試
        self._nas_copies_pending = 0   # 目前這條串流還在複製到 NAS 的檔案數
        # 換相機 / 停止串流時還在收尾（寫檔尾、複製到 NAS）的舊串流：留著參考，
        # 關閉 App 時才知道要不要提醒「還在複製」
        self._background_threads = []
        # 切到別的分頁時預覽斷線（見 set_tab_active）。main.py 啟動時會設成實際狀態。
        self._tab_active = True
        self._preview_paused_hidden = False   # True = 因為離開分頁而暫停，回來要恢復

        self.record_timer = QTimer(self) 
        self.record_timer.setInterval(1000) 
        self.record_timer.timeout.connect(self._update_record_time)
        self.record_seconds = 0

        self._setup_icons()
        self._init_camera_map()
        self._build_save_location_panel()
        self._build_keep_preview_checkbox()
        self._build_step_selector()
        self._build_imaging_button()
        self._bind_ui()
        self._disable_control_buttons()
        if hasattr(self.ui, "recording_status_label"):
            self.ui.recording_status_label.setVisible(False)

        self.health_timer = QTimer(self)
        self.health_timer.setInterval(HEALTH_CHECK_INTERVAL_MS)
        self.health_timer.timeout.connect(self._check_stream_health)
        self.health_timer.start()

    def _find_first_view(self) -> QGraphicsView:
        views = self.findChildren(QGraphicsView)
        return views[0] if views else None

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.view:
            self.scene.setSceneRect(0, 0, self.view.width(), self.view.height())

    def _setup_icons(self):
        def set_icon(btn_attr, filename):
            if hasattr(self.ui, btn_attr):
                path = resource_path(f'ui/icons/{filename}')
                getattr(self.ui, btn_attr).setIcon(QIcon(path))
        set_icon("move_up_button", "up-arrow.png")
        set_icon("move_down_button", "down-arrow.png")
        set_icon("move_left_button", "left-arrow.png")
        set_icon("move_right_button", "right-arrow.png")
        set_icon("zoom_in_button", "zoom-in.png")
        set_icon("zoom_out_button", "zoom-out.png")

    def _init_camera_map(self):
        self.camera_map = {
            **{f"Rot{i:02d}": f"10.30.3.{i}" for i in range(1, 21)},
            **{f"Sti{i:02d}": f"10.30.3.{i+20}" for i in range(1, 7)},
            **{f"Ptz{i:02d}": f"10.30.3.{i+26}" for i in range(1, 9)},
        }
        if hasattr(self.ui, "camera_select_combobox"):
            self.ui.camera_select_combobox.clear()
            self.ui.camera_select_combobox.addItems(self.camera_map.keys())

    def _build_save_location_panel(self):
        """在 right_layout 的 record_groupBox 下方插入「存檔位置」面板。
        跟多相機分頁同樣三選一：NAS / 本機 / 自訂。"""
        if not hasattr(self.ui, "right_layout"):
            return

        self.path_groupBox = QGroupBox("存檔位置")
        self.path_groupBox.setFont(QFont("Arial", 11))
        self.path_groupBox.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        # 限制 groupbox 自然寬度，避免 lineedit 預設 sizeHint 把右 panel 撐出視窗
        self.path_groupBox.setMaximumWidth(320)

        path_layout = QVBoxLayout(self.path_groupBox)
        path_layout.setSpacing(6)
        path_layout.setContentsMargins(8, 10, 8, 8)

        _rb_w = 46  # 三行 radio 寬度對齊用
        _le_max = 220  # lineedit 最大寬度（避免 QLineEdit 預設 17 ex sizeHint 把 panel 撐爆）

        # NAS row
        nas_row = QHBoxLayout(); nas_row.setSpacing(6)
        self.radio_nas = QRadioButton("NAS")
        self.radio_nas.setFont(QFont("Arial", 10)); self.radio_nas.setFixedWidth(_rb_w)
        self.nas_path_edit = QLineEdit(r"Z:\PTZ recordings")
        self.nas_path_edit.setFont(QFont("Arial", 10))
        self.nas_path_edit.setMaximumWidth(_le_max)
        nas_row.addWidget(self.radio_nas); nas_row.addWidget(self.nas_path_edit)

        # 自訂 row
        custom_row = QHBoxLayout(); custom_row.setSpacing(6)
        self.radio_custom = QRadioButton("自訂")
        self.radio_custom.setFont(QFont("Arial", 10)); self.radio_custom.setFixedWidth(_rb_w)
        self.path_lineedit = QLineEdit()
        self.path_lineedit.setPlaceholderText("選擇資料夾...")
        self.path_lineedit.setReadOnly(True)
        self.path_lineedit.setStyleSheet("background: #f5f5f5;")
        self.path_lineedit.setMaximumWidth(_le_max - 66)  # 同 row 還要塞「瀏覽」62px
        btn_browse = QPushButton("瀏覽...")
        btn_browse.setFixedWidth(62)
        btn_browse.clicked.connect(self._browse_save_path)
        self.custom_path_widget = QWidget()
        _cpl = QHBoxLayout(self.custom_path_widget)
        _cpl.setContentsMargins(0, 0, 0, 0); _cpl.setSpacing(4)
        _cpl.addWidget(self.path_lineedit); _cpl.addWidget(btn_browse)
        # 永遠顯示，讓三行長度對齊；沒選自訂時 disable 互動，視覺上 grey out。
        custom_row.addWidget(self.radio_custom); custom_row.addWidget(self.custom_path_widget)

        self.radio_nas.setChecked(True)

        self.save_location_group = QButtonGroup(self)
        self.save_location_group.addButton(self.radio_nas,    0)
        self.save_location_group.addButton(self.radio_custom, 2)

        # NAS 模式：上傳到 NAS 後本機也留一份（程式資料夾PTZ recordings）。沒勾 = 上傳完刪掉本機暫存
        self.chk_keep_local = QCheckBox("上傳 NAS 後本機也留一份")
        self.chk_keep_local.setFont(QFont("Arial", 10))
        self.chk_keep_local.setToolTip(
            "勾選：錄影先存本機，複製到 NAS 後，本機檔案移到\n"
            + os.path.join(LOCAL_RECORDINGS_DIR, "<錄影時間>") + " 保留。\n"
            "不勾：複製到 NAS 成功後刪除本機暫存檔。")

        path_layout.addLayout(nas_row)
        path_layout.addWidget(self.chk_keep_local)
        path_layout.addLayout(custom_row)

        # 切換 radio 時，連帶把對應的路徑欄位 enable/disable，並 grey 掉沒選中的
        def _sync_path_enables():
            self.nas_path_edit.setEnabled(self.radio_nas.isChecked())
            self.chk_keep_local.setEnabled(self.radio_nas.isChecked())
            self.custom_path_widget.setEnabled(self.radio_custom.isChecked())
        self.radio_nas.toggled.connect(_sync_path_enables)
        self.radio_custom.toggled.connect(_sync_path_enables)
        _sync_path_enables()  # 初始狀態
        self.custom_save_dir: Optional[str] = None

        # 插到 record_groupBox 之後（如果找得到），否則放在 right_layout 尾端
        inserted = False
        if hasattr(self.ui, "record_groupBox"):
            idx = self.ui.right_layout.indexOf(self.ui.record_groupBox)
            if idx >= 0:
                self.ui.right_layout.insertWidget(idx + 1, self.path_groupBox)
                inserted = True
        if not inserted:
            self.ui.right_layout.addWidget(self.path_groupBox)

    def _build_keep_preview_checkbox(self):
        """在錄影 groupBox 內補一個「錄影時保留預覽」選項（同多相機分頁策略）。
        go2rtc 模式（相機只連一次再分流）下保留預覽不影響 120fps；取消勾選則錄影
        期間暫停預覽、省下 iGPU 解碼，停錄後自動恢復。直連模式保留預覽會讓相機被連
        兩次而掉幀 → 此選項停用並強制暫停。"""
        self.chk_keep_preview = QCheckBox("錄影時保留預覽")
        self.chk_keep_preview.setFont(QFont("Arial", 10))
        self.chk_keep_preview.setChecked(USE_GO2RTC)
        if USE_GO2RTC:
            self.chk_keep_preview.setToolTip(
                "勾選：錄影時預覽持續顯示（透過 go2rtc，不影響 120fps）。\n"
                "取消：錄影時暫停預覽以省下 iGPU 解碼，停錄後自動恢復。")
        else:
            self.chk_keep_preview.setEnabled(False)
            self.chk_keep_preview.setToolTip(
                "需啟用 go2rtc 才能在錄影時保留預覽；\n"
                "直連模式下保留預覽會讓相機被連兩次而掉幀，故強制暫停。")
        # 放進錄影 groupBox 的 record_layout 第 2 列（時間/按鈕之下），跨 3 欄
        if hasattr(self.ui, "record_layout"):
            self.ui.record_layout.addWidget(self.chk_keep_preview, 2, 0, 1, 3)

    def _build_step_selector(self):
        """方向鍵 / 縮放下方加「調整幅度」下拉：決定每按一次鍵相機移動多少。"""
        self.step_label = QLabel("調整幅度 :")
        self.step_combo = QComboBox()
        for text, step in PTZ_STEP_OPTIONS:
            self.step_combo.addItem(text, step)
        self.step_combo.setCurrentIndex(PTZ_STEP_DEFAULT_INDEX)
        self.step_combo.setToolTip("每按一次方向鍵 / 放大縮小，相機移動的幅度")
        self.step_combo.currentIndexChanged.connect(self._apply_step_size)
        if hasattr(self.ui, "ptz_layout"):
            self.ui.ptz_layout.addWidget(self.step_label, 6, 0, 1, 1)
            self.ui.ptz_layout.addWidget(self.step_combo, 6, 1, 1, 2)

    def _current_step_size(self) -> float:
        step = self.step_combo.currentData() if hasattr(self, "step_combo") else None
        return float(step) if step else PTZ_STEP_OPTIONS[PTZ_STEP_DEFAULT_INDEX][1]

    def _apply_step_size(self, *_):
        if self.ptz_control is not None:
            self.ptz_control.movement_step_size = self._current_step_size()

    def _build_imaging_button(self):
        """PTZ 控制區最下方加「影像設定…」：直接調相機亮度 / 對比 / 白平衡等（ONVIF Imaging）。"""
        self.imaging_dialog = None
        self.btn_imaging = QPushButton("影像設定…")
        self.btn_imaging.setMinimumHeight(30)
        self.btn_imaging.setToolTip("調整這台相機的亮度、對比、飽和度、銳利度、白平衡（直接寫進相機）")
        self.btn_imaging.setEnabled(False)
        self.btn_imaging.clicked.connect(self._open_imaging_dialog)
        if hasattr(self.ui, "ptz_layout"):
            self.ui.ptz_layout.addWidget(self.btn_imaging, 7, 0, 1, 3)

    def _open_imaging_dialog(self):
        name = self.ui.camera_select_combobox.currentText()
        ip = self.camera_map.get(name)
        if not ip:
            return
        dlg = self.imaging_dialog
        if dlg is not None and dlg.isVisible() and dlg.name == name:
            dlg.raise_(); dlg.activateWindow()
            return
        self._close_imaging_dialog()
        self.imaging_dialog = ImagingDialog(name, ip, self.camera_map, self)
        self.imaging_dialog.destroyed.connect(lambda *_: setattr(self, "imaging_dialog", None))
        self.imaging_dialog.show()

    def _close_imaging_dialog(self):
        dlg, self.imaging_dialog = self.imaging_dialog, None
        if dlg is not None:
            try:
                dlg.close()
            except RuntimeError:   # 已被 Qt 刪除
                pass

    def _browse_save_path(self):
        folder = QFileDialog.getExistingDirectory(self, "選擇存檔資料夾")
        if folder:
            self.custom_save_dir = folder
            self.path_lineedit.setText(folder)

    def _bind_ui(self):
        if hasattr(self.ui, "connect_camera_button"):
            self.ui.connect_camera_button.clicked.connect(self.handle_toggle_stream)
        
        for n, fn in [
            ("move_left_button", self.handle_move_left),
            ("move_right_button", self.handle_move_right),
            ("move_up_button", self.handle_move_up),
            ("move_down_button", self.handle_move_down),
            ("zoom_in_button", self.handle_zoom_in),
            ("zoom_out_button", self.handle_zoom_out),
        ]:
            if hasattr(self.ui, n):
                getattr(self.ui, n).clicked.connect(fn)
        if hasattr(self.ui, "camera_select_combobox"):
            self.ui.camera_select_combobox.currentIndexChanged.connect(self.handle_camera_change)
        if hasattr(self.ui, "start_record_button"):
            self.ui.start_record_button.clicked.connect(self.start_recording)
        if hasattr(self.ui, "stop_record_button"):
            self.ui.stop_record_button.clicked.connect(self.stop_recording)

    def _enable_control_buttons(self):
        for name in ("move_left_button","move_right_button","move_up_button","move_down_button",
                     "zoom_in_button","zoom_out_button","start_record_button","stop_record_button"):
            if hasattr(self.ui, name):
                getattr(self.ui, name).setEnabled(True)

    def _disable_control_buttons(self):
        if hasattr(self, "btn_imaging"):
            self.btn_imaging.setEnabled(False)
        for name in ("move_left_button","move_right_button","move_up_button","move_down_button",
                     "zoom_in_button","zoom_out_button","start_record_button","stop_record_button"):
            if hasattr(self.ui, name):
                getattr(self.ui, name).setEnabled(False)

    def _close_stream_thread(self):
        self.stop_recording()
        self._close_imaging_dialog()
        t, self.stream_thread = self.stream_thread, None
        if t is not None:
            try:
                t.stop()
                # 等 run() 真的結束再放掉最後一個參考，否則 QThread 被回收時還在跑 →
                # "QThread: Destroyed while thread is still running" → 整支程式 crash（同多機分頁）
                t.wait(1500)
            except Exception as e:
                print(f"[單機] 關閉串流失敗: {e}")
            if t.worker_alive():   # 錄過影：worker 在背景收尾 / 複製到 NAS
                self._background_threads.append(t)
        self._nas_copies_pending = 0
        self._preview_paused_hidden = False
        self.ptz_control = None

    def set_tab_active(self, active: bool):
        """main.py 切分頁時呼叫。離開單機分頁 → 預覽斷線（預覽 ffmpeg 結束、RTSP 連線關閉；
        worker 跟 PTZ 連線保留）；回來 → 恢復。錄影中不動，錄影照常進行。"""
        if active == self._tab_active:
            return
        self._tab_active = active
        t = self.stream_thread
        if not active:
            if t is not None and t.isRunning() and not self.record_timer.isActive():
                t.pause_preview()
                self._preview_paused_hidden = True
            return
        if self._preview_paused_hidden:
            self._preview_paused_hidden = False
            if t is not None:
                t.resume_preview()
        # 不在這個分頁時不做自動重連（見 _check_stream_health）；回來時串流已斷就馬上重連
        if self.streaming and (t is None or not t.isRunning()):
            self._check_stream_health()

    def show_camera(self, name: str):
        """從多機分頁點格子進來：選好這台並連線（已在串流就切換相機）。
        單機分頁正在錄影時不切換，避免把錄到一半的檔案停掉。"""
        combo = getattr(self.ui, "camera_select_combobox", None)
        if combo is None:
            return
        idx = combo.findText(name)
        if idx < 0:
            return
        if combo.currentIndex() != idx and self.record_timer.isActive():
            QMessageBox.information(
                self, "單機分頁錄影中",
                f"單機分頁正在錄影 {combo.currentText()}，先停止錄影才能切換到 {name}。")
            return
        if combo.currentIndex() != idx:
            combo.setCurrentIndex(idx)   # 串流中 → handle_camera_change 會自動重連新相機
        if not self.streaming:
            self.handle_toggle_stream()

    def handle_camera_change(self):
        if self.streaming:
            self._reconnect_fails = 0   # 換相機 → 重置重試計數
            self._close_stream_thread()
            self._start_connect_camera()

    def handle_toggle_stream(self):
        if not self.streaming:
            if hasattr(self.ui, "connect_camera_button"):
                self.ui.connect_camera_button.setText("連線中...")
                self.ui.connect_camera_button.setEnabled(False)
            self.streaming = True
            self._reconnect_fails = 0   # 使用者主動連線 → 重置重試計數
            self._start_connect_camera()
        else:
            self.streaming = False
            if hasattr(self.ui, "connect_camera_button"):
                self.ui.connect_camera_button.setText("讀取串流")
            self._disable_control_buttons()
            self._close_stream_thread()
            if hasattr(self.ui, "recording_status_label"):
                self.ui.recording_status_label.setVisible(False)

    def _start_connect_camera(self):
        if not self.view: return

        # 切換相機前先斷開舊 worker 的 signal，避免舊相機的 callback 在新連線建立後才回來
        # 覆蓋錯誤的串流（race condition）。舊 worker thread 繼續跑到自然結束即可。
        if self.connect_worker is not None:
            try:
                self.connect_worker.finished.disconnect()
                self.connect_worker.failed.disconnect()
            except TypeError:
                pass
            self.connect_worker = None

        try:
            name = self.ui.camera_select_combobox.currentText()
            ip = self.camera_map[name]
        except (KeyError, AttributeError):
            name, ip = "Ptz01", "10.30.3.27"

        # Rot* / Sti* 是固定鏡頭，沒有 ONVIF PTZ profile，跳過 ptzControl 直接開串流。
        # Ptz* 才走 ONVIF PTZ 連線，成功後同時提供方向 / zoom 按鈕。
        if not name.startswith("Ptz"):
            self._on_connect_success(None, ip, name)
            return

        # 加快連線：串流先開（不等 ONVIF），ONVIF PTZ 在背景同時連線，連上後再啟用方向鍵。
        # 原本是「ONVIF 連完 → 才開串流」，網路差時 ONVIF 要 0.5~1.5 秒，畫面就晚這麼久。
        self._on_connect_success(None, ip, name)

        worker = CameraConnectWorker(ip)
        self.connect_worker = worker
        worker.finished.connect(lambda ctrl, w=worker: self._on_ptz_ready(ctrl, w, name))
        worker.failed.connect(lambda msg, w=worker: self._on_ptz_fail(msg, w))
        worker.start()

    def _ptz_result_still_valid(self, worker) -> bool:
        """ONVIF 結果回來時，使用者可能已停止串流或換了相機 → 這個結果就作廢。"""
        return (worker is self.connect_worker and self.streaming
                and self.stream_thread is not None)

    def _on_ptz_ready(self, ptz_ctrl, worker, name):
        if not self._ptz_result_still_valid(worker):
            return
        self.ptz_control = ptz_ctrl
        self._apply_step_size()
        self._enable_control_buttons()
        self.btn_imaging.setEnabled(name.startswith("Ptz"))

    def _on_ptz_fail(self, error_msg, worker):
        if not self._ptz_result_still_valid(worker):
            return
        print(f"PTZ Connection Failed: {error_msg}")
        # 串流已經在跑（純視頻模式），只提示 PTZ 控制不可用
        QMessageBox.warning(self, "PTZ 連線失敗",
            f"PTZ 控制連線失敗，維持純視頻模式（可看畫面、可錄影）：\n{error_msg}")

    def _on_connect_success(self, ptz_ctrl, ip, name):
        self._close_stream_thread()
        self.ptz_control = ptz_ctrl
        # 預覽 30fps（同多相機分頁）。單機只有一個大畫面，不像多相機需要 use_substream
        # 降到 460×258 省 iGPU；保持全解析度預覽較清晰。
        # 單機大畫面：ffmpeg 縮到 1280×720 再送 pipe（vs 原本 1920×1080 raw 186 MB/s），
        # pipe 流量降到 83 MB/s（2.2 倍改善），JPEG q70，UI 再放大到 view 尺寸。
        self.stream_thread = StreamThread(
            scene=self.scene, view=self.view, camera_ip=ip, camera_name=name,
            ui_fps=30, preview_size=(1280, 720),
            low_latency=True,   # 單機預覽：低延遲模式（多攝分頁不傳，維持原本 jitter buffer）
        )
        self.stream_thread.recording_error.connect(
            lambda msg: QMessageBox.warning(self, "錄影錯誤", msg)
        )
        # NAS staging 複製狀態：在 record_time_label 顯示「複製到 NAS / 完成」（同多相機分頁策略）。
        # 複製失敗時由 _on_nas_copy_status 跳 QMessageBox 警告。
        self.stream_thread.nas_copy_status.connect(self._on_nas_copy_status)
        self.stream_thread.start()
        if not self._tab_active:
            # 保險：不在單機分頁時建立的串流，先不開預覽，切回來再恢復
            self.stream_thread.pause_preview()
            self._preview_paused_hidden = True
        # PTZ 按鈕只有 ONVIF PTZ 連線成功才啟用；錄影按鈕不論機型都可用。
        if ptz_ctrl is not None:
            self._enable_control_buttons()
        else:
            self._enable_record_buttons_only()
        # 影像設定走獨立的 ONVIF 連線，PTZ 控制失敗也可能可用 → 只看是不是 Ptz 機型
        self.btn_imaging.setEnabled(name.startswith("Ptz"))
        if hasattr(self.ui, "connect_camera_button"):
            self.ui.connect_camera_button.setText("停止串流")
            self.ui.connect_camera_button.setEnabled(True)

    def _enable_record_buttons_only(self):
        for name in ("move_left_button","move_right_button","move_up_button","move_down_button",
                     "zoom_in_button","zoom_out_button"):
            if hasattr(self.ui, name):
                getattr(self.ui, name).setEnabled(False)
        for name in ("start_record_button","stop_record_button"):
            if hasattr(self.ui, name):
                getattr(self.ui, name).setEnabled(True)

    def _on_connect_fail(self, error_msg, ip=None, name=None):
        print(f"PTZ Connection Failed: {error_msg}")
        # PTZ ONVIF 連線失敗時，仍以純視頻模式開啟串流（錄影按鈕可用、方向鍵停用）。
        # 與 Rot*/Sti* 固定鏡頭的處理方式相同，讓使用者至少能看到畫面並錄影。
        if ip is None or name is None:
            try:
                name = self.ui.camera_select_combobox.currentText()
                ip = self.camera_map[name]
            except (KeyError, AttributeError):
                ip, name = "10.30.3.27", "Ptz01"
        QMessageBox.warning(self, "PTZ 連線失敗",
            f"PTZ 控制連線失敗，改以純視頻模式開啟：\n{error_msg}")
        self._on_connect_success(None, ip, name)

    def _check_stream_health(self):
        """定期檢查：若使用者仍在串流中但 StreamThread 已死（耗盡重連次數），
        自動重新連線，等同多機分頁的 health_timer 機制。連續失敗
        MAX_RECONNECT_ATTEMPTS 次就停止重試，避免離線相機一直洗 log。"""
        if not self.streaming:
            return
        if not self._tab_active:
            return  # 不在單機分頁：重連會又把預覽打開，等切回來（set_tab_active）再說
        if self.connect_worker is not None and self.connect_worker.isRunning():
            return  # PTZ 連線正在進行中，不要干擾
        if self.stream_thread is not None and self.stream_thread.isRunning():
            self._reconnect_fails = 0   # 串流正常 → 歸零重試計數
            return

        if self._reconnect_fails >= MAX_RECONNECT_ATTEMPTS:
            if self._reconnect_fails == MAX_RECONNECT_ATTEMPTS:
                self._reconnect_fails += 1   # 只印一次，之後安靜
                _why = getattr(self.stream_thread, "last_error", None) or "原因不明"
                print(f"[單機] 連續重連失敗 {MAX_RECONNECT_ATTEMPTS} 次，停止重試。"
                      f"原因：{_why}。排除後重新按「讀取串流」。")
                QMessageBox.warning(self, "串流連線失敗",
                                    f"連續重連失敗 {MAX_RECONNECT_ATTEMPTS} 次，已停止重試。\n\n原因：{_why}")
            return

        self._reconnect_fails += 1
        print(f"[單機] 串流已斷線，自動重新連線… "
              f"(第 {self._reconnect_fails}/{MAX_RECONNECT_ATTEMPTS} 次)")
        self._start_connect_camera()

    def _ptz(self, action: str):
        """送一個 PTZ 指令。相機沒回應 / 斷線時顯示原因，不讓例外往外丟（PyQt5 會整個結束 App）。
        失敗一次就停用方向 / 縮放鍵（每按一次都要等 ONVIF 逾時、再跳一次視窗）；
        重新「讀取串流」連上 PTZ 後會再啟用。"""
        ctrl = self.ptz_control
        if ctrl is None:
            return
        try:
            getattr(ctrl, action)()
        except Exception as e:
            print(f"[單機] PTZ {action} 失敗: {e}")
            self.ptz_control = None
            self._enable_record_buttons_only()   # 方向 / 縮放鍵停用，錄影鍵不動
            QMessageBox.warning(self, "PTZ 指令失敗",
                                f"相機沒有回應 PTZ 指令，已停用方向 / 縮放鍵：\n{e}\n\n"
                                "畫面和錄影不受影響。要再控制鏡頭，請重新按「讀取串流」。")

    def handle_move_up(self):    self._ptz("move_up")
    def handle_move_down(self):  self._ptz("move_down")
    def handle_move_left(self):  self._ptz("move_left")
    def handle_move_right(self): self._ptz("move_right")
    def handle_zoom_in(self):    self._ptz("zoom_in")
    def handle_zoom_out(self):   self._ptz("zoom_out")

    def busy_reason(self) -> str:
        """關閉 App 前的確認用：正在錄影 / 複製到 NAS 時回傳說明，否則回傳空字串。"""
        if self.record_timer.isActive():
            return "單機分頁正在錄影。"
        self._background_threads = [t for t in self._background_threads if t.worker_alive()]
        if self._nas_copies_pending > 0 or self._background_threads:
            return "單機分頁正在把影片複製到 NAS。"
        return ""

    # --- 錄影與計時邏輯 ---
    def start_recording(self):
        if not self.stream_thread:
            return
        if self.record_timer.isActive():
            return   # 已在錄影（worker 也會忽略重複的 start_rec），不要把計時歸零
        if not self.stream_thread.isRunning():
            QMessageBox.warning(self, "無法錄影", "串流尚未連上或已中斷，請稍候或重新按「讀取串流」。")
            return

        # 從存檔位置面板讀設定（同多相機分頁邏輯）
        nas_dir   = self.nas_path_edit.text().strip()   or r"Z:\PTZ recordings"
        if self.radio_custom.isChecked():
            if not self.custom_save_dir:
                QMessageBox.warning(self, "提示", "請先選擇自訂存檔資料夾！")
                return
            save_to_nas = False
            custom_dir  = self.custom_save_dir
        else:   # 只剩 NAS / 自訂兩種模式，預設 NAS
            save_to_nas = True
            custom_dir  = None
            # NAS 根目錄（如 Z:\）不存在 → 先問改存哪裡，避免錄完才每台各跳一次「NAS 複製失敗」
            if not nas_reachable(nas_dir):
                local_dir = ask_local_dir_when_nas_missing(self, nas_dir)
                if not local_dir:
                    return
                self.custom_save_dir = local_dir
                self.path_lineedit.setText(local_dir)
                self.radio_custom.setChecked(True)
                save_to_nas = False
                custom_dir  = local_dir

        # 3 秒後正式啟動：2s 給 ffmpeg 預熱（RTSP handshake + keyframe），1s 給 worker 就緒。
        # worker 在 start_at - PREAMBLE_SECS 起 ffmpeg 並錄一段 preamble，避免冷啟動的開頭缺幀。
        start_at     = time.time() + 3.2
        session_name = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

        # 錄影時是否保留預覽：只有 go2rtc 模式 + 使用者勾選才保留；否則錄影期間暫停預覽。
        # 直連模式下保留預覽會讓相機被連兩次而掉幀（1080p120 QSV decode 跟錄影 RTSP 收包
        # 競爭 iGPU），故暫停，停錄後 resume_preview 自動回來。
        keep_preview = USE_GO2RTC and self.chk_keep_preview.isChecked()
        if not keep_preview:
            self.stream_thread.pause_preview()
        self.stream_thread.start_recording(
            target_fps=120, frame_size=(1920, 1080), fourcc="avc1",
            save_to_nas=save_to_nas,
            custom_dir=custom_dir,
            nas_dir=nas_dir,
            start_at=start_at,
            session_name=session_name,
            record_stream_path="stream0",
            keep_local=save_to_nas and self.chk_keep_local.isChecked(),
        )
        if hasattr(self.ui, "recording_status_label"):
            self.ui.recording_status_label.setVisible(True)
        # 錄影中鎖住「保留預覽」選項（只在起錄當下讀取，中途切換不生效）
        self.chk_keep_preview.setEnabled(False)
        # 錄影中鎖住相機下拉選單：換相機會直接把錄到一半的檔案停掉
        if hasattr(self.ui, "camera_select_combobox"):
            self.ui.camera_select_combobox.setEnabled(False)

        self.record_seconds = 0
        self._set_status_label("00:00")
        self.record_timer.start()

    def stop_recording(self):
        if self.stream_thread:
            self.stream_thread.stop_recording()
            # 錄影結束 → preview 自動回來（resume_preview 對沒被 pause 的 thread 是 no-op）
            self.stream_thread.resume_preview()
            if hasattr(self.ui, "recording_status_label"):
                self.ui.recording_status_label.setVisible(False)

        # 停錄後恢復「保留預覽」選項（直連模式下仍維持停用）
        if hasattr(self, "chk_keep_preview"):
            self.chk_keep_preview.setEnabled(USE_GO2RTC)
        if hasattr(self.ui, "camera_select_combobox"):
            self.ui.camera_select_combobox.setEnabled(True)
        self.record_timer.stop()

    def _on_nas_copy_status(self, status: str, msg: str):
        """NAS staging 背景複製狀態，顯示在 record_time_label（同多相機分頁策略）。
        status ∈ {"started", "done", "error"}；單機只有一支檔，不需累計進度。"""
        print(f"[單機] NAS 複製狀態 [{status}] {msg}")
        if status == "started":
            self._nas_copies_pending += 1
        elif status in ("done", "error"):
            self._nas_copies_pending = max(0, self._nas_copies_pending - 1)
        if not hasattr(self.ui, "record_time_label"):
            return
        # 結果一直顯示，到下次開始錄影才清掉（原本 3 秒後就變回 00:00，容易沒看到）。
        # 已經在錄下一段 → 不蓋掉錄影時間。
        if not self.record_timer.isActive():
            _now = datetime.datetime.now().strftime("%H:%M")
            if status == "started":
                self._set_status_label("上傳 NAS 中…")
            elif status == "done":
                self._set_status_label(f"✔ NAS 上傳完成 {_now}", "#2e7d32")
            elif status == "error":
                self._set_status_label(f"⚠ NAS 上傳失敗 {_now}（已存本機）", "#c62828")
        if status == "error":
            QMessageBox.warning(self, "NAS 複製失敗", msg)

    def _set_status_label(self, text: str, color: str = ""):
        if not hasattr(self.ui, "record_time_label"):
            return
        self.ui.record_time_label.setText(text)
        self.ui.record_time_label.setStyleSheet(f"color: {color};" if color else "")

    def _update_record_time(self):
        self.record_seconds += 1
        m, s = divmod(self.record_seconds, 60)
        h, m = divmod(m, 60)
        
        if h > 0:
            time_str = f"{h:02d}:{m:02d}:{s:02d}" 
        else:
            time_str = f"{m:02d}:{s:02d}" 
            
        if hasattr(self.ui, "record_time_label"):
            self.ui.record_time_label.setText(time_str)

    def stop_stream(self):
        self._close_stream_thread()

    def closeEvent(self, event):
        self.health_timer.stop()
        self.stop_recording()
        self.stop_stream()
        super().closeEvent(event)