import frappe


def roles():
    for role in ("ESSL Manager", "ESSL Operator"):
        if not frappe.db.exists("Role", role):
            frappe.get_doc({"doctype": "Role", "role_name": role}).insert(
                ignore_permissions=True
            )
