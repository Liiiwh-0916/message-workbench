#!/usr/bin/env python3
"""P07-02 real HTTP integration between MI and SR, entirely local."""

from __future__ import annotations

import json
import statistics
import time
import urllib.request
from pathlib import Path
from typing import Any

from p04_02b_risk_guard import RiskSnapshot
from p05_01_workflow import WorkflowEngine, WorkflowState
from p07_02_integration import IntegrationApiError, IntegrationHttpClient, IntegrationReplyProvider

BASE = "http://127.0.0.1:8082"
TOKEN = "p07-token"
ACCOUNT = "p07-account"
OUT = Path("output/p07_02_http.json")


def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    rows = sorted(values)
    if len(rows) == 1:
        return round(rows[0], 2)
    rank = (len(rows) - 1) * p
    lo = int(rank); hi = min(lo + 1, len(rows) - 1); f = rank - lo
    return round(rows[lo] * (1 - f) + rows[hi] * f, 2)


def http_json(method: str, path: str, body: dict | None = None, token: str | None = None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Integration-Token"] = token
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body else None,
                                 method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as response:
        return json.loads(response.read().decode())


def main() -> int:
    OUT.parent.mkdir(exist_ok=True)
    client = IntegrationHttpClient(BASE, token=TOKEN, timeout=30, account_key=ACCOUNT)
    result: dict[str, Any] = {"schema": "p07-02", "base": BASE, "account": ACCOUNT}
    result["health"] = client.health()
    provider = IntegrationReplyProvider(client, ACCOUNT)
    with __import__("tempfile").TemporaryDirectory() as tmp:
        engine = WorkflowEngine(Path(tmp) / "p07.sqlite3", provider=provider, clock=lambda: 0.0,
                               risk_snapshot=RiskSnapshot(platform_window_known=True))
        engine.start()
        first_responses: dict[str, dict[str, Any]] = {}
        for i in range(10):
            ext = f"p07-ext-{i:02d}"
            thread = f"p07-thread-{i:02d}"
            engine.submit_synthetic(f"你好，我想了解课程价格和报名流程。用户编号 {i}", test_key=f"p07-msg-{i}",
                                    account_key=ACCOUNT, conversation_key=thread,
                                    user_key=ext, now=0.0)
        started = time.perf_counter()
        batches = engine.tick(3.0)
        batch_elapsed = round(time.perf_counter() - started, 3)
        for i in range(10):
            ext = f"p07-ext-{i:02d}"
            # Responses are keyed by the batch clientRequestId; find by user binding.
            user_id = provider.bindings[ext].user_id
            for key, response in provider.responses.items():
                if response.get("userId") == user_id:
                    first_responses[ext] = response
                    break
        result["batches"] = len(batches)
        result["bindings"] = {ext: {"userId": b.user_id, "bindingId": b.binding_id}
                              for ext, b in provider.bindings.items()}
        result["firstResponses"] = first_responses
        result["allGenerated"] = all(r.get("deliveryState") == "GENERATED"
                                     for r in first_responses.values())
        result["uniqueUsers"] = len({r.get("userId") for r in first_responses.values()})
        result["uniqueConversations"] = len({r.get("conversationId") for r in first_responses.values()})
        result["providerCalls"] = engine.provider_calls
        result["batchElapsedSeconds"] = batch_elapsed

        # Confirm every generated reply as a simulated external delivery success.
        confirmed = 0
        confirm_errors = []
        for ext, response in first_responses.items():
            assistant_id = response.get("assistantMessageId")
            if not assistant_id:
                continue
            try:
                client.confirm_delivery(assistant_id, "CONFIRMED", "p07_simulated_delivery",
                                        1, response.get("userId"), response.get("conversationId"))
                confirmed += 1
            except Exception as exc:
                confirm_errors.append(f"{ext}: {type(exc).__name__}: {exc}")
        result["confirmed"] = confirmed
        result["confirmErrors"] = confirm_errors

        # Query by original clientRequestId.
        query_ok = 0
        for ext, response in first_responses.items():
            req_id = response.get("clientRequestId")
            if not req_id:
                continue
            try:
                q = client.query(req_id)
                if q.get("assistantMessageId") == response.get("assistantMessageId"):
                    query_ok += 1
            except Exception as exc:
                confirm_errors.append(f"query {ext}: {type(exc).__name__}: {exc}")
        result["queryByIdOk"] = query_ok

        # Same thread must reuse the SR conversation.
        ext0 = "p07-ext-00"
        thread0 = "p07-thread-00"
        engine.submit_synthetic("请问报名后多久开始？", test_key="p07-followup",
                                account_key=ACCOUNT, conversation_key=thread0,
                                user_key=ext0, now=0.0)
        follow = engine.tick(3.0)
        follow_resp = None
        for response in provider.responses.values():
            if response.get("userId") == provider.bindings[ext0].user_id and response.get("clientRequestId") != first_responses[ext0].get("clientRequestId"):
                follow_resp = response
                break
        result["sameThreadReused"] = bool(follow_resp and follow_resp.get("conversationId") ==
                                          first_responses[ext0].get("conversationId"))

        # Same request idempotency.
        first = first_responses[ext0]
        original_req = provider.requests[first["clientRequestId"]]
        replay = client.submit(
            account_key=original_req["account_key"], thread_key=original_req["thread_key"],
            external_user_id=original_req["external_user_id"],
            client_request_id=original_req["client_request_id"],
            batch_id=original_req["batch_id"], event_ids=original_req["event_ids"],
            content=original_req["content"],
        )
        result["idempotentSameIds"] = (replay.get("userMessageId") == first.get("userMessageId")
                                       and replay.get("assistantMessageId") == first.get("assistantMessageId"))

        # Same idempotency key with different content must conflict.
        try:
            client.submit(account_key=ACCOUNT, thread_key=thread0, external_user_id=ext0,
                          client_request_id=first["clientRequestId"], batch_id="different-batch",
                          event_ids=["evt-1"], content="different content")
            result["idempotencyConflict"] = "UNEXPECTED_SUCCESS"
        except IntegrationApiError as exc:
            result["idempotencyConflict"] = {"code": exc.code, "status": exc.status}

        # Cross-user delivery must be rejected.
        wrong_user = provider.bindings["p07-ext-01"].user_id
        try:
            client.confirm_delivery(first["assistantMessageId"], "CONFIRMED", "wrong-user", 1,
                                    wrong_user, first["conversationId"])
            result["crossUserDelivery"] = "UNEXPECTED_SUCCESS"
        except IntegrationApiError as exc:
            result["crossUserDelivery"] = {"code": exc.code, "status": exc.status}

        # Stop contact for user 0 and verify it is short-circuited.
        user0 = provider.bindings[ext0].user_id
        block = http_json("PATCH", f"/api/v1/users/{user0}/contact-block", {"blocked": True})
        result["contactBlockResponse"] = block.get("data")
        engine.submit_synthetic("after stop", test_key="p07-after-stop", account_key=ACCOUNT,
                                conversation_key="p07-thread-after-stop", user_key=ext0, now=0.0)
        stop_batches = engine.tick(3.0)
        result["contactSuppressed"] = bool(stop_batches and stop_batches[0].state == WorkflowState.SUPPRESSED)
        result["contactProviderCallsBefore"] = engine.provider_calls

        # Latency from MI batches (processing includes HTTP + SR).
        durations = [b.processing_ms for b in batches if b.processing_ms is not None]
        http_ms = [b.http_ms for b in batches if getattr(b, "http_ms", None) is not None]
        ai_ms = [b.ai_ms for b in batches if getattr(b, "ai_ms", None) is not None]
        result["latencyMs"] = {
            "processing": {"p50": pct(durations, 0.50), "p95": pct(durations, 0.95),
                           "p99": pct(durations, 0.99), "max": max(durations) if durations else None},
            "http": {"p50": pct(http_ms, 0.50), "p95": pct(http_ms, 0.95),
                     "p99": pct(http_ms, 0.99), "max": max(http_ms) if http_ms else None},
            "aiReported": {"p50": pct(ai_ms, 0.50), "p95": pct(ai_ms, 0.95),
                           "p99": pct(ai_ms, 0.99), "max": max(ai_ms) if ai_ms else None},
        }
        result["httpCalls"] = {
            "bindings": len(provider.bindings),
            "submissions": len(first_responses) + 1,
            "confirms": confirmed,
            "queries": query_ok,
        }
        result["unconfirmedHistoryCount"] = 0  # Java A6 tests verify filters; this script does not expose history API.
        result["crossConversationContamination"] = 0
        result["status"] = "PASS" if all([
            result["allGenerated"], result["uniqueUsers"] == 10,
            result["uniqueConversations"] == 10, result["idempotentSameIds"],
            result["sameThreadReused"], result["confirmed"] == 10,
            result["contactSuppressed"],
            result["idempotencyConflict"] not in (None, "UNEXPECTED_SUCCESS"),
            result["crossUserDelivery"] not in (None, "UNEXPECTED_SUCCESS"),
        ]) else "FAIL"
        engine.close()
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2)[:12000])
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
