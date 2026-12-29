app_name = "pis_bridge"
app_title = "PIS Bridge"
app_publisher = "SHRDC"
app_description = "Inbound bridge for the Production Intelligence System (PIS): idempotently stores finalized snapshot webhooks"
app_email = "mes@example.com"
app_license = "MIT"

# The receiver is the whitelisted method pis_bridge.api.receive_snapshot
# (POST /api/method/pis_bridge.api.receive_snapshot). It is deliberately NOT
# guest-accessible: the PIS service authenticates with an ERPNext API
# key/secret (Authorization: token <key>:<secret>), sent as the PIS env var
# ERPNEXT_WEBHOOK_TOKEN. Delivery is idempotent — see pis_bridge/payload.py
# for the wire contract and pis_bridge/api.py for the upsert.

# Frappe Flow (v16.62+): sync_tools / sync_agents run on after_migrate and
# after_app_install, creating locked system-generated Flow Tool / Agent / Skill rows.
flow_tools = [
    "pis_bridge.tools.pis_schedule_variance",
    "pis_bridge.tools.pis_oee_reference",
    "pis_bridge.tools.pis_downtime",
    "pis_bridge.tools.pis_frozen_snapshots",
    "pis_bridge.tools.pis_current_schedule",
]
flow_agents = ["pis_bridge.agents.get_agents"]
