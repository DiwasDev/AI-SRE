"""Minimal synthetic Python e-commerce checkout app for the Reference Scenario."""

from __future__ import annotations

import json
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any


def parse_simple_yaml(text: str) -> dict[str, Any]:
    """Parse flat key: value YAML using Python stdlib so sandbox images need no extra deps."""
    data: dict[str, Any] = {}
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, raw_val = line.split(":", 1)
        val = raw_val.strip().strip('"').strip("'")
        if val.lower() in {"true", "false"}:
            data[key.strip()] = val.lower() == "true"
        else:
            try:
                data[key.strip()] = int(val)
            except ValueError:
                try:
                    data[key.strip()] = float(val)
                except ValueError:
                    data[key.strip()] = val
    return data


def load_config(config_path: Path) -> dict[str, Any]:
    return parse_simple_yaml(config_path.read_text(encoding="utf-8"))


def handle_request(
    method: str, path: str, body: dict[str, Any] | None, config_path: Path
) -> tuple[int, dict[str, Any], str | None]:
    """Pure request handler used by HTTP server and seam tests. Returns (status, json_body, error_trace)."""
    if method == "GET" and path == "/health":
        return 200, {"status": "ok"}, None

    if method == "POST" and path == "/checkout":
        try:
            cfg = load_config(config_path)
            payload = body or {}
            amount_cents = int(payload.get("amount_cents", 2500))
            quantity = int(payload.get("quantity", 1))
            max_items = int(cfg["max_items"])
            if quantity <= 0 or quantity > max_items:
                raise ValueError(f"quantity {quantity} out of bounds (1..{max_items})")
            divisor = float(cfg["price_divisor"])
            if divisor <= 0:
                raise ZeroDivisionError(f"invalid price_divisor={divisor!r} in config.yaml")
            subtotal = (amount_cents * quantity) / divisor
            total = round(subtotal * (1.0 + float(cfg["tax_rate"])), 2)
            return 200, {"currency": str(cfg["currency"]), "total": total}, None
        except Exception:
            return 500, {"error": "internal_server_error"}, traceback.format_exc()

    return 404, {"error": "not_found"}, None


def make_server(config_path: Path, host: str = "127.0.0.1", port: int = 0) -> HTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self._dispatch("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._dispatch("POST")

        def _dispatch(self, method: str) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            body = json.loads(raw.decode("utf-8") or "{}")
            status, resp, _ = handle_request(method, self.path, body, config_path)
            encoded = json.dumps(resp).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    return HTTPServer((host, port), Handler)
