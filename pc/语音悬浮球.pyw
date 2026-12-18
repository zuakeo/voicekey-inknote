# -*- coding: utf-8 -*-
"""语音悬浮球 —— 球 ⇄ 贴边条 ⇄ 面板，点一条复制到剪贴板。

和旧版（普通窗口）的区别：
- 不抢焦点：三个窗口都是 WS_EX_NOACTIVATE，点它的时候前台窗口不变，
  所以「刚才那个窗口」是确定的，不需要先最小化自己再猜。
- 只读 pc\\jobs\\*.json，不改 inkvoice.py，不走剪贴板。
- 点一条才输入，输入结果（成功/被拒/只打了一半）都写在面板底部。

退出：右键球、右键条，或 Ctrl+Alt+Q。
呼出：Ctrl+Alt+Space。
位置：记住球/条的坐标，存在 pc\\notes_ui.json。
"""
import ctypes
import faulthandler
import json
import math
import os
import subprocess
import sys
import time
import traceback

from PIL import Image, ImageChops, ImageDraw, ImageFilter
import threading
import tkinter as tk
from ctypes import wintypes

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

# DPI 感知必须最先设，且在任何线程/窗口之前（否则会掉成 100%，界面缩一半）
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

# 崩溃就留证据：硬崩（访问越界之类）也能落一行堆栈
try:
    _LOG = open(os.path.join(BASE, "notes_crash.log"), "a", buffering=1,
                encoding="utf-8")
    faulthandler.enable(_LOG)
    _LOG.write("\n===== 启动 %s =====\n"
               % __import__("time").strftime("%m-%d %H:%M:%S"))
except Exception:
    _LOG = None

try:
    os.remove(os.path.join(BASE, "notes_quit.flag"))   # 清掉上次的主动退出标记
except OSError:
    pass

import vk_data
import vk_clip
import vk_layer
import vk_paste

# ────────────────────────── 外观常量 ──────────────────────────
# 配色取自火绒网速窗截图：外框近黑 #141414、内层更黑 #050505、
# 边框是一条低对比的灰线 #3A3A3A（不是白线）
PANEL = "#101010"          # 主体填充
INNER = "#050505"          # 内层面板（面板正文区、行悬停时的底）
LINE = "#242424"           # 分隔线
TXT = "#E9E9E9"            # 正文
SUB = "#8A8A8A"            # 时间 / 计数等次要文字
HOVER = "#1B1B1B"          # 悬停行底色
EDGE = "#3A3A3A"           # 边框（关键改动：原来是近白 #EFEDE7）
WAVE_C = "#C9C9C9"         # 球里的声波竖条
DOT_C = "#C9C9C9"          # 条上的三个点
BADGE_BG = "#D9D9D9"       # 角标底
BADGE_FG = "#0A0A0A"       # 角标数字
OK_C = "#74D6B2"
WARN_C = "#EABE74"
DENY_C = "#F08A7A"
TRANS = "#FF00FE"          # 颜色键，别在界面里用这个颜色
FAMILY = "Microsoft YaHei UI"
HOVER_EXPAND = False       # 条悬停是否自动展开；False = 只能点击展开（这样才抓得住拖）

VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
GWLP_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080

DEBUG = bool(os.environ.get("VK_DEBUG"))
UI_JSON = os.path.join(BASE, "notes_ui.json")

# ────────────────────────── 启动：单实例 + DPI ──────────────────────────
# 用 use_last_error=True + ctypes.get_last_error() 读 183。
# 直接调 GetLastError() 读的是线程 last-error，ctypes 在两次调用之间可能把它改掉，
# 属于运气问题；这样写才是确定的。
# 附：「进程列表里看到两个 pid」不是双实例 —— venv 的 pythonw.exe 是壳，
# 会再 exec 一个真解释器，一个实例本来就是两个 pid（2026-12-01 误判过）。
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateMutexW.restype = ctypes.c_void_p
_k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
_k32.CreateMutexW(None, False, "VoiceKeyNotesBall")
if ctypes.get_last_error() == 183:      # ERROR_ALREADY_EXISTS
    sys.exit(0)

# ─────────────── 看门狗：它盯着我，我起来了也要把它拉起来 ───────────────
# 2026-12-01：球无声消失过一次（进程被外部收走），留了看门狗兜底。
# 反过来，如果先起来的是我（双击、被别的程序拉起），也得保证它在。
WD_APP = os.path.join(BASE, "vk_watchdog.pyw")
WD_PYW = os.path.join(BASE, ".venv312", "Scripts", "pythonw.exe")
_k32.OpenMutexW.restype = ctypes.c_void_p
_k32.OpenMutexW.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_wchar_p]
_k32.CloseHandle.argtypes = [ctypes.c_void_p]


def _watchdog_alive():
    h = _k32.OpenMutexW(0x00100000, 0, "VoiceKeyNotesWatchdog")
    if h:
        _k32.CloseHandle(h)
        return True
    return False


def ensure_watchdog():
    if _watchdog_alive() or not os.path.exists(WD_APP):
        return
    try:
        subprocess.Popen([WD_PYW, WD_APP], cwd=BASE, close_fds=True,
                         creationflags=0x00000008)      # DETACHED_PROCESS
    except Exception:
        pass


def _watchdog_loop():
    while True:
        ensure_watchdog()
        time.sleep(45)


threading.Thread(target=_watchdog_loop, daemon=True).start()

root = tk.Tk()
root.withdraw()
S = root.winfo_fpixels("1i") / 96.0
SW = root.winfo_screenwidth()
SH = root.winfo_screenheight()
if _LOG:
    _LOG.write("DPI 探测: S=%.3f screen=%dx%d\n" % (S, SW, SH))

# 被别的进程拉起时，偶尔会继承到错误的 DPI 上下文，界面缩一半。
# 这时让 explorer 重新起一个自己（explorer 属于无感知父进程，子进程能自己设）。
# 用文件做一次性标记，防止无限重启。
_flag = os.path.join(BASE, "notes_relaunch.once")
if S < 1.5:
    if os.path.exists(_flag):
        try:
            os.remove(_flag)
        except OSError:
            pass
        if _LOG:
            _LOG.write("重拉后缩放仍不对，先这样跑\n")
    else:
        try:
            open(_flag, "w").close()
        except OSError:
            pass
        if _LOG:
            _LOG.write("缩放不对(S=%.3f)，走 explorer 重拉\n" % S)
        try:
            subprocess.Popen(["explorer.exe", os.path.abspath(__file__)])
        except Exception:
            pass
        sys.exit(0)


def px(v):
    return int(round(v * S))


class _R(ctypes.Structure):
    _fields_ = [("l", wintypes.LONG), ("t", wintypes.LONG),
                ("r", wintypes.LONG), ("b", wintypes.LONG)]


_r = _R()
ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(_r), 0)
WORKH = (_r.b - _r.t) if _r.b > _r.t else SH

u32 = ctypes.windll.user32

