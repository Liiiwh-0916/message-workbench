#!/usr/bin/env python3
"""P03-03A minimal SQLite identity/event persistence.

Only confirmed identity mappings and logical events are stored.  A DOM event
without a stable source key gets a local uncertain key and must not enter the
automatic reply flow.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

import p03_02b_standardize as p


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class EventStore:
    def __init__(self, path: str | Path = "runtime/p03_03a.sqlite3"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self._init()

    def _init(self) -> None:
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS identity (
              kind TEXT NOT NULL,
              account_key TEXT NOT NULL,
              external_key TEXT NOT NULL,
              internal_id TEXT NOT NULL,
              confirmed INTEGER NOT NULL DEFAULT 1,
              created_at TEXT NOT NULL,
              PRIMARY KEY (kind, account_key, external_key)
            );
            CREATE TABLE IF NOT EXISTS event (
              event_key TEXT PRIMARY KEY,
              event_id TEXT NOT NULL UNIQUE,
              client_message_id TEXT NOT NULL,
              event_json TEXT NOT NULL,
              state TEXT NOT NULL,
              result_json TEXT,
              uncertain INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            """
        )
        self.db.commit()

    def bind_identity(self, kind: str, account_key: str, external_key: str, internal_id: str) -> None:
        self.db.execute(
            """INSERT INTO identity(kind,account_key,external_key,internal_id,confirmed,created_at)
               VALUES(?,?,?,?,1,?)
               ON CONFLICT(kind,account_key,external_key)
               DO UPDATE SET internal_id=excluded.internal_id, confirmed=1""",
            (kind, account_key, external_key, internal_id, _now()),
        )
        self.db.commit()

    def resolve_identity(self, kind: str, account_key: str, external_key: str) -> str:
        row = self.db.execute(
            "SELECT internal_id FROM identity WHERE kind=? AND account_key=? AND external_key=? AND confirmed=1",
            (kind, account_key, external_key),
        ).fetchone()
        if not row:
            raise p.IdentityError(f"{kind} identity is not explicitly mapped")
        return str(row["internal_id"])

    def identity_map(self, account_key: str) -> p.IdentityMap:
        identities = p.IdentityMap()
        for row in self.db.execute("SELECT kind, external_key, internal_id FROM identity WHERE account_key=? AND confirmed=1", (account_key,)):
            kind = row["kind"]
            external = row["external_key"]
            internal = str(row["internal_id"])
            if kind == "account":
                identities.bind_account(account_key, internal)
            elif kind == "conversation":
                identities.bind_conversation(account_key, external, internal)
            elif kind == "user":
                identities.bind_user(account_key, external, internal)
        return identities

    @staticmethod
    def _event_key(raw: p.RawMessage) -> str:
        if raw.source_message_id:
            return f"source|{raw.source}|{raw.account_key}|{raw.source_message_id}"
        if raw.test_message_key:
            return f"test|{raw.source}|{raw.account_key}|{raw.test_message_key}"
        # No stable source key: a DOM observation gets a local, non-global key.
        digest = hashlib.sha256(
            f"{raw.source}|{raw.account_key}|{raw.conversation_key}|{raw.content}|{raw.direction}|{raw.page_time_text}".encode()
        ).hexdigest()
        return f"dom-observation|{digest}|{time.time_ns()}"

    def get_or_create_event(self, raw: p.RawMessage) -> p.MessageEvent:
        key = self._event_key(raw)
        row = self.db.execute("SELECT event_json FROM event WHERE event_key=?", (key,)).fetchone()
        if row:
            return self._from_json(row["event_json"])
        event = p.EventRegistry().normalize(raw)
        self.db.execute(
            """INSERT INTO event(event_key,event_id,client_message_id,event_json,state,uncertain,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            (
                key,
                event.event_id,
                event.client_message_id,
                json.dumps(event.to_dict(), ensure_ascii=False),
                "RECEIVED",
                1 if event.dedupe["uncertain"] else 0,
                _now(),
                _now(),
            ),
        )
        self.db.commit()
        return event

    def get_event_by_id(self, event_id: str) -> p.MessageEvent | None:
        row = self.db.execute("SELECT event_json FROM event WHERE event_id=?", (event_id,)).fetchone()
        return self._from_json(row["event_json"]) if row else None

    @staticmethod
    def _from_json(text: str) -> p.MessageEvent:
        data = json.loads(text)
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

    def mark_state(self, event_id: str, state: str) -> None:
        self.db.execute("UPDATE event SET state=?, updated_at=? WHERE event_id=?", (state, _now(), event_id))
        self.db.commit()

    def save_result(self, event_id: str, state: str, result: dict[str, Any]) -> None:
        self.db.execute(
            "UPDATE event SET state=?, result_json=?, updated_at=? WHERE event_id=?",
            (state, json.dumps(result, ensure_ascii=False), _now(), event_id),
        )
        self.db.commit()

    def get_state(self, event_id: str) -> str | None:
        row = self.db.execute("SELECT state FROM event WHERE event_id=?", (event_id,)).fetchone()
        return str(row["state"]) if row else None

    def get_result(self, event_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT result_json FROM event WHERE event_id=?", (event_id,)).fetchone()
        if not row or not row["result_json"]:
            return None
        return json.loads(row["result_json"])

    def close(self) -> None:
        self.db.close()
