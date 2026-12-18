# -*- coding: utf-8 -*-
"""故障注入：上传到一半断开，检查电脑端有没有留下半截文件或任务。

跑法： python fault_inject.py
"""
import io
import os
import socket
import ssl
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import nethelp as NH  # noqa: E402


def leftover(prefix):
    inbox = os.path.join(BASE, "inbox")
    return [p for p in os.listdir(inbox) if p.startswith(prefix)]


def main():
    cid = time.strftime("c_%Y%m%d_%H%M%S_") + "ffff01"
    data = io.open(os.path.join(BASE, "test_zh.m4a"), "rb").read()

    ctx = NH.context()
    raw = socket.create_connection(("127.0.0.1", 8765), 8)
    s = ctx.wrap_socket(raw, server_hostname="127.0.0.1") if ctx else raw
    head = (
        "POST /upload?mode=text2 HTTP/1.1\r\n"
        "Host: 127.0.0.1\r\n"
        "Authorization: Bearer %s\r\n"
        "Content-Type: audio/mp4\r\n"
        "X-Clip-Id: %s\r\n"
        "Content-Length: %d\r\n\r\n" % (NH.token(), cid, len(data))
    ).encode()
    s.sendall(head)
    s.sendall(data[: len(data) // 3])      # 只发三分之一
    time.sleep(0.3)
    s.close()                              # 直接断开
    print("已模拟：上传到 1/3 断开")

    time.sleep(2)
    files = leftover(cid)
    print("残留文件：", files or "无")

    st = NH.req("/jobs/" + cid, headers=NH.authed())[1]
    print("任务状态：", st[:60] or "（没有建任务，符合预期）")

    ok = not files and (not st or b"unknown" in st)
    print("\n结果：", "通过（没有半截文件/任务）" if ok else "失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
