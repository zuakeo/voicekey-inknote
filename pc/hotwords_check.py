# -*- coding: utf-8 -*-
"""热词表体检：加词之前先跑这个，别靠手算，也别等按键 400 了才知道。

用法（在 pc 目录下）：
    .venv312\\Scripts\\python.exe hotwords_check.py
    .venv312\\Scripts\\python.exe hotwords_check.py +3     # 预估「再加 3 个三字人名」

2026-12-10 建。起因：12-08 热词到 354 字，Groq 直接 400，整条转写失败，
而用户看到的现象只是「语音键又坏了」；再加老装填逻辑一超限先丢人名。
现在按 must / normal / drop 分档，这个脚本把三档字数和余量摊开给你看。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__)) or "."
sys.path.insert(0, HERE)

import asr_cloud as a  # noqa: E402


def main():
    extra = 0
    if len(sys.argv) > 1:
        try:
            extra = int(sys.argv[1].lstrip("+"))
        except ValueError:
            print("参数只支持 +N（预估再加 N 个三字人名）")
            return 1

    prompt = a.prompt_text()
    limit = a.MAX_PROMPT_CHARS
    print("prompt 长度：%d / 上限 %d，余量 %d 字" % (len(prompt), limit, limit - len(prompt)))

    # 三档明细：直接吃 asr_cloud 的合并结果，不再自己写一套（两边各写必然漂）
    stat = {"must": [0, 0], "normal": [0, 0], "drop": [0, 0], "off": [0, 0]}
    tier_of, words_all = {}, []
    for w, t in a._merged_words():
        k = w.lower()
        tier_of[k] = t
        stat[t][0] += 1
        stat[t][1] += len(w) + 1        # 含顿号
        if t != "off":                  # off 档只进 polish 词典，不参与 prompt 装填
            words_all.append(w)
    for t in ("must", "normal", "drop"):
        n, c = stat[t]
        print("  %-6s %2d 词，占 %3d 字" % (t, n, c))
    if stat["off"][0]:
        print("  %-6s %2d 词（只进 polish 词典，不占 prompt）" % ("off", stat["off"][0]))

    # 实际进了 prompt 的（拼接顺序 drop -> normal -> must）
    got = prompt.split("常用词：", 1)[1].rstrip("。").split("、")
    got_l = {w.lower() for w in got}
    lost = [w for w in words_all if w.lower() not in got_l]
    if lost:
        by_t = {}
        for w in lost:
            by_t.setdefault(tier_of.get(w, "normal"), []).append(w)
        for t in ("must", "normal", "drop"):
            if t in by_t:
                flag = "🔴 要紧" if t == "must" else ("⚠️ 该减词了" if t == "normal" else "· 正常缓冲")
                print("\n被挤掉 [%s] %d 个 %s：%s" % (t, len(by_t[t]), flag, "、".join(by_t[t])))
    else:
        print("\n✅ 全量都进了 prompt，没有词被挤掉")

    if extra:
        # 每个三字人名 = 3 字 + 1 顿号
        need = extra * 4
        room = sum(stat[t][1] for t in ("normal", "drop"))
        print("\n预估：再加 %d 个三字人名需要 %d 字，normal+drop 只占 %d 字，"
              % (extra, need, room))
        print("      %s" % ("够，会先挤掉 drop 档" if need <= room else "不够，会开始丢 normal 里的业务词"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
