# -*- coding: utf-8 -*-
"""自检：电脑端密钥是否已经加密保存，并且还能正常读出。只打印布尔值。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import secretstore  # noqa: E402

NAME = "groq_key"


def main():
    print("已加密保存：", secretstore.is_encrypted(NAME))
    print("明文文件已移走：", not os.path.exists(os.path.join(secretstore.HERE, NAME + ".txt")))
    val = secretstore.load(NAME)
    print("仍能读出：", bool(val))
    # 写入再读回，验证 DPAPI 往返
    secretstore.save("selftest_roundtrip", "abc123")
    ok = secretstore.load("selftest_roundtrip") == "abc123"
    print("加密往返正常：", ok)
    try:
        os.remove(os.path.join(secretstore.HERE, "selftest_roundtrip.enc"))
    except OSError:
        pass
    return 0 if (secretstore.is_encrypted(NAME) and bool(val) and ok) else 1


if __name__ == "__main__":
    sys.exit(main())
