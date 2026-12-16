#!/usr/bin/env python3
"""MES in a box: connect the MES to an ERPNext site with nothing but its URL and an API key.

    python mesbox.py check     read-only: what the site has and what is missing (no writes anywhere)
    python mesbox.py accounts  only make the ERPNext logins agree (admin + sample users)
    python mesbox.py web       the web MES (pages served by ERPNext at /mes/<page>): install the MES
                               server side and the ERPNext logins; needs the mes_web app on the bench
                               (docs/MES-WEB.md)

Configuration comes from environment variables (see .env.example at the repository root). Only the Python
standard library is used, so it runs on a host or in a container.

ERPNext side (over the REST API, idempotent):
  custom fields, MES DocTypes, the MES Batch Reader role, a dedicated MES API user with its own key,
  and the mes_* API Server Scripts with this site's company, plant floor and warehouses rendered in.
  Needs a key whose user is Administrator or a System Manager (plus Script Manager where that role exists).
"""
import json
import os
import pathlib
import sys
import urllib.error
import urllib.parse
import urllib.request

import mes_schema

HERE = pathlib.Path(__file__).resolve().parent


def first_existing(*paths):
    for p in paths:
        if p.exists():
            return p
    return paths[-1]


SCRIPTS_DIR = first_existing(pathlib.Path("/mes/erpnext/server_scripts"), HERE.parent / "erpnext" / "server_scripts")
STATE_FILE = pathlib.Path(os.environ.get("MESBOX_STATE_DIR", "/state" if pathlib.Path("/state").is_dir() else str(HERE / ".state"))) / "mesbox.json"
IN_CONTAINER = pathlib.Path("/.dockerenv").exists()

PRELUDE_MARKER = "    @@SITE@@"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


class Blocked(Exception):
    """A precondition is not met. The message tells the person what to do."""


def log(msg=""):
    print(msg, flush=True)


def step(title):
    log("")
    log("== " + title)


# --------------------------------------------------------------------------------------------- HTTP

class HttpError(Exception):
    def __init__(self, status, body, url):
        self.status, self.body, self.url = status, body, url
        super().__init__(f"HTTP {status} from {url}: {body[:300]}")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def http(method, url, headers=None, body=None, opener=None, timeout=90):
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with (opener or urllib.request.build_opener()).open(req, timeout=timeout) as r:
            return r.status, r.headers, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if 300 <= e.code < 400:
            return e.code, e.headers, ""
        raise HttpError(e.code, e.read().decode("utf-8", "replace"), url) from None


def frappe_error(body):
    """The readable part of a Frappe error response."""
    try:
        d = json.loads(body)
    except ValueError:
        return body[:300]
    msgs = []
    for raw in json.loads(d.get("_server_messages") or "[]"):
        try:
            msgs.append(json.loads(raw).get("message", raw))
        except ValueError:
            msgs.append(raw)
    if msgs:
        return "; ".join(str(m) for m in msgs)
    if d.get("exception"):
        return str(d["exception"]).splitlines()[-1]
    return d.get("exc_type") or body[:300]


# ------------------------------------------------------------------------------------------ ERPNext

class Erp:
    def __init__(self, url, key, secret, site_name=""):
        self.url = url.rstrip("/")
        self.headers = {"Authorization": f"token {key}:{secret}", "Accept": "application/json"}
        if site_name:
            self.headers["X-Frappe-Site-Name"] = site_name

    def call(self, method, path, params=None, data=None):
        url = self.url + path
        if params:
            url += "?" + urllib.parse.urlencode({k: v if isinstance(v, str) else json.dumps(v) for k, v in params.items()})
        headers = dict(self.headers)
        body = None
        if data is not None:
            body = json.dumps(data).encode()
            headers["Content-Type"] = "application/json"
        _, _, text = http(method, url, headers, body)
        return json.loads(text) if text else {}

    def method(self, name, **kwargs):
        return self.call("POST", "/api/method/" + name, data=kwargs).get("message")

    def get_value(self, name, **kwargs):
        return self.call("GET", "/api/method/" + name, params=kwargs).get("message")

    def doc(self, doctype, name):
        try:
            return self.call("GET", f"/api/resource/{q(doctype)}/{q(name)}")["data"]
        except HttpError as e:
            if e.status == 404:
                return None
            raise

    def exists(self, doctype, name):
        return self.doc(doctype, name) is not None

    def list(self, doctype, filters=None, fields=None, limit=0):
        params = {"fields": fields or ["name"], "limit_page_length": limit}
        if filters:
            params["filters"] = filters
        return self.call("GET", f"/api/resource/{q(doctype)}", params=params)["data"]

    def insert(self, doc):
        return self.call("POST", f"/api/resource/{q(doc['doctype'])}", data=doc)["data"]

    def update(self, doctype, name, data):
        return self.call("PUT", f"/api/resource/{q(doctype)}/{q(name)}", data=data)["data"]


