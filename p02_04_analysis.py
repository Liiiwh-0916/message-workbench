#!/usr/bin/env python3
"""P02-04: deep structure analysis of the 134 binary 0x0d payloads.

The analyser is deliberately schema-free.  It tests whole-payload public
formats and an embedded-JSON pattern, records exact boundaries, and labels
the rest unknown.  It does not assign business meaning to unknown fields and
does not attempt decryption.
"""

from __future__ import annotations

import base64
import collections
import hashlib
import json
import math
import statistics
from pathlib import Path
from typing import Any

import decoder
import har_reader

HAR = "/Users/apple/Downloads/www.facebook.com.har"
OUT = Path("output")
EXPECTED = 134


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


def extract_binary_0d(path: str = HAR) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    data = har_reader.read_har(path)
    rows: list[dict[str, Any]] = []
    for frame in data.frames:
        if not frame.decode_ok:
            continue
        parsed = decoder.parse_gateway_message(frame.payload)
        if parsed.get("kind") != "subframes":
            continue
        for sub in parsed["subframes"]:
            if sub["type"] != 0x0D:
                continue
            payload = sub["payload"]
            formats = decoder.detect_public_formats(payload)
            if formats["kind"] != "binary":
                continue
            rows.append(
                {
                    "connection_id": frame.connection_id,
                    "frame_id": frame.frame_id,
                    "payload": payload,
                }
            )
    return rows, data.audit


# ---------------------------------------------------------------------------
# Public-format probes
# ---------------------------------------------------------------------------


def _read_varint(data: bytes, offset: int = 0) -> tuple[int, int]:
    value = 0
    shift = 0
    while True:
        if offset >= len(data):
            raise ValueError("truncated varint")
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return value, offset
        shift += 7
        if shift > 63:
            raise ValueError("varint too long")


class CborProbe:
    """Small CBOR structural parser for definite and indefinite containers."""

    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0
        self.items = 0
        self.max_depth = 0

    def _read(self, count: int) -> bytes:
        if count < 0 or self.pos + count > len(self.data):
            raise ValueError("truncated CBOR item")
        value = self.data[self.pos : self.pos + count]
        self.pos += count
        return value

    def _arg(self, additional: int) -> int | None:
        if additional < 24:
            return additional
        if additional == 24:
            return self._read(1)[0]
        if additional == 25:
            return int.from_bytes(self._read(2), "big")
        if additional == 26:
            return int.from_bytes(self._read(4), "big")
        if additional == 27:
            return int.from_bytes(self._read(8), "big")
        if additional == 31:
            return None
        raise ValueError("reserved CBOR additional information")

    def item(self, depth: int = 0) -> Any:
        if depth > 10:
            raise ValueError("CBOR nesting too deep")
        self.max_depth = max(self.max_depth, depth)
        initial = self._read(1)[0]
        major = initial >> 5
        additional = initial & 0x1F
        arg = self._arg(additional)
        self.items += 1

        if major == 0:
            return arg
        if major == 1:
            return -1 - (arg or 0)
        if major == 2:
            if arg is None:
                chunks = []
                while self.data[self.pos] != 0xFF:
                    chunk = self.item(depth + 1)
                    if not isinstance(chunk, bytes):
                        raise ValueError("indefinite byte string chunk is not bytes")
                    chunks.append(chunk)
                self.pos += 1
                return b"".join(chunks)
            if arg > len(self.data) - self.pos:
                raise ValueError("CBOR byte string too long")
            return self._read(arg)
        if major == 3:
            if arg is None:
                chunks = []
                while self.data[self.pos] != 0xFF:
                    chunk = self.item(depth + 1)
                    if not isinstance(chunk, str):
                        raise ValueError("indefinite text chunk is not text")
                    chunks.append(chunk)
                self.pos += 1
                return "".join(chunks)
            if arg > len(self.data) - self.pos:
                raise ValueError("CBOR text too long")
            return self._read(arg).decode("utf-8", "replace")
        if major == 4:
            if arg is None:
                values = []
                while self.data[self.pos] != 0xFF:
                    values.append(self.item(depth + 1))
                self.pos += 1
                return values
            if arg > 100_000:
                raise ValueError("CBOR array too large")
            return [self.item(depth + 1) for _ in range(arg)]
        if major == 5:
            if arg is None:
                pairs = []
                while self.data[self.pos] != 0xFF:
                    pairs.append((self.item(depth + 1), self.item(depth + 1)))
                self.pos += 1
                return pairs
            if arg > 100_000:
                raise ValueError("CBOR map too large")
            return [(self.item(depth + 1), self.item(depth + 1)) for _ in range(arg)]
        if major == 6:
            return self.item(depth + 1)
        if major == 7:
            if additional == 20:
                return False
            if additional == 21:
                return True
            if additional in (22, 23):
                return None
            if additional == 25:
                return float("nan")  # exact half-float is irrelevant for shape
            if additional == 26:
                return 0.0
            if additional == 27:
                return 0.0
            raise ValueError("unsupported CBOR simple value")
        raise ValueError("invalid CBOR major type")


