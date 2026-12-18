# -*- coding: utf-8 -*-
"""找「你手动改过的字」：把对话框里发出的用户消息和 VoiceKey 的转写记录做配对。

原理：
  - VoiceKey 侧：pc\\jobs\\*.json + pc\\out\\notes_archive.jsonl，有 text/raw/t（秒）。
  - 你侧（两个来源）：
      1) WorkBuddy：%USERPROFILE%\\.workbuddy\\projects\\*\\*.jsonl 里 role=user 的 <user_query> 正文（毫秒时间戳）；
      2) Hermes 桌面：%USERPROFILE%\\AppData\\Local\\hermes\\state.db 的 messages 表 role=user（秒时间戳，只读打开）。
  - 同一句话：发出的正文与 VoiceKey 的 text 去标点后几乎一样；不一样的地方 = 你手动改的字。
  只读扫描，不改会话文件、不碰任何凭据类文件；结果追加到 pc\\out\\manual_edits.jsonl。
  注意：只能看到「发出去了」的消息；在输入框里改了又没发的，这里抓不到。

用法：
    .venv312\\Scripts\\python.exe manual_edits.py            # 增量扫（记过的消息/配过的录音不重复）
    .venv312\\Scripts\\python.exe manual_edits.py --dry       # 只看匹配结果，不写文件
    .venv312\\Scripts\\python.exe manual_edits.py --hours 24  # 只看最近 24 小时发出的消息
    .venv312\\Scripts\\python.exe manual_edits.py --reset     # 清空状态重扫
"""
import argparse
import datetime
import difflib
import glob
import json
import os
import re
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(HERE, "out")
OUT = os.path.join(OUT_DIR, "manual_edits.jsonl")
STATE = os.path.join(OUT_DIR, "manual_edits_state.json")
WB_PROJECTS = os.path.join(os.path.expanduser("~"), ".workbuddy", "projects")
HERMES_DB = os.path.join(os.path.expanduser("~"), "AppData", "Local", "hermes", "state.db")
ANTIGRAVITY_BRAIN = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity", "brain")

USERQ_RE = re.compile(r"<user_query>(.*?)</user_query>", re.S)
AGY_USER_RE = re.compile(r"<USER_REQUEST>(.*?)</USER_REQUEST>", re.S)
AGY_MENTION_RE = re.compile(r"@\[[^\]]+\]")
BADGE_RE = re.compile(r"@(?:image#\d+|(?:file|dir|url)#\d+):[^\s]+|!\[[^\]]*\]\([^)]*\)")   # 附件徽章不算改字
NORM_RE = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9]")


def norm(s):
    return NORM_RE.sub("", BADGE_RE.sub("", s or "")).lower()


def load_vk():
    """cid -> {cid, t, text, raw, src}；jobs 优先（有 raw），archive 补历史。"""
    recs = {}
    for p in glob.glob(os.path.join(HERE, "jobs", "*.json")):
        try:
            j = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        if not j.get("text"):
            continue
        cid = j.get("clip_id") or os.path.splitext(os.path.basename(p))[0]
        recs[cid] = {"cid": cid, "t": float(j.get("t") or 0),
                     "text": j.get("text") or "", "raw": j.get("raw") or "",
                     "src": "jobs"}
    try:
        for line in open(os.path.join(OUT_DIR, "notes_archive.jsonl"), encoding="utf-8", errors="replace"):
            try:
                j = json.loads(line)
            except Exception:
                continue
            cid = j.get("cid") or ""
            if not cid or cid in recs or not (j.get("text") or ""):
                continue
            recs[cid] = {"cid": cid, "t": float(j.get("t") or 0),
                         "text": j.get("text") or "", "raw": j.get("raw") or "",
                         "src": "archive"}
    except OSError:
        pass
    return sorted(recs.values(), key=lambda r: r["t"])


