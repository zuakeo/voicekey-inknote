> **历史存档（2026-11）**：本文写于 2026-11，描述的是当时的状态；之后代码已多处更新（默认豆包 ASR、netguard、IP 自动同步、桌面悬浮球等）。最新行为以仓库 README 与代码为准。

# VoiceKey / InkNote 交接单

> 更新时间：2026-11-19 07:55
> 用途：新开一个会话继续做事时，先看这一页，不用重新摸底。

---

## 0. 先看这三条（重要）

1. **电脑端在跑，链路已端到端验证**。2026-11-19 07:53 用真实中文音频跑通：
   上传 → 队列 → 转写 37 字 → UIA 判定放行 → 逐字输入 → 窗口读回一致
   （`python selftest_e2e.py`）。服务由启动项 vbs 拉起，守护进程每 20 秒探活。
2. **「语音键不能语音输入」已定位并修好**：不是侧键问题，也不是麦克风问题。
   是我 19 日凌晨重构时引入的 bug —— `uploader.py` 里 `import inkvoice`
   在 `pythonw inkvoice.py` 下会把模块**再执行一遍**，生成第二份 `jobs` 队列；
   上传的任务进了没人消费的队列，永远停在 `queued`。已在 `inkvoice.py` 里
   用 `sys.modules.setdefault("inkvoice", __main__)` 修掉，并补了回归测试
   `selftest_worker.py`。实测：修前 12 秒仍是 queued，修后 1 秒转完。
3. **文件权限事故已修完**。19 日凌晨我用 `icacls <dir> ... /T` 收权限，
   `(OI)(CI)` 对文件无效 + `/T` 清掉继承 ACE，导致 64 个文件变成空 ACL。
   07:33 用 `fix_acl_admin.vbs`（提权）跑 `/reset`，再逐文件收紧，现在
   `python harden_acl.py` 全 `[OK]`，61 个任务 JSON 全部可读。
   教训写进第 8 节：目录用 `(OI)(CI)`、文件逐个 `(F)`，别用 `/T`。


---

## 1. 一句话现状

两个 App（实体键录音 + 墨水屏记事本）+ 一个电脑端转写服务，功能全通。
第三轮评审（Windows 凭据残留 / 自动输入判据 / 上传请求级保护 / 崩溃恢复 / clip_id 语义）
在电脑端已全部落地；**手机侧有 5 项待办**（见第 7 节）。

---

## 2. 三个组成部分

| 部分 | 位置 | 状态 |
|---|---|---|
| 电脑端服务 | `pc/`，`inkvoice.py`，端口 **8765** | 代码已更新，**当前进程没跑** |
| InkNote（记事本） | `inknote\`，包名 `com.zuakeo.inknote` | 已装，正常 |
| VoiceKey（按键录音） | `voicekey\`，包名 `com.zuakeo.voicekey`，装在 magisk 模块 `voicekey_mokey` 的 priv-app | 已装 |

**连接方式**：手机里存的是 `https://192.0.2.10:8765`，自签证书 + 指纹固定。
电脑 IP 变了要重跑 `set_pc_addr.py` + `enable_tls.py`。

---

## 3. 常用命令（都在 `pc/` 下，用 `.venv312\Scripts\python.exe`）

