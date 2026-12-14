"""Station Scan Demo for the web MES: one work order per MES workstation, plus a printable sheet with every barcode an
operator scans on it (badge, work order, each material unit, batch or item code).

Runs against the ERPNext the web MES is on (the simulator, http://localhost:8010 on the lucid-faraday build). It reads
that site's own stock, so every barcode on the sheet is a record there. Python 3.9+, standard library only.

  python make_station_demo.py --dry-run     plan only: shows the work orders and barcodes it would use, writes nothing
  python make_station_demo.py               creates and submits the work orders, then writes the sheet
  python make_station_demo.py --sheet-only MFG-WO-2026-00300 MFG-WO-2026-00301 ...
                                            rebuilds the sheet for work orders made earlier (nothing is created)

Options: --url (default http://localhost:8010), --key/--secret (default: ERP_API_KEY/ERP_API_SECRET, else the sim API
user in <ERPSIM_HOME>\\secrets\\sim-api.env), --qty (default 1), --start "YYYY-MM-DD HH:MM" (default tomorrow 08:00),
--out (default .\\out-<site>), --stop-older (stops the other open, never-started work orders that sit at the top of
the stations' lists, so the new ones are listed first; undo with Resume in ERPNext).

Output in --out: "Station Scan Demo.html" (open and print; a PDF is made too when Edge or Chrome is found),
station-scan-list.csv and work-orders.json.
"""
import argparse
import csv
import datetime
import html
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

PLANT_FLOOR = "P1 Shah Alam Plant"
COMPANY = "Voltra Power Tools Sdn Bhd"
STORES, WIP, FG = "P1 Stores - VPT", "P1 Work In Progress - VPT", "P1 Finished Goods - VPT"
# Preferred product per station (used when its default BOM routes through that station; otherwise one is picked).
PREFERRED = {"P1-FAL-01": "FG-DRL-800-B", "P1-FAL-02": "FG-CS-1400", "P1-GKA-01": "GO-KART", "P1-IMM-01": "SA-HSG-DRL",
             "P1-IMM-02": "SA-HSG-RH", "P1-MAS-01": "SA-MOT-S", "P1-OVN-01": "SA-ARM-L", "P1-PCK-01": "FG-RH-800",
             "P1-SAB-01": "SA-HARN-S", "P1-SAB-02": "SA-GBX-DRL", "P1-TST-01": "SA-MOT-L", "P1-WND-01": "SA-ARM-S",
             "P1-WND-02": "SA-STA-S"}
EMPLOYEES = {"P1-FAL-01": "HR-EMP-00001", "P1-FAL-02": "HR-EMP-00002", "P1-GKA-01": "HR-EMP-00010", "P1-IMM-01": "HR-EMP-00003",
             "P1-IMM-02": "HR-EMP-00004", "P1-MAS-01": "HR-EMP-00005", "P1-OVN-01": "HR-EMP-00006", "P1-PCK-01": "HR-EMP-00013",
             "P1-SAB-01": "HR-EMP-00007", "P1-SAB-02": "HR-EMP-00008", "P1-TST-01": "HR-EMP-00009", "P1-WND-01": "HR-EMP-00011",
             "P1-WND-02": "HR-EMP-00012"}
DONE = ("Completed", "Closed", "Cancelled", "Stopped")
HOW = {"unit": "Unit label: scan each one", "batch": "Batch label: scan once", "scan": "Item code: scan once",
       "confirm": "Item code: scan once (bulk)"}
EPS = 1e-9


