"""从 SayIt 配置里取出那个 DeepSeek 档案的凭据，落到本地文件，不打印内容。"""
import json
import sqlite3

DB = "C:/Users/user/AppData/Local/com.sayit.app/sayit.db"
OUT = "D:/proj/voicekey/pc/ds_cred.json"


def main():
    c = sqlite3.connect("file:" + DB + "?mode=ro", uri=True)
    row = c.execute(
        "select value_json from app_settings where key='cloudAsr.profiles'").fetchone()
    profiles = json.loads(row[0])
    pick = None
    for p in profiles:
        url = (p.get("apiUrl") or "")
        if "deepseek" in url.lower() or p.get("name", "").lower() == "deepseek":
            pick = p
            break
    if not pick:
        print("没找到 DeepSeek 档案")
        return
    tok = pick.get("apiKey") or ""
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"token": tok, "base": pick.get("apiUrl"),
                   "model": pick.get("model")}, f, ensure_ascii=False)
    print("档案名:", pick.get("name"))
    print("地址:", pick.get("apiUrl"))
    print("模型:", pick.get("model"))
    print("凭据长度:", len(tok), "前缀:", tok[:3] + "***" if tok else "(空)")
    print("已写入:", OUT)


if __name__ == "__main__":
    main()
