"""Hardware singleton managing MaixPy camera, YOLO11n, MP4 recording, touchscreen & audio.

Gracefully falls back to a lightweight mock frame generator when run on a dev PC without `maix`.
"""
import gc
import io
import os
import struct
import subprocess
import threading
import time
import wave
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from config import ConfigStore
from db import Database
from ai_providers import AIProviderManager
from policy import evaluate_policy
from storage_nas import StorageManager
from notifiers import NotifierManager

try:
    from maix import camera, display, image, nn, touchscreen, audio as maix_audio
    HAS_MAIX = True
except Exception:
    HAS_MAIX = False

try:
    from PIL import Image as PilImage, ImageDraw, ImageFont
    HAS_PIL = True
except Exception:
    HAS_PIL = False

CN_FONT_PATHS = [
    "/maixapp/share/font/SourceHanSansCN-Regular.otf",
    "/maixapp/apps/scan_qrcode/assets/GenShinGothic-Monospace-Medium-2.ttf",
    "/maixapp/share/font/sans.ttf",
]
WEEKDAYS_CN = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]


def _make_placeholder_jpeg() -> bytes:
    """Minimal valid 1x1 JPEG for PC dev-mode testing without Maix hardware."""
    return (
        b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
        b"\xff\xdb\x00C\x00\x08\x06\x06\x07\x06\x05\x08\x07\x07\x07\t\t\x08\n\x0c"
        b"\x14\r\x0c\x0b\x0b\x0c\x19\x12\x13\x0f\x14\x1d\x1a\x1f\x1e\x1d\x1a\x1c"
        b"\x1c $.' \",#\x1c\x1c(7),01444\x1f'9=82<.342\xff\xc0\x00\x0b\x08\x00\x01"
        b"\x00\x01\x01\x01\x11\x00\xff\xc4\x00\x14\x00\x01\x00\x00\x00\x00\x00\x00"
        b"\x00\x00\x00\x00\x00\x00\x00\x00\x00\x08\xff\xda\x00\x08\x01\x01\x00\x00"
        b"?\x00\xbf\x00\xff\xd9"
    )


