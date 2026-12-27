"""Lightweight LAN-only Windows PC control agent for PineGuard.

Allows PineGuard (on the same LAN) to safely lock, reboot, or shut down this PC
using a shared Bearer token.
Usage:
    set PC_AGENT_TOKEN=your_secret_token
    python pc_control_agent.py
"""
import json
import os
import subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer

TOKEN = os.environ.get("PC_AGENT_TOKEN", "change_me_token")
PORT = int(os.environ.get("PC_AGENT_PORT", "8765"))


class AgentHandler(BaseHTTPRequestHandler):
    def _reply(self, code: int, obj: dict) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:
        if self.path != "/action":
            self._reply(404, {"ok": False, "error": "Not found"})
            return
        if self.headers.get("Authorization", "") != f"Bearer {TOKEN}":
            self._reply(401, {"ok": False, "error": "Invalid token"})
            return
        length = int(self.headers.get("Content-Length", "0") or 0)
        body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        action = body.get("action", "")
        if action == "lock_screen":
            subprocess.Popen(["rundll32.exe", "user32.dll,LockWorkStation"])
        elif action == "reboot":
            subprocess.Popen(["shutdown", "/r", "/t", "5"])
        elif action == "shutdown":
            subprocess.Popen(["shutdown", "/s", "/t", "5"])
        else:
            self._reply(400, {"ok": False, "error": f"Unsupported action: {action}"})
            return
        self._reply(200, {"ok": True, "message": f"已触发 {action}"})


if __name__ == "__main__":
    print(f"[PineGuard PC Agent] Listening on 0.0.0.0:{PORT}")
    HTTPServer(("0.0.0.0", PORT), AgentHandler).serve_forever()
