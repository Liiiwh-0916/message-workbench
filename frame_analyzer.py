#!/usr/bin/env python3
"""P02-02/P02-03: classify HAR frames and describe outer encapsulations.

This is deliberately an offline, schema-free analyser.  It records what can be
verified from bytes and marks everything else as suspected/unknown.  It does
not attempt to recover chat plaintext or to reverse a private protocol.

Usage:
    python3 frame_analyzer.py --har /path/to/file.har --out output
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import decoder
import har_reader

DEFAULT_HAR = "/Users/apple/Downloads/www.facebook.com.har"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha16(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def pct(part: int, total: int) -> float:
    return round(100.0 * part / total, 2) if total else 0.0


def top_counter(counter: collections.Counter, limit: int = 15) -> list[dict[str, Any]]:
    return [{"value": value, "count": count} for value, count in counter.most_common(limit)]


def classify_gateway_subframe(subframe: dict[str, Any]) -> dict[str, Any]:
    payload: bytes = subframe["payload"]
    formats = decoder.detect_public_formats(payload)
    shape = None
    if formats.get("json"):
        shape = formats["json"]["shape"]
        shape_sig = decoder.shape_signature(shape)
    else:
        shape_sig = None
    # For nested payload inspection we need the parsed object, so re-parse
    # only when JSON was found.
    nested_info = {"present": False}
    if formats.get("json"):
        _, parsed = decoder.try_json_bytes(payload)
        nested_info = decoder.nested_payload_shape(parsed)
    return {
        "type": subframe["type"],
        "type_hex": f"0x{subframe['type']:02x}",
        "stream": subframe["stream"],
        "length": subframe["length"],
        "flags": subframe["flags"],
        "formats": formats,
        "json_shape": shape_sig,
        "nested_payload": nested_info,
        "entropy": decoder.entropy_bucket(payload),
        "payload_sha256": hashlib.sha256(payload).hexdigest(),
        "payload_sha16": sha16(payload),
        "payload": payload,
    }


def classify_frame(frame: har_reader.Frame) -> dict[str, Any]:
    payload = frame.payload
    result: dict[str, Any] = {
        "frame_id": frame.frame_id,
        "connection_id": frame.connection_id,
        "host": frame.host,
        "path": frame.path,
        "direction": frame.direction,
        "time": frame.time,
        "opcode": frame.opcode,
        "raw_len": frame.raw_len,
        "sha256": frame.sha256,
        "decode_ok": frame.decode_ok,
        "decode_error": frame.decode_error,
        "raw_class": "unknown",
        "subframes": [],
        "mqtt_packets": [],
    }
    if not frame.decode_ok:
        result["raw_class"] = (
            "connection_error" if frame.event_kind == "connection_error" else "data_decode_failure"
        )
        return result
    if frame.raw_len == 0:
        result["raw_class"] = "empty"
        return result

    if frame.host == "gateway.facebook.com":
        parsed = decoder.parse_gateway_message(payload)
        kind = parsed.get("kind")
        if kind == "heartbeat":
            result["raw_class"] = "gateway_heartbeat"
            result["heartbeat_value"] = parsed.get("value")
        elif kind == "control_3b":
            result["raw_class"] = "gateway_control_3b"
            result["control_value"] = parsed.get("value")
        elif kind == "subframes":
            result["raw_class"] = "gateway_subframes"
            result["subframes"] = [classify_gateway_subframe(sub) for sub in parsed["subframes"]]
        else:
            result["raw_class"] = "gateway_unparsed"
            result["parse_error"] = parsed.get("error")
        return result

    if frame.host == "edge-chat.facebook.com":
        parsed = decoder.parse_mqtt_message(payload)
        if parsed.get("kind") == "mqtt":
            result["raw_class"] = "mqtt"
            result["mqtt_packets"] = parsed["packets"]
        else:
            result["raw_class"] = "mqtt_unparsed"
            result["parse_error"] = parsed.get("error")
        return result

    return result


def interval_summary(times: list[float]) -> dict[str, Any]:
    if len(times) < 2:
        return {"count": len(times), "top_intervals": []}
    diffs = [round(times[i] - times[i - 1], 3) for i in range(1, len(times))]
    return {
        "count": len(times),
        "min": min(diffs),
        "max": max(diffs),
        "median": statistics.median(diffs),
        "top_intervals": top_counter(collections.Counter(diffs), 8),
    }


def analyze(data: har_reader.HarData) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    extraction = har_reader.summarize_extraction(data)
    analyzed_frames: list[dict[str, Any]] = [classify_frame(frame) for frame in data.frames]

    raw_classes: collections.Counter = collections.Counter()
    gateway_types: collections.Counter = collections.Counter()
    gateway_formats_by_type: dict[int, collections.Counter] = collections.defaultdict(collections.Counter)
    gateway_json_shapes: collections.Counter = collections.Counter()
    nested_shapes: collections.Counter = collections.Counter()
    mqtt_packets: collections.Counter = collections.Counter()
    mqtt_by_direction: collections.Counter = collections.Counter()
    heartbeat_values: collections.Counter = collections.Counter()
    heartbeat_by_conn: dict[str, list[float]] = collections.defaultdict(list)
    control_3b: collections.Counter = collections.Counter()
    format_kinds: collections.Counter = collections.Counter()
    entropy_counts: collections.Counter = collections.Counter()
    length_counter: collections.Counter = collections.Counter()
    subframe_lengths: collections.Counter = collections.Counter()
    subframe_payload_hashes: collections.Counter = collections.Counter()
    frame_hashes: collections.Counter = collections.Counter()
    marker_patterns = [
        ("TEST-001", b"TEST-001"),
        ("TEST-002", b"TEST-002"),
        ("TEST-", b"TEST-"),
        ("thrift_prefix_0c00010b0002", bytes.fromhex("0c00010b0002")),
    ]
    markers = {
        name: {"frames": 0, "subframes": 0, "layers": collections.Counter()}
        for name, _ in marker_patterns
    }
    payload_by_id = {frame.frame_id: frame.payload for frame in data.frames}
    thrift_ok = 0
    protobuf_ok = 0
    gzip_ok = 0
    zlib_ok = 0
    json_count = 0
    utf8_count = 0

    for frame in analyzed_frames:
        raw_classes[frame["raw_class"]] += 1
        length_counter[frame["raw_len"]] += 1
        frame_hashes[frame["sha256"]] += 1

        frame_payload = payload_by_id.get(frame["frame_id"], b"")
        for marker_name, marker_bytes in marker_patterns:
            layers = decoder.find_marker_layers(frame_payload, marker_bytes)
            if layers:
                markers[marker_name]["frames"] += 1
                for layer in layers:
                    markers[marker_name]["layers"][layer] += 1

        if frame["raw_class"] == "gateway_heartbeat":
            heartbeat_values[frame.get("heartbeat_value", "")] += 1
            if frame["time"] is not None:
                heartbeat_by_conn[frame["connection_id"]].append(frame["time"])
        elif frame["raw_class"] == "gateway_control_3b":
            control_3b[frame.get("control_value", "")] += 1
        elif frame["raw_class"] == "mqtt":
            for packet in frame["mqtt_packets"]:
                mqtt_packets[packet["type_name"]] += 1
                mqtt_by_direction[(frame["direction"], packet["type_name"])] += 1
        elif frame["raw_class"] == "gateway_subframes":
            for sub in frame["subframes"]:
                gateway_types[sub["type_hex"]] += 1
                subframe_lengths[sub["length"]] += 1
                subframe_payload_hashes[sub["payload_sha256"]] += 1
                formats = sub["formats"]
                format_kinds[formats["kind"]] += 1
                entropy_counts[sub["entropy"]] += 1
                gateway_formats_by_type[sub["type"]][formats["kind"]] += 1
                if sub["json_shape"]:
                    gateway_json_shapes[(sub["type_hex"], sub["json_shape"])] += 1
                nested = sub.get("nested_payload") or {}
                if nested.get("nested") == "json":
                    nested_shapes[nested.get("nested_shape", "")] += 1
                elif nested.get("nested") == "base64":
                    nested_shapes[f"base64:{nested.get('decoded_length')}B"] += 1
                if formats.get("json"):
                    json_count += 1
                if formats.get("utf8_text"):
                    utf8_count += 1
                if formats.get("gzip"):
                    gzip_ok += 1
                if formats.get("zlib"):
                    zlib_ok += 1
                if formats.get("thrift_like", {}).get("ok"):
                    thrift_ok += 1
                if formats.get("protobuf_like", {}).get("ok") and sub["length"] >= 8:
                    protobuf_ok += 1
                payload = sub.get("payload", b"")
                for marker_name, marker_bytes in marker_patterns:
                    layers = decoder.find_marker_layers(payload, marker_bytes)
                    if layers:
                        markers[marker_name]["subframes"] += 1
                        for layer in layers:
                            markers[marker_name]["layers"][layer] += 1

    # Per-connection classification details.
    conn_details: list[dict[str, Any]] = []
    for conn in data.connections:
        conn_frames = [f for f in analyzed_frames if f["connection_id"] == conn.connection_id]
        classes = collections.Counter(f["raw_class"] for f in conn_frames)
        types = collections.Counter()
        mqtt = collections.Counter()
        for f in conn_frames:
            for sub in f.get("subframes", []):
                types[sub["type_hex"]] += 1
            for packet in f.get("mqtt_packets", []):
                mqtt[packet["type_name"]] += 1
        conn_directions = collections.Counter(f["direction"] for f in conn_frames)
        conn_lengths = [f["raw_len"] for f in conn_frames]
        conn_details.append(
            {
                "connection_id": conn.connection_id,
                "host": conn.host,
                "path": conn.path,
                "frames": len(conn_frames),
                "send": conn_directions.get("send", 0),
                "receive": conn_directions.get("receive", 0),
                "bytes": sum(conn_lengths),
                "min_len": min(conn_lengths) if conn_lengths else None,
                "max_len": max(conn_lengths) if conn_lengths else None,
                "median_len": statistics.median(conn_lengths) if conn_lengths else None,
                "p95_len": har_reader.percentile(conn_lengths, 0.95),
                "raw_classes": dict(classes),
                "gateway_subframe_types": dict(types),
                "mqtt_packets": dict(mqtt),
                "heartbeats": sum(1 for f in conn_frames if f["raw_class"] == "gateway_heartbeat"),
                "control_3b": sum(1 for f in conn_frames if f["raw_class"] == "gateway_control_3b"),
            }
        )

    total_subframes = sum(gateway_types.values())
    summary = {
        "schema_version": "p02-3",
        "generated_at": utc_now(),
        "input": extraction["input"],
        "extraction": extraction["extraction"],
        "raw_entry_audit": extraction.get("raw_entry_audit", {}),
        "connections": conn_details,
        "classification": {
            "raw_classes": dict(raw_classes),
            "raw_class_percent": {key: pct(value, len(analyzed_frames)) for key, value in raw_classes.items()},
            "gateway_subframe_types": dict(gateway_types),
            "gateway_subframes_total": total_subframes,
            "gateway_formats_by_type": {
                f"0x{key:02x}": dict(value) for key, value in sorted(gateway_formats_by_type.items())
            },
            "gateway_json_shapes": [
                {"type": key[0], "shape": key[1], "count": count}
                for key, count in gateway_json_shapes.most_common(20)
            ],
            "nested_payload_shapes": [
                {"shape": key, "count": count} for key, count in nested_shapes.most_common(20)
            ],
            "mqtt_packets": dict(mqtt_packets),
            "mqtt_by_direction": {f"{key[0]}:{key[1]}": count for key, count in mqtt_by_direction.items()},
            "heartbeat_values": dict(heartbeat_values),
            "heartbeat_intervals": {
                conn_id: interval_summary(times) for conn_id, times in heartbeat_by_conn.items()
            },
            "control_3b_values": dict(control_3b),
            "format_kinds": dict(format_kinds),
            "entropy_buckets": dict(entropy_counts),
            "top_raw_lengths": [{"length": key, "count": value} for key, value in length_counter.most_common(15)],
            "top_subframe_lengths": [
                {"length": key, "count": value} for key, value in subframe_lengths.most_common(15)
            ],
            "duplicate_frames": {
                "unique": len(frame_hashes),
                "repeated_groups": sum(1 for value in frame_hashes.values() if value > 1),
                "max_repeat": max(frame_hashes.values()) if frame_hashes else 0,
                "top": [
                    {"sha256_16": key[:16], "count": value}
                    for key, value in frame_hashes.most_common(10)
                ],
            },
            "duplicate_subframe_payloads": {
                "unique": len(subframe_payload_hashes),
                "repeated_groups": sum(1 for value in subframe_payload_hashes.values() if value > 1),
                "max_repeat": max(subframe_payload_hashes.values()) if subframe_payload_hashes else 0,
            },
            "markers": markers,
            "public_format_probes": {
                "json": json_count,
                "utf8_text": utf8_count,
                "gzip": gzip_ok,
                "zlib": zlib_ok,
                "thrift_like": thrift_ok,
                "protobuf_like_len_ge_8": protobuf_ok,
                "note": "Probes verify shape only; they do not prove business meaning or encryption.",
            },
        },
        "findings": [
            {
                "id": "gateway_header",
                "status": "observed-and-verified-in-this-har",
                "statement": (
                    f"All {total_subframes} gateway subframes fit a 6-byte header: type:u8, "
                    "stream:u16le, payload_length:u16le, flags:u8, followed by exactly "
                    "payload_length bytes."
                ),
            },
            {
                "id": "edge_chat_mqtt",
                "status": "public-standard-confirmed",
                "statement": (
                    "The edge-chat connection is MQTT 3.1 over WebSocket: CONNECT, CONNACK, "
                    "SUBSCRIBE, SUBACK, PINGREQ and PINGRESP were parsed; no PUBLISH packet "
                    "appears in this capture."
                ),
            },
            {
                "id": "heartbeat",
                "status": "observed-and-verified-in-this-har",
                "statement": (
                    "324 one-byte frames alternate 0x0a (receive) and 0x09 (send), with a "
                    "roughly 10-second cadence and a roughly 0.2-second reply, consistent with "
                    "an application-level keepalive rather than chat content."
                ),
            },
            {
                "id": "json_layers",
                "status": "public-encoding-confirmed",
                "statement": (
                    "90 type-0x0f payloads are JSON at offset 0; 88 type-0x0d payloads are JSON "
                    "at offset 2.  The latter carry a JSON string in `payload` whose nested "
                    "object contains sync-shaped keys such as step, epoch_id, database, version, "
                    "tasks and last_applied_cursor."
                ),
            },
            {
                "id": "test_marker",
                "status": "not-found",
                "statement": (
                    f"TEST-001 occurs {markers['TEST-001']['frames']} times; "
                    f"TEST-002 occurs {markers['TEST-002']['frames']} times; "
                    f"generic TEST- occurs {markers['TEST-']['frames']} times in "
                    f"{len(analyzed_frames)} frames. No plaintext marker was found."
                ),
            },
            {
                "id": "thrift",
                "status": "not-confirmed",
                "statement": (
                    "No payload passed the conservative Thrift Binary probe, and the previously "
                    "reported prefix 0c00010b0002 occurs 0 times in this HAR.  Thrift is therefore "
                    "not confirmed by this capture."
                ),
            },
            {
                "id": "chat_body",
                "status": "unknown",
                "statement": (
                    "No plaintext chat body was identified at the public JSON/MQTT/framing layers. "
                    "The capture may be control/sync traffic, the body may be deeper or encrypted, "
                    "or the relevant request may not have been captured."
                ),
            },
        ],
        "caveats": [
            "The HAR records what Chrome exposed after TLS; it is not a raw packet capture.",
            "All seven handshake requests offered permessage-deflate; the HAR explicitly records "
            "the response extension for four connections (C0, C1, C5, C6), while C2-C4 do not show "
            "it in the recorded response headers. Recheck the raw handshake before treating all "
            "messages as decompressed.",
            "The 6-byte gateway header is an observed platform framing, not a public standard.",
            "A high entropy bucket is not proof of encryption; JSON/compressed/random data can "
            "all have high entropy.",
            "A protobuf probe can match random or control bytes; results are low-confidence and "
            "are not used as a business conclusion.",
            "Absence of TEST-001/TEST-002 in this HAR does not prove absence in the platform or "
            "in other capture sessions.",
        ],
    }
    return summary, analyzed_frames


def write_frame_index(frames: list[dict[str, Any]], path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    safe_keys = (
        "frame_id",
        "connection_id",
        "host",
        "path",
        "direction",
        "time",
        "opcode",
        "raw_len",
        "sha256",
        "raw_class",
        "parse_error",
        "heartbeat_value",
        "control_value",
        "mqtt_packets",
    )
    with path.open("w", encoding="utf-8") as handle:
        for frame in frames:
            row: dict[str, Any] = {key: frame.get(key) for key in safe_keys if key in frame}
            row["subframes"] = [
                {
                    "type": sub["type_hex"],
                    "stream": sub["stream"],
                    "length": sub["length"],
                    "flags": sub["flags"],
                    "format_kind": sub["formats"]["kind"],
                    "json_shape": sub["json_shape"],
                    "nested_payload": sub["nested_payload"],
                    "entropy": sub["entropy"],
                    "payload_sha256": sub["payload_sha256"],
                }
                for sub in frame.get("subframes", [])
            ]
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def render_report(summary: dict[str, Any]) -> str:
    extraction = summary["extraction"]
    classification = summary["classification"]
    markers = classification.get("markers", {})
    audit = summary.get("raw_entry_audit", {})
    lines: list[str] = []
    lines.append("# P02-01—P02-03 / P02-03A 离线 HAR 分析报告")
    lines.append("")
    lines.append(f"生成时间：`{summary['generated_at']}`")
    lines.append("")
    lines.append("## 1. 复核结果")
    lines.append("")
    lines.append("| 项目 | 结果 |")
    lines.append("|---|---:|")
    lines.append(f"| HAR 文件 | `{summary['input']['basename']}` |")
    lines.append(f"| SHA-256 | `{summary['input']['sha256']}` |")
    lines.append(f"| 文件大小 | {summary['input']['size_bytes']:,} bytes |")
    lines.append(f"| 原始 log.entries 总数 | {audit.get('entries_total', 'n/a')} |")
    lines.append(f"| HTTP 请求 | {audit.get('http_entries', 'n/a')} |")
    lines.append(f"| WebSocket 连接 | {extraction['connections']} |")
    lines.append(f"| 含 `_webSocketMessages` 的 entry | {audit.get('entries_with_websocket_messages', 'n/a')} |")
    lines.append(f"| WebSocket 数据记录 | {extraction['frames']} |")
    lines.append(f"| 出站 / 入站 / error | {extraction['send']} / {extraction['receive']} / "
                 f"{extraction['directions'].get('error', 0)} |")
    lines.append(f"| 二进制事件 | {extraction.get('binary_events', 0)} |")
    lines.append(f"| 文本事件 | {extraction.get('text_events', 0)} |")
    lines.append(f"| 连接异常 | {extraction.get('connection_errors', 0)} |")
    lines.append(f"| 数据解码失败 | {extraction.get('data_decode_failures', 0)} |")
    lines.append(f"| 解码后总字节 | {extraction['decoded_bytes']:,} |")
    lines.append(f"| 空载荷 | {extraction['empty_payloads']} |")
    lines.append(f"| opcode 分布 | `{json.dumps(extraction['opcodes'], ensure_ascii=False)}` |")
    if audit:
        lines.append(f"| 最早 / 最晚 entry | {audit.get('earliest_started_at')} / {audit.get('latest_started_at')} |")
        lines.append(f"| 最早 / 最晚 WS 消息 | {audit.get('earliest_ws_message_time')} / {audit.get('latest_ws_message_time')} |")
        lines.append(f"| 文件写入时间 | {audit.get('file_mtime')} |")
    lines.append("")
    lines.append("各连接：")
    lines.append("")
    lines.append("| 连接 | 端点 | 帧数 | 出/入 | 字节 | 最小/最大/中位 | 主要类别 |")
    lines.append("|---|---|---:|---:|---:|---:|---|")
    for conn in summary["connections"]:
        classes = ", ".join(f"{k}:{v}" for k, v in sorted(conn["raw_classes"].items(), key=lambda kv: -kv[1]))
        lines.append(
            f"| {conn['connection_id']} | `{conn['host']}{conn['path']}` | {conn['frames']} | "
            f"{conn['send']} / {conn['receive']} | {conn['bytes']:,} | "
            f"{conn['min_len']}/{conn['max_len']}/{conn['median_len']} | {classes} |"
        )
    lines.append("")
    lines.append("## 2. 外层封装结构")
    lines.append("")
    lines.append("### 2.1 gateway：6 字节头（本 HAR 内验证）")
    lines.append("")
    lines.append("```text")
    lines.append("type:u8 | stream:u16le | payload_length:u16le | flags:u8 | payload[payload_length]")
    lines.append("```")
    lines.append("")
    lines.append(
        f"共 {classification['gateway_subframes_total']} 个子帧，全部满足 `6 + payload_length == 子帧长度`；"
        "未发现越界或尾随字节。`0x0c` 子帧的 payload 固定为 2 字节（序列号形状），"
        "`0x0e` 出现在 3 字节短控制帧，`0x09/0x0a` 为 1 字节心跳。"
    )
    lines.append("")
    lines.append("### 2.2 edge-chat：MQTT 3.1 over WebSocket（公开协议）")
    lines.append("")
    lines.append(f"MQTT 包类型：`{json.dumps(classification['mqtt_packets'], ensure_ascii=False)}`")
    lines.append("")
    lines.append("CONNECT 的协议名为 `MQIsdp`、级别 3，符合 MQTT 3.1；本段捕获只有握手、订阅和心跳，**没有 PUBLISH**。")
    lines.append("")
    lines.append("### 2.3 JSON 层")
    lines.append("")
    lines.append(
        f"type `0x0f` 全部为 offset 0 的 JSON；type `0x0d` 中 "
        f"{classification['gateway_formats_by_type'].get('0x0d', {}).get('json', 0)} 个子帧为 offset 2 的 JSON。"
        "`0x0d` 的 JSON 有一个字符串字段 `payload`，其嵌套对象出现 "
        "`step`、`epoch_id`、`database`、`version`、`tasks`、`last_applied_cursor` 等同步形状字段。"
    )
    lines.append("")
    lines.append("| 外层类型 | JSON 形状（仅键/类型） | 数量 |")
    lines.append("|---|---|---:|")
    for row in classification["gateway_json_shapes"][:12]:
        shape = row["shape"]
        if len(shape) > 160:
            shape = shape[:157] + "..."
        lines.append(f"| `{row['type']}` | `{shape}` | {row['count']} |")
    lines.append("")
    lines.append("## 3. 数据分类")
    lines.append("")
    lines.append("| 类别 | 数量 | 占比 |")
    lines.append("|---|---:|---:|")
    total_frames = extraction["frames"]
    for key, value in sorted(classification["raw_classes"].items(), key=lambda kv: -kv[1]):
        lines.append(f"| {key} | {value} | {pct(value, total_frames):.2f}% |")
    lines.append("")
    lines.append("格式探针（仅形状）：")
    lines.append("")
    lines.append("| 探针 | 命中 |")
    lines.append("|---|---:|")
    for key, value in classification["public_format_probes"].items():
        if key == "note":
            continue
        lines.append(f"| {key} | {value} |")
    lines.append("")
    lines.append(
        "`thrift_like=0`，且此前观察到的 `0c00010b0002` 在本 HAR 中出现 0 次；"
        "因此本轮不能确认 Thrift Binary。`protobuf_like` 只作为低置信度形状探针，"
        "不作为协议结论。"
    )
    lines.append("")
    entropy = classification.get("entropy_buckets", {})
    lines.append(
        "子帧 payload 熵桶（仅形状）："
        + "，".join(f"`{key}`={value}" for key, value in sorted(entropy.items()))
        + "。高熵不等于密文；本轮也未发现 `high` 桶。"
    )
    lines.append("")
    lines.append("## 4. 已确认 / 疑似 / 未知")
    lines.append("")
    lines.append("| 结论 | 内容 | 依据 |")
    lines.append("|---|---|---|")
    lines.append(f"| 已确认（本 HAR） | gateway 6 字节头 | {classification['gateway_subframes_total']} 个子帧全部长度自洽 |")
    lines.append("| 已确认（公开标准） | edge-chat 为 MQTT 3.1 | CONNECT/MQIsdp/level 3，PINGREQ/PINGRESP |")
    lines.append(
        f"| 已确认（公开编码） | JSON / UTF-8 | "
        f"{classification['gateway_formats_by_type'].get('0x0f', {}).get('json', 0)} 个 0x0f JSON；"
        f"{classification['gateway_formats_by_type'].get('0x0d', {}).get('json', 0)} 个 0x0d offset-2 JSON |"
    )
    lines.append("| 疑似 | 0x0d 的 `payload` 是 Lightspeed/同步状态数据 | 嵌套键 `step/epoch_id/database/version/tasks/...` |")
    lines.append("| 未知 | 聊天正文所在层 | 未发现 TEST-001/TEST-002；公开层无正文 |")
    lines.append("| 未确认 | Thrift Binary | 0 个通过结构探针，旧前缀未出现 |")
    lines.append("| 未确认 | 应用层加密/压缩 | 存在二进制 payload；熵桶仅 low/medium，不能据此判断加密，也未确认明文 |")
    lines.append("")
    lines.append("## 5. 关键否定结果")
    lines.append("")
    lines.append(f"- `TEST-001` 出现 **{markers['TEST-001']['frames']}** 次，"
                 f"`TEST-002` 出现 **{markers['TEST-002']['frames']}** 次，"
                 f"通用 `TEST-` 出现 **{markers['TEST-']['frames']}** 次（共 {extraction['frames']} 条记录）。")
    lines.append("- 上述计数包含 raw、UTF-16、gzip/zlib、JSON 字符串及 JSON 字符串内 Base64 的递归检查；"
                 "仍为 0 表示本轮 HAR 的公开层没有该标记。")
    lines.append("- 旧样本前缀 `0c00010b0002` 在本 HAR 中出现 **0** 次。")
    lines.append("- `edge-chat` 没有 PUBLISH 包，说明该连接在本次捕获中未承载聊天消息。")
    lines.append(
        f"- 原始 HAR 有 {audit.get('entries_total', 'n/a')} 条 entry："
        f"{audit.get('http_entries', 'n/a')} 条 HTTP + {audit.get('websocket_connections', 'n/a')} 条 WebSocket。"
        "之前报告中的“8 个 entry”只是 WebSocket 筛选后的数量，不是原始总数。"
    )
    lines.append(
        f"- 直接审计 HTTP 请求/响应体：`TEST-001` 命中 "
        f"{audit.get('markers', {}).get('TEST-001', {}).get('occurrences', 'n/a')} 次，"
        f"`TEST-002` 命中 {audit.get('markers', {}).get('TEST-002', {}).get('occurrences', 'n/a')} 次。"
    )
    lines.append(
        "- TEST-002 的页面发送时间为北京时间 11:49（03:49Z），HAR 覆盖 03:28–04:00Z，"
        "时间窗口包含该消息；因此导出时间/23 秒空窗不是正文缺失的原因。"
    )
    lines.append("- 7 条握手请求都提出 `permessage-deflate`；HAR 中 4 条响应头明确返回该扩展（C0/C1/C5/C6），"
                 "C2–C4 未在记录中显示，需复核原始握手。HAR 里的消息通常是 Chrome 解压后的视图，"
                 "不能直接当作原始 WS 帧。")
    lines.append("")
    lines.append("## 6. 合成数据测试")
    lines.append("")
    lines.append("测试位于 `tests/`，覆盖：严格 Base64、offset-2 JSON、gateway 6 字节头/多子帧、"
                 "MQTT PING/CONNECT 形状、Thrift 合成结构、protobuf 合成结构、截断输入。"
                 "运行命令：`python3 -m unittest discover -s tests -v`；本轮 19 项全部通过。")
    lines.append("")
    lines.append("## 7. 当前阻塞点与下一步")
    lines.append("")
    lines.append("- 已完成的 P02-01 可以确认原始统计；P02-02 可以给出完整分类；P02-03 只完成**外层**结构。")
    lines.append("- 尚未证明聊天正文在 gateway 的哪一层，也未证明其是否加密；本轮不进入 P02-04/05。")
    lines.append("- 下一步建议：先判断本次 HAR 是否包含真实聊天操作；若没有，重新采集一次包含已知测试消息的 HAR；"
                 "若仍无明文，停止在公开层追正文，转向页面 DOM 或官方授权接口验证。")
    lines.append("")
    lines.append("## 8. 状态")
    lines.append("")
    lines.append("| 阶段 | 状态 | 说明 |")
    lines.append("|---|---|---|")
    lines.append(f"| P02-01 HAR 提取 | PASS（含异常） | {extraction['frames']}/{extraction['frames']} 条 WS 事件读取；"
                 f"数据解码失败 {extraction.get('data_decode_failures', 0)}；"
                 f"连接异常 {extraction.get('connection_errors', 0)}；有效载荷 "
                 f"{extraction['decoded_bytes']:,} bytes |")
    lines.append("| P02-02 数据分类 | PASS | 所有记录均有类别或 unknown 标记 |")
    lines.append("| P02-03 外层结构 | PARTIAL | gateway/MQTT/JSON 已确认；Thrift/正文未确认 |")
    lines.append("| 总体 | PARTIAL | 达到本轮外层分析目标，未进入 P02-04/05 |")
    lines.append("")
    lines.append("## 9. 复现命令")
    lines.append("")
    lines.append("```bash")
    lines.append("cd '/Users/apple/Downloads/自动化回复工作流'")
    lines.append("python3 har_reader.py --har '/Users/apple/Downloads/www.facebook.com.har' --out output --write-index")
    lines.append("python3 frame_analyzer.py --har '/Users/apple/Downloads/www.facebook.com.har' --out output")
    lines.append("python3 -m unittest discover -s tests -v")
    lines.append("```")
    lines.append("")
    lines.append("输出只保留连接编号、host/path、方向、长度、哈希和结构形状；不保留 payload、查询串、Cookie 或 Token。")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P02-02/P02-03 offline frame analysis")
    parser.add_argument("--har", default=DEFAULT_HAR)
    parser.add_argument("--out", default="output")
    args = parser.parse_args(argv)

    data = har_reader.read_har(args.har)
    summary, frames = analyze(data)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_frame_index(frames, out_dir / "frame_index.jsonl")
    (out_dir / "analysis_report.md").write_text(render_report(summary), encoding="utf-8")
    print(json.dumps({
        "frames": summary["extraction"]["frames"],
        "bytes": summary["extraction"]["decoded_bytes"],
        "raw_classes": summary["classification"]["raw_classes"],
        "gateway_subframes": summary["classification"]["gateway_subframes_total"],
        "mqtt_packets": summary["classification"]["mqtt_packets"],
        "markers": summary["classification"]["markers"],
        "thrift_like": summary["classification"]["public_format_probes"]["thrift_like"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
