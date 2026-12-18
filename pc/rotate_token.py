# -*- coding: utf-8 -*-
"""轮换访问令牌：删掉旧的，下次服务启动时自动生成新的，然后同步到手机。

用法： python rotate_token.py   （之后需要重启电脑端服务，再跑 push_token.py）
"""
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))


def main():
    p = os.path.join(BASE, "secret.txt")
    if os.path.exists(p):
        os.remove(p)
        print("旧令牌已删除，重启电脑端服务后会生成新的")
    else:
        print("本来就没有令牌文件")
    print("下一步：1) 重启电脑端服务  2) python push_token.py  3) python selftest_device_token.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
