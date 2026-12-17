// ERPNext -> Node-RED: accept a Job Card webhook only if ERPNext signed it.
// The http-in node has "skip body parsing" on, so msg.payload is the raw body: the signature covers those exact bytes
// (ERPNext signs frappe.as_json(data); re-serialising the parsed JSON in JS would not give the same bytes).
// Output 1: the parsed event -> state. Output 2: the HTTP reply (200, 400 or 401) -> http response.
const secret = env.get("MES_WEBHOOK_SECRET") || "";
const raw = Buffer.isBuffer(msg.payload) ? msg.payload : Buffer.from(String(msg.payload || ""), "utf8");
const sent = Buffer.from(String(msg.req.headers["x-frappe-webhook-signature"] || ""));
const want = Buffer.from(crypto.createHmac("sha256", secret).update(raw).digest("base64"));
const reply = (code, body) => ({ _msgid: msg._msgid, res: msg.res, statusCode: code, payload: body });

if (!secret || sent.length !== want.length || !crypto.timingSafeEqual(sent, want)) {
    node.warn("Job Card webhook refused: missing or wrong signature");
    return [null, reply(401, { ok: false, error: "bad signature" })];
}
let event;
try {
    event = JSON.parse(raw.toString("utf8"));
} catch (e) {
    return [null, reply(400, { ok: false, error: "body is not JSON" })];
}
node.status({ fill: "green", shape: "dot", text: event.job_card + " " + new Date().toLocaleTimeString() });
return [{ topic: "erpnext/job_card", payload: event }, reply(200, { ok: true })];