def q(s):
    return urllib.parse.quote(s, safe="")


# ----------------------------------------------------------------------------------------- settings

def env(name, default=""):
    return (os.environ.get(name) or default).strip()


def internal_url(public_url):
    """How the containers reach ERPNext. localhost in a container is the container itself."""
    override = env("ERPNEXT_INTERNAL_URL")
    if override:
        return override.rstrip("/")
    p = urllib.parse.urlsplit(public_url)
    if IN_CONTAINER and (p.hostname or "") in LOCAL_HOSTS:
        netloc = "host.docker.internal" + (f":{p.port}" if p.port else "")
        return urllib.parse.urlunsplit((p.scheme, netloc, p.path, "", "")).rstrip("/")
    return public_url.rstrip("/")


def load_settings():
    s = {
        "erp_url": env("ERPNEXT_URL").rstrip("/"),
        "key": env("ERPNEXT_API_KEY"),
        "secret": env("ERPNEXT_API_SECRET"),
        "site_name": env("ERPNEXT_SITE_NAME"),
        "api_user_mode": env("MES_API_USER", "dedicated").lower(),
        "api_user_email": env("MES_API_USER_EMAIL", "mes-box-api@mesbox.local"),
        "admin_email": env("MES_ADMIN_EMAIL"),
        "admin_password": env("MES_ADMIN_PASSWORD"),
        "admin_name": env("MES_ADMIN_NAME", "MES Admin"),
    }
    missing = [k for k, v in (("ERPNEXT_URL", s["erp_url"]), ("ERPNEXT_API_KEY", s["key"]),
                              ("ERPNEXT_API_SECRET", s["secret"])) if not v]
    if missing:
        raise Blocked("Set " + ", ".join(missing) + " in .env (copy .env.example to .env first).")
    if not s["erp_url"].startswith(("http://", "https://")):
        raise Blocked(f"ERPNEXT_URL must start with http:// or https:// (got {s['erp_url']!r}).")
    if s["api_user_mode"] not in ("dedicated", "same"):
        raise Blocked("MES_API_USER must be 'dedicated' or 'same'.")
    s["erp_internal"] = internal_url(s["erp_url"])
    return s


def load_state():
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(state):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(tmp, STATE_FILE)
    try:
        os.chmod(STATE_FILE, 0o600)
    except OSError:
        pass


# ------------------------------------------------------------------------------------ ERPNext steps

