"""環境自我檢查：到現場 / 新電腦 clone 後，開 App 前先跑一次。

    check.bat            （或 .venv\\Scripts\\python.exe tools\\check_env.py）

逐項檢查並告訴你哪裡有問題、要怎麼修：
  1. Python 套件      2. ffmpeg / ffprobe / go2rtc     3. config.ini 帳密
  4. wsdl 檔名        5. 8 台 PTZ：網路、RTSP 帳密、ONVIF port
  6. go2rtc 殘留 / 8554 port / 轉流  7. 8 台同時收流（頻寬）  8. 解碼後端  9. NAS（僅提醒）
全部 OK 才代表 App 開起來 8 台會有畫面。
"""
import os
import socket
import subprocess
import sys
import time
import concurrent.futures as cf

os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # 專案根目錄
sys.path.insert(0, os.getcwd())
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
if sys.platform == "win32":
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
    except Exception:
        pass

PTZ = [(f"Ptz{i:02d}", f"10.30.3.{26 + i}") for i in range(1, 9)]
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

results = []   # (ok: True/False/None(提醒), 項目, 說明)


def report(ok, item, msg=""):
    results.append((ok, item, msg))
    tag = {True: "[ OK ]", False: "[FAIL]", None: "[WARN]"}[ok]
    print(f"{tag} {item}" + (f"  -  {msg}" if msg else ""), flush=True)


def tcp_open(ip, port, timeout=2.0):
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def section(title):
    print(f"\n== {title} " + "=" * max(0, 50 - len(title)), flush=True)


# ── 1. Python 套件 ───────────────────────────────────────────────
section("1. Python 環境")
report(sys.version_info[:2] >= (3, 14), f"Python {sys.version.split()[0]}",
       "" if sys.version_info[:2] >= (3, 14) else "建議用 .venv 的 Python 3.14（跑 install.bat）")
for mod, pkg in [("numpy", "numpy"), ("cv2", "opencv-python"), ("PyQt5.QtWidgets", "PyQt5"),
                 ("onvif", "onvif_zeep")]:
    try:
        __import__(mod)
        report(True, f"套件 {pkg}")
    except Exception as e:
        report(False, f"套件 {pkg}", f"import 失敗：{e}（跑 install.bat）")

# ── 2. 外部執行檔 ────────────────────────────────────────────────
section("2. 外部執行檔（專案根目錄）")
exe_ok = {}
for exe, args, want in [("ffmpeg.exe", ["-version"], "8.1.1"),
                        ("ffprobe.exe", ["-version"], "8.1.1"),
                        ("go2rtc.exe", ["-version"], "1.9.14")]:
    if not os.path.isfile(exe):
        exe_ok[exe] = False
        report(False, exe, "不存在！執行 install.bat（或 start.bat）會自動下載；手動下載見 README 2-3")
        continue
    try:
        out = subprocess.run([os.path.abspath(exe)] + args, capture_output=True, timeout=15,
                             creationflags=_NO_WINDOW).stdout.decode(errors="replace")
        first = out.strip().splitlines()[0] if out.strip() else "?"
        exe_ok[exe] = True
        report(True if want in first else None, exe,
               first[:70] + ("" if want in first else f"（建議版本 {want}）"))
    except Exception as e:
        exe_ok[exe] = False
        report(False, exe, f"無法執行：{e}")

# ── 3. 帳密 ──────────────────────────────────────────────────────
section("3. 相機帳密（config.ini）")
from utils.app_config import get_camera_credentials
from camera.camera_check import credentials_look_unset, diagnose_camera

user, pwd = get_camera_credentials()
cred_ok = not credentials_look_unset(user, pwd)
if not os.path.isfile("config.ini") and not os.environ.get("PTZ_CAMERA_USER"):
    report(False, "config.ini", "不存在：copy config.example.ini config.ini 後填帳密")
elif not cred_ok:
    report(False, "config.ini", "帳密是空的或仍是範本值 → 只有 Ptz02/Ptz06 會有畫面")
else:
    report(True, "config.ini", f"username = {user}，password 已設定")
if any(c in pwd for c in "@:/"):
    report(False, "密碼字元", "密碼含 @ : / 會讓 RTSP URL 解析錯誤")

# ── 4. wsdl ──────────────────────────────────────────────────────
section("4. ONVIF wsdl 檔")
missing = [f for f in ("xmlmime", "envelope", "include", "addressing", "ptz.wsdl", "media.wsdl",
                       "devicemgmt.wsdl") if not os.path.isfile(os.path.join("wsdl", f))]
