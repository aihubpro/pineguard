<div align="center">
  <img src="docs/images/logo.png" alt="Naodu Hub / PineGuard Logo" width="110" />
  <h1>脑度中枢 · PineGuard</h1>
  <p><b>基于 OpenBMB 松果 CAM 与 MiniCPM 全系列多模态大模型的家庭门口 AI 中枢与局域网总控平台</b></p>
  <p>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="MIT License" /></a>
    <img src="https://img.shields.io/badge/Hardware-OpenBMB%20PineCAM%20%2F%20MaixCAM2-2563eb" alt="Hardware" />
    <img src="https://img.shields.io/badge/AI-MiniCPM--V%20%7C%20OCR%20%7C%20VoxCPM2-7c3aed" alt="MiniCPM" />
    <img src="https://img.shields.io/badge/Clients-Web%20UI%20%2B%20Flutter%20Android-10b981" alt="Clients" />
    <img src="https://img.shields.io/badge/NPU%20Speed-43.1%20FPS-f59e0b" alt="43.1 FPS" />
  </p>
  <p>
    <b>简体中文</b> &nbsp;|&nbsp; <a href="README_EN.md">English</a>
  </p>
</div>

---

## 项目简介

**脑度中枢（PineGuard）** 是面向 **OpenBMB 火种计划 S2 · 智能硬件赛道** 打造的 24 小时低功耗家庭 AI 门口中枢与局域网总控服务器。

它将 **OpenBMB 松果 CAM（AX630C / MaixCAM2 同源硬件）** 的端侧 3.2 TOPS NPU、8MP 摄像头、2.4 寸电容触控屏、双麦克风与扬声器，与云端 **MiniCPM 多模态大模型家族**深度结合，提供 **Web 管理后台 + Flutter 原生安卓 App + Windows 电脑受控端** 三端协同体验，开箱即用、零云端订阅费、数据完全掌握在自己手中。

---

## 实机与核心界面展示

### 1. 松果 CAM 真机实拍（2.4 寸中文屏保 · 四向滑动解锁 · 一键呼叫家长）

<div align="center">
  <img src="docs/images/hw_real_device.jpg" alt="松果 CAM 真机实拍：2.4 寸中文屏保与一键呼叫家长" width="82%" />
  <p><sub>松果 CAM 实体运行实拍：实时显示时钟、天气、布防状态、NPU 帧率与底部「一键呼叫家长」触控按钮</sub></p>
</div>

### 2. Web 管理后台核心页面（实机 1920×1080 截屏）

| 我的家 · 实时监控看板（47.6 FPS / 40.4°C） | 门口看护 · 倒挂 180° 翻转 & H.264 有声录像 |
| :---: | :---: |
| <img src="docs/images/web_dashboard.png" alt="我的家仪表盘" width="100%" /> | <img src="docs/images/web_doorguard.png" alt="门口看护" width="100%" /> |

| 家庭 AI 助理（Agent CPM · 三栏工作区） | 文档与快递 OCR 扫描（MiniCPM-OCR） |
| :---: | :---: |
| <img src="docs/images/web_agent.png" alt="家庭 AI 助理" width="100%" /> | <img src="docs/images/web_ocr.png" alt="文档扫描 OCR" width="100%" /> |

| 文件管理 · 三介质筛选与独立密码锁 | 模型接口聚合（OpenAI 兼容多模型源） |
| :---: | :---: |
| <img src="docs/images/web_files.png" alt="文件管理与密码锁" width="100%" /> | <img src="docs/images/web_sources.png" alt="模型接口聚合" width="100%" /> |

<div align="center">
  <img src="docs/images/web_system.png" alt="系统设置 · 6 栏全宽配置与屏幕电源管理" width="82%" />
  <p><sub>系统设置：常规信息 / 网络与连接（WiFi·Tailscale扫码·蓝牙） / 存储配置 / 通知与规则 / 屏幕与电源 / 运行日志</sub></p>
</div>

---

## 系统架构

```mermaid
flowchart TB
    subgraph Clients["双端控制界面（共用统一 REST API）"]
        Web["Web 管理后台<br/>零构建原生 HTML/CSS/JS · 白天/暗黑主题"]
        App["Flutter 安卓 App<br/>原生客户端 · 实时看门/来电接听/OCR/AI/总控"]
    end

    subgraph Board["松果 CAM 板端核心服务（Python 3 + MaixPy · :8000）"]
        Cam["CameraService 硬件单例<br/>YOLO11n 43.1FPS · 180°硬件翻转 · PyAV H.264 录像"]
        LCD["2.4 寸触控屏 & 音频<br/>中文屏保 · 四向滑动解锁 · 熄屏双击唤醒 · 一键呼叫"]
        API["REST API & Web Server<br/>持久化 Session · HTTP 206 流式播放 · 文件密码锁"]
        Policy["Policy Gate 规则引擎 & 可插拔配置中心<br/>模型源 · 存储源 · 通知源 · 全屋设备源"]
    end

    subgraph External["云端大模型 & 家庭基础设施"]
        LLM["MiniCPM 云端大模型<br/>MiniCPM-V / MiniCPM-OCR / MiniCPM5 / VoxCPM2"]
        Storage["多介质存储<br/>机身 eMMC / 外置 SD 卡 / 家庭 NAS (WebDAV·SMB)"]
        Notify["即时告警推送<br/>企业微信 / 飞书 / 钉钉机器人"]
        LAN["全屋局域网 & 远程组网<br/>电脑 WOL/关机重启 · 蓝牙 · Tailscale 扫码直连"]
    end

    Web & App <-->|局域网 / Tailscale| API
    API <--> Cam & LCD & Policy
    Policy <--> LLM & Storage & Notify & LAN
```