# ---------------------------------------------------------------- ERPNext REST
class Erp:
    def __init__(self, url, key, secret):
        self.url, self.auth = url.rstrip("/"), "token %s:%s" % (key, secret)

    def call(self, path, body=None):
        req = urllib.request.Request(self.url + path, data=None if body is None else json.dumps(body).encode(),
                                     method="GET" if body is None else "POST",
                                     headers={"Authorization": self.auth, "Accept": "application/json", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            try:
                msg = json.loads(text).get("exception") or text
            except ValueError:
                msg = text
            raise RuntimeError("%s %s: HTTP %s %s" % ("POST" if body is not None else "GET", path.split("?")[0], e.code, str(msg)[:400]))

    def res(self, doctype, fields, filters=None, order_by="name asc"):
        q = "?fields=%s&filters=%s&order_by=%s&limit_page_length=0" % tuple(
            urllib.parse.quote(x) for x in (json.dumps(fields), json.dumps(filters or []), order_by))
        return self.call("/api/resource/" + urllib.parse.quote(doctype) + q)["data"]

    def doc(self, doctype, name):
        return self.call("/api/resource/%s/%s" % (urllib.parse.quote(doctype), urllib.parse.quote(name)))["data"]

    def method(self, name, **args):
        return self.call("/api/method/" + name, args).get("message")

    def first(self, doctype, fields, filters):
        r = self.call("/api/resource/%s?fields=%s&filters=%s&limit_page_length=2" % (
            urllib.parse.quote(doctype), urllib.parse.quote(json.dumps(fields)), urllib.parse.quote(json.dumps(filters))))["data"]
        return r


def credentials(a):
    if a.key and a.secret:
        return a.key, a.secret
    if os.environ.get("ERP_API_KEY") and os.environ.get("ERP_API_SECRET"):
        return os.environ["ERP_API_KEY"], os.environ["ERP_API_SECRET"]
    homes = [os.environ.get("ERPSIM_HOME"), r"F:\ERPsessions\erpsim", r"C:\Users\Admin\erpsim", str(pathlib.Path.home() / "erpsim")]
    for h in [h for h in homes if h]:
        f = pathlib.Path(h) / "secrets" / "sim-api.env"
        if f.exists():
            env = dict(l.strip().split("=", 1) for l in f.read_text().splitlines() if "=" in l and not l.lstrip().startswith("#"))
            if env.get("ERPSIM_API_KEY"):
                print("API key: sim API user %s (%s)" % (env.get("ERPSIM_API_USER", "?"), f))
                return env["ERPSIM_API_KEY"], env["ERPSIM_API_SECRET"]
    sys.exit("No API key: pass --key and --secret, set ERP_API_KEY/ERP_API_SECRET, or set ERPSIM_HOME to the simulator home.")


# ---------------------------------------------------------------- Code 128 (B) as SVG
C128 = ("212222 222122 222221 121223 121322 131222 122213 122312 132212 221213 221312 231212 112232 122132 122231 113222 "
        "123122 123221 223211 221132 221231 213212 223112 312131 311222 321122 321221 312212 322112 322211 212123 212321 "
        "232121 111323 131123 131321 112313 132113 132311 211313 231113 231311 112133 112331 132131 113123 113321 133121 "
        "313121 211331 231131 213113 213311 213131 311123 311321 331121 312113 312311 332111 314111 221411 431111 111224 "
        "111422 121124 121421 141122 141221 112214 112412 122114 122411 142112 142211 241211 221114 413111 241112 134111 "
        "111242 121142 121241 114212 124112 124211 411212 421112 421211 212141 214121 412121 111143 111341 131141 114113 "
        "114311 411113 411311 113141 114131 311141 411131 211412 211214 211232").split()
assert len(C128) == 106 and all(sum(map(int, p)) == 11 for p in C128)


def code128_svg(text, max_px=290, module_px=2.4):
    """Bars only (no text inside, so they can stretch evenly), 10-module quiet zones, plus the text underneath.
    Width = module_px per module, capped at max_px (a 14-character code still gets about 0.35 mm bars on A4)."""
    if not text or any(ord(c) < 32 or ord(c) > 126 for c in text):
        raise ValueError("Code 128-B needs printable ASCII: %r" % (text,))
    vals = [104] + [ord(c) - 32 for c in text]
    check = (vals[0] + sum(i * v for i, v in enumerate(vals[1:], 1))) % 103
    widths = "".join(C128[v] for v in vals + [check]) + "2331112"
    x, bars, quiet = 10, [], 10
    for i, w in enumerate(widths):
        if i % 2 == 0:
            bars.append('<rect x="%d" y="0" width="%d" height="1"/>' % (x, int(w)))
        x += int(w)
    total = x + quiet
    return ('<div class="bcw"><svg class="bc" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d 1" preserveAspectRatio="none" '
            'style="width:%.0fpx" shape-rendering="crispEdges"><rect width="%d" height="1" fill="#fff"/><g fill="#000">%s</g></svg>'
            '<div class="bct">%s</div></div>') % (total, min(max_px, total * module_px), total, "".join(bars), html.escape(text))


# ---------------------------------------------------------------- MES scan resolver (mirror of mes_resolve_scan)
def resolve(erp, v, has_units):
    """Same order as the MES: tracked unit barcode/serial, Serial No, tracked unit id, 8-digit legacy rule, Batch,
    Item Barcode, item code. Returns (kind, item_code, id) or None."""
    if has_units:
        for f in ("barcode", "serial_no"):
            t = erp.first("Tracked Item", ["name", "item_code"], [[f, "=", v]])
            if t:
                return ("unit", t[0]["item_code"], t[0]["name"])
    s = erp.first("Serial No", ["name", "item_code"], [["name", "=", v]])
    if s:
        return ("serial", s[0]["item_code"], s[0]["name"])
    if has_units:
        t = erp.first("Tracked Item", ["name", "item_code"], [["name", "=", v]])
        if t:
            return ("unit", t[0]["item_code"], t[0]["name"])
        if len(v) == 8 and v.isdigit() and v.startswith("000"):
            old = erp.first("Tracked Item", ["name", "item_code"], [["serial_no", "like", "%-" + v[3:]]])
            if len(old) == 1:
                return ("unit", old[0]["item_code"], old[0]["name"])
    b = erp.first("Batch", ["name", "item"], [["name", "=", v]])
    if b:
        return ("batch", b[0]["item"], b[0]["name"])
    try:
        ib = erp.first("Item Barcode", ["parent"], [["barcode", "=", v]])
    except RuntimeError:
        ib = []
    if ib:
        return ("item", ib[0]["parent"], v)
    if erp.first("Item", ["name"], [["name", "=", v]]):
        return ("item", v, v)
    return None


# ---------------------------------------------------------------- planning
def load_master(erp):
    stations = erp.res("Workstation", ["name", "workstation_type"], [["plant_floor", "=", PLANT_FLOOR]])
    if not stations:
        sys.exit("No workstations on plant floor %s at %s" % (PLANT_FLOOR, erp.url))
    # Per item: the company's default BOM with operations, else its newest active one with operations.
    boms = {}
    rows = erp.res("BOM", ["name", "item", "is_default", "creation"], [["is_active", "=", 1], ["docstatus", "=", 1], ["company", "=", COMPANY],
                                                                      ["with_operations", "=", 1]])
    for b in sorted(rows, key=lambda b: (b["is_default"], b["creation"]), reverse=True):
        if b["item"] in boms:
            continue
        d = erp.doc("BOM", b["name"])
        if d.get("operations"):
            boms[b["item"]] = d
    return stations, boms


def choose(stations, boms):
    by_type = {}
    for s in stations:
        by_type.setdefault(s["workstation_type"], []).append(s["name"])
    used, plan = set(), []
    for s in sorted(stations, key=lambda s: s["name"]):
        def fits(item):
            ops = [o.get("workstation_type") for o in boms[item]["operations"]]
            return s["workstation_type"] in ops
        cands = [PREFERRED[s["name"]]] if PREFERRED.get(s["name"]) in boms and fits(PREFERRED[s["name"]]) else []
        cands += sorted([i for i in boms if fits(i) and i not in cands],
                        key=lambda i: (i in used, [o.get("workstation_type") for o in boms[i]["operations"]].index(s["workstation_type"]), i))
        if not cands:
            print("  ! %s: no default BOM routes through %s; station skipped" % (s["name"], s["workstation_type"]))
            continue
        item = cands[0]
        used.add(item)
        bom = boms[item]
        opmap, ded = {}, None
        for o in bom["operations"]:
            t = o.get("workstation_type")
            if t == s["workstation_type"]:
                opmap[o["operation"]] = s["name"]
                ded = ded or o["operation"]
            else:
                opmap[o["operation"]] = o.get("workstation") or (by_type.get(t) or [None])[0]
        plan.append({"station": s["name"], "type": s["workstation_type"], "item": item, "item_name": bom["item_name"],
                     "bom": bom["name"], "bom_qty": float(bom.get("quantity") or 1), "operations": opmap, "dedicated": ded,
                     "materials": [(r["item_code"], float(r.get("stock_qty") or r["qty"])) for r in bom["items"]]})
    return plan


class Stock:
    """Free units, batches and bin quantity in the stores, less what valid MES scans hold and what this run takes."""

    def __init__(self, erp, has_units):
        self.erp, self.has_units = erp, has_units
        self.items, self.pools, self.batches, self.bins = {}, {}, None, {}
        whole = {u["name"]: u["must_be_whole_number"] for u in erp.res("UOM", ["name", "must_be_whole_number"])}
        self.whole = whole
        try:
            scans = erp.res("MES Material Scan", ["work_order", "unit_id", "unit_key", "batch_no", "qty"], [["result", "=", "Valid"]])
        except RuntimeError as e:
            print("  ! cannot read MES Material Scan (%s); units already scanned are not excluded" % str(e)[:80])
            scans = []
        try:
            defects = erp.res("MES Defect Report", ["unit_id", "disposition"], [["status", "!=", "Rejected"]])
        except RuntimeError:
            defects = []
        open_wo = {w["name"] for w in erp.res("Work Order", ["name"], [["docstatus", "=", 1], ["status", "not in", list(DONE)]])}
        self.used = {s["unit_id"] for s in scans if s.get("unit_key")} | {d["unit_id"] for d in defects if d.get("unit_id") and d.get("disposition") != "Use As Is"}
        self.claimed = {}
        for s in scans:
            if s.get("batch_no") and s["work_order"] in open_wo:
                self.claimed[s["batch_no"]] = self.claimed.get(s["batch_no"], 0) + (s["qty"] or 0)
        for b in erp.res("Bin", ["item_code", "actual_qty", "reserved_stock"], [["warehouse", "=", STORES]]):
            self.bins[b["item_code"]] = float(b["actual_qty"] or 0)

    def item(self, code):
        if code not in self.items:
            it = self.erp.doc("Item", code)
            tracked = self.has_units and not it.get("has_batch_no") and bool(self.erp.first("Tracked Item", ["name"], [["item_code", "=", code]]))
            unit = it.get("has_serial_no") or tracked
            it["mode"] = "unit" if unit else ("batch" if it.get("has_batch_no") else ("scan" if self.whole.get(it["stock_uom"]) else "confirm"))
            self.items[code] = it
        return self.items[code]

    def units(self, code, n):
        it = self.item(code)
        if code not in self.pools:
            if it.get("has_serial_no"):
                pool = [{"id": u["name"], "barcode": u["name"]} for u in self.erp.res(
                    "Serial No", ["name"], [["item_code", "=", code], ["status", "=", "Active"], ["warehouse", "=", STORES]], order_by="creation desc")]
            else:
                pool = [{"id": u["name"], "barcode": u["barcode"]} for u in self.erp.res(
                    "Tracked Item", ["name", "barcode"], [["item_code", "=", code], ["current_status", "=", "In Stock"],
                                                          ["current_warehouse", "=", STORES]], order_by="creation desc") if u.get("barcode")]
            self.pools[code] = [u for u in pool if u["id"] not in self.used]
        take = []
        while self.pools[code] and len(take) < n:
            u = self.pools[code].pop(0)
            r = resolve(self.erp, u["barcode"], self.has_units)
            if r and r[1] == code and r[2] == u["id"]:
                take.append(u)
        return sorted(take, key=lambda u: u["id"])

    def batch(self, code, need):
        if self.batches is None:
            today = datetime.date.today().isoformat()
            self.batches = []
            for b in self.erp.res("Batch", ["name", "item", "disabled", "expiry_date", "creation"], [["disabled", "=", 0]]):
                if b.get("expiry_date") and b["expiry_date"] < today:
                    continue
                b["free"] = None
                self.batches.append(b)
        out, left = [], need
        cands = [b for b in self.batches if b["item"] == code]
        for b in cands:
            if b["free"] is None:
                q = float(self.erp.method("erpnext.stock.doctype.batch.batch.get_batch_qty", batch_no=b["name"], warehouse=STORES) or 0)
                b["free"] = max(q - self.claimed.get(b["name"], 0), 0)
        for b in sorted([b for b in cands if b["free"] > EPS], key=lambda b: (b["free"] < need - EPS, b["free"], b["creation"])):
            if left <= EPS:
                break
            r = resolve(self.erp, b["name"], self.has_units)
            if not (r and r[0] == "batch" and r[1] == code):
                continue
            t = min(left, b["free"])
            b["free"] -= t
            left -= t
            out.append({"id": b["name"], "barcode": b["name"], "qty": t})
        return out, left

    def bulk(self, code, need):
        have = self.bins.get(code, 0)
        self.bins[code] = have - need
        r = resolve(self.erp, code, self.has_units)
        ok = bool(r and r[1] == code)
        return ok, have


def allocate(stock, p, qty):
    rows, short = [], []
    for code, per in p["materials"]:
        need = round(per * qty / p["bom_qty"], 6)
        it = stock.item(code)
        base = {"item_code": code, "item_name": it["item_name"], "uom": it["stock_uom"], "mode": it["mode"]}
        if it["mode"] == "unit":
            n = int(round(need))
            got = stock.units(code, n)
            rows += [dict(base, barcode=u["barcode"], ref=u["id"], qty=1) for u in got]
            if len(got) < n:
                short.append("%s: %d of %d units free in %s" % (code, len(got), n, STORES))
        elif it["mode"] == "batch":
            got, left = stock.batch(code, need)
            rows += [dict(base, barcode=b["barcode"], ref=b["id"], qty=b["qty"]) for b in got]
            if left > EPS:
                short.append("%s: batches short by %g %s" % (code, left, it["stock_uom"]))
        else:
            ok, have = stock.bulk(code, need)
            if not ok:
                short.append("%s: the MES would not read the item code as this item" % code)
            elif have + EPS < need:
                short.append("%s: %g %s in %s, needs %g" % (code, have, it["stock_uom"], STORES, need))
            rows.append(dict(base, barcode=code, ref="", qty=need))
    return rows, short


# ---------------------------------------------------------------- ERPNext writes
def create_work_order(erp, p, qty, start):
    m = erp.method("erpnext.manufacturing.doctype.work_order.work_order.make_work_order", bom_no=p["bom"], item=p["item"], qty=qty)
    m.update({"doctype": "Work Order", "company": COMPANY, "wip_warehouse": WIP, "fg_warehouse": FG, "source_warehouse": STORES,
              "planned_start_date": start, "transfer_material_against": "Work Order"})
    for r in m.get("required_items", []):
        r["source_warehouse"] = STORES
    for o in m.get("operations", []):
        o["workstation"] = p["operations"].get(o["operation"]) or o.get("workstation")
    d = erp.method("frappe.client.insert", doc=m)
    d = erp.method("frappe.client.submit", doc=d)
    return d["name"]


def job_cards(erp, wo):
    return erp.res("Job Card", ["name", "operation", "workstation", "expected_start_date", "sequence_id"], [["work_order", "=", wo]],
                   order_by="sequence_id asc, expected_start_date asc")


def queue_heads(erp):
    """First open job card per workstation, the way the Shopfloor lists them (mes_sf_jobs)."""
    jcs = erp.res("Job Card", ["name", "work_order", "workstation", "expected_start_date"],
                  [["company", "=", COMPANY], ["docstatus", "=", 0], ["status", "not in", ["Completed", "Cancelled"]]], order_by="expected_start_date asc")
    st = {w["name"]: w["status"] for w in erp.res("Work Order", ["name", "status"], [["docstatus", "=", 1]])}
    heads, ahead = {}, {}
    for j in jcs:
        if st.get(j["work_order"]) in DONE or j["work_order"] not in st:
            continue
        heads.setdefault(j["workstation"], j)
    return heads, jcs, st


# ---------------------------------------------------------------- sheet
CSS = """@page{size:A4;margin:12mm}*{box-sizing:border-box}body{font-family:Segoe UI,Arial,sans-serif;color:#1d1d1f;margin:0;font-size:12px}
.page{page-break-after:always;padding:4px}h1{font-size:24px;margin:0 0 6px}h2{font-size:20px;margin:2px 0}h2 span{font-size:13px;font-weight:400;color:#666}
h3{font-size:14px;margin:12px 0 6px;display:flex;align-items:center;gap:8px}.k{font-size:10px;text-transform:uppercase;letter-spacing:.06em;color:#777;margin-right:6px}
.m{color:#666}.hd{display:flex;justify-content:space-between;align-items:flex-end;border-bottom:2px solid #1d1d1f;padding-bottom:6px}.wo b{font-size:16px}
.meta{display:flex;gap:22px;margin:8px 0;flex-wrap:wrap}.steps{display:flex;gap:14px}.step{flex:1;display:flex;gap:10px;border:1px solid #ccc;border-radius:6px;padding:8px}
.sn{display:inline-flex;width:22px;height:22px;border-radius:50%;background:#1d1d1f;color:#fff;align-items:center;justify-content:center;font-weight:700;flex:none}
.cap{font-size:11px;color:#444}table{border-collapse:collapse;width:100%}th,td{border:1px solid #ccc;padding:3px 6px;text-align:left;vertical-align:middle}
th{background:#f2f2f2;font-size:11px}.n{width:22px;text-align:center}.q{white-space:nowrap;text-align:right}.bcc{width:300px}
svg.bc{display:block;height:38px;max-width:100%}.bct{font:11px Consolas,monospace;text-align:center;margin-top:1px}.bcw{display:inline-block;max-width:100%}
.step .bcw{margin-top:4px}tr{page-break-inside:avoid}
.foot{display:flex;gap:8px;align-items:center;margin-top:8px}.note{background:#fff7e0;border:1px solid #e8c766;padding:6px;border-radius:4px}"""


def fq(q):
    return "%g" % float(q)


def write_sheet(out, url, made, emps):
    e = html.escape
    pages, index, csv_rows = [], [], []
    for n, m in enumerate(made, 1):
        emp = emps.get(m["station"]) or {"id": "", "name": "(no badge)"}
        jc = m["job_card"]
        trs = []
        for i, r in enumerate(m["rows"], 1):
            trs.append("<tr><td class=n>%d</td><td class=bcc>%s</td><td><b>%s</b><br><span class=m>%s</span></td><td>%s</td><td class=q>%s %s</td></tr>" % (
                i, code128_svg(r["barcode"]), e(r["item_name"]), e(r["item_code"]), e(HOW[r["mode"]]), fq(r["qty"]), e(r["uom"])))
            csv_rows.append({"station": m["station"], "workstation_type": m["type"], "operator_badge": emp["id"], "operator": emp["name"],
                             "work_order": m["work_order"], "job_card": jc["name"], "operation": jc["operation"], "step": i,
                             "barcode": r["barcode"], "item_code": r["item_code"], "item_name": r["item_name"],
                             "how_to_scan": HOW[r["mode"]], "qty": fq(r["qty"]), "uom": r["uom"], "unit_or_batch": r["ref"]})
        others = [j for j in m["job_cards"] if j["name"] != jc["name"]]
        note = ""
        if others and m["job_cards"][0]["name"] != jc["name"]:
            note = ("<p class=note>This order also has %s. You can scan, issue and start here; ERPNext completes this job card only "
                    "after the earlier operations are complete.</p>") % ", ".join("%s %s at %s" % (e(j["name"]), e(j["operation"]), e(j["workstation"])) for j in others)
        elif others:
            note = "<p class=note>The order continues at %s.</p>" % ", ".join("%s (%s)" % (e(j["workstation"]), e(j["operation"])) for j in others)
        index.append("<tr><td>%d</td><td><b>%s</b><br><span class=m>%s</span></td><td>%s</td><td>%s</td><td>%s<br><span class=m>%s</span></td>"
                     "<td>%s<br><span class=m>%s</span></td><td class=q>%d</td></tr>" % (
                         n, e(m["station"]), e(m["type"].replace("P1 ", "")), e(m["work_order"]), e(m["item_name"]), e(jc["name"]),
                         e(jc["operation"]), e(emp["name"]), e(emp["id"]), len(m["rows"])))
        badge = ('%s<div class=cap>%s &middot; %s</div>' % (code128_svg(emp["id"]), e(emp["id"]), e(emp["name"]))) if emp["id"] else "<p class=m>No active employee left for a badge.</p>"
        pages.append("""<section class=page>
<div class=hd><div><div class=k>Station %d of %d</div><h2>%s <span>%s</span></h2></div><div class=wo><div class=k>Work order</div><b>%s</b></div></div>
<div class=meta><div><span class=k>Product</span>%s <span class=m>%s</span> &times; %s</div><div><span class=k>Job card</span>%s %s</div><div><span class=k>Operator</span>%s</div></div>
<div class=steps>
<div class=step><div class=sn>1</div><div><b>Badge in</b><br><span class=m>Scan the operator's Employee ID.</span><br>%s</div></div>
<div class=step><div class=sn>2</div><div><b>Open the job</b><br><span class=m>On the Orders screen, scan the work order.</span><br>%s<div class=cap>%s &rarr; %s %s</div></div></div>
</div>
<h3><span class=sn>3</span> Scan materials (%d scans)</h3>
<table><tr><th>#</th><th>Barcode</th><th>Material</th><th>How</th><th>Qty</th></tr>%s</table>
<p class=foot><span class=sn>4</span><span>Press <b>Issue materials</b>, then <b>Start</b>. Leave the quantity box empty when scanning: the station fills in what the order still needs.</span></p>
%s</section>""" % (n, len(made), e(m["station"]), e(m["type"].replace("P1 ", "")), e(m["work_order"]), e(m["item_name"]), e(m["item"]), fq(m["qty"]),
                   e(jc["name"]), e(jc["operation"]), e(emp["name"]), badge, code128_svg(m["work_order"]), e(m["work_order"]), e(jc["name"]),
                   e(jc["operation"]), len(m["rows"]), "".join(trs), note))
    stations = {m["station"]: m for m in made}
    wrong = next((r for m in made for r in m["rows"] if r["mode"] in ("scan", "confirm")
                  and sum(1 for mm in made for rr in mm["rows"] if rr["item_code"] == r["item_code"]) == 1), None)
    wrong_row = ("<tr><td><b>Wrong item</b></td><td class=bcc>%s</td><td>%s (%s) is only in the order at %s. At any other station: refused, "
                 "not required for this work order.</td></tr>" % (code128_svg(wrong["item_code"]), e(wrong["item_code"]), e(wrong["item_name"]),
                 e(next(m["station"] for m in made if wrong in m["rows"])))) if wrong else ""
    extras = ("<section class=page><h2>During production: scans the station refuses</h2><p class=m>Use these at any station after step 3. "
              "Each refused attempt is still stored as an invalid MES Material Scan.</p><table><tr><th>Try</th><th>Barcode</th><th>What the station does</th></tr>"
              "<tr><td><b>Duplicate</b></td><td class=m>Any unit label from step 3 that you already scanned</td><td>Refused: the unit is already recorded on this work order.</td></tr>"
              "%s<tr><td><b>Unknown code</b></td><td class=bcc>%s</td><td>Refused: unknown barcode or serial number.</td></tr></table>"
              "<p class=m>Report a defect: open Log defect and scan one of the order's unit labels (stations with unit labels: %s).</p></section>") % (
        wrong_row, code128_svg("99999999"), e(", ".join(s for s, m in stations.items() if any(r["mode"] == "unit" for r in m["rows"])) or "none"))
    cover = ("<section class=page><h1>Station Scan Demo</h1><p class=m>One work order per MES workstation, with every barcode an operator scans on it. "
             "ERPNext and web MES: %s/mes/shopfloor &middot; made %s. Every unit, batch and item code is a live record on that site in %s, none scanned "
             "when the sheet was made.</p><table><tr><th>#</th><th>Station</th><th>Work order</th><th>Product</th><th>Job card</th><th>Operator badge</th>"
             "<th>Scans</th></tr>%s</table><p class=m>Flow at each station: sign in to the MES, open Shopfloor, choose the workstation, badge in, scan the "
             "work order to open its job card, scan every material, Issue materials, Start.</p></section>") % (
        e(url), datetime.datetime.now().strftime("%d %b %Y %H:%M"), e(STORES), "".join(index))
    sheet = out / "Station Scan Demo.html"
    sheet.write_text("<!doctype html><meta charset=utf-8><title>Station Scan Demo</title><style>%s</style>%s%s%s" % (CSS, cover, "".join(pages), extras),
                     encoding="utf-8")
    with open(out / "station-scan-list.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(csv_rows[0]) if csv_rows else ["station"])
        w.writeheader()
        w.writerows(csv_rows)
    pdf = out / "Station Scan Demo.pdf"
    for b in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe", shutil.which("msedge") or "", shutil.which("chrome") or ""):
        if b and pathlib.Path(b).exists():
            try:
                subprocess.run([b, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", "--user-data-dir=%s" % (out / ".browser"),
                                "--print-to-pdf=%s" % pdf, sheet.resolve().as_uri()], timeout=120, capture_output=True)
            except Exception as ex:  # the HTML is the deliverable; the PDF is a convenience
                print("  ! PDF not made: %s" % ex)
            for _ in range(60):  # the browser can return before the file is written
                if pdf.exists() and pdf.stat().st_size > 0:
                    break
                time.sleep(0.5)
            shutil.rmtree(out / ".browser", ignore_errors=True)
            break
    return sheet, pdf if pdf.exists() else None, len(csv_rows)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--url", default="http://localhost:8010")
    ap.add_argument("--key")
    ap.add_argument("--secret")
    ap.add_argument("--qty", type=float, default=1)
    ap.add_argument("--start", default=(datetime.date.today() + datetime.timedelta(days=1)).isoformat() + " 08:00")
    ap.add_argument("--out")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--stop-older", action="store_true")
    ap.add_argument("--sheet-only", nargs="+", metavar="WORK_ORDER")
    a = ap.parse_args()
    erp = Erp(a.url, *credentials(a))
    host = urllib.parse.urlparse(a.url)
    out = pathlib.Path(a.out or pathlib.Path(__file__).resolve().parent / ("out-%s-%s" % (host.hostname, host.port or 80)))

    try:
        apps = erp.method("frappe.utils.change_log.get_versions") or {}
    except RuntimeError as ex:
        sys.exit("Cannot reach ERPNext at %s: %s" % (a.url, ex))
    print("ERPNext %s at %s; apps: %s" % (apps.get("erpnext", {}).get("version", "?"), a.url, ", ".join(sorted(apps))))
    if "mes_web" not in apps:
        print("  ! the web MES (mes_web) is not installed on this site; /mes pages will not open here")
    for dt, name in (("Company", COMPANY), ("Warehouse", STORES), ("Warehouse", WIP), ("Warehouse", FG)):
        if not erp.first(dt, ["name"], [["name", "=", name]]):
            sys.exit("%s %s does not exist at %s" % (dt, name, a.url))
    has_units = "item_tracking" in apps

    emps = {}
    active = {x["name"]: x["employee_name"] for x in erp.res("Employee", ["name", "employee_name", "company"], [["status", "=", "Active"], ["company", "=", COMPANY]])}
    spare = [k for k in sorted(active) if k not in EMPLOYEES.values()]

    if a.sheet_only:
        made = []
        stations = {s["name"]: s["workstation_type"] for s in erp.res("Workstation", ["name", "workstation_type"], [["plant_floor", "=", PLANT_FLOOR]])}
        stock = Stock(erp, has_units)
        saved = {}
        if (out / "work-orders.json").exists():
            saved = {r["work_order"]: r for r in json.loads((out / "work-orders.json").read_text(encoding="utf-8"))}
        heads, _, _ = queue_heads(erp)
        for wo in a.sheet_only:
            d = erp.doc("Work Order", wo)
            jcs = job_cards(erp, wo)
            # the station's job card: as saved by the run that made the order, else the one at the top of a station's
            # list, else the order's first job card
            jc = next((j for j in jcs if j["name"] == saved.get(wo, {}).get("job_card")), None) \
                or next((j for j in jcs if heads.get(j["workstation"], {}).get("name") == j["name"]), jcs[0])
            p = {"station": jc["workstation"], "type": stations.get(jc["workstation"], ""), "item": d["production_item"], "item_name": d["item_name"],
                 "bom_qty": 1.0, "materials": [(r["item_code"], float(r["required_qty"]) / float(d["qty"])) for r in d["required_items"]]}
            rows, short = allocate(stock, p, float(d["qty"]))
            for s in short:
                print("  ! %s %s" % (wo, s))
            made.append(dict(p, work_order=wo, qty=d["qty"], job_cards=jcs, job_card=jc, rows=rows))
    else:
        print("Reading workstations and BOMs ...")
        stations, boms = load_master(erp)
        plan = choose(stations, boms)
        stock = Stock(erp, has_units)
        made = []
        for p in plan:
            rows, short = allocate(stock, p, a.qty)
            flag = "  SHORT: " + "; ".join(short) if short else ""
            print("  %-10s %-14s %-36s %d scans%s" % (p["station"], p["item"], p["item_name"][:36], len(rows), flag))
            p["rows"], p["short"] = rows, short
        if a.dry_run:
            print("\nDry run: nothing created. Run again without --dry-run to create %d work orders." % len([p for p in plan if not p["short"]]))
            return
        print("\nCreating work orders (planned start %s) ..." % a.start)
        for p in plan:
            if p["short"]:
                print("  - %s skipped (stock short)" % p["station"])
                continue
            wo = create_work_order(erp, p, a.qty, a.start)
            jcs = job_cards(erp, wo)
            jc = next((j for j in jcs if j["operation"] == p["dedicated"] and j["workstation"] == p["station"]),
                      next((j for j in jcs if j["workstation"] == p["station"]), jcs[0]))
            made.append(dict(p, work_order=wo, qty=a.qty, job_cards=jcs, job_card=jc))
            print("  + %s %s %s (job card %s %s)" % (p["station"], wo, p["item"], jc["name"], jc["operation"]))

    for m in made:
        k = EMPLOYEES.get(m["station"])
        if k not in active:
            k = spare.pop(0) if spare else None
        emps[m["station"]] = {"id": k, "name": active.get(k, "")} if k else None

    heads, jcs, st = queue_heads(erp)
    mine = {m["work_order"] for m in made}
    if a.stop_older and made:
        cutoff = min(m["job_card"]["expected_start_date"] or "9999" for m in made)
        older = sorted({j["work_order"] for j in jcs if j["work_order"] not in mine and st.get(j["work_order"]) == "Not Started"
                        and (j["expected_start_date"] or "") < cutoff})
        print("\nStopping %d older never-started work orders: %s" % (len(older), " ".join(older)))
        for wo in older:
            erp.method("erpnext.manufacturing.doctype.work_order.work_order.stop_unstop", work_order=wo, status="Stopped")
        (out).mkdir(parents=True, exist_ok=True)
        (out / "stopped-work-orders.txt").write_text("\n".join(older) + "\n", encoding="utf-8")
        heads, jcs, st = queue_heads(erp)
    print("\nFirst job in each station's Shopfloor list:")
    behind = 0
    for m in made:
        h = heads.get(m["station"])
        first = h and h["name"] == m["job_card"]["name"]
        behind += 0 if first else 1
        print("  %-10s %s" % (m["station"], "the new order (%s)" % m["work_order"] if first else "older order %s; the new one is further down" % (h or {}).get("work_order")))
    if behind:
        print("  (run with --stop-older to put the new orders first; undo with Resume on each stopped order)")

    out.mkdir(parents=True, exist_ok=True)
    (out / "work-orders.json").write_text(json.dumps([{k: m[k] for k in ("station", "work_order", "item", "item_name", "qty")} | {"job_card": m["job_card"]["name"]}
                                                      for m in made], indent=1), encoding="utf-8")
    sheet, pdf, n = write_sheet(out, a.url, made, emps)
    print("\n%d barcodes for %d work orders:\n  %s%s" % (n, len(made), sheet, ("\n  %s" % pdf) if pdf else ""))


if __name__ == "__main__":
    main()
