#!/usr/bin/env python3
"""P03-03A action gate and duplicate-submit protection.

This module does not send to Facebook.  It takes a confirmed inbound event,
calls the existing local business API once, maps the returned action, and
caches the result in SQLite so a duplicate submit does not call the model again.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import p03_02b_standardize as p
from p03_03a_store import EventStore

ACTION_BEHAVIOR = {
    "CHAT": "reply",
    "ANSWER": "reply",
    "SILENT": "suppress",
    "END": "end",
    "HANDOFF": "handoff",
    "REFUSE": "suppress",
    "STOP": "suppress",
}

TERMINAL_STATES = {
    "AI_DONE",
    "SUPPRESSED",
    "ENDED",
    "HANDOFF",
    "CONTRACT_ERROR",
    "FAILED",
}


@dataclass
class WorkflowResult:
    event_id: str
    state: str
    action: str | None
    behavior: str
    reply_text: str | None
    trace_id: str | None
    from_cache: bool
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def interpret_action(action: str | None) -> str:
    if not action:
        return "contract_error"
    return ACTION_BEHAVIOR.get(action, "contract_error")


def process_event(
    event: p.MessageEvent,
    identities: p.IdentityMap,
    client: p.ExistingAiClient,
    store: EventStore,
) -> WorkflowResult:
    # Cached terminal result: a repeated submit must not call the model again.
    cached = store.get_result(event.event_id)
    if cached:
        return WorkflowResult(
            event_id=event.event_id,
            state=cached.get("state", "AI_DONE"),
            action=cached.get("action"),
            behavior=cached.get("behavior", "contract_error"),
            reply_text=cached.get("reply_text"),
            trace_id=cached.get("trace_id"),
            from_cache=True,
        )

    if not event.eligible_for_ai:
        state = "SKIPPED_NOT_ELIGIBLE"
        result = WorkflowResult(event.event_id, state, None, "none", None, None, False)
        store.save_result(event.event_id, state, result.to_dict())
        return result

    request = p.to_ai_request(event, identities)
    store.mark_state(event.event_id, "AI_IN_FLIGHT")
    try:
        reply = client.send_message(request)
    except p.ApiError as exc:
        result = WorkflowResult(
            event.event_id,
            "FAILED",
            None,
            "error",
            None,
            exc.trace_id,
            False,
            str(exc),
        )
        store.save_result(event.event_id, "FAILED", result.to_dict())
        return result

    behavior = interpret_action(reply.action)
    if behavior == "reply":
        state = "AI_DONE"
    elif behavior == "suppress":
        state = "SUPPRESSED"
    elif behavior == "end":
        state = "ENDED"
    elif behavior == "handoff":
        state = "HANDOFF"
    else:
        state = "CONTRACT_ERROR"
    result = WorkflowResult(
        event_id=event.event_id,
        state=state,
        action=reply.action,
        behavior=behavior,
        reply_text=(reply.assistant_message or {}).get("content"),
        trace_id=reply.trace_id,
        from_cache=False,
    )
    store.save_result(event.event_id, state, result.to_dict())
    return result


def record_action_only(action: str | None, reply_text: str | None = None) -> WorkflowResult:
    """Contract-review helper for non-CHAT actions not yet observed live."""
    behavior = interpret_action(action)
    state = {
        "reply": "AI_DONE",
        "suppress": "SUPPRESSED",
        "end": "ENDED",
        "handoff": "HANDOFF",
        "contract_error": "CONTRACT_ERROR",
    }[behavior]
    return WorkflowResult("", state, action, behavior, reply_text, None, False)
