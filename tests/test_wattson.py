"""Watts On backend (Aalborg Forsyning): client, parsing, mapping, coordinator, flow.

All responses are mocked (tests/fixtures_wattson.py); no network and no real
tokens. Heat field names in the fixtures are invented guesses.
"""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlparse

import pytest

import fixtures_wattson as fx
from kmd_easy_energy.api.wattson_client import (
    HEAT_ENDPOINT_CANDIDATES,
    WATTS_CLIENT_ID,
    WATTS_REDIRECT_URI,
    WattsOnAuthError,
    WattsOnClient,
    WattsOnError,
    WattsOnNotFound,
    WattsOnRateLimited,
    async_exchange_code,
    classify_device,
    code_from_redirect,
    new_login,
    parse_heat_items,
    parse_heat_utilisations,
    parse_redirect,
)
from kmd_easy_energy.capabilities import effective_capabilities, entity_capabilities
from kmd_easy_energy.wattson_mapping import apply_wattson_data

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 11, 6)


# ---------------------------------------------------------------- login (PKCE)
def test_login_url_is_pkce_s256_for_the_watts_app_registration() -> None:
    login = new_login()
    q = parse_qs(urlparse(login.url).query)
    assert q["client_id"] == [WATTS_CLIENT_ID]
    # Same encoding as Novafos-V2 (verified live there): the literal "%3D" is part of the URI.
    assert q["redirect_uri"] == [WATTS_REDIRECT_URI]
    assert q["code_challenge_method"] == ["S256"] and q["state"] == [login.state]
    expected = base64.urlsafe_b64encode(hashlib.sha256(login.verifier.encode()).digest()).rstrip(b"=").decode()
    assert q["code_challenge"] == [expected]
    assert "offline_access" in q["scope"][0]
    assert login.verifier not in login.url
    assert new_login().state != login.state


@pytest.mark.parametrize(
    "pasted",
    [
        "msauth://com.seasnve.watts/fsJnZjQxAH1FUDb0pBECue0g650%3D?state=S1&code=abc123",
        "MSAUTH://com.seasnve.watts/x?state=S1&code=abc123",
        "Failed to launch 'msauth://com.seasnve.watts/x?code=abc123&state=S1' because the scheme does not have a registered handler.",
        "Error (msauth://com.seasnve.watts/x?code=abc123&state=S1).",
        "msauth%3A%2F%2Fcom.seasnve.watts%2Fx%3Fstate%3DS1%26code%3Dabc123",
        "\ufeff\u200bmsauth://com.seasnve.watts/x?code=abc123&state=S1\u00a0",
        "  code=abc123&state=S1 ",
        "location: msauth://com.seasnve.watts/x?state=S1&code=abc123\r\nstrict-transport-security: max-age=31536000",
        "location\tmsauth://com.seasnve.watts/x?code=abc123&state=S1\tcontent-length\t0",
    ],
)
def test_code_from_redirect_accepts_url_console_line_and_query(pasted: str) -> None:
    assert code_from_redirect(pasted, "S1") == "abc123"
    assert parse_redirect(pasted) == ("abc123", "S1")


@pytest.mark.parametrize(
    ("pasted", "reason"),
    [
        ("msauth://com.seasnve.watts/x?state=S1", "no_code"),
        ("https://example.invalid/", "no_code"),
        ("msauth://com.seasnve.watts/x?state=S1&code=abc\u2026xyz", "no_code"),
        ("msauth://com.seasnve.watts/x?code=abc&state=S1\u2026", "no_code"),
        ("msauth://com.seasnve.watts/x?state=S1&code=abc...xyz", "no_code"),
        ("msauth://com.seasnve.watts/x?code=abc&state=S1...", "no_code"),
        ("msauth://com.seasnve.watts/...?code=abc&state=S1", "no_code"),
        ("msauth://com.seasnve.watts/x?code=abc&state=OTHER", "state_mismatch"),
        ("msauth://com.seasnve.watts/x?error=access_denied&error_description=AADB2C90091", "b2c_error"),
    ],
)
def test_code_from_redirect_errors(pasted: str, reason: str) -> None:
    with pytest.raises(WattsOnAuthError) as err:
        code_from_redirect(pasted, "S1")
    assert str(err.value) == reason


@pytest.mark.asyncio
async def test_exchange_code_posts_pkce_form_and_reports_refresh_expiry() -> None:
    session = fx.FakeSession({"oauth2/v2.0/token": fx.token_body(fx.REFRESH_1)})
    tokens = await async_exchange_code(session, "the-code", "the-verifier")
    form = session.calls[0]["data"]
    assert form["grant_type"] == "authorization_code" and form["code_verifier"] == "the-verifier"
    assert form["redirect_uri"] == WATTS_REDIRECT_URI and form["client_id"] == WATTS_CLIENT_ID
    assert tokens["refresh_token"] == fx.REFRESH_1 and tokens["refresh_expires_at"]


@pytest.mark.asyncio
async def test_exchange_code_rejected_is_auth_error_without_echoing_body() -> None:
    session = fx.FakeSession({"oauth2/v2.0/token": (400, {"error_description": "secret hint"})})
    with pytest.raises(WattsOnAuthError) as err:
        await async_exchange_code(session, "c", "v")
    assert "secret hint" not in str(err.value)


# ---------------------------------------------------------------- client
@pytest.mark.asyncio
async def test_refresh_rotates_and_new_token_is_handed_to_callback() -> None:
    session = fx.FakeSession()
    seen: list[tuple[str, str | None]] = []

    async def store(tok, exp):
        seen.append((tok, exp))

    client = WattsOnClient(session, fx.REFRESH_1, on_refresh_token=store)
    assert await client.async_user_id() == fx.USER_ID
    assert client.refresh_token == fx.REFRESH_2
    assert seen and seen[0][0] == fx.REFRESH_2 and seen[0][1]
    token_call = session.calls[0]
    assert token_call["data"]["grant_type"] == "refresh_token"
    assert token_call["data"]["refresh_token"] == fx.REFRESH_1
    api_calls = [c for c in session.calls if "p.watts-energy.dk" in c["url"]]
    assert api_calls[0]["headers"]["Authorization"] == f"Bearer {fx.ACCESS}"
    for c in session.calls:  # tokens never in URLs
        assert fx.REFRESH_1 not in c["url"] and fx.ACCESS not in c["url"]
    # Access token is cached: a second call does not refresh again.
    n = len(session.calls)
    await client.get("users/api/v3/User")
    assert len(session.calls) == n + 1


@pytest.mark.asyncio
async def test_401_retries_once_then_auth_error() -> None:
    state = {"n": 0}

    def user(method, url, kw):
        state["n"] += 1
        return (401, {}) if state["n"] == 1 else fx.USER

    client = WattsOnClient(fx.FakeSession({"users/api/v3/User": user}), fx.REFRESH_1)
    assert await client.async_user_id() == fx.USER_ID
    client2 = WattsOnClient(fx.FakeSession({"users/api/v3/User": (401, {})}), fx.REFRESH_1)
    with pytest.raises(WattsOnAuthError):
        await client2.async_user_id()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("route", "exc"),
    [
        ({"oauth2/v2.0/token": (400, {})}, WattsOnAuthError),
        ({"users/api/v3/User": (429, {})}, WattsOnRateLimited),
        ({"users/api/v3/User": (500, {})}, WattsOnError),
        ({"users/api/v3/User": (403, {})}, WattsOnAuthError),
    ],
)
async def test_http_errors(route, exc) -> None:
    with pytest.raises(exc):
        await WattsOnClient(fx.FakeSession(route), fx.REFRESH_1).async_user_id()


def test_classify_device() -> None:
    assert classify_device({"utilityType": "DistrictHeating"}) == "heat"
    assert classify_device({"UtilityType": "Varme"}) == "heat"
    assert classify_device({"utilityType": "Water"}) == "water"
    assert classify_device({"deviceType": "Electricity"}) == "electricity"
    assert classify_device({"utilityType": "Gas"}) is None
    assert classify_device({}) is None


@pytest.mark.asyncio
async def test_devices_are_classified_and_carry_no_personal_fields() -> None:
    devices = await WattsOnClient(fx.FakeSession(), fx.REFRESH_1).async_devices()
    by_id = {d["id"]: d for d in devices}
    assert by_id[fx.HEAT_DEVICE]["kind"] == "heat" and by_id[fx.HEAT_DEVICE]["unit"] == "kWh"
    assert by_id[fx.WATER_DEVICE]["kind"] == "water"
    dumped = json.dumps(devices)
    assert "Testvej" not in dumped and "12345678" not in dumped and "someone@" not in dumped


@pytest.mark.asyncio
async def test_devices_merge_metadata_when_device_id_appears_multiple_times() -> None:
    detail = {
        "devices": [
            {"deviceId": fx.HEAT_DEVICE},
            {"deviceId": fx.HEAT_DEVICE, "utilityType": "DistrictHeating", "unit": "kWh"},
        ]
    }
    devices = await WattsOnClient(
        fx.FakeSession({"/locations/loc-1": detail}), fx.REFRESH_1
    ).async_devices()
    assert len(devices) == 1
    assert devices[0]["id"] == fx.HEAT_DEVICE
    assert devices[0]["kind"] == "heat"
    assert devices[0]["type"] == "DistrictHeating"
    assert devices[0]["unit"] == "kWh"


@pytest.mark.asyncio
async def test_heat_endpoint_probing_records_only_templates_and_status() -> None:
    session = fx.FakeSession(
        {
            f"dk/heating/api/v1/devices/{fx.HEAT_DEVICE}/consumption/recent": (404, {}),
            f"dk/heating/api/consumptions/{fx.HEAT_DEVICE}": (404, {}),
            f"dk/districtheating/api/consumptions/{fx.HEAT_DEVICE}": fx.heat_items(1),
        }
    )
    client = WattsOnClient(session, fx.REFRESH_1)
    used, items, probe = await client.async_heat_consumptions(
        fx.HEAT_DEVICE, datetime(2026, 11, 1, tzinfo=timezone.utc)
    )
    assert used == HEAT_ENDPOINT_CANDIDATES[2] and len(items) == 24
    assert probe == [
        {"endpoint": HEAT_ENDPOINT_CANDIDATES[0], "result": "HTTP 404"},
        {"endpoint": HEAT_ENDPOINT_CANDIDATES[1], "result": "HTTP 404"},
        {"endpoint": HEAT_ENDPOINT_CANDIDATES[2], "result": "ok"},
    ]
    call = [c for c in session.calls if "districtheating" in c["url"]][0]
    assert call["params"] == {"startDate": "2026-11-01T00:00:00Z"}
    # Known endpoint: no probing; override with <device_id> placeholder works.
    session.calls.clear()
    used, _, probe = await client.async_heat_consumptions(
        fx.HEAT_DEVICE, datetime(2026, 11, 1, tzinfo=timezone.utc), "districtheating/api/consumptions/<device_id>"
    )
    assert len(probe) == 1 and [c for c in session.calls if "heating" in c["url"]][0]["url"].endswith(fx.HEAT_DEVICE)


