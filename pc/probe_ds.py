"""直接探测 DeepSeek 的各个端点，看语音转写能不能直连。只报状态和返回体，不打印凭据。"""
import json
import urllib.error
import urllib.request

CRED = "D:/proj/voicekey/pc/ds_cred.json"
AUDIO = "D:/proj/voicekey/pc/r1.m4a"


def show(tag, code, body):
    txt = body.decode("utf-8", "ignore")[:300].replace("\n", " ")
    print("[%-42s] %s  %s" % (tag, code, txt))


def multipart(url, tok, field="file"):
    raw = open(AUDIO, "rb").read()
    b = "----Probe" + "abc123"
    body = b"".join([
        ("--" + b + "\r\n").encode(),
        ('Content-Disposition: form-data; name="%s"; filename="a.m4a"\r\n' % field).encode(),
        b"Content-Type: audio/m4a\r\n\r\n",
        raw, b"\r\n",
        ("--" + b + "\r\n").encode(),
        b'Content-Disposition: form-data; name="model"\r\n\r\ndeepseek-chat\r\n',
        ("--" + b + "--\r\n").encode(),
    ])
    req = urllib.request.Request(url, data=body, headers={
        "Authorization": "Bearer " + tok,
        "Content-Type": "multipart/form-data; boundary=" + b})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        return "ERR", repr(e).encode()


def get(url, tok, data=None, ctype=None):
    h = {"Authorization": "Bearer " + tok}
    if ctype:
        h["Content-Type"] = ctype
    req = urllib.request.Request(url, data=data, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        return "ERR", repr(e).encode()


def main():
    import dscred
    tok = dscred.token()
    base = "https://api.deepseek.com/v1"

    print("=== 模型列表 ===")
    code, body = get(base + "/models", tok)
    show("GET /v1/models", code, body)

    print("\n=== OpenAI 兼容转写端点（SayIt 会打这个）===")
    code, body = multipart(base + "/audio/transcriptions", tok)
    show("POST /v1/audio/transcriptions", code, body)

    print("\n=== DeepSeek 自有 ASR 端点 ===")
    code, body = multipart(base + "/tools/asr", tok)
    show("POST /v1/tools/asr", code, body)


if __name__ == "__main__":
    main()
