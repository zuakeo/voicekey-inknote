"""
SayIt / OpenAI 兼容协议  ->  DeepSeek ASR 转换服务

SayIt 配置：
  接口地址  http://127.0.0.1:8000/v1
  模型      whisper-1（随便填，本服务忽略）
  API Key   你的 DeepSeek key（会原样透传给 DeepSeek）

支持两种入站协议：
  POST /v1/audio/transcriptions   multipart 文件上传（推荐）
  POST /v1/chat/completions       JSON，messages 里带 input_audio(base64)
出站统一转成 DeepSeek 的 POST /v1/tools/asr
"""
import base64
import io
import json
import os
import re
import subprocess
import tempfile
import time
import uuid
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import imageio_ffmpeg

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
DS_URL = "https://api.deepseek.com/v1/tools/asr"
PORT = int(os.environ.get("VK_BRIDGE_PORT", "8000"))


def log(msg):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


def to_wav16k(raw, hint_name="in.bin"):
    """任意音频字节 -> 16k 单声道 16bit wav 临时文件"""
    fin = tempfile.mktemp(suffix="_" + os.path.basename(hint_name))
    fout = tempfile.mktemp(suffix=".wav")
    with open(fin, "wb") as f:
        f.write(raw)
    subprocess.run(
        [FFMPEG, "-nostdin", "-y", "-loglevel", "error", "-i", fin,
         "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", "-f", "wav", fout],
        check=True, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)
    try:
        os.remove(fin)
    except OSError:
        pass
    return fout


def call_deepseek(wav_path, auth_header):
    boundary = "----VK" + uuid.uuid4().hex
    with open(wav_path, "rb") as f:
        audio = f.read()
    body = b"".join([
        ("--" + boundary + "\r\n").encode(),
        b'Content-Disposition: form-data; name="file"; filename="audio.wav"\r\n',
        b"Content-Type: audio/wav\r\n\r\n",
        audio, b"\r\n",
        ("--" + boundary + "--\r\n").encode(),
    ])
    req = urllib.request.Request(
        DS_URL, data=body,
        headers={"Authorization": auth_header,
                 "Content-Type": "multipart/form-data; boundary=" + boundary})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=120) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    cost = time.time() - t0
    text = (payload.get("text") or "").strip()
    log("DeepSeek 返回 %.2fs  音频 %sms  文本 %d 字" % (
        cost, payload.get("duration_ms"), len(text)))
    return text, payload.get("duration_ms", 0)


def extract_audio_from_multipart(body, content_type):
    m = re.search(r'boundary=(?:"([^"]+)"|([^;]+))', content_type)
    if not m:
        return None, "no-boundary"
    boundary = (m.group(1) or m.group(2)).strip().encode()
    for part in body.split(b"--" + boundary):
        head_end = part.find(b"\r\n\r\n")
        if head_end < 0:
            continue
        head = part[:head_end]
        if b'name="file"' in head:
            data = part[head_end + 4:]
            if data.endswith(b"\r\n"):
                data = data[:-2]
            fname = b"in.bin"
            fm = re.search(rb'filename="([^"]+)"', head)
            if fm:
                fname = fm.group(1)
            return data, fname.decode("utf-8", "ignore")
    return None, "no-file-field"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            self.close_connection = True

    def _json(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            return self._json(200, {"object": "list", "data": [
                {"id": "whisper-1", "object": "model", "owned_by": "deepseek-bridge"}]})
        return self._json(200, {"status": "ok", "service": "sayit-bridge"})

    def do_POST(self):
        auth = self.headers.get("Authorization", "")
        n = int(self.headers.get("Content-Length", 0) or 0)
        body = self.rfile.read(n) if n else b""
        path = self.path.split("?")[0].rstrip("/")

        try:
            if path.endswith("/audio/transcriptions"):
                raw, name = extract_audio_from_multipart(
                    body, self.headers.get("Content-Type", ""))
                if not raw:
                    return self._json(400, {"error": {"message": "缺少 file 字段 (%s)" % name}})
                log("文件上传 %d 字节 (%s)" % (len(raw), name))
                wav = to_wav16k(raw, name)
                try:
                    text, ms = call_deepseek(wav, auth)
                finally:
                    try:
                        os.remove(wav)
                    except OSError:
                        pass
                return self._json(200, {"text": text, "duration": ms / 1000.0})

            if path.endswith("/chat/completions"):
                req = json.loads(body.decode("utf-8"))
                msgs = req.get("messages") or []
                audio_b64, fmt = None, "wav"
                for m in msgs:
                    content = m.get("content")
                    if isinstance(content, list):
                        for c in content:
                            if isinstance(c, dict) and c.get("type") == "input_audio":
                                ia = c.get("input_audio") or {}
                                audio_b64 = ia.get("data")
                                fmt = ia.get("format") or "wav"
                if not audio_b64:
                    return self._json(400, {"error": {"message": "messages 中没有 input_audio"}})
                raw = base64.b64decode(audio_b64)
                log("对话式 input_audio %d 字节 (格式 %s)" % (len(raw), fmt))
                wav = to_wav16k(raw, "in." + fmt)
                try:
                    text, ms = call_deepseek(wav, auth)
                finally:
                    try:
                        os.remove(wav)
                    except OSError:
                        pass
                return self._json(200, {
                    "id": "chatcmpl-" + uuid.uuid4().hex[:12],
                    "object": "chat.completion",
                    "created": int(time.time()),
                    "model": req.get("model", "deepseek-asr"),
                    "choices": [{"index": 0,
                                 "message": {"role": "assistant", "content": text},
                                 "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                })

            return self._json(404, {"error": {"message": "unsupported path " + path}})
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "ignore")[:400]
            log("DeepSeek HTTP %s: %s" % (e.code, detail))
            return self._json(e.code, {"error": {"message": detail}})
        except Exception as e:
            log("处理失败: %r" % (e,))
            return self._json(500, {"error": {"message": str(e)}})


if __name__ == "__main__":
    log("SayIt -> DeepSeek 转换服务 监听 127.0.0.1:%d" % PORT)
    log("SayIt 里把接口地址填：http://127.0.0.1:%d/v1" % PORT)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