def _aalborg_items() -> list[dict]:
    """Shape of an Aalborg Forsyning heat reply (synthetic values, not a live meter hour)."""
    return [
        {"Id": fx.HEAT_DEVICE, "SD": "2026-01-15T13:00:00Z", "ED": "2026-01-15T14:00:00Z",
         "En": 4, "Vol": 0.05806, "Fl": 0.04, "TI": 68.25, "TO": 29.50, "CD": 38.75, "MQ": "measured"},
        {"Id": fx.HEAT_DEVICE, "SD": "2026-01-15T14:00:00Z", "ED": "2026-01-15T15:00:00Z",
         "En": 3, "Vol": 0.04444, "Fl": 0.03, "TI": 67.10, "TO": 28.20, "CD": 38.90, "MQ": "measured"},
    ]


@pytest.mark.asyncio
async def test_verified_heat_endpoint_is_tried_first_with_newer_than() -> None:
    session = fx.FakeSession(
        {f"dk/heating/api/v1/devices/{fx.HEAT_DEVICE}/consumption/recent": _aalborg_items()}
    )
    client = WattsOnClient(session, fx.REFRESH_1)
    used, items, probe = await client.async_heat_consumptions(
        fx.HEAT_DEVICE, datetime(2026, 11, 1, tzinfo=timezone.utc)
    )
    assert used == "heating/api/v1/devices/{device_id}/consumption/recent"
    assert probe == [{"endpoint": used, "result": "ok"}] and len(items) == 2
    call = [c for c in session.calls if "consumption/recent" in c["url"]][0]
    assert call["params"] == {"newerThan": "2026-11-01T00:00:00Z"}


def test_parse_aalborg_heat_items_with_ti_to_temperatures() -> None:
    p = parse_heat_items(_aalborg_items(), unit_hint="kWh")
    assert not p.skipped and not p.assumptions and p.energy_unit == "kWh"
    first = p.intervals[0]
    assert first["kwh"] == 4.0 and first["m3"] == 0.0581 and first["hours"] == 1.0
    assert first["t_fwd"] == 68.25 and first["t_ret"] == 29.50
    assert p.has_energy and p.has_volume and p.has_temps


@pytest.mark.asyncio
async def test_no_heat_endpoint_is_not_found() -> None:
    session = fx.FakeSession({
            f"dk/heating/api/v1/devices/{fx.HEAT_DEVICE}/consumption/recent": (404, {}),
            f"dk/heating/api/consumptions/{fx.HEAT_DEVICE}": (404, {}),
        })
    with pytest.raises(WattsOnNotFound):
        await WattsOnClient(session, fx.REFRESH_1).async_heat_consumptions(
            fx.HEAT_DEVICE, datetime(2026, 11, 1, tzinfo=timezone.utc)
        )


# ---------------------------------------------------------------- parsing
def test_parse_energy_volume_temps_and_quality() -> None:
    items = fx.heat_items(1)
    items[0]["mq"] = "Estimated"
    items[1]["en"] = -1  # "no data"
    items[2]["rt"] = 999  # implausible temperature
    p = parse_heat_items(items, unit_hint="kWh")
    assert p.skipped == {"not_measured": 1}
    assert len(p.intervals) == 23 and p.energy_unit == "kWh" and p.interval_hours == 1.0
    assert p.intervals[0]["kwh"] is None and p.intervals[1]["t_ret"] is None
    assert p.intervals[2]["kwh"] == 2.0 and p.intervals[2]["m3"] == 0.05
    assert p.has_energy and p.has_volume and p.has_temps and not p.assumptions
    assert {"sd", "en", "vol", "rt", "ft", "mq"} <= set(p.keys_seen)


def test_parse_units_mwh_gj_and_override() -> None:
    items = fx.heat_items(1, en=0.002)
    assert parse_heat_items(items, unit_hint="MWh").intervals[0]["kwh"] == 2.0
    assert round(parse_heat_items(fx.heat_items(1, en=0.0072), unit_hint="GJ").intervals[0]["kwh"], 2) == 2.0
    assert parse_heat_items(items, unit_hint="kWh", unit_override="MWh").intervals[0]["kwh"] == 2.0


def test_parse_unknown_unit_uses_heuristic_and_flags_assumption() -> None:
    p = parse_heat_items(fx.heat_items(1, en=0.002), unit_hint="")
    assert p.energy_unit == "MWh" and "energy_unit_assumed_mwh" in p.assumptions
    p = parse_heat_items(fx.heat_items(1), unit_hint=None)
    assert p.energy_unit == "kWh" and "energy_unit_assumed_kwh" in p.assumptions


def test_parse_vol_only_with_energy_unit_is_energy_else_volume() -> None:
    items = fx.heat_items(1, en=None, ft=None, rt=None, vol=1.5)
    p = parse_heat_items(items, unit_hint="kWh")
    assert p.has_energy and not p.has_volume and "vol_as_energy" in p.assumptions
    p = parse_heat_items(items, unit_hint="m3")
    assert not p.has_energy and p.has_volume and not p.has_temps


def test_parse_unknown_fields_only() -> None:
    items = [{"sd": "2026-11-01T00:00:00Z", "foo": 1, "bar": 2}]
    p = parse_heat_items(items, unit_hint="kWh")
    assert p.intervals == [] and p.skipped == {"no_data": 1} and "foo" in p.keys_seen


def test_parse_fjernvarme_fyn_gj_with_non_measured_mq_fallback() -> None:
    # Case 1: All valid rows use MQ="Calculated", plus one "Missing" and one En=-1 no-data row.
    fyn_items = [
        {
            "Id": fx.HEAT_DEVICE,
            "SD": "2026-11-03T00:00:00Z",
            "ED": "2026-11-03T01:00:00Z",
            "En": 0.018,
            "Vol": 0.25,
            "Fl": 0.25,
            "TI": 70.0,
            "TO": 31.0,
            "CD": 39.0,
            "MQ": "Calculated",
        },
        {
            "Id": fx.HEAT_DEVICE,
            "SD": "2026-11-03T01:00:00Z",
            "ED": "2026-11-03T02:00:00Z",
            "En": 0.018,
            "Vol": 0.25,
            "Fl": 0.25,
            "TI": 70.0,
            "TO": 31.0,
            "CD": 39.0,
            "MQ": "Missing",
        },
        {
            "Id": fx.HEAT_DEVICE,
            "SD": "2026-11-03T02:00:00Z",
            "ED": "2026-11-03T03:00:00Z",
            "En": -1,
            "Vol": -1,
            "TI": -1,
            "TO": -1,
            "MQ": "Calculated",
        },
    ]
    p = parse_heat_items(fyn_items, unit_hint="gj")
    assert len(p.intervals) == 1
    assert p.intervals[0]["kwh"] == pytest.approx(5.0)
    assert p.intervals[0]["m3"] == 0.25
    assert p.intervals[0]["t_fwd"] == 70.0 and p.intervals[0]["t_ret"] == 31.0
    assert "quality_fallback" in p.assumptions
    assert p.skipped == {"not_measured": 1, "no_data": 1}
    assert p.quality_seen == {"Calculated": 2, "Missing": 1}

    # Case 2: Empty MQ="" is accepted directly without triggering quality_fallback.
    empty_mq = [dict(fyn_items[0], MQ="")]
    p_empty = parse_heat_items(empty_mq, unit_hint="gj")
    assert len(p_empty.intervals) == 1
    assert "quality_fallback" not in p_empty.assumptions
    assert p_empty.quality_seen == {"(empty)": 1}

    # Case 3: Mixed "Measured" and "Estimated" keeps only "Measured".
    mixed = [dict(fyn_items[0], MQ="Measured"), dict(fyn_items[0], SD="2026-11-03T01:00:00Z", MQ="Estimated")]
    p_mixed = parse_heat_items(mixed, unit_hint="gj")
    assert len(p_mixed.intervals) == 1
    assert "quality_fallback" not in p_mixed.assumptions
    assert p_mixed.skipped == {"not_measured": 1}
    assert p_mixed.quality_seen == {"Estimated": 1, "Measured": 1}


@pytest.mark.asyncio
async def test_diagnostics_include_quality_seen_without_pii() -> None:
    from kmd_easy_energy.diagnostics import async_get_config_entry_diagnostics

    fyn_items = [
        {
            "Id": fx.HEAT_DEVICE,
            "SD": "2026-11-03T00:00:00Z",
            "ED": "2026-11-03T01:00:00Z",
            "En": 0.018,
            "Vol": 0.25,
            "TI": 70.0,
            "TO": 31.0,
            "MQ": "Calculated",
        }
    ]
    state = _mapped(fyn_items, unit="gj")
    entry = SimpleNamespace(
        entry_id="e1",
        title="Fjernvarme Fyn",
        unique_id="wattson:x",
        domain="kmd_easy_energy",
        version=1,
        data=dict(W_ENTRY, wattson_device_id=fx.HEAT_DEVICE),
        options={},
    )
    hass = MagicMock()
    hass.data = {"kmd_easy_energy": {"e1": SimpleNamespace(data=state)}}
    out = await async_get_config_entry_diagnostics(hass, entry)
    w = out["coordinator"]["wattson"]
    assert w["quality_seen"] == {"Calculated": 1}
    assert "quality_fallback" in w["assumptions"]
    assert fx.HEAT_DEVICE not in json.dumps(out, default=str)


