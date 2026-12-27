# 脑度中枢（PineGuard）—— 基于松果 CAM 的家庭门口 AI 中枢与局域网总控平台

> **OpenBMB 火种计划 S2 · 智能硬件赛道参赛作品**
> 基于 **OpenBMB 松果 CAM（AX630C / MaixCAM2 同源硬件）** + **MiniCPM 全系列多模态大模型** 打造的 24 小时低功耗家庭门口 AI 看护、文档 OCR 扫描、AI 助理与局域网设备总控中枢。

---

## 1. 项目亮点与核心能力

| 模块 | 核心实现 | 硬件与模型协同 |
|---|---|---|
| **门口 AI 分级看护** | 本地 NPU `YOLO11n` 实时过滤普通路过（实测 **43.1 FPS**）；人员停留超阈值后连拍 3 帧交由 **MiniCPM-V** 理解行为意图（快递/家人/徘徊/贴小广告），由确定性 Policy Gate 分级告警并触发录像 | AX630C 3.2 TOPS NPU + 8MP 摄像头 + MiniCPM-V 云端多模态 |
| **H.264 有声录像 & 画面翻转** | 支持手动/事件触发有声 MP4 录制（板端 PyAV `libx264` 转封装 `avc1 + AAC + faststart` + `HTTP 206` 分段流，浏览器/手机直接秒播）；支持硬件 ISP **正向 / 倒挂 180°** 一键切换 | 摄像头传感器 `hmirror/vflip` + 双麦 `arecord` + PyAV |
| **2.4 寸屏屏保、手势唤醒与一键呼叫** | 中文时钟天气屏保，**屏保四向滑动解锁 / 熄屏双击唤醒**直达原厂桌面；底部 **「一键呼叫家长」** 按钮触发网页/App 实时来电弹窗，接听即可视频查看与语音对话 | 2.4 寸电容触摸屏（evdev 底层监听）+ 1W 扬声器 + 双麦 |
| **文档与快递 OCR 扫描** | 镜头前放置快递单、发票或错题，调用 **MiniCPM-OCR** 一键结构化提取 Markdown，支持全屏编辑、分页历史检索与一键导出 | 8MP 摄像头 + MiniCPM-OCR |
| **家庭 AI 助理（Agent CPM）** | 支持自然语言编排中枢全部能力（查快递丢失时间、全屋巡检、生成门口日报、控设备）与外部 MCP 连接器扩展 | MiniCPM 文本模型 + 本地工具链 |
| **文件管理与密码锁 + 多介质存储** | 机身内存 / 外置 SD 卡 / NAS 网盘三介质筛选与按类型（录像/抓拍/录音/文档）分别配置存储目标；独立 **文件密码锁** 保护重要录像防误删 | eMMC + SD 卡 + WebDAV / SMB |
| **全屋局域网节点 & 蓝牙 & 远程直连** | 局域网设备 ARP 自动发现、在线监控、电脑 WOL 远程开机与安全重启/锁屏；通用蓝牙设备扫描连接；内置 Tailscale 一键扫码远程直连 | Wi-Fi 6 + 蓝牙 5.4 + Tailscale |
| **双端管理（Web + Flutter 安卓 App）** | 板端零构建原生响应式 Web 管理后台（白天/暗黑模式）+ 原生 Flutter 安卓客户端（已提供 Release APK），共用同一套 REST API | Python ThreadingHTTPServer + Flutter 3.24 |

---

## 2. 系统架构

```text
┌──────────────────────────────┐        ┌──────────────────────────────┐
│  Android 手机（Flutter App） │        │  电脑/手机浏览器（Web 后台）  │
│  实时画面｜喊话｜OCR｜AI｜总控│        │  密码登录｜全功能管理｜日志   │
└──────────────┬───────────────┘        └──────────────┬───────────────┘
               │      局域网直连 / Tailscale 加密直连     │
               └───────────────────┬───────────────────┘
                                   ▼
┌──────────────────────────────────────────────────────────────────────┐
│            松果 CAM 板端核心服务（Python 3 + MaixPy · :8000）         │
│  ┌────────────────┐  ┌────────────────┐  ┌────────────────────────┐ │
│  │ CameraService  │  │ Touch & LCD    │  │ REST API + Web UI      │ │
│  │ YOLO11n 43FPS  │  │ 屏保滑动解锁   │  │ 持久化 Session / Token │ │
│  │ 180°硬件翻转   │  │ 熄屏双击唤醒   │  │ HTTP 206 流式媒体回放  │ │
│  │ PyAV H.264录像 │  │ 一键呼叫实时聊 │  │ 文件密码锁 & 蓝牙管理  │ │
│  └───────┬────────┘  └───────┬────────┘  └───────────┬────────────┘ │
│          └───────────────────┼───────────────────────┘              │
│                              ▼                                      │
│  ┌────────────────────────────────────────────────────────────────┐ │
│  │ 规则引擎（Policy Gate）& 可插拔配置中心                         │ │
│  │ ① 模型源(MiniCPM/OpenAI兼容)  ② 存储源(机身/SD卡/WebDAV/SMB)   │ │
│  │ ③ 通知源(企微/飞书/钉钉)      ④ 全屋设备源(WOL/PC Agent/HA)    │ │
│  └────────────────────────────────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────────────────┘
```

