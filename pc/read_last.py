import json
import sqlite3

DB = r"C:\Users\user\AppData\Local\com.sayit.app\sayit.db"
con = sqlite3.connect("file:%s?mode=ro" % DB, uri=True)
cur = con.cursor()
rows = cur.execute(
    "SELECT timestamp, duration_sec, char_count, raw_json FROM history_records "
    "ORDER BY timestamp DESC LIMIT 3").fetchall()

for ts, dur, cc, blob in rows:
    print("=" * 60)
    print("时间戳", ts, " 时长 %.1fs" % (dur or 0), " 字数", cc)
    if not blob:
        print("  (无数据)")
        continue
    try:
        obj = json.loads(blob)
    except Exception as e:
        print("  解析失败", e)
        continue
    for k, v in obj.items():
        if isinstance(v, str) and 4 < len(v) < 400:
            print("  [%s] %s" % (k, v))