```bash
# 自检（33 项：鉴权/幂等/落盘/热词/上传保护/代码层/凭据/输入判定/手机组件）
python audit.py                  # 需要服务在跑；最后一项会打满限流，跑完等 60 秒

# 输入判定（真实控件，正向+负向，会弹一个自己的窗口）
python selftest_guard.py         # 5 项：普通框/密码框/只读框/静态文字/真实打字

# 输入状态机（不真打字）
python selftest_paste.py         # 6 项

# 崩溃恢复矩阵（只动临时目录）
python selftest_recovery.py      # 9 项

# 上传请求级保护（起 3 个隔离实例，端口 8791-8793）
python selftest_upload.py        # 9 项

# 凭据加密
python check_protect.py

# 看当前前台能不能自动输入（排障用，输出 JSON）
python guard_probe.py

# 数据目录权限检查 / 收紧
python harden_acl.py
python harden_acl.py --apply

# 故障注入：上传到一半断开
python fault_inject.py

# 改手机上的电脑地址（两个 App 一起改）
python set_pc_addr.py https://<IP>:8765

# 重新生成证书并推到手机（IP 变了必须跑）
python enable_tls.py
python disable_tls.py            # 回退成 HTTP（不推荐）

# 把电脑端的凭据同步到手机（手机首次读取会自动加密）
python push_groq_key.py

# 换访问令牌
python rotate_token.py
```

**手机端构建/安装**

```bash
cd inknote  && bash build.sh && bash install.sh      # 加法安装，保留数据
cd voicekey && bash build.sh                          # 产物 dist/VoiceKey-0.14.apk
# VoiceKey 是 priv-app：push 到模块目录后必须 adb reboot
```

**重启电脑端的正确姿势**

```powershell
# 1) 只杀 inkvoice.py（守护进程会在 20 秒内自动把它拉起来，不用手动启动）
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'inkvoice\.py' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
# 2) 想连守护一起重来：把 _supervisor.py 也杀掉，再双击启动项 vbs
#    & "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup\VoiceKey接收服务.vbs"
```

注意：venv 的 `pythonw.exe` 会派生一个系统 Python 的 pythonw，
所以进程列表里看到 **成对的两个** 是正常的，不是双开。

**工具路径**

| 工具 | 路径 |
|---|---|
| JDK（apksigner 需要） | `toolchain\jdk-17.0.21+9` |
| aapt2 | `toolchain\sdk\build-tools\36.0.0\aapt2.exe` |
| Python venv | `pc\.venv312` |

---

## 4. 关键设计（改代码前必须知道）

**任务状态机**（`jobs/<clip_id>.json`）

```
state:       stored → queued → transcribed → done / empty / needs_review / failed
paste_state: PASTE_PENDING → PASTING → PASTED / NEEDS_REVIEW
```

- 转写成功 ≠ 已经输入。输入失败**绝不自动重打**，标 `NEEDS_REVIEW` 等人看。
- `GET /jobs/<id>` 可查状态、`chars`（打了多少字）、`reason`、`guard`（用的哪套判据）。
- **恢复出来的任务带 `no_paste: true`**：只转写、不自动输入。

**自动输入前的判定**（`inputguard.py`，顺序不能乱）

1. 前台进程在敏感名单（终端/远程桌面/密码管理器）→ 拒绝
2. UI Automation 取焦点元素：必须是 Edit/Document、可用、非只读、非密码框，
   且该元素属于前台窗口 → 放行
3. UIA 不可用 → MSAA 兜底；两套都拿不到 → **拒绝**（不是放行）
4. 逐字输入，每字检查窗口没变

**接口**

| 端点 | 说明 |
|---|---|
| `POST /upload?mode=text2` | 便签用，回 `{clip_id, raw, text}` |
| `POST /upload?mode=paste` | 按键用，异步转写 + 自动输入，回 202 |
| `GET /jobs/<id>` | 查任务 |
| `GET/POST /hotwords` | 热词，版本号是内容 SHA-1 前 16 位 |
| `GET /ping` | 健康检查，公开，只回 `inkvoice ok` |

**鉴权**：除 `/` `/ping` 外都要 `Authorization: Bearer <令牌>`；令牌在 `pc/secret.txt`，
不打印、不进 URL。

**上传约定**：`X-Clip-Id` 必须是 UUID 或 `vk_/rec_/c_ + 年月日_时分秒`。
不合法 → 400；没带 → 服务端生成 UUID 并**在响应头 `X-Clip-Id` 回传**，手机要存。

---

## 5. 文件清单（都在 `voicekey\pc\`）