---

## 全功能清单

### 1. 门口 AI 分级看护与音视频
- **端云协同零误报**：板端 NPU 跑 `YOLO11n`（实测 **43.1 FPS**）过滤普通路过；人员在门口 ROI 区域停留超阈值后连拍多帧交由 **MiniCPM-V** 理解行为意图（快递外卖 / 家人 / 徘徊 / 贴小广告），再经确定性 Policy Gate 分级告警。
- **H.264 有声录像 + 浏览器原生秒播**：录制结束后自动由板端 `PyAV (libx264)` 转封装为标准 **H.264 Constrained Baseline (`avc1`, `yuv420p`) + AAC + faststart**，配合服务端 **HTTP 206 Range** 分段流，电脑浏览器与手机双击直接流畅播放与拖动进度条。
- **硬件级画面翻转（正向 / 倒挂 180°）**：调用摄像头 ISP 硬件 `hmirror + vflip`，倒挂安装场景一键切换，零 CPU 损耗，实时预览、抓拍、录像与识别同步生效。
- **三档声音模式与远程喊话**：支持 **静音隐蔽 / 智能威慑 / 手动外放** 随时切换，支持外放音量/收音灵敏度调节、实时监听、按住语音对讲以及 **VoxCPM2 / 免费中文语音** 远程喊话。

### 2. 2.4 寸触控屏交互与一键呼叫实时通话
- **中文时钟天气屏保 & 手势唤醒**：底层 evdev 监听 `/dev/input/event1`，支持 **屏保四向滑动解锁（上下左右滑均可）** 与 **熄屏双击唤醒**，平滑回到松果 CAM 原厂系统桌面，且持久化登录态不掉线。
- **一键呼叫家长 → 实时对话**：点击屏幕底部「一键呼叫家长」按钮，板端响铃并向 Web 端与安卓 App 弹出带门口抓拍图的来电窗口，家长一键接听即可查看实时画面并语音沟通。

### 3. 文档 OCR 扫描与家庭 AI 助理
- **文档与快递 OCR 扫描**：支持通用文档、快递单、发票收据、错题整理四种场景预设，调用 **MiniCPM-OCR** 一键输出结构化 Markdown，支持**全屏阅读编辑**、复制、导出以及**带筛选和分页的识别历史**。
- **家庭 AI 助理（Agent CPM）**：三栏式对话工作区，支持多角色切换（全屋大管家 / 门口安防官 / 文档整理师）、内置技能包、外部 MCP / Webhook 连接器与后台定时任务（每晚门口日报、早间降雨提醒）。

### 4. 文件管理、多介质存储与文件密码锁
- **按类型独立配置存储位置**：录像、抓拍、录音、OCR 文档均可分别勾选保存到 **机身内存 / 外置 SD 卡 / NAS 网盘（WebDAV·SMB）**，在门口看护与文档扫描页亦可一键勾选。
- **三介质可视化筛选**：文件管理顶部三张存储卡片点击即切换对应存储视图，支持按勾选同步至 NAS / SD 卡。
- **独立文件密码锁**：与登录密码分离，高危事件与重要录像加锁保护，解锁或删除前需验证文件密码锁，防误删。

### 5. 全屋节点、接口聚合与大厂级系统设置
- **全屋局域网节点**：ARP 自动扫描发现局域网真实设备，实时监测在线状态，支持电脑 **WOL 远程开机** 以及配合 `pc_agent/` 实现安全重启、锁屏与关机。
- **模型接口聚合**：OpenAI 兼容多模型管理，一键拉取远程模型列表、连通性测试与默认视觉/文本角色绑定。
- **6 栏精简系统设置**：常规信息（设备/天气/账号/文件密码锁/带 👁 隐藏的 API Token/校时）、网络与连接（WiFi 扫描连接 / Tailscale 一键扫码登录 / 通用蓝牙可被发现与扫描连接）、存储配置、通知与规则、屏幕与电源、实时运行日志。

### 6. 双端客户端覆盖
- **Web 管理后台（`board/web/`）**：单页零构建、自适应桌面与移动端，支持白天 / 暗黑主题切换。
- **Flutter 原生安卓 App（`android_app/`）**：Material 3 设计，包含「我的家 / 看门 / AI·OCR / 文件·节点 / 设置」五大模块，支持全局来电弹窗接听与 180° 画面翻转，已验证编译出 Release APK。