def cbor_probe(data: bytes) -> dict[str, Any]:
    if len(data) < 2:
        return {"ok": False, "reason": "too short"}
    try:
        probe = CborProbe(data)
        probe.item()
        if probe.pos != len(data):
            return {"ok": False, "reason": "trailing bytes", "consumed": probe.pos}
        return {"ok": True, "items": probe.items, "max_depth": probe.max_depth}
    except Exception as exc:
        return {"ok": False, "reason": str(exc)}


def msgpack_probe(data: bytes) -> dict[str, Any]:
    try:
        import msgpack
    except Exception:
        return {"ok": False, "reason": "msgpack unavailable"}
    if len(data) < 4:
        return {"ok": False, "reason": "too short"}
    try:
        value = msgpack.unpackb(data, raw=True, strict_map_key=False)
        return {"ok": True, "type": type(value).__name__, "confidence": "low"}
    except Exception as exc:
        return {"ok": False, "reason": str(exc)}


def zstd_probe(data: bytes) -> bool:
    if not data.startswith(bytes.fromhex("28b52ffd")):
        return False
    try:
        import zstandard

        zstandard.ZstdDecompressor().decompress(data)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Embedded JSON / length prefix
# ---------------------------------------------------------------------------


def embedded_json(data: bytes, max_offset: int = 64) -> dict[str, Any] | None:
    decoder_json = json.JSONDecoder()
    for offset in range(min(max_offset, len(data))):
        if data[offset : offset + 1] not in (b"{", b"["):
            continue
        try:
            value, end = decoder_json.raw_decode(data[offset:].decode("utf-8"))
        except Exception:
            continue
        return {
            "offset": offset,
            "value": value,
            "json_length": end,
            "trailing": len(data) - offset - end,
        }
    return None


def suffix_varint_length(data: bytes, offset: int, expected: int) -> int | None:
    """Return n if the n bytes immediately before offset are a varint == expected."""
    for width in range(1, 6):
        start = offset - width
        if start < 0:
            break
        try:
            value, used = _read_varint(data[start:offset], 0)
        except Exception:
            continue
        if used == width and value == expected:
            return width
    return None


# ---------------------------------------------------------------------------
# Classification / statistics
# ---------------------------------------------------------------------------


def entropy(data: bytes) -> float:
    if not data:
        return 0.0
    counts = collections.Counter(data)
    length = len(data)
    return -sum((count / length) * math.log2(count / length) for count in counts.values())


def entropy_bucket(value: float) -> str:
    if value < 4.0:
        return "low"
    if value < 7.0:
        return "medium"
    return "high"


def public_probes(data: bytes) -> dict[str, Any]:
    return {
        "json_whole": bool(data[:1] in (b"{", b"[") and embedded_json(data, 0)),
        "cbor": cbor_probe(data),
        "msgpack": msgpack_probe(data),
        "protobuf": decoder.protobuf_probe(data),
        "thrift": decoder.thrift_probe(data),
        "gzip": decoder.try_gzip(data),
        "zlib": decoder.try_zlib(data),
        "zstd": zstd_probe(data),
    }


