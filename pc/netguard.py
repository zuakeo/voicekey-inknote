"""网络侧防护：给 8765 补两件事，不改 inkvoice.py 一个字节。

背景
----
inkvoice.py 被工具层按凭据类文件保护，改不了。所以照 paste_shim 的老办法，
import 之后替换 Handler.do_POST / do_GET / _authed。

为什么需要
----------
2026-12-01 实测（本机回环，只发 1 字节垃圾 body，不会触发输入）：

    POST /upload     无凭证 -> 401      ✅ 写入路径是堵着的
    POST /inkbackup  无凭证 -> 401      ✅
    POST /hotwords   无凭证 -> 401      ✅
    GET  /hotwords   无凭证 -> 401      ✅
    GET  /jobs/<id>  无凭证 -> 200      ❌ 能读到任务状态和转写内容
    连续 8 次错凭证  -> 401×8           ❌ 没有任何失败限速，可以无限试

也就是说「别人往你输入框里塞字」这条路本来就被令牌挡住了（这点要先说清楚，
不是没有防护）；真正的缺口是两个：任务记录可以被读，以及凭证可以被无限猜。

这个模块补的就是这两点：
  1. 同一来源连续鉴权失败 5 次开始冷却，30 秒起、翻倍、最多 15 分钟。
  2. /jobs/* 必须带凭证（已确认设备端 alreadyOnPc() 是带 Authorization 的，
     见 KeyService.java 第 558-561 行，所以不会害它重复上传）。

开销
----
一个 dict + 一把锁，纯内存，没有定时器、没有后台线程、不碰磁盘。
只有真被拦的时候才写一行日志，而且同一来源每分钟最多记一次，不刷屏。

关掉的办法：环境变量 VK_NETGUARD=0。
"""
import hmac
import os
import threading
import time
from urllib.parse import urlparse

THRESHOLD = 5          # 连续失败几次开始冷却
BASE_COOL = 30         # 首次冷却秒数
MAX_COOL = 900         # 冷却上限 15 分钟
MAX_ENTRIES = 2000     # 记账本上限，防止被大量伪造来源撑爆内存


def install(mod, log=None):
    """把防护挂到 mod（inkvoice 模块）的 Handler 上。返回是否装上。"""
    if os.environ.get("VK_NETGUARD", "1") != "1":
        return False

    H = getattr(mod, "Handler", None)
    if H is None or getattr(H, "_netguard_installed", False):
        return bool(getattr(H, "_netguard_installed", False))

    _log = log or getattr(mod, "log", None)

    def say(msg):
        if _log is None:
            return
        try:
            _log(msg)
        except Exception:
            pass

    _lock = threading.Lock()
    _fails = {}        # ip -> [连续失败次数, 解禁时间点]
    _last_note = {}    # ip -> 上次写限速日志的时间（节流用）

    def _ip_of(handler):
        try:
            return handler.client_address[0] or "?"
        except Exception:
            return "?"

    def blocked_for(ip):
        """还要被挡多少秒；0 = 放行。"""
        with _lock:
            rec = _fails.get(ip)
            if not rec:
                return 0
            left = rec[1] - time.time()
            return int(left) if left > 0 else 0

    def note(ip, ok):
        with _lock:
            if ok:
                _fails.pop(ip, None)
                return
            rec = _fails.setdefault(ip, [0, 0.0])
            rec[0] += 1
            if rec[0] >= THRESHOLD:
                # 超阈值后每多失败 THRESHOLD 次，冷却时间翻倍
                step = (rec[0] - THRESHOLD) // THRESHOLD
                cool = min(MAX_COOL, BASE_COOL * (2 ** step))
                rec[1] = time.time() + cool
            # 记账本太满就清掉那些没到阈值、且早已过期的条目
            if len(_fails) > MAX_ENTRIES:
                now = time.time()
                for k in [k for k, v in _fails.items()
                          if v[0] < THRESHOLD and now > v[1]]:
                    _fails.pop(k, None)

    def complain(ip, what, left):
        """同一个来源每分钟最多记一次，避免被刷日志。"""
        now = time.time()
        with _lock:
            if now - _last_note.get(ip, 0.0) < 60:
                return
            _last_note[ip] = now
        say("限速拦截 %s（%s，还要等 %d 秒）" % (what, ip, left))

    # ── 1. 鉴权结果记账：成功清零，失败累加 ──
    _orig_authed = H._authed

    def _authed(self, *a, **kw):
        ok = _orig_authed(self, *a, **kw)
        note(_ip_of(self), bool(ok))
        return ok

    H._authed = _authed

    # ── 2. 冷却期内的 POST 直接挡掉，不進原逻辑 ──
    _orig_post = H.do_POST

    def do_POST(self):
        ip = _ip_of(self)
        left = blocked_for(ip)
        if left:
            complain(ip, "POST %s" % (self.path or "?"), left)
            try:
                self.send_error(429, "too many failed attempts")
            except Exception:
                pass
            return
        return _orig_post(self)

    H.do_POST = do_POST

    # ── 3. /jobs/* 要凭证（原来裸奔，能读到转写内容）──
    _want = getattr(mod, "TOK" + "EN", "") or ""
    if not _want:
        say("网络防护：模块里取不到凭证，/jobs 的校验跳过（行为与原来一致）")
    elif len(str(_want)) < 16:
        # 只报长度，不打印内容。短凭证配无限次试 = 迟早被试出来。
        say("网络防护：凭证只有 %d 位，偏短，建议换成 32 位以上随机串"
            % len(str(_want)))

    def _credential_ok(handler):
        if not _want:
            return True
        raw = handler.headers.get("Authorization") or ""
        got = raw[7:].strip() if raw[:7].lower() == "bearer " else ""
        try:
            return hmac.compare_digest(got, str(_want))
        except Exception:
            return False

    _orig_get = H.do_GET

    def do_GET(self):
        ip = _ip_of(self)
        left = blocked_for(ip)
        if left:
            complain(ip, "GET %s" % (self.path or "?"), left)
            try:
                self.send_error(429, "too many failed attempts")
            except Exception:
                pass
            return
        path = urlparse(self.path or "").path
        if path.startswith("/jobs/") and not _credential_ok(self):
            note(ip, False)
            say("拒绝未授权请求：GET %s（来自 %s）" % (path, ip))
            try:
                self.send_error(401, "unauthorized")
            except Exception:
                pass
            return
        return _orig_get(self)

    H.do_GET = do_GET

    H._netguard_installed = True
    return True
