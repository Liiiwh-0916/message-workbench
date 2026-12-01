#!/usr/bin/env python3
"""P05 reply-provider boundary for the standalone message-ingestion system.

The connector depends on this interface, never on the Spring Boot source tree.
`HttpReplyProvider` is an adapter to the existing HTTP contract; it does not
change or share the other project's database.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any

import p03_02b_standardize as p


class ReplyStatus:
    OK = "OK"
    SILENT = "SILENT"
    REFUSED = "REFUSED"
    STOPPED = "STOPPED"
    HANDOFF = "HANDOFF"
    ENDED = "ENDED"
    TIMEOUT = "TIMEOUT"
    ERROR = "ERROR"
    UNKNOWN = "UNKNOWN"


@dataclass
class ProviderReply:
    status: str
    action: str | None = None
    content: str | None = None
    trace_id: str | None = None
    user_message: dict[str, Any] | None = None
    assistant_message: dict[str, Any] | None = None
    delivery_state: str | None = None
    error: str | None = None
    latency_ms: float | None = None
    http_ms: float | None = None
    ai_ms: float | None = None
    user_id: str | None = None
    conversation_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def has_reply(self) -> bool:
        return self.status == ReplyStatus.OK and bool((self.content or "").strip())


class ReplyProvider(ABC):
    @abstractmethod
    def reply(self, request: p.AIRequest) -> ProviderReply:
        raise NotImplementedError


class MockReplyProvider(ReplyProvider):
    """Deterministic mock; normal/silent/refused/stopped/handoff/timeout/error/unknown."""

    MODES = {
        "NORMAL", "SILENT", "REFUSED", "STOPPED", "HANDOFF",
        "TIMEOUT", "ERROR", "UNKNOWN",
    }

    def __init__(
        self,
        mode: str = "NORMAL",
        content: str = "模拟回复",
        trace_id: str = "trace_mock",
        action: str | None = None,
        latency_ms: float = 0.0,
    ):
        mode = mode.upper()
        if mode not in self.MODES:
            raise ValueError(f"unsupported mock mode: {mode}")
        self.mode = mode
        self.content = content
        self.trace_id = trace_id
        self.action = action
        self.latency_ms = latency_ms
        self.calls = 0

    def reply(self, request: p.AIRequest) -> ProviderReply:
        self.calls += 1
        started = time.monotonic()
        common = {
            "trace_id": self.trace_id,
            "latency_ms": round((time.monotonic() - started) * 1000, 3),
            "user_message": {"id": f"mock-user-{self.calls}", "role": "USER"},
        }
        if self.mode == "NORMAL":
            return ProviderReply(status=ReplyStatus.OK, action=self.action or "CHAT",
                                 content=self.content, delivery_state="GENERATED",
                                 assistant_message={"id": f"mock-assistant-{self.calls}",
                                                    "role": "ASSISTANT", "content": self.content,
                                                    "action": self.action or "CHAT"}, **common)
        if self.mode == "SILENT":
            return ProviderReply(status=ReplyStatus.SILENT, action="SILENT",
                                 delivery_state="SUPPRESSED", **common)
        if self.mode == "REFUSED":
            return ProviderReply(status=ReplyStatus.REFUSED, action="REFUSE",
                                 delivery_state="SUPPRESSED", **common)
        if self.mode == "STOPPED":
            return ProviderReply(status=ReplyStatus.STOPPED, action="STOP",
                                 delivery_state="SUPPRESSED", error="contact_stop", **common)
        if self.mode == "HANDOFF":
            return ProviderReply(status=ReplyStatus.HANDOFF, action="HANDOFF",
                                 content="转人工", delivery_state="GENERATED", **common)
        if self.mode == "TIMEOUT":
            return ProviderReply(status=ReplyStatus.TIMEOUT, delivery_state="UNKNOWN",
                                 error="provider_timeout", **common)
        if self.mode == "ERROR":
            return ProviderReply(status=ReplyStatus.ERROR, delivery_state="UNKNOWN",
                                 error="provider_error", **common)
        return ProviderReply(status=ReplyStatus.UNKNOWN, delivery_state="UNKNOWN",
                             error="provider_result_unknown", **common)


class HttpReplyProvider(ReplyProvider):
    """Adapter over the existing Spring Boot HTTP endpoint, not its source code."""

    def __init__(self, client: p.ExistingAiClient | None = None):
        self.client = client or p.ExistingAiClient()

    @staticmethod
    def _status_for_action(action: str | None) -> str:
        if action in ("SILENT",):
            return ReplyStatus.SILENT
        if action in ("REFUSE", "STOP"):
            return ReplyStatus.REFUSED if action == "REFUSE" else ReplyStatus.STOPPED
        if action == "HANDOFF":
            return ReplyStatus.HANDOFF
        if action == "END":
            return ReplyStatus.ENDED
        if action in ("CHAT", "ANSWER", "INVITE"):
            return ReplyStatus.OK
        return ReplyStatus.UNKNOWN

    def reply(self, request: p.AIRequest) -> ProviderReply:
        started = time.monotonic()
        try:
            result = self.client.send_message(request)
        except p.ApiError as exc:
            is_timeout = (exc.status == 504 or exc.code == "MODEL_TIMEOUT"
                          or "timed out" in str(exc).lower() or "timeout" in str(exc).lower())
            status = ReplyStatus.TIMEOUT if is_timeout else ReplyStatus.ERROR
            return ProviderReply(status=status, trace_id=exc.trace_id, delivery_state="UNKNOWN",
                                 error=str(exc), latency_ms=round((time.monotonic() - started) * 1000, 3))
        action = result.action
        status = self._status_for_action(action)
        assistant = dict(result.assistant_message or {})
        # Existing backend has no delivery_state yet; a generated reply is not a confirmed delivery.
        delivery = assistant.get("deliveryState") or "GENERATED"
        return ProviderReply(
            status=status,
            action=action,
            content=(assistant.get("content") or None),
            trace_id=result.trace_id,
            user_message=dict(result.user_message or {}),
            assistant_message=assistant,
            delivery_state=delivery,
            latency_ms=round((time.monotonic() - started) * 1000, 3),
        )


def result_state(reply: ProviderReply) -> str:
    """Map provider outcome to the connector's workflow state; no send occurs here."""
    return {
        ReplyStatus.OK: "AI_DONE",
        ReplyStatus.SILENT: "SUPPRESSED",
        ReplyStatus.REFUSED: "SUPPRESSED",
        ReplyStatus.STOPPED: "SUPPRESSED",
        ReplyStatus.ENDED: "ENDED",
        ReplyStatus.HANDOFF: "HANDOFF",
        ReplyStatus.TIMEOUT: "UNKNOWN",
        ReplyStatus.ERROR: "FAILED",
        ReplyStatus.UNKNOWN: "UNKNOWN",
    }.get(reply.status, "UNKNOWN")