report(not missing, "wsdl/", "完整" if not missing else
       f"缺少 {missing}（xmlmime/envelope/include/addressing 本來就沒有副檔名，被加上 .xml 要拿掉）")

# ── 5. 8 台 PTZ 直連 ─────────────────────────────────────────────
section("5. 8 台 PTZ 直連（不經 go2rtc）")


def check_cam(name_ip):
    name, ip = name_ip
    rtsp_port = tcp_open(ip, 554)
    onvif_port = tcp_open(ip, 80)
    if not rtsp_port:
        return name, ip, False, "網路不通：連不到 554 port（網路線 / 網段 10.30.3.x / 相機電源）", onvif_port
    if exe_ok.get("ffprobe.exe"):
        ok, why = diagnose_camera(ip, user, pwd)
    else:
        ok, why = None, "554 port 通，但缺 ffprobe.exe 無法驗證帳密"
    return name, ip, ok, why, onvif_port


with cf.ThreadPoolExecutor(8) as ex:
    cam_rows = list(ex.map(check_cam, PTZ))
for name, ip, ok, why, onvif_port in cam_rows:
    report(ok, f"{name} {ip} RTSP", why)
for name, ip, ok, why, onvif_port in cam_rows:
    report(True if onvif_port else None, f"{name} {ip} ONVIF(80)",
           "通" if onvif_port else "不通（不影響畫面；PTZ 方向控制 / 起錄同步會失效）")

# ── 6. go2rtc 轉流 ───────────────────────────────────────────────
section("6. go2rtc 本機轉流（App 實際使用的路徑）")
# 先看有沒有「上次 App 當掉 / 被強制關閉」留下的孤兒 go2rtc，以及 8554 port 實際是誰佔著。
# 孤兒會佔住 8554，讓新開的 App 一直連到舊的 go2rtc（例如帶著當時錯誤帳密）→ 部分相機連不上。
from utils.proc_utils import find_orphan_go2rtc_pids, port_listener_pid, process_name

orphans = find_orphan_go2rtc_pids() if sys.platform == "win32" else []
port_pid = port_listener_pid(8554)
if orphans:
    report(None, "殘留 go2rtc",
           f"有 {len(orphans)} 個上次沒關掉的 go2rtc（PID {', '.join(map(str, orphans))}）"
           f"{'，正佔著 8554 port' if port_pid in orphans else ''}；下面測試 / App 啟動時會自動清除")
else:
    report(True, "殘留 go2rtc", "沒有")

port_busy_by_other = port_pid is not None and port_pid not in orphans
if port_busy_by_other:
    pname = process_name(port_pid)
    if pname.lower() == "go2rtc.exe":
        report(None, "8554 port", f"被正在執行的 App 的 go2rtc 使用（PID {port_pid}）；請關掉 App 再檢查")
    else:
        report(False, "8554 port", f"被其他程式 {pname}（PID {port_pid}）佔用 → App 的 go2rtc 會綁不到 port，"
                                   f"請關掉該程式或改 go2rtc.yaml / stream_thread.py 的 port")
else:
    report(True, "8554 port", "可用" if port_pid is None else "目前被殘留 go2rtc 佔用，測試時會清除")

if not (exe_ok.get("go2rtc.exe") and exe_ok.get("ffprobe.exe")):
    report(False, "go2rtc", "缺 go2rtc.exe 或 ffprobe.exe，跳過")
elif port_busy_by_other:
    report(None, "go2rtc 轉流測試", "8554 port 被佔用，跳過")
else:
    from recording.stream_thread import maybe_start_go2rtc, stop_go2rtc
    proc = maybe_start_go2rtc()
    try:
        for _ in range(30):
            if tcp_open("127.0.0.1", 8554, 0.2):
                break
            time.sleep(0.2)

        def via_go2rtc(name_ip):
            name, _ = name_ip
            t = time.time()
            r = subprocess.run([os.path.abspath("ffprobe.exe"), "-v", "error", "-rtsp_transport", "tcp",
                                "-timeout", "15000000", "-select_streams", "v:0",
                                "-show_entries", "stream=width,height", "-of", "csv=p=0",
                                f"rtsp://127.0.0.1:8554/{name}"],
                               capture_output=True, timeout=40, creationflags=_NO_WINDOW)
            dt = time.time() - t
            if r.returncode == 0:
                return name, True, f"{r.stdout.decode().strip().replace(',', 'x')}（{dt:.1f}s）"
            return name, False, f"失敗（{dt:.1f}s）：" + r.stderr.decode(errors="replace").strip()[-100:]

        with cf.ThreadPoolExecutor(8) as ex:
            for name, ok, msg in ex.map(via_go2rtc, PTZ):
                report(ok, f"{name} via go2rtc", msg)
    finally:
        stop_go2rtc(proc)