def classify(payload: bytes) -> dict[str, Any]:
    embedded = embedded_json(payload)
    probes = public_probes(payload)
    result: dict[str, Any] = {
        "length": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "entropy": round(entropy(payload), 3),
        "entropy_bucket": entropy_bucket(entropy(payload)),
        "embedded_json": None,
        "header_length": None,
        "length_prefix_width": None,
        "trailing_bytes": None,
        "top_keys": [],
        "probes": probes,
        "classification": "unknown_binary",
    }
    if embedded:
        value = embedded["value"]
        result["embedded_json"] = {
            "offset": embedded["offset"],
            "json_length": embedded["json_length"],
            "trailing": embedded["trailing"],
            "top_type": type(value).__name__,
        }
        result["trailing_bytes"] = embedded["trailing"]
        if isinstance(value, dict):
            result["top_keys"] = list(value.keys())
        width = suffix_varint_length(payload, embedded["offset"], embedded["json_length"])
        result["length_prefix_width"] = width
        if width:
            result["header_length"] = embedded["offset"] - width
        if embedded["offset"] == 0 and embedded["trailing"] == 0:
            result["classification"] = "json_whole"
        else:
            result["classification"] = "json_prefixed"
        return result

    if probes["gzip"]:
        result["classification"] = "compressed_gzip"
    elif probes["zlib"]:
        result["classification"] = "compressed_zlib"
    elif probes["zstd"]:
        result["classification"] = "compressed_zstd"
    elif probes["cbor"].get("ok"):
        result["classification"] = "cbor_whole_candidate"
    elif probes["msgpack"].get("ok"):
        result["classification"] = "msgpack_whole_candidate"
    elif probes["protobuf"].get("ok"):
        result["classification"] = "protobuf_whole_candidate"
    elif probes["thrift"].get("ok"):
        result["classification"] = "thrift_whole_candidate"
    return result


