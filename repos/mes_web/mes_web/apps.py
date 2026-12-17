"""The MES tile on the Frappe apps screen (/desk, /apps): shown only to people who may open the MES pages."""
import frappe


def has_app_permission() -> bool:
    # Same rule as the page gate in www/mes_page.py, so the tile never leads to a 403.
    from mes_web.www.mes_page import MES_ROLES

    return frappe.session.user == "Administrator" or bool(set(frappe.get_roles()) & MES_ROLES)
