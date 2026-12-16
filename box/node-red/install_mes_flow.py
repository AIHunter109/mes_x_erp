"""Install the MES <-> Node-RED link: the ERPNext Job Card webhook and the "MES" tab in Node-RED.

    python box/node-red/install_mes_flow.py                 # live demo: comp_demo-bench-1 / site frontend / :1880
    python box/node-red/install_mes_flow.py --check         # only test what is installed
    python box/node-red/install_mes_flow.py --flow-only     # rebuild the tab from functions/*.js, keep the webhook

What it does (safe to run again):
1. In ERPNext (needs the mes_web app): mes_web.node_red.ensure_webhook -> Webhook "MES Job Card to Node-RED",
   every Job Card change, signed with a secret.
2. In Node-RED: adds or replaces ONLY the tab with id TAB_ID through the Admin API (POST /flow, PUT /flow/<id>).
   The other tabs (the demo's Sales Invoice / Shopify flows) are not read, changed or redeployed.
3. Checks: an unsigned POST is refused (401) and GET /mes/status answers.

The function nodes' code lives in functions/*.js (edit there, then run with --flow-only); editing it in the Node-RED
editor works too, but the next install overwrites it.
"""
import argparse
import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
TAB_ID = "6d65730000000001"  # "mes" + counter: fixed, so re-installs replace the tab instead of adding a copy
BROKER_ID = "6d65730000000b01"


def fn(name: str) -> str:
    return (HERE / "functions" / f"{name}.js").read_text(encoding="utf-8")


def build_flow(secret: str) -> dict:
    """The MES tab. Node ids are fixed so a re-install is an update, not a duplicate."""
    z = TAB_ID

    def nid(n: int) -> str:
        return f"6d657300000001{n:02x}"

    def node(n, type_, x, y, wires=None, **kw):
        d = {"id": nid(n), "type": type_, "z": z, "x": x, "y": y, **kw}
        if wires is not None:
            d["wires"] = wires
        return d

    def group(n, name, nodes, x, y, w, h, color):
        return {"id": nid(n), "type": "group", "z": z, "name": name, "style": {"label": True, "color": color},
                "nodes": [nid(i) for i in nodes], "x": x, "y": y, "w": w, "h": h}

    func_common = {"outputs": 1, "timeout": 0, "noerr": 0, "initialize": "", "finalize": "", "libs": []}
    nodes = [
        # --- 1. ERPNext -> Node-RED: Job Card events --------------------------------------------------------------
        node(1, "http in", 170, 120, [[nid(2)]], name="POST /mes/job-card (ERPNext webhook)", url="/mes/job-card",
             method="post", upload=False, skipBodyParsing=True, swaggerDoc="", g=nid(80)),
        node(2, "function", 430, 120, [[nid(3)], [nid(4)]], name="verify signature", func=fn("verify_signature"),
             **{**func_common, "outputs": 2, "libs": [{"var": "crypto", "module": "crypto"}]}, g=nid(80)),
        node(4, "http response", 650, 180, [], name="reply to ERPNext", statusCode="", headers={}, g=nid(80)),
        node(3, "function", 660, 120, [[nid(5), nid(6)]], name="job card -> station state", func=fn("job_card_state"),
             **func_common, g=nid(80)),
        node(5, "debug", 920, 100, None, name="station changed", active=True, tosidebar=True, console=False,
             tostatus=True, complete="payload", targetType="msg", statusVal="payload.state", statusType="msg", g=nid(80)),
        node(6, "mqtt out", 930, 160, None, name="mes/<ws>/job (retained) - later", topic="", qos="1", retain="",
             respTopic="", contentType="", userProps="", correl="", expiry="", broker=BROKER_ID, d=True, g=nid(80)),
        # --- 2. Read the status --------------------------------------------------------------------------------------
        node(10, "http in", 170, 300, [[nid(11)]], name="GET /mes/status", url="/mes/status", method="get",
             upload=False, skipBodyParsing=False, swaggerDoc="", g=nid(81)),
        node(11, "function", 420, 300, [[nid(12)]], name="read status", func=fn("read_status"), **func_common,
             g=nid(81)),
        node(12, "http response", 640, 300, [], name="", statusCode="", headers={"Content-Type": "application/json"},
             g=nid(81)),
        # --- 3. Machine signals: ready for MQTT, off until a broker and an API key exist ---------------------------------
        node(20, "mqtt in", 180, 460, [[nid(23)]], name="machines/+/signal - later", topic="machines/+/signal",
             qos="1", datatype="json", broker=BROKER_ID, nl=False, rap=True, rh=0, inputs=0, d=True, g=nid(82)),
        node(21, "inject", 180, 520, [[nid(23)]], name="simulate cycle_start", props=[
            {"p": "topic", "vt": "str"}, {"p": "payload"}], repeat="", crontab="", once=False, onceDelay=0.1,
             topic="machines/WORKSTATION/signal", payload='{"signal":"cycle_start"}', payloadType="json", g=nid(82)),
        node(22, "inject", 180, 580, [[nid(23)]], name="simulate cycle_stop (1 good)", props=[
            {"p": "topic", "vt": "str"}, {"p": "payload"}], repeat="", crontab="", once=False, onceDelay=0.1,
             topic="machines/WORKSTATION/signal", payload='{"signal":"cycle_stop","good":1}', payloadType="json",
             g=nid(82)),
        node(23, "function", 450, 520, [[nid(24), nid(25)]], name="signal -> MES action", func=fn("machine_signal"),
             **func_common, g=nid(82)),
        node(24, "debug", 720, 480, None, name="would call mes_sf_progress", active=True, tosidebar=True,
             console=False, tostatus=False, complete="payload", targetType="msg", statusVal="", statusType="auto",
             g=nid(82)),
        node(25, "http request", 730, 540, [[]], name="POST mes_sf_progress - needs API key", method="POST",
             ret="obj", paytoqs="ignore", url="http://bench:8000/api/method/mes_sf_progress", tls="", persist=False,
             proxy="", insecureHTTPParser=False, authType="", senderr=False, headers=[], d=True, g=nid(82)),
        node(30, "comment", 200, 40, None, name="Read me", info=(
            "MES <-> machines. Installed by box/node-red/install_mes_flow.py (edits here are overwritten by the next "
            "install: change box/node-red/functions/*.js instead).\n\n"
            "1. ERPNext sends every Job Card change to POST /mes/job-card (Webhook 'MES Job Card to Node-RED', signed "
            "with MES_WEBHOOK_SECRET from this tab's environment). Node-RED keeps the state per job and workstation.\n"
            "2. GET http://localhost:1880/mes/status[?workstation=...] shows it.\n"
            "3. Later: MQTT machine signals -> mes_sf_progress. Needs an MQTT broker (edit the 'MES broker' config "
            "node) and an ERPNext API key for a Node-RED user (Authorization header on the disabled request node). "
            "Then enable the disabled nodes.")),
        group(80, "1. ERPNext -> Node-RED: Job Card events (signed webhook)", [1, 2, 3, 4, 5, 6], 34, 79, 1032, 142,
              "#0070c0"),
        group(81, "2. Read status: GET /mes/status", [10, 11, 12], 34, 259, 712, 82, "#0070c0"),
        group(82, "3. Machine signals -> MES (later: MQTT + API key; greyed nodes are disabled)",
              [20, 21, 22, 23, 24, 25], 34, 419, 912, 202, "#777777"),
    ]
    configs = [
        {"id": BROKER_ID, "type": "mqtt-broker", "z": z, "name": "MES broker (not set up yet)", "broker": "mosquitto",
         "port": "1883", "clientid": "", "autoConnect": True, "usetls": False, "protocolVersion": "4",
         "keepalive": "60", "cleansession": True, "autoUnsubscribe": True, "birthTopic": "", "closeTopic": "",
         "willTopic": ""},
    ]
    return {
        "id": TAB_ID,
        "label": "MES",
        "info": "MES <-> machines: Job Card status from ERPNext now, machine signals (MQTT) later.",
        "env": [{"name": "MES_WEBHOOK_SECRET", "type": "cred", "value": secret}],
        "nodes": nodes,
        "configs": configs,
    }


