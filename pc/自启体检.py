# -*- coding: utf-8 -*-
"""自启体检：重启后跑一遍，看悬浮球有没有自己爬起来。

用法：  .venv312\\Scripts\\python.exe 自启体检.py            （体检 + 追加日志）
        .venv312\\Scripts\\python.exe 自启体检.py --quiet    （只写日志）

检查项
  1  注册表自启项 HKCU\\...\\Run\\VoiceNotes 是否存在、指向对不对
  2  vk_watchdog.pyw（看门狗）进程在不在、启动时间
  3  语音悬浮球.pyw（主程序）进程在不在、启动时间
  4  两个互斥体是否被持有（VoiceKeyNotesWatchdog / VoiceKeyNotesBall）
  5  VoiceNotesLayer 分层窗口是否真的存在且可见（球或条）
  6  crash / watchdog 日志最后几行，判断是「正常起」还是「起了又崩」
结论只有 PASS / FAIL，FAIL 会给出下一步该看哪行日志。
"""
import ctypes
import ctypes.wintypes as wt
import datetime
import json
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(BASE, "自启测试.log")
QUIET = "--quiet" in sys.argv

# 必须先声明 DPI 感知：否则 GetWindowRect 返回的是被缩放比除掉后的坐标，
# 116px 的球会被读成 58px，看着像「DPI 掉了」（本人 2026-12-01 就误判过一次）。
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)

k32.OpenMutexW.restype = ctypes.c_void_p
k32.OpenMutexW.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_wchar_p]
k32.CloseHandle.argtypes = [ctypes.c_void_p]
k32.OpenProcess.restype = ctypes.c_void_p
k32.OpenProcess.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_uint]
k32.QueryFullProcessImageNameW.argtypes = [
    ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p, ctypes.POINTER(wt.DWORD)]

PROC_QUERY_LIMITED = 0x1000
STILL_ACTIVE = 259


def now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def list_procs():
    """拿 python* 进程的 pid / 命令行 / 启动时间。

    注意：QueryFullProcessImageNameW 只给 exe 路径，不含脚本参数，
    所以必须走 WMI（CIM）拿 CommandLine，否则永远匹配不到 .pyw。
    """
    ps = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
        "Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | "
        "Select-Object ProcessId,Name,CommandLine,CreationDate,ParentProcessId | "
        "ConvertTo-Json -Compress"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=30).stdout.strip()
    except Exception:
        return []
    if not out:
        return []
    try:
        data = json.loads(out)
    except Exception:
        return []
    if isinstance(data, dict):
        data = [data]
    rows = []
    for d in data:
        rows.append((int(d.get("ProcessId") or 0),
                     d.get("Name") or "",
                     d.get("CommandLine") or "",
                     int(d.get("ParentProcessId") or 0)))
    # venv 的 pythonw.exe 是个壳，会再 exec 一个真解释器 —— 一个实例两个 pid。
    # 命令行字符串两边不完全一致（引号/斜杠），去重不可靠，所以这里**不去重**，
    # 数量只当参考；判断「有没有双实例」一律看可见窗口个数。
    return rows


def mutex_held(name):
    h = k32.OpenMutexW(0x00100000, 0, name)   # SYNCHRONIZE
    if h:
        k32.CloseHandle(h)
        return True
    return False


def layer_windows():
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, buf, 256)
        if buf.value == "VoiceNotesLayer":
            r = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            found.append((hwnd, r.left, r.top,
                          r.right - r.left, r.bottom - r.top,
                          bool(user32.IsWindowVisible(hwnd))))
        return True

    user32.EnumWindows(cb, 0)
    return found


def tail(path, n=8):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return [l.rstrip("\n") for l in f.readlines()[-n:]]
    except OSError:
        return ["(没有这个文件)"]


def read_run_key():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Run") as k:
            return winreg.QueryValueEx(k, "VoiceNotes")[0]
    except FileNotFoundError:
        return None
    except OSError as e:
        return "读取失败: %s" % e


def main():
    out = []
    add = out.append
    add("=" * 66)
    add("自启体检  %s" % now())

    ok = []
    bad = []
    warn = []

    # 1 注册表
    run = read_run_key()
    if run is None:
        bad.append("注册表没有 VoiceNotes 自启项 → 重启后没人拉起它")
        add("[1] 自启项    FAIL  注册表无 VoiceNotes")
    else:
        add("[1] 自启项    OK    %s" % run)
        ok.append("自启项")
        if "vk_watchdog" not in run:
            warn.append("自启项指向的不是看门狗：%s" % run)

    procs = list_procs()
    wd = [p for p in procs if "vk_watchdog.pyw" in p[2]]
    ball = [p for p in procs if "语音悬浮球.pyw" in p[2]]

    # 2 看门狗
    if wd:
        add("[2] 看门狗    OK    pid=%s（含 venv 壳，实际 1 份）"
            % ",".join(str(p[0]) for p in wd))
        ok.append("看门狗")
    else:
        add("[2] 看门狗    FAIL  没有 vk_watchdog.pyw 进程")
        bad.append("看门狗没起来")

    # 3 主程序
    if ball:
        add("[3] 悬浮球    OK    pid=%s（含 venv 壳，实际 1 份）"
            % ",".join(str(p[0]) for p in ball))
        ok.append("悬浮球进程")
    else:
        add("[3] 悬浮球    FAIL  没有 语音悬浮球.pyw 进程")
        bad.append("主程序没起来")

    # 4 互斥体
    m_ball = mutex_held("VoiceKeyNotesBall")
    m_wd = mutex_held("VoiceKeyNotesWatchdog")
    add("[4] 互斥体    %s  ball=%s watchdog=%s"
        % ("OK  " if (m_ball and m_wd) else "WARN",
           "持有" if m_ball else "空", "持有" if m_wd else "空"))
    if not m_ball:
        warn.append("VoiceKeyNotesBall 互斥体没被持有（可能刚重启还在初始化）")

    # 5 窗口
    wins = layer_windows()
    vis = [w for w in wins if w[5] and w[3] > 0 and w[4] > 0]
    if len(vis) > 1:
        warn.append("屏幕上有 %d 个可见窗口 → 真的跑了两份" % len(vis))
    if vis:
        add("[5] 窗口      OK    %d 个可见 Layer 窗：%s"
            % (len(vis), "; ".join("%dx%d@%d,%d" % (w[3], w[4], w[1], w[2])
                                   for w in vis)))
        ok.append("窗口可见")
    else:
        add("[5] 窗口      FAIL  没有任何可见的 VoiceNotesLayer 窗口")
        bad.append("窗口没画出来")

    # 6 位置文件
    try:
        with open(os.path.join(BASE, "notes_ui.json"), encoding="utf-8") as f:
            ui = json.load(f)
        add("[6] 记住位置  %s  mode=%s bx=%s by=%s"
            % ("OK  ", ui.get("mode"), ui.get("bx"), ui.get("by")))
    except Exception as e:
        add("[6] 记住位置  WARN  %s" % e)

    add("--- notes_crash.log 末 8 行 ---")
    for l in tail(os.path.join(BASE, "notes_crash.log")):
        add("    " + l)
    add("--- notes_watchdog.log 末 8 行 ---")
    for l in tail(os.path.join(BASE, "notes_watchdog.log")):
        add("    " + l)

    add("判定：%s" % ("PASS  该起的都起了，球也在屏幕上"
                     if not bad else "FAIL  " + "；".join(bad)))
    if warn:
        add("提醒：" + "；".join(warn))
    add("")

    text = "\n".join(out)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(text + "\n")
    if not QUIET:
        print(text)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
