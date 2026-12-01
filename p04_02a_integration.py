#!/usr/bin/env python3
"""P04-02A synthetic 3-message aggregation through the real local API.

No Facebook send.  The existing API accepts one content string, so this test
proves connector-side aggregation, not native batch support.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import p03_02b_standardize as p
from p03_03a_store import EventStore
from p04_02a_governance import ConversationGovernor, DebounceConfig, GovernanceStore

OUT = Path("output")
STORE = Path("runtime/p04_02a.sqlite3")


def main() -> int:
    OUT.mkdir(exist_ok=True)
    STORE.parent.mkdir(exist_ok=True)
    client = p.ExistingAiClient()
    event_store = EventStore(STORE)
    gov_store = GovernanceStore(event_store)
    governor = ConversationGovernor(config=DebounceConfig(3, 10, 5), store=gov_store, clock=lambda: 0.0)
    user_id = None
    conv_id = None
    result: dict = {"schema_version": "p04-02a-integration", "status": "UNKNOWN"}
    try:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        user_id = client.create_test_user(f"P04-02A 合成测试 {stamp}")
        conv_id = client.create_test_conversation(user_id, title=f"P04-02A 合成会话 {stamp}")
        event_store.bind_identity("conversation", "p04_test_account", "p04_test_thread", conv_id)
        event_store.bind_identity("user", "p04_test_account", "synthetic_sender_001", user_id)
        identities = event_store.identity_map("p04_test_account")

        texts = ["P04-02A 第一条", "P04-02A 第二条", "P04-02A 第三条"]
        events = []
        for i, text in enumerate(texts):
            raw = p.RawMessage(
                source="synthetic",
                account_key="p04_test_account",
                conversation_key="p04_test_thread",
                content=text,
                direction="inbound",
                external_user_key="synthetic_sender_001",
                test_message_key=f"p04a_synthetic_{i}",
            )
            event = event_store.get_or_create_event(raw)
            events.append(event)
            governor.add(event, now=float(i))
        batches = governor.due(5.0)
        if len(batches) != 1:
            raise RuntimeError(f"expected one batch, got {len(batches)}")
        batch = batches[0]
        request = governor.to_ai_request(batch, identities)
        start = time.time()
        reply = client.send_message(request)
        elapsed = round((time.time() - start) * 1000, 1)
        completion = governor.complete(batch, (reply.assistant_message or {}).get("content"), reply.action)
        result.update(
            {
                "status": "PASS",
                "testIdentity": {"userId": user_id, "conversationId": conv_id},
                "batch": batch.to_dict(),
                "request": {"path": request.path(), "body": request.body()},
                "eventCount": len(batch.events),
                "contentOrder": [e.content for e in batch.events],
                "oneUserMessage": (reply.user_message or {}).get("id") is not None,
                "assistantMessage": {
                    "id": (reply.assistant_message or {}).get("id"),
                    "action": reply.action,
                    "content": (reply.assistant_message or {}).get("content"),
                },
                "traceId": reply.trace_id,
                "elapsedMs": elapsed,
                "completion": completion.__dict__,
                "verified": bool(
                    len(batch.events) == 3
                    and completion.output_allowed
                    and reply.action in ("CHAT", "ANSWER")
                ),
            }
        )
    except Exception as exc:
        result["status"] = "BLOCKED"
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if user_id:
            try:
                client.delete_test_user(user_id)
                result["cleanup"] = "test user deleted"
            except Exception as exc:
                result["cleanup"] = f"FAILED: {type(exc).__name__}: {exc}"
        event_store.close()
    (OUT / "p04_02a_integration.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(result, ensure_ascii=False, indent=2)[:6000])
    return 0 if result.get("status") == "PASS" and result.get("verified") else 1


if __name__ == "__main__":
    raise SystemExit(main())
