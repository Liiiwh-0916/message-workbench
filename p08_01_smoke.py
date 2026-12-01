#!/usr/bin/env python3
"""P08-01 local manual-assisted closed-loop smoke.

These are operator-entered fixtures, not messages read from Facebook and not
claims about real participants.  The real 3-participant business loop remains
BLOCKED until three consenting participants and their messages are supplied.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from pathlib import Path

API = "http://127.0.0.1:8101/api/v1"
ACCOUNT = "p07-account"
STAMP = str(int(time.time()))


def req(method: str, path: str, body: dict | None = None) -> dict:
    r = urllib.request.Request(API + path, data=json.dumps(body).encode() if body else None,
                               method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=90) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}: {exc.read().decode()}") from exc


def main() -> int:
    req("POST", "/experiment/start", {})
    people = [
        ("A", "dryrun-a", "dryrun-thread-a", "你好，我想了解课程价格和报名流程。"),
        ("B", "dryrun-b", "dryrun-thread-b", "请问上课时间怎么安排？"),
        ("C", "dryrun-c", "dryrun-thread-c", "报名后多久可以开始学习？"),
    ]
    submitted = []
    for idx, (name, external, thread, content) in enumerate(people):
        r = req("POST", "/manual/messages", {
            "content": content,
            "manualKey": f"p08-{STAMP}-{idx}",
            "accountKey": ACCOUNT,
            "threadKey": f"{thread}-{STAMP}",
            "externalUserId": f"{external}-{STAMP}",
            "displayName": f"P08 dry-run {name}",
        })
        submitted.append({"name": name, "external": f"{external}-{STAMP}", "thread": f"{thread}-{STAMP}", "event": r})
    # One follow-up on A while the debounce window is open.
    a = people[0]
    req("POST", "/manual/messages", {
        "content": "还有，报名需要准备什么材料？",
        "manualKey": f"p08-{STAMP}-a2",
        "accountKey": ACCOUNT,
        "threadKey": f"{a[2]}-{STAMP}",
        "externalUserId": f"{a[1]}-{STAMP}",
        "displayName": "P08 dry-run A",
    })
    time.sleep(4.2)
    req("POST", "/engine/tick", {})
    # The scheduler may already have ticked; poll until all three have replies.
    deadline = time.time() + 90
    when = None
    while time.time() < deadline:
        events = req("GET", "/events?limit=80").get("events", [])
        replies = req("GET", "/replies?limit=80").get("replies", [])
        mine = [e for e in events if e.get("source") == "manual_assisted" and STAMP in str(e.get("conversation_key"))]
        my_replies = [r for r in replies if r.get("batch_id") in {e.get("batch_id") for e in mine}]
        if len(my_replies) >= 3:
            break
        time.sleep(2)
    batches = req("GET", "/batches?limit=60").get("batches", [])
    mine = [e for e in events if e.get("source") == "manual_assisted" and STAMP in str(e.get("conversation_key"))]
    my_replies = [r for r in replies if r.get("batch_id") in {e.get("batch_id") for e in mine}]
    # Confirm each generated reply through the operator-only endpoint.
    confirmed = []
    for reply in my_replies:
        if not reply.get("assistant_message_id") or not reply.get("user_id") or not reply.get("conversation_id"):
            continue
        confirmed.append(req("POST", "/manual/delivery", {
            "batchId": reply["batch_id"],
            "assistantMessageId": reply["assistant_message_id"],
            "userId": reply["user_id"],
            "conversationId": reply["conversation_id"],
            "generationAttempt": 1,
            "confirmedBy": "p08_smoke_operator",
        }))
    out = {
        "schema": "p08-01-smoke",
        "notice": "Operator fixtures only; not real participant messages.",
        "submitted": submitted,
        "batches": batches,
        "manualEvents": mine,
        "manualReplies": my_replies,
        "confirmed": confirmed,
        "sourceDistinct": all(e.get("source") == "manual_assisted" for e in mine),
        "uniqueThreads": len({e.get("conversation_key") for e in mine}),
        "status": "PASS" if len(mine) >= 4 and len(my_replies) >= 3 and len(confirmed) >= 3 else "FAIL",
    }
    Path("output/p08_01_smoke.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(out, ensure_ascii=False, indent=2)[:10000])
    return 0 if out["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
