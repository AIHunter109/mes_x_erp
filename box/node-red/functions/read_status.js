// GET /mes/status                    -> every workstation and every open job Node-RED knows about
// GET /mes/status?workstation=<name> -> that workstation only (404 if no Job Card event has mentioned it yet)
// Node-RED only knows what ERPNext has sent since the flow was deployed; it does not ask ERPNext (no API key).
const stations = flow.get("stations") || {};
const jobs = flow.get("jobs") || {};
const ws = msg.payload && msg.payload.workstation;
if (ws) {
    msg.statusCode = stations[ws] ? 200 : 404;
    msg.payload = stations[ws]
        ? { station: stations[ws], jobs: Object.values(jobs).filter((j) => j.workstation === ws) }
        : { error: "no Job Card event for workstation " + ws + " since Node-RED started" };
} else {
    msg.statusCode = 200;
    msg.payload = { stations: stations, jobs: jobs, at: new Date().toISOString() };
}
return msg;
