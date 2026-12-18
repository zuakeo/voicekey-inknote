"""把领域术语并入 SayIt 生效的热词集合。

下面的词表是**示例**，请在部署前替换成你自己行业里容易被语音识别听错的说法：
左边写正确写法，被写入热词；注释里写你在实际转写结果里见过的误听形态。
"""
import json
import sqlite3
import time

DB = "C:/Users/user/AppData/Local/com.sayit.app/sayit.db"

# 示例词组 A：偏技术的说法（左为正确写法，注释是常见误听）
TERMS_CORE = [
    "关键词",      # 关建词
    "标点符号",    # 标点付号
    "转写",        # 转些
    "校对",        # 较对
    "时间戳",      # 时间搓
    "本地化",      # 本地话
    "配置文件",    # 配知文件
    "接口",        # 借口
    "日志",        # 日制
    "备份",        # 备分
]

# 示例词组 B：偏办公的说法
TERMS_EXTRA = [
    "会议纪要",    # 会议既要
    "待办事项",    # 代办事项
    "汇报材料",    # 汇保材料
    "审批",        # 神批
    "通知",
    "截止日期",    # 结止日期
    "联系人",
    "进度",
    "交付",
    "确认",        # 确任
]


def main():
    c = sqlite3.connect(DB, timeout=30)
    cur = c.cursor()

    def get(k):
        r = cur.execute(
            "select value_json from app_settings where key=?", (k,)).fetchone()
        return json.loads(r[0]) if r else None

    def put(k, val):
        cur.execute(
            "update app_settings set value_json=?, updated_at=? where key=?",
            (json.dumps(val, ensure_ascii=False), int(time.time() * 1000), k))
        if cur.rowcount == 0:
            cur.execute(
                "insert into app_settings(key,value_json,updated_at) values(?,?,?)",
                (k, json.dumps(val, ensure_ascii=False), int(time.time() * 1000)))

    words = get("builtinSetWords") or {}
    active = get("builtinSetActive") or {}
    before = list(words.get("ai") or [])

    merged = list(before)
    added = []
    for w in TERMS_CORE + TERMS_EXTRA:
        if w not in merged:
            merged.append(w)
            added.append(w)

    words["ai"] = merged
    put("builtinSetWords", words)
    active["ai"] = True
    put("builtinSetActive", active)
    c.commit()

    print("原词数: %d" % len(before))
    print("新增  : %d 个" % len(added))
    print("现词数: %d / 1000" % len(merged))
    print()
    print("新增词:", "、".join(added))
    print()
    print("全部词:", "、".join(merged))
    print()
    print("总字符数: %d" % sum(len(w) for w in merged))
    c.close()


if __name__ == "__main__":
    main()