W, H = px(400), px(520)
RADIUS = px(14)
IW, IH = W - 2 * RADIUS, H - 2 * RADIUS
BALL = px(58)
BAR_W, BAR_H = px(24), px(150)    # 窗口宽度（含两侧发光留白）
BAR_PAD = max(2, px(4))           # 发光留白：必须留，否则展开时条会溢出窗口被裁
BAR_THICK_MAX = BAR_W - BAR_PAD       # 条体贴着屏幕边，只在朝内一侧留发光余量
BAR_W_IDLE = max(px(7), px(9))    # 收拢态也要有厚度，否则就是一根滚动条
_bar_dyn = {"cur": BAR_W_IDLE}    # 当前厚度（物理像素），tick 里缓动
MARGIN = px(24)
SNAP = px(90)


def font(size, bold=False):
    """像素字号（负数=像素），不受 tk scaling 影响。"""
    return (FAMILY, -px(size), "bold" if bold else "normal")


# ────────────────────────── 位置记忆 ──────────────────────────
def load_ui():
    # 默认放在吸附区之外，不然第一次拖一下就被吸成条，看着像「球丢了」
    dflt_bx, dflt_by = SW - BALL - px(120), WORKH - BALL - px(96)
    try:
        with open(UI_JSON, encoding="utf-8") as f:
            d = json.load(f)
        bx = int(d.get("bx", dflt_bx))
        by = int(d.get("by", dflt_by))
        if not (0 <= bx <= SW - BALL) or not (0 <= by <= WORKH - BALL):
            bx, by = dflt_bx, dflt_by          # 记忆坏了就回默认位置
        return {
            "mode": d.get("mode") if d.get("mode") in ("ball", "bar") else "ball",
            "bx": bx, "by": by,
            "bar_y": int(d.get("bar_y", MARGIN + px(160))),
            "edge": d.get("edge") if d.get("edge") in ("left", "right", "top")
                    else "right",
            "panel": [int(v) for v in d.get("panel", [])
                      if isinstance(v, (int, float))][:2],
        }
    except (OSError, ValueError, TypeError):
        return {"mode": "ball", "bx": dflt_bx, "by": dflt_by,
                "bar_y": MARGIN + px(160), "panel": [], "edge": "right"}


def save_ui():
    try:
        m = st["mode"]
        if m == "panel":
            m = st["from"] if st["from"] in ("ball", "bar") else "ball"
        elif m == "hidden":
            m = st["fs_mode"] if st["fs_mode"] in ("ball", "bar") else "ball"
        with open(UI_JSON, "w", encoding="utf-8") as f:
            json.dump({"mode": m, "bx": st["bx"], "by": st["by"],
                       "bar_y": st["by_bar"],
                       "edge": st["bar_edge"],
                       "panel": list(st["panel_pos"] or [])},
                      f, ensure_ascii=False)
    except Exception:
        pass


UI = load_ui()
# 注意：这套「隐藏 root + 三个 Toplevel」的结构下，winfo_ismapped() 和
# IsWindowVisible() 都会返回假，但窗口其实画得出来（所属窗口的怪脾气）。
# 所以谁是当前形态，只认 st["mode"] 这一个来源，别问 Tk。
st = {"mode": UI["mode"], "bx": UI["bx"], "by": UI["by"],
      "by_bar": UI["bar_y"], "bar_edge": UI.get("edge") or "right",
      "down": False, "grab": None,
      "moved": False, "sx": 0, "sy": 0, "bdx": 0, "bdy": 0, "leave": 0,
      "grace": 0, "arm": 0, "armed": False, "idle": 0,
      "last_foreign": 0, "status": "", "t": 0,
      "quit": False, "row": -1, "anchor": UI["by"] + BALL // 2,
      "from": "ball", "suppress": False, "hover": 0, "sliding": False,
      "lx": -1, "ly": -1, "last_input": 0.0,
      "fs": False, "fs_mode": "ball", "hot": threading.Event(),
      "panel_pos": tuple(UI["panel"]) if len(UI.get("panel") or []) == 2 else None,
      "pdx": 0, "pdy": 0}


def clamp(v, lo, hi):
    return max(lo, min(hi, int(v)))


def cursor():
    p = wintypes.POINT()
    u32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def down_key(vk):
    return bool(u32.GetAsyncKeyState(vk) & 0x8000)


def no_activate(win):
    try:
        hwnd = u32.GetParent(win.winfo_id()) or win.winfo_id()
        ex = u32.GetWindowLongW(hwnd, GWLP_EXSTYLE)
        u32.SetWindowLongW(hwnd, GWLP_EXSTYLE,
                           ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
    except Exception:
        pass


def raise_top(win):
    """压过别的置顶窗口（Tk 的 lift() 只在 Tk 自己的窗口间排序，不管用）。

    注意 64 位下必须把 HWND_TOPMOST(-1) 按句柄宽度传，否则变成 0xFFFFFFFF
    这个无效句柄，调用直接失败。火绒网速窗会一直抢，抢不过就算了。
    """
    try:
        fn = ctypes.WinDLL("user32").SetWindowPos
        fn.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
                       ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        hwnd = u32.GetParent(win.winfo_id()) or win.winfo_id()
        fn(wintypes.HWND(hwnd), wintypes.HWND(-1), 0, 0, 0, 0,
           0x0001 | 0x0002 | 0x0010)
    except Exception:
        pass


def round_rect(cv, x0, y0, x1, y1, r, **kw):
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r,
           x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
           x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, **kw)


def dump_debug(**kw):
    if not DEBUG and not os.path.exists(
            os.path.join(BASE, "notes_debug.on")):
        return
    try:
        kw["mode"] = st["mode"]
        try:
            kw["texts"] = [r[2] for r in ROWS]
        except Exception:
            pass
        try:
            kw["close"] = [close_btn.winfo_rootx(), close_btn.winfo_rooty(),
                           close_btn.winfo_width(), close_btn.winfo_height()]
        except Exception:
            pass
        with open(os.path.join(BASE, "notes_debug.json"), "w",
                  encoding="utf-8") as f:
            json.dump(kw, f, ensure_ascii=False)
    except Exception:
        pass


def dump_state(tag, **extra):
    """调试探针：记录一次事件的内部状态。只在 VK_DEBUG=1 时写。"""
    if not DEBUG and not os.path.exists(
            os.path.join(BASE, "notes_debug.on")):
        return
    try:
        with open(os.path.join(BASE, "notes_state.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"tag": tag, "mode": st["mode"], "grab": st["grab"],
                       "down": st["down"], "moved": st["moved"],
                       "arm": st["arm"], "sx": st["sx"], "sy": st["sy"],
                       "bx": st["bx"], "by": st["by"],
                       "by_bar": st["by_bar"], "ticks": st["t"],
                       "bar_rect": [SW - BAR_W, st["by_bar"], SW,
                                    st["by_bar"] + BAR_H],
                       "row": st.get("row"), "rows": len(ROWS),
                       "scroll": round(body.canvasy(0), 1),
                       "body_top": body.winfo_rooty(), **extra},
                      f, ensure_ascii=False)
    except Exception:
        pass


# ────────────────────────── 面板 ──────────────────────────
panel = tk.Toplevel(root)
panel.withdraw()
panel.overrideredirect(True)
panel.attributes("-topmost", True)
panel.attributes("-transparentcolor", TRANS)
panel.configure(bg=TRANS)
panel.geometry("%dx%d+%d+%d" % (W, H, SW + px(60), MARGIN))

