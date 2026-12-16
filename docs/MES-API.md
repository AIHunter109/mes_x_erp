# MES API

Every call is `POST /api/method/<method>` with `Content-Type: application/json`.
Frappe answers `{"message": ...}`. Auth: session cookie + `X-Frappe-CSRF-Token`,
or `Authorization: token <key>:<secret>`. Ratios are fractions (0.873 = 87.3 %);
`null` means "cannot be calculated" with the reason in `issues`.

## OEE (app `mes_oee`)

| Method | Args | Returns |
|---|---|---|
| `mes_oee.api.get_oee` | `from_date`, `to_date`, `days`, `workstations[]` | plant + per-station A/P/Q/OEE |
| `mes_oee.api.get_workstation_oee` | `workstation`, `from_date`, `to_date`, `days` | one station + per-day engine results |
| `mes_oee.api.get_oee_board` | `from_date`, `to_date`, `days`, `workstations[]` | get_oee + series + current state |

Permission: read on Workstation, Job Card, Downtime Entry.

## MES methods (Server Scripts in `box/erpnext/server_scripts/`)

`mes_work_orders`, `mes_work_order_detail`, `mes_work_order_action`, `mes_create_plan`,
`mes_schedule_board`, `mes_reschedule_job_card`, `mes_workstation_load`,
`mes_workstation_queue`, `mes_sf_dashboard`, `mes_sf_badge`, `mes_sf_admin`,
`mes_wf_discover`, `mes_wf_workflow` — implemented in that folder, installed by
`box/setup/mesbox.py web`.

## Tests

    node tools/check_web_pages.js
    node tools/check_web_live.js https://<site> <email> <password> --expect-oee
