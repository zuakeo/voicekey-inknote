"""翻 SayIt 全部历史记录，找系统性问题。只读。"""
import json
import sqlite3
from collections import Counter

DB = "C:/Users/user/AppData/Local/com.sayit.app/sayit.db"

# 领域词示例：换成你自己常用的词，用来判断 ASR 是否听对
KEY_TERMS = ["关键词", "标点符号", "转写", "校对", "时间戳", "本地化",
             "配置文件", "接口", "日志", "备份", "会议纪要", "待办事项"]
# 典型错词（语音识别常见误听）
BAD_WORDS = ["关建词", "标点付号", "转些", "较对", "时间搓", "本地话",
             "配知文件", "借口", "日制", "备分"]


def main():
    c = sqlite3.connect("file:" + DB + "?mode=ro", uri=True)
    rows = c.execute(
        "select id,timestamp,duration_sec,char_count,is_empty,raw_json "
        "from history_records order by timestamp").fetchall()

    recs = []
    for rid, ts, dur, chars, empty, rj in rows:
        d = json.loads(rj) if rj else {}
        rec = dict(d)
        rec.update({"rid": rid, "ts": ts, "dur": dur or 0,
                    "chars": chars or 0, "empty": empty})
        recs.append(rec)

    print("=== 总览 ===")
    tot_dur = sum(r["dur"] for r in recs)
    print("条数 %d ｜ 总时长 %.1f 分钟 ｜ 总字数 %d"
          % (len(recs), tot_dur / 60, sum(r["chars"] for r in recs)))
    print()

    print("=== AI 整理状态 ===")
    for k, v in Counter(r.get("aiStatus") or "(无)" for r in recs).most_common():
        print("  %-10s %d" % (k, v))
    print()

    print("=== 识别后端 ===")
    for k, v in Counter(r.get("asrProvider") or "(无)" for r in recs).most_common():
        print("  %-24s %d" % (k, v))
    print()

    print("=== 整理模型 ===")
    for k, v in Counter("%s / %s" % (r.get("aiProvider"), r.get("aiModel"))
                        for r in recs).most_common():
        print("  %-34s %d" % (k, v))
    print()

    print("=== 预设 ===")
    for k, v in Counter(r.get("promptPresetName") or "(无)" for r in recs).most_common():
        print("  %-20s %d" % (k, v))
    print()

    # 平均延迟
    asr_ms = [r["asrMs"] for r in recs if r.get("asrMs")]
    llm_ms = [r["llmMs"] for r in recs if r.get("llmMs")]
    if asr_ms:
        print("识别延迟：均 %.0fms ｜ 最慢 %dms ｜ 最快 %dms"
              % (sum(asr_ms) / len(asr_ms), max(asr_ms), min(asr_ms)))
    if llm_ms:
        print("整理延迟：均 %.0fms ｜ 最慢 %dms ｜ 最快 %dms"
              % (sum(llm_ms) / len(llm_ms), max(llm_ms), min(llm_ms)))
    print()

    print("=== 错词出现次数（ASR 原文）===")
    bad = Counter()
    for r in recs:
        t = r.get("asrText") or ""
        for w in BAD_WORDS:
            if w in t:
                bad[w] += 1
    for w, n in bad.most_common():
        print("  %-8s %d 次" % (w, n))
    print()

    print("=== AI 整理后仍然残留的错词 ===")
    left = Counter()
    for r in recs:
        t = r.get("llmText") or ""
        for w in BAD_WORDS:
            if w in t:
                left[w] += 1
    if left:
        for w, n in left.most_common():
            print("  %-8s %d 次" % (w, n))
    else:
        print("  （无）")
    print()

    print("=== ASR 原文 → AI 整理，逐条（有改动的）===")
    n = 0
    for r in recs:
        a = (r.get("asrText") or "").strip()
        b = (r.get("llmText") or "").strip()
        if not a or a == b:
            continue
        n += 1
        print("-- %s  %s  ai=%s" % (
            r["id"], r.get("promptPresetName"), r.get("aiStatus")))
        print("  原: %s" % a)
        print("  整: %s" % b)
    print("（共 %d 条有改动）" % n)


if __name__ == "__main__":
    main()
