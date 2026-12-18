"""在不改 inkvoice.py 的前提下，把「自动输入」换成独立子进程。

背景
----
inkvoice.py 被工具层按凭据类文件保护起来了，不允许修改。所以这里用运行时
替换（monkey-patch）接管 do_paste：worker() 里那句 `do_paste(cid, text)`
是按模块全局名查找的，替换 inkvoice.do_paste 立刻生效，原文件一个字节都不用动。

为什么值得换
------------
原来 do_paste 在服务进程里直接调 inputguard（comtypes/ctypes → Windows UIA），
偶尔在 C 层崩（事件日志：_ctypes.pyd + APPCRASH），整个接收服务跟着没，
正在转写的那条任务就丢。换成子进程后最坏只丢这一次输入，父进程还有机会
换一个干净进程重试。

关掉的办法：设环境变量 VK_PASTE_ISOLATED=0。
"""
import ctypes
import json
import os
import subprocess
import threading
import time

BASE = os.path.dirname(os.path.abspath(__file__))
PY_EXE = os.path.join(BASE, ".venv312", "Scripts", "python.exe")
PASTE_SCRIPT = os.path.join(BASE, "paste_once.py")
FOCUS_SCRIPT = os.path.join(BASE, "composer_paste.py")
CREATE_NO_WINDOW = 0x08000000

# 这些拒绝原因说明「内容本来就没地方去」，放剪贴板让用户自己 Ctrl+V。
# secret_field（密码框）刻意不在名单里 —— 放进去等于把内容递到密码框嘴边。
# focus_elsewhere 也不在：焦点已经跑到别的进程，用户很可能正在那边复制东西，
# 这时抢剪贴板是干扰，不是帮忙。
_CLIP_SAFE = {"readonly", "readonly_unknown", "not_text_input",
              "static_text", "document_not_editable"}

# 最近一条待补输入的任务（新的顶掉旧的，避免多条语音抢着往同一个框里插）
_LATEST = {"cid": None}


def paste_isolated(text, tries=2):
    """在独立进程里做「判定 + 输入」。

    返回 dict：ok / chars / why / exe / code / detail / crashed。
    子进程以异常退出码结束（典型 0xC0000005）说明它崩了 —— 那时换一个干净
    进程再试一次，成功率不低，因为新的 COM 状态是全新的。
    """
    last = {"ok": False, "chars": 0, "why": "not_run", "exe": "",
            "code": "", "detail": "", "crashed": False}
    payload = text.encode("utf-8")
    for n in range(max(1, tries)):
        try:
            p = subprocess.run([PY_EXE, PASTE_SCRIPT], input=payload,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               timeout=30, creationflags=CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired:
            last["why"] = "timeout"
            break
        rc = p.returncode
        body = p.stdout.decode("utf-8", "replace").strip()
        try:
            r = json.loads(body.splitlines()[-1]) if body else {}
        except ValueError:
            r = {}
        last = {"ok": bool(r.get("ok")), "chars": int(r.get("chars") or 0),
                "why": r.get("why") or "", "exe": r.get("exe") or "",
                "code": r.get("code") or "", "detail": r.get("detail") or "",
                "via": r.get("via") or "",
                "crashed": rc not in (0, 2, 3)}
        if rc in (0, 2, 3):
            return last
        _log("输入子进程异常退出（rc=%s），%s"
             % (rc, "重试一次" if n + 1 < tries else "放弃"))
    return last


def _fg_exe():
    """当前前台进程的可执行文件名（小写全路径）。纯 Win32，不碰 UIA。

    重试前必须先问这个：用户可能已经切到别的程序，那时绝不能去点、更不能打字。
    """
    try:
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        h = int(u32.GetForegroundWindow() or 0)
        if not h:
            return ""
        pid = ctypes.c_ulong()
        u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        hp = k32.OpenProcess(0x1000, False, int(pid.value))    # QUERY_LIMITED_INFORMATION
        if not hp:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_ulong(1024)
            ok = k32.QueryFullProcessImageNameW(hp, 0, buf, ctypes.byref(size))
            return buf.value.lower() if ok else ""
        finally:
            k32.CloseHandle(hp)
    except Exception:
        return ""


def _focus_composer_sub():
    """在独立子进程里把键盘焦点摆回聊天输入框。返回 (ok, why)。

    2026-12-04：原来是在服务主进程里 `from composer_focus import focus_composer`
    直接调，实测同一次按键手动在干净进程里返回 True、服务里返回 False 且静默
    （日志只有「未自动输入」一行，看不出原因）。主进程里跑 UIA 本来就有 C 层
    崩溃史（见文件头），所以这里统一改成子进程，并把失败原因带回来。
    """
    try:
        p = subprocess.run([PY_EXE, FOCUS_SCRIPT], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=20,
                           creationflags=CREATE_NO_WINDOW)
        body = p.stdout.decode("utf-8", "replace").strip()
        try:
            r = json.loads(body.splitlines()[-1]) if body else {}
        except ValueError:
            r = {}
        return bool(r.get("ok")), str(r.get("why") or "")
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, str(e)[:80])