def http(method: str, url: str, body=None, headers=None):
    data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Content-Type": "application/json", "Node-RED-Deployment-Type": "flows", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def ensure_webhook(a) -> str:
    kwargs = repr({"url": a.hook_url})
    cmd = ["docker", "exec", a.bench_container, "bash", "-lc",
           f"cd /home/frappe/frappe-bench && bench --site {a.site} execute mes_web.node_red.ensure_webhook "
           f"--kwargs \"{kwargs}\""]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"ensure_webhook failed (is mes_web installed on {a.site}?):\n{r.stdout}\n{r.stderr}")
    out = r.stdout[r.stdout.find("{"):]
    info = json.loads(out)
    print(f"ok    ERPNext webhook '{info['name']}' -> {info['url']}")
    return info["secret"]


def current_secret(a) -> str:
    cmd = ["docker", "exec", a.bench_container, "bash", "-lc",
           f"cd /home/frappe/frappe-bench && bench --site {a.site} execute frappe.client.get_password "
           f"--args \"['Webhook', 'MES Job Card to Node-RED', 'webhook_secret']\""]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("no webhook yet: run without --flow-only first\n" + r.stderr)
    return r.stdout.strip().strip('"')


def install_flow(a, secret: str) -> None:
    flow = build_flow(secret)
    code, _ = http("GET", f"{a.node_red}/flow/{TAB_ID}")
    if code == 404:
        code, text = http("POST", f"{a.node_red}/flow", flow)
    else:
        code, text = http("PUT", f"{a.node_red}/flow/{TAB_ID}", flow)
    if code not in (200, 204):
        sys.exit(f"Node-RED refused the MES tab (HTTP {code}): {text}")
    print(f"ok    Node-RED tab 'MES' ({TAB_ID}) deployed at {a.node_red}")


def check(a) -> bool:
    good = True
    code, _ = http("POST", f"{a.node_red}/mes/job-card", {"job_card": "x", "workstation": "y"})
    good &= code == 401
    print(f"{'ok  ' if code == 401 else 'FAIL'}  unsigned POST /mes/job-card -> {code} (want 401)")
    code, text = http("GET", f"{a.node_red}/mes/status")
    good &= code == 200
    print(f"{'ok  ' if code == 200 else 'FAIL'}  GET /mes/status -> {code} {text[:300]}")
    return good


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bench-container", default="comp_demo-bench-1")
    ap.add_argument("--site", default="frontend")
    ap.add_argument("--node-red", default="http://localhost:1880", help="Node-RED as this PC reaches it")
    ap.add_argument("--hook-url", default="http://node-red:1880/mes/job-card",
                    help="Node-RED as the ERPNext container reaches it (same Docker network: node-red:1880)")
    ap.add_argument("--flow-only", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    if not a.check:
        secret = current_secret(a) if a.flow_only else ensure_webhook(a)
        install_flow(a, secret)
    sys.exit(0 if check(a) else 1)


if __name__ == "__main__":
    main()
