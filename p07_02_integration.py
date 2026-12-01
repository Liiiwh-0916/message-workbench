#!/usr/bin/env python3
"""P07-02 MI-side client for the formal SR Integration API.

This is an HTTP-only adapter.  It never imports backend-java source or touches
the SR database.
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

import p03_02b_standardize as p
from p05_reply_provider import ProviderReply, ReplyProvider, ReplyStatus


class IntegrationApiError(p.ApiError):
    pass


@dataclass
class IntegrationIdentity:
    binding_id: str
    user_id: str
    external_user_id: str
    created: bool


class IntegrationHttpClient:
    def __init__(self, base_url: str = "http://127.0.0.1:8082", token: str = "",
                 timeout: float = 30.0, account_key: str | None = None):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.account_key = account_key

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["X-Integration-Token"] = self.token
        if self.account_key:
            headers["X-Account-Key"] = self.account_key
        request = urllib.request.Request(self.base_url + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
                status = response.status
        except urllib.error.HTTPError as exc:
            try:
                payload = json.loads(exc.read().decode("utf-8"))
            except Exception:
                payload = {}
            raise IntegrationApiError(payload.get("message", f"HTTP {exc.code}"),
                                      code=payload.get("code"), status=exc.code,
                                      trace_id=payload.get("traceId")) from exc
        except Exception as exc:
            raise IntegrationApiError(f"integration API unavailable: {exc}") from exc
        if status >= 300 or payload.get("code") not in (None, "OK"):
            raise IntegrationApiError(payload.get("message", "integration API error"),
                                      code=payload.get("code"), status=status,
                                      trace_id=payload.get("traceId"))
        return payload

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/api/v1/integration/health")

    def options(self) -> dict[str, Any]:
        return self._request("GET", "/api/v1/integration/options")

    def profile(self) -> dict[str, Any] | None:
        try:
            return self._request("GET", "/api/v1/integration/profile")
        except IntegrationApiError as exc:
            if exc.status == 404:
                return None
            raise

    def save_profile(self, persona_id: str, prompt_version: str,
                     business_version_id: str | None = None,
                     channel_id: str | None = None) -> dict[str, Any]:
        return self._request("PUT", "/api/v1/integration/profile", {
            "accountKey": self.account_key,
            "personaId": int(persona_id),
            "promptVersion": int(prompt_version),
            "businessVersionId": int(business_version_id) if business_version_id else None,
            "channelId": int(channel_id) if channel_id else None,
        })

    def create_persona(self, name: str, nickname: str, background: str,
                       style_profile: str, boundaries: str, channel_policy: str) -> dict[str, Any]:
        return self._request("POST", "/api/v1/personas", {
            "name": name, "nickname": nickname, "background": background,
            "styleProfile": style_profile, "boundaries": boundaries,
            "channelPolicy": channel_policy,
        })

    def create_business(self, name: str, display_name: str, value_proposition: str,
                        confirmed_facts: str, prohibited_claims: str,
                        default_contact_purpose: str) -> dict[str, Any]:
        return self._request("POST", "/api/v1/businesses", {
            "name": name,
            "firstVersion": {
                "displayName": display_name,
                "valueProposition": value_proposition,
                "confirmedFacts": confirmed_facts,
                "prohibitedClaims": prohibited_claims,
                "defaultContactPurpose": default_contact_purpose,
            },
        })

    def create_channel(self, name: str, handoff_name: str, handoff_goal: str,
                       business_version_id: str | None = None,
                       persona_id: str | None = None, contact_value: str | None = None) -> dict[str, Any]:
        return self._request("POST", "/api/v1/integration/channels", {
            "accountKey": self.account_key,
            "businessVersionId": int(business_version_id) if business_version_id else None,
            "name": name,
            "handoffName": handoff_name,
            "handoffGoal": handoff_goal,
            "personaId": int(persona_id) if persona_id else None,
            "contactValue": contact_value or None,
        })

    def translate(self, user_id: str, conversation_id: str, message_id: str) -> dict[str, Any]:
        return self._request("POST", "/api/v1/integration/translations", {
            "accountKey": self.account_key,
            "userId": str(user_id),
            "conversationId": int(conversation_id),
            "messageId": int(message_id),
        })

    def translate_text(self, text: str) -> dict[str, Any]:
        return self._request("POST", "/api/v1/integration/translations/text", {
            "accountKey": self.account_key,
            "text": text,
        })

    def conversation_config(self, user_id: str, conversation_id: str) -> dict[str, Any]:
        return self._request("GET", "/api/v1/integration/conversation-config?"
                             + urllib.parse.urlencode({"userId": user_id, "conversationId": conversation_id}))

    def apply_profile_conversation(self, user_id: str, conversation_id: str) -> dict[str, Any]:
        return self._request("POST", "/api/v1/integration/profile/apply-to-conversation", {
            "accountKey": self.account_key,
            "userId": int(user_id),
            "conversationId": int(conversation_id),
        })

    def apply_profile(self, thread_key: str) -> dict[str, Any]:
        return self._request("POST", "/api/v1/integration/profile/apply-to-thread", {
            "accountKey": self.account_key,
            "threadKey": thread_key,
        })

    def bind(self, account_key: str, external_user_id: str, display_name: str | None,
             client_binding_id: str) -> IntegrationIdentity:
        payload = self._request("POST", "/api/v1/integration/identity-bindings", {
            "accountKey": account_key,
            "externalUserId": external_user_id,
            "displayName": display_name,
            "clientBindingId": client_binding_id,
        })
        return IntegrationIdentity(str(payload.get("bindingId")), str(payload.get("userId")),
                                   str(payload.get("externalUserId")), bool(payload.get("created")))

    def submit(self, *, account_key: str, thread_key: str, external_user_id: str,
               client_request_id: str, batch_id: str, event_ids: list[str], content: str,
               occurred_at: str | None = None, delivery_mode: str = "EXTERNAL") -> dict[str, Any]:
        return self._request("POST", "/api/v1/integration/messages", {
            "accountKey": account_key,
            "threadKey": thread_key,
            "externalUserId": external_user_id,
            "clientRequestId": client_request_id,
            "batchId": batch_id,
            "eventIds": event_ids,
            "content": content,
            "occurredAt": occurred_at,
            "deliveryMode": delivery_mode,
        })

    def query(self, client_request_id: str) -> dict[str, Any]:
        return self._request("GET", "/api/v1/integration/messages/by-client-request-id/"
                             + urllib.parse.quote(client_request_id))

    def confirm_delivery(self, assistant_message_id: str, delivery_state: str, reason: str,
                         generation_attempt: int, user_id: str | None = None,
                         conversation_id: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {
            "deliveryState": delivery_state,
            "reason": reason,
            "generationAttempt": generation_attempt,
        }
        if user_id is not None:
            body["userId"] = user_id
        if conversation_id is not None:
            body["conversationId"] = conversation_id
        return self._request("POST", f"/api/v1/integration/messages/{assistant_message_id}/delivery", body)


class IntegrationReplyProvider(ReplyProvider):
    """MI provider using the formal /api/v1/integration endpoints."""

    def __init__(self, client: IntegrationHttpClient, account_key: str):
        self.client = client
        self.account_key = account_key
        self.bindings: dict[str, IntegrationIdentity] = {}
        self.responses: dict[str, dict[str, Any]] = {}
        self.requests: dict[str, dict[str, Any]] = {}

    def binding_id_for(self, external_user_id: str) -> str:
        digest = hashlib.sha256((self.account_key + "|" + external_user_id).encode()).hexdigest()[:32]
        return "mi-bind-" + digest

    def ensure_identity(self, external_user_id: str) -> IntegrationIdentity:
        if external_user_id not in self.bindings:
            self.bindings[external_user_id] = self.client.bind(
                self.account_key, external_user_id, f"MI {external_user_id}",
                self.binding_id_for(external_user_id),
            )
        return self.bindings[external_user_id]

    def reply(self, request: p.AIRequest) -> ProviderReply:
        external = request.external_user_id
        if not external:
            return ProviderReply(status=ReplyStatus.ERROR, delivery_state="UNKNOWN",
                                 error="missing externalUserId")
        try:
            identity = self.ensure_identity(external)
            thread = request.thread_key or request.conversation_id
            submit_payload = {
                "account_key": self.account_key,
                "thread_key": thread,
                "external_user_id": external,
                "client_request_id": request.client_msg_id,
                "batch_id": request.batch_id or ("batch-" + request.client_msg_id),
                "event_ids": request.event_ids or [],
                "content": request.content,
            }
            self.requests[request.client_msg_id] = submit_payload
            http_started = time.perf_counter()
            payload = self.client.submit(**submit_payload)
            http_ms = round((time.perf_counter() - http_started) * 1000, 3)
            self.responses[request.client_msg_id] = payload
            reply = self._map(payload)
            reply.http_ms = http_ms
            reply.ai_ms = payload.get("latencyMs")
            reply.latency_ms = http_ms
            return reply
        except IntegrationApiError as exc:
            timeout = exc.status == 504 or "timed out" in str(exc).lower()
            return ProviderReply(status=ReplyStatus.TIMEOUT if timeout else ReplyStatus.ERROR,
                                 trace_id=exc.trace_id, delivery_state="UNKNOWN", error=str(exc))

    @staticmethod
    def _map(payload: dict[str, Any]) -> ProviderReply:
        action = payload.get("action")
        delivery = payload.get("deliveryState")
        if payload.get("generationStatus") == "FAILED":
            status = ReplyStatus.ERROR
        elif delivery == "UNKNOWN":
            status = ReplyStatus.UNKNOWN
        elif delivery == "SUPPRESSED" or action in ("SILENT", "REFUSE", "STOP", "HANDOFF"):
            status = {
                "HANDOFF": ReplyStatus.HANDOFF,
                "SILENT": ReplyStatus.SILENT,
                "REFUSE": ReplyStatus.REFUSED,
                "STOP": ReplyStatus.STOPPED,
            }.get(action, ReplyStatus.SILENT)
        else:
            status = ReplyStatus.OK
        assistant = payload.get("assistantMessageId")
        return ProviderReply(
            status=status,
            action=action,
            content=payload.get("content"),
            trace_id=payload.get("traceId"),
            user_message={"id": payload.get("userMessageId")},
            assistant_message={"id": assistant, "content": payload.get("content"), "action": action} if assistant else None,
            delivery_state=delivery,
            error=payload.get("errorCode"),
            user_id=payload.get("userId"),
            conversation_id=payload.get("conversationId"),
        )
