"""Wire-contract tests for the PIS webhook receiver (pure Python, no frappe).

Mirrors the payload the PIS service (pis/webhooks/erpnext.py build_payload)
puts on the wire, so a PIS-side wire change that breaks the receiver contract
fails here.
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pis_bridge.payload import (  # noqa: E402
    TOPIC,
    PayloadError,
    normalize_timestamp,
    parse_delivery,
)


def delivery(**overrides):
    """A well-formed PIS delivery, as build_payload produces it."""
    base = {
        "event_id": f"{TOPIC}:KEY1",
        "topic": TOPIC,
        "snapshot": {
            "snapshot_key": "KEY1",
            "scope_type": "WINDOW",
            "scope_id": "DAY-2026-12-18",
            "window_start": "2026-12-18T06:00:00+00:00",
            "window_end": "2026-12-18T14:00:00+00:00",
            "calculated_at": "2026-12-18T14:05:00+00:00",
            "planned_qty": 100.0,
            "actual_good_qty": 80.0,
            "actual_scrap_qty": 5.0,
            "schedule_variance_qty": -20.0,
            "schedule_variance_mins": 45.0,
            "mes_oee_pct": 82.53,
            "summary_data": {"status_counts": {"COMPLETED": 1}},
            "is_finalized": True,
        },
    }
    base.update(overrides)
    return base


class TestParseDelivery(unittest.TestCase):
    def test_happy_path(self):
        record = parse_delivery(**delivery())
        self.assertEqual(record["event_id"], f"{TOPIC}:KEY1")
        self.assertEqual(record["topic"], TOPIC)
        self.assertEqual(record["snapshot_key"], "KEY1")
        self.assertEqual(record["scope_type"], "WINDOW")
        self.assertEqual(record["mes_oee_pct"], 82.53)
        self.assertTrue(record["is_finalized"])

    def test_timestamps_normalized_to_naive_utc(self):
        record = parse_delivery(**delivery())
        self.assertEqual(record["window_start"], "2026-12-18 06:00:00")
        self.assertEqual(record["window_end"], "2026-12-18 14:00:00")
        self.assertEqual(record["calculated_at"], "2026-12-18 14:05:00")

    def test_non_utc_offset_converted(self):
        d = delivery()
        d["snapshot"]["window_start"] = "2026-12-18T08:00:00+02:00"
        record = parse_delivery(**d)
        self.assertEqual(record["window_start"], "2026-12-18 06:00:00")

    def test_z_suffix_accepted(self):
        d = delivery()
        d["snapshot"]["window_end"] = "2026-12-18T14:00:00Z"
        record = parse_delivery(**d)
        self.assertEqual(record["window_end"], "2026-12-18 14:00:00")

    def test_none_timestamps_stay_none(self):
        d = delivery()
        d["snapshot"]["window_start"] = None
        d["snapshot"]["calculated_at"] = None
        record = parse_delivery(**d)
        self.assertIsNone(record["window_start"])
        self.assertIsNone(record["calculated_at"])

    def test_missing_snapshot_fields_pass_through_as_none(self):
        d = delivery()
        del d["snapshot"]["mes_oee_pct"]
        record = parse_delivery(**d)
        self.assertIsNone(record["mes_oee_pct"])

    def test_wrong_topic_rejected(self):
        with self.assertRaises(PayloadError):
            parse_delivery(**delivery(topic="SOMETHING_ELSE"))

    def test_missing_event_id_rejected(self):
        with self.assertRaises(PayloadError):
            parse_delivery(**delivery(event_id=None))

    def test_header_mismatch_rejected(self):
        with self.assertRaises(PayloadError):
            parse_delivery(header_event_id="OTHER", **delivery())

    def test_matching_header_accepted(self):
        record = parse_delivery(header_event_id=f"{TOPIC}:KEY1", **delivery())
        self.assertEqual(record["event_id"], f"{TOPIC}:KEY1")

    def test_summary_data_advisory_flags_survive_wire_contract(self):
        d = delivery()
        advisory_data = {
            "consistency_flags": [{
                "code": "NEGATIVE_QUANTITY",
                "event_id": "EV-1",
                "message": "good_qty is negative",
            }],
            "spc_flags": [{
                "code": "SPC_TREND_UP",
                "event_id": "EV-6",
                "message": "oee_pct: 6 consecutive increasing points",
            }],
            "spc_series": [{
                "resource_id": "LINE-1",
                "metric": "oee_pct",
                "n": 6,
                "center": 72.5,
                "ucl": 95.0,
                "lcl": 50.0,
                "k": 3.0,
            }],
        }
        d["snapshot"]["summary_data"] = advisory_data

        wire_payload = json.loads(json.dumps(d))
        record = parse_delivery(
            **wire_payload,
            header_event_id=wire_payload["event_id"],
        )

        self.assertEqual(record["summary_data"], advisory_data)

    def test_event_id_must_match_snapshot_key(self):
        with self.assertRaises(PayloadError):
            parse_delivery(**delivery(event_id=f"{TOPIC}:OTHER"))

    def test_missing_snapshot_rejected(self):
        d = delivery()
        d["snapshot"] = None
        with self.assertRaises(PayloadError):
            parse_delivery(**d)

    def test_non_dict_snapshot_rejected(self):
        with self.assertRaises(PayloadError):
            parse_delivery(**delivery(snapshot="nope"))

    def test_missing_snapshot_key_rejected(self):
        d = delivery()
        del d["snapshot"]["snapshot_key"]
        with self.assertRaises(PayloadError):
            parse_delivery(**d)

    def test_missing_scope_fields_rejected(self):
        for field in ("scope_type", "scope_id"):
            d = delivery()
            del d["snapshot"][field]
            with self.assertRaises(PayloadError, msg=field):
                parse_delivery(**d)

    def test_bad_timestamp_rejected(self):
        d = delivery()
        d["snapshot"]["window_start"] = "yesterday-ish"
        with self.assertRaises(PayloadError):
            parse_delivery(**d)


class TestNormalizeTimestamp(unittest.TestCase):
    def test_naive_assumed_utc(self):
        self.assertEqual(normalize_timestamp("2026-12-18 06:00:00", "f"), "2026-12-18 06:00:00")

    def test_empty_and_none_pass_through(self):
        self.assertIsNone(normalize_timestamp(None, "f"))
        self.assertIsNone(normalize_timestamp("", "f"))

    def test_non_string_rejected(self):
        with self.assertRaises(PayloadError):
            normalize_timestamp(12345, "f")

    def test_datetime_object_accepted(self):
        from datetime import datetime, timezone
        value = datetime(2026, 12, 18, 8, 0, tzinfo=timezone.utc)
        self.assertEqual(normalize_timestamp(value, "f"), "2026-12-18 08:00:00")


if __name__ == "__main__":
    unittest.main()