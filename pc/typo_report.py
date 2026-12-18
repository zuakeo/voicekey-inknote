# -*- coding: utf-8 -*-
"""错字纠错统计：读 out\\typo_stats.jsonl，按「原词 → 改词」累计频次排行。

用法：
    .venv312\\Scripts\\python.exe typo_report.py          # 看 Top 30
    .venv312\\Scripts\\python.exe typo_report.py 100      # 看 Top 100

数据来源：inkvoice.transcribe_ex 在 terms 纠错 / AI 整理 / 标点规范三步里，
凡有非标点替换就写一条记录（只记改动碎片，不记整句）。
高频但词表里没有的错写，按报告补进 terms.py 的 CN_FIX（同音错字）或 hotwords.txt（must 级人名）。
"""
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "out", "typo_stats.jsonl")


def main():
    topn = 30
    if len(sys.argv) > 1:
        try:
            topn = max(1, int(sys.argv[1]))
        except ValueError:
            pass
    if not os.path.exists(LOG):
        print("还没有纠错记录：%s" % LOG)
        return
    cnt = collections.Counter()
    stages = collections.defaultdict(collections.Counter)
    recs = 0
    for line in open(LOG, encoding="utf-8", errors="replace"):
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except ValueError:
            continue
        recs += 1
        for p in r.get("pairs") or []:
            if len(p) == 2 and p[0] != p[1]:
                key = (p[0], p[1])
                cnt[key] += 1
                stages[key][r.get("stage") or "?"] += 1
    print("纠错记录 %d 条，去重后改动 %d 种" % (recs, len(cnt)))
    for (a, b), n in cnt.most_common(topn):
        st = ",".join("%s×%d" % (k, v) for k, v in stages[(a, b)].most_common())
        print("%4d  %s → %s   [%s]" % (n, a, b, st))


if __name__ == "__main__":
    main()
