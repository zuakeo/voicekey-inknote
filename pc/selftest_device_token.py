# -*- coding: utf-8 -*-
"""对比「电脑端令牌」和「手机 prefs 里的令牌」是否一致。只打印是否一致。"""
import hashlib
import io
import os
import re
import subprocess

BASE = os.path.dirname(os.path.abspath(__file__))


def local_digest():
    p = os.path.join(BASE, "secret.txt")
    return hashlib.md5(io.open(p, encoding="utf-8").read().strip().encode()).hexdigest()


def device_token(pkg, fname):
    out = subprocess.run(
        ['adb', 'shell', "su -c 'cat /data/data/%s/shared_prefs/%s'" % (pkg, fname)],
        capture_output=True, text=True).stdout
    m = re.search(r'<string name="token">(.*?)</string>', out, re.S)
    return m.group(1).strip() if m else None


def main():
    want = local_digest()
    for pkg, f in (("com.zuakeo.inknote", "ink.xml"), ("com.zuakeo.voicekey", "vk.xml")):
        got = device_token(pkg, f)
        if got is None:
            print("%-24s 没有令牌" % pkg)
            continue
        same = hashlib.md5(got.encode()).hexdigest() == want
        print("%-24s %s" % (pkg, "一致" if same else "不一致"))


if __name__ == "__main__":
    main()