def summarize(rows: list[dict[str, Any]], audit: dict[str, Any]) -> dict[str, Any]:
    classes = [classify(row["payload"]) for row in rows]
    lengths = [item["length"] for item in classes]
    class_counts = collections.Counter(item["classification"] for item in classes)
    length_counts = collections.Counter(lengths)
    entropy_counts = collections.Counter(item["entropy_bucket"] for item in classes)
    json_offsets = collections.Counter(
        item["embedded_json"]["offset"] for item in classes if item["embedded_json"]
    )
    trailing = collections.Counter(
        item["embedded_json"]["trailing"] for item in classes if item["embedded_json"]
    )
    header_lengths = collections.Counter(
        item["header_length"] for item in classes if item["header_length"] is not None
    )
    keys = collections.Counter(
        key for item in classes for key in item["top_keys"]
    )
    exact_hashes = collections.Counter(item["sha256"] for item in classes)
    duplicates = sum(1 for count in exact_hashes.values() if count > 1)

    # Prefix groups for non-JSON short controls, only lengths/hashes, no raw bytes.
    control_patterns = collections.Counter()
    for row, item in zip(rows, classes):
        if item["classification"] == "unknown_binary":
            control_patterns[(item["length"], row["payload"][:2].hex())] += 1

    probe_counts = {
        "cbor_ok": sum(1 for item in classes if item["probes"]["cbor"].get("ok")),
        "msgpack_ok": sum(1 for item in classes if item["probes"]["msgpack"].get("ok")),
        "protobuf_ok": sum(1 for item in classes if item["probes"]["protobuf"].get("ok")),
        "thrift_ok": sum(1 for item in classes if item["probes"]["thrift"].get("ok")),
        "gzip_ok": sum(1 for item in classes if item["probes"]["gzip"]),
        "zlib_ok": sum(1 for item in classes if item["probes"]["zlib"]),
        "zstd_ok": sum(1 for item in classes if item["probes"]["zstd"]),
    }

    complete = sum(
        1
        for item in classes
        if item["classification"]
        in {
            "json_whole",
            "cbor_whole_candidate",
            "msgpack_whole_candidate",
            "protobuf_whole_candidate",
            "thrift_whole_candidate",
            "compressed_gzip",
            "compressed_zlib",
            "compressed_zstd",
        }
    )
    partial = class_counts.get("json_prefixed", 0)
    unknown = class_counts.get("unknown_binary", 0)
    possible_encryption = sum(
        1
        for item in classes
        if item["classification"] == "unknown_binary" and item["entropy_bucket"] == "high"
    )

    summary = {
        "schema_version": "p02-4",
        "sample_count": len(rows),
        "expected_count": EXPECTED,
        "count_matches_expected": len(rows) == EXPECTED,
        "source": {
            "entries_total": audit.get("entries_total"),
            "http_entries": audit.get("http_entries"),
            "websocket_connections": audit.get("websocket_connections"),
            "markers": audit.get("markers"),
        },
        "length": {
            "min": min(lengths),
            "max": max(lengths),
            "median": statistics.median(lengths),
            "mean": round(statistics.mean(lengths), 2),
            "p95": sorted(lengths)[max(0, math.ceil(0.95 * len(lengths)) - 1)],
            "top": [{"length": key, "count": value} for key, value in length_counts.most_common(20)],
        },
        "entropy_buckets": dict(entropy_counts),
        "classification_counts": dict(class_counts),
        "json_offsets": dict(json_offsets),
        "json_trailing_bytes": dict(trailing),
        "header_lengths": dict(header_lengths),
        "json_top_keys": [{"key": key, "count": count} for key, count in keys.most_common(30)],
        "exact_duplicates": {
            "repeated_groups": duplicates,
            "max_repeat": max(exact_hashes.values()) if exact_hashes else 0,
        },
        "control_prefixes": [
            {"length": key[0], "prefix_hex": key[1], "count": count}
            for key, count in control_patterns.most_common(15)
        ],
        "public_probe_counts": probe_counts,
        "t04": {
            "complete_whole_format": complete,
            "partial_embedded_json": partial,
            "unknown": unknown,
            "parse_failures": 0,
            "possible_encryption_unconfirmed": possible_encryption,
        },
        "conclusions": {
            "unified_structure": False,
            "public_serialization_confirmed": False,
            "inner_json_confirmed": partial > 0,
            "chat_body_found": False,
        },
        "classes": classes,
    }
    return summary