pcv = tk.Canvas(panel, width=W, height=H, bg=TRANS, highlightthickness=0, bd=0)
pcv.place(x=0, y=0, width=W, height=H)
round_rect(pcv, px(1), px(1), W - px(1), H - px(1), RADIUS,
           fill=PANEL, outline=EDGE, width=1)

inner = tk.Frame(panel, bg=PANEL)
pcv.create_window(RADIUS, RADIUS, window=inner, anchor="nw",
                  width=IW, height=IH)

head = tk.Frame(inner, bg=PANEL, height=px(64), cursor="fleur")
head.pack(fill="x")
head.pack_propagate(False)
top = tk.Frame(head, bg=PANEL)
top.pack(fill="x", padx=px(16), pady=(px(11), 0))
tk.Label(top, text="语音记事本", font=font(17, True), fg=TXT, bg=PANEL,
         anchor="w").pack(side="left")
close_btn = tk.Label(top, text="×", font=font(15), fg=SUB, bg=PANEL,
                     cursor="hand2", padx=px(6))
close_btn.pack(side="right")
count_lbl = tk.Label(head, text="", font=font(12), fg=SUB, bg=PANEL, anchor="w")
count_lbl.pack(fill="x", padx=px(16))

tk.Frame(inner, height=1, bg=LINE).pack(fill="x")

# ── 分组：本机记录 / 手机便签 ────────────────────────────────────────
# 手机那组读 out\inknote_backup\notes.json（InkNote 同步过来的，只读）。
# 别把两组混一个列表里 —— 一个是电脑收到的，一个是电脑当时收不到的。
MODE = {"cur": "local"}
INK_FILE = os.path.join(BASE, "out", "inknote_backup", "notes.json")
TAG_PHONE = ("手机", "#1B2C42", "#7FB6E8")
TAB_ON = "#1F1F1F"
TAB_BAR = tk.Frame(inner, bg=PANEL, height=px(30))
TAB_BAR.pack(fill="x")
TAB_BAR.pack_propagate(False)
TABS = {}


def _make_tab(key, text):
    lbl = tk.Label(TAB_BAR, text=text, font=font(12), fg=SUB, bg=PANEL,
                   cursor="hand2", padx=px(9), pady=px(2))
    lbl.pack(side="left", padx=(px(14) if key == "local" else px(2), 0))
    lbl.bind("<Button-1>", lambda e, k=key: _tab_click(k))
    TABS[key] = lbl
    return lbl


def _paint_tabs():
    for k, lbl in TABS.items():
        on = (MODE["cur"] == k)
        try:
            lbl.configure(fg=TXT if on else SUB, bg=TAB_ON if on else PANEL)
        except tk.TclError:
            pass


def _tab_click(key):
    if MODE["cur"] == key:
        return
    MODE["cur"] = key
    _paint_tabs()
    _cache["mt"] = None
    refresh(force=True)
    set_status("点一条 → 复制到剪贴板")
    if _LOG:
        _LOG.write("切到分组 %s\n" % key)


_make_tab("local", "本机记录")
_make_tab("phone", "手机便签")
_paint_tabs()

foot = tk.Frame(inner, bg=PANEL, height=px(32), cursor="fleur")
foot.pack(fill="x", side="bottom")
foot.pack_propagate(False)
status_lbl = tk.Label(foot, text="点一条 → 复制到剪贴板",
                      font=font(12), fg=SUB, bg=PANEL, anchor="w")
status_lbl.pack(fill="x", padx=px(16))
tk.Frame(inner, height=1, bg=LINE).pack(fill="x", side="bottom")

body = tk.Canvas(inner, bg=PANEL, highlightthickness=0, bd=0)
body.pack(fill="both", expand=True)

CHAR_W = {}


def text_w(s, size):
    """粗略估宽：中文按 1 个字宽，ASCII 按 0.55。只用于排版留白。"""
    if size not in CHAR_W:
        CHAR_W[size] = px(size)
    return sum(CHAR_W[size] if ord(c) > 127 else CHAR_W[size] * 0.55
               for c in s)


ROWS = []       # [(y0, y1, text)]


def build_rows(items):
    body.delete("all")
    del ROWS[:]
    try:
        hl[0] = None
        hl_idx[0] = -2
    except NameError:
        pass
    pad = px(16)
    wrap = IW - pad * 2
    y = px(10)
    if not items:
        empty = ("手机便签还没同步过来" if MODE["cur"] == "phone"
                 else "还没有记录")
        body.create_text(pad, y + px(18), text=empty, anchor="nw",
                         font=font(13), fill=SUB)
        body.configure(scrollregion=(0, 0, IW, y + px(50)))
        return
    for it in items:
        t1 = body.create_text(pad, y, anchor="nw", font=font(11),
                              fill=SUB, text=it["when"])
        b1 = body.bbox(t1)
        tx = (b1[2] if b1 else pad + px(40)) + px(8)
        tag_txt = it["tag"]
        tw = text_w(tag_txt, 10)
        body.create_rectangle(tx, y - px(1), tx + tw + px(10),
                              y + px(14), fill=it["tag_bg"], outline="")
        body.create_text(tx + px(5), y - px(1), anchor="nw", font=font(11),
                         fill=it["tag_fg"], text=tag_txt)
        t2 = body.create_text(pad, y + px(19), anchor="nw", font=font(16),
                              fill=TXT, text=it["text"], width=wrap,
                              justify="left")
        b2 = body.bbox(t2)
        h2 = (b2[3] - b2[1]) if b2 else px(20)
        y0 = y - px(6)
        y1 = y + px(19) + h2 + px(9)
        ROWS.append((y0, y1, it["text"]))
        y = y1
        body.create_line(px(16), y, IW - px(16), y, fill=LINE)
        y += px(1)
    body.configure(scrollregion=(0, 0, IW, y + px(8)))
    body.yview_moveto(0)


def _wheel(e):
    if st["mode"] != "panel":
        return
    try:
        body.yview_scroll(int(-e.delta / 120), "unit")
    except Exception:
        pass


panel.bind_all("<MouseWheel>", _wheel)


hl = [None]
hl_idx = [-2]


def hover_row(cy):
    """鼠标在哪一行就高亮哪一行。同一行不重复画（每帧重画很吃 CPU）。"""
    for i, (y0, y1, _t) in enumerate(ROWS):
        if y0 <= cy < y1:
            if i == hl_idx[0] and hl[0] is not None:
                return i
            hl_idx[0] = i
            if hl[0] is None:
                hl[0] = body.create_rectangle(px(8), y0, IW - px(8), y1,
                                              fill=HOVER, outline="")
                body.tag_lower(hl[0])
            else:
                body.coords(hl[0], px(8), y0, IW - px(8), y1)
                body.tag_raise(hl[0])
                body.tag_lower(hl[0])
            return i
    if hl[0] is not None:
        body.delete(hl[0])
        hl[0] = None
    hl_idx[0] = -1
    return -1


def body_local_y(sy):
    """屏幕 y → body 画布 y。"""
    top = body.winfo_rooty()
    return sy - top + int(body.canvasy(0))


