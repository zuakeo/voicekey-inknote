"""让 SayIt 直连 DeepSeek ASR：把 apiUrl 指向 /v1/tools/asr，用 query 吸收掉
SayIt 自动追加的 /audio/transcriptions。"""
import json
import sqlite3
import sys
import time

DB = "C:/Users/user/AppData/Local/com.sayit.app/sayit.db"
CRED = "D:/proj/voicekey/pc/ds_cred.json"
PID = "asr_mwjndv0s_1hwvxm"          # db 里已有的 DeepSeek 档案
BASE = "https://api.deepseek.com/v1/tools/asr?x="


def main():
    import dscred
    tok = dscred.token()
    c = sqlite3.connect(DB, timeout=30)
    cur = c.cursor()

    def get(k):
        r = cur.execute(
            "select value_json from app_settings where key=?", (k,)).fetchone()
        return json.loads(r[0]) if r else None

    def put(k, val):
        cur.execute("update app_settings set value_json=?, updated_at=? where key=?",
                    (json.dumps(val, ensure_ascii=False),
                     int(time.time() * 1000), k))
        if cur.rowcount == 0:
            cur.execute("insert into app_settings(key,value_json,updated_at) "
                        "values(?,?,?)",
                        (k, json.dumps(val, ensure_ascii=False),
                         int(time.time() * 1000)))

    profiles = get("cloudAsr.profiles") or []
    hit = False
    for p in profiles:
        if p.get("id") == PID:
            p.update({"apiUrl": BASE, "apiKey": tok, "name": "DeepSeek 直连",
                      "provider": "openai_compat", "protocol": "transcriptions",
                      "model": "whisper-1", "check": None})
            hit = True
            break
    if not hit:
        profiles.append({"id": PID, "name": "DeepSeek 直连", "provider": "openai_compat",
                         "apiUrl": BASE, "apiKey": tok, "protocol": "transcriptions",
                         "model": "whisper-1", "appId": "", "otherKey": "",
                         "console": "new", "omniPrompt": "", "workspaceId": "",
                         "check": None})

    old = get("cloudAsr.activeProfileId")
    put("cloudAsr.profiles", profiles)
    put("cloudAsr.activeProfileId", PID)
    put("cloudAsr.provider", "openai_compat")
    put("cloudAsr.model", "whisper-1")
    put("cloudAsr.apiKey", tok)
    put("cloudAsr.baseUrl", BASE)
    put("cloudAsr.protocol", "transcriptions")
    c.commit()

    print("原识别档案:", old)
    print("已切到    :", PID, "DeepSeek 直连")
    print("地址      :", BASE)
    print("协议      : transcriptions（强制，不自动探测）")
    print()
    print("SayIt 实际会请求:")
    print("  " + BASE + "/audio/transcriptions")
    c.close()


if __name__ == "__main__":
    main()
