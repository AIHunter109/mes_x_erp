"""Freshness annotation tests for the PIS Flow tools (pure Python, no frappe)."""

import os
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pis_bridge.freshness import (  # noqa: E402
    annotate_frozen_row,
    annotate_live_summary,
    iso_z,
    parse_utc,
)

NOW = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)


class TestLiveFreshness(unittest.TestCase):
    def test_live_summary_preserves_source_as_of_when_present(self):
        body = {
            "calculated_at": "2026-12-21T08:00:00Z",
            "as_of": "2026-12-21T07:45:00Z",
            "is_frozen": False,
        }
        out = annotate_live_summary(
            body, endpoint="/api/v1/schedule/current", now=NOW
        )
        self.assertEqual(out["calculated_at"], "2026-12-21T08:00:00Z")
        self.assertEqual(out["as_of"], "2026-12-21T07:45:00Z")
        self.assertEqual(out["freshness"]["age_seconds"], 900)
        self.assertIn("as_of=2026-12-21T07:45:00Z", out["freshness"]["disclosure"])

    def test_live_summary_is_provisional_and_cites_calculated_at(self):
        body = {
            "generated_at": "2026-12-21T07:59:30+00:00",
            "is_frozen": False,
            "planned_qty_total": 100,
        }
        out = annotate_live_summary(
            body, endpoint="/api/v1/summary/schedule-variance", now=NOW
        )
        self.assertEqual(out["calculated_at"], "2026-12-21T07:59:30Z")
        self.assertEqual(out["as_of"], "2026-12-21T07:59:30Z")
        self.assertFalse(out["is_frozen"])
        self.assertTrue(out["provisional"])
        self.assertEqual(out["freshness"]["state"], "PROVISIONAL_LIVE")
        self.assertEqual(out["freshness"]["age_seconds"], 30)
        self.assertIn("PROVISIONAL", out["freshness"]["disclosure"])
        self.assertEqual(out["planned_qty_total"], 100)

    def test_prefers_calculated_at_over_generated_at(self):
        body = {
            "calculated_at": "2026-12-21T07:00:00Z",
            "generated_at": "2026-12-21T07:59:00Z",
        }
        out = annotate_live_summary(body, endpoint="/x", now=NOW)
        self.assertEqual(out["calculated_at"], "2026-12-21T07:00:00Z")

    def test_unstamped_response_falls_back_to_retrieval_time(self):
        out = annotate_live_summary(
            {"reasons": []}, endpoint="/api/v1/summary/downtime", now=NOW
        )
        self.assertIsNone(out["freshness"]["calculated_at"])
        self.assertEqual(out["as_of"], "2026-12-21T08:00:00Z")
        self.assertIn("retrieval time", out["freshness"]["disclosure"])
        self.assertFalse(out["is_frozen"])


class TestFrozenFreshness(unittest.TestCase):
    def _row(self, **overrides):
        row = {
            "snapshot_key": "RESOURCE:LINE-1:KEY",
            "scope_type": "RESOURCE",
            "scope_id": "LINE-1",
            "window_start": "2026-12-21 06:00:00",
            "window_end": "2026-12-21 07:45:00",
            "planned_qty": 100.0,
            "actual_good_qty": 80.0,
            "actual_scrap_qty": 3.0,
            "schedule_variance_qty": -20.0,
            "schedule_variance_mins": 45.0,
            "mes_oee_pct": 82.53,
            "is_finalized": 1,
            "calculated_at": "2026-12-21 07:50:00",
            "emitted_at": "2026-12-21 07:50:05",
            "received_at": "2026-12-21 07:50:09",
            "summary_data": '{"status_counts": {"COMPLETED": 1}}',
        }
        row.update(overrides)
        return row

    def test_finalized_row_is_confirmed_frozen(self):
        out = annotate_frozen_row(self._row(), now=NOW)
        self.assertTrue(out["is_frozen"])
        self.assertTrue(out["is_finalized"])
        self.assertEqual(out["freshness"]["state"], "CONFIRMED_FROZEN")
        self.assertEqual(out["freshness"]["calculated_at"], "2026-12-21T07:50:00Z")
        self.assertEqual(out["freshness"]["age_seconds"], 600)
        self.assertEqual(out["freshness"]["delivery_lag_seconds"], 4)
        self.assertEqual(out["summary"], {"status_counts": {"COMPLETED": 1}})
        self.assertEqual(out["window_start"], "2026-12-21T06:00:00Z")

    def test_unfinalized_row_is_never_confirmed(self):
        out = annotate_frozen_row(self._row(is_finalized=0), now=NOW)
        self.assertFalse(out["is_frozen"])
        self.assertTrue(out["freshness"]["provisional"])
        self.assertEqual(out["freshness"]["state"], "UNCONFIRMED")
        self.assertIn("UNCONFIRMED", out["freshness"]["disclosure"])

    def test_timestamp_helpers(self):
        self.assertEqual(iso_z("2026-12-21 07:50:00"), "2026-12-21T07:50:00Z")
        self.assertEqual(iso_z("2026-12-21T15:50:00+08:00"), "2026-12-21T07:50:00Z")
        self.assertIsNone(parse_utc(""))


if __name__ == "__main__":
    unittest.main()
