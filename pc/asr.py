"""DeepSeek 云端语音识别（ASR）

接口：POST https://api.deepseek.com/v1/tools/asr
- multipart/form-data，字段名 file
- 音频须为 16 位 PCM WAV 或 Ogg Opus，最长 120 秒、8 MiB
- 无语言参数，自动识别
- 返回 {"request_id": ..., "text": ..., "duration_ms": ...}
"""
import json
import os
import socket
import urllib.request
import uuid

API_URL = "https://api.deepseek.com/v1/tools/asr"
_HERE = os.path.dirname(os.path.abspath(__file__))

# ── 2026-12-08：这台机器解析不了 api.deepseek.com ──────────────────────
# 现象：系统 DNS 报「DNS 服务器失败」，换 223.5.5.5 超时，走系统代理是 502 Tunnel；
# 而同一台机器 api.groq.com 直连/代理都 200 —— 是运营商对这域名做了 DNS 层面的拦截。
# 解法（不需要管理员，不动 hosts）：本地解析失败时用 DoH 拿 IP 钉住，
# 顺带绕过系统代理（那条路对这个域名是 502）。TLS 证书仍按 api.deepseek.com 校验。
HOST = "api.deepseek.com"
_DOH = "https://dns.alidns.com/resolve?name=%s&type=A"
_PIN = {}


def _doh_ip():
    """DoH 取 A 记录；DoH 自身走直连（阿里 DoH 本地能解析）。"""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(
            _DOH % HOST,
            headers={"Accept": "application/dns-json", "User-Agent": "Mozilla/5.0"})
        with opener.open(req, timeout=10) as r:
            obj = json.loads(r.read().decode("utf-8"))
        for a in obj.get("Answer", []):
            if a.get("type") == 1 and a.get("data"):
                return a["data"]
    except Exception:
        pass
    return ""


def _ensure_dns():
    """本地能解析就什么都不做；解析不了才钉 IP（一个进程只钉一次）。"""
    if HOST in _PIN:
        return _PIN[HOST]
    try:
        socket.gethostbyname(HOST)
        return ""
    except OSError:
        pass
    ip = _doh_ip()
    if not ip:
        return ""
    _PIN[HOST] = ip
    _orig = socket.getaddrinfo

    def _gai(host, port, *a, **kw):
        return _orig(_PIN.get(host, host), port, *a, **kw)

    socket.getaddrinfo = _gai
    return ip


def _opener():
    """绕开系统代理：api.deepseek.com 走代理是 502，直连是通的。"""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))



def get_key():
    """优先环境变量 DEEPSEEK_API_KEY，其次同目录 deepseek_key.txt"""
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if key:
        return key
    path = os.path.join(_HERE, "deepseek_key.txt")
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""
    try:                      # 统一走 DPAPI 密文；旧明文会被加密并粉碎
        import vault
        return vault.load("deepseek_key")
    except Exception:
        return ""


def available():
    return bool(get_key())


def transcribe_wav(wav_path, timeout=90):
    key = get_key()
    if not key:
        raise RuntimeError("未配置 DeepSeek API Key")

    boundary = "----VK" + uuid.uuid4().hex
    with open(wav_path, "rb") as f:
        audio = f.read()

    body = b"".join([
        ("--" + boundary + "\r\n").encode(),
        b'Content-Disposition: form-data; name="file"; filename="audio.wav"\r\n',
        b"Content-Type: audio/wav\r\n\r\n",
        audio,
        b"\r\n",
        ("--" + boundary + "--\r\n").encode(),
    ])

    req = urllib.request.Request(
        API_URL,
        data=body,
        headers={
            "Authorization": "Bearer " + key,
            "Content-Type": "multipart/form-data; boundary=" + boundary,
        },
    )
    _ensure_dns()
    resp = _opener().open(req, timeout=timeout)
    try:
        payload = json.loads(resp.read().decode("utf-8"))
    finally:
        resp.close()

    text = (payload.get("text") or "").strip()
    return text, payload.get("duration_ms", 0)
