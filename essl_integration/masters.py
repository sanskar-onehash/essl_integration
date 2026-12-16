import base64
import csv
import io
import zipfile
from collections import Counter

import frappe
from frappe.utils import getdate
from openpyxl import load_workbook

from .matching import employee, fields

PRESETS = {
    "ESSL Device": {"code": "SerialNumber", "label": "DeviceSName"},
    "ESSL User Mapping": {"code": "DeviceCode", "label": "EmployeeName"},
}


def table(payload):
    if len(payload) > 8_000_000:
        frappe.throw("Choose an export smaller than 6 MB.")
    raw = base64.b64decode(payload, validate=True)
    if raw.startswith(b"PK"):
        stream = io.BytesIO(raw)
        with zipfile.ZipFile(stream) as archive:
            if sum(item.file_size for item in archive.infolist()) > 32_000_000:
                frappe.throw("Workbook exceeds the expanded size limit.")
        book = load_workbook(stream, read_only=True, data_only=True)
        try:
            rows = []
            for row in book.active.rows:
                if len(rows) > 5000 or len(row) > 200:
                    frappe.throw("Maximum 5000 rows and 200 columns per import.")

                def cell_text(cell):
                    if (
                        isinstance(cell.value, int)
                        and str(cell.number_format).strip("0") == ""
                    ):
                        return str(cell.value).zfill(len(cell.number_format))
                    return str(cell.value) if cell.value is not None else ""

                rows.append([cell_text(cell) for cell in row])
        finally:
            book.close()
    else:
        content = raw.decode("utf-8-sig")
        rows = list(
            csv.reader(
                io.StringIO(content),
                delimiter="\t" if "\t" in content.partition("\n")[0] else ",",
            )
        )
    if not rows or len(rows) > 5001 or len(rows[0]) > 200:
        frappe.throw("Choose an export with headers and at most 5000 data rows.")
    headers = [v.strip() for v in rows[0]]
    if len(set(headers)) != len(headers):
        frappe.throw("Column headings must be unique.")
    return headers, [dict(zip(headers, row)) for row in rows[1:] if any(row)]


@frappe.whitelist()
def identifiers():
    frappe.only_for(["System Manager", "ESSL Manager"])
    return fields()


@frappe.whitelist()
def connection_options():
    from collections import Counter
    from frappe.utils.momentjs import get_all_timezones

    frappe.has_permission("ESSL Connection", throw=True)
    meta = frappe.get_meta("Employee")
    options = [
        {
            "value": name,
            "label": frappe._(
                "Employee ID" if name == "name" else meta.get_field(name).label
            ),
        }
        for name in fields()
    ]
    counts = Counter(option["label"] for option in options)
    for option in options:
        if counts[option["label"]] > 1:
            option["label"] += " (" + option["value"] + ")"
    return {"employee_fields": options, "timezones": get_all_timezones()}


@frappe.whitelist(methods=["POST"])
def upload(
    connection,
    master,
    payload,
    mapping=None,
    selected=None,
    overrides=None,
    valid_from=None,
):
    frappe.only_for(["System Manager", "ESSL Manager"])
    c = frappe.get_doc("ESSL Connection", connection)
    c.check_permission("write")
    if master not in PRESETS:
        frappe.throw("Unsupported master.")
    headers, rows = table(payload)
    if not mapping:
        return dict(
            headers=headers,
            preset=PRESETS[master],
            sample={h: rows[0].get(h, "") for h in headers} if rows else {},
        )
    mapping = frappe.parse_json(mapping)
    if mapping.get("code") not in headers:
        frappe.throw("Select a code column.")
    apply = selected is not None
    selection = set(frappe.parse_json(selected) or []) if apply else set()
    overrides = frappe.parse_json(overrides) or {}
    day = getdate(valid_from or c.start_from)
    counts = Counter(row.get(mapping["code"], "").strip() for row in rows)
    results = []
    if apply:
        frappe.db.get_value(c.doctype, c.name, "name", for_update=True)
    for i, row in enumerate(rows):
        code = row.get(mapping["code"], "").strip()
        label = row.get(mapping.get("label"), "").strip()
        target = None
        values = {"connection": connection, "company": c.company}
        reason = "Ready"
        if not code or counts[code] > 1:
            reason = "Missing or duplicate code"
        elif master == "ESSL Device":
            values.update(serial_number=code, device_label=label or code, enabled=0)
            if frappe.db.exists(
                master, {"connection": connection, "serial_number": code}
            ):
                reason = "Existing"
        else:
            target = overrides.get(str(i)) or employee(c, code, day, explicit=False)
            values.update(external_code=code, employee=target, valid_from=day)
            if frappe.db.exists(
                master, {"connection": connection, "external_code": code}
            ):
                reason = "Existing"
            elif not target or not frappe.db.exists(
                "Employee", {"name": target, "company": c.company, "status": "Active"}
            ):
                reason = "Select employee"
        if apply and i in selection and reason == "Ready":
            frappe.db.savepoint("master_row")
            try:
                frappe.get_doc(dict(doctype=master, **values)).insert()
                reason = "Created"
            except (
                frappe.ValidationError,
                frappe.DuplicateEntryError,
                frappe.UniqueValidationError,
            ):
                frappe.db.rollback(save_point="master_row")
                reason = "Conflict - review code and existing assignments"
        results.append(
            dict(index=i, code=code, label=label, employee=target, reason=reason)
        )
    if apply:
        from .sync import record, RUN

        record(
            RUN,
            company=c.company,
            mode="Master Import",
            state="Succeeded",
            fetched=len(results),
            imported=sum(r["reason"] == "Created" for r in results),
            message=master,
        )
    return results


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def candidates(doctype, txt, searchfield, start, page_len, filters):
    frappe.only_for(["ESSL Manager", "System Manager"])
    c = frappe.get_doc("ESSL Connection", frappe.parse_json(filters)["connection"])
    c.check_permission("write")
    term = ["like", "%" + txt + "%"]
    return frappe.get_all(
        "Employee",
        filters={"company": c.company, "status": "Active"},
        or_filters={"name": term, "employee_name": term},
        fields=["name", "employee_name", "department", "designation"],
        as_list=True,
        start=start,
        page_length=min(page_len, 50),
        order_by="employee_name, name",
    )


@frappe.whitelist(methods=["POST"])
def match_receipt(receipt, employee_name):
    from .sync import RECEIPT, locked_device

    frappe.only_for(["ESSL Manager", "System Manager"])
    r = frappe.get_doc(RECEIPT, receipt)
    r.check_permission("read")
    device = locked_device(r.device)
    r.reload()
    c = frappe.get_doc("ESSL Connection", device.connection)
    c.check_permission("write")
    if r.state != "Needs Review" or employee(c, r.source_code, r.source_time):
        frappe.throw(
            "This punch already has an employee match or does not need review."
        )
    return (
        frappe.get_doc(
            dict(
                doctype="ESSL User Mapping",
                connection=c.name,
                external_code=r.source_code,
                employee=employee_name,
                valid_from=getdate(r.source_time),
            )
        )
        .insert()
        .name
    )
