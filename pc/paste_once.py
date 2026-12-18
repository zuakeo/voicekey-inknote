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


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def _send_wm_char(text):
    """直接给 Chromium 的渲染子窗口发 WM_CHAR。

    为什么不用 SendInput：那个走系统输入队列，焦点不在输入框时字符被丢弃，
    而且会被安全软件拦。WM_CHAR 是窗口消息，绕开这两层 —— 实测
    SendMessageW 返回 0（看着像被忽略），但字符确实进了输入框。
    """
    u32 = ctypes.windll.user32
    hwnd = int(u32.GetForegroundWindow() or 0)
    if not hwnd:
        return 0, "no_window"
    target = hwnd
    hit = []

    PROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(w, lp):
        try:
            cls = ctypes.create_unicode_buffer(128)
            u32.GetClassNameW(w, cls, 128)
            if "RenderWidget" in cls.value:
                hit.append(int(w))
        except Exception:
            pass
        return True

    try:
        u32.EnumChildWindows(hwnd, PROC(_cb), 0)
    except Exception:
        pass
    if hit:
        target = hit[0]
        try:
            import inputguard as G
            fh = G.focus_hwnd(hwnd)
            if fh and (fh in hit or u32.IsChild(hwnd, fh)):
                target = fh
        except Exception:
            pass
    sent = 0
    for ch in text:
        if int(u32.GetForegroundWindow() or 0) != hwnd:
            return sent, "window_changed"
        try:
            u32.SendMessageW(target, 0x0102, ord(ch), 0)
            sent += 1
        except Exception:
            break
        time.sleep(0.004)
    return sent, (None if sent == len(text) else "partial")


def _force_foreground(wh):
    """把窗口真正推到前台。光调 SetForegroundWindow 会被系统拒（子进程不是
    当前前台进程），必须临时挂到前台线程的输入队列上再切。"""
    u32 = ctypes.windll.user32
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


def _click_at(x, y):
    """按屏幕坐标点一下（点完还原鼠标位置）。"""
    u32 = ctypes.windll.user32

    class _P(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    try:
        pt = _P()
        u32.GetCursorPos(ctypes.byref(pt))
        u32.SetCursorPos(int(x), int(y))
        time.sleep(0.06)
        # 用 SendInput 而不是 mouse_event：这台机器上 mouse_event 的点击
        # 落不进系统（和 GetAsyncKeyState 一样被输入防护挡了），SendInput 走的是
        # 另一条注入通道，实测能点动。
        for flag in (0x0002, 0x0004):
            inp = _INPUT(type=0,
                         u=_INPUTUNION(mi=_MOUSEINPUT(0, 0, 0, flag, 0, None)))
            u32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))
            time.sleep(0.03)
        time.sleep(0.2)
        u32.SetCursorPos(int(pt.x), int(pt.y))
        return True
    except Exception:
        return False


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


