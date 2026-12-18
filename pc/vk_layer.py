# -*- coding: utf-8 -*-
"""分层窗口：用 UpdateLayeredWindow 显示带逐像素 alpha 的 PIL 图。

为什么不用 tkinter 的 -transparentcolor：
    颜色键只能把「纯色」抠成透明。抗锯齿后的边缘是半透明像素，
    这些像素跟底色混合，抠出来就是一条彩色毛边；不抗锯齿又是台阶边。
    分层窗口按像素 alpha 合成，边缘干净、没有锯齿、也没有毛边。

和 github 上常见写法的一个区别：**不加 WS_EX_TRANSPARENT**。
加了就成了鼠标穿透窗，点球的同时会点到球后面的窗口（把光标点进别人的输入框）。
不加的话，完全透明的像素仍然穿透，不透明的球体正常接住点击——正好是我们想要的。
"""
import ctypes
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOPMOST = 0x00000008
WS_POPUP = 0x80000000
SW_SHOWNA = 8
ULW_ALPHA = 2


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte),
                ("AlphaFormat", ctypes.c_ubyte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER),
                ("bmiColors", wintypes.DWORD * 3)]


class WNDCLASS(ctypes.Structure):
    _fields_ = [("style", ctypes.c_uint),
                ("lpfnWndProc", ctypes.c_void_p),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", ctypes.c_void_p),
                ("hCursor", ctypes.c_void_p),
                ("hbrBackground", ctypes.c_void_p),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR)]


_CLASS = "VoiceNotesLayer"
_state = {"ok": False, "proc": None}

# 窗口收到的左键状态（供主程序轮询，替代失效的 GetAsyncKeyState）
CLICK = {"down": False, "seq": 0, "ts": 0.0}

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_longlong, wintypes.HWND,
                             ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM)

user32.DefWindowProcW.argtypes = [wintypes.HWND, ctypes.c_uint,
                                  wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_longlong


def _proc(hwnd, msg, wp, lp):
    try:
        # 2026-12-04：窗口自己记点击。主程序原来靠 GetAsyncKeyState 轮询左键，
        # 但这个进程里那个 API 恒返回 0（4 秒长按也测不到），球就彻底点不动了。
        # 窗口消息是另一条路：不透明像素会接住 WM_LBUTTONDOWN，跟那个 API 无关。
        if msg == 0x0201:                  # WM_LBUTTONDOWN
            CLICK["down"] = True
            CLICK["seq"] += 1
            CLICK["ts"] = time.time()
            try:
                user32.SetCapture(hwnd)    # 拖出窗口/在别处松手也能收到 UP
            except Exception:
                pass
            return 0
        if msg == 0x0202:                  # WM_LBUTTONUP
            CLICK["down"] = False
            CLICK["seq"] += 1
            CLICK["ts"] = time.time()
            try:
                user32.ReleaseCapture()
            except Exception:
                pass
            return 0
        if msg == 0x0200 and CLICK["down"]:    # WM_MOUSEMOVE（按住拖动时续命）
            CLICK["ts"] = time.time()
            return 0
        return user32.DefWindowProcW(hwnd, msg, wp, lp)
    except Exception:
        return 0


def _register():
    if _state["ok"]:
        return
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.UpdateLayeredWindow.argtypes = [
        wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
        ctypes.POINTER(wintypes.SIZE), wintypes.HDC,
        ctypes.POINTER(wintypes.POINT), wintypes.COLORREF,
        ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD]
    user32.UpdateLayeredWindow.restype = wintypes.BOOL
    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC, ctypes.POINTER(BITMAPINFO), wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
    gdi32.CreateDIBSection.restype = wintypes.HANDLE
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HANDLE]
    gdi32.SelectObject.restype = wintypes.HANDLE
    gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    _state["proc"] = WNDPROC(_proc)
    wc = WNDCLASS()
    wc.lpfnWndProc = ctypes.cast(_state["proc"], ctypes.c_void_p)
    wc.hInstance = kernel32.GetModuleHandleW(None)
    wc.hCursor = user32.LoadCursorW(None, 32512)
    wc.lpszClassName = _CLASS
    user32.RegisterClassW(ctypes.byref(wc))
    _state["ok"] = True


