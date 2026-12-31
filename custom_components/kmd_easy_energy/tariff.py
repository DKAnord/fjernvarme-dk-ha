"""Resolve option-based district-heating prices, with published defaults when known."""

from __future__ import annotations

import json
import logging
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from homeassistant.config_entries import ConfigEntry

from .const import (
    CONF_ACONTO_DKK_PER_YEAR,
    CONF_BONUS_TEMP,
    CONF_DISABLE_MOTIVATION,
    CONF_EF_SUPPLIER_ID,
    CONF_FIXED_FEE_DKK_PER_M2_YEAR,
    CONF_FIXED_FEE_DKK_PER_YEAR,
    CONF_FORWARD_TEMP,
    CONF_HEATED_AREA_M2,
    CONF_MOTIVATION_DKK_PER_KWH_PER_K,
    CONF_MOTIVATION_PCT_PER_K,
    CONF_NORMAL_HDD_YEAR,
    CONF_PENALTY_TEMP,
    CONF_PORTAL_URL,
    CONF_PRICE_DKK_PER_KWH,
    CONF_PRICE_DKK_PER_M3,
    CONF_UTILITY_ID,
)
from .insights import DEFAULT_NORMAL_HDD_YEAR, MONTH_LABELS_DA, copenhagen_today

_LOGGER = logging.getLogger(__name__)

_UTILITIES_PATH = Path(__file__).parent / "utilities.json"
_UTILITIES_CACHE: list[dict[str, Any]] | None = None


@dataclass(frozen=True)
class ResolvedTariff:
    """Effective prices after options override published defaults."""

    price_dkk_per_kwh: float | None
    price_dkk_per_m3: float | None
    motivation_dkk_per_kwh_per_k: float | None
    bonus_temp: float | None
    penalty_temp: float | None
    normal_hdd_year: float
    tariff_year: int
    source: str | None
    source_note: str | None
    utility_id: str
    motivation_pct_per_k: float | None = None
    motivation_max_pct: float | None = None
    motivation_bonus: bool = True
    expected_return_by_forward_temp: list[list[float]] | None = None
    forward_temp: float | None = None
    forward_temp_source: str | None = None
    fixed_fee_dkk_per_m2_year: float | None = None
    heated_area_m2: float | None = None
    heated_area_source: str | None = None
    fixed_fee_dkk_per_year: float | None = None
    annual_fixed_fee_dkk: float = 0.0
    fixed_fee_source: str | None = None
    motivation_bonus_dkk_per_kwh_per_k: float | None = None
    motivation_penalty_dkk_per_kwh_per_k: float | None = None
    motivation_bonus_pct_per_k: float | None = None
    motivation_penalty_pct_per_k: float | None = None
    suggested_fixed_fee_dkk_per_year: float | None = None
    aconto_dkk_per_year: float | None = None
    fixed_fees_complete: bool = False
    temp_weighting: str = "volume"
    motivation_mode: str | None = None
    cooling_min_temp: float | None = None
    cooling_bonus_temp: float | None = None
    cooling_tiers: list[dict[str, float]] | None = None
    neutral_band_above_k: float = 0.0
    neutral_band_below_k: float = 0.0
    monthly_prices_dkk_per_kwh: dict[str, float] | None = None
    disable_motivation: bool = False


_MONTH_KEY_ALIASES: dict[str, str] = {
    **{str(i): MONTH_LABELS_DA[i - 1] for i in range(1, 13)},
    **{f"{i:02d}": MONTH_LABELS_DA[i - 1] for i in range(1, 13)},
    **{lbl.lower(): lbl for lbl in MONTH_LABELS_DA},
    "may": "Maj",
    "oct": "Okt",
}


def _parse_monthly_prices(raw: Any) -> dict[str, float] | None:
    """Parse optional seasonal/monthly-differentiated base prices (DKK/kWh)."""
    out: dict[str, float] = {}
    if isinstance(raw, Mapping):
        for k, v in raw.items():
            label = _MONTH_KEY_ALIASES.get(str(k).strip().lower())
            if not label:
                continue
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                fv = float(v)
                if math.isfinite(fv) and fv > 0:
                    out[label] = round(fv, 6)
    elif isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)) and len(raw) == 12:
        for idx, v in enumerate(raw):
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                fv = float(v)
                if math.isfinite(fv) and fv > 0:
                    out[MONTH_LABELS_DA[idx]] = round(fv, 6)
    return out or None


