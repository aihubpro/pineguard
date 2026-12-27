<div align="center">
  <img src="docs/images/logo.png" alt="Naodu Hub / PineGuard Logo" width="110" />
  <h1>Naodu Hub · PineGuard</h1>
  <p><b>AI Doorway Smart Hub &amp; Home LAN Control Center powered by OpenBMB PineCAM &amp; MiniCPM Multimodal Models</b></p>
  <p>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="MIT License" /></a>
    <img src="https://img.shields.io/badge/Hardware-OpenBMB%20PineCAM%20%2F%20MaixCAM2-2563eb" alt="Hardware" />
    <img src="https://img.shields.io/badge/AI-MiniCPM--V%20%7C%20OCR%20%7C%20VoxCPM2-7c3aed" alt="MiniCPM" />
    <img src="https://img.shields.io/badge/Clients-Web%20UI%20%2B%20Flutter%20Android-10b981" alt="Clients" />
    <img src="https://img.shields.io/badge/NPU%20Speed-43.1%20FPS-f59e0b" alt="43.1 FPS" />
  </p>
  <p>
    <a href="README.md">简体中文</a> &nbsp;|&nbsp; <b>English</b>
  </p>
</div>

---

## Overview

**Naodu Hub (PineGuard)** is an open-source, 24/7 low-power AI doorway security hub and home LAN control server built on **OpenBMB PineCAM (Sipeed MaixCAM2 / AX630C)** and the **MiniCPM multimodal model family**.

It combines edge NPU vision (`YOLO11n` at **43.1–47.6 FPS**), cloud multimodal reasoning (**MiniCPM-V / MiniCPM-OCR / MiniCPM5 / VoxCPM2**), a 2.4-inch touchscreen UI, a zero-build responsive **Web Admin Console**, a native **Flutter Android App**, and an optional **Windows PC Control Agent** — all self-hosted with zero cloud subscription fees.

---

## Real Hardware & UI Showcase

### 1. PineCAM Real Device Photo (2.4-inch Screensaver · 4-Way Swipe Unlock · 1-Tap Call)

<div align="center">
  <img src="docs/images/hw_real_device.jpg" alt="PineCAM Real Device Running Naodu Hub Screensaver" width="82%" />
  <p><sub>Real PineCAM hardware running Naodu Hub: live clock, weather, armed status, NPU FPS, and bottom One-Tap Call button</sub></p>
</div>

### 2. Web Admin Console Screenshots (Captured Live from PineCAM)

| Home Dashboard (47.6 FPS / 40.4°C / 34% RAM) | DoorGuard (180° HW Flip · H.264 Recording · Intercom) |
| :---: | :---: |
| <img src="docs/images/web_dashboard.png" alt="Home Dashboard" width="100%" /> | <img src="docs/images/web_doorguard.png" alt="DoorGuard" width="100%" /> |

| Home AI Assistant (Agent CPM · 3-Column Workspace) | Document & Parcel OCR (MiniCPM-OCR) |
| :---: | :---: |
| <img src="docs/images/web_agent.png" alt="AI Assistant" width="100%" /> | <img src="docs/images/web_ocr.png" alt="OCR Scanner" width="100%" /> |

| File Manager (eMMC / SD / NAS & Password Lock) | Model Hub (OpenAI-Compatible Providers) |
| :---: | :---: |
| <img src="docs/images/web_files.png" alt="File Manager" width="100%" /> | <img src="docs/images/web_sources.png" alt="Model Hub" width="100%" /> |

<div align="center">
  <img src="docs/images/web_system.png" alt="System Settings · 6-Tab Full-Width Layout" width="82%" />
  <p><sub>6-Tab System Settings: General · Network &amp; Connections (WiFi / Tailscale QR / Bluetooth) · Storage · Notifications · Screen &amp; Power · Live Logs</sub></p>
</div>

---

## Architecture

```mermaid
flowchart TB
    subgraph Clients["Dual Clients (Unified REST API)"]
        Web["Web Admin UI<br/>Zero-build HTML/CSS/JS · Light & Dark Mode"]
        App["Flutter Android App<br/>Live View · Call Answer · OCR · AI · LAN Control"]
    end

    subgraph Board["PineCAM Core Service (Python 3 + MaixPy · :8000)"]
        Cam["CameraService Singleton<br/>YOLO11n 43.1FPS · 180° HW Flip · PyAV H.264 Recording"]
        LCD["2.4-inch Touchscreen & Audio<br/>Screensaver · 4-Way Swipe Unlock · Double-Tap Wake · 1-Tap Call"]
        API["REST API & Web Server<br/>Persistent Sessions · HTTP 206 Streaming · File Password Lock"]
        Policy["Policy Gate & Pluggable Config Hub<br/>Models · Storage · Notifiers · LAN Devices"]
    end

    subgraph External["Cloud AI & Home Infrastructure"]
        LLM["MiniCPM Models<br/>MiniCPM-V / MiniCPM-OCR / MiniCPM5 / VoxCPM2"]
        Storage["Multi-Tier Storage<br/>Internal eMMC / External SD / Home NAS (WebDAV·SMB)"]
        Notify["Alert Push<br/>WeCom / Feishu / DingTalk Webhooks"]
        LAN["Home LAN & Remote Access<br/>PC WOL & Power Control · Bluetooth · Tailscale QR Login"]
    end

    Web & App <-->|LAN / Tailscale| API
    API <--> Cam & LCD & Policy
    Policy <--> LLM & Storage & Notify & LAN
```

---

## Key Features