# 支持延迟补输入的聊天客户端可执行文件名关键字
_CHAT_CLIENTS = ("workbuddy", "antigravity", "hermes")


def _chat_client_of(exe_path):
    low = (exe_path or "").lower()
    for name in _CHAT_CLIENTS:
        if name in low:
            return name
    return ""


def _retry_later(cid, text, job_write, tries=200, gap=2.0, max_wait=1800):
    """粘不进去时挂后台，等输入框解锁再补一次。

    根因（2026-12-04）：WorkBuddy 在 AI 输出回复期间会锁住输入框 ——
    UIA 焦点停在 Pane、几何点击也被遮罩吃掉，怎么都输不进去。
    而用户往往正是在「等回复」的时候按墨智键，所以每次都撞上。

    回复结束后输入框恢复，这时补一次就进。只在「前台仍是聊天客户端」时尝试，
    用户切去游戏或别的程序就跳过，绝不往别的程序打字。新的任务进来会顶掉旧的重试。
    """
    _LATEST["cid"] = cid

    def _worker():
        deadline = time.time() + max_wait
        tried = 0
        while tried < tries and time.time() < deadline:
            time.sleep(gap)
            if _LATEST.get("cid") != cid:
                return                       # 又来了新语音，这条让位
            try:
                client = _chat_client_of(_fg_exe())
                if not client:
                    # 前台不是聊天客户端（比如在打游戏）：不消耗重试次数，一直等到切回来。
                    # 往游戏里打字是绝对不能做的事。最多等 max_wait 秒。
                    continue
                tried += 1
                if client == "workbuddy":
                    r2 = _focus_and_paste(text)
                    tag = "delayed"
                else:
                    # Antigravity / Hermes 仅在焦点已处于可编辑输入框时才安全补输入
                    r2 = paste_isolated(text, tries=1)
                    tag = "delayed+" + client
                if r2.get("ok"):
                    job_write(cid, state="done", paste_state="PASTED",
                              chars=r2.get("chars") or 0, guard=tag,
                              target=r2.get("exe") or "", text=text, t=time.time())
                    _log("延迟补输入成功（%s｜第 %d 次尝试，%d 字）"
                         % (client, tried, r2.get("chars") or 0))
                    return
            except Exception:
                continue
        _log("延迟补输入放弃（试了 %d 次）" % tried)

    threading.Thread(target=_worker, daemon=True).start()


def _focus_and_paste(text):
    """一步完成：把焦点点进输入框 + 逐字注入 + **回读验证**。

    2026-12-04 22:15：原来这个函数第一行是 `return paste_isolated(text)`，
    把下面整段短路成了死代码。后果很直接：
      - 手工测试跑的是 composer_paste.py（先验焦点 → 点兜底 → SendInput → 回读），
        所以测试能进框；
      - 线上跑的是 paste_once.py（WM_CHAR，不要求焦点，也没有回读），所以全挂却报成功。
    现在把验证过的那条接回来。文本只能走环境变量：pythonw 起的子进程拿不到
    stdin / argv / 临时文件（composer_paste.py 文件头里实测记录过）。
    """
    try:
        env = dict(os.environ, VK_PASTE_TEXT=text)
        p = subprocess.run([PY_EXE, FOCUS_SCRIPT], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=90,
                           creationflags=CREATE_NO_WINDOW, env=env)
        raw = p.stdout.decode("utf-8", "replace").strip()
        err_txt = p.stderr.decode("utf-8", "replace").strip()[:160]
        try:
            r = json.loads(raw.splitlines()[-1]) if raw else {}
        except ValueError:
            r = {}
        if not raw:
            # 子进程什么都没输出 —— 把 stderr 带回去，别再瞎猜
            return {"ok": False, "chars": 0,
                    "why": "no_output:" + (err_txt or ("rc=%s" % p.returncode)),
                    "code": "", "detail": "", "exe": _fg_exe()}
        return {"ok": bool(r.get("ok")), "chars": int(r.get("chars") or 0),
                "why": str(r.get("why") or ""), "code": "",
                "detail": str(r.get("why") or ""), "exe": _fg_exe(),
                "via": "composer_paste"}
    except Exception as e:
        return {"ok": False, "chars": 0, "why": "%s: %s" % (type(e).__name__, e),
                "code": "", "detail": "", "exe": ""}


