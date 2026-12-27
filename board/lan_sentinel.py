"""LAN device sentinel, WOL, PC remote control, Home Assistant & weather service."""
import platform
import socket
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional

import requests

from config import ConfigStore
from db import Database


def send_wol(mac: str, broadcast: str = "255.255.255.255", port: int = 9) -> Dict[str, Any]:
    clean = mac.replace(":", "").replace("-", "").strip()
    if len(clean) != 12:
        return {"ok": False, "error": f"MAC 地址格式无效: {mac}"}
    try:
        magic = bytes.fromhex("FF" * 6 + clean * 16)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.sendto(magic, (broadcast or "255.255.255.255", port))
        return {"ok": True, "message": f"已发送 WOL 魔术包到 {mac}"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def ping_host(ip: str, timeout_sec: int = 1) -> bool:
    if not ip:
        return False
    is_win = platform.system().lower().startswith("win")
    cmd = ["ping", "-n", "1", "-w", str(timeout_sec * 1000), ip] if is_win else ["ping", "-c", "1", "-W", str(timeout_sec), ip]
    try:
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout_sec + 2)
        return r.returncode == 0
    except Exception:
        return False


class LanSentinel:
    def __init__(self, config_store: ConfigStore, db: Database):
        self.cfg = config_store
        self.db = db
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.weather_info: Dict[str, Any] = {
            "ok": False,
            "temp_c": None,
            "rain_mm": 0.0,
            "will_rain": False,
            "summary": "尚未获取天气",
            "updated_at": 0,
        }
        self._last_weather_ts = 0.0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="lan-sentinel")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def scan_once(self) -> List[Dict[str, Any]]:
        devices = self.cfg.get_section("lan_devices") or []
        now = time.time()
        results = []
        for d in devices:
            ip = d.get("ip", "")
            online = ping_host(ip, timeout_sec=1) if ip else False
            row = {
                "id": d["id"],
                "name": d.get("name", d["id"]),
                "ip": ip,
                "mac": d.get("mac", ""),
                "dev_type": d.get("type", "generic"),
                "online": online,
                "last_seen": now if online else 0,
                "checked_at": now,
            }
            self.db.upsert_lan_status(row)
            results.append(row)
        return results

    def discover_lan_neighbors(self) -> List[Dict[str, Any]]:
        """Read real Linux ARP/neighbor table to discover genuine online devices on LAN."""
        found = []
        seen = set()
        try:
            r = subprocess.run(["ip", "neigh", "show"], capture_output=True, text=True, timeout=4)
            for line in r.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 5 and "lladdr" in parts:
                    ip = parts[0]
                    mac = parts[parts.index("lladdr") + 1]
                    state = parts[-1]
                    if ip not in seen and ":" not in ip and state not in ("FAILED", "INCOMPLETE"):
                        seen.add(ip)
                        found.append({"ip": ip, "mac": mac.upper(), "state": state})
        except Exception:
            pass
        return found

    def _auto_locate_ip(self) -> Dict[str, Any]:
        """Auto-detect real city & lat/lon from public IP (no API key needed)."""
        try:
            r = requests.get("http://ip-api.com/json/?lang=zh-CN", timeout=5)
            if r.status_code == 200:
                d = r.json()
                if d.get("status") == "success" and d.get("lat") and d.get("lon"):
                    city = d.get("city") or d.get("regionName") or "本地"
                    return {"ok": True, "city": city, "lat": float(d["lat"]), "lon": float(d["lon"])}
        except Exception:
            pass
        try:
            r = requests.get("https://ipwho.is/", timeout=5)
            if r.status_code == 200:
                d = r.json()
                if d.get("success") and d.get("latitude") and d.get("longitude"):
                    return {"ok": True, "city": d.get("city") or "本地", "lat": float(d["latitude"]), "lon": float(d["longitude"])}
        except Exception:
            pass
        return {"ok": False}

    def refresh_weather(self) -> Dict[str, Any]:
        wcfg = self.cfg.get_section("weather") or {}
        if not wcfg.get("enabled", True):
            return self.weather_info
        city = wcfg.get("city", "")
        lat = float(wcfg.get("latitude", 0.0) or 0.0)
        lon = float(wcfg.get("longitude", 0.0) or 0.0)
        if wcfg.get("auto_locate", True) or (lat == 0.0 and lon == 0.0):
            loc = self._auto_locate_ip()
            if loc.get("ok"):
                city, lat, lon = loc["city"], loc["lat"], loc["lon"]
                self.cfg.update_section("weather", {"city": city, "latitude": lat, "longitude": lon})
        if lat == 0.0 and lon == 0.0:
            self.weather_info["summary"] = "等待定位"
            return self.weather_info
        url = (
            f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
            "&current=temperature_2m,precipitation,weather_code&hourly=precipitation_probability"
            "&forecast_days=1&timezone=auto"
        )
        try:
            r = requests.get(url, timeout=6)
            if r.status_code == 200:
                data = r.json()
                cur = data.get("current", {})
                temp = cur.get("temperature_2m")
                rain = float(cur.get("precipitation", 0.0) or 0.0)
                probs = data.get("hourly", {}).get("precipitation_probability", [])[:6]
                max_prob = max(probs) if probs else 0
                will_rain = rain > 0.1 or max_prob >= 60
                summary = f"{city} {temp}°C" + (" · 近期有雨，记得带伞" if will_rain else " · 天气良好")
                self.weather_info = {
                    "ok": True,
                    "city": city,
                    "temp_c": temp,
                    "rain_mm": rain,
                    "max_rain_prob": max_prob,
                    "will_rain": will_rain,
                    "summary": summary.strip(),
                    "updated_at": time.time(),
                }
        except Exception as exc:
            self.weather_info["error"] = str(exc)
        self._last_weather_ts = time.time()
        return self.weather_info

    def execute_device_action(self, device_id: str, action: str) -> Dict[str, Any]:
        devices = self.cfg.get_section("lan_devices") or []
        target = next((d for d in devices if d.get("id") == device_id), None)
        if not target:
            return {"ok": False, "error": f"未找到设备 {device_id}"}

        allowed_actions = target.get("actions", [])
        if action not in allowed_actions:
            return {"ok": False, "error": f"动作 {action} 不在设备白名单 {allowed_actions} 中"}

        if action == "wol":
            return send_wol(target.get("mac", ""), target.get("broadcast", "255.255.255.255"))

        if action in ("reboot", "shutdown", "lock_screen"):
            agent_url = target.get("agent_url", "").rstrip("/")
            if not agent_url:
                return {"ok": False, "error": "未配置电脑受控端地址 (agent_url)"}
            tok = self.cfg.get_secret("device_tokens", device_id)
            headers = {"Authorization": f"Bearer {tok}"} if tok else {}
            try:
                r = requests.post(f"{agent_url}/action", json={"action": action}, headers=headers, timeout=5)
                return {"ok": r.status_code == 200, "status": r.status_code, "body": r.text[:160]}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

        if target.get("adapter") == "home_assistant":
            ha = self.cfg.get_section("home_assistant") or {}
            base = ha.get("base_url", "").rstrip("/")
            tok = self.cfg.get_secret("ha_token")
            entity = target.get("entity_id", "")
            if not base or not tok or not entity:
                return {"ok": False, "error": "Home Assistant 配置不完整"}
            domain = entity.split(".")[0]
            svc_map = {"on": "turn_on", "off": "turn_off", "toggle": "toggle", "open": "open_cover", "close": "close_cover"}
            svc = svc_map.get(action, action)
            try:
                r = requests.post(
                    f"{base}/api/services/{domain}/{svc}",
                    headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                    json={"entity_id": entity},
                    timeout=5,
                )
                return {"ok": 200 <= r.status_code < 300, "status": r.status_code}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

        if target.get("adapter") == "http":
            act_cfg = target.get("http_actions", {}).get(action)
            if not act_cfg or not act_cfg.get("url"):
                return {"ok": False, "error": f"未配置 HTTP 动作 {action}"}
            try:
                r = requests.request(
                    act_cfg.get("method", "POST"),
                    act_cfg["url"],
                    json=act_cfg.get("body"),
                    timeout=5,
                )
                return {"ok": 200 <= r.status_code < 300, "status": r.status_code}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

        return {"ok": False, "error": f"设备 {device_id} 未配置可执行动作 {action}"}

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.scan_once()
                if time.time() - self._last_weather_ts > 1800:
                    self.refresh_weather()
            except Exception:
                pass
            self._stop.wait(60.0)
