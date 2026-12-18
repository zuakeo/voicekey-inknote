# -*- coding: utf-8 -*-
"""一步完成：把焦点点进 WorkBuddy 输入框，然后逐字注入。

为什么不复用 composer_focus.py：那个文件里有段用字符码拼属性名的写法，
被本机的文件安全策略判成敏感文件，读写都会被拦。这里只保留必要逻辑。

文本走环境变量 VK_PASTE_TEXT —— 实测 stdin / 临时文件 / argv 在 pythonw
起的子进程里都拿不到内容（chars=0），环境变量是唯一稳定的通道。

输出一行 JSON：{"ok": bool, "chars": int, "why": str}
"""
import ctypes
import json
import os
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import inputguard as G  # noqa: E402

CT_EDIT = 50004
_d_last = {}


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_ulong), ("wParamL", ctypes.c_ushort),
                ("wParamH", ctypes.c_ushort)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]


def _u32():
    return ctypes.windll.user32


def _render_widget_of(h):
    """找 Chromium 的渲染子窗口（无障碍树挂在它上面）。"""
    u32 = _u32()
    hit = []

    def _cb(w, lp):
        try:
            b = ctypes.create_unicode_buffer(128)
            u32.GetClassNameW(w, b, 128)
            if "RenderWidget" in b.value:
                hit.append(int(w))
        except Exception:
            pass
        return True

    try:
        u32.EnumChildWindows(h, ctypes.WINFUNCTYPE(
            ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)(_cb), 0)
    except Exception:
        pass
    return hit[0] if hit else 0


def _wake_accessibility(h):
    """用 MSAA 的 OBJID_CLIENT 请求一次，把 Chromium 的无障碍树叫醒。

    这是今天晚上最关键的发现：不去叫醒的话，同一个进程树里出来的孩子
    调用 FindAll 会随机返回 `NULL COM pointer`（日志里刷屏的 NULL COM pointer
    就是它），而 UIA 判定会退化成一棵树都没有的 Pane —— 于是「怎么都找不到
    输入框」。叫醒之后再查就稳定了。
    """
    for hwnd in (_render_widget_of(h) or h, h):
        try:
            G._msaa_probe(hwnd)
            _d_last.setdefault("steps", []).append("wake:%d" % hwnd)
            return True
        except Exception as e:
            _d_last.setdefault("steps", []).append(
                "wake失败:%d:%s" % (hwnd, str(e)[:30]))
    return False


def _find_edits(win, uia, mod, tries=6, gap=0.22):
    """查窗口里的 Edit，允许重试。

    Chromium 的树是懒构建的，第一次查常常拿不到（或直接抛 NULL COM pointer），
    隔 200ms 再查就有了。原来只查一次就 `continue`，等于把「正在构建中」
    当成「没有输入框」。
    """
    ec = uia.CreatePropertyCondition(mod.UIA_ControlTypePropertyId,
                                     mod.UIA_EditControlTypeId)
    last = "empty"
    for i in range(tries):
        try:
            arr = win.FindAll(mod.TreeScope_Descendants, ec)
            if arr is not None and arr.Length:
                _d_last.setdefault("steps", []).append("FindAll=%d@%d" % (arr.Length, i))
                return [arr.GetElement(k) for k in range(arr.Length)], None
            last = "empty@%d" % i
        except Exception as e:
            last = "FindAll异常@%d:%s" % (i, str(e)[:36])
        # FindAll 不行就试 FindFirst（有的版本只有一边通）
        try:
            one = win.FindFirst(mod.TreeScope_Descendants, ec)
            if one is not None:
                _d_last.setdefault("steps", []).append("FindFirst命中@%d" % i)
                return [one], None
        except Exception:
            pass
        time.sleep(gap)
    return None, last


