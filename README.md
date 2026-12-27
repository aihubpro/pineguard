# 松果门卫（PineGuard）—— 家庭 AI 门口中枢与局域网总控服务器

> 基于 **OpenBMB 松果 CAM（Sipeed MaixCAM2 同源硬件）** + **MiniCPM 多模态大模型** 打造的家庭门口 AI 安防与局域网总控小服务器。
> 定位：**自带开箱即用的门口看护与录像核心 + TVBox 式四大可插拔配置源（模型源 / NAS 存储源 / 通知源 / 设备动作源）**。

## 1. 核心功能
- **本地 NPU + 云端 MiniCPM-V 分级看护**：板端 `YOLO11n` 实时过滤普通路过（实测 **~47 FPS**），有人在门口 ROI 区域停留超阈值时，抓拍调用 `MiniCPM-V-4.7` 识别身份与行为意图（快递外卖 / 家人 / 徘徊踩点 / 贴小广告 / 试拉门把手），并经 Policy Gate 确定性规则把关。
- **静音隐蔽 / 智能威慑 / 手动喊话三档切换**：默认静音隐蔽取证，随时在 Web 或安卓 App 一键切换。
- **事件 MP4 录像 + 家里 NAS 自动归档（无需 TF 卡）**：本地 1.5GB 断网兜底缓存 + 后台异步归档至家里 NAS（支持 WebDAV / SMB），高危录像自动加锁防覆盖。
- **2.4 寸屏「一键呼叫家长」+ 远程看门与对讲**：支持实时画面预览、手动抓拍、手动录像、语音播报与门口声音监听。
- **全屋联网设备总控与天气提醒**：局域网设备在线看板（电脑/NAS/电视/热水器/平板）、电脑 WOL 远程开机 & 安全重启/关机、联网降雨提醒、Home Assistant / HTTP 联动接口。
- **双端管理 + Tailscale 远程直连**：板端自带密码登录响应式 Web 后台 + **Flutter 安卓 App**，共用同一套标准 REST API。

## 2. 目录结构
```text
pineguard/
├── board/                  # 松果 CAM 板端 Python 核心服务 + 极简 Web 后台
├── pc_agent/               # 家里 Windows 电脑轻量局域网受控端（可选）
├── android_app/            # Flutter 安卓客户端（直连板端 API）
└── README.md
```

## 3. 快速部署（松果 CAM）
1. 将 `board/` 上传至板端 `/maixapp/apps/pineguard/`；
2. 配置 `systemd` 服务（确保保留 `LD_LIBRARY_PATH=/usr/local/lib:/usr/lib:/opt/lib:/opt/usr/lib:/soc/lib`）并启动：
   ```bash
   systemctl enable --now pineguard
   ```
3. 浏览器打开 `http://<板子IP>:8000/`（默认管理员密码 `pineguard`，登录后请立即修改）；
4. 在「配置中心」填入你的 MAP 平台个人 API Key（`https://api.modelbest.cn/v1`）、NAS WebDAV 地址、飞书机器人 Webhook，点击「测试」即可启用；
5. 出门在外：板端已预装 `tailscale`，执行 `tailscale up --advertise-routes=192.168.10.0/24` 即可远程加密直连。

## 4. 安卓 App 编译与安装
```bash
cd android_app
flutter pub get
flutter build apk --release
```
将生成的 `build/app/outputs/flutter-apk/app-release.apk` 安装到安卓手机，输入 `http://<板子IP或Tailscale IP>:8000` 和管理密码即可直连。

## 5. 隐私与安全声明
- 所有 API Key、Webhook、NAS 密码均保存在板端 `/data/pineguard/secrets.json`（`0600` 权限），Web/App 仅显示掩码；
- 本仓库不包含任何真实密钥、家庭地址或人脸/录像样本；
- 严禁配置门锁自动开启类动作，模型输出仅作为建议，所有动作受白名单与 Policy Gate 约束。

## 6. 开源协议
MIT License
