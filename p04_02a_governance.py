#!/usr/bin/env python3
"""P04-02A: per-conversation debounce, aggregation and concurrency gate.

This module is deterministic: callers provide the clock and drive due()/complete().
It does not run a background worker and never sends to Facebook.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

import p03_02b_standardize as p
from p03_03a_store import EventStore


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


@dataclass
class DebounceConfig:
    silence_seconds: float = 3.0
    max_wait_seconds: float = 10.0
    max_batch: int = 5


@dataclass
class Batch:
    batch_id: str
    account_key: str
    conversation_key: str
    events: list[p.MessageEvent]
    version: int
    client_message_id: str
    content: str
    created_at: float
    first_pending_at: float | None = None
    last_pending_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "account_key": self.account_key,
            "conversation_key": self.conversation_key,
            "event_ids": [e.event_id for e in self.events],
            "client_message_id": self.client_message_id,
            "content": self.content,
            "version": self.version,
            "created_at": self.created_at,
        }


@dataclass
class AddResult:
    accepted: bool
    reason: str


@dataclass
class CompletionResult:
    batch_id: str
    state: str
    output_allowed: bool
    reason: str | None
    reply_text: str | None = None


@dataclass
class _ConversationState:
    account_key: str
    conversation_key: str
    pending: list[p.MessageEvent] = field(default_factory=list)
    first_at: float | None = None
    last_at: float | None = None
    version: int = 0
    generating: bool = False
    stopped: bool = False
    stop_reason: str | None = None


def _event_from_dict(data: dict[str, Any]) -> p.MessageEvent:
    return p.MessageEvent(
        schema_version=data["schema_version"],
        event_id=data["event_id"],
        platform=data["platform"],
        source=data["source"],
        account_key=data["account_key"],
        conversation_key=data["conversation_key"],
        source_message_id=data.get("source_message_id"),
        client_message_id=data["client_message_id"],
        direction=data["direction"],
        message_type=data["message_type"],
        content=data["content"],
        sender=data.get("sender") or {},
        occurred_at=data.get("occurred_at"),
        page_time_text=data.get("page_time_text"),
        observed_at=data.get("observed_at"),
        received_at=data.get("received_at") or _now(),
        identity_confidence=data.get("identity_confidence") or "low",
        dedupe=data.get("dedupe") or {},
        eligible_for_ai=bool(data.get("eligible_for_ai")),
        eligibility_scope=data.get("eligibility_scope") or "none",
        trace_id=data.get("trace_id") or "",
        raw_ref=data.get("raw_ref") or {},
    )


class GovernanceStore:
    """Pending/batch tables in the same SQLite database as EventStore."""

    def __init__(self, store: EventStore):
        self.db = store.db
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS gov_pending (
              event_id TEXT PRIMARY KEY,
              account_key TEXT NOT NULL,
              conversation_key TEXT NOT NULL,
              seq INTEGER NOT NULL,
              event_json TEXT NOT NULL,
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS gov_batch (
              batch_id TEXT PRIMARY KEY,
              account_key TEXT NOT NULL,
              conversation_key TEXT NOT NULL,
              event_ids_json TEXT NOT NULL,
              content TEXT NOT NULL,
              state TEXT NOT NULL,
              result_json TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            """
        )
        self.db.commit()

    def save_pending(self, event: p.MessageEvent, seq: int) -> None:
        self.db.execute(
            """INSERT OR REPLACE INTO gov_pending(event_id,account_key,conversation_key,seq,event_json,created_at)
               VALUES(?,?,?,?,?,?)""",
            (event.event_id, event.account_key, event.conversation_key, seq, json.dumps(event.to_dict(), ensure_ascii=False), _now()),
        )
        self.db.commit()

    def delete_pending(self, event_ids: list[str]) -> None:
        if not event_ids:
            return
        placeholders = ",".join("?" for _ in event_ids)
        self.db.execute(f"DELETE FROM gov_pending WHERE event_id IN ({placeholders})", event_ids)
        self.db.commit()

    def load_pending(self, account_key: str, conversation_key: str) -> list[tuple[int, p.MessageEvent]]:
        rows = self.db.execute(
            "SELECT seq, event_json FROM gov_pending WHERE account_key=? AND conversation_key=? ORDER BY seq",
            (account_key, conversation_key),
        ).fetchall()
        return [(int(row["seq"]), _event_from_dict(json.loads(row["event_json"]))) for row in rows]

    def save_batch(self, batch: Batch, state: str = "RUNNING", result: dict | None = None) -> None:
        self.db.execute(
            """INSERT OR REPLACE INTO gov_batch(batch_id,account_key,conversation_key,event_ids_json,content,state,result_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                batch.batch_id,
                batch.account_key,
                batch.conversation_key,
                json.dumps([e.event_id for e in batch.events]),
                batch.content,
                state,
                json.dumps(result, ensure_ascii=False) if result else None,
                _now(),
                _now(),
            ),
        )
        self.db.commit()

    def update_batch(self, batch_id: str, state: str, result: dict | None = None) -> None:
        self.db.execute(
            "UPDATE gov_batch SET state=?, result_json=?, updated_at=? WHERE batch_id=?",
            (state, json.dumps(result, ensure_ascii=False) if result else None, _now(), batch_id),
        )
        self.db.commit()

    def mark_running_unknown(self) -> int:
        cursor = self.db.execute(
            "UPDATE gov_batch SET state='UNKNOWN', updated_at=? WHERE state='RUNNING'",
            (_now(),),
        )
        self.db.commit()
        return cursor.rowcount

    def get_batch_state(self, batch_id: str) -> str | None:
        row = self.db.execute("SELECT state FROM gov_batch WHERE batch_id=?", (batch_id,)).fetchone()
        return str(row["state"]) if row else None

    def completed_event_ids(self) -> set[str]:
        rows = self.db.execute(
            "SELECT event_ids_json FROM gov_batch WHERE state IN ('DONE','STALE')"
        ).fetchall()
        completed: set[str] = set()
        for row in rows:
            try:
                completed.update(json.loads(row["event_ids_json"]))
            except Exception:
                continue
        return completed


class ConversationGovernor:
    def __init__(self, config: DebounceConfig | None = None, store: GovernanceStore | None = None, clock: Callable[[], float] | None = None):
        self.config = config or DebounceConfig()
        self.store = store
        self.clock = clock or time.monotonic
        self.states: dict[tuple[str, str], _ConversationState] = {}
        self.completed_event_ids: set[str] = set()

    @staticmethod
    def _key(account_key: str, conversation_key: str) -> tuple[str, str]:
        return (account_key, conversation_key)

    def _state(self, account_key: str, conversation_key: str) -> _ConversationState:
        key = self._key(account_key, conversation_key)
        if key not in self.states:
            self.states[key] = _ConversationState(account_key, conversation_key)
        return self.states[key]

    def add(self, event: p.MessageEvent, now: float | None = None) -> AddResult:
        if not event.eligible_for_ai:
            return AddResult(False, "not_eligible")
        state = self._state(event.account_key, event.conversation_key)
        if state.stopped:
            return AddResult(False, "stopped")
        if event.event_id in self.completed_event_ids or any(x.event_id == event.event_id for x in state.pending):
            return AddResult(False, "duplicate")
        timestamp = self.clock() if now is None else now
        state.pending.append(event)
        state.version += 1
        if state.first_at is None:
            state.first_at = timestamp
        state.last_at = timestamp
        if self.store:
            self.store.save_pending(event, state.version)
        return AddResult(True, "pending")

    def due(self, now: float | None = None) -> list[Batch]:
        timestamp = self.clock() if now is None else now
        batches: list[Batch] = []
        for state in self.states.values():
            if state.stopped or state.generating or not state.pending:
                continue
            first = state.first_at if state.first_at is not None else timestamp
            last = state.last_at if state.last_at is not None else timestamp
            if (
                len(state.pending) >= self.config.max_batch
                or timestamp - last >= self.config.silence_seconds
                or timestamp - first >= self.config.max_wait_seconds
            ):
                selected = state.pending[: self.config.max_batch]
                first_pending_at = state.first_at
                last_pending_at = state.last_at
                state.pending = state.pending[self.config.max_batch :]
                if state.pending:
                    state.first_at = timestamp
                else:
                    state.first_at = None
                state.generating = True
                batch = Batch(
                    batch_id=f"batch_{uuid.uuid4().hex}",
                    account_key=state.account_key,
                    conversation_key=state.conversation_key,
                    events=selected,
                    version=state.version,
                    client_message_id=f"cmid_batch_{uuid.uuid4().hex}",
                    content="\n".join(e.content for e in selected),
                    created_at=timestamp,
                    first_pending_at=first_pending_at,
                    last_pending_at=last_pending_at,
                )
                if self.store:
                    self.store.delete_pending([e.event_id for e in selected])
                    self.store.save_batch(batch, "RUNNING")
                batches.append(batch)
        return batches

    def to_ai_request(self, batch: Batch, identities: p.IdentityMap) -> p.AIRequest:
        if not batch.events:
            raise ValueError("empty batch")
        first_event = batch.events[0]
        first = p.to_ai_request(first_event, identities)
        return p.AIRequest(
            user_id=first.user_id,
            conversation_id=first.conversation_id,
            client_msg_id=batch.client_message_id,
            content=batch.content,
            trace_id=first.trace_id,
            account_key=first_event.account_key,
            thread_key=first_event.conversation_key,
            external_user_id=first_event.sender.get("id"),
            batch_id=batch.batch_id,
            event_ids=[e.event_id for e in batch.events],
        )

    def complete(self, batch: Batch, reply_text: str | None, action: str | None = None) -> CompletionResult:
        state = self._state(batch.account_key, batch.conversation_key)
        stale_reason = None
        if state.stopped:
            stale_reason = "stopped"
        elif state.version != batch.version:
            stale_reason = "superseded_by_new_message"
        state.generating = False
        if stale_reason:
            result = CompletionResult(batch.batch_id, "STALE", False, stale_reason, None)
            if self.store:
                self.store.update_batch(batch.batch_id, "STALE", result.__dict__)
            return result
        self.completed_event_ids.update(e.event_id for e in batch.events)
        result = CompletionResult(batch.batch_id, "DONE", True, None, reply_text)
        if self.store:
            self.store.update_batch(batch.batch_id, "DONE", result.__dict__)
        return result

    def stop(self, account_key: str, conversation_key: str, reason: str = "user_stop") -> None:
        state = self._state(account_key, conversation_key)
        state.stopped = True
        state.stop_reason = reason
        pending_ids = [e.event_id for e in state.pending]
        state.pending.clear()
        state.first_at = None
        state.last_at = None
        if self.store:
            # Queued events are cancelled; in-flight persists until complete().
            self.store.delete_pending(pending_ids)

    def resume(self, account_key: str, conversation_key: str) -> None:
        state = self._state(account_key, conversation_key)
        state.stopped = False
        state.stop_reason = None

    def restore(self) -> int:
        if not self.store:
            return 0
        loaded = 0
        # An in-flight batch has already been submitted (or may have been).
        # Do not auto-retry it: mark UNKNOWN for manual reconciliation.
        self.store.mark_running_unknown()
        self.completed_event_ids.update(self.store.completed_event_ids())
        keys = self.store.db.execute("SELECT DISTINCT account_key, conversation_key FROM gov_pending").fetchall()
        for row in keys:
            state = self._state(row["account_key"], row["conversation_key"])
            pending = self.store.load_pending(row["account_key"], row["conversation_key"])
            if pending:
                state.pending = [event for _, event in pending]
                state.version = max(state.version, pending[-1][0])
                # A recovered pending event should be eligible for the next tick;
                # the caller still enforces the normal silence/max-wait rules.
                state.first_at = self.clock()
                state.last_at = self.clock()
                loaded += len(state.pending)
        return loaded
