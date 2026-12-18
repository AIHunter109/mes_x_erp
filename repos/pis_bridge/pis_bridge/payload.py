"""Pure validation and normalization of inbound PIS deliveries — no frappe imports.

Kept frappe-free (like mes_oee's engine/api split) so the wire contract is
unit-testable anywhere. The PIS service (pis/webhooks/erpnext.py) POSTs:

    {"event_id": "SNAPSHOT_FINALIZED:<snapshot_key>",
     "topic": "SNAPSHOT_FINALIZED", "source": "PIS",
     "emitted_at": "<ISO-8601>", "snapshot": {...}}

with an ``X-Event-Id`` header repeating ``event_id``. ``parse_delivery``
rejects anything malformed and returns the normalized ``PIS Snapshot``
doctype fields.

Timestamps: PIS always sends explicit-UTC ISO-8601. ERPNext stores naive
datetimes, so every timestamp is converted to UTC and returned as
``YYYY-MM-DD HH:MM:SS`` (naive UTC). A naive input is assumed to be UTC.
"""

from datetime import datetime, timezone

TOPIC = "SNAPSHOT_FINALIZED"
EVENT_ID_PREFIX = f"{TOPIC}:"

#: Wire snapshot fields copied onto the PIS Snapshot doctype as-is.
SNAPSHOT_FIELDS = (
    "snapshot_key", "scope_type", "scope_id",
    "window_start", "window_end", "calculated_at",
    "planned_qty", "actual_good_qty", "actual_scrap_qty",
    "schedule_variance_qty", "schedule_variance_mins", "mes_oee_pct",
    "summary_data", "is_finalized",
)

#: Fields normalized to naive UTC strings (see module docstring).
TIMESTAMP_FIELDS = ("window_start", "window_end", "calculated_at")

#: Top-level wire fields that are not part of ``snapshot``.
REQUIRED_SCOPE_FIELDS = ("scope_type", "scope_id")


class PayloadError(ValueError):
    """A delivery is malformed; the API maps this to an HTTP 4xx rejection."""


def normalize_timestamp(value, field: str) -> str | None:
    """Parse an ISO-8601 timestamp and return naive UTC ``YYYY-MM-DD HH:MM:SS``.

    ``None``/empty passes through as ``None``. Naive input is assumed UTC.
    Raises PayloadError when the value is not a parsable timestamp.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise PayloadError(f"{field} is not an ISO-8601 timestamp: {value!r}") from exc
    else:
        raise PayloadError(f"{field} must be an ISO-8601 timestamp string, got {type(value).__name__}")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).replace(tzinfo=None).isoformat(sep=" ")


def parse_delivery(event_id, topic, snapshot, header_event_id: str | None = None) -> dict:
    """Validate one PIS delivery; return normalized ``PIS Snapshot`` field values.

    ``event_id``/``topic``/``snapshot`` come from the JSON body,
    ``header_event_id`` from the ``X-Event-Id`` header (when present).
    Raises PayloadError on any violation.
    """
    if topic != TOPIC:
        raise PayloadError(f"unsupported topic {topic!r}; expected {TOPIC!r}")
    if not event_id or not isinstance(event_id, str):
        raise PayloadError("event_id is required and must be a string")
    if header_event_id and header_event_id != event_id:
        raise PayloadError("X-Event-Id header does not match the body event_id")
    if not isinstance(snapshot, dict):
        raise PayloadError("snapshot must be a JSON object")

    key = snapshot.get("snapshot_key")
    if not key or not isinstance(key, str):
        raise PayloadError("snapshot.snapshot_key is required")
    if event_id != EVENT_ID_PREFIX + key:
        raise PayloadError(f"event_id must be {EVENT_ID_PREFIX}<snapshot_key>")
    for field in REQUIRED_SCOPE_FIELDS:
        if not snapshot.get(field):
            raise PayloadError(f"snapshot.{field} is required")

    record = {name: snapshot.get(name) for name in SNAPSHOT_FIELDS}
    for field in TIMESTAMP_FIELDS:
        record[field] = normalize_timestamp(record[field], f"snapshot.{field}")
    record["event_id"] = event_id
    record["topic"] = topic
    return record