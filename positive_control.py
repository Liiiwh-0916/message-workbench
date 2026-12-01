#!/usr/bin/env python3
"""P02-03A positive control.

A local WebSocket server sends five known payload classes.  The frames are
recorded into a HAR-shaped fixture and read back with the same har_reader.py /
decoder.py used for the Facebook HAR.  The fifth class is encrypted with a
throw-away Fernet key to show the difference between serialization and
encryption.

This is a test harness, not a platform protocol parser.
"""

from __future__ import annotations

import base64
import json
import tempfile
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from websockets.sync.client import connect
from websockets.sync.server import serve

import decoder
import har_reader

OUT_DIR = Path("output")


def build_payloads() -> tuple[list[dict[str, Any]], bytes]:
    fernet_key = Fernet.generate_key()
    fernet = Fernet(fernet_key)
    cases: list[dict[str, Any]] = [
        {"name": "plain_text", "expected": "PLAIN-042", "text": "PLAIN-042"},
        {
            "name": "json_wrapped",
            "expected": "JSON-042",
            "text": '{"kind":"json","text":"JSON-042"}',
        },
        {
            "name": "base64_text",
            "expected": "B64-042",
            "text": base64.b64encode(b"B64-042").decode("ascii"),
        },
        {
            "name": "binary_thrift",
            "expected": "BIN-042",
            "bytes": bytes.fromhex("0c00010b000200000007") + b"BIN-042" + b"\x00\x00",
        },
        {
            "name": "encrypted_fernet",
            "expected": "ENC-042",
            "bytes": fernet.encrypt(b"ENC-042"),
            "key": fernet_key,
        },
    ]
    return cases, fernet_key


