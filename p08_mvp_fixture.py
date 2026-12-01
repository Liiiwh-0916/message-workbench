#!/usr/bin/env python3
"""P08-MVP local observed-event fixture using the live SR integration API.

This is a fixture, not a claimed real inbox message: it validates the same
observe -> promote -> debounce -> SR -> reply path with a real HTTP SR call.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import p03_02b_standardize as p
from p04_02b_risk_guard import RiskSnapshot
from p05_01_workflow import WorkflowEngine
from p07_02_integration import IntegrationHttpClient, IntegrationReplyProvider


def main() -> int:
    import time
    stamp = str(int(time.time()))
    client = IntegrationHttpClient("http://127.0.0.1:8082", "p07-token", 30,
                                   account_key="p07-account")
    provider = IntegrationReplyProvider(client, "p07-account")
    with tempfile.TemporaryDirectory() as tmp:
        engine = WorkflowEngine(Path(tmp) / "mvp_fixture.sqlite3", provider=provider,
                                clock=lambda: 0.0,
                                risk_snapshot=RiskSnapshot(platform_window_known=True))
        engine.start()
        observed = engine.observe(p.RawMessage(
            source="bitbrowser_dom", account_key="p07-account",
            conversation_key=f"fixture-thread-{stamp}", content="你好，我想了解课程价格和报名流程。",
            direction="inbound", external_user_key=f"fb-thread:fixture-{stamp}",
            source_message_id=f"fixture-msg-{stamp}",
        ))
        promoted = engine.promote_observed(observed.event_id, "mvp_fixture")
        duplicate = engine.promote_observed(observed.event_id, "mvp_fixture")
        batches = engine.tick(4.0)
        reply = engine.store.list_replies()[0] if engine.store.list_replies() else None
        request_id = next(iter(provider.responses), None)
        query = client.query(request_id) if request_id else None
        out = {
            "schema": "p08-mvp-fixture",
            "fixtureOnly": True,
            "observedEventId": observed.event_id,
            "promotedEventId": promoted.event_id,
            "promotedState": promoted.state,
            "duplicatePromotion": duplicate.duplicate,
            "batchCount": len(batches),
            "reply": reply,
            "query": query,
            "status": "PASS" if promoted.state == "BUFFERING" and duplicate.duplicate and len(batches) == 1 and reply and reply.get("delivery_state") == "GENERATED" and query and query.get("assistantMessageId") == reply.get("assistant_message_id") else "FAIL",
        }
        Path("output/p08_mvp_fixture.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(out, ensure_ascii=False, indent=2)[:6000])
        engine.close()
        return 0 if out["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
