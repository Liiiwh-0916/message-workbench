#!/usr/bin/env python3
"""P02-01: read a Chrome/Firefox HAR and extract WebSocket frames.

The HAR's `_webSocketMessages[*].data` is Base64.  This module verifies strict
Base64 decoding, records failures, and writes only a desensitised frame index:
no payload bytes, no query strings, no cookies/tokens.

Usage:
    python3 har_reader.py --har /path/to/file.har --out output --write-index
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import os
import statistics
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

DEFAULT_HAR = "/Users/apple/Downloads/www.facebook.com.har"


@dataclass
class Frame:
    frame_id: str
    connection_id: str
    host: str
    path: str
    direction: str
    time: float | None
    opcode: int | None
    raw_len: int
    sha256: str
    decode_ok: bool
    decode_error: str | None = None
    data_b64_length: int = 0
    event_kind: str = "unknown"
    payload: bytes = field(default=b"", repr=False)

    def safe_dict(self) -> dict[str, Any]:
        return {
            "frame_id": self.frame_id,
            "connection_id": self.connection_id,
            "host": self.host,
            "path": self.path,
            "direction": self.direction,
            "time": self.time,
            "time_iso": iso_utc(self.time) if self.time is not None else None,
            "opcode": self.opcode,
            "raw_len": self.raw_len,
            "sha256": self.sha256,
            "decode_ok": self.decode_ok,
            "decode_error": self.decode_error,
        }


@dataclass
class Connection:
    connection_id: str
    host: str
    path: str
    safe_url: str
    started_at: str | None
    har_time_ms: float | None
    frames: list[Frame] = field(default_factory=list)


@dataclass
class HarData:
    path: str
    sha256: str
    size_bytes: int
    har_version: str | None
    creator: dict[str, Any] | None
    connections: list[Connection]
    anomalies: list[str]
    audit: dict[str, Any] = field(default_factory=dict)

    @property
    def frames(self) -> list[Frame]:
        return [frame for conn in self.connections for frame in conn.frames]


def iso_utc(epoch_seconds: float | None) -> str | None:
    if epoch_seconds is None:
        return None
    try:
        return datetime.fromtimestamp(epoch_seconds, tz=timezone.utc).isoformat()
    except Exception:
        return None


def percentile(values: list[int], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(fraction * len(ordered)) - 1))
    return float(ordered[index])


def safe_url_parts(url: str) -> tuple[str, str, str]:
    """Return host, path, and a query-free URL.  Never emit query/fragment."""
    try:
        parts = urlsplit(url)
    except Exception:
        return "", "/", ""
    host = parts.hostname or ""
    path = parts.path or "/"
    return host, path, f"{parts.scheme}://{host}{path}"




def audit_document(document: dict[str, Any]) -> dict[str, Any]:
    """Audit every log.entry before any WebSocket filtering.

    This is the P02-03A check: HTTP entries, WebSocket entries and message
    kinds are counted separately.  No URL query or body content is emitted.
    """
    entries = (document.get("log") or {}).get("entries") or []
    ws_entries: list[dict[str, Any]] = []
    http_entries: list[dict[str, Any]] = []
    resource_types: dict[str, int] = {}
    http_methods: dict[str, int] = {}
    http_statuses: dict[str, int] = {}
    started: list[datetime] = []
    ws_times: list[float] = []
    event_kinds = {
        "binary": 0,
        "text": 0,
        "connection_error": 0,
        "data_decode_failure": 0,
        "other": 0,
    }
    graphql_posts = 0
    graphql_posts_with_body = 0
    marker_names = ("TEST-001", "TEST-002", "TEST-")
    marker_counts = {name: {"entries": 0, "occurrences": 0} for name in marker_names}

    def scan_text(text: Any) -> None:
        if not isinstance(text, str):
            return
        for name in marker_names:
            count = text.count(name)
            if count:
                marker_counts[name]["occurrences"] += count
                marker_counts[name]["entries"] += 1

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        resource_type = str(entry.get("_resourceType", ""))
        resource_types[resource_type] = resource_types.get(resource_type, 0) + 1
        started_value = entry.get("startedDateTime")
        if started_value:
            try:
                started.append(datetime.fromisoformat(str(started_value).replace("Z", "+00:00")))
            except Exception:
                pass
        messages = entry.get("_webSocketMessages")
        if messages is not None:
            ws_entries.append(entry)
            for message in messages:
                time_value = message.get("time")
                if isinstance(time_value, (int, float)):
                    ws_times.append(float(time_value))
                opcode = message.get("opcode")
                direction = message.get("type")
                data = message.get("data")
                decoded = False
                if isinstance(data, str):
                    try:
                        base64.b64decode(data, validate=True)
                        decoded = True
                    except Exception:
                        decoded = False
                if opcode == -1 or direction not in ("send", "receive"):
                    event_kinds["connection_error"] += 1
                elif opcode == 2 and decoded:
                    event_kinds["binary"] += 1
                elif opcode == 1 and decoded:
                    event_kinds["text"] += 1
                elif opcode in (1, 2) and not decoded:
                    event_kinds["data_decode_failure"] += 1
                else:
                    event_kinds["other"] += 1
        else:
            http_entries.append(entry)
            request = entry.get("request") or {}
            response = entry.get("response") or {}
            method = str(request.get("method", ""))
            status = response.get("status")
            http_methods[method] = http_methods.get(method, 0) + 1
            http_statuses[str(status)] = http_statuses.get(str(status), 0) + 1
            url = str(request.get("url", ""))
            if "/api/graphql" in url and method == "POST":
                graphql_posts += 1
                post_data = (request.get("postData") or {}).get("text")
                if post_data:
                    graphql_posts_with_body += 1
            scan_text((request.get("postData") or {}).get("text"))
            content = response.get("content") or {}
            content_text = content.get("text")
            if content.get("encoding") == "base64" and isinstance(content_text, str):
                try:
                    content_text = base64.b64decode(content_text).decode("utf-8", "ignore")
                except Exception:
                    content_text = None
            scan_text(content_text)
            for param in (request.get("postData") or {}).get("params") or []:
                if isinstance(param, dict):
                    scan_text(param.get("value"))

    return {
        "entries_total": len(entries),
        "http_entries": len(http_entries),
        "websocket_connections": len(ws_entries),
        "entries_with_websocket_messages": len(ws_entries),
        "resource_types": resource_types,
        "http_methods": http_methods,
        "http_statuses": http_statuses,
        "graphql_posts": graphql_posts,
        "graphql_posts_with_body": graphql_posts_with_body,
        "ws_event_kinds": event_kinds,
        "earliest_started_at": min(started).isoformat() if started else None,
        "latest_started_at": max(started).isoformat() if started else None,
        "earliest_ws_message_time": iso_utc(min(ws_times)) if ws_times else None,
        "latest_ws_message_time": iso_utc(max(ws_times)) if ws_times else None,
        "markers": marker_counts,
    }

def read_har(path: str | Path) -> HarData:
    path = str(path)
    with open(path, "rb") as handle:
        raw = handle.read()
    file_hash = hashlib.sha256(raw).hexdigest()
    try:
        document = json.loads(raw)
    except Exception as exc:
        raise SystemExit(f"cannot parse HAR as JSON: {exc}") from exc

    log = document.get("log")
    if not isinstance(log, dict):
        raise SystemExit("HAR has no log object")
    entries = log.get("entries")
    if not isinstance(entries, list):
        raise SystemExit("HAR has no log.entries array")

    connections: list[Connection] = []
    anomalies: list[str] = []
    frame_counter = 0

    for entry_index, entry in enumerate(entries):
        messages = entry.get("_webSocketMessages")
        if messages is None:
            continue
        if not isinstance(messages, list):
            anomalies.append(f"entry {entry_index}: _webSocketMessages is not a list")
            continue

        request = entry.get("request") or {}
        host, url_path, safe_url = safe_url_parts(str(request.get("url", "")))
        connection_id = f"C{len(connections)}"
        connection = Connection(
            connection_id=connection_id,
            host=host,
            path=url_path,
            safe_url=safe_url,
            started_at=entry.get("startedDateTime"),
            har_time_ms=entry.get("time"),
        )

        for message_index, message in enumerate(messages):
            frame_counter += 1
            frame_id = f"F{frame_counter:06d}"
            direction = str(message.get("type", "unknown"))
            opcode_raw = message.get("opcode")
            opcode = int(opcode_raw) if isinstance(opcode_raw, (int, float)) else None
            time_raw = message.get("time")
            time_value = float(time_raw) if isinstance(time_raw, (int, float)) else None
            data_text = message.get("data")

            if direction not in ("send", "receive"):
                anomalies.append(f"{connection_id} message {message_index}: direction={direction!r}")
            if opcode is None:
                anomalies.append(f"{connection_id} message {message_index}: missing opcode")
            if time_value is None:
                anomalies.append(f"{connection_id} message {message_index}: missing time")

            decode_ok = False
            decode_error: str | None = None
            payload = b""
            data_length = len(data_text) if isinstance(data_text, str) else 0

            if isinstance(data_text, str):
                try:
                    payload = base64.b64decode(data_text, validate=True)
                    decode_ok = True
                except Exception as exc:
                    decode_error = f"invalid Base64: {exc}"
                    anomalies.append(f"{connection_id} message {message_index}: {decode_error}")
            else:
                decode_error = "data is not a string"
                anomalies.append(f"{connection_id} message {message_index}: {decode_error}")

            if opcode == -1 or direction not in ("send", "receive"):
                event_kind = "connection_error"
            elif opcode == 2 and decode_ok:
                event_kind = "binary"
            elif opcode == 1 and decode_ok:
                event_kind = "text"
            elif opcode in (1, 2) and not decode_ok:
                event_kind = "data_decode_failure"
            else:
                event_kind = "other"

            connection.frames.append(
                Frame(
                    frame_id=frame_id,
                    connection_id=connection_id,
                    host=host,
                    path=url_path,
                    direction=direction,
                    time=time_value,
                    opcode=opcode,
                    raw_len=len(payload),
                    sha256=hashlib.sha256(payload).hexdigest(),
                    decode_ok=decode_ok,
                    decode_error=decode_error,
                    data_b64_length=data_length,
                    event_kind=event_kind,
                    payload=payload,
                )
            )

        connections.append(connection)

    audit = audit_document(document)
    audit["raw_har_marker_counts"] = {
        name: raw.count(name.encode("utf-8")) for name in ("TEST-001", "TEST-002", "TEST-")
    }
    audit["file_mtime"] = datetime.fromtimestamp(
        os.path.getmtime(path), tz=timezone.utc
    ).isoformat()
    return HarData(
        path=path,
        sha256=file_hash,
        size_bytes=len(raw),
        har_version=log.get("version"),
        creator=log.get("creator"),
        connections=connections,
        anomalies=anomalies,
        audit=audit,
    )


def summarize_extraction(data: HarData) -> dict[str, Any]:
    all_frames = data.frames
    lengths = [frame.raw_len for frame in all_frames]
    direction_counts: dict[str, int] = {}
    opcode_counts: dict[str, int] = {}
    event_kind_counts: dict[str, int] = {}
    for frame in all_frames:
        direction_counts[frame.direction] = direction_counts.get(frame.direction, 0) + 1
        opcode_key = str(frame.opcode)
        opcode_counts[opcode_key] = opcode_counts.get(opcode_key, 0) + 1
        event_kind_counts[frame.event_kind] = event_kind_counts.get(frame.event_kind, 0) + 1

    connection_rows = []
    for conn in data.connections:
        conn_lengths = [frame.raw_len for frame in conn.frames]
        conn_directions: dict[str, int] = {}
        conn_opcodes: dict[str, int] = {}
        conn_kinds: dict[str, int] = {}
        for frame in conn.frames:
            conn_directions[frame.direction] = conn_directions.get(frame.direction, 0) + 1
            conn_opcodes[str(frame.opcode)] = conn_opcodes.get(str(frame.opcode), 0) + 1
            conn_kinds[frame.event_kind] = conn_kinds.get(frame.event_kind, 0) + 1
        member_times = [frame.time for frame in conn.frames if frame.time is not None]
        connection_rows.append(
            {
                "connection_id": conn.connection_id,
                "host": conn.host,
                "path": conn.path,
                "safe_url": conn.safe_url,
                "started_at": conn.started_at,
                "frames": len(conn.frames),
                "send": conn_directions.get("send", 0),
                "receive": conn_directions.get("receive", 0),
                "bytes": sum(conn_lengths),
                "min_len": min(conn_lengths) if conn_lengths else None,
                "max_len": max(conn_lengths) if conn_lengths else None,
                "median_len": statistics.median(conn_lengths) if conn_lengths else None,
                "p95_len": percentile(conn_lengths, 0.95),
                "first_time": min(member_times) if member_times else None,
                "last_time": max(member_times) if member_times else None,
                "duration_s": (max(member_times) - min(member_times)) if len(member_times) > 1 else None,
                "opcodes": conn_opcodes,
                "event_kinds": conn_kinds,
                "data_decode_failures": sum(
                    1 for frame in conn.frames if frame.event_kind == "data_decode_failure"
                ),
                "connection_errors": sum(
                    1 for frame in conn.frames if frame.event_kind == "connection_error"
                ),
                "empty_payloads": sum(
                    1 for frame in conn.frames if frame.decode_ok and frame.raw_len == 0
                ),
            }
        )

    return {
        "schema_version": "p02-1",
        "input": {
            "basename": os.path.basename(data.path),
            "sha256": data.sha256,
            "size_bytes": data.size_bytes,
        },
        "har": {
            "version": data.har_version,
            "creator": data.creator,
        },
        "extraction": {
            "connections": len(data.connections),
            "frames": len(all_frames),
            "send": direction_counts.get("send", 0),
            "receive": direction_counts.get("receive", 0),
            "directions": direction_counts,
            "opcodes": opcode_counts,
            "decoded_bytes": sum(lengths),
            "min_len": min(lengths) if lengths else None,
            "max_len": max(lengths) if lengths else None,
            "median_len": statistics.median(lengths) if lengths else None,
            "p95_len": percentile(lengths, 0.95),
            "event_kinds": event_kind_counts,
            "binary_events": event_kind_counts.get("binary", 0),
            "text_events": event_kind_counts.get("text", 0),
            "connection_errors": event_kind_counts.get("connection_error", 0),
            "data_decode_failures": event_kind_counts.get("data_decode_failure", 0),
            "other_events": event_kind_counts.get("other", 0),
            "decode_failures": event_kind_counts.get("data_decode_failure", 0),
            "empty_payloads": sum(
                1 for frame in all_frames if frame.decode_ok and frame.raw_len == 0
            ),
            "anomalies": data.anomalies,
        },
        "connections": connection_rows,
        "raw_entry_audit": data.audit,
    }


def write_frame_index(data: HarData, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for frame in data.frames:
            handle.write(json.dumps(frame.safe_dict(), ensure_ascii=False, sort_keys=True) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P02-01 HAR WebSocket extraction")
    parser.add_argument("--har", default=DEFAULT_HAR, help="input HAR path")
    parser.add_argument("--out", default="output", help="output directory")
    parser.add_argument("--write-index", action="store_true", help="write frame_index.jsonl")
    args = parser.parse_args(argv)

    data = read_har(args.har)
    summary = summarize_extraction(data)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if args.write_index:
        write_frame_index(data, out_dir / "frame_index.jsonl")

    print(json.dumps(summary["extraction"], ensure_ascii=False, indent=2))
    # A non-Base64 error record is an observed anomaly, not a fatal reader
    # failure: it is still counted and indexed.  The caller decides whether to
    # accept the capture.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
