# -*- coding: utf-8 -*-
"""自检：鉴权是否生效。只打印状态码，不打印令牌。"""
import io
import os
import urllib.error
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))


def _token():
    p = os.path.join(BASE, "secret.txt")
    if not os.path.exists(p):
        return None
    return io.open(p, encoding="utf-8").read().strip()


import nethelp as NH


def probe(path, header=None):
    return NH.req(path, headers=header, timeout=8)[0]


def main():
    host = ""
    tok = _token()
    print("无令牌            ->", probe("/hotwords"))
    print("错误令牌          ->", probe("/hotwords", {"Authorization": "Bearer wrong"}))
    if tok:
        print("正确令牌          ->", probe("/hotwords", {"Authorization": "Bearer " + tok}))
        print("正确令牌+版本     ->", probe("/hotwords/version",
                                          {"Authorization": "Bearer " + tok}))
    else:
        print("（本机还没有令牌文件，服务启动时会自动生成）")


if __name__ == "__main__":
    main()
