import frappe
from frappe.model.document import Document

from essl_integration.identity import key


class ESSLUserMapping(Document):
    def autoname(self):
        self.external_code = (self.external_code or "").strip()
        self.name = key(self.connection, self.external_code, str(self.valid_from))

    def validate(self):
        self.external_code = (self.external_code or "").strip()
        if not self.external_code or self.name != key(
            self.connection, self.external_code, str(self.valid_from)
        ):
            frappe.throw(
                "Set a user code. Create a new mapping to change the source code or connection."
            )
        if self.get_doc_before_save() and self.has_value_changed("employee"):
            frappe.throw(
                "End this mapping before assigning the code to a different Employee."
            )
        company = frappe.db.get_value("ESSL Connection", self.connection, "company")
        if frappe.db.get_value("Employee", self.employee, "company") != company:
            frappe.throw("The employee must belong to the connection company.")

        from frappe.utils import getdate

        if self.valid_until and getdate(self.valid_until) < getdate(self.valid_from):
            frappe.throw("Valid until must follow Valid from.")
        frappe.db.get_value("ESSL Connection", self.connection, "name", for_update=True)
        periods = frappe.get_all(
            self.doctype,
            filters={
                "connection": self.connection,
                "external_code": self.external_code,
                "name": ["!=", self.name],
            },
            fields=["valid_from", "valid_until"],
        )
        for period in periods:
            if (
                not period.valid_until
                or getdate(period.valid_until) >= getdate(self.valid_from)
            ) and (
                not self.valid_until
                or getdate(self.valid_until) >= getdate(period.valid_from)
            ):
                frappe.throw(
                    "This employee code already has a mapping for that period."
                )
        frappe.get_doc("ESSL Connection", self.connection).check_permission("read")
        self.company = company

    def after_insert(self):
        """A manual resolution also enrolls the person's source ID in OneHash."""
        from essl_integration.matching import employee

        connection = frappe.get_doc("ESSL Connection", self.connection)
        suggested = employee(
            connection, self.external_code, self.valid_from, explicit=False
        )
        if suggested == self.employee:
            return
        if suggested:
            frappe.throw(
                "This code already matches another active Employee. Reconcile the identifier first."
            )
        frappe.only_for(["ESSL Manager", "System Manager"])
        connection.check_permission("write")
        frappe.db.get_value("Employee", self.employee, "name", for_update=True)
        target = frappe.get_doc("Employee", self.employee)
        if target.company != connection.company or target.status != "Active":
            frappe.throw("Select an active Employee of the device company.")
        if target.attendance_device_id == self.external_code:
            return
        if target.attendance_device_id or frappe.db.exists(
            "Employee", {"attendance_device_id": self.external_code}
        ):
            frappe.throw(
                "Attendance Device ID is already assigned. Review the Employee records before matching."
            )
        target.attendance_device_id = self.external_code
        target.save(ignore_permissions=True)
