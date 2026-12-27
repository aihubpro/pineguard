"""SQLite persistence and JSONL trace logger for PineGuard."""
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


class Database:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.db_path = self.data_dir / "pineguard.db"
        self.trace_path = self.data_dir / "trace.jsonl"
        self._lock = threading.RLock()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    event_type TEXT NOT NULL,
                    risk_level TEXT NOT NULL,
                    person_type TEXT DEFAULT '',
                    behavior TEXT DEFAULT '',
                    summary TEXT DEFAULT '',
                    snapshot_file TEXT DEFAULT '',
                    video_file TEXT DEFAULT '',
                    nas_synced INTEGER DEFAULT 0,
                    nas_path TEXT DEFAULT '',
                    locked INTEGER DEFAULT 0,
                    audio_action TEXT DEFAULT 'none',
                    notified INTEGER DEFAULT 0,
                    latency_ms INTEGER DEFAULT 0,
                    trace_json TEXT DEFAULT '{}'
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS lan_status (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    ip TEXT NOT NULL,
                    mac TEXT DEFAULT '',
                    dev_type TEXT DEFAULT 'generic',
                    online INTEGER DEFAULT 0,
                    last_seen REAL DEFAULT 0,
                    checked_at REAL DEFAULT 0
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS chat_sessions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    agent_id TEXT DEFAULT 'home_butler',
                    model_id TEXT DEFAULT 'auto',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS chat_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tool TEXT DEFAULT '',
                    doc_url TEXT DEFAULT '',
                    matched_json TEXT DEFAULT '[]',
                    ts REAL NOT NULL
                )
                """
            )
            cur.execute("CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts DESC)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_chat_msg_sid ON chat_messages(session_id, id ASC)")
            self._conn.commit()

    def add_event(self, ev: Dict[str, Any]) -> int:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO events (
                    ts, event_type, risk_level, person_type, behavior, summary,
                    snapshot_file, video_file, nas_synced, nas_path, locked,
                    audio_action, notified, latency_ms, trace_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ev.get("ts", time.time()),
                    ev.get("event_type", "motion"),
                    ev.get("risk_level", "low"),
                    ev.get("person_type", ""),
                    ev.get("behavior", ""),
                    ev.get("summary", ""),
                    ev.get("snapshot_file", ""),
                    ev.get("video_file", ""),
                    int(bool(ev.get("nas_synced", False))),
                    ev.get("nas_path", ""),
                    int(bool(ev.get("locked", False))),
                    ev.get("audio_action", "none"),
                    int(bool(ev.get("notified", False))),
                    int(ev.get("latency_ms", 0)),
                    json.dumps(ev.get("trace", {}), ensure_ascii=False),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def update_event(self, event_id: int, fields: Dict[str, Any]) -> None:
        if not fields:
            return
        allowed = {
            "video_file", "nas_synced", "nas_path", "locked",
            "notified", "audio_action", "summary", "risk_level",
        }
        clean = {k: v for k, v in fields.items() if k in allowed}
        if not clean:
            return
        sets = ", ".join(f"{k}=?" for k in clean.keys())
        vals = list(clean.values()) + [event_id]
        with self._lock:
            self._conn.execute(f"UPDATE events SET {sets} WHERE id=?", vals)
            self._conn.commit()

    def get_event(self, event_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
            return dict(row) if row else None

    def list_events(
        self,
        limit: int = 50,
        offset: int = 0,
        risk_level: str = "",
        locked_only: bool = False,
    ) -> List[Dict[str, Any]]:
        where = []
        params: List[Any] = []
        if risk_level:
            where.append("risk_level=?")
            params.append(risk_level)
        if locked_only:
            where.append("locked=1")
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        params.extend([limit, offset])
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM events {clause} ORDER BY ts DESC LIMIT ? OFFSET ?",
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_event(self, event_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM events WHERE id=?", (event_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def list_unsynced_events(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM events WHERE nas_synced=0 AND (video_file != '' OR snapshot_file != '') ORDER BY ts ASC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def upsert_lan_status(self, item: Dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO lan_status (id, name, ip, mac, dev_type, online, last_seen, checked_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name,
                    ip=excluded.ip,
                    mac=excluded.mac,
                    dev_type=excluded.dev_type,
                    online=excluded.online,
                    last_seen=CASE WHEN excluded.online=1 THEN excluded.last_seen ELSE lan_status.last_seen END,
                    checked_at=excluded.checked_at
                """,
                (
                    item["id"],
                    item["name"],
                    item["ip"],
                    item.get("mac", ""),
                    item.get("dev_type", "generic"),
                    int(bool(item.get("online", False))),
                    float(item.get("last_seen", 0)),
                    float(item.get("checked_at", time.time())),
                ),
            )
            self._conn.commit()

    def list_lan_status(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM lan_status ORDER BY id ASC").fetchall()
            return [dict(r) for r in rows]

    def list_chat_sessions(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM chat_sessions ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def create_chat_session(self, sid: str, title: str = "新对话", agent_id: str = "home_butler", model_id: str = "auto") -> Dict[str, Any]:
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO chat_sessions (id, title, agent_id, model_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (sid, title, agent_id, model_id, now, now),
            )
            self._conn.commit()
        return {"id": sid, "title": title, "agent_id": agent_id, "model_id": model_id, "created_at": now, "updated_at": now}

    def delete_chat_session(self, sid: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM chat_messages WHERE session_id=?", (sid,))
            self._conn.execute("DELETE FROM chat_sessions WHERE id=?", (sid,))
            self._conn.commit()

    def add_chat_message(self, sid: str, role: str, content: str, tool: str = "", doc_url: str = "", matched: Optional[list] = None) -> int:
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO chat_messages (session_id, role, content, tool, doc_url, matched_json, ts) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (sid, role, content, tool, doc_url, json.dumps(matched or [], ensure_ascii=False), now),
            )
            if role == "user":
                row = self._conn.execute("SELECT title FROM chat_sessions WHERE id=?", (sid,)).fetchone()
                if row and row["title"] == "新对话":
                    new_t = content.strip().replace("\n", " ")[:18] or "新对话"
                    self._conn.execute("UPDATE chat_sessions SET title=?, updated_at=? WHERE id=?", (new_t, now, sid))
                else:
                    self._conn.execute("UPDATE chat_sessions SET updated_at=? WHERE id=?", (now, sid))
            else:
                self._conn.execute("UPDATE chat_sessions SET updated_at=? WHERE id=?", (now, sid))
            self._conn.commit()
            return int(cur.lastrowid)

    def list_chat_messages(self, sid: str, limit: int = 80) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM chat_messages WHERE session_id=? ORDER BY id ASC LIMIT ?", (sid, limit)
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["matched_events"] = json.loads(d.get("matched_json") or "[]")
                except Exception:
                    d["matched_events"] = []
                out.append(d)
            return out

    def append_trace(self, entry: Dict[str, Any]) -> None:
        record = {"ts": time.time(), **entry}
        line = json.dumps(record, ensure_ascii=False)
        with self._lock:
            with self.trace_path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
