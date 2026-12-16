import hashlib
import json
from datetime import datetime
from zoneinfo import ZoneInfo


def key(*parts):
    payload = json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def convert_timezone(value: datetime, source: str, destination: str) -> datetime:
    source_zone = ZoneInfo(source)
    target_zone = ZoneInfo(destination)
    first = value.replace(tzinfo=source_zone, fold=0)
    second = value.replace(tzinfo=source_zone, fold=1)
    if first.utcoffset() != second.utcoffset():
        raise ValueError("An ambiguous or nonexistent wall-clock time needs review.")
    converted = first.astimezone(target_zone)
    if converted.replace(fold=0).utcoffset() != converted.replace(fold=1).utcoffset():
        raise ValueError("The destination wall-clock time is ambiguous.")
    return converted.replace(tzinfo=None)
