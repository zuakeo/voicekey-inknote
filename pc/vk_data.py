# -*- coding: utf-8 -*-
"""只读 pc\\jobs\\*.json，给悬浮球提供记录列表。

不写 jobs、不改 inkvoice.py、不碰剪贴板。7 天滚动由 inkvoice 那边管，
这边只做展示。
"""
import datetime
import glob
import json
import os
import re

BASE = os.path.dirname(os.path.abspath(__file__))
JOBS = os.path.join(BASE, "jobs")
TIME_RE = re.compile(r"(?:rec|vk)_(\d{8})_(\d{6})")

TAG_LIVE = ("实时", "#1A3B2F", "#74D6B2")
TAG_OFF = ("离线", "#3C2F17", "#EABE74")
TAG_MISS = ("没粘上", "#3E2418", "#F0A868")


def fmt_time(ts):
    """一律用日期：12-01 10:41；跨年的带上年份 2025-12-28 09:15。"""
    if not ts:
        return "--:--"
    d = datetime.datetime.fromtimestamp(ts)
    if d.year == datetime.date.today().year:
        return d.strftime("%m-%d %H:%M")
    return d.strftime("%Y-%m-%d %H:%M")


_TOTAL = [0]


def total():
    """jobs 里实际有多少条（不受显示上限影响）。"""
    return _TOTAL[0]


def load(limit=200):
    """按时间倒序返回记录。字段：text / ts / when / tag / tag_bg / tag_fg。"""
    items = []
    for p in glob.glob(os.path.join(JOBS, "*.json")):
        try:
            with open(p, encoding="utf-8") as f:
                st = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(st, dict):
            continue
        text = (st.get("text") or "").strip()
        if not text:
            continue
        cid = os.path.splitext(os.path.basename(p))[0]
        ts = float(st.get("t") or 0)
        m = TIME_RE.search(cid)
        if m:
            try:
                ts = datetime.datetime.strptime(
                    m.group(1) + m.group(2), "%Y%m%d%H%M%S").timestamp()
            except ValueError:
                pass
        paste = st.get("paste_state") or ""
        offline = cid.startswith("vk_")
        # 「没粘上」这个状态是自动打字时代留下的，现在只复制到剪贴板，不再区分
        tag = TAG_OFF if (offline and not paste) else TAG_LIVE
        items.append({
            "text": text,
            "ts": ts,
            "when": fmt_time(ts),
            "tag": tag[0],
            "tag_bg": tag[1],
            "tag_fg": tag[2],
            "pending": paste == "NEEDS_REVIEW",
        })
    items.sort(key=lambda r: r["ts"], reverse=True)
    _TOTAL[0] = len(items)     # 截断前的真实条数，给面板顶部的计数用
    return items[:limit]


def counts(items):
    return len(items), sum(1 for i in items if i["pending"])