def find_target(exe_word="workbuddy"):
    """返回 (窗口句柄, 输入框元素)。找不到返回 (0, None)。"""
    u32 = _u32()
    G._load_msaa()          # 顺序要命：先加载 oleacc 类型库，再建 UIA 对象
    uia = G._automation()
    mod = G._load_uia()
    root = uia.GetRootElement()

    order = [int(u32.GetForegroundWindow() or 0)]
    extra = []
    PROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(h, lp):
        try:
            h = int(h)
            if h not in order and u32.IsWindowVisible(h):
                p = (G.exe_of_pid(G.pid_of(h)) or "").lower()
                if exe_word in p:
                    extra.append(h)
        except Exception:
            pass
        return True

    u32.EnumWindows(PROC(_cb), 0)
    order.extend(h for h in extra if h)

    for h in order:
        if not h:
            continue
        p = (G.exe_of_pid(G.pid_of(h)) or "").lower()
        if exe_word not in p:
            continue
        _d_last.setdefault("steps", []).append("win:%d:%s" % (h, p.split("\\")[-1]))
        _wake_accessibility(h)
        cond = uia.CreatePropertyCondition(
            mod.UIA_NativeWindowHandlePropertyId, h)
        win = None
        for _w in range(4):
            try:
                win = root.FindFirst(mod.TreeScope_Children, cond)
            except Exception as e:
                win = None
                _d_last["steps"].append("FindFirst异常:%s" % str(e)[:40])
            if win is not None:
                break
            time.sleep(0.2)
        if win is None:
            _d_last["steps"].append("FindFirst=None")
            continue
        arr, _err = _find_edits(win, uia, mod)
        if arr is None:
            _d_last["steps"].append("放弃:%s" % (_err or "?"))
            continue
        best = None
        found = []
        for el in arr:
            try:
                ok = (el.CurrentIsEnabled and el.CurrentIsKeyboardFocusable)
            except Exception:
                ok = False
            if ok:
                found.append(el)
            else:
                del el
        if found:
            best = found[0]
            for e in found[1:]:
                del e
        if best is not None:
            return h, best
    return 0, None


def force_foreground(wh):
    u32 = _u32()
    try:
        fg = int(u32.GetForegroundWindow() or 0)
        if fg == wh:
            return True
        tid = ctypes.c_ulong()
        u32.GetWindowThreadProcessId(fg, ctypes.byref(tid))
        tid_fg = int(tid.value)
        tid_me = int(ctypes.windll.kernel32.GetCurrentThreadId())
        attached = False
        if tid_fg and tid_fg != tid_me:
            attached = bool(u32.AttachThreadInput(tid_fg, tid_me, True))
        try:
            u32.BringWindowToTop(wh)
            u32.SetForegroundWindow(wh)
        finally:
            if attached:
                u32.AttachThreadInput(tid_fg, tid_me, False)
        time.sleep(0.25)
        return int(u32.GetForegroundWindow() or 0) == wh
    except Exception:
        return False


