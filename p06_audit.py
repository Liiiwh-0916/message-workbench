#!/usr/bin/env python3
"""P06 data-consistency audit over a synthetic 100-message run."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from p05_01_workflow import WorkflowEngine
from p05_reply_provider import MockReplyProvider


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        engine = WorkflowEngine(Path(tmp) / "audit.sqlite3", provider=MockReplyProvider(), clock=lambda: 0.0)
        engine.start()
        for i in range(100):
            engine.submit_synthetic(f"AUDIT-{i:03d}", test_key=f"audit-{i}", now=0.0)
        batches = []
        for _ in range(100):
            got = engine.tick(3.0)
            if not got:
                break
            batches.extend(got)
        events = engine.events()
        event_ids = [e["event_id"] for e in events]
        client_ids = [e["clientMessageId"] for e in events]
        batch_rows = engine.batches()
        batch_ids = [b["batch_id"] for b in batch_rows]
        reply_rows = engine.replies()
        reply_batch_ids = [r["batch_id"] for r in reply_rows]
        event_by_id = {e["event_id"]: e for e in events}
        batch_links = []
        errors = []
        for batch in batch_rows:
            ids = json.loads(batch["event_ids_json"])
            if not ids:
                errors.append("empty_batch")
            for eid in ids:
                if eid not in event_by_id:
                    errors.append(f"missing_event:{eid}")
                if event_by_id.get(eid, {}).get("batch_id") not in (None, batch["batch_id"]):
                    errors.append(f"event_in_multiple_batches:{eid}")
                batch_links.append(eid)
            contents = [event_by_id[eid]["content"] for eid in ids if eid in event_by_id]
            if batch["content"] != "\n".join(contents):
                errors.append(f"content_order_mismatch:{batch['batch_id']}")
            if len({event_by_id[eid]["conversation_key"] for eid in ids if eid in event_by_id}) != 1:
                errors.append(f"cross_conversation_batch:{batch['batch_id']}")
        result = {
            "received": 100,
            "validEvents": len(events),
            "eventIdsUnique": len(set(event_ids)) == len(event_ids),
            "clientMessageIdsUnique": len(set(client_ids)) == len(client_ids),
            "batches": len(batch_rows),
            "batchIdsUnique": len(set(batch_ids)) == len(batch_ids),
            "batchEventLinks": len(batch_links),
            "batchLinksUnique": len(set(batch_links)) == len(batch_links),
            "allEventsLinkedOnce": len(set(batch_links)) == len(events),
            "replies": len(reply_rows),
            "repliesMatchBatches": set(reply_batch_ids).issubset(set(batch_ids)),
            "states": engine.status()["eventCounts"],
            "errors": errors,
            "status": "PASS" if not errors and len(set(batch_links)) == len(events) else "FAIL",
        }
        out = Path("output/p06_audit.json")
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        engine.close()
        return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
