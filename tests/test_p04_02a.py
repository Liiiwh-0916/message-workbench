"""P04-02A debounce/aggregation/concurrency tests; no Facebook or real AI calls."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import p03_02b_standardize as p  # noqa: E402
from p03_03a_store import EventStore  # noqa: E402
from p04_02a_governance import (  # noqa: E402
    ConversationGovernor,
    DebounceConfig,
    GovernanceStore,
)


def event(account: str, conversation: str, content: str, key: str, user: str = "u1") -> p.MessageEvent:
    raw = p.RawMessage(
        source="synthetic",
        account_key=account,
        conversation_key=conversation,
        content=content,
        direction="inbound",
        external_user_key=user,
        test_message_key=key,
    )
    return p.EventRegistry().normalize(raw)


def gov(config: DebounceConfig | None = None, store: GovernanceStore | None = None) -> ConversationGovernor:
    return ConversationGovernor(config=config or DebounceConfig(), store=store)


class DebounceTests(unittest.TestCase):
    def test_three_messages_merge_once_in_order(self) -> None:
        g = gov()
        for i, text in enumerate(("ONE", "TWO", "THREE")):
            self.assertTrue(g.add(event("a", "c", text, f"k{i}"), now=float(i)).accepted)
        self.assertEqual(g.due(4.9), [])
        batches = g.due(5.0)
        self.assertEqual(len(batches), 1)
        self.assertEqual([e.content for e in batches[0].events], ["ONE", "TWO", "THREE"])
        self.assertEqual(batches[0].content, "ONE\nTWO\nTHREE")
        request = g.to_ai_request(
            batches[0],
            self._identities(),
        )
        self.assertEqual(request.content, "ONE\nTWO\nTHREE")
        self.assertEqual(request.client_msg_id, batches[0].client_message_id)

    @staticmethod
    def _identities() -> p.IdentityMap:
        identities = p.IdentityMap()
        identities.bind_conversation("a", "c", "internal_c")
        identities.bind_user("a", "u1", "internal_u")
        return identities

    def test_identical_text_is_not_merged_into_one_event(self) -> None:
        g = gov()
        g.add(event("a", "c", "SAME", "k1"), now=0)
        g.add(event("a", "c", "SAME", "k2"), now=1)
        batches = g.due(4.0)
        self.assertEqual(len(batches), 1)
        self.assertEqual(len(batches[0].events), 2)
        self.assertNotEqual(batches[0].events[0].event_id, batches[0].events[1].event_id)

    def test_duplicate_event_is_not_buffered_twice(self) -> None:
        g = gov()
        e = event("a", "c", "ONE", "k1")
        self.assertTrue(g.add(e, now=0).accepted)
        self.assertEqual(g.add(e, now=0).reason, "duplicate")
        batches = g.due(3.0)
        self.assertEqual(len(batches[0].events), 1)

    def test_different_conversations_are_independent(self) -> None:
        g = gov()
        g.add(event("a", "c1", "ONE", "k1"), now=0)
        g.add(event("a", "c2", "TWO", "k2"), now=0)
        batches = g.due(3.0)
        self.assertEqual(len(batches), 2)
        by_conv = {b.conversation_key: b for b in batches}
        self.assertEqual(by_conversation_content(by_conv, "c1"), "ONE")
        self.assertEqual(by_conversation_content(by_conv, "c2"), "TWO")

    def test_max_batch_of_five(self) -> None:
        g = gov()
        for i in range(6):
            g.add(event("a", "c", f"M{i}", f"k{i}"), now=0)
        batches = g.due(0)
        self.assertEqual(len(batches), 1)
        self.assertEqual(len(batches[0].events), 5)
        self.assertEqual(len(g.states[("a", "c")].pending), 1)

    def test_max_wait_even_if_messages_keep_arriving(self) -> None:
        g = gov()
        g.add(event("a", "c", "ONE", "k1"), now=0)
        g.add(event("a", "c", "TWO", "k2"), now=4)
        g.add(event("a", "c", "THREE", "k3"), now=8)
        self.assertEqual(g.due(9.9), [])
        batches = g.due(10.0)
        self.assertEqual(len(batches), 1)
        self.assertEqual(len(batches[0].events), 3)

    def test_new_message_during_generation_makes_reply_stale(self) -> None:
        g = gov()
        g.add(event("a", "c", "ONE", "k1"), now=0)
        batch = g.due(3.0)[0]
        g.add(event("a", "c", "TWO", "k2"), now=4)
        result = g.complete(batch, "old reply", "CHAT")
        self.assertFalse(result.output_allowed)
        self.assertEqual(result.state, "STALE")
        self.assertEqual(result.reason, "superseded_by_new_message")
        self.assertEqual(len(g.states[("a", "c")].pending), 1)

    def test_only_one_inflight_per_conversation(self) -> None:
        g = gov()
        g.add(event("a", "c", "ONE", "k1"), now=0)
        first = g.due(3.0)
        self.assertEqual(len(first), 1)
        g.add(event("a", "c", "TWO", "k2"), now=4)
        self.assertEqual(g.due(10.0), [])
        g.complete(first[0], "reply", "CHAT")
        second = g.due(10.0)
        self.assertEqual(len(second), 1)
        self.assertEqual(second[0].content, "TWO")

    def test_stop_cancels_pending(self) -> None:
        g = gov()
        g.add(event("a", "c", "ONE", "k1"), now=0)
        g.add(event("a", "c", "TWO", "k2"), now=1)
        g.stop("a", "c", "user_stop")
        self.assertEqual(g.due(10.0), [])
        self.assertEqual(g.add(event("a", "c", "THREE", "k3"), now=11).reason, "stopped")

    def test_stop_during_generation_suppresses_reply(self) -> None:
        g = gov()
        g.add(event("a", "c", "ONE", "k1"), now=0)
        batch = g.due(3.0)[0]
        g.stop("a", "c", "platform_error")
        result = g.complete(batch, "should not output", "CHAT")
        self.assertFalse(result.output_allowed)
        self.assertEqual(result.state, "STALE")
        self.assertEqual(result.reason, "stopped")

    def test_restart_restores_pending_and_completed_is_not_reprocessed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "store.sqlite3"
            store1 = EventStore(db)
            gs1 = GovernanceStore(store1)
            g1 = ConversationGovernor(store=gs1)
            e = event("a", "c", "ONE", "k1")
            g1.add(e, now=0)
            gs1.db.commit()
            store1.close()

            store2 = EventStore(db)
            gs2 = GovernanceStore(store2)
            g2 = ConversationGovernor(store=gs2, clock=lambda: 0)
            self.assertEqual(g2.restore(), 1)
            batch = g2.due(3.0)[0]
            self.assertTrue(g2.complete(batch, "reply", "CHAT").output_allowed)
            gs2.db.commit()
            store2.close()

            store3 = EventStore(db)
            gs3 = GovernanceStore(store3)
            g3 = ConversationGovernor(store=gs3)
            self.assertEqual(g3.restore(), 0)
            self.assertIn(e.event_id, g3.completed_event_ids)
            self.assertEqual(g3.add(e, now=4).reason, "duplicate")
            store3.close()


    def test_restart_marks_inflight_unknown_not_retried(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "store.sqlite3"
            store1 = EventStore(db)
            gs1 = GovernanceStore(store1)
            g1 = ConversationGovernor(store=gs1)
            g1.add(event("a", "c", "ONE", "k1"), now=0)
            batch = g1.due(3.0)[0]
            gs1.db.commit()
            store1.close()

            store2 = EventStore(db)
            gs2 = GovernanceStore(store2)
            g2 = ConversationGovernor(store=gs2, clock=lambda: 0)
            self.assertEqual(g2.restore(), 0)
            self.assertEqual(gs2.get_batch_state(batch.batch_id), "UNKNOWN")
            store2.close()


def by_conversation_content(batches: dict, conversation: str) -> str:
    return batches[conversation].content


if __name__ == "__main__":
    unittest.main()
