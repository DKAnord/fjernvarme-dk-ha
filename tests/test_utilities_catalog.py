"""Contract and hygiene tests for utilities.json and shared backend mapping modules."""

from __future__ import annotations

import ast
from datetime import date
import json
from pathlib import Path
import re

from kmd_easy_energy.api.eforsyning_client import is_uuid
from kmd_easy_energy.api.parsing import GJ_TO_KWH, energy_to_kwh_factor, parse_danish_number
from kmd_easy_energy.util import validate_public_https_url

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "custom_components" / "kmd_easy_energy"
CATALOG_PATH = PKG / "utilities.json"

VALID_BACKENDS = {"kmd", "eforsyning", "wattson", "verdo", "webtools", "forsyningonline"}
VALID_STATUSES = {"confirmed", "pending_test"}
VALID_TIERS = {"confirmed", "verified_portal"}
KMD_CODE_RE = re.compile(r"^\d{7}$")


def _load_catalog() -> list[dict]:
    data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict) and isinstance(data.get("utilities"), list)
    return data["utilities"]


def test_utilities_catalog_ids_names_backends_and_statuses() -> None:
    utilities = _load_catalog()
    assert len(utilities) >= 100

    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    for u in utilities:
        uid = u.get("id")
        name = u.get("name")
        assert isinstance(uid, str) and re.fullmatch(r"[a-z0-9-]+", uid), f"bad id: {uid!r}"
        assert uid not in seen_ids, f"duplicate id: {uid}"
        seen_ids.add(uid)

        assert isinstance(name, str) and name.strip(), f"empty name on {uid}"
        assert name not in seen_names, f"duplicate name: {name}"
        seen_names.add(name)

        backend = u.get("backend")
        assert backend in VALID_BACKENDS, f"{uid}: invalid backend {backend!r}"

        status = u.get("status")
        tier = u.get("tier")
        assert status in VALID_STATUSES, f"{uid}: invalid status {status!r}"
        assert tier in VALID_TIERS, f"{uid}: invalid tier {tier!r}"
        assert (status == "confirmed") == (tier == "confirmed"), (
            f"{uid}: status={status!r} inconsistent with tier={tier!r}"
        )

    by_id = {u["id"]: u for u in utilities}
    guld = by_id["guldborgsund-forsyning"]
    assert guld["backend"] == "forsyningonline"
    assert guld["status"] == "pending_test"
    assert {t["year"] for t in guld["tariffs"]} == {2026, 2027}


def test_utilities_catalog_urls_coordinates_uuids_and_kmd_codes() -> None:
    utilities = _load_catalog()
    kmd_with_code = 0

    for u in utilities:
        uid = u["id"]
        portal = u.get("portal_url")
        if portal:
            assert validate_public_https_url(portal) is not None, (
                f"{uid}: portal_url is not public HTTPS: {portal!r}"
            )
        for alias in u.get("portal_aliases") or []:
            assert validate_public_https_url(alias) is not None, (
                f"{uid}: portal_alias is not public HTTPS: {alias!r}"
            )

        lat = u.get("latitude")
        lon = u.get("longitude")
        if lat is not None or lon is not None:
            assert isinstance(lat, (int, float)) and not isinstance(lat, bool)
            assert isinstance(lon, (int, float)) and not isinstance(lon, bool)
            assert 54.5 <= float(lat) <= 57.9, f"{uid}: latitude out of Denmark bounds: {lat}"
            assert 8.0 <= float(lon) <= 15.2, f"{uid}: longitude out of Denmark bounds: {lon}"

        if u["backend"] == "eforsyning" and uid != "eforsyning-custom":
            sid = u.get("eforsyning_supplier_id")
            assert isinstance(sid, str) and is_uuid(sid), (
                f"{uid}: missing/invalid eforsyning_supplier_id {sid!r}"
            )

        if "kmd_utility_code" in u:
            code = u["kmd_utility_code"]
            assert isinstance(code, str) and KMD_CODE_RE.match(code), (
                f"{uid}: invalid kmd_utility_code {code!r}"
            )
            ltype = u.get("kmd_login_type")
            assert ltype in ("mf", "plugin"), f"{uid}: invalid kmd_login_type {ltype!r}"
            kmd_with_code += 1

    # Confirmed KMD utilities with documented codes must be backfilled.
    assert kmd_with_code >= 15


