# -*- coding: utf-8 -*-
"""云端语音识别：豆包（火山引擎「豆包语音」· 录音文件识别 极速版 flash，同步返回）

2026-12-18 加。换豆包的理由：Groq prompt 的热词硬上限 270 字（超了整条 HTTP 400），
豆包 context.hotwords 直传 5000 词、不占额度。A/B（ab_audio 6 条，2026-12-18）：
  豆包术语更准：浇筑/双桩承台/单桩承台/支设/垫层/打夯/工布/土方 全对（Groq 全错）
  豆包人名仍错（殷继芬/严廷德）→ 照旧靠 terms.py 兜
  耗时：豆包 3.4–5.2s vs Groq 0.7–2.1s（同一批 6–10 秒音频）
接口：POST https://openspeech.bytedance.com/api/v3/auc/bigmodel/recognize/flash
  头  X-Api-Key: <豆包语音控制台 API Key，UUID>
      X-Api-Resource-Id: volc.seedasr.auc   （录音文件识别 2.0）
      X-Api-Request-Id: <uuid>   X-Api-Sequence: -1
  body audio.data = base64（实测 m4a / wav 都能收；文档只写 wav/mp3/ogg opus）
  成功判定看响应头 X-Api-Status-Code == 20000000，文本在 body.result.text
  ⚠️ 火山方舟（Ark）的 API Key 不能用在这里（401/45000030）——必须豆包语音控制台的 Key
Key 存放：speech_key.txt（vault.load 首次读会自动转成 speech_key.enc 并粉碎明文）
"""
import base64
import json
import os
import time
import uuid
import urllib.error
import urllib.request

import asr_cloud

HERE = os.path.dirname(os.path.abspath(__file__))
URL = "https://openspeech.bytedance.com/api/v3/auc/bigmodel/recognize/flash"
RESOURCE_ID = "volc.seedasr.auc"
MAX_HOTWORDS = 5000


def key():
    try:
        import vault
        got = vault.load("speech_key", "VOLC_SPEECH_KEY")
        if got:
            return got
    except Exception:
        pass
    return os.environ.get("VOLC_SPEECH_KEY", "").strip()


def available():
    return bool(key())


def hotwords():
    """热词：hotwords.txt + 设备推来的词，四档全要（off 档也能给豆包，5000 词额度够）"""
    try:
        out, seen = [], set()
        for w, _tier in asr_cloud._merged_words():
            w = (w or "").strip()
            if w and w not in seen:
                seen.add(w)
                out.append(w)
                if len(out) >= MAX_HOTWORDS:
                    break
        return out
    except Exception:
        return []


def transcribe(audio_path, timeout=120):
    k = key()
    if not k:
        raise RuntimeError("未配置豆包语音 Key（pc/speech_key.txt）")
    with open(audio_path, "rb") as f:
        data = base64.b64encode(f.read()).decode("ascii")

    req = {
        "user": {"uid": "voicekey"},
        "audio": {"data": data},
        "request": {
            "model_name": "bigmodel",
            "enable_itn": True,
            "enable_punc": True,
            "enable_ddc": True,
        },
    }
    ws = hotwords()
    if ws:
        req["request"]["context"] = json.dumps({"hotwords": [{"word": w} for w in ws]},
                                               ensure_ascii=False)

    payload = json.dumps(req).encode("utf-8")
    last_err = None
    for attempt in range(3):
        r = urllib.request.Request(URL, data=payload, method="POST")
        r.add_header("Content-Type", "application/json")
        r.add_header("X-Api-Key", k)
        r.add_header("X-Api-Resource-Id", RESOURCE_ID)
        r.add_header("X-Api-Request-Id", str(uuid.uuid4()))
        r.add_header("X-Api-Sequence", "-1")
        try:
            with urllib.request.urlopen(r, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
                code = resp.headers.get("X-Api-Status-Code", "")
                msg = resp.headers.get("X-Api-Message", "")
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            code = e.headers.get("X-Api-Status-Code", str(e.code)) if e.headers else str(e.code)
            msg = e.headers.get("X-Api-Message", "") if e.headers else ""
            last_err = "HTTP %s %s %s" % (e.code, code, msg)
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(1.5 * (attempt + 1))
                continue
            break
        except Exception as e:      # 超时/连接重置
            last_err = "%s: %s" % (type(e).__name__, e)
            time.sleep(1.5 * (attempt + 1))
            continue

        if code != "20000000":
            raise RuntimeError("豆包 ASR 失败：code=%s msg=%s %s" % (code, msg, raw[:200]))
        try:
            j = json.loads(raw) if raw else {}
        except ValueError:
            raise RuntimeError("豆包 ASR 返回不是 JSON：%s" % raw[:200])
        return ((j.get("result") or {}).get("text") or "").strip()

    raise RuntimeError("豆包 ASR 请求失败：%s" % (last_err or "未知"))
