# Production Intelligence System (PIS) Architecture & Implementation Plan

**Stack:** Standalone Shop-Floor PIS (Dedicated Repo) + Root-Cause Dashboard + Existing `mes_oee` / `mes_web` + ERPNext + Frappe Flow

## 1. Executive Summary & Architectural Philosophy

### Core Principle: Build on What Exists, Keep Telemetry Decoupled, Zero AI in the PIS Core

A codebase audit confirmed that a working OEE calculation engine (`repos/mes_oee`), ERPNext/MES data adapter (`mes_oee/plant.py`), simulator test harness (`sim/apps/erpsim_session`), and embedded web dashboard (`repos/mes_web` at `/mes/plant-dashboard`) already exist. However, the current implementation recalculates OEE dynamically on request without frozen shift snapshots, edge/PLC collection, webhook timestamps, or Frappe Flow integration.

To scale this into a reliable **Production Intelligence System (PIS)** without overloading ERPNext's MariaDB or stalling management views on streamed data:

1. **Standalone Shop-Floor PIS (`manufacturing-pis` — Dedicated Repo, Zero AI Agent):** Owns real-time machine ingestion, time-series storage, frozen shift/day OEE snapshots, explicit webhook/event timestamps (`occurred_at`, `window_start`, `window_end`, `calculated_at`), and a **dedicated PIS Root-Cause Dashboard** that clearly displays which machines, alarm codes, and downtime/defect reasons caused issues. **No raw telemetry is streamed to ERPNext.**
2. **Existing `mes_oee` + `mes_web` (ERPNext/MES Layer):** Reuses the proven A/P/Q/OEE formulas (`mes_oee/engine/calc.py`), cycle standards, downtime rules, and ERPNext/MES table mappings (`Workstation`, `Job Card`, `Downtime Entry`, `MES Defect Report`) so calculation logic stays consistent across systems.
3. **Frappe Flow (Interim Executive Rundown Layer on ERPNext):** Acts as a temporary stand-in for the shop-floor manager to give upper management a quick, plain-English rundown of shift performance, active bottlenecks, and at-risk orders—bridging the gap until the shop-floor team completes and delivers their full diagnostic report.

## 2. Current Baseline vs. Target Gap Analysis (From Codebase Audit)

| Component | What Already Exists | Identified Gaps to Address | Target Owner |
| :--- | :--- | :--- | :--- |
| **OEE Math & Rules Engine** | `repos/mes_oee/mes_oee/engine/calc.py`, `config.py`, `events.py`, `spc.py` — complete A/P/Q/OEE segmentation, loss Pareto, Nelson/SPC checks, and data-quality flags. | Values are recalculated on every request (never frozen); missing cycle standards leave Performance/OEE `null`; SPC/consistency analytics are not exposed to the main API. | **Shared calculation rules** reused in Standalone PIS & `mes_oee`. |
| **ERPNext/MES Data Adapter** | `repos/mes_oee/mes_oee/plant.py` + `OEE Settings`, `OEE Cycle Standard`, `OEE Downtime Rule` reading `Workstation`, `Job Card`, `Downtime Entry`, `MES Defect Report`. | No persisted `OEE Summary` history table; no plant/line hierarchy or `include_in_plant_oee` filter; 31-day max API window; no item/work-order/shift filters. | **ERPNext / `mes_oee`** (configuration & ERP business context). |
| **Shop-Floor Ingestion & Resilience** | `sim/apps/erpsim_session` provides simulator event models (`machine.py`, `oee_feed.py`) useful for testing; `mes_sf_machine_issue.py` opens/closes Andon downtime entries. | No production MQTT, OPC-UA, Modbus, or PLC collector; no batch `record_events` / heartbeat ingestion; no timestamped disconnect-recovery queue. | **Standalone PIS (`manufacturing-pis`)**. |
| **Dashboards & Root-Cause UI** | `repos/mes_web` (`/mes/plant-dashboard`) displays live plant/station OEE, charts, and loss bars; `mes_sf_dashboard.py` shows non-OEE attainment/andon metrics. | `/mes/plant-dashboard` is tied to live ERPNext request-time APIs rather than a standalone, high-frequency root-cause & alarm timeline dashboard. | **Standalone PIS Dashboard** (shop floor) + **ERPNext Dashboard** (management KPIs). |
| **Automation, Webhooks & Frappe Flow** | `mes_oee.api.*` (`get_oee`, `get_oee_board`, `get_workstation_oee`) for authenticated ERPNext users. | Zero `scheduler_events`, cron jobs, outbound webhooks, service auth scopes, or Frappe Flow `@tool` / agent definitions; stale legacy tests/docs (`test_api.py`, `README.md`). | **PIS API Gateway** + **ERPNext / Frappe Flow**. |