def connect(s):
    step(f"Connecting to ERPNext at {s['erp_internal']}")
    erp = Erp(s["erp_internal"], s["key"], s["secret"], s["site_name"])
    try:
        user = erp.get_value("frappe.auth.get_logged_user")
    except HttpError as e:
        if e.status in (401, 403):
            raise Blocked("ERPNext rejected the API key and secret (HTTP %s). In ERPNext open the user, "
                          "API Access > Generate Keys, and copy both into .env." % e.status)
        if e.status == 404:
            raise Blocked(f"{s['erp_internal']} answered 404. Check ERPNEXT_URL, and set ERPNEXT_SITE_NAME "
                          "if the bench serves several sites.")
        raise Blocked(f"ERPNext answered HTTP {e.status}: {frappe_error(e.body)}")
    except (urllib.error.URLError, OSError) as e:
        hint = ""
        if IN_CONTAINER:
            hint = (" The setup container reaches ERPNext at this address. If ERPNext runs on this computer, "
                    "use http://localhost:<port> in ERPNEXT_URL (it is mapped to host.docker.internal), "
                    "or set ERPNEXT_INTERNAL_URL.")
        raise Blocked(f"Cannot reach ERPNext at {s['erp_internal']}: {getattr(e, 'reason', e)}.{hint}")
    versions = {}
    try:
        versions = erp.get_value("frappe.utils.change_log.get_versions") or {}
    except HttpError:
        pass
    fv = (versions.get("frappe") or {}).get("version", "?")
    ev = (versions.get("erpnext") or {}).get("version", "not installed")
    log(f"ok    signed in as {user}; Frappe {fv}, ERPNext {ev}")
    if "erpnext" not in versions and versions:
        raise Blocked("This Frappe site does not have the ERPNext app installed.")
    roles = []
    if user == "Administrator":
        admin = True
    else:
        me = erp.doc("User", user) or {}
        roles = [r["role"] for r in me.get("roles", [])]
        admin = "System Manager" in roles
    try:
        major = int(str(fv).split(".")[0])
    except ValueError:
        major = 16
    return erp, {"user": user, "roles": roles, "admin": admin, "frappe_major": major, "versions": versions}


def pick(erp, label, env_name, candidates, describe):
    """One value for a site setting: from .env, else the only candidate, else stop with the choices."""
    value = env(env_name)
    if value:
        return value
    if len(candidates) == 1:
        log(f"ok    {label}: {candidates[0]} (only one found; set {env_name} to choose another)")
        return candidates[0]
    if not candidates:
        raise Blocked(f"No {describe} found on the ERPNext site. Create one, or set {env_name} in .env.")
    shown = ", ".join(candidates[:15]) + (" ..." if len(candidates) > 15 else "")
    raise Blocked(f"Several {describe} found: {shown}. Set {env_name} in .env to the one the MES runs.")


def single_value(erp, doctype, field):
    try:
        return (erp.doc(doctype, doctype) or {}).get(field) or ""
    except HttpError:
        return ""


def discover_site(erp, who):
    step("Reading the plant from ERPNext")
    companies = [c["name"] for c in erp.list("Company")]
    default_company = single_value(erp, "Global Defaults", "default_company")
    if not env("MES_COMPANY") and default_company in companies and len(companies) > 1:
        os.environ["MES_COMPANY"] = default_company
        log(f"ok    company: {default_company} (the site default; set MES_COMPANY to choose another)")
    company = pick(erp, "company", "MES_COMPANY", companies, "companies")
    if company not in companies:
        raise Blocked(f"Company {company!r} does not exist (MES_COMPANY). Companies: {', '.join(companies)}")

    floors = [p["name"] for p in erp.list("Plant Floor", filters={"company": company})] \
        or [p["name"] for p in erp.list("Plant Floor")]
    plant_floor = pick(erp, "plant floor", "MES_PLANT_FLOOR", floors, "Plant Floors")
    if not erp.exists("Plant Floor", plant_floor):
        raise Blocked(f"Plant Floor {plant_floor!r} does not exist (MES_PLANT_FLOOR).")

    leaf = [w["name"] for w in erp.list("Warehouse", filters={"company": company, "is_group": 0})]
    defaults = {
        "stores": single_value(erp, "Stock Settings", "default_warehouse"),
        "wip": single_value(erp, "Manufacturing Settings", "default_wip_warehouse"),
        "fg": single_value(erp, "Manufacturing Settings", "default_fg_warehouse"),
    }
    wh = {}
    for key, env_name, label in (("stores", "MES_WH_STORES", "raw materials store"),
                                 ("wip", "MES_WH_WIP", "work in progress"),
                                 ("fg", "MES_WH_FG", "finished goods")):
        value = env(env_name) or (defaults[key] if defaults[key] in leaf else "")
        if not value:
            guess = [w for w in leaf if {"stores": "store", "wip": "progress", "fg": "finished"}[key] in w.lower()]
            if len(guess) == 1:
                value = guess[0]
        if not value:
            raise Blocked(f"Set {env_name} in .env: the {label} warehouse of {company}. "
                          f"Warehouses: {', '.join(leaf[:20]) or 'none'}")
        if value not in leaf:
            raise Blocked(f"Warehouse {value!r} ({env_name}) is not a warehouse of {company}.")
        wh[key] = value
        log(f"ok    {label} warehouse: {value}")

    stations = erp.list("Workstation", filters={"plant_floor": plant_floor})
    if stations:
        log(f"ok    {len(stations)} workstations on {plant_floor}")
    else:
        log(f"WARN  no Workstation has Plant Floor = {plant_floor}; the boards and the shopfloor will be empty.")
    employee_companies = [c.strip() for c in env("MES_EMPLOYEE_COMPANIES").split(",") if c.strip()]
    return {
        "COMPANY": company,
        "PLANT_FLOOR": plant_floor,
        "SITE_PREFIX": env("MES_SITE_PREFIX"),
        "WH": wh,
        "HORIZON_DAYS": int(env("MES_HORIZON_DAYS", "60")),
        "EMPLOYEE_COMPANIES": employee_companies,
    }