_sig = [None]
_cache = {"mt": None, "items": []}


def phone_items():
    """手机便签：只读 notes.json，按时间倒序。空文字的那条给个说明，不留白卡。"""
    out = []
    try:
        with open(INK_FILE, encoding="utf-8") as f:
            d = json.load(f)
        notes = d.get("notes") if isinstance(d, dict) else None
    except (OSError, ValueError):
        return out
    for it in notes or []:
        if not isinstance(it, dict):
            continue
        try:
            created = int(it.get("created") or 0)
            sec = int(it.get("sec") or 0)
        except (TypeError, ValueError):
            continue
        text = (it.get("text") or "").strip()
        if not text:
            text = "（这条只有录音，没转成字）"
        ts = created / 1000.0
        out.append({"text": text, "ts": ts,
                    "when": vk_data.fmt_time(ts),
                    "tag": TAG_PHONE[0], "tag_bg": TAG_PHONE[1],
                    "tag_fg": TAG_PHONE[2], "pending": False,
                    "sec": sec, "phone": True})
    out.sort(key=lambda r: r["ts"], reverse=True)
    return out


def load_items():
    """带缓存：源文件没变就不重读（jobs 有一百多个 json，手机便签只有一个）。"""
    phone = MODE["cur"] == "phone"
    src = INK_FILE if phone else vk_data.JOBS
    try:
        mt = os.path.getmtime(src)
    except OSError:
        mt = 0.0
    if mt != _cache["mt"] or _cache.get("mode") != MODE["cur"]:
        _cache["items"] = phone_items() if phone else vk_data.load()
        _cache["mt"] = mt
        _cache["mode"] = MODE["cur"]
    return _cache["items"]


def _data_sig(items):
    """数据指纹：分组 + 条数 + 源文件修改时间。记录只增不改，够用。"""
    src = INK_FILE if MODE["cur"] == "phone" else vk_data.JOBS
    try:
        mt = os.path.getmtime(src)
    except OSError:
        mt = 0
    return (MODE["cur"], len(items), round(mt, 2))


def update_count(items):
    if MODE["cur"] == "phone":
        total = len(items)
        count_lbl.configure(text=("%d 条便签 · 只读" % total) if total
                            else "手机便签还没同步过来")
        return
    # 顶部显示 jobs 里的真实条数，不是列表最多画出来的那 200 条
    total = vk_data.total()
    count_lbl.configure(text="%d 条" % total if total else "暂无记录")


def refresh(force=False):
    items = load_items()
    update_count(items)
    # 数据没变就不重建：重建 108 行要 ~200ms，这期间主循环是卡住的，
    # 会把用户刚点下去的那一下吃掉（表现为「点了没反应」）。
    sig = _data_sig(items)
    if force or sig != _sig[0]:
        _sig[0] = sig
        build_rows(items)
    return items


_last_mt = [0.0]


def warm():
    """面板没开的时候预热：数据变了就先把列表重建好，
    这样打开面板时不用当场卡 200ms（那 200ms 会把点击吃掉）。"""
    src = INK_FILE if MODE["cur"] == "phone" else vk_data.JOBS
    try:
        mt = os.path.getmtime(src)
    except OSError:
        mt = 0.0
    if mt != _last_mt[0]:
        if st["down"] or st["grab"]:
            return                # 正在点/拖，别打断
        if time.time() - st["last_input"] < 1.5:
            return                # 鼠标刚动过，等它静下来再说
        _last_mt[0] = mt
        try:
            refresh(force=True)
        except Exception:
            pass


def set_status(text, color=SUB):
    st["status"] = text
    maxw = IW - px(34)
    if text_w(text, 11) > maxw:
        cut = text
        while cut and text_w(cut + "…", 11) > maxw:
            cut = cut[:-1]
        text = cut + "…"
    status_lbl.configure(text=text, fg=color)


# ────────────────────────── 球（分层窗口，抗锯齿） ──────────────────────────
SS = 6                    # 超采样倍数：画 6 倍大再缩回来，弧线才圆滑


def _pil_font(size_px):
    from PIL import ImageFont
    for fp in ("C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyh.ttc",
               "C:/Windows/Fonts/arialbd.ttf"):
        try:
            return ImageFont.truetype(fp, int(size_px))
        except Exception:
            continue
    return ImageFont.load_default()


# ── 球的外观：优先用 icons\ball.png（SD 出的圆形图标），没有才回退到画出来的黑球
# 图标存 232×232，运行时按球的真实物理尺寸缩（S=2 时球是 116px，等于 2 倍图下采样）。
BALL_ICON = os.path.join(BASE, "icons", "ball.png")
_icon_cache = {}


def _ball_icon(w, h):
    key = (w, h)
    if key in _icon_cache:
        return _icon_cache[key]
    img = None
    try:
        img = Image.open(BALL_ICON).convert("RGBA").resize((w, h), Image.LANCZOS)
    except Exception as e:
        if _LOG:
            _LOG.write("球图标加载失败(用回画的黑球): %r\n" % (e,))
        img = None
    _icon_cache[key] = img
    return img


def paint_ball(w, h, state):
    ic = _ball_icon(w, h)
    if ic is not None:
        return ic
    S = SS
    img = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    m = px(2) * S
    d.ellipse([m, m, w * S - m, h * S - m], fill=PANEL, outline=EDGE,
              width=max(2, int(1.2 * S)))
    for i, bh in enumerate((px(7), px(13), px(9))):
        cx = w // 2 - px(7) + i * px(7)
        bw = max(2, px(1.6))
        d.rounded_rectangle([(cx - bw / 2) * S, (h / 2 - bh / 2) * S,
                             (cx + bw / 2) * S, (h / 2 + bh / 2) * S],
                            radius=bw * S / 2, fill=WAVE_C)
    return img.resize((w, h), Image.BOX)


ball = vk_layer.LayerWin(BALL, BALL, paint_ball)


def badge_refresh():
    """球上不再有角标（那个 1 是「没粘上的条数」，改成复制到剪贴板后没意义了）。"""
    return


