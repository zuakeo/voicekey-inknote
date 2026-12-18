# -*- coding: utf-8 -*-
"""全局热键：只干一件事 —— 按下了就把回调交给调用方。

为什么不用第三方库：这台机器上没有 pywin32 / pystray / Pillow，装包要走网；
RegisterHotKey + GetMessage 是系统自带，零依赖，够用。
注意 RegisterHotKey 是**线程亲和**的：注册和 GetMessage 必须在同一个线程。
"""
import ctypes
from ctypes import wintypes

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312

_VK = {
    "space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B,
    "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22,
    "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD,
    "\\": 0xDC, ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
}
for _i in range(1, 25):
    _VK["f%d" % _i] = 0x6F + _i


def parse(spec):
    """'ctrl+alt+v' → (mods, vk)。解析失败抛 ValueError。"""
    mods, vk = 0, None
    for part in (spec or "").lower().replace(" ", "").split("+"):
        if part in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif part == "alt":
            mods |= MOD_ALT
        elif part == "shift":
            mods |= MOD_SHIFT
        elif part in ("win", "super"):
            mods |= MOD_WIN
        elif not part:
            continue
        elif part in _VK:
            vk = _VK[part]
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        else:
            raise ValueError("看不懂的键名：%s" % part)
    if not mods or vk is None:
        raise ValueError("热键至少要一个修饰键加一个主键：%r" % spec)
    return mods, vk


def run(spec, on_press):
    """在当前线程注册热键并跑消息循环。返回 (是否注册成功, 错误说明)。"""
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    u32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int,
                                   ctypes.c_uint, ctypes.c_uint]
    u32.RegisterHotKey.restype = wintypes.BOOL

    try:
        mods, vk = parse(spec)
    except ValueError as e:
        return False, str(e)
    if not u32.RegisterHotKey(None, 1, mods | MOD_NOREPEAT, vk):
        return False, ("注册失败，错误码 %d（多半已被别的程序占用）"
                       % ctypes.get_last_error())

    msg = wintypes.MSG()
    try:
        while True:
            r = u32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if r == 0 or r == -1:
                break
            if msg.message == WM_HOTKEY and int(msg.wParam) == 1:
                try:
                    on_press()
                except Exception:
                    pass
    finally:
        u32.UnregisterHotKey(None, 1)
    return True, ""
