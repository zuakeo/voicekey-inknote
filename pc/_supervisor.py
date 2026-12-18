"""接收服务的守护：每 20 秒探一次 8765，不通就把接收服务拉起来。

2026-12-01 17:45 加第三层：顺带看住语音记事本（悬浮球）。

为什么加：球和它自己的看门狗会在同一时刻被外部 TerminateProcess 一起收走
（RestartManager 会话 / 安全软件扫描都会这么干），两个进程一起死，它俩的
双向互保就完全失效——2026-12-01 已经发生两次（07:44、16:39）。
本进程不占窗口、不占待替换文件，反而最不容易被选中，适合当最后一道兜底。

开销：探互斥体是纯内核对象查询（OpenMutexW，几十微秒、不碰磁盘、不建线程），
跟主循环同频，不新增任何定时器或唤醒；只有真要动手时才写日志。
跟每次都要建 TCP 连接的 8765 探活比，这个更便宜一个数量级。
"""
import ctypes
import datetime
import os
import socket
import subprocess
import time

BASE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(BASE, ".venv312", "Scripts", "pythonw.exe")
SCRIPT = os.path.join(BASE, "run_inkvoice.py")   # 入口换成本文件：它会先装输入隔离补丁
LOG = os.path.join(BASE, "out", "supervisor.log")
CREATE_NO_WINDOW = 0x08000000
DETACHED = 0x00000008

# ── 第三层兜底涉及的名字 ──
NOTES_APP = os.path.join(BASE, "语音悬浮球.pyw")
WD_APP = os.path.join(BASE, "vk_watchdog.pyw")
QUIT_FLAG = os.path.join(BASE, "notes_quit.flag")   # 用户主动退出留的，别硬拉
# 但 flag 可能是很久以前留下的残骸：那时球和看门狗都被外部收走了，
# 没人负责清它，守护就会一直不敢动手——反而变成死锁。所以只认「新鲜」的。
QUIT_GRACE = 8 * 3600
NOTES_MUTEX = "VoiceKeyNotesBall"
WD_MUTEX = "VoiceKeyNotesWatchdog"
SELF_MUTEX = "VoiceKeySupervisor"

SYNCHRONIZE = 0x00100000
ERROR_ALREADY_EXISTS = 183

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateMutexW.restype = ctypes.c_void_p
_k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
_k32.OpenMutexW.restype = ctypes.c_void_p
_k32.OpenMutexW.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_wchar_p]
_k32.CloseHandle.argtypes = [ctypes.c_void_p]


def log(msg):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    line = "%s %s" % (datetime.datetime.now().strftime("%m-%d %H:%M:%S"), msg)
    try:
        p = LOG
        if os.path.exists(p) and os.path.getsize(p) > 512 * 1024:
            os.replace(p, p + ".1")
        with open(p, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


# 单实例：VBS 被双击两次、或自启项和手动启动撞上，都不会出现两个守护。
# 读 183 必须用 get_last_error()——直接 GetLastError() 读的是线程 last-error，
# 中间可能被 ctypes 自己的调用覆盖。
_k32.CreateMutexW(None, False, SELF_MUTEX)
if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
    raise SystemExit(0)


def held(name):
    """互斥体是否被占用。纯内核查询，无 I/O、无分配。"""
    h = _k32.OpenMutexW(SYNCHRONIZE, 0, name)
    if h:
        _k32.CloseHandle(h)
        return True
    return False


def launch(path):
    """静默拉起：DETACHED 不留控制台，stdout/stderr 一律丢弃，绝不会弹窗。"""
    try:
        subprocess.Popen([PY, path], cwd=BASE, close_fds=True,
                         creationflags=DETACHED,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception as e:
        log("拉起 %s 失败: %r" % (os.path.basename(path), e))
        return False


def quit_recently():
    """用户是不是刚主动退出的。过期的 flag 当残留，照常拉起。"""
    try:
        return time.time() - os.path.getmtime(QUIT_FLAG) < QUIT_GRACE
    except OSError:
        return False


def keep_notes():
    """球不在就补上。返回 True = 刚动过手，调用方要多等一会儿再探。"""
    if held(NOTES_MUTEX):
        return False                    # 球在，零动作、零日志
    if quit_recently():
        return False                    # 用户主动点的退出，尊重他，别硬拉
    if not os.path.exists(NOTES_APP):
        return False
    if held(WD_MUTEX):
        # 看门狗还活着却没把球弄回来 = 它自己卡住了，这里直接补球更快。
        # 球起来后会自己 ensure_watchdog()，看到看门狗在就不重复拉起。
        log("球不在了但看门狗在，直接拉起主程序")
        return launch(NOTES_APP)
    log("球和看门狗都不在了，拉起看门狗")
    return launch(WD_APP)


def alive():
    s = socket.socket()
    s.settimeout(2)
    try:
        s.connect(("127.0.0.1", 8765))
        return True
    except OSError:
        return False
    finally:
        s.close()


def cur_ip():
    """极轻地取默认出口 IP，只用来判断「网是不是换了」。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        s.connect(("8.8.8.8", 53))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return ""


def sync_addr():
    """网换了就让设备端地址跟上（脚本自己判断要不要动，见 sync_pc_addr.py）。"""
    try:
        subprocess.Popen([os.path.join(BASE, ".venv312", "Scripts", "pythonw.exe"),
                          os.path.join(BASE, "sync_pc_addr.py")],
                         cwd=BASE, creationflags=CREATE_NO_WINDOW,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        log("地址同步启动失败: %r" % (e,))


log("supervisor start")
fails = 0
last_ip = ""
while True:
    # 电脑换网络（家里 WiFi ↔ 手机热点）会让设备端存的 IP 失效，
    # 用户按语音键就没反应。IP 一变就同步一次，日常零开销。
    ip = cur_ip()
    if ip and ip != last_ip:
        if last_ip:
            log("本机 IP 变了 %s -> %s，同步设备端地址" % (last_ip, ip))
        sync_addr()
        last_ip = ip
    if not alive():
        fails += 1
        try:
            subprocess.Popen([PY, SCRIPT], cwd=BASE, creationflags=CREATE_NO_WINDOW,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            log("8765 不通（第 %d 次），已拉起接收服务" % fails)
        except Exception as e:
            log("拉起失败: %r" % (e,))
        # 拉起后多等一会儿：inkvoice 启动要先 import 一批模块、再做一次任务对账，
        # 10 秒都算正常。以前这里只等 8 秒，探活失败就又拉一个，结果同时躺着两个
        # 实例（一个绑上端口、另一个卡在对账里不走），白占内存。
        time.sleep(25)
    else:
        fails = 0

    # 球的兜底：跟主循环同频，不额外唤醒。球在的时候这里就是一次
    # OpenMutexW 的开销，然后继续睡。
    if keep_notes():
        time.sleep(12)   # 给它启动的时间（看门狗约 8 秒后才会拉起球），别下轮又判成不在

    time.sleep(20)
