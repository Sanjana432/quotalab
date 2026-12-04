"""Run the dashboard or replay a request trace from the terminal."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path

from .engine import MAX_CSV_BYTES, SCENARIOS, compare


STATIC = Path(__file__).with_name("static")
ASSETS = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}
SAMPLE = "arrival_ms,client\n0,import-job\n20,import-job\n20,notes-app\n1000,notes-app\n"
MAX_BODY = 90 * 1024


class Workshop(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(8)
        super().setup()

    def respond(self, code, data, media_type="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", media_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def payload(self, code, data):
        self.respond(code, json.dumps(data, ensure_ascii=True).encode("utf-8"))

    def local(self):
        if self.headers.get("Host", "").split(":")[0].lower() in ("localhost", "127.0.0.1"):
            return True
        self.payload(403, {"error": "Open QuotaLab through localhost or 127.0.0.1."})
        return False

    def do_GET(self):
        if not self.local():
            return
        if self.path == "/health":
            self.payload(200, {"status": "ok"})
        elif self.path == "/api/sample.csv":
            self.respond(200, SAMPLE.encode(), "text/csv")
        elif self.path in ASSETS:
            asset, media_type = ASSETS[self.path]
            self.respond(200, (STATIC / asset).read_bytes(), media_type)
        else:
            self.payload(404, {"error": "Page not found."})

    def do_POST(self):
        if not self.local():
            return
        if self.path != "/api/compare":
            self.payload(404, {"error": "Page not found."})
            return
        if self.headers.get_content_type() != "application/json":
            self.payload(415, {"error": "Send application/json."})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 1 <= size <= MAX_BODY:
                self.payload(413, {"error": "The settings and trace must fit in 90 KiB."})
                return
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict) or not set(body) <= {"scenario", "limit", "window_ms", "burst_capacity", "csv"}:
                raise ValueError("Send rate settings and an optional CSV trace.")
            if "csv" in body:
                body["trace_csv"] = body.pop("csv")
                if body["trace_csv"] is None:
                    raise ValueError("Provide the CSV trace as text.")
            result = compare(**body)
        except (ValueError, RecursionError) as exc:
            self.payload(400, {"error": str(exc)})
        except TimeoutError:
            self.payload(408, {"error": "Request timed out."})
        else:
            self.payload(200, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    server = commands.add_parser("serve")
    server.add_argument("--port", default=8161, type=int)
    replay = commands.add_parser("compare")
    replay.add_argument("--scenario", choices=SCENARIOS, default="burst")
    replay.add_argument("--limit", default=6, type=int)
    replay.add_argument("--window-ms", default=10000, type=int)
    replay.add_argument("--burst-capacity", default=6, type=int)
    replay.add_argument("--csv", type=Path)
    args = parser.parse_args()
    if args.command == "serve":
        with ThreadingHTTPServer(("127.0.0.1", args.port), Workshop) as workshop:
            print(f"QuotaLab is running at http://127.0.0.1:{workshop.server_port}", flush=True)
            try:
                workshop.serve_forever()
            except KeyboardInterrupt:
                pass
    else:
        try:
            raw = None
            if args.csv:
                with args.csv.open("rb") as source:
                    raw = source.read(MAX_CSV_BYTES + 1)
                if len(raw) > MAX_CSV_BYTES:
                    raise ValueError("The CSV must fit in 64 KiB.")
                raw = raw.decode("utf-8")
            result = compare(args.scenario, args.limit, args.window_ms, args.burst_capacity, raw)
            print(json.dumps(result, indent=2))
        except (OSError, ValueError) as exc:
            parser.error(str(exc))


if __name__ == "__main__":
    main()
