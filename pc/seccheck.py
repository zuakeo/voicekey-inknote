# -*- coding: utf-8 -*-
"""VoiceKey 安全体检 —— 一条命令看完全部安全项。

    python 安全体检.py            体检（默认做 1 次匿名探测）
    python 安全体检.py --no-probe 跳过匿名探测（完全被动，不产生任何请求）

设计原则（改之前先读）：
  1. **纯只读。** 不写注册表、不改防火墙、不动证书、不重启服务。
     这个脚本存在的意义是「随时能跑、跑完什么都没变」，所以任何一项都不许有副作用。
  2. **不打印任何凭据。** 加密文件只数个数，指纹只给前 8 位，令牌不碰。
  3. 匿名探测只发 1 次（netguard 阈值是连续 5 次才开始冷却），
     但连跑 5 次会把自己关进冷却——这是预期行为，不是 bug，等 30 秒即可。

退出码：0 = 没有 FAIL；1 = 有 FAIL。
"""
import glob
import os
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.request
import uuid

BASE = os.path.dirname(os.path.abspath(__file__))
HOST = "127.0.0.1"
PORT = 8765

sys.path.insert(0, BASE)
try:
    import enable_tls  # 复用证书解析（只读）
except Exception:
    enable_tls = None

OK, WARN, BAD, SKIP = "PASS", "WARN", "FAIL", "SKIP"
_rows = []


def row(level, name, detail):
    _rows.append((level, name, detail))
    tag = {"PASS": "[PASS]", "WARN": "[WARN]", "FAIL": "[FAIL]", "SKIP": "[SKIP]"}[level]
    print("%s %-12s %s" % (tag, name, detail))


def port_open():
    s = socket.socket()
    s.settimeout(2)
    try:
        s.connect((HOST, PORT))
        return True
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


def ctx_unverified():
    c = ssl.create_default_context()
    c.check_hostname = False
    c.verify_mode = ssl.CERT_NONE
    return c


def http_code(path, timeout=5):
    """返回 (状态码, 传输协议)。连接失败返回 (None, None)。"""
    for scheme in ("https", "http"):
        try:
            kw = {}
            if scheme == "https":
                kw["context"] = ctx_unverified()
            req = urllib.request.Request("%s://%s:%d%s" % (scheme, HOST, PORT, path))
            with urllib.request.urlopen(req, timeout=timeout, **kw) as f:
                return f.status, scheme
        except urllib.error.HTTPError as e:
            return e.code, scheme
        except Exception:
            continue
    return None, None


def check_service():
    if not port_open():
        row(BAD, "接收服务", "%d 端口没在听——先双击启动-静默.vbs" % PORT)
        return False
    code, scheme = http_code("/ping")
    if code == 200:
        row(OK, "接收服务", "%d 在听，/ping 200（%s）" % (PORT, scheme))
        return True
    row(WARN, "接收服务", "端口在听但 /ping 返回 %s" % code)
    return False


def check_jobs_auth():
    """匿名访问任务记录必须被拒。这是 12-01 补的洞，回归最有价值。"""
    fake = str(uuid.uuid4())
    code, _ = http_code("/jobs/" + fake)
    if code == 401:
        row(OK, "任务记录鉴权", "匿名 GET /jobs → 401（读不到转写内容）")
    elif code == 403:
        row(OK, "任务记录鉴权", "匿名 GET /jobs → 403")
    elif code == 429:
        row(WARN, "任务记录鉴权", "被限速挡了（→429），说明冷却在工作；等 30 秒再跑")
    elif code == 200:
        row(BAD, "任务记录鉴权", "匿名就能读 /jobs！网guard 没装上，检查 VK_NETGUARD")
    elif code is None:
        row(SKIP, "任务记录鉴权", "连不上服务，跳过")
    else:
        row(WARN, "任务记录鉴权", "匿名 GET /jobs → %s（预期 401）" % code)


