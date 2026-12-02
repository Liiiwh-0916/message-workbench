#!/usr/bin/env python3
"""P03-02B: normalize DOM/synthetic messages and adapt to the real local API.

The existing business API is the local Spring Boot service on :8080, not the
internal AI service on :8000.  The selected endpoint is the one already used by
the existing test console:
    POST /api/v1/conversations/{conversationId}/messages?userId={userId}
    body: {"clientMsgId": "...", "content": "...", "retry": false, "polish": false}

No Facebook send, no control console, no changes to the AI service.
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any


class IdentityError(ValueError):
    pass


class EligibilityError(ValueError):
    pass


class ApiError(RuntimeError):
    def __init__(self, message: str, *, code: str | None = None, status: int | None = None, trace_id: str | None = None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.trace_id = trace_id


@dataclass
class RawMessage:
    """A diagnostic observation, before business normalization."""

    source: str
    account_key: str
    conversation_key: str
    content: str
    direction: str
    page_title: str = ""
    page_path_template: str = ""
    page_time_text: str | None = None
    aria_label: str | None = None
    role: str | None = None
    dom_hit_count: int = 1
    observed_at: str | None = None
    external_user_key: str | None = None
    source_message_id: str | None = None
    test_message_key: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MessageEvent:
    schema_version: str
    event_id: str
    platform: str
    source: str
    account_key: str
    conversation_key: str
    source_message_id: str | None
    client_message_id: str
    direction: str
    message_type: str
    content: str
    sender: dict[str, Any]
    occurred_at: str | None
    page_time_text: str | None
    observed_at: str | None
    received_at: str
    identity_confidence: str
    dedupe: dict[str, Any]
    eligible_for_ai: bool
    eligibility_scope: str
    trace_id: str
    raw_ref: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AIRequest:
    user_id: str
    conversation_id: str
    client_msg_id: str
    content: str
    trace_id: str
    account_key: str | None = None
    thread_key: str | None = None
    external_user_id: str | None = None
    batch_id: str | None = None
    event_ids: list[str] = field(default_factory=list)

    def body(self) -> dict[str, Any]:
        return {
            "clientMsgId": self.client_msg_id,
            "content": self.content,
            "retry": False,
            "polish": False,
        }

    def path(self) -> str:
        query = urllib.parse.urlencode({"userId": self.user_id})
        return f"/api/v1/conversations/{urllib.parse.quote(self.conversation_id)}/messages?{query}"


@dataclass
class ReplyResult:
    trace_id: str | None
    user_message: dict[str, Any] | None
    assistant_message: dict[str, Any] | None
    action: str | None
    raw_envelope: dict[str, Any] = field(repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "traceId": self.trace_id,
            "userMessage": self.user_message,
            "assistantMessage": self.assistant_message,
            "action": self.action,
        }


class IdentityMap:
    """Explicit, human-approved mappings only.  Never auto-creates identities."""

    def __init__(self) -> None:
        self.accounts: dict[str, str] = {}
        self.conversations: dict[tuple[str, str], str] = {}
        self.users: dict[tuple[str, str], str] = {}

    def bind_account(self, account_key: str, internal_account_id: str) -> None:
        self.accounts[account_key] = internal_account_id

    def bind_conversation(self, account_key: str, conversation_key: str, internal_conversation_id: str) -> None:
        self.conversations[(account_key, conversation_key)] = internal_conversation_id

    def bind_user(self, account_key: str, external_user_key: str, internal_user_id: str) -> None:
        self.users[(account_key, external_user_key)] = internal_user_id

    def resolve_conversation(self, account_key: str, conversation_key: str) -> str:
        value = self.conversations.get((account_key, conversation_key))
        if not value:
            raise IdentityError("conversation identity is not explicitly mapped")
        return value

    def resolve_user(self, account_key: str, external_user_key: str | None) -> str:
        if not external_user_key:
            raise IdentityError("sender identity is missing")
        value = self.users.get((account_key, external_user_key))
        if not value:
            raise IdentityError("sender identity is not explicitly mapped")
        return value


class EventRegistry:
    """Reuse a local event for a stable source key; no stable key means uncertain."""

    def __init__(self) -> None:
        self._events: dict[tuple[str, str, str], MessageEvent] = {}

    @staticmethod
    def _stable_key(raw: RawMessage) -> tuple[str, str, str] | None:
        if raw.source_message_id:
            return ("source", raw.account_key, raw.source_message_id)
        if raw.test_message_key:
            return ("test", raw.account_key, raw.test_message_key)
        return None

    def normalize(self, raw: RawMessage) -> MessageEvent:
        stable_key = self._stable_key(raw)
        if stable_key and stable_key in self._events:
            return self._events[stable_key]

        direction = raw.direction if raw.direction in ("inbound", "outbound", "unknown") else "unknown"
        if raw.source in ("synthetic", "synthetic_batch"):
            identity_confidence = "synthetic_test"
            eligibility_scope = "test"
        elif raw.source in ("manual_assisted", "observed_confirmed"):
            # Operator confirmed a real message; the body comes from the stored
            # observation, not from a fresh DOM read.
            identity_confidence = "operator_verified"
            eligibility_scope = "manual_assisted"
        elif raw.source == "meta_webhook" and raw.source_message_id:
            identity_confidence = "verified"
            eligibility_scope = "production"
        else:
            identity_confidence = "low"
            eligibility_scope = "none"

        eligible = (
            direction == "inbound"
            and identity_confidence in ("verified", "synthetic_test", "operator_verified")
            and bool(raw.external_user_key)
        )

        event = MessageEvent(
            schema_version="1.0",
            event_id=f"evt_{uuid.uuid4().hex}",
            platform="facebook",
            source=raw.source,
            account_key=raw.account_key,
            conversation_key=raw.conversation_key,
            source_message_id=raw.source_message_id,
            client_message_id=f"cmid_{uuid.uuid4().hex}",
            direction=direction,
            message_type="text",
            content=raw.content,
            sender={
                "id": raw.external_user_key,
                "display": None,
                "role": "peer" if direction == "inbound" else "self" if direction == "outbound" else "unknown",
                "identity_confidence": identity_confidence,
            },
            occurred_at=None,
            page_time_text=raw.page_time_text,
            observed_at=raw.observed_at,
            received_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            identity_confidence=identity_confidence,
            dedupe={
                "strategy": "source_message_id" if raw.source_message_id else "test_message_key" if raw.test_message_key else "dom_observation",
                "stable": bool(raw.source_message_id or raw.test_message_key),
                "uncertain": not bool(raw.source_message_id or raw.test_message_key),
            },
            eligible_for_ai=eligible,
            eligibility_scope=eligibility_scope,
            trace_id=f"trace_{uuid.uuid4().hex}",
            raw_ref={
                "page": raw.page_title,
                "path_template": raw.page_path_template,
                "role": raw.role,
                "dom_hit_count": raw.dom_hit_count,
                "aria_label_present": bool(raw.aria_label),
            },
        )
        if stable_key:
            self._events[stable_key] = event
        return event


def to_ai_request(event: MessageEvent, identities: IdentityMap) -> AIRequest:
    if not event.eligible_for_ai:
        raise EligibilityError("event is not eligible for AI (direction/identity/source gate)")
    if not event.content.strip():
        raise EligibilityError("empty content")
    internal_user = identities.resolve_user(event.account_key, event.sender.get("id"))
    internal_conversation = identities.resolve_conversation(event.account_key, event.conversation_key)
    return AIRequest(
        user_id=internal_user,
        conversation_id=internal_conversation,
        client_msg_id=event.client_message_id,
        content=event.content,
        trace_id=event.trace_id,
    )


class ExistingAiClient:
    """Client for the existing local Spring Boot business API on :8080."""

    def __init__(self, base_url: str = "http://127.0.0.1:8080", timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(
            self.base_url + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json"} if data else {},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status = response.status
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                payload = json.loads(exc.read().decode("utf-8"))
            except Exception:
                payload = {}
            raise ApiError(
                payload.get("message", f"HTTP {exc.code}"),
                code=payload.get("code"),
                status=exc.code,
                trace_id=payload.get("traceId"),
            ) from exc
        except Exception as exc:
            raise ApiError(f"business API unavailable: {exc}") from exc
        if status < 200 or status >= 300 or payload.get("code") != "OK":
            raise ApiError(
                payload.get("message", "business API error"),
                code=payload.get("code"),
                status=status,
                trace_id=payload.get("traceId"),
            )
        return payload

    def send_message(self, request: AIRequest) -> ReplyResult:
        envelope = self._request("POST", request.path(), request.body())
        data = envelope.get("data") or {}
        assistant = data.get("assistantMessage")
        return ReplyResult(
            trace_id=envelope.get("traceId"),
            user_message=data.get("userMessage"),
            assistant_message=assistant,
            action=(assistant or {}).get("action"),
            raw_envelope=envelope,
        )

    def create_test_user(self, display_name: str) -> str:
        payload = self._request("POST", "/api/v1/users", {"displayName": display_name})
        return str((payload.get("data") or {}).get("id"))

    def create_test_conversation(
        self,
        user_id: str,
        persona_id: str = "11",
        prompt_version: str = "12",
        title: str = "P03-02B 合成测试会话",
    ) -> str:
        payload = self._request(
            "POST",
            f"/api/v1/users/{urllib.parse.quote(user_id)}/conversations",
            {"personaId": persona_id, "promptVersion": prompt_version, "title": title},
        )
        return str((payload.get("data") or {}).get("id"))

    def delete_test_user(self, user_id: str) -> None:
        self._request("DELETE", f"/api/v1/users/{urllib.parse.quote(user_id)}")
