"""Pure-function Policy Gate for PineGuard.

Models only propose risk_level & behavior; Policy Gate deterministically decides
notifications, video locking, and audio behavior (silent / smart / manual).
"""
from datetime import datetime
from typing import Any, Dict

RISK_RANK = {"low": 1, "medium": 2, "high": 3}


def _in_quiet_hours(now: datetime, quiet_hours: list) -> bool:
    if not quiet_hours or len(quiet_hours) != 2:
        return False
    try:
        sh, sm = [int(x) for x in quiet_hours[0].split(":")]
        eh, em = [int(x) for x in quiet_hours[1].split(":")]
        cur = now.hour * 60 + now.minute
        start = sh * 60 + sm
        end = eh * 60 + em
        if start <= end:
            return start <= cur < end
        return cur >= start or cur < end
    except Exception:
        return False


def evaluate_policy(
    event_type: str,
    ai_result: Dict[str, Any],
    cfg: Dict[str, Any],
    now: datetime | None = None,
) -> Dict[str, Any]:
    now = now or datetime.now()
    rules = cfg.get("rules", {})
    notifiers = cfg.get("notifiers", {})
    audio_mode = cfg.get("audio_mode", "silent")
    quiet = _in_quiet_hours(now, rules.get("quiet_hours", []))

    if event_type == "doorbell_call":
        return {
            "risk_level": "high",
            "should_notify": True,
            "should_lock_video": True,
            "should_play_deterrent": False,
            "audio_action": "call_chime" if audio_mode != "silent" else "silent",
            "reason": "门口触摸屏一键呼叫家长",
        }

    risk = str(ai_result.get("risk_level", "medium")).lower()
    if risk not in RISK_RANK:
        risk = "medium"

    min_risk = str(notifiers.get("notify_min_risk", "medium")).lower()
    should_notify = RISK_RANK.get(risk, 2) >= RISK_RANK.get(min_risk, 2)
    should_lock = risk == "high"

    # Audio policy: silent always stays silent; smart plays deterrent on high risk outside quiet hours
    should_play_deterrent = False
    audio_action = "silent"
    if audio_mode == "smart" and risk == "high" and not quiet:
        should_play_deterrent = True
        audio_action = "deterrent"

    return {
        "risk_level": risk,
        "should_notify": should_notify,
        "should_lock_video": should_lock,
        "should_play_deterrent": should_play_deterrent,
        "audio_action": audio_action,
        "quiet_hours_active": quiet,
        "reason": f"mode={audio_mode}, risk={risk}, quiet={quiet}",
    }
