"""AI 整理：只修标点和明显错别字，绝不改写句子。

用户反馈「感觉不准」，实测发现是这一步把「怎么不管用啊」改成了「怎么没用啊」——
所以这里把提示词收紧成「只补标点、只改错别字，禁止改写/同义替换/删词」。

优先用 Groq 的 chat 接口（与 SayIt 同一条链路）；没有 Groq key 时退回 DeepSeek。
Groq 走 Cloudflare，必须带浏览器 UA，否则 403 error code 1010。
"""
import json
import os
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL = os.environ.get("VK_POLISH_MODEL", "qwen/qwen3.8-27b")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

SYSTEM_PROMPT = (
    "你是语音转写稿的标点与错字校对工具，只做两件事：1. 补全或规范中文标点（，。？！），必要时断句；"
    "2. 把同音/近音错别字改成正确的字词（例如「实用」在「全部都实用的方案」里应为「适用」）。"
    "同音词按搭配选字：方案、办法、规定、范围这类用「适用」，东西好用才用「实用」；"
    "「在/再」「做/作」也要按句意改对。"
    "标点一律用中文全角：逗号「，」问号「？」叹号「！」分号「；」冒号「：」，"
    "不要输出英文半角 , ? ! ; :（数字、英文单词、版本号内部的除外）。"
    "禁止：改写句子、同义替换、润色、删掉重复词或口水词、增删任何信息。"
    "只输出正文，不要解释。"
)

_GLOSSARY_CACHE = None

# 2026-12-15：给校对带上「正确词形」词典，让模型按词典改正同音错写。
# 优先用本机 hotwords + 纠错表里的所有「正确写法」；只做提示，最终改动还要过 inkvoice 的拼音安全闸。
def glossary_text():
    global _GLOSSARY_CACHE
    if _GLOSSARY_CACHE is not None:
        return _GLOSSARY_CACHE
    words, seen = [], set()
    def add(w):
        w = (w or "").strip()
        if w and w not in seen and len(w) <= 20:
            seen.add(w); words.append(w)
    try:
        import terms
        for _a, b in terms.CN_FIX:
            add(b)
        for rx, rep in terms.RULES:
            if isinstance(rep, str) and not any(c in rep for c in "\\("):
                add(rep)
    except Exception:
        pass
    for name in ("hotwords.txt", "hotwords_from_device.txt"):
        try:
            with open(os.path.join(HERE, name), encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        for w in line.replace("、", "\n").splitlines():
                            add(w)
        except OSError:
            pass
    _GLOSSARY_CACHE = "、".join(words)
    return _GLOSSARY_CACHE


def system_prompt():
    g = glossary_text()
    if not g:
        return SYSTEM_PROMPT
    return SYSTEM_PROMPT + "\n\n以下是专用词的唯一正确写法（原文出现读音相近的错写时，一律改成这些写法）：" + g


def _read(path):
    try:
        with open(os.path.join(HERE, path), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _secret(vault_name, plain_name):
    """取密钥：环境变量 → vault 密文 → 明文文件。

    2026-11-24 的坑：vault 加密改造把明文 *_key.txt 粉碎了，本文件却还只读明文，
    于是 available() 恒为 False、run() 静默退回原文 —— 表现就是「长句一个标点都没有」。
    asr_cloud.py 当时已接 vault，只有这里漏了。
    """
    try:
        import vault
        v = vault.load(vault_name)
        if v:
            return v.strip()
    except Exception:
        pass
    return _read(plain_name)


def _groq_key():
    return os.environ.get("GROQ_API_KEY", "").strip() or _secret("groq_key", "groq_key.txt")


def _deepseek_conf():
    """返回 (base, model, token)；缺一不可时返回 None。"""
    t = os.environ.get("DEEPSEEK_API_KEY", "").strip() or _secret("deepseek_key", "deepseek_key.txt")
    if not t:
        return None
    base = os.environ.get("DEEPSEEK_BASE", "").strip() or "https://api.deepseek.com"
    model = os.environ.get("DEEPSEEK_MODEL", "").strip() or "deepseek-chat"
    return base, model, t


def available():
    return bool(_groq_key()) or _deepseek_conf() is not None


def _chat(url, model, token, text, timeout=30):
    body = json.dumps({
        "model": model,
        "temperature": 0.1,
        "max_tokens": 800,
        "messages": [
            {"role": "system", "content": system_prompt()},
            {"role": "user", "content": text},
        ],
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=body,
        headers={"Authorization": "Bearer " + token,
                 "Content-Type": "application/json",
                 "User-Agent": UA,
                 "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    out = (payload.get("choices") or [{}])[0].get("message", {}).get("content", "")
    out = (out or "").strip()
    if out.startswith("“") and out.endswith("”"):
        out = out[1:-1]
    return out


LAST_ERROR = ""


def run(text):
    """成功返回整理结果；所有通道都失败时返回 None。

    以前失败也 return text，调用方看到非空值就记「AI 整理：N 字」，
    日志永远是绿的，实际一个标点都没加 —— 根本查不出来。
    """
    global LAST_ERROR
    if len(text.strip()) < 4:
        return text
    errors = []
    key = _groq_key()
    if key:
        try:
            r = _chat(GROQ_CHAT_URL, GROQ_MODEL, key, text)
            if r:
                LAST_ERROR = ""
                return r
            errors.append("groq:空回复")
        except Exception as e:
            code = getattr(e, "code", "")
            errors.append("groq:%s%s" % (type(e).__name__, ("/" + str(code)) if code else ""))
    else:
        errors.append("groq:无密钥")
    conf = _deepseek_conf()
    if conf:
        base, model, token = conf
        try:
            r = _chat(base.rstrip("/") + "/chat/completions", model, token, text)
            if r:
                LAST_ERROR = ""
                return r
            errors.append("deepseek:空回复")
        except Exception as e:
            code = getattr(e, "code", "")
            errors.append("deepseek:%s%s" % (type(e).__name__, ("/" + str(code)) if code else ""))
    else:
        errors.append("deepseek:无密钥")
    LAST_ERROR = "; ".join(errors)
    return None