def ensure_custom_fields(erp):
    for dt, rows in mes_schema.CUSTOM_FIELDS.items():
        for row in rows:
            if erp.list("Custom Field", filters={"dt": dt, "fieldname": row["fieldname"]}):
                log(f"ok    field {dt}.{row['fieldname']}")
                continue
            erp.insert(dict(row, doctype="Custom Field", dt=dt))
            log(f"added field {dt}.{row['fieldname']}")


def ensure_doctype(erp, spec):
    name = spec["name"]
    doc = erp.doc("DocType", name)
    if not doc:
        base = {"doctype": "DocType", "name": name, "module": "Manufacturing", "custom": 1, "track_changes": 1,
                "fields": spec["fields"], "permissions": spec["permissions"]}
        if spec.get("istable"):
            base.update({"istable": 1, "editable_grid": 1})
        elif spec.get("issingle"):
            base.update({"issingle": 1})
        else:
            rule = "By fieldname" if spec["autoname"].startswith("field:") else (
                "Random" if spec["autoname"] == "hash" else "Expression (old style)")
            base.update({"autoname": spec["autoname"], "naming_rule": rule, "title_field": spec["title_field"],
                         "sort_field": "creation", "sort_order": "DESC"})
        erp.insert(base)
        log(f"added DocType {name}")
        return
    changed = []
    fields = doc["fields"]
    have = {x.get("fieldname") for x in fields}
    for x in spec["fields"]:
        if x["fieldname"] not in have:
            fields.append(dict(x))
            changed.append(x["fieldname"])
        elif x["fieldtype"] == "Select":
            for row in fields:
                if row.get("fieldname") == x["fieldname"] and row.get("options") != x["options"]:
                    row["options"] = x["options"]
                    changed.append(x["fieldname"] + " options")
    rows = {p["role"]: p for p in doc.get("permissions", []) if not p.get("permlevel")}
    for p in spec["permissions"]:
        row = rows.get(p["role"])
        if not row:
            doc["permissions"].append(dict(p))
            changed.append("perm " + p["role"])
            continue
        for k in ("read", "write", "create", "delete"):
            if int(row.get(k) or 0) != p[k]:
                row[k] = p[k]
                changed.append(f"perm {p['role']} {k}")
    if changed:
        erp.update("DocType", name, {"fields": fields, "permissions": doc["permissions"]})
        log(f"upd   DocType {name}: {', '.join(changed)}")
    else:
        log(f"ok    DocType {name}")


def ensure_role(erp, role):
    if erp.exists("Role", role):
        return False
    erp.insert({"doctype": "Role", "role_name": role, "desk_access": 1})
    log(f"added role {role}")
    return True


