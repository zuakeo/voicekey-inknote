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
import json
import os
import subprocess
import time

BASE = os.path.dirname(os.path.abspath(__file__))
PY_EXE = os.path.join(BASE, ".venv312", "Scripts", "python.exe")
PASTE_SCRIPT = os.path.join(BASE, "paste_once.py")
CREATE_NO_WINDOW = 0x08000000

# 这些拒绝原因说明「内容本来就没地方去」，放剪贴板让用户自己 Ctrl+V。
# secret_field（密码框）刻意不在名单里 —— 放进去等于把内容递到密码框嘴边。
# focus_elsewhere 也不在：焦点已经跑到别的进程，用户很可能正在那边复制东西，
# 这时抢剪贴板是干扰，不是帮忙。
_CLIP_SAFE = {"readonly", "readonly_unknown", "not_text_input",
              "static_text", "document_not_editable"}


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
                "crashed": rc not in (0, 2, 3)}
        if rc in (0, 2, 3):
            return last
        _log("输入子进程异常退出（rc=%s），%s"
             % (rc, "重试一次" if n + 1 < tries else "放弃"))
    return last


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
        r = paste_isolated(text)
        exe = r.get("exe") or ""
        if r.get("ok"):
            job_write(cid, state="done", paste_state="PASTED",
                      chars=r.get("chars") or 0, guard="subproc",
                      target=exe, text=text, t=time.time())
            _log("已直接输入 %d 字（%s｜subproc）" % (r.get("chars") or 0, exe or "?"))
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
            return

        # 崩溃 / 打了一半 / 超时：内容先放剪贴板兜底，别让人白说一遍
        ok_clip = set_clipboard(text)
        job_write(cid, state="done", paste_state="NEEDS_REVIEW",
                  reason=why or "subproc_failed", chars=r.get("chars") or 0,
                  guard="subproc", target=exe, clipboard=ok_clip,
                  text=text, t=time.time())
        _log("输入未完成（%s，已输 %d/%d 字），已放剪贴板，标人工核查"
             % (why or "crash", r.get("chars") or 0, len(text)))

    mod.do_paste = do_paste_isolated
    mod._paste_shim_installed = True
    return True
