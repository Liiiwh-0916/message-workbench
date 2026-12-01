#!/usr/bin/env python3
"""P03-02B local integration: synthetic inbound -> MessageEvent -> AIRequest -> real local API.

Creates an isolated test user/conversation, never touches Facebook, and removes
the test user at the end when the local API supports deletion.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import p03_02b_standardize as p

OUT = Path("output")
CONTENT = "P03-02B 合成入站消息：请确认这是本地接口联调，不发送到 Facebook。"


def main() -> int:
    OUT.mkdir(exist_ok=True)
    client = p.ExistingAiClient()
    identities = p.IdentityMap()
    user_id = None
    conversation_id = None
    result: dict = {
        "schema_version": "p03-02b-integration",
        "apiBase": client.base_url,
        "endpoint": "/api/v1/conversations/{conversationId}/messages?userId={userId}",
        "status": "UNKNOWN",
    }
    try:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        user_id = client.create_test_user(f"P03-02B 合成测试 {stamp}")
        conversation_id = client.create_test_conversation(
            user_id, title=f"P03-02B 合成会话 {stamp}"
        )
        result["testIdentity"] = {"userId": user_id, "conversationId": conversation_id}

        identities.bind_account("p03b_test_account", "internal_account_p03b")
        identities.bind_conversation(
            "p03b_test_account", "p03b_test_thread", conversation_id
        )
        identities.bind_user(
            "p03b_test_account", "synthetic_sender_001", user_id
        )

        raw = p.RawMessage(
            source="synthetic",
            account_key="p03b_test_account",
            conversation_key="p03b_test_thread",
            content=CONTENT,
            direction="inbound",
            external_user_key="synthetic_sender_001",
            test_message_key="p03b_synthetic_001",
            observed_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )
        registry = p.EventRegistry()
        event = registry.normalize(raw)
        # A repeated read of the same synthetic key must reuse the event.
        event_again = registry.normalize(raw)
        request = p.to_ai_request(event, identities)

        first = client.send_message(request)
        second = client.send_message(request)  # same clientMsgId: idempotent submit

        first_assistant = first.assistant_message or {}
        second_assistant = second.assistant_message or {}
        result.update(
            {
                "status": "PASS",
                "event": event.to_dict(),
                "aiRequest": {
                    "path": request.path(),
                    "body": request.body(),
                },
                "duplicateReadReusedEvent": event.event_id == event_again.event_id,
                "first": first.to_dict(),
                "second": second.to_dict(),
                "sameUserMessageId": (first.user_message or {}).get("id") == (second.user_message or {}).get("id"),
                "sameAssistantMessageId": first_assistant.get("id") == second_assistant.get("id"),
                "action": first.action,
                "replyText": first_assistant.get("content"),
            }
        )
        result["idempotent"] = bool(
            result["sameUserMessageId"] and result["sameAssistantMessageId"]
        )
        result["verified"] = bool(
            result["duplicateReadReusedEvent"]
            and result["idempotent"]
            and result["action"] in ("CHAT", "ANSWER")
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
                result["leftoverTestIdentity"] = {"userId": user_id, "conversationId": conversation_id}
    (OUT / "p03_02b_integration.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(result, ensure_ascii=False, indent=2)[:6000])
    return 0 if result.get("status") == "PASS" and result.get("verified") else 1


if __name__ == "__main__":
    raise SystemExit(main())
