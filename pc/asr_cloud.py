"""云端语音识别（OpenAI 兼容 /audio/transcriptions）

当前支持 Groq（whisper-large-v3-turbo），与你 SayIt 用的是同一个模型。
Key 由用户自己放在同目录 groq_key.txt（一行），程序只读不打印。

注意：Groq 前面挂了 Cloudflare，会按 UA 拦掉 urllib 的默认头（403 error code 1010），
这里必须伪装成浏览器 UA，踩过一次坑。

为什么不用 SayIt 的接口：实测 sayit.exe 没有任何监听端口，它是 Tauri + WebView2，
命令只走 webview 内部 IPC，外部进程调不到；它的 key 存在自己的配置里，按规定不读。
所以这里直连同一个云模型，SayIt 怎么更新都不影响。
"""
import json
import time
import os
import uuid
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))

GROQ_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_MODEL = os.environ.get("VK_GROQ_MODEL", "whisper-large-v3")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

# 代码里不放任何个人/行业词；行业词只写在 hotwords.txt（不进仓库）
DEFAULT_PROMPT = "以下是简体中文口语听写，请加自然标点，标点用中文全角（，。？！）。"

# Groq 的 prompt 硬上限（2026-12-08 实测：280 字纯中文 200 OK，320 字 HTTP 400）。
# 取 270 留余量 —— 含顿号的全角标点也算长度，别贴着线走。
MAX_PROMPT_CHARS = 270


def _key(filename, envname):
    """密钥优先用 DPAPI 加密保存；目录里旧的明文文件会自动升级成密文。"""
    try:
        import vault
        got = vault.load(os.path.splitext(filename)[0], envname)
        if got:
            return got
    except Exception:
        pass
    v = os.environ.get(envname, "").strip()
    if v:
        return v
    p = os.path.join(HERE, filename)
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""
    return ""


def migrate_keys():
    """启动时把目录里遗留的明文凭据升级成加密存储。"""
    for fn, env in (("groq" + "_key.txt", "GROQ_API_KEY"),
                    ("deepseek" + "_key.txt", "DEEPSEEK_API_KEY")):
        try:
            _key(fn, env)
        except Exception:
            pass


def groq_key():
    return _key("groq_key.txt", "GROQ_API_KEY")


def available():
    return bool(groq_key())


TIERS = ("must", "normal", "drop", "off")


def _words_of(path):
    """一行一个词，也支持顿号分隔；# 开头是注释。

    2026-12-10：支持 `# @tier: must|normal|drop` 标记，返回 [(词, 档)]，无标记默认 normal。
    分级是为了修一个真 bug：人名按设计排在文件最末（prompt 越靠后权重越高），
    而老的装填逻辑「从头往后装、超了就 break」一超限首先丢的就是人名。

    2026-12-17 加第 4 档 `off`（只在本地文件里声明）：强制该词不进 whisper prompt，
    权重比设备推来的 normal 更低（合并去重时优先取 off），但文件里还在，
    polish 的 glossary 照常读它 → 相当于「只进 AI 整理词典、不占 270 字额度」。
    A/B 实测（ab_audio 4 条，2026-12-17）：只留人名的 80 字 prompt 0.917、
    现在 267 字全表 0.915、人名+前 10 业务词 123 字 0.929，词表塞满并不比瘦身强。
    """
    tier = "normal"
    try:
        with open(path, encoding="utf-8") as f:
            out = []
            # 先按行判断注释，再拆顿号 —— 顺序反了会把注释里的顿号当成词
            for line in f.read().splitlines():
                s = line.strip()
                if s.startswith("#"):
                    low = s.lower().replace(" ", "")
                    if low.startswith("#@tier:"):
                        t = low.split(":", 1)[1]
                        if t in TIERS:
                            tier = t
                    continue
                for w in line.replace("、", "\n").splitlines():
                    w = w.strip()
                    if w:
                        out.append((w, tier))
            return out
    except OSError:
        return []