## 3. Responsibility Matrix (What Goes Where)

| Capability / Metric | Primary Owner | Data Flow to ERPNext / Frappe Flow | Why This Split Works |
| :--- | :--- | :--- | :--- |
| **Raw Machine Telemetry** (temperatures, RPM, cycle ticks, PLC states) | **Standalone PIS Edge Collector + Time-Series DB** (`manufacturing-pis`) | **Never streamed to ERPNext.** Kept strictly in the PIS historian. | Prevents MariaDB write contention and keeps plant collection resilient during network drops. |
| **OEE, Cycle Time, SPC & Fault Categorization** | **Standalone PIS Calculation Engine** (reusing `mes_oee` rules) | **Calculated & frozen per shift/window.** Exposed via lightweight REST summary endpoints. | Deterministic, auditable math; frozen snapshots ensure historical shift numbers never drift. |
| **Issue & Root-Cause Visibility** (Top downtime causes, defect/alarm Pareto, fault timelines) | **Dedicated PIS Dashboard** (Zero AI Agent) | **None required.** Reads directly from the PIS database. | Gives engineers and supervisors immediate visual root-cause clarity without LLM latency or guesswork. |
| **Management High-Level KPIs** (Shift OEE %, Output vs. Plan, Scrap Rate) | **ERPNext Dashboards / Scheduled Digest** | **Pre-aggregated, timestamped summaries** synced at shift close or via cached API call. | Instant loading for management; zero waiting on streaming queries. |
| **Interim Executive Rundown** (Quick shift summary & order impact before full shop-floor sign-off) | **Frappe Flow Agent (on ERPNext)** | **Pulls pre-calculated PIS summary API** + cross-references ERPNext `Work Order`, `Job Card` & `Stock Bin`. | Gives upper management a fast operational rundown while the shop-floor team investigates and prepares full diagnostics. |
| **Formal Shop-Floor Diagnostic & Corrective Action** | **Shop-Floor Manager / Engineering Team** (logged in ERPNext) | **Human-verified diagnostic** attached to `Issue` / `Asset Maintenance Log` / Shift Report. | Ensures final engineering sign-off and permanent corrective actions rest with accountable plant personnel. |

## 4. System Architecture, Timestamps & Disconnect Resilience

```
+-----------------------------------------------------------------------+
|          STANDALONE PIS REPO: manufacturing-pis (ZERO AI AGENT)       |
|                                                                       |
|  [PLCs / Sensors / SCADA / Andon]                                     |
|         |                                                             |
|         v  (OPC-UA / MQTT / Batch Ingest - High Frequency)            |
|  [Edge Collector & Local Buffer]  <-- Buffers locally on network drop |
|         |                                                             |
|         +---> [Time-Series & Snapshot DB]                             |
|         |      - Raw telemetry (retention-managed)                    |
|         |      - Frozen Shift / Day OEE Snapshots (versioned)         |
|         |            |                                                |
|         |            +---> [Dedicated PIS Root-Cause Dashboard]       |
|         |            |      (Live OEE, Fault Pareto, SPC, Timelines)  |
|         |            |                                                |
|         |            +---> [PIS Summary & Fault API]                  |
|         |                         |                                   |
|         |                         | (Pull: Timestamped JSON Summary)  |
|         v  (Push: Timestamped Webhooks + Retry Queue)                 |
+---------|-------------------------|-----------------------------------+
          |                         |
          | REST API / Webhook      | Custom Flow Tool (@tool)
          v                         v
+-----------------------------------------------------------------------+
|                  ERPNEXT, mes_oee & FRAPPE FLOW                       |
|                                                                       |
|  [ERPNext Core + mes_oee]                                             |
|   - Workstations, Cycle Standards, Downtime Rules, Job Cards, Defects |
|   - Frozen OEE Summary & Exception Log DocTypes (idempotent upserts)  |
|   - Management KPI Dashboard (Fast, pre-aggregated views)             |
|                                                                       |
|  [Frappe Flow Agent (Interim Shop-Floor Manager Rundown)]             |
|   - Pulls timestamped OEE & top issue causes from PIS API             |
|   - Checks staleness (`calculated_at` / `window_end`) before briefing |
|   - Checks at-risk Work Orders, Sales Orders & Stock Bins             |
|   - Generates quick executive rundown for upper management            |
|   - Flags open items awaiting full shop-floor diagnostic report       |
+-----------------------------------------------------------------------+
```

### Mandatory Timestamp & Disconnect-Recovery Contract

