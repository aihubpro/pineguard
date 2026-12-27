"""Configuration and secret management for PineGuard.

Separates non-sensitive config (config.json) from secrets (secrets.json, 0600).
"""
import copy
import hashlib
import json
import os
import secrets as py_secrets
import threading
from pathlib import Path
from typing import Any, Dict

DATA_DIR = Path(os.environ.get("PINEGUARD_DATA_DIR", "/data/pineguard"))
CONFIG_PATH = DATA_DIR / "config.json"
SECRETS_PATH = DATA_DIR / "secrets.json"

DEFAULT_CONFIG: Dict[str, Any] = {
    "device_name": "脑度中枢 · 玄关",
    "port": 8000,
    "audio_mode": "silent",  # silent | smart | manual
    "audio_output": "local",  # local | bluetooth
    "bt_speaker_mac": "",
    "speaker_volume": 75,    # 0-100 hardware DAC gain
    "mic_gain": 65,          # 0-100 hardware ADC mic gain
    "screen_mode": "normal",  # normal | screensaver | off
    "screen_brightness": 60,  # 0-100 LCD backlight percent
    "camera_flip": False,     # False = 正向安装, True = 倒挂 180° 翻转
    "armed": True,
    "modules": {
        "doorguard": True,
        "ocr_scanner": True,
        "vox_tts": True,
        "lan_sentinel": True,
        "agent_cpm": True,
        "realtime_o5": False,
    },
    "rules": {
        "roi": [0.08, 0.08, 0.84, 0.84],  # [x, y, w, h] normalized
        "conf_threshold": 0.45,
        "dwell_sec": 5.0,
        "cooldown_sec": 30.0,
        "record_sec": 15,
        "quiet_hours": ["22:00", "07:00"],
        "deterrent_text": "您已进入监控区域，现场画面已录像上传云端保存。",
    },
    "models": {
        "roles": {
            "vision": "mb_vision",
            "vision_fallback": "mock_vision",
            "text": "mb_text",
        },
        "providers": [
            {
                "id": "mb_vision",
                "name": "MiniCPM-V-4.7-1B",
                "kind": "openai",
                "scope": "cloud",
                "base_url": "https://api.modelbest.cn/v1",
                "model": "MiniCPM-V-4.7-1B",
                "timeout_sec": 10,
                "enabled": True,
            },
            {
                "id": "mb_text",
                "name": "MiniCPM5-2B",
                "kind": "openai",
                "scope": "cloud",
                "base_url": "https://api.modelbest.cn/v1",
                "model": "MiniCPM5-2B",
                "timeout_sec": 8,
                "enabled": True,
            },
            {
                "id": "mock_vision",
                "name": "板端离线兜底",
                "kind": "mock",
                "scope": "local",
                "base_url": "",
                "model": "local-fallback",
                "timeout_sec": 1,
                "enabled": True,
            },
        ],
    },
    "storage": {
        "local_target": "emmc",  # emmc | sdcard
        "default_targets": ["emmc"],  # emmc | sdcard | nas
        "video_targets": [],          # empty = follow default_targets
        "photo_targets": [],          # empty = follow default_targets
        "audio_targets": [],          # empty = follow default_targets
        "doorguard_targets": [],      # legacy fallback
        "ocr_targets": [],            # empty = follow default_targets
        "cache_max_mb": 1500,
        "nas_type": "none",  # none | webdav | netdisk | smb
        "webdav_url": "",
        "webdav_user": "",
        "smb_mount_path": "/mnt/nas/pineguard",
        "auto_upload": True,
        "delete_local_after_upload": False,
    },
    "notifiers": {
        "feishu_enabled": False,
        "wecom_enabled": False,
        "dingtalk_enabled": False,
        "webhook_enabled": False,
        "webhook_url": "",
        "notify_min_risk": "medium",  # low | medium | high
    },
    "weather": {
        "enabled": True,
        "auto_locate": True,
        "city": "",
        "latitude": 0.0,
        "longitude": 0.0,
        "rain_voice_remind": True,
    },
    "lan_devices": [],
    "home_assistant": {
        "enabled": False,
        "base_url": "",
    },
    "assistant": {
        "default_model": "auto",
        "temperature": 0.3,
        "system_prompt": "你是脑度中枢内置的家庭 AI 助理，回答简洁、准确、实用。",
        "agents": [
            {"id": "home_butler", "name": "全屋大管家", "desc": "统筹门口安防、查录像、全屋设备巡检与天气提醒", "prompt": "你是家庭全屋大管家，优先调用本地工具解决门口与全屋问题。"},
            {"id": "security_guard", "name": "门口安防官", "desc": "专注快递丢失溯源、可疑人员排查与录像取证", "prompt": "你是严谨的家庭安防官，重点分析人员意图、精确时间点与安全风险。"},
            {"id": "doc_editor", "name": "文档整理师", "desc": "专注 OCR 扫描排版、网页资料提炼与 Markdown 文档存档", "prompt": "你是专业的文档整理师，输出结构清晰、可直接下载保存的 Markdown 文档。"},
        ],
        "skills": {
            "search_events": True,
            "vision_now": True,
            "ocr_now": True,
            "web_fetch": True,
            "daily_brief": True,
            "house_inspect": True,
            "tts_speak": True,
            "lan_scan": True,
            "device_action": True,
        },
        "connectors": [],
        "cron_jobs": [
            {"id": "daily_brief_22", "name": "每晚门口事件日报", "time": "22:00", "action": "daily_brief", "enabled": True, "last_run": ""},
            {"id": "morning_weather_08", "name": "早间天气降雨提醒", "time": "08:00", "action": "weather_remind", "enabled": False, "last_run": ""},
        ],
    },
}


