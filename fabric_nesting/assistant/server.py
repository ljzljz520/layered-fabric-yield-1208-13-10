"""Stdlib HTTP server + JSON API for the lay adjustment assistant UI.

No third-party web framework is required.  The browser page is served from
``assistant/web/`` and talks to :class:`AssistantService`; the same service
facade is exercised directly by the test suite.

Endpoints:

* ``GET  /``                     the assistant workbench page
* ``GET  /app.js`` / ``/styles.css``
* ``GET  /api/state``           rolls (quota + holds), tickets, event log
* ``GET  /api/orders``          the 20 review orders (summaries)
* ``GET  /api/plans?order_id=`` 30 locked trial plans + native evaluations
* ``POST /api/approve``         {order_id, plan_id} -> signed ticket + hold
* ``POST /api/cancel``          {ticket_id} -> release hold, zero deduction
* ``POST /api/issue``           {ticket_id} -> commit / debit roll quota
* ``POST /api/review``          run the 20-order reconciliation campaign
* ``GET  /api/review/latest``   last written reports/assistant_review.json
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .ledger import AssistantService
from .reconcile import REPORT_PATH, run_review

WEB_DIR = Path(__file__).resolve().parent / "web"

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
}

_STATIC_FILES = {
    "/": "index.html",
    "/index.html": "index.html",
    "/app.js": "app.js",
    "/styles.css": "styles.css",
}


def make_handler(service: AssistantService):
    class AssistantHandler(BaseHTTPRequestHandler):
        server_version = "FabricAssistant/1.0"

        def log_message(self, fmt: str, *args) -> None:  # quiet by default
            return

        # ---- helpers -----------------------------------------------------
        def _send_json(self, payload: dict, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, name: str) -> None:
            path = (WEB_DIR / name).resolve()
            if WEB_DIR.resolve() not in path.parents and path != WEB_DIR.resolve() / name:
                self._send_json({"error": "forbidden"}, 403)
                return
            if not path.is_file():
                self._send_json({"error": f"missing asset {name}"}, 404)
                return
            body = path.read_bytes()
            ctype = _CONTENT_TYPES.get(path.suffix, "application/octet-stream")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict:
            length = int(self.headers.get("Content-Length", 0) or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError as exc:
                raise ValueError(f"invalid JSON body: {exc}") from exc
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object")
            return data

        # ---- routing ------------------------------------------------------
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            route = parsed.path
            try:
                if route in _STATIC_FILES:
                    self._send_file(_STATIC_FILES[route])
                    return
                if route == "/api/state":
                    self._send_json(service.state())
                    return
                if route == "/api/orders":
                    self._send_json({"orders": service.list_orders()})
                    return
                if route == "/api/plans":
                    qs = parse_qs(parsed.query)
                    order_id = (qs.get("order_id") or [""])[0]
                    if not order_id:
                        self._send_json({"error": "order_id required"}, 400)
                        return
                    self._send_json(service.plans_for_order(order_id))
                    return
                if route == "/api/review/latest":
                    if REPORT_PATH.is_file():
                        self._send_json(json.loads(
                            REPORT_PATH.read_text(encoding="utf-8")))
                    else:
                        self._send_json({"available": False})
                    return
                self._send_json({"error": "not found", "route": route}, 404)
            except KeyError as exc:
                self._send_json({"error": f"not found: {exc.args[0]}"}, 404)
            except Exception as exc:  # boundary: report API failures as JSON
                self._send_json({"error": f"{type(exc).__name__}: {exc}"}, 500)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            route = parsed.path
            try:
                body = self._read_json_body()
                if route == "/api/approve":
                    ticket = service.approve(body["order_id"], body["plan_id"])
                    self._send_json({"ticket": ticket.to_dict(),
                                     "state": service.state()}, 201)
                    return
                if route == "/api/cancel":
                    ticket = service.cancel(body["ticket_id"])
                    self._send_json({"ticket": ticket.to_dict(),
                                     "state": service.state()})
                    return
                if route == "/api/issue":
                    ticket = service.issue(body["ticket_id"])
                    self._send_json({"ticket": ticket.to_dict(),
                                     "state": service.state()})
                    return
                if route == "/api/review":
                    report = run_review(verbose=False, write=True)
                    self._send_json({"passed": report.passed,
                                     "report": report.to_dict()})
                    return
                self._send_json({"error": "not found", "route": route}, 404)
            except KeyError as exc:
                self._send_json({"error": f"not found: {exc.args[0]}"}, 404)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
            except Exception as exc:
                self._send_json({"error": f"{type(exc).__name__}: {exc}"}, 500)

    return AssistantHandler


def build_server(service: AssistantService | None = None,
                host: str = "127.0.0.1", port: int = 8765,
                ) -> ThreadingHTTPServer:
    service = service or AssistantService()
    handler = make_handler(service)
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.daemon_threads = True
    return httpd


def serve(host: str = "127.0.0.1", port: int = 8765) -> None:
    httpd = build_server(host=host, port=port)
    actual_port = httpd.server_address[1]
    print(f"铺布调整助手界面已启动: http://{host}:{actual_port}/")
    print("按 Ctrl+C 停止。")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        httpd.server_close()


def run_in_thread(service: AssistantService | None = None,
                  port: int = 0) -> tuple[ThreadingHTTPServer, threading.Thread]:
    """Test helper: start the API on an ephemeral port in a daemon thread."""
    httpd = build_server(service=service, port=port)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, thread
