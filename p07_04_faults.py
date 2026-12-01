#!/usr/bin/env python3
"""P07-04 real HTTP response-loss fault injection (local only)."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from p04_02b_risk_guard import RiskSnapshot
from p05_01_workflow import WorkflowEngine
from p07_02_integration import IntegrationHttpClient, IntegrationReplyProvider

SR = "http://127.0.0.1:8082"
ACCOUNT = "p07-account"
TOKEN = "p07-token"
PROXY_PORT = 8083
STAMP = str(int(time.time()))


class ProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    dropped = False
    captured: dict = {}

    def log_message(self, *args):
        pass

    def _forward(self, method: str, body: bytes | None = None):
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() not in ("host", "content-length", "connection")}
        req = urllib.request.Request(SR + self.path, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()

    def _read_body(self) -> bytes:
        n = int(self.headers.get("Content-Length", "0"))
        return self.rfile.read(n) if n else b""

    def _reply(self, status: int, body: bytes):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = self._read_body()
        if self.path == "/api/v1/integration/messages" and not ProxyHandler.dropped:
            status, response = self._forward("POST", body)
            ProxyHandler.captured = {"status": status,
                                     "body": json.loads(response.decode()) if response else None}
            ProxyHandler.dropped = True
            # Simulate the response being lost after SR has completed and persisted.
            self.close_connection = True
            self.connection.close()
            return
        status, response = self._forward("POST", body)
        self._reply(status, response)

    def do_GET(self):
        status, response = self._forward("GET")
        self._reply(status, response)


def main() -> int:
    out: dict = {"schema": "p07-04-response-loss", "status": "UNKNOWN"}
    server = ThreadingHTTPServer(("127.0.0.1", PROXY_PORT), ProxyHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    proxy = IntegrationHttpClient(f"http://127.0.0.1:{PROXY_PORT}", TOKEN, timeout=30, account_key=ACCOUNT)
    direct = IntegrationHttpClient(SR, TOKEN, timeout=30, account_key=ACCOUNT)
    provider = IntegrationReplyProvider(proxy, ACCOUNT)
    ext = f"drop-ext-{STAMP}"
    thread_key = f"drop-thread-{STAMP}"
    try:
        with __import__("tempfile").TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "fault.sqlite3", provider=provider,
                                    clock=lambda: 0.0,
                                    risk_snapshot=RiskSnapshot(platform_window_known=True))
            engine.start()
            engine.submit_synthetic("你好，我想了解课程价格和报名流程。", test_key=f"drop-{STAMP}",
                                    account_key=ACCOUNT, conversation_key=thread_key,
                                    user_key=ext, now=0.0)
            batch = engine.tick(3.0)[0]
            request_id = next(iter(provider.requests))
            out["miState"] = batch.state
            out["miDelivery"] = batch.delivery_state
            out["requestId"] = request_id
            out["proxyCapturedStatus"] = ProxyHandler.captured.get("status")
            captured = ProxyHandler.captured.get("body") or {}
            out["srCapturedAssistantId"] = captured.get("assistantMessageId")
            # Reconcile via the original idempotency key, direct to SR.
            recovered = direct.query(request_id)
            out["recovered"] = recovered
            out["sameAssistantId"] = (recovered.get("assistantMessageId")
                                      == captured.get("assistantMessageId"))
            out["sameUserMessageId"] = (recovered.get("userMessageId")
                                        == captured.get("userMessageId"))
            out["recoveredDelivery"] = recovered.get("deliveryState")
            confirmed = direct.confirm_delivery(captured["assistantMessageId"], "CONFIRMED",
                                                "p07_simulated_after_response_loss", 1,
                                                recovered["userId"], recovered["conversationId"])
            out["confirmed"] = confirmed
            out["status"] = "PASS" if all([
                batch.state == "FAILED", out["sameAssistantId"], out["sameUserMessageId"],
                recovered.get("deliveryState") == "GENERATED",
            ]) else "FAIL"
            engine.close()
    except Exception as exc:
        out["status"] = "BLOCKED"
        out["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        server.shutdown()
        server.server_close()
    Path("output/p07_04_response_loss.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(out, ensure_ascii=False, indent=2)[:8000])
    return 0 if out["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