def test_utilities_catalog_tariffs_have_effective_from_and_sane_values() -> None:
    utilities = _load_catalog()
    tariff_count = 0

    for u in utilities:
        uid = u["id"]
        for t in u.get("tariffs") or []:
            tariff_count += 1
            yr = t.get("year")
            assert isinstance(yr, int) and 2024 <= yr <= 2030, f"{uid}: bad tariff year {yr!r}"

            eff = t.get("effective_from")
            assert isinstance(eff, str) and len(eff) == 10, (
                f"{uid} {yr}: missing/invalid effective_from {eff!r}"
            )
            parsed_eff = date.fromisoformat(eff)
            assert parsed_eff.year == yr, f"{uid}: effective_from {eff} does not match year {yr}"

            price = t.get("price_dkk_per_kwh")
            assert isinstance(price, (int, float)) and not isinstance(price, bool)
            assert 0 < float(price) < 5.0, f"{uid} {yr}: insane price_dkk_per_kwh={price}"

            for fee_key in ("price_dkk_per_m3", "fixed_fee_dkk_per_m2_year", "fixed_fee_dkk_per_year"):
                fv = t.get(fee_key)
                if fv is not None:
                    assert isinstance(fv, (int, float)) and not isinstance(fv, bool)
                    assert float(fv) >= 0, f"{uid} {yr}: negative {fee_key}={fv}"

            bt = t.get("bonus_temp")
            pt = t.get("penalty_temp")
            if bt is not None:
                assert 0 <= float(bt) < 100, f"{uid} {yr}: invalid bonus_temp={bt}"
            if pt is not None:
                assert 0 <= float(pt) < 100, f"{uid} {yr}: invalid penalty_temp={pt}"
            if bt is not None and pt is not None and float(bt) > 0 and float(pt) > 0:
                assert float(bt) <= float(pt), f"{uid} {yr}: bonus_temp {bt} > penalty_temp {pt}"

            src = t.get("source")
            if src:
                assert str(src).startswith("https://"), f"{uid} {yr}: non-HTTPS tariff source {src!r}"

    assert tariff_count >= 140


def test_backend_mappers_have_no_cross_imports() -> None:
    """Backend mappers must share mapping_common.py instead of importing from each other."""
    mapper_names = {
        "eforsyning_mapping",
        "wattson_mapping",
        "verdo_mapping",
        "webtools_mapping",
    }
    for name in mapper_names:
        tree = ast.parse((PKG / f"{name}.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert node.module not in mapper_names, (
                    f"{name}.py must not cross-import from {node.module}"
                )


def test_shared_parsing_canonical_gj_and_numbers() -> None:
    assert energy_to_kwh_factor("GJ") == GJ_TO_KWH
    assert energy_to_kwh_factor("MWh") == 1000.0
    assert energy_to_kwh_factor("kWh") == 1.0
    assert energy_to_kwh_factor("m3") is None

    assert parse_danish_number("34.5") == 34.5
    assert parse_danish_number("1.234,56") == 1234.56
    assert parse_danish_number("4.200") == 4200.0
    assert parse_danish_number("0.092") == 0.092
    assert parse_danish_number("0,025") == 0.025
    assert parse_danish_number(True) is None
    assert parse_danish_number(False) is None
    assert parse_danish_number(float("nan")) is None
    assert parse_danish_number(float("inf")) is None
    assert parse_danish_number("-5.0", allow_negative=False) is None
    assert parse_danish_number("-5.0", allow_negative=True) == -5.0
