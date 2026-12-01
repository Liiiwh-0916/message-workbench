"""P05 ReplyProvider boundary tests; no network and no Facebook."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import p03_02b_standardize as p  # noqa: E402
import p05_reply_provider as rp  # noqa: E402


def request() -> p.AIRequest:
    return p.AIRequest(
        user_id="u", conversation_id="c", client_msg_id="cmid-1",
        content="hello", trace_id="trace-local",
    )


class MockProviderTests(unittest.TestCase):
    def test_normal_reply(self) -> None:
        provider = rp.MockReplyProvider()
        result = provider.reply(request())
        self.assertEqual(result.status, rp.ReplyStatus.OK)
        self.assertEqual(result.action, "CHAT")
        self.assertEqual(result.content, "模拟回复")
        self.assertEqual(result.delivery_state, "GENERATED")
        self.assertEqual(provider.calls, 1)

    def test_silent_refused_stopped_handoff(self) -> None:
        expected = {
            "SILENT": (rp.ReplyStatus.SILENT, "SILENT", "SUPPRESSED"),
            "REFUSED": (rp.ReplyStatus.REFUSED, "REFUSE", "SUPPRESSED"),
            "STOPPED": (rp.ReplyStatus.STOPPED, "STOP", "SUPPRESSED"),
            "HANDOFF": (rp.ReplyStatus.HANDOFF, "HANDOFF", "GENERATED"),
        }
        for mode, (status, action, delivery) in expected.items():
            with self.subTest(mode=mode):
                result = rp.MockReplyProvider(mode=mode).reply(request())
                self.assertEqual(result.status, status)
                self.assertEqual(result.action, action)
                self.assertEqual(result.delivery_state, delivery)

    def test_timeout_error_unknown_are_unknown_delivery(self) -> None:
        for mode, status in (
            ("TIMEOUT", rp.ReplyStatus.TIMEOUT),
            ("ERROR", rp.ReplyStatus.ERROR),
            ("UNKNOWN", rp.ReplyStatus.UNKNOWN),
        ):
            with self.subTest(mode=mode):
                result = rp.MockReplyProvider(mode=mode).reply(request())
                self.assertEqual(result.status, status)
                self.assertEqual(result.delivery_state, "UNKNOWN")
                self.assertIsNotNone(result.error)

    def test_unknown_mode_rejected(self) -> None:
        with self.assertRaises(ValueError):
            rp.MockReplyProvider(mode="NOT_A_MODE")

    def test_result_state_mapping(self) -> None:
        self.assertEqual(rp.result_state(rp.ProviderReply(rp.ReplyStatus.OK)), "AI_DONE")
        self.assertEqual(rp.result_state(rp.ProviderReply(rp.ReplyStatus.SILENT)), "SUPPRESSED")
        self.assertEqual(rp.result_state(rp.ProviderReply(rp.ReplyStatus.TIMEOUT)), "UNKNOWN")
        self.assertEqual(rp.result_state(rp.ProviderReply(rp.ReplyStatus.ERROR)), "FAILED")


class FakeClient:
    def __init__(self, action: str = "CHAT", error: Exception | None = None):
        self.action = action
        self.error = error

    def send_message(self, request: p.AIRequest) -> p.ReplyResult:
        if self.error:
            raise self.error
        return p.ReplyResult(
            trace_id="trace-http",
            user_message={"id": "u1", "role": "USER"},
            assistant_message={"id": "a1", "role": "ASSISTANT", "content": "http reply", "action": self.action},
            action=self.action,
            raw_envelope={},
        )


class HttpProviderTests(unittest.TestCase):
    def test_chat_maps_to_ok_and_generated(self) -> None:
        result = rp.HttpReplyProvider(FakeClient("CHAT")).reply(request())
        self.assertEqual(result.status, rp.ReplyStatus.OK)
        self.assertEqual(result.action, "CHAT")
        self.assertEqual(result.delivery_state, "GENERATED")

    def test_non_chat_actions(self) -> None:
        self.assertEqual(rp.HttpReplyProvider(FakeClient("SILENT")).reply(request()).status, rp.ReplyStatus.SILENT)
        self.assertEqual(rp.HttpReplyProvider(FakeClient("STOP")).reply(request()).status, rp.ReplyStatus.STOPPED)
        self.assertEqual(rp.HttpReplyProvider(FakeClient("HANDOFF")).reply(request()).status, rp.ReplyStatus.HANDOFF)
        self.assertEqual(rp.HttpReplyProvider(FakeClient("END")).reply(request()).status, rp.ReplyStatus.ENDED)

    def test_timeout_and_error_map_to_unknown_delivery(self) -> None:
        timeout = rp.HttpReplyProvider(FakeClient(error=p.ApiError("timeout", status=504, code="MODEL_TIMEOUT"))).reply(request())
        self.assertEqual(timeout.status, rp.ReplyStatus.TIMEOUT)
        self.assertEqual(timeout.delivery_state, "UNKNOWN")
        error = rp.HttpReplyProvider(FakeClient(error=p.ApiError("boom", status=500, code="INTERNAL_ERROR"))).reply(request())
        self.assertEqual(error.status, rp.ReplyStatus.ERROR)
        self.assertEqual(error.delivery_state, "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
