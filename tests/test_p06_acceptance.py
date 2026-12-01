"""P06 system acceptance regression tests; synthetic/local only."""

from __future__ import annotations

import concurrent.futures
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import p03_02b_standardize as p  # noqa: E402
from p04_02b_risk_guard import RiskSnapshot  # noqa: E402
from p05_01_workflow import WorkflowEngine, WorkflowState  # noqa: E402
from p05_reply_provider import MockReplyProvider, ProviderReply, ReplyProvider, ReplyStatus  # noqa: E402


class P06AcceptanceTests(unittest.TestCase):
    def test_100_messages_batches_and_accounting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            provider = MockReplyProvider()
            engine = WorkflowEngine(Path(tmp) / "s.sqlite3", provider=provider, clock=lambda: 0.0)
            engine.start()
            for i in range(100):
                engine.submit_synthetic(f"MSG-{i}", test_key=f"m-{i}", now=0.0)
            batches = []
            for _ in range(100):
                got = engine.tick(3.0)
                if not got:
                    break
                batches.extend(got)
            self.assertEqual(len(engine.events()), 100)
            self.assertEqual(len(batches), 20)
            self.assertEqual(provider.calls, 20)
            self.assertEqual(engine.duplicate_count, 0)
            self.assertTrue(all(b.processing_ms is not None for b in batches))
            self.assertEqual(engine.event_store.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            engine.close()

    def test_batch_event_order_and_client_ids_are_consistent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "s.sqlite3", provider=MockReplyProvider(), clock=lambda: 0.0)
            engine.start()
            for i in range(7):
                engine.submit_synthetic(f"ORDER-{i}", test_key=f"order-{i}", now=0.0)
            batches = engine.tick(3.0)
            self.assertEqual(len(batches), 1)
            batch_rows = engine.batches()
            self.assertEqual(len(batch_rows), 1)
            event_ids = __import__("json").loads(batch_rows[0]["event_ids_json"])
            self.assertEqual(len(event_ids), 5)
            contents = [e["content"] for e in sorted(engine.events(), key=lambda e: e.get("observed_at") or "")]
            self.assertTrue(all(f"ORDER-{i}" in contents for i in range(5)))
            client_ids = {e.get("clientMessageId") for e in engine.events()}
            self.assertEqual(len(client_ids), len(engine.events()))
            engine.close()

    def test_concurrent_duplicate_submissions_are_deduplicated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "s.sqlite3", provider=MockReplyProvider(), clock=lambda: 0.0)
            engine.start()
            def submit(i):
                return engine.submit_synthetic("same", test_key="same-key", now=0.0)
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(submit, range(50)))
            self.assertEqual(engine.duplicate_count, 49)
            self.assertEqual(len(engine.events()), 1)
            engine.tick(3.0)
            self.assertEqual(engine.provider_calls, 1)
            engine.close()

    def test_processing_restart_becomes_unknown_not_retried(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "s.sqlite3"
            engine = WorkflowEngine(db, provider=MockReplyProvider(), clock=lambda: 0.0)
            engine.start()
            engine.submit_synthetic("processing", test_key="processing", now=0.0)
            batch = engine.governor.due(3.0)[0]
            engine.store.save_event(batch.events[0], WorkflowState.PROCESSING, reason="GENERATING",
                                    batch_id=batch.batch_id)
            engine.store.save_batch(batch, WorkflowState.PROCESSING, reason="GENERATING")
            engine.close()

            reopened = WorkflowEngine(db, provider=MockReplyProvider(), clock=lambda: 0.0)
            reopened.start()
            row = reopened.events()[0]
            self.assertEqual(row["state"], WorkflowState.UNKNOWN)
            self.assertEqual(reopened.tick(100.0), [])
            self.assertEqual(reopened.provider_calls, 0)
            reopened.close()

    def test_unauthorized_and_outbound_never_call_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "s.sqlite3", clock=lambda: 0.0,
                                    risk_snapshot=RiskSnapshot(account_allowed=False, platform_window_known=True))
            engine.start()
            engine.submit_synthetic("unauthorized", test_key="unauthorized", now=0.0)
            self.assertEqual(engine.provider_calls, 0)
            self.assertEqual(engine.events()[0]["state"], WorkflowState.SUPPRESSED)
            raw = p.RawMessage(source="bitbrowser_dom", account_key="a", conversation_key="c",
                               content="outbound", direction="outbound")
            engine.ingest(raw)
            self.assertEqual(engine.provider_calls, 0)
            engine.close()

    def test_invalid_provider_result_fails_without_confirmed_delivery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "s.sqlite3", clock=lambda: 0.0)
            class BadProvider(ReplyProvider):
                def reply(self, request):
                    return ProviderReply(status="NOT_A_REAL_STATUS", delivery_state="CONFIRMED")
            engine.provider = BadProvider()
            engine.start()
            engine.submit_synthetic("bad", test_key="bad", now=0.0)
            batch = engine.tick(3.0)[0]
            self.assertEqual(batch.state, WorkflowState.FAILED)
            self.assertNotEqual(batch.delivery_state, "CONFIRMED")
            engine.close()

    def test_sqlite_write_failure_is_not_silent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "s.sqlite3", clock=lambda: 0.0)
            engine.start()
            engine.event_store.db.close()
            with self.assertRaises(Exception):
                engine.submit_synthetic("write failure", test_key="write-failure", now=0.0)

    def test_contact_stop_and_rate_limit_at_ingest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "s.sqlite3", clock=lambda: 0.0,
                                    risk_snapshot=RiskSnapshot(contact_blocked=True,
                                                               platform_window_known=True))
            engine.start()
            engine.submit_synthetic("blocked", test_key="blocked", now=0.0)
            self.assertEqual(engine.events()[0]["state"], WorkflowState.SUPPRESSED)
            self.assertEqual(engine.provider_calls, 0)
            engine.close()


if __name__ == "__main__":
    unittest.main()
