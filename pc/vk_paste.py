# -*- coding: utf-8 -*-
"""把一段文字打进「刚才那个窗口」。

三条原则（本轮和用户确认过的）：
1. 只在用户点击之后才输入，绝不自己找窗口盲粘。
2. 终端 / 密码框 / 没有前台窗口 → 不打，把原因说出来。
3. UIA 不确定时（比如 Win11 记事本刚打开会被判成 Button）→ 照打，
   但必须把「不确定」这件事显示出来，不许当成成功糊过去。

不走剪贴板、不改前台窗口的标题，纯 SendInput 逐字。
"""
import ctypes
from ctypes import wintypes

import inputguard

u32 = ctypes.windll.user32

_GWL_EXSTYLE = -20
_HARD_DENY = {
    "sensitive_window": "前台是终端或密码类窗口，没打",
    "secret_field": "焦点在密码框，没打",
    "no_foreground": "没找到可输入的前台窗口",
}


def own_pid():
    return ctypes.windll.kernel32.GetCurrentProcessId()


def pid_of(hwnd):
    if not hwnd:
        return 0
    p = wintypes.DWORD()
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
    return int(p.value)


def title_of(hwnd):
    n = u32.GetWindowTextLengthW(hwnd)
    b = ctypes.create_unicode_buffer(n + 1)
    u32.GetWindowTextW(hwnd, b, n + 1)
    t = b.value.strip()
    return (t[:22] + "…") if len(t) > 22 else (t or "未命名窗口")


class _KBI(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _MI(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _HI(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_ulong), ("wParamL", ctypes.c_ushort),
                ("wParamH", ctypes.c_ushort)]


class _IU(ctypes.Union):
    _fields_ = [("mi", _MI), ("ki", _KBI), ("hi", _HI)]


class _IN(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _IU)]


def _send(code, flags):
    inp = _IN(type=1, u=_IU(ki=_KBI(0, code, flags, 0, None)))
    return u32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_IN)) == 1


def type_text(text, target=0):
    """逐字送 unicode。中途前台变了立刻停，返回已送出的字数。"""
    units = text.encode("utf-16-le")
    sent = 0
    for i in range(0, len(units), 2):
        if target and u32.GetForegroundWindow() != target:
            return sent, "焦点中途跑到别的窗口了"
        code = units[i] | (units[i + 1] << 8)
        if not _send(code, 0x0004) or not _send(code, 0x0006):
            return sent, "SendInput 被系统拒绝"
        sent += 1
    return sent, ""


def attempt(text, last_foreign=0):
    """返回 (状态, 提示语)。状态：ok / warn / deny / partial。"""
    hwnd = u32.GetForegroundWindow()
    if not hwnd or pid_of(hwnd) == own_pid():
        # 前台成了自己（保险起见）：退回上一次记录到的别人的窗口
        hwnd = last_foreign
    if not hwnd:
        return "deny", "没有可输入的前台窗口"

    g = inputguard.verdict(hwnd)
    code = g.get("code") or ""
    if code in _HARD_DENY:
        return "deny", _HARD_DENY[code]

    name = title_of(hwnd)
    sent, err = type_text(text, hwnd)
    if err:
        if sent:
            return "partial", "只打进 %d 个字，%s" % (sent, err)
        return "deny", err
    if g.get("allow"):
        return "ok", "已输入 → %s" % name
    return "warn", "已输入 → %s（UIA 说不像文本框：%s）" % (name, code or "未知")
