# -*- coding: utf-8 -*-
"""幂等·真实输入版：同一个 clip_id 用 mode=paste 连传两次，验证不会重复往窗口里打字。

与 selftest_idempotent.py 的区别：
  - 那个用 mode=text（只转写），只能证明「不重复转写」
  - 这个用 mode=paste（真转写 + 真输入），能证明「不重复输入」

判定方式：第一次输入后窗口里有一份文本；第二次若重复执行输入，内容会**翻倍**。
所以断言 `got2 == got1 == 任务记录文本` 且长度不变。

焦点处理沿用 B1 修好的逻辑：只在跑偏时纠正，避免 force_foreground 把焦点从
edit 抢回 form。
"""
import ctypes
import io
import json
import os
import sys
import threading
import time
import uuid

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import nethelp as NH           # noqa: E402
import selftest_guard as SG    # noqa: E402

u32 = SG.u32
k32 = SG.k32

LOG = os.path.join(BASE, "out", "receiver.log")
JOBS = os.path.join(BASE, "jobs")
AUDIO = os.path.join(BASE, "test_zh.m4a")


def log_lines():
    try:
        with io.open(LOG, encoding="utf-8", errors="replace") as f:
            return f.readlines()
    except OSError:
        return []


def upload(clip, timeout=90):
    data = io.open(AUDIO, "rb").read()
    return NH.req("/upload?mode=paste", "POST", data,
                  dict(NH.authed(), **{"Content-Type": "audio/mp4",
                                       "X-Clip-Id": clip}),
                  timeout=timeout)


def job(clip):
    code, body = NH.req("/jobs/" + clip, headers=NH.authed(), timeout=10)
    try:
        return json.loads(body or b"{}")
    except ValueError:
        return {}


def hold_focus(form, edit, seconds):
    t0 = time.time()
    while time.time() - t0 < seconds:
        SG.pump(0.05)
        if u32.GetForegroundWindow() != form:
            SG.force_foreground(form)
        if u32.GetFocus() != edit:
            u32.SetFocus(edit)


