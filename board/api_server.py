"""Lightweight ThreadingHTTPServer exposing PineGuard REST API and Web Admin UI."""
import json
import os
import secrets as py_secrets
import shutil
import subprocess
import threading
import time
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional
from urllib.parse import parse_qs, urlparse

from config import ConfigStore
from db import Database
from ai_providers import AIProviderManager
from storage_nas import StorageManager
from notifiers import NotifierManager
from lan_sentinel import LanSentinel
from camera_service import CameraService

WEB_DIR = Path(__file__).resolve().parent / "web"


def _read_hw_telemetry() -> Dict[str, Any]:
    temp_c = None
    try:
        raw = Path("/sys/class/thermal/thermal_zone0/temp").read_text().strip()
        temp_c = round(int(raw) / 1000.0, 1)
    except Exception:
        pass

    wifi_ssid = ""
    wifi_signal = None
    try:
        r = subprocess.run(["iw", "dev", "wlan0", "link"], capture_output=True, text=True, timeout=2)
        for line in r.stdout.splitlines():
            s = line.strip()
            if s.startswith("SSID:"):
                wifi_ssid = s.split(":", 1)[1].strip()
            elif s.startswith("signal:"):
                parts = s.split()
                if len(parts) >= 2:
                    wifi_signal = int(parts[1])
    except Exception:
        pass

    mac = ""
    try:
        mac = Path("/sys/class/net/wlan0/address").read_text().strip()
    except Exception:
        pass

    fw = ""
    try:
        fw = Path("/boot/ver").read_text().strip()
    except Exception:
        pass

    ts_ip = ""
    ts_online = False
    try:
        r = subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True, timeout=2)
        if r.returncode == 0 and r.stdout.strip():
            ts_ip = r.stdout.strip().splitlines()[0]
            ts_online = True
    except Exception:
        pass

    return {
        "cpu_temp_c": temp_c,
        "wifi_ssid": wifi_ssid,
        "wifi_signal_dbm": wifi_signal,
        "mac": mac,
        "firmware_ver": fw,
        "tailscale_ip": ts_ip,
        "tailscale_online": ts_online,
    }


def _read_mem_mb() -> Dict[str, Any]:
    try:
        info = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            parts = line.split()
            if len(parts) >= 2:
                info[parts[0].rstrip(":")] = int(parts[1]) // 1024
        return {
            "total_mb": info.get("MemTotal", 0),
            "available_mb": info.get("MemAvailable", 0),
        }
    except Exception:
        return {"total_mb": 0, "available_mb": 0}


class PineGuardContext:
    def __init__(
        self,
        cfg: ConfigStore,
        db: Database,
        ai_mgr: AIProviderManager,
        storage: StorageManager,
        notifier: NotifierManager,
        sentinel: LanSentinel,
        cam: CameraService,
        ip_getter: Callable[[], str],
        bt_audio: Any = None,
    ):
        self.cfg = cfg
        self.db = db
        self.ai = ai_mgr
        self.storage = storage
        self.notifier = notifier
        self.sentinel = sentinel
        self.cam = cam
        self.bt = bt_audio
        self.get_ip = ip_getter
        self._sess_lock = threading.Lock()
        self._sess_path = cfg.data_dir / "sessions.json"
        self.sessions: Dict[str, float] = self._load_sessions()
        self.started_at = time.time()

    def _load_sessions(self) -> Dict[str, float]:
        try:
            if self._sess_path.exists():
                raw = json.loads(self._sess_path.read_text(encoding="utf-8"))
                now = time.time()
                return {k: float(v) for k, v in raw.items() if float(v) > now}
        except Exception:
            pass
        return {}

    def _save_sessions(self) -> None:
        try:
            now = time.time()
            alive = {k: v for k, v in self.sessions.items() if v > now}
            self.sessions = alive
            self._sess_path.parent.mkdir(parents=True, exist_ok=True)
            self._sess_path.write_text(json.dumps(alive), encoding="utf-8")
            try:
                os.chmod(self._sess_path, 0o600)
            except OSError:
                pass
        except Exception:
            pass

    def create_session(self, ttl_sec: int = 7 * 86400) -> str:
        sid = py_secrets.token_urlsafe(24)
        with self._sess_lock:
            self.sessions[sid] = time.time() + ttl_sec
            self._save_sessions()
        return sid

    def remove_session(self, sid: str) -> None:
        with self._sess_lock:
            if sid in self.sessions:
                self.sessions.pop(sid, None)
                self._save_sessions()