# ---------------------------------------------------------------- mapping
def _mapped(items=None, unit="kWh", state=None):
    parsed = parse_heat_items(items if items is not None else fx.heat_items(3), unit_hint=unit)
    with patch("kmd_easy_energy.wattson_mapping.datetime") as dt_mock:
        dt_mock.now.return_value = datetime(2026, 11, 6, 9, 0, tzinfo=timezone.utc)
        dt_mock.fromisoformat = datetime.fromisoformat
        dt_mock.side_effect = lambda *a, **k: datetime(*a, **k)
        return apply_wattson_data(state if state is not None else {}, parsed, TODAY, {"endpoint": "x"})


def test_mapping_hourly_daily_temps_and_detection() -> None:
    s = _mapped()
    # 3 complete local days (3, 4, 5 Nov), 24 h × 2 kWh each
    assert s["daily_kwh_history"] == {"2026-11-03": 48.0, "2026-11-04": 48.0, "2026-11-05": 48.0}
    assert s["daily"]["total"] == 144 and s["daily_m3"]["total"] == pytest.approx(3.6)
    assert s["monthly"]["2026"]["Nov"] == 144
    assert len(s["hourly_kwh"]) == 72 and s["daily_stat_kwh"] == []
    assert s["hourly"]["kwh"] == [2.0] * 24 and s["hourly"]["days_averaged"] == 3
    # Return temperature per local hour for the card's "Retur °C" line
    # (fixture: 30 °C on odd UTC hours = even CET hours, else 34 °C).
    assert s["hourly"]["ret_temp"] == [30.0 if h % 2 == 0 else 34.0 for h in range(24)]
    assert s["data_granularity"] == "hourly" and s["has_direct_temp"] is True
    assert s["return_temp"]["monthly_2026"]["Nov"] == 32.0
    assert s["latest_reading"]["temp_return"] == 32.0
    assert s["wattson"]["detected"] == [
        "cooling",
        "daily",
        "forward_temp",
        "hourly",
        "monthly",
        "temperatures",
        "volume",
    ]
    assert [u["Name"] for u in s["available_units"]] == ["kWh", "m3", "°C"]
    assert s["wattson"]["endpoint"] == "x" and s["wattson"]["energy_unit"] == "kWh"
    caps = effective_capabilities("wattson", s, reminder_enabled=False, auto_sync_enabled=True)
    assert {"cooling", "forward_temp", "hourly", "daily", "monthly", "temperatures", "volume", "auto_sync"} <= set(caps)
    assert not set(caps) & {"mitid", "billing", "forecast", "reminder"}


def test_mapping_only_energy_known_hides_temps_and_volume() -> None:
    s = _mapped(fx.heat_items(3, vol=None, ft=None, rt=None))
    assert s["wattson"]["detected"] == ["daily", "hourly", "monthly"]
    assert [u["Name"] for u in s["available_units"]] == ["kWh"]
    caps = effective_capabilities("wattson", s)
    assert "temperatures" not in caps and "forward_temp" not in caps and "cooling" not in caps and "volume" not in caps and "hourly" in caps
    assert s["hourly_temp"] == [] and s["has_direct_temp"] is False
    assert "ret_temp" not in s["hourly"]


def test_mapping_incomplete_day_and_today_excluded_and_merge_is_idempotent() -> None:
    items = fx.heat_items(3)[5:]  # first local day incomplete
    s = _mapped(items)
    assert "2026-11-03" not in s["daily_kwh_history"]
    again = _mapped(items, state=s)
    assert again["daily_kwh_history"] == s["daily_kwh_history"]
    assert len(again["hourly_kwh"]) == len(s["hourly_kwh"])


def test_mapping_daily_interval_data_has_no_hourly() -> None:
    items = [
        {"sd": f"2026-11-0{d}T23:00:00Z", "ed": f"2026-11-0{d + 1}T23:00:00Z", "en": 40.0, "mq": "Measured"}
        for d in (2, 3, 4)
    ]
    s = _mapped(items)
    assert s["daily_kwh_history"]["2026-11-04"] == 40.0
    assert s["hourly_kwh"] == [] and s["hourly"] == {} and s["data_granularity"] == "daily"
    assert "hourly" not in s["wattson"]["detected"]
    assert s["daily_stat_kwh"]  # Energy statistics from daily rows


def test_statistics_import_uses_hourly_rows() -> None:
    from kmd_easy_energy.statistics import import_hourly_statistics

    s = _mapped(fx.heat_items(1, end=datetime(2026, 11, 5, 23, tzinfo=timezone.utc)))
    hass = MagicMock()
    hass.config.components = {"recorder"}
    entry = SimpleNamespace(entry_id="e1", title="Aalborg Forsyning")
    with patch("homeassistant.components.recorder.statistics.async_add_external_statistics") as add:
        res = import_hourly_statistics(hass, entry, s)
    assert res == {"energy": 24, "volume": 24, "cost": 0}
    rows = list(add.call_args_list[0].args[2])
    assert rows[-1]["sum"] == 48.0


def test_entity_capabilities_wait_for_detection() -> None:
    before = entity_capabilities("wattson", None)
    assert {"daily", "monthly", "cost", "auto_sync"} <= before
    assert not before & {"hourly", "temperatures", "volume", "mitid", "billing"}
    after = entity_capabilities("wattson", ["daily", "hourly", "monthly", "volume"])
    assert "volume" in after and "hourly" in after and "temperatures" not in after
    assert entity_capabilities("kmd", None) == entity_capabilities("kmd", [])  # static backends


# ---------------------------------------------------------------- coordinator
from test_coordinator import FakeStore, make_coordinator  # noqa: E402

W_ENTRY = {
    "backend": "wattson",
    "utility": "Aalborg Forsyning",
    "utility_id": "aalborg-forsyning",
    "portal_url": "https://aalborgforsyning.dk/services/forbrug/watts-on/",
    "wattson_refresh_token": fx.REFRESH_1,
    "wattson_user_id": fx.USER_ID,
}


def _w_coord(tmp_path, store=None, **extra):
    coord, hass, entry, store = make_coordinator(tmp_path, store=store, **{**W_ENTRY, **extra})
    coord.backend = "wattson"
    coord.async_set_updated_data = MagicMock()
    coord._async_update_weather = AsyncMock()

    def update_entry(e, data=None, **kw):
        if data is not None:
            e.data = data

    hass.config_entries.async_update_entry = MagicMock(side_effect=update_entry)
    return coord, hass, entry, store


@pytest.mark.asyncio
async def test_wattson_sync_rotates_token_detects_device_and_saves(tmp_path: Path) -> None:
    coord, hass, entry, store = _w_coord(tmp_path, FakeStore({}))
    session = fx.FakeSession()
    with patch("kmd_easy_energy.coordinator.async_get_clientsession", return_value=session), patch(
        "kmd_easy_energy.coordinator.copenhagen_today", return_value=TODAY
    ):
        await coord.async_sync_wattson()
    # Rotated refresh token persisted in the config entry; device remembered.
    assert entry.data["wattson_refresh_token"] == fx.REFRESH_2
    assert entry.data["wattson_refresh_expires_at"]
    assert entry.data["wattson_device_id"] == fx.HEAT_DEVICE
    saved = store.data
    assert saved["daily_kwh_history"] and saved["last_sync"]
    assert saved["backend"] == "wattson" and saved["data_source"] == "Watts On"
    assert saved["wattson"]["endpoint"] == HEAT_ENDPOINT_CANDIDATES[0]
    dumped = json.dumps(saved, default=str)
    for secret in (fx.REFRESH_1, fx.REFRESH_2, fx.ACCESS, "Testvej", "12345678"):
        assert secret not in dumped
    # First sync asked from 1 January.
    heat_call = [c for c in session.calls if "consumption" in c["url"]][0]
    assert heat_call["params"]["newerThan"].startswith(f"{datetime.now().year - 1}-12-31T") or heat_call[
        "params"
    ]["newerThan"].startswith(f"{datetime.now().year}-01-01T")
    # New capabilities detected -> one reload so the entities get created.
    hass.config_entries.async_schedule_reload.assert_called_once_with("entry-1")
    coord.data = saved  # what async_set_updated_data does
    assert {"temperatures", "volume", "hourly"} <= set(coord.backend_capabilities)


@pytest.mark.asyncio
async def test_wattson_second_sync_is_incremental_and_skips_discovery(tmp_path: Path) -> None:
    first = _mapped()
    first["wattson"]["device"] = {"kind": "heat", "type": "DistrictHeating", "unit": "kWh"}
    first["wattson"]["endpoint"] = HEAT_ENDPOINT_CANDIDATES[0]
    coord, hass, entry, store = _w_coord(tmp_path, FakeStore(first), wattson_device_id=fx.HEAT_DEVICE)
    session = fx.FakeSession()
    with patch("kmd_easy_energy.coordinator.async_get_clientsession", return_value=session), patch(
        "kmd_easy_energy.coordinator.copenhagen_today", return_value=TODAY
    ):
        await coord.async_sync_wattson()
    urls = [c["url"] for c in session.calls]
    assert not any("locations" in u or "users/api" in u for u in urls)  # no rediscovery
    heat = [c for c in session.calls if "consumption" in c["url"]]
    assert len(heat) == 1  # known endpoint, no probing
    assert heat[0]["params"]["newerThan"] < "2026-11-04"  # two days before newest stored hour
    assert store.data["wattson"]["requests_last_sync"] == 3  # token + consumption + once-daily utilisations check
    # Aalborg forward curve (70 °C -> 35 °C) adds expected_return capability once, then subsequent
    # automatic hourly syncs the same day skip /utilisations (2 requests, no reload).
    hass.config_entries.async_schedule_reload.reset_mock()
    session2 = fx.FakeSession()
    with patch("kmd_easy_energy.coordinator.async_get_clientsession", return_value=session2), patch(
        "kmd_easy_energy.coordinator.copenhagen_today", return_value=TODAY
    ):
        await coord.async_sync_wattson(automatic=True)
    assert store.data["wattson"]["requests_last_sync"] == 2  # token + one data call
    hass.config_entries.async_schedule_reload.assert_not_called()


@pytest.mark.asyncio
async def test_wattson_auth_error_keeps_cache_and_starts_no_reauth(tmp_path: Path) -> None:
    from kmd_easy_energy.coordinator import KMDLoginError

    coord, hass, entry, store = _w_coord(tmp_path, FakeStore({"annual": {"2026": 7}}))
    session = fx.FakeSession({"oauth2/v2.0/token": (400, {})})
    with patch("kmd_easy_energy.coordinator.async_get_clientsession", return_value=session):
        with pytest.raises(KMDLoginError) as err:
            await coord.async_sync_wattson()
    assert "Genkonfigurer" in str(err.value)
    assert store.saved == [] and coord.last_sync is None
    entry.async_start_reauth.assert_not_called()