class Layer:
    def __init__(self, w, h, topmost=True):
        _register()
        ex = WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        if topmost:
            ex |= WS_EX_TOPMOST
        self.hwnd = user32.CreateWindowExW(
            ex, _CLASS, "", WS_POPUP, 0, 0, w, h,
            None, None, kernel32.GetModuleHandleW(None), None)
        self.w, self.h = w, h
        self.visible = False
        user32.ShowWindow(self.hwnd, SW_SHOWNA)
        self.visible = True

    def draw(self, img, x, y):
        w, h = img.size
        hdc_screen = user32.GetDC(0)
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        bi = BITMAPINFO()
        bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bi.bmiHeader.biWidth = w
        bi.bmiHeader.biHeight = -h
        bi.bmiHeader.biPlanes = 1
        bi.bmiHeader.biBitCount = 32
        bi.bmiHeader.biCompression = 0
        ppv = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(hdc_mem, ctypes.byref(bi), 0,
                                      ctypes.byref(ppv), None, 0)
        if not hbmp:
            gdi32.DeleteDC(hdc_mem)
            user32.ReleaseDC(0, hdc_screen)
            return
        gdi32.SelectObject(hdc_mem, hbmp)
        if img.mode != "RGBA":
            img = img.convert("RGBA")
        # UpdateLayeredWindow + AC_SRC_ALPHA 要的是「预乘 alpha」的 BGRA：
        # 每个像素的 RGB 必须先乘上自己的 alpha。
        # Pillow 的 "BGRA" 是非预乘，直接递过去会被系统当成预乘来解释，
        # 半透明像素就整体过亮 —— 白色发灰、圆角外沿一道亮边、看着像锯齿。
        # "BGRa"（小写 a）才是预乘。2026-12-01 实测确认。
        data = img.tobytes("raw", "BGRa")
        ctypes.memmove(ppv, data, min(len(data), w * h * 4))
        bf = BLENDFUNCTION(0, 0, 255, 1)
        pt = wintypes.POINT(int(x), int(y))
        sz = wintypes.SIZE(int(w), int(h))
        src = wintypes.POINT(0, 0)
        user32.UpdateLayeredWindow(self.hwnd, hdc_screen, ctypes.byref(pt),
                                   ctypes.byref(sz), hdc_mem,
                                   ctypes.byref(src), 0, ctypes.byref(bf),
                                   ULW_ALPHA)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(0, hdc_screen)

    def hide(self):
        user32.ShowWindow(self.hwnd, 0)
        self.visible = False

    def show(self):
        user32.ShowWindow(self.hwnd, SW_SHOWNA)
        self.visible = True

    def destroy(self):
        try:
            user32.DestroyWindow(self.hwnd)
        except Exception:
            pass


class LayerWin:
    """把 Layer 包成「像 Tk 窗口」的对象，主程序里原有的 ball.winfo_x() /
    ball.geometry("+x+y") / deiconify / withdraw 这些调用就不用全改。"""

    def __init__(self, w, h, painter):
        self.w, self.h = w, h
        self.painter = painter
        self.layer = Layer(w, h)
        self.x = self.y = 0
        self.state = {}
        self._cache = None          # 渲染好的位图；挪窗口时直接用，别重画
        self._visible = False
        self.layer.hide()

    # —— 伪装成 Tk 窗口 ——
    def winfo_id(self):
        return self.layer.hwnd

    def winfo_x(self):
        return self.x

    def winfo_y(self):
        return self.y

    def winfo_width(self):
        return self.w

    def winfo_height(self):
        return self.h

    def geometry(self, spec):
        s = str(spec)
        try:
            if "+" in s:
                parts = s.split("+")
                self.x, self.y = int(parts[-2]), int(parts[-1])
            # 只是挪位置：拿缓存图直接提交，别重新渲染。
            # 每帧重跑一遍 paint（6 倍超采样 + 多层滤镜 + 缩放）就是拖不动的元凶。
            if self._cache is not None:
                self.layer.draw(self._cache, self.x, self.y)
            else:
                self.paint()
        except Exception:
            pass

    def deiconify(self):
        self.layer.show()
        self._visible = True
        self.paint()

    def withdraw(self):
        self.layer.hide()
        self._visible = False

    def lift(self):
        pass

    def attributes(self, *a, **k):
        pass

    def configure(self, *a, **k):
        pass

    def destroy(self):
        self.layer.destroy()

    # —— 真正的绘制 ——
    def paint(self):
        try:
            img = self.painter(self.w, self.h, self.state)
            self._cache = img
            self.layer.draw(img, self.x, self.y)
        except Exception:
            pass

    def resize(self, w, h):
        """换尺寸（条贴上边时是横的，贴左右边时是竖的）。"""
        if (w, h) == (self.w, self.h):
            return
        was = self._visible
        self.layer.destroy()
        self._cache = None
        self.w, self.h = w, h
        self.layer = Layer(w, h)
        if was:
            self.layer.show()
            self._visible = True
        self.paint()

    def update_state(self, **kw):
        changed = any(self.state.get(k) != v for k, v in kw.items())
        if changed:
            self.state.update(kw)
            self.paint()