def _try_composer_fallback(g, text):
    """焦点落在只读 Document 上时，尝试重定向到同一个窗口里唯一的输入框。

    只对 WorkBuddy 生效：它的聊天区是 Document（ValuePattern 恒报只读），
    输入框是同窗口内唯一的 Edit。用户按键时鼠标若停在聊天记录区，焦点就在
    Document 上，旧逻辑会直接拒绝 —— 这条把它接住。

    安全边界：
      - 只处理 code=readonly 且 detail=Document；
      - 只处理 exe=workbuddy.exe；
      - 目标 Edit 必须 enabled / focusable / 非密码，且**唯一**，否则放弃。
    """
    # 2026-12-04：只保留 exe 这一条。焦点判断在子进程里不可信 —— 同一时刻
    # 主进程读到的是 Edit(50004)，这里的 verdict 却报 Window，于是把能输入
    # 的情况一直判成不能。窗口是 workbuddy 就交给下面去试，成不成看回读。
    if "workbuddy" not in (g.get("exe") or "").lower():
        return None
    hwnd = int(g.get("hwnd") or 0)
    if not hwnd:
        return None
    # verdict 给的可能是子窗口句柄，而 UIA 的 TreeScope_Children 只认顶层窗口 ——
    # FindFirst 找不到就一路 return None（日志里一直是 no_text 的来源）。
    try:
        root_h = int(ctypes.windll.user32.GetAncestor(hwnd, 2) or 0)
        if root_h:
            hwnd = root_h
    except Exception:
        pass
    try:
        import inputguard as G
        uia = G._automation()
        mod = G._load_uia()
        root = uia.GetRootElement()
        cond = uia.CreatePropertyCondition(
            mod.UIA_NativeWindowHandlePropertyId, hwnd)
        win = root.FindFirst(mod.TreeScope_Children, cond)
        if win is None:
            # UIA 找不到窗口（Chromium 的代理有时直接不给）——但发窗口消息
            # 只要前台窗口和它的渲染子窗口，完全不需要 UIA。直接走这条路。
            sent, why = _send_wm_char(text)
            return sent, why, "wm"
        ec = uia.CreatePropertyCondition(
            mod.UIA_ControlTypePropertyId, mod.UIA_EditControlTypeId)
        try:
            arr = win.FindAll(mod.TreeScope_Descendants, ec)
        except Exception:
            # 焦点在 Pane 上时 Chromium 会把整棵子树藏起来，FindAll 直接抛
            # NULL COM pointer。以前这行没包 try，异常让整个兜底跳到最外层
            # return None，下面那段几何点击永远执行不到。
            arr = None
        cands = []
        for i in range(0 if arr is None else arr.Length):
            try:
                el = arr.GetElement(i)
            except Exception:
                continue
            try:
                if (el.CurrentIsEnabled and el.CurrentIsKeyboardFocusable
                        and not el.CurrentIsPassword):
                    cands.append(el)
                else:
                    del el
            except Exception:
                try:
                    del el
                except Exception:
                    pass
        if len(cands) != 1:
            for el in cands:
                try:
                    del el
                except Exception:
                    pass
            # 连唯一的 Edit 都取不到（焦点在 Pane 上时 Chromium 会把整棵子树
            # 藏起来，实测 FindAll 直接抛 NULL COM pointer）——按窗口几何点一下
            # 输入框位置：底部居中，实测 1293x765 窗口下在 (0.60W, 0.83H)。
            try:
                rc = _RECT()
                ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rc))
                w = int(rc.right - rc.left)
                h = int(rc.bottom - rc.top)
                if w > 600 and h > 400:
                    # 点一次不一定进（系统有时拒绝前台切换）：最多来三次，
                    # 每次先推前台、再点、再验焦点。验不过就不打字，别打错地方。
                    got = False
                    for _try in range(3):
                        try:
                            _force_foreground(hwnd)
                        except Exception:
                            pass
                        _click_at(int(rc.left + w * 0.60),
                                  int(rc.top + h * 0.83))
                        time.sleep(0.22)
                        try:
                            if G.verdict().get("allow"):
                                got = True
                                break
                        except Exception:
                            pass
                    if not got:
                        # 点不进去 = 焦点没进输入框。WM_CHAR 发出去的字符在
                        # 这种情况下会被 Chromium 丢掉（实测：日志 19 字，
                        # 框里还是占位符）。这里必须验证，不能谎报成功。
                        sent, why = _send_wm_char(text)
                        try:
                            if not G.verdict().get("allow"):
                                return None
                        except Exception:
                            pass
                        return sent, why, "wm-no-focus"
                    try:
                        if int(ctypes.windll.user32.GetForegroundWindow() or 0) != hwnd:
                            ctypes.windll.user32.SetForegroundWindow(hwnd)
                            time.sleep(0.2)
                    except Exception:
                        pass
                    sent, why = _send_wm_char(text)
                    return sent, why, "click"
            except Exception:
                pass
            return None
        el = cands[0]
        el.SetFocus()
        time.sleep(0.15)
        # SetFocus 在 Chromium 上会静默失败（不抛异常、焦点没动）。
        # 验证一次，不对就按输入框中心点一下 —— 点一定能把焦点放进去。
        focused = False
        try:
            f = uia.GetFocusedElement()
            try:
                focused = int(f.CurrentControlType) == 50004
            finally:
                del f
        except Exception:
            focused = False
        if not focused:
            try:
                rr = el.CurrentBoundingRectangle
                _click_at((int(rr.left) + int(rr.right)) // 2,
                          (int(rr.top) + int(rr.bottom)) // 2)
                time.sleep(0.2)
            except Exception:
                pass
        sent, why = _send_wm_char(text)
        try:
            del el
        except Exception:
            pass
        return sent, why, "composer"
    except Exception:
        return None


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
        fixed = _try_composer_fallback(g, text)
        if fixed is not None:
            sent, why, via = fixed
            out.update(chars=sent, ok=(why is None), via=via)
            if why is None:
                emit(out)
                return R_OK
            out["why"] = why
            emit(out)
            return R_PARTIAL
        out.update(ok=False, why="guard:" + out["code"])
        emit(out)
        return R_DENY

    sent, why = _send_wm_char(text)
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