### 1. Edge-Cloud Doorway AI Guard & Video
- **Zero False Alarms**: Edge NPU runs `YOLO11n` at **43.1 FPS** to filter out brief passersby; once dwell time exceeds threshold, multi-frame snapshots are sent to **MiniCPM-V** for intent understanding (delivery, family, loitering, flyers) and gated by deterministic Policy Gate rules.
- **Browser-Native H.264 Recording**: Recordings are automatically transcoded on-board via `PyAV (libx264)` into **H.264 Constrained Baseline (`avc1`, `yuv420p`) + AAC + faststart** and served over **HTTP 206 Partial Content** for instant playback and seeking in browsers and mobile devices.
- **Hardware 180° Orientation Flip**: Zero-CPU ISP `hmirror + vflip` toggle for upside-down mounting — synced across live preview, snapshots, MP4 recordings, and AI/OCR pipelines.
- **Audio Modes & Remote Voice**: Instant toggle between **Silent / Smart Deterrent / Manual**, live doorway audio listening, push-to-talk intercom, and **VoxCPM2 / TTS** announcements.

### 2. 2.4-inch Touchscreen & Real-Time Doorbell Call
- **Gesture Wake**: Dedicated Linux `evdev` listener (`/dev/input/event1`) supports **4-way swipe unlock** on the screensaver and **double-tap wake** when the screen is off, smoothly restoring the native PineCAM launcher without dropping Web sessions.
- **One-Tap Call Parents**: Tapping the bottom call button rings the board and triggers a real-time incoming call popup (with live snapshot) on both Web UI and Flutter App for immediate video viewing and two-way voice response.

### 3. Document OCR & Home AI Assistant
- **Document & Parcel OCR**: Built-in presets for general documents, shipping labels, invoices, and study notes powered by **MiniCPM-OCR**, with full-screen Markdown editor, export, and paginated searchable history.
- **AI Assistant (Agent CPM)**: 3-column workspace supporting custom personas, built-in home tools (parcel lookup, house inspection, daily brief), external MCP/Webhook connectors, and scheduled cron jobs.

### 4. Multi-Tier Storage & File Password Lock
- **Per-Media Storage Routing**: Independently configure save destinations (**eMMC / SD Card / NAS WebDAV & SMB**) for videos, snapshots, audio, and OCR documents.
- **File Manager & Password Lock**: Filter by storage tier or media type, sync selected files to NAS/SD card, and protect locked evidence files with a dedicated **File Password Lock** separate from the login password.

### 5. LAN Sentinel, Model Hub & System Settings
- **Home LAN Control**: Real ARP discovery, live online monitor, PC **Wake-on-LAN (WOL)**, and token-authenticated reboot/lock/shutdown via `pc_agent/`.
- **Model Aggregation**: OpenAI-compatible multi-provider management with live model fetching and connection testing.
- **6-Tab System Settings**: General (device/weather/account/password lock/masked API token/time sync), Network & Connections (WiFi / Tailscale QR login / Bluetooth discoverable & pairing), Storage, Notifications & Rules, Screen & Power, and Live Logs.

### 6. Dual Clients (Web + Flutter Android)
- **Web Admin Console (`board/web/`)**: Single-file zero-build UI with Light/Dark themes.
- **Flutter Android App (`android_app/`)**: Native Material 3 client covering Home, DoorGuard, AI/OCR, Files/LAN, and Settings with incoming call alerts and 180° camera flip.

---

## Real Hardware Benchmarks (PineCAM)

| Metric | Measured Result | Notes |
|---|---|---|
| Firmware | `maixcam2-2026-11-20-maixpy-v4.12.6` | Official OpenBMB PineCAM OS |
| Edge NPU Inference | **43.1 FPS** | `yolo11n_640x480_vnpu.axmodel` continuous loop |
| Memory Footprint | **153 MB / 447 MB** (281 MB free) | Single lightweight Python process |
| SoC Temperature | **39.4 °C** | Stable 24/7 ambient operation |
| Video Format | **H.264 (`avc1`, `yuv420p`) + AAC** | Direct HTML5 `<video>` playback |

See [docs/TEST_REPORT.md](docs/TEST_REPORT.md) and [docs/trace_sample.jsonl](docs/trace_sample.jsonl) for full test results.

---

## Quick Start

### 1. Deploy on PineCAM Board
1. Copy `board/` to `/maixapp/apps/pineguard/` on the board.
2. Enable the `systemd` service (`pineguard.service`, preserving `LD_LIBRARY_PATH=/usr/local/lib:/usr/lib:/opt/lib:/opt/usr/lib:/soc/lib`):
   ```bash
   systemctl enable --now pineguard
   ```
3. Open `http://<BOARD_IP>:8000/` in your browser (default user: `naodu`) and configure your MAP API Key (`https://api.modelbest.cn/v1`) in **Model Sources**.

### 2. Build Flutter Android APK
```bash
cd android_app
flutter pub get
flutter build apk --release
```
Install `build/app/outputs/flutter-apk/app-release.apk` on your Android phone and connect to `http://<BOARD_IP>:8000`.

---

## Privacy, Security & License

- **Zero Secrets in Repo**: All real API keys, webhooks, NAS passwords, password hashes, and login sessions are stored exclusively on-device in `/data/pineguard/` (`0600` permissions).
- **Safety Guardrails**: AI outputs are strictly advisory; high-risk actions such as smart door unlocking are prohibited by design.
- **License & Copyright**: Original source code in this repository is released under the [MIT License](LICENSE). Copyright © 2026 [aihubpro](https://github.com/aihubpro).
- **Third-Party Trademarks & Acknowledgments**: OpenBMB, MiniCPM, Sipeed, MaixCAM2, MaixPy, PyAV, FFmpeg, Flutter, Tailscale, YOLO, and all other referenced product names, trademarks, and open-source components belong to their respective owners and remain governed by their original licenses. This is an independent open-source project that integrates with those platforms strictly through their public APIs and open-source licenses.
