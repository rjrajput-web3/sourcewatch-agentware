"""Live monitoring — terminal status + a tiny local dashboard.

The agent writes ``status.json`` in the output dir at every step (current
step, last tool call, decisions, cost so far). ``--serve`` exposes that file
on http://127.0.0.1:8765 as a self-refreshing page, so a human can watch
the agent work — and hit the kill switch — without touching its terminal.

Stdlib only. The dashboard binds to 127.0.0.1 and serves read-only status;
its one POST endpoint (``/stop``) only creates the STOP file, the same
kill switch the CLI uses.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .trace import utcnow


class Monitor:
    def __init__(self, output_dir: Path):
        self.status_path = output_dir / "status.json"
        self.state: dict = {
            "state": "idle",
            "step": "",
            "last_tool": "",
            "decisions": [],
            "cost_usd": 0.0,
            "updated": utcnow(),
        }

    def update(self, **fields) -> None:
        self.state.update(fields)
        self.state["updated"] = utcnow()
        try:
            self.status_path.write_text(
                json.dumps(self.state, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        except OSError:
            pass  # monitoring must never crash the run

    def decide(self, text: str) -> None:
        self.state["decisions"] = (self.state.get("decisions") or [])[-9:] + [text]
        self.update()


_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>SourceWatch — live</title>
<meta http-equiv="refresh" content="2">
<style>
body{font-family:ui-monospace,Menlo,monospace;background:#0d1117;color:#e6edf3;margin:2rem}
h1{font-size:1.2rem}.card{border:1px solid #30363d;border-radius:8px;padding:1rem;margin:.6rem 0;background:#161b22}
.k{color:#7ee787}.warn{color:#f0883e}button{background:#da3633;color:#fff;border:0;border-radius:6px;padding:.6rem 1.2rem;font-size:1rem;cursor:pointer}
li{margin:.2rem 0}
</style></head><body>
<h1>SourceWatch — live monitoring</h1>
<div class="card">state: <span class="k">__STATE__</span><br>step: __STEP__<br>last tool: __TOOL__<br>cost so far: $__COST__<br>updated: __UPDATED__</div>
<div class="card">recent decisions:<ul>__DECISIONS__</ul></div>
<form method="POST" action="/stop"><button type="submit">■ KILL SWITCH — stop the agent</button></form>
<p>Refreshes every 2s. The kill switch creates the STOP file; the agent checks it before every tool call and halts mid-run.</p>
</body></html>"""


def serve_dashboard(monitor: Monitor, stop_file: Path, port: int = 8765) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the terminal clean
            pass

        def do_GET(self):
            s = monitor.state
            decisions = "".join(f"<li>{d}</li>" for d in s.get("decisions", [])) or "<li>—</li>"
            page = (
                _PAGE.replace("__STATE__", str(s.get("state", "")))
                .replace("__STEP__", str(s.get("step", "")))
                .replace("__TOOL__", str(s.get("last_tool", "")))
                .replace("__COST__", f"{s.get('cost_usd', 0):.4f}")
                .replace("__UPDATED__", str(s.get("updated", "")))
                .replace("__DECISIONS__", decisions)
            )
            body = page.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if self.path == "/stop":
                stop_file.write_text(f"stopped via dashboard at {utcnow()}\n", encoding="utf-8")
                self.send_response(303)
                self.send_header("Location", "/")
                self.end_headers()
            else:
                self.send_response(404)
                self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
