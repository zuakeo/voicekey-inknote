# -*- coding: utf-8 -*-
"""把一段文字写进 Windows 系统剪贴板。

为什么不用 Tk 的 clipboard_append：
Tk 的剪贴板是「程序活着才有」，进程一退内容就没了，而且跨程序偶尔有延迟。
直接走 Win32 的 OpenClipboard / SetClipboardData(CF_UNICODETEXT)，
数据交给系统管，关掉本程序也还在。

注意 64 位下句柄必须声明成 c_void_p，否则返回值被截成 32 位，
后续 memmove 会写到错误地址。
"""
import ctypes
import time

u32 = ctypes.windll.user32
k32 = ctypes.windll.kernel32

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

k32.GlobalAlloc.restype = ctypes.c_void_p
k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
k32.GlobalLock.restype = ctypes.c_void_p
k32.GlobalLock.argtypes = [ctypes.c_void_p]
k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
k32.GlobalFree.argtypes = [ctypes.c_void_p]
u32.SetClipboardData.restype = ctypes.c_void_p
u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
u32.OpenClipboard.argtypes = [ctypes.c_void_p]
u32.OpenClipboard.restype = ctypes.c_int


def set_text(text, tries=10, gap=0.03):
    """写剪贴板。返回 (成功?, 说明)。

    别的程序（输入法、远程桌面、剪贴板管理器）可能正占着剪贴板，
    所以 OpenClipboard 失败要重试，不能一次失败就算了。
    """
    if not text:
        return False, "内容为空"
    data = text.encode("utf-16-le") + b"\x00\x00"
    for _ in range(tries):
        if not u32.OpenClipboard(None):
            time.sleep(gap)
            continue
        h = None
        try:
            u32.EmptyClipboard()
            h = k32.GlobalAlloc(GMEM_MOVEABLE, len(data))
            if not h:
                return False, "内存分配失败"
            p = k32.GlobalLock(h)
            if not p:
                return False, "内存锁定失败"
            ctypes.memmove(p, data, len(data))
            k32.GlobalUnlock(h)
            if not u32.SetClipboardData(CF_UNICODETEXT, h):
                return False, "写入剪贴板失败"
            h = None          # 所有权交给系统了，别再释放
            return True, ""
        finally:
            if h:
                k32.GlobalFree(h)
            u32.CloseClipboard()
    return False, "剪贴板被别的程序占着，等会儿再试"


def get_text():
    """读回剪贴板（测试用）。"""
    if not u32.OpenClipboard(None):
        return None
    try:
        h = u32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return None
        p = k32.GlobalLock(h)
        if not p:
            return None
        try:
            return ctypes.wstring_at(p)
        finally:
            k32.GlobalUnlock(h)
    finally:
        u32.CloseClipboard()


u32.GetClipboardData.restype = ctypes.c_void_p