class CameraService:
    def __init__(
        self,
        config_store: ConfigStore,
        db: Database,
        ai_mgr: AIProviderManager,
        storage: StorageManager,
        notifier: NotifierManager,
        board_ip_getter: Callable[[], str],
    ):
        self.cfg = config_store
        self.db = db
        self.ai = ai_mgr
        self.storage = storage
        self.notifier = notifier
        self.get_board_ip = board_ip_getter

        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._frame_lock = threading.Lock()
        self._latest_jpeg: bytes = _make_placeholder_jpeg()
        self._recent_frames: list = []
        self._latest_ts: float = time.time()

        self._rec_lock = threading.Lock()
        self._rec_proc: Optional[subprocess.Popen] = None
        self._rec_audio_proc: Optional[subprocess.Popen] = None
        self._rec_audio_file: Optional[Path] = None
        self._rec_started_at: float = 0.0
        self._rec_until: float = 0.0
        self._rec_event_id: Optional[int] = None
        self._rec_file: Optional[Path] = None
        self._rec_with_audio: bool = False

        self._aud_rec_lock = threading.Lock()
        self._aud_rec_proc: Optional[subprocess.Popen] = None
        self._aud_rec_file: Optional[Path] = None
        self._aud_rec_started_at: float = 0.0
        self._aud_rec_event_id: Optional[int] = None

        self._audio_lock = threading.Lock()
        self.bt_audio = None
        self._disp = None
        self._ts = None
        self._disp_lock = threading.Lock()
        self._waking_screen = False
        self._touch_thread: Optional[threading.Thread] = None
        self._active_call: Dict[str, Any] = {"active": False, "event_id": 0, "ts": 0.0, "snapshot": ""}
        self._fonts: Dict[int, Any] = {}
        self._font_path: Optional[str] = next((p for p in CN_FONT_PATHS if os.path.exists(p)), None)
        self.weather_getter: Optional[Callable[[], Dict[str, Any]]] = None
        self._dwell_start: Optional[float] = None
        self._last_trigger_ts: float = 0.0
        self._last_call_ts: float = 0.0
        self.fps: float = 0.0
        self.hardware_ready: bool = False
        self.last_person_count: int = 0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        cfg = self.cfg.get()
        self.apply_audio_volumes(int(cfg.get("speaker_volume", 75)), int(cfg.get("mic_gain", 65)))
        self._stop.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="camera-main")
        self._thread.start()
        if not (self._touch_thread and self._touch_thread.is_alive()):
            self._touch_thread = threading.Thread(target=self._touch_wake_loop, daemon=True, name="touch-wake")
            self._touch_thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        with self._disp_lock:
            if self._disp is not None:
                try:
                    self._disp.close()
                except Exception:
                    pass
                self._disp = None
            self._ts = None
        self._finish_recording()

    def get_latest_jpeg(self) -> bytes:
        with self._frame_lock:
            return self._latest_jpeg

    def get_burst_frames(self, count: int = 3) -> list:
        with self._frame_lock:
            if len(self._recent_frames) >= count:
                return list(self._recent_frames[-count:])
            return [self._latest_jpeg]

    def trigger_manual_snapshot(self) -> Dict[str, Any]:
        jpg = self.get_latest_jpeg()
        fname = self.storage.save_snapshot(jpg, prefix="snap")
        ev_id = self.db.add_event(
            {
                "ts": time.time(),
                "event_type": "manual_snapshot",
                "risk_level": "low",
                "person_type": "manual",
                "behavior": "门口拍照",
                "summary": "手动抓拍照片已保存",
                "snapshot_file": fname,
                "audio_action": self.cfg.get().get("audio_mode", "silent"),
            }
        )
        return {"ok": True, "event_id": ev_id, "snapshot_file": fname, "url": f"/api/v1/media/snapshots/{fname}"}

    def is_audio_recording(self) -> bool:
        with self._aud_rec_lock:
            return self._aud_rec_proc is not None and self._aud_rec_proc.poll() is None

    def audio_recording_seconds(self) -> int:
        with self._aud_rec_lock:
            if self._aud_rec_proc is None or not self._aud_rec_started_at:
                return 0
            return int(time.time() - self._aud_rec_started_at)

    def trigger_audio_record(self, duration_sec: int = 1800) -> Dict[str, Any]:
        if self.is_audio_recording():
            return {"ok": True, "already_recording": True, "recording_sec": self.audio_recording_seconds()}
        if not os.path.exists("/usr/bin/arecord"):
            return {"ok": False, "error": "本机未找到 arecord 录音组件"}
        with self._aud_rec_lock:
            fpath = self.storage.new_audio_path(prefix="aud")
            ev_id = self.db.add_event(
                {
                    "ts": time.time(),
                    "event_type": "audio_record",
                    "risk_level": "low",
                    "person_type": "manual",
                    "behavior": "门口录音",
                    "summary": "正在进行仅声音录制",
                    "video_file": fpath.name,
                    "audio_action": self.cfg.get().get("audio_mode", "silent"),
                }
            )
            try:
                proc = subprocess.Popen(
                    ["/usr/bin/arecord", "-q", "-D", "plughw:0,0", "-f", "S16_LE", "-r", "16000", "-c", "1", "-d", str(max(5, min(duration_sec, 3600))), str(fpath)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self._aud_rec_proc = proc
                self._aud_rec_file = fpath
                self._aud_rec_started_at = time.time()
                self._aud_rec_event_id = ev_id
                return {"ok": True, "event_id": ev_id, "audio_file": fpath.name, "recording": True}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

    def stop_audio_record(self) -> Dict[str, Any]:
        with self._aud_rec_lock:
            if self._aud_rec_proc is None:
                return {"ok": True, "message": "当前未在录音"}
            proc = self._aud_rec_proc
            ev_id = self._aud_rec_event_id
            fpath = self._aud_rec_file
            dur = int(time.time() - self._aud_rec_started_at) if self._aud_rec_started_at else 0
            self._aud_rec_proc = None
            self._aud_rec_file = None
            self._aud_rec_started_at = 0.0
            self._aud_rec_event_id = None
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            if ev_id:
                self.db.update_event(ev_id, {"summary": f"门口录音完成（时长 {dur} 秒）", "video_file": fpath.name if fpath else ""})
            return {"ok": True, "event_id": ev_id, "duration_sec": dur, "audio_file": fpath.name if fpath else "", "message": f"录音已保存（{dur} 秒）"}

    def is_recording(self) -> bool:
        with self._rec_lock:
            return self._rec_proc is not None

    def recording_seconds(self) -> int:
        with self._rec_lock:
            if self._rec_proc is None or not self._rec_started_at:
                return 0
            return int(time.time() - self._rec_started_at)

    def trigger_manual_record(self, duration_sec: int = 1800, with_audio: bool = True) -> Dict[str, Any]:
        if self.is_recording():
            return {"ok": True, "already_recording": True, "recording_sec": self.recording_seconds()}
        jpg = self.get_latest_jpeg()
        snap = self.storage.save_snapshot(jpg, prefix="rec")
        ev_id = self.db.add_event(
            {
                "ts": time.time(),
                "event_type": "manual_record",
                "risk_level": "low",
                "person_type": "manual",
                "behavior": "手动录像" + ("（含声音）" if with_audio else ""),
                "summary": "手动持续录像进行中",
                "snapshot_file": snap,
                "audio_action": self.cfg.get().get("audio_mode", "silent"),
            }
        )
        ok = self._start_recording(ev_id, duration_sec, with_audio=with_audio)
        return {"ok": ok, "event_id": ev_id, "with_audio": with_audio, "recording": ok}

    def stop_manual_record(self) -> Dict[str, Any]:
        if not self.is_recording():
            return {"ok": True, "message": "当前未在录像"}
        dur = self.recording_seconds()
        ev_id = self._rec_event_id
        self._finish_recording()
        if ev_id:
            self.db.update_event(ev_id, {"summary": f"手动录像完成（时长 {dur} 秒）"})
        return {"ok": True, "event_id": ev_id, "duration_sec": dur, "message": f"录像已停止并保存（{dur} 秒）"}

    def get_active_call(self) -> Dict[str, Any]:
        c = dict(self._active_call)
        if c.get("active") and (time.time() - float(c.get("ts", 0))) > 90.0:
            self._active_call["active"] = False
            c["active"] = False
        return c

    def hangup_doorbell_call(self) -> Dict[str, Any]:
        self._active_call["active"] = False
        return {"ok": True, "message": "已挂断通话"}

    def trigger_doorbell_call(self) -> Dict[str, Any]:
        now = time.time()
        if now - self._last_call_ts < 6.0:
            return {"ok": True, "message": "呼叫已发送，请稍候"}
        self._last_call_ts = now
        jpg = self.get_latest_jpeg()
        snap = self.storage.save_snapshot(jpg, prefix="call")
        cfg = self.cfg.get()
        pol = evaluate_policy("doorbell_call", {}, cfg)
        ev_id = self.db.add_event(
            {
                "ts": now,
                "event_type": "doorbell_call",
                "risk_level": "high",
                "person_type": "family_or_visitor",
                "behavior": "门口一键呼叫家长",
                "summary": "门口屏幕触发了【一键呼叫家长】，请尽快接听实时对话！",
                "snapshot_file": snap,
                "locked": True,
                "audio_action": pol["audio_action"],
                "trace": {"policy": pol},
            }
        )
        self._active_call = {"active": True, "event_id": ev_id, "ts": now, "snapshot": snap}
        self._start_recording(ev_id, int(cfg.get("rules", {}).get("record_sec", 15)))
        threading.Thread(target=self.play_beep_or_alert, daemon=True).start()
        threading.Thread(
            target=self._notify_async,
            args=(ev_id,),
            daemon=True,
        ).start()
        return {"ok": True, "event_id": ev_id}

    def _get_font(self, size: int):
        if size not in self._fonts:
            if HAS_PIL and self._font_path:
                try:
                    self._fonts[size] = ImageFont.truetype(self._font_path, size)
                except Exception:
                    self._fonts[size] = ImageFont.load_default()
            elif HAS_PIL:
                self._fonts[size] = ImageFont.load_default()
            else:
                self._fonts[size] = None
        return self._fonts[size]

    def _ensure_display_owned(self) -> bool:
        """Take ownership of the 2.4-inch display once and keep it open to avoid AX630C VO garbled screen."""
        if not HAS_MAIX:
            return False
        with self._disp_lock:
            if self._disp is not None:
                return True
            try:
                subprocess.run(["systemctl", "stop", "launcher"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
                time.sleep(0.45)
                self._disp = display.Display()
                try:
                    self._ts = touchscreen.TouchScreen()
                except Exception:
                    self._ts = None
                return True
            except Exception:
                self._disp = None
                return False

    def _count_today_alerts(self) -> int:
        try:
            today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
            events = self.db.list_events(limit=100)
            return sum(1 for e in events if float(e.get("ts", 0)) >= today_start and e.get("event_type") != "manual_record")
        except Exception:
            return 0

    def _render_cn_screensaver(self, cfg: Dict[str, Any]):
        """Render a crisp 640x480 Chinese smart-hub screensaver with SourceHanSansCN."""
        if not HAS_MAIX:
            return None
        if not HAS_PIL:
            ss = image.Image(640, 480)
            ss.draw_rect(0, 0, 640, 480, color=image.Color.from_rgb(11, 18, 33), thickness=-1)
            return ss

        im = PilImage.new("RGB", (640, 480), (11, 18, 33))
        draw = ImageDraw.Draw(im)

        f_sm = self._get_font(19)
        f_md = self._get_font(22)
        f_lg = self._get_font(26)
        f_time = self._get_font(108)
        f_btn = self._get_font(26)

        # Top status bar
        ip_s = self.get_board_ip()
        wifi_ok = bool(ip_s and ip_s != "127.0.0.1")
        draw.ellipse((24, 24, 36, 36), fill=(16, 185, 129) if wifi_ok else (239, 68, 68))
        draw.text((44, 17), "脑度中枢", font=f_md, fill=(241, 245, 249))
        wifi_txt = f"WiFi 已连 · {ip_s}" if wifi_ok else "WiFi 未连接"
        draw.text((146, 20), wifi_txt, font=f_sm, fill=(148, 163, 184))

        armed = bool(cfg.get("armed", True))
        aud_map = {"silent": "静音", "smart": "威慑", "manual": "外放"}
        aud_s = aud_map.get(str(cfg.get("audio_mode", "silent")), "静音")
        arm_s = "布防中" if armed else "已暂停"
        # Armed pill
        draw.rounded_rectangle((454, 15, 536, 45), radius=14, fill=(16, 185, 129) if armed else (71, 85, 105))
        draw.text((468, 19), arm_s, font=f_sm, fill=(255, 255, 255))
        # Audio mode pill
        draw.rounded_rectangle((544, 15, 616, 45), radius=14, fill=(30, 41, 59), outline=(71, 85, 105), width=1)
        draw.text((560, 19), aud_s, font=f_sm, fill=(203, 213, 225))

        draw.line((24, 58, 616, 58), fill=(30, 41, 59), width=2)

        # Center huge clock & Chinese date
        dt_now = datetime.now()
        t_str = dt_now.strftime("%H:%M")
        d_str = f"{dt_now.year}年{dt_now.month:02d}月{dt_now.day:02d}日  {WEEKDAYS_CN[dt_now.weekday()]}"
        tb = draw.textbbox((0, 0), t_str, font=f_time)
        tw = tb[2] - tb[0]
        draw.text(((640 - tw) // 2, 74), t_str, font=f_time, fill=(248, 250, 252))

        db_box = draw.textbbox((0, 0), d_str, font=f_lg)
        dw = db_box[2] - db_box[0]
        draw.text(((640 - dw) // 2, 206), d_str, font=f_lg, fill=(148, 163, 184))

        # Two clean info cards: Weather (left) & Security Alerts (right)
        draw.rounded_rectangle((28, 256, 310, 362), radius=16, fill=(19, 30, 52), outline=(37, 53, 84), width=1)
        draw.rounded_rectangle((330, 256, 612, 362), radius=16, fill=(19, 30, 52), outline=(37, 53, 84), width=1)

        # Left card: Weather
        wi = (self.weather_getter() or {}) if self.weather_getter else {}
        if wi.get("ok") and wi.get("temp_c") is not None:
            city = str(wi.get("city", "本地"))
            temp = f"{wi['temp_c']}°C"
            w_sub = "有降雨提醒" if wi.get("will_rain") else "天气良好"
            w_col = (251, 191, 36) if wi.get("will_rain") else (56, 189, 248)
        else:
            city, temp, w_sub, w_col = "实时天气", "--°C", "正在获取...", (148, 163, 184)
        draw.text((46, 268), f"实时天气 · {city}", font=f_sm, fill=(148, 163, 184))
        draw.text((46, 298), temp, font=f_lg, fill=(248, 250, 252))
        draw.text((156, 304), w_sub, font=f_sm, fill=w_col)

        # Right card: Today Alerts & AI status
        alerts_cnt = self._count_today_alerts()
        draw.text((348, 268), "门口安防 · 今日告警", font=f_sm, fill=(148, 163, 184))
        alert_col = (248, 113, 113) if alerts_cnt > 0 else (52, 211, 153)
        draw.text((348, 298), f"{alerts_cnt} 条", font=f_lg, fill=alert_col)
        fps_txt = f"AI 巡逻 {int(self.fps)} FPS" if self.fps > 0 else "AI 巡逻就绪"
        draw.text((442, 304), fps_txt, font=f_sm, fill=(148, 163, 184))

        # Bottom touch button: 一键呼叫家长
        draw.rounded_rectangle((120, 388, 520, 456), radius=18, fill=(37, 99, 235))
        btn_txt = "一键呼叫家长"
        bb = draw.textbbox((0, 0), btn_txt, font=f_btn)
        bw = bb[2] - bb[0]
        draw.text(((640 - bw) // 2, 405), btn_txt, font=f_btn, fill=(255, 255, 255))

        return image.from_bytes(640, 480, image.Format.FMT_RGB888, im.tobytes())

    def _render_cn_home(self, cfg: Dict[str, Any]):
        """Render a bright, clean 640x480 Naodu Hub system home screen (no camera feed, zero VO garble)."""
        if not HAS_MAIX:
            return None
        if not HAS_PIL:
            im0 = image.Image(640, 480)
            im0.draw_rect(0, 0, 640, 480, color=image.Color.from_rgb(241, 245, 249), thickness=-1)
            return im0

        im = PilImage.new("RGB", (640, 480), (244, 247, 252))
        draw = ImageDraw.Draw(im)
        f_sm = self._get_font(18)
        f_md = self._get_font(22)
        f_lg = self._get_font(28)
        f_xl = self._get_font(44)
        f_btn = self._get_font(24)

        # Clean top header bar
        draw.rectangle((0, 0, 640, 68), fill=(255, 255, 255))
        draw.line((0, 68, 640, 68), fill=(226, 232, 240), width=2)
        draw.rounded_rectangle((22, 16, 58, 52), radius=10, fill=(37, 99, 235))
        draw.text((29, 20), "脑", font=f_md, fill=(255, 255, 255))
        draw.text((70, 19), "脑度中枢 · 系统主屏", font=f_md, fill=(15, 23, 42))

        dt_now = datetime.now()
        t_str = dt_now.strftime("%H:%M")
        draw.text((536, 18), t_str, font=f_lg, fill=(37, 99, 235))

        # Status grid (4 white cards)
        ip_s = self.get_board_ip()
        wifi_ok = bool(ip_s and ip_s != "127.0.0.1")
        armed = bool(cfg.get("armed", True))
        aud_map = {"silent": "静音隐蔽", "smart": "智能威慑", "manual": "手动外放"}
        aud_s = aud_map.get(str(cfg.get("audio_mode", "silent")), "静音隐蔽")
        wi = (self.weather_getter() or {}) if self.weather_getter else {}
        w_main = f"{wi.get('city', '本地')} {wi['temp_c']}°C" if (wi.get("ok") and wi.get("temp_c") is not None) else "获取中..."
        w_sub = "有降雨提醒" if wi.get("will_rain") else "天气良好"
        alerts_cnt = self._count_today_alerts()

        cards = [
            ("网络与地址", ip_s if wifi_ok else "WiFi 未连", "在线运行中" if wifi_ok else "请检查网络", (16, 185, 129) if wifi_ok else (239, 68, 68)),
            ("门口看护", "布防巡逻中" if armed else "已暂停布防", f"{aud_s} · {int(self.fps)} FPS", (37, 99, 235) if armed else (100, 116, 139)),
            ("实时天气", w_main, w_sub, (2, 132, 199)),
            ("今日告警", f"{alerts_cnt} 条", "录像安全存档中" if alerts_cnt == 0 else "请打开 App 查看", (220, 38, 38) if alerts_cnt > 0 else (16, 185, 129)),
        ]
        coords = [(24, 90, 310, 224), (330, 90, 616, 224), (24, 240, 310, 374), (330, 240, 616, 374)]
        for (title, val, sub, col), (x1, y1, x2, y2) in zip(cards, coords):
            draw.rounded_rectangle((x1, y1, x2, y2), radius=16, fill=(255, 255, 255), outline=(226, 232, 240), width=2)
            draw.text((x1 + 18, y1 + 14), title, font=f_sm, fill=(100, 116, 139))
            draw.text((x1 + 18, y1 + 46), val, font=f_lg, fill=col)
            draw.text((x1 + 18, y1 + 92), sub, font=f_sm, fill=(71, 85, 105))

        # Bottom touch button
        in_call = self.get_active_call().get("active", False)
        draw.rounded_rectangle((120, 396, 520, 458), radius=16, fill=(16, 185, 129) if in_call else (37, 99, 235))
        btn_txt = "呼叫中 · 请直接说话..." if in_call else "一键呼叫家长"
        bb = draw.textbbox((0, 0), btn_txt, font=f_btn)
        draw.text(((640 - (bb[2] - bb[0])) // 2, 412), btn_txt, font=f_btn, fill=(255, 255, 255))

        return image.from_bytes(640, 480, image.Format.FMT_RGB888, im.tobytes())

    def _set_backlight(self, percent: int) -> None:
        """Safely drive AX630C LCD PWM backlight (pwmchip0/pwm3)."""
        pwm_dir = Path("/sys/class/pwm/pwmchip0/pwm3")
        if not pwm_dir.exists():
            return
        pct = max(0, min(100, int(percent)))
        if pct == 0:
            try:
                (pwm_dir / "duty_cycle").write_text("0\n")
            except Exception:
                pass
            try:
                (pwm_dir / "enable").write_text("0\n")
            except Exception:
                pass
        else:
            duty = max(1000, min(100000, pct * 1000))
            try:
                (pwm_dir / "enable").write_text("1\n")
            except Exception:
                pass
            time.sleep(0.03)
            try:
                (pwm_dir / "duty_cycle").write_text(f"{duty}\n")
            except Exception:
                pass

    def _find_touch_input(self) -> Optional[str]:
        """Locate the Linux evdev touchscreen device (e.g. hyn_ts -> /dev/input/event1)."""
        try:
            txt = Path("/proc/bus/input/devices").read_text(encoding="utf-8", errors="ignore")
            for block in txt.split("\n\n"):
                low = block.lower()
                if any(k in low for k in ("hyn_ts", "touch", "gt9", "ft5x", "cst")):
                    for line in block.splitlines():
                        if line.startswith("H:"):
                            for tok in line.split():
                                if tok.startswith("event"):
                                    dev = f"/dev/input/{tok}"
                                    if os.path.exists(dev):
                                        return dev
        except Exception:
            pass
        return "/dev/input/event1" if os.path.exists("/dev/input/event1") else None

    def _touch_wake_loop(self) -> None:
        """Listen directly to evdev BTN_TOUCH + ABS_MT for:
        - Screensaver: 4-way swipe (>=60px) or double-tap to wake into system; single tap on call button to call parent.
        - Screen off: double-tap (within 0.8s) or swipe (>=80px) to wake into system.
        """
        dev = self._find_touch_input()
        if not dev:
            return
        fmt = "llHHi"
        ev_size = struct.calcsize(fmt)
        touch_down = False
        last_tap_ts = 0.0
        start_x, start_y = -1, -1
        cur_x, cur_y = -1, -1
        swiped = False

        def _trigger_wake(reason: str) -> None:
            self._waking_screen = True
            print(f"[TouchWake] {reason} -> waking system launcher...", flush=True)
            self.cfg.set_value("screen_mode", "normal")
            threading.Thread(target=self.apply_screen_mode, args=("normal",), daemon=True).start()

        while not self._stop.is_set():
            try:
                with open(dev, "rb") as fp:
                    while not self._stop.is_set():
                        raw = fp.read(ev_size)
                        if not raw or len(raw) < ev_size:
                            break
                        _sec, _usec, etype, ecode, evalue = struct.unpack(fmt, raw)
                        if etype == 3:  # EV_ABS
                            if ecode in (0, 53):
                                cur_x = evalue
                                if touch_down and start_x < 0:
                                    start_x = evalue
                            elif ecode in (1, 54):
                                cur_y = evalue
                                if touch_down and start_y < 0:
                                    start_y = evalue
                            if touch_down and not swiped and start_x >= 0 and start_y >= 0:
                                smode = self.cfg.get().get("screen_mode", "normal")
                                if smode in ("screensaver", "off") and not self._waking_screen:
                                    thresh = 60 if smode == "screensaver" else 80
                                    if abs(cur_x - start_x) >= thresh or abs(cur_y - start_y) >= thresh:
                                        swiped = True
                                        last_tap_ts = 0.0
                                        _trigger_wake(f"Swipe in {smode} (dx={cur_x - start_x}, dy={cur_y - start_y})")
                            continue

                        if etype == 1 and ecode == 330:  # BTN_TOUCH
                            if evalue == 1 and not touch_down:
                                touch_down = True
                                swiped = False
                                start_x, start_y = -1, -1
                                cur_x, cur_y = -1, -1
                                now = time.time()
                                smode = self.cfg.get().get("screen_mode", "normal")
                                if smode not in ("screensaver", "off") or self._waking_screen:
                                    last_tap_ts = 0.0
                                    continue
                                if 0.08 <= (now - last_tap_ts) <= 0.80:
                                    last_tap_ts = 0.0
                                    swiped = True
                                    _trigger_wake(f"Double-tap in {smode}")
                                else:
                                    last_tap_ts = now
                            elif evalue == 0 and touch_down:
                                touch_down = False
                                smode = self.cfg.get().get("screen_mode", "normal")
                                if not swiped and smode == "screensaver" and not self._waking_screen and self._ts is not None:
                                    # Clean single tap -> check if user tapped the bottom "一键呼叫家长" button
                                    dx = abs(cur_x - start_x) if (start_x >= 0 and cur_x >= 0) else 0
                                    dy = abs(cur_y - start_y) if (start_y >= 0 and cur_y >= 0) else 0
                                    if dx < 35 and dy < 35:
                                        try:
                                            tx, ty, _p = self._ts.read()
                                            if ty >= 370 and 100 <= tx <= 540:
                                                threading.Thread(target=self.trigger_doorbell_call, daemon=True).start()
                                        except Exception:
                                            pass
            except Exception:
                touch_down = False
                self._stop.wait(1.0)

    def apply_screen_mode(self, screen_mode: str) -> Dict[str, Any]:
        """Control physical 2.4-inch LCD cleanly using a single persistent VO handle."""
        try:
            saved_bright = int(self.cfg.get().get("screen_brightness", 60) or 60)

            if screen_mode == "off":
                self._ensure_display_owned()
                with self._disp_lock:
                    if self._disp is not None and HAS_MAIX:
                        try:
                            blk = image.Image(640, 480)
                            blk.draw_rect(0, 0, 640, 480, color=image.Color.from_rgb(0, 0, 0), thickness=-1)
                            self._disp.show(blk)
                        except Exception:
                            pass
                time.sleep(0.04)
                self._set_backlight(0)
                self._waking_screen = False
                return {"ok": True, "screen_mode": "off"}

            if screen_mode == "screensaver":
                self._ensure_display_owned()
                with self._disp_lock:
                    if self._disp is not None:
                        try:
                            ss = self._render_cn_screensaver(self.cfg.get())
                            if ss is not None:
                                self._disp.show(ss)
                        except Exception:
                            pass
                self._set_backlight(max(20, min(55, saved_bright)))
                self._waking_screen = False
                return {"ok": True, "screen_mode": "screensaver"}

            # normal mode (唤醒进入系统桌面): restore MaixCAM2 / 松果 CAM launcher cleanly
            bright = max(40, min(100, saved_bright))
            duty = bright * 1000
            if self._disp is not None:
                cmd = (
                    "sleep 0.15; rm -f /tmp/run_app.txt; systemctl stop pineguard; sleep 0.5; "
                    "systemctl reset-failed launcher 2>/dev/null; "
                    "systemctl restart launcher; sleep 1.8; "
                    f"echo 1 > /sys/class/pwm/pwmchip0/pwm3/enable 2>/dev/null; sleep 0.05; "
                    f"echo {duty} > /sys/class/pwm/pwmchip0/pwm3/duty_cycle 2>/dev/null; "
                    "sleep 1.5; "
                    f"echo 1 > /sys/class/pwm/pwmchip0/pwm3/enable 2>/dev/null; sleep 0.05; "
                    f"echo {duty} > /sys/class/pwm/pwmchip0/pwm3/duty_cycle 2>/dev/null; "
                    "systemctl start pineguard"
                )
                subprocess.Popen(
                    ["/usr/bin/systemd-run", "--collect", "/bin/sh", "-c", cmd],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return {"ok": True, "screen_mode": "normal", "restarting": True}

            r_act = subprocess.run(["systemctl", "is-active", "--quiet", "launcher"], timeout=3)
            if r_act.returncode != 0:
                subprocess.run(["systemctl", "reset-failed", "launcher"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
                subprocess.run(["systemctl", "start", "launcher"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
                time.sleep(1.8)
            self._set_backlight(bright)
            self._waking_screen = False
            return {"ok": True, "screen_mode": "normal", "restarting": False}
        except Exception as exc:
            self._waking_screen = False
            return {"ok": False, "error": str(exc)}

    def apply_audio_volumes(self, speaker_vol: int, mic_gain: int) -> Dict[str, Any]:
        """Apply real hardware speaker volume & mic gain via ALSA amixer on AX630C."""
        sv = max(0, min(100, int(speaker_vol)))
        mg = max(0, min(100, int(mic_gain)))
        if os.path.exists("/usr/bin/amixer"):
            tx_dig = int(sv * 1.1)
            rx_dig = int(mg * 1.1)
            cmds = [
                ["/usr/bin/amixer", "-q", "-c", "0", "cset", "name=DAC MUTE", "on" if sv == 0 else "off"],
                ["/usr/bin/amixer", "-q", "-c", "0", "cset", "name=TX LEFT DIG GAIN", str(tx_dig)],
                ["/usr/bin/amixer", "-q", "-c", "0", "cset", "name=TX RIGHT DIG GAIN", str(tx_dig)],
                ["/usr/bin/amixer", "-q", "-c", "0", "cset", "name=ADC MUTE", "on" if mg == 0 else "off"],
                ["/usr/bin/amixer", "-q", "-c", "0", "cset", "name=RX LEFT DIG GAIN", str(rx_dig)],
                ["/usr/bin/amixer", "-q", "-c", "0", "cset", "name=RX RIGHT DIG GAIN", str(rx_dig)],
            ]
            for cmd in cmds:
                try:
                    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
                except Exception:
                    pass
        return {"ok": True, "speaker_volume": sv, "mic_gain": mg}

    def play_wav_bytes(self, audio_bytes: bytes) -> Dict[str, Any]:
        """Play uploaded WAV or browser WebM/OGG audio through board 1W speaker via ALSA plughw:0,1."""
        with self._audio_lock:
            cfg = self.cfg.get()
            self.apply_audio_volumes(int(cfg.get("speaker_volume", 75)), int(cfg.get("mic_gain", 65)))
            is_wav = len(audio_bytes) >= 4 and audio_bytes[:4] == b"RIFF"
            wav_path = self.cfg.data_dir / "cache" / "_intercom_in.wav"
            if is_wav:
                wav_path.write_bytes(audio_bytes)
            else:
                raw_path = self.cfg.data_dir / "cache" / "_intercom_raw.webm"
                raw_path.write_bytes(audio_bytes)
                ff = "/usr/local/bin/ffmpeg" if os.path.exists("/usr/local/bin/ffmpeg") else "ffmpeg"
                try:
                    subprocess.run(
                        [ff, "-y", "-i", str(raw_path), "-ar", "16000", "-ac", "1", "-f", "wav", str(wav_path)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=10,
                    )
                except Exception as exc:
                    return {"ok": False, "error": f"音频转码失败: {exc}"}
            if self.bt_audio is not None and wav_path.exists():
                res = self.bt_audio.play_wav_file(wav_path)
                if res.get("ok"):
                    return {"ok": True, "message": f"已通过{('蓝牙音箱' if res.get('output')!='plughw:0,1' else '本机喇叭')}播报"}
            if os.path.exists("/usr/bin/aplay") and wav_path.exists():
                try:
                    r = subprocess.run(
                        ["/usr/bin/aplay", "-q", "-D", "plughw:0,1", str(wav_path)],
                        capture_output=True,
                        timeout=25,
                    )
                    if r.returncode == 0:
                        return {"ok": True, "message": "已通过板载扬声器播报"}
                except Exception as exc:
                    return {"ok": False, "error": str(exc)}
            if HAS_MAIX and wav_path.exists():
                try:
                    p = maix_audio.Player(str(wav_path))
                    p.play()
                    return {"ok": True, "message": "已通过板载扬声器播报"}
                except Exception as exc:
                    return {"ok": False, "error": str(exc)}
            return {"ok": True, "message": "开发模式模拟播放成功"}

    def play_beep_or_alert(self, text: str = "") -> Dict[str, Any]:
        """Play a short alert tone (or TTS if available) through speaker."""
        # Generate a clean 0.6s 880Hz dual-beep WAV in memory so zero external audio files are needed
        import math, struct
        buf = io.BytesIO()
        sr = 16000
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            frames = bytearray()
            for i in range(int(sr * 0.6)):
                t = i / sr
                env = 1.0 if (0.0 <= t < 0.22 or 0.32 <= t < 0.54) else 0.0
                val = int(12000 * env * math.sin(2 * math.pi * 880 * t))
                frames += struct.pack("<h", val)
            wf.writeframes(bytes(frames))
        return self.play_wav_bytes(buf.getvalue())

    def record_mic_clip(self, seconds: float = 3.0) -> bytes:
        """Record a short WAV clip from board dual-mic for half-duplex intercom."""
        seconds = max(1.0, min(seconds, 8.0))
        with self._audio_lock:
            tmp = self.cfg.data_dir / "cache" / "_intercom_out.wav"
            if HAS_MAIX:
                try:
                    rec = maix_audio.Recorder(str(tmp))
                    rec.record(int(seconds * 1000))
                    rec.finish()
                    if tmp.exists():
                        return tmp.read_bytes()
                except Exception:
                    pass
            # Fallback silent WAV
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(b"\x00\x00" * int(16000 * seconds))
            return buf.getvalue()

    def _transcode_to_h264(self, mp4_path: Path) -> bool:
        """Convert mpeg4 MP4 to browser-playable H.264 (libx264 yuv420p + faststart) via PyAV."""
        if not mp4_path or not mp4_path.exists() or mp4_path.stat().st_size < 1024:
            return False
        tmp_out = mp4_path.with_suffix(".h264.mp4")
        try:
            import av
            in_ct = av.open(str(mp4_path))
            in_vid = next((s for s in in_ct.streams if s.type == "video"), None)
            if in_vid is None or in_vid.codec_context.name == "h264":
                in_ct.close()
                return True
            in_aud = next((s for s in in_ct.streams if s.type == "audio"), None)
            out_ct = av.open(str(tmp_out), mode="w", options={"movflags": "faststart"})
            fps = int(round(float(in_vid.average_rate or 8))) or 8
            out_vid = out_ct.add_stream("libx264", rate=fps)
            out_vid.width = in_vid.width
            out_vid.height = in_vid.height
            out_vid.pix_fmt = "yuv420p"
            out_vid.options = {"preset": "ultrafast", "crf": "26"}
            out_aud = None
            if in_aud is not None:
                try:
                    out_aud = out_ct.add_stream("aac", rate=in_aud.rate or 16000)
                    out_aud.layout = in_aud.layout.name if getattr(in_aud, "layout", None) else "mono"
                except Exception:
                    out_aud = None
            for pkt in in_ct.demux([s for s in (in_vid, in_aud) if s is not None]):
                if pkt.dts is None:
                    continue
                if pkt.stream.type == "video":
                    for frame in pkt.decode():
                        for op in out_vid.encode(frame):
                            out_ct.mux(op)
                elif pkt.stream.type == "audio" and out_aud is not None:
                    for frame in pkt.decode():
                        frame.pts = None
                        for op in out_aud.encode(frame):
                            out_ct.mux(op)
            for op in out_vid.encode():
                out_ct.mux(op)
            if out_aud is not None:
                for op in out_aud.encode():
                    out_ct.mux(op)
            out_ct.close()
            in_ct.close()
            if tmp_out.exists() and tmp_out.stat().st_size > 1024:
                tmp_out.replace(mp4_path)
                return True
        except Exception:
            try:
                if tmp_out.exists():
                    tmp_out.unlink()
            except OSError:
                pass
        return False

    def _start_recording(self, event_id: int, duration_sec: int, with_audio: bool = True) -> bool:
        with self._rec_lock:
            if self._rec_proc is not None:
                self._rec_until = max(self._rec_until, time.time() + duration_sec)
                return True
            out_path = self.storage.new_video_path(prefix=f"evt{event_id}")
            raw_vid = out_path.with_suffix(".raw.mp4") if with_audio else out_path
            ff = "/usr/local/bin/ffmpeg" if os.path.exists("/usr/local/bin/ffmpeg") else "ffmpeg"
            cmd = [
                ff,
                "-y",
                "-f", "image2pipe",
                "-vcodec", "mjpeg",
                "-r", "8",
                "-i", "-",
                "-vcodec", "mpeg4",
                "-q:v", "6",
                "-movflags", "+faststart",
                str(raw_vid),
            ]
            try:
                self._rec_proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self._rec_started_at = time.time()
                self._rec_until = self._rec_started_at + duration_sec
                self._rec_event_id = event_id
                self._rec_file = out_path
                self._rec_with_audio = bool(with_audio and os.path.exists("/usr/bin/arecord"))
                if self._rec_with_audio:
                    aud_path = out_path.with_suffix(".wav")
                    self._rec_audio_file = aud_path
                    self._rec_audio_proc = subprocess.Popen(
                        ["/usr/bin/arecord", "-q", "-D", "plughw:0,0", "-f", "S16_LE", "-r", "16000", "-c", "1", str(aud_path)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                return True
            except Exception:
                self._rec_proc = None
                return False

    def _feed_recording_frame(self, jpeg_bytes: bytes) -> None:
        with self._rec_lock:
            if self._rec_proc is None:
                return
            if time.time() >= self._rec_until:
                self._finish_recording_locked()
                return
            try:
                if self._rec_proc.stdin:
                    self._rec_proc.stdin.write(jpeg_bytes)
            except Exception:
                self._finish_recording_locked()

    def _finish_recording(self) -> None:
        with self._rec_lock:
            self._finish_recording_locked()

    def _finish_recording_locked(self) -> None:
        if self._rec_proc is None:
            return
        proc = self._rec_proc
        aud_proc = self._rec_audio_proc
        aud_file = self._rec_audio_file
        ev_id = self._rec_event_id
        fpath = self._rec_file
        with_audio = self._rec_with_audio

        self._rec_proc = None
        self._rec_audio_proc = None
        self._rec_audio_file = None
        self._rec_event_id = None
        self._rec_file = None
        self._rec_started_at = 0.0
        self._rec_with_audio = False

        if aud_proc is not None:
            try:
                aud_proc.terminate()
                aud_proc.wait(timeout=3)
            except Exception:
                try:
                    aud_proc.kill()
                except Exception:
                    pass
        try:
            if proc.stdin:
                proc.stdin.close()
            proc.wait(timeout=10)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

        if fpath and with_audio:
            raw_vid = fpath.with_suffix(".raw.mp4")
            ff = "/usr/local/bin/ffmpeg" if os.path.exists("/usr/local/bin/ffmpeg") else "ffmpeg"
            if raw_vid.exists() and aud_file and aud_file.exists() and aud_file.stat().st_size > 1000:
                try:
                    r = subprocess.run(
                        [ff, "-y", "-i", str(raw_vid), "-i", str(aud_file), "-c:v", "copy", "-c:a", "aac", "-shortest", "-movflags", "+faststart", str(fpath)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=30,
                    )
                    if r.returncode != 0 and raw_vid.exists():
                        raw_vid.replace(fpath)
                except Exception:
                    if raw_vid.exists():
                        raw_vid.replace(fpath)
            elif raw_vid.exists():
                raw_vid.replace(fpath)
            for tmpf in (raw_vid, aud_file):
                if tmpf and tmpf.exists() and tmpf != fpath:
                    try:
                        tmpf.unlink()
                    except OSError:
                        pass

        if fpath and fpath.exists() and fpath.stat().st_size > 1024:
            self._transcode_to_h264(fpath)
        if ev_id and fpath and fpath.exists() and fpath.stat().st_size > 1024:
            self.db.update_event(ev_id, {"video_file": fpath.name})

    def _notify_async(self, event_id: int) -> None:
        ev = self.db.get_event(event_id)
        if not ev:
            return
        ip = self.get_board_ip()
        port = self.cfg.get().get("port", 8000)
        url = f"http://{ip}:{port}/" if ip else ""
        res = self.notifier.notify_event(ev, board_url=url)
        if res.get("any_ok"):
            self.db.update_event(event_id, {"notified": 1})

    def _handle_dwell_event(self, frames: list, dwell_sec: float) -> None:
        cfg = self.cfg.get()
        jpeg_bytes = frames[-1] if frames else self.get_latest_jpeg()
        snap_file = self.storage.save_snapshot(jpeg_bytes, prefix="evt")
        ai_res = self.ai.analyze_doorway(frames, dwell_sec)
        pol = evaluate_policy("person_dwell", ai_res, cfg)

        ev = {
            "ts": time.time(),
            "event_type": "person_dwell",
            "risk_level": pol["risk_level"],
            "person_type": ai_res.get("person_type", "stranger"),
            "behavior": ai_res.get("behavior", "门口停留"),
            "summary": ai_res.get("summary", "门口检测到人员停留"),
            "snapshot_file": snap_file,
            "locked": pol["should_lock_video"],
            "audio_action": pol["audio_action"],
            "latency_ms": ai_res.get("latency_ms", 0),
            "trace": {"dwell_sec": round(dwell_sec, 1), "ai": ai_res, "policy": pol},
        }
        ev_id = self.db.add_event(ev)
        self.db.append_trace({"event_id": ev_id, **ev})

        rec_sec = int(cfg.get("rules", {}).get("record_sec", 15))
        self._start_recording(ev_id, rec_sec)

        if pol.get("should_play_deterrent"):
            self.play_beep_or_alert(cfg.get("rules", {}).get("deterrent_text", ""))
        if pol.get("should_notify"):
            self._notify_async(ev_id)

    def _run_loop(self) -> None:
        if not HAS_MAIX:
            self.hardware_ready = False
            while not self._stop.is_set():
                self._latest_ts = time.time()
                self._feed_recording_frame(self._latest_jpeg)
                self._stop.wait(0.2)
            return

        cam = None
        disp = None
        ts = None
        detector = None
        try:
            model_path = "/root/models/yolo11n.mud"
            if os.path.exists(model_path):
                detector = nn.YOLO11(model=model_path, dual_buff=True)
                cam = camera.Camera(detector.input_width(), detector.input_height(), detector.input_format())
            else:
                cam = camera.Camera(640, 480)
            self.hardware_ready = True

            frame_cnt = 0
            fps_t0 = time.time()
            last_rec_feed = 0.0
            last_ss_draw = 0.0
            last_flip = None
            hw_flip_ok = True

            while not self._stop.is_set():
                cfg = self.cfg.get()
                want_flip = bool(cfg.get("camera_flip", False))
                if want_flip != last_flip:
                    last_flip = want_flip
                    try:
                        cam.hmirror(want_flip)
                        cam.vflip(want_flip)
                        hw_flip_ok = True
                    except Exception:
                        hw_flip_ok = False

                img = cam.read()
                if img is None:
                    time.sleep(0.05)
                    continue
                if want_flip and not hw_flip_ok:
                    try:
                        img = img.rotate(180)
                    except Exception:
                        pass

                rules = cfg.get("rules", {})
                roi = rules.get("roi", [0.08, 0.08, 0.84, 0.84])
                rx = int(roi[0] * img.width())
                ry = int(roi[1] * img.height())
                rw = int(roi[2] * img.width())
                rh = int(roi[3] * img.height())

                person_in_roi = 0
                if detector is not None and cfg.get("armed", True):
                    objs = detector.detect(img, conf_th=float(rules.get("conf_threshold", 0.45)), iou_th=0.45)
                    for obj in objs:
                        label = detector.labels[obj.class_id] if obj.class_id < len(detector.labels) else ""
                        if label == "person":
                            cx = obj.x + obj.w // 2
                            cy = obj.y + obj.h // 2
                            if rx <= cx <= rx + rw and ry <= cy <= ry + rh:
                                person_in_roi += 1
                                img.draw_rect(obj.x, obj.y, obj.w, obj.h, color=image.COLOR_RED, thickness=2)

                self.last_person_count = person_in_roi
                now = time.time()

                # Encode JPEG for streaming & recording (~8 fps cap)
                if now - last_rec_feed >= 0.12:
                    jpg = img.to_jpeg(quality=75).to_bytes()
                    with self._frame_lock:
                        self._latest_jpeg = jpg
                        self._latest_ts = now
                        if not self._recent_frames or (now - self._latest_ts >= 0) and len(self._recent_frames) < 4:
                            self._recent_frames.append(jpg)
                        elif len(self._recent_frames) >= 4:
                            self._recent_frames = self._recent_frames[-3:] + [jpg]
                    self._feed_recording_frame(jpg)
                    last_rec_feed = now

                # Dwell timer -> async multi-frame VLM analysis
                if cfg.get("armed", True):
                    if person_in_roi > 0:
                        if self._dwell_start is None:
                            self._dwell_start = now
                        dwell = now - self._dwell_start
                        if dwell >= float(rules.get("dwell_sec", 5.0)) and (now - self._last_trigger_ts) >= float(rules.get("cooldown_sec", 30.0)):
                            self._last_trigger_ts = now
                            self._dwell_start = None
                            burst = self.get_burst_frames(3)
                            threading.Thread(
                                target=self._handle_dwell_event,
                                args=(burst, dwell),
                                daemon=True,
                            ).start()
                    else:
                        self._dwell_start = None

                # 2.4-inch LCD screensaver periodic refresh (double-tap wake is handled in _touch_wake_loop)
                with self._disp_lock:
                    smode = cfg.get("screen_mode", "normal")
                    if self._disp is not None and smode == "screensaver" and not self._waking_screen and (now - last_ss_draw >= 1.5):
                        last_ss_draw = now
                        try:
                            frame = self._render_cn_screensaver(cfg)
                            if frame is not None:
                                self._disp.show(frame)
                        except Exception:
                            pass

                frame_cnt += 1
                if now - fps_t0 >= 2.0:
                    self.fps = round(frame_cnt / (now - fps_t0), 1)
                    frame_cnt = 0
                    fps_t0 = now
        except Exception as exc:
            self.db.append_trace({"event_type": "camera_error", "error": str(exc)})
        finally:
            self._finish_recording()
            if cam is not None:
                try:
                    cam.close()
                except Exception:
                    pass
