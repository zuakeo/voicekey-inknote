# -*- coding: utf-8 -*-
"""语音记事本 —— 普通窗口版。

为什么不做悬浮球：这台机器上 tkinter 的 overrideredirect 小窗口不参与
DWM 合成，连纯色方块都显示不出来；-transparentcolor 那条路我这边截不到图，
没法验证。所以先用最稳的普通窗口，功能一模一样。

用法：
    双击运行 → 出现一个窗口，列出所有语音记录
    点任意一条 → 窗口最小化，文字直接打进你刚才的输入框
    任务栏点回来可以继续用
    右上角 × → 退出

数据：只读 pc/jobs/*.json，不改主程序、不碰剪贴板。
"""
import ctypes
import datetime
import glob
import json
import os
import re
import sys
import tkinter as tk
from ctypes import wintypes

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import inputguard

BG = "#1B1B1D"
CARD = "#2A2A2E"
HOVER = "#3A3A40"
TXT = "#E6E6E9"
SUB = "#8A8A90"
WARN_C = "#D6A45E"

FAMILY = "Microsoft YaHei UI"

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

root = tk.Tk()
root.title("语音记事本")
S = root.winfo_fpixels("1i") / 96.0

W, H = int(400 * S), int(560 * S)
SW = root.winfo_screenwidth()
SH = root.winfo_screenheight()
root.geometry("%dx%d+%d+%d" % (W, H, SW - W - int(40 * S), int(80 * S)))
root.configure(bg=BG)
root.minsize(int(340 * S), int(380 * S))


def F(size=9, bold=False):
    return (FAMILY, size + 3, "bold" if bold else "normal")


def px(v):
    return int(round(v * S))


TIME_RE = re.compile(r"(?:rec|vk)_(\d{8})_(\d{6})")


def note_list():
    items = []
    for p in glob.glob(os.path.join(BASE, "jobs", "*.json")):
        try:
            with open(p, encoding="utf-8") as f:
                st = json.load(f)
        except (OSError, ValueError):
            continue
        text = (st.get("text") or "").strip()
        if not text:
            continue
        cid = os.path.splitext(os.path.basename(p))[0]
        ts = float(st.get("t") or 0)
        m = TIME_RE.search(cid)
        if m:
            try:
                ts = datetime.datetime.strptime(
                    m.group(1) + m.group(2), "%Y%m%d%H%M%S").timestamp()
            except ValueError:
                pass
        items.append({"cid": cid, "text": text, "ts": ts,
                      "paste": (st.get("paste_state") or ""),
                      "offline": cid.startswith("vk_")})
    items.sort(key=lambda r: r["ts"], reverse=True)
    return items


def pending_count(items):
    return sum(1 for i in items if i["paste"] == "NEEDS_REVIEW")


def fmt_time(ts):
    if not ts:
        return "--:--"
    d = datetime.datetime.fromtimestamp(ts)
    today = datetime.date.today()
    if d.date() == today:
        return d.strftime("%H:%M")
    if (today - d.date()).days == 1:
        return "昨天"
    return d.strftime("%m-%d")


def time_color(it):
    if it["paste"] == "NEEDS_REVIEW":
        return WARN_C
    if it["offline"] and not it["paste"]:
        return "#5E5E64"
    return SUB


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


def type_text(text, target=0):
    u32 = ctypes.windll.user32
    UNI, UP = 0x0004, 0x0002
    units = text.encode("utf-16-le")
    for i in range(0, len(units), 2):
        if target and u32.GetForegroundWindow() != target:
            return False
        code = units[i] | (units[i + 1] << 8)
        for flags in (UNI, UNI | UP):
            inp = _IN(type=1, u=_IU(ki=_KBI(0, code, flags, 0, None)))
            if u32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_IN)) != 1:
                return False
    return True


def beep():
    ctypes.windll.user32.MessageBeep(0x40)


head = tk.Frame(root, bg=BG)
head.pack(fill="x", padx=px(16), pady=(px(12), px(6)))
tk.Label(head, text="语音记事本", font=F(11, True), fg=TXT, bg=BG).pack(
    anchor="w")
sub = tk.Label(head, text="", font=F(7), fg=SUB, bg=BG, anchor="w")
sub.pack(fill="x", pady=(px(2), 0))

hint = tk.Label(root, text="点一条 → 直接打进你刚才的窗口", font=F(7),
                fg=SUB, bg=BG, anchor="w")