@pytest.mark.asyncio
async def test_wattson_no_heat_meter_and_missing_endpoint_are_friendly(tmp_path: Path) -> None:
    coord, _, _, store = _w_coord(tmp_path, FakeStore({}))
    detail = {"devices": [{"deviceId": "w", "utilityType": "Water"}]}
    with patch(
        "kmd_easy_energy.coordinator.async_get_clientsession",
        return_value=fx.FakeSession({"/locations/loc-1": detail}),
    ):
        with pytest.raises(RuntimeError, match="Ingen varmemåler"):
            await coord.async_sync_wattson()
    coord2, _, _, _ = _w_coord(tmp_path, FakeStore({}))
    with patch(
        "kmd_easy_energy.coordinator.async_get_clientsession",
        return_value=fx.FakeSession({
            f"dk/heating/api/v1/devices/{fx.HEAT_DEVICE}/consumption/recent": (404, {}),
            f"dk/heating/api/consumptions/{fx.HEAT_DEVICE}": (404, {}),
        }),
    ):
        with pytest.raises(RuntimeError, match="README"):
            await coord2.async_sync_wattson()
    assert store.saved == []


def test_wattson_defaults_and_mitid_flags(tmp_path: Path) -> None:
    coord, _, _, _ = _w_coord(tmp_path)
    assert coord.uses_mitid is False and coord.auto_sync_enabled is True
    assert coord.sync_reminder_enabled is False and coord.data_source == "Watts On"
    kmd, _, _, _ = make_coordinator(tmp_path)
    assert kmd.uses_mitid is True


@pytest.mark.asyncio
async def test_wattson_sync_respects_selected_unclassified_device_id(tmp_path: Path) -> None:
    device_id = "unclassified-dev-1"
    coord, _, _, store = _w_coord(tmp_path, FakeStore({}), wattson_device_id=device_id)
    detail = {"devices": [{"deviceId": device_id, "utilityType": "Unknown1", "unit": "kWh"}]}
    session = fx.FakeSession(
        {
            "/locations/loc-1": detail,
            f"dk/heating/api/v1/devices/{device_id}/consumption/recent": fx.heat_items(3),
        }
    )
    with patch("kmd_easy_energy.coordinator.async_get_clientsession", return_value=session), patch(
        "kmd_easy_energy.coordinator.copenhagen_today", return_value=TODAY
    ):
        await coord.async_sync_wattson()
    assert store.data["wattson"]["device"]["type"] == "Unknown1"
    assert store.data["daily_kwh_history"]


def test_wattson_fresh_setup_schedules_fast_initial_sync(tmp_path: Path) -> None:
    coord, _, _, _ = _w_coord(tmp_path)
    with patch("kmd_easy_energy.coordinator.async_track_time_change"), patch(
        "kmd_easy_energy.coordinator.async_call_later"
    ) as later:
        unsub = coord.async_start_auto_sync()
        assert later.call_count == 1
        assert later.call_args.args[1] == 10
        unsub()
    coord.last_sync = datetime.now(timezone.utc) - timedelta(hours=30)
    with patch("kmd_easy_energy.coordinator.async_track_time_change"), patch(
        "kmd_easy_energy.coordinator.async_call_later"
    ) as later:
        unsub = coord.async_start_auto_sync()
        assert later.call_count == 1
        assert later.call_args.args[1] == 120
        unsub()


@pytest.mark.asyncio
async def test_start_sync_runs_wattson_not_mitid(tmp_path: Path) -> None:
    coord, hass, _, _ = _w_coord(tmp_path)
    coord.async_sync_wattson = AsyncMock()
    coord._push_sync_ui = MagicMock()
    await coord._async_run_backend_sync()
    coord.async_sync_wattson.assert_awaited_once()
    assert coord._push_sync_ui.call_args_list[0].args == ("fetching_data", "Henter data fra Watts On…")
    with patch("kmd_easy_energy.coordinator.KMDMitIDAuthenticator") as mitid:
        await coord.async_start_mitid_sync()
    mitid.assert_not_called()
    hass.async_create_task.call_args.args[0].close()


def test_sensors_follow_detected_capabilities(tmp_path: Path) -> None:
    from kmd_easy_energy.sensor import sensors_for

    coord, _, entry, _ = _w_coord(tmp_path)
    names = {type(s).__name__ for s in sensors_for(coord, entry)}
    assert "KMDVolumeSensor" not in names and "KMDReturnTempSensor" not in names
    assert "KMDBalanceSensor" not in names and "KMDEnergySensor" in names
    coord.data = {"wattson": {"detected": ["daily", "monthly", "volume", "temperatures"]}}
    names = {type(s).__name__ for s in sensors_for(coord, entry)}
    assert {"KMDVolumeSensor", "KMDReturnTempSensor"} <= names and "KMDBalanceSensor" not in names


def test_parse_heat_utilisations_cph_midpoint_dedup_and_bounds() -> None:
    raw = [
        # Summer CEST (22:00Z -> 22:00Z) -> 2026-07-15 local day
        {"SD": "2026-07-14T22:00:00Z", "ED": "2026-07-15T22:00:00Z", "AIT": 60.0, "AOT": 35.0, "AEOT": 45.0, "V": 25.0, "S": 0.1},
        # Winter CET (23:00Z -> 23:00Z) -> 2026-11-04 local day; later duplicate overwrites earlier
        {"SD": "2026-11-03T23:00:00Z", "ED": "2026-11-04T23:00:00Z", "AIT": 63.0, "AOT": 31.0, "AEOT": 42.0, "V": 32.0},
        {"SD": "2026-11-03T23:00:00Z", "ED": "2026-11-04T23:00:00Z", "AIT": 64.1, "AOT": 31.7, "AEOT": 40.9, "V": 32.09, "S": 0.28},
        # Out-of-range / zeros -> skipped completely
        {"SD": "2026-11-04T23:00:00Z", "ED": "2026-11-05T23:00:00Z", "AIT": 0, "AOT": -1, "AEOT": 0, "V": 250},
        # Missing SD -> skipped
        {"AIT": 65.0, "AOT": 32.0},
    ]
    parsed = parse_heat_utilisations(raw)
    assert [r["date"] for r in parsed] == ["2026-07-15", "2026-11-04"]
    assert parsed[0] == {
        "date": "2026-07-15",
        "temp_forward": 60.0,
        "temp_return": 35.0,
        "temp_expected_return": 45.0,
        "cooling": 25.0,
    }
    assert parsed[1] == {
        "date": "2026-11-04",
        "temp_forward": 64.1,
        "temp_return": 31.7,
        "temp_expected_return": 40.9,
        "cooling": 32.09,
    }