def ensure_read_roles(erp):
    for role, doctypes in mes_schema.READ_ROLES.items():
        ensure_role(erp, role)
        for dt in doctypes:
            if erp.list("Custom DocPerm", filters={"parent": dt, "role": role, "permlevel": 0, "read": 1}):
                log(f"ok    {role} reads {dt}")
                continue
            # The permission manager copies the standard rules first, so nobody else loses access to dt.
            erp.method("frappe.core.page.permission_manager.permission_manager.add", parent=dt, role=role, permlevel=0)
            log(f"added {role} read on {dt}")


def key_works(s, key, secret):
    try:
        return Erp(s["erp_internal"], key, secret, s["site_name"]).get_value("frappe.auth.get_logged_user")
    except (HttpError, urllib.error.URLError, OSError):
        return None


def ensure_api_user(erp, s, state):
    """A dedicated, least-privilege ERPNext user whose key integrations and test tools use."""
    email = s["api_user_email"]
    missing = [r for r in mes_schema.API_USER_ROLES if not erp.exists("Role", r)]
    if missing:
        raise Blocked("ERPNext has no role " + ", ".join(missing) + ". Is the ERPNext app installed on this site?")
    u = erp.doc("User", email)
    if not u:
        erp.insert({"doctype": "User", "email": email, "first_name": "MES API", "user_type": "System User",
                    "send_welcome_email": 0, "enabled": 1,
                    "roles": [{"role": r} for r in mes_schema.API_USER_ROLES]})
        log(f"added user {email}")
    else:
        have = {r["role"] for r in u.get("roles", [])}
        need = [r for r in mes_schema.API_USER_ROLES if r not in have]
        if need or not u.get("enabled"):
            roles = u.get("roles", []) + [{"role": r} for r in need]
            erp.update("User", email, {"roles": roles, "enabled": 1})
            log(f"upd   user {email}: {', '.join(need) or 'enabled'}")
        else:
            log(f"ok    user {email}")
    saved = state.get("api_user") or {}
    # Reuse a saved key whenever it still works on this ERPNext. A new key would rotate the secret and break
    # anything still using the old one.
    if saved.get("email") == email and key_works(s, saved.get("key", ""), saved.get("secret", "")) == email:
        log("ok    reusing its API key")
        return saved["key"], saved["secret"]
    res = erp.method("frappe.core.doctype.user.user.generate_keys", user=email) or {}
    secret = res.get("api_secret")
    key = res.get("api_key") or (erp.doc("User", email) or {}).get("api_key")
    if not (key and secret):
        raise Blocked("ERPNext did not return an API key for the MES API user.")
    state["api_user"] = {"erp": s["erp_internal"], "email": email, "key": key, "secret": secret}
    save_state(state)
    log("added API key for the MES API user (stored in the setup state volume)")
    return key, secret


def render_prelude(site, api_users, script=None):
    text = (SCRIPTS_DIR / "_prelude.py").read_text(encoding="utf-8")
    if PRELUDE_MARKER not in text:
        raise Blocked("_prelude.py has no @@SITE@@ marker")
    values = dict(site, API_USERS=api_users)
    if script:
        values["SCRIPT"] = script            # the prelude's role gate differs for the shopfloor scripts
    lines = [f'    "{k}": {v!r},' for k, v in values.items()]
    return text.replace(PRELUDE_MARKER, "\n".join(lines))


def ensure_server_scripts(erp, site, api_users):
    counts = {"added": 0, "updated": 0, "unchanged": 0}
    for path in sorted(SCRIPTS_DIR.glob("mes_*.py")):
        name = path.stem
        body = render_prelude(site, api_users, name) + "\n" + path.read_text(encoding="utf-8")
        doc = erp.doc("Server Script", name)
        try:
            if not doc:
                erp.insert({"doctype": "Server Script", "name": name, "__newname": name, "script_type": "API",
                            "api_method": name, "allow_guest": 0, "disabled": 0, "script": body})
                counts["added"] += 1
            elif (doc.get("script") != body or doc.get("disabled") or doc.get("script_type") != "API"
                  or doc.get("api_method") != name):
                # A script of this name made by hand (another type, or another api_method) would leave
                # /api/method/<name> unregistered, so those fields are set too, not only the body.
                erp.update("Server Script", name, {"script_type": "API", "api_method": name, "allow_guest": 0,
                                                   "script": body, "disabled": 0})
                counts["updated"] += 1
            else:
                counts["unchanged"] += 1
        except HttpError as e:
            msg = frappe_error(e.body)
            if "disabled" in msg.lower() or "server_script_enabled" in msg:
                raise Blocked("Server Scripts are switched off on this ERPNext site. On the ERPNext server run: "
                              "bench set-config -g server_script_enabled 1   (then restart the bench) and run setup again.")
            if e.status == 403 or "Script Manager" in msg:
                raise Blocked(f"The API key's user may not write Server Scripts ({msg}). Give the user the "
                              "Script Manager role (and System Manager), or use the Administrator's key.")
            raise Blocked(f"Installing server script {name} failed: {msg}")
    log("ok    server scripts: " + ", ".join(f"{v} {k}" for k, v in counts.items()))
    verify_server_scripts(erp)


