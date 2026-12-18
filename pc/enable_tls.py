# -*- coding: utf-8 -*-
"""开启 HTTPS：自签一张证书，把指纹写进两个 App 的配置，重启服务并自测。

用法：
    python enable_tls.py --check     只看证书状态（到期时间、剩余天数），不改任何东西
    python enable_tls.py             证书已存在时**什么都不做**（防止误跑换掉指纹）
    python enable_tls.py <IP> --force  真要重生成（需要 adb 在线，否则拒绝）
回退： python disable_tls.py

⚠️ 换电脑 IP 不需要跑本脚本。手机端只认证书指纹、不校验主机名
   （KeyService.installTls 里 HostnameVerifier 恒 true），地址用 set_pc_addr.py 改即可。
   反过来，重生成证书会让手机上存的旧指纹失效 → 必须当场把新指纹推下去，
   推不下去就是「今天能连、明天连不上」。所以默认拒绝覆盖。
"""
import base64
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import ssl

BASE = os.path.dirname(os.path.abspath(__file__))
CERT = os.path.join(BASE, "cert.pem")
KEY = os.path.join(BASE, "key.pem")


def openssl():
    for c in (shutil.which("openssl"),
              r"C:\Program Files\Git\usr\bin\openssl.exe",
              r"C:\Program Files\OpenSSL-Win64\bin\openssl.exe"):
        if c and os.path.exists(c):
            return c
    return None


def current_host():
    for f in ("ink.xml", "vk.xml"):
        pass
    out = subprocess.run(['adb', 'shell',
                          'su -c "cat /data/data/com.zuakeo.inknote/shared_prefs/ink.xml"'],
                         capture_output=True, text=True).stdout
    m = re.search(r'name="pc">https?://([^<]+)</string>', out)
    if m:
        return m.group(1).split(":")[0]
    return None


def cert_body():
    """读证书文本；读不到返回 None。"""
    try:
        return io.open(CERT, encoding="utf-8").read()
    except Exception:
        return None


def cert_info():
    """只读证书的公开信息：到期时间、剩余天数。不解私钥、不打印指纹全文。"""
    if not os.path.exists(CERT):
        return None
    try:
        d = ssl._ssl._test_decode_cert(CERT)
    except Exception:
        return {"not_after": "解析失败", "days_left": None}
    na = d.get("notAfter") or ""
    left = None
    try:
        left = int((ssl.cert_time_to_seconds(na) - time.time()) // 86400)
    except Exception:
        pass
    return {"not_after": na, "days_left": left}


def adb_online():
    """有设备在线返回序列号，否则 None。重生成证书前必须为真——否则推不了新指纹。"""
    try:
        r = subprocess.run(["adb", "devices"], capture_output=True, text=True, timeout=15)
    except Exception:
        return None
    for line in (r.stdout or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            return parts[0]
    return None


def backup_cert():
    """重生成前把旧证书挪到备份目录（不删，只留档）。"""
    stamp = time.strftime("%Y%m%d_%H%M%S")
    dst = os.path.join("D:\\dsh\\backup", "%s_voicekey_tls_regen" % stamp)
    try:
        os.makedirs(dst, exist_ok=True)
        for f in (CERT, KEY):
            if os.path.exists(f):
                shutil.copy2(f, os.path.join(dst, os.path.basename(f)))
        return dst
    except Exception as e:
        print("备份旧证书失败：", e)
        return None


def show_status():
    """--check：只看不改。"""
    info = cert_info()
    if not info:
        print("没有证书文件：当前是 HTTP（或证书被删了）")
        return 0
    print("证书到期：", info["not_after"])
    if info["days_left"] is not None:
        print("剩余天数：", info["days_left"], "天")
    p = cert_pin()
    if p:
        print("指纹前 8 位：", p[:8], "…（完整值不打印）")
    return 0


def make_cert(host, exe):
    subj = "/CN=inkvoice"
    cmd = [exe, "req", "-x509", "-newkey", "rsa:2048", "-nodes",
           "-keyout", KEY, "-out", CERT, "-days", "3650",
           "-subj", subj, "-addext", "subjectAltName=IP:%s,DNS:localhost" % host]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print("生成证书失败：", r.stderr[-400:])
        return False
    return True


def cert_pin():
    """从 PEM 里取出 DER 算 SHA-256，纯 Python 实现，不依赖 openssl 命令。"""
    txt = io.open(CERT, encoding="utf-8").read()
    body = re.search(r"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----", txt, re.S)
    if not body:
        return None
    der = base64.b64decode("".join(body.group(1).split()))
    return hashlib.sha256(der).hexdigest()


def push_prefs(host, pin):
    """把 https 地址和指纹写进两个 App（复用现成脚本，避免重复实现）。"""
    subprocess.run([sys.executable, os.path.join(BASE, "set_pc_addr.py"),
                    "https://%s:8765" % host], check=False)
    # 指纹由 set_pin.py 从证书算，避免嵌代码
    subprocess.run([sys.executable, os.path.join(BASE, "set_pin.py")], check=False)


def restart_service():
    ps = ("$p = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue "
          "| Select-Object -First 1 -ExpandProperty OwningProcess; "
          "if ($p) { Stop-Process -Id $p -Force }")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True)
    time.sleep(2)
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    'Start-Process -FilePath "%s" -ArgumentList "%s" -WorkingDirectory "%s" '
                    '-WindowStyle Hidden' % (
                        os.path.join(BASE, ".venv312", "Scripts", "pythonw.exe"),
                        os.path.join(BASE, "_supervisor.py"), BASE)],
                   capture_output=True)
    time.sleep(6)