| 文件 | 干什么 |
|---|---|
| `inkvoice.py` | 主服务（HTTP/HTTPS、任务状态机、输入状态机、对账、清理） |
| `uploader.py` | 上传接口（请求级保护、clip_id 语义、幂等） |
| `inputguard.py` | 自动输入前的焦点控件判定（UIA + MSAA） |
| `vault.py` | 电脑端凭据 DPAPI 加密 + 明文粉碎 |
| `dscred.py` | 开发脚本读 DeepSeek 凭据的唯一入口 |
| `asr_cloud.py` / `polish.py` / `terms.py` | 云端识别 / 润色 / 专有名词纠错 |
| `punct.py` | 中文标点本地化：Whisper 输出的半角 `,` `?` `!` → 全角（确定性规则，不靠模型） |
| `audit.py` + 7 个 `selftest_*.py` | 自检脚本（见第 3 节） |
| `selftest_worker.py` | 队列消费回归（防「任务卡 queued」再次发生） |
| `selftest_e2e.py` | 真实音频端到端：上传→队列→转写→UIA→输入→读回 |
| `check_pin.py` | 只读比对电脑证书指纹与两个 App 里存的是否一致 |
| `harden_acl.py` | 数据目录 ACL 检查/收紧 |
| `check_privacy.ps1` | 隐私现状报告：BitLocker、录音/归档体积、目录权限（只读） |
| `fix_acl_admin.vbs` / `.ps1` | **一键修第 0 节第 3 条那个权限问题**（要 UAC；双击 vbs） |
| `restrict_firewall.ps1` | 限制 8765 只允许手机 IP；`-Verify` 出 PASS/FAIL（需管理员） |
| `enable_tls.py` / `disable_tls.py` | 开关 HTTPS |
| `push_token.py` / `push_groq_key.py` / `set_pc_addr.py` / `set_pin.py` | 往手机写配置 |
| `_round3_tools/` | 本轮的一次性补丁与探查脚本（归档，不用跑） |

**文档**：
- `voicekey-inknote-review.md`（历史 + 上一轮整改，第 0.0 节是状态表）
- `VoiceKey-InkNote-整改报告-20261119.md`（**本轮报告，可直接发外部评审**）

---

## 6. 本轮（第三轮）做了什么、验了什么

| 项 | 做法 | 验证 |
|---|---|---|
| 凭据明文残留 | 加密→回读校验→覆写粉碎；`.bak`、`ds_cred.json` 全清 | `plaintext_leftovers()` 为空；两个凭据仍可解密 |
| 自动输入判据 | 改成 UIA 真控件判定；拒绝时默认不碰剪贴板 | `selftest_guard.py` 5/5（含真实打字 18 字） |
| 上传请求级保护 | 超时/并发/IP 字节预算/队列满先拒/chunked 411 | `selftest_upload.py` 9/9 |
| 崩溃恢复 | 6 种组合 + 孤儿认领 + 隔离留档 + 禁止自动输入 | `selftest_recovery.py` 9/9 |
| clip_id | 不合法 400；缺 ID 回 UUID | 同上，2 项 |
| 日志脱敏 | 只记 ID/字数/耗时；写不进去自动换文件名 | `selftest_paste.py` 观察日志 |
| 文件权限 | `harden_acl.py` 检查/收紧 | 全部 `[OK]`（07:35 修完） |
| **队列消费回归** | 修 `import inkvoice` 重复执行导致的第二份队列 | `selftest_worker.py` 通过（修前 12s 仍 queued） |
| **端到端** | 真实音频走完整链路并读回窗口内容 | `selftest_e2e.py`：37 字，`PASTED`，一致 |
| **手机端返回码** | 电脑端入队改回 200；手机端接受 2xx | 手机式上传 200，1 秒内被消费 |
| **手机端网络顺序** | 先试电脑，再判外网 | APK 重装重启后注入按键，文件落到 `sent/` |
| **真实用户会话** | 08:11 用户自己按侧键 | `rec_20261119_081118` → PASTED 82 字（workbuddy.exe） |

