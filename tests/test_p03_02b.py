"""P03-02B unit tests; real API integration is opt-in."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import p03_02b_standardize as p  # noqa: E402


class P0302BTests(unittest.TestCase):
    def test_dom_outbound_is_not_eligible(self) -> None:
        raw = p.RawMessage(
            source="bitbrowser_dom",
            account_key="acct_test",
            conversation_key="conv_hash",
            content="TEST-006",
            direction="outbound",
            page_title="Messenger | Facebook",
            page_path_template="/messages/e2ee/t/{thread}",
            page_time_text="13:44",
            role="article",
            dom_hit_count=4,
        )
        event = p.EventRegistry().normalize(raw)
        self.assertFalse(event.eligible_for_ai)
        self.assertEqual(event.identity_confidence, "low")
        self.assertTrue(event.dedupe["uncertain"])
        with self.assertRaises(p.EligibilityError):
            p.to_ai_request(event, p.IdentityMap())

    def test_dom_inbound_without_sender_is_not_eligible(self) -> None:
        raw = p.RawMessage(
            source="bitbrowser_dom",
            account_key="acct_test",
            conversation_key="conv_hash",
            content="inbound text",
            direction="inbound",
        )
        event = p.EventRegistry().normalize(raw)
        self.assertFalse(event.eligible_for_ai)
        with self.assertRaises(p.EligibilityError):
            p.to_ai_request(event, p.IdentityMap())

    def test_dom_no_stable_id_is_uncertain_and_not_deduped(self) -> None:
        registry = p.EventRegistry()
        raw = p.RawMessage(
            source="bitbrowser_dom",
            account_key="acct_test",
            conversation_key="conv_hash",
            content="same text",
            direction="inbound",
        )
        first = registry.normalize(raw)
        second = registry.normalize(raw)
        self.assertNotEqual(first.event_id, second.event_id)
        self.assertTrue(first.dedupe["uncertain"])
        self.assertTrue(second.dedupe["uncertain"])

    def test_synthetic_inbound_maps_to_ai_request(self) -> None:
        identities = p.IdentityMap()
        identities.bind_account("acct_test", "internal_account_001")
        identities.bind_conversation("acct_test", "conv_hash", "internal_conversation_001")
        identities.bind_user("acct_test", "synthetic_sender_001", "internal_user_001")
        raw = p.RawMessage(
            source="synthetic",
            account_key="acct_test",
            conversation_key="conv_hash",
            content="P03-02B 合成入站消息",
            direction="inbound",
            external_user_key="synthetic_sender_001",
            test_message_key="synthetic_msg_001",
        )
        event = p.EventRegistry().normalize(raw)
        self.assertTrue(event.eligible_for_ai)
        request = p.to_ai_request(event, identities)
        self.assertEqual(request.user_id, "internal_user_001")
        self.assertEqual(request.conversation_id, "internal_conversation_001")
        self.assertEqual(request.body()["clientMsgId"], event.client_message_id)
        self.assertIn("/api/v1/conversations/internal_conversation_001/messages?userId=internal_user_001", request.path())

    def test_synthetic_event_id_is_reused_for_same_key(self) -> None:
        identities = p.IdentityMap()
        identities.bind_conversation("acct_test", "conv_hash", "internal_conversation_001")
        identities.bind_user("acct_test", "synthetic_sender_001", "internal_user_001")
        registry = p.EventRegistry()
        raw = p.RawMessage(
            source="synthetic",
            account_key="acct_test",
            conversation_key="conv_hash",
            content="same synthetic content",
            direction="inbound",
            external_user_key="synthetic_sender_001",
            test_message_key="synthetic_msg_reuse",
        )
        first = registry.normalize(raw)
        second = registry.normalize(raw)
        self.assertEqual(first.event_id, second.event_id)
        self.assertEqual(first.client_message_id, second.client_message_id)
        first_request = p.to_ai_request(first, identities)
        second_request = p.to_ai_request(second, identities)
        self.assertEqual(first_request.client_msg_id, second_request.client_msg_id)

    def test_same_content_different_test_keys_are_distinct(self) -> None:
        registry = p.EventRegistry()
        first_raw = p.RawMessage(
            source="synthetic",
            account_key="acct_test",
            conversation_key="conv_hash",
            content="same text",
            direction="inbound",
            external_user_key="synthetic_sender_001",
            test_message_key="synthetic_a",
        )
        second_raw = p.RawMessage(
            source="synthetic",
            account_key="acct_test",
            conversation_key="conv_hash",
            content="same text",
            direction="inbound",
            external_user_key="synthetic_sender_001",
            test_message_key="synthetic_b",
        )
        first = registry.normalize(first_raw)
        second = registry.normalize(second_raw)
        self.assertNotEqual(first.event_id, second.event_id)
        self.assertEqual(first.content, second.content)

    def test_unmapped_sender_is_rejected(self) -> None:
        identities = p.IdentityMap()
        raw = p.RawMessage(
            source="synthetic",
            account_key="acct_test",
            conversation_key="conv_hash",
            content="unmapped",
            direction="inbound",
            external_user_key="unknown_sender",
            test_message_key="synthetic_unknown",
        )
        event = p.EventRegistry().normalize(raw)
        self.assertTrue(event.eligible_for_ai)
        with self.assertRaises(p.IdentityError):
            p.to_ai_request(event, identities)


if __name__ == "__main__":
    unittest.main()
