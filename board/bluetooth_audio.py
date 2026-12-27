"""Bluetooth 5.4 speaker management & online music/radio player for Naodu Hub."""
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from config import ConfigStore


class BluetoothAudioManager:
    def __init__(self, config_store: ConfigStore):
        self.cfg = config_store
        self._lock = threading.RLock()
        self._music_proc: Optional[subprocess.Popen] = None
        self._music_pipe: Optional[subprocess.Popen] = None
        self.current_track: str = ""

    def _run_bt(self, *args: str, timeout: int = 8) -> str:
        if not os.path.exists("/usr/bin/bluetoothctl"):
            return ""
        try:
            r = subprocess.run(["/usr/bin/bluetoothctl", *args], capture_output=True, text=True, timeout=timeout)
            return r.stdout
        except Exception:
            return ""

    def _parse_devices(self, raw: str) -> List[Dict[str, str]]:
        out = []
        seen = set()
        for line in raw.splitlines():
            m = re.match(r"Device\s+([0-9A-Fa-f:]{17})\s+(.*)", line.strip())
            if m:
                mac, name = m.group(1).upper(), m.group(2).strip()
                if mac not in seen:
                    seen.add(mac)
                    out.append({"mac": mac, "name": name or mac})
        return out

    def get_status(self) -> Dict[str, Any]:
        paired = self._parse_devices(self._run_bt("devices", "Paired"))
        connected = self._parse_devices(self._run_bt("devices", "Connected"))
        conn_macs = {d["mac"] for d in connected}
        for d in paired:
            d["connected"] = d["mac"] in conn_macs
        show_out = self._run_bt("show")
        discoverable = "Discoverable: yes" in show_out
        cfg = self.cfg.get()
        return {
            "ok": True,
            "available": os.path.exists("/usr/bin/bluetoothctl"),
            "discoverable": discoverable,
            "a2dp_ready": os.path.exists("/usr/bin/bluealsa-aplay") or os.path.exists("/usr/bin/paplay"),
            "audio_output": cfg.get("audio_output", "local"),  # local | bluetooth
            "bt_mac": cfg.get("bt_speaker_mac", "") or (connected[0]["mac"] if connected else ""),
            "connected": connected,
            "paired": paired,
        }

    def set_discoverable(self, enabled: bool) -> Dict[str, Any]:
        if not os.path.exists("/usr/bin/bluetoothctl"):
            return {"ok": False, "error": "本机未找到 bluetoothctl"}
        self._run_bt("power", "on", timeout=4)
        self._run_bt("pairable", "on" if enabled else "off", timeout=4)
        self._run_bt("discoverable", "on" if enabled else "off", timeout=4)
        return {"ok": True, "discoverable": bool(enabled), "message": "已开启蓝牙可被发现" if enabled else "已关闭蓝牙可被发现"}

    def scan(self, seconds: int = 5) -> Dict[str, Any]:
        if not os.path.exists("/usr/bin/bluetoothctl"):
            return {"ok": False, "error": "本机未找到 bluetoothctl", "devices": []}
        self._run_bt("power", "on", timeout=4)
        try:
            subprocess.run(
                ["/usr/bin/bluetoothctl", "--timeout", str(max(3, min(seconds, 10))), "scan", "on"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=seconds + 4,
            )
        except Exception:
            pass
        devs = self._parse_devices(self._run_bt("devices"))
        conn_macs = {d["mac"] for d in self._parse_devices(self._run_bt("devices", "Connected"))}
        named = [d for d in devs if d["name"].replace("-", ":").upper() != d["mac"]]
        res = named or devs[:20]
        for d in res:
            d["connected"] = d["mac"] in conn_macs
        return {"ok": True, "devices": res}

    def connect(self, mac: str) -> Dict[str, Any]:
        mac = mac.strip().upper()
        if not re.match(r"^[0-9A-F:]{17}$", mac):
            return {"ok": False, "error": "MAC 地址无效"}
        self._run_bt("power", "on", timeout=4)
        self._run_bt("pair", mac, timeout=12)
        self._run_bt("trust", mac, timeout=6)
        out = self._run_bt("connect", mac, timeout=15)
        ok = "Connection successful" in out or mac in {d["mac"] for d in self._parse_devices(self._run_bt("devices", "Connected"))}
        if ok:
            self.cfg.set_value("bt_speaker_mac", mac)
            self.cfg.set_value("audio_output", "bluetooth")
            return {"ok": True, "mac": mac, "message": f"已连接蓝牙设备 {mac}"}
        return {"ok": False, "error": out.strip()[-140:] or "连接失败，请确认设备已开启配对模式"}

    def disconnect(self, mac: str) -> Dict[str, Any]:
        mac = mac.strip().upper()
        self._run_bt("disconnect", mac, timeout=8)
        self.cfg.set_value("audio_output", "local")
        return {"ok": True, "message": "已断开蓝牙连接并切回本机喇叭"}

    def get_aplay_device(self) -> str:
        cfg = self.cfg.get()
        if cfg.get("audio_output") == "bluetooth":
            mac = cfg.get("bt_speaker_mac", "")
            if not mac:
                conn = self._parse_devices(self._run_bt("devices", "Connected"))
                if conn:
                    mac = conn[0]["mac"]
            if mac and os.path.exists("/usr/bin/bluealsa"):
                return f"bluealsa:DEV={mac},PROFILE=a2dp"
        return "plughw:0,1"

    def play_wav_file(self, wav_path: Path) -> Dict[str, Any]:
        cfg = self.cfg.get()
        if cfg.get("audio_output") == "bluetooth" and os.path.exists("/usr/bin/paplay"):
            r = subprocess.run(["/usr/bin/paplay", str(wav_path)], capture_output=True, timeout=25)
            if r.returncode == 0:
                return {"ok": True, "output": "bluetooth"}
        dev = self.get_aplay_device()
        r = subprocess.run(["/usr/bin/aplay", "-q", "-D", dev, str(wav_path)], capture_output=True, timeout=25)
        if r.returncode == 0:
            return {"ok": True, "output": dev}
        # Fallback to local speaker if BT unavailable
        if dev != "plughw:0,1":
            r2 = subprocess.run(["/usr/bin/aplay", "-q", "-D", "plughw:0,1", str(wav_path)], capture_output=True, timeout=25)
            if r2.returncode == 0:
                return {"ok": True, "output": "local_fallback"}
        return {"ok": False, "error": r.stderr.decode("utf-8", "replace")[:140]}

    def is_music_playing(self) -> bool:
        with self._lock:
            return (
                self._music_proc is not None
                and self._music_proc.poll() is None
                and self._music_pipe is not None
                and self._music_pipe.poll() is None
            )

    def play_music_url(self, url: str) -> Dict[str, Any]:
        url = url.strip()
        if not url:
            return {"ok": False, "error": "请选择或输入音频源地址"}
        self.stop_music()
        ff = "/usr/local/bin/ffmpeg" if os.path.exists("/usr/local/bin/ffmpeg") else "ffmpeg"
        dev = self.get_aplay_device()
        ff_cmd = [
            ff, "-hide_banner", "-loglevel", "error",
            "-user_agent", "Mozilla/5.0",
            "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5",
            "-i", url,
            "-f", "s16le", "-acodec", "pcm_s16le", "-ar", "44100", "-ac", "2", "-",
        ]
        with self._lock:
            try:
                p_ff = subprocess.Popen(ff_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                if self.cfg.get().get("audio_output") == "bluetooth" and os.path.exists("/usr/bin/paplay"):
                    p_play = subprocess.Popen(
                        ["/usr/bin/paplay", "--raw", "--format=s16le", "--rate=44100", "--channels=2"],
                        stdin=p_ff.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    )
                else:
                    p_play = subprocess.Popen(
                        ["/usr/bin/aplay", "-q", "-D", dev, "-f", "S16_LE", "-r", "44100", "-c", "2", "-t", "raw"],
                        stdin=p_ff.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    )
                if p_ff.stdout:
                    p_ff.stdout.close()
                time.sleep(0.7)
                if p_ff.poll() is not None:
                    err = (p_ff.stderr.read() if p_ff.stderr else b"").decode("utf-8", "replace").strip()
                    self._music_pipe, self._music_proc = p_ff, p_play
                    self.stop_music()
                    return {"ok": False, "error": err[-160:] or "音频源无法连接或格式不支持"}
                if p_play.poll() is not None:
                    err = (p_play.stderr.read() if p_play.stderr else b"").decode("utf-8", "replace").strip()
                    self._music_pipe, self._music_proc = p_ff, p_play
                    self.stop_music()
                    return {"ok": False, "error": err[-160:] or "本机音频设备打开失败"}
                self._music_pipe = p_ff
                self._music_proc = p_play
                self.current_track = url
                return {"ok": True, "message": "正在播放", "output": dev}
            except Exception as exc:
                self.stop_music()
                return {"ok": False, "error": str(exc)}

    def stop_music(self) -> Dict[str, Any]:
        with self._lock:
            for p in (self._music_proc, self._music_pipe):
                if p is not None:
                    try:
                        p.terminate()
                        p.wait(timeout=2)
                    except Exception:
                        try:
                            p.kill()
                        except Exception:
                            pass
            self._music_proc = None
            self._music_pipe = None
            self.current_track = ""
        return {"ok": True, "message": "已停止播放"}