def make_handler(ctx: PineGuardContext):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            pass  # keep console clean

        def _send_json(self, code: int, obj: Any, extra_headers: Optional[Dict[str, str]] = None) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0 or length > 5 * 1024 * 1024:
                return {}
            raw = self.rfile.read(length)
            try:
                return json.loads(raw.decode("utf-8"))
            except Exception:
                return {}

        def _is_authed(self) -> bool:
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Bearer "):
                tok = auth[7:].strip()
                if ctx.cfg.verify_api_token(tok):
                    return True
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            if "token" in qs and ctx.cfg.verify_api_token(qs["token"][0]):
                return True
            cookie_hdr = self.headers.get("Cookie", "")
            if cookie_hdr:
                c = cookies.SimpleCookie()
                c.load(cookie_hdr)
                if "pg_sid" in c:
                    sid = c["pg_sid"].value
                    exp = ctx.sessions.get(sid, 0)
                    if exp > time.time():
                        return True
            return False

        def _require_auth(self) -> bool:
            if not self._is_authed():
                self._send_json(401, {"ok": False, "error": "未登录或 Token 无效"})
                return False
            return True

        def do_OPTIONS(self) -> None:
            self._send_json(200, {"ok": True})

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path in ("/logo.webp", "/favicon.ico"):
                logo_path = WEB_DIR / "logo.webp"
                if logo_path.exists():
                    data = logo_path.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/webp")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "public, max-age=86400")
                    self.end_headers()
                    self.wfile.write(data)
                    return

            if path in ("/", "/admin", "/index.html"):
                html_path = WEB_DIR / "index.html"
                data = html_path.read_bytes() if html_path.exists() else b"<h1>Naodu Hub</h1>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return

            if path == "/api/v1/health":
                disk = shutil.disk_usage(ctx.cfg.data_dir)
                cfg = ctx.cfg.get()
                hw = _read_hw_telemetry()
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "device_name": cfg.get("device_name", "脑度中枢 · 玄关"),
                        "ip": ctx.get_ip(),
                        "uptime_sec": int(time.time() - ctx.started_at),
                        "armed": cfg.get("armed", True),
                        "audio_mode": cfg.get("audio_mode", "silent"),
                        "speaker_volume": int(cfg.get("speaker_volume", 75)),
                        "mic_gain": int(cfg.get("mic_gain", 65)),
                        "screen_mode": cfg.get("screen_mode", "normal"),
                        "camera_flip": bool(cfg.get("camera_flip", False)),
                        "camera_ready": ctx.cam.hardware_ready,
                        "fps": ctx.cam.fps,
                        "person_count": ctx.cam.last_person_count,
                        "recording": ctx.cam.is_recording(),
                        "recording_sec": ctx.cam.recording_seconds(),
                        "audio_recording": ctx.cam.is_audio_recording(),
                        "audio_recording_sec": ctx.cam.audio_recording_seconds(),
                        "active_call": ctx.cam.get_active_call(),
                        "sd_card": ctx.storage.detect_sd_card(),
                        "memory": _read_mem_mb(),
                        "disk_total_gb": round(disk.total / (1024 ** 3), 1),
                        "disk_free_gb": round(disk.free / (1024 ** 3), 2),
                        "cache_mb": ctx.storage.cache_usage_mb(),
                        "nas_status": ctx.storage.last_sync_status,
                        "nas_configured": ctx.cfg.get_section("storage").get("nas_type", "none") != "none",
                        "storage_targets": {
                            "default": ctx.storage.get_targets("default"),
                            "videos": ctx.storage.get_targets("videos"),
                            "snapshots": ctx.storage.get_targets("snapshots"),
                            "audio": ctx.storage.get_targets("audio"),
                            "doorguard": ctx.storage.get_targets("videos"),
                            "ocr": ctx.storage.get_targets("ocr"),
                        },
                        "weather": ctx.sentinel.weather_info,
                        "hw": hw,
                    },
                )
                return

            if not self._require_auth():
                return

            if path == "/api/v1/auth/me":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "username": ctx.cfg.get_secret("admin_user") or "naodu",
                        "api_token": ctx.cfg.get_api_token(),
                    },
                )
                return

            if path == "/api/v1/camera/snapshot":
                jpg = ctx.cam.get_latest_jpeg()
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(jpg)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(jpg)
                return

            if path == "/api/v1/camera/stream":
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    while True:
                        jpg = ctx.cam.get_latest_jpeg()
                        part = (
                            b"--frame\r\n"
                            b"Content-Type: image/jpeg\r\n"
                            + f"Content-Length: {len(jpg)}\r\n\r\n".encode("ascii")
                            + jpg
                            + b"\r\n"
                        )
                        self.wfile.write(part)
                        self.wfile.flush()
                        time.sleep(0.16)
                except Exception:
                    return

            if path == "/api/v1/audio/stream":
                import struct
                # Streaming WAV header with max data size so browser <audio> plays continuously
                sr, ch, bits = 16000, 1, 16
                byte_rate = sr * ch * (bits // 8)
                block_align = ch * (bits // 8)
                data_sz = 0x7FFFF000
                hdr = struct.pack(
                    "<4sI4s4sIHHIIHH4sI",
                    b"RIFF", data_sz + 36, b"WAVE",
                    b"fmt ", 16, 1, ch, sr, byte_rate, block_align, bits,
                    b"data", data_sz,
                )
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                proc = None
                try:
                    self.wfile.write(hdr)
                    self.wfile.flush()
                    proc = subprocess.Popen(
                        ["/usr/bin/arecord", "-q", "-D", "plughw:0,0", "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw"],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                    )
                    while True:
                        chunk = proc.stdout.read(4096) if proc.stdout else b""
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        self.wfile.flush()
                except Exception:
                    pass
                finally:
                    if proc is not None:
                        try:
                            proc.terminate()
                            proc.wait(timeout=2)
                        except Exception:
                            try:
                                proc.kill()
                            except Exception:
                                pass
                return

            if path == "/api/v1/audio/listen":
                sec = float(qs.get("sec", ["3"])[0])
                wav = ctx.cam.record_mic_clip(sec)
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(wav)))
                self.end_headers()
                self.wfile.write(wav)
                return

            if path == "/api/v1/events":
                limit = int(qs.get("limit", ["50"])[0])
                risk = qs.get("risk", [""])[0]
                locked = qs.get("locked", ["0"])[0] == "1"
                items = ctx.db.list_events(limit=limit, risk_level=risk, locked_only=locked)
                self._send_json(200, {"ok": True, "events": items, "has_delete_password": ctx.cfg.has_delete_password()})
                return

            if path == "/api/v1/files":
                kind = qs.get("kind", ["all"])[0]
                loc = qs.get("location", ["all"])[0]
                self._send_json(200, {
                    "ok": True,
                    "files": ctx.storage.list_files(kind, loc),
                    "sd_card": ctx.storage.detect_sd_card(),
                    "cache_mb": ctx.storage.cache_usage_mb(),
                    "has_delete_password": ctx.cfg.has_delete_password(),
                })
                return

            if path.startswith("/api/v1/media/"):
                parts = path[len("/api/v1/media/"):].split("/", 1)
                if len(parts) != 2 or parts[0] not in ("snapshots", "videos", "audio", "ocr"):
                    self._send_json(404, {"ok": False, "error": "媒体路径无效"})
                    return
                fpath = ctx.storage.resolve_media(parts[0], parts[1])
                if not fpath:
                    self._send_json(404, {"ok": False, "error": "文件不存在或已归档至 NAS"})
                    return
                ctype = {"snapshots": "image/jpeg", "videos": "video/mp4", "audio": "audio/wav", "ocr": "text/markdown; charset=utf-8"}[parts[0]]
                file_size = fpath.stat().st_size
                range_hdr = self.headers.get("Range", "")
                if range_hdr.startswith("bytes="):
                    try:
                        spec = range_hdr[6:].split(",")[0].strip()
                        start_s, end_s = spec.split("-", 1)
                        start = int(start_s) if start_s else 0
                        end = int(end_s) if end_s else file_size - 1
                        start = max(0, min(start, file_size - 1))
                        end = max(start, min(end, file_size - 1))
                        length = end - start + 1
                        self.send_response(206)
                        self.send_header("Content-Type", ctype)
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                        self.send_header("Content-Length", str(length))
                        self.end_headers()
                        with fpath.open("rb") as fp:
                            fp.seek(start)
                            rem = length
                            while rem > 0:
                                chunk = fp.read(min(65536, rem))
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
                                rem -= len(chunk)
                        return
                    except Exception:
                        pass
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(file_size))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()
                with fpath.open("rb") as fp:
                    while True:
                        chunk = fp.read(65536)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                return

            if path == "/api/v1/lan/discover":
                self._send_json(200, {"ok": True, "neighbors": ctx.sentinel.discover_lan_neighbors()})
                return

            if path == "/api/v1/lan/devices":
                cfg_devs = {d["id"]: d for d in (ctx.cfg.get_section("lan_devices") or [])}
                status_rows = {r["id"]: r for r in ctx.db.list_lan_status()}
                merged = []
                for did, d in cfg_devs.items():
                    st = status_rows.get(did, {})
                    merged.append(
                        {
                            **d,
                            "online": bool(st.get("online", 0)),
                            "last_seen": st.get("last_seen", 0),
                            "checked_at": st.get("checked_at", 0),
                        }
                    )
                self._send_json(200, {"ok": True, "devices": merged, "weather": ctx.sentinel.weather_info})
                return

            if path == "/api/v1/assistant/sessions":
                self._send_json(200, {"ok": True, "sessions": ctx.db.list_chat_sessions(40)})
                return

            if path.startswith("/api/v1/assistant/sessions/"):
                sid = path.split("/")[5]
                self._send_json(200, {"ok": True, "session_id": sid, "messages": ctx.db.list_chat_messages(sid)})
                return

            if path == "/api/v1/config":
                self._send_json(200, {"ok": True, "config": ctx.cfg.get_masked_summary()})
                return

            if path == "/api/v1/modules":
                self._send_json(200, {"ok": True, "modules": ctx.cfg.get_section("modules") or {}})
                return

            if path == "/api/v1/bluetooth/status":
                self._send_json(200, ctx.bt.get_status() if ctx.bt else {"ok": False, "error": "蓝牙模块未加载"})
                return

            if path == "/api/v1/system/wifi":
                ssid, freq, ip_s = "", "", ctx.get_ip()
                saved = []
                if os.path.exists("/usr/sbin/wpa_cli"):
                    try:
                        r = subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "status"], capture_output=True, text=True, timeout=4)
                        for ln in r.stdout.splitlines():
                            if ln.startswith("ssid="):
                                ssid = ln.split("=", 1)[1].strip()
                            elif ln.startswith("freq="):
                                freq = ln.split("=", 1)[1].strip()
                        r2 = subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "list_networks"], capture_output=True, text=True, timeout=4)
                        for ln in r2.stdout.splitlines()[1:]:
                            parts = ln.split("\t")
                            if len(parts) >= 2 and parts[1].strip():
                                saved.append({"id": parts[0].strip(), "ssid": parts[1].strip(), "current": "CURRENT" in ln})
                    except Exception:
                        pass
                brightness = 50
                pwm_dc = Path("/sys/class/pwm/pwmchip0/pwm3/duty_cycle")
                if pwm_dc.exists():
                    try:
                        brightness = max(0, min(100, int(int(pwm_dc.read_text().strip()) / 1000)))
                    except Exception:
                        pass
                self._send_json(200, {"ok": True, "ssid": ssid, "freq": freq, "ip": ip_s, "saved": saved, "brightness": brightness})
                return

            if path == "/api/v1/system/backup":
                raw = json.dumps(ctx.cfg.get_masked_summary(), ensure_ascii=False, indent=2).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="naodu_config_backup.json"')
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if path == "/api/v1/system/wifi":
                ssid, freq, ip_s = "", "", ctx.get_ip()
                saved = []
                if os.path.exists("/usr/sbin/wpa_cli"):
                    try:
                        r = subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "status"], capture_output=True, text=True, timeout=4)
                        for ln in r.stdout.splitlines():
                            if ln.startswith("ssid="):
                                ssid = ln.split("=", 1)[1].strip()
                            elif ln.startswith("freq="):
                                freq = ln.split("=", 1)[1].strip()
                        r2 = subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "list_networks"], capture_output=True, text=True, timeout=4)
                        for ln in r2.stdout.splitlines()[1:]:
                            parts = ln.split("\t")
                            if len(parts) >= 2 and parts[1].strip():
                                saved.append({"id": parts[0].strip(), "ssid": parts[1].strip(), "current": "CURRENT" in ln})
                    except Exception:
                        pass
                brightness = 50
                pwm_dc = Path("/sys/class/pwm/pwmchip0/pwm3/duty_cycle")
                if pwm_dc.exists():
                    try:
                        brightness = max(0, min(100, int(int(pwm_dc.read_text().strip()) / 1000)))
                    except Exception:
                        pass
                self._send_json(200, {"ok": True, "ssid": ssid, "freq": freq, "ip": ip_s, "saved": saved, "brightness": brightness})
                return

            if path == "/api/v1/system/backup":
                raw = json.dumps(ctx.cfg.get_masked_summary(), ensure_ascii=False, indent=2).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="naodu_config_backup.json"')
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if path == "/api/v1/system/info":
                ts_ip = ""
                ts_online = False
                try:
                    r = subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True, timeout=3)
                    if r.returncode == 0 and r.stdout.strip():
                        ts_ip = r.stdout.strip().splitlines()[0]
                        ts_online = True
                except Exception:
                    pass
                log_path = ctx.cfg.data_dir / "pineguard.log"
                logs = ""
                if log_path.exists():
                    try:
                        logs = "\n".join(log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-50:])
                    except Exception:
                        pass
                up_sec = 0
                try:
                    up_sec = int(float(Path("/proc/uptime").read_text().split()[0]))
                except Exception:
                    pass
                hrs, rem = divmod(up_sec, 3600)
                mins, _ = divmod(rem, 60)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "tailscale_ip": ts_ip,
                        "tailscale_online": ts_online,
                        "system_time": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "timezone": time.tzname[0] if time.tzname else "CST",
                        "uptime_human": f"{hrs} 小时 {mins} 分钟",
                        "logs": logs,
                    },
                )
                return

            self._send_json(404, {"ok": False, "error": "Not found"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/api/v1/auth/login":
                body = self._read_json()
                user = str(body.get("username", "")).strip()
                pw = str(body.get("password", ""))
                if not ctx.cfg.verify_credentials(user, pw):
                    self._send_json(401, {"ok": False, "error": "账号或密码错误"})
                    return
                sid = ctx.create_session()
                self._send_json(
                    200,
                    {"ok": True, "api_token": ctx.cfg.get_api_token()},
                    extra_headers={"Set-Cookie": f"pg_sid={sid}; HttpOnly; SameSite=Lax; Path=/"},
                )
                return

            if not self._require_auth():
                return

            if path == "/api/v1/auth/logout":
                cookie_hdr = self.headers.get("Cookie", "")
                if cookie_hdr:
                    c = cookies.SimpleCookie()
                    c.load(cookie_hdr)
                    if "pg_sid" in c:
                        ctx.remove_session(c["pg_sid"].value)
                self._send_json(
                    200,
                    {"ok": True, "message": "已安全退出登录"},
                    extra_headers={"Set-Cookie": "pg_sid=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0"},
                )
                return

            if path == "/api/v1/bluetooth/scan":
                self._send_json(200, ctx.bt.scan(5) if ctx.bt else {"ok": False, "devices": []})
                return

            if path == "/api/v1/bluetooth/connect":
                body = self._read_json()
                self._send_json(200, ctx.bt.connect(str(body.get("mac", ""))) if ctx.bt else {"ok": False})
                return

            if path == "/api/v1/bluetooth/disconnect":
                body = self._read_json()
                self._send_json(200, ctx.bt.disconnect(str(body.get("mac", ""))) if ctx.bt else {"ok": False})
                return

            if path == "/api/v1/bluetooth/discoverable":
                body = self._read_json()
                self._send_json(200, ctx.bt.set_discoverable(bool(body.get("enabled", True))) if ctx.bt else {"ok": False})
                return

            if path == "/api/v1/audio/music/play":
                body = self._read_json()
                self._send_json(200, ctx.bt.play_music_url(str(body.get("url", ""))) if ctx.bt else {"ok": False})
                return

            if path == "/api/v1/audio/music/stop":
                self._send_json(200, ctx.bt.stop_music() if ctx.bt else {"ok": False})
                return

            if path == "/api/v1/system/free-mem":
                try:
                    subprocess.run(["sync"], timeout=3)
                    Path("/proc/sys/vm/drop_caches").write_text("3\n")
                except Exception:
                    pass
                mem = _read_mem_mb()
                self._send_json(200, {"ok": True, "memory": mem, "message": f"内存缓存已释放，当前可用 {mem.get('available_mb', 0)} MB"})
                return

            if path == "/api/v1/auth/password":
                body = self._read_json()
                new_pw = str(body.get("new_password", "")).strip()
                if len(new_pw) < 6:
                    self._send_json(400, {"ok": False, "error": "新密码至少 6 位"})
                    return
                ctx.cfg.set_password(new_pw)
                self._send_json(200, {"ok": True, "message": "密码已更新"})
                return

            if path == "/api/v1/auth/rotate-token":
                tok = ctx.cfg.rotate_api_token()
                self._send_json(200, {"ok": True, "api_token": tok, "message": "API Token 已重置"})
                return

            if path == "/api/v1/system/wifi/scan":
                if not os.path.exists("/usr/sbin/wpa_cli"):
                    self._send_json(200, {"ok": False, "error": "本机未找到 wpa_cli", "networks": []})
                    return
                try:
                    subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "scan"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
                    time.sleep(1.5)
                    r = subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "scan_results"], capture_output=True, text=True, timeout=5)
                    nets = {}
                    for ln in r.stdout.splitlines()[1:]:
                        parts = ln.split("\t")
                        if len(parts) < 5:
                            continue
                        raw_ssid = parts[4].strip()
                        if not raw_ssid:
                            continue
                        try:
                            ssid = raw_ssid.encode("latin1").decode("unicode_escape").encode("latin1").decode("utf-8", "replace")
                        except Exception:
                            ssid = raw_ssid
                        sig = int(parts[2]) if parts[2].lstrip("-").isdigit() else -90
                        freq = parts[1].strip()
                        secured = ("WPA" in parts[3] or "WEP" in parts[3])
                        if ssid not in nets or sig > nets[ssid]["signal"]:
                            nets[ssid] = {"ssid": ssid, "signal": sig, "freq": freq, "secured": secured}
                    ordered = sorted(nets.values(), key=lambda x: x["signal"], reverse=True)
                    self._send_json(200, {"ok": True, "networks": ordered[:25]})
                except Exception as exc:
                    self._send_json(200, {"ok": False, "error": str(exc), "networks": []})
                return

            if path == "/api/v1/system/wifi/connect":
                body = self._read_json()
                ssid = str(body.get("ssid", "")).strip()
                password = str(body.get("password", ""))
                if not ssid:
                    self._send_json(400, {"ok": False, "error": "请输入 WiFi 名称"})
                    return
                if not os.path.exists("/usr/sbin/wpa_cli"):
                    self._send_json(200, {"ok": False, "error": "本机不支持 wpa_cli"})
                    return
                try:
                    r_list = subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "list_networks"], capture_output=True, text=True, timeout=4)
                    net_id = ""
                    for ln in r_list.stdout.splitlines()[1:]:
                        pts = ln.split("\t")
                        if len(pts) >= 2 and pts[1].strip() == ssid:
                            net_id = pts[0].strip()
                            break
                    if not net_id:
                        r_add = subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "add_network"], capture_output=True, text=True, timeout=4)
                        net_id = r_add.stdout.strip().splitlines()[-1].strip()
                    subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "set_network", net_id, "ssid", f'"{ssid}"'], capture_output=True, timeout=4)
                    if password:
                        subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "set_network", net_id, "psk", f'"{password}"'], capture_output=True, timeout=4)
                    else:
                        subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "set_network", net_id, "key_mgmt", "NONE"], capture_output=True, timeout=4)
                    subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "enable_network", net_id], capture_output=True, timeout=4)
                    subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "select_network", net_id], capture_output=True, timeout=4)
                    subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "save_config"], capture_output=True, timeout=4)
                    self._send_json(200, {"ok": True, "message": f"正在连接 WiFi：{ssid}（若切换了路由器，请稍候用新 IP 访问）"})
                except Exception as exc:
                    self._send_json(200, {"ok": False, "error": str(exc)})
                return

            if path == "/api/v1/system/brightness":
                body = self._read_json()
                val = max(0, min(100, int(body.get("brightness", 50))))
                ctx.cfg.set_value("screen_brightness", val)
                ctx.cam._set_backlight(val)
                self._send_json(200, {"ok": True, "brightness": val})
                return

            if path == "/api/v1/system/sync-time":
                try:
                    import requests as _req
                    from email.utils import parsedate_to_datetime
                    dt_utc = None
                    src_used = ""
                    for url in ("https://www.baidu.com", "https://mirrors.aliyun.com", "https://www.qq.com"):
                        try:
                            r = _req.head(url, timeout=4)
                            if r.headers.get("Date"):
                                dt_utc = parsedate_to_datetime(r.headers["Date"])
                                src_used = url.replace("https://", "")
                                break
                        except Exception:
                            continue
                    if dt_utc is not None:
                        utc_str = dt_utc.strftime("%Y-%m-%d %H:%M:%S")
                        subprocess.run(["date", "-u", "-s", utc_str], capture_output=True, timeout=4)
                        if os.path.exists("/usr/sbin/hwclock"):
                            subprocess.run(["/usr/sbin/hwclock", "-w"], capture_output=True, timeout=4)
                        now_local = time.strftime("%Y-%m-%d %H:%M:%S")
                        self._send_json(200, {"ok": True, "system_time": now_local, "source": src_used, "message": f"时间已校准为 {now_local}（来源：{src_used}）"})
                        return
                    subprocess.run(["timedatectl", "set-ntp", "true"], capture_output=True, timeout=4)
                    now_local = time.strftime("%Y-%m-%d %H:%M:%S")
                    self._send_json(200, {"ok": True, "system_time": now_local, "source": "NTP", "message": f"已触发 NTP 校时：{now_local}"})
                except Exception as exc:
                    self._send_json(200, {"ok": False, "error": str(exc)})
                return

            if path == "/api/v1/system/restart-service":
                def _do_restart_svc():
                    time.sleep(1.0)
                    subprocess.run(["systemctl", "restart", "pineguard"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                threading.Thread(target=_do_restart_svc, daemon=True).start()
                self._send_json(200, {"ok": True, "message": "正在重启中枢服务，请 5 秒后刷新页面"})
                return

            if path == "/api/v1/system/reboot":
                def _do_reboot():
                    time.sleep(1.5)
                    subprocess.run(["sync"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    subprocess.run(["/usr/sbin/reboot"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                threading.Thread(target=_do_reboot, daemon=True).start()
                self._send_json(200, {"ok": True, "message": "设备将在 2 秒后安全重启，请约 30 秒后刷新页面"})
                return

            if path == "/api/v1/system/shutdown":
                def _do_shutdown():
                    time.sleep(1.5)
                    subprocess.run(["sync"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    subprocess.run(["/usr/sbin/poweroff"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                threading.Thread(target=_do_shutdown, daemon=True).start()
                self._send_json(200, {"ok": True, "message": "设备正在安全落盘并关机，约 5 秒后可放心断电"})
                return

            if path == "/api/v1/system/wifi/scan":
                if not os.path.exists("/usr/sbin/wpa_cli"):
                    self._send_json(200, {"ok": False, "error": "本机未找到 wpa_cli", "networks": []})
                    return
                try:
                    subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "scan"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
                    time.sleep(1.5)
                    r = subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "scan_results"], capture_output=True, text=True, timeout=5)
                    nets = {}
                    for ln in r.stdout.splitlines()[1:]:
                        parts = ln.split("\t")
                        if len(parts) < 5:
                            continue
                        raw_ssid = parts[4].strip()
                        if not raw_ssid:
                            continue
                        try:
                            ssid = raw_ssid.encode("latin1").decode("unicode_escape").encode("latin1").decode("utf-8", "replace")
                        except Exception:
                            ssid = raw_ssid
                        sig = int(parts[2]) if parts[2].lstrip("-").isdigit() else -90
                        freq = parts[1].strip()
                        secured = ("WPA" in parts[3] or "WEP" in parts[3])
                        if ssid not in nets or sig > nets[ssid]["signal"]:
                            nets[ssid] = {"ssid": ssid, "signal": sig, "freq": freq, "secured": secured}
                    ordered = sorted(nets.values(), key=lambda x: x["signal"], reverse=True)
                    self._send_json(200, {"ok": True, "networks": ordered[:25]})
                except Exception as exc:
                    self._send_json(200, {"ok": False, "error": str(exc), "networks": []})
                return

            if path == "/api/v1/system/wifi/connect":
                body = self._read_json()
                ssid = str(body.get("ssid", "")).strip()
                password = str(body.get("password", ""))
                if not ssid:
                    self._send_json(400, {"ok": False, "error": "请输入 WiFi 名称"})
                    return
                if not os.path.exists("/usr/sbin/wpa_cli"):
                    self._send_json(200, {"ok": False, "error": "本机不支持 wpa_cli"})
                    return
                try:
                    r_list = subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "list_networks"], capture_output=True, text=True, timeout=4)
                    net_id = ""
                    for ln in r_list.stdout.splitlines()[1:]:
                        pts = ln.split("\t")
                        if len(pts) >= 2 and pts[1].strip() == ssid:
                            net_id = pts[0].strip()
                            break
                    if not net_id:
                        r_add = subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "add_network"], capture_output=True, text=True, timeout=4)
                        net_id = r_add.stdout.strip().splitlines()[-1].strip()
                    subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "set_network", net_id, "ssid", f'"{ssid}"'], capture_output=True, timeout=4)
                    if password:
                        subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "set_network", net_id, "psk", f'"{password}"'], capture_output=True, timeout=4)
                    else:
                        subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "set_network", net_id, "key_mgmt", "NONE"], capture_output=True, timeout=4)
                    subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "enable_network", net_id], capture_output=True, timeout=4)
                    subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "select_network", net_id], capture_output=True, timeout=4)
                    subprocess.run(["/usr/sbin/wpa_cli", "-i", "wlan0", "save_config"], capture_output=True, timeout=4)
                    self._send_json(200, {"ok": True, "message": f"正在连接 WiFi：{ssid}（若切换了路由器，请稍候用新 IP 访问）"})
                except Exception as exc:
                    self._send_json(200, {"ok": False, "error": str(exc)})
                return

            if path == "/api/v1/system/brightness":
                body = self._read_json()
                val = max(0, min(100, int(body.get("brightness", 50))))
                ctx.cfg.set_value("screen_brightness", val)
                ctx.cam._set_backlight(val)
                self._send_json(200, {"ok": True, "brightness": val})
                return

            if path == "/api/v1/system/reboot":
                def _do_reboot():
                    time.sleep(1.5)
                    subprocess.run(["sync"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    subprocess.run(["/usr/sbin/reboot"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                threading.Thread(target=_do_reboot, daemon=True).start()
                self._send_json(200, {"ok": True, "message": "设备将在 2 秒后安全重启，请约 30 秒后刷新页面"})
                return

            if path == "/api/v1/system/shutdown":
                def _do_shutdown():
                    time.sleep(1.5)
                    subprocess.run(["sync"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    subprocess.run(["/usr/sbin/poweroff"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                threading.Thread(target=_do_shutdown, daemon=True).start()
                self._send_json(200, {"ok": True, "message": "设备正在安全落盘并关机，约 5 秒后可放心断电"})
                return

            if path == "/api/v1/storage/clear":
                self._send_json(200, ctx.storage.clear_unlocked_cache())
                return

            if path == "/api/v1/weather/refresh":
                self._send_json(200, {"ok": True, "weather": ctx.sentinel.refresh_weather()})
                return

            if path == "/api/v1/camera/snapshot":
                self._send_json(200, ctx.cam.trigger_manual_snapshot())
                return

            if path in ("/api/v1/camera/record", "/api/v1/camera/record/start"):
                body = self._read_json()
                sec = int(body.get("duration_sec", 1800))
                with_audio = bool(body.get("with_audio", True))
                self._send_json(200, ctx.cam.trigger_manual_record(max(5, min(sec, 3600)), with_audio=with_audio))
                return

            if path == "/api/v1/camera/record/stop":
                self._send_json(200, ctx.cam.stop_manual_record())
                return

            if path == "/api/v1/audio/record/start":
                body = self._read_json()
                sec = int(body.get("duration_sec", 1800))
                self._send_json(200, ctx.cam.trigger_audio_record(max(5, min(sec, 3600))))
                return

            if path == "/api/v1/audio/record/stop":
                self._send_json(200, ctx.cam.stop_audio_record())
                return

            if path == "/api/v1/events/batch-delete":
                body = self._read_json()
                ids = body.get("ids", [])
                pw = str(body.get("password", "")).strip()
                if ctx.cfg.has_delete_password() and not ctx.cfg.verify_delete_password(pw):
                    self._send_json(403, {"ok": False, "error": "删除保护密码错误，无法删除"})
                    return
                deleted, skipped = 0, 0
                for raw_id in ids:
                    try:
                        ev_id = int(raw_id)
                    except Exception:
                        continue
                    ev = ctx.db.get_event(ev_id)
                    if not ev:
                        continue
                    if ev.get("locked") and not ctx.cfg.has_delete_password():
                        skipped += 1
                        continue
                    if ev.get("video_file"):
                        kind = "audio" if ev.get("event_type") == "audio_record" else "videos"
                        ctx.storage.delete_file(kind, str(ev["video_file"]))
                    if ev.get("snapshot_file"):
                        ctx.storage.delete_file("snapshots", str(ev["snapshot_file"]))
                    if ctx.db.delete_event(ev_id):
                        deleted += 1
                self._send_json(200, {"ok": True, "deleted": deleted, "skipped": skipped, "message": f"已删除 {deleted} 条" + (f"（跳过 {skipped} 条已加锁）" if skipped else "")})
                return

            if path == "/api/v1/files/delete":
                body = self._read_json()
                items = body.get("files", [])
                ok_cnt = 0
                for it in items:
                    res = ctx.storage.delete_file(str(it.get("kind", "")), str(it.get("name", "")))
                    if res.get("ok"):
                        ok_cnt += 1
                self._send_json(200, {"ok": True, "deleted": ok_cnt})
                return

            if path == "/api/v1/files/unlock":
                body = self._read_json()
                fname = str(body.get("name", "")).strip()
                if not fname:
                    self._send_json(400, {"ok": False, "error": "缺少文件名"})
                    return
                if ctx.cfg.has_delete_password():
                    pw = str(body.get("password", "")).strip()
                    if not ctx.cfg.verify_delete_password(pw):
                        self._send_json(403, {"ok": False, "error": "解锁失败：保护密码错误"})
                        return
                unlocked = 0
                for ev in ctx.db.list_events(limit=500, locked_only=True):
                    if ev.get("snapshot_file") == fname or ev.get("video_file") == fname:
                        ctx.db.update_event(ev["id"], {"locked": 0})
                        unlocked += 1
                self._send_json(200, {"ok": True, "unlocked": unlocked, "message": "已解锁，现在可以删除"})
                return

            if path == "/api/v1/files/transfer":
                body = self._read_json()
                res = ctx.storage.transfer_file_to_nas(str(body.get("kind", "")), str(body.get("name", "")))
                self._send_json(200 if res.get("ok") else 400, res)
                return

            if path == "/api/v1/doorbell/call":
                self._send_json(200, ctx.cam.trigger_doorbell_call())
                return

            if path == "/api/v1/doorbell/hangup":
                self._send_json(200, ctx.cam.hangup_doorbell_call())
                return

            if path == "/api/v1/vision/analyze":
                frames = ctx.cam.get_burst_frames(3)
                res = ctx.ai.analyze_doorway(frames, dwell_sec=0.0)
                self._send_json(200, res)
                return

            if path == "/api/v1/ocr/scan":
                body = self._read_json()
                jpg = ctx.cam.get_latest_jpeg()
                snap = ctx.storage.save_snapshot(jpg, prefix="ocr", scope="ocr")
                res = ctx.ai.ocr_document(jpg, custom_prompt=str(body.get("prompt", "")))
                res["snapshot_file"] = snap
                res["snapshot_url"] = f"/api/v1/media/snapshots/{snap}"
                if res.get("ok"):
                    doc_name = ctx.storage.save_ocr_doc(str(res.get("text", "")), scope="ocr")
                    res["doc_file"] = doc_name
                if res.get("ok") and body.get("push_feishu"):
                    ctx.notifier.notify_event(
                        {
                            "ts": time.time(),
                            "event_type": "ocr_scan",
                            "risk_level": "low",
                            "behavior": "文档 OCR 识别",
                            "summary": str(res.get("text", ""))[:220],
                            "audio_action": "silent",
                        }
                    )
                self._send_json(200, res)
                return

            if path == "/api/v1/tts/speak":
                body = self._read_json()
                text = str(body.get("text", "")).strip()
                style = str(body.get("style", "自然")).strip()
                engine = str(body.get("engine", "auto")).strip()
                if not text:
                    self._send_json(400, {"ok": False, "error": "播报文字不能为空"})
                    return
                tts_res = ctx.ai.synthesize_speech(text, style=style, engine=engine)
                if tts_res.get("ok") and tts_res.get("audio_bytes"):
                    play_res = ctx.cam.play_wav_bytes(tts_res["audio_bytes"])
                    eng_name = tts_res.get("engine", "TTS")
                    self._send_json(200, {"ok": play_res.get("ok", True), "engine": eng_name, "latency_ms": tts_res.get("latency_ms", 0), "message": f"[{eng_name}] 已播报：{text[:24]}"})
                else:
                    ctx.cam.play_beep_or_alert(text)
                    self._send_json(200, {"ok": False, "engine": "fallback_beep", "error": tts_res.get("error", ""), "message": tts_res.get("error", "语音合成失败，已播放提示音")})
                return

            if path == "/api/v1/assistant/sessions":
                body = self._read_json()
                sid = f"s_{py_secrets.token_hex(6)}"
                s_obj = ctx.db.create_chat_session(
                    sid,
                    title=str(body.get("title", "新对话")),
                    agent_id=str(body.get("agent_id", "home_butler")),
                    model_id=str(body.get("model_id", "auto")),
                )
                self._send_json(200, {"ok": True, "session": s_obj})
                return

            if path == "/api/v1/assistant/connectors/test":
                body = self._read_json()
                url = str(body.get("url", "")).strip()
                if not url.startswith(("http://", "https://")):
                    self._send_json(400, {"ok": False, "error": "连接器地址需以 http:// 或 https:// 开头"})
                    return
                try:
                    import requests as _req
                    t0 = time.time()
                    r = _req.get(url, timeout=5)
                    self._send_json(200, {"ok": r.status_code < 500, "status": r.status_code, "latency_ms": int((time.time() - t0) * 1000)})
                except Exception as exc:
                    self._send_json(200, {"ok": False, "error": str(exc)})
                return

            if path.startswith("/api/v1/assistant/cron/") and path.endswith("/run"):
                cid = path.split("/")[5]
                acfg = ctx.cfg.get_section("assistant") or {}
                jobs = acfg.get("cron_jobs", [])
                job = next((j for j in jobs if j.get("id") == cid), None)
                if not job:
                    self._send_json(404, {"ok": False, "error": "未找到该定时任务"})
                    return
                act = job.get("action", "")
                if act == "daily_brief":
                    evs = ctx.db.list_events(limit=30)
                    lines = [f"# 脑度中枢 · 定时门口日报 ({time.strftime('%Y-%m-%d %H:%M')})\n", f"最近共 **{len(evs)}** 条事件：\n"]
                    for e in evs[:15]:
                        lines.append(f"- `[{e['risk_level'].upper()}]` {time.strftime('%m-%d %H:%M', time.localtime(e['ts']))} · **{e.get('behavior') or e['event_type']}**：{e.get('summary','')}")
                    fname = ctx.storage.save_ocr_doc("\n".join(lines), prefix="cron_brief")
                    ctx.notifier.notify_event({"ts": time.time(), "event_type": "daily_brief", "risk_level": "low", "behavior": "定时门口日报", "summary": f"已生成 {fname} 存入文件管理", "audio_action": "silent"})
                    msg_out = f"已执行日报任务，生成文件 {fname}"
                else:
                    w = ctx.sentinel.refresh_weather()
                    msg_out = f"天气巡检完成：{w.get('summary', '')}"
                job["last_run"] = time.strftime("%Y-%m-%d %H:%M")
                ctx.cfg.update_section("assistant", {"cron_jobs": jobs})
                self._send_json(200, {"ok": True, "message": msg_out, "last_run": job["last_run"]})
                return

            if path == "/api/v1/agent/run":
                body = self._read_json()
                msg = str(body.get("message", "")).strip()
                sid = str(body.get("session_id", "")).strip()
                agent_id = str(body.get("agent_id", "home_butler")).strip()
                model_id = str(body.get("model_id", "auto")).strip()
                if not msg:
                    self._send_json(400, {"ok": False, "error": "指令不能为空"})
                    return
                if not sid:
                    sid = f"s_{py_secrets.token_hex(6)}"
                    ctx.db.create_chat_session(sid, title=msg[:18], agent_id=agent_id, model_id=model_id)
                ctx.db.add_chat_message(sid, "user", msg)

                acfg = ctx.cfg.get_section("assistant") or {}
                agent_obj = next((a for a in acfg.get("agents", []) if a.get("id") == agent_id), None)
                hint = f"当前角色：{agent_obj['name']}（{agent_obj['prompt']}）" if agent_obj else ""
                plan = ctx.ai.agent_plan(msg, context_hint=hint, model_id=model_id)
                tool = plan.get("tool", "chat")
                skills_cfg = acfg.get("skills", {})
                if tool != "chat" and skills_cfg.get(tool) is False:
                    tool = "chat"
                    plan["reply"] = f"技能「{tool}」当前已关闭，可在左侧「技能包」中开启后再调用。"
                args = plan.get("args", {}) or {}
                tool_result: Any = None
                doc_url = ""
                matched_events = []
                if tool == "search_events":
                    q = str(args.get("query", msg))
                    evs = ctx.db.list_events(limit=80)
                    fres = ctx.ai.forensic_search_events(q, evs)
                    plan["reply"] = fres.get("answer", plan.get("reply", ""))
                    for e in fres.get("matched_events", []):
                        matched_events.append(
                            {
                                "id": e["id"],
                                "ts": e["ts"],
                                "risk_level": e["risk_level"],
                                "behavior": e.get("behavior") or e["event_type"],
                                "summary": e.get("summary", ""),
                                "snapshot_url": f"/api/v1/media/snapshots/{e['snapshot_file']}" if e.get("snapshot_file") else "",
                                "video_file": e.get("video_file", ""),
                            }
                        )
                    tool_result = {"matched_count": len(matched_events)}
                elif tool == "house_inspect":
                    lan_devs = ctx.sentinel.scan_once()
                    on_cnt = sum(1 for d in lan_devs if d.get("online"))
                    evs = ctx.db.list_events(limit=10)
                    high_cnt = sum(1 for e in evs if e.get("risk_level") == "high")
                    w = ctx.sentinel.weather_info
                    plan["reply"] = (
                        f"【全屋一键巡检报告】\n"
                        f"• 门口看护：{'布防中' if ctx.cfg.get().get('armed') else '已暂停'}（{ctx.cam.fps} FPS），最近 10 条事件中高危 {high_cnt} 条\n"
                        f"• 全屋节点：{on_cnt}/{len(lan_devs)} 台在线（" + "、".join(f"{d['name']}:{'在线' if d['online'] else '离线'}" for d in lan_devs) + "）\n"
                        f"• 实时天气：{w.get('summary', '未知')}\n"
                        f"• 存储空间：本地缓存 {ctx.storage.cache_usage_mb()} MB，剩余 {round(shutil.disk_usage(ctx.cfg.data_dir).free/(1024**3), 1)} GB"
                    )
                    tool_result = {"online": on_cnt, "total": len(lan_devs), "high_risk_recent": high_cnt}
                elif tool == "search_files":
                    kw = str(args.get("keyword", "")).lower()
                    all_f = ctx.storage.list_files("all")
                    hits = [f for f in all_f if not kw or kw in f["name"].lower() or kw in f["kind"].lower()][:8]
                    if hits:
                        plan["reply"] = f"在文件管理中心找到 {len(hits)} 个相关文件：\n" + "\n".join(f"• {f['name']} ({f['size_kb']} KB)" for f in hits)
                        doc_url = hits[0]["url"]
                    else:
                        plan["reply"] = "文件管理中心暂无匹配文件。"
                    tool_result = {"files": hits}
                elif tool == "vision_now":
                    tool_result = ctx.ai.analyze_doorway(ctx.cam.get_burst_frames(3), 0.0)
                elif tool == "ocr_now":
                    jpg = ctx.cam.get_latest_jpeg()
                    tool_result = ctx.ai.ocr_document(jpg)
                    if tool_result.get("ok"):
                        fname = ctx.storage.save_ocr_doc(str(tool_result.get("text", "")), prefix="ocr")
                        doc_url = f"/api/v1/media/ocr/{fname}"
                        tool_result["doc_file"] = fname
                elif tool == "web_fetch":
                    url = str(args.get("url", "")).strip()
                    inst = str(args.get("instruction", msg))
                    tool_result = ctx.ai.summarize_webpage(url, inst)
                    if tool_result.get("ok") and tool_result.get("markdown"):
                        fname = ctx.storage.save_ocr_doc(tool_result["markdown"], prefix="web")
                        doc_url = f"/api/v1/media/ocr/{fname}"
                        tool_result["doc_file"] = fname
                        ctx.notifier.notify_event({"ts": time.time(), "event_type": "agent_doc", "risk_level": "low", "behavior": "网页资料整理完成", "summary": f"已整理 {url} 并保存为 {fname}", "audio_action": "silent"})
                elif tool == "write_doc":
                    title = str(args.get("title", "AI 整理文档"))
                    topic = str(args.get("topic", msg))
                    tool_result = ctx.ai.generate_document(title, topic)
                    if tool_result.get("ok") and tool_result.get("markdown"):
                        fname = ctx.storage.save_ocr_doc(tool_result["markdown"], prefix="doc")
                        doc_url = f"/api/v1/media/ocr/{fname}"
                        tool_result["doc_file"] = fname
                elif tool == "daily_brief":
                    evs = ctx.db.list_events(limit=30)
                    lines = [f"# 脑度中枢 · 门口日报 ({time.strftime('%Y-%m-%d %H:%M')})\n", f"共统计最近 **{len(evs)}** 条事件：\n"]
                    for e in evs[:15]:
                        ts_s = time.strftime("%m-%d %H:%M", time.localtime(e["ts"]))
                        lines.append(f"- `[{e['risk_level'].upper()}]` {ts_s} · **{e.get('behavior') or e['event_type']}**：{e.get('summary','')}")
                    md = "\n".join(lines)
                    fname = ctx.storage.save_ocr_doc(md, prefix="brief")
                    doc_url = f"/api/v1/media/ocr/{fname}"
                    tool_result = {"ok": True, "events_count": len(evs), "doc_file": fname}
                    ctx.notifier.notify_event({"ts": time.time(), "event_type": "daily_brief", "risk_level": "low", "behavior": "门口日报已生成", "summary": f"最近共 {len(evs)} 条事件，文档 {fname} 已存入文件管理。", "audio_action": "silent"})
                elif tool == "tts_speak":
                    text = str(args.get("text", msg))
                    tts_res = ctx.ai.synthesize_speech(text)
                    if tts_res.get("ok") and tts_res.get("audio_bytes"):
                        tool_result = ctx.cam.play_wav_bytes(tts_res["audio_bytes"])
                    else:
                        tool_result = ctx.cam.play_beep_or_alert(text)
                elif tool == "lan_scan":
                    tool_result = ctx.sentinel.scan_once()
                elif tool == "device_action":
                    tool_result = ctx.sentinel.execute_device_action(str(args.get("device_id", "home_pc")), str(args.get("action", "wol")))
                elif tool == "weather":
                    tool_result = ctx.sentinel.refresh_weather()
                ctx.db.add_chat_message(sid, "assistant", plan.get("reply", ""), tool=tool, doc_url=doc_url, matched=matched_events)
                self._send_json(200, {"ok": True, "session_id": sid, "tool": tool, "reply": plan.get("reply", ""), "result": tool_result, "doc_url": doc_url, "matched_events": matched_events})
                return

            if path == "/api/v1/audio/speak":
                ctype = self.headers.get("Content-Type", "")
                if "audio/" in ctype or "application/octet-stream" in ctype:
                    length = int(self.headers.get("Content-Length", "0") or 0)
                    wav = self.rfile.read(min(length, 2 * 1024 * 1024))
                    self._send_json(200, ctx.cam.play_wav_bytes(wav))
                else:
                    body = self._read_json()
                    self._send_json(200, ctx.cam.play_beep_or_alert(str(body.get("text", ""))))
                return

            if path == "/api/v1/events/delete-password":
                body = self._read_json()
                cur_pw = str(body.get("current_password", "")).strip()
                new_pw = str(body.get("new_password", "")).strip()
                if ctx.cfg.has_delete_password() and not ctx.cfg.verify_delete_password(cur_pw):
                    self._send_json(403, {"ok": False, "error": "原删除保护密码错误"})
                    return
                if new_pw and len(new_pw) < 4:
                    self._send_json(400, {"ok": False, "error": "保护密码至少 4 位（留空则关闭保护）"})
                    return
                ctx.cfg.set_delete_password(new_pw)
                self._send_json(200, {"ok": True, "has_delete_password": ctx.cfg.has_delete_password(), "message": "删除保护密码已开启" if new_pw else "已关闭删除保护密码"})
                return

            if path.startswith("/api/v1/events/") and path.endswith("/lock"):
                try:
                    ev_id = int(path.split("/")[4])
                except Exception:
                    self._send_json(400, {"ok": False, "error": "事件 ID 无效"})
                    return
                body = self._read_json()
                locked = 1 if body.get("locked", True) else 0
                if not locked and ctx.cfg.has_delete_password():
                    pw = str(body.get("password", "")).strip()
                    if not ctx.cfg.verify_delete_password(pw):
                        self._send_json(403, {"ok": False, "error": "解锁失败：删除保护密码错误"})
                        return
                ctx.db.update_event(ev_id, {"locked": locked})
                self._send_json(200, {"ok": True, "event_id": ev_id, "locked": bool(locked)})
                return

            if path == "/api/v1/lan/scan":
                rows = ctx.sentinel.scan_once()
                self._send_json(200, {"ok": True, "devices": rows})
                return

            if path.startswith("/api/v1/devices/") and path.endswith("/action"):
                dev_id = path.split("/")[4]
                body = self._read_json()
                action = str(body.get("action", ""))
                res = ctx.sentinel.execute_device_action(dev_id, action)
                self._send_json(200 if res.get("ok") else 400, res)
                return

            if path == "/api/v1/storage/sync":
                body = self._read_json()
                sel = body.get("files") if isinstance(body, dict) else None
                if sel:
                    self._send_json(200, ctx.storage.sync_selected_to_nas(sel))
                else:
                    self._send_json(200, ctx.storage.sync_once())
                return

            if path == "/api/v1/storage/sync-sd":
                body = self._read_json()
                sel = body.get("files") if isinstance(body, dict) else None
                self._send_json(200, ctx.storage.sync_to_sd(sel))
                return

            if path == "/api/v1/system/tailscale/login":
                if not shutil.which("tailscale"):
                    self._send_json(200, {"ok": False, "installed": False, "error": "板端尚未安装 Tailscale，请先执行安装脚本"})
                    return
                try:
                    ip_r = subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True, timeout=3)
                    if ip_r.returncode == 0 and ip_r.stdout.strip():
                        self._send_json(200, {"ok": True, "installed": True, "online": True, "ip": ip_r.stdout.strip().splitlines()[0], "message": "Tailscale 已在线"})
                        return
                    proc = subprocess.Popen(
                        ["tailscale", "up", "--accept-dns=false"],
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                    )
                    auth_url = ""
                    t0 = time.time()
                    while time.time() - t0 < 6.0:
                        line = proc.stdout.readline() if proc.stdout else ""
                        if not line:
                            if proc.poll() is not None:
                                break
                            time.sleep(0.1)
                            continue
                        if "https://login.tailscale.com/" in line:
                            import re as _re
                            m = _re.search(r"https://login\.tailscale\.com/\S+", line)
                            if m:
                                auth_url = m.group(0)
                                break
                    if auth_url:
                        self._send_json(200, {"ok": True, "installed": True, "online": False, "auth_url": auth_url, "message": "请扫码或打开链接完成授权登录"})
                    else:
                        self._send_json(200, {"ok": False, "installed": True, "online": False, "error": "未能获取授权链接，请确认板端已联网且 tailscaled 正在运行"})
                except Exception as exc:
                    self._send_json(200, {"ok": False, "installed": True, "error": str(exc)})
                return

            if path == "/api/v1/system/tailscale/logout":
                if not shutil.which("tailscale"):
                    self._send_json(200, {"ok": False, "error": "未安装 Tailscale"})
                    return
                try:
                    subprocess.run(["tailscale", "logout"], capture_output=True, timeout=8)
                    self._send_json(200, {"ok": True, "message": "已退出 Tailscale 登录"})
                except Exception as exc:
                    self._send_json(200, {"ok": False, "error": str(exc)})
                return

            if path == "/api/v1/models/fetch":
                body = self._read_json()
                base_url = str(body.get("base_url", "")).strip().rstrip("/")
                api_key = str(body.get("api_key", "")).strip()
                if not base_url.startswith(("http://", "https://")):
                    self._send_json(400, {"ok": False, "error": "请填写合法的服务地址 (http:// 或 https://)"})
                    return
                headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
                try:
                    import requests as _req
                    t0 = time.time()
                    r = _req.get(f"{base_url}/models", headers=headers, timeout=8)
                    ms = int((time.time() - t0) * 1000)
                    if r.status_code != 200:
                        self._send_json(200, {"ok": False, "error": f"HTTP {r.status_code}: {r.text[:140]}", "latency_ms": ms})
                        return
                    data = r.json()
                    items = data.get("data", []) if isinstance(data, dict) else []
                    ids = [str(m.get("id", "")) for m in items if isinstance(m, dict) and m.get("id")]
                    self._send_json(200, {"ok": True, "models": ids, "count": len(ids), "latency_ms": ms})
                except Exception as exc:
                    self._send_json(200, {"ok": False, "error": str(exc)})
                return

            if path == "/api/v1/models/test-direct":
                body = self._read_json()
                base_url = str(body.get("base_url", "")).strip().rstrip("/")
                api_key = str(body.get("api_key", "")).strip()
                model = str(body.get("model", "")).strip()
                if not base_url or not model:
                    self._send_json(400, {"ok": False, "error": "请先填写服务地址并选择模型"})
                    return
                res = ctx.ai._call_chat(base_url, api_key or "local-no-key", model, [{"role": "user", "content": "只回复OK"}], timeout=10.0, max_tokens=16)
                self._send_json(200, res)
                return

            if path == "/api/v1/config/test/models":
                body = self._read_json()
                pid = str(body.get("provider_id", "mb_vision"))
                self._send_json(200, ctx.ai.test_provider(pid))
                return

            if path == "/api/v1/config/test/storage":
                self._send_json(200, ctx.storage.test_nas())
                return

            if path == "/api/v1/config/test/notifiers":
                ip = ctx.get_ip()
                port = ctx.cfg.get().get("port", 8000)
                self._send_json(200, ctx.notifier.send_test(board_url=f"http://{ip}:{port}/"))
                return

            self._send_json(404, {"ok": False, "error": "Not found"})

        def do_PUT(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if not self._require_auth():
                return

            body = self._read_json()

            if path == "/api/v1/bluetooth/output":
                out_mode = str(body.get("audio_output", "local"))
                if out_mode in ("local", "bluetooth"):
                    ctx.cfg.set_value("audio_output", out_mode)
                self._send_json(200, {"ok": True, "audio_output": out_mode})
                return

            if path == "/api/v1/audio/volume":
                sv = int(body.get("speaker_volume", ctx.cfg.get().get("speaker_volume", 75)))
                mg = int(body.get("mic_gain", ctx.cfg.get().get("mic_gain", 65)))
                res = ctx.cam.apply_audio_volumes(sv, mg)
                ctx.cfg.set_value("speaker_volume", res["speaker_volume"])
                ctx.cfg.set_value("mic_gain", res["mic_gain"])
                if body.get("test_beep") and res["speaker_volume"] > 0:
                    threading.Thread(target=ctx.cam.play_beep_or_alert, daemon=True).start()
                self._send_json(200, res)
                return

            if path == "/api/v1/audio/mode":
                mode = str(body.get("audio_mode", "silent"))
                if mode not in ("silent", "smart", "manual"):
                    self._send_json(400, {"ok": False, "error": "无效的声音模式"})
                    return
                ctx.cfg.set_value("audio_mode", mode)
                if body.get("test_beep") and mode != "silent":
                    threading.Thread(target=ctx.cam.play_beep_or_alert, daemon=True).start()
                scr_res = None
                if "screen_mode" in body and body["screen_mode"] in ("normal", "screensaver", "off"):
                    ctx.cfg.set_value("screen_mode", body["screen_mode"])
                    scr_res = ctx.cam.apply_screen_mode(body["screen_mode"])
                if "armed" in body:
                    ctx.cfg.set_value("armed", bool(body["armed"]))
                if "camera_flip" in body:
                    ctx.cfg.set_value("camera_flip", bool(body["camera_flip"]))
                self._send_json(200, {"ok": True, "audio_mode": mode, "screen_mode": ctx.cfg.get().get("screen_mode", "normal"), "camera_flip": bool(ctx.cfg.get().get("camera_flip", False)), "screen_result": scr_res})
                return

            if path == "/api/v1/camera/flip":
                flip = bool(body.get("camera_flip", not ctx.cfg.get().get("camera_flip", False)))
                ctx.cfg.set_value("camera_flip", flip)
                self._send_json(200, {"ok": True, "camera_flip": flip, "message": "已切换为倒挂画面（180° 翻转）" if flip else "已恢复正向画面"})
                return

            if path.startswith("/api/v1/config/"):
                section = path[len("/api/v1/config/"):]
                if section == "secrets":
                    # Update secrets safely without exposing them
                    if "provider_id" in body and "api_key" in body:
                        ctx.cfg.set_secret("provider_keys", str(body["api_key"]).strip(), subkey=str(body["provider_id"]))
                    if "feishu_webhook" in body:
                        ctx.cfg.set_secret("feishu_webhook", str(body["feishu_webhook"]).strip())
                    if "wecom_webhook" in body:
                        ctx.cfg.set_secret("wecom_webhook", str(body["wecom_webhook"]).strip())
                    if "dingtalk_webhook" in body:
                        ctx.cfg.set_secret("dingtalk_webhook", str(body["dingtalk_webhook"]).strip())
                    if "webdav_password" in body:
                        ctx.cfg.set_secret("webdav_password", str(body["webdav_password"]))
                    if "ha_token" in body:
                        ctx.cfg.set_secret("ha_token", str(body["ha_token"]).strip())
                    if "device_id" in body and "device_token" in body:
                        ctx.cfg.set_secret("device_tokens", str(body["device_token"]).strip(), subkey=str(body["device_id"]))
                    self._send_json(200, {"ok": True, "message": "密钥已安全保存"})
                    return

                if section == "device_name":
                    name = str(body.get("device_name", "")).strip()
                    if name:
                        ctx.cfg.set_value("device_name", name)
                    self._send_json(200, {"ok": True, "device_name": name})
                    return

                if section in ("models", "storage", "notifiers", "rules", "weather", "lan_devices", "home_assistant", "modules", "assistant"):
                    updated = ctx.cfg.update_section(section, body)
                    if section == "modules" and "doorguard" in body:
                        ctx.cfg.set_value("armed", bool(body["doorguard"]))
                    if section == "weather":
                        ctx.sentinel.refresh_weather()
                    self._send_json(200, {"ok": True, section: updated})
                    return

            self._send_json(404, {"ok": False, "error": "Not found"})

        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if not self._require_auth():
                return
            if path.startswith("/api/v1/assistant/sessions/"):
                sid = path.split("/")[5]
                ctx.db.delete_chat_session(sid)
                self._send_json(200, {"ok": True})
                return
            if path.startswith("/api/v1/events/"):
                try:
                    ev_id = int(path.split("/")[4])
                except Exception:
                    self._send_json(400, {"ok": False, "error": "无效事件 ID"})
                    return
                qs = parse_qs(parsed.query)
                pw = qs.get("password", [""])[0]
                if not pw:
                    body = self._read_json()
                    pw = str(body.get("password", "")).strip()
                ev = ctx.db.get_event(ev_id)
                if not ev:
                    self._send_json(404, {"ok": False, "error": "记录不存在"})
                    return
                if ctx.cfg.has_delete_password() and not ctx.cfg.verify_delete_password(pw):
                    self._send_json(403, {"ok": False, "error": "删除保护密码错误，无法删除"})
                    return
                if ev.get("locked") and not ctx.cfg.has_delete_password():
                    self._send_json(400, {"ok": False, "error": "录像已加锁，请先解锁再删除"})
                    return
                if ev.get("video_file"):
                    ctx.storage.delete_file("videos", str(ev["video_file"]))
                if ev.get("snapshot_file"):
                    ctx.storage.delete_file("snapshots", str(ev["snapshot_file"]))
                ok = ctx.db.delete_event(ev_id)
                self._send_json(200, {"ok": ok})
                return
            self._send_json(404, {"ok": False, "error": "Not found"})

    return Handler


def start_api_server(
    port: int,
    cfg: ConfigStore,
    db: Database,
    ai_mgr: AIProviderManager,
    storage: StorageManager,
    notifier: NotifierManager,
    sentinel: LanSentinel,
    cam: CameraService,
    ip_getter: Callable[[], str],
    bt_audio: Any = None,
) -> ThreadingHTTPServer:
    ctx = PineGuardContext(cfg, db, ai_mgr, storage, notifier, sentinel, cam, ip_getter, bt_audio=bt_audio)
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(ctx))
    server.daemon_threads = True
    return server
