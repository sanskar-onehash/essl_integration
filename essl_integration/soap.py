"""The eTimeTrackLite GetTransactionsLog SOAP contract."""

from dataclasses import dataclass
from datetime import datetime
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree as ET

SOAP = "http://schemas.xmlsoap.org/soap/envelope/"
ESSL = "http://tempuri.org/"
FORMAT = "%Y-%m-%d %H:%M:%S"
MAX_RESPONSE = 4 * 1024 * 1024


class SoapError(Exception):
    """A safe diagnostic about the remote endpoint, without request contents."""


class WindowTooLarge(SoapError):
    pass


class AuthorizationError(SoapError):
    pass


@dataclass(frozen=True)
class Punch:
    code: str
    time: datetime
    direction: str


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_endpoint(endpoint, allow_private_http=False):
    try:
        url = urlsplit(endpoint)
        _ = url.port
    except ValueError as exc:
        raise ValueError("Invalid eSSL endpoint.") from exc
    if (
        url.scheme not in {"http", "https"}
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.query
        or url.fragment
        or not url.path.lower().endswith(".asmx")
    ):
        raise ValueError(
            "Enter the eSSL SOAP endpoint without credentials or a query string."
        )
    if url.scheme == "http" and not allow_private_http:
        raise ValueError(
            "Use HTTPS or explicitly approve HTTP on a protected private route."
        )


def make_request(endpoint, username, password, serial, start, end):
    envelope = ET.Element(f"{{{SOAP}}}Envelope")
    body = ET.SubElement(envelope, f"{{{SOAP}}}Body")
    operation = ET.SubElement(body, f"{{{ESSL}}}GetTransactionsLog")
    fields = {
        "FromDateTime": start.strftime(FORMAT),
        "ToDateTime": end.strftime(FORMAT),
        "SerialNumber": serial,
        "UserName": username,
        "UserPassword": password,
        "strDataList": "",
    }
    for name, value in fields.items():
        ET.SubElement(operation, f"{{{ESSL}}}{name}").text = value
    return Request(
        endpoint,
        data=ET.tostring(envelope, encoding="utf-8"),
        headers={
            "Content-Type": "text/xml; charset=utf-8",
            "SOAPAction": f'"{ESSL}GetTransactionsLog"',
        },
    )


def parse_response(raw):
    try:
        source = raw.decode("utf-8-sig")
        if "<!DOCTYPE" in source.upper() or "<!ENTITY" in source.upper():
            raise SoapError(
                "The eSSL response contains an unsupported XML declaration."
            )
        root = ET.fromstring(source)
    except (UnicodeError, ET.ParseError) as exc:
        raise SoapError("The eSSL response was not valid XML.") from exc

    if root.find(f"./{{{SOAP}}}Body/{{{SOAP}}}Fault") is not None:
        raise SoapError("eSSL returned a SOAP fault.")
    response = root.find(f"./{{{SOAP}}}Body/{{{ESSL}}}GetTransactionsLogResponse")
    if response is None:
        raise SoapError("Expected an eSSL GetTransactionsLog SOAP response.")
    result = response.findtext(f"{{{ESSL}}}GetTransactionsLogResult")
    if result is None:
        raise SoapError("The eSSL response is missing the transaction result field.")
    result = result.strip()
    data = response.findtext(f"{{{ESSL}}}strDataList")
    if not result:
        if data is None:
            detail = "the punch data field is missing"
        elif data.strip():
            detail = "punch data was returned without a confirmed count"
        else:
            for field in ("GetTransactionsLogResult", "strDataList"):
                elements = response.findall(f"{{{ESSL}}}{field}")
                if len(elements) != 1 or len(elements[0]) or elements[0].attrib:
                    raise SoapError("Unexpected structure in the empty eSSL response.")
            return []
        raise SoapError(
            f"eSSL returned a blank transaction result and {detail}. The fetch position was preserved."
        )
    if result.casefold() in {
        "unathorised user",
        "unauthorised user",
        "unauthorized user",
    }:
        raise AuthorizationError(
            "eSSL refused the user. Verify Web API User access and credentials."
        )
    count = re.fullmatch(r"Logs Count:\s*([0-9]+)", result, flags=re.IGNORECASE)
    if count is None:
        raise SoapError(
            "Unrecognized eSSL transaction result. The fetch position was preserved."
        )

    rows = []
    for line in (data or "").splitlines():
        if not line.strip():
            continue
        fields = line.split("\t")
        if (
            len(fields) not in (2, 3)
            or not fields[0].strip()
            or len(fields[0].strip()) > 140
        ):
            raise SoapError("Malformed eSSL punch row.")
        direction = fields[2].strip().upper() if len(fields) == 3 else ""
        if direction not in {"", "IN", "OUT"}:
            raise SoapError("Unknown eSSL direction value.")
        try:
            when = datetime.strptime(fields[1].strip(), FORMAT)
        except ValueError as exc:
            raise SoapError("Invalid eSSL punch timestamp.") from exc
        rows.append(Punch(fields[0].strip(), when, direction))
    if len(rows) != int(count[1]):
        raise SoapError("eSSL reported a count that differs from the parsed row count.")
    return rows


def fetch(endpoint, username, password, serial, start, end, allow_private_http=False):
    validate_endpoint(endpoint, allow_private_http)
    request = make_request(endpoint, username, password, serial, start, end)
    try:
        with build_opener(NoRedirect()).open(request, timeout=12) as response:
            raw = response.read(MAX_RESPONSE + 1)
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise AuthorizationError(f"eSSL returned HTTP {exc.code}.") from exc
        raise SoapError(f"eSSL returned HTTP {exc.code}.") from exc
    except (URLError, OSError) as exc:
        raise SoapError("Could not complete the eSSL SOAP request.") from exc
    if len(raw) > MAX_RESPONSE:
        raise WindowTooLarge(
            "The eSSL response exceeded the size limit. Use a smaller window."
        )
    rows = parse_response(raw)
    if any(not start <= row.time <= end for row in rows):
        raise SoapError("eSSL returned a punch outside the requested window.")
    return rows
