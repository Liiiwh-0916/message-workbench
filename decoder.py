#!/usr/bin/env python3
"""Public-format probes for the offline Facebook HAR experiment.

This module deliberately does NOT contain a schema for any private Facebook
protocol.  It only verifies structures that are publicly specified or that can
be checked from the bytes themselves:

* strict Base64
* JSON (including the observed "JSON at offset 2" form)
* UTF-8 text
* gzip / zlib
* MQTT 3.1 fixed header / remaining-length framing
* a conservative Thrift Binary structural probe
* a conservative protobuf wire-format probe

A successful probe is evidence of a *shape*, not proof of business meaning.
"""

from __future__ import annotations

import base64
import gzip
import json
import math
import struct
import zlib
from typing import Any


class DecodeError(ValueError):
    """Raised when a public-format probe cannot decode its input."""


# ---------------------------------------------------------------------------
# Base64 / JSON
# ---------------------------------------------------------------------------


def b64decode_strict(text: str) -> bytes:
    """Decode standard Base64 with validation; no silent whitespace repair."""
    if not isinstance(text, str):
        raise DecodeError("Base64 input is not a string")
    try:
        return base64.b64decode(text, validate=True)
    except Exception as exc:  # binascii.Error, ValueError
        raise DecodeError(f"invalid Base64: {exc}") from exc


def try_json_bytes(data: bytes, offsets: tuple[int, ...] = (0, 1, 2, 3, 4)):
    """Return (offset, parsed object) for the first JSON object/array found.

    JSON scalars are intentionally ignored: an isolated digit or quote in
    binary data would otherwise be reported as "JSON".
    """
    for offset in offsets:
        if offset >= len(data):
            continue
        if data[offset : offset + 1] not in (b"{", b"["):
            continue
        try:
            text = data[offset:].decode("utf-8")
            value = json.loads(text)
        except Exception:
            continue
        if isinstance(value, (dict, list)):
            return offset, value
    return None, None


def json_shape(value: Any) -> dict[str, Any]:
    """Describe only keys/types/lengths; never include field values."""
    if isinstance(value, dict):
        fields = sorted((str(key), type(val).__name__) for key, val in value.items())
        return {
            "type": "object",
            "keys": [key for key, _ in fields],
            "fields": fields,
        }
    if isinstance(value, list):
        item_types = sorted({type(item).__name__ for item in value})
        return {"type": "array", "length": len(value), "item_types": item_types}
    return {"type": type(value).__name__}


def shape_signature(shape: dict[str, Any]) -> str:
    """Compact stable signature for aggregation."""
    if shape.get("type") == "object":
        return "object{" + ",".join(f"{key}:{typ}" for key, typ in shape["fields"]) + "}"
    if shape.get("type") == "array":
        return f"array[{shape.get('length')}]({','.join(shape.get('item_types', []))})"
    return str(shape.get("type"))


def nested_payload_shape(value: Any) -> dict[str, Any]:
    """Describe a JSON envelope's `payload` field without exposing its value."""
    if not isinstance(value, dict):
        return {"present": False}
    payload = value.get("payload")
    if not isinstance(payload, str):
        return {"present": payload is not None, "type": type(payload).__name__}

    text = payload.strip()
    if text[:1] in ("{", "["):
        try:
            nested = json.loads(text)
        except Exception:
            return {"present": True, "type": "string", "nested": "invalid-json"}
        return {
            "present": True,
            "type": "string",
            "nested": "json",
            "nested_type": type(nested).__name__,
            "nested_shape": shape_signature(json_shape(nested)),
        }

    try:
        raw = b64decode_strict(text)
    except DecodeError:
        return {"present": True, "type": "string", "nested": "other-string"}
    return {
        "present": True,
        "type": "string",
        "nested": "base64",
        "decoded_length": len(raw),
    }


# ---------------------------------------------------------------------------
# Text / compression
# ---------------------------------------------------------------------------


def is_probably_utf8_text(data: bytes) -> bool:
    if not data:
        return False
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    if not text:
        return False
    printable = sum(1 for ch in text if ch.isprintable() or ch in "\r\n\t")
    return printable / len(text) >= 0.95


def try_gzip(data: bytes) -> bool:
    if not data.startswith(b"\x1f\x8b"):
        return False
    try:
        gzip.decompress(data)
        return True
    except Exception:
        return False


def try_zlib(data: bytes) -> bool:
    if len(data) < 2 or data[0] != 0x78:
        return False
    try:
        zlib.decompress(data)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# MQTT 3.1 framing (public protocol)
# ---------------------------------------------------------------------------

