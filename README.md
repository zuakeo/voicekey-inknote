# VoiceKey / InkNote

一台墨水屏设备（海信 HITV205N，Android 11）上的「实体键录音 + 便签」组合，配一个 Windows 端的语音转写服务。

按下设备侧边的实体键说话，音频经 HTTPS 上传到同一局域网内的电脑，电脑调用云端 ASR 转写、做口语整理，然后把文字**直接输入到当前光标处**。电脑不可达时，音频落进便签的收件箱，等联网后再补转写。

---

## 三个组成部分

| 部分 | 目录 | 说明 |
|---|---|---|
| **VoiceKey**（设备端） | `android/voicekey/` | 读 `/dev/input` 事件、录音、上传；Magisk 模块形式以 priv-app 安装 |
| **InkNote**（设备端） | `android/inknote/` | 便签应用，前台服务每 15 秒扫一次收件箱，把录音变成笔记 |
| **inkvoice**（电脑端） | `pc/` | 纯标准库 HTTPS 服务，监听 8765，负责接收、转写、整理、输入 |

设备侧侧边键同时承担两件事：长按（≥500 ms）是录音，短按交给系统做息屏/亮屏切换。

---

## 数据流

```
长按实体键
   ├─ 电脑可达 → POST /upload → 电脑转写 → 自动输入当前窗口
   ├─ 电脑不可达、有外网 → 设备自己调 ASR → 存进便签
   └─ 都没有 → 落进便签收件箱 → 联网后补转写（不丢）
```

电脑端还把「输入前判定」独立成一个子进程（`paste_once.py`），避免 UIA 调用把接收服务一起拖崩；服务本身由 `_supervisor.py` 守护。

---

## 电脑端模块

- `inkvoice.py`：主服务（HTTPS 8765、任务状态机、转写 → `terms.py` 纠错 → `polish.py` 口语整理 → 标点 → 自动输入）
- `asr_doubao.py` / `asr_cloud.py`：云端 ASR。默认豆包（火山引擎「豆包语音 · 录音文件识别极速版」）；`VK_ASR=groq` 强制回退 Groq Whisper，`VK_ASR=deepseek` 走 DeepSeek
- `inputguard.py`：输入守卫（Win32 UI Automation；密码框、只读控件、非文本控件一律拒绝）
- `paste_once.py` / `paste_shim.py` / `composer_paste.py`：输入子进程（逐字注入或剪贴板，带切窗保护）
- `netguard.py`：不改主程序，给 8765 补网络侧防护（鉴权 / 限流）
- `sync_pc_addr.py` / `set_pc_addr.py`：电脑换网络后把新 IP 自动同步给设备
- `terms.py` + `hotwords.txt`：错字纠错表与热词表（`hotwords.example.txt` 是模板）
- `manual_edits.py` / `typo_report.py`：从对话记录回收「手动改字」、统计高频错字
- `语音悬浮球.pyw` / `语音记事本.pyw` / `vk_watchdog.pyw` / `vk_layer.py` / `vk_data.py` / `vk_paste.py` / `vk_clip.py`：桌面悬浮球与记事本（tkinter，只读 `pc/jobs`）
- `_supervisor.py`：守护进程；`seccheck.py` / `自启体检.py` / `harden_acl.py`：只读体检与权限加固

---

## 安全模型

- 传输：自签证书 + **SHA-256 指纹固定**（`pc/set_pin.py` 写入设备），指纹为空时**拒绝上传、拒绝发现**。
- 身份：设备侧持有一次性令牌，服务端校验；请求级限流与大小上限在 `uploader.py`。
- 输入守卫：`inputguard.py` 在注入前判定目标控件，密码框、只读控件、非文本控件一律拒绝；被拒时只按白名单决定是否写剪贴板。
- 凭据：云端 API Key 以 DPAPI/加密形式存放，**本仓库不含任何证书、密钥、令牌或音频样本**。

---

## 构建设备端