def verify_server_scripts(erp):
    """Every mes_* file must be an enabled API Server Script whose api_method is its own name: that is what
    ERPNext looks up for /api/method/mes_xxx. A miss is what a caller sees as
    "Failed to get method for command mes_xxx", so stop here instead of handing over a broken install."""
    wanted = sorted(p.stem for p in SCRIPTS_DIR.glob("mes_*.py"))
    rows = erp.list("Server Script", filters=[["name", "like", "mes_%"]],
                    fields=["name", "script_type", "api_method", "disabled"])
    registered = {r["api_method"] for r in rows if r.get("script_type") == "API" and not r.get("disabled")}
    missing = [n for n in wanted if n not in registered]
    if missing:
        raise Blocked("These MES API methods are not registered on ERPNext after installing: "
                      + ", ".join(missing) + ". Check the Server Script list on the site, then run setup again.")
    log(f"ok    all {len(wanted)} MES API methods are registered on ERPNext")


def check_scripts_enabled(erp):
    try:
        enabled = erp.get_value("frappe.core.doctype.server_script.server_script.enabled")
    except HttpError:
        return
    if enabled is False:
        raise Blocked("Server Scripts are switched off on this ERPNext site. On the ERPNext server run: "
                      "bench set-config -g server_script_enabled 1   (then restart the bench) and run setup again.")
    if enabled:
        log("ok    Server Scripts are enabled on the site")


def check_operator(erp, email):
    """The shopfloor pages act for the signed-in person's ERPNext login."""
    u = erp.doc("User", email) if email else None
    if not u or not u.get("enabled"):
        log(f"WARN  {email or 'MES_ADMIN_EMAIL'} is not an enabled ERPNext user. The MES signs in with ERPNext "
            "itself, so MES_ADMIN_EMAIL must be an enabled ERPNext user.")
        return
    roles = {r["role"] for r in u.get("roles", [])}
    if not roles & {"Manufacturing User", "Manufacturing Manager", "System Manager", "Maintenance User", "Maintenance Manager"}:
        log(f"WARN  ERPNext user {email} has no Manufacturing or Maintenance role; the shopfloor will refuse it.")
    else:
        log(f"ok    {email} is an ERPNext user with shopfloor rights")


# ------------------------------------------------------------------------------------------ accounts
# One account per person: ERPNext holds the user, its roles and the password, and the web MES signs in with
# ERPNext itself, so there is a single copy to keep in step. What a person may do in the MES is decided by
# their ERPNext roles on every call (_prelude.py mes_operator).
#
# The admin (MES_ADMIN_EMAIL) gets every ERPNext role. The sample users (created when MES_SAMPLE_PASSWORD is
# set) show one MES role each. They use the reserved example.com domain because @local.test has no real
# top-level domain.
SAMPLE_USERS = [
    ("mes.operator@example.com", "MES", "Operator", ["Manufacturing User"]),
    ("mes.supervisor@example.com", "MES", "Supervisor", ["Manufacturing Manager", "Manufacturing User"]),
    ("mes.maintenance@example.com", "MES", "Maintenance", ["Maintenance User"]),
]
# Roles Frappe gives by itself, and Employee, which HRMS removes from any user not linked to an Employee record.
AUTOMATIC_ROLES = {"Administrator", "Guest", "All", "Desk User", "Employee", "Employee Self Service"}