_MQTT_NAMES = {
    1: "CONNECT",
    2: "CONNACK",
    3: "PUBLISH",
    4: "PUBACK",
    5: "PUBREC",
    6: "PUBREL",
    7: "PUBCOMP",
    8: "SUBSCRIBE",
    9: "SUBACK",
    10: "UNSUBSCRIBE",
    11: "UNSUBACK",
    12: "PINGREQ",
    13: "PINGRESP",
    14: "DISCONNECT",
}


def parse_mqtt_message(data: bytes) -> dict[str, Any]:
    """Parse one or more complete MQTT packets in a WebSocket message.

    Returns {"kind": "mqtt", "packets": [...]} or {"kind": "unparsed", ...}.
    Only the fixed header and remaining length are interpreted; payload
    contents are not decoded.
    """
    packets: list[dict[str, Any]] = []
    offset = 0
    try:
        while offset < len(data):
            if offset + 2 > len(data):
                raise DecodeError("truncated MQTT fixed header")
            first = data[offset]
            offset += 1
            multiplier = 1
            remaining = 0
            count = 0
            while True:
                if offset >= len(data):
                    raise DecodeError("truncated MQTT remaining length")
                byte = data[offset]
                offset += 1
                remaining += (byte & 0x7F) * multiplier
                multiplier *= 128
                count += 1
                if not (byte & 0x80):
                    break
                if count > 4:
                    raise DecodeError("MQTT remaining length too long")
            end = offset + remaining
            if end > len(data):
                raise DecodeError("truncated MQTT packet body")
            packet_type = first >> 4
            packets.append(
                {
                    "type": packet_type,
                    "type_name": _MQTT_NAMES.get(packet_type, f"TYPE_{packet_type}"),
                    "flags": first & 0x0F,
                    "remaining_length": remaining,
                    "total_length": 1 + count + remaining,
                }
            )
            offset = end
        if offset != len(data) or not packets:
            raise DecodeError("MQTT message did not end on a packet boundary")
        return {"kind": "mqtt", "packets": packets}
    except Exception as exc:
        return {"kind": "unparsed", "error": str(exc), "packets": packets}


# ---------------------------------------------------------------------------
# Observed Facebook gateway frame (NOT a public standard; shape verified only
# against this HAR and synthetic fixtures)
# ---------------------------------------------------------------------------


def parse_gateway_message(data: bytes) -> dict[str, Any]:
    """Parse the 6-byte gateway header observed in this HAR.

    Header (little-endian where noted):
        type:u8 | stream:u16le | payload_length:u16le | flags:u8
    then exactly payload_length bytes.

    Special cases verified in this HAR:
        length 1 and byte 0x09/0x0a  -> heartbeat
        length 3 and byte 0x0e       -> short control
    """
    if len(data) == 1 and data[0] in (0x09, 0x0A):
        return {"kind": "heartbeat", "value": f"0x{data[0]:02x}"}
    if len(data) == 3 and data[0] == 0x0E:
        return {"kind": "control_3b", "value": data.hex()}

    subframes: list[dict[str, Any]] = []
    offset = 0
    while offset < len(data):
        if len(data) - offset < 6:
            return {
                "kind": "unparsed",
                "error": "short gateway header",
                "offset": offset,
                "subframes": subframes,
            }
        frame_type = data[offset]
        stream = int.from_bytes(data[offset + 1 : offset + 3], "little")
        length = int.from_bytes(data[offset + 3 : offset + 5], "little")
        flags = data[offset + 5]
        end = offset + 6 + length
        if end > len(data):
            return {
                "kind": "unparsed",
                "error": "truncated gateway payload",
                "offset": offset,
                "subframes": subframes,
            }
        subframes.append(
            {
                "type": frame_type,
                "stream": stream,
                "length": length,
                "flags": flags,
                "payload": data[offset + 6 : end],
            }
        )
        offset = end

    if not subframes:
        return {"kind": "unparsed", "error": "empty gateway message", "subframes": []}
    return {"kind": "subframes", "subframes": subframes}


# ---------------------------------------------------------------------------
# Conservative Thrift Binary structural probe
# ---------------------------------------------------------------------------

_THRIFT_STOP = 0
_THRIFT_BOOL = 2
_THRIFT_BYTE = 3
_THRIFT_DOUBLE = 4
_THRIFT_I16 = 6
_THRIFT_I32 = 8
_THRIFT_I64 = 10
_THRIFT_STRING = 11
_THRIFT_STRUCT = 12
_THRIFT_MAP = 13
_THRIFT_SET = 14
_THRIFT_LIST = 15