---

## 3. 实机性能指标（松果 CAM 实测）

| 指标项 | 实测数据 | 备注 |
|---|---|---|
| 板端固件 | `maixcam2-2026-11-20-maixpy-v4.12.6` | OpenBMB 松果 CAM 原厂系统 |
| 本地 NPU 人形检测帧率 | **43.1 FPS** | `yolo11n_640x480_vnpu.axmodel` 持续巡逻 |
| 整机内存占用 | **153 MB / 447 MB**（剩余 281 MB） | 单进程托管，无多余常驻服务 |
| 持续运行芯片温度 | **39.4 °C** | 24 小时稳定运行无过热降频 |
| 录像封装格式 | **H.264 (`avc1`, `yuv420p`) + AAC** | 支持所有现代浏览器与手机原生播放 |

详细实测报告与脱敏运行日志见 [docs/TEST_REPORT.md](docs/TEST_REPORT.md) 与 [docs/trace_sample.jsonl](docs/trace_sample.jsonl)。

---

## 4. 目录结构

```text
pineguard/
├── board/                      # 松果 CAM 板端 Python 核心服务与 Web 后台
│   ├── main.py                 # 服务入口（自动写 busy 标记防 OTA 冲突）
│   ├── camera_service.py       # 摄像头单例、YOLO、H.264 录像、硬件翻转、触屏手势唤醒
│   ├── api_server.py           # REST API、HTTP 206 媒体流、持久化 Session、Tailscale 扫码
│   ├── ai_providers.py         # OpenAI 兼容多模型接入（MiniCPM-V / OCR / Text / VoxCPM2）
│   ├── storage_nas.py          # 机身 / SD 卡 / NAS 按类型存储与异步归档
│   ├── bluetooth_audio.py      # 通用蓝牙扫描、配对连接与音频输出切换
│   ├── lan_sentinel.py         # 局域网 ARP 发现、WOL 唤醒、天气定位
│   ├── notifiers.py            # 企业微信 / 飞书 / 钉钉 Webhook 推送
│   ├── policy.py               # 确定性风险分级与静音/威慑策略引擎
│   ├── config.py / db.py       # 密钥隔离配置存储（0600）与 SQLite 事件库
│   ├── config.example.json     # 脱敏配置模板
│   └── web/                    # 零构建响应式 Web 管理后台（index.html + logo.webp）
├── android_app/                # Flutter 3.24 原生安卓客户端
├── pc_agent/                   # Windows 电脑轻量受控端（可选）
├── docs/                       # 实测报告、脱敏 trace 样例与提交指南
└── .gitignore                  # 严格忽略密钥、会话、数据库、录像与编译产物
```

---

## 5. 快速复现（10 分钟部署）

### 5.1 松果 CAM 板端部署
1. 将 `board/` 上传至板端 `/maixapp/apps/pineguard/`；
2. 配置 `systemd` 服务 `/etc/systemd/system/pineguard.service`（保留 `LD_LIBRARY_PATH=/usr/local/lib:/usr/lib:/opt/lib:/opt/usr/lib:/soc/lib`）并启动：
   ```bash
   systemctl enable --now pineguard
   ```
3. 浏览器打开 `http://<板子IP>:8000/`（默认账号 `naodu`），在 **接口聚合** 中填入你的 MAP 平台 API Key（`https://api.modelbest.cn/v1`）即可启用全部 AI 能力。

### 5.2 安卓 App 编译与安装
```bash
cd android_app
flutter pub get
flutter build apk --release
```
安装生成的 `build/app/outputs/flutter-apk/app-release.apk`，输入 `http://<板子IP>:8000` 和账号密码即可直连。

---

## 6. 隐私与安全声明
- 所有 API Key、Webhook、NAS 密码、管理员密码哈希与登录会话均仅存于板端 `/data/pineguard/secrets.json` 与 `sessions.json`（`0600` 权限），Web 端默认掩码/星号隐藏，仓库中**零真实密钥、零隐私画面**；
- 严禁配置门锁自动开启类危险动作，模型输出仅作研判建议，所有动作受 Policy Gate 白名单约束。

## 7. 开源协议
MIT License