Because webhooks and API calls cross a network boundary between the plant PIS and ERPNext where disconnections, retries, and out-of-order deliveries can occur, **every webhook and summary payload must include**:

* **`event_id` (UUID / deterministic key):** Guarantees idempotency so retried webhooks after a network reconnect never double-count or create duplicate logs.
* **`occurred_at` (UTC ISO-8601):** When the shop-floor condition, alarm, or state change actually occurred on the plant floor.
* **`window_start` & `window_end` (UTC ISO-8601) + `shift_id`:** Exact period covered by the OEE, downtime, and defect metrics so dashboard and Flow numbers stay aligned.
* **`calculated_at` (UTC ISO-8601) + `engine_version` + `is_frozen`:** Indicates when the PIS computed the snapshot and whether the shift is locked (`true`) or still open (`false`).
* **`emitted_at` (UTC ISO-8601):** When the PIS dispatched the webhook, allowing ERPNext to detect sync lag after a disconnection.
* **Staleness Guardrail in Frappe Flow:** If `calculated_at` or `window_end` exceeds the expected freshness threshold due to a disconnect, Frappe Flow must explicitly disclose the timestamp (e.g., *"Data as of 06:15 UTC — sync delayed"*) rather than presenting stale metrics as live.

## 5. Repository & High-Level Codebase Structure

Keeping the standalone PIS in its **own dedicated repository** (`manufacturing-pis`) isolates shop-floor ingestion, time-series retention, and dashboard deployments from Frappe bench upgrades, while a thin Frappe app (`erpnext-pis-app` / `mes_oee` extensions) handles ERPNext sync and Frappe Flow tools.

```
# Repository 1: manufacturing-pis (Standalone PIS — Zero AI Agent)
manufacturing-pis/
├── db/                             # 1. Standalone Data & Snapshot Layer
│   ├── migrations/                 #    Time-series telemetry, frozen OEE snapshots, fault logs
│   ├── repositories/               #    Queries for shift summaries, Pareto counts, alarm windows
│   └── retention/                  #    Downsampling / archival policies for fast dashboard loads
│
├── services/                       # 2. Shop-Floor & Calculation Layer
│   ├── collectors/                 #    OPC-UA, MQTT, Modbus, PLC & batch event ingesters
│   ├── calculators/                #    OEE, A/P/Q, SPC & consistency logic (aligned with mes_oee)
│   ├── fault_tagger/               #    Rule-based mapping of PLC alarms/stops to issue categories
│   └── pushers/                    #    Outbound webhook dispatcher with local retry/outbox queue
│
├── api/                            # 3. API Gateway (for PIS Dashboard, ERPNext & Flow)
│   ├── routes/
│   │   ├── dashboard.py            #    Endpoints powering the dedicated PIS root-cause dashboard
│   │   ├── summaries.py            #    Compact, timestamped shift/line KPI & top-cause JSON
│   │   ├── ingest.py               #    Heartbeat & batch machine-event ingestion endpoints
│   │   └── webhooks.py             #    Inbound context from ERPNext (active Work Order/Shift)
│   ├── schemas/                    #    Pydantic DTOs enforcing timestamps & compact payloads
│   └── auth/                       #    Scoped service API tokens (read-only vs ingest)
│
├── dashboard/                      #    Dedicated PIS Root-Cause UI (OEE, Fault Pareto, Timelines)
└── tests/                          #    Unit tests using erpsim_session event fixtures

# Repository 2: erpnext-pis-app / repos/mes_oee (Thin Frappe Integration & Flow)
erpnext-pis-app/
└── pis_connector/
    ├── doctypes/                   #    Frozen OEE Summary Snapshot, Production Exception Log
    ├── api/                        #    Idempotent webhook receiver & service-scoped summary APIs
    ├── reports/                    #    ERPNext Script Reports joining PIS summaries + ERP orders
    ├── flow_tools/                 #    Custom @tool wrappers calling PIS summary endpoints
    ├── agents/                     #    Frappe Flow "Interim Rundown" agent prompt & staleness rules
    └── hooks.py                    #    Scheduled shift-end rundown & exception alert hooks
```

## 6. Phased Implementation Plan

### Phase 1: Stabilize Existing `mes_oee` & Launch ERP-Only Interim Rundowns (Weeks 1–2)

*Goal: Lock down baseline configuration and give upper management immediate shift rundowns from existing ERPNext/`mes_oee` data while the standalone PIS repo is stood up.*

