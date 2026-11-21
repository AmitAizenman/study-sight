"""Tiny dependency-free web server for the seat dashboard.

  python -m study_sight.dashboard [--port 8000] [--host 127.0.0.1]

Serves index.html plus /api/seats (the seats JSON) and /api/status (the monitor's status JSON).
Only seat shapes and free/occupied state are exposed - never camera frames.
"""
import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))


class Handler(BaseHTTPRequestHandler):
    seats_file = "configs/seats/classroom.json"
    status_file = "runtime/status.json"

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path, ctype):
        try:
            with open(path, "rb") as f:
                self._send(200, f.read(), ctype)
        except FileNotFoundError:
            self._send(404, json.dumps({"error": "not found", "file": os.path.basename(path)}).encode(),
                       "application/json")

    def do_GET(self):
        route = self.path.split("?")[0]
        if route in ("/", "/index.html"):
            self._file(os.path.join(HERE, "index.html"), "text/html; charset=utf-8")
        elif route == "/api/seats":
            self._file(os.path.abspath(self.seats_file), "application/json")
        elif route == "/api/status":
            self._file(os.path.abspath(self.status_file), "application/json")
        else:
            self._send(404, b"not found", "text/plain")

    def log_message(self, *a):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to expose on your network")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--seats", default="configs/seats/classroom.json")
    ap.add_argument("--status", default="runtime/status.json")
    a = ap.parse_args()
    Handler.seats_file, Handler.status_file = a.seats, a.status
    print(f"Dashboard on http://{a.host}:{a.port}")
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
