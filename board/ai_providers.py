"""OpenAI-compatible multi-provider AI client for PineGuard Hub.

Supports:
- MiniCPM-V-4.7 (multi-frame burst video/action understanding)
- MiniCPM-OCR-1.0 (document / express label / invoice OCR)
- VoxCPM2 (natural speech synthesis via SSE audio stream)
- MiniCPM5 / Agent CPM (natural language tool orchestration)
- Any OpenAI-compatible 3rd-party or local Ollama/vLLM model
"""
import base64
import json
import os
import re
import time
from typing import Any, Dict, List, Optional

import requests

from config import ConfigStore

VISION_PROMPT = """你是一个安装在家庭入口处的AI感知中枢。请综合观察连续画面，判断人员身份与连续动作意图，并严格仅输出一段合法 JSON（不要 markdown 代码块）：
{
  "risk_level": "low 或 medium 或 high",
  "person_type": "family / delivery / neighbor / stranger / suspicious / none",
  "behavior": "简短连续动作标签，如：正常路过、放下快递、拿走包裹、儿童停留、长时间徘徊、贴小广告、试拉门把手、遮挡镜头",
  "summary": "用一句简洁自然的中文描述发生了什么（不超过40字）"
}"""

OCR_PROMPT = """请精准识别图片中的所有文字内容（如快递单号/收件人、物业通知、发票金额、书本错题或文档内容），按清晰的 Markdown 结构整理输出。不要编造图片中不存在的内容。"""

AGENT_SYSTEM_PROMPT = """你是「脑度中枢（Naodu Hub）」的内置 24 小时后台 AI 助理。你可以理解用户指令并选择调用以下工具之一（严格输出 JSON，不要多余文字）：
可用工具：
1. {"tool":"search_events","args":{"query":"快递丢了 / 小孩几点回家 / 有没有小偷或陌生人"},"reply":"正在为你翻查门口历史事件与抓拍记录..."} — 自动检索历史事件与录像，精准定位物件丢失、人员出现时间并附带录像入口
2. {"tool":"vision_now","args":{},"reply":"正在查看当前镜头画面并分析..."} — 立即查看当前摄像头画面并分析
3. {"tool":"ocr_now","args":{},"reply":"正在扫描识别镜头前的文档并保存..."} — 拍摄并 OCR 识别文档/快递单并存为文件
4. {"tool":"house_inspect","args":{},"reply":"正在执行全屋状态一键巡检..."} — 综合巡检门口安防、全屋联网设备、天气与存储空间
5. {"tool":"search_files","args":{"keyword":"关键词"},"reply":"正在文件中心为你检索资料..."} — 查找已保存的录像、抓拍或扫描文档
6. {"tool":"web_fetch","args":{"url":"https://...","instruction":"总结要点"},"reply":"正在抓取网页并整理成文档..."} — 浏览指定网页，总结并保存为可下载文档
7. {"tool":"write_doc","args":{"title":"文档标题","topic":"要整理的内容要求"},"reply":"正在为你撰写并保存文档..."} — 生成结构化 Markdown 文档并存入文件中心
8. {"tool":"daily_brief","args":{},"reply":"正在汇总今日门口事件生成日报..."} — 汇总门口事件生成日报存入文件中心并推飞书
9. {"tool":"tts_speak","args":{"text":"要播报的话"},"reply":"已通过板载扬声器播报"} — 让板子开口说一句话
10. {"tool":"lan_scan","args":{},"reply":"正在扫描家里局域网设备..."} — 查看家里所有联网设备在线状态
11. {"tool":"device_action","args":{"device_id":"home_pc","action":"wol"},"reply":"已发送指令"} — 控制局域网设备（wol/reboot/lock_screen）
12. {"tool":"weather","args":{},"reply":"正在查询实时天气..."} — 查询当前天气与降雨提醒
13. {"tool":"chat","args":{},"reply":"直接用中文回答用户问题"} — 普通问答无需调用工具"""


def _extract_json(text: str) -> Dict[str, Any]:
    text = (text or "").strip()
    m = re.search(r"\{.*\}", text, flags=re.S)
    if m:
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return {}


