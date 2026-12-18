# 语音键 VoiceKey

> 项目记忆已归档到 `D:\ai-shared\memory\30-projects.md` 的「语音键 VoiceKey」一节（路径 / 架构 / 踩过的坑 / 常用命令都在那里）。

把海信 Touch Lite 的墨智键改造成语音输入键：**按住说话 → 松开 → 电脑上自动出现文字**。

## 原理

墨智键在系统里是 gpio 扫描码 **766**，原厂通过 `/system/usr/keylayout/gpio-keys.kl` 把它映射成 `AI` keycode，
再读 `Settings.Global.eink_key_click` 决定动作。

本项目**不走 Android 输入框架**，而是用 root 直接读 `/dev/input/event2` 的原始事件。因此：

- 不需要 hook 海信的任何服务，不依赖 LSPosed
- 不需要改 `/system`（解绑模块是可选的 overlay）
- 按住 / 松开事件精确可得，天然支持「长按说话」

## 组成

| 部分 | 路径 | 作用 |
|---|---|---|
| 设备端 App | `src/` | 读按键、录音、推送到电脑 |
| 电脑端服务 | `pc/inkvoice.py` | 接收音频、whisper 转写、写剪贴板并粘贴 |
| Magisk 模块 | `magisk/` | 可选，解绑海信原生响应 |
| 构建脚本 | `build.sh` | aapt2 + javac + d8，不用 Gradle |

## 设备端

构建：

```bash
cd D:/proj/voicekey && bash build.sh
```

安装：

```bash
adb install -r dist/VoiceKey-0.1.apk
adb shell pm grant com.zuakeo.voicekey android.permission.RECORD_AUDIO
```

首次使用：

1. 打开 App，Magisk 会弹 root 授权，点允许
2. App 里填电脑地址（如 `http://192.0.2.10:8765`），点「保存电脑地址」
3. 状态显示「监听中」即就绪

> 装完必须手动打开一次 App。海信 `MobileSafeService` 会拦后台服务，
> 只有本次开机后被前台启动过的应用才允许起服务（InkPanel 踩过同样的坑）。

## 电脑端

```bash
cd D:/proj/voicekey/pc
.venv312/Scripts/python.exe inkvoice.py
```

首次运行会下载 whisper `base` 模型（约 145MB，走 hf-mirror），之后完全离线。

## 用法

| 操作 | 反馈 | 结果 |
|---|---|---|
| 按住墨智键 > 0.5 秒 | 震一下 | 开始录音 |
| 松开 | 震两下 | 停止、保存、推送 |
| 按住 < 0.5 秒 | 震两下短促 | 丢弃，防误触 |

电脑上：文字进剪贴板，并自动发 Ctrl+V 到当前焦点窗口。

## 配置

电脑端环境变量：

| 变量 | 默认 | 说明 |
|---|---|---|
| `VK_MODEL` | `base` | `tiny`/`base`/`small`/`medium`/`large-v3`（base 中文准确率约 95%，8 秒语音转写 2 秒） |
| `VK_AUTOPASTE` | `1` | 设 `0` 则只进剪贴板，不自动粘贴 |

设备端：`shared_prefs/vk.xml` 的 `server` 字段，或在 App 界面里改。

## 文件位置

- 设备录音：`/sdcard/Android/data/com.zuakeo.voicekey/files/rec_*.m4a`
- 电脑转写日志：`pc/out/YYYY-MM-DD.md`

推送失败时本地文件**不删除**，可手工重推。

## 排错

| 现象 | 检查 |
|---|---|
| 按键没反应 | App 里「检查 root」是否 uid=0；服务是否「监听中」 |
| 录音没声音 | 权限是否授予；`RECORD_AUDIO` 是否被 Thanox 限制 |
| 推送失败 | 电脑端口 8765 是否在监听；Windows 防火墙是否放行 python |
| 转写很慢 | 换小模型 `VK_MODEL=base`；或改用 GPU（`device="cuda"`） |

## 已知限制

- 电脑端跑在 CPU 上，`small` 模型转写 10 秒语音约 1-3 秒
- 蓝牙 PAN 通道吞吐只有 0.08 MB/s，只适合当无热点时的兜底；WiFi 下 2.18 MB/s
- 设备 IP 会变（DHCP），换网络后要改 App 里的地址