class _ThriftProbe:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0
        self.fields = 0
        self.max_depth = 0
        self.strings: list[bytes] = []

    def _need(self, count: int) -> None:
        if count < 0 or self.pos + count > len(self.data):
            raise DecodeError("truncated Thrift value")

    def _u8(self) -> int:
        self._need(1)
        value = self.data[self.pos]
        self.pos += 1
        return value

    def _i16(self) -> int:
        self._need(2)
        value = int.from_bytes(self.data[self.pos : self.pos + 2], "big", signed=True)
        self.pos += 2
        return value

    def _i32(self) -> int:
        self._need(4)
        value = int.from_bytes(self.data[self.pos : self.pos + 4], "big", signed=True)
        self.pos += 4
        return value

    def _i64(self) -> int:
        self._need(8)
        value = int.from_bytes(self.data[self.pos : self.pos + 8], "big", signed=True)
        self.pos += 8
        return value

    def _double(self) -> float:
        self._need(8)
        value = struct.unpack(">d", self.data[self.pos : self.pos + 8])[0]
        self.pos += 8
        return value

    def _string(self) -> bytes:
        length = self._i32()
        if length < 0:
            raise DecodeError("negative Thrift string length")
        self._need(length)
        value = self.data[self.pos : self.pos + length]
        self.pos += length
        if len(value) <= 1_000_000:
            self.strings.append(value)
        return value

    def value(self, type_id: int, depth: int) -> Any:
        if depth > 8:
            raise DecodeError("Thrift nesting too deep")
        self.max_depth = max(self.max_depth, depth)
        if type_id == _THRIFT_BOOL:
            return bool(self._u8())
        if type_id == _THRIFT_BYTE:
            return self._u8()
        if type_id == _THRIFT_DOUBLE:
            return self._double()
        if type_id == _THRIFT_I16:
            return self._i16()
        if type_id == _THRIFT_I32:
            return self._i32()
        if type_id == _THRIFT_I64:
            return self._i64()
        if type_id == _THRIFT_STRING:
            return self._string()
        if type_id == _THRIFT_STRUCT:
            return self.struct(depth + 1)
        if type_id in (_THRIFT_LIST, _THRIFT_SET):
            element_type = self._u8()
            size = self._i32()
            if size < 0 or size > 100_000:
                raise DecodeError("invalid Thrift list/set size")
            return [self.value(element_type, depth + 1) for _ in range(size)]
        if type_id == _THRIFT_MAP:
            key_type = self._u8()
            value_type = self._u8()
            size = self._i32()
            if size < 0 or size > 100_000:
                raise DecodeError("invalid Thrift map size")
            return [
                (self.value(key_type, depth + 1), self.value(value_type, depth + 1))
                for _ in range(size)
            ]
        raise DecodeError(f"unsupported Thrift type {type_id}")

    def struct(self, depth: int) -> dict[int, tuple[int, Any]]:
        result: dict[int, tuple[int, Any]] = {}
        while True:
            type_id = self._u8()
            if type_id == _THRIFT_STOP:
                return result
            field_id = self._i16()
            result[field_id] = (type_id, self.value(type_id, depth))
            self.fields += 1
            if self.fields > 10_000:
                raise DecodeError("too many Thrift fields")


def thrift_strings(data: bytes) -> list[str]:
    """Extract STRING/BINARY field values from a syntactically valid Thrift struct.

    This is a test/diagnostic helper for public Thrift data, not a schema-aware
    business decoder.  Invalid UTF-8 is replaced, never raised.
    """
    try:
        probe = _ThriftProbe(data)
        probe.struct(0)
        if probe.pos != len(data):
            return []
        return [item.decode("utf-8", "replace") for item in probe.strings]
    except Exception:
        return []


def thrift_probe(data: bytes) -> dict[str, Any]:
    """Return a conservative Thrift Binary structural result.

    This verifies that a self-delimiting Thrift struct consumes the whole
    input.  It cannot recover field names or business meaning without a schema.
    """
    if not data:
        return {"ok": False, "reason": "empty"}
    try:
        probe = _ThriftProbe(data)
        probe.struct(0)
        if probe.pos != len(data):
            return {"ok": False, "reason": "trailing bytes", "consumed": probe.pos}
        if probe.fields == 0:
            return {"ok": False, "reason": "no fields"}
        return {
            "ok": True,
            "fields": probe.fields,
            "max_depth": probe.max_depth,
            "consumed": probe.pos,
        }
    except Exception as exc:
        return {"ok": False, "reason": str(exc)}


# ---------------------------------------------------------------------------
# Conservative protobuf wire-format probe
# ---------------------------------------------------------------------------