合计自检 **51 项**（`audit.py`）+ **9 项**上传保护 + **5 项**输入判定 + **6 项**状态机
+ **9 项**崩溃恢复 + **2 项**新增回归（worker / e2e），全部通过。

---

## 7. 没做完的（按建议顺序）

### 7.1 用户提的两个问题

1. **语音键不能语音输入 —— 已解决（2026-11-19 07:50）**。
   排查路径与结论：
   - `dumpsys activity services` → `KeyService` 活着，前台服务正常
   - `/proc/bus/input/devices` → `gpio-keys` 就是 `event2`，节点解析正确
   - 注入 `sendevent 766` → 电脑端 4 秒后收到 `rec_20261119_074645.m4a`（40KB）
     → **按键、录音、上传全都正常**
   - 但该任务在 `GET /jobs` 里永远是 `queued` → 从未被转写
   - 根因：`uploader.py` 的 `import inkvoice` 在 `__main__` 启动方式下会重复执行模块，
     产生第二份 `jobs` 队列（详见第 0 节第 2 条）
   - 修复后同一条链路 1 秒内转写完成；`selftest_e2e.py` 端到端 37 字验证通过
   注：那次录音被判「几乎无声」是因为注入时没人说话，不是麦克风故障；
   `appops get ... RECORD_AUDIO` 显示 allow、最近使用 2.5 秒，麦克风确实工作过。
2. **改图标大小没生效**：需要确认改的是哪个图标（VoiceKey 的启动图标？InkNote 的？
   还是桌面/清单里的图标尺寸），以及改的是 `res/mipmap-*` 还是 `AndroidManifest` 里的
   `android:iconSize`（后者不存在，图标尺寸由各 dpi 目录决定）。下一轮拿到设备后
   用 `aapt2 dump badging` + 实际截图对照。

### 7.2 手机侧

3. ~~`WakeActivity` 的 10 秒节流~~ **已改**：`exported=false`，外部应用起不来它了；
   节流保留作兜底。代价是 `magisk/service.sh` 的 `am start` 依赖 root（已验证 root 可起）。
4. ~~输入设备识别找不到就退回 `event2`~~ **已改**：仍兜底，但会 `Log.w` + 通知栏提示
   「侧键节点未识别，暂用 event2」，不再静默。
5. ~~手机端只认 200~~ **已改**：接受 2xx；同时把「先判外网」的顺序改成「先试电脑」。
   APK 已重装并重启验证（sha256 与本地一致）。
6. **投递协议已换**：录音进系统媒体库 `Music/VoiceKey`（自己插自己，不需要权限），
   由模块守护每 15 秒搬进 InkNote 收件箱并删媒体库行。
   为什么不能直写对方私有目录：Android 11 包可见性让 `getPackageInfo` 抛
   NameNotFoundException（加 `<queries>` 也无效），`/sdcard` 又被 FUSE 钉成
   root:everybody 660（chmod 无效）——两条路都堵死。
7. **静音/时长闸门**：<3 秒丢弃；有声判定改用「100ms 窗口 RMS ≥ 500 且 ≥5 个窗口」
   （`inknote/Loudness.java`，与电脑端 `is_silent` 同口径）；解码失败不拦。
8. 手机端保存服务端回传的 `clip_id`（当前手机自己也生成，影响小）。
9. 录音文件加密、`files/audio/` 归档清理策略。
10. **批量勾选 + 删除**：长按进入，顶部「已选 N 条 / 全选 / 删除 / 取消」，行首 ☐/☑。

### 7.3 电脑侧

7. **正向输入还需要在 Word / 记事本里人工试一次**：`selftest_guard.py` 只在自建
   WinForms 编辑框里验过。请打开 Word 按侧键说话，看字有没有打进去、
   `GET /jobs/<id>` 的 `paste_state` 是不是 `PASTED`。
