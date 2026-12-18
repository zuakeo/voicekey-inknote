# -*- coding: utf-8 -*-
"""电脑 IP 变了，自动把设备端存的地址改过来。

背景：设备端 prefs 里硬存着 `https://<电脑IP>:8765`。电脑一换网络（家里 WiFi →
手机热点、热点重开），IP 就变，设备还照旧地址推 → 用户按语音键「没反应」。
例如电脑从 <旧IP> 换到 <新IP> 后设备还照旧地址推。

做法：
  1. 取本机所有非回环、非 169.254 的 IPv4；
  2. 用 adb 读设备端 voicekey 的 server，IP 已在列表里就什么都不做（绝大多数时候）；
  3. 不一致 → 从候选里挑一个 8765 能连上的，调 set_pc_addr.py 改写；
  4. voicekey 是常驻服务，改了 prefs 要重启才读，所以 force-stop + am start。

没插 adb / 设备没连 → 静默退出，绝不报错打断 supervisor。
日志：out/addr_sync.log
"""
import datetime
import os
import re
import ssl
import subprocess
import sys
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(BASE, ".venv312", "Scripts", "python.exe")
LOG = os.path.join(BASE, "out", "addr_sync.log")
PORT = 8765
PKG = "com.zuakeo.voicekey"
PREFS = "/data/data/%s/shared_prefs/vk.xml" % PKG
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # 2026-12-15：切网时不许再弹 PowerShell 窗


def log(msg):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    line = "%s %s" % (datetime.datetime.now().strftime("%m-%d %H:%M:%S"), msg)
    try:
        if os.path.exists(LOG) and os.path.getsize(LOG) > 256 * 1024:
            os.replace(LOG, LOG + ".1")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def local_ips():
    """取本机 IPv4。只输出 IP 字符串，避免中文编码问题。"""
    cmd = ("Get-NetIPAddress -AddressFamily IPv4 | "
           "Where-Object {$_.IPAddress -ne '127.0.0.1'} | "
           "ForEach-Object { $_.IPAddress }")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                           capture_output=True, text=True, timeout=15,
                           stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
        ips = re.findall(r"\d+\.\d+\.\d+\.\d+", r.stdout or "")
    except Exception:
        ips = []
    if not ips:  # 兜底：默认出口 IP
        try:
            import socket
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(1)
            s.connect(("8.8.8.8", 53))
            ips = [s.getsockname()[0]]
            s.close()
        except OSError:
            pass
    return [ip for ip in dict.fromkeys(ips) if not ip.startswith("169.254.")]


def adb_su(inner):
    try:
        r = subprocess.run(["adb", "shell", "su -c '%s'" % inner],
                           capture_output=True, text=True, timeout=20,
                           stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
        return (r.stdout or "").strip()
    except Exception:
        return ""


def device_has_adb():
    try:
        r = subprocess.run(["adb", "devices"], capture_output=True, text=True, timeout=15,
                           stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
        return re.search(r"^\S+\tdevice$", r.stdout or "", re.M) is not None
    except Exception:
        return False


def device_server():
    xml = adb_su("cat %s" % PREFS)
    m = re.search(r'name="server">([^<]+)<', xml)
    return m.group(1).strip() if m else ""


def reachable(ip):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    for scheme in ("https", "http"):
        try:
            url = "%s://%s:%d/ping" % (scheme, ip, PORT)
            with urllib.request.urlopen(url, context=ctx, timeout=5) as f:
                if b"inkvoice" in f.read(64):
                    return True
        except Exception:
            continue
    return False


def main():
    ips = local_ips()
    if not ips:
        log("取不到本机 IP，跳过")
        return 0
    if not device_has_adb():
        log("没有 adb 设备，跳过（本机 IP: %s）" % ", ".join(ips))
        return 0

    cur = device_server()
    if not cur:
        log("读不到设备端 server 配置，跳过")
        return 0

    m = re.search(r"//([\d.]+):", cur)
    cur_ip = m.group(1) if m else ""
    if cur_ip in ips:
        log("地址一致（%s），无需改动" % cur_ip)
        return 0

    pick = next((ip for ip in ips if reachable(ip)), "")
    if not pick:
        log("设备端是 %s，本机有 %s，但没有一个能连上 8765，不动"
            % (cur_ip or cur, ", ".join(ips)))
        return 0

    url = "https://%s:%d" % (pick, PORT)
    log("设备端地址 %s 已失效（本机现在 %s），改到 %s" % (cur, ", ".join(ips), url))
    r = subprocess.run([PY, os.path.join(BASE, "set_pc_addr.py"), url],
                       capture_output=True, text=True, timeout=60,
                       stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
    log("set_pc_addr 退出码 %s" % r.returncode)

    # 常驻服务要重启才重读 prefs
    adb_su("am force-stop %s" % PKG)
    adb_su("am start -n %s/.WakeActivity" % PKG)
    log("已重启 %s" % PKG)
    return 0


if __name__ == "__main__":
    sys.exit(main())