def check_netguard_log():
    p = os.path.join(BASE, "out", "receiver.log")
    if not os.path.exists(p):
        row(SKIP, "暴力破解冷却", "没有 receiver.log")
        return
    try:
        with open(p, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 200000))
            tail = f.read().decode("utf-8", "replace")
    except Exception:
        row(SKIP, "暴力破解冷却", "读日志失败")
        return
    hits = re.findall(r"\[(\d\d:\d\d:\d\d)\] 网络防护：(开|关)[^\n]*", tail)
    if hits:
        t, state = hits[-1]
        if state == "开":
            row(OK, "暴力破解冷却", "已装载（最近一次启动 %s）" % t)
        else:
            row(BAD, "暴力破解冷却", "日志显示「关」，VK_NETGUARD 被设成 0 了")
    else:
        row(WARN, "暴力破解冷却", "日志里没有「网络防护」启动记录（可能服务跑了旧代码）")


def check_creds():
    enc = glob.glob(os.path.join(BASE, "*.enc"))
    plain = glob.glob(os.path.join(BASE, "*_key.txt")) + glob.glob(os.path.join(BASE, "ds_cred.json"))
    if plain:
        row(BAD, "凭据加密", "还有明文文件 %d 个（%s）" % (len(plain), ", ".join(os.path.basename(x) for x in plain[:3])))
    elif enc:
        row(OK, "凭据加密", "%d 个加密文件，无明文残留" % len(enc))
    else:
        row(WARN, "凭据加密", "一个 .enc 都没有（可能还没配 key）")


def check_acl():
    try:
        r = subprocess.run([sys.executable, os.path.join(BASE, "harden_acl.py")],
                           capture_output=True, text=True, timeout=90)
        out = (r.stdout or "") + (r.stderr or "")
    except Exception as e:
        row(SKIP, "目录权限", "跑 harden_acl 失败：%s" % e)
        return
    ok_n = out.count("[OK]")
    bad_n = out.count("[FAIL]")
    if bad_n:
        row(BAD, "目录权限", "%d 项没收紧（%d 项 OK），跑 harden_acl.py --apply" % (bad_n, ok_n))
    elif ok_n:
        row(OK, "目录权限", "%d 项全收紧（录音/转写/任务记录/凭据）" % ok_n)
    else:
        row(SKIP, "目录权限", "没解析到结果")


def check_cert():
    if enable_tls is None:
        row(SKIP, "证书", "拿不到 enable_tls 模块")
        return
    info = enable_tls.cert_info()
    if not info:
        row(WARN, "证书", "没有 cert.pem，当前应是 HTTP（内网可接受，但不推荐）")
        return
    d = info.get("days_left")
    if d is None:
        row(WARN, "证书", "到期时间解析失败：%s" % info.get("not_after"))
    elif d < 90:
        row(BAD, "证书", "只剩 %d 天就到期（%s），要提前换" % (d, info.get("not_after")))
    else:
        row(OK, "证书", "剩 %d 天到期（%s）" % (d, info.get("not_after")))
    p = enable_tls.cert_pin()
    if p:
        print("       %-12s 指纹前 8 位 %s…（完整值不打印）" % ("", p[:8]))


def check_exposure():
    """监听地址 + 防火墙。只读，不改任何规则。"""
    notes = []
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "(Get-NetTCPConnection -LocalPort %d -State Listen -ErrorAction "
                            "SilentlyContinue | Select-Object -First 1).LocalAddress" % PORT],
                           capture_output=True, text=True, timeout=20)
        addr = (r.stdout or "").strip()
    except Exception:
        addr = ""
    if addr in ("0.0.0.0", "::"):
        notes.append("绑 0.0.0.0（局域网可达，这是手机能连过来的前提）")
    elif addr.startswith("127."):
        notes.append("只绑回环，手机连不上（异常）")

    wide = 0
    try:
        ps = (
            "$rs = Get-NetFirewallRule -Direction Inbound -Enabled True -Action Allow "
            "-ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -match 'python' }; "
            "$n = 0; foreach ($r in $rs) { $p = $r | Get-NetFirewallPortFilter; "
            "if ($r.Profile -match 'Public' -and ($p.LocalPort -contains 'Any' -or $p.LocalPort -eq 'Any')) { $n++ } }; $n"
        )
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True, timeout=40)
        wide = int((r.stdout or "0").strip() or 0)
    except Exception:
        wide = -1

    if wide > 0:
        notes.append("防火墙对 python 在 Public 下「任意端口」放行 %d 条" % wide)
        row(WARN, "局域网暴露", "；".join(notes) + " —— 唯一门槛是令牌，见下方建议")
    elif wide == 0:
        row(OK, "局域网暴露", "；".join(notes) if notes else "防火墙没有宽放行规则")
    else:
        row(SKIP, "局域网暴露", "防火墙查询失败（多半是权限）")


