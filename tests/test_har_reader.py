"""Synthetic HAR tests for P02-01 extraction."""

from __future__ import annotations

import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import har_reader  # noqa: E402


def make_har(path: Path) -> None:
    document = {
        "log": {
            "version": "1.2",
            "creator": {"name": "synthetic-test", "version": "1"},
            "entries": [
                {
                    "startedDateTime": "2026-01-01T00:00:00.000Z",
                    "time": 100.0,
                    "request": {
                        "url": "wss://example.test/ws/chat?token=SECRET&x-dgw-uuid=PRIVATE"
                    },
                    "response": {"status": 101, "headers": []},
                    "_webSocketMessages": [
                        {
                            "type": "send",
                            "time": 1767225600.1,
                            "opcode": 2,
                            "data": base64.b64encode(b"hello").decode(),
                        },
                        {
                            "type": "receive",
                            "time": 1767225600.2,
                            "opcode": 2,
                            "data": base64.b64encode(b"world").decode(),
                        },
                        {
                            "type": "send",
                            "time": 1767225600.3,
                            "opcode": 2,
                            "data": "!!!not-base64!!!",
                        },
                    ],
                }
            ],
        }
    }
    path.write_text(json.dumps(document), encoding="utf-8")


class HarReaderTests(unittest.TestCase):
    def test_extract_and_redact(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            har_path = Path(tmp) / "test.har"
            make_har(har_path)
            data = har_reader.read_har(har_path)
            summary = har_reader.summarize_extraction(data)

            self.assertEqual(summary["extraction"]["connections"], 1)
            self.assertEqual(summary["extraction"]["frames"], 3)
            self.assertEqual(summary["extraction"]["send"], 2)
            self.assertEqual(summary["extraction"]["receive"], 1)
            self.assertEqual(summary["extraction"]["decode_failures"], 1)
            self.assertEqual(summary["extraction"]["decoded_bytes"], 10)

            conn = data.connections[0]
            self.assertEqual(conn.safe_url, "wss://example.test/ws/chat")
            self.assertNotIn("SECRET", json.dumps(summary))
            self.assertNotIn("PRIVATE", json.dumps(summary))

            safe = data.frames[0].safe_dict()
            self.assertNotIn("payload", safe)
            self.assertEqual(safe["raw_len"], 5)

    def test_frame_ids_are_stable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            har_path = Path(tmp) / "test.har"
            make_har(har_path)
            data = har_reader.read_har(har_path)
            self.assertEqual([frame.frame_id for frame in data.frames], ["F000001", "F000002", "F000003"])


if __name__ == "__main__":
    unittest.main()
