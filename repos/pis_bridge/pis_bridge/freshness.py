"""Pure freshness annotation for the PIS Flow tools (no frappe/requests imports).

Rules (architecture plan §3):
- Live summary API pulls are never frozen: is_frozen=false => PROVISIONAL_LIVE.
- A stored `PIS Snapshot` is confirmable only when its is_finalized flag is true.
- Every block cites calculated_at / as_of in UTC and exposes staleness/delivery lag.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

LIVE_SOURCE = "pis_live_api"
FROZEN_SOURCE = "erpnext_pis_snapshot"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_utc(value: Any) -> datetime | None:
    """Parse ISO-8601 or ERPNext naive-UTC datetime text; naive means UTC."""
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso_z(value: Any) -> str | None:
    """Format any timestamp as `YYYY-MM-DDTHH:MM:SSZ`, or None."""
    dt = value if isinstance(value, datetime) else parse_utc(value)
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _age_seconds(then: datetime | None, now: datetime) -> int | None:
    return None if then is None else int((now - then).total_seconds())


def live_freshness(
    body: dict[str, Any],
    *,
    endpoint: str,
    now: datetime,
    fallback_note: str | None = None,
) -> dict[str, Any]:
    calculated = parse_utc(body.get("calculated_at") or body.get("generated_at"))
    source_as_of = parse_utc(body.get("as_of"))
    as_of = source_as_of or calculated or now
    shown = iso_z(calculated) or iso_z(as_of)
    disclosure = (
        f"PROVISIONAL live summary from {endpoint} (is_frozen=false): "
        f"calculated_at={shown}"
    )
    if source_as_of is not None and source_as_of != calculated:
        disclosure += f", as_of={iso_z(source_as_of)} (source snapshot time)"
    disclosure += ". Not a frozen or confirmed result."
    if calculated is None:
        disclosure += " PIS did not stamp calculated_at; as_of is the retrieval time"
        disclosure += f" ({fallback_note})." if fallback_note else "."
    return {
        "source": LIVE_SOURCE,
        "endpoint": endpoint,
        "retrieved_at": iso_z(now),
        "calculated_at": iso_z(calculated),
        "as_of": iso_z(as_of),
        "is_frozen": False,
        "provisional": True,
        "state": "PROVISIONAL_LIVE",
        "age_seconds": _age_seconds(as_of, now),
        "disclosure": disclosure,
    }


def annotate_live_summary(
    body: dict[str, Any],
    *,
    endpoint: str,
    now: datetime,
    fallback_note: str | None = None,
) -> dict[str, Any]:
    """Return a copy of a live PIS summary with normalised freshness fields."""
    freshness = live_freshness(body, endpoint=endpoint, now=now, fallback_note=fallback_note)
    return {
        **body,
        "calculated_at": freshness["calculated_at"] or freshness["as_of"],
        "as_of": freshness["as_of"],
        "is_frozen": False,
        "provisional": True,
        "freshness": freshness,
    }


def frozen_freshness(row: dict[str, Any], *, now: datetime) -> dict[str, Any]:
    """Freshness block for one stored `PIS Snapshot` row (ERPNext direct read)."""
    calculated = parse_utc(row.get("calculated_at"))
    received = parse_utc(row.get("received_at"))
    emitted = parse_utc(row.get("emitted_at"))
    finalized = row.get("is_finalized") in (True, 1, "1")
    delivery_lag = None
    if received is not None and emitted is not None:
        delivery_lag = int((received - emitted).total_seconds())
    as_of = calculated or received
    if finalized:
        state = "CONFIRMED_FROZEN"
        disclosure = (
            f"CONFIRMED FROZEN snapshot: is_frozen=true, is_finalized=true, "
            f"calculated_at={iso_z(as_of)}. Locked historical window, not a live figure."
        )
    else:
        state = "UNCONFIRMED"
        disclosure = (
            f"UNCONFIRMED snapshot row (is_finalized=false): do NOT present as confirmed. "
            f"calculated_at={iso_z(as_of)}."
        )
    if delivery_lag is not None and delivery_lag > 0:
        disclosure += (
            f" Delivered {delivery_lag}s after emission "
            f"(emitted_at={iso_z(emitted)}, received_at={iso_z(received)})."
        )
    return {
        "source": FROZEN_SOURCE,
        "retrieved_at": iso_z(now),
        "calculated_at": iso_z(calculated),
        "as_of": iso_z(as_of),
        "emitted_at": iso_z(emitted),
        "received_at": iso_z(received),
        "is_frozen": finalized,
        "is_finalized": finalized,
        "provisional": not finalized,
        "state": state,
        "age_seconds": _age_seconds(as_of, now),
        "delivery_lag_seconds": delivery_lag,
        "disclosure": disclosure,
    }


def annotate_frozen_row(row: dict[str, Any], *, now: datetime) -> dict[str, Any]:
    """Compact frozen snapshot row for the model, with parsed summary_data + freshness."""
    summary = row.get("summary_data")
    if isinstance(summary, str):
        try:
            summary = json.loads(summary) if summary.strip() else {}
        except ValueError:
            summary = {"raw": summary}
    if not isinstance(summary, dict):
        summary = {"value": summary}

    out = {
        key: row.get(key)
        for key in (
            "snapshot_key",
            "scope_type",
            "scope_id",
            "planned_qty",
            "actual_good_qty",
            "actual_scrap_qty",
            "schedule_variance_qty",
            "schedule_variance_mins",
            "mes_oee_pct",
        )
    }
    out["window_start"] = iso_z(row.get("window_start"))
    out["window_end"] = iso_z(row.get("window_end"))
    out["calculated_at"] = iso_z(row.get("calculated_at"))
    out["emitted_at"] = iso_z(row.get("emitted_at"))
    out["received_at"] = iso_z(row.get("received_at"))
    finalized = row.get("is_finalized") in (True, 1, "1")
    out["is_finalized"] = finalized
    out["is_frozen"] = finalized
    out["freshness"] = frozen_freshness(row, now=now)
    out["summary"] = summary
    return out
