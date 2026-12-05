"""錄影前檢查「存檔位置」：NAS 磁碟（如 Z:\\）不存在時，先問使用者改存哪裡。

不檢查的話，沒掛 NAS 的電腦會照樣錄完，停錄後每台相機各跳一次「NAS 複製失敗」。

本模組在 import 時不載入 QtWidgets，camera worker 子行程也能用 LOCAL_RECORDINGS_DIR。
"""
import os
import sys
from pathlib import PureWindowsPath
from typing import Optional


def app_dir() -> str:
    """程式所在資料夾：打包版是 exe 所在資料夾，開發版是專案根目錄（main.py 那層）。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def desktop_dir() -> str:
    """使用者實際看到的桌面資料夾（OneDrive 備份桌面時是 OneDrive\\Desktop）。"""
    if os.name == "nt":
        try:
            import ctypes
            import uuid
            folderid_desktop = uuid.UUID("{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}")
            guid = (ctypes.c_byte * 16).from_buffer_copy(folderid_desktop.bytes_le)
            path = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(
                    ctypes.byref(guid), 0, None, ctypes.byref(path)) == 0:
                try:
                    if path.value:
                        return path.value
                finally:
                    ctypes.windll.ole32.CoTaskMemFree(path)
        except Exception:
            pass
    return os.path.join(os.path.expanduser("~"), "Desktop")


def _writable_dir(path: str) -> bool:
    """真的試寫一個暫存檔（os.access 在 Windows 看不出 ACL，例如 C:\\Program Files）。"""
    import tempfile
    try:
        with tempfile.TemporaryFile(dir=path):
            return True
    except OSError:
        return False


def _local_recordings_dir() -> str:
    # 預設：程式資料夾\PTZ recordings。程式資料夾不能寫（例如 exe 放在 C:\Program Files）
    # → 退回桌面\PTZ recordings，避免「改存本機」/ 救援檔案失敗。
    if _writable_dir(app_dir()):
        return os.path.join(app_dir(), "PTZ recordings")
    return os.path.join(desktop_dir(), "PTZ recordings")


# 本機錄影位置：NAS 上傳後本機留一份、NAS 連不到時改存本機、NAS 複製失敗 / staging 救援的檔案，
# 都放這裡
LOCAL_RECORDINGS_DIR = _local_recordings_dir()


def nas_reachable(nas_dir: str) -> bool:
    """NAS 路徑的根（磁碟機 Z:\\ 或 UNC \\\\server\\share\\）是否存在。
    只看根目錄：子資料夾不存在沒關係，錄影時會自動建立。"""
    anchor = PureWindowsPath(nas_dir).anchor
    if not anchor:          # 相對路徑之類，交給後續 fallback 處理
        return True
    try:
        return os.path.isdir(anchor)
    except OSError:
        return False


def ask_local_dir_when_nas_missing(parent, nas_dir: str) -> Optional[str]:
    """NAS 連不到時跳一次對話框。回傳要改存的本機資料夾；使用者取消則回傳 None。"""
    from PyQt5.QtWidgets import QFileDialog, QMessageBox
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Warning)
    box.setWindowTitle("NAS 無法存取")
    box.setText(f"找不到 NAS 存檔位置：\n{nas_dir}\n\n"
                f"這台電腦可能沒有掛載 {PureWindowsPath(nas_dir).anchor or nas_dir}。要改存到哪裡？\n\n"
                f"「改存本機」= {LOCAL_RECORDINGS_DIR}")
    btn_desktop = box.addButton("改存本機", QMessageBox.AcceptRole)
    btn_browse  = box.addButton("選擇資料夾…", QMessageBox.ActionRole)
    box.addButton("取消錄影", QMessageBox.RejectRole)
    box.setDefaultButton(btn_desktop)
    box.exec_()

    clicked = box.clickedButton()
    if clicked is btn_desktop:
        try:
            os.makedirs(LOCAL_RECORDINGS_DIR, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(parent, "無法建立資料夾",
                                f"無法建立 {LOCAL_RECORDINGS_DIR}：\n{e}\n\n請改用「選擇資料夾…」。")
            return None
        return LOCAL_RECORDINGS_DIR
    if clicked is btn_browse:
        folder = QFileDialog.getExistingDirectory(parent, "選擇存檔資料夾")
        return folder or None
    return None
