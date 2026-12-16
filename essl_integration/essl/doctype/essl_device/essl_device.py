from urllib.parse import urlsplit

import frappe
from frappe.model.document import Document

from essl_integration.identity import key


class ESSLDevice(Document):
    def autoname(self):
        self.serial_number = (self.serial_number or "").strip()
        self.name = key(self.connection, self.serial_number)

    def validate(self):
        self.serial_number = (self.serial_number or "").strip()
        if not self.serial_number or self.name != key(
            self.connection, self.serial_number
        ):
            frappe.throw(
                "Set a device serial number. Create a new device to change its serial or connection."
            )
        connection = frappe.get_doc("ESSL Connection", self.connection)
        connection.check_permission("read")
        self.company = connection.company
        url = urlsplit(connection.endpoint)
        self.source_identity = key(
            url.hostname,
            url.port or (443 if url.scheme == "https" else 80),
            url.path.rstrip("/").casefold(),
            self.serial_number,
        )
