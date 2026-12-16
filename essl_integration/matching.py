import frappe
from frappe.utils import getdate


def fields():
    return ["name"] + sorted(
        f.fieldname
        for f in frappe.get_meta("Employee").fields
        if f.fieldtype == "Data"
        and not f.permlevel
        and not f.hidden
        and f.fieldname != "employee_name"
    )


def employee(connection, code, day, explicit=True):
    def equal(value):
        return (value or "").casefold() if connection.ignore_case else (value or "")

    if explicit:
        maps = frappe.get_all(
            "ESSL User Mapping",
            filters={"connection": connection.name, "external_code": code},
            fields=["employee", "external_code", "valid_from", "valid_until"],
        )
        matches = [
            m.employee
            for m in maps
            if equal(m.external_code) == equal(code)
            and getdate(m.valid_from) <= getdate(day)
            and (not m.valid_until or getdate(day) <= getdate(m.valid_until))
        ]
        if matches:
            if len(matches) == 1 and frappe.db.exists(
                "Employee",
                {"name": matches[0], "company": connection.company, "status": "Active"},
            ):
                return matches[0]
            return None
    field = connection.employee_field or "name"
    if field not in fields():
        frappe.throw("Select a supported Employee identifier.")
    rows = frappe.get_all(
        "Employee",
        filters={"company": connection.company, "status": "Active", field: code},
        fields=list(dict.fromkeys(["name", field])),
    )
    hits = [r.name for r in rows if equal(r.get(field)) == equal(code)]
    return hits[0] if len(hits) == 1 else None
