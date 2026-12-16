from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import frappe
from frappe.model.document import Document
from frappe.utils import get_datetime

from essl_integration.soap import validate_endpoint


class ESSLConnection(Document):
    def before_validate(self):
        if self.is_new() and not self.employee_field:
            self.employee_field = "name"

    def validate(self):
        self.endpoint = (self.endpoint or "").strip()
        self.username = (self.username or "").strip()
        self.source_timezone = (self.source_timezone or "").strip()
        try:
            validate_endpoint(self.endpoint, self.allow_private_http)
            if not self.source_timezone:
                raise ValueError("Enter the eSSL source timezone.")
            ZoneInfo(self.source_timezone)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            frappe.throw(str(exc))
        if not 1 <= self.poll_minutes <= 60 or not 0 <= self.overlap_minutes <= 60:
            frappe.throw("Polling must be 1 to 60 minutes and overlap 0 to 60 minutes.")
        self.start_from = get_datetime(self.start_from)
        previous = self.get_doc_before_save()
        if (
            previous
            and any(
                previous.get(field) != self.get(field)
                for field in ("endpoint", "company", "source_timezone")
            )
            and (
                frappe.db.exists("ESSL Device", {"connection": self.name})
                or frappe.db.exists("ESSL User Mapping", {"connection": self.name})
            )
        ):
            frappe.throw(
                "Create a new connection to change the source settings after enrolling devices or employee mappings."
            )
        if previous and get_datetime(previous.start_from) != self.start_from:
            device = frappe.qb.DocType("ESSL Device")
            readers = (
                frappe.qb.from_(device)
                .select(device.name, device.enabled, device.fetched_through)
                .where(device.connection == self.name)
                .orderby(device.name)
                .for_update()
                .run(as_dict=True)
            )
            if any(reader.fetched_through for reader in readers) or (
                readers
                and frappe.db.exists(
                    "ESSL Punch Receipt",
                    {"device": ["in", [reader.name for reader in readers]]},
                )
            ):
                frappe.throw(
                    "Start From is locked after sync has processed a window or recorded a punch."
                )
            if any(reader.enabled for reader in readers):
                frappe.throw("Disable the readers before changing Start From.")
        from essl_integration.matching import fields

        if self.employee_field not in fields():
            frappe.throw("Select an existing, visible Employee identifier field.")
