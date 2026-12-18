# -*- coding: utf-8 -*-
"""重推手机侧某条录音到电脑端，验证令牌。

用法：python test_upload.py <设备上的文件名> <电脑地址>
      python test_upload.py rec_20260101_120000.m4a https://<PC-IP>:8765
令牌从同目录 secret.txt 读（本机访问令牌，明文存放）。
"""
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
TOK = open(os.path.join(BASE, "secret.txt"), encoding="utf-8").read().strip()
DEV_DIR = "/sdcard/Android/data/com.zuakeo.voicekey/files/sent"

if len(sys.argv) < 3:
    print(__doc__)
    sys.exit(1)
NAME = sys.argv[1]
URL = sys.argv[2].rstrip("/")

# 外层 su -c 用单引号，这里所有内部引号必须是双引号
cmd = (
    'curl -sk -X POST -H "Authorization: Bearer {t}" '
    '--data-binary @{d}/{n} '
    '"{u}/upload?name={n}" '
    "-w HTTP:%{{http_code}}"
).format(t=TOK, d=DEV_DIR, n=NAME, u=URL)

assert "'" not in cmd, "命令里不能出现单引号"

print("推送", NAME)
r = subprocess.run(["adb", "shell", "su -c '%s'" % cmd],
                   capture_output=True, text=True, timeout=180)
print("out:", (r.stdout or "").strip()[:200])
print("err:", (r.stderr or "").strip()[:200])
