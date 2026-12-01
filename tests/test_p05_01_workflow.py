"""P05-01 standalone workflow tests; MockProvider only, no Facebook I/O."""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor"))

import p03_02b_standardize as p  # noqa: E402
from p04_02b_risk_guard import RiskSnapshot  # noqa: E402
from p05_reply_provider import MockReplyProvider, ProviderReply, ReplyProvider, ReplyStatus  # noqa: E402
from p05_01_workflow import WorkflowEngine, WorkflowState  # noqa: E402


def make_engine(tmp: str, provider=None, risk=None):
    return WorkflowEngine(Path(tmp) / "workflow.sqlite3", provider=provider,
                          risk_snapshot=risk, clock=lambda: 0.0)


class WorkflowEngineTests(unittest.TestCase):
    def test_normal_reply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = make_engine(tmp)
            engine.start()
            result = engine.submit_synthetic("hello", test_key="k1", now=0)
            self.assertEqual(result.state, WorkflowState.BUFFERING)
            batches = engine.tick(3.0)
            self.assertEqual(len(batches), 1)
            self.assertEqual(batches[0].state, WorkflowState.GENERATED)
            self.assertEqual(batches[0].delivery_state, "GENERATED")
            self.assertEqual(batches[0].action, "CHAT")
            self.assertEqual(engine.events()[0]["state"], WorkflowState.GENERATED)
            self.assertEqual(engine.replies()[0]["delivery_state"], "GENERATED")
            engine.close()

    def test_three_messages_are_one_batch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            provider = MockReplyProvider()
            engine = make_engine(tmp, provider=provider)
            engine.start()
            for i, text in enumerate(("one", "two", "three")):
                engine.submit_synthetic(text, test_key=f"k{i}", now=float(i))
            batches = engine.tick(5.0)
            self.assertEqual(len(batches), 1)
            self.assertEqual(provider.calls, 1)
            self.assertEqual(batches[0].state, WorkflowState.GENERATED)
            row = engine.batches()[0]
            self.assertIn("one\ntwo\nthree", row["content"])

    def test_duplicate_event_filtered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            provider = MockReplyProvider()
            engine = make_engine(tmp, provider=provider)
            engine.start()
            first = engine.submit_synthetic("same", test_key="dup", now=0)
            second = engine.submit_synthetic("same", test_key="dup", now=1)
            self.assertTrue(first.buffered)
            self.assertTrue(second.duplicate)
            self.assertEqual(len(engine.tick(3.0)), 1)
            self.assertEqual(provider.calls, 1)
            engine.close()

    def test_outbound_filtered_before_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            provider = MockReplyProvider()
            engine = make_engine(tmp, provider=provider)
            engine.start()
            raw = p.RawMessage(source="bitbrowser_dom", account_key="a", conversation_key="c",
                               content="TEST-006", direction="outbound")
            result = engine.ingest(raw)
            self.assertEqual(result.state, WorkflowState.SUPPRESSED)
            self.assertEqual(provider.calls, 0)
            self.assertEqual(engine.tick(10.0), [])
            engine.close()

    def test_contact_stop_blocks_before_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            provider = MockReplyProvider()
            engine = make_engine(tmp, provider=provider,
                                 risk=RiskSnapshot(contact_blocked=True, platform_window_known=True))
            engine.start()
            result = engine.submit_synthetic("hello", test_key="stop", now=0)
            self.assertEqual(result.state, WorkflowState.SUPPRESSED)
            self.assertEqual(result.reason, "CONTACT_BLOCKED")
            self.assertEqual(provider.calls, 0)
            self.assertTrue(any(r["reason"] == "CONTACT_BLOCKED" for r in engine.risks()))
            engine.close()

    def test_timeout_is_unknown_delivery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = make_engine(tmp, provider=MockReplyProvider(mode="TIMEOUT"))
            engine.start()
            engine.submit_synthetic("timeout", test_key="timeout", now=0)
            batch = engine.tick(3.0)[0]
            self.assertEqual(batch.state, WorkflowState.UNKNOWN)
            self.assertEqual(batch.delivery_state, "UNKNOWN")
            self.assertEqual(engine.events()[0]["state"], WorkflowState.UNKNOWN)
            engine.close()

    def test_handoff_requires_manual_and_is_not_auto_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = make_engine(tmp, provider=MockReplyProvider(mode="HANDOFF"))
            engine.start()
            engine.submit_synthetic("handoff", test_key="handoff", now=0)
            batch = engine.tick(3.0)[0]
            self.assertEqual(batch.state, WorkflowState.HANDOFF)
            self.assertTrue(batch.manual_required)
            self.assertEqual(batch.delivery_state, "SUPPRESSED")
            self.assertEqual(engine.events()[0]["manual_required"], 1)
            engine.close()

    def test_stale_reply_when_new_message_arrives_during_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = make_engine(tmp)
            class StaleProvider(ReplyProvider):
                def reply(self, request):
                    engine.submit_synthetic("new message", test_key="arrived-during", now=4)
                    return ProviderReply(status=ReplyStatus.OK, action="CHAT", content="old reply",
                                         delivery_state="GENERATED")
            engine.provider = StaleProvider()
            engine.start()
            engine.submit_synthetic("first", test_key="first", now=0)
            batch = engine.tick(3.0)[0]
            self.assertEqual(batch.state, WorkflowState.STALE)
            self.assertFalse(batch.manual_required)
            states = {e["event_id"]: e["state"] for e in engine.events()}
            self.assertIn(WorkflowState.STALE, states.values())
            self.assertTrue(any(s == WorkflowState.BUFFERING for s in states.values()))
            engine.close()

    def test_restart_does_not_reprocess_completed_and_restores_pending(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "workflow.sqlite3"
            provider1 = MockReplyProvider()
            engine1 = WorkflowEngine(db, provider=provider1, clock=lambda: 0.0)
            engine1.start()
            engine1.submit_synthetic("completed", test_key="done", now=0)
            engine1.tick(3.0)
            engine1.close()

            provider2 = MockReplyProvider()
            engine2 = WorkflowEngine(db, provider=provider2, clock=lambda: 0.0)
            engine2.start()
            result = engine2.submit_synthetic("completed", test_key="done", now=1)
            self.assertTrue(result.duplicate)
            self.assertEqual(engine2.tick(10.0), [])
            self.assertEqual(provider2.calls, 0)
            engine2.close()

    def test_restart_restores_pending(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "workflow.sqlite3"
            engine1 = WorkflowEngine(db, clock=lambda: 0.0)
            engine1.start()
            engine1.submit_synthetic("pending", test_key="pending", now=0)
            engine1.close()

            provider2 = MockReplyProvider()
            engine2 = WorkflowEngine(db, provider=provider2, clock=lambda: 0.0)
            engine2.start()
            batches = engine2.tick(3.0)
            self.assertEqual(len(batches), 1)
            self.assertEqual(provider2.calls, 1)
            self.assertEqual(engine2.events()[0]["state"], WorkflowState.GENERATED)
            engine2.close()

    def test_different_conversations_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            provider = MockReplyProvider()
            engine = make_engine(tmp, provider=provider)
            engine.start()
            engine.submit_synthetic("c1", test_key="c1", conversation_key="conv-1", now=0)
            engine.submit_synthetic("c2", test_key="c2", conversation_key="conv-2", now=0)
            batches = engine.tick(3.0)
            self.assertEqual(len(batches), 2)
            self.assertEqual(provider.calls, 2)
            self.assertEqual({b.conversation_key for b in batches}, {"conv-1", "conv-2"})
            engine.close()

    def test_stop_cancels_buffered_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = make_engine(tmp)
            engine.start()
            engine.submit_synthetic("buffered", test_key="stop-buffer", now=0)
            engine.stop("manual_pause")
            self.assertEqual(engine.tick(10.0), [])
            row = engine.events()[0]
            self.assertEqual(row["state"], WorkflowState.SUPPRESSED)
            self.assertEqual(row["delivery_state"], "SUPPRESSED")
            engine.close()


class SchedulerTests(unittest.TestCase):
    def test_scheduler_starts_once_and_processes_due_batch(self) -> None:
        from p05_01_service import WorkflowScheduler

        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "workflow.sqlite3", clock=time.monotonic)
            scheduler = WorkflowScheduler(engine, interval=0.1)
            self.assertTrue(scheduler.start())
            self.assertFalse(scheduler.start())
            engine.start()
            engine.submit_synthetic("auto", test_key="auto-1")
            deadline = time.time() + 5.0
            while time.time() < deadline:
                rows = engine.events()
                if rows and rows[0]["state"] == WorkflowState.GENERATED:
                    break
                time.sleep(0.1)
            self.assertEqual(engine.events()[0]["state"], WorkflowState.GENERATED)
            scheduler.stop()
            engine.close()


class ServiceTests(unittest.TestCase):
    def test_minimal_service_round_trip(self) -> None:
        from fastapi.testclient import TestClient
        from p05_01_service import create_app

        with tempfile.TemporaryDirectory() as tmp:
            engine = make_engine(tmp)
            client = TestClient(create_app(engine))
            self.assertEqual(client.get("/api/v1/health").status_code, 200)
            self.assertEqual(client.get("/api/v1/browser/status").json()["connected"], False)
            client.post("/api/v1/experiment/start")
            response = client.post("/api/v1/synthetic/messages", json={"content": "service", "testKey": "s1"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["state"], WorkflowState.BUFFERING)
            response = client.post("/api/v1/engine/tick", json={"now": 3.0})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["processed"], 1)
            event_payload = client.get("/api/v1/events").json()
            self.assertEqual(event_payload["count"], 1)
            self.assertEqual(event_payload["events"][0]["content"], "service")
            self.assertEqual(client.get("/api/v1/batches").json()["count"], 1)
            self.assertEqual(client.get("/api/v1/replies").json()["count"], 1)
            self.assertGreaterEqual(client.get("/api/v1/risk-records").json()["count"], 1)
            self.assertGreaterEqual(client.get("/api/v1/logs").json()["count"], 1)
            self.assertEqual(client.post("/api/v1/provider/mock-mode",
                                         json={"mode": "TIMEOUT"}).status_code, 200)
            client.post("/api/v1/synthetic/messages", json={"content": "timeout", "testKey": "s2"})
            client.post("/api/v1/engine/tick", json={"now": 10.0})
            self.assertEqual(client.get("/api/v1/events", params={"state": "UNKNOWN"}).json()["count"], 1)
            client.post("/api/v1/experiment/stop")
            engine.close()


if __name__ == "__main__":
    unittest.main()
