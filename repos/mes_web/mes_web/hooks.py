app_name = "mes_web"
app_title = "MES Web"
app_publisher = "SHRDC"
app_description = "The MES pages served by ERPNext itself (/mes/<page>): the AppSmith page widgets without AppSmith"
app_email = "mes@example.com"
app_license = "MIT"
required_apps = ["frappe"]

# The MES tile on the apps screen (/desk): opens the MES pages. Shown only to users with an MES role (mes_web.apps).
add_to_apps_screen = [
    {
        "name": app_name,
        "logo": "/assets/mes_web/mes-logo.svg",
        "title": "MES",
        "route": "/mes",
        "has_permission": "mes_web.apps.has_app_permission",
    }
]

# /mes            -> the default page (Work Orders, as in AppSmith)
# /mes/<page>     -> one MES page (slug as in AppSmith: work-orders, shopfloor, plant-dashboard ...)
# Nothing else: no DocTypes, no fixtures, no hooks on documents (Node-RED gets Job Card events from a standard
# ERPNext Webhook, made by mes_web.node_red.ensure_webhook). The business logic stays in the mes_* API Server
# Scripts (box/erpnext/server_scripts), which the pages call with the signed-in user's session.
website_route_rules = [
    {"from_route": "/mes/<mes_page>", "to_route": "mes_page"},
    {"from_route": "/mes", "to_route": "mes_page"},
]
