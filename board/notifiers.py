"""Notification adapters: Feishu, WeCom (企业微信), DingTalk (钉钉), and generic Webhook."""
import time
from datetime import datetime
from typing import Any, Dict

import requests

from config import ConfigStore


class NotifierManager:
    def __init__(self, config_store: ConfigStore):
        self.cfg = config_store

    def notify_event(self, ev: Dict[str, Any], board_url: str = "") -> Dict[str, Any]:
        ncfg = self.cfg.get_section("notifiers") or {}
        results: Dict[str, Any] = {"feishu": None, "wecom": None, "dingtalk": None, "webhook": None, "any_ok": False}

        if ncfg.get("feishu_enabled"):
            results["feishu"] = self._send_feishu(ev, board_url)
            if results["feishu"].get("ok"):
                results["any_ok"] = True

        if ncfg.get("wecom_enabled"):
            results["wecom"] = self._send_wecom(ev, board_url)
            if results["wecom"].get("ok"):
                results["any_ok"] = True

        if ncfg.get("dingtalk_enabled"):
            results["dingtalk"] = self._send_dingtalk(ev, board_url)
            if results["dingtalk"].get("ok"):
                results["any_ok"] = True

        if ncfg.get("webhook_enabled") and ncfg.get("webhook_url"):
            results["webhook"] = self._send_generic_webhook(ncfg["webhook_url"], ev)
            if results["webhook"].get("ok"):
                results["any_ok"] = True

        return results

    def _format_text(self, ev: Dict[str, Any], board_url: str = "") -> tuple[str, str]:
        risk = ev.get("risk_level", "medium")
        badge = {"high": "高危告警", "medium": "门口提醒", "low": "门口动态"}.get(risk, "提醒")
        if ev.get("event_type") == "doorbell_call":
            badge = "门口一键呼叫家长"
        ts_str = datetime.fromtimestamp(ev.get("ts", time.time())).strftime("%Y-%m-%d %H:%M:%S")
        lines = [
            f"时间：{ts_str}",
            f"内容：{ev.get('summary', '门口检测到活动')}",
            f"行为：{ev.get('behavior', '-')}",
        ]
        if board_url:
            lines.append(f"查看：{board_url}")
        return badge, "\n".join(lines)

    def _send_feishu(self, ev: Dict[str, Any], board_url: str = "") -> Dict[str, Any]:
        url = self.cfg.get_secret("feishu_webhook")
        if not url:
            return {"ok": False, "error": "飞书 Webhook 未配置"}
        risk = ev.get("risk_level", "medium")
        template = {"high": "red", "medium": "orange", "low": "blue"}.get(risk, "orange")
        badge, body_txt = self._format_text(ev, board_url)
        card = {
            "msg_type": "interactive",
            "card": {
                "header": {"title": {"tag": "plain_text", "content": f"脑度中枢 | {badge}"}, "template": template},
                "elements": [{"tag": "markdown", "content": body_txt}],
            },
        }
        try:
            r = requests.post(url, json=card, timeout=6)
            return {"ok": r.status_code == 200, "status": r.status_code}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _send_wecom(self, ev: Dict[str, Any], board_url: str = "") -> Dict[str, Any]:
        url = self.cfg.get_secret("wecom_webhook")
        if not url:
            return {"ok": False, "error": "企业微信 Webhook 未配置"}
        badge, body_txt = self._format_text(ev, board_url)
        payload = {"msgtype": "markdown", "markdown": {"content": f"### 脑度中枢 · {badge}\n{body_txt}"}}
        try:
            r = requests.post(url, json=payload, timeout=6)
            ok = r.status_code == 200 and r.json().get("errcode", 0) == 0
            return {"ok": ok, "status": r.status_code, "body": r.text[:100]}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _send_dingtalk(self, ev: Dict[str, Any], board_url: str = "") -> Dict[str, Any]:
        url = self.cfg.get_secret("dingtalk_webhook")
        if not url:
            return {"ok": False, "error": "钉钉 Webhook 未配置"}
        badge, body_txt = self._format_text(ev, board_url)
        payload = {"msgtype": "markdown", "markdown": {"title": f"脑度中枢 · {badge}", "text": f"### 脑度中枢 · {badge}\n\n{body_txt}"}}
        try:
            r = requests.post(url, json=payload, timeout=6)
            ok = r.status_code == 200 and r.json().get("errcode", 0) == 0
            return {"ok": ok, "status": r.status_code}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _send_generic_webhook(self, url: str, ev: Dict[str, Any]) -> Dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        tok = self.cfg.get_secret("webhook_token")
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        try:
            r = requests.post(url, json=ev, headers=headers, timeout=6)
            return {"ok": 200 <= r.status_code < 300, "status": r.status_code}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def send_test(self, board_url: str = "") -> Dict[str, Any]:
        sample = {
            "ts": time.time(),
            "event_type": "test",
            "risk_level": "medium",
            "behavior": "连通性测试",
            "summary": "来自脑度中枢的测试告警，推送通道工作正常。",
            "audio_action": "silent",
        }
        return self.notify_event(sample, board_url=board_url)
