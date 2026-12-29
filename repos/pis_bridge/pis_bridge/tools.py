"""Frappe Flow imported `@tool`s for PIS (Production Intelligence System).

Read-only tools, registered automatically via the `flow_tools` hook in hooks.py:
- pis_schedule_variance / pis_oee_reference / pis_downtime:
    live pulls from the PIS summary API (ALWAYS provisional, is_frozen=false).
- pis_frozen_snapshots:
    confirmed frozen snapshots read from the ERPNext `PIS Snapshot` DocType
    (no PIS dependency at read time).

Every result carries a `freshness` block citing calculated_at/as_of (UTC),
is_frozen, state, age_seconds and a human-readable disclosure.
"""

from __future__ import annotations

import os
from typing import Annotated, Any, Literal

import requests

import frappe
from frappe.flow.lib.tool import ToolContext, tool

from pis_bridge import freshness

ScopeType = Literal["WORK_ORDER", "OPERATION", "RESOURCE", "SHIFT", "WINDOW"]
DEFAULT_PIS_API_BASE = "http://pis-backend:8000"
DEFAULT_TIMEOUT = 10
MAX_SNAPSHOT_LIMIT = 50


def _now():
    return freshness.utc_now()


def _pis_api_base() -> str:
    base = (
        frappe.conf.get("pis_api_base_url")
        or os.environ.get("PIS_API_BASE_URL")
        or DEFAULT_PIS_API_BASE
    )
    return str(base).rstrip("/")