def verify(host, pin):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen("https://%s:8765/ping" % host, context=ctx, timeout=8) as f:
            ok_conn = f.status == 200
    except Exception as e:
        print("HTTPS 连不上：", e)
        return False
    # 取服务器证书比对指纹
    try:
        with __import__("socket").create_connection((host, 8765), 5) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as ss:
                der = ss.getpeercert(binary_form=True)
    except Exception as e:
        print("取证书失败：", e)
        return False
    got = hashlib.sha256(der).hexdigest()
    print("连接:", "OK" if ok_conn else "FAIL")
    print("指纹:", "一致" if got == pin else "不一致（配置里的和实际的不一样）")
    return ok_conn and got == pin


def main():
    argv = sys.argv[1:]
    if "--check" in argv:
        return show_status()
    force = "--force" in argv
    argv = [a for a in argv if not a.startswith("--")]

    exe = openssl()
    if not exe:
        print("找不到 openssl，先装一个（或把路径写进脚本）")
        return 1

    have_cert = os.path.exists(CERT) and os.path.exists(KEY)

    # ⚠️ 默认不重生成。重生成 = 换指纹 = 手机和便签上的旧指纹全部失效，
    #    这是这套系统里唯一「跑一下就可能全断」的操作。换 IP 完全不需要它。
    if have_cert and not force:
        print("证书已存在，指纹没变，不动它。")
        print("（换电脑 IP 不用重跑本脚本：手机端不校验主机名，只认指纹；")
        print("  地址用 set_pc_addr.py 改，0.14.1 也会自己发现同网段的电脑。）")
        print("")
        show_status()
        return 0

    host = argv[0] if argv else current_host()
    if not host:
        print("拿不到电脑 IP：请用 python enable_tls.py <电脑IP>")
        return 1
    print("电脑 IP:", host)

    if have_cert:
        # 只有 --force 才走到这里，而且必须先确认 adb 在线，否则推不了新指纹 → 必断
        sn = adb_online()
        if not sn:
            print("")
            print("已拒绝：重生成会换掉指纹，但 adb 里没有设备在线，新指纹推不过去。")
            print("结果就是证书换了、手机还认旧的 → 全断。请先连上设备（或开无线调试）再跑。")
            return 1
        print("设备在线：", sn)
        bk = backup_cert()
        if bk:
            print("旧证书已备份到：", bk)

    if not make_cert(host, exe):
        return 1
    pin = cert_pin()
    print("证书指纹:", pin[:16], "…")
    push_prefs(host, pin)
    restart_service()
    ok = verify(host, pin)
    if not ok and have_cert:
        print("")
        print("⚠️ 自测没通过。旧证书在备份目录里，可整份拷回 pc\\ 覆盖后重跑本脚本修回。")
    print("\n结果：", "HTTPS 已生效" if ok else "没成功，可以跑 disable_tls.py 回退")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