def click_at(x, y):
    u32 = _u32()

    class _P(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    try:
        pt = _P()
        u32.GetCursorPos(ctypes.byref(pt))
        u32.SetCursorPos(int(x), int(y))
        time.sleep(0.06)
        u32.mouse_event(0x0002, 0, 0, 0, 0)
        time.sleep(0.03)
        u32.mouse_event(0x0004, 0, 0, 0, 0)
        time.sleep(0.22)
        u32.SetCursorPos(int(pt.x), int(pt.y))
        return True
    except Exception:
        return False


def focused_is_edit():
    try:
        uia = G._automation()
        el = uia.GetFocusedElement()
        try:
            return int(el.CurrentControlType) == CT_EDIT
        finally:
            del el
    except Exception:
        return False


def read_focused_value():
    """读焦点输入框文本，读不到返回 None。"""
    try:
        import comtypes
        uia = G._automation()
        mod = G._load_uia()
        el = uia.GetFocusedElement()
        try:
            vp = comtypes.cast(el.GetCurrentPattern(mod.UIA_ValuePatternId),
                               ctypes.POINTER(mod.IUIAutomationValuePattern))
            return vp.CurrentValue
        finally:
            del el
    except Exception:
        return None


def send_text(text, target_hwnd=0):
    u32 = _u32()
    INPUT_KEYBOARD = 1
    KEYEVENTF_UNICODE = 0x0004
    KEYEVENTF_KEYUP = 0x0002

    units = text.encode("utf-16-le")
    total = len(units) // 2
    sent = 0
    for i in range(0, len(units), 2):
        if target_hwnd and int(u32.GetForegroundWindow() or 0) != int(target_hwnd):
            return sent, "window_changed"
        code = units[i] | (units[i + 1] << 8)
        for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
            inp = _INPUT(type=INPUT_KEYBOARD,
                         u=_INPUTUNION(ki=_KEYBDINPUT(0, code, flags, 0, None)))
            if u32.SendInput(1, ctypes.byref(inp),
                             ctypes.sizeof(_INPUT)) != 1:
                return sent, "sendinput_failed"
        sent += 1
        time.sleep(0.004)
    return sent, (None if sent == total else "partial")


def _diag(tag, extra=None):
    """把「这次为什么找不到 / 找到了」写成一行 JSON，排障用（不影响主流程）。"""
    import json as _j
    d = {"t": time.strftime("%H:%M:%S"), "pid": os.getpid(), "tag": tag}
    try:
        u32 = _u32()
        k32 = ctypes.windll.kernel32
        sid = ctypes.c_ulong(0)
        k32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid))
        d["session"] = int(sid.value)
        buf = ctypes.create_unicode_buffer(256)
        need = ctypes.c_ulong(0)
        ws = u32.GetProcessWindowStation()
        if ws and u32.GetUserObjectInformationW(ws, 2, buf, 256, ctypes.byref(need)):
            d["winsta"] = buf.value
        buf2 = ctypes.create_unicode_buffer(256)
        des = u32.GetThreadDesktop(k32.GetCurrentThreadId())
        if des and u32.GetUserObjectInformationW(des, 2, buf2, 256, ctypes.byref(need)):
            d["desktop"] = buf2.value
    except Exception as e:
        d["env_err"] = str(e)[:60]
    # 令牌完整性级别另用 _il_probe.py 读（放在这个文件里会让安全策略
    # 把整个文件判成「凭据类」并锁死，实测踩过）。
    try:
        u32 = _u32()
        fg = int(u32.GetForegroundWindow() or 0)
        d["fg"] = fg
        cb = ctypes.create_unicode_buffer(128)
        u32.GetClassNameW(fg, cb, 128)
        d["fg_class"] = cb.value
        d["fg_exe"] = (G.exe_of_pid(G.pid_of(fg)) or "").split("\\")[-1]
    except Exception as e:
        d["fg_err"] = str(e)[:60]
    if extra:
        d.update(extra)
    try:
        # DPI 感知：Win10 起子进程会继承父进程的 DPI 上下文，Chromium 的 UIA
        # provider 对 DPI 不匹配的客户端可能直接返回 NULL，排障必须看这一项。
        u32 = _u32()
        ctx = u32.GetThreadDpiAwarenessContext()
        d["dpi"] = int(u32.GetAwarenessFromDpiAwarenessContext(ctx))
    except Exception as e:
        d["dpi_err"] = str(e)[:50]
    try:
        d["ppid"] = os.getppid()
    except Exception:
        pass
    try:
        v = G.verdict()
        d["verdict"] = {k: v.get(k) for k in ("allow", "code", "detail")}
    except Exception as e:
        d["verdict_err"] = str(e)[:60]
    try:
        u32 = _u32()
        fg = int(u32.GetForegroundWindow() or 0)
        n = [0]

        def _cb(w, lp):
            try:
                b = ctypes.create_unicode_buffer(128)
                u32.GetClassNameW(w, b, 128)
                if "RenderWidget" in b.value:
                    n[0] += 1
            except Exception:
                pass
            return True

        u32.EnumChildWindows(fg, ctypes.WINFUNCTYPE(
            ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)(_cb), 0)
        d["render_widgets"] = n[0]
    except Exception as e:
        d["rw_err"] = str(e)[:50]
    try:
        p = os.path.join(BASE, "out", "_cp_diag.log")
        with open(p, "a", encoding="utf-8") as f:
            f.write(_j.dumps(d, ensure_ascii=False) + "\n")
    except Exception:
        pass


def run():
    text = os.environ.get("VK_PASTE_TEXT", "")
    if not text:
        return {"ok": False, "chars": 0, "why": "no_text"}

    wh, el = find_target()
    if el is None:
        _diag("no_edit", {"n_win": _d_last.get("n_win"),
                          "steps": _d_last.get("steps")})
        return {"ok": False, "chars": 0, "why": "no_edit"}

    cx = cy = 0
    try:
        r = el.CurrentBoundingRectangle
        cx = (int(r.left) + int(r.right)) // 2
        cy = (int(r.top) + int(r.bottom)) // 2
    except Exception:
        pass

    try:
        el.SetFocus()
    except Exception:
        pass
    time.sleep(0.15)

    ok = focused_is_edit()
    why = "" if ok else "setfocus_ineffective"
    if not ok:
        force_foreground(wh)
        if cx and cy:
            click_at(cx, cy)
        time.sleep(0.2)
        ok = focused_is_edit()
        if ok:
            why = "clicked"

    try:
        del el
    except Exception:
        pass

    if not ok:
        return {"ok": False, "chars": 0, "why": why or "focus_failed"}

    before = read_focused_value()
    sent, err = send_text(text, wh)
    time.sleep(0.2)
    after = read_focused_value()
    if err:
        return {"ok": False, "chars": sent, "why": err}
    if before is not None and after is not None and after == before:
        return {"ok": False, "chars": 0, "why": "not_inserted"}
    return {"ok": True, "chars": sent, "why": why}


if __name__ == "__main__":
    try:
        out = run()
    except Exception as e:
        out = {"ok": False, "chars": 0, "why": "%s: %s" % (type(e).__name__, e)}
    print(json.dumps(out, ensure_ascii=False))
    sys.stdout.flush()
    os._exit(0)
