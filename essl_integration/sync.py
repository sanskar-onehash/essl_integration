"""Device polling and replay. All fetch positions use the source wall clock."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import frappe
from frappe.utils import get_datetime, get_system_timezone, now_datetime

from . import soap
from .identity import convert_timezone, key
from .matching import employee

DEVICE = "ESSL Device"
RECEIPT = "ESSL Punch Receipt"
RUN = "ESSL Sync Run"


def source_now(c):
    return datetime.now(ZoneInfo(c.source_timezone)).replace(tzinfo=None, microsecond=0)


def locked_device(name):
    frappe.db.get_value(DEVICE, name, "name", for_update=True)
    return frappe.get_doc(DEVICE, name)


def record(kind, **values):
    return frappe.get_doc(dict(doctype=kind, **values)).insert(ignore_permissions=True)


def status(run, **values):
    frappe.db.set_value(RUN, run.name, values)


def read_window(c, d, start, end):
    return soap.fetch(
        c.endpoint,
        c.username,
        c.get_password("password"),
        d.serial_number,
        start,
        end,
        c.allow_private_http,
    )


def receipt_id(d, row):
    return key(d.name, row.code, row.time.isoformat(), row.direction)


def deliver(r, c, d):
    person = employee(c, r.source_code, r.source_time)
    if not person:
        return (
            "Needs Review",
            None,
            None,
            "No unique active Employee match in this company.",
        )
    instant = convert_timezone(
        get_datetime(r.source_time), c.source_timezone, get_system_timezone()
    )
    frappe.db.get_value("Employee", person, "name", for_update=True)
    existing = frappe.get_all(
        "Employee Checkin",
        filters={"employee": person, "time": instant},
        fields=["name", "device_id", "log_type"],
    )
    if existing:
        if (
            len(existing) == 1
            and existing[0].device_id == d.serial_number
            and (existing[0].log_type or "") == (r.direction or "")
        ):
            return "Already Present", person, existing[0].name, ""
        return "Needs Review", person, None, "Conflicting Checkin at this timestamp."
    doc = record(
        "Employee Checkin",
        employee=person,
        time=instant,
        device_id=d.serial_number,
        log_type=r.direction or "",
    )
    if (
        get_datetime(frappe.db.get_value("Employee Checkin", doc.name, "time"))
        != instant
    ):
        frappe.throw("Stored Checkin timestamp differs from source.")
    return "Imported", person, doc.name, ""


def process(r, c, d):
    frappe.db.savepoint("deliver_punch")
    try:
        state, person, checkin, message = deliver(r, c, d)
    except (frappe.ValidationError, ValueError) as exc:
        frappe.db.rollback(save_point="deliver_punch")
        state, person, checkin, message = (
            "Needs Review",
            None,
            None,
            frappe.utils.strip_html(str(exc))[:240],
        )
    frappe.db.set_value(
        RECEIPT,
        r.name,
        dict(state=state, employee=person, checkin=checkin, message=message),
    )
    return state


def inspect_row(c, d, row):
    existing = frappe.db.get_value(RECEIPT, receipt_id(d, row), "state")
    if existing:
        return "Existing" if existing in ("Imported", "Already Present") else existing
    person = employee(c, row.code, row.time)
    if not person:
        return "Unmatched"
    try:
        instant = convert_timezone(row.time, c.source_timezone, get_system_timezone())
        doc = frappe.get_doc(
            dict(
                doctype="Employee Checkin",
                employee=person,
                time=instant,
                device_id=d.serial_number,
                log_type=row.direction,
            )
        )
        doc.before_validate()
        doc.validate()
    except (ValueError, frappe.ValidationError):
        return "Needs Review"
    return "Matched"


def execute(device, mode, start=None, end=None):
    d = locked_device(device)
    c = frappe.get_doc("ESSL Connection", d.connection)
    automatic = mode in ("Scheduled", "Reconcile")
    writing = mode not in ("Preview", "Test")
    if writing and not (c.enabled and d.enabled):
        return
    now = now_datetime()
    if mode == "Scheduled" and d.next_poll_at and get_datetime(d.next_poll_at) > now:
        return
    if mode == "Reconcile":
        if d.failures and d.next_poll_at and get_datetime(d.next_poll_at) > now:
            return
        if d.reconciled_on and get_datetime(d.reconciled_on) > now - timedelta(days=1):
            return
    until = source_now(c)
    if automatic:
        floor = get_datetime(c.start_from)
        if floor > until:
            return
        if mode == "Reconcile":
            start, end = max(floor, until - timedelta(days=1)), until
        else:
            cursor = get_datetime(d.fetched_through or floor)
            start = max(floor, cursor - timedelta(minutes=c.overlap_minutes))
            end = min(until, cursor + timedelta(hours=1))
    else:
        start, end = get_datetime(start), get_datetime(end)
        max_hours = 48 if mode == "Preview" else 24
        if start > end or end - start > timedelta(hours=max_hours) or end > until:
            frappe.throw(f"Choose a past window of at most {max_hours} hours.")
    run = record(
        RUN,
        device=d.name,
        company=c.company,
        mode=mode,
        state="Running",
        window_start=start,
        window_end=end,
    )
    frappe.db.savepoint("fetch_window")
    try:
        rows = fetch_bounded(c, d, start, end)
        counts = dict(
            fetched=len(rows),
            new_receipts=0,
            matched=0,
            unmatched=0,
            already_imported=0,
            imported=0,
            needs_review=0,
        )
        samples = []
        for row in rows:
            identity = receipt_id(d, row)
            if not writing:
                outcome = inspect_row(c, d, row)
                if len(samples) < 20:
                    samples.append(
                        dict(
                            code=row.code,
                            time=row.time,
                            direction=row.direction,
                            outcome=outcome,
                        )
                    )
            elif existing := frappe.db.get_value(RECEIPT, identity, "state"):
                outcome = (
                    "Existing"
                    if existing in ("Imported", "Already Present")
                    else existing
                )
            else:
                r = frappe.get_doc(
                    dict(
                        doctype=RECEIPT,
                        device=d.name,
                        company=c.company,
                        source_code=row.code,
                        source_time=row.time,
                        direction=row.direction,
                        state="Pending",
                    )
                )
                try:
                    r.punch_time = convert_timezone(
                        row.time, c.source_timezone, get_system_timezone()
                    )
                except ValueError:
                    pass
                r.insert(ignore_permissions=True, set_name=identity)
                counts["new_receipts"] += 1
                outcome = process(r, c, d)
            counter = {
                "Imported": "imported",
                "Already Present": "already_imported",
                "Existing": "already_imported",
                "Matched": "matched",
                "Unmatched": "unmatched",
            }.get(outcome, "needs_review")
            counts[counter] += 1
        if automatic:
            updates = dict(last_success=now, failures=0)
            if rows:
                updates["last_punch"] = max(
                    [row.time for row in rows]
                    + ([get_datetime(d.last_punch)] if d.last_punch else [])
                )
            if mode == "Scheduled":
                updates.update(
                    fetched_through=end,
                    next_poll_at=now
                    + timedelta(minutes=c.poll_minutes if end == until else 0),
                )
            else:
                updates["reconciled_on"] = now
            frappe.db.set_value(DEVICE, d.name, updates)
        status(run, state="Succeeded", **counts)
        return dict(run=run.name, counts=counts, sample=samples)
    except (soap.SoapError, frappe.ValidationError) as exc:
        message = (
            str(exc)
            if isinstance(exc, soap.SoapError)
            else "Configuration or document validation failed. Check source settings and retry."
        )
        frappe.db.rollback(save_point="fetch_window")
        if automatic:
            failures = d.failures + 1
            frappe.db.set_value(
                DEVICE,
                d.name,
                dict(
                    failures=failures,
                    next_poll_at=now
                    + timedelta(minutes=min(60, 2 ** min(6, failures))),
                ),
            )
            if failures >= 3 and isinstance(exc, soap.AuthorizationError):
                frappe.db.set_value("ESSL Connection", c.name, "enabled", 0)
            if failures == 3 and c.alert_user:
                notify(c, run.name, message)
        status(run, state="Failed", message=message)
        return dict(run=run.name, error=message)


def notify(c, run, message):
    from frappe.desk.doctype.notification_log.notification_log import (
        enqueue_create_notification,
    )

    enqueue_create_notification(
        [c.alert_user],
        dict(subject=message, type="Alert", document_type=RUN, document_name=run),
    )


def fetch_bounded(c, d, start, end):
    try:
        return read_window(c, d, start, end)
    except soap.WindowTooLarge:
        seconds = int((end - start).total_seconds())
        if seconds < 2:
            raise
        mid = start + timedelta(seconds=seconds // 2)
        left = fetch_bounded(c, d, start, mid)
        right = fetch_bounded(c, d, mid, end)
        return left + [row for row in right if row.time != mid or row not in left]


def schedule_devices():
    now = now_datetime()
    for d in frappe.get_all(
        DEVICE,
        filters={"enabled": 1},
        fields=["name", "connection", "next_poll_at", "reconciled_on"],
    ):
        if not frappe.db.get_value("ESSL Connection", d.connection, "enabled"):
            continue
        for mode, due in (
            ("Scheduled", not d.next_poll_at or d.next_poll_at <= now),
            (
                "Reconcile",
                not d.reconciled_on or d.reconciled_on < now - timedelta(days=1),
            ),
        ):
            if due:
                frappe.enqueue(
                    execute,
                    device=d.name,
                    mode=mode,
                    job_id=key(d.name, mode),
                    deduplicate=True,
                    queue="long",
                )


@frappe.whitelist(methods=["POST"])
def action(device, mode, start, end):
    d = frappe.get_doc(DEVICE, device)
    d.check_permission("read")
    frappe.only_for(["System Manager", "ESSL Manager", "ESSL Operator"])
    if mode not in ("Test", "Preview", "Backfill"):
        frappe.throw("Unsupported operation.")
    if mode == "Backfill" and not (
        d.enabled and frappe.db.get_value("ESSL Connection", d.connection, "enabled")
    ):
        frappe.throw("Enable the device and connection before backfilling.")
    return execute(device, mode, start, end)


@frappe.whitelist(methods=["POST"])
def retry(receipt):
    frappe.only_for(["System Manager", "ESSL Manager", "ESSL Operator"])
    r = frappe.get_doc(RECEIPT, receipt)
    r.check_permission("read")
    d = locked_device(r.device)
    r.reload()
    c = frappe.get_doc("ESSL Connection", d.connection)
    if r.state not in ("Needs Review", "Pending") or not (c.enabled and d.enabled):
        frappe.throw(
            "Retry requires an unresolved punch and an enabled connection and device."
        )
    state = process(r, c, d)
    record(
        RUN,
        device=d.name,
        company=c.company,
        mode="Retry",
        state="Succeeded",
        imported=int(state == "Imported"),
        already_imported=int(state == "Already Present"),
        needs_review=int(state == "Needs Review"),
    )
    return state


def monitor():
    from frappe.utils.scheduler import get_scheduler_tick

    for d in frappe.get_all(
        DEVICE,
        filters={"enabled": 1},
        fields=["name", "connection", "health_state", "last_success", "creation"],
    ):
        c = frappe.get_doc("ESSL Connection", d.connection)
        if not c.enabled or not c.alert_user:
            continue
        oldest = frappe.db.get_value(
            RECEIPT,
            {"device": d.name, "state": ["in", ["Pending", "Needs Review"]]},
            "creation",
            order_by="creation asc",
        )
        now = now_datetime()
        overdue = now - get_datetime(d.last_success or d.creation) > timedelta(
            seconds=3 * max(get_scheduler_tick(), 60 * c.poll_minutes)
        )
        backlog = oldest and now - get_datetime(oldest) > timedelta(
            minutes=c.backlog_minutes or 60
        )
        state = (
            "Fetch overdue" if overdue else "Delivery backlog" if backlog else "Healthy"
        )
        if state != d.health_state:
            if state != "Healthy" or d.health_state:
                from frappe.desk.doctype.notification_log.notification_log import (
                    enqueue_create_notification,
                )

                enqueue_create_notification(
                    [c.alert_user],
                    dict(
                        subject="eSSL: " + state,
                        type="Alert",
                        document_type=DEVICE,
                        document_name=d.name,
                    ),
                )
            frappe.db.set_value(DEVICE, d.name, "health_state", state)