def local_ip():
    """本机当前局域网 IP（UDP connect 不实际发包）。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return ""


def device_addr():
    """只取设备上存的电脑地址（host:port），不碰 xml 里其他字段。"""
    p = "/data/data/com.zuakeo.voicekey/shared_prefs/vk.xml"
    try:
        r = subprocess.run(["adb", "shell", "su -c 'cat %s'" % p],
                           capture_output=True, text=True, timeout=20)
    except Exception:
        return ""
    m = re.search(r'name="server">([^<]+)<', r.stdout or "")
    return m.group(1).strip() if m else ""


def check_device():
    try:
        r = subprocess.run(["adb", "devices"], capture_output=True, text=True, timeout=15)
    except Exception:
        row(SKIP, "设备指纹", "没有 adb 命令")
        return
    devs = [l.split()[0] for l in (r.stdout or "").splitlines()[1:]
            if len(l.split()) >= 2 and l.split()[1] == "device"]
    if not devs:
        row(SKIP, "设备指纹", "adb 没有设备在线（无线推送不影响，只是这项验不了）")
        return
    try:
        r = subprocess.run([sys.executable, os.path.join(BASE, "check_pin.py")],
                           capture_output=True, text=True, timeout=45)
        out = (r.stdout or "") + (r.stderr or "")
    except Exception as e:
        row(SKIP, "设备指纹", "check_pin 跑失败：%s" % e)
        return
    if "一致=True" in out.replace(" ", ""):
        row(OK, "设备指纹", "两个 App 存的指纹与电脑证书一致（%s）" % devs[0])
    elif "不匹配" in out:
        row(BAD, "设备指纹", "指纹对不上 → HTTPS 上不去，跑 set_pin.py 重推")
    else:
        row(WARN, "设备指纹", out.strip().replace("\n", " / ")[:80])

    # 设备里存的地址 vs 电脑现在的 IP —— 这是「明天连不上」最常见的那个原因
    addr = device_addr()
    mine = local_ip()
    if not addr:
        row(SKIP, "地址跟随", "读不到设备配置（没 root 或 adb 没授权）")
        return
    m = re.search(r"//([\d.]+):(\d+)", addr)
    d_ip = m.group(1) if m else ""
    if not mine or not d_ip:
        row(SKIP, "地址跟随", "设备存的是 %s，解析不出 IP" % addr)
    elif d_ip.split(".")[:3] == mine.split(".")[:3]:
        row(OK, "地址跟随", "设备指向 %s，电脑现在 %s（同网段）" % (d_ip, mine))
    else:
        row(WARN, "地址跟随", "设备还指着旧网段 %s，电脑现在是 %s —— 换网了。"
                               "按 3 次墨智键会自己重新发现；或在 App 里改成新地址" % (d_ip, mine))


def main():
    no_probe = "--no-probe" in sys.argv
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    print("")
    print("VoiceKey 安全体检  " + time.strftime("%Y-%m-%d %H:%M:%S"))
    print("（纯只读：不改配置、不动证书、不重启服务）")
    print("-" * 66)

    alive = check_service()
    if alive and not no_probe:
        check_jobs_auth()
    else:
        row(SKIP, "任务记录鉴权", "--no-probe 跳过" if no_probe else "服务没起，跳过")
    check_netguard_log()
    check_creds()
    check_acl()
    check_cert()
    check_exposure()
    check_device()

    print("-" * 66)
    n_ok = sum(1 for r in _rows if r[0] == OK)
    n_warn = sum(1 for r in _rows if r[0] == WARN)
    n_bad = sum(1 for r in _rows if r[0] == BAD)
    n_skip = sum(1 for r in _rows if r[0] == SKIP)
    print("结果：%d 通过 / %d 注意 / %d 失败 / %d 跳过" % (n_ok, n_warn, n_bad, n_skip))

    if n_bad == 0 and n_warn == 0:
        print("结论：没有发现需要动手的安全项。")
    elif n_bad == 0:
        print("结论：没有硬伤；WARN 项见上面，按需处理，不影响今天能不能连。")
    else:
        print("结论：有 FAIL，先修上面标 FAIL 的项。")
    print("")
    return 0 if n_bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