def _hash_password(password: str, salt: str) -> str:
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
    return dk.hex()


def mask_secret(val: str) -> str:
    if not val:
        return ""
    if len(val) <= 8:
        return "****"
    return f"{val[:4]}****{val[-4:]}"


class ConfigStore:
    def __init__(self, data_dir: Path = DATA_DIR):
        self.data_dir = Path(data_dir)
        self.config_path = self.data_dir / "config.json"
        self.secrets_path = self.data_dir / "secrets.json"
        self._lock = threading.RLock()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "cache" / "snapshots").mkdir(parents=True, exist_ok=True)
        (self.data_dir / "cache" / "videos").mkdir(parents=True, exist_ok=True)
        self._config: Dict[str, Any] = {}
        self._secrets: Dict[str, Any] = {}
        self._load()

    def _deep_merge(self, base: dict, override: dict) -> dict:
        out = copy.deepcopy(base)
        for k, v in override.items():
            if isinstance(v, dict) and isinstance(out.get(k), dict):
                out[k] = self._deep_merge(out[k], v)
            else:
                out[k] = copy.deepcopy(v)
        return out

    def _load(self) -> None:
        with self._lock:
            if self.config_path.exists():
                try:
                    raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                    self._config = self._deep_merge(DEFAULT_CONFIG, raw)
                except Exception:
                    self._config = copy.deepcopy(DEFAULT_CONFIG)
            else:
                self._config = copy.deepcopy(DEFAULT_CONFIG)
                self._atomic_write(self.config_path, self._config)

            if self.secrets_path.exists():
                try:
                    self._secrets = json.loads(self.secrets_path.read_text(encoding="utf-8"))
                except Exception:
                    self._secrets = {}
            else:
                self._secrets = {}

            changed = False
            if "admin_salt" not in self._secrets or "admin_hash" not in self._secrets:
                salt = py_secrets.token_hex(16)
                default_pw = os.environ.get("PINEGUARD_ADMIN_PASSWORD", "panelai.cn")
                self._secrets["admin_user"] = os.environ.get("PINEGUARD_ADMIN_USER", "naodu")
                self._secrets["admin_salt"] = salt
                self._secrets["admin_hash"] = _hash_password(default_pw, salt)
                changed = True
            if "api_token" not in self._secrets:
                self._secrets["api_token"] = f"pg_{py_secrets.token_urlsafe(24)}"
                changed = True
            for key in ("provider_keys", "device_tokens"):
                if key not in self._secrets:
                    self._secrets[key] = {}
                    changed = True
            for key in ("feishu_webhook", "wecom_webhook", "dingtalk_webhook", "webdav_password", "ha_token", "webhook_token"):
                if key not in self._secrets:
                    self._secrets[key] = ""
                    changed = True
            if changed:
                self._save_secrets()

    def _atomic_write(self, path: Path, obj: dict, mode: int = 0o644) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        try:
            os.chmod(path, mode)
        except OSError:
            pass

    def _save_config(self) -> None:
        self._atomic_write(self.config_path, self._config, 0o644)

    def _save_secrets(self) -> None:
        self._atomic_write(self.secrets_path, self._secrets, 0o600)

    def get(self) -> Dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._config)

    def get_section(self, section: str) -> Any:
        with self._lock:
            return copy.deepcopy(self._config.get(section))

    def update_section(self, section: str, payload: Any) -> Dict[str, Any]:
        with self._lock:
            if section in self._config and isinstance(self._config[section], dict) and isinstance(payload, dict):
                self._config[section] = self._deep_merge(self._config[section], payload)
            else:
                self._config[section] = copy.deepcopy(payload)
            self._save_config()
            return copy.deepcopy(self._config[section])

    def set_value(self, key: str, value: Any) -> None:
        with self._lock:
            self._config[key] = copy.deepcopy(value)
            self._save_config()

    # --- Secret helpers ---
    def verify_credentials(self, username: str, password: str) -> bool:
        with self._lock:
            expected_user = self._secrets.get("admin_user", "naodu")
            if username and username.strip().lower() not in (expected_user.lower(), "admin"):
                return False
            expected = self._secrets.get("admin_hash", "")
            salt = self._secrets.get("admin_salt", "")
            return py_secrets.compare_digest(_hash_password(password, salt), expected)

    def verify_password(self, password: str) -> bool:
        return self.verify_credentials("", password)

    def set_password(self, new_password: str) -> None:
        with self._lock:
            salt = py_secrets.token_hex(16)
            self._secrets["admin_salt"] = salt
            self._secrets["admin_hash"] = _hash_password(new_password, salt)
            self._save_secrets()

    def has_delete_password(self) -> bool:
        with self._lock:
            return bool(self._secrets.get("delete_hash"))

    def verify_delete_password(self, password: str) -> bool:
        with self._lock:
            expected = self._secrets.get("delete_hash", "")
            salt = self._secrets.get("delete_salt", "")
            if not expected:
                return True
            return bool(password and py_secrets.compare_digest(_hash_password(password, salt), expected))

    def set_delete_password(self, new_password: str) -> None:
        with self._lock:
            pw = (new_password or "").strip()
            if not pw:
                self._secrets["delete_salt"] = ""
                self._secrets["delete_hash"] = ""
            else:
                salt = py_secrets.token_hex(16)
                self._secrets["delete_salt"] = salt
                self._secrets["delete_hash"] = _hash_password(pw, salt)
            self._save_secrets()

    def get_api_token(self) -> str:
        with self._lock:
            return self._secrets.get("api_token", "")

    def verify_api_token(self, token: str) -> bool:
        with self._lock:
            expected = self._secrets.get("api_token", "")
            return bool(expected and token and py_secrets.compare_digest(token, expected))

    def rotate_api_token(self) -> str:
        with self._lock:
            tok = f"pg_{py_secrets.token_urlsafe(24)}"
            self._secrets["api_token"] = tok
            self._save_secrets()
            return tok

    def get_secret(self, name: str, subkey: str = "") -> str:
        with self._lock:
            if subkey:
                return str(self._secrets.get(name, {}).get(subkey, ""))
            return str(self._secrets.get(name, ""))

    def set_secret(self, name: str, value: str, subkey: str = "") -> None:
        with self._lock:
            if subkey:
                self._secrets.setdefault(name, {})[subkey] = value
            else:
                self._secrets[name] = value
            self._save_secrets()

    def get_masked_summary(self) -> Dict[str, Any]:
        with self._lock:
            cfg = copy.deepcopy(self._config)
            provider_keys = self._secrets.get("provider_keys", {})
            for p in cfg.get("models", {}).get("providers", []):
                pid = p.get("id", "")
                raw_key = provider_keys.get(pid, "") or os.environ.get("MODELBEST_API_KEY", "")
                p["api_key_masked"] = mask_secret(raw_key)
                p["has_key"] = bool(raw_key)
            cfg["storage"]["webdav_password_masked"] = mask_secret(self._secrets.get("webdav_password", ""))
            cfg["notifiers"]["feishu_webhook_masked"] = mask_secret(self._secrets.get("feishu_webhook", ""))
            cfg["notifiers"]["wecom_webhook_masked"] = mask_secret(self._secrets.get("wecom_webhook", ""))
            cfg["notifiers"]["dingtalk_webhook_masked"] = mask_secret(self._secrets.get("dingtalk_webhook", ""))
            cfg["home_assistant"]["ha_token_masked"] = mask_secret(self._secrets.get("ha_token", ""))
            return cfg
