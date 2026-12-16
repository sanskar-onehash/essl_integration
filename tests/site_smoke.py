import sys
import base64
from uuid import uuid4
from unittest.mock import patch
from datetime import datetime, timedelta
import frappe
from essl_integration import masters, sync, soap
from hrms.tests.test_utils import create_company

frappe.init(site=sys.argv[1], sites_path=".")
frappe.connect()
frappe.set_user("Administrator")


def doc(doctype, **fields):
    return frappe.get_doc(dict(doctype=doctype, **fields)).insert()


tag = uuid4().hex[:6]
try:
    if not frappe.db.exists("Warehouse Type", "Transit"):
        doc("Warehouse Type", name="Transit")
    co = create_company("Works " + tag, abbr="W" + tag)
    if not frappe.db.exists("Gender", "Female"):
        doc("Gender", gender="Female")
    emp = doc(
        "Employee",
        first_name="Sample",
        company=co.name,
        date_of_birth="1990-01-01",
        date_of_joining="2021-01-01",
        gender="Female",
        status="Active",
    )
    c = doc(
        "ESSL Connection",
        connection_name="Fixture " + tag,
        company=co.name,
        endpoint=f"https://example.invalid/{tag}/service.asmx",
        username="demo",
        password="fixture",
        source_timezone="UTC",
        start_from="2025-01-01",
        poll_minutes=1,
        overlap_minutes=10,
        enabled=1,
    )
    assert c.employee_field == "name"
    data = base64.b64encode(
        b"SerialNumber\tDeviceSName\n123\tGate\n\tInvalid\n"
    ).decode()
    args = dict(
        connection=c.name,
        master=sync.DEVICE,
        payload=data,
        mapping={"code": "SerialNumber", "label": "DeviceSName"},
    )
    assert masters.upload(**args)[1]["reason"] == "Missing or duplicate code"
    assert masters.upload(**args, selected=[0])[0]["reason"] == "Created"
    device = frappe.get_doc(sync.DEVICE, {"serial_number": "123", "connection": c.name})
    assert not device.enabled and device.company == co.name
    c.start_from = "2024-12-31"
    c.save()
    assert frappe.utils.getdate(c.reload().start_from).isoformat() == "2024-12-31"
    c.start_from = "2025-01-01"
    c.save()
    device.enabled = 1
    device.save()

    def assert_start_locked(message):
        c.reload()
        c.start_from = "2024-12-31"
        try:
            c.save()
        except frappe.ValidationError as exc:
            assert message in str(exc), exc
        else:
            raise AssertionError("Start From changed unexpectedly")
        c.reload()

    assert_start_locked("Disable the readers")
    start = datetime(2025, 1, 1)
    end = start + timedelta(hours=1)
    rows = [
        soap.Punch(emp.name, start, ""),
        soap.Punch(emp.name, start + timedelta(seconds=1), ""),
        soap.Punch("unknown" + tag, start, ""),
    ]
    with patch.object(sync, "read_window", return_value=rows):
        preview = sync.action(device.name, "Preview", start, end)
        assert preview["counts"]["matched"] == 2, preview
        assert not frappe.db.count("Employee Checkin", {"employee": emp.name})
        run = sync.execute(device.name, "Scheduled")
        assert run["counts"]["imported"] == 2 and run["counts"]["needs_review"] == 1, (
            run
        )
        assert frappe.db.count(sync.RECEIPT, {"device": device.name}) == 3
        sync.action(device.name, "Backfill", start, end)
        assert frappe.db.count("Employee Checkin", {"employee": emp.name}) == 2
        assert frappe.db.count(sync.RECEIPT, {"device": device.name}) == 3
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    create_custom_fields(
        {
            "Employee": [
                dict(
                    fieldname="custom_fixture_code",
                    label="Fixture code",
                    fieldtype="Data",
                    insert_after="employee_name",
                )
            ]
        }
    )
    frappe.db.set_value("Employee", emp.name, "custom_fixture_code", "0007")
    c.employee_field = "custom_fixture_code"
    c.save()
    from essl_integration.matching import employee

    assert employee(c, "0007", start) == emp.name
    other = create_company("Branch " + tag, abbr="B" + tag)
    outsider = doc(
        "Employee",
        first_name="Outside",
        company=other.name,
        date_of_birth="1990-01-01",
        date_of_joining="2021-01-01",
        gender="Female",
        status="Active",
        custom_fixture_code="Foreign",
    )
    assert employee(c, "Foreign", start) is None
    receipt = frappe.db.get_value(
        sync.RECEIPT, {"device": device.name, "source_code": "unknown" + tag}, "name"
    )
    hits = masters.candidates(
        "Employee", "Sample", "name", 0, 20, {"connection": c.name}
    )
    assert any(row[0] == emp.name for row in hits)
    assert all(row[0] != outsider.name for row in hits)
    masters.match_receipt(receipt, emp.name)
    assert (
        frappe.db.get_value("Employee", emp.name, "attendance_device_id")
        == "unknown" + tag
    )
    data = base64.b64encode(
        b"DeviceCode,EmployeeCode,EmployeeName\nother,0007,Sample\n"
    ).decode()
    result = masters.upload(
        c.name,
        "ESSL User Mapping",
        data,
        {
            "code": "DeviceCode",
            "employee_code": "EmployeeCode",
            "label": "EmployeeName",
        },
        selected=[0],
        overrides={"0": emp.name},
    )
    assert result[0]["reason"].startswith("Conflict")
    assert not frappe.db.exists(
        "ESSL User Mapping", {"connection": c.name, "external_code": "other"}
    )
    enroll = doc(
        "Employee",
        first_name="Fixture",
        company=co.name,
        date_of_birth="1990-01-01",
        date_of_joining="2021-01-01",
        gender="Female",
        status="Active",
        custom_fixture_code="E-" + tag,
    )
    device_code = "0103"
    payload = base64.b64encode(
        f"DeviceCode,EmployeeCode\n{device_code},E-{tag}\n".encode()
    ).decode()
    args = dict(connection=c.name, master="ESSL User Mapping", payload=payload)
    mapping = masters.upload(**args)["preset"]
    duplicate = dict(
        args,
        payload=base64.b64encode(
            f"DeviceCode,EmployeeCode\n0103,E-{tag}\n0104,E-{tag}\n".encode()
        ).decode(),
    )
    assert all(
        r["reason"] == "Employee appears on multiple rows"
        for r in masters.upload(**duplicate, mapping=mapping)
    )
    try:
        masters.upload(**duplicate, mapping=mapping, selected=[0, 1])
    except frappe.ValidationError as exc:
        assert "Select one row per Employee" in str(exc)
    else:
        raise AssertionError("Duplicate Employee selection was accepted")
    assert not frappe.db.exists(
        "ESSL User Mapping", {"connection": c.name, "employee": enroll.name}
    )
    preview = masters.upload(**args, mapping=mapping)
    assert preview[0]["employee"] == enroll.name and preview[0]["reason"] == "Ready", (
        preview
    )
    assert not frappe.db.get_value("Employee", enroll.name, "attendance_device_id")
    assert (
        masters.upload(**args, mapping=mapping, selected=[0])[0]["reason"] == "Created"
    )
    assert (
        frappe.db.get_value("Employee", enroll.name, "attendance_device_id")
        == device_code
    )
    assert employee(c, device_code, start) == enroll.name
    assert (
        masters.upload(**args, mapping=mapping, selected=[0])[0]["reason"] == "Existing"
    )
    frappe.db.set_value("Employee", enroll.name, "attendance_device_id", None)
    assert (
        masters.upload(**args, mapping=mapping, selected=[0])[0]["reason"] == "Updated"
    )
    assert (
        frappe.db.get_value("Employee", enroll.name, "attendance_device_id")
        == device_code
    )
    print("PASS separate workbook identifiers, preview, enrollment, replay and repair")
    assert sync.retry(receipt) == "Already Present"
    fetched = frappe.db.get_value(sync.DEVICE, device.name, "fetched_through")
    with patch.object(
        sync, "read_window", side_effect=soap.AuthorizationError("Refused")
    ):
        for attempt in range(3):
            frappe.db.set_value(sync.DEVICE, device.name, "next_poll_at", None)
            assert sync.execute(device.name, "Scheduled")["error"] == "Refused"
    assert not frappe.db.get_value(c.doctype, c.name, "enabled")
    assert frappe.db.get_value(sync.DEVICE, device.name, "fetched_through") == fetched
    device.reload()
    device.enabled = 0
    device.save()
    assert_start_locked("Start From is locked")
    print(
        "PASS correcting the initial polling date before sync and protecting it after sync"
    )
    print("PASS auth failure pauses polling and preserves fetch position")
    print("PASS custom identifier, cross-company hold, effective mapping and retry")
    print(
        "PASS install, default matching, company, device import, preview, sync, replay and exception"
    )
finally:
    frappe.db.rollback()