@pytest.mark.asyncio
async def test_async_heat_utilisations_endpoint_and_params() -> None:
    sample = [{"SD": "2026-11-03T23:00:00Z", "ED": "2026-11-04T23:00:00Z", "AIT": 64.1, "AOT": 31.7, "AEOT": 40.9, "V": 32.09}]
    session = fx.FakeSession({f"dk/heating/api/v1/devices/{fx.HEAT_DEVICE}/utilisations": sample})
    client = WattsOnClient(session, fx.REFRESH_1)
    rows = await client.async_heat_utilisations(fx.HEAT_DEVICE, datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert len(rows) == 1
    call = [c for c in session.calls if "utilisations" in c["url"]][0]
    assert call["url"].endswith(f"/heating/api/v1/devices/{fx.HEAT_DEVICE}/utilisations")
    assert call["params"] == {"fromDate": "2026-01-01T00:00:00Z"}


def test_apply_wattson_data_energy_vs_volume_weighting() -> None:
    # Two complete local days (2026-11-04 and 2026-11-05) with equal m³ but 5:1 kWh ratio
    items = []
    for day_start, en_hr, vol_hr, tr_hr in (
        (datetime(2026, 11, 3, 23, 0, tzinfo=timezone.utc), 10.0, 0.1, 30.0),
        (datetime(2026, 11, 4, 23, 0, tzinfo=timezone.utc), 2.0, 0.1, 42.0),
    ):
        for h in range(24):
            sd = day_start + timedelta(hours=h)
            items.append({
                "SD": sd.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "ED": (sd + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "En": en_hr,
                "Vol": vol_hr,
                "TI": 65.0,
                "TO": tr_hr,
                "MQ": "measured",
            })
    parsed = parse_heat_items(items, unit_hint="kWh")
    st_vol = apply_wattson_data({}, parsed, TODAY, temp_weight_by="volume")
    st_kwh = apply_wattson_data({}, parsed, TODAY, temp_weight_by="energy")
    # Volume weighted: equal m³ -> (30 + 42) / 2 = 36.0 °C
    assert st_vol["return_temp"]["annual"]["2026"] == 36.0
    # Energy weighted: (30*240 + 42*48) / 288 = 32.0 °C
    assert st_kwh["return_temp"]["annual"]["2026"] == 32.0


def _hillerod_zero_temp_items() -> list[dict]:
    """2 complete local days (Nov 4 & Nov 5) with MWh energy, m³, and TI/TO/CD = 0."""
    items = []
    # Nov 4: 240 kWh (0.010 MWh/h) with 2.4 m³; Nov 5: 48 kWh (0.002 MWh/h) with 2.4 m³
    for day_start, mwh_hr in (
        (datetime(2026, 11, 3, 23, 0, tzinfo=timezone.utc), 0.010),
        (datetime(2026, 11, 4, 23, 0, tzinfo=timezone.utc), 0.002),
    ):
        for h in range(24):
            sd = day_start + timedelta(hours=h)
            items.append({
                "SD": sd.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "ED": (sd + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "En": mwh_hr,
                "Vol": 0.1,
                "Fl": 0,
                "TI": 0,
                "TO": 0,
                "CD": 0,
                "MQ": "measured",
            })
    return items


@pytest.mark.asyncio
async def test_hillerod_wattson_sync_fetches_utilisations_and_energy_weights(tmp_path: Path) -> None:
    from kmd_easy_energy.diagnostics import async_get_config_entry_diagnostics

    util_rows = [
        {"SD": "2026-11-03T23:00:00Z", "ED": "2026-11-04T23:00:00Z", "AIT": 65.0, "AOT": 30.0, "AEOT": 40.0, "V": 35.0, "S": 0.25},
        {"SD": "2026-11-04T23:00:00Z", "ED": "2026-11-05T23:00:00Z", "AIT": 59.0, "AOT": 42.0, "AEOT": 46.0, "V": 17.0, "S": 0.30},
    ]
    detail = {
        "id": "loc-1",
        "devices": [{"deviceId": fx.HEAT_DEVICE, "utilityType": "DistrictHeating", "unit": "MWh"}],
    }
    session = fx.FakeSession({
        "/locations/loc-1": detail,
        f"dk/heating/api/v1/devices/{fx.HEAT_DEVICE}/consumption/recent": _hillerod_zero_temp_items(),
        f"dk/heating/api/v1/devices/{fx.HEAT_DEVICE}/utilisations": util_rows,
    })
    coord, hass, entry, store = _w_coord(
        tmp_path,
        FakeStore({}),
        utility="Hillerød Forsyning",
        utility_id="hillerod-forsyning",
        portal_url="https://hfors.dk/selvbetjening/se-forbrug-regninger/watts-on-din-forbrugsapp-til-vand-varme",
    )
    with patch("kmd_easy_energy.coordinator.async_get_clientsession", return_value=session), patch(
        "kmd_easy_energy.coordinator.copenhagen_today", return_value=TODAY
    ):
        await coord.async_sync_wattson()

    saved = store.data
    assert saved["daily_forward_temp"] == {"2026-11-04": 65.0, "2026-11-05": 59.0}
    assert saved["daily_return_temp"] == {"2026-11-04": 30.0, "2026-11-05": 42.0}
    assert saved["daily_expected_return_temp"] == {"2026-11-04": 40.0, "2026-11-05": 46.0}
    assert saved["daily_cooling"] == {"2026-11-04": 35.0, "2026-11-05": 17.0}
    # Energy-weighted (240 kWh vs 48 kWh -> 5:1):
    # return = (30*240 + 42*48)/288 = 32.0; expected = (40*240 + 46*48)/288 = 41.0
    assert saved["return_temp"]["annual"]["2026"] == 32.0
    assert saved["return_temp"]["expected_annual"]["2026"] == 41.0
    assert saved["expected_return_auto"] is True
    assert saved["bonus_temp"] == 0.0
    assert saved["penalty_temp"] == 41.0
    assert saved["motivation_status"] == "neutral"  # 32.0 <= 41.0, no bonus
    assert saved["motivation_dkk_per_kwh"] == 0.0
    assert {"temperatures", "forward_temp", "expected_return", "cooling"} <= set(saved["wattson"]["detected"])
    assert {"Name": "°C"} in saved["available_units"]
    assert saved["wattson"]["utilisations_days"] == 2
    assert saved["wattson"]["utilisations_status"] == "ok"
    hass.config_entries.async_schedule_reload.assert_called_once_with("entry-1")

    # Also verify penalty branch when energy-weighted return exceeds AEOT
    session_pen = fx.FakeSession({
        "/locations/loc-1": detail,
        f"dk/heating/api/v1/devices/{fx.HEAT_DEVICE}/consumption/recent": _hillerod_zero_temp_items(),
        f"dk/heating/api/v1/devices/{fx.HEAT_DEVICE}/utilisations": [
            {"SD": "2026-11-03T23:00:00Z", "ED": "2026-11-04T23:00:00Z", "AIT": 65.0, "AOT": 43.0, "AEOT": 40.0, "V": 22.0},
            {"SD": "2026-11-04T23:00:00Z", "ED": "2026-11-05T23:00:00Z", "AIT": 59.0, "AOT": 43.0, "AEOT": 46.0, "V": 16.0},
        ],
    })
    with patch("kmd_easy_energy.coordinator.async_get_clientsession", return_value=session_pen), patch(
        "kmd_easy_energy.coordinator.copenhagen_today", return_value=TODAY
    ):
        await coord.async_sync_wattson()
    assert store.data["motivation_status"] == "penalty"  # 43.0 > 41.0
    assert store.data["motivation_dkk_per_kwh"] == round(0.67 * 0.01 * 2.0, 5)

    # Diagnostics expose non-PII utilisations metadata
    entry.domain = "kmd_easy_energy"
    entry.version = 1
    coord.data = store.data
    hass.data = {"kmd_easy_energy": {entry.entry_id: coord}}
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["coordinator"]["wattson"]["utilisations_days"] == 2
    assert diag["coordinator"]["wattson"]["utilisations_status"] == "ok"


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "expected_label"), [(404, "not_found"), (500, "error")])
async def test_wattson_utilisations_soft_failure_on_404_and_500(
    tmp_path: Path, status: int, expected_label: str
) -> None:
    detail = {
        "id": "loc-1",
        "devices": [{"deviceId": fx.HEAT_DEVICE, "utilityType": "DistrictHeating", "unit": "MWh"}],
    }
    session = fx.FakeSession({
        "/locations/loc-1": detail,
        f"dk/heating/api/v1/devices/{fx.HEAT_DEVICE}/consumption/recent": _hillerod_zero_temp_items(),
        f"dk/heating/api/v1/devices/{fx.HEAT_DEVICE}/utilisations": (status, {}),
    })
    coord, _, _, store = _w_coord(
        tmp_path,
        FakeStore({}),
        utility="Hillerød Forsyning",
        utility_id="hillerod-forsyning",
        portal_url="https://hfors.dk/selvbetjening/se-forbrug-regninger/watts-on-din-forbrugsapp-til-vand-varme",
    )
    with patch("kmd_easy_energy.coordinator.async_get_clientsession", return_value=session), patch(
        "kmd_easy_energy.coordinator.copenhagen_today", return_value=TODAY
    ):
        await coord.async_sync_wattson()

    assert store.data["daily_kwh_history"]
    assert store.data["wattson"]["utilisations_days"] == 0
    assert store.data["wattson"]["utilisations_status"] == expected_label


# ---------------------------------------------------------------- config flow
AAL = {
    "id": "aalborg-forsyning",
    "name": "Aalborg Forsyning",
    "city": "Aalborg",
    "portal_url": "https://aalborgforsyning.dk/services/forbrug/watts-on/",
    "status": "confirmed",
    "backend": "wattson",
    "latitude": 57.048,
    "longitude": 9.921,
}


def _flow(utility: dict | None = None):
    from kmd_easy_energy.config_flow import KMDEasyEnergyConfigFlow

    flow = KMDEasyEnergyConfigFlow()
    flow.hass = MagicMock()
    flow.context = {"source": "user"}
    flow._selected_utility = dict(utility or AAL)
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    flow.async_create_entry = MagicMock(side_effect=lambda **kw: {"type": "create_entry", **kw})
    flow.async_show_form = MagicMock(side_effect=lambda **kw: {"type": "form", **kw})
    flow.async_update_reload_and_abort = MagicMock(side_effect=lambda e, **kw: {"type": "abort", **kw})
    return flow


@pytest.mark.asyncio
async def test_flow_wattson_shows_login_link_and_no_password_field() -> None:
    flow = _flow()
    form = await flow.async_step_wattson()
    fields = [str(k) for k in form["data_schema"].schema]
    assert fields == ["wattson_redirect_url", "wattson_refresh_token"]
    assert not any("password" in f or "mitid" in f for f in fields)
    url = form["description_placeholders"]["auth_url"]
    assert url.startswith("https://wattsenergyassistant.b2clogin.com/") and "code_challenge=" in url
    # Same link while the user is still on the page.
    assert (await flow.async_step_wattson())["description_placeholders"]["auth_url"] == url


@pytest.mark.asyncio
async def test_flow_wattson_pasted_redirect_creates_entry() -> None:
    flow = _flow()
    form = await flow.async_step_wattson()
    state = parse_qs(urlparse(form["description_placeholders"]["auth_url"]).query)["state"][0]
    session = fx.FakeSession({"oauth2/v2.0/token": fx.token_body(fx.REFRESH_1)})
    with patch("kmd_easy_energy.config_flow.async_get_clientsession", return_value=session):
        res = await flow.async_step_wattson(
            {"wattson_redirect_url": f"msauth://com.seasnve.watts/x?code=c0de&state={state}"}
        )
    assert res["type"] == "create_entry"
    data = res["data"]
    assert data["backend"] == "wattson" and data["wattson_refresh_token"] == fx.REFRESH_1
    assert data["wattson_device_id"] == fx.HEAT_DEVICE and data["wattson_user_id"] == fx.USER_ID
    assert data["wattson_refresh_expires_at"]
    assert not any("password" in k or "mitid" in k for k in data)
    assert res["options"] == {
        "auto_sync": True,
        "auto_sync_hour": 6,
        "auto_sync_interval_hours": 1,
        "sync_reminder": False,
        "wattson_energy_unit": "auto",
    }
    uid = flow.async_set_unique_id.await_args.args[0]
    assert uid.startswith("wattson:") and fx.USER_ID not in uid
    exchange = [c for c in session.calls if c["method"] == "POST"][0]["data"]
    assert exchange["code"] == "c0de" and exchange["grant_type"] == "authorization_code"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("user_input", "routes", "error"),
    [
        ({}, {}, "wattson_missing"),
        ({"wattson_redirect_url": "msauth://x?state=zzz"}, {}, "wattson_no_code"),
        ({"wattson_redirect_url": "msauth://x?code=a&state=WRONG"}, {}, "wattson_state_mismatch"),
        ({"wattson_redirect_url": "msauth://x?error=access_denied"}, {}, "wattson_login_cancelled"),
        ({"wattson_redirect_url": "msauth://x?code=a"}, {"oauth2/v2.0/token": (400, {})}, "wattson_code_rejected"),
        ({"wattson_refresh_token": "bad"}, {"oauth2/v2.0/token": (400, {})}, "wattson_token_rejected"),
        ({"wattson_refresh_token": "t"}, {"users/api/v3/User": (500, {})}, "wattson_cannot_connect"),
        (
            {"wattson_refresh_token": "t"},
            {"/locations/loc-1": {"devices": [{"deviceId": "w", "utilityType": "Water"}]}},
            "wattson_no_heat_meter",
        ),
    ],
)
async def test_flow_wattson_errors(user_input, routes, error) -> None:
    flow = _flow()
    await flow.async_step_wattson()
    with patch("kmd_easy_energy.config_flow.async_get_clientsession", return_value=fx.FakeSession(routes)):
        res = await flow.async_step_wattson(user_input)
    assert res["type"] == "form" and res["errors"]["base"] == error


