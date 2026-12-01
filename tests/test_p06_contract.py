"""P06 integration-contract tests against a local mock HTTP reply service."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import p03_02b_standardize as p  # noqa: E402
from p04_02b_risk_guard import RiskSnapshot  # noqa: E402
from p05_01_workflow import WorkflowEngine, WorkflowState  # noqa: E402
from p05_reply_provider import HttpReplyProvider, ReplyStatus  # noqa: E402


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        parsed = urlparse(self.path)
        parts = parsed.path.strip("/").split("/")
        conversation = parts[3] if len(parts) > 3 else "unknown"
        user = parse_qs(parsed.query).get("userId", ["unknown"])[0]
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length) or b"{}")
        if conversation == "slow-conv":
            time.sleep(2.0)
        if conversation == "bad-conv":
            payload = {"code": "INTERNAL_ERROR", "message": "mock failure",
                       "traceId": "trace-bad", "retryable": False, "data": None}
            self._send(500, payload)
            return
        payload = {
            "code": "OK", "message": "success", "traceId": f"trace-{conversation}",
            "retryable": False,
            "data": {
                "userMessage": {"id": f"u-{conversation}-{user}", "role": "USER",
                                "content": body.get("content"), "status": "COMPLETED"},
                "assistantMessage": {"id": f"a-{conversation}-{user}", "role": "ASSISTANT",
                                     "content": f"reply-{conversation}-{user}",
                                     "status": "COMPLETED", "action": "CHAT",
                                     "deliveryState": "GENERATED"},
            },
        }
        self._send(200, payload)

    def _send(self, status: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class ContractDocumentTests(unittest.TestCase):
    def test_openapi_has_required_integration_paths_and_delivery_states(self) -> None:
        import yaml

        spec = yaml.safe_load(Path("openapi.yaml").read_text())
        paths = spec["paths"]
        for path in (
            "/api/v1/integration/health",
            "/api/v1/integration/identity-bindings",
            "/api/v1/integration/messages",
            "/api/v1/integration/messages/by-client-request-id/{clientRequestId}",
            "/api/v1/integration/messages/{assistantMessageId}/delivery",
        ):
            self.assertIn(path, paths)
        self.assertEqual(
            set(spec["components"]["schemas"]["DeliveryState"]["enum"]),
            {"GENERATED", "CONFIRMED", "SUPPRESSED", "UNKNOWN"},
        )
        self.assertIn("HANDOFF", spec["components"]["schemas"]["Action"]["enum"])
        self.assertIn("STOP", spec["components"]["schemas"]["Action"]["enum"])


class ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def client(self, timeout: float = 0.6) -> p.ExistingAiClient:
        return p.ExistingAiClient(base_url=self.base, timeout=timeout)

    @staticmethod
    def request(user: str, conversation: str, content: str = "hello") -> p.AIRequest:
        return p.AIRequest(user_id=user, conversation_id=conversation,
                           client_msg_id=f"cmid-{user}-{conversation}",
                           content=content, trace_id=f"trace-{user}-{conversation}")

    def test_success_and_user_conversation_isolation(self) -> None:
        provider = HttpReplyProvider(self.client())
        first = provider.reply(self.request("u1", "conv-a"))
        second = provider.reply(self.request("u2", "conv-b"))
        self.assertEqual(first.status, ReplyStatus.OK)
        self.assertEqual(first.content, "reply-conv-a-u1")
        self.assertEqual(second.content, "reply-conv-b-u2")
        self.assertNotEqual(first.assistant_message["id"], second.assistant_message["id"])
        self.assertEqual(first.delivery_state, "GENERATED")
        self.assertEqual(second.delivery_state, "GENERATED")

    def test_http_error_maps_to_error_unknown(self) -> None:
        result = HttpReplyProvider(self.client()).reply(self.request("u1", "bad-conv"))
        self.assertEqual(result.status, ReplyStatus.ERROR)
        self.assertEqual(result.delivery_state, "UNKNOWN")
        self.assertIsNotNone(result.error)

    def test_timeout_maps_to_timeout_unknown(self) -> None:
        started = time.perf_counter()
        result = HttpReplyProvider(self.client(timeout=0.4)).reply(self.request("u1", "slow-conv"))
        elapsed = time.perf_counter() - started
        self.assertEqual(result.status, ReplyStatus.TIMEOUT)
        self.assertEqual(result.delivery_state, "UNKNOWN")
        self.assertLess(elapsed, 1.8)

    def test_slow_conversation_does_not_block_fast_conversation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            provider = HttpReplyProvider(self.client(timeout=0.5))
            engine = WorkflowEngine(
                Path(tmp) / "contract.sqlite3", provider=provider, clock=lambda: 0.0,
                risk_snapshot=RiskSnapshot(platform_window_known=True),
            )
            account = "contract-account"
            for conv, user in (("fast-conv", "u-fast"), ("slow-conv", "u-slow")):
                engine.event_store.bind_identity("conversation", account, conv, conv)
                engine.event_store.bind_identity("user", account, user, user)
            engine.start()
            engine.submit_synthetic("fast", test_key="fast", account_key=account,
                                    conversation_key="fast-conv", user_key="u-fast", now=0.0)
            engine.submit_synthetic("slow", test_key="slow", account_key=account,
                                    conversation_key="slow-conv", user_key="u-slow", now=0.0)
            started = time.perf_counter()
            batches = engine.tick(3.0)
            elapsed = time.perf_counter() - started
            by_conv = {b.conversation_key: b for b in batches}
            self.assertLess(elapsed, 1.8)
            self.assertEqual(by_conv["fast-conv"].state, WorkflowState.GENERATED)
            self.assertEqual(by_conv["slow-conv"].state, WorkflowState.UNKNOWN)
            self.assertEqual(engine.provider_calls, 2)
            engine.close()


if __name__ == "__main__":
    unittest.main()
