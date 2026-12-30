"""Shared Helpers (DRY + SRP): Header lookup, hashing, timestamps, and field normalization."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import UUID

from payment_project.domain.models import DowntimeSeverity, PaymentRail


def lookup_header(headers: Mapping[str, str], target: str) -> str | None:
    """Retrieve HTTP header value case-insensitively."""
    lowered = target.lower()
    for key, value in headers.items():
        if key.lower() == lowered:
            stripped = value.strip()
            return stripped if stripped else None
    return None


def sha256_hex(raw_body: bytes) -> str:
    """Compute lowercase SHA-256 hex digest of raw webhook payload bytes."""
    return hashlib.sha256(raw_body).hexdigest()


def decode_json_object(raw_body: bytes) -> dict[str, object]:
    """Decode raw UTF-8 webhook bytes into a JSON dictionary."""
    try:
        parsed = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid UTF-8 JSON webhook payload.") from exc
    if not isinstance(parsed, dict):
        raise ValueError("Webhook payload root must be a JSON object.")
    return {str(k): v for k, v in parsed.items()}


def parse_utc_timestamp(value: object, *, default: datetime | None = None) -> datetime:
    """Parse Unix epoch int/float or ISO-8601 timestamp into timezone-aware UTC datetime."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(float(value), tz=UTC)
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.isdigit():
            return datetime.fromtimestamp(float(int(text)), tz=UTC)
        iso = text[:-1] + "+00:00" if text.endswith("Z") else text
        dt = datetime.fromisoformat(iso)
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    if default is not None:
        return default
    return datetime.now(tz=UTC)


def normalize_payment_rail(raw_method: object) -> PaymentRail:
    """Normalize provider payment method names to canonical PaymentRail values."""
    text = str(raw_method or "").strip().upper()
    if text in {"CARD", "CARDS", "CREDIT_CARD", "DEBIT_CARD"}:
        return "CARD"
    if text in {"NETBANKING", "NB", "NET_BANKING"}:
        return "NETBANKING"
    return "UPI"


def normalize_downtime_severity(raw: object) -> DowntimeSeverity:
    """Normalize provider downtime severity/impact to HIGH | MEDIUM | LOW."""
    text = str(raw or "").strip().upper()
    if text == "HIGH":
        return "HIGH"
    if text == "LOW":
        return "LOW"
    return "MEDIUM"


def parse_uuid_or_none(raw: object) -> UUID | None:
    """Parse valid UUID strings gracefully, returning None when absent or non-UUID."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return UUID(raw.strip())
    except ValueError:
        return None


def as_dict(value: object) -> dict[str, object]:
    """Coerce nested JSON object to a typed dict or return an empty dict."""
    if isinstance(value, dict):
        return {str(k): v for k, v in value.items()}
    return {}
