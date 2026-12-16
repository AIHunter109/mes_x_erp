// One Job Card event from ERPNext -> the state of that job and of its workstation, kept in flow context:
//   flow "jobs"     { <job_card>: {job_card, workstation, work_order, operation, item_code, state, since, ...} }
//   flow "stations" { <workstation>: {workstation, state, job_card, since, updated} }
// Sends one message per workstation whose state changed (topic mes/<workstation>/job), for the debug sidebar now and
// for MQTT (retained) once a broker exists. GET /mes/status reads the same context.
const p = msg.payload || {};
if (!p.job_card || !p.workstation) return null;

// What one Job Card is doing right now, from the webhook body (see mes_web/node_red.py for every field).
// Return one of: "running" | "paused" | "open" | "done" | "cancelled"
function deriveState(p) {
    // TODO(human): decide the job's state from p.docstatus (0 draft, 1 submitted, 2 cancelled), p.open_logs
    // (time logs with a start and no end yet), p.is_paused, p.completed_qty and p.status.
    return "open";
}

const jobs = flow.get("jobs") || {};
const stations = flow.get("stations") || {};
const state = deriveState(p);
const prev = jobs[p.job_card];
jobs[p.job_card] = {
    job_card: p.job_card, workstation: p.workstation, work_order: p.work_order, operation: p.operation,
    item_code: p.item_code, state: state, erpnext_status: p.status, qty: p.for_quantity, completed_qty: p.completed_qty,
    since: state === "running" ? p.running_since : (prev && prev.state === state ? prev.since : p.modified),
    updated: p.modified,
};

// A workstation runs one job at a time: it is "running" if any of its jobs runs, else "idle".
// (If two jobs were open on one station at once, the newest running one wins.)
const out = [];
const touched = new Set([p.workstation, prev && prev.workstation].filter(Boolean));
for (const ws of touched) {
    const running = Object.values(jobs).filter((j) => j.workstation === ws && j.state === "running")
        .sort((a, b) => String(b.since).localeCompare(String(a.since)))[0];
    const next = running
        ? { workstation: ws, state: "running", job_card: running.job_card, work_order: running.work_order,
            operation: running.operation, item_code: running.item_code, since: running.since }
        : { workstation: ws, state: "idle", job_card: null, since: (stations[ws] && stations[ws].state === "idle") ? stations[ws].since : p.modified };
    const was = stations[ws];
    next.updated = p.modified;
    stations[ws] = next;
    if (!was || was.state !== next.state || was.job_card !== next.job_card) {
        out.push({ topic: "mes/" + ws + "/job", retain: true, payload: next });
    }
}
// Finished or cancelled jobs are dropped once their station is updated, so the context does not grow forever.
if (state === "done" || state === "cancelled") delete jobs[p.job_card];
flow.set("jobs", jobs);
flow.set("stations", stations);
node.status({ fill: state === "running" ? "green" : "grey", shape: "dot", text: p.workstation + ": " + state });
return [out];