def all_roles(erp):
    rows = erp.list("Role", filters={"disabled": 0}, fields=["name"])
    return sorted(r["name"] for r in rows if r["name"] not in AUTOMATIC_ROLES)


def erp_password_ok(s, email, password):
    """True when ERPNext accepts this email and password (a fresh session, nothing is kept)."""
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if s["site_name"]:
        headers["X-Frappe-Site-Name"] = s["site_name"]
    try:
        http("POST", s["erp_internal"] + "/api/method/login", headers,
             json.dumps({"usr": email, "pwd": password}).encode())
        return True
    except HttpError as e:
        if e.status in (401, 403, 417):
            return False
        raise


def is_common_password_rejection(error):
    return error.status == 417 and "commonly used password" in frappe_error(error.body).lower()


def warn_password_rejected(email):
    log(f"WARN  ERPNext rejected the requested password for {email}: it is similar to a commonly used password. "
        "The MES setup will continue, but the ERPNext password may not match; change the password or ERPNext "
        "password policy to sync it.")


def ensure_erp_account(erp, s, email, first, last, roles, password):
    """The ERPNext side of a person: enabled System User with at least these roles and this password."""
    for r in roles:
        if not erp.exists("Role", r):
            raise Blocked(f"ERPNext has no role {r!r} (needed by {email}).")
    u = erp.doc("User", email)
    if not u:
        doc = {"doctype": "User", "email": email, "first_name": first, "last_name": last,
               "user_type": "System User", "send_welcome_email": 0, "enabled": 1,
               "roles": [{"role": r} for r in roles], "new_password": password}
        try:
            erp.insert(doc)
        except HttpError as e:
            if not is_common_password_rejection(e):
                raise
            warn_password_rejected(email)
            del doc["new_password"]
            erp.insert(doc)
        log(f"added ERPNext user {email} ({len(roles)} roles)")
        return
    have = {r["role"] for r in u.get("roles", [])}
    need = [r for r in roles if r not in have]
    metadata_changed = bool(need or not u.get("enabled") or u.get("user_type") != "System User")
    if metadata_changed:
        erp.update("User", email, {"roles": u.get("roles", []) + [{"role": r} for r in need], "enabled": 1,
                                   "user_type": "System User"})
    password_changed = False
    password_rejected = False
    if not erp_password_ok(s, email, password):
        try:
            erp.update("User", email, {"new_password": password})
            password_changed = True
        except HttpError as e:
            if not is_common_password_rejection(e):
                raise
            warn_password_rejected(email)
            password_rejected = True
    if metadata_changed or password_changed:
        what = ([f"{len(need)} roles"] if need else []) + (["password"] if password_changed else [])
        log(f"upd   ERPNext user {email}: {', '.join(what) or 'enabled'}")
    elif not password_rejected:
        log(f"ok    ERPNext user {email}")


def ensure_accounts(erp, s):
    """Make the admin and the sample users on ERPNext (idempotent). The web MES signs in with ERPNext itself,
    so only the ERPNext side is made."""
    step("Accounts: the MES logins on ERPNext")
    email, password = s["admin_email"], s["admin_password"]
    if not email or not password:
        raise Blocked("Set MES_ADMIN_EMAIL and MES_ADMIN_PASSWORD in .env (the MES admin).")
    if len(password) < 8:
        raise Blocked("MES_ADMIN_PASSWORD must be at least 8 characters.")
    first, _, last = (s["admin_name"] or "MES Admin").partition(" ")
    ensure_erp_account(erp, s, email, first, last, all_roles(erp), password)

    sample_pw = env("MES_SAMPLE_PASSWORD")
    if not sample_pw:
        log("info  no sample users (set MES_SAMPLE_PASSWORD to add them)")
        return
    if len(sample_pw) < 8:
        raise Blocked("MES_SAMPLE_PASSWORD must be at least 8 characters.")
    for m_email, m_first, m_last, roles in SAMPLE_USERS:
        ensure_erp_account(erp, s, m_email, m_first, m_last, roles, sample_pw)


