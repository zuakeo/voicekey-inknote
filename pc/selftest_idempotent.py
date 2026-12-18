# -*- coding: utf-8 -*-
"""幂等自检：同一段录音、同一个 clip_id 连传两次，验证只做一次业务处理。

阶段 B 增强（2026-11-20）：原来只打印状态码和耗时，无法回答「有没有重复创建任务 /
重复转写 / 重复输入」。现在把六项证据都打出来：

  1. 请求次数
  2. clip_id
  3. PC 端接收次数（receiver.log 里该 clip 的“收到”行数）
  4. 任务创建次数（jobs/ 下该 clip 的记录是否存在 + 是否被二次改写）
  5. 输入执行次数（mode=text 不触发自动输入，应恒为 0）
  6. 最终任务状态

注意：本脚本用 `mode=text`（只转写、不自动输入），所以“输入执行次数”为 0；
默认模式下的重复输入由 `selftest_idem_input.py` 单独验证。
"""
import io
import json
import os
import time
import urllib.error
import urllib.request
import uuid

BASE = os.path.dirname(os.path.abspath(__file__))
AUDIO = os.path.join(BASE, "test_zh.m4a")
LOG = os.path.join(BASE, "out", "receiver.log")
JOBS = os.path.join(BASE, "jobs")
import nethelp as NH  # noqa: E402

HOST = NH.base_url()


def token():
    p = os.path.join(BASE, "secret.txt")
    return io.open(p, encoding="utf-8").read().strip() if os.path.exists(p) else ""


def log_lines():
    try:
        with io.open(LOG, encoding="utf-8", errors="replace") as f:
            return f.readlines()
    except OSError:
        return []


def upload(clip):
    data = io.open(AUDIO, "rb").read()
    req = urllib.request.Request(
        HOST + "/upload?mode=text", data=data, method="POST",
        headers={"Authorization": "Bearer " + token(),
                 "Content-Type": "audio/mp4",
                 "X-Clip-Id": clip})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=90, context=NH.context()) as f:
            return f.status, f.read().decode("utf-8", "replace"), time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), time.time() - t0


def job(clip):
    req = urllib.request.Request(HOST + "/jobs/" + clip,
                                 headers={"Authorization": "Bearer " + token()})
    with urllib.request.urlopen(req, timeout=10, context=NH.context()) as f:
        return json.loads(f.read().decode())


def job_file(clip):
    return os.path.join(JOBS, clip + ".json")


def job_mtime(clip):
    try:
        return os.path.getmtime(job_file(clip))
    except OSError:
        return None


def main():
    clip = str(uuid.uuid4())
    print("clip_id: %s" % clip)

    before = log_lines()
    n_before = len(before)

    s1, b1, t1 = upload(clip)
    print("\n[第 1 次上传] 状态 %s，返回 %d 字，耗时 %.2fs" % (s1, len(b1), t1))
    mtime_first = job_mtime(clip)
    st1 = job(clip) if s1 == 200 else {}
    print("  任务状态: state=%s paste_state=%s chars=%s"
          % (st1.get("state"), st1.get("paste_state"), st1.get("chars")))

    s2, b2, t2 = upload(clip)
    print("[第 2 次上传] 状态 %s，返回 %d 字，耗时 %.2fs" % (s2, len(b2), t2))
    mtime_second = job_mtime(clip)
    st2 = job(clip) if s2 == 200 else {}

    after = log_lines()
    new_lines = after[n_before:]
    recv = [l for l in new_lines if clip in l and "收到" in l]
    trans = [l for l in new_lines if clip in l and "转写完成" in l]
    pasted = [l for l in new_lines if "已直接输入" in l]

    rewritten = (mtime_first is not None and mtime_second is not None
                 and abs(mtime_second - mtime_first) > 0.001)

    print("\n──── 六项证据 ────")
    print("1. 请求次数          : 2（本脚本主动发的）")
    print("2. clip_id           : %s" % clip)
    print("3. PC 端接收次数     : %d（日志“收到”行）" % len(recv))
    print("4. 任务创建次数      : %d（记录存在=%s，第二次改写记录=%s）"
          % (1 if os.path.exists(job_file(clip)) else 0,
             os.path.exists(job_file(clip)), rewritten))
    print("5. 输入执行次数      : %d（mode=text 不触发自动输入）" % len(pasted))
    print("6. 最终任务状态      : state=%s paste_state=%s chars=%s"
          % (st2.get("state"), st2.get("paste_state"), st2.get("chars")))

    print("\n──── 断言 ────")
    checks = [
        ("两次都返回 200", s1 == 200 and s2 == 200),
        ("两次返回内容一致", b1.strip() == b2.strip()),
        ("第二次命中缓存（不重新转写）", t2 < max(t1 / 2, 0.5)),
        ("PC 端只接收 1 次", len(recv) == 1),
        ("只产生 1 条转写记录", len(trans) <= 1),
        ("没有触发自动输入", len(pasted) == 0),
        ("任务记录未被二次改写", not rewritten),
        ("最终状态为 done", st2.get("state") == "done"),
    ]
    ok = True
    for title, good in checks:
        print(("  [OK]   " if good else "  [FAIL] ") + title)
        ok = ok and good
    print("\n结果：%s" % ("通过" if ok else "失败"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