def _parse_cooling_tiers(raw: Any) -> list[dict[str, float]] | None:
    """Parse tiered ΔT cooling penalty brackets (sorted ascending by ``below_c``)."""
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return None
    tiers: list[dict[str, float]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        raw_below = item.get("below_c")
        if not isinstance(raw_below, (int, float)) or isinstance(raw_below, bool):
            continue
        below_c = float(raw_below)
        if not math.isfinite(below_c) or below_c <= 0:
            continue
        tier: dict[str, float] = {"below_c": round(below_c, 2)}
        raw_dkk = item.get("dkk_per_kwh")
        raw_pct = item.get("pct")
        if isinstance(raw_dkk, (int, float)) and not isinstance(raw_dkk, bool) and math.isfinite(float(raw_dkk)) and float(raw_dkk) >= 0:
            tier["dkk_per_kwh"] = round(float(raw_dkk), 6)
        elif isinstance(raw_pct, (int, float)) and not isinstance(raw_pct, bool) and math.isfinite(float(raw_pct)) and float(raw_pct) >= 0:
            tier["pct"] = round(float(raw_pct), 4)
        else:
            continue
        tiers.append(tier)
    if not tiers:
        return None
    tiers.sort(key=lambda t: t["below_c"])
    return tiers


def _parse_forward_curve(raw: Any) -> list[list[float]] | None:
    """Parse [[forward_c, expected_return_c], ...] sorted by forward temp."""
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return None
    pts: list[list[float]] = []
    for item in raw:
        if not isinstance(item, Sequence) or isinstance(item, (str, bytes)) or len(item) < 2:
            continue
        try:
            fwd = float(item[0])
            ret = float(item[1])
        except (TypeError, ValueError):
            continue
        if fwd > 0 and ret > 0:
            pts.append([fwd, ret])
    if not pts:
        return None
    pts.sort(key=lambda pair: pair[0])
    return pts


def expected_return_from_forward_temp(
    forward_temp: float | None,
    curve: Sequence[Sequence[float]] | None,
) -> float | None:
    """Interpolate expected return temperature from a supply-temperature schedule."""
    if forward_temp is None:
        return None
    try:
        fwd = float(forward_temp)
    except (TypeError, ValueError):
        return None
    if fwd <= 0:
        return None
    pts = _parse_forward_curve(curve)
    if not pts:
        return None
    if fwd <= pts[0][0]:
        return round(pts[0][1], 1)
    if fwd >= pts[-1][0]:
        return round(pts[-1][1], 1)
    for idx in range(len(pts) - 1):
        x0, y0 = pts[idx]
        x1, y1 = pts[idx + 1]
        if x0 <= fwd <= x1:
            if x1 == x0:
                return round(y1, 1)
            val = y0 + ((fwd - x0) / (x1 - x0)) * (y1 - y0)
            return round(val, 1)
    return round(pts[-1][1], 1)


def load_utilities() -> list[dict[str, Any]]:
    """Load bundled utilities.json (cached for the process lifetime)."""
    global _UTILITIES_CACHE
    if _UTILITIES_CACHE is not None:
        return _UTILITIES_CACHE
    try:
        data = json.loads(_UTILITIES_PATH.read_text(encoding="utf-8"))
        _UTILITIES_CACHE = list(data.get("utilities") or [])
    except (OSError, json.JSONDecodeError) as err:
        _LOGGER.warning("Could not load utilities.json: %s", err)
        _UTILITIES_CACHE = []
    return _UTILITIES_CACHE


def cached_utilities() -> list[dict[str, Any]] | None:
    """Return the already-loaded utilities cache without disk I/O."""
    return _UTILITIES_CACHE


_GENERIC_UTILITY_IDS = ("custom", "eforsyning-custom", "webtools-custom")
_GENERIC_PORTAL_URLS = {"https:", "http:", "https://eforsyning.dk", "http://eforsyning.dk"}


def _norm_portal_url(url: Any) -> str:
    raw = str(url or "").strip().rstrip("/").lower()
    return re.sub(r"^(https?://)www\.", r"\1", raw)


def _extract_kmd_utility_code(url: Any) -> str | None:
    """Extract a 7-digit KMD utility code (PPPPUUU) from MF2 or identity URLs."""
    raw = str(url or "").strip()
    if not raw:
        return None
    qs = {k.lower(): v for k, v in parse_qs(urlparse(raw).query).items()}
    plant = (qs.get("plant") or [""])[0].strip()
    utility = (qs.get("utility") or [""])[0].strip()
    if plant.isdigit() and utility.isdigit():
        return f"{int(plant):04d}{int(utility):03d}"
    if len(utility) == 7 and utility.isdigit():
        return utility
    ret = (qs.get("returnurl") or [""])[0].strip()
    if ret:
        inner_qs = {k.lower(): v for k, v in parse_qs(urlparse(unquote(ret)).query).items()}
        inner_util = (inner_qs.get("utility") or [""])[0].strip()
        if len(inner_util) == 7 and inner_util.isdigit():
            return inner_util
    return None


def match_utility_for_entry(
    entry_data: Mapping[str, Any],
    utilities: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Resolve an entry's utility preset, upgrading generic custom entries when known."""
    utilities = utilities if utilities is not None else load_utilities()
    utility_id = str(entry_data.get(CONF_UTILITY_ID) or "kredslob").strip() or "kredslob"
    if utility_id not in _GENERIC_UTILITY_IDS:
        direct = next((u for u in utilities if u.get("id") == utility_id), None)
        if direct is not None:
            return direct

    supplier_id = str(entry_data.get(CONF_EF_SUPPLIER_ID) or "").strip().lower()
    if supplier_id:
        by_supplier = next(
            (
                u
                for u in utilities
                if u.get("id") not in _GENERIC_UTILITY_IDS
                and str(u.get("eforsyning_supplier_id") or "").strip().lower() == supplier_id
            ),
            None,
        )
        if by_supplier is not None:
            return by_supplier

    portal_url = _norm_portal_url(entry_data.get(CONF_PORTAL_URL))
    if portal_url and portal_url not in _GENERIC_PORTAL_URLS:
        by_portal = next(
            (
                u
                for u in utilities
                if u.get("id") not in _GENERIC_UTILITY_IDS
                and portal_url
                in {
                    _norm_portal_url(u.get("portal_url")),
                    *(_norm_portal_url(a) for a in (u.get("portal_aliases") or ())),
                }
            ),
            None,
        )
        if by_portal is not None:
            return by_portal

        kmd_code = _extract_kmd_utility_code(entry_data.get(CONF_PORTAL_URL))
        if kmd_code:
            by_kmd_code = next(
                (
                    u
                    for u in utilities
                    if u.get("id") not in _GENERIC_UTILITY_IDS
                    and str(u.get("kmd_utility_code") or "").strip() == kmd_code
                ),
                None,
            )
            if by_kmd_code is not None:
                return by_kmd_code

    return next((u for u in utilities if u.get("id") == utility_id), None)


def _tariff_effective_date(tariff: Mapping[str, Any]) -> date:
    """Return effective start date for a bundled tariff entry."""
    raw = tariff.get("effective_from")
    if isinstance(raw, str) and raw.strip():
        try:
            return date.fromisoformat(raw.strip()[:10])
        except ValueError:
            pass
    try:
        yr = int(tariff.get("year") or 1970)
    except (TypeError, ValueError):
        yr = 1970
    return date(yr, 1, 1)


def published_tariff(
    utility_id: str,
    year: int,
    utilities: list[dict[str, Any]] | None = None,
    *,
    on_date: date | None = None,
) -> dict[str, Any] | None:
    """Return the bundled tariff dict for utility/year (or specific date)."""
    utilities = utilities if utilities is not None else load_utilities()
    match = next((u for u in utilities if u.get("id") == utility_id), None)
    if not match:
        return None
    tariffs = match.get("tariffs") or []
    if on_date is not None:
        active = [t for t in tariffs if _tariff_effective_date(t) <= on_date]
        if active:
            return max(
                active,
                key=lambda t: (_tariff_effective_date(t), int(t.get("year") or 0)),
            )
        # Never jump forward to a future same-year effective_from when on_date precedes it;
        # fall back to earlier years only (or None if all tariffs are in the future).
        prior = [t for t in tariffs if int(t.get("year") or 0) < on_date.year]
        if prior:
            return max(
                prior,
                key=lambda t: (_tariff_effective_date(t), int(t.get("year") or 0)),
            )
        return None
    exact = next((t for t in tariffs if int(t.get("year") or 0) == year), None)
    if exact:
        return exact
    # Prefer the latest year that is not in the future relative to `year`.
    past = [t for t in tariffs if int(t.get("year") or 0) <= year]
    if not past:
        return None
    return max(past, key=lambda t: int(t.get("year") or 0))


def earliest_tariff_date(
    entry_data: Mapping[str, Any],
    utilities: list[dict[str, Any]] | None = None,
) -> date | None:
    """Return the earliest effective tariff date for a matched utility, or None."""
    matched = match_utility_for_entry(entry_data, utilities)
    tariffs = (matched or {}).get("tariffs") or []
    if not tariffs:
        return None
    return min(_tariff_effective_date(t) for t in tariffs)


def _opt_float(entry: ConfigEntry, key: str, default: float | None = None) -> float | None:
    raw = entry.options.get(key)
    if raw is None:
        raw = entry.data.get(key)
    if raw is None or raw == "":
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return value


def _opt_bool(entry: ConfigEntry, key: str, default: bool = False) -> bool:
    raw = entry.options.get(key)
    if raw is None:
        raw = entry.data.get(key)
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return bool(raw)
    if isinstance(raw, str):
        return raw.strip().lower() in ("1", "true", "yes", "on")
    return default


def resolve_tariff(
    entry: ConfigEntry,
    *,
    today: date | None = None,
    utilities: list[dict[str, Any]] | None = None,
    expected_return_temp: float | None = None,
    forward_temp: float | None = None,
    portal_area_m2: float | None = None,
    portal_annual_fixed_fee_dkk: float | None = None,
) -> ResolvedTariff:
    """Options override published defaults; zero/empty option means "use default"."""
    today = today or copenhagen_today()
    matched = match_utility_for_entry(entry.data, utilities)
    utility_id = str(
        (matched or {}).get("id") or entry.data.get(CONF_UTILITY_ID) or "kredslob"
    )
    published = published_tariff(utility_id, today.year, utilities, on_date=today)

    def _published_pos(key: str) -> float | None:
        if published and published.get(key) is not None:
            try:
                value = float(published[key])
            except (TypeError, ValueError):
                return None
            return value if (math.isfinite(value) and value > 0) else None
        return None

    def _published_nonneg(key: str) -> float:
        if published and published.get(key) is not None:
            try:
                value = float(published[key])
            except (TypeError, ValueError):
                return 0.0
            if math.isfinite(value) and value >= 0:
                return value
        return 0.0

    def _pick(option_key: str, published_key: str) -> float | None:
        option = _opt_float(entry, option_key, None)
        if option is not None and option > 0:
            return option
        return _published_pos(published_key)

    curve = _parse_forward_curve((published or {}).get("expected_return_by_forward_temp"))
    opt_forward = _opt_float(entry, CONF_FORWARD_TEMP, None)
    if opt_forward is not None and opt_forward > 0:
        eff_forward: float | None = round(opt_forward, 1)
        forward_source: str | None = "manual"
    elif forward_temp is not None:
        try:
            fwd_val = float(forward_temp)
        except (TypeError, ValueError):
            fwd_val = 0.0
        if fwd_val > 0:
            eff_forward = round(fwd_val, 1)
            forward_source = "meter"
        else:
            eff_forward = None
            forward_source = None
    else:
        eff_forward = None
        forward_source = None

    opt_bonus = _opt_float(entry, CONF_BONUS_TEMP, None)
    opt_penalty = _opt_float(entry, CONF_PENALTY_TEMP, None)
    if forward_source == "manual" and curve is not None:
        exp_rt = expected_return_from_forward_temp(eff_forward, curve)
    elif expected_return_temp is not None and float(expected_return_temp) > 0:
        exp_rt = round(float(expected_return_temp), 1)
    elif curve is not None and eff_forward is not None:
        exp_rt = expected_return_from_forward_temp(eff_forward, curve)
    else:
        exp_rt = None

    normal = _opt_float(entry, CONF_NORMAL_HDD_YEAR, None)
    if normal is None or normal <= 0:
        normal = float((published or {}).get("normal_hdd_year") or DEFAULT_NORMAL_HDD_YEAR)

    monthly_prices = _parse_monthly_prices((published or {}).get("monthly_prices_dkk_per_kwh"))
    opt_price = _opt_float(entry, CONF_PRICE_DKK_PER_KWH, None)
    if opt_price is not None and opt_price > 0:
        price: float | None = opt_price
    elif monthly_prices and MONTH_LABELS_DA[today.month - 1] in monthly_prices:
        price = monthly_prices[MONTH_LABELS_DA[today.month - 1]]
    else:
        price = _published_pos("price_dkk_per_kwh")

    opt_motiv_pct = _opt_float(entry, CONF_MOTIVATION_PCT_PER_K, None)
    if opt_motiv_pct is not None and opt_motiv_pct <= 0:
        opt_motiv_pct = None
    motivation_pct = opt_motiv_pct if opt_motiv_pct is not None else _published_pos("motivation_pct_per_k")

    opt_motiv_rate = _opt_float(entry, CONF_MOTIVATION_DKK_PER_KWH_PER_K, None)
    if opt_motiv_rate is not None and opt_motiv_rate > 0:
        motivation_rate: float | None = opt_motiv_rate
    elif opt_motiv_pct is not None:
        motivation_rate = round(price * (opt_motiv_pct / 100.0), 6) if price is not None else None
    else:
        motivation_rate = _published_pos("motivation_dkk_per_kwh_per_k")
        if motivation_rate is None and motivation_pct is not None and price is not None:
            # Percent-based motivation tariffs (e.g. Aalborg Forsyning ±2 %/°C)
            # scale automatically when the user changes heat price in options.
            motivation_rate = round(price * (motivation_pct / 100.0), 6)

    motivation_max_pct = _published_pos("motivation_max_pct")

    def _resolve_side(side: str) -> tuple[float | None, float | None]:
        side_pct = _published_pos(f"motivation_{side}_pct_per_k")
        eff_pct = side_pct if side_pct is not None else motivation_pct
        side_rate = _published_pos(f"motivation_{side}_dkk_per_kwh_per_k")
        if side_rate is None:
            if side_pct is not None and price is not None:
                side_rate = round(price * (side_pct / 100.0), 6)
            else:
                side_rate = motivation_rate
        return side_rate, eff_pct

    has_user_motiv_override = (
        opt_motiv_rate is not None and opt_motiv_rate > 0
    ) or (opt_motiv_pct is not None)
    if has_user_motiv_override:
        bonus_rate = motivation_rate
        penalty_rate = motivation_rate
        bonus_pct = opt_motiv_pct
        penalty_pct = opt_motiv_pct
    else:
        bonus_rate, bonus_pct = _resolve_side("bonus")
        penalty_rate, penalty_pct = _resolve_side("penalty")
        if motivation_rate is None:
            motivation_rate = penalty_rate if penalty_rate is not None else bonus_rate

    cooling_min_temp = _published_pos("cooling_min_temp") or _published_pos("cooling_low_limit")
    cooling_bonus_temp = _published_pos("cooling_bonus_temp") or _published_pos("cooling_high_limit")
    cooling_tiers = _parse_cooling_tiers((published or {}).get("cooling_tiers"))
    raw_mode = str((published or {}).get("motivation_mode") or "").strip().lower()
    neutral_above = _published_nonneg("neutral_band_above_k")
    neutral_below = _published_nonneg("neutral_band_below_k")

    has_published_cooling = bool(
        raw_mode == "cooling"
        or cooling_min_temp is not None
        or cooling_bonus_temp is not None
        or cooling_tiers
    )
    has_published_rt_thresholds = bool(
        published
        and (
            published.get("bonus_temp") is not None
            or published.get("penalty_temp") is not None
        )
    )
    has_user_rt_opts = bool(
        (opt_bonus is not None and opt_bonus > 0)
        or (opt_penalty is not None and opt_penalty > 0)
    )
    has_any_motiv_rate = any(
        r is not None and r > 0 for r in (motivation_rate, bonus_rate, penalty_rate)
    )

    disable_motivation = _opt_bool(entry, CONF_DISABLE_MOTIVATION, False)
    published_bonus = bool((published or {}).get("motivation_bonus", True))
    if disable_motivation:
        motivation_mode: str | None = None
        motivation_bonus = False
        bonus: float | None = None
        penalty: float | None = None
        motivation_rate = None
        motivation_pct = None
        motivation_max_pct = None
        bonus_rate = None
        penalty_rate = None
        bonus_pct = None
        penalty_pct = None
        cooling_min_temp = None
        cooling_bonus_temp = None
        cooling_tiers = None
        curve = None
        neutral_above = 0.0
        neutral_below = 0.0
    elif has_published_cooling and not has_user_rt_opts and not has_published_rt_thresholds:
        motivation_mode = "cooling"
        motivation_bonus = published_bonus and (cooling_bonus_temp is not None)
        bonus = None
        penalty = None
    elif (
        has_user_rt_opts
        or has_published_rt_thresholds
        or exp_rt is not None
        or has_any_motiv_rate
        or has_user_motiv_override
    ):
        motivation_mode = "return_temp"
        if opt_bonus is not None and opt_bonus > 0:
            motivation_bonus = True
            bonus = opt_bonus
        elif not published_bonus:
            motivation_bonus = False
            bonus = 0.0
        else:
            motivation_bonus = True
            if exp_rt is not None:
                bonus = round(exp_rt - neutral_below, 1)
            elif published and published.get("bonus_temp") is not None:
                bonus = float(published["bonus_temp"])
            else:
                bonus = 30.0

        if opt_penalty is not None and opt_penalty > 0:
            penalty = opt_penalty
        elif exp_rt is not None:
            penalty = round(exp_rt + neutral_above, 1)
        elif published and published.get("penalty_temp") is not None:
            penalty = float(published["penalty_temp"])
        else:
            penalty = 40.0

        if motivation_bonus and bonus is not None and penalty is not None and bonus > penalty:
            penalty = bonus
    else:
        # Utility has no published or user-configured motivation tariff: never
        # fabricate Kredsløb's 30/40 °C thresholds.
        motivation_mode = None
        motivation_bonus = False
        bonus = None
        penalty = None

    opt_fixed_m2 = _opt_float(entry, CONF_FIXED_FEE_DKK_PER_M2_YEAR, None)
    has_manual_fixed_m2 = opt_fixed_m2 is not None and opt_fixed_m2 > 0
    fixed_fee_per_m2 = (
        opt_fixed_m2 if has_manual_fixed_m2 else _published_pos("fixed_fee_dkk_per_m2_year")
    )
    opt_area = _opt_float(entry, CONF_HEATED_AREA_M2, None)
    has_manual_area = opt_area is not None and opt_area > 0
    if has_manual_area:
        heated_area: float | None = opt_area
        heated_area_source: str | None = "manual"
    elif (
        portal_area_m2 is not None
        and isinstance(portal_area_m2, (int, float))
        and not isinstance(portal_area_m2, bool)
        and float(portal_area_m2) > 0
    ):
        heated_area = round(float(portal_area_m2), 1)
        heated_area_source = "portal"
    else:
        heated_area = None
        heated_area_source = None

    opt_aconto = _opt_float(entry, CONF_ACONTO_DKK_PER_YEAR, None)
    aconto_dkk_per_year = (
        round(opt_aconto, 2) if (opt_aconto is not None and opt_aconto > 0) else None
    )

    opt_flat_fixed = _opt_float(entry, CONF_FIXED_FEE_DKK_PER_YEAR, None)
    has_manual_flat_fixed = opt_flat_fixed is not None and opt_flat_fixed > 0
    suggested_fixed_fee_year = _published_pos("fixed_fee_dkk_per_year")
    has_missing_m2_area_pre = (
        fixed_fee_per_m2 is not None and fixed_fee_per_m2 > 0 and heated_area is None
    )
    use_suggested_flat = (
        not has_manual_flat_fixed
        and suggested_fixed_fee_year is not None
        and not has_missing_m2_area_pre
        and (
            (
                opt_flat_fixed is not None
                and (
                    heated_area is not None
                    or aconto_dkk_per_year is not None
                    or fixed_fee_per_m2 is None
                )
            )
            or (aconto_dkk_per_year is not None and fixed_fee_per_m2 is None)
        )
    )
    if has_manual_flat_fixed:
        fixed_fee_year: float | None = opt_flat_fixed
    elif use_suggested_flat:
        fixed_fee_year = suggested_fixed_fee_year
    else:
        fixed_fee_year = None

    has_any_manual_fixed = has_manual_fixed_m2 or has_manual_area or has_manual_flat_fixed
    portal_fixed_val = (
        round(float(portal_annual_fixed_fee_dkk), 2)
        if (
            not has_any_manual_fixed
            and portal_annual_fixed_fee_dkk is not None
            and isinstance(portal_annual_fixed_fee_dkk, (int, float))
            and not isinstance(portal_annual_fixed_fee_dkk, bool)
            and float(portal_annual_fixed_fee_dkk) > 0
        )
        else None
    )
    if portal_fixed_val is not None:
        annual_fixed_fee = portal_fixed_val
        fixed_fees_complete = True
        fixed_fee_source: str | None = "portal"
    else:
        annual_area_fee = (
            round(fixed_fee_per_m2 * heated_area, 2)
            if (fixed_fee_per_m2 is not None and heated_area is not None)
            else 0.0
        )
        annual_fixed_fee = round(annual_area_fee + (fixed_fee_year or 0.0), 2)
        has_missing_m2_area = (
            fixed_fee_per_m2 is not None and fixed_fee_per_m2 > 0 and heated_area is None
        )
        has_missing_flat_fee = (
            suggested_fixed_fee_year is not None
            and suggested_fixed_fee_year > 0
            and fixed_fee_year is None
        )
        fixed_fees_complete = (
            annual_fixed_fee > 0.0
            and not has_missing_m2_area
            and not has_missing_flat_fee
        )
        if annual_fixed_fee > 0.0:
            if not has_any_manual_fixed and heated_area_source == "portal":
                fixed_fee_source = "portal"
            elif not has_any_manual_fixed and use_suggested_flat:
                fixed_fee_source = "published"
            else:
                fixed_fee_source = "manual"
        else:
            fixed_fee_source = None
    raw_weight = str((published or {}).get("temp_weighting") or "volume").strip().lower()
    temp_weighting = "energy" if raw_weight == "energy" else "volume"

    return ResolvedTariff(
        price_dkk_per_kwh=price,
        price_dkk_per_m3=_pick(CONF_PRICE_DKK_PER_M3, "price_dkk_per_m3"),
        motivation_dkk_per_kwh_per_k=motivation_rate,
        bonus_temp=bonus,
        penalty_temp=penalty,
        normal_hdd_year=normal,
        tariff_year=int((published or {}).get("year") or today.year),
        source=(published or {}).get("source"),
        source_note=(published or {}).get("source_note"),
        utility_id=utility_id,
        motivation_pct_per_k=motivation_pct,
        motivation_max_pct=motivation_max_pct,
        motivation_bonus=motivation_bonus,
        expected_return_by_forward_temp=curve,
        forward_temp=eff_forward,
        forward_temp_source=forward_source,
        fixed_fee_dkk_per_m2_year=fixed_fee_per_m2,
        heated_area_m2=heated_area,
        heated_area_source=heated_area_source,
        fixed_fee_dkk_per_year=fixed_fee_year,
        annual_fixed_fee_dkk=annual_fixed_fee,
        fixed_fee_source=fixed_fee_source,
        motivation_bonus_dkk_per_kwh_per_k=bonus_rate,
        motivation_penalty_dkk_per_kwh_per_k=penalty_rate,
        motivation_bonus_pct_per_k=bonus_pct,
        motivation_penalty_pct_per_k=penalty_pct,
        suggested_fixed_fee_dkk_per_year=suggested_fixed_fee_year,
        aconto_dkk_per_year=aconto_dkk_per_year,
        fixed_fees_complete=fixed_fees_complete,
        temp_weighting=temp_weighting,
        motivation_mode=motivation_mode,
        cooling_min_temp=cooling_min_temp,
        cooling_bonus_temp=cooling_bonus_temp,
        cooling_tiers=cooling_tiers,
        neutral_band_above_k=neutral_above,
        neutral_band_below_k=neutral_below,
        monthly_prices_dkk_per_kwh=monthly_prices,
        disable_motivation=disable_motivation,
    )
