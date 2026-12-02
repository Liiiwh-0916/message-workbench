from __future__ import annotations

import sys
import json
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from p05_01_workflow import WorkflowEngine
from p05_reply_provider import MockReplyProvider
from p07_02_integration import IntegrationIdentity, IntegrationReplyProvider


class FakeClient:
    def __init__(self):
        self.confirmed = []

    def bind(self, account_key, external_user_id, display_name, client_binding_id):
        return IntegrationIdentity("b1", "u1", external_user_id, True)

    def submit(self, **kwargs):
        return {
            "traceId": "trace-fake",
            "clientRequestId": kwargs["client_request_id"],
            "userId": "u1",
            "conversationId": "c1",
            "userMessageId": "um1",
            "assistantMessageId": "am1",
            "action": "CHAT",
            "content": "fake reply",
            "generationStatus": "COMPLETED",
            "deliveryState": "GENERATED",
            "latencyMs": 3,
        }

    def confirm_delivery(self, assistant_message_id, delivery_state, reason, generation_attempt,
                         user_id=None, conversation_id=None):
        self.confirmed.append((assistant_message_id, delivery_state, user_id, conversation_id))
        return {"assistantMessageId": assistant_message_id, "deliveryState": delivery_state,
                "reason": reason}


class FakeSender:
    def __init__(self, status="SENT_UNVERIFIED"):
        self.status = status
        self.calls = []
        self.observer = type("Observer", (), {"_status": {"connected": True}})()

    def send(self, conversation_key, text, dry_run=False, target_thread_id=None):
        self.calls.append((conversation_key, text, dry_run, target_thread_id))
        return {"status": self.status, "reason": "FAKE",
                "threadId": target_thread_id or "t1", "conversationKey": conversation_key}