hint.pack(fill="x", padx=px(16), pady=(0, px(6)))

wrap = tk.Frame(root, bg=BG)
wrap.pack(fill="both", expand=True, padx=px(10))

cvs = tk.Canvas(wrap, bg=BG, highlightthickness=0, bd=0)
cvs.pack(fill="both", expand=True)
stack = tk.Frame(cvs, bg=BG)
cvs.create_window((0, 0), window=stack, anchor="nw", width=W - px(30))


def paint(w, color):
    try:
        w.configure(bg=color)
    except tk.TclError:
        pass
    for c in w.winfo_children():
        paint(c, color)


def blend(c1, c2, k):
    a = tuple(int(c1[i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(c2[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02X%02X%02X" % tuple(
        int(a[i] + (b[i] - a[i]) * k) for i in range(3))


_ht = {}


def hover_to(card, target, steps=6):
    key = str(card)
    if key in _ht:
        try:
            card.after_cancel(_ht[key])
        except Exception:
            pass
    try:
        cur = card.cget("bg")
    except tk.TclError:
        return

    def step(i=0):
        paint(card, blend(cur, target, (i + 1) / float(steps)))
        if i + 1 < steps:
            _ht[key] = card.after(16, lambda: step(i + 1))

    step()


def do_paste(text):
    if not text:
        return
    # 先把记事本最小化：焦点回到刚才那个窗口，再判断能不能输入
    root.iconify()

    def go():
        g = inputguard.verdict()
        if g.get("code") in ("sensitive_window", "secret_field"):
            root.deiconify()
            hint.configure(text="刚才那个是终端或密码框，没粘", fg=WARN_C)
            beep()
            return
        target = g.get("hwnd") or 0
        try:
            if target:
                ctypes.windll.user32.SetForegroundWindow(target)
        except Exception:
            pass
        if not type_text(text, target):
            root.deiconify()
            beep()

    root.after(280, go)


def build_list():
    for c in stack.winfo_children():
        c.destroy()
    items = note_list()
    sub.configure(text="%d 条记录 · %d 条没粘上" %
                      (len(items), pending_count(items)))
    if not items:
        tk.Label(stack, text="还没有记录", font=F(8), fg=SUB, bg=BG).pack(
            pady=px(30))
        return
    for it in items[:120]:
        card = tk.Frame(stack, bg=BG, cursor="hand2")
        card.pack(fill="x", pady=(0, px(1)))

        tk.Label(card, text=fmt_time(it["ts"]), font=F(7),
                 fg=time_color(it), bg=BG, width=5,
                 anchor="w").pack(side="left", padx=(px(8), px(6)),
                                  pady=(px(6), 0), anchor="n")
        one = " ".join(it["text"].split())
        if len(one) > 30:
            one = one[:30] + "…"
        lbl = tk.Label(card, text=one, font=F(9), fg=TXT, bg=BG,
                       anchor="w", justify="left", wraplength=W - px(90))
        lbl.pack(side="left", fill="x", expand=True, padx=(0, px(8)),
                 pady=(px(4), px(6)))

        for w in (card, lbl):
            w.bind("<Button-1>", lambda e, t=it["text"]: do_paste(t))
        card.bind("<Enter>", lambda e, c=card: hover_to(c, HOVER))
        card.bind("<Leave>", lambda e, c=card: hover_to(c, BG))


cvs.bind("<MouseWheel>",
         lambda e: cvs.yview_scroll(int(-e.delta / 120), "unit"))
cvs.bind("<Configure>",
         lambda e: cvs.configure(scrollregion=cvs.bbox("all")))
stack.bind("<Configure>",
           lambda e: cvs.configure(scrollregion=cvs.bbox("all")))

foot = tk.Frame(root, bg=BG)
foot.pack(fill="x", padx=px(16), pady=px(8))
tk.Label(foot, text="橙色的时间 = 当时没粘上", font=F(6), fg=SUB,
         bg=BG).pack(side="left")
tk.Button(foot, text="刷新", font=F(7), bg=CARD, fg=TXT,
          relief="flat", bd=0, padx=px(10), pady=px(3),
          activebackground=HOVER, activeforeground=TXT,
          command=build_list).pack(side="right")

build_list()
root.lift()
try:
    root.focus_force()
except Exception:
    pass
root.attributes("-topmost", True)


def _release_top():
    try:
        root.attributes("-topmost", False)
        root.lift()
    except Exception:
        pass


root.after(1200, _release_top)
root.mainloop()