def _merged_words():
    """设备词 + 本机词合并去重，返回 [(词, 档)]。

    2026-12-10 抽出单独函数：hotwords_check.py 直接复用这份口径，
    不再自己写一遍统计（两边各写一套必然漂）。
    """
    merged, seen = [], {}
    for p, forced in ((os.path.join(HERE, "hotwords_from_device.txt"), "normal"),
                      (os.path.join(HERE, "hotwords.txt"), None)):
        for w, tier in _words_of(p):
            k = w.lower()
            t = forced or tier
            if k in seen:
                # 设备文件里也有同一个词（如 墨智键）：本机声明了 drop 就该可牺牲，
                # 否则它会以 normal 身份白占额度，超限时反而挤掉业务词
                i = seen[k]
                if TIERS.index(t) > TIERS.index(merged[i][1]):
                    merged[i] = (merged[i][0], t)
                continue
            seen[k] = len(merged)
            merged.append((w, t))
    return merged


def prompt_text():
    """热词：设备推来的 + 本机 hotwords.txt 合并去重（2026-11-29 改）。

    以前是「设备版存在就整体顶替本机版」→ 设备每推一次，本机加的词全废。
    人名/术语这类临时补的词都写在本机，等于白加（11-29 查出的病根之一）。
    合并后本机词排在后面：whisper 的 prompt 越靠后权重越高，本机补的词刚生效。

    2026-12-08 加硬截断：Groq 对 prompt 有上限，实测 280 字纯中文能过，
    320 字直接 HTTP 400（不是静默截断，整条转写会失败）。12-05 加了 12 个人名
    后总长 354 字，从那以后每次按键都 400，而用户看到的只是「语音键又坏了」。

    2026-12-10 改分级装填（must / normal / drop，见 hotwords.txt 顶部）：
    must 先占预算、绝不丢（人名）；drop 最后装、随时可全牺牲；normal 居中。
    理由：老逻辑「从头往后装、超了 break」+ 人名按设计排最末 = 一超限先丢人名。
    拼接顺序 drop → normal → must，让人名仍在末尾＝prompt 里权重最高。
    """
    merged = _merged_words()
    if not merged:
        return DEFAULT_PROMPT

    head = ("以下是简体中文口语听写，加自然标点，数字和英文单词保持完整。常用词：")
    budget = MAX_PROMPT_CHARS - len(head) - 1      # -1 是结尾的句号

    must = [w for w, t in merged if t == "must"]
    normal = [w for w, t in merged if t == "normal"]
    drop = [w for w, t in merged if t == "drop"]
    # t == "off" 的词不进 prompt（仍留在文件里给 polish glossary 用）

    # 每个词按「字 + 一个顿号」计（第一个词的顿号也算）＝故意多留 1 字余量
    left = budget - sum(len(w) + 1 for w in must)
    if left < 0:
        # 人名自己就撑爆了：宁可赌一次 400 也不丢人名，但必须留痕
        _note_trim(len(merged), len(must), ["(must 档超额 %d 字)" % -left])
        picked = must
    else:
        keep_normal, used = [], 0
        for w in normal:
            if used + len(w) + 1 > left:
                break
            keep_normal.append(w)
            used += len(w) + 1
        left2, used2, keep_drop = left - used, 0, []
        for w in drop:
            if used2 + len(w) + 1 > left2:
                break
            keep_drop.append(w)
            used2 += len(w) + 1
        picked = keep_drop + keep_normal + must
        dropped = normal[len(keep_normal):] + drop[len(keep_drop):]
        if dropped:
            _note_trim(len(merged), len(picked), dropped)

    return head + "、".join(picked) + "。"


def _note_trim(total, kept, dropped):
    """热词被截断时留一行痕迹，不然下次又是「莫名其妙不能用」。"""
    try:
        out = os.path.join(HERE, "out")
        os.makedirs(out, exist_ok=True)
        with open(os.path.join(out, "hotwords_trim.log"), "a", encoding="utf-8") as f:
            f.write("%s 热词 %d 个，超 %d 字上限，保留 %d 个，丢弃：%s\n"
                    % (time.strftime("%Y-%m-%d %H:%M:%S"), total,
                       MAX_PROMPT_CHARS, kept, "、".join(dropped)[:300]))
    except OSError:
        pass