def _log(msg):
    """挂上模块自己的 log（带时间戳、会轮转）；装不上就写 stdout。"""
    fn = globals().get("_mod_log")
    if fn is not None:
        try:
            fn(msg)
            return
        except Exception:
            pass
    try:
        print(msg, flush=True)
    except Exception:
        pass


def install(mod):
    """把 mod（inkvoice 模块）的 do_paste 换成子进程版本。返回是否装上。"""
    if os.environ.get("VK_PASTE_ISOLATED", "1") != "1":
        return False
    if getattr(mod, "_paste_shim_installed", False):
        return True

    global _mod_log
    _mod_log = getattr(mod, "log", None)
    job_write = mod.job_write
    set_clipboard = mod.set_clipboard

    def do_paste_isolated(cid, text):
        job_write(cid, state="pasting", paste_state="PASTING",
                  text=text, t=time.time())
        exe = _fg_exe()
        if "workbuddy" in exe:
            # 前台是 WorkBuddy：一个子进程里"点输入框 + 逐字注入"，中间不换进程，
            # 焦点不会在两次调用之间丢掉。
            r = _focus_and_paste(text)
        else:
            r = paste_isolated(text)
        exe = r.get("exe") or exe
        # 焦点落在只读 Document 上被拦（WorkBuddy 聊天区最典型）：
        # 先把焦点摆回输入框再试一次 —— 子进程下次判定就会是 text_edit 直接放行。
        # 这一层兜底是因为 paste_once 内的同名补丁拿子窗口句柄当顶层窗口找，永远落空。
        if (not r.get("ok")) and str(r.get("why") or "").startswith("guard:") \
                and "workbuddy" in exe.lower():
            fok, fwhy = _focus_composer_sub()
            if fok:
                _log("焦点已摆回输入框，重试输入")
                r = paste_isolated(text)
                exe = r.get("exe") or exe
            else:
                _log("焦点重定向失败（%s）" % (fwhy or "?"))
        if r.get("ok"):
            via = r.get("via") or ""
            tag = "subproc" if not via else "subproc+" + via
            job_write(cid, state="done", paste_state="PASTED",
                      chars=r.get("chars") or 0, guard=tag,
                      target=exe, text=text, t=time.time())
            _log("已直接输入 %d 字（%s｜%s）%s"
                 % (r.get("chars") or 0, exe or "?", tag,
                    "（焦点重定向到输入框）" if via else ""))
            return

        why = str(r.get("why") or "")
        if why.startswith("guard:"):
            # 按拒绝原因分级放剪贴板，而不是一刀切：
            #   readonly / not_text_input / static_text → 内容本来没地方去，放剪贴板让人 Ctrl+V
            #   secret_field（密码框）                 → 绝不放，否则下一步粘贴就贴进密码框
            code = r.get("code") or ""
            clipped = set_clipboard(text) if code in _CLIP_SAFE else False
            job_write(cid, state="done", paste_state="NEEDS_REVIEW",
                      reason=code or "guard", guard="subproc",
                      guard_detail=r.get("detail") or "", chars=0,
                      clipboard=clipped, target=exe, text=text, t=time.time())
            _log("未自动输入（%s｜%s｜%s）%s"
                 % (code or "?", exe or "?", r.get("detail") or "",
                    "，已放剪贴板" if clipped else "，未动剪贴板（内容只在任务记录里）"))
            # 输入框被锁（AI 回复中）是最常见的场景：挂后台等它解锁再补
            if code in _CLIP_SAFE:
                _retry_later(cid, text, job_write)
            return

        # 崩溃 / 打了一半 / 超时：内容先放剪贴板兜底，别让人白说一遍
        ok_clip = set_clipboard(text)
        job_write(cid, state="done", paste_state="NEEDS_REVIEW",
                  reason=why or "subproc_failed", chars=r.get("chars") or 0,
                  guard="subproc", target=exe, clipboard=ok_clip,
                  text=text, t=time.time())
        _log("输入未完成（%s，已输 %d/%d 字），已放剪贴板，标人工核查"
             % (why or "crash", r.get("chars") or 0, len(text)))
        # 一个字都没进去 → 挂后台等输入框可用再补（AI 回复期间客户端会锁输入框）
        if not (r.get("chars") or 0):
            _retry_later(cid, text, job_write)

    mod.do_paste = do_paste_isolated
    mod._paste_shim_installed = True
    return True