class SendReplyTests(unittest.TestCase):
    def test_verified_browser_send_reuses_sr_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient()
            provider = IntegrationReplyProvider(client, "acct")
            engine = WorkflowEngine(Path(tmp) / "send.sqlite3", provider=provider, clock=lambda: 0.0)
            engine.start()
            engine.submit_manual("hello", "m1", "acct", "thread-1", "fb-thread:1", now=0.0)
            engine.tick(4.0)
            reply = engine.store.list_replies()[0]
            sender = FakeSender("SENT_UNVERIFIED")
            result = engine.send_reply(reply["reply_id"], sender)
            self.assertEqual(result["send"]["status"], "SENT_UNVERIFIED")
            self.assertEqual(result["deliveryState"], "CONFIRMED")
            self.assertEqual(len(sender.calls), 1)
            self.assertEqual(sender.calls[0][3], "1")
            self.assertEqual(reply["target_thread_id"], "1")
            self.assertEqual(reply["target_thread_id"], "1")
            self.assertEqual(len(client.confirmed), 1)
            self.assertEqual(engine.store.list_replies()[0]["send_status"], "SENT_UNVERIFIED")
            engine.close()

    def test_stopped_workflow_rejects_send_without_clicking(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient()
            engine = WorkflowEngine(Path(tmp) / "send.sqlite3",
                                    provider=IntegrationReplyProvider(client, "acct"),
                                    clock=lambda: 0.0)
            engine.start()
            engine.submit_manual("hello", "m3", "acct", "thread-3", "fb-thread:3", now=0.0)
            engine.tick(4.0)
            reply = engine.store.list_replies()[0]
            engine.stop("test_stop")
            sender = FakeSender("SENT_UNVERIFIED")
            with self.assertRaises(ValueError):
                engine.send_reply(reply["reply_id"], sender)
            self.assertEqual(sender.calls, [])
            self.assertEqual(client.confirmed, [])
            self.assertEqual(engine.store.list_replies()[0]["send_status"], None)
            engine.close()

    def test_serial_queue_sends_one_reply(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient()
            engine = WorkflowEngine(Path(tmp) / "send.sqlite3",
                                    provider=IntegrationReplyProvider(client, "acct"),
                                    clock=lambda: 0.0)
            engine.start()
            engine.submit_manual("hello", "mq", "acct", "thread-q", "fb-thread:123", now=0.0)
            engine.tick(4.0)
            reply = engine.store.list_replies()[0]
            queued = engine.enqueue_reply(reply["reply_id"])
            self.assertEqual(queued["sendStatus"], "QUEUED")
            sender = FakeSender("SENT_UNVERIFIED")
            result = engine.process_send_queue(sender)
            self.assertEqual(result["send"]["status"], "SENT_UNVERIFIED")
            self.assertEqual(result["deliveryState"], "CONFIRMED")
            self.assertEqual(len(sender.calls), 1)
            self.assertEqual(sender.calls[0][3], "123")
            self.assertIsNone(engine.store.next_queued())
            engine.close()

    def test_serial_queue_two_known_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient()
            engine = WorkflowEngine(Path(tmp) / "send.sqlite3",
                                    provider=IntegrationReplyProvider(client, "acct"),
                                    clock=lambda: 0.0)
            engine.start()
            targets = ["2215240302421417", "1139321938682572"]
            for index, target in enumerate(targets):
                engine.submit_manual(
                    f"hello-{index}", f"target-{index}", "acct",
                    f"thread-{index}", f"fb-thread:{target}", now=0.0,
                )
                engine.tick(4.0)
            replies = sorted(engine.store.list_replies(), key=lambda r: r["created_at"])
            self.assertEqual([r["target_thread_id"] for r in replies], targets)
            for reply in replies:
                engine.enqueue_reply(reply["reply_id"])
            sender = FakeSender("SENT_UNVERIFIED")
            first = engine.process_send_queue(sender)
            second = engine.process_send_queue(sender)
            self.assertEqual(first["send"]["status"], "SENT_UNVERIFIED")
            self.assertEqual(second["send"]["status"], "SENT_UNVERIFIED")
            self.assertEqual([call[3] for call in sender.calls], targets)
            self.assertEqual(engine.queue_state()["queuedCount"], 0)
            self.assertEqual(len(client.confirmed), 2)
            engine.close()

    def test_manual_thread_key_derives_numeric_target_thread(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "send.sqlite3",
                                    provider=IntegrationReplyProvider(FakeClient(), "acct"),
                                    clock=lambda: 0.0)
            engine.start()
            engine.submit_manual("manual", "mt", "acct", "fb-thread-1139321938682572",
                                 "fb-user-mohamed-omar", now=0.0)
            engine.tick(4.0)
            reply = engine.store.list_replies()[0]
            self.assertEqual(reply["target_thread_id"], "1139321938682572")
            engine.close()

    def test_auto_send_enqueues_new_reply_without_manual_click(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient()
            engine = WorkflowEngine(Path(tmp) / "send.sqlite3",
                                    provider=IntegrationReplyProvider(client, "acct"),
                                    clock=lambda: 0.0)
            engine.auto_send_enabled = True
            engine.start()
            engine.submit_manual("auto", "auto-q", "acct", "thread-auto", "fb-thread:444", now=0.0)
            engine.tick(4.0)
            reply = engine.store.list_replies()[0]
            self.assertEqual(reply["send_status"], "QUEUED")
            sender = FakeSender("SENT_UNVERIFIED")
            result = engine.process_send_queue(sender)
            self.assertEqual(result["send"]["status"], "SENT_UNVERIFIED")
            self.assertEqual(len(sender.calls), 1)
            engine.close()

    def test_batch_synthetic_never_auto_enqueues(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "send.sqlite3",
                                    provider=MockReplyProvider(),
                                    clock=lambda: 0.0)
            engine.auto_send_enabled = True
            engine.start()
            engine.submit_synthetic("batch", test_key="batch-one", batch_mode=True, now=0.0)
            engine.tick(4.0)
            reply = engine.store.list_replies()[0]
            self.assertIsNone(reply["send_status"])
            self.assertEqual(engine.queue_state()["queuedCount"], 0)
            engine.close()

    def test_auto_send_with_approval_creates_pending_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "send.sqlite3",
                                    provider=IntegrationReplyProvider(FakeClient(), "acct"),
                                    clock=lambda: 0.0)
            engine.auto_send_enabled = True
            engine.set_send_approval(True)
            engine.start()
            engine.submit_manual("auto", "auto-a", "acct", "thread-auto", "fb-thread:555", now=0.0)
            engine.tick(4.0)
            self.assertEqual(engine.store.list_replies()[0]["send_status"], "PENDING_APPROVAL")
            engine.close()

    def test_queue_claim_is_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "send.sqlite3",
                                    provider=IntegrationReplyProvider(FakeClient(), "acct"),
                                    clock=lambda: 0.0)
            engine.start()
            engine.submit_manual("one", "claim", "acct", "thread-c", "fb-thread:333", now=0.0)
            engine.tick(4.0)
            reply = engine.store.list_replies()[0]
            engine.enqueue_reply(reply["reply_id"])
            first = engine.store.claim_next_queued()
            self.assertEqual(first["reply_id"], reply["reply_id"])
            self.assertEqual(engine.store.get_reply(reply["reply_id"])["send_status"], "CLAIMED")
            self.assertIsNone(engine.store.claim_next_queued())
            engine.close()

    def test_queue_pacing_blocks_second_send_until_jitter_elapsed(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "send.sqlite3",
                                    provider=MockReplyProvider(),
                                    clock=lambda: 0.0,
                                    send_jitter_min_seconds=5,
                                    send_jitter_max_seconds=5)
            engine.auto_send_enabled = True
            engine.start()
            engine.submit_manual("one", "pace-1", "acct", "thread-1", "fb-thread:1", now=0.0)
            engine.submit_manual("two", "pace-2", "acct", "thread-2", "fb-thread:2", now=0.0)
            engine.tick(4.0)
            sender = FakeSender("DRY_RUN")
            first = engine.process_send_queue(sender)
            self.assertEqual(first["send"]["status"], "DRY_RUN")
            self.assertEqual(len(sender.calls), 1)
            second = engine.process_send_queue(sender)
            self.assertEqual(second["status"], "PACING")
            self.assertEqual(len(sender.calls), 1)
            self.assertGreater(second["nextInSeconds"], 0)
            engine.close()

    def test_send_approval_switch_requires_operator_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient()
            engine = WorkflowEngine(Path(tmp) / "send.sqlite3",
                                    provider=IntegrationReplyProvider(client, "acct"),
                                    clock=lambda: 0.0)
            engine.start()
            engine.submit_manual("one", "a1", "acct", "thread-a1", "fb-thread:111", now=0.0)
            engine.tick(4.0)
            engine.submit_manual("two", "a2", "acct", "thread-a2", "fb-thread:222", now=0.0)
            engine.tick(4.0)
            replies = sorted(engine.store.list_replies(), key=lambda r: r["created_at"])
            engine.set_send_approval(True)
            first = engine.enqueue_reply(replies[0]["reply_id"])
            self.assertEqual(first["sendStatus"], "PENDING_APPROVAL")
            self.assertEqual(engine.queue_state()["pendingApprovalCount"], 1)
            sender = FakeSender("SENT_UNVERIFIED")
            self.assertEqual(engine.process_send_queue(sender)["status"], "IDLE")
            self.assertEqual(sender.calls, [])
            engine.approve_reply(replies[0]["reply_id"])
            self.assertEqual(engine.process_send_queue(sender)["send"]["status"], "SENT_UNVERIFIED")
            self.assertEqual(len(sender.calls), 1)
            second = engine.enqueue_reply(replies[1]["reply_id"])
            self.assertEqual(second["sendStatus"], "PENDING_APPROVAL")
            engine.reject_reply(replies[1]["reply_id"], "wrong_recipient")
            self.assertEqual(engine.store.get_reply(replies[1]["reply_id"])["send_status"], "FAILED")
            self.assertEqual(len(sender.calls), 1)
            engine.close()

    def test_pre_send_unknown_can_be_released_to_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient()
            engine = WorkflowEngine(Path(tmp) / "send.sqlite3",
                                    provider=IntegrationReplyProvider(client, "acct"),
                                    clock=lambda: 0.0)
            engine.start()
            engine.submit_manual("hello", "release", "acct", "thread-r", "fb-thread:123456", now=0.0)
            engine.tick(4.0)
            reply = engine.store.list_replies()[0]
            evidence = json.dumps({
                "status": "UNKNOWN", "reason": "SEND_EXCEPTION",
                "error": "TypeError: 'str' object is not callable",
            })
            engine.store.db.execute(
                "UPDATE workflow_reply SET send_status='UNKNOWN', sent_at=?, "
                "send_evidence_json=? WHERE reply_id=?",
                ("2026-11-26T07:11:53Z", evidence, reply["reply_id"]),
            )
            engine.store.db.commit()
            with self.assertRaises(ValueError):
                engine.mark_reply_not_sent(reply["reply_id"], "operator", False)
            released = engine.mark_reply_not_sent(
                reply["reply_id"], "operator", True, target_thread_id="123456",
            )
            self.assertEqual(released["send_status"], "FAILED")
            self.assertIsNone(released["sent_at"])
            self.assertEqual(released["delivery_state"], "GENERATED")
            self.assertEqual(json.loads(released["send_evidence_json"])["reason"],
                             "PRE_SEND_EXCEPTION")
            queued = engine.enqueue_reply(reply["reply_id"])
            self.assertEqual(queued["sendStatus"], "QUEUED")
            engine.close()

    def test_unknown_pauses_queue_and_resume_continues_next(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient()
            engine = WorkflowEngine(Path(tmp) / "send.sqlite3",
                                    provider=IntegrationReplyProvider(client, "acct"),
                                    clock=lambda: 0.0)
            engine.start()
            engine.submit_manual("one", "q1", "acct", "thread-q1", "fb-thread:q1", now=0.0)
            engine.tick(4.0)
            engine.submit_manual("two", "q2", "acct", "thread-q2", "fb-thread:q2", now=0.0)
            engine.tick(4.0)
            replies = sorted(engine.store.list_replies(), key=lambda r: r["created_at"])
            self.assertEqual(len(replies), 2)
            for reply in replies:
                engine.enqueue_reply(reply["reply_id"])
            bad = FakeSender("UNKNOWN")
            first = engine.process_send_queue(bad)
            self.assertEqual(first["send"]["status"], "UNKNOWN")
            self.assertEqual(engine.queue_state()["pausedReason"], "UNKNOWN")
            no_send = FakeSender("SENT_UNVERIFIED")
            paused = engine.process_send_queue(no_send)
            self.assertEqual(paused["status"], "PAUSED")
            self.assertEqual(no_send.calls, [])
            engine.resume_send_queue()
            good = FakeSender("SENT_UNVERIFIED")
            second = engine.process_send_queue(good)
            self.assertEqual(second["send"]["status"], "SENT_UNVERIFIED")
            self.assertEqual(len(good.calls), 1)
            self.assertEqual(engine.queue_state()["queuedCount"], 0)
            engine.close()

    def test_unknown_send_does_not_confirm_and_does_not_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient()
            engine = WorkflowEngine(Path(tmp) / "send.sqlite3",
                                    provider=IntegrationReplyProvider(client, "acct"),
                                    clock=lambda: 0.0)
            engine.start()
            engine.submit_manual("hello", "m2", "acct", "thread-2", "fb-thread:2", now=0.0)
            engine.tick(4.0)
            reply = engine.store.list_replies()[0]
            result = engine.send_reply(reply["reply_id"], FakeSender("UNKNOWN"))
            self.assertEqual(result["deliveryState"], "GENERATED")
            self.assertEqual(client.confirmed, [])
            with self.assertRaises(ValueError):
                engine.send_reply(reply["reply_id"], FakeSender("UNKNOWN"))
            engine.close()


if __name__ == "__main__":
    unittest.main()
