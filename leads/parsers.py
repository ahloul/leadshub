"""Reading what the networks send into one shape (SRS §6.1; docs/INTEGRATIONS.md).

``LeadDetails`` is what routing needs from any network: the routing ID, the
person and the form's other answers. Each network's format has one function
here; the integration that fetches a Meta lead returns Meta's own JSON and
``meta_details`` reads it.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone as dt_timezone

from django.utils.dateparse import parse_datetime

NAME_FIELDS = {"full_name", "name"}
FIRST_NAME_FIELDS = {"first_name"}
LAST_NAME_FIELDS = {"last_name"}
PHONE_FIELDS = {"phone_number", "phone", "mobile", "mobile_number"}
EMAIL_FIELDS = {"email", "email_address"}

# Limits, so a strange payload can't fill the database.
MAX_ANSWERS = 50
MAX_TEXT = 500


@dataclass
class LeadDetails:
    routing_id: str
    full_name: str = ""
    phone_number: str = ""
    email: str = ""
    answers: dict = field(default_factory=dict)
    is_organic: bool = False
    signed_up_at: datetime | None = None


def _text(value, limit=MAX_TEXT):
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        value = ", ".join(str(item) for item in value)
    return str(value).strip()[:limit]


def _when(value):
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) or str(value).isdigit():
        return datetime.fromtimestamp(int(value), tz=dt_timezone.utc)
    parsed = parse_datetime(str(value).replace("+0000", "+00:00"))
    if parsed is None:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt_timezone.utc)


def person_fields(pairs):
    """Name, phone, email and the other answers from (field name, value) pairs."""
    details = {"full_name": "", "phone_number": "", "email": "", "answers": {}}
    first = last = ""
    for name, value in pairs:
        key = _text(name, 100).lower()
        text = _text(value)
        if not key:
            continue
        if key in NAME_FIELDS and not details["full_name"]:
            details["full_name"] = text[:255]
        elif key in FIRST_NAME_FIELDS:
            first = text
        elif key in LAST_NAME_FIELDS:
            last = text
        elif key in PHONE_FIELDS and not details["phone_number"]:
            details["phone_number"] = text[:64]
        elif key in EMAIL_FIELDS and not details["email"]:
            details["email"] = text[:254]
        elif len(details["answers"]) < MAX_ANSWERS:
            details["answers"][key] = text
    if not details["full_name"]:
        details["full_name"] = f"{first} {last}".strip()[:255]
    return details


def meta_details(data):
    """Meta's ``GET /{leadgen_id}`` JSON (§6.1) as ``LeadDetails``. Routing ID: ``adset_id``."""
    pairs = [
        (item.get("name"), item.get("values"))
        for item in data.get("field_data") or []
        if isinstance(item, dict)
    ]
    return LeadDetails(
        routing_id=_text(data.get("adset_id"), 128),
        is_organic=bool(data.get("is_organic")),
        signed_up_at=_when(data.get("created_time")),
        **person_fields(pairs),
    )


def meta_leadgen_changes(payload):
    """The leadgen changes in a Meta webhook body: one dict per lead (§6.1)."""
    if not isinstance(payload, dict) or payload.get("object") != "page":
        return []
    changes = []
    for entry in payload.get("entry") or []:
        if not isinstance(entry, dict):
            continue
        for change in entry.get("changes") or []:
            if not isinstance(change, dict) or change.get("field") != "leadgen":
                continue
            value = change.get("value")
            if isinstance(value, dict) and value.get("leadgen_id"):
                changes.append({**value, "page_id": entry.get("id")})
    return changes


GOOGLE_COLUMNS = {
    "FULL_NAME": "full_name",
    "FIRST_NAME": "first_name",
    "LAST_NAME": "last_name",
    "PHONE_NUMBER": "phone_number",
    "EMAIL": "email",
}


def google_details(payload):
    """A Google Ads lead form webhook body as ``LeadDetails``. Routing ID: ``campaign_id``."""
    pairs = []
    for column in payload.get("user_column_data") or []:
        if not isinstance(column, dict):
            continue
        column_id = _text(column.get("column_id"), 100)
        name = GOOGLE_COLUMNS.get(column_id) or _text(column.get("column_name"), 100) or column_id
        pairs.append((name, column.get("string_value")))
    return LeadDetails(
        routing_id=_text(payload.get("campaign_id"), 128),
        signed_up_at=_when(payload.get("lead_submit_time")),
        **person_fields(pairs),
    )
