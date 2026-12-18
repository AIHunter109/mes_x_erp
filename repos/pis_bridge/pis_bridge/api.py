"""Whitelisted inbound endpoint for PIS webhooks.

    POST /api/method/pis_bridge.api.receive_snapshot
    Authorization: token <api_key>:<api_secret>
    X-Event-Id: SNAPSHOT_FINALIZED:<snapshot_key>
    Content-Type: application/json
    {"event_id": ..., "topic": "SNAPSHOT_FINALIZED", "source": "PIS",
     "emitted_at": "...", "snapshot": {...}}

Idempotent: deliveries are keyed by ``event_id`` (unique on PIS Snapshot).
A repeated delivery — a network retry, or a snapshot re-frozen with fresh
numbers under the same key — updates the existing row instead of creating
a duplicate. Malformed deliveries are rejected (never stored).
"""

import frappe

from pis_bridge.payload import PayloadError, normalize_timestamp, parse_delivery


@frappe.whitelist()
def receive_snapshot(event_id=None, topic=None, snapshot=None, source=None, emitted_at=None):
    """Store (or refresh) one finalized snapshot delivered by the PIS service.

    Returns ``{"status": "received"|"updated", "event_id", "snapshot_key", "name"}``.
    """
    header_event_id = frappe.request.headers.get("X-Event-Id") if frappe.request else None
    try:
        record = parse_delivery(event_id, topic, snapshot, header_event_id=header_event_id)
        if emitted_at:
            record["emitted_at"] = normalize_timestamp(emitted_at, "emitted_at")
    except PayloadError as exc:
        raise frappe.ValidationError(f"PIS webhook rejected: {exc}") from exc

    record["source"] = source or "PIS"
    doc, status = _upsert(record)
    return {"status": status, "event_id": record["event_id"],
            "snapshot_key": record["snapshot_key"], "name": doc.name}


def _upsert(record: dict):
    """Insert or refresh the PIS Snapshot for ``record["event_id"]``; returns (doc, status)."""
    name = frappe.db.get_value("PIS Snapshot", {"event_id": record["event_id"]}, "name")
    status = "updated" if name else "received"
    try:
        doc = _fill(record, name)
        doc.save(ignore_permissions=True)
        frappe.db.commit()
        return doc, status
    except frappe.DuplicateEntryError:
        # Two deliveries raced on the unique event_id; the other one won the
        # insert. Roll back, then refresh the winner's row instead.
        frappe.db.rollback()
        name = frappe.db.get_value("PIS Snapshot", {"event_id": record["event_id"]}, "name")
        doc = _fill(record, name)
        doc.save(ignore_permissions=True)
        frappe.db.commit()
        return doc, "updated"


def _fill(record: dict, name: str | None):
    doc = frappe.get_doc("PIS Snapshot", name) if name else frappe.get_doc({"doctype": "PIS Snapshot"})
    for field, value in record.items():
        setattr(doc, field, value)
    doc.received_at = frappe.utils.now()
    return doc