8. **防火墙**：`restrict_firewall.ps1 -AllowIP <手机IP>` 要管理员跑，跑完再
   `-Verify` 确认 PASS；并从另一台局域网设备实测连不上。
9. **夜间耗电**：拔线 → `dumpsys batterystats --reset` → 第二天看统计。
10. **证书吊销**：换证书必须重跑 `set_pin.py`，否则手机连不上。
11. **凭据仍有边界**：root 前提下可被读走；Keystore/DPAPI 只防「文件被单独拷走」。

---

## 8. 踩过的坑（别再踩）

| 坑 | 正确做法 |
|---|---|
| `adb pull /data/data/...` 读不到 | 用 `adb shell "su -c 'cat <路径>'"` |
| 改手机 prefs 从空 map 重写 → 冲掉全部配置 | **先读、再改、后写**；读不到就中止 |
| 防火墙加 Block 规则 → 手机也被挡 | 只加「允许手机 IP」，并检查有没有别的宽规则 |
| `setDefaultSSLSocketFactory` → 连 Groq 也被拦 | 只对连电脑的连接 `setSSLSocketFactory` |
| `job_write` 整份覆盖 → 丢 `sha256` | 合并写 |
| `pythonw` 下 `print()` 抛 OSError → 服务崩 | `log()` 里包 try/except |
| 输入默认值写成 `clip` → 新状态机跑不到 | 默认 `type` |
| 测试用的 clip_id 不合法 → 现在会 400 | 用 UUID 或 `c_YYYYMMDD_HHMMSS_xxxxxx` |
| VoiceKey 改完不重启 → 还是旧代码 | 必须 `adb reboot` |
| 自检脚本跑完会打满限流 | 之后要等 60 秒，或重启服务清计数 |
| **`icacls <dir> ... /T` 会清空文件的 ACL** | 目录用 `(OI)(CI)`，文件逐个 `(F)`；参考 `harden_acl.py` |
| **UIA 用 MTA 初始化 → 段错误** | 只用 STA；先加载 UIAutomationCore 和 oleacc 两个类型库，再创建对象 |
| `python -m inputguard` 会段错误 | 命令行入口用 `guard_probe.py` |
| **`pythonw inkvoice.py` + `import inkvoice` = 两份模块状态** | 入口脚本里 `sys.modules.setdefault("inkvoice", sys.modules["__main__"])`；已修，`selftest_worker.py` 守着 |
| 窗口进程阻塞等待子进程 → UIA 查询超时 | 等待期间继续 `PeekMessage/DispatchMessage`，或用「子线程发请求 + 主线程泵消息」 |
| venv 的 pythonw 会派生一个系统 pythonw | 正常现象（venv 启动器 + 真实进程成对出现），不是重复实例；别按「进程数」判断有没有双开 |
| **Whisper 的中文标点是半角**，而润色「只补标点」不会去改已有标点 | 提示词里要求全角 + 代码层 `punct.fix()` 兜底；`selftest_punct.py` 守着（16 条，含小数/版本号/千分位不被改坏） |

---

## 9. 快速验证（三步确认环境没坏）

```bash
cd pc
python guard_probe.py       # 看当前前台判定（记事本里应 allow=true）
python selftest_guard.py    # 期望 5 / 5
python check_protect.py     # 期望全 True
```

服务在跑的话再加：

```bash
python audit.py             # 期望全 OK（最后一项会打满限流，之后等 60 秒）
```

手机端：打开 InkNote → 设置 → 应显示「能连上」「已设置」「已同步」。

---

## 10. 用户偏好（沟通用）

- 中文、先给结论、给绝对路径、不确定就写「待核实」
- 不读不打印任何凭据（`secret.txt`、密文文件）
- 删除先备份，能重命名就不 delete
- 要动大改动之前先说一句做什么
