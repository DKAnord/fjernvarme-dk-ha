"""Shared numeric, energy-unit, and timestamp parsing helpers across all backends."""

from __future__ import annotations

import math
import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

CPH_TZ = ZoneInfo("Europe/Copenhagen")

# Matches Danish thousands-formatted integers like "4.200" or "12.500" (never "0.092" or "34.5").
_DANISH_THOUSANDS_INT_RE = re.compile(r"^[+-]?[1-9]\d{0,2}(?:\.\d{3})+$")

# Canonical exact conversion factor from gigajoules to kilowatt-hours (1 GJ = 1/0.0036 kWh).
GJ_TO_KWH: float = 1.0 / 0.0036

_ENERGY_FACTORS: dict[str, float] = {
    "wh": 0.001,
    "watthour": 0.001,
    "watt-hour": 0.001,
    "kwh": 1.0,
    "kilowatthour": 1.0,
    "kilowatt-hour": 1.0,
    "mwh": 1000.0,
    "megawatthour": 1000.0,
    "megawatt-hour": 1000.0,
    "gwh": 1_000_000.0,
    "gigawatthour": 1_000_000.0,
    "gigawatt-hour": 1_000_000.0,
    "kj": 1.0 / 3600.0,
    "kilojoule": 1.0 / 3600.0,
    "mj": 1.0 / 3.6,
    "megajoule": 1.0 / 3.6,
    "gj": GJ_TO_KWH,
    "gigajoule": GJ_TO_KWH,
}


def parse_danish_number(
    value: Any,
    *,
    allow_negative: bool = False,
    max_value: float | None = None,
) -> float | None:
    """Parse Danish or dot-decimal numeric inputs safely.

    - Rejects ``None``, ``bool``, ``NaN``, and ``+/-Inf``.
    - Handles Danish thousands + decimal comma (``"1.234,56"`` -> ``1234.56``),
      plain Danish decimal comma (``"0,025"`` -> ``0.025``), dot-decimal
      strings (``"34.5"`` -> ``34.5``), English thousands + dot
      (``"1,234.56"`` -> ``1234.56``), and multi-dot Danish integers
      (``"1.234.567"`` -> ``1234567.0``).
    - Rejects negative numbers unless ``allow_negative=True``.
    - Rejects values strictly greater than ``max_value`` when specified.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        val = float(value)
    elif isinstance(value, str):
        text = value.strip().replace("\u00a0", "").replace(" ", "")
        if not text:
            return None
        if "," in text and "." in text:
            if text.rfind(",") > text.rfind("."):
                # Danish format: 1.234,56
                text = text.replace(".", "").replace(",", ".")
            else:
                # English format: 1,234.56
                text = text.replace(",", "")
        elif "," in text:
            if text.count(",") > 1:
                text = text.replace(",", "")
            else:
                text = text.replace(",", ".")
        elif _DANISH_THOUSANDS_INT_RE.match(text):
            # Danish thousands integer ("4.200" -> 4200, "1.234.567" -> 1234567),
            # while "34.5", "0.092", "12.34" remain dot-decimals.
            text = text.replace(".", "")
        elif text.count(".") > 1:
            text = text.replace(".", "")
        try:
            val = float(text)
        except ValueError:
            return None
    else:
        return None

    if not math.isfinite(val):
        return None
    if not allow_negative and val < 0:
        return None
    if max_value is not None and val > max_value:
        return None
    return val


def energy_to_kwh_factor(unit: dict[str, Any] | str | None) -> float | None:
    """Return canonical multiplier converting ``unit`` to kWh, or ``None`` if unknown."""
    if isinstance(unit, dict):
        raw = unit.get("Name") or unit.get("Description") or unit.get("unit") or ""
    else:
        raw = str(unit or "")
    norm = str(raw).strip().lower().replace(" ", "")
    if not norm:
        return None
    return _ENERGY_FACTORS.get(norm)


def parse_timestamp_cph(value: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp into an aware Europe/Copenhagen datetime.

    Naive timestamps are interpreted in ``Europe/Copenhagen`` local time.
    """
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=CPH_TZ)
    return dt.astimezone(CPH_TZ)