@pytest.mark.asyncio
async def test_flow_wattson_new_link_after_failed_code_exchange() -> None:
    flow = _flow()
    first = (await flow.async_step_wattson())["description_placeholders"]["auth_url"]
    with patch(
        "kmd_easy_energy.config_flow.async_get_clientsession",
        return_value=fx.FakeSession({"oauth2/v2.0/token": (400, {})}),
    ):
        res = await flow.async_step_wattson({"wattson_redirect_url": "msauth://x?code=a"})
    assert res["description_placeholders"]["auth_url"] != first


@pytest.mark.asyncio
async def test_flow_wattson_accepts_prior_state_across_reopened_dialogs() -> None:
    from kmd_easy_energy.config_flow import _WATTS_PKCE_DATA_KEY
    from kmd_easy_energy.const import DOMAIN

    hass = SimpleNamespace(data={})
    flow1 = _flow()
    flow1.hass = hass
    form1 = await flow1.async_step_wattson()
    url1 = form1["description_placeholders"]["auth_url"]
    state1 = parse_qs(urlparse(url1).query)["state"][0]
    challenge1 = parse_qs(urlparse(url1).query)["code_challenge"][0]

    # User closes/reopens dialog (or switches device) -> new flow instance on same hass
    flow2 = _flow()
    flow2.hass = hass
    form2 = await flow2.async_step_wattson()
    state2 = parse_qs(urlparse(form2["description_placeholders"]["auth_url"]).query)["state"][0]
    assert state2 != state1

    session = fx.FakeSession({"oauth2/v2.0/token": fx.token_body(fx.REFRESH_1)})
    with patch("kmd_easy_energy.config_flow.async_get_clientsession", return_value=session):
        res = await flow2.async_step_wattson(
            {"wattson_redirect_url": f"msauth://com.seasnve.watts/x?code=c0de&state={state1}"}
        )
    assert res["type"] == "create_entry"
    exchange = [c for c in session.calls if c["method"] == "POST"][0]["data"]
    expected_challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(exchange["code_verifier"].encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    assert expected_challenge == challenge1
    assert state1 not in hass.data[_WATTS_PKCE_DATA_KEY]["pending"]
    assert DOMAIN not in hass.data


@pytest.mark.asyncio
async def test_flow_wattson_same_tab_retry_and_replay_protection() -> None:
    hass = SimpleNamespace(data={})
    flow = _flow()
    flow.hass = hass
    form1 = await flow.async_step_wattson()
    state1 = parse_qs(urlparse(form1["description_placeholders"]["auth_url"]).query)["state"][0]

    # First submit fails token exchange (400) -> rotates form link, keeps state1 in cache
    fail_session = fx.FakeSession({"oauth2/v2.0/token": (400, {})})
    with patch("kmd_easy_energy.config_flow.async_get_clientsession", return_value=fail_session):
        res1 = await flow.async_step_wattson(
            {"wattson_redirect_url": f"msauth://com.seasnve.watts/x?code=bad1&state={state1}"}
        )
    assert res1["type"] == "form" and res1["errors"]["base"] == "wattson_code_rejected"
    state2 = parse_qs(urlparse(res1["description_placeholders"]["auth_url"]).query)["state"][0]
    assert state2 != state1

    # Resubmitting the exact same code is blocked immediately without hitting the token endpoint
    replay_session = fx.FakeSession({"oauth2/v2.0/token": fx.token_body(fx.REFRESH_1)})
    with patch("kmd_easy_energy.config_flow.async_get_clientsession", return_value=replay_session):
        res2 = await flow.async_step_wattson(
            {"wattson_redirect_url": f"msauth://com.seasnve.watts/x?code=bad1&state={state1}"}
        )
    assert res2["type"] == "form" and res2["errors"]["base"] == "wattson_code_rejected"
    assert replay_session.calls == []

    # Fresh code obtained in the already-open state1 tab still succeeds
    ok_session = fx.FakeSession({"oauth2/v2.0/token": fx.token_body(fx.REFRESH_1)})
    with patch("kmd_easy_energy.config_flow.async_get_clientsession", return_value=ok_session):
        res3 = await flow.async_step_wattson(
            {"wattson_redirect_url": f"msauth://com.seasnve.watts/x?code=fresh2&state={state1}"}
        )
    assert res3["type"] == "create_entry"


@pytest.mark.asyncio
async def test_flow_wattson_prunes_expired_pkce_state() -> None:
    from kmd_easy_energy.config_flow import _WATTS_PKCE_DATA_KEY, _WATTS_PKCE_TTL_SECONDS

    hass = SimpleNamespace(data={})
    flow = _flow()
    flow.hass = hass
    form1 = await flow.async_step_wattson()
    state1 = parse_qs(urlparse(form1["description_placeholders"]["auth_url"]).query)["state"][0]

    hass.data[_WATTS_PKCE_DATA_KEY]["pending"][state1]["created_at"] -= _WATTS_PKCE_TTL_SECONDS + 1.0
    with patch("kmd_easy_energy.config_flow.async_get_clientsession", return_value=fx.FakeSession()):
        res = await flow.async_step_wattson(
            {"wattson_redirect_url": f"msauth://com.seasnve.watts/x?code=c0de&state={state1}"}
        )
    assert res["type"] == "form" and res["errors"]["base"] == "wattson_state_mismatch"


@pytest.mark.asyncio
async def test_flow_wattson_unrecognised_devices_offer_picker() -> None:
    flow = _flow()
    await flow.async_step_wattson()
    detail = {
        "devices": [
            {"deviceId": "d1", "utilityType": "Unknown1", "unit": "MWh"},
            {"deviceId": "d2", "utilityType": "Water"},
        ]
    }
    with patch(
        "kmd_easy_energy.config_flow.async_get_clientsession",
        return_value=fx.FakeSession({"/locations/loc-1": detail}),
    ):
        res = await flow.async_step_wattson({"wattson_refresh_token": "t"})
    assert res["step_id"] == "wattson_device"
    opts = res["data_schema"].schema["wattson_device_id"].config["options"]
    assert [o["value"] for o in opts] == ["d1"]
    res = await flow.async_step_wattson_device({"wattson_device_id": "d1"})
    assert res["data"]["wattson_device_id"] == "d1"


@pytest.mark.asyncio
async def test_reconfigure_wattson_updates_token_and_rejects_other_account() -> None:
    from kmd_easy_energy.config_flow import wattson_unique_id

    flow = _flow()
    entry = SimpleNamespace(data=dict(W_ENTRY), title="Aalborg Forsyning", unique_id=wattson_unique_id(fx.USER_ID))
    flow._get_reconfigure_entry = MagicMock(return_value=entry)
    with patch("kmd_easy_energy.config_flow.async_get_clientsession", return_value=fx.FakeSession()):
        res = await flow.async_step_reconfigure_wattson({"wattson_refresh_token": "t"})
    assert res["type"] == "abort" and res["data_updates"]["wattson_refresh_token"] == fx.REFRESH_2
    entry.unique_id = wattson_unique_id("someone-else")
    with patch("kmd_easy_energy.config_flow.async_get_clientsession", return_value=fx.FakeSession()):
        res = await flow.async_step_reconfigure_wattson({"wattson_refresh_token": "t"})
    assert res["errors"]["base"] == "wattson_wrong_account"


# ---------------------------------------------------------------- docs / privacy
def test_utilities_json_wattson_entries_and_status() -> None:
    from kmd_easy_energy.config_flow import _format_utility_label

    data = json.loads((ROOT / "custom_components/kmd_easy_energy/utilities.json").read_text())
    by_id = {u["id"]: u for u in data["utilities"]}
    wattson_ids = {
        "aalborg-forsyning",
        "forsyning-helsingor",
        "fjernvarme-fyn",
        "hillerod-forsyning",
    }
    required = (
        "id",
        "name",
        "city",
        "portal_url",
        "status",
        "tier",
        "auth_method",
        "backend",
        "latitude",
        "longitude",
        "notes",
    )
    for uid in wattson_ids:
        u = by_id[uid]
        assert set(required) <= set(u)
        assert u["backend"] == "wattson"
        assert isinstance(u["latitude"], (int, float)) and isinstance(u["longitude"], (int, float))
        assert u["portal_url"].startswith("https://")
        assert "Watts On" in u["auth_method"]
    for uid in ("aalborg-forsyning", "fjernvarme-fyn", "hillerod-forsyning"):
        u = by_id[uid]
        assert u["status"] == "confirmed"
        assert u["tier"] == "confirmed"
        label = _format_utility_label(u)
        assert label.startswith("✅") and "Watts On" in label and "bekræftet" in label
    for uid in wattson_ids - {"aalborg-forsyning", "fjernvarme-fyn", "hillerod-forsyning"}:
        u = by_id[uid]
        assert u["status"] == "pending_test"
        assert u["tier"] == "verified_portal"
        label = _format_utility_label(u)
        assert label.startswith("🧪") and "Watts On" in label and "afventer" in label
    names = " ".join(u["name"].lower() for u in data["utilities"])
    ids = " ".join(by_id)
    assert "novafos" not in names and "novafos" not in ids
    assert "hornbæk" not in names and "hornbaek" not in ids




def test_translations_cover_wattson() -> None:
    for rel in ("strings.json", "translations/en.json", "translations/da.json"):
        data = json.loads((ROOT / "custom_components/kmd_easy_energy" / rel).read_text())
        steps = data["config"]["step"]
        for step in ("wattson", "wattson_device", "reconfigure_wattson"):
            assert step in steps
        assert "{auth_url}" in steps["wattson"]["description"]
        assert {"wattson_redirect_url", "wattson_refresh_token"} <= set(steps["wattson"]["data"])
        errs = set(data["config"]["error"])
        assert {"wattson_no_code", "wattson_code_rejected", "wattson_no_heat_meter", "wattson_wrong_account"} <= errs
        assert {"wattson_energy_unit", "wattson_endpoint"} <= set(data["options"]["step"]["init"]["data"])
        for text in json.dumps(data["options"]).split('"'):
            assert "{device_id}" not in text  # braces would be HA placeholders
    da = json.loads((ROOT / "custom_components/kmd_easy_energy/translations/da.json").read_text())
    assert "Eksperimentel" in da["config"]["step"]["wattson"]["description"]
    assert "{status_badge}" in da["config"]["step"]["wattson"]["description"]
    assert "{status_badge}" in da["config"]["step"]["reconfigure_wattson"]["description"]
    assert "Aalborg Forsyning" in da["config"]["step"]["wattson"]["description"]
    assert "msauth://" in da["config"]["step"]["wattson"]["description"]
    assert "Copy value" in da["config"]["step"]["wattson"]["description"]
    assert "NS_ERROR_UNKNOWN" in da["config"]["step"]["wattson"]["description"]
    assert "Copy value" in da["config"]["error"]["wattson_no_code"]
    assert "..." in da["config"]["error"]["wattson_no_code"]
    assert "data_description" in da["config"]["step"]["reconfigure_wattson"]
    assert "Aalborg Forsyning-varmemåler" not in da["config"]["error"]["wattson_no_heat_meter"]


@pytest.mark.asyncio
async def test_flow_wattson_routes_msauth_url_pasted_in_refresh_token_field() -> None:
    flow = _flow()
    form = await flow.async_step_wattson()
    state = parse_qs(urlparse(form["description_placeholders"]["auth_url"]).query)["state"][0]
    session = fx.FakeSession({"oauth2/v2.0/token": fx.token_body(fx.REFRESH_1)})
    with patch("kmd_easy_energy.config_flow.async_get_clientsession", return_value=session):
        res = await flow.async_step_wattson(
            {"wattson_refresh_token": f"msauth://com.seasnve.watts/x?code=c0de&state={state}"}
        )
    assert res["type"] == "create_entry"
    assert res["data"]["wattson_refresh_token"] == fx.REFRESH_1


@pytest.mark.asyncio
async def test_flow_wattson_ascii_ellipsis_returns_wattson_no_code() -> None:
    flow = _flow()
    form = await flow.async_step_wattson()
    state = parse_qs(urlparse(form["description_placeholders"]["auth_url"]).query)["state"][0]
    with patch("kmd_easy_energy.config_flow.async_get_clientsession", return_value=fx.FakeSession()):
        res = await flow.async_step_wattson(
            {"wattson_redirect_url": f"msauth://com.seasnve.watts/x?code=abc...xyz&state={state}"}
        )
    assert res["type"] == "form" and res["errors"]["base"] == "wattson_no_code"


@pytest.mark.asyncio
async def test_diagnostics_redact_watts_token_and_ids() -> None:
    from kmd_easy_energy.diagnostics import async_get_config_entry_diagnostics

    entry = SimpleNamespace(
        entry_id="e1", title="Aalborg", unique_id="wattson:x", domain="kmd_easy_energy",
        version=1, data=dict(W_ENTRY, wattson_device_id=fx.HEAT_DEVICE), options={},
    )
    coord = SimpleNamespace(data=_mapped())
    hass = MagicMock()
    hass.data = {"kmd_easy_energy": {"e1": coord}}
    out = await async_get_config_entry_diagnostics(hass, entry)
    dumped = json.dumps(out, default=str)
    for secret in (fx.REFRESH_1, fx.USER_ID, fx.HEAT_DEVICE):
        assert secret not in dumped
    w = out["coordinator"]["wattson"]
    assert w["endpoint"] == "x" and "en" in w["keys_seen"] and w["energy_unit"] == "kWh"


def test_notice_license_and_header() -> None:
    notice = (ROOT / "NOTICE").read_text()
    assert "TheRealBatBro/Home-Assistant-Novafos-V2" in notice
    assert "Copyright (c) 2026 TheRealBatBro" in notice and "Permission is hereby granted" in notice
    lic = (ROOT / "custom_components/kmd_easy_energy/api/LICENSE-novafos-v2-MIT.txt").read_text()
    assert "Copyright (c) 2026 TheRealBatBro" in lic and "MIT License" in lic
    header = (ROOT / "custom_components/kmd_easy_energy/api/wattson_client.py").read_text()[:2500]
    assert "TheRealBatBro/Home-Assistant-Novafos-V2" in header and "MIT" in header
    assert "Changes were made" in header


def test_no_token_logging_in_wattson_code() -> None:
    for rel in ("api/wattson_client.py", "wattson_mapping.py"):
        text = (ROOT / "custom_components/kmd_easy_energy" / rel).read_text()
        assert "_LOGGER" not in text and "print(" not in text


@pytest.mark.asyncio
async def test_aalborg_wattson_sync_fetches_utilisations_and_matches_watts_app(tmp_path: Path) -> None:
    """Aalborg meter with biased top-of-hour TI/TO (43.9 °C night spot) uses /utilisations (69/36/35)."""
    from kmd_easy_energy.sensor import (
        KMDCoolingSensor,
        KMDExpectedReturnTempSensor,
        KMDForwardTempSensor,
        KMDReturnTempSensor,
    )

    items = fx.heat_items(2, ft=72.5, rt=40.1)
    # Simulate an idle early-morning spot hour at 43.9 °C on today's partial fetch
    items.append(
        {
            "sd": "2026-11-06T02:00:00Z",
            "ed": "2026-11-06T03:00:00Z",
            "en": 1.0,
            "vol": 0.01,
            "ft": 71.0,
            "rt": 43.9,
            "mq": "Measured",
        }
    )
    # V=1.0 simulates a non-ΔT utilisationValue (+1 °C above expected) to verify our ΔT guard -> 33.0 °C
    util_rows = [
        {"SD": "2026-11-03T23:00:00Z", "ED": "2026-11-04T23:00:00Z", "AIT": 69.0, "AOT": 36.0, "AEOT": 35.0, "V": 1.0},
        {"SD": "2026-11-04T23:00:00Z", "ED": "2026-11-05T23:00:00Z", "AIT": 69.0, "AOT": 36.0, "AEOT": 35.0, "V": 1.0},
    ]
    session = fx.FakeSession(
        {
            f"dk/heating/api/v1/devices/{fx.HEAT_DEVICE}/consumption/recent": items,
            f"dk/heating/api/v1/devices/{fx.HEAT_DEVICE}/utilisations": util_rows,
        }
    )
    coord, _, entry, store = _w_coord(tmp_path, FakeStore({}))
    with patch("kmd_easy_energy.coordinator.async_get_clientsession", return_value=session), patch(
        "kmd_easy_energy.coordinator.copenhagen_today", return_value=TODAY
    ):
        await coord.async_sync_wattson()

    coord.data = store.data
    assert store.data["wattson"]["utilisations_status"] == "ok"
    assert store.data["wattson"]["utilisations_days"] == 2
    assert store.data["return_temp"]["annual"]["2026"] == 36.0
    assert store.data["return_temp"]["forward_annual"]["2026"] == 69.0
    assert store.data["return_temp"]["expected_annual"]["2026"] == 35.0
    assert store.data["bonus_temp"] == 35.0
    assert store.data["penalty_temp"] == 35.0
    assert store.data["cooling"]["latest"] == 33.0
    assert store.data["cost_estimate"]["current_return_temp"] == 36.0

    ret_sensor = KMDReturnTempSensor(coord, entry)
    fwd_sensor = KMDForwardTempSensor(coord, entry)
    exp_sensor = KMDExpectedReturnTempSensor(coord, entry)
    cool_sensor = KMDCoolingSensor(coord, entry)
    assert ret_sensor.native_value == 36.0
    assert ret_sensor.extra_state_attributes["latest_hourly_temp"] == 43.9
    assert fwd_sensor.native_value == 69.0
    assert exp_sensor.native_value == 35.0
    assert cool_sensor.native_value == 33.0


def test_wattson_intraday_partial_today_and_volume_sensor_current_month() -> None:
    """Today's partial hours update MTD/YTD kWh & m³, and KMDVolumeSensor only counts current month."""
    from kmd_easy_energy.sensor import KMDEnergySensor, KMDOverviewSensor, KMDVolumeSensor

    # 2 full days in October (48 h × 0.1 m³ = 4.8 m³), 2 full days in November (4, 5 Nov = 4.8 m³, 96 kWh),
    # plus 9 hours of today (6 Nov 00:00–09:00 CET = 18 kWh, 0.9 m³).
    oct_items = fx.heat_items(2, end=datetime(2026, 10, 31, 23, 0, tzinfo=timezone.utc), en=2.0, vol=0.1)
    nov_complete = fx.heat_items(2, end=datetime(2026, 11, 5, 23, 0, tzinfo=timezone.utc), en=2.0, vol=0.1)
    nov_today = fx.heat_items(1, end=datetime(2026, 11, 6, 8, 0, tzinfo=timezone.utc), en=2.0, vol=0.1)[-9:]
    jan_anchor = fx.heat_items(1, end=datetime(2026, 1, 2, 23, 0, tzinfo=timezone.utc), en=2.0, vol=0.1)

    parsed = parse_heat_items(jan_anchor + oct_items + nov_complete + nov_today, unit_hint="kWh")
    with patch("kmd_easy_energy.wattson_mapping.datetime") as dt_mock:
        dt_mock.now.return_value = datetime(2026, 11, 6, 10, 15, tzinfo=timezone.utc)
        dt_mock.fromisoformat = datetime.fromisoformat
        dt_mock.side_effect = lambda *a, **k: datetime(*a, **k)
        state = apply_wattson_data({}, parsed, TODAY, {"endpoint": "x"})

    # Complete days (4 & 5 Nov) = 96 kWh + partial today (6 Nov, 9 h) = 18 kWh -> 114 kWh MTD
    assert state["daily"]["days"] == {"4": 48, "5": 48, "6": 18}
    assert state["daily"]["total"] == 114
    assert state["daily"]["gennemsnit"] == 48.0  # complete days only
    assert state["daily"]["latest_date"] == "2026-11-06"
    assert state["daily"]["latest_complete"] is False
    assert state["monthly"]["2026"]["Nov"] == 114
    assert state["annual"]["2026"] == 48 + 96 + 114  # Jan (48) + Oct (96) + Nov MTD (114)
    assert state["latest_reading"]["date"] == "2026-11-05"
    assert state["latest_reading"]["kwh"] == 48.0
    # Volume sensor reports November MTD (4.8 + 0.9 = 5.7 m³), NOT Jan+Oct+Nov (12.9 m³)
    assert state["daily_m3"]["total"] == pytest.approx(5.7)
    coord = SimpleNamespace(data=state, last_sync=None, sync_reminder=lambda: {})
    entry = SimpleNamespace(entry_id="e1", title="Aalborg Forsyning")
    assert KMDVolumeSensor(coord, entry).native_value == pytest.approx(5.7)
    assert KMDEnergySensor(coord, entry).native_value == 114
    with patch("kmd_easy_energy.sensor.copenhagen_today", return_value=TODAY):
        assert KMDOverviewSensor(coord, entry).native_value == 258


@pytest.mark.asyncio
async def test_wattson_hourly_auto_sync_schedule_and_options_flow(tmp_path: Path) -> None:
    from kmd_easy_energy.config_flow import KMDEasyEnergyOptionsFlow
    from kmd_easy_energy.tariff import load_utilities, resolve_tariff

    coord, _, entry, _ = _w_coord(tmp_path)
    assert coord.auto_sync_interval_hours == 1
    with patch("kmd_easy_energy.coordinator.async_track_time_change") as track, patch(
        "kmd_easy_energy.coordinator.async_call_later"
    ) as later:
        coord.last_sync = datetime.now(timezone.utc) - timedelta(hours=2)
        unsub = coord.async_start_auto_sync()
        assert track.call_args.kwargs["hour"] == list(range(24))
        assert track.call_args.kwargs["minute"] == 17
        # 2 hours > 85-minute stale threshold for 1h interval -> schedules catch-up sync
        assert later.call_count == 1 and later.call_args.args[1] == 120
        unsub()

    entry.options = {"auto_sync": True, "auto_sync_hour": 6, "auto_sync_interval_hours": 3}
    with patch("kmd_easy_energy.coordinator.async_track_time_change") as track, patch(
        "kmd_easy_energy.coordinator.async_call_later"
    ):
        unsub = coord.async_start_auto_sync()
        assert track.call_args.kwargs["hour"] == [0, 3, 6, 9, 12, 15, 18, 21]
        unsub()

    opt_flow = KMDEasyEnergyOptionsFlow()
    opt_flow.hass = MagicMock()
    opt_flow.hass.services.async_services.return_value = {"notify": {}}
    with patch.object(KMDEasyEnergyOptionsFlow, "config_entry", new=entry, create=True):
        form = await opt_flow.async_step_init()
        assert "auto_sync_interval_hours" in [str(k) for k in form["data_schema"].schema]
        saved_opt = await opt_flow.async_step_init(
            {"portal_url": entry.data["portal_url"], "auto_sync_interval_hours": "2"}
        )
    assert saved_opt["data"]["auto_sync_interval_hours"] == 2

    # Aalborg Bilag 2 forward-temperature curve for 2026 and 2027
    utils = load_utilities()
    t26 = resolve_tariff(entry, today=date(2026, 12, 13), utilities=utils, forward_temp=69.6)
    t27 = resolve_tariff(entry, today=date(2027, 1, 15), utilities=utils, forward_temp=66.0)
    assert t26.bonus_temp == 35.0 and t26.penalty_temp == 35.0
    assert t27.bonus_temp == 36.0 and t27.penalty_temp == 36.0 and t27.price_dkk_per_kwh == 0.95625

    # Selector translations exist in strings.json, da.json and en.json for all interval options
    for rel in ("strings.json", "translations/da.json", "translations/en.json"):
        tr = json.loads((ROOT / "custom_components/kmd_easy_energy" / rel).read_text(encoding="utf-8"))
        opts = tr["selector"]["auto_sync_interval_hours"]["options"]
        assert set(opts) == {"1", "2", "3", "6", "12", "24"}


@pytest.mark.asyncio
async def test_hillerod_upgrade_without_wattson_utilisations_backfills_365_days(tmp_path: Path) -> None:
    """Existing Hillerød cache (daily_return_temp present, no wattson_utilisations) must backfill 365 days."""
    pre_upgrade_cache = {
        "wattson": {
            "endpoint": HEAT_ENDPOINT_CANDIDATES[0],
            "device": {"kind": "heat", "type": "DistrictHeating", "unit": "MWh"},
        },
        "daily_return_temp": {"2026-02-10": 31.0, "2026-11-05": 42.0},
        "daily_kwh_history": {"2026-02-10": 100.0, "2026-11-05": 100.0},
    }
    util_rows = [
        {"SD": "2026-02-09T23:00:00Z", "ED": "2026-02-10T23:00:00Z", "AIT": 68.0, "AOT": 31.0, "AEOT": 40.0, "V": 37.0},
        {"SD": "2026-11-04T23:00:00Z", "ED": "2026-11-05T23:00:00Z", "AIT": 60.0, "AOT": 42.0, "AEOT": 46.0, "V": 18.0},
    ]
    session = fx.FakeSession({
        f"dk/heating/api/v1/devices/{fx.HEAT_DEVICE}/consumption/recent": _hillerod_zero_temp_items(),
        f"dk/heating/api/v1/devices/{fx.HEAT_DEVICE}/utilisations": util_rows,
    })
    coord, _, _, store = _w_coord(
        tmp_path,
        FakeStore(pre_upgrade_cache),
        utility="Hillerød Forsyning",
        utility_id="hillerod-forsyning",
        portal_url="https://hfors.dk/selvbetjening/se-forbrug-regninger/watts-on-din-forbrugsapp-til-vand-varme",
        wattson_device_id=fx.HEAT_DEVICE,
    )
    with patch("kmd_easy_energy.coordinator.async_get_clientsession", return_value=session), patch(
        "kmd_easy_energy.coordinator.copenhagen_today", return_value=TODAY
    ):
        await coord.async_sync_wattson()

    util_calls = [c for c in session.calls if "utilisations" in c["url"]]
    assert len(util_calls) == 1
    # Must request full 365-day backfill (~2025-11), NOT just 14 days from 2026-11-05
    assert util_calls[0]["params"]["fromDate"] < "2026-01-01"
    assert set(store.data["wattson_utilisations"]) == {"2026-02-10", "2026-11-05"}


def test_wattson_volume_sensor_month_rollover_no_spike() -> None:
    """On the 1st of a new month before new m³ hours arrive, KMDVolumeSensor returns None (not 400-day sum)."""
    from kmd_easy_energy.sensor import KMDVolumeSensor

    nov_items = fx.heat_items(2, end=datetime(2026, 11, 30, 23, 0, tzinfo=timezone.utc), en=2.0, vol=0.1)
    parsed = parse_heat_items(nov_items, unit_hint="kWh")
    dec1 = date(2026, 12, 1)
    with patch("kmd_easy_energy.wattson_mapping.datetime") as dt_mock:
        dt_mock.now.return_value = datetime(2026, 12, 1, 0, 17, tzinfo=timezone.utc)
        dt_mock.fromisoformat = datetime.fromisoformat
        dt_mock.side_effect = lambda *a, **k: datetime(*a, **k)
        state = apply_wattson_data({}, parsed, dec1, {"endpoint": "x"})

    assert state["daily_m3"]["month"] == "December 2026"
    assert state["daily_m3"]["total"] is None
    assert len(state["hourly_m3"]) == 48
    coord = SimpleNamespace(data=state, last_sync=None, sync_reminder=lambda: {})
    entry = SimpleNamespace(entry_id="e1", title="Aalborg Forsyning")
    assert KMDVolumeSensor(coord, entry).native_value is None




def test_wattson_varmt_vand_num_heuristic_and_dst_fallback_regressions() -> None:
    from kmd_easy_energy.api.wattson_client import _num
    from kmd_easy_energy.wattson_mapping import _hourly_profile

    # "varmt vand" / "fjernvarmevand" must classify as water, not heat
    assert classify_device({"utilityType": "Varmt vand"}) == "water"
    assert classify_device({"utilityType": "Fjernvarmevand"}) == "water"
    assert classify_device({"utilityType": "Fjernvarme"}) == "heat"

    # _num handles Danish thousands and rejects inf/bool
    assert _num("1.234,56") == 1234.56
    assert _num(float("inf")) is None
    assert _num(True) is None

    # Conservative MWh heuristic keeps low summer standby (0.03 kWh/h) as kWh
    standby = parse_heat_items(fx.heat_items(1, en=0.03), unit_hint="")
    assert standby.energy_unit == "kWh"
    assert standby.intervals[0]["kwh"] == 0.03

    # DST autumn fall-back day (2026-10-25 has two 02:00 hours): hour=2 must average, not double!
    store: dict[str, list] = {}
    for h in range(24):
        if h < 2:
            store[f"2026-10-25T{h:02d}:00:00+02:00"] = [1.0, None, None, 32.0, 1.0]
        elif h == 2:
            store["2026-10-25T02:00:00+02:00"] = [2.0, None, None, 30.0, 1.0]
            store["2026-10-25T02:00:00+01:00"] = [4.0, None, None, 34.0, 1.0]
        else:
            store[f"2026-10-25T{h:02d}:00:00+01:00"] = [1.0, None, None, 32.0, 1.0]
    prof = _hourly_profile(store, date(2026, 10, 26))
    assert prof["kwh"][2] == 3.0  # mean(2.0, 4.0), NOT 6.0!
    assert prof["ret_temp"][2] == 32.0  # mean(30.0, 34.0)


@pytest.mark.asyncio
async def test_wattson_client_retries_429_with_retry_after() -> None:
    from kmd_easy_energy.api.http_resilience import RetryPolicy

    calls = {"n": 0}

    class _FakeResp:
        def __init__(self, status: int, body: dict, headers: dict | None = None):
            self.status = status
            self._body = body
            self.headers = headers or {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self, content_type=None):
            return self._body

    class _Sess:
        def get(self, url, **_kw):
            calls["n"] += 1
            if calls["n"] == 1:
                return _FakeResp(429, {}, headers={"Retry-After": "0"})
            return _FakeResp(200, {"id": "user-42"})

    client = WattsOnClient(
        _Sess(),
        "refresh-tok",
        access_token="acc-tok",
        access_expires_in=3600,
        retry_policy=RetryPolicy(max_attempts=3, base_delay=0.0, jitter=0.0),
    )
    assert await client.async_user_id() == "user-42"
    assert calls["n"] == 2
