# -*- coding: utf-8 -*-
"""看门狗：悬浮球不在就把它拉起来。

为什么要这个：2026-12-01 07:44 悬浮球无声无息没了，没留任何日志，
用户只会看到「东西不见了」。现在有它兜底，4 秒内自己回来。

和「用户主动退出」区分：主程序退出时会写 notes_quit.flag，
看到这个文件就不重启；主程序下次启动会自己把 flag 删掉。
**看门狗自己启动时会先清掉上一次留下的 flag**，否则「退出 → 重启电脑」
这条路上，flag 会一直躺在磁盘上，看门狗永远不敢拉起主程序。

2026-12-01 07:55 增强：记子进程退出码和存活时长。
以后再「无声消失」，日志里至少能看到是正常退出(0)、被结束(-1?)还是崩了。

开机自启指向本文件（不是主程序），由这里负责拉起。
"""
import ctypes
import os
import subprocess
import time

BASE = os.path.dirname(os.path.abspath(__file__))

# 环境变量只为自测（用假 app 跑一遍逻辑），正式跑不设这些变量
APP = os.environ.get("VK_WD_APP") or os.path.join(BASE, "语音悬浮球.pyw")
PYW = os.environ.get("VK_WD_PYW") or os.path.join(
    BASE, ".venv312", "Scripts", "pythonw.exe")
FLAG = os.environ.get("VK_WD_FLAG") or os.path.join(BASE, "notes_quit.flag")
LOG = os.environ.get("VK_WD_LOG") or os.path.join(BASE, "notes_watchdog.log")
MUTEX = os.environ.get("VK_WD_MUTEX") or "VoiceKeyNotesBall"
WD_MUTEX = os.environ.get("VK_WD_WDMUTEX") or "VoiceKeyNotesWatchdog"

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.OpenMutexW.restype = ctypes.c_void_p
k32.OpenMutexW.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_wchar_p]
k32.CloseHandle.argtypes = [ctypes.c_void_p]
k32.CreateMutexW.restype = ctypes.c_void_p
k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]

# 关键：子进程会继承这里的 DPI 感知级别。不设的话主程序拿到的是 100%，
# 整个界面缩一半、坐标全错（踩过：球变 58px、条变 132x10）。
# 这里故意不设 DPI 感知：主程序自己设（系统级）。看门狗若先设成 PMv2，
# 子进程会继承，Tk 的坐标空间会错乱（踩过：S 变 0.999）。

SYNCHRONIZE = 0x00100000
DETACHED = 0x00000008
DONT_REPLACE = 183      # ERROR_ALREADY_EXISTS


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s  %s\n" % (time.strftime("%m-%d %H:%M:%S"), msg))
    except OSError:
        pass


def held(name):
    h = k32.OpenMutexW(SYNCHRONIZE, 0, name)
    if h:
        k32.CloseHandle(h)
        return True
    return False


def launch():
    try:
        p = subprocess.Popen([PYW, APP], cwd=BASE, close_fds=True,
                             creationflags=DETACHED)
        return p
    except Exception as e:
        log("启动失败: %r" % (e,))
        return None


def clear_stale_flag():
    """看门狗启动 = 新的一轮。上一轮留下的「用户主动退出」标记不算数。"""
    try:
        age = time.time() - os.path.getmtime(FLAG)
    except OSError:
        return
    try:
        os.remove(FLAG)
        ago = ("%.0f 秒" % age) if age < 90 else ("%.0f 分钟" % (age / 60.0))
        log("清掉上次的退出标记（%s前留下的），照常拉起" % ago)
    except OSError as e:
        log("退出标记删不掉: %r" % (e,))


def main():
    # 同主程序：用 get_last_error() 读 183 才确定。
    k32.CreateMutexW(None, False, WD_MUTEX)
    if ctypes.get_last_error() == DONT_REPLACE:
        return                      # 已经有一个看门狗在跑
    log("看门狗启动 pid=%d" % os.getpid())
    clear_stale_flag()
    misses = 0
    child = None
    born = 0.0
    while True:
        if os.path.exists(FLAG):
            misses = 0              # 用户主动退出，别管
            child = None
            time.sleep(5)
            continue

        alive = child is not None and child.poll() is None
        if child is not None and not alive:
            log("主程序退出 code=%s，活了 %.0f 秒"
                % (child.returncode, time.time() - born))
            child = None

        if alive or (child is None and held(MUTEX)):
            misses = 0              # 自己拉的那个，或别人起的实例，都算在
        else:
            misses += 1
            # 连续两次没看到（约 8 秒）才动手，避开程序重启的瞬间
            if misses >= 2:
                log("主程序不在了，重新拉起")
                child = launch()
                born = time.time()
                misses = 0
                time.sleep(8)
                continue
        time.sleep(4)


if __name__ == "__main__":
    main()