def run_ws_server(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    received: list[dict[str, Any]] = []

    def handler(ws) -> None:
        for case in cases:
            if "text" in case:
                ws.send(case["text"])
            else:
                ws.send(case["bytes"])
        ws.close()

    server = serve(handler, "127.0.0.1", 0)
    port = server.socket.getsockname()[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        time.sleep(0.1)
        with connect(f"ws://127.0.0.1:{port}/") as client:
            for case in cases:
                message = client.recv()
                if isinstance(message, str):
                    raw = message.encode("utf-8")
                    opcode = 1
                else:
                    raw = bytes(message)
                    opcode = 2
                received.append(
                    {
                        "name": case["name"],
                        "opcode": opcode,
                        "raw": raw,
                        "time": 1767225600.0 + len(received) * 0.01,
                    }
                )
    finally:
        server.shutdown()
        thread.join(timeout=2)
    return received


def make_har(received: list[dict[str, Any]], path: Path) -> None:
    messages = []
    for item in received:
        messages.append(
            {
                "type": "receive",
                "time": item["time"],
                "opcode": item["opcode"],
                "data": base64.b64encode(item["raw"]).decode("ascii"),
            }
        )
    document = {
        "log": {
            "version": "1.2",
            "creator": {"name": "p02-03a-positive-control", "version": "1"},
            "entries": [
                {
                    "startedDateTime": "2026-01-01T00:00:00.000Z",
                    "time": 100.0,
                    "request": {"url": "wss://127.0.0.1/positive-control"},
                    "response": {"status": 101, "headers": []},
                    "_webSocketMessages": messages,
                }
            ],
        }
    }
    path.write_text(json.dumps(document), encoding="utf-8")


def evaluate(cases: list[dict[str, Any]], received: list[dict[str, Any]], frames) -> list[dict[str, Any]]:
    by_name = {item["name"]: item for item in received}
    results = []
    for case in cases:
        item = by_name[case["name"]]
        raw = item["raw"]
        formats = decoder.detect_public_formats(raw)
        result: dict[str, Any] = {
            "name": case["name"],
            "opcode": item["opcode"],
            "length": len(raw),
            "detected_kind": formats["kind"],
            "thrift_like": formats["thrift_like"].get("ok", False),
            "protobuf_like": formats["protobuf_like"].get("ok", False),
        }
        if case["name"] == "plain_text":
            result["recovered"] = raw.decode("utf-8") == case["expected"]
            result["recovered_text"] = raw.decode("utf-8")
        elif case["name"] == "json_wrapped":
            parsed = json.loads(raw.decode("utf-8"))
            result["recovered"] = parsed.get("text") == case["expected"]
            result["recovered_text"] = parsed.get("text")
        elif case["name"] == "base64_text":
            decoded = decoder.b64decode_strict(raw.decode("ascii")).decode("utf-8")
            result["recovered"] = decoded == case["expected"]
            result["recovered_text"] = decoded
        elif case["name"] == "binary_thrift":
            strings = decoder.thrift_strings(raw)
            result["recovered"] = case["expected"] in strings
            result["recovered_text"] = next((s for s in strings if s == case["expected"]), None)
        elif case["name"] == "encrypted_fernet":
            layers = decoder.find_marker_layers(raw, case["expected"].encode("ascii"))
            plaintext = Fernet(case["key"]).decrypt(raw).decode("utf-8")
            result["recovered"] = False
            result["recovered_without_key"] = bool(layers)
            result["recovered_with_key"] = plaintext == case["expected"]
            result["marker_layers_without_key"] = layers
        results.append(result)
    return results


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cases, _ = build_payloads()
    received = run_ws_server(cases)
    with tempfile.TemporaryDirectory() as tmp:
        har_path = Path(tmp) / "positive_control.har"
        make_har(received, har_path)
        data = har_reader.read_har(har_path)
        extraction = har_reader.summarize_extraction(data)
        frames = data.frames
    results = evaluate(cases, received, frames)
    first_four = all(item["recovered"] for item in results[:4])
    fifth = results[4]
    summary = {
        "schema_version": "p02-03a-positive-control",
        "websocket": {
            "server": "127.0.0.1",
            "frames": len(received),
            "opcodes": [item["opcode"] for item in received],
        },
        "har_reader": {
            "frames": extraction["extraction"]["frames"],
            "text_events": extraction["extraction"]["text_events"],
            "binary_events": extraction["extraction"]["binary_events"],
            "data_decode_failures": extraction["extraction"]["data_decode_failures"],
        },
        "cases": results,
        "first_four_recovered": first_four,
        "fifth_recovered_without_key": fifth.get("recovered_without_key", False),
        "fifth_recovered_with_key": fifth.get("recovered_with_key", False),
    }
    (OUT_DIR / "positive_control.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    lines = [
        "# P02-03A 阳性对照实验",
        "",
        "本地 WebSocket 服务发送 5 类已知载荷；HAR 由实际收到的帧构造，"
        "再由同一套 `har_reader.py` / `decoder.py` 读取。",
        "",
        "| 类别 | opcode | 长度 | 检测形态 | 正文恢复 |",
        "|---|---:|---:|---|---|",
    ]
    for item in results:
        recovered = "是" if item["recovered"] else "否"
        if item["name"] == "encrypted_fernet":
            recovered = f"无密钥可见={item['recovered_without_key']}，有密钥成功={item['recovered_with_key']}"
        lines.append(
            f"| {item['name']} | {item['opcode']} | {item['length']} | "
            f"{item['detected_kind']} | {recovered} |"
        )
    lines += [
        "",
        f"- 前四类已知正文全部恢复：**{first_four}**",
        f"- 第五类加密消息无密钥时正文/标记可见：**{fifth.get('recovered_without_key', False)}**（即不可见）",
        f"- 第五类用实验密钥解密成功：**{fifth.get('recovered_with_key', False)}**",
        "",
        "结论：读取管线能处理文本、JSON、Base64、公开二进制结构；"
        "加密载荷的正文不可见不是 HAR 读取失败，而是密钥边界。",
        "",
    ]
    (OUT_DIR / "positive_control.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if first_four and not fifth.get("recovered_without_key") and fifth.get("recovered_with_key") else 1


if __name__ == "__main__":
    raise SystemExit(main())