# ── 7. 8 台同時收流（頻寬）────────────────────────────────────────
# 單台能連 ≠ 8 台同時錄得完整：每台 1080p120 約 6~8 Mbps，8 台約 50~65 Mbps。
# 實測（2026-11）經 VPN / 校園路由連相機只撐約 15~20 Mbps：單台 100%，8 台同時每台只收到
# 20~37% 的幀 → 錄影嚴重掉幀。場館區網（1 Gbps、ping < 1 ms）才撐得住。
section("7. 8 台同時收流（頻寬，約 10 秒）")
RECV_SECS = 8
if not exe_ok.get("ffmpeg.exe"):
    report(False, "頻寬測試", "缺 ffmpeg.exe，跳過")
elif tcp_open("127.0.0.1", 8554, 0.5):
    report(None, "頻寬測試", "App 可能正在執行（8554 被佔用），跳過；請關掉 App 再檢查")
else:
    import re

    def rtt_ms(ip):
        t = time.perf_counter()
        ok = tcp_open(ip, 554, 2.0)
        return (time.perf_counter() - t) * 1000 if ok else None

    rtts = [r for r in (rtt_ms(ip) for _, ip in PTZ) if r is not None]
    if rtts:
        med = sorted(rtts)[len(rtts) // 2]
        report(True if med < 5 else None, f"到相機的連線延遲 {med:.1f} ms",
               "區網" if med < 5 else "偏高：這台電腦可能不在場館區網（經 VPN / 跨網段），8 台同時錄可能掉幀")

    def recv(name_ip):
        name, ip = name_ip
        url = f"rtsp://{user}:{pwd}@{ip}:554/stream0"
        r = subprocess.run([os.path.abspath("ffmpeg.exe"), "-hide_banner", "-rtsp_transport", "tcp",
                            "-i", url, "-t", str(RECV_SECS), "-map", "0:v:0", "-c", "copy", "-f", "null", "-"],
                           capture_output=True, timeout=RECV_SECS + 40, creationflags=_NO_WINDOW)
        fr = re.findall(r"frame=\s*(\d+)", r.stderr.decode(errors="replace"))
        return name, int(fr[-1]) if fr else 0

    with cf.ThreadPoolExecutor(8) as ex:
        got = list(ex.map(recv, PTZ))
    want = RECV_SECS * 120
    for name, n in got:
        ratio = n / want
        report(ratio >= 0.95, f"{name} 8 台同時收流",
               f"{n}/{want} 幀（{ratio:.0%}）" + ("" if ratio >= 0.95 else
               " → 頻寬不足，錄影會掉幀。請接場館區網（不要走 VPN / Wi-Fi）"))

# ── 8. 解碼後端 ──────────────────────────────────────────────────
section("8. 預覽解碼後端")
if exe_ok.get("ffmpeg.exe"):
    from recording.hwaccel import get_hwaccel
    hw = get_hwaccel(os.path.abspath("ffmpeg.exe"))
    report(True if hw != "sw" else None, f"解碼 = {hw}",
           {"qsv": "Intel iGPU", "cuda": "NVIDIA GPU", "sw": "CPU 軟解（8 路可能吃緊）"}[hw])

# ── 9. NAS ───────────────────────────────────────────────────────
section("9. NAS 存檔位置")
nas_root = os.path.splitdrive(r"Z:\PTZ recordings")[0] + "\\"
report(True if os.path.isdir(nas_root) else None, f"NAS {nas_root}",
       "存在" if os.path.isdir(nas_root) else "不存在（錄影前 App 會問要改存本機或自選資料夾）")

# ── 總結 ─────────────────────────────────────────────────────────
fails = [r for r in results if r[0] is False]
warns = [r for r in results if r[0] is None]
print("\n" + "=" * 60)
if not fails:
    print(f"全部通過（{len(warns)} 個提醒）。可以執行 start.bat。")
else:
    print(f"有 {len(fails)} 項失敗，請先修正：")
    for _, item, msg in fails:
        print(f"  - {item}：{msg}")
print("=" * 60)
sys.exit(1 if fails else 0)
