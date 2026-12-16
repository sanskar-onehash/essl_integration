from datetime import datetime
import io
import base64
import unittest

from openpyxl import Workbook
from essl_integration import soap
from essl_integration.identity import convert_timezone
from essl_integration.masters import table


def response(result, rows=""):
    return f'<s:Envelope xmlns:s="{soap.SOAP}"><s:Body><GetTransactionsLogResponse xmlns="{soap.ESSL}"><GetTransactionsLogResult>{result}</GetTransactionsLogResult><strDataList>{rows}</strDataList></GetTransactionsLogResponse></s:Body></s:Envelope>'.encode()


class ConnectorTests(unittest.TestCase):
    def test_punches(self):
        rows = soap.parse_response(
            response(
                "Logs Count:2",
                "a001\t2025-02-01 09:00:00\t\na001\t2025-02-01 09:00:01\tOUT",
            )
        )
        self.assertEqual([r.direction for r in rows], ["", "OUT"])
        self.assertNotEqual(rows[0].time, rows[1].time)

    def test_failures(self):
        self.assertEqual(soap.parse_response(response("Logs Count:0")), [])
        for raw in (
            response("Unathorised User"),
            response("Logs Count:1"),
            response("Logs Count:1", "bad"),
            b"<html/>",
        ):
            with self.assertRaises(soap.SoapError):
                soap.parse_response(raw)

    def test_blank_transaction_result(self):
        empty = response("")
        for raw, message in (
            (response("", "<invalid/>"), "Unexpected structure"),
            (response("", "a001\t2025-02-01 09:00:00"), "without a confirmed count"),
            (
                empty.replace(b"<strDataList></strDataList>", b""),
                "punch data field is missing",
            ),
            (
                empty.replace(
                    b"<GetTransactionsLogResult></GetTransactionsLogResult>", b""
                ),
                "missing the transaction result",
            ),
        ):
            with self.assertRaisesRegex(soap.SoapError, message):
                soap.parse_response(raw)

    def test_empty_device_window(self):
        self.assertEqual(soap.parse_response(response("")), [])
        self.assertEqual(soap.parse_response(response("  ", "\n")), [])

    def test_timezone(self):
        self.assertEqual(
            convert_timezone(datetime(2025, 1, 1, 5, 30), "Asia/Kolkata", "UTC"),
            datetime(2025, 1, 1),
        )
        with self.assertRaises(ValueError):
            convert_timezone(datetime(2025, 11, 2, 1, 30), "America/New_York", "UTC")

    def test_exports(self):
        headers, rows = table(
            base64.b64encode(b"SerialNumber\tDeviceSName\n0001\tGate\n")
        )
        self.assertEqual(rows[0][headers[0]], "0001")
        book = Workbook()
        book.active.append(["DeviceCode", "EmployeeName"])
        book.active.append([7, "Example"])
        book.active["A2"].number_format = "0000"
        stream = io.BytesIO()
        book.save(stream)
        self.assertEqual(
            table(base64.b64encode(stream.getvalue()))[1][0]["DeviceCode"], "0007"
        )
