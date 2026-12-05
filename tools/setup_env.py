"""一鍵環境設定：start.bat / install.bat 會自動執行，平常不用手動跑。

    .venv\\Scripts\\python.exe tools\\setup_env.py

每次只補「缺的部分」；全部都在的話一下就結束，也不需要網路（現場沒外網也能啟動）：
  1. Python 套件：requirements.txt 有改（或套件不見）才重新安裝
  2. ffmpeg.exe / ffprobe.exe / go2rtc.exe：不存在才下載（固定版本，SHA-256 驗證）
  3. config.ini：不存在就從 config.example.ini 複製一份

只用標準函式庫：第一次執行時套件都還沒裝。
結束代碼：0 = 可以啟動 App；1 = 有必要的東西沒裝好（訊息會說怎麼修）。
"""
import hashlib
import importlib
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent   # 專案根目錄
REQUIREMENTS = ROOT / "requirements.txt"
# 上次「安裝成功」時的 requirements.txt 內容。放在 .venv 裡：刪掉 .venv 就會跟著重裝。
REQ_STAMP = Path(sys.prefix) / "requirements.installed"
# 執行 App 必要的模組（import 名稱）。只用 find_spec 檢查有沒有裝，不真的 import，很快。
REQUIRED_MODULES = ["numpy", "cv2", "PyQt5", "onvif"]

# 已測試過的固定版本（README 2-3），不要換成最新版：程式有針對 ffmpeg 8.x 的 QSV 行為處理。
# sha256 = 解壓出來的 exe 的雜湊（與開發機上使用中的檔案逐位元組相同）。
# 要升級：改網址，並用 `certutil -hashfile ffmpeg.exe SHA256` 算新的雜湊填回來。
BINARIES = [
    {
        "url": "https://github.com/GyanD/codexffmpeg/releases/download/8.1.1/"
               "ffmpeg-8.1.1-essentials_build.zip",
        "files": {
            "ffmpeg.exe": "228d7a8556258de907fdb55f36850078ebc7680b84ec30d84ea02e99bec1d1eb",
            "ffprobe.exe": "0fde260f5abd35c9cafd96f594cc76365a780c1b73a90e35b6a3409ea1db1bf0",
        },
    },
    {
        "url": "https://github.com/AlexxIT/go2rtc/releases/download/v1.9.14/go2rtc_win64.zip",
        "files": {
            "go2rtc.exe": "923d57252e8139a69c52e4acc1e399a640244a8ef457fd9b7267a25847d68f8c",
        },
    },
]

DOWNLOAD_ATTEMPTS = 3


def log(msg: str = ""):
    print(f"[setup] {msg}" if msg else "", flush=True)


# ── 1. Python 套件 ────────────────────────────────────────────────
def _find_uv():
    """uv 剛安裝完時可能還不在這個視窗的 PATH 上，所以也找預設安裝位置。"""
    home = Path.home()
    for cand in (shutil.which("uv"), home / ".local" / "bin" / "uv.exe", home / ".cargo" / "bin" / "uv.exe"):
        if cand and Path(cand).is_file():
            return str(cand)
    return None


def _missing_modules():
    importlib.invalidate_caches()
    return [m for m in REQUIRED_MODULES if importlib.util.find_spec(m) is None]


def ensure_packages() -> bool:
    want = REQUIREMENTS.read_bytes()
    try:
        up_to_date = REQ_STAMP.read_bytes() == want
    except OSError:
        up_to_date = False
    if up_to_date and not _missing_modules():
        return True

    if sys.version_info[:2] < (3, 14):
        log(f"[WARN] .venv 是 Python {sys.version.split()[0]}，本專案使用 3.14。"
            "若下面安裝失敗：刪除 .venv 資料夾後重新執行 start.bat。")
    log("安裝 / 更新 Python 套件（requirements.txt）…")
    uv = _find_uv()
    if uv:
        cmd = [uv, "pip", "install", "--python", sys.executable, "-r", str(REQUIREMENTS)]
    else:
        # uv 建的 .venv 沒有 pip；沒有 uv 時先用 ensurepip 補上
        if subprocess.run([sys.executable, "-m", "pip", "--version"],
                          capture_output=True).returncode != 0:
            subprocess.run([sys.executable, "-m", "ensurepip", "--upgrade"])
        cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
               "-r", str(REQUIREMENTS)]
    if subprocess.run(cmd).returncode == 0:
        REQ_STAMP.write_bytes(want)
        return True

    missing = _missing_modules()
    if missing:
        log(f"[FAIL] 套件安裝失敗，缺少 {', '.join(missing)}。請確認有網路後重新執行 start.bat。")
        return False
    # 例如：現場沒有外網、但 requirements.txt 剛被 git pull 更新 → 先用已安裝的版本跑
    log("[WARN] 套件更新失敗（可能沒有網路），先用目前已安裝的版本啟動。有網路時會自動再試。")
    return True


