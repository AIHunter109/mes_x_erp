"""Relay MES-reported OEE to PIS (trace A: PIS stores MES's numbers, never recomputes them).

MES owns the OEE formula (the ``mes_oee`` engine). This relay only:

1. pulls the whitelisted API ``mes_oee.api.get_oee`` from an ERPNext/MES site
   (live bench or the erpsim bench),
2. converts the returned fractions to percent (``oee_pct = oee * 100``),
3. POSTs idempotent ``OEE_REPORTED`` events to the PIS ingestion endpoint.

PIS stores them as a reference metric next to schedule-vs-actual variance;
nothing here touches the formula.

Event idempotency: ``event_id`` is a content hash
(``MES-OEE:<workstation>:<from>:<to>:<sha1>``), so re-running the relay for
unchanged data is a no-op at PIS (duplicates counted, never stored twice),
while genuinely new numbers get a new event.

Standard library only. Run from the host (both stacks reachable) or inside a
container on the shared ``pis_mes_net`` network.

Environment:
    MES_BASE_URL     required  e.g. http://localhost:8000 (live) / http://localhost:8010 (sim, host)
                               / http://bench:8000 (inside erpsim network)
    PIS_BASE_URL     required  e.g. http://localhost:8001 (host) / http://pis-backend:8000 (network)
    MES_API_KEY      optional  Frappe API key/secret pair (token auth); omit for sites that allow guest reads
    MES_API_SECRET   optional
    PIS_TIMEOUT      optional  seconds, default 15
    PIS_SHIFT_ID     optional canonical shift_id stamped on every OEE event
    PIS_API_TOKEN    optional  shared bearer token for PIS API auth

Usage:
    MES_BASE_URL=http://localhost:8000 PIS_BASE_URL=http://localhost:8001 \
        python3 tools/pis_oee_reporter.py [--days 1 | --from-date D --to-date D] \
        [--workstation WS,WS] [--dry-run]
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

UTC = dt.timezone.utc


def _post_json(url: str, body: dict, *, headers: dict | None = None, timeout: float = 15.0) -> dict:
    """POST JSON, return the decoded response. Raises on HTTP/transport errors."""
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _post_form(url: str, form: dict, *, headers: dict | None = None, timeout: float = 15.0) -> dict:
    """POST form-encoded (Frappe method API), return the decoded response."""
    request = urllib.request.Request(
        url,
        data=urllib.parse.urlencode(form).encode("utf-8"),
        method="POST",
        headers=headers or {},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def pull_oee(mes_base_url: str, *, from_date: str | None, to_date: str | None,
             days: int | None, workstations: list[str] | None) -> dict:
    """Call mes_oee.api.get_oee and return its ``message`` payload."""
    url = mes_base_url.rstrip("/") + "/api/method/mes_oee.api.get_oee"
    form: dict = {}
    if from_date:
        form["from_date"] = from_date
    if to_date:
        form["to_date"] = to_date
    if days is not None:
        form["days"] = days
    if workstations:
        form["workstations"] = json.dumps(workstations)
    headers = {}
    api_key, api_secret = os.environ.get("MES_API_KEY"), os.environ.get("MES_API_SECRET")
    if api_key and api_secret:
        headers["Authorization"] = f"token {api_key}:{api_secret}"
    return _post_form(url, form, headers=headers, timeout=float(os.environ.get("PIS_TIMEOUT", "15"))).get("message") or {}


def build_events(oee: dict, from_date: str, to_date: str, *, shift_id: str | None = None) -> list[dict]:
    """One OEE_REPORTED event per workstation with a calculable result."""
    as_of = oee.get("as_of") or dt.datetime.now(UTC).isoformat()
    frozen = dt.date.fromisoformat(to_date) < dt.datetime.now(UTC).date()
    window_start = f"{from_date}T00:00:00+00:00"
    window_end = f"{to_date}T23:59:59+00:00"

    events = []
    for station in oee.get("stations") or []:
        name = station.get("workstation")
        if not name:
            continue
        oee_value = station.get("oee")
        if oee_value is None:
            continue  # MES could not calculate it; issues carry the reason — nothing to report
        payload = {
            "oee_pct": round(float(oee_value) * 100.0, 2),
            "availability": station.get("availability"),
            "performance": station.get("performance"),
            "quality": station.get("quality"),
            "good_units": station.get("good_units"),
            "total_units": station.get("total_units"),
            "rejected_units": station.get("rejected_units"),
            "engine_version": oee.get("engine_version"),
            "calculated_at": as_of,
            "is_frozen": frozen,
        }
        digest = hashlib.sha1(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:10]
        event = {
            "event_id": f"MES-OEE:{name}:{from_date}:{to_date}:{digest}",
            "source_system": "MES",
            "event_type": "OEE_REPORTED",
            "resource_id": name,
            "payload": payload,
            "occurred_at": as_of,
            "window_start": window_start,
            "window_end": window_end,
        }
        if shift_id:
            event["shift_id"] = shift_id
        events.append(event)
    return events

def _pis_auth_headers() -> dict:
    token = (os.environ.get("PIS_API_TOKEN") or "").strip()
    return {"Authorization": f"Bearer {token}"} if token else {}

def push_events(pis_base_url: str, events: list[dict]) -> dict:
    url = pis_base_url.rstrip("/") + "/api/v1/events"
    return _post_json(
        url,
        {"events": events},
        headers=_pis_auth_headers(),
        timeout=float(os.environ.get("PIS_TIMEOUT", "15")),
    )

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    window = parser.add_mutually_exclusive_group()
    window.add_argument("--days", type=int, default=None, help="last N days up to now (default 1)")
    window.add_argument("--from-date", default=None, help="YYYY-MM-DD (with --to-date)")
    parser.add_argument("--to-date", default=None, help="YYYY-MM-DD")
    parser.add_argument("--workstation", default=None, help="comma-separated workstation filter")
    parser.add_argument("--shift-id", default=os.environ.get("PIS_SHIFT_ID"),
                        help="canonical factory shift_id (e.g. A, B, N); default PIS_SHIFT_ID")
    parser.add_argument("--dry-run", action="store_true", help="print events instead of pushing")
    args = parser.parse_args(argv)

    mes_base_url = os.environ.get("MES_BASE_URL")
    pis_base_url = os.environ.get("PIS_BASE_URL")
    if not mes_base_url or not pis_base_url:
        parser.error("MES_BASE_URL and PIS_BASE_URL are required")
    if bool(args.from_date) != bool(args.to_date):
        parser.error("--from-date and --to-date must be given together")

    today = dt.datetime.now(UTC).date()
    from_date = args.from_date or (today - dt.timedelta(days=(args.days or 1) - 1)).isoformat()
    to_date = args.to_date or today.isoformat()
    raw_workstations = (args.workstation or "").split(",")
    workstations = [w.strip() for w in raw_workstations if w.strip()] or None

    oee = pull_oee(mes_base_url, from_date=from_date, to_date=to_date,
                   days=None if args.from_date else args.days, workstations=workstations)
    shift_id = (args.shift_id or "").strip() or None
    events = build_events(oee, from_date, to_date, shift_id=shift_id)
    if not events:
        print(f"no calculable workstation OEE for {from_date}..{to_date} "
              f"(issues: {[i.get('code') for i in oee.get('issues') or []]})")
        return 0

    if args.dry_run:
        print(json.dumps(events, indent=2))
        return 0

    try:
        result = push_events(pis_base_url, events)
    except urllib.error.HTTPError as exc:
        print(f"PIS rejected the batch: HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')[:400]}",
              file=sys.stderr)
        return 1
    except (urllib.error.URLError, OSError) as exc:
        print(f"cannot reach PIS at {pis_base_url}: {exc}", file=sys.stderr)
        return 1
    print(f"reported {len(events)} workstation OEE event(s) for {from_date}..{to_date}: "
          f"accepted={result.get('accepted')} duplicates={result.get('duplicates')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