---

## 实机性能基线（松果 CAM 实测）

| 监测项 | 实测数据 | 说明 |
|---|---|---|
| 系统固件 | `maixcam2-2026-11-20-maixpy-v4.12.6` | OpenBMB 松果 CAM 原厂系统 |
| 本地 NPU 推理速度 | **43.1 FPS** | `yolo11n_640x480_vnpu.axmodel` 实时持续检测 |
| 整机内存占用 | **153 MB / 447 MB**（可用 281 MB） | 单进程轻量托管，无 OOM 风险 |
| 持续运行温度 | **39.4 °C** | 室温 24 小时稳定运行 |
| 录像格式 | **H.264 (`avc1`, `yuv420p`) + AAC** | 网页与手机原生直接播放 |

更多实测记录与脱敏日志见 [docs/TEST_REPORT.md](docs/TEST_REPORT.md) 与 [docs/trace_sample.jsonl](docs/trace_sample.jsonl)。

---

## 目录结构

```text
pineguard/
├── board/                      # 松果 CAM 板端 Python 核心服务 + Web 后台
│   ├── main.py                 # 服务入口（自动写 busy 标记防 OTA 冲突）
│   ├── camera_service.py       # 摄像头单例、YOLO、H.264 录像、硬件翻转、触屏手势唤醒
│   ├── api_server.py           # REST API、HTTP 206 流式播放、持久化 Session、Tailscale 扫码
│   ├── ai_providers.py         # OpenAI 兼容多模型适配（MiniCPM-V / OCR / Text / VoxCPM2）
│   ├── storage_nas.py          # 机身 / SD 卡 / NAS 按类型存储与异步归档
│   ├── bluetooth_audio.py      # 通用蓝牙扫描、配对连接与输出切换
│   ├── lan_sentinel.py         # 局域网 ARP 发现、WOL 唤醒与天气定位
│   ├── notifiers.py            # 企业微信 / 飞书 / 钉钉 Webhook 推送
│   ├── policy.py               # 确定性风险分级与声音策略引擎
│   ├── config.py / db.py       # 密钥隔离配置（0600）与 SQLite 事件库
│   ├── config.example.json     # 脱敏配置模板
│   └── web/                    # 零构建响应式 Web 管理后台（index.html + logo.webp）
├── android_app/                # Flutter 3.24 原生安卓客户端
├── pc_agent/                   # Windows 电脑轻量受控端（可选）
├── docs/                       # 实机测试报告、脱敏 trace 样例与火种计划提交指南
├── LICENSE                     # MIT 开源协议
├── README.md                   # 中文说明文档
└── README_EN.md                # English Documentation
```

---

## 快速部署

### 1. 松果 CAM 板端部署
1. 将 `board/` 上传至板端 `/maixapp/apps/pineguard/`；
2. 创建 `systemd` 服务 `/etc/systemd/system/pineguard.service`（注意保留 `LD_LIBRARY_PATH=/usr/local/lib:/usr/lib:/opt/lib:/opt/usr/lib:/soc/lib`）并启动：
   ```bash
   systemctl enable --now pineguard
   ```
3. 浏览器访问 `http://<板子IP>:8000/`（默认账号 `naodu`），在 **接口聚合** 填入你的 MAP 平台 API Key（`https://api.modelbest.cn/v1`）即可使用。

### 2. Flutter 安卓客户端编译
```bash
cd android_app
flutter pub get
flutter build apk --release
```
安装生成的 `build/app/outputs/flutter-apk/app-release.apk`，输入 `http://<板子IP或Tailscale IP>:8000` 和账号密码即可直连。

### 3. Windows 电脑受控端（可选）
```bash
cd pc_agent
python pc_control_agent.py
```
仅监听局域网并强制 Token 校验，用于配合板端实现安全重启、锁屏与关机。

---

## 隐私、安全与版权声明

- **密钥与隐私隔离**：所有真实 API Key、Webhook、NAS 密码、管理员密码哈希与会话文件均仅存于板端 `/data/pineguard/`（`0600` 权限），本仓库不包含任何真实密钥、家庭地址或人脸录像样本。
- **安全红线**：模型输出仅作为意图研判与建议，严禁接入自动开锁类高危动作；所有设备控制均受白名单与确认机制约束。
- **开源协议与版权**：本项目原创代码基于 [MIT License](LICENSE) 开源发布，Copyright © 2026 [aihubpro](https://github.com/aihubpro)。欢迎学习、二次开发与交流，使用或衍生分发请保留原版权与协议声明。
- **第三方商标与开源组件致谢**：文中提及的 OpenBMB、MiniCPM、Sipeed、MaixCAM2、MaixPy、PyAV、FFmpeg、Flutter、Tailscale、YOLO 等名称、商标与软件组件均归各自版权方与开源社区所有，并遵循其原有开源许可协议；本项目为独立开源社区作品，仅在合规接口与开源许可范围内进行集成与调用。