class AIProviderManager:
    def __init__(self, config_store: ConfigStore):
        self.cfg = config_store

    def _find_provider(self, provider_id: str) -> Optional[Dict[str, Any]]:
        providers = self.cfg.get_section("models").get("providers", [])
        for p in providers:
            if p.get("id") == provider_id:
                return p
        return None

    def _get_key(self, provider_id: str) -> str:
        k = self.cfg.get_secret("provider_keys", provider_id)
        if k:
            return k
        # Share primary ModelBest key across official MiniCPM models if not set separately
        k_mb = self.cfg.get_secret("provider_keys", "mb_vision")
        if k_mb:
            return k_mb
        return os.environ.get("MODELBEST_API_KEY", "")

    def _call_chat(
        self,
        base_url: str,
        api_key: str,
        model: str,
        messages: List[Dict[str, Any]],
        timeout: float = 12.0,
        max_tokens: int = 512,
    ) -> Dict[str, Any]:
        t0 = time.time()
        if not base_url or not model:
            return {"ok": False, "error": "base_url 或 model 未配置", "latency_ms": 0}
        if not api_key:
            return {"ok": False, "error": "API Key 未配置（请先在配置中心填入 MAP 个人 API Key）", "latency_ms": 0}
        url = f"{base_url.rstrip('/')}/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        payload = {"model": model, "messages": messages, "temperature": 0.2, "max_tokens": max_tokens}
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
            latency_ms = int((time.time() - t0) * 1000)
            if resp.status_code != 200:
                return {"ok": False, "error": f"HTTP {resp.status_code}: {resp.text[:200]}", "latency_ms": latency_ms}
            data = resp.json()
            text = data["choices"][0]["message"]["content"]
            return {"ok": True, "text": text, "latency_ms": latency_ms, "model": model}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "latency_ms": int((time.time() - t0) * 1000)}

    def analyze_doorway(self, frames: List[bytes] | bytes, dwell_sec: float = 0.0) -> Dict[str, Any]:
        """Multi-frame video/action understanding with MiniCPM-V-4.7."""
        frame_list = [frames] if isinstance(frames, (bytes, bytearray)) else list(frames)[:4]
        models_cfg = self.cfg.get_section("models")
        roles = models_cfg.get("roles", {})
        candidates = [roles.get("vision", "mb_vision"), roles.get("vision_fallback", "mock_vision")]
        prompt = f"{VISION_PROMPT}\n补充线索：连续采集 {len(frame_list)} 帧，门口停留约 {dwell_sec:.1f} 秒。"

        content: List[Dict[str, Any]] = [{"type": "text", "text": prompt}]
        for jpg in frame_list:
            b64 = base64.b64encode(jpg).decode("ascii")
            content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})

        last_err = ""
        for pid in candidates:
            if not pid:
                continue
            provider = self._find_provider(pid)
            if not provider or not provider.get("enabled", True):
                continue
            if provider.get("kind") == "mock":
                return {
                    "ok": True,
                    "provider": pid,
                    "model": "mock-vlm",
                    "latency_ms": 5,
                    "fallback": bool(last_err),
                    "fallback_reason": last_err,
                    "risk_level": "medium",
                    "person_type": "stranger",
                    "behavior": "门口人员停留（云端未配置或降级）",
                    "summary": f"本地检测到门口人员停留 {dwell_sec:.0f} 秒（云端未启用）",
                }
            res = self._call_chat(
                provider.get("base_url", ""),
                self._get_key(pid),
                provider.get("model", ""),
                [{"role": "user", "content": content}],
                timeout=float(provider.get("timeout_sec", 12)),
            )
            if res.get("ok"):
                parsed = _extract_json(res.get("text", ""))
                risk = str(parsed.get("risk_level", "medium")).lower()
                if risk not in ("low", "medium", "high"):
                    risk = "medium"
                return {
                    "ok": True,
                    "provider": pid,
                    "model": res.get("model", ""),
                    "latency_ms": res.get("latency_ms", 0),
                    "frames_used": len(frame_list),
                    "fallback": bool(last_err),
                    "risk_level": risk,
                    "person_type": str(parsed.get("person_type", "stranger")),
                    "behavior": str(parsed.get("behavior", "门口人员活动")),
                    "summary": str(parsed.get("summary", res.get("text", "")[:40])),
                }
            last_err = res.get("error", "unknown")

        return {
            "ok": False,
            "provider": "none",
            "model": "none",
            "latency_ms": 0,
            "fallback": True,
            "fallback_reason": last_err,
            "risk_level": "medium",
            "person_type": "stranger",
            "behavior": "本地检测到门口停留",
            "summary": f"门口人员停留 {dwell_sec:.0f} 秒（模型降级）",
        }

    def ocr_document(self, jpeg_bytes: bytes, custom_prompt: str = "") -> Dict[str, Any]:
        """High-accuracy document / express label / invoice OCR via MiniCPM-OCR-1.0."""
        p = self._find_provider("mb_vision") or {}
        base_url = p.get("base_url", "https://api.modelbest.cn/v1")
        api_key = self._get_key("mb_ocr")
        model = "MiniCPM-OCR-1.0"
        b64 = base64.b64encode(jpeg_bytes).decode("ascii")
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": custom_prompt or OCR_PROMPT},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                ],
            }
        ]
        res = self._call_chat(base_url, api_key, model, messages, timeout=15.0, max_tokens=1024)
        if not res.get("ok") and p.get("model"):
            # Fallback to MiniCPM-V if OCR model ID is unavailable on the user's endpoint
            res = self._call_chat(base_url, api_key, p["model"], messages, timeout=15.0, max_tokens=1024)
        return res

    def synthesize_edge_tts(self, text: str, voice: str = "zh-CN-XiaoxiaoNeural") -> Dict[str, Any]:
        """Zero-key natural Chinese neural TTS via edge-tts + ffmpeg."""
        import subprocess
        t0 = time.time()
        mp3 = self.cfg.data_dir / "cache" / "_tts_edge.mp3"
        wav = self.cfg.data_dir / "cache" / "_tts_edge.wav"
        ff = "/usr/local/bin/ffmpeg" if os.path.exists("/usr/local/bin/ffmpeg") else "ffmpeg"
        try:
            r1 = subprocess.run(
                ["edge-tts", "--voice", voice, "--text", text, "--write-media", str(mp3)],
                capture_output=True,
                timeout=15,
            )
            if r1.returncode != 0 or not mp3.exists():
                return {"ok": False, "error": r1.stderr.decode("utf-8", "replace")[:120]}
            r2 = subprocess.run(
                [ff, "-y", "-i", str(mp3), "-ar", "16000", "-ac", "1", str(wav)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            )
            if r2.returncode == 0 and wav.exists():
                data = wav.read_bytes()
                for f in (mp3, wav):
                    try:
                        f.unlink()
                    except OSError:
                        pass
                return {"ok": True, "audio_bytes": data, "engine": "Edge-TTS", "latency_ms": int((time.time() - t0) * 1000)}
            return {"ok": False, "error": "音频转码失败"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def synthesize_speech(self, text: str, style: str = "自然", engine: str = "auto") -> Dict[str, Any]:
        """Dual-engine TTS: official MAP VoxCPM2 (cloud) + free Edge-TTS (no key needed)."""
        if engine == "free":
            return self.synthesize_edge_tts(text)

        p = self._find_provider("mb_vision") or {}
        base_url = p.get("base_url", "https://api.modelbest.cn/v1").rstrip("/")
        api_key = self._get_key("mb_tts")
        if api_key and engine in ("auto", "voxcpm2"):
            url = f"{base_url}/audio/speech"
            headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
            styled = f"({style}){text}" if style and not text.startswith("(") else text
            payload = {"model": "VoxCPM2", "input": styled, "response_format": "wav"}
            t0 = time.time()
            try:
                r = requests.post(url, headers=headers, json=payload, timeout=15)
                latency_ms = int((time.time() - t0) * 1000)
                if r.status_code == 200:
                    ctype = r.headers.get("Content-Type", "")
                    if "text/event-stream" in ctype or r.content.startswith(b"data:"):
                        chunks = bytearray()
                        for line in r.text.splitlines():
                            if line.startswith("data:"):
                                seg = line[5:].strip()
                                if seg == "[DONE]" or not seg:
                                    continue
                                try:
                                    obj = json.loads(seg)
                                    b64 = obj.get("audio") or obj.get("delta") or obj.get("data", "")
                                    if b64:
                                        chunks.extend(base64.b64decode(b64))
                                except Exception:
                                    pass
                        if chunks:
                            return {"ok": True, "audio_bytes": bytes(chunks), "engine": "VoxCPM2", "latency_ms": latency_ms}
                    else:
                        return {"ok": True, "audio_bytes": r.content, "engine": "VoxCPM2", "latency_ms": latency_ms}
            except Exception:
                pass
            if engine == "voxcpm2":
                return {"ok": False, "error": "VoxCPM2 调用失败，请检查 MAP API Key"}

        if engine == "voxcpm2" and not api_key:
            return {"ok": False, "error": "使用 VoxCPM2 需先在「接口聚合」填入 MAP API Key"}

        return self.synthesize_edge_tts(text)

    def summarize_webpage(self, url: str, instruction: str = "总结核心要点") -> Dict[str, Any]:
        """Fetch a webpage and summarize it into clean Markdown using configured LLM."""
        if not url.startswith(("http://", "https://")):
            return {"ok": False, "error": "网址必须以 http:// 或 https:// 开头"}
        try:
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 NaoduHub/1.1"}, timeout=12)
            r.encoding = r.apparent_encoding or "utf-8"
            html = r.text
            # Strip scripts, styles, and HTML tags cleanly
            clean = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
            clean = re.sub(r"<[^>]+>", "\n", clean)
            clean = re.sub(r"\n{3,}", "\n\n", clean).strip()[:8000]
        except Exception as exc:
            return {"ok": False, "error": f"网页抓取失败: {exc}"}

        p = self._find_provider("mb_text") or self._find_provider("mb_vision") or {}
        api_key = self._get_key(p.get("id", "mb_text"))
        if not api_key:
            return {
                "ok": True,
                "markdown": f"# 网页摘录\n\n来源：{url}\n\n> 当前未配置在线大模型 API Key，以下为提取的纯文本正文：\n\n{clean[:2000]}",
            }
        res = self._call_chat(
            p.get("base_url", "https://api.modelbest.cn/v1"),
            api_key,
            p.get("model", "MiniCPM5-2B"),
            [
                {"role": "system", "content": "你是高效的资料整理助手，请将网页正文整理为清晰的结构化 Markdown 文档。"},
                {"role": "user", "content": f"来源网址：{url}\n任务要求：{instruction}\n\n网页正文：\n{clean}"},
            ],
            timeout=20.0,
            max_tokens=1200,
        )
        if res.get("ok"):
            return {"ok": True, "markdown": f"# 网页整理报告\n\n来源：{url}\n\n{res['text']}", "latency_ms": res.get("latency_ms", 0)}
        return {"ok": False, "error": res.get("error", "总结失败")}

    def generate_document(self, title: str, topic: str) -> Dict[str, Any]:
        """Generate a structured Markdown document via configured LLM."""
        p = self._find_provider("mb_text") or self._find_provider("mb_vision") or {}
        api_key = self._get_key(p.get("id", "mb_text"))
        if not api_key:
            return {"ok": False, "error": "请先在「接口聚合」填入在线大模型 API Key"}
        res = self._call_chat(
            p.get("base_url", "https://api.modelbest.cn/v1"),
            api_key,
            p.get("model", "MiniCPM5-2B"),
            [
                {"role": "system", "content": "请撰写一份排版清晰、专业实用的 Markdown 文档。"},
                {"role": "user", "content": f"文档标题：{title}\n整理要求：{topic}"},
            ],
            timeout=20.0,
            max_tokens=1500,
        )
        if res.get("ok"):
            return {"ok": True, "markdown": res["text"], "latency_ms": res.get("latency_ms", 0)}
        return {"ok": False, "error": res.get("error", "生成失败")}

    def forensic_search_events(self, query: str, events: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Search historical doorway events by natural language (e.g. '快递什么时候丢的', '小孩几点回家')."""
        if not events:
            return {"ok": True, "answer": "目前还没有历史门口事件记录。", "matched_events": []}

        timeline_lines = []
        for e in events[:60]:
            ts_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["ts"]))
            timeline_lines.append(
                f"[ID:{e['id']}] 时间:{ts_str} | 风险:{e['risk_level']} | 人物:{e.get('person_type','')} | 行为:{e.get('behavior','')} | 描述:{e.get('summary','')} | 有录像:{bool(e.get('video_file'))}"
            )
        timeline_txt = "\n".join(timeline_lines)

        p = self._find_provider("mb_text") or self._find_provider("mb_vision") or {}
        api_key = self._get_key(p.get("id", "mb_text"))
        if not api_key:
            # Smart local keyword matching fallback so it works even before API Key is configured!
            kws = [w for w in ("快递", "包裹", "丢", "拿走", "小偷", "陌生", "徘徊", "小孩", "儿童", "孩子", "家人", "呼叫", "高危", "录像") if w in query]
            matched = []
            for e in events:
                blob = f"{e.get('behavior','')} {e.get('summary','')} {e.get('person_type','')} {e.get('risk_level','')} {e.get('event_type','')}"
                if not kws or any(k in blob for k in kws) or ("高危" in query and e.get("risk_level") == "high"):
                    matched.append(e)
            matched = matched[:5] if matched else events[:3]
            lines = [f"为你从最近 {len(events)} 条记录中筛出 {len(matched)} 条最相关的时间点："]
            for e in matched:
                ts_s = time.strftime("%m-%d %H:%M:%S", time.localtime(e["ts"]))
                lines.append(f"• **{ts_s}** — {e.get('behavior') or e['event_type']}：{e.get('summary','')}")
            lines.append("\n（提示：在「接口聚合」填入在线大模型 Key 后，AI 将支持跨多条记录深度推理分析。）")
            return {"ok": True, "answer": "\n".join(lines), "matched_events": matched}

        prompt = (
            "你是家庭安防溯源助理。根据下面按时间倒序排列的门口事件记录，直接、准确地回答用户的提问"
            "（明确给出精确时间点、涉及的人物与行为，并列出最相关的事件 ID 列表）。\n"
            "请严格输出 JSON：{\"answer\": \"自然语言结论，写明准确时间点\", \"event_ids\": [1, 2]}\n\n"
            f"用户提问：{query}\n\n历史事件记录：\n{timeline_txt}"
        )
        res = self._call_chat(
            p.get("base_url", "https://api.modelbest.cn/v1"),
            api_key,
            p.get("model", "MiniCPM5-2B"),
            [{"role": "user", "content": prompt}],
            timeout=15.0,
            max_tokens=512,
        )
        if res.get("ok"):
            parsed = _extract_json(res.get("text", ""))
            ids = set(parsed.get("event_ids", []) or [])
            matched = [e for e in events if e["id"] in ids][:6] or events[:3]
            return {"ok": True, "answer": parsed.get("answer") or res["text"], "matched_events": matched}
        return {"ok": False, "answer": f"溯源分析失败：{res.get('error')}", "matched_events": events[:3]}

    def agent_plan(self, user_msg: str, context_hint: str = "", model_id: str = "auto") -> Dict[str, Any]:
        """Agent CPM natural-language tool planner supporting any configured external OpenAI-compatible LLM."""
        p = None
        if model_id and model_id != "auto":
            p = self._find_provider(model_id)
        if not p:
            roles = self.cfg.get_section("models").get("roles", {})
            p = self._find_provider(roles.get("text", "mb_text")) or self._find_provider("mb_vision") or {}
        base_url = p.get("base_url", "https://api.modelbest.cn/v1")
        model = p.get("model", "MiniCPM5-2B")
        api_key = self._get_key(p.get("id", "mb_text"))
        if not api_key:
            low = user_msg.lower()
            url_m = re.search(r"https?://[^\s]+", user_msg)
            if url_m:
                return {"ok": True, "tool": "web_fetch", "args": {"url": url_m.group(0), "instruction": user_msg}, "reply": f"正在后台抓取网页 {url_m.group(0)} 并存入文件中心"}
            if any(k in low for k in ("什么时候", "几点", "丢了", "小偷", "快递", "小孩", "陌生人", "翻看", "有没有人", "谁来过", "查录像", "找一下")):
                return {"ok": True, "tool": "search_events", "args": {"query": user_msg}, "reply": "正在为你自动翻查门口历史记录与关键时间点..."}
            if any(k in low for k in ("巡检", "家里怎么样", "总体状态")):
                return {"ok": True, "tool": "house_inspect", "args": {}, "reply": "正在执行全屋状态一键巡检..."}
            if any(k in low for k in ("找文件", "文件在哪", "文档列表")):
                return {"ok": True, "tool": "search_files", "args": {"keyword": user_msg}, "reply": "正在文件中心为你检索..."}
            if any(k in low for k in ("日报", "简报", "汇总")):
                return {"ok": True, "tool": "daily_brief", "args": {}, "reply": "正在汇总今日门口事件生成日报并存入文件中心"}
            if any(k in low for k in ("扫", "ocr", "快递", "文档", "发票")):
                return {"ok": True, "tool": "ocr_now", "args": {}, "reply": "正在拍摄并识别文档"}
            if any(k in low for k in ("看门", "画面", "谁在", "门口")):
                return {"ok": True, "tool": "vision_now", "args": {}, "reply": "正在查看门口画面"}
            if any(k in low for k in ("天气", "下雨", "温度")):
                return {"ok": True, "tool": "weather", "args": {}, "reply": "正在查询天气"}
            if any(k in low for k in ("在线", "设备", "扫描", "局域网")):
                return {"ok": True, "tool": "lan_scan", "args": {}, "reply": "正在扫描家里联网设备"}
            if any(k in low for k in ("开电脑", "唤醒", "wol")):
                return {"ok": True, "tool": "device_action", "args": {"device_id": "home_pc", "action": "wol"}, "reply": "正在唤醒家里电脑"}
            if any(k in low for k in ("播报", "喊话", "说话")):
                return {"ok": True, "tool": "tts_speak", "args": {"text": user_msg}, "reply": "正在通过扬声器播报"}
            return {"ok": True, "tool": "chat", "args": {}, "reply": "当前尚未配置在线大模型 API Key，请先在「接口聚合」填入任意 OpenAI 兼容模型（MiniCPM / DeepSeek / 千问等）。你现在也可以直接贴一个网址让我抓取存成文档，或让我生成今日门口日报、查天气、扫描设备。"}

        messages = [
            {"role": "system", "content": AGENT_SYSTEM_PROMPT},
            {"role": "user", "content": f"{context_hint}\n用户指令：{user_msg}"},
        ]
        res = self._call_chat(base_url, api_key, model, messages, timeout=10.0, max_tokens=256)
        if not res.get("ok"):
            return {"ok": False, "tool": "chat", "args": {}, "reply": f"模型调用失败：{res.get('error')}"}
        parsed = _extract_json(res.get("text", ""))
        return {
            "ok": True,
            "tool": parsed.get("tool", "chat"),
            "args": parsed.get("args", {}),
            "reply": parsed.get("reply", res.get("text", "")),
            "latency_ms": res.get("latency_ms", 0),
        }

    def test_provider(self, provider_id: str) -> Dict[str, Any]:
        provider = self._find_provider(provider_id)
        if not provider:
            return {"ok": False, "error": f"未找到模型源 {provider_id}"}
        if provider.get("kind") == "mock":
            return {"ok": True, "latency_ms": 1, "reply": "Mock 通道正常"}
        res = self._call_chat(
            provider.get("base_url", ""),
            self._get_key(provider_id),
            provider.get("model", ""),
            [{"role": "user", "content": "请只回复：连接正常"}],
            timeout=float(provider.get("timeout_sec", 10)),
            max_tokens=32,
        )
        if res.get("ok"):
            return {"ok": True, "latency_ms": res["latency_ms"], "reply": res["text"][:60]}
        return {"ok": False, "latency_ms": res.get("latency_ms", 0), "error": res.get("error", "连接失败")}
