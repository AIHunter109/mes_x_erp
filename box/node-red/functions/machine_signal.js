// LATER, for real machines: a machine signal -> the MES action on that station's job.
// Expected input: topic machines/<workstation>/signal, payload {"signal": "cycle_start" | "cycle_stop", "good": <n>}
// (from MQTT once a broker exists, or from the "simulate" inject nodes now).
// Output: the request for ERPNext's mes_sf_progress (the same call the Shopfloor page makes, with the same checks).
// The "POST mes_sf_progress" node after this is DISABLED: it needs an ERPNext API key for a Node-RED user first.
const parts = String(msg.topic || "").split("/");
const ws = parts.length >= 3 ? parts.slice(1, -1).join("/") : (msg.payload && msg.payload.workstation);
const sig = (msg.payload && msg.payload.signal) || "";
const station = (flow.get("stations") || {})[ws];
const jobs = Object.values(flow.get("jobs") || {}).filter((j) => j.workstation === ws);

let body = null, why = "";
if (sig === "cycle_start") {
    const job = jobs.find((j) => j.state === "paused") || jobs.find((j) => j.state === "open");
    if (station && station.state === "running") why = "already running " + station.job_card;
    else if (!job) why = "no open job on " + ws + " that Node-RED knows of";
    else body = { job_card: job.job_card, action: "start" };
} else if (sig === "cycle_stop") {
    if (!station || station.state !== "running") why = ws + " is not running";
    else body = { job_card: station.job_card, action: "pause", qty: Number(msg.payload.good || 0) };
} else {
    why = "unknown signal " + JSON.stringify(sig);
}
if (!body) {
    node.status({ fill: "yellow", shape: "ring", text: ws + ": " + why });
    node.warn("machine signal ignored: " + why);
    return null;
}
node.status({ fill: "blue", shape: "dot", text: ws + ": " + body.action + " " + body.job_card });
return { topic: "erpnext/mes_sf_progress", payload: body, headers: { "Content-Type": "application/json" } };
