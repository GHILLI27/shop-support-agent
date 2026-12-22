"""Web demo:  python app.py   then open http://localhost:8000
Customer chat at /, shop owner inbox at /owner."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agent import config, tools, tracing
from agent.agent import SupportAgent

WEB = config.ROOT / "web"
LOCK = threading.Lock()
tracing.setup()
BOT = SupportAgent()


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            return self._send(200, (WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
        if self.path == "/owner":
            return self._send(200, (WEB / "owner.html").read_bytes(), "text/html; charset=utf-8")
        if self.path == "/api/owner":
            with LOCK:
                return self._json(200, {"approvals": tools.pending_approvals(), "tickets": tools.open_tickets()})
        self._json(404, {"error": "not found"})

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self._json(400, {"error": "bad request"})
        if self.path == "/api/chat":
            msg = str(body.get("message", "")).strip()[:1000]
            if not msg:
                return self._json(400, {"error": "empty message"})
            with LOCK:
                r = BOT.handle(msg, session_id=str(body.get("session", "web"))[:50])
            r.pop("_effects", None)
            return self._json(200, r)
        if self.path == "/api/owner":
            rid, act = str(body.get("id", "")), str(body.get("action", ""))
            with LOCK:
                if rid.startswith("A-") and act in ("approved", "rejected"):
                    tools.set_status(tools.APPROVALS_FILE, rid, act)
                elif rid.startswith("T-") and act == "close":
                    rec = next((t for t in tools.open_tickets() if t["id"] == rid), None)
                    ans = str(body.get("answer", "")).strip()
                    if rec and ans:
                        tools.learn_owner_answer(rec["message"], ans)
                    tools.set_status(tools.TICKETS_FILE, rid, "closed")
                else:
                    return self._json(400, {"error": "bad action"})
            return self._json(200, {"ok": True})
        self._json(404, {"error": "not found"})

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", 8000), Handler)
    print("Open http://localhost:8000  (owner inbox: http://localhost:8000/owner)  Ctrl+C to stop")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        tracing.shutdown()