def _pis_api_get(path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """GET one PIS JSON endpoint; raise ValueError with a clear message when unavailable."""
    url = _pis_api_base() + path
    query = {k: v for k, v in (params or {}).items() if v is not None}
    headers = {"Accept": "application/json"}
    token = frappe.conf.get("pis_api_token") or os.environ.get("PIS_API_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    timeout = float(frappe.conf.get("pis_api_timeout") or DEFAULT_TIMEOUT)
    try:
        resp = requests.get(url, params=query, headers=headers, timeout=timeout)
    except requests.RequestException as exc:
        raise ValueError(f"PIS API unreachable at {url}: {exc}") from exc
    if not resp.ok:
        detail = resp.text[:500]
        try:
            detail = resp.json().get("detail", detail)
        except ValueError:
            pass
        raise ValueError(f"PIS API {path} returned HTTP {resp.status_code}: {detail}")
    try:
        body = resp.json()
    except ValueError as exc:
        raise ValueError(f"PIS API {path} did not return JSON") from exc
    if not isinstance(body, dict):
        raise ValueError(f"PIS API {path} returned unexpected JSON type {type(body).__name__}")
    return body


@tool
def pis_schedule_variance(
    scope_type: Annotated[
        ScopeType | None,
        "Scope type. Omit when giving a scope key; WINDOW for an unscoped time window.",
    ] = None,
    work_order_id: Annotated[str | None, "Work Order id (WORK_ORDER scope)."] = None,
    operation_id: Annotated[str | None, "Operation id (OPERATION scope)."] = None,
    resource_id: Annotated[str | None, "Resource/line id, e.g. LINE-1 (RESOURCE scope)."] = None,
    shift_id: Annotated[str | None, "Shift id (SHIFT scope)."] = None,
    window_start: Annotated[str | None, "UTC ISO-8601 start, e.g. 2026-12-21T06:00:00Z."] = None,
    window_end: Annotated[str | None, "UTC ISO-8601 end; omit for now. Use Z, not +."] = None,
    *,
    ctx: ToolContext,
) -> dict[str, Any]:
    """LIVE (non-frozen, provisional) schedule-vs-actual variance for one scope from the
    PIS summary API: variance rows, status counts, totals, MES OEE references and
    downtime Pareto. Give at most one of work_order_id/operation_id/resource_id/shift_id
    (or scope_type=WINDOW with window_start/window_end). Returns is_frozen=false and a
    `freshness` block; cite its calculated_at/as_of and label results PROVISIONAL.
    """
    now = _now()
    body = _pis_api_get(
        "/api/v1/summary/schedule-variance",
        {
            "scope_type": scope_type,
            "work_order_id": work_order_id,
            "operation_id": operation_id,
            "resource_id": resource_id,
            "shift_id": shift_id,
            "window_start": window_start,
            "window_end": window_end,
        },
    )
    return freshness.annotate_live_summary(
        body, endpoint="/api/v1/summary/schedule-variance", now=now
    )


@tool
def pis_oee_reference(
    resource_id: Annotated[
        str | None, "Optional resource/line id, e.g. LINE-1; omit for all resources."
    ] = None,
    *,
    ctx: ToolContext,
) -> dict[str, Any]:
    """LIVE (non-frozen, provisional) latest MES-reported OEE per resource from the PIS
    summary API. `mes_oee_pct`/ratios can be null: MES could not calculate them (PIS never
    fills them in) — report them as not reported by MES. Returns is_frozen=false and a
    `freshness` block; cite its calculated_at/as_of and label results PROVISIONAL.
    """
    now = _now()
    body = _pis_api_get("/api/v1/summary/oee-reference", {"resource_id": resource_id})
    return freshness.annotate_live_summary(
        body,
        endpoint="/api/v1/summary/oee-reference",
        now=now,
        fallback_note="PIS response had no calculated_at/generated_at",
    )


@tool
def pis_downtime(
    resource_id: Annotated[str | None, "Optional resource/line id, e.g. LINE-1."] = None,
    window_start: Annotated[str | None, "UTC ISO-8601 start, e.g. 2026-12-21T06:00:00Z."] = None,
    window_end: Annotated[str | None, "UTC ISO-8601 end."] = None,
    limit: Annotated[int, "Maximum reasons to return (1-100)."] = 10,
    *,
    ctx: ToolContext,
) -> dict[str, Any]:
    """LIVE (non-frozen, provisional) downtime loss Pareto (reason -> total seconds +
    share_pct) from the PIS summary API. Returns is_frozen=false and a `freshness` block;
    cite its calculated_at/as_of and label results PROVISIONAL.
    """
    now = _now()
    limit = max(1, min(int(limit), 100))
    body = _pis_api_get(
        "/api/v1/summary/downtime",
        {
            "resource_id": resource_id,
            "window_start": window_start,
            "window_end": window_end,
            "limit": limit,
        },
    )
    return freshness.annotate_live_summary(
        body,
        endpoint="/api/v1/summary/downtime",
        now=now,
        fallback_note="PIS response had no calculated_at/generated_at",
    )


@tool
def pis_current_schedule(
    work_order_id: Annotated[
        str | None, "Optional Work Order id filter, e.g. MFG-WO-2026-00001."
    ] = None,
    operation_id: Annotated[
        str | None, "Optional Operation id filter, e.g. MFG-WO-2026-00001-1."
    ] = None,
    resource_id: Annotated[
        str | None, "Optional resource/workstation id, e.g. P1-WND-01."
    ] = None,
    shift_id: Annotated[
        str | None, "Optional shift id filter, e.g. A, B or N."
    ] = None,
    *,
    ctx: ToolContext,
) -> dict[str, Any]:
    """LIVE (provisional, is_frozen=false) latest successful APS schedule from the
    PIS API: run_id, as_of (when APS produced the schedule), and scheduled tasks
    (work_order_id, operation_id, resource_id, scheduled_start, scheduled_end,
    planned_qty, status) plus caveats. This is the APS PLAN, not actual execution.
    Cite run_id and as_of and label it PROVISIONAL; surface every caveat. Never call
    APS directly and never invent tasks or times.
    """
    now = _now()
    body = _pis_api_get(
        "/api/v1/schedule/current",
        {
            "work_order_id": work_order_id,
            "operation_id": operation_id,
            "resource_id": resource_id,
            "shift_id": shift_id,
        },
    )
    return freshness.annotate_live_summary(
        body, endpoint="/api/v1/schedule/current", now=now
    )


@tool
def pis_frozen_snapshots(
    scope_type: Annotated[
        ScopeType | None, "Optional scope type filter: WORK_ORDER|OPERATION|RESOURCE|SHIFT|WINDOW."
    ] = None,
    scope_id: Annotated[str | None, "Optional scope id filter, e.g. LINE-1."] = None,
    snapshot_key: Annotated[str | None, "Optional exact snapshot_key."] = None,
    limit: Annotated[int, "Maximum rows, newest calculated_at first (1-50)."] = 10,
    *,
    ctx: ToolContext,
) -> dict[str, Any]:
    """Confirmed frozen snapshots previously pushed by PIS and stored in ERPNext
    (`PIS Snapshot` DocType), read directly from the ERPNext database with no PIS call.
    Each row carries its own `freshness` block: only is_finalized=true rows are
    CONFIRMED_FROZEN (quote calculated_at); is_finalized=false rows are UNCONFIRMED and
    must not be presented as confirmed. An empty list means no frozen snapshot was
    received for the filter — never present live figures as confirmed frozen results.
    """
    now = _now()
    limit = max(1, min(int(limit), MAX_SNAPSHOT_LIMIT))
    filters: dict[str, Any] = {}
    if scope_type:
        filters["scope_type"] = scope_type
    if scope_id:
        filters["scope_id"] = scope_id
    if snapshot_key:
        filters["snapshot_key"] = snapshot_key

    if not frappe.has_permission("PIS Snapshot", "read"):
        raise PermissionError("You do not have read permission on PIS Snapshot.")

    rows = frappe.get_list(
        "PIS Snapshot",
        filters=filters,
        fields=[
            "name",
            "snapshot_key",
            "scope_type",
            "scope_id",
            "window_start",
            "window_end",
            "planned_qty",
            "actual_good_qty",
            "actual_scrap_qty",
            "schedule_variance_qty",
            "schedule_variance_mins",
            "mes_oee_pct",
            "is_finalized",
            "calculated_at",
            "summary_data",
            "emitted_at",
            "received_at",
        ],
        order_by="calculated_at desc, modified desc",
        limit_page_length=limit,
    )
    snapshots = [freshness.annotate_frozen_row(row, now=now) for row in rows]
    return {
        "count": len(snapshots),
        "snapshots": snapshots,
        "queried_at": freshness.iso_z(now),
        "note": (
            None
            if snapshots
            else "No PIS Snapshot rows matched this filter: no confirmed frozen figures are available."
        ),
    }