需要 JDK 17 与 Android SDK build-tools（`aarch64` 设备，minSdk 30）。

```bash
export ANDROID_TOOLCHAIN=/path/to/toolchain   # 内含 jdk-17.0.21+9 与 sdk/build-tools/36.0.0
cd android/inknote  && bash build.sh && bash install.sh
cd android/voicekey && bash build.sh          # 产物为 Magisk 模块用的 APK
```

签名默认用 `$HOME/.android/debug.keystore`，可用 `ANDROID_KEYSTORE` 覆盖。
VoiceKey 以 priv-app 形式工作：把 APK 放进 Magisk 模块的 `system/priv-app/VoiceKey/`，重启后生效。`android/voicekey/magisk/` 里有模块骨架与守护脚本 `service.sh`。

---

## 运行电脑端

```bash
cd pc
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt
.venv/Scripts/python enable_tls.py        # 生成自签证书
.venv/Scripts/python set_pin.py           # 把指纹推到设备
.venv/Scripts/python run_inkvoice.py      # 启动（由 _supervisor.py 守护更稳）
```

依赖见 `pc/requirements.txt`：`imageio-ffmpeg`（音频转码）、`numpy`（长录音分段）、`comtypes`（输入守卫，Windows UI Automation）、`Pillow`（桌面悬浮球）。Python 3.12 实测。
`pypinyin` 是**可选**依赖：装了做拼音校验，没装自动降级不报错。

### 配置 ASR Key

Key 自己放在 `pc/` 下，程序只读不打印；首次读入后由 `vault.py` 用 Windows DPAPI 加密存成 `.enc` 并粉碎明文：

| 后端 | Key 文件 | 说明 |
|---|---|---|
| 豆包（默认） | `pc/speech_key.txt` | 火山引擎**豆包语音**控制台建 API Key（UUID）；不是方舟 Ark 的大模型 Key |
| Groq（回退） | `pc/groq_key.txt` | 设环境变量 `VK_ASR=groq` 生效 |

`启动-静默.vbs` 是无窗口启动接收服务的入口；桌面悬浮球/记事本用 `启动-悬浮球.vbs`（或 `start-voicenotes.cmd`）。
热词表：把 `pc/hotwords.example.txt` 复制为 `pc/hotwords.txt` 再按自己的口述内容改；加词前先跑 `python hotwords_check.py` 看额度余量。

---

## 测试

```bash
python selftest_punct.py      # 标点与数字保护
python selftest_paste.py      # 输入通道
python selftest_recovery.py   # 崩溃恢复
python selftest_upload.py     # 上传防护（鉴权/限流/大小/非法 id）
python selftest_guard.py      # UIA 输入守卫
python selftest_idempotent.py # 重复上传幂等
python selftest_stage2.py     # 任务状态机
python selftest_e2e.py        # 真实端到端（需要服务在跑）
python hotwords_check.py      # 热词额度体检
```

多数用例不依赖真实设备；端到端用例会自建一个 Win32 窗口，验证「转写 → 输入 → 读回」的完整链路。

---

## 已知限制

- 设备侧短按/长按的判定阈值写死为 500 ms，且依赖具体机型的 `event` 节点。
- 海信 ROM 对**侧载应用**有独立的「自启动管理」，未放行时广播与 Service 都会被拦（`autorun_br / autorun_as: package is restricted`），与 Android 的 stopped 状态是两回事。守护脚本因此在 `am start` 兜底前加了「亮屏 + 前台是桌面」两道守卫，确保任何情况下都不会抢走用户正在用的界面。
- 转写依赖云端 ASR，离线时只能排队，不能本地识别（设备算力不足）。
- 仓库为个人自用项目，不含多用户、多设备并发设计。

---

## 目录

```
android/voicekey/   设备端录音与上传（Java + Magisk 模块）
android/inknote/    便签应用（Java）
pc/                 电脑端服务、输入守卫、测试与运维脚本
docs/               交接文档与历史评审（2026-11 存档，最新以 README 为准）
```
