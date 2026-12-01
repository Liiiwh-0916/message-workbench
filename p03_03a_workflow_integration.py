#!/usr/bin/env python3
"""P03-03A real local workflow integration with SQLite and duplicate gate."""

from __future__ import annotations

import json
import time
from pathlib import Path

import p03_02b_standardize as p
import p03_03a_workflow as w
from p03_03a_store import EventStore

OUT = Path("output")
STORE = Path("runtime/p03_03a_workflow.sqlite3")
CONTENT = "P03-03A 合成入站消息：请验证事件持久化与重复提交门禁，不发送到 Facebook。"


def main() -> int:
    OUT.mkdir(exist_ok=True)
    STORE.parent.mkdir(exist_ok=True)
    client = p.ExistingAiClient()
    store = EventStore(STORE)
    user_id = None
    conv_id = None
    result = {"schema_version": "p03-03a-workflow", "status": "UNKNOWN"}
    try:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        user_id = client.create_test_user(f"P03-03A 合成测试 {stamp}")
        conv_id = client.create_test_conversation(user_id, title=f"P03-03A 合成会话 {stamp}")
        store.bind_identity("conversation", "p03a_test_account", "p03a_test_thread", conv_id)
        store.bind_identity("user", "p03a_test_account", "synthetic_sender_001", user_id)
        result["testIdentity"] = {"userId": user_id, "conversationId": conv_id}

        raw = p.RawMessage(
            source="synthetic",
            account_key="p03a_test_account",
            conversation_key="p03a_test_thread",
            content=CONTENT,
            direction="inbound",
            external_user_key="synthetic_sender_001",
            test_message_key="p03a_synthetic_001",
            observed_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )
        event = store.get_or_create_event(raw)
        identities = store.identity_map("p03a_test_account")
        start = time.time()
        first = w.process_event(event, identities, client, store)
        first_ms = round((time.time() - start) * 1000, 1)
        start = time.time()
        second = w.process_event(event, identities, client, store)
        second_ms = round((time.time() - start) * 1000, 1)
        result.update(
            {
                "status": "PASS",
                "event": event.to_dict(),
                "first": first.to_dict(),
                "second": second.to_dict(),
                "firstMs": first_ms,
                "secondMs": second_ms,
                "sameEvent": first.event_id == second.event_id,
                "action": first.action,
                "replyText": first.reply_text,
                "duplicateDidNotCallModel": second.from_cache,
            }
        )
        # Invalid-conversation error contract; does not create any message.
        try:
            bad = p.AIRequest(
                user_id=user_id,
                conversation_id="999999999",
                client_msg_id="cmid_p03a_bad_contract",
                content="invalid conversation contract check",
                trace_id="trace_p03a_bad",
            )
            client.send_message(bad)
            result["errorContract"] = "UNEXPECTED_SUCCESS"
        except p.ApiError as exc:
            result["errorContract"] = {
                "type": type(exc).__name__,
                "code": exc.code,
                "status": exc.status,
            }
        result["verified"] = bool(
            result["sameEvent"]
            and result["duplicateDidNotCallModel"]
            and result["action"] in ("CHAT", "ANSWER")
            and result["errorContract"] not in (None, "UNEXPECTED_SUCCESS")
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
                result["leftoverTestIdentity"] = {"userId": user_id, "conversationId": conv_id}
        store.close()
    (OUT / "p03_03a_workflow.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(result, ensure_ascii=False, indent=2)[:6000])
    return 0 if result.get("status") == "PASS" and result.get("verified") else 1


if __name__ == "__main__":
    raise SystemExit(main())
