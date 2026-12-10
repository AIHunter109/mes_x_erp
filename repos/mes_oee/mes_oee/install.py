"""Install / migrate hooks.

`after_install` stores the OEE Settings defaults. The OEE API is the whitelisted methods in
``mes_oee.api`` (``get_oee``, ``get_workstation_oee``, ``get_oee_board``), which the web MES calls
directly at ``/api/method/mes_oee.api.*``. No API Server Script is created any more; `after_migrate`
removes the two pass-through wrappers that older versions installed.

Run the cleanup by hand with:  bench --site <site> execute mes_oee.install.remove_legacy_scripts
"""

from __future__ import annotations

import frappe

LEGACY_METHODS = ("mes_oee_dashboard", "mes_oee_board")
MARKER = "# managed by mes_oee"


def after_install():
    ensure_settings()


def after_migrate():
    remove_legacy_scripts()


def ensure_settings():
    """Save OEE Settings once so its defaults are stored."""
    doc = frappe.get_single("OEE Settings")
    if doc.use_bom_operation_time is None:
        doc.use_bom_operation_time = 1
    if doc.unknown_time_is_loss is None:
        doc.unknown_time_is_loss = 1
    doc.save(ignore_permissions=True)


def remove_legacy_scripts() -> list[str]:
    """Delete the pass-through API Server Scripts older mes_oee versions installed.

    A script whose body no longer starts with MARKER has local edits and is left in place.
    """
    out = []
    for method in LEGACY_METHODS:
        name = frappe.db.get_value("Server Script", {"script_type": "API", "api_method": method})
        if not name:
            continue
        script = frappe.db.get_value("Server Script", name, "script") or ""
        if not script.startswith(MARKER):
            out.append(f"Server Script {name} has local edits; left in place")
        else:
            frappe.delete_doc("Server Script", name, ignore_permissions=True, force=True)
            out.append(f"Server Script {name} removed (the API is now /api/method/mes_oee.api.*)")
        print(out[-1])
    frappe.db.commit()
    return out