def paint_bar(w, h, state):
    """贴边条：抄 Edge-Drop 的 blade 参数（Apache-2.0，只借设计不借代码）。

    它的设计 token 里写得很清楚 —— 这条东西要像「从屏幕边缘伸出来的一块玻璃」：
      · body 近纯黑            --bg-1: #000000
      · 1px 内侧亮边            --edge-light: rgba(255,255,255,.06)
                               --edge-strong: rgba(255,255,255,.12)
      · 贴屏幕那侧是直角，朝屏幕内那侧才圆角   --radius-blade: 24px
      · 外面一层柔和 accent 光   --accent-glow
    之前我自己画「整圈白线 + 渐变」，所以像滚动条 / 像线框。
    """
    S = SS
    W, H = w * S, h * S
    thick = min(BAR_THICK_MAX, max(2, int(_bar_dyn["cur"])))
    edge = st.get("bar_edge", "right")
    vert = h > w
    pad = BAR_PAD * S

    # 贴屏幕那一侧必须顶到窗口边界，否则屏幕边缘会留出一条缝（露背景）
    if vert:
        if edge == "right":
            x1 = W
            x0 = x1 - thick * S
        else:
            x0 = 0
            x1 = x0 + thick * S
        y0, y1 = pad, H - pad
    else:
        if edge == "bottom":
            y1 = H
            y0 = y1 - thick * S
        else:
            y0 = 0
            y1 = y0 + thick * S
        x0, x1 = pad, W - pad
    box = [x0, y0, x1, y1]

    # ── 形状：贴屏幕那侧直角、朝内那侧圆角（玻璃片从边缘长出来）
    r = int(min(11 * S, (x1 - x0) // 2, (y1 - y0) // 2))

    def shape_mask(grow):
        b = [box[0] - grow, box[1] - grow, box[2] + grow, box[3] + grow]
        # 贴屏幕那一侧绝不外扩 —— 那边是屏幕边缘，长出一圈光是没道理的
        if vert:
            if edge == "right":
                b[2] = box[2]
            else:
                b[0] = box[0]
        else:
            if edge == "bottom":
                b[3] = box[3]
            else:
                b[1] = box[1]
        rr = r + grow if r else 0
        mm = Image.new("L", (W, H), 0)
        d2 = ImageDraw.Draw(mm)
        d2.rounded_rectangle(b, radius=max(0, rr), fill=255)
        if rr > 0:
            if vert:
                sx = b[2] - rr if edge == "right" else b[0]
                d2.rectangle([sx, b[1], sx + rr, b[3]], fill=255)
            else:
                sy = b[3] - rr if edge == "bottom" else b[1]
                d2.rectangle([b[0], sy, b[2], sy + rr], fill=255)
        return mm

    m = shape_mask(0)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    # ── 外光：一层层往外扩，形状跟着上面走，取最大值
    halo = Image.new("L", (W, H), 0)
    steps = 8
    for i in range(steps + 1):
        grow = int(round(pad * (1 - i / float(steps))))
        a = int(120 * (i / float(steps)) ** 1.6)
        lay = shape_mask(grow).point(lambda v, aa=a: int(v * aa / 255))
        halo = ImageChops.lighter(halo, lay)
    halo_layer = Image.new("RGBA", (W, H), "#B8B8B8")
    halo_layer.putalpha(halo)
    img.alpha_composite(halo_layer)

    # ── 玻璃体：近纯黑
    body = Image.new("RGBA", (W, H), "#050505")
    body.putalpha(m)
    img.alpha_composite(body)

    # ── 1px 内侧亮边（rgba(255,255,255,.12) → alpha 34）
    #    只画朝屏幕内的那三边；贴屏幕那侧不画，否则那一头会亮得莫名其妙
    edge_l = Image.new("L", (W, H), 0)
    ed = ImageDraw.Draw(edge_l)
    w1 = max(1, int(1.0 * S))
    o = max(1, int(0.6 * S))
    if vert:
        ed.line([box[0] + o, box[1] + o, box[2] - o, box[1] + o], fill=34, width=w1)
        ed.line([box[0] + o, box[3] - o, box[2] - o, box[3] - o], fill=34, width=w1)
        ix = box[0] + o if edge == "right" else box[2] - o
        ed.line([ix, box[1] + o, ix, box[3] - o], fill=34, width=w1)
    else:
        ed.line([box[0] + o, box[1] + o, box[0] + o, box[3] - o], fill=34, width=w1)
        ed.line([box[2] - o, box[1] + o, box[2] - o, box[3] - o], fill=34, width=w1)
        iy = box[1] + o if edge == "bottom" else box[3] - o
        ed.line([box[0] + o, iy, box[2] - o, iy], fill=34, width=w1)
    el = Image.new("RGBA", (W, H), "#FFFFFF")
    el.putalpha(edge_l)
    img.alpha_composite(el)

    # ── 握把：中间一小段更亮的线，提示「能点」
    if thick >= 10:
        grip = Image.new("L", (W, H), 0)
        gd = ImageDraw.Draw(grip)
        gcx, gcy = (x0 + x1) // 2, (y0 + y1) // 2
        gw = max(1, int(1.2 * S))
        if vert:
            ghalf = int((y1 - y0) * 0.18)
            gd.line([gcx, gcy - ghalf, gcx, gcy + ghalf], fill=255, width=gw)
        else:
            ghalf = int((x1 - x0) * 0.18)
            gd.line([gcx - ghalf, gcy, gcx + ghalf, gcy], fill=255, width=gw)
        grip = grip.filter(ImageFilter.GaussianBlur(0.3 * S))
        gi = Image.new("RGBA", (W, H), "#FFFFFF")
        gi.putalpha(grip.point(lambda v: int(v * 0.42)))
        img.alpha_composite(gi)

    return img.resize((w, h), Image.LANCZOS)


bar = vk_layer.LayerWin(BAR_W, BAR_H, paint_bar)


# ────────────────────────── 三态切换 ──────────────────────────
def bar_size():
    """贴上边是横条，贴左右边是竖条。"""
    return (BAR_H, BAR_W) if st["bar_edge"] == "top" else (BAR_W, BAR_H)


def bar_rect():
    bw, bh = bar_size()
    if st["bar_edge"] == "left":
        return 0, st["by_bar"], bw, bh
    if st["bar_edge"] == "top":
        return st["by_bar"], 0, bw, bh
    return SW - bw, st["by_bar"], bw, bh


def bar_limit():
    """条沿边能移动的方向有多长（用来 clamp）。"""
    return (SW - BAR_H) if st["bar_edge"] == "top" else (WORKH - BAR_H)


def current_rect():
    if st["mode"] == "ball":
        return ball.winfo_x(), ball.winfo_y(), BALL, BALL
    if st["mode"] == "bar":
        return bar_rect()
    if st["mode"] == "panel":
        return panel.winfo_x(), panel.winfo_y(), W, H
    return 0, 0, 0, 0


def to_ball(x=None, y=None):
    bx = st["bx"] if x is None else x
    by = st["by"] if y is None else y
    st["bx"], st["by"] = clamp(bx, 0, SW - BALL), clamp(by, 0, WORKH - BALL)
    st["mode"] = "ball"
    st["anchor"] = st["by"] + BALL // 2
    panel.withdraw()
    bar.withdraw()
    ball.geometry("+%d+%d" % (st["bx"], st["by"]))
    ball.deiconify()
    ball.lift()
    ball.attributes("-topmost", True)
    no_activate(ball)
    raise_top(ball)
    save_ui()


def to_bar(y=None, edge=None):
    st["mode"] = "bar"
    _bar_dyn["cur"] = BAR_W_IDLE
    if edge in ("left", "right", "top"):
        st["bar_edge"] = edge
    if y is not None:
        st["by_bar"] = clamp(y, MARGIN, bar_limit() - MARGIN)
    else:
        st["by_bar"] = clamp(st["by_bar"], MARGIN, bar_limit() - MARGIN)
    bw, bh = bar_size()
    st["anchor"] = (bh // 2 if st["bar_edge"] == "top"
                    else st["by_bar"] + BAR_H // 2)
    st["suppress"] = True      # 刚变条时鼠标就在旁边，别立刻弹开
    st["hover"] = 0
    panel.withdraw()
    ball.withdraw()
    bar.resize(bw, bh)
    bx, by, _bw, _bh = bar_rect()
    bar.geometry("%dx%d+%d+%d" % (bw, bh, bx, by))
    bar.deiconify()
    bar.lift()
    bar.attributes("-topmost", True)
    no_activate(bar)
    raise_top(bar)
    save_ui()


def to_panel():
    # 记住是从哪儿打开的，收起时要回原处：球回球位，条回条位
    st["from"] = "bar" if st["mode"] == "bar" else "ball"
    st["mode"] = "panel"
    # 在哪儿点就在哪儿展开：球 → 以球心为中心；条 → 贴着那条边、对齐条的中间
    if st["from"] == "ball":
        x = clamp(st["bx"] + BALL // 2 - W // 2, 0, SW - W)
        y = clamp(st["by"] + BALL // 2 - H // 2, 0, WORKH - H)
    else:
        x = 0 if st["bar_edge"] == "left" else SW - W
        y = clamp(st["anchor"] - H // 2, MARGIN, WORKH - H - MARGIN)
    ball.withdraw()
    bar.withdraw()
    set_status("点一条 → 复制到剪贴板")
    panel.geometry("%dx%d+%d+%d" % (W, H, x + px(40), y))
    panel.deiconify()
    panel.lift()
    panel.attributes("-topmost", True)
    no_activate(panel)
    raise_top(panel)
    slide(x)
    st["leave"] = 0
    st["armed"] = False       # 鼠标进过面板之后才开始算「离开」
    st["idle"] = 0
    st["arm"] = 10            # 前 160ms 不接受点击
    # 先让窗口出来，再读 108 个 json 填内容：不然建列表的 200ms 会让人等
    panel.after(1, _fill_panel)


def _fill_panel():
    """填内容。放在窗口显示之后的下一帧，保证「点一下就出来」。"""
    if st["mode"] != "panel":
        return
    try:
        items = load_items()
        update_count(items)
        if not ROWS:              # 从没建过（极端情况）才当场建
            build_rows(items)
        badge_refresh()
        dump_debug(panel=[panel.winfo_x(), panel.winfo_y(), W, H],
                   rows=[[r[0], r[1]] for r in ROWS],
                   body_top=body.winfo_rooty())
    except Exception:
        if _LOG:
            _LOG.write("_fill_panel 异常:\n" + traceback.format_exc())


def collapse():
    """面板收起。回打开它的那个形态，不是一律缩成条。"""
    if st["mode"] != "panel":
        return
    if st["from"] == "bar":
        to_bar()
        st["suppress"] = True     # 鼠标还在条上，别立刻又弹开
        st["hover"] = 0
    else:
        to_ball()
    st["leave"] = 0


def slide(tx):
    st["sliding"] = True
    sy = panel.winfo_y()
    sx = panel.winfo_x()

    def frame(i=0, total=6):
        k = float(i) / total
        e = 1 - (1 - k) ** 3
        x = int(round(sx + (tx - sx) * e))
        panel.geometry("%dx%d+%d+%d" % (W, H, x, sy))
        if i < total:
            panel.after(8, lambda: frame(i + 1, total))
        else:
            st["sliding"] = False
            dump_debug(panel=[panel.winfo_x(), panel.winfo_y(), W, H],
                       rows=[[r[0], r[1]] for r in ROWS],
                       body_top=body.winfo_rooty())

    frame()


# ────────────────────────── 点击 / 拖动 ──────────────────────────
def on_close_btn(x, y):
    """面板右上角的 × 的点击区域（比字形稍微放大一点，好点）。"""
    try:
        bx = close_btn.winfo_rootx()
        by = close_btn.winfo_rooty()
        bw = close_btn.winfo_width()
        bh = close_btn.winfo_height()
        pad = px(6)
        return (bx - pad <= x <= bx + bw + pad and
                by - pad <= y <= by + bh + pad)
    except Exception:
        return False


def press(x, y):
    st["hover"] = 0            # 一按下就不算「悬停」，免得拖条时先弹面板
    st["sx"], st["sy"] = x, y
    st["moved"] = False
    st["grab"] = None
    if st["mode"] == "ball":
        if (ball.winfo_x() <= x <= ball.winfo_x() + BALL and
                ball.winfo_y() <= y <= ball.winfo_y() + BALL):
            st["grab"] = "ball"
            st["bdx"] = x - ball.winfo_x()
            st["bdy"] = y - ball.winfo_y()
            st["anchor"] = y
    elif st["mode"] == "bar":
        bx, by, bw, bh = bar_rect()
        if bx <= x <= bx + bw and by <= y <= by + bh:
            st["grab"] = "bar"
            st["anchor"] = y
    elif st["mode"] == "panel":
        if st["sliding"]:          # 还在滑入/滑出，这一下不算（否则会被当成点外面）
            return
        if (panel.winfo_x() <= x <= panel.winfo_x() + W and
                panel.winfo_y() <= y <= panel.winfo_y() + H):
            if st["arm"] > 0:   # 只有「面板内部」的前 160ms 不算点击
                return
            if on_close_btn(x, y):
                collapse()          # × 只是收起，不退出程序
                return
            st["grab"] = "panel"
            cy = body_local_y(y)
            st["row"] = -1
            for i, (y0, y1, _t) in enumerate(ROWS):
                if y0 <= cy < y1:
                    st["row"] = i
                    break
            if st["row"] < 0:
                # 没点在条目上（标题栏 / 底部 / 行间空隙）= 拖面板
                st["grab"] = "panel-move"
                st["pdx"] = x - panel.winfo_x()
                st["pdy"] = y - panel.winfo_y()
        else:
            # 点面板外面 = 收起（从球打开的，就回到球）
            collapse()
            return


def drag(x, y):
    if abs(x - st["sx"]) + abs(y - st["sy"]) > px(4):
        st["moved"] = True
    if not st["moved"]:
        return
    if st["grab"] == "ball":
        st["bx"] = clamp(x - st["bdx"], 0, SW - BALL)
        st["by"] = clamp(y - st["bdy"], 0, WORKH - BALL)
        ball.geometry("+%d+%d" % (st["bx"], st["by"]))
    elif st["grab"] == "bar":
        bw, bh = bar_size()
        e = st["bar_edge"]
        # 往屏幕里拖出 36px 就变回球（三条边方向不同）
        pulled = ((e == "right" and x < SW - bw - px(36)) or
                  (e == "left" and x > bw + px(36)) or
                  (e == "top" and y > bh + px(36)))
        if pulled:
            st["grab"] = "ball-pull"
            bar.withdraw()
            st["bx"] = clamp(x - BALL // 2, 0, SW - BALL)
            st["by"] = clamp(y - BALL // 2, 0, WORKH - BALL)
            ball.geometry("+%d+%d" % (st["bx"], st["by"]))
            ball.deiconify()
            ball.lift()
            no_activate(ball)
            st["mode"] = "ball"
            st["anchor"] = y
            return
        if e == "top":
            st["by_bar"] = clamp(st["by_bar"] + (x - st["sx"]),
                                 MARGIN, SW - BAR_H - MARGIN)
            st["sx"] = x
        else:
            st["by_bar"] = clamp(st["by_bar"] + (y - st["sy"]),
                                 MARGIN, WORKH - BAR_H - MARGIN)
            st["sy"] = y
        st["anchor"] = (bh // 2 if e == "top" else st["by_bar"] + BAR_H // 2)
        bx, by, _bw, _bh = bar_rect()
        bar.geometry("+%d+%d" % (bx, by))
    elif st["grab"] in ("ball-pull",):
        st["bx"] = clamp(x - BALL // 2, 0, SW - BALL)
        st["by"] = clamp(y - BALL // 2, 0, WORKH - BALL)
        ball.geometry("+%d+%d" % (st["bx"], st["by"]))
    elif st["grab"] == "panel-move":
        # 拖面板：横竖都能动（原来只允许竖直，而且只有 368px 的行程，
        # 球在下面时面板一开始就顶在下限，看着就像「拖不动」）
        nx = clamp(x - st["pdx"], 0, SW - W)
        ny = clamp(y - st["pdy"], 0, WORKH - H)
        panel.geometry("%dx%d+%d+%d" % (W, H, nx, ny))
        st["panel_pos"] = (nx, ny)
        st["anchor"] = ny + H // 2
        # 球落到面板中心、条对齐面板竖向中心。
        # 这样「在球那儿展开」算出来的位置正好是刚才拖到的地方，不会每次偏一截。
        st["bx"] = clamp(nx + W // 2 - BALL // 2, 0, SW - BALL)
        st["by"] = clamp(ny + H // 2 - BALL // 2, 0, WORKH - BALL)
        st["by_bar"] = clamp(ny + H // 2 - BAR_H // 2,
                             MARGIN, WORKH - BAR_H - MARGIN)


def release(x, y):
    g = st["grab"]
    st["grab"] = None
    if g == "ball":
        if not st["moved"]:
            to_panel()
        else:
            cx = ball.winfo_x() + BALL // 2
            cy = ball.winfo_y() + BALL // 2
            dists = [("left", cx), ("right", SW - cx), ("top", cy)]
            near = [(d, e) for e, d in dists if d <= SNAP]
            if near:
                _d, e = min(near)
                if e == "top":
                    to_bar(clamp(cx - BAR_H // 2, MARGIN, SW - BAR_H - MARGIN), "top")
                else:
                    to_bar(clamp(cy - BAR_H // 2, MARGIN, WORKH - BAR_H - MARGIN), e)
            else:
                save_ui()
    elif g == "ball-pull":
        # 用户主动把条拉出来了，就别再自动吸回去，不然拉了也白拉
        save_ui()
    elif g == "bar":
        if not st["moved"]:
            to_panel()
        else:
            st["suppress"] = True     # 刚拖完，鼠标还在条上，别弹面板
            st["hover"] = 0
            save_ui()
    elif g == "panel":
        if not st["moved"]:
            i = st.get("row", -1)
            if 0 <= i < len(ROWS):
                do_paste(i)
    elif g == "panel-move":
        st["leave"] = 0
        st["armed"] = True        # 拖完别立刻被当成「鼠标离开」收回去
        save_ui()


def do_paste(i):
    """点一条 = 复制到剪贴板，用户自己去输入框右键粘贴。

    不再自动往前台窗口打字（那样会打错地方，用户也管不住落点）。
    想直接输入的话，vk_paste.attempt() 还在，改成调它就行。
    """
    text = ROWS[i][2]
    ok, err = vk_clip.set_text(text)
    dump_state("paste", idx=i, clipped=ok, cperr=err, n=len(text))
    if ok:
        n = len(text)
        set_status("已复制 %d 字 · 去输入框右键粘贴" % n, OK_C)
        refresh()
        badge_refresh()
        panel.after(450, collapse)     # 复制完把面板收回去，别挡着粘贴
        return
    set_status("复制失败：%s" % err, DENY_C)
    ctypes.windll.user32.MessageBeep(0x30)
    refresh()
    badge_refresh()


def toggle_panel():
    if st["mode"] == "panel":
        collapse()
    elif st["mode"] == "hidden":
        pass                       # 全屏程序在跑，别插进去
    else:
        to_panel()


def is_fullscreen():
    """有没有全屏程序（游戏/放映）。先问系统，再拿前台矩形兜底。"""
    try:
        v = ctypes.c_int()
        hr = ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(v))
        # 只看「独占 D3D 全屏」和「演示模式」。QUNS_BUSY(2) 不可靠：
        # 输入法、通知中心之类也会让它变 2，结果球被永久藏起来。
        if hr == 0 and v.value in (3, 4):
            return True
    except Exception:
        pass
    h = u32.GetForegroundWindow()
    if not h or vk_paste.pid_of(h) == vk_paste.own_pid():
        return False
    if u32.IsZoomed(h):            # 最大化窗口的矩形也会盖满屏幕，别误判成全屏
        return False
    # 工具窗 / 分层窗 / 已知的系统壳窗口都不算全屏程序
    ex = u32.GetWindowLongW(h, -20)
    if ex & 0x00000080 or ex & 0x00080000:      # TOOLWINDOW / LAYERED
        return False
    r = wintypes.RECT()
    u32.GetWindowRect(h, ctypes.byref(r))
    if r.left <= 0 and r.top <= 0 and r.right >= SW and r.bottom >= SH:
        c = ctypes.create_unicode_buffer(128)
        u32.GetClassNameW(h, c, 128)
        # 踩过：系统「Windows 输入体验」(Windows.UI.Core.CoreWindow)、
        # NVIDIA 覆盖层(CEF-OSC-WIDGET) 盖满屏幕，被当成游戏，球从此不出现
        if c.value not in ("Progman", "WorkerW", "Shell_TrayWnd",
                           "Windows.UI.Core.CoreWindow", "ApplicationFrameWindow",
                           "CEF-OSC-WIDGET", "TrayNotifyWnd", "MultitaskingViewFrame"):
            return True
    return False


# ────────────────────────── 主循环 ──────────────────────────
def tick():
    """外层兜住异常：出错写日志，别让 16ms 链断掉变成「假死」。"""
    try:
        _tick()
    except Exception:
        if _LOG:
            _LOG.write("tick 异常:\n" + traceback.format_exc())
    finally:
        # 保持 16ms：降频会漏掉很快的一下点击（实测 30ms 的点击会丢）
        try:
            root.after(16, tick)
        except Exception:
            pass


def _tick():
    if st["quit"]:
        return
    if st["arm"] > 0:
        st["arm"] -= 1
    x, y = cursor()
    if x != st["lx"] or y != st["ly"]:
        st["lx"], st["ly"] = x, y
        st["last_input"] = time.time()
    down = down_key(VK_LBUTTON)
    if not down and vk_layer.CLICK["down"]:
        # GetAsyncKeyState 在这个进程里失效（恒 0），改用窗口消息报的按下；
        # 2 秒没有新消息就当松开，防止漏掉 UP 把状态卡死。
        if time.time() - vk_layer.CLICK["ts"] < 2.0:
            down = True

    # 记录「别人的前台窗口」，前台变成自己时兜底用（不用每帧都查）
    if st["t"] % 3 == 0:
        fg = u32.GetForegroundWindow()
        if fg and vk_paste.pid_of(fg) != vk_paste.own_pid():
            st["last_foreign"] = fg

    if down and not st["down"]:
        st["down"] = True
        press(x, y)
        dump_state("press")
    elif down and st["down"]:
        drag(x, y)
    elif not down and st["down"]:
        st["down"] = False
        release(x, y)
        dump_state("release")

    # 右键球/条 = 退出
    if down_key(VK_RBUTTON) and st["mode"] in ("ball", "bar"):
        bx, by, bw, bh = current_rect()
        if bx <= x <= bx + bw and by <= y <= by + bh:
            st["quit"] = True
            quit_all()
            return

    if st["mode"] == "panel" and not down:
        inside = (panel.winfo_x() - px(8) <= x <= panel.winfo_x() + W + px(8)
                  and panel.winfo_y() - px(8) <= y <=
                  panel.winfo_y() + H + px(8))
        if inside:
            st["armed"] = True
            st["leave"] = 0
            st["idle"] = 0
            cy = body_local_y(y)
            if 0 <= cy <= IH:
                hover_row(cy)
        elif not st["armed"]:
            # 面板没开在鼠标底下（贴左边的条、贴上边的条都会这样）：
            # 先给 6 秒，别 256ms 就收走
            st["idle"] += 1
            if st["idle"] > 375:
                collapse()
        elif st["from"] == "ball":
            # 原来这里恒为 0（设计是「点别处才收」）。但点击检测改成窗口消息后，
            # 点在面板外面根本到不了本进程，那个条件永远等不到 —— 表现就是面板
            # 打开后点哪儿都不收。改成：鼠标离开面板 1.6 秒（100 帧）就收。
            st["leave"] += 1
            if st["leave"] >= 100:
                collapse()
        else:
            st["leave"] += 1
            if st["leave"] >= 16:
                collapse()

    # 条：悬停自动展开（HOVER_EXPAND）。默认关掉——开着的话鼠标一停上去
    # 面板就弹出来了，根本没机会按住条挪位置。
    elif HOVER_EXPAND and st["mode"] == "bar" and not down and not st["fs"]:
        near = (SW - BAR_W - px(12) <= x <= SW and
                st["by_bar"] - px(12) <= y <= st["by_bar"] + BAR_H + px(12))
        if not near:
            st["suppress"] = False     # 鼠标离开了，下次靠近可以再展开
            st["hover"] = 0
        elif not st["suppress"]:
            st["hover"] += 1
            if st["hover"] >= 16:      # ≈256ms；一按下就清零，不会抢拖拽
                st["hover"] = 0
                st["anchor"] = y
                to_panel()

    # 贴边条：鼠标不来就收成细线，靠近再展开（Edge-Drop 的 blade 手法）
    if st["mode"] == "bar":
        bx, by, bw, bh = bar_rect()
        near = (bx - px(18) <= x <= bx + bw + px(18)
                and by - px(18) <= y <= by + bh + px(18))
        want = BAR_THICK_MAX if near else BAR_W_IDLE
        cur = _bar_dyn["cur"]
        if cur != want:
            cur += 9 if want > cur else -9
            cur = min(max(cur, BAR_W_IDLE), BAR_THICK_MAX)
            _bar_dyn["cur"] = cur
            try:
                bar.paint()
            except Exception:
                if _LOG:
                    _LOG.write("bar.paint 失败:\n" + traceback.format_exc())

    # 面板没开时把列表预热好，别等打开那一刻才建
    if st["t"] % 120 == 0 and st["mode"] != "panel":
        warm()

    # 全屏程序（游戏/放映）→ 全躲起来，退出后再回来
    st["t"] += 1
    if st["t"] % 30 == 0 and not st["quit"]:
        fs = is_fullscreen()
        if fs != st["fs"]:
            try:
                fh = u32.GetForegroundWindow()
                fc = ctypes.create_unicode_buffer(128)
                u32.GetClassNameW(fh, fc, 128)
                fn = u32.GetWindowTextLengthW(fh)
                fb = ctypes.create_unicode_buffer(fn + 1)
                u32.GetWindowTextW(fh, fb, fn + 1)
                if _LOG:
                    _LOG.write("全屏判定 %s → %s；前台=%s [%s]\n"
                               % (st["fs"], fs, fb.value[:24], fc.value))
            except Exception:
                pass
        if fs and not st["fs"]:
            st["fs"] = True
            st["fs_mode"] = st["mode"]
            ball.withdraw()
            bar.withdraw()
            panel.withdraw()
            st["mode"] = "hidden"
        elif not fs and st["fs"]:
            st["fs"] = False
            m = st["fs_mode"]
            if m == "panel":
                to_panel()
            elif m == "bar":
                to_bar()
            else:
                to_ball()

    if st["hot"].is_set():
        st["hot"].clear()
        toggle_panel()


def quit_all():
    save_ui()
    try:
        with open(os.path.join(BASE, "notes_quit.flag"), "w",
                  encoding="utf-8") as f:
            f.write("quit %s\n" % __import__("time").strftime("%Y-%m-%d %H:%M:%S"))
    except OSError:
        pass
    try:
        root.destroy()
    except Exception:
        pass
    os._exit(0)


def _hotkey_thread():
    try:
        import hotkey
        hotkey.run("ctrl+alt+space", lambda: st["hot"].set())
    except Exception:
        pass


threading.Thread(target=_hotkey_thread, daemon=True).start()

no_activate(ball)
no_activate(bar)
no_activate(panel)
badge_refresh()
warm()
if st["mode"] == "bar":
    to_bar(st["by_bar"])
else:
    to_ball(UI["bx"], UI["by"])

# 面板是 tkinter 窗口，不走 vk_layer 的消息路径 —— 同样把按下/松开回报给 CLICK，
# 否则面板里的条目、滚动、× 全都点不动（根因同球：GetAsyncKeyState 在本进程恒 0）。
def _panel_down(e):
    vk_layer.CLICK["down"] = True
    vk_layer.CLICK["ts"] = time.time()
    vk_layer.CLICK["seq"] += 1


def _panel_up(e):
    vk_layer.CLICK["down"] = False
    vk_layer.CLICK["ts"] = time.time()
    vk_layer.CLICK["seq"] += 1


try:
    panel.bind("<ButtonPress-1>", _panel_down, add="+")
    panel.bind("<ButtonRelease-1>", _panel_up, add="+")
except Exception:
    pass

if _LOG:
    _LOG.write("启动状态: mode=%s edge=%s by_bar=%s\n"
               "  ball=(%d,%d,%dx%d) show=%s\n"
               "  bar =(%d,%d,%dx%d) show=%s\n"
               % (st["mode"], st["bar_edge"], st["by_bar"],
                  ball.x, ball.y, ball.w, ball.h, ball._visible,
                  bar.x, bar.y, bar.w, bar.h, bar._visible))

root.after(16, tick)
try:
    root.mainloop()
except BaseException:
    if _LOG:
        _LOG.write("mainloop 退出:\n" + traceback.format_exc())
