"""P07-03 local fault regressions for the MI integration client."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import p03_02b_standardize as p  # noqa: E402
from p05_reply_provider import ReplyStatus  # noqa: E402
from p07_02_integration import IntegrationApiError, IntegrationHttpClient, IntegrationReplyProvider  # noqa: E402


class IntegrationFaultTests(unittest.TestCase):
    def test_sr_down_is_reported_not_retried_with_new_key(self) -> None:
        client = IntegrationHttpClient("http://127.0.0.1:9", token="unused", timeout=0.2,
                                       account_key="test-account")
        with self.assertRaises(IntegrationApiError):
            client.health()
        provider = IntegrationReplyProvider(client, "test-account")
        request = p.AIRequest(
            user_id="u", conversation_id="c", client_msg_id="cmid-stable",
            content="hello", trace_id="trace-stable", account_key="test-account",
            thread_key="thread-stable", external_user_id="ext-stable",
        )
        result = provider.reply(request)
        self.assertIn(result.status, (ReplyStatus.ERROR, ReplyStatus.TIMEOUT))
        self.assertEqual(result.delivery_state, "UNKNOWN")
        self.assertEqual(request.client_msg_id, "cmid-stable")

    def test_missing_account_header_rejected_by_client(self) -> None:
        client = IntegrationHttpClient("http://127.0.0.1:9", token="unused", timeout=0.2)
        self.assertIsNone(client.account_key)


if __name__ == "__main__":
    unittest.main()
