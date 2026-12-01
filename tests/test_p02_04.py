"""Synthetic tests for the P02-04 structure probes.

No real chat payload is embedded here.  The tests use constructed bytes only.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import decoder  # noqa: E402
import p02_04_analysis as p0204  # noqa: E402


class P0204Tests(unittest.TestCase):
    def test_embedded_json_with_header_and_tail(self) -> None:
        # header 00 80, varint length 2, JSON {}, tail 00 00
        payload = b"\x00\x80\x02{}" + b"\x00\x00"
        parsed = p0204.embedded_json(payload)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["offset"], 3)
        self.assertEqual(parsed["json_length"], 2)
        self.assertEqual(parsed["trailing"], 2)

    def test_suffix_varint_length(self) -> None:
        payload = b"\x00\x80\x02{}" + b"\x00\x00"
        self.assertEqual(p0204.suffix_varint_length(payload, 3, 2), 1)
        self.assertIsNone(p0204.suffix_varint_length(payload, 3, 3))

    def test_classify_prefixed_json(self) -> None:
        payload = b"\x00\x80\x02{}" + b"\x00\x00"
        result = p0204.classify(payload)
        self.assertEqual(result["classification"], "json_prefixed")
        self.assertEqual(result["header_length"], 2)
        self.assertEqual(result["length_prefix_width"], 1)
        self.assertEqual(result["trailing_bytes"], 2)

    def test_cbor_map(self) -> None:
        # {"a": 1}
        data = b"\xa1\x61a\x01"
        result = p0204.cbor_probe(data)
        self.assertTrue(result["ok"], result)

    def test_cbor_truncated(self) -> None:
        self.assertFalse(p0204.cbor_probe(b"\xa1\x61a")["ok"])

    def test_msgpack_map(self) -> None:
        # {"a": 1}
        data = b"\x81\xa1a\x01"
        result = p0204.msgpack_probe(data)
        self.assertTrue(result["ok"], result)

    def test_msgpack_truncated(self) -> None:
        self.assertFalse(p0204.msgpack_probe(b"\x81\xa1a")["ok"])

    def test_short_control_not_falsely_public(self) -> None:
        data = b"\x00\x80"
        self.assertFalse(p0204.cbor_probe(data)["ok"])
        self.assertFalse(p0204.msgpack_probe(data)["ok"])
        self.assertFalse(decoder.protobuf_probe(data)["ok"])

    def test_thrift_still_rejects_short_control(self) -> None:
        self.assertFalse(decoder.thrift_probe(b"\x00\x80")["ok"])


if __name__ == "__main__":
    unittest.main()