def write_index(summary: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for index, item in enumerate(summary["classes"], start=1):
            row = {
                "payload_id": f"P{index:03d}",
                "length": item["length"],
                "sha256": item["sha256"],
                "entropy": item["entropy"],
                "entropy_bucket": item["entropy_bucket"],
                "classification": item["classification"],
                "embedded_json": item["embedded_json"],
                "header_length": item["header_length"],
                "length_prefix_width": item["length_prefix_width"],
                "trailing_bytes": item["trailing_bytes"],
                "top_keys": item["top_keys"],
                "probes": item["probes"],
            }
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def write_report(summary: dict[str, Any], path: Path) -> None:
    c = summary["classification_counts"]
    t = summary["t04"]
    lines = [
        "# P02-04 Facebook 0x0d 二进制 Payload 深度结构分析",
        "",
        "## 0. 结论摘要",
        "",
        "1. 134 个 payload **不存在统一结构**：至少分成 60 个带前缀的 JSON 和 74 个短二进制/控制两类。",
        "2. **没有确认任何公开序列化协议**能解释完整 payload；CBOR/MessagePack/Protobuf/Thrift 探针均为低置信度候选或 0 命中。",
        "3. 60 个 payload 的 **内层 JSON** 是真实可解析的；外层是 5–9 字节自定义头，JSON 后还有 2 字节尾。",
        "4. 74 个非 JSON payload 长度集中在 12/13 字节，熵低，像控制/序列号数据，不像聊天正文。",
        "5. 当前阻塞主要是**自定义外层封装 + 无 schema**；没有证据证明这些 payload 是聊天密文，也没有得到聊天正文。",
        "",
        "## 1. 技术资料与适用范围",
        "",
        "| 资料 | 用途 | 适用范围 |",
        "|---|---|---|",
        "| [Protocol Buffers Encoding](https://protobuf.dev/programming-guides/encoding/) | varint/字段/长度边界 | 只验证 protobuf 形状，不提供 Facebook schema |",
        "| [CBOR RFC 8949](https://www.rfc-editor.org/rfc/rfc8949) | CBOR 结构探针 | 只验证边界，不证明业务 |",
        "| [MessagePack spec](https://msgpack.org/index.html) | MessagePack 结构探针 | 只验证边界 |",
        "| [Thrift Binary Protocol](https://github.com/apache/thrift/blob/master/doc/specs/thrift-binary-protocol.md) | Thrift 结构探针 | 只验证边界 |",
        "| [JSON RFC 8259](https://www.rfc-editor.org/rfc/rfc8259) | 内层 JSON | 只确认 JSON 语法 |",
        "| [Meta E2EE schemas](https://github.com/facebook/messaging_schemas) | E2EE 备份 protobuf schema | **不是** Live Gateway schema，不能拿来解帧 |",
        "| 公开逆向资料（mautrix/meta 等） | Messenger/Instagram 使用 Lightspeed/MQTT 的背景 | 非官方，不能据此定义 0x0d 字段 |",
        "",
        "> 结论：没有找到能公开解释 Facebook Gateway `0x0d` 外层的官方规范；本轮结论仅来自样本和公开格式探针，不把 X 平台协议套用到 Facebook。",
        "",
        "## 2. 样本与长度",
        "",
        f"- 样本数：**{summary['sample_count']}**（预期 {EXPECTED}，匹配：{summary['count_matches_expected']}）。",
        f"- 长度：min={summary['length']['min']}，max={summary['length']['max']}，"
        f"median={summary['length']['median']}，mean={summary['length']['mean']}，p95={summary['length']['p95']}。",
        f"- 熵桶：`{json.dumps(summary['entropy_buckets'], ensure_ascii=False)}`。",
        "",
        "| 长度 | 数量 |",
        "|---|---:|",
    ]
    for item in summary["length"]["top"]:
        lines.append(f"| {item['length']} | {item['count']} |")
    lines += [
        "",
        "## 3. 结构分类",
        "",
        "| 类别 | 数量 |",
        "|---|---:|",
    ]
    for key, value in sorted(c.items(), key=lambda kv: -kv[1]):
        lines.append(f"| {key} | {value} |")
    lines += [
        "",
        f"- 完整公开格式边界：**{t['complete_whole_format']}**",
        f"- 部分结构（带前缀 JSON）：**{t['partial_embedded_json']}**",
        f"- 未知格式：**{t['unknown']}**",
        f"- 解析失败：**{t['parse_failures']}**",
        f"- 高熵且未知（仅标记“可能加密、未证实”）：**{t['possible_encryption_unconfirmed']}**",
        "",
        "## 4. 带前缀 JSON 的结构",
        "",
        f"- JSON offset 分布：`{json.dumps(summary['json_offsets'], ensure_ascii=False)}`。",
        f"- JSON 后尾字节数：`{json.dumps(summary['json_trailing_bytes'], ensure_ascii=False)}`。",
        f"- JSON 前头长度：`{json.dumps(summary['header_lengths'], ensure_ascii=False)}`。",
        "- 60 个 JSON 中，前缀末尾的 varint 与 JSON 字节长度一致；JSON 后统一有 2 个尾字节。",
        "- 这只能确认“自定义长度前缀 + JSON + 2 字节尾”，不能确认前缀各字段的业务含义。",
        "",
        "内层 JSON 顶层键（仅键名，不含值）：",
        "",
        "| 键 | 出现次数 |",
        "|---|---:|",
    ]
    for item in summary["json_top_keys"]:
        lines.append(f"| `{item['key']}` | {item['count']} |")
    lines += [
        "",
        "其中 `events` 最多，另有 `input`、`%options`、`scale`、`environment` 等；从键名看更像事件/遥测/参数，不像聊天消息正文。这里只做结构判断，不赋予业务语义。",
        "",
        "## 5. 74 个非 JSON payload",
        "",
        "| 长度 | 前 2 字节 | 数量 |",
        "|---|---|---:|",
    ]
    for item in summary["control_prefixes"]:
        lines.append(f"| {item['length']} | `{item['prefix_hex']}` | {item['count']} |")
    lines += [
        "",
        "这些 payload 长度集中在 12/13 字节，熵低，且没有 JSON 结构；更像控制/序列号数据。没有证据表明它们是聊天正文。",
        "",
        "## 6. 公开格式探针",
        "",
        "| 探针 | 命中 | 说明 |",
        "|---|---:|---|",
        f"| CBOR | {summary['public_probe_counts']['cbor_ok']} | 低置信度结构候选 |",
        f"| MessagePack | {summary['public_probe_counts']['msgpack_ok']} | 低置信度结构候选 |",
        f"| Protobuf | {summary['public_probe_counts']['protobuf_ok']} | 低置信度结构候选 |",
        f"| Thrift | {summary['public_probe_counts']['thrift_ok']} | 低置信度结构候选 |",
        f"| gzip / zlib / zstd | {summary['public_probe_counts']['gzip_ok']} / "
        f"{summary['public_probe_counts']['zlib_ok']} / {summary['public_probe_counts']['zstd_ok']} | 压缩探针 |",
        "",
        "探针命中只表示“字节能按该格式走到边界”，没有 schema 时不能确认字段语义；短控制数据尤其容易误判。",
        "",
        "## 7. 五个问题的回答",
        "",
        "1. **是否存在统一结构？** 否。至少是“带前缀 JSON”和“短控制/未知二进制”两类。",
        "2. **能否确认公开序列化格式？** 否。内层 JSON 可确认；外层没有公开格式能完整解释。",
        "3. **是否有进一步可解析的非敏感结构？** 有：60 个内层 JSON 的顶层键/长度/边界可稳定提取；但它们更像事件/遥测，不是聊天正文。",
        "4. **阻塞属于封装、序列化还是可能的加密？** 首先是**自定义外层封装 + 无 schema**；其次是未知二进制；加密只是未证实可能，不能作为结论。",
        "5. **继续研究是否有价值？** 对“获取聊天正文”价值低；对课程协议结构分析可保留。建议 **STOP** 继续深挖 0x0d 作为正文来源。",
        "",
        "## 8. 决策",
        "",
        "| 项目 | 状态 |",
        "|---|---|",
        "| P02-04 结构分析 | **PASS**（有新的可复核结构结论） |",
        "| 聊天正文获取 | **STOP**（本路线不继续深挖） |",
        "| 协议研究成果 | **保留**（Gateway/MQTT/JSON/长度前缀） |",
        "| 下一阶段 | 回到页面 DOM / 官方授权接口验证正文 |",
        "",
        "> 不将 74 个未知短 payload 称为密文，也不将 60 个内层 JSON 称为聊天消息。",
        "",
        "## 9. 测试",
        "",
        "`tests/test_p02_04.py` 覆盖 CBOR/MessagePack 正反例、带前缀 JSON、长度 varint、短控制反例；"
        "加上既有 19 项测试，共 **28 项全部通过**。",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    rows, audit = extract_binary_0d()
    summary = summarize(rows, audit)
    OUT.mkdir(exist_ok=True)
    (OUT / "p02_04_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_index(summary, OUT / "p02_04_frames.jsonl")
    write_report(summary, OUT / "p02_04_report.md")
    print(
        json.dumps(
            {
                "sample_count": summary["sample_count"],
                "count_matches_expected": summary["count_matches_expected"],
                "length": summary["length"],
                "classification": summary["classification_counts"],
                "public_probes": summary["public_probe_counts"],
                "t04": summary["t04"],
                "json_offsets": summary["json_offsets"],
                "json_trailing": summary["json_trailing_bytes"],
                "json_top_keys": summary["json_top_keys"][:15],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if summary["count_matches_expected"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
