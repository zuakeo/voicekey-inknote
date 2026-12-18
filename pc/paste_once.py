"""独立的「自动输入」进程：UIA 判定 + 逐字注入，只干这一件事。

为什么单独一个进程
------------------
inputguard 走 comtypes/ctypes 调 Windows UI Automation，偶尔会在 C 层崩
（事件日志里是 `_ctypes.pyd` + APPCRASH，Python 自己的 crash.log 抓不到）。
这种崩溃会把整个接收服务一起带走，正在转写的那条任务就跟着丢。

拆成子进程以后，最坏也只是这一次输入没打出去 —— 接收、转写、归档都不受影响，
父进程还能换个干净进程重试一次。

调用约定
--------
父进程（inkvoice.py）把待输入文本从 stdin 灌进来，这里往 stdout 打一行 JSON。
退出码：0 成功 / 2 守卫拒绝 / 3 注入未完成 / 4 异常
"""
import ctypes
import json
import os
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

R_OK, R_DENY, R_PARTIAL, R_ERROR = 0, 2, 3, 4


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_ulong), ("wParamL", ctypes.c_ushort),
                ("wParamH", ctypes.c_ushort)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]


def send_text_checked(text, target_hwnd):
    """逐字注入，边打边确认目标窗口没变。返回 (已输入字数, 原因)。

    原因 None 表示全部成功。中途换窗口就停手 —— 宁可少打，
    也不要把私人内容打进别的程序。
    """
    u32 = ctypes.windll.user32
    INPUT_KEYBOARD = 1
    KEYEVENTF_UNICODE = 0x0004
    KEYEVENTF_KEYUP = 0x0002

    units = text.encode("utf-16-le")
    sent = 0
    total = len(units) // 2
    for i in range(0, len(units), 2):
        if target_hwnd and u32.GetForegroundWindow() != target_hwnd:
            return sent, "window_changed"
        code = units[i] | (units[i + 1] << 8)
        for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
            inp = _INPUT(type=INPUT_KEYBOARD,
                         u=_INPUTUNION(ki=_KEYBDINPUT(0, code, flags, 0, None)))
            if u32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT)) != 1:
                return sent, "sendinput_failed"
        sent += 1
        if sent % 20 == 0:
            time.sleep(0.001)
        else:
            time.sleep(0.004)
    return sent, (None if sent == total else "partial")


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False))
    sys.stdout.flush()


def main():
    text = sys.stdin.buffer.read().decode("utf-8", "replace")
    if not text:
        emit({"ok": False, "why": "empty", "chars": 0})
        return R_DENY

    import inputguard                      # 重活都在这，慢一点无所谓
    g = inputguard.verdict()
    out = {"exe": g.get("exe") or "", "detail": g.get("detail") or "",
           "code": g.get("code") or "", "hwnd": int(g.get("hwnd") or 0),
           "total": len(text), "chars": 0}
    if not g.get("allow"):
        out.update(ok=False, why="guard:" + out["code"])
        emit(out)
        return R_DENY

    sent, why = send_text_checked(text, g.get("hwnd") or 0)
    out.update(chars=sent, ok=(why is None))
    if why is None:
        emit(out)
        return R_OK
    out["why"] = why
    emit(out)
    return R_PARTIAL


if __name__ == "__main__":
    try:
        code = main()
    except BaseException as e:             # 崩之前也要把话说完整
        try:
            emit({"ok": False, "chars": 0,
                  "why": "exception:%s: %s" % (type(e).__name__, e)})
        except Exception:
            pass
        code = R_ERROR
    try:
        sys.stdout.flush()
    except Exception:
        pass
    # 关键：绕过 atexit 和 comtypes 的 COM 收尾，那里正是 _ctypes.pyd 崩溃的地方
    os._exit(code)