def iter_user_msgs(min_ts=0.0):
    """产出 (msg_id, ts_sec, text, session_file)。只认带 <user_query> 的 user 消息。"""
    for p in glob.glob(os.path.join(WB_PROJECTS, "*", "*.jsonl")):
        try:
            f = open(p, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with f:
            for line in f:
                if '"role": "user"' not in line and '"role":"user"' not in line:
                    continue
                try:
                    j = json.loads(line)
                except Exception:
                    continue
                if j.get("type") != "message" or j.get("role") != "user":
                    continue
                ts = float(j.get("timestamp") or 0) / 1000.0
                if ts and ts < min_ts:
                    continue
                content = j.get("content")
                blocks = content if isinstance(content, list) else [{"type": "input_text", "text": content or ""}]
                hit = ""
                for b in blocks:
                    if isinstance(b, dict) and b.get("type") in ("input_text", "text"):
                        m = USERQ_RE.search(b.get("text") or "")
                        if m:
                            hit = m.group(1).strip()
                            break
                if hit:
                    yield j.get("id") or ("%s:%d" % (os.path.basename(p), int(ts * 1000))), ts, hit, p


def iter_hermes_msgs(min_ts=0.0):
    """Hermes 桌面 state.db 里 role=user 的消息；只读打开，不写库。"""
    if not os.path.exists(HERMES_DB):
        return
    try:
        con = sqlite3.connect("file:%s?mode=ro" % HERMES_DB.replace("\\", "/"), uri=True, timeout=3)
    except Exception:
        return
    try:
        cur = con.cursor()
        cur.execute("select id, content, timestamp from messages "
                    "where role='user' and content is not null and timestamp >= ? "
                    "order by timestamp", (float(min_ts),))
        for mid, content, ts in cur.fetchall():
            txt = BADGE_RE.sub("", content or "").strip()
            if txt:
                yield "hermes:%s" % mid, float(ts), txt, HERMES_DB
    except Exception:
        pass
    finally:
        try:
            con.close()
        except Exception:
            pass


def iter_antigravity_msgs(min_ts=0.0):
    """Antigravity 桌面端 transcript.jsonl 里 type=USER_INPUT 的消息；只读。"""
    pattern = os.path.join(ANTIGRAVITY_BRAIN, "*", ".system_generated", "logs", "transcript.jsonl")
    for p in glob.glob(pattern):
        conv = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(p))))
        try:
            f = open(p, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with f:
            for line in f:
                if '"USER_INPUT"' not in line:
                    continue
                try:
                    j = json.loads(line)
                except Exception:
                    continue
                if j.get("type") != "USER_INPUT":
                    continue
                ca = str(j.get("created_at") or "").strip()
                if not ca:
                    continue
                try:
                    ts = datetime.datetime.fromisoformat(ca.replace("Z", "+00:00")).timestamp()
                except Exception:
                    continue
                if ts < min_ts:
                    continue
                content = j.get("content") or ""
                m = AGY_USER_RE.search(content)
                raw_txt = m.group(1) if m else content
                txt = AGY_MENTION_RE.sub("", BADGE_RE.sub("", raw_txt)).strip()
                if txt:
                    yield "agy:%s:%s" % (conv, j.get("step_index", "")), ts, txt, p


def diff_pairs(a, b):
    """去标点后的差异：返回 (pairs, ratio)。pairs 里的 [原, 改] / [原, '']删除 / ['', 新]插入。"""
    na, nb = norm(a), norm(b)
    if na == nb:
        return [], 1.0
    sm = difflib.SequenceMatcher(None, na, nb)
    pairs = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        old, new = na[i1:i2], nb[j1:j2]
        if tag == "delete":
            pairs.append([old, ""])
        elif tag == "insert":
            pairs.append(["", new])
        else:
            pairs.append([old, new])
    return pairs, sm.ratio()


def load_state():
    try:
        j = json.load(open(STATE, encoding="utf-8"))
        return set(j.get("seen_msgs") or []), set(j.get("used_vk") or [])
    except Exception:
        return set(), set()


def save_state(seen, used):
    try:
        os.makedirs(OUT_DIR, exist_ok=True)
        tmp = STATE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"seen_msgs": sorted(seen)[-20000:], "used_vk": sorted(used)[-5000:],
                       "updated": time.strftime("%Y-%m-%d %H:%M:%S")}, f, ensure_ascii=False)
        os.replace(tmp, STATE)
    except OSError:
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--window", type=float, default=900.0, help="录音完成后多少秒内发出的消息可以配对（默认 900）")
    ap.add_argument("--threshold", type=float, default=0.55, help="去标点后的相似度门槛（默认 0.55）")
    ap.add_argument("--hours", type=float, default=0.0, help="只扫最近 N 小时发出的消息（0 = 全部未看过的）")
    ap.add_argument("--dry", action="store_true", help="只打印，不写 manual_edits.jsonl / 状态")
    ap.add_argument("--reset", action="store_true", help="清空增量状态重扫")
    args = ap.parse_args()

    seen, used = (set(), set()) if args.reset else load_state()
    vk = load_vk()
    if args.hours > 0:
        min_ts = time.time() - args.hours * 3600
    elif vk:
        min_ts = vk[0]["t"] - args.window      # 更早的消息不可能配到任何录音
    else:
        min_ts = 0.0

    msgs = sorted(
        list(iter_user_msgs(min_ts))
        + list(iter_hermes_msgs(min_ts))
        + list(iter_antigravity_msgs(min_ts)),
        key=lambda x: x[1],
    )
    edits = 0
    matched = 0
    new_msgs = 0
    wrote = []
    for mid, ts, text, src_file in msgs:
        if mid in seen:
            continue
        new_msgs += 1
        cand = [r for r in vk if r["cid"] not in used and -5.0 <= (ts - r["t"]) <= args.window]
        if not cand:
            continue
        best, best_pairs, best_ratio = None, [], 0.0
        for r in cand:
            pairs, ratio = diff_pairs(r["text"], text)
            if ratio > best_ratio:
                best, best_pairs, best_ratio = r, pairs, ratio
        if best is None or best_ratio < args.threshold:
            continue
        matched += 1
        used.add(best["cid"])
        seen.add(mid)
        if not best_pairs:
            continue          # 一字未改，配对成功但不用记
        edits += 1
        rec = {"t": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)),
               "msg_ts": ts, "session": src_file, "msg_id": mid,
               "vk_cid": best["cid"], "vk_t": best["t"], "vk_src": best["src"],
               "ratio": round(best_ratio, 3),
               "vk_text": best["text"], "vk_raw": best["raw"], "sent": text,
               "pairs": [[x[:40], y[:40]] for x, y in best_pairs]}
        wrote.append(rec)

    if wrote and not args.dry:
        os.makedirs(OUT_DIR, exist_ok=True)
        with open(OUT, "a", encoding="utf-8") as f:
            for r in wrote:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    if not args.dry:
        save_state(seen, used)

    print("新看消息 %d 条，配对成功 %d 条，其中被手动改字 %d 条%s"
          % (new_msgs, matched, edits, "（dry，未写入）" if args.dry else ""))
    for r in wrote:
        ps = "；".join(("%s→%s" % (a, b)) if (a and b) else (("删「%s」" % a) if a else ("增「%s」" % b))
                      for a, b in r["pairs"])
        print("  %s  %s  (%.2f)\n    你的原文: %s\n    改后发出: %s\n    差异: %s"
              % (r["t"], r["vk_cid"], r["ratio"], r["vk_text"], r["sent"], ps))
    if wrote and not args.dry:
        print("已追加到 %s" % OUT)


if __name__ == "__main__":
    main()