def _read_varint(data: bytes, offset: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while True:
        if offset >= len(data):
            raise DecodeError("truncated varint")
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return value, offset
        shift += 7
        if shift > 63:
            raise DecodeError("varint too long")


def protobuf_probe(data: bytes) -> dict[str, Any]:
    """Check whether bytes form a complete protobuf wire-format message.

    Protobuf has no magic number; random/control bytes can match.  Callers
    must treat a positive result as low-confidence, not as proof.
    """
    if len(data) < 8:
        return {"ok": False, "reason": "too short for a meaningful probe"}
    offset = 0
    fields = 0
    try:
        while offset < len(data):
            key, offset = _read_varint(data, offset)
            wire_type = key & 0x07
            field_number = key >> 3
            if field_number == 0:
                return {"ok": False, "reason": "field number 0"}
            if wire_type == 0:
                _, offset = _read_varint(data, offset)
            elif wire_type == 1:
                offset += 8
            elif wire_type == 2:
                length, offset = _read_varint(data, offset)
                offset += length
            elif wire_type == 5:
                offset += 4
            else:
                return {"ok": False, "reason": f"unsupported wire type {wire_type}"}
            if offset > len(data):
                return {"ok": False, "reason": "truncated field"}
            fields += 1
            if fields > 10_000:
                return {"ok": False, "reason": "too many fields"}
        if offset != len(data):
            return {"ok": False, "reason": "trailing bytes"}
        return {"ok": fields >= 2, "fields": fields, "confidence": "low"}
    except Exception as exc:
        return {"ok": False, "reason": str(exc)}


# ---------------------------------------------------------------------------
# Combined public-format probe
# ---------------------------------------------------------------------------


def detect_public_formats(data: bytes) -> dict[str, Any]:
    """Run all public-format probes and return a compact description."""
    json_offset, json_value = try_json_bytes(data)
    result: dict[str, Any] = {
        "length": len(data),
        "json": None,
        "utf8_text": is_probably_utf8_text(data),
        "gzip": try_gzip(data),
        "zlib": try_zlib(data),
        "thrift_like": thrift_probe(data),
        "protobuf_like": protobuf_probe(data),
    }
    if json_value is not None:
        result["json"] = {
            "offset": json_offset,
            "shape": json_shape(json_value),
        }
        result["kind"] = "json"
    elif result["gzip"]:
        result["kind"] = "gzip"
    elif result["zlib"]:
        result["kind"] = "zlib"
    elif result["utf8_text"]:
        result["kind"] = "utf8_text"
    elif result["thrift_like"].get("ok"):
        result["kind"] = "thrift_like"
    elif result["protobuf_like"].get("ok"):
        result["kind"] = "protobuf_like"
    else:
        result["kind"] = "binary"
    return result




def _iter_json_strings(value: Any, depth: int = 0):
    """Yield strings nested in a JSON value; values are never printed."""
    if depth > 6:
        return
    if isinstance(value, dict):
        for item in value.values():
            yield from _iter_json_strings(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_json_strings(item, depth + 1)
    elif isinstance(value, str):
        yield value


def find_marker_layers(data: bytes, marker: bytes) -> list[str]:
    """Return layers where an exact marker is visible (raw/nested/base64).

    This is a test-marker search, not a protocol decoder.  It checks:
    raw bytes, UTF-16LE/BE, gzip/zlib, JSON string values at offsets 0..4,
    and Base64-decoded JSON string values.  It returns layer labels only.
    """
    layers: set[str] = set()
    if marker in data:
        layers.add("raw")
    try:
        text = marker.decode("ascii")
    except UnicodeDecodeError:
        text = None
    if text:
        for encoding in ("utf-16le", "utf-16be"):
            if text.encode(encoding) in data:
                layers.add(encoding)

    for name, decompressor in (("gzip", gzip.decompress), ("zlib", zlib.decompress)):
        try:
            expanded = decompressor(data)
        except Exception:
            continue
        if marker in expanded:
            layers.add(name)

    for offset in (0, 1, 2, 3, 4):
        if offset >= len(data) or data[offset : offset + 1] not in (b"{", b"["):
            continue
        try:
            value = json.loads(data[offset:].decode("utf-8"))
        except Exception:
            continue
        for item in _iter_json_strings(value):
            if text and text in item:
                layers.add(f"json-string@+{offset}")
            if len(item) >= 8:
                try:
                    decoded = base64.b64decode(item, validate=True)
                except Exception:
                    continue
                if marker in decoded:
                    layers.add(f"json-string-base64@+{offset}")
    return sorted(layers)

def entropy_bucket(data: bytes) -> str:
    """Coarse Shannon entropy bucket, reported as a shape only.

    A high bucket is NOT evidence of encryption; it only says the byte
    distribution is close to uniform.
    """
    if not data:
        return "empty"
    counts: dict[int, int] = {}
    for byte in data:
        counts[byte] = counts.get(byte, 0) + 1
    length = len(data)
    entropy = -sum((count / length) * math.log2(count / length) for count in counts.values())
    if entropy < 4.0:
        return "low"
    if entropy < 7.0:
        return "medium"
    return "high"