* **Baseline Cleanup (`repos/mes_oee`):**
  * Populate production `OEE Cycle Standard` and `OEE Downtime Rule` records so Performance and OEE do not evaluate to `null`.
  * Fix stale test references (`test_api.py`, `test_board.py`) and align `README.md` with `mes_oee.api.*`.
  * Add a lightweight persisted `OEE Summary` snapshot DocType + scheduled shift-close job so past shift numbers are frozen with timestamps (`window_start`, `window_end`, `calculated_at`).
* **Frappe Flow Setup:**
  * Configure the **Interim Shop-Floor Rundown Agent** in Frappe Flow to read frozen/current `mes_oee` summaries alongside `Work Order`, `Job Card`, `Downtime Entry`, and `MES Defect Report` records, explicitly noting where shop-floor diagnostic sign-off is pending.

### Phase 2: Standalone PIS Repo, Root-Cause Dashboard & Timestamped Summary API (Weeks 3–5)

*Goal: Stand up `manufacturing-pis` with its zero-agent root-cause dashboard, local disconnect buffer, and timestamped summary API.*

* **PIS Side (`manufacturing-pis`):**
  * Port/align `mes_oee/engine/calc.py` and `spc.py` logic into `services/calculators/` and validate against `erpsim_session` fixtures.
  * Deploy collectors, local buffering, frozen shift snapshot storage, and the **Dedicated PIS Root-Cause Dashboard** (downtime Pareto, defect/alarm breakdown, SPC drift).
  * Expose `GET /api/v1/summaries/shift` returning compact, timestamped JSON:

    ```json
    {
      "event_id": "sum-line02-20261216-night-v1",
      "line_id": "LINE-02",
      "shift_id": "2026-12-16-Night",
      "window_start": "2026-12-15T22:00:00Z",
      "window_end": "2026-12-16T06:00:00Z",
      "calculated_at": "2026-12-16T06:01:12Z",
      "is_frozen": true,
      "engine_version": "1.2.0",
      "oee": 64.2,
      "availability": 72.0,
      "performance": 91.5,
      "quality": 97.4,
      "top_issue_causes": [
        {"cause": "Conveyor Jam (ALM-104)", "minutes": 48, "count": 6},
        {"cause": "Material Starvation", "minutes": 22, "count": 2}
      ],
      "data_quality_flags": [],
      "diagnostic_status": "Pending Shop-Floor Review"
    }
    ```

* **ERPNext / Flow Side:**
  * Build a custom `@tool(background=True)` wrapper (`get_pis_shift_summary`) with strict timeouts and staleness checks so Frappe Flow pulls pre-calculated metrics without streaming raw sensor data.

### Phase 3: Resilient Webhooks & Diagnostic Sign-Off Loop (Weeks 6–8)

*Goal: Connect major PIS threshold breaches to ERPNext with disconnect-safe webhooks and close the loop once the shop-floor team delivers their full diagnostic.*

* **Workflow:**
  * PIS pushes a timestamped webhook (`event_id`, `occurred_at`, `emitted_at`) via a persistent outbox/retry queue when a major threshold is breached (e.g., unplanned downtime $> 15\text{ mins}$ or OEE $< 70\%$).
  * ERPNext's idempotent webhook endpoint upserts a `Production Exception Log` marked **Pending Shop-Floor Diagnostic**.
  * Frappe Flow generates an interim management rundown assessing customer order (`Sales Order` / `Work Order`) and stock impact, disclosing data timestamps.
  * Once the shop-floor manager inspects the **Dedicated PIS Root-Cause Dashboard** and logs the full diagnostic in ERPNext, the exception updates to **Diagnostic Completed** with verified corrective actions.

## 7. Governance, Safety & Performance Guardrails

1. **Zero AI in the PIS Core:** Keep `manufacturing-pis` 100% deterministic (collectors, time-series/snapshot queries, rule-based fault tagging, and visual root-cause dashboards).
2. **Zero Raw Streaming to ERPNext:** Only frozen/pre-calculated shift summaries and threshold exception events cross the API boundary into ERPNext.
3. **Timestamps & Idempotency on Every Boundary:** Enforce `event_id`, `occurred_at`, `window_start`, `window_end`, `calculated_at`, and `emitted_at` across all webhooks and summary APIs so network disconnections never corrupt metrics or disguise stale data.
4. **Clear Accountability Boundary:** Frappe Flow's executive rundown is explicitly framed as an **interim operational brief**—never a substitute for the shop-floor manager's formal engineering diagnostic.
5. **Scoped Permissions & Timeouts:** Keep automated/scheduled Flow rundown agents read-only on ERPNext records and external summary APIs (plus posting notifications/draft briefs), with tight HTTP timeouts so an offline PIS never blocks ERPNext users.