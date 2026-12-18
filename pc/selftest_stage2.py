# -*- coding: utf-8 -*-
"""第二阶段自检：clip_id 校验、409 冲突、text2、崩溃对账、保留期清理。"""
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
import nethelp as NH
HOST = NH.base_url()
RES = []


def mark(ok, title, detail=""):
    RES.append(bool(ok))
    print(("  [OK]   " if ok else "  [FAIL] ") + title + (("  ← " + detail) if detail else ""))


def tok():
    p = os.path.join(BASE, "secret.txt")
    return io.open(p, encoding="utf-8").read().strip() if os.path.exists(p) else ""


def req(path, method="GET", data=None, headers=None, timeout=120):
    return NH.req(path, method, data, headers, timeout)


def H(**kw):
    h = {"Authorization": "Bearer " + tok()}
    h.update(kw)
    return h


def main():
    a = io.open(os.path.join(BASE, "test_zh.m4a"), "rb").read()
    b = a[:2000] + b"\x00" * 400 + a[2400:]      # 改坏一点内容，长度相同

    print("【clip_id 与内容一致性】")
    cid = time.strftime("c_%Y%m%d_%H%M%S_") + ("%06x" % (int(time.time() * 1000) % 0xFFFFFF))
    c1, _ = req("/upload?mode=text2", "POST", a,
                H(**{"Content-Type": "audio/mp4", "X-Clip-Id": cid}))
    mark(c1 == 200, "首次上传成功", str(c1))
    c2, _ = req("/upload?mode=text2", "POST", a,
                H(**{"Content-Type": "audio/mp4", "X-Clip-Id": cid}))
    mark(c2 == 200, "同内容重传被接受（回原结果）", str(c2))
    c3, _ = req("/upload?mode=text2", "POST", b,
                H(**{"Content-Type": "audio/mp4", "X-Clip-Id": cid}))
    mark(c3 == 409, "同 ID 不同内容 → 409", str(c3))

    print("\n【clip_id 严格校验】")
    bad = "../../etc/passwd"
    c4, _ = req("/upload?mode=text2", "POST", a,
                H(**{"Content-Type": "audio/mp4", "X-Clip-Id": bad}))
    st = json.loads(req("/jobs/../../etc/passwd", headers=H())[1] or b"{}")
    mark(c4 == 400, "非法 ID 被直接拒绝（不再静默替换）", str(c4))

    print("\n【text2 返回原文+润色】")
    c5, body = req("/upload?mode=text2", "POST", a,
                   H(**{"Content-Type": "audio/mp4", "X-Clip-Id": time.strftime("c_%Y%m%d_%H%M%S_") + "aaaaaa"}))
    ok = False
    try:
        d = json.loads(body.decode("utf-8"))
        ok = d.get("text") and isinstance(d.get("raw"), str)
    except Exception:
        pass
    mark(c5 == 200 and ok, "返回 {raw, text}", body[:40].decode("utf-8", "replace"))

    print("\n【崩溃对账】")
    import inkvoice as V
    ghost = "selftest_ghost_1"
    V.job_write(ghost, state="stored", file="不存在的文件.m4a", t=time.time())
    V.reconcile_jobs()
    g = V.job_read(ghost)
    mark(g.get("state") == "needs_review", "缺音频的任务被标 needs_review", str(g.get("state")))

    paste_ghost = "selftest_ghost_2"
    V.job_write(paste_ghost, state="pasting", paste_state="PASTING", t=time.time())
    V.reconcile_jobs()
    g2 = V.job_read(paste_ghost)
    mark(g2.get("paste_state") == "NEEDS_REVIEW", "输入中断的任务被标需核查",
         str(g2.get("paste_state")))

    print("\n【保留期清理】")
    old = "selftest_old_1"
    V.job_write(old, state="done", t=time.time() - 30 * 86400)
    V.cleanup_old()
    mark(V.job_read(old) is None, "过期已完成任务被清掉")
    fresh = "selftest_fresh_1"
    V.job_write(fresh, state="stored", t=time.time() - 30 * 86400)
    V.cleanup_old()
    mark(V.job_read(fresh) is not None, "未完成任务不会被清")

    print("\n———— 汇总 ————")
    print("通过 %d / 失败 %d" % (sum(RES), len(RES) - sum(RES)))
    return 0 if all(RES) else 1


if __name__ == "__main__":
    sys.exit(main())
