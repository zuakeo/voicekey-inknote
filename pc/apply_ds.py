"""把 SayIt 的「AI 整理润色」改成直连 DeepSeek。只动 cloudAi 一组键，不碰 ASR。"""
import json
import sqlite3
import sys

DB = "C:/Users/user/AppData/Local/com.sayit.app/sayit.db"
CRED = "D:/proj/voicekey/pc/ds_cred.json"

PID = "p-ds-chat"
URL = "https://api.deepseek.com/v1"
MODEL = "deepseek-chat"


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
        cur.execute(
            "update app_settings set value_json=?, updated_at=? where key=?",
            (json.dumps(val, ensure_ascii=False), 4860000000000, k))
        if cur.rowcount == 0:
            cur.execute(
                "insert into app_settings(key,value_json,updated_at) values(?,?,?)",
                (k, json.dumps(val, ensure_ascii=False), 4860000000000))

    profiles = get("cloudAi.profiles") or []
    entry = {
        "id": PID,
        "provider": "openai_compat",
        "apiUrl": URL,
        "apiKey": tok,
        "model": MODEL,
        "name": "DeepSeek",
    }
    found = False
    for i, p in enumerate(profiles):
        if p.get("id") == PID:
            profiles[i] = dict(p, **entry)
            found = True
            break
    if not found:
        profiles.append(entry)

    before = get("cloudAi.activeProfileId")
    put("cloudAi.profiles", profiles)
    put("cloudAi.activeProfileId", PID)
    put("cloudAi.provider", "openai_compat")
    put("cloudAi.apiUrl", URL)
    put("cloudAi.apiKey", tok)
    put("cloudAi.model", MODEL)
    put("contextSelectionAiProfileId", PID)
    c.commit()

    print("原激活档案:", before)
    print("已切到:", PID, "|", MODEL, "|", URL)
    print("profiles 共", len(profiles), "个:", [p.get("id") for p in profiles])
    print("凭据写入长度:", len(tok))
    c.close()


if __name__ == "__main__":
    main()
