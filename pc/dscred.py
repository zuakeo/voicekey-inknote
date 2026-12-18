# -*- coding: utf-8 -*-
"""DeepSeek 凭据的唯一读取入口。

以前测试脚本各自 `json.load(open("ds_cred.json"))["token"]`，
而 ds_cred.json 是明文 —— 密钥加密做得再好，这一份明文就把门槛抹平了。
现在统一走 vault（DPAPI 密文 deepseek_key.enc），ds_cred.json 已粉碎删除。
"""
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import vault  # noqa: E402


def token():
    """没有配置就返回空串，调用方自己判断。"""
    try:
        return vault.load("deepseek_key", "DEEPSEEK_API_KEY")
    except Exception:
        return ""
