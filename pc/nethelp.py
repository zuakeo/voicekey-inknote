# -*- coding: utf-8 -*-
"""自检脚本共用的请求助手：有证书就走 HTTPS，并且**验证证书链**。

阶段 B 修订：原来这里是 CERT_NONE（等于测试环境没有 TLS 校验）。
现在改为「信任项目自己的那张证书」——连的是 127.0.0.1、证书 CN 是内网 IP，
所以关主机名校验，但证书链仍然要验，与设备端「按指纹认机器」等价。
"""
import io
import os
import ssl
import urllib.error
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
HOST_NAME = "127.0.0.1"


def cert_path():
    return os.path.join(BASE, "cert.pem")


def has_tls():
    return os.path.exists(cert_path())


def base_url():
    return ("https://" if has_tls() else "http://") + HOST_NAME + ":8765"


def context():
    """CERT_REQUIRED + cafile，不用 CERT_NONE。

    cafile 指向项目自己的证书文件：自签证书自签自认，握手时会校验签名，
    证书不对（被换过）握手直接失败 —— 这样测试环境也能发现「证书被替换」。
    """
    if not has_tls():
        return None
    c = ssl.create_default_context(cafile=cert_path())
    c.check_hostname = False          # 目标是 127.0.0.1，证书 CN 是内网 IP
    c.verify_mode = ssl.CERT_REQUIRED  # 链必须验，不许关
    return c


def req(path, method="GET", data=None, headers=None, timeout=30):
    r = urllib.request.Request(base_url() + path, data=data, method=method,
                               headers=dict(headers or {}))
    try:
        with urllib.request.urlopen(r, timeout=timeout, context=context()) as f:
            return f.status, f.read()
    except urllib.error.HTTPError as e:
        return e.code, b""
    except Exception as e:
        return type(e).__name__, b""


def token():
    p = os.path.join(BASE, "secret.txt")
    return io.open(p, encoding="utf-8").read().strip() if os.path.exists(p) else ""


def authed():
    return {"Authorization": "Bearer " + token()}