# -------------------------------------------------------------------------------------------- main

def run_check():
    """Read-only: what the site has and what the web MES install would do."""
    s = load_settings()
    erp, who = connect(s)
    step("ERPNext prerequisites")
    if who["admin"]:
        check_scripts_enabled(erp)
    installed = erp.exists("Server Script", "mes_work_orders") if who["admin"] else None
    log(f"info  MES server scripts installed: {'yes' if installed else 'no' if installed is False else 'unknown (key is not an admin)'}")
    log(f"info  the key can install the MES: {'yes' if who['admin'] else 'no (needs System Manager)'}")
    if who["admin"]:
        check_operator(erp, s["admin_email"])
    log("\nCHECK PASSED: the web MES install can run.")
    return 0


def run_accounts():
    s = load_settings()
    erp, who = connect(s)
    if not who["admin"]:
        raise Blocked("Syncing accounts needs a System Manager's API key in ERPNEXT_API_KEY.")
    ensure_accounts(erp, s)
    check_operator(erp, s["admin_email"])
    log("")
    log("ACCOUNTS OK.")
    return 0


def run_web():
    """The web MES (mes_web app, pages at <ERPNext>/mes/<page>): install the MES on ERPNext and the logins.
    The dedicated MES API user and its key are kept (setup state file), for integrations and test tools;
    the web pages never use them: they call ERPNext with the signed-in person's session."""
    s = load_settings()
    erp, who = connect(s)
    if not who["admin"]:
        raise Blocked("The web MES install needs a System Manager's API key in ERPNEXT_API_KEY.")
    site = discover_site(erp, who)
    step("ERPNext prerequisites")
    check_scripts_enabled(erp)
    step("Installing the MES on ERPNext (web MES)")
    ensure_custom_fields(erp)
    for spec in mes_schema.CHILD_DOCTYPES + mes_schema.DOCTYPES:
        ensure_doctype(erp, spec)
    ensure_read_roles(erp)
    if s["api_user_mode"] == "dedicated":
        # Kept for integrations and test tools (the sim's simsession.py). Its key stays in the setup state
        # file; the web pages never see it.
        ensure_api_user(erp, s, load_state())
        api_users = [s["api_user_email"]]
    else:
        api_users = [who["user"]]
    ensure_server_scripts(erp, site, api_users)
    ensure_accounts(erp, s)
    check_operator(erp, s["admin_email"])
    step("Web MES pages")
    try:
        hdr = {"X-Frappe-Site-Name": s["site_name"]} if s["site_name"] else {}
        status, _h, _t = http("GET", s["erp_internal"] + "/mes/plant-dashboard", hdr, None,
                              urllib.request.build_opener(NoRedirect), timeout=30)
    except HttpError as e:
        status = e.status
    if status in (301, 302, 303):
        log("ok    /mes/ answers (sends a signed-out visitor to the ERPNext login)")
    else:
        log(f"WARN  {s['erp_url']}/mes/plant-dashboard answered HTTP {status}: install the mes_web app on the bench "
            "(bench --site <site> install-app mes_web)")
    log("")
    log("=" * 72)
    log("Web MES is ready.")
    log(f"  Open:     {s['erp_url']}/mes/   (sign in with your ERPNext login)")
    log(f"  Admin:    {s['admin_email']} (MES_ADMIN_PASSWORD)")
    if env("MES_SAMPLE_PASSWORD"):
        log("  Samples:  " + ", ".join(u[0] for u in SAMPLE_USERS) + " (MES_SAMPLE_PASSWORD)")
    log("=" * 72)
    return 0


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    if cmd not in ("check", "accounts", "web"):
        log(__doc__)
        return 2
    try:
        if cmd == "web":
            return run_web()
        if cmd == "accounts":
            return run_accounts()
        return run_check()
    except Blocked as e:
        log("")
        log("SETUP STOPPED: " + str(e))
        return 1
    except HttpError as e:
        log("")
        log(f"SETUP FAILED: HTTP {e.status} from {e.url}: {frappe_error(e.body)}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
