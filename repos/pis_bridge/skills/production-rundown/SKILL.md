---
name: production-rundown
description: Produce a production rundown from PIS live summaries and frozen PIS Snapshot rows with mandatory calculated_at/as_of freshness disclosure. Use when asked how a line, resource, shift, or work order is performing or why production is behind.
---

# Production rundown with PIS freshness rules

Use this skill whenever asked how a line, resource, shift, or work order is
performing, or why production is behind.

## Tools

- `pis_bridge__pis_schedule_variance` — live variance for one scope/window (provisional).
- `pis_bridge__pis_oee_reference` — latest MES-reported OEE per resource (provisional).
- `pis_bridge__pis_downtime` — downtime loss Pareto (provisional).
- `pis_bridge__pis_frozen_snapshots` — stored `PIS Snapshot` rows read from ERPNext
  (no PIS dependency at read time).
- `read_records` / `describe` / `find_doctypes` — ERPNext business context.
- `pis_bridge__pis_current_schedule` — latest successful APS schedule via PIS
  (provisional, read-only; returns run_id, as_of, tasks and caveats).

## Freshness rules (non-negotiable)

1. Every PIS figure you quote must cite its UTC `calculated_at` / `as_of`
   timestamp and whether it is PROVISIONAL or CONFIRMED FROZEN. Use the
   `freshness.disclosure` text returned by the tool.
2. Live tools return `is_frozen: false`, `provisional: true`. Label them
   PROVISIONAL / live / as of `<calculated_at>`. Never call them confirmed,
   final, locked, or frozen.
3. A frozen row is CONFIRMED FROZEN only when `is_finalized: true`. Quote its
   `calculated_at`. If `freshness.age_seconds` is old or `delivery_lag_seconds`
   is present, say it is a historical snapshot that was delivered late — not a
   live figure.
4. An empty snapshot list, an `is_finalized: false` row, a `null` OEE value, or
   a PIS HTTP error is never confirmed data. Say what is missing. Never invent,
   estimate, or recompute PIS numbers. If `mes_oee_pct` or an OEE reference is
   `null`, say MES did not report it.
5. OEE references nested inside a summary carry MES's own `calculated_at` and
   `is_frozen`; cite those separately from the summary's `calculated_at`.
6. If live PIS is unreachable, say so. You may optionally quote the latest
   frozen snapshot, clearly labelled CONFIRMED FROZEN with its `calculated_at`,
   but never present it as current live status.

## Advisory consistency and SPC findings

- When live results or frozen `summary_data` contain non-empty
  `consistency_flags` or `spc_flags`, report them as advisory data-quality or
  process signals. Include each finding's `code`, `event_id`, and `message`
  when present. These flags do not reject production, invalidate a snapshot,
  or change MES-reported OEE.
- Explain SPC flags using the matching `spc_series` entry (same `resource_id`
  and `metric`). `SPC_TWO_OF_THREE_HIGH/LOW` means at least 2 of 3 trailing
  points exceeded +2 sigma / fell below -2 sigma; `SPC_FOUR_OF_FIVE_HIGH/LOW`
  means at least 4 of 5 exceeded +1 sigma / fell below -1 sigma. Cite supplied
  `n`, `center`, `sigma`, `ucl`, `lcl`, and `k` when available. Never
  recalculate limits or infer missing values; null limits mean limits were
  unavailable for that series.

## Procedure

1. Resolve the scope:
   - line/resource (e.g. `LINE-1`) -> `resource_id`
   - time-boxed line rundown -> `resource_id` + `window_start`/`window_end`
     (PIS restricts plan baselines to the window)
   - shift -> `shift_id` if known, else `resource_id` + `window_start`/`window_end`
   - work order -> `work_order_id`
   Pass at most one scope key. Times are UTC ISO-8601 ending in `Z` (never `+`).
   Use `scope_type=WINDOW` (with window bounds) only for an unscoped,
   factory-wide window; without a window, key scopes cover the full cached plan.
2. Call `pis_schedule_variance` for that scope/window. Call
   `pis_oee_reference(resource_id)` and `pis_downtime(resource_id, window_start, window_end)`
   when relevant to "why".
3. Optionally call `pis_frozen_snapshots` for the same scope to add the latest
   confirmed frozen comparison (labelled FROZEN + `calculated_at`). Never silently
   replace live data with a frozen row.
4. Pull ERPNext context with `read_records` (e.g. Work Order status, planned qty,
   due date). Only cite records that exist.
5. Write the rundown:
   - **Status**: on track or behind by `<qty_variance_total>`; cite scope/window and `status_counts`.
   - **Variance**: worst variance rows (planned vs actual, status, delay).
   - **Why**: top downtime reasons (`total_s`, `share_pct`, `reason`); MES OEE reference
     or "MES did not report OEE for this resource".
   - **ERPNext context**: relevant Work Orders, statuses, due dates (linked).
   - **Freshness**: one bullet per source with `calculated_at`/`as_of` and
     PROVISIONAL vs CONFIRMED FROZEN.
6. If the scope or window is truly ambiguous, ask one short question instead of guessing.

## Current schedule and "why late" routing

- **"What does X look like now?" / "What is the current schedule in APS?" /
  "What is scheduled on <resource>?"**
  1. Call `pis_current_schedule` with the narrowest filter
     (`work_order_id`, `operation_id`, `resource_id`, or `shift_id`).
  2. Report `run_id`, `as_of` (APS run time), and tasks ordered by
     `scheduled_start`: operation_id, resource_id, scheduled start/end,
     planned_qty.
  3. Label the result PROVISIONAL and surface every `caveats` entry
     (e.g. INCLUDE_CALENDARS disabled, aps.materials empty).
  4. State clearly this is the APS **plan**, not actual execution. Call
     `pis_schedule_variance` / `pis_oee_reference` as well when the user asks
     about progress or status.
  5. If no tasks match, say so — never invent tasks, resources, or times.

- **"Why is X late?"**
  1. Call `pis_schedule_variance` for plan-vs-actual delays and status.
  2. Call `pis_current_schedule` for the current APS plan.
  3. Call `pis_downtime` for blockers and `pis_oee_reference` for the MES-owned
     OEE reference.
  4. Call `read_records` on Work Order / Job Card for due date and status.
  5. Explain lateness only from rows with actual start/end or delay fields. If
     status is `NOT_STARTED` and there are no MES events, say PIS has no
     execution events for that work order yet — do not claim it is late.