def main():
    inst = k32.GetModuleHandleW(None)
    cls = "VKIDEM"
    wc = SG.WNDCLASSW()
    wc.lpfnWndProc = SG.WNDPROC(SG.wndproc)
    wc.hInstance = inst
    wc.lpszClassName = cls
    u32.RegisterClassW(ctypes.byref(wc))

    W = 640
    form = u32.CreateWindowExW(0, cls, "voicekey idem target",
                               SG.WS_OVERLAPPEDWINDOW, 160, 160, W, 320,
                               None, None, inst, None)
    edit = u32.CreateWindowExW(0, "Edit", "",
                               SG.WS_CHILD | SG.WS_VISIBLE | SG.WS_BORDER | SG.ES_MULTILINE,
                               16, 16, W - 48, 220, form, None, inst, None)
    u32.ShowWindow(form, SG.SW_SHOW)
    if not SG.force_foreground(form):
        print("  [SKIP] 前台被别的程序占着，抢不到焦点")
        return 0
    u32.SetFocus(edit)
    SG.pump(0.3)

    g = SG.__dict__.get("verdict")  # 只做提示，不用它断言
    clip = str(uuid.uuid4())
    print("clip_id: %s" % clip)

    n_before = len(log_lines())
    mtime_before = None

    # ── 第一次：mode=paste ──
    res1 = {}

    def do_first():
        res1["code"], res1["body"] = upload(clip)

    th = threading.Thread(target=do_first, daemon=True)
    th.start()
    t0 = time.time()
    while th.is_alive() and time.time() - t0 < 60:
        hold_focus(form, edit, 0.1)

    st1 = {}
    t1 = time.time()
    while time.time() - t1 < 40:
        st1 = job(clip)
        if st1.get("paste_state") in ("PASTED", "NEEDS_REVIEW"):
            break
        hold_focus(form, edit, 0.1)

    got1 = SG.read_text(edit)
    want1 = (st1.get("text") or "").strip()
    try:
        mtime_before = os.path.getmtime(os.path.join(JOBS, clip + ".json"))
    except OSError:
        pass

    print("\n[第 1 次] 状态 %s｜任务 paste_state=%s chars=%s｜窗口 %d 字"
          % (res1.get("code"), st1.get("paste_state"), st1.get("chars"), len(got1)))
    if got1:
        print("  窗口内容：%s" % got1[:50])

    # ── 第二次：同 clip_id，mode=paste ──
    t_begin2 = time.time()
    res2 = {}
    res2["code"], res2["body"] = upload(clip)
    dur2 = time.time() - t_begin2
    hold_focus(form, edit, 3.0)      # 给「如果会重复输入」留足时间

    st2 = job(clip)
    got2 = SG.read_text(edit)
    want2 = (st2.get("text") or "").strip()
    try:
        mtime_after = os.path.getmtime(os.path.join(JOBS, clip + ".json"))
    except OSError:
        mtime_after = mtime_before

    new_lines = log_lines()[n_before:]
    recv = [l for l in new_lines if clip in l and "收到" in l]
    trans = [l for l in new_lines if clip in l and "转写完成" in l]
    pasted = [l for l in new_lines if "已直接输入" in l]
    rewritten = (mtime_before is not None and mtime_after is not None
                 and abs(mtime_after - mtime_before) > 0.001)

    print("\n[第 2 次] 状态 %s｜耗时 %.2fs｜任务 paste_state=%s｜窗口 %d 字"
          % (res2.get("code"), dur2, st2.get("paste_state"), len(got2)))
    print("  窗口内容（第二次之后）：%s" % (got2[:50] if got2 else "(空)"))

    print("\n──── 六项证据 ────")
    print("1. 请求次数          : 2（mode=paste）")
    print("2. clip_id           : %s" % clip)
    print("3. PC 端接收次数     : %d" % len(recv))
    print("4. 任务创建次数      : %d（记录存在=%s，第二次改写=%s）"
          % (1 if os.path.exists(os.path.join(JOBS, clip + ".json")) else 0,
             os.path.exists(os.path.join(JOBS, clip + ".json")), rewritten))
    print("5. 输入执行次数      : %d（日志“已直接输入”行）" % len(pasted))
    print("6. 最终任务状态      : state=%s paste_state=%s chars=%s"
          % (st2.get("state"), st2.get("paste_state"), st2.get("chars")))

    print("\n──── 断言 ────")
    checks = [
        ("第一次实际输入成功（paste_state=PASTED）", st1.get("paste_state") == "PASTED"),
        ("窗口内容 = 任务记录文本", got1.strip() == want1 and bool(want1)),
        ("第二次返回 200", res2.get("code") == 200),
        ("第二次命中缓存（耗时 < 1 秒）", dur2 < 1.0),
        ("窗口内容没有翻倍（只有一份）", got2 == got1),
        ("窗口字数 = 文本字数", len(got2) == len(want2)),
        ("PC 端只接收 1 次", len(recv) == 1),
        ("只产生 1 条转写记录", len(trans) <= 1),
        ("只执行 1 次输入", len(pasted) <= 1),
        ("任务记录未被二次改写", not rewritten),
        ("最终状态 PASTED", st2.get("paste_state") == "PASTED"),
    ]
    ok = True
    for title, good in checks:
        print(("  [OK]   " if good else "  [FAIL] ") + title)
        ok = ok and good

    if not ok:
        print("\n  诊断：窗口 %d 字 / 记录 %d 字（差 %d）｜前台 hwnd=%s(form=%s)｜焦点 hwnd=%s(edit=%s)"
              % (len(got2), len(want2), len(got2) - len(want2),
                 u32.GetForegroundWindow(), form, u32.GetFocus(), edit))

    print("\n结果：%s" % ("通过" if ok else "失败"))
    u32.DestroyWindow(form)
    sys.stdout.flush()
    os._exit(0 if ok else 1)


if __name__ == "__main__":
    main()
