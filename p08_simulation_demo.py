#!/usr/bin/env python3
"""Three-user SIMULATION walkthrough of the P08 manual-assisted loop.

All messages are explicitly labeled simulation fixtures. Nothing is read from
Facebook and nothing is sent to Facebook.
"""
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

API = "http://127.0.0.1:8101/api/v1"
ACCOUNT = "p07-account"
STAMP = str(int(time.time()))


def req(method: str, path: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(
        API + path,
        data=json.dumps(body, ensure_ascii=False).encode() if body else None,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        return json.loads(response.read().decode())


def main() -> int:
    req("POST", "/experiment/start", {})
    users = [
        ("SIM-01", "sim-a", "sim-thread-a", "你好，我想了解课程价格和报名流程。"),
        ("SIM-02", "sim-b", "sim-thread-b", "请问上课时间怎么安排？"),
        ("SIM-03", "sim-c", "sim-thread-c", "报名后多久可以开始学习？"),
    ]
    submitted = []
    for i, (name, ext, thread, content) in enumerate(users):
        event = req("POST", "/manual/messages", {
            "content": content,
            "manualKey": f"sim-{STAMP}-{i}",
            "accountKey": ACCOUNT,
            "threadKey": f"{thread}-{STAMP}",
            "externalUserId": f"{ext}-{STAMP}",
            "displayName": name,
        })
        submitted.append({"name": name, "thread": f"{thread}-{STAMP}",
                          "external": f"{ext}-{STAMP}", "event": event})
    # SIM-01 sends a second message inside the 3s debounce window.
    req("POST", "/manual/messages", {
        "content": "还有，报名需要准备什么材料？",
        "manualKey": f"sim-{STAMP}-a2",
        "accountKey": ACCOUNT,
        "threadKey": f"sim-thread-a-{STAMP}",
        "externalUserId": f"sim-a-{STAMP}",
        "displayName": "SIM-01",
    })
    time.sleep(4.2)
    req("POST", "/engine/tick", {})
    deadline = time.time() + 90
    replies = []
    events = []
    while time.time() < deadline:
        events = req("GET", "/events?limit=100").get("events", [])
        replies = req("GET", "/replies?limit=100").get("replies", [])
        mine = [e for e in events if e.get("source") == "manual_assisted" and STAMP in str(e.get("conversation_key"))]
        mine_replies = [r for r in replies if r.get("batch_id") in {e.get("batch_id") for e in mine}]
        if len(mine_replies) >= 3:
            break
        time.sleep(2)
    mine = [e for e in events if e.get("source") == "manual_assisted" and STAMP in str(e.get("conversation_key"))]
    mine_replies = [r for r in replies if r.get("batch_id") in {e.get("batch_id") for e in mine}]
    confirmations = []
    for reply in mine_replies:
        if all(reply.get(k) for k in ("assistant_message_id", "user_id", "conversation_id")):
            confirmations.append(req("POST", "/manual/delivery", {
                "batchId": reply["batch_id"],
                "assistantMessageId": reply["assistant_message_id"],
                "userId": reply["user_id"],
                "conversationId": reply["conversation_id"],
                "generationAttempt": 1,
                "confirmedBy": "simulation_operator",
            }))
    out = {
        "schema": "p08-01-simulation-demo",
        "notice": "SIMULATION ONLY. No Facebook read, no Facebook send, no real delivery.",
        "users": submitted,
        "events": mine,
        "replies": mine_replies,
        "confirmations": confirmations,
        "uniqueThreads": len({e.get("conversation_key") for e in mine}),
        "uniqueUsers": len({r.get("user_id") for r in mine_replies}),
        "uniqueConversations": len({r.get("conversation_id") for r in mine_replies}),
        "debouncedBatchEventCount": max((len(json.loads(b.get("event_ids_json", "[]"))) for b in req("GET", "/batches?limit=80").get("batches", []) if b.get("batch_id") in {r.get("batch_id") for r in mine_replies}), default=0),
        "status": "PASS" if len(mine) >= 4 and len(mine_replies) >= 3 and len(confirmations) >= 3 else "FAIL",
    }
    Path("output/p08_01_demo.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(out, ensure_ascii=False, indent=2)[:12000])
    return 0 if out["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
