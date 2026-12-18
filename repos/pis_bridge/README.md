# pis_bridge — inbound webhook receiver for the Production Intelligence System

A small Frappe app that terminates the PIS → ERPNext webhook leg: it stores
every **finalized snapshot** PIS emits, idempotently.

PIS (the `pis/` service in the parent repository) freezes schedule-vs-actual
snapshots and pushes them as `SNAPSHOT_FINALIZED` events. This app is the
receiving end: one whitelisted endpoint, one DocType, no outbound calls.

## Contract

    POST /api/method/pis_bridge.api.receive_snapshot
    Authorization: token <api_key>:<api_secret>
    X-Event-Id: SNAPSHOT_FINALIZED:<snapshot_key>
    Content-Type: application/json

    {
      "event_id": "SNAPSHOT_FINALIZED:<snapshot_key>",
      "topic": "SNAPSHOT_FINALIZED",
      "source": "PIS",
      "emitted_at": "2026-12-18T14:05:00+00:00",
      "snapshot": { "snapshot_key": "...", "scope_type": "...", "scope_id": "...",
                    "window_start": "...", "window_end": "...", ... }
    }

- **Auth**: the method is *not* guest-accessible. Create an ERPNext API user
  (or use Administrator's key/secret) and give the pair to PIS as
  `ERPNEXT_WEBHOOK_TOKEN=<key>:<secret>`.
- **Idempotency**: rows are keyed by `event_id` (unique, and `snapshot_key`
  is unique too). A repeated delivery — network retry, or a re-frozen
  snapshot under the same key — *updates* the existing `PIS Snapshot` and
  returns `{"status": "updated"}` instead of creating a duplicate.
- **Validation**: wrong topic, missing/mismatched `event_id` vs `X-Event-Id`
  header, missing scope fields or unparsable timestamps are rejected with an
  error (never stored). Timestamps are normalized to naive UTC because
  ERPNext stores naive datetimes; PIS always sends explicit-UTC ISO-8601.
- PIS treats any 2xx as delivery success (`SENT`) and everything else as
  `FAILED` (retried up to `ERPNEXT_WEBHOOK_MAX_ATTEMPTS`), so the receiver
  must not swallow errors.

The wire contract itself lives in `pis_bridge/payload.py` (pure Python,
frappe-free, unit-tested in `tests/test_payload.py`); `pis_bridge/api.py`
only does the frappe upsert around it.

## Install

Standard Frappe app on a normal bench:

    bench get-app /path/to/pis_bridge
    bench --site <site> install-app pis_bridge

Note: some bench builds (e.g. the `frappe/erpnext:v16` docker image) mis-resolve
a local path in `get-app` as a registry app name. There, install manually —
the three things `get-app` does for a local dir:

    cp -r /path/to/pis_bridge <bench>/apps/pis_bridge
    <bench>/env/bin/pip install -e <bench>/apps/pis_bridge   # creates the .pth
    echo pis_bridge >> <bench>/sites/apps.txt
    bench --site <site> install-app pis_bridge

The site hostname matters: Frappe resolves the site from the request `Host`
header, so name the site (or the reverse proxy) exactly what the PIS
`ERPNEXT_WEBHOOK_URL` points at (e.g. `http://pisbridge:8000/...` → site
`pisbridge`). Then create an API credential pair for the webhook sender:

    bench --site <site> execute frappe.core.doctype.user.user.generate_keys \
        --kwargs '{"user": "Administrator"}'

…and paste `<api_key>:<api_secret>` into PIS as `ERPNEXT_WEBHOOK_TOKEN`.

## Tests

Pure-Python contract tests, no site needed:

    python -m unittest discover -s tests -v