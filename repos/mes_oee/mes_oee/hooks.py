app_name = "mes_oee"
app_title = "MES OEE"
app_publisher = "SHRDC"
app_description = "OEE engine for the MES: per-workstation and plant A/P/Q/OEE from Job Cards, Workstations and Downtime Entries"
app_email = "mes@example.com"
app_license = "MIT"
required_apps = ["erpnext"]

# The OEE API is the whitelisted methods in mes_oee/api.py (/api/method/mes_oee.api.*), called directly by
# the web MES. after_install stores the OEE Settings defaults; after_migrate removes the API Server Scripts
# that older versions installed. See mes_oee/install.py.
after_install = "mes_oee.install.after_install"
after_migrate = "mes_oee.install.after_migrate"
