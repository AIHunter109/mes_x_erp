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

## Disposable bench verification (2026-12-23)

- On the non-`comp_demo` `pisbridge` site, the `pis_bridge` app installed after
  Flow Agent sync was made optional when no Flow Model is enabled.
- The four PIS Flow Tools and `production-rundown` Flow Skill are registered.
  The `production-analyst` Flow Agent is not registered until a Flow Model is
  configured; run `bench --site pisbridge migrate` afterward.
- The finalized `LINE-1` snapshot was received once. Re-freezing it returned
  `SENT` with an idempotent skip, and the `PIS Snapshot` count remained one.

## Frappe Flow tools, agent & skill

On `bench migrate` / `install-app` the app registers (Frappe Flow, v16.62+):

- Imported Flow Tools `pis_bridge/pis_current_schedule` (latest successful APS
  schedule via PIS `GET /api/v1/schedule/current`),
  `pis_bridge/pis_schedule_variance`, `pis_bridge/pis_oee_reference` and
  `pis_bridge/pis_downtime` (live PIS summary API pulls, always provisional)
  and `pis_bridge/pis_frozen_snapshots` (direct `PIS Snapshot` read, no PIS
  call). All Flow traffic goes to PIS only — never to APS directly.
- Flow Agent `pis_bridge/production-analyst` and Flow Skill
  `pis_bridge/production-rundown` (`skills/production-rundown/SKILL.md`).
- A Flow Model is optional for installing the webhook receiver. If none is
  configured or enabled, Flow Agent sync is skipped with a warning; after
  configuring a model, run `bench --site <site> migrate` to register the agent.

Config in `site_config.json` (all optional):

| key | default | purpose |
|---|---|---|
| `pis_api_base_url` | `http://pis-backend:8000` (env `PIS_API_BASE_URL`) | PIS base URL reachable from the bench |
| `pis_api_token` | unset (env `PIS_API_TOKEN`) | sent as `Authorization: Bearer`; must match PIS `PIS_API_TOKEN` when enabled |
| `pis_api_timeout` | `10` | HTTP timeout seconds for live summaries |
| `pis_flow_model` | first enabled `Flow Model` | model name for the code-declared agent |

Freshness contract: live tools return `is_frozen: false`, `provisional: true` and a
`freshness` block (`calculated_at`, `as_of`, `age_seconds`, `disclosure`). When the
PIS body carries an explicit `as_of` (e.g. the APS run completion time behind
`pis_current_schedule`), it is preserved as `as_of` — the source snapshot time —
instead of being overwritten with the retrieval time; `calculated_at` remains
when PIS computed the body. Frozen rows are `CONFIRMED_FROZEN` only when
`is_finalized` is true; otherwise `UNCONFIRMED`.
Chat users need read permission on `PIS Snapshot` (System Manager by default).