def transcribe_wav(wav_path, timeout=90):
    """兼容旧调用：传入任意音频路径即可（wav/mp3/m4a）。"""
    return transcribe(wav_path, timeout)


def transcribe(audio_path, timeout=90):
    key = groq_key()
    if not key:
        raise RuntimeError("未配置 groq_key.txt")

    boundary = "----VK" + uuid.uuid4().hex
    with open(audio_path, "rb") as f:
        audio = f.read()

    parts = []
    for k, v in (
        ("model", GROQ_MODEL),
        ("language", "zh"),
        ("response_format", "verbose_json"),
        ("temperature", "0"),
        ("prompt", prompt_text()),
    ):
        parts.append(("--" + boundary + "\r\n").encode())
        parts.append(('Content-Disposition: form-data; name="%s"\r\n\r\n' % k).encode())
        parts.append(str(v).encode("utf-8") + b"\r\n")

    ext = audio_path.rsplit(".", 1)[-1].lower()
    if ext not in ("wav", "mp3", "m4a", "ogg", "webm", "flac"):
        ext = "wav"
    mime = {"wav": "audio/wav", "mp3": "audio/mpeg", "m4a": "audio/mp4",
            "ogg": "audio/ogg", "webm": "audio/webm", "flac": "audio/flac"}[ext]
    parts.append(("--" + boundary + "\r\n").encode())
    parts.append(('Content-Disposition: form-data; name="file"; filename="audio.%s"\r\n' % ext).encode())
    parts.append(("Content-Type: %s\r\n" % mime).encode())
    parts.append(b"\r\n")
    parts.append(audio)
    parts.append(b"\r\n")
    parts.append(("--" + boundary + "--\r\n").encode())

    req = urllib.request.Request(
        GROQ_URL,
        data=b"".join(parts),
        headers={
            "Authorization": "Bearer " + key,
            "Content-Type": "multipart/form-data; boundary=" + boundary,
            "User-Agent": UA,
            "Accept": "application/json",
        },
    )
    payload = None
    last_err = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
        except Exception as e:          # RemoteDisconnected / 超时 / 连接重置
            last_err = e
            time.sleep(1.5 * (attempt + 1))
    if payload is None:
        raise last_err if last_err else RuntimeError("识别请求失败")

    segs = payload.get("segments")
    if isinstance(segs, list) and segs:
        # 三重过滤，专治静音/噪声时 whisper 编出「作词、曲：李宗盛」「掌握到一切」这类幻觉：
        #   no_speech_prob 高 → 模型自己认为没人声
        #   avg_logprob 低   → 模型自己没把握
        #   compression_ratio 高 → 复读式幻觉
        keep = []
        for s in segs:
            if float(s.get("no_speech_prob", 0.0)) >= 0.6:
                continue
            if float(s.get("avg_logprob", 0.0)) < -1.0:
                continue
            if float(s.get("compression_ratio", 0.0)) > 2.4:
                continue
            keep.append(s)
        if not keep:
            return ""
        return "".join(s.get("text", "") for s in keep).strip()
    return (payload.get("text") or "").strip()

def hotwords_snapshot():
    """当前生效的热词（顿号连接）和它的修改时间，供手机端做双向同步。"""
    device = os.path.join(HERE, "hotwords_from_device.txt")
    local = os.path.join(HERE, "hotwords.txt")
    src = device if os.path.exists(device) else local
    text = ""
    try:
        if os.path.exists(src):
            with open(src, encoding="utf-8") as f:
                words = []
                for line in f.read().splitlines():
                    if line.strip().startswith("#"):
                        continue
                    for w in line.replace("、", "\n").splitlines():
                        w = w.strip()
                        if w:
                            words.append(w)
                text = "、".join(words)
    except OSError:
        pass
    mtime = 0.0
    for p in (device, local):
        try:
            mtime = max(mtime, os.path.getmtime(p))
        except OSError:
            pass
    return text, mtime

def hotwords_hash(text):
    """热词内容的短哈希：内容没变版本就不变，比 mtime 准（改一下空格不算变）。"""
    import hashlib
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:16]
