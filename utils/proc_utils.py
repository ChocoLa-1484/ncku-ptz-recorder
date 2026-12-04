"""輕量的程序 / 埠工具（不 import cv2 / PyQt，check_env.py 也能用）。"""
import os
import subprocess
from typing import List, Optional

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# kill_with_this_process() 用的 Job Object handle。刻意一直開著、不關：
# 本行程結束（不論怎麼結束）時 Windows 關掉這個 handle → 自動結束 job 裡的子行程。
_kill_on_close_job = None


def kill_with_this_process(pid: int) -> bool:
    """讓子行程跟著本行程一起結束（Windows Job Object，KILL_ON_JOB_CLOSE）。

    App 正常關閉時本來就會關 go2rtc；但當掉、被工作管理員「結束工作」、VS Code 停止
    除錯時不會 → go2rtc 留在背景繼續轉流，錄影的 ffmpeg 就一直錄下去（8 台約 12 GB/分）。
    綁進 job 之後，本行程一消失 Windows 就結束 go2rtc；錄影 ffmpeg 收不到串流會在
    1 秒內自己正常收尾（檔案完整）。回傳是否綁定成功（失敗不影響其他功能）。
    """
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                    ("IoInfo", IO_COUNTERS), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    JobObjectExtendedLimitInformation = 9
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    PROCESS_SET_QUOTA, PROCESS_TERMINATE = 0x0100, 0x0001

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]

    global _kill_on_close_job
    if _kill_on_close_job is None:
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return False
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(job, JobObjectExtendedLimitInformation,
                                           ctypes.byref(info), ctypes.sizeof(info)):
            k32.CloseHandle(job)
            return False
        _kill_on_close_job = job

    hproc = k32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
    if not hproc:
        return False
    try:
        return bool(k32.AssignProcessToJobObject(_kill_on_close_job, hproc))
    finally:
        k32.CloseHandle(hproc)


def find_orphan_go2rtc_pids() -> List[int]:
    """找出「父程序已經不存在」的 go2rtc.exe（Windows 限定）。

    App 正常執行時，go2rtc 的父程序就是 App 本身；App 當掉 / 被強制停止後，go2rtc
    會變成孤兒繼續跑。只挑孤兒，才不會誤殺「另一個正在執行（可能正在錄影）的 App」
    底下的 go2rtc。打包成 exe 時 go2rtc 每次解壓到不同暫存資料夾，所以不比對路徑。

    父程序 PID 可能被 Windows 重新分配給別的程式 → 再比較啟動時間：
    「父程序」比 go2rtc 晚啟動，代表那只是重用了同一個 PID，實際上仍是孤兒。
    無法取得資訊（例如權限不足）的程序一律不動。
    """
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k32.CloseHandle.argtypes = [wintypes.HANDLE]

    TH32CS_SNAPPROCESS = 0x00000002
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == wintypes.HANDLE(-1).value:
        return []
    procs = {}   # pid -> (ppid, exe name)
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            procs[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)

    def _created(pid):
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return None
        try:
            t = [wintypes.FILETIME() for _ in range(4)]
            if not k32.GetProcessTimes(h, *[ctypes.byref(x) for x in t]):
                return None
            return (t[0].dwHighDateTime << 32) | t[0].dwLowDateTime
        finally:
            k32.CloseHandle(h)

    orphans = []
    for pid, (ppid, exe) in procs.items():
        if exe.lower() != "go2rtc.exe":
            continue
        child_t = _created(pid)
        if child_t is None:
            continue                      # 讀不到（權限不足等）→ 不碰
        if ppid not in procs:
            orphans.append(pid)           # 父程序已不存在
            continue
        parent_t = _created(ppid)
        if parent_t is not None and parent_t > child_t:
            orphans.append(pid)           # 父 PID 被重用，原本的父程序已結束
    return orphans


def port_listener_pid(port: int) -> Optional[int]:
    """回傳在本機 TCP port 上 LISTENING 的程序 PID（Windows netstat），找不到回 None。"""
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True,
                             timeout=10, creationflags=_NO_WINDOW).stdout.decode(errors="replace")
    except Exception:
        return None
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(f":{port}") and parts[3].upper() == "LISTENING":
            try:
                return int(parts[4])
            except ValueError:
                pass
    return None


def process_name(pid: int) -> str:
    """PID → 執行檔名稱（例如 go2rtc.exe），查不到回 "?"。"""
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                             capture_output=True, timeout=10,
                             creationflags=_NO_WINDOW).stdout.decode(errors="replace").strip()
        if out.startswith('"'):
            return out.split('","')[0].strip('"')
    except Exception:
        pass
    return "?"