# ── 2. ffmpeg / ffprobe / go2rtc ──────────────────────────────────
def _download(url: str, dest: Path):
    with urllib.request.urlopen(url, timeout=60) as resp, open(dest, "wb") as f:
        total = int(resp.headers.get("Content-Length") or 0)
        done, last = 0, 0.0
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            now = time.monotonic()
            if now - last >= 0.5:
                last = now
                pct = f"{done * 100 // total:3d}%  " if total else ""
                print(f"\r[setup]   {pct}{done / 1e6:6.1f} / {total / 1e6:.1f} MB", end="", flush=True)
    print()
    if total and done != total:
        raise IOError(f"下載不完整（{done}/{total} bytes）")


def _download_with_retry(url: str, dest: Path):
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            _download(url, dest)
            return
        except Exception as e:
            if attempt == DOWNLOAD_ATTEMPTS:
                raise
            log(f"  下載失敗（{e}），{attempt * 3} 秒後重試…")
            time.sleep(attempt * 3)


def _extract_verified(zip_path: Path, name: str, sha256: str, dest_dir: Path):
    """從 zip 取出 name（不管在哪個子資料夾），SHA-256 相符才放到 dest_dir。"""
    with zipfile.ZipFile(zip_path) as zf:
        member = next((m for m in zf.namelist()
                       if m.replace("\\", "/").rsplit("/", 1)[-1].lower() == name.lower()), None)
        if member is None:
            raise RuntimeError(f"壓縮檔裡找不到 {name}")
        part = dest_dir / (name + ".part")
        h = hashlib.sha256()
        with zf.open(member) as src, open(part, "wb") as dst:
            for chunk in iter(lambda: src.read(1 << 20), b""):
                h.update(chunk)
                dst.write(chunk)
    if h.hexdigest() != sha256:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"{name} 的 SHA-256 與預期不符，為了安全不使用這個檔案"
                           f"（預期 {sha256[:16]}…，實際 {h.hexdigest()[:16]}…）")
    os.replace(part, dest_dir / name)


def ensure_binaries(dest_dir: Path = ROOT) -> bool:
    for leftover in dest_dir.glob("*.exe.part"):   # 上次下載到一半被中斷
        leftover.unlink(missing_ok=True)
    ok = True
    for pkg in BINARIES:
        missing = {n: h for n, h in pkg["files"].items() if not (dest_dir / n).is_file()}
        if not missing:
            continue
        url = pkg["url"]
        log(f"下載 {' / '.join(missing)}（只有第一次需要）")
        log(f"  {url}")
        tmp = Path(tempfile.mkdtemp(prefix="ptz_setup_"))
        try:
            zip_path = tmp / url.rsplit("/", 1)[-1]
            _download_with_retry(url, zip_path)
            for name, sha in missing.items():
                _extract_verified(zip_path, name, sha, dest_dir)
                log(f"  OK  {name}")
        except Exception as e:
            ok = False
            log(f"[FAIL] {' / '.join(missing)} 下載失敗：{e}")
            log(f"       也可以手動下載：{url}")
            log("       解壓後把 exe 放到專案根目錄（和 main.py 同一層），見 README 2-3。")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return ok


# ── 3. config.ini ─────────────────────────────────────────────────
def ensure_config():
    cfg, example = ROOT / "config.ini", ROOT / "config.example.ini"
    if cfg.exists() or not example.is_file():
        return
    shutil.copyfile(example, cfg)
    log("已建立 config.ini：請用記事本打開，填入相機帳號 / 密碼（[camera] username / password）。")


def main() -> int:
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    try:
        ok = ensure_packages()
        ok = ensure_binaries() and ok
        ensure_config()
    except KeyboardInterrupt:
        print()
        log("已中斷。")
        return 1
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
