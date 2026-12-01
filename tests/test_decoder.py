"""Synthetic tests for the public-format probes.

These tests use only constructed bytes; they do not embed real HAR content or
credentials.
"""

from __future__ import annotations

import base64
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import decoder  # noqa: E402


class DecoderTests(unittest.TestCase):
    def test_strict_base64_round_trip(self) -> None:
        raw = b"\x00\x01hello"
        self.assertEqual(decoder.b64decode_strict(base64.b64encode(raw).decode()), raw)

    def test_strict_base64_rejects_invalid(self) -> None:
        with self.assertRaises(decoder.DecodeError):
            decoder.b64decode_strict("!!!")

    def test_json_at_offset_two(self) -> None:
        data = b"\x00\x80" + b'{"a":1,"b":[true]}'
        offset, value = decoder.try_json_bytes(data)
        self.assertEqual(offset, 2)
        self.assertIsInstance(value, dict)
        self.assertEqual(sorted(value), ["a", "b"])

    def test_json_shape_has_no_values(self) -> None:
        shape = decoder.json_shape({"secret": "do-not-print", "n": 1})
        self.assertEqual(shape["type"], "object")
        self.assertIn(("secret", "str"), shape["fields"])
        self.assertNotIn("do-not-print", repr(shape))

    def test_gateway_single_subframe(self) -> None:
        # type=0x0f, stream=0, length=2, flags=0, payload={}
        data = bytes.fromhex("0f0000020000") + b"{}"
        parsed = decoder.parse_gateway_message(data)
        self.assertEqual(parsed["kind"], "subframes")
        self.assertEqual(len(parsed["subframes"]), 1)
        self.assertEqual(parsed["subframes"][0]["type"], 0x0F)
        self.assertEqual(parsed["subframes"][0]["length"], 2)
        self.assertEqual(parsed["subframes"][0]["payload"], b"{}")

    def test_gateway_multiple_subframes(self) -> None:
        data = (
            bytes.fromhex("0f0000020000") + b"{}"
            + bytes.fromhex("0d0000030000") + b"abc"
        )
        parsed = decoder.parse_gateway_message(data)
        self.assertEqual([sub["type"] for sub in parsed["subframes"]], [0x0F, 0x0D])
        self.assertEqual(parsed["subframes"][1]["payload"], b"abc")

    def test_gateway_heartbeat_and_control(self) -> None:
        self.assertEqual(decoder.parse_gateway_message(b"\x0a")["kind"], "heartbeat")
        self.assertEqual(decoder.parse_gateway_message(b"\x0e\x01\x00")["kind"], "control_3b")

    def test_gateway_truncated_is_reported_not_raised(self) -> None:
        parsed = decoder.parse_gateway_message(bytes.fromhex("0f0000050000") + b"ab")
        self.assertEqual(parsed["kind"], "unparsed")
        self.assertIn("truncated", parsed["error"])

    def test_mqtt_pingreq(self) -> None:
        parsed = decoder.parse_mqtt_message(b"\xc0\x00")
        self.assertEqual(parsed["kind"], "mqtt")
        self.assertEqual(parsed["packets"][0]["type_name"], "PINGREQ")

    def test_mqtt_truncated_is_reported(self) -> None:
        parsed = decoder.parse_mqtt_message(b"\xc0")
        self.assertEqual(parsed["kind"], "unparsed")

    def test_thrift_synthetic_struct(self) -> None:
        # struct { 1: struct { 2: "hello" } }
        data = bytes.fromhex("0c00010b000200000005") + b"hello" + b"\x00\x00"
        result = decoder.thrift_probe(data)
        self.assertTrue(result["ok"], result)
        self.assertGreaterEqual(result["fields"], 2)

    def test_thrift_strings(self) -> None:
        data = bytes.fromhex("0c00010b000200000005") + b"hello" + b"\x00\x00"
        self.assertEqual(decoder.thrift_strings(data), ["hello"])

    def test_thrift_rejects_truncated(self) -> None:
        data = bytes.fromhex("0c00010b000200000005") + b"hel"
        self.assertFalse(decoder.thrift_probe(data)["ok"])

    def test_protobuf_synthetic(self) -> None:
        # field 1 varint 150; field 2 bytes "abc"
        data = bytes.fromhex("0896011203616263")
        result = decoder.protobuf_probe(data)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["fields"], 2)

    def test_protobuf_rejects_short_control(self) -> None:
        self.assertFalse(decoder.protobuf_probe(b"\x08\x00")["ok"])

    def test_marker_layers_raw_and_nested_base64(self) -> None:
        data = b'{"x":"VEVTVC0wMDI="}'
        layers = decoder.find_marker_layers(data, b"TEST-002")
        self.assertIn("json-string-base64@+0", layers)
        self.assertEqual(decoder.find_marker_layers(b"raw TEST-002", b"TEST-002"), ["raw"])

    def test_entropy_bucket_is_shape_only(self) -> None:
        self.assertEqual(decoder.entropy_bucket(b""), "empty")
        self.assertIn(decoder.entropy_bucket(b"a" * 100), ("low", "medium", "high"))


if __name__ == "__main__":
    unittest.main()
