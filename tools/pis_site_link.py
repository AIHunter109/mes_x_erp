#!/usr/bin/env python3
"""Wire an ERPNext bench to a PIS stack (cross-platform, stdlib only).

This is the ERPNext-device side of the PIS <-> ERPNext integration. The
PIS-device side is `--remote-erpnext-url` in the pis_prod_int_sys installer
(scripts/install.py): it points PIS at this site's pis_bridge receiver and
prints the command to run here.

What this tool does (idempotent - it checks what is already there first and
only does what is missing):

  1. verifies the bench is usable (docker container or host path);
  2. installs the pis_bridge app when missing: copy from --pis-bridge-src,
     `pip install -e`, register it in sites/apps.txt;
  3. runs `bench --site <site> install-app pis_bridge` when the site does
     not have the app yet (registers the Flow tools/skill/agent hooks and
     migrates);
  4. points the site at PIS: pis_api_base_url / pis_api_token /
     pis_api_timeout in site_config.json, then clear-cache and a bench
     container restart so running workers pick up the config (Frappe caches
     site config per worker). Host benches: you are asked to restart the
     serve process manually;
  5. verifies: reads the config back and probes PIS /api/v1/health from the
     bench (warn-only - the PIS machine may simply be offline).

With --rotate-webhook-keys it additionally generates a fresh API key pair
for the webhook user and prints it once (this ROTATES that user's
api_secret); paste it into the PIS machine's root .env as
ERPNEXT_WEBHOOK_TOKEN=<api_key>:<api_secret> and re-run the PIS installer
to verify the route.

Examples:

    python tools/pis_site_link.py --pis-url http://192.168.1.20:8001 \
        --pis-token <PIS_API_TOKEN> --rotate-webhook-keys

    # bench on this host instead of a container
    python tools/pis_site_link.py --pis-url http://localhost:8001 \
        --bench-path /path/to/frappe-bench --site frontend

The --pis-token value is never printed. Safe to re-run at any time.
Exit codes: 0 ok (warnings possible), 1 fatal, 2 bad arguments.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

APP = "pis_bridge"
APP_FILE = "apps/pis_bridge/pis_bridge/api.py"
DEFAULT_CONTAINER = "comp_demo-bench-1"
DEFAULT_BENCH_DIR = "/home/frappe/frappe-bench"
DEFAULT_SITE = "frontend"
DEFAULT_ERPNEXT_URL = "http://localhost:8000"

# Runs inside the bench container (its venv python) to probe a URL.
_PROBE_SCRIPT = (
    "import sys, urllib.request, urllib.error\n"
    "try:\n"
    "    with urllib.request.urlopen(sys.argv[1], timeout=10) as r:\n"
    "        print(r.status)\n"
    "except urllib.error.HTTPError as e:\n"
    "    print(e.code)\n"
    "except OSError as e:\n"
    "    print('ERR ' + str(e))\n"
)

# Writes stdin to a path inside the bench (used for sites/apps.txt).
_WRITE_SCRIPT = (
    "import sys\n"
    "data = sys.stdin.read()\n"
    "open(sys.argv[1], 'w', encoding='utf-8').write(data)\n"
)


class LinkError(RuntimeError):
    """Fatal, user-actionable error."""


# ---------------------------------------------------------------------------
# Pure logic (unit-tested; no docker, no bench needed)
# ---------------------------------------------------------------------------

def ensure_apps_txt(text: str, app: str = APP) -> tuple[str, bool]:
    """Return (new_text, changed) with `app` present as a whole line."""
    lines = text.splitlines()
    if app in [ln.strip() for ln in lines]:
        return text, False
    lines.append(app)
    return "\n".join(lines) + "\n", True


def config_updates(current: dict | None, *, url: str,
                   token: str) -> dict[str, str]:
    """Site-config keys that must change (missing or differing values)."""
    wanted = {"pis_api_base_url": url, "pis_api_token": token,
              "pis_api_timeout": "10"}
    current = current or {}
    return {k: v for k, v in wanted.items() if current.get(k) != v}


def parse_generate_keys_output(text: str) -> dict[str, str]:
    """Parse `bench execute ... generate_keys` output into {api_key,
    api_secret}. bench prints a Python dict repr; tolerate JSON and noise."""
    text = (text or "").strip()
    for loader in (json.loads, ast.literal_eval):
        try:
            value = loader(text)
        except (ValueError, SyntaxError):
            continue
        if isinstance(value, dict) and value.get("api_key") \
                and value.get("api_secret"):
            return {"api_key": str(value["api_key"]),
                    "api_secret": str(value["api_secret"])}
    key = re.search(r"['\"]api_key['\"]:\s*['\"]([^'\"]+)['\"]", text)
    secret = re.search(r"['\"]api_secret['\"]:\s*['\"]([^'\"]+)['\"]", text)
    if key and secret:
        return {"api_key": key.group(1), "api_secret": secret.group(1)}
    raise LinkError(
        "could not parse generate_keys output; expected a dict with "
        "api_key and api_secret. Output was:\n" + text[:400]
    )


def http_status(url: str) -> str:
    """GET a URL from this host; return the status as str ('ERR ...' on
    connection problems). Never raises."""
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            return str(resp.status)
    except urllib.error.HTTPError as exc:
        return str(exc.code)
    except OSError as exc:
        return f"ERR {exc}"


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="wire an ERPNext bench to a PIS stack (idempotent)")
    parser.add_argument("--pis-url", required=True, metavar="URL",
                        help="PIS base URL reachable from this machine "
                             "(e.g. http://192.168.1.20:8001)")
    parser.add_argument("--pis-token", metavar="TOKEN",
                        help="PIS_API_TOKEN from the PIS machine's root "
                             ".env (default: the PIS_API_TOKEN env var)")
    parser.add_argument("--site", default=DEFAULT_SITE,
                        help=f"ERPNext site (default: {DEFAULT_SITE})")
    bench = parser.add_mutually_exclusive_group()
    bench.add_argument("--bench-container", metavar="NAME",
                       help=f"frappe-bench docker container "
                            f"(default: {DEFAULT_CONTAINER})")
    bench.add_argument("--bench-path", metavar="PATH",
                       help="frappe-bench directory on this host "
                            "(mutually exclusive with --bench-container)")
    parser.add_argument("--pis-bridge-src", metavar="PATH",
                        help="pis_bridge app source (default: "
                             "mes/repos/pis_bridge next to this file)")
    parser.add_argument("--erpnext-url", metavar="URL",
                        default=DEFAULT_ERPNEXT_URL,
                        help="ERPNext URL waited for after a restart "
                             f"(default: {DEFAULT_ERPNEXT_URL})")
    parser.add_argument("--rotate-webhook-keys", action="store_true",
                        help="after wiring, generate a fresh API key pair "
                             "for --webhook-user and print it once (this "
                             "ROTATES that user's api_secret)")
    parser.add_argument("--webhook-user", default="Administrator",
                        help="user whose keys --rotate-webhook-keys "
                             "generates (default: Administrator)")
    parser.add_argument("--no-restart", action="store_true",
                        help="do not restart the bench container after "
                             "config changes")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the plan; change nothing")
    args = parser.parse_args(argv)

    args.pis_url = args.pis_url.strip().rstrip("/")
    if not args.pis_url.startswith(("http://", "https://")):
        parser.error("--pis-url must be an absolute http(s) URL, e.g. "
                     "http://192.168.1.20:8001")
    args.pis_token = (args.pis_token
                      or os.environ.get("PIS_API_TOKEN") or "")
    if not args.pis_token and not args.dry_run:
        parser.error("--pis-token is required (or set the PIS_API_TOKEN "
                     "env var); use the value from the PIS machine's "
                     "root .env")
    if args.bench_path:
        args.bench_path = str(Path(args.bench_path).expanduser())
        args.bench_container = None
    else:
        args.bench_container = args.bench_container or DEFAULT_CONTAINER
        args.bench_path = None
    if args.pis_bridge_src:
        args.pis_bridge_src = str(Path(args.pis_bridge_src).expanduser())
    else:
        args.pis_bridge_src = str(
            Path(__file__).resolve().parents[1] / "repos" / APP)
    return args


# ---------------------------------------------------------------------------
# Bench abstractions (container via docker exec, or host path)
# ---------------------------------------------------------------------------

class ContainerBench:
    kind = "container"

    def __init__(self, container: str):
        self.container = container
        self.bench_dir = DEFAULT_BENCH_DIR

    def exec(self, argv: list[str], *, timeout: int = 900,
             stdin: str | None = None, user: str | None = None):
        cmd = ["docker", "exec"]
        if user:
            cmd += ["-u", user]
        cmd += ["-w", self.bench_dir, self.container, *argv]
        return subprocess.run(cmd, input=stdin, capture_output=True,
                              text=True, timeout=timeout)

    def bench(self, *args: str, timeout: int = 900):
        return self.exec(["bench", *args], timeout=timeout)

    def ensure_running(self) -> None:
        try:
            proc = subprocess.run(
                ["docker", "inspect", "-f", "{{.State.Status}}",
                 self.container],
                capture_output=True, text=True, timeout=30)
        except (subprocess.SubprocessError, OSError) as exc:
            raise LinkError(f"docker not usable: {exc}") from exc
        if proc.returncode != 0:
            raise LinkError(
                f"container '{self.container}' not found. Create the "
                "ERPNext bench first, or use --bench-path for a host bench.")
        state = proc.stdout.strip()
        if state == "running":
            return
        if state in ("created", "exited"):
            print(f"      starting {self.container} ...")
            if subprocess.run(["docker", "start", self.container],
                              capture_output=True, timeout=120
                              ).returncode != 0:
                raise LinkError(f"docker start {self.container} failed")
            return
        raise LinkError(
            f"container '{self.container}' is '{state}'; start it first "
            f"(docker start {self.container})")

    def has_app_file(self) -> bool:
        return self.exec(["test", "-f", APP_FILE], timeout=30).returncode == 0

    def copy_app(self, src: Path) -> None:
        self.exec(["mkdir", "-p", "apps/pis_bridge"], timeout=30)
        proc = subprocess.run(
            ["docker", "cp", f"{src}/.",
             f"{self.container}:{self.bench_dir}/apps/pis_bridge"],
            capture_output=True, text=True, timeout=300)
        if proc.returncode != 0:
            raise LinkError("docker cp failed: "
                            + (proc.stderr or "").strip()[:300])
        # docker cp preserves host-side ownership; the bench runs as frappe.
        proc = self.exec(["chown", "-R", "frappe:frappe",
                          f"{self.bench_dir}/apps/pis_bridge"],
                         user="root", timeout=120)
        if proc.returncode != 0:
            print("WARN  chown inside the container failed; if "
                  "'pip install -e' hits permission errors, fix the "
                  "ownership of apps/pis_bridge manually")

    def read_site_config(self, site: str) -> dict | None:
        proc = self.exec(["cat", f"{self.bench_dir}/sites/{site}/"
                                  "site_config.json"], timeout=30)
        if proc.returncode != 0:
            print(f"WARN  cannot read sites/{site}/site_config.json "
                  f"({(proc.stderr or '').strip()[:160]}); writing keys "
                  "anyway")
            return None
        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError:
            print("WARN  site_config.json is not valid JSON; set-config "
                  "will repair it")
            return None

    def write_apps_txt(self, text: str) -> None:
        path = f"{self.bench_dir}/sites/apps.txt"
        proc = self.exec(["python3", "-c", _WRITE_SCRIPT, path],
                         stdin=text, timeout=60)
        if proc.returncode != 0:
            raise LinkError("cannot write sites/apps.txt: "
                            + (proc.stderr or "").strip()[:200])

    def read_apps_txt(self) -> str:
        proc = self.exec(["cat", f"{self.bench_dir}/sites/apps.txt"],
                         timeout=30)
        return proc.stdout if proc.returncode == 0 else ""

    def health(self, url: str) -> str:
        proc = self.exec(["env/bin/python", "-c", _PROBE_SCRIPT, url],
                         timeout=30)
        return (proc.stdout or "").strip() or "ERR no output"

    def restart(self) -> None:
        proc = subprocess.run(["docker", "restart", self.container],
                              capture_output=True, text=True, timeout=180)
        if proc.returncode != 0:
            raise LinkError("docker restart failed: "
                            + (proc.stderr or "").strip()[:200])


class HostBench:
    kind = "host"

    def __init__(self, path: str):
        self.path = Path(path)
        self.bench_dir = str(self.path)
        if not (self.path / "sites").is_dir():
            raise LinkError(f"{self.path} does not look like a "
                            "frappe-bench (no sites/ directory)")
        if shutil.which("bench") is None:
            raise LinkError("bench CLI not found on PATH (expected for a "
                            "host bench)")

    def exec(self, argv: list[str], *, timeout: int = 900,
             stdin: str | None = None, user: str | None = None):
        if user:
            raise LinkError("running as another user is only supported for "
                            "container benches")
        return subprocess.run(argv, cwd=self.bench_dir, input=stdin,
                              capture_output=True, text=True,
                              timeout=timeout)

    def bench(self, *args: str, timeout: int = 900):
        return self.exec(["bench", *args], timeout=timeout)

    def has_app_file(self) -> bool:
        return (self.path / APP_FILE).is_file()

    def copy_app(self, src: Path) -> None:
        shutil.copytree(src, self.path / "apps" / APP, dirs_exist_ok=True)

    def read_site_config(self, site: str) -> dict | None:
        target = self.path / "sites" / site / "site_config.json"
        if not target.is_file():
            print(f"WARN  cannot read {target}; writing keys anyway")
            return None
        try:
            return json.loads(target.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            print("WARN  site_config.json unreadable/invalid; set-config "
                  "will repair it")
            return None

    def write_apps_txt(self, text: str) -> None:
        (self.path / "sites" / "apps.txt").write_text(text,
                                                      encoding="utf-8")

    def read_apps_txt(self) -> str:
        target = self.path / "sites" / "apps.txt"
        try:
            return target.read_text(encoding="utf-8")
        except OSError:
            return ""

    def health(self, url: str) -> str:
        return http_status(url)

    def restart(self) -> None:
        raise LinkError(
            "host benches are not restarted automatically: restart the "
            "bench serve process manually (or re-run without config "
            "changes)")


# ---------------------------------------------------------------------------
# Wiring flow
# ---------------------------------------------------------------------------

def _bench_sanity(bench, site: str) -> set[str] | None:
    """Return the set of installed apps, or None when unreachable."""
    try:
        proc = bench.bench("--version", timeout=60)
        if proc.returncode != 0:
            return None
        print(f"ok    bench reachable ({(proc.stdout or '').strip()})")
        proc = bench.bench("--site", site, "list-apps", timeout=120)
        if proc.returncode != 0:
            print(f"WARN  site '{site}' not found on this bench: "
                  + (proc.stderr or proc.stdout).strip()[:200])
            return None
        installed = {ln.split()[0]
                     for ln in (proc.stdout or "").splitlines() if ln.split()}
        print(f"ok    site '{site}' reachable")
        return installed
    except (subprocess.SubprocessError, OSError):
        return None


def _install_app_files(bench, args) -> None:
    src = Path(args.pis_bridge_src)
    if not (src / "pis_bridge" / "api.py").is_file():
        raise LinkError(f"pis_bridge source not found at {src}; pass "
                        "--pis-bridge-src (default: mes/repos/pis_bridge "
                        "next to setup-all.ps1)")
    print("      installing pis_bridge (copy + pip install -e) ...")
    bench.copy_app(src)
    proc = bench.exec(["env/bin/pip", "install", "-e", "apps/pis_bridge"],
                      timeout=900)
    if proc.returncode != 0:
        raise LinkError("pip install -e failed: "
                        + (proc.stderr or proc.stdout).strip()[-400:])
    new_text, changed = ensure_apps_txt(bench.read_apps_txt())
    if changed:
        bench.write_apps_txt(new_text)
        print("ok    added pis_bridge to sites/apps.txt")
    print("ok    pis_bridge installed on bench")


def _set_site_config(bench, args, updates: dict[str, str]) -> None:
    for key, value in updates.items():
        proc = bench.bench("--site", args.site, "set-config", key, value,
                           timeout=120)
        if proc.returncode != 0:
            raise LinkError(f"set-config {key} failed: "
                            + (proc.stderr or proc.stdout).strip()[-300:])
    bench.bench("--site", args.site, "clear-cache", timeout=120)
    print("ok    site config updated: " + ", ".join(sorted(updates)))


def _restart_and_wait(bench, args) -> None:
    if args.no_restart:
        print("WARN  --no-restart: running workers keep the old config "
              "until the bench is restarted")
        return
    if bench.kind != "container":
        print("WARN  host bench: restart the bench serve process manually "
              "so workers pick up the new site config")
        return
    print(f"      restarting {bench.container} so workers pick up the "
          "config ...")
    bench.restart()
    _wait_http(args.erpnext_url + "/api/method/ping", 3,
               "ERPNext back up")


def _wait_http(url: str, minutes: int, what: str) -> bool:
    deadline = time.time() + minutes * 60
    while time.time() < deadline:
        if http_status(url) == "200":
            print(f"ok    {what}")
            return True
        time.sleep(5)
    print(f"WARN  {what}: no HTTP 200 from {url} within {minutes} min; "
          "check 'docker logs' on the ERPNext machine")
    return False


def _rotate_webhook_keys(bench, args) -> None:
    proc = bench.bench("--site", args.site, "execute",
                       "frappe.core.doctype.user.user.generate_keys",
                       "--kwargs", json.dumps({"user": args.webhook_user}),
                       timeout=120)
    if proc.returncode != 0:
        raise LinkError("generate_keys failed: "
                        + (proc.stderr or proc.stdout).strip()[-400:])
    keys = parse_generate_keys_output(proc.stdout)
    print()
    print("  Webhook credential for the PIS machine (this ROTATED "
          f"{args.webhook_user}'s api_secret):")
    print(f"    ERPNEXT_WEBHOOK_TOKEN={keys['api_key']}:{keys['api_secret']}")
    print("  Paste it into the root .env on the PIS machine and re-run its "
          "installer to verify the route.")


def wire(bench, args) -> int:
    site = args.site
    if args.dry_run:
        installed = _bench_sanity(bench, site)
        if installed is None:
            print("WARN  bench not reachable; printing a best-effort plan "
                  "(no state was read)")
            installed = set()
        print("plan  (dry-run, nothing changes):")
        if not bench.has_app_file():
            print(f"        copy {args.pis_bridge_src} -> "
                  f"{bench.bench_dir}/apps/pis_bridge, pip install -e, "
                  "update sites/apps.txt")
        if APP not in installed:
            print(f"        bench --site {site} install-app {APP}")
        conf = bench.read_site_config(site)
        updates = config_updates(conf, url=args.pis_url,
                                 token=args.pis_token or "<PIS_API_TOKEN>")
        if updates:
            print("        set-config " + ", ".join(sorted(updates))
                  + ", clear-cache, restart bench")
        else:
            print(f"ok    site config already points at {args.pis_url}")
        print(f"        verify config read-back + PIS health "
              f"({args.pis_url}/api/v1/health)")
        return 0

    installed = _bench_sanity(bench, site)
    if installed is None:
        raise LinkError(
            f"bench not usable or site '{site}' not found. Container: "
            f"'docker ps' for {getattr(bench, 'container', bench.path)}; "
            "host bench: bench must be on PATH. Check and re-run "
            "(--site to change the site name).")

    if bench.has_app_file():
        print("ok    pis_bridge app present on bench")
    else:
        _install_app_files(bench, args)

    if APP in installed:
        print(f"ok    {APP} installed on site '{site}'")
    else:
        print(f"      install-app {APP} on site '{site}' (a few minutes) ...")
        proc = bench.bench("--site", site, "install-app", APP, timeout=1800)
        if proc.returncode != 0:
            raise LinkError("install-app failed: "
                            + (proc.stderr or proc.stdout).strip()[-400:])
        print(f"ok    {APP} installed on site '{site}'")

    conf = bench.read_site_config(site)
    updates = config_updates(conf, url=args.pis_url, token=args.pis_token)
    if not updates:
        print(f"ok    site config already points at {args.pis_url}")
    else:
        _set_site_config(bench, args, updates)
        _restart_and_wait(bench, args)

    # verify: read-back + health probe from the bench (warn-only)
    conf2 = bench.read_site_config(site) or {}
    if conf2.get("pis_api_base_url") == args.pis_url and \
            conf2.get("pis_api_token") == args.pis_token:
        print("ok    config read-back verified")
    else:
        print(f"WARN  config read-back mismatch; inspect sites/{site}/"
              "site_config.json")
    status = bench.health(args.pis_url + "/api/v1/health")
    if status == "200":
        print(f"ok    PIS health reachable from the bench: "
              f"{args.pis_url}/api/v1/health")
    else:
        print(f"WARN  PIS health probe returned {status} (PIS machine "
              "offline, firewalled, or wrong URL); the wiring is saved "
              "either way")

    if args.rotate_webhook_keys:
        _rotate_webhook_keys(bench, args)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.bench_path:
            bench = HostBench(args.bench_path)
        else:
            bench = ContainerBench(args.bench_container)
            if not args.dry_run:
                bench.ensure_running()
        return wire(bench, args)
    except LinkError as exc:
        print(f"FAIL  {exc}", file=sys.stderr)
        return 1
    except subprocess.TimeoutExpired as exc:
        print(f"FAIL  command timed out: {exc.cmd}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("FAIL  interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
