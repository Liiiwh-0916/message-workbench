from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import p03_02b_standardize as p
from p05_01_workflow import WorkflowEngine
from p05_03_browser import BrowserObserver, thread_id_from_url
from p05_reply_provider import MockReplyProvider


def observed(event_id: str = "m1", thread: str = "t1", external: str = "fb-thread:1"):
    return p.RawMessage(
        source="bitbrowser_dom",
        account_key="acct",
        conversation_key=thread,
        content="hello from participant",
        direction="inbound",
        external_user_key=external,
        source_message_id=event_id,
    )


class ObservedPromotionTests(unittest.TestCase):
    def test_thread_id_from_messenger_url(self):
        self.assertEqual(thread_id_from_url(
            "https://www.facebook.com/messages/e2ee/t/1139321938682572"), "1139321938682572")
        self.assertEqual(thread_id_from_url(
            "https://www.facebook.com/messages/t/abc123?x=1"), "abc123")
        self.assertIsNone(thread_id_from_url("https://www.facebook.com/messages/"))

    def test_promote_uses_stored_body_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "mvp.sqlite3", provider=MockReplyProvider(),
                                    clock=lambda: 0.0)
            engine.start()
            raw = observed()
            original = engine.observe(raw)
            promoted = engine.promote_observed(original.event_id, "tester")
            self.assertEqual(promoted.state, "BUFFERING")
            duplicate = engine.promote_observed(original.event_id, "tester")
            self.assertTrue(duplicate.duplicate)
            batches = engine.tick(4.0)
            self.assertEqual(len(batches), 1)
            replies = engine.store.list_replies()
            self.assertEqual(len(replies), 1)
            self.assertEqual(replies[0]["content"], "模拟回复")
            self.assertEqual(replies[0]["delivery_state"], "GENERATED")
            self.assertEqual(engine.events()[0]["source"], "bitbrowser_dom")
            self.assertEqual(engine.events()[0]["state"], "OBSERVED")
            promoted_event = next(e for e in engine.events() if e["source"] == "observed_confirmed")
            self.assertEqual(promoted_event["content"], "hello from participant")
            self.assertEqual(promoted_event["conversation_key"], "t1")
            engine.close()

    def test_two_observed_threads_are_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "mvp.sqlite3", provider=MockReplyProvider(),
                                    clock=lambda: 0.0)
            engine.start()
            a = engine.observe(observed("a1", "thread-a", "fb-thread:a"))
            b = engine.observe(observed("b1", "thread-b", "fb-thread:b"))
            engine.promote_observed(a.event_id)
            engine.promote_observed(b.event_id)
            batches = engine.tick(4.0)
            self.assertEqual(len(batches), 2)
            self.assertEqual({b.conversation_key for b in batches}, {"thread-a", "thread-b"})
            self.assertEqual(len(engine.store.list_replies()), 2)
            engine.close()

    def test_service_endpoint_promotes_observed_without_body_reentry(self):
        from fastapi.testclient import TestClient
        from p05_01_service import create_app
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "mvp.sqlite3", provider=MockReplyProvider(),
                                    clock=lambda: 0.0)
            app = create_app(engine)
            client = TestClient(app)
            initial = client.get("/api/v1/status").json()
            self.assertFalse(initial["capabilities"]["canTick"])
            self.assertFalse(initial["capabilities"]["canSend"])
            self.assertFalse(initial["capabilities"]["canObserve"])
            client.post("/api/v1/experiment/start")
            started = client.get("/api/v1/status").json()
            self.assertTrue(started["capabilities"]["canTick"])
            self.assertTrue(started["capabilities"]["canPromote"])
            self.assertFalse(started["capabilities"]["canSend"])
            event = engine.observe(observed("endpoint-1", "endpoint-thread", "fb-thread:endpoint"))
            response = client.post(f"/api/v1/observed/{event.event_id}/submit",
                                   json={"confirmedBy": "test_operator"})
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertNotEqual(payload["event_id"], event.event_id)
            self.assertEqual(payload["state"], "BUFFERING")
            # No body field is required; the endpoint reads the stored observation.
            client.post("/api/v1/engine/tick", json={"now": 4.0})
            replies = client.get("/api/v1/replies").json()["replies"]
            self.assertEqual(len(replies), 1)
            self.assertEqual(replies[0]["delivery_state"], "GENERATED")
            engine.close()

    def test_switch_capture_uses_current_thread_and_latest_inbound(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "mvp.sqlite3", provider=MockReplyProvider(),
                                    clock=lambda: 0.0)
            engine.start()
            observer = BrowserObserver(engine)
            observer._status.update({
                "conversationKey": "dom:thread-x",
                "threadId": "thread-x",
                "pageTitle": "Messenger | Facebook",
                "pagePathTemplate": "/messages/e2ee/t/{thread_id}",
            })
            observer._evaluate = lambda expression: {
                "direction": "inbound",
                "text": "sender\nhello latest",
                "aria": "10:41，sender：hello latest",
                "messageId": "msg-latest",
                "pageTimeText": "10:41",
                "role": "article",
                "observedAt": "2026-11-26T03:00:00Z",
            }
            observer._capture_latest_after_switch()
            events = engine.events()
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["source"], "bitbrowser_dom")
            self.assertEqual(events[0]["content"], "hello latest")
            self.assertEqual(events[0]["conversation_key"], "dom:thread-x")
            self.assertEqual(events[0]["sourceMessageId"], "msg-latest")
            self.assertEqual(events[0]["externalUserId"], "fb-thread:thread-x")
            engine.close()

    def test_stop_endpoint_stops_scheduler_and_browser(self):
        from fastapi.testclient import TestClient
        from p05_01_service import create_app
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "mvp.sqlite3", provider=MockReplyProvider(),
                                    clock=lambda: 0.0)
            app = create_app(engine)
            client = TestClient(app)
            called = []
            app.state.browser.stop = lambda reason="manual_stop": called.append(reason) or {
                "connected": False, "observerRunning": False, "pausedReason": reason,
            }
            response = client.post("/api/v1/experiment/stop", json={"reason": "test_stop"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(called, ["test_stop"])
            self.assertFalse(response.json()["scheduler"]["running"])
            engine.close()

    def test_promoted_link_hides_button_without_source_message_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "mvp.sqlite3", provider=MockReplyProvider(),
                                    clock=lambda: 0.0)
            engine.start()
            raw = observed(external="fb-thread:no-source")
            raw.source_message_id = None
            original = engine.observe(raw)
            promoted = engine.promote_observed(original.event_id)
            stored = next(e for e in engine.events() if e["event_id"] == original.event_id)
            self.assertEqual(stored["promotedFrom"], promoted.event_id)
            duplicate = engine.promote_observed(original.event_id)
            self.assertTrue(duplicate.duplicate)
            engine.close()

    def test_promote_rejects_missing_external_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "mvp.sqlite3", provider=MockReplyProvider(),
                                    clock=lambda: 0.0)
            engine.start()
            raw = observed(external="")
            e = engine.observe(raw)
            with self.assertRaises(ValueError):
                engine.promote_observed(e.event_id)
            engine.close()


if __name__ == "__main__":
    unittest.main()