---

# 追加（2026-11-16 晚）：常驻化 + 恢复系统原生背光组合键

## 一、背光组合键（音量上 + 墨智键）

**不用自己写**。这套逻辑本来就在 ROM 里：

- `services.jar → com.android.server.policy.HmctPhoneWindowManager#setBrightness()`
- 触发条件：墨智键（keycode 440 AI）与音量键在 **150ms 内**先后按下（`interceptBrightnessChord()`）
- 动作：把 `Settings.System.screen_brightness_mode_epd` 在 **1（开/自动）↔ 2（关背光）** 之间切换，
  `DisplayPowerController` 立刻响应，两路背光 LED（aw99703-bl-1/2）直接归零
- 开关：`Settings.System.eink_and_volume_button_same_press_enable`（默认 1）

之前失效的唯一原因：Magisk 模块把 `/system/usr/keylayout/gpio-keys.kl` 里的 `key 766 AI` 注释掉了，
系统根本收不到 AI 键码。**v2.0 模块不再覆盖该文件**，组合键即恢复原生。

为了不让墨智键单击/长按再去干别的事，把系统动作置空：

```bash
adb shell settings put global eink_key_click 0
adb shell settings put global eink_key_long_click 0
```

## 二、常驻与静默

| 机制 | 实现 |
|---|---|
| 守护 | Magisk `service.sh`（root，独立于 App 生命周期），每 2 秒 `pidof` 一次，掉了就 `am start -n pkg/.WakeActivity` |
| 无通知 | 前台服务保留（Android 11 后台要用麦克风必须是 FGS），但通知渠道 `vk_silent` 为 `IMPORTANCE_NONE`，状态栏/通知栏/锁屏都看不到 |
| 无窗口 | `WakeActivity` 是 **1×1 全透明、不可触摸、不抢焦点** 的壳，起来服务后 1.2 秒自动 `finish`；实测整屏像素差异 94/1036800 |
| 锁屏/息屏 | 全程不 `wakeUp`、不 `FLAG_TURN_SCREEN_ON`；实测按键录音时 `mWakefulness` 保持 `Asleep` |
| 后台限制 | `appops set RUN_ANY_IN_BACKGROUND allow` + `deviceidle whitelist` + `Settings.System.memory_clear_white_list` |

## 三、麦克风的坑（重要）

这台海信只给「到过前台」的进程放行麦克风：纯后台拉起的进程
`MediaRecorder.setAudioSource()` 直接抛 `RuntimeException: setAudioSource failed`。
（用 root 跑 `app_process` 另起进程录音也一样是静音，这条路走不通，已验证。）

所以：

1. 守护拉起 App 一律走 `WakeActivity`（有窗口才算前台）
2. 进程启动后若 `micBlessed == false`，收到 `ACTION_SCREEN_ON` / `ACTION_USER_PRESENT` 时自动补一次点亮
3. 按键录音失败（`setAudioSource`）也会立即自愈一次

**已知边界**：进程在**息屏状态下**被杀死 → 拉起来后麦克风是锁着的，这一次按键会失败（震动报错），
下一次亮屏后自动恢复。要彻底消掉这个窗口，需要拦住系统的 force-stop（LSPosed hook
`ActivityManagerService.forceStopPackage`）或把 App 做成常驻系统应用。

## 四、文件

| 用途 | 路径 |
|---|---|
| APK | `dist/VoiceKey-0.4.apk` |
| Magisk 模块（守护） | `magisk/` → 设备 `/data/adb/modules/voicekey_mokey/` |
| 被停用的按键解绑覆盖 | `magisk/_disabled_keylayout/gpio-keys.kl`（留档，不参与打包） |
| 守护日志 | 设备 `/data/local/tmp/voicekeyd.log` |

---

# 追加（2026-11-17 凌晨）：电脑端改成纯云端 ASR

## 链路

设备录音 → POST `http://<PC>:8765/upload` → ffmpeg 转 16k wav → 静音过滤 →
云 ASR → AI 整理 → 剪贴板 + Ctrl+V

**没有任何本地模型**，`faster-whisper` 相关代码已删除。

