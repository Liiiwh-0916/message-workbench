"""P03-03A store/workflow tests; no Facebook I/O."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import p03_02b_standardize as p  # noqa: E402
import p03_03a_workflow as w  # noqa: E402
from p03_03a_store import EventStore  # noqa: E402


class FakeClient:
    def __init__(self, action: str = "CHAT", error: Exception | None = None):
        self.action = action
        self.error = error
        self.calls = 0

    def send_message(self, request: p.AIRequest):
        self.calls += 1
        if self.error:
            raise self.error
        return p.ReplyResult(
            trace_id="trace_test",
            user_message={"id": "u1", "role": "USER"},
            assistant_message={"id": "a1", "role": "ASSISTANT", "content": "test reply", "action": self.action},
            action=self.action,
            raw_envelope={},
        )


def make_event(store: EventStore, key: str = "test-key-001") -> p.MessageEvent:
    raw = p.RawMessage(
        source="synthetic",
        account_key="acct",
        conversation_key="thread",
        content="synthetic inbound",
        direction="inbound",
        external_user_key="synth_user",
        test_message_key=key,
    )
    return store.get_or_create_event(raw)


class StoreTests(unittest.TestCase):
    def test_identity_and_event_survive_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "store.sqlite3"
            store = EventStore(path)
            store.bind_identity("conversation", "acct", "thread", "3727")
            store.bind_identity("user", "acct", "synth_user", "3591")
            event = make_event(store)
            event_id = event.event_id
            client_id = event.client_message_id
            store.close()

            reopened = EventStore(path)
            self.assertEqual(reopened.resolve_identity("conversation", "acct", "thread"), "3727")
            self.assertEqual(reopened.resolve_identity("user", "acct", "synth_user"), "3591")
            again = make_event(reopened)
            self.assertEqual(again.event_id, event_id)
            self.assertEqual(again.client_message_id, client_id)
            reopened.close()

    def test_dom_without_stable_key_is_uncertain_and_not_collapsed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = EventStore(Path(tmp) / "store.sqlite3")
            raw = p.RawMessage(
                source="bitbrowser_dom",
                account_key="acct",
                conversation_key="thread",
                content="same text",
                direction="inbound",
            )
            first = store.get_or_create_event(raw)
            second = store.get_or_create_event(raw)
            self.assertNotEqual(first.event_id, second.event_id)
            self.assertTrue(first.dedupe["uncertain"])
            store.close()

    def test_unmapped_identity_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = EventStore(Path(tmp) / "store.sqlite3")
            with self.assertRaises(p.IdentityError):
                store.resolve_identity("user", "acct", "missing")
            store.close()


class WorkflowTests(unittest.TestCase):
    def test_outbound_never_calls_client(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = EventStore(Path(tmp) / "store.sqlite3")
            raw = p.RawMessage(
                source="bitbrowser_dom",
                account_key="acct",
                conversation_key="thread",
                content="TEST-006",
                direction="outbound",
            )
            event = store.get_or_create_event(raw)
            client = FakeClient()
            result = w.process_event(event, p.IdentityMap(), client, store)
            self.assertEqual(client.calls, 0)
            self.assertEqual(result.behavior, "none")
            self.assertEqual(result.state, "SKIPPED_NOT_ELIGIBLE")
            store.close()

    def test_duplicate_submit_does_not_repeat_model_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = EventStore(Path(tmp) / "store.sqlite3")
            store.bind_identity("conversation", "acct", "thread", "3727")
            store.bind_identity("user", "acct", "synth_user", "3591")
            event = make_event(store)
            client = FakeClient()
            first = w.process_event(event, store.identity_map("acct"), client, store)
            second = w.process_event(event, store.identity_map("acct"), client, store)
            self.assertEqual(client.calls, 1)
            self.assertFalse(first.from_cache)
            self.assertTrue(second.from_cache)
            self.assertEqual(first.action, "CHAT")
            self.assertEqual(second.action, "CHAT")
            self.assertEqual(first.state, "AI_DONE")
            store.close()

    def test_action_mapping(self) -> None:
        self.assertEqual(w.interpret_action("CHAT"), "reply")
        self.assertEqual(w.interpret_action("ANSWER"), "reply")
        self.assertEqual(w.interpret_action("SILENT"), "suppress")
        self.assertEqual(w.interpret_action("END"), "end")
        self.assertEqual(w.interpret_action("HANDOFF"), "handoff")
        self.assertEqual(w.interpret_action("UNKNOWN_NEW_ACTION"), "contract_error")
        self.assertEqual(w.interpret_action(None), "contract_error")

    def test_api_error_becomes_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = EventStore(Path(tmp) / "store.sqlite3")
            store.bind_identity("conversation", "acct", "thread", "3727")
            store.bind_identity("user", "acct", "synth_user", "3591")
            event = make_event(store)
            client = FakeClient(error=p.ApiError("timeout", code="TIMEOUT"))
            result = w.process_event(event, store.identity_map("acct"), client, store)
            self.assertEqual(result.state, "FAILED")
            self.assertEqual(result.behavior, "error")
            store.close()


if __name__ == "__main__":
    unittest.main()
