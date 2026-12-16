"""MES -> Node-RED: Job Card events for the machine-signal layer.

ERPNext tells Node-RED about every Job Card change through one standard Webhook (Integrations > Webhook), so there is
no custom document hook in this app and the webhook can be inspected, disabled or re-pointed from the ERPNext UI.
Every request is signed (X-Frappe-Webhook-Signature = base64 HMAC-SHA256 of the body with the webhook secret) and the
Node-RED flow (box/node-red) rejects anything without a valid signature.

    bench --site <site> execute mes_web.node_red.ensure_webhook --kwargs "{'url': 'http://node-red:1880/mes/job-card'}"

Safe to run again: it updates the existing webhook and keeps its secret unless a new one is given.
"""
import secrets

import frappe

WEBHOOK_NAME = "MES Job Card to Node-RED"

# The body Node-RED receives (Jinja, rendered per Job Card by ERPNext). Kept small and flat: what a machine or
# station display needs, not the whole document. tojson quotes strings and turns None into null.
# open_logs = time logs with a start and no end: the only reliable "the clock is running" signal, because ERPNext
# leaves status at "Work In Progress" after a pause and may overwrite it with "Material Transferred".
WEBHOOK_JSON = """{% set open = doc.time_logs | selectattr("to_time", "none") | list %}{
  "event": "job_card",
  "job_card": {{ doc.name | tojson }},
  "workstation": {{ doc.workstation | tojson }},
  "work_order": {{ doc.work_order | tojson }},
  "operation": {{ doc.operation | tojson }},
  "item_code": {{ doc.production_item | tojson }},
  "status": {{ doc.status | tojson }},
  "docstatus": {{ doc.docstatus or 0 }},
  "is_paused": {{ doc.is_paused or 0 }},
  "for_quantity": {{ doc.for_quantity or 0 }},
  "completed_qty": {{ doc.total_completed_qty or 0 }},
  "open_logs": {{ open | length }},
  "running_since": {{ (open[0].from_time if open else none) | tojson }},
  "modified": {{ doc.modified | tojson }}
}"""


def ensure_webhook(url: str, secret: str | None = None, enabled: int = 1) -> dict:
    """Create or update the Job Card webhook. Returns {name, url, secret} for the Node-RED installer."""
    if frappe.db.exists("Webhook", WEBHOOK_NAME):
        wh = frappe.get_doc("Webhook", WEBHOOK_NAME)
        secret = secret or wh.get_password("webhook_secret", raise_exception=False) or secrets.token_urlsafe(32)
    else:
        wh = frappe.new_doc("Webhook")
        wh.name = WEBHOOK_NAME
        wh.set("__newname", WEBHOOK_NAME)
        secret = secret or secrets.token_urlsafe(32)
    wh.update(
        {
            "webhook_doctype": "Job Card",
            "webhook_docevent": "on_change",  # every saved change: start, pause, report, submit, cancel
            "enabled": enabled,
            "request_url": url,
            "request_method": "POST",
            "request_structure": "JSON",
            "webhook_json": WEBHOOK_JSON,
            "enable_security": 1,
            "webhook_secret": secret,
            "timeout": 5,
        }
    )
    wh.set("webhook_headers", [])
    wh.append("webhook_headers", {"key": "Content-Type", "value": "application/json"})
    wh.save(ignore_permissions=True)
    frappe.db.commit()
    return {"name": wh.name, "url": url, "secret": secret}


def sample_payload(job_card: str) -> dict:
    """What the webhook would send for one Job Card (for tests and for seeing the shape)."""
    from frappe.integrations.doctype.webhook.webhook import get_webhook_data

    return get_webhook_data(frappe.get_doc("Job Card", job_card), frappe.get_doc("Webhook", WEBHOOK_NAME))