## 后端实测（11.3 秒真实录音）

| 后端 | ASR 耗时 | 说明 |
|---|---|---|
| Groq `whisper-large-v3-turbo` | **1.15 s** | 与 SayIt 同模型，断句更自然 |
| DeepSeek `/v1/tools/asr` | 2.45 s | 慢一倍，标点散 |

含 AI 整理（Groq `qwen/qwen3.8-27b`）端到端约 **3.4 s**。

## 踩坑

- **Groq 403 `error code 1010`**：Cloudflare 按 UA 拦 Python urllib，必须伪装浏览器 UA。
  修复在 `pc/asr_cloud.py` / `pc/polish.py` 的 `UA` 常量。
- **静音会幻觉**：whisper 对空录音会编出「作词。」「321。」。
  加了 RMS 门限（正常说话 ≈500，无人声 ≈190，阈值 250），见 `inkvoice.is_silent()`。

## 配置

| 文件 | 用途 |
|---|---|
| `pc/groq_key.txt` | Groq key（优先用这个） |
| `pc/deepseek_key.txt` | DeepSeek key（兜底） |
| `pc/hotwords.txt` | 热词，一行一个，拼进 whisper 的 prompt |
| `pc/out/receiver.log` | 接收/识别日志 |

## 自启

`pc/启动-静默.vbs`（pythonw，无窗口）已复制到
`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\VoiceKey接收服务.vbs`。

## 关于接 SayIt

- `sayit.exe` 没有任何监听端口（Tauri + WebView2，IPC 只对内部 webview），**没有可调用的外部接口**。
- 模拟 PTT（AltRight / 鼠标 XButton2）实测**不能**触发录音；SayIt 能正常手动用，说明它过滤了合成事件。
- 所以「手机当麦克风 + 绑 SayIt 热键」这条路只能在物理按键下成立，自动化不了。
- 当前方案用同一套模型（whisper-large-v3-turbo + qwen 整理）+ 自己的热词表，效果等价且 `sayit` 更新不受影响。

---

# 追加（2026-11-17 上午）：系统常驻 + 首次按键亮屏自愈

## 现在的行为

| 场景 | 表现 |
|---|---|
| 开机 | 系统按 `PERSISTENT` 自动拉起，守护不再反复唤醒 |
| 开机后**第一次**按键（屏幕是黑的） | 临时亮屏 → 1×1 透明壳把进程顶到前台拿到麦克风 → 录音 → 推送 → **4 秒后自动息屏** |
| 之后的按键 | 直接录音，**全程不亮屏**（实测按键瞬间 `mWakefulness=Asleep`） |
| 推送结果 | Toast「已推送 xxx.m4a」/「推送失败 …」（实测可见） |

关键实现：`KeyService.blessWithScreen()` —— 只在 `micBlessed == false` 时执行，
`su -c input keyevent 224` 亮屏、`am start .WakeActivity` 顶上来自愈、`postDelayed(4s)` 发 223 息屏。

## 静音幻觉的三重过滤（电脑端）

whisper 在没人声时会编句子，现在用三个条件同时过滤（`asr_cloud.py`）：

| 条件 | 判据 |
|---|---|
| 模型认为没人声 | `no_speech_prob >= 0.6` 丢弃 |
| 模型没把握 | `avg_logprob < -1.0` 丢弃 |
| 复读式幻觉 | `compression_ratio > 2.4` 丢弃 |

外加前置的能量门限：100ms 窗口 RMS≥300 且至少 5 个窗口（≥500ms）才算有声。
实测：空按键 →「(无内容)」不粘贴；真实录音 → 正常出字。

## 系统应用的坑

这台机器的 PackageManager **不会重新扫描 `/system/priv-app` 里被替换的 APK**：
换了多轮 APK，`dumpsys package` 里 versionCode 始终是 5、versionName 始终 0.5。

- **代码是新的**（dex 从当前 APK 加载，Toast 日志可证）
- **manifest 是旧的**（新加的 `SYSTEM_ALERT_WINDOW` 没注册进去）

所以：以后只改代码 → 换模块 APK + 重启即可；**改权限/组件 → 必须彻底卸载重装**（两次重启）。
