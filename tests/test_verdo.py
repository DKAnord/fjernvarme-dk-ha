"""Tests for the Verdo Selvbetjening backend (MitID & Email+Password)."""

from __future__ import annotations

import base64
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from kmd_easy_energy.api.verdo_client import (
    DEFAULT_VERDO_URL,
    WATER_HEAT_CAPACITY_KWH_PER_M3_K,
    VerdoClient,
    VerdoError,
    VerdoLoginError,
    VerdoMitIDAuthenticator,
    normalize_verdo_url,
    parse_chart_response,
    parse_heat_contracts,
)
from kmd_easy_energy.config_flow import (
    KMDEasyEnergyConfigFlow,
    KMDEasyEnergyOptionsFlow,
    verdo_unique_id,
)
from kmd_easy_energy.const import (
    BACKEND_VERDO,
    CONF_AUTO_SYNC,
    CONF_AUTO_SYNC_HOUR,
    CONF_BACKEND,
    CONF_MITID_USERNAME,
    CONF_PORTAL_URL,
    CONF_SYNC_REMINDER,
    CONF_UTILITY,
    CONF_UTILITY_ID,
    CONF_VERDO_AUTH_METHOD,
    CONF_VERDO_CID,
    CONF_VERDO_CONTRACT,
    CONF_VERDO_PASSWORD,
    CONF_VERDO_USERNAME,
    VERDO_AUTH_MITID,
    VERDO_AUTH_PASSWORD,
)
from kmd_easy_energy.verdo_mapping import apply_verdo_data

CPH_TZ = ZoneInfo("Europe/Copenhagen")

PORTAL_URL = "https://selvbetjening.verdo.dk/"
DEMO_EMAIL = "demo.varme@example.invalid"
DEMO_PASS = "synthetic-verdo-pass-99"
DEMO_TOKEN = "00000000-0000-4000-8000-000000000042"
DEMO_CONTRACT = "88776655"
DEMO_CID = "900001_1"
DEMO_METER = "570000000000000001"
TODAY = date(2026, 12, 1)

RANDERS_UTILITY = {
    "id": "verdo-randers",
    "name": "Verdo Varme (Randers)",
    "city": "Randers",
    "portal_url": PORTAL_URL,
    "status": "pending_test",
    "backend": BACKEND_VERDO,
    "latitude": 56.461,
    "longitude": 10.036,
    "notes": "Demo Verdo notes",
}

HERNING_UTILITY = {
    "id": "verdo-herning",
    "name": "Verdo Varme (Herning)",
    "city": "Herning",
    "portal_url": PORTAL_URL,
    "status": "pending_test",
    "backend": BACKEND_VERDO,
    "latitude": 56.139,
    "longitude": 8.974,
    "notes": "Demo Verdo Herning notes",
}


class _FakeHttpResp:
    def __init__(self, url: str, body: str | dict | list = "", status_code: int = 200) -> None:
        self.url = url
        self.status_code = status_code
        self._body = body

    @property
    def text(self) -> str:
        if isinstance(self._body, str):
            return self._body
        return json.dumps(self._body)

    def json(self):
        if isinstance(self._body, str):
            return json.loads(self._body)
        return self._body

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeVerdoHttpSession:
    """Synchronous UrllibSession stub simulating FoxIDs/Nets/Tangora responses."""

    def __init__(self, handler) -> None:
        self.calls: list[dict] = []
        self._handler = handler

    def get(self, url: str, *, params=None, headers=None, timeout=None) -> _FakeHttpResp:  # noqa: ARG002
        call = {"method": "GET", "url": url, "params": dict(params or {}), "headers": dict(headers or {})}
        self.calls.append(call)
        return self._handler("GET", url, call)

    def post(self, url: str, *, data=None, headers=None, timeout=None) -> _FakeHttpResp:  # noqa: ARG002
        call = {"method": "POST", "url": url, "data": dict(data or {}) if isinstance(data, dict) else data, "headers": dict(headers or {})}
        self.calls.append(call)
        return self._handler("POST", url, call)


def _chart_payload(items: list[tuple[str, float]], unit: str = "kWh", nodata_code: int | None = None) -> dict:
    extra = {}
    if nodata_code is not None:
        extra["messages"] = [
            {"ident": "nodata", "message": json.dumps({"detail": {"code": nodata_code}})}
        ]
    return {
        "dynamic": [{"unit": unit, "extra": extra}],
        "items": [
            {"ident": ident, "values": [{"value": val}]}
            for ident, val in items
        ],
    }


def _cph_iso(day: date, hour: int = 0) -> str:
    return datetime(day.year, day.month, day.day, hour, tzinfo=CPH_TZ).strftime("%Y-%m-%dT%H:%M:%S")


# ------------------------------------------------------------------ normalization & parsers


def test_normalize_verdo_url_and_unique_id() -> None:
    assert normalize_verdo_url(None) == DEFAULT_VERDO_URL
    assert normalize_verdo_url("selvbetjening.verdo.dk/login") == "https://selvbetjening.verdo.dk/"
    uid = verdo_unique_id("verdo-randers", "Demo.User@Example.Invalid ")
    assert uid.startswith("verdo:verdo-randers:")
    assert "demo" not in uid.lower()
    assert uid == verdo_unique_id("verdo-randers", "demo.user@example.invalid")


def test_parse_heat_contracts_single_multi_and_inactive() -> None:
    payload = {
        "result": {
            "count": 3,
            "data": [
                {
                    "id": 900001,
                    "contractnumber": "88776655",
                    "types": "Vand, Varme",
                    "active": "1",
                    "address": "Eksempelvej 1; 8900 Randers",
                    "meter_ids_consumption": "570000000000000001",
                    "meter_infos": json.dumps(
                        {
                            "items": [
                                {"delivery_category": "water", "meter_ids": "111", "contract_number": "88776655"},
                                {
                                    "delivery_category": "heat",
                                    "meter_ids": "570000000000000001",
                                    "meter_type": "Kamstrup-Heat",
                                    "contract_number": "88776655",
                                },
                            ]
                        }
                    ),
                },
                {
                    "id": 900002,
                    "contractnumber": "77665544",
                    "types": "Varme",
                    "active": "1",
                    "address": "Eksempelvej 2, 7400 Herning",
                    "meter_ids_consumption": "570000000000000002",
                },
                {
                    "id": 900003,
                    "contractnumber": "66554433",
                    "types": "Varme",
                    "active": "0",
                    "address": "Tidligere Adresse 9",
                    "meter_ids_consumption": "570000000000000003",
                },
                {
                    "id": 900004,
                    "contractnumber": "55443322",
                    "types": "Vand",
                    "active": "1",
                    "address": "Kun Vandvej 4",
                },
            ],
        }
    }
    contracts = parse_heat_contracts(payload)
    # Inactive & water-only rows filtered out when active heat rows exist; sorted by contract
    assert [c["contract"] for c in contracts] == ["77665544", "88776655"]
    assert contracts[0]["cid"] == "900002"
    assert contracts[1]["cid"] == "900001_1"
    assert contracts[1]["meter_type"] == "Kamstrup-Heat"
    assert contracts[1]["address"] == "Eksempelvej 1, 8900 Randers"

    # Inactive-only fallback still returns heat contracts sorted active-first
    inactive_only = {
        "result": {
            "count": 1,
            "data": [{"id": 900005, "contractnumber": "11112222", "types": "Varme", "active": "0"}],
        }
    }
    assert parse_heat_contracts(inactive_only)[0]["cid"] == "900005"
    assert parse_heat_contracts({}) == []


def test_parse_chart_response_units_and_nodata() -> None:
    pts, unit, msgs = parse_chart_response(
        _chart_payload([("2026-11-01T00:00:00", 1.25), ("2026-11-02T00:00:00", 2.5)], unit="MWh")
    )
    assert unit == "MWh"
    assert msgs == []
    assert pts == [("2026-11-01T00:00:00", 1.25), ("2026-11-02T00:00:00", 2.5)]

    # Nodata + all-zero points returns empty point list while preserving messages
    pts_nd, unit_nd, msgs_nd = parse_chart_response(
        _chart_payload([("2026-01-01T00:00:00", 0.0)], unit="kWh", nodata_code=2)
    )
    assert pts_nd == []
    assert unit_nd == "kWh"
    assert msgs_nd and msgs_nd[0]["ident"] == "nodata"


# ------------------------------------------------------------------ VerdoClient.fetch


def test_verdo_client_fetch_direct_mwh_trims_lag_and_skips_cached_hours() -> None:
    def handler(method: str, url: str, call: dict) -> _FakeHttpResp:
        assert method == "GET"
        if "dr-usercontracts" in url:
            assert "filter=token$eq:" in url
            return _FakeHttpResp(
                url,
                {
                    "result": {
                        "count": 1,
                        "data": [
                            {
                                "id": 900001,
                                "contractnumber": DEMO_CONTRACT,
                                "types": "Vand, Varme",
                                "active": "1",
                                "meter_ids_consumption": DEMO_METER,
                            }
                        ],
                    }
                },
            )
        if url == f"{PORTAL_URL}mit-forbrug":
            return _FakeHttpResp(
                url,
                f'<html><head><meta name="me" content="{DEMO_TOKEN}"></head></html>',
            )
        p = call["params"]
        res = p["resolution"]
        measure = p["measure"]
        owner = p["ownerid"]
        if res == "year":
            if owner == "568":
                return _FakeHttpResp(url, _chart_payload([("2026-01-01T00:00:00", 34.2)], unit="°C"))
            if measure == "energy":
                return _FakeHttpResp(url, _chart_payload([("2026-01-01T00:00:00", 9.5)], unit="MWh"))
            return _FakeHttpResp(url, _chart_payload([("2026-01-01T00:00:00", 240.0)], unit="m3"))
        if res == "month":
            if owner == "568":
                return _FakeHttpResp(url, _chart_payload([("2026-11-01T00:00:00", 33.0)], unit="°C"))
            if measure == "energy":
                return _FakeHttpResp(url, _chart_payload([("2026-11-01T00:00:00", 1.2)], unit="MWh"))
            return _FakeHttpResp(url, _chart_payload([("2026-11-01T00:00:00", 30.0)], unit="m3"))
        if res == "week":
            # Only return rows for November 2026
            if p["inclusivefrom"].startswith("2026-10-31") or p["inclusivefrom"].startswith("2026-11-01"):
                # Nov 27 active, Nov 28 & 29 trailing zero unsettled lag days
                days = [
                    (_cph_iso(date(2026, 11, 26)), 0.040, 1.0, 32.0),
                    (_cph_iso(date(2026, 11, 27)), 0.050, 1.2, 34.0),
                    (_cph_iso(date(2026, 11, 28)), 0.0, 0.0, 0.0),
                    (_cph_iso(date(2026, 11, 29)), 0.0, 0.0, 0.0),
                ]
                if owner == "568":
                    return _FakeHttpResp(url, _chart_payload([(d, c) for d, _, _, c in days], unit="°C"))
                if measure == "energy":
                    return _FakeHttpResp(url, _chart_payload([(d, e) for d, e, _, _ in days], unit="MWh"))
                return _FakeHttpResp(url, _chart_payload([(d, v) for d, _, v, _ in days], unit="m3"))
            return _FakeHttpResp(url, _chart_payload([], unit="kWh", nodata_code=2))
        if res == "hour":
            day_base = date(2026, 11, 27)
            return _FakeHttpResp(
                url,
                _chart_payload([(_cph_iso(day_base, h), 0.002) for h in range(24)], unit="MWh"),
            )
        raise AssertionError(f"Unexpected call: {url} {p}")

    sess = FakeVerdoHttpSession(handler)
    client = VerdoClient(PORTAL_URL, session=sess, user_token=DEMO_TOKEN, contract=DEMO_CONTRACT, cid=DEMO_CID, retry_delay=0)
    fetched = client.fetch(TODAY, first_sync=False, cached_hourly_days={"2026-11-26"})

    assert fetched["energy_source"] == "direct"
    assert fetched["energy_unit"] == "MWh"
    assert fetched["cooling_unit"] == "°C"
    assert fetched["contract_meta"] == {"cid": DEMO_CID, "contract": DEMO_CONTRACT}
    urls = [c["url"] for c in sess.calls]
    contract_idx = next(i for i, u in enumerate(urls) if "dr-usercontracts" in u)
    select_idx = next(i for i, u in enumerate(urls) if u == f"{PORTAL_URL}mit-forbrug")
    first_chart_idx = next(i for i, u in enumerate(urls) if "listchartdata.ashx" in u)
    assert contract_idx < select_idx < first_chart_idx
    assert sess.calls[select_idx]["params"] == {
        "cid": DEMO_CID,
        "category": "heat",
        "measure": "energy",
        "contract": DEMO_CONTRACT,
        "unit": "kWh",
        "active": "1",
    }
    # Trailing zero unsettled days (Nov 28, Nov 29) trimmed off
    assert [r["date"] for r in fetched["daily_rows"]] == ["2026-11-26", "2026-11-27"]
    assert fetched["daily_rows"][0]["kwh"] == 40.0
    assert fetched["daily_rows"][1]["kwh"] == 50.0
    assert fetched["monthly_energy"][2026][11] == 1200.0
    assert fetched["annual_energy"]["2026"] == 9500
    # Cached day 2026-11-26 skipped -> only 24 hourly intervals for 2026-11-27
    assert len(fetched["hourly_intervals"]) == 24
    assert fetched["hourly_intervals"][0]["kwh"] == 2.0


def test_verdo_client_fetch_derives_energy_when_direct_energy_absent() -> None:
    def handler(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        if "dr-usercontracts" in url:
            return _FakeHttpResp(
                url,
                {"result": {"count": 1, "data": [{"id": 900002, "contractnumber": DEMO_CONTRACT, "types": "Varme", "active": "1"}]}},
            )
        if url == f"{PORTAL_URL}mit-forbrug":
            return _FakeHttpResp(
                url,
                f'<html><head><meta name="me" content="{DEMO_TOKEN}"></head></html>',
            )
        p = call["params"]
        res = p["resolution"]
        measure = p["measure"]
        owner = p["ownerid"]
        if measure == "energy":
            return _FakeHttpResp(url, _chart_payload([], unit="kWh", nodata_code=2))
        if res == "year":
            return _FakeHttpResp(
                url,
                _chart_payload([("2026-01-01T00:00:00", 30.0 if owner == "568" else 100.0)], unit="°C" if owner == "568" else "m3"),
            )
        if res == "month":
            return _FakeHttpResp(
                url,
                _chart_payload([("2026-11-01T00:00:00", 30.0 if owner == "568" else 20.0)], unit="°C" if owner == "568" else "m3"),
            )
        if res == "week":
            if p["inclusivefrom"].startswith("2026-10-31") or p["inclusivefrom"].startswith("2026-11-01"):
                return _FakeHttpResp(
                    url,
                    _chart_payload([(_cph_iso(date(2026, 11, 27)), 30.0 if owner == "568" else 1.5)], unit="°C" if owner == "568" else "m3"),
                )
            return _FakeHttpResp(url, _chart_payload([], unit="m3", nodata_code=2))
        if res == "hour":
            return _FakeHttpResp(
                url,
                _chart_payload([(_cph_iso(date(2026, 11, 27), h), 0.1) for h in range(24)], unit="m3"),
            )
        raise AssertionError(url)

    sess = FakeVerdoHttpSession(handler)
    client = VerdoClient(PORTAL_URL, session=sess, user_token=DEMO_TOKEN, retry_delay=0)
    fetched = client.fetch(TODAY, first_sync=False)

    assert fetched["energy_source"] == "derived_from_m3_and_cooling"
    expected_day = round(1.5 * 30.0 * WATER_HEAT_CAPACITY_KWH_PER_M3_K, 3)
    assert fetched["daily_rows"] == [{"date": "2026-11-27", "kwh": expected_day, "m3": 1.5}]
    assert fetched["annual_energy"]["2026"] == round(100.0 * 30.0 * WATER_HEAT_CAPACITY_KWH_PER_M3_K)
    assert len(fetched["hourly_intervals"]) == 24
    assert fetched["hourly_intervals"][0]["kwh"] == round(0.1 * 30.0 * WATER_HEAT_CAPACITY_KWH_PER_M3_K, 4)


# ------------------------------------------------------------------ Auth flows (MitID & FoxIDs Password)


def test_verdo_mitid_authenticator_full_oidc_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    aux_b64 = base64.b64encode(
        json.dumps(
            {
                "coreClient": {"checksum": base64.b64encode(b"\x01\x02\x03").decode()},
                "parameters": {"authenticationSessionId": "auth-sess-synthetic-1"},
            }
        ).encode()
    ).decode()
    groups_polled = {"count": 0}

    def handler(method: str, url: str, call: dict) -> _FakeHttpResp:
        if method == "GET" and "oidcid=1" in url:
            return _FakeHttpResp(
                url,
                '<meta http-equiv="refresh" content="0;url=https://id.verdo.com/authorize">',
            )
        if method == "GET" and "id.verdo.com/authorize" in url:
            return _FakeHttpResp(
                url,
                '<form method="get" action="https://netseidbroker.dk/op/connect/authorize">'
                '<input type="hidden" name="client_id" value="foxids">'
                "</form>",
            )
        if method == "GET" and "netseidbroker.dk/op/connect/authorize" in url:
            return _FakeHttpResp(
                "https://netseidbroker.mitid.dk/login",
                f'<input id="clientInfoAux" name="ClientInfo.Aux" value="{aux_b64}">'
                '<form id="loginForm" method="post" action="https://netseidbroker.mitid.dk/signin">'
                '<input type="hidden" name="__RequestVerificationToken" value="anti-xsrf-1">'
                '<input type="hidden" name="ReturnUrl" value="/op/connect/authorize/callback">'
                '<input type="hidden" name="AuthCode" value="">'
                "</form>",
            )
        if method == "POST" and "netseidbroker.mitid.dk/signin" in url:
            assert call["data"]["AuthCode"] == "mitid-auth-code-xyz"
            return _FakeHttpResp(
                "https://netseidbroker.dk/op/connect/authorize/callback",
                '<form method="post" action="https://id.verdo.com/signin-oidc">'
                '<input type="hidden" name="code" value="oidc-code-1">'
                '<input type="hidden" name="state" value="st-1">'
                "</form>",
            )
        if method == "POST" and "id.verdo.com/signin-oidc" in url:
            return _FakeHttpResp(
                f"{PORTAL_URL}mit-forbrug",
                f'<html><head><meta name="me" content="{DEMO_TOKEN}"><meta name="groups" value=""></head></html>',
            )
        if method == "GET" and url.endswith("/api/usergroups"):
            groups_polled["count"] += 1
            return _FakeHttpResp(url, {"groups": ["kunder"]})
        raise AssertionError(f"Unexpected HTTP call: {method} {url}")

    fake_bc = MagicMock()
    fake_bc.identify_as_user_and_get_available_authenticators.return_value = ["APP"]
    fake_bc.poll_app_authentication_status.return_value = {"status": "qr_ready"}
    fake_bc.get_current_qr_codes.return_value = ("frame1", "frame2")
    fake_bc.finalize_authentication_and_get_authorization_code.return_value = "mitid-auth-code-xyz"

    monkeypatch.setattr("kmd_easy_energy.api.verdo_client.BrowserClient", MagicMock(return_value=fake_bc))
    monkeypatch.setattr("kmd_easy_energy.api.verdo_client._qr_to_svg", lambda s: f"<svg>{s}</svg>")

    auth = VerdoMitIDAuthenticator(PORTAL_URL)
    auth.session = FakeVerdoHttpSession(handler)
    auth.start_session(PORTAL_URL, "synthetic-mitid-id")
    poll_res = auth.poll_once()
    assert poll_res["status"] == "qr_ready"
    assert poll_res["qr_frames"] == ["<svg>frame1</svg>", "<svg>frame2</svg>"]

    sess, tok = auth.finalize_and_get_session()
    assert sess is auth.session
    assert tok == DEMO_TOKEN
    assert groups_polled["count"] == 1


def test_verdo_client_login_password_success_and_wrong_password() -> None:
    def ok_handler(method: str, url: str, call: dict) -> _FakeHttpResp:
        if method == "GET" and "oidcid=2" in url:
            return _FakeHttpResp(
                "https://id.verdo.com/login/email",
                '<form method="post" action="https://id.verdo.com/login/email">'
                '<input type="hidden" name="__RequestVerificationToken" value="tok1">'
                '<input type="email" name="Email" value="">'
                "</form>",
            )
        if method == "POST" and "login/email" in url:
            assert call["data"]["Email"] == DEMO_EMAIL
            return _FakeHttpResp(
                "https://id.verdo.com/login/password",
                '<form method="post" action="https://id.verdo.com/login/password">'
                '<input type="hidden" name="__RequestVerificationToken" value="tok2">'
                '<input type="password" name="Password" value="">'
                "</form>",
            )
        if method == "POST" and "login/password" in url:
            if call["data"]["Password"] != DEMO_PASS:
                return _FakeHttpResp(
                    "https://id.verdo.com/login/password",
                    '<div class="error">Forkert adgangskode</div><form><input type="password" name="Password"></form>',
                )
            return _FakeHttpResp(
                "https://id.verdo.com/callback",
                f'<form method="post" action="{PORTAL_URL}signin-oidc">'
                '<input type="hidden" name="id_token" value="id-tok">'
                "</form>",
            )
        if method == "POST" and "signin-oidc" in url:
            return _FakeHttpResp(
                f"{PORTAL_URL}mit-forbrug",
                f'<html><head><meta name="me" content="{DEMO_TOKEN}"><meta name="groups" value="1"></head></html>',
            )
        raise AssertionError(f"Unexpected call: {method} {url}")

    ok_client = VerdoClient(PORTAL_URL, DEMO_EMAIL, DEMO_PASS, session=FakeVerdoHttpSession(ok_handler), retry_delay=0)
    assert ok_client.login_password() == DEMO_TOKEN
    ok_client.discard_credentials()
    assert ok_client.password == ""
    assert ok_client.user_token == ""

    bad_client = VerdoClient(PORTAL_URL, DEMO_EMAIL, "wrong-pw", session=FakeVerdoHttpSession(ok_handler), retry_delay=0)
    with pytest.raises(VerdoLoginError):
        bad_client.login_password()


# ------------------------------------------------------------------ Mapping (apply_verdo_data)


def test_apply_verdo_data_maps_consumption_cooling_hours_and_prior_year() -> None:
    state: dict = {}
    day_prev = date(2026, 11, 29)
    day_last = date(2026, 11, 30)
    fetched = {
        "contract_meta": {"cid": DEMO_CID, "contract": DEMO_CONTRACT},
        "daily_rows": [
            {"date": day_prev.isoformat(), "kwh": 40.0, "m3": 1.0},
            {"date": day_last.isoformat(), "kwh": 60.0, "m3": 2.0},
        ],
        "daily_cooling": {day_prev.isoformat(): 30.0, day_last.isoformat(): 36.0},
        "monthly_energy": {2025: {1: 1800.0, 11: 1100.0}, 2026: {10: 950.0, 11: 5000.0}},
        "annual_energy": {"2025": 11500, "2026": 99999},
        "monthly_cooling": {2025: {11: 31.5}},
        "annual_cooling": {"2025": 31.5},
        "hourly_intervals": [
            {"start": _cph_iso(day_last, h), "kwh": 2.5} for h in range(24)
        ],
        "energy_unit": "kWh",
        "energy_source": "direct",
        "cooling_unit": "°C",
        "requests": 14,
    }

    apply_verdo_data(state, fetched, TODAY, cooling_low_limit=25.0)

    # Prior year & non-daily months overlaid without overwriting daily-computed Nov 2026 (100 kWh);
    # partial-year daily history (< full year) falls back to annual_energy["2026"] (99999)
    assert state["monthly"]["2025"]["Jan"] == 1800
    assert state["monthly"]["2026"]["Okt"] == 950
    assert state["monthly"]["2026"]["Nov"] == 100
    assert state["annual"]["2025"] == 11500
    assert state["annual"]["2026"] == 99999

    # Cooling (ΔT) stays strictly separate from return_temp; m3-weighted (30*1 + 36*2)/3 = 34.0
    assert state["return_temp"] == {"annual": {}}
    assert state["cooling"]["latest"] == 36.0
    assert state["cooling"]["latest_date"] == "2026-11-30"
    assert state["cooling"]["annual"]["2026"] == 34.0
    assert state["cooling"]["annual"]["2025"] == 31.5
    assert state["cooling"]["low_limit"] == 25.0
    assert state["cooling"]["penalty_type"] == "cooling"

    # Hourly profile & Energy stats separation
    assert state["hourly_kwh"] == []
    assert len(state["verdo_hours"]) == 24
    assert len(state["hourly"]["kwh"]) == 24
    assert state["hourly"]["kwh"][0] == 2.5
    assert state["data_granularity"] == "hourly"
    assert state["has_direct_temp"] is False
    assert [u["Name"] for u in state["available_units"]] == ["kWh", "m3", "°C"]
    assert state["verdo"]["detected"] == ["cooling", "hourly", "volume"]


# ------------------------------------------------------------------ Config flow & Reconfigure & Options


def _flow(utility: dict | None = None) -> KMDEasyEnergyConfigFlow:
    flow = KMDEasyEnergyConfigFlow()
    flow.hass = MagicMock()
    flow.hass.services.async_services.return_value = {"notify": {}}
    flow.hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *a: fn(*a))
    flow.hass.config_entries.async_update_entry = MagicMock()
    flow.context = {"source": "user"}
    flow._selected_utility = dict(utility or RANDERS_UTILITY)
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    flow.async_create_entry = MagicMock(side_effect=lambda **kw: {"type": "create_entry", **kw})
    flow.async_show_form = MagicMock(side_effect=lambda **kw: {"type": "form", **kw})
    flow.async_update_reload_and_abort = MagicMock(side_effect=lambda e, **kw: {"type": "abort", **kw})
    return flow


@pytest.mark.asyncio
async def test_verdo_config_flow_mitid_and_password_single_multi() -> None:
    # 1) Verdo Randers MitID setup
    flow_m = _flow(RANDERS_UTILITY)
    step2 = await flow_m.async_step_verdo_auth_method()
    assert step2["type"] == "form" and step2["step_id"] == "verdo_auth_method"
    mitid_form = await flow_m.async_step_verdo_auth_method({CONF_VERDO_AUTH_METHOD: VERDO_AUTH_MITID})
    assert mitid_form["type"] == "form" and mitid_form["step_id"] == "verdo_mitid"

    res_m = await flow_m.async_step_verdo_mitid(
        {CONF_MITID_USERNAME: "mitid-demo-id", "location_name": "Randers"}
    )
    assert res_m["type"] == "create_entry"
    assert res_m["data"][CONF_BACKEND] == BACKEND_VERDO
    assert res_m["data"][CONF_VERDO_AUTH_METHOD] == VERDO_AUTH_MITID
    assert res_m["data"][CONF_UTILITY_ID] == "verdo-randers"
    assert CONF_VERDO_PASSWORD not in res_m["data"]

    # 2) Verdo Herning Email+Password single contract
    flow_p = _flow(HERNING_UTILITY)
    contracts_one = [{"cid": DEMO_CID, "contract": DEMO_CONTRACT, "active": True, "address": "Herning 1", "meter_id": DEMO_METER}]
    with patch("kmd_easy_energy.config_flow.async_validate_verdo_password", AsyncMock(return_value=contracts_one)):
        res_p = await flow_p.async_step_verdo_password(
            {CONF_VERDO_USERNAME: DEMO_EMAIL, CONF_VERDO_PASSWORD: DEMO_PASS}
        )
    assert res_p["type"] == "create_entry"
    assert res_p["data"][CONF_BACKEND] == BACKEND_VERDO
    assert res_p["data"][CONF_VERDO_AUTH_METHOD] == VERDO_AUTH_PASSWORD
    assert res_p["data"][CONF_VERDO_CID] == DEMO_CID
    assert res_p["data"][CONF_VERDO_CONTRACT] == DEMO_CONTRACT
    assert res_p["options"] == {CONF_AUTO_SYNC: True, CONF_AUTO_SYNC_HOUR: 6, CONF_SYNC_REMINDER: False}
    uid = flow_p.async_set_unique_id.await_args.args[0]
    assert uid == verdo_unique_id("verdo-herning", DEMO_EMAIL)
    assert DEMO_EMAIL.split("@")[0] not in uid

    # 3) Multi-contract account prompts verdo_contract picker
    flow_multi = _flow(HERNING_UTILITY)
    contracts_two = [
        {"cid": "900001_1", "contract": "88776655", "active": True, "address": "Adresse A", "meter_id": "m1"},
        {"cid": "900002", "contract": "77665544", "active": True, "address": "Adresse B", "meter_id": "m2"},
    ]
    with patch("kmd_easy_energy.config_flow.async_validate_verdo_password", AsyncMock(return_value=contracts_two)):
        pick = await flow_multi.async_step_verdo_password(
            {CONF_VERDO_USERNAME: DEMO_EMAIL, CONF_VERDO_PASSWORD: DEMO_PASS}
        )
    assert pick["type"] == "form" and pick["step_id"] == "verdo_contract"
    res_multi = await flow_multi.async_step_verdo_contract({CONF_VERDO_CID: "900002"})
    assert res_multi["type"] == "create_entry"
    assert res_multi["data"][CONF_VERDO_CID] == "900002"
    assert res_multi["data"][CONF_VERDO_CONTRACT] == "77665544"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (VerdoLoginError("x"), "verdo_invalid_auth"),
        (VerdoError("x"), "verdo_cannot_connect"),
        (RuntimeError("x"), "unknown"),
    ],
)
async def test_verdo_password_error_mapping(exc, expected) -> None:
    flow = _flow(RANDERS_UTILITY)
    with patch("kmd_easy_energy.config_flow.async_validate_verdo_password", AsyncMock(side_effect=exc)):
        res = await flow.async_step_verdo_password({CONF_VERDO_USERNAME: DEMO_EMAIL, CONF_VERDO_PASSWORD: DEMO_PASS})
    assert res["type"] == "form" and res["errors"]["base"] == expected

    with patch("kmd_easy_energy.config_flow.async_validate_verdo_password", AsyncMock(return_value=[])):
        res_empty = await flow.async_step_verdo_password({CONF_VERDO_USERNAME: DEMO_EMAIL, CONF_VERDO_PASSWORD: DEMO_PASS})
    assert res_empty["errors"]["base"] == "verdo_no_heat_contract"


@pytest.mark.asyncio
async def test_verdo_reconfigure_mode_switching_and_options_auto_sync() -> None:
    entry = SimpleNamespace(
        entry_id="e_vd",
        title="Verdo Varme (Randers)",
        data={
            CONF_BACKEND: BACKEND_VERDO,
            CONF_VERDO_AUTH_METHOD: VERDO_AUTH_PASSWORD,
            CONF_UTILITY: "Verdo Varme (Randers)",
            CONF_UTILITY_ID: "verdo-randers",
            CONF_PORTAL_URL: PORTAL_URL,
            CONF_VERDO_USERNAME: DEMO_EMAIL,
            CONF_VERDO_PASSWORD: DEMO_PASS,
            CONF_VERDO_CID: DEMO_CID,
            CONF_VERDO_CONTRACT: DEMO_CONTRACT,
        },
        options={CONF_AUTO_SYNC: True, CONF_AUTO_SYNC_HOUR: 6},
    )

    # OptionsFlow shows auto_sync in password mode
    opt_flow = KMDEasyEnergyOptionsFlow()
    opt_flow.hass = MagicMock()
    opt_flow.hass.services.async_services.return_value = {"notify": {}}
    with patch.object(KMDEasyEnergyOptionsFlow, "config_entry", new=entry, create=True):
        opt_pw = await opt_flow.async_step_init()
    pw_fields = [str(k) for k in opt_pw["data_schema"].schema]
    assert CONF_AUTO_SYNC in pw_fields and CONF_AUTO_SYNC_HOUR in pw_fields

    # Reconfigure keeps blank password when staying in password mode
    flow = _flow(RANDERS_UTILITY)
    flow._get_reconfigure_entry = MagicMock(return_value=entry)
    with patch(
        "kmd_easy_energy.config_flow.async_validate_verdo_password",
        AsyncMock(return_value=[{"cid": DEMO_CID, "contract": DEMO_CONTRACT}]),
    ):
        res_pw = await flow.async_step_reconfigure_verdo(
            {
                CONF_VERDO_AUTH_METHOD: VERDO_AUTH_PASSWORD,
                CONF_VERDO_USERNAME: "updated@example.invalid",
                CONF_VERDO_PASSWORD: "",
            }
        )
    assert res_pw["type"] == "abort"
    assert res_pw["data_updates"][CONF_VERDO_PASSWORD] == DEMO_PASS
    assert res_pw["data_updates"][CONF_VERDO_USERNAME] == "updated@example.invalid"

    # Reconfigure switching Password -> MitID clears password and sets sync_reminder=True
    res_mitid = await flow.async_step_reconfigure_verdo(
        {
            CONF_VERDO_AUTH_METHOD: VERDO_AUTH_MITID,
            CONF_MITID_USERNAME: "mitid-demo-id",
        }
    )
    assert res_mitid["type"] == "abort"
    assert res_mitid["data_updates"][CONF_VERDO_AUTH_METHOD] == VERDO_AUTH_MITID
    assert res_mitid["data_updates"][CONF_VERDO_PASSWORD] == ""
    assert res_mitid["options"][CONF_SYNC_REMINDER] is True

    # OptionsFlow hides auto_sync in MitID mode
    mitid_entry = SimpleNamespace(**{**entry.__dict__, "data": {**entry.data, CONF_VERDO_AUTH_METHOD: VERDO_AUTH_MITID}})
    with patch.object(KMDEasyEnergyOptionsFlow, "config_entry", new=mitid_entry, create=True):
        opt_m = await opt_flow.async_step_init()
    m_fields = [str(k) for k in opt_m["data_schema"].schema]
    assert CONF_AUTO_SYNC not in m_fields and CONF_AUTO_SYNC_HOUR not in m_fields


# ------------------------------------------------------------------ Coordinator integration


@pytest.mark.asyncio
async def test_coordinator_verdo_password_and_mitid_sync(tmp_path: Path) -> None:
    from kmd_easy_energy.coordinator import KMDEasyEnergyCoordinator
    from test_coordinator import FakeStore, make_coordinator

    def sample_handler(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        if "dr-usercontracts" in url:
            return _FakeHttpResp(
                url,
                {"result": {"count": 1, "data": [{"id": 900001, "contractnumber": DEMO_CONTRACT, "types": "Vand, Varme", "active": "1"}]}},
            )
        if url == f"{PORTAL_URL}mit-forbrug":
            return _FakeHttpResp(
                url,
                f'<html><head><meta name="me" content="{DEMO_TOKEN}"></head></html>',
            )
        p = call["params"]
        res, measure, owner = p["resolution"], p["measure"], p["ownerid"]
        if res == "year":
            val, unit = ((33.5, "°C") if owner == "568" else ((4200.0, "kWh") if measure == "energy" else (110.0, "m3")))
            return _FakeHttpResp(url, _chart_payload([("2026-01-01T00:00:00", val)], unit=unit))
        if res == "month":
            val, unit = ((33.5, "°C") if owner == "568" else ((900.0, "kWh") if measure == "energy" else (25.0, "m3")))
            return _FakeHttpResp(url, _chart_payload([("2026-11-01T00:00:00", val)], unit=unit))
        if res == "week":
            if p["inclusivefrom"].startswith("2026-10-31") or p["inclusivefrom"].startswith("2026-11-01"):
                val, unit = ((33.5, "°C") if owner == "568" else ((45.0, "kWh") if measure == "energy" else (1.2, "m3")))
                return _FakeHttpResp(url, _chart_payload([(_cph_iso(date(2026, 11, 29)), val)], unit=unit))
            return _FakeHttpResp(url, _chart_payload([], unit="kWh", nodata_code=2))
        if res == "hour":
            return _FakeHttpResp(url, _chart_payload([(_cph_iso(date(2026, 11, 29), h), 1.8) for h in range(24)], unit="kWh"))
        raise AssertionError(url)

    # 1) Password mode
    store = FakeStore({})
    _, hass, entry, _ = make_coordinator(tmp_path, store=store)
    entry.data = {
        **entry.data,
        CONF_BACKEND: BACKEND_VERDO,
        CONF_VERDO_AUTH_METHOD: VERDO_AUTH_PASSWORD,
        CONF_UTILITY: "Verdo Varme (Randers)",
        CONF_UTILITY_ID: "verdo-randers",
        CONF_PORTAL_URL: PORTAL_URL,
        CONF_VERDO_USERNAME: DEMO_EMAIL,
        CONF_VERDO_PASSWORD: DEMO_PASS,
    }
    entry.options = {CONF_AUTO_SYNC: True, CONF_AUTO_SYNC_HOUR: 6, CONF_SYNC_REMINDER: False}
    with patch("kmd_easy_energy.coordinator.store_for", return_value=store):
        coord = KMDEasyEnergyCoordinator(hass, entry, PORTAL_URL)

    assert coord.is_verdo is True
    assert coord.verdo_auth_method == VERDO_AUTH_PASSWORD
    assert coord.uses_mitid is False
    assert coord.auto_sync_enabled is True
    assert coord.data_source == "Verdo Selvbetjening"

    sess = FakeVerdoHttpSession(sample_handler)
    client = VerdoClient(PORTAL_URL, DEMO_EMAIL, DEMO_PASS, session=sess, user_token=DEMO_TOKEN, retry_delay=0)
    with patch.object(coord, "_make_verdo_client", return_value=client), patch(
        "kmd_easy_energy.coordinator.copenhagen_today", return_value=TODAY
    ):
        await coord.async_sync_verdo()

    assert client.password == ""
    assert client.user_token == ""
    assert store.data["cooling"]["annual"]["2026"] == 33.5
    assert store.data["return_temp"]["annual"] == {}
    assert "temperatures" not in coord.capabilities()
    assert store.data["hourly"]["kwh"][0] == 1.8
    assert store.data["verdo"]["energy_source"] == "direct"
    assert {"cooling", "hourly", "volume"} <= coord.backend_capabilities
    assert "auto_sync" in coord.capabilities()
    assert "mitid" not in coord.capabilities()
    assert hass.config_entries.async_update_entry.called

    # 2) MitID mode
    store_m = FakeStore({})
    _, hass_m, entry_m, _ = make_coordinator(tmp_path, store=store_m)
    entry_m.data = {
        **entry_m.data,
        CONF_BACKEND: BACKEND_VERDO,
        CONF_VERDO_AUTH_METHOD: VERDO_AUTH_MITID,
        CONF_UTILITY: "Verdo Varme (Randers)",
        CONF_UTILITY_ID: "verdo-randers",
        CONF_PORTAL_URL: PORTAL_URL,
        CONF_VERDO_CID: DEMO_CID,
        CONF_VERDO_CONTRACT: DEMO_CONTRACT,
    }
    entry_m.options = {CONF_SYNC_REMINDER: True}
    with patch("kmd_easy_energy.coordinator.store_for", return_value=store_m):
        coord_m = KMDEasyEnergyCoordinator(hass_m, entry_m, PORTAL_URL)

    assert coord_m.uses_mitid is True
    assert coord_m.auto_sync_enabled is False
    assert "mitid" in coord_m.capabilities()
    assert "auto_sync" not in coord_m.capabilities()

    client_m = VerdoClient(PORTAL_URL, session=sess, user_token=DEMO_TOKEN, cid=DEMO_CID, contract=DEMO_CONTRACT, retry_delay=0)
    with patch.object(coord_m, "_make_verdo_client", return_value=client_m), patch(
        "kmd_easy_energy.coordinator.copenhagen_today", return_value=TODAY
    ):
        await coord_m.async_sync_verdo_with_session(sess, DEMO_TOKEN)

    assert client_m.user_token == ""
    assert store_m.data["cooling"]["annual"]["2026"] == 33.5
    assert store_m.data["verdo"]["energy_source"] == "direct"


# ------------------------------------------------------------------ Tangora /default.aspx doauthenticate=1 JS redirect (#108)


def test_verdo_login_password_follows_doauthenticate_js_redirect() -> None:
    def handler(method: str, url: str, call: dict) -> _FakeHttpResp:
        if method == "GET" and "oidcid=2" in url:
            return _FakeHttpResp(
                "https://id.verdo.com/login/email",
                '<form method="post" action="https://id.verdo.com/login/email">'
                '<input type="email" name="Email" value="">'
                "</form>",
            )
        if method == "POST" and "login/email" in url:
            return _FakeHttpResp(
                "https://id.verdo.com/login/password",
                '<form method="post" action="https://id.verdo.com/login/password">'
                '<input type="password" name="Password" value="">'
                "</form>",
            )
        if method == "POST" and "login/password" in url:
            return _FakeHttpResp(
                "https://id.verdo.com/callback",
                f'<form method="post" action="{PORTAL_URL}signin-oidc">'
                '<input type="hidden" name="id_token" value="id-tok">'
                "</form>",
            )
        if method == "POST" and "signin-oidc" in url:
            return _FakeHttpResp(
                f"{PORTAL_URL}default.aspx",
                '<html><head><meta name="me" content=""><meta name="token" value="">'
                '<meta name="groups" value=""><meta name="logon" content=""></head>'
                "<body><script>$ts.ready(function() { location.href='/login?doauthenticate=1'; })</script></body></html>",
            )
        if method == "GET" and url == f"{PORTAL_URL}login?doauthenticate=1":
            return _FakeHttpResp(
                f"{PORTAL_URL}Forside",
                f'<html><head><meta name="me" content="{DEMO_TOKEN}"><meta name="groups" value="kunder"></head></html>',
            )
        raise AssertionError(f"Unexpected call: {method} {url}")

    sess = FakeVerdoHttpSession(handler)
    client = VerdoClient(PORTAL_URL, DEMO_EMAIL, DEMO_PASS, session=sess, retry_delay=0)
    assert client.login_password() == DEMO_TOKEN
    urls = [c["url"] for c in sess.calls]
    assert f"{PORTAL_URL}login?doauthenticate=1" in urls
    assert not any("api/usergroups" in u for u in urls)
    assert not any("mit-forbrug" in u for u in urls)


def test_verdo_login_password_doauthenticate_runs_before_usergroups_poll() -> None:
    def handler(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        if method == "GET" and "oidcid=2" in url:
            return _FakeHttpResp(
                "https://id.verdo.com/login/email",
                '<form method="post" action="https://id.verdo.com/login/email"><input type="email" name="Email"></form>',
            )
        if method == "POST" and "login/email" in url:
            return _FakeHttpResp(
                "https://id.verdo.com/login/password",
                '<form method="post" action="https://id.verdo.com/login/password"><input type="password" name="Password"></form>',
            )
        if method == "POST" and "login/password" in url:
            return _FakeHttpResp(
                "https://id.verdo.com/callback",
                f'<form method="post" action="{PORTAL_URL}signin-oidc"><input type="hidden" name="id_token" value="id-tok"></form>',
            )
        if method == "POST" and "signin-oidc" in url:
            return _FakeHttpResp(
                f"{PORTAL_URL}default.aspx",
                '<html><head><meta name="me" content=""><meta name="groups" value=""></head>'
                "<body><script>$ts.ready(function() { location.href='/login?doauthenticate=1'; })</script></body></html>",
            )
        if method == "GET" and url == f"{PORTAL_URL}login?doauthenticate=1":
            return _FakeHttpResp(
                f"{PORTAL_URL}Forside",
                f'<html><head><meta name="me" content="{DEMO_TOKEN}"><meta name="groups" value=""></head></html>',
            )
        if method == "GET" and url == f"{PORTAL_URL}api/usergroups":
            return _FakeHttpResp(url, {"groups": ["kunder"]})
        raise AssertionError(f"Unexpected call: {method} {url}")

    sess = FakeVerdoHttpSession(handler)
    client = VerdoClient(PORTAL_URL, DEMO_EMAIL, DEMO_PASS, session=sess, retry_delay=0)
    assert client.login_password() == DEMO_TOKEN
    urls = [c["url"] for c in sess.calls]
    assert urls.index(f"{PORTAL_URL}login?doauthenticate=1") < urls.index(f"{PORTAL_URL}api/usergroups")


def test_verdo_mitid_authenticator_follows_doauthenticate_js_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    aux_b64 = base64.b64encode(
        json.dumps(
            {
                "coreClient": {"checksum": base64.b64encode(b"\x01\x02\x03").decode()},
                "parameters": {"authenticationSessionId": "auth-sess-synthetic-2"},
            }
        ).encode()
    ).decode()

    def handler(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        if method == "GET" and "oidcid=1" in url:
            return _FakeHttpResp(
                "https://netseidbroker.mitid.dk/login",
                f'<input id="clientInfoAux" name="ClientInfo.Aux" value="{aux_b64}">'
                '<form id="loginForm" method="post" action="https://netseidbroker.mitid.dk/signin">'
                '<input type="hidden" name="AuthCode" value=""></form>',
            )
        if method == "POST" and "netseidbroker.mitid.dk/signin" in url:
            return _FakeHttpResp(
                "https://netseidbroker.dk/op/connect/authorize/callback",
                '<form method="post" action="https://id.verdo.com/signin-oidc">'
                '<input type="hidden" name="code" value="oidc-code-2"></form>',
            )
        if method == "POST" and "id.verdo.com/signin-oidc" in url:
            return _FakeHttpResp(
                f"{PORTAL_URL}default.aspx",
                '<html><head><meta name="me" content=""><meta name="groups" value=""></head>'
                "<body><script>$ts.ready(function() { location.href='/login?doauthenticate=1'; })</script></body></html>",
            )
        if method == "GET" and url == f"{PORTAL_URL}login?doauthenticate=1":
            return _FakeHttpResp(
                f"{PORTAL_URL}Forside",
                f'<html><head><meta name="me" content="{DEMO_TOKEN}"><meta name="groups" value="kunder"></head></html>',
            )
        raise AssertionError(f"Unexpected call: {method} {url}")

    fake_bc = MagicMock()
    fake_bc.identify_as_user_and_get_available_authenticators.return_value = ["APP"]
    fake_bc.finalize_authentication_and_get_authorization_code.return_value = "mitid-auth-code-2"
    monkeypatch.setattr("kmd_easy_energy.api.verdo_client.BrowserClient", MagicMock(return_value=fake_bc))

    auth = VerdoMitIDAuthenticator(PORTAL_URL)
    auth.session = FakeVerdoHttpSession(handler)
    auth.start_session(PORTAL_URL, "synthetic-mitid-id")
    sess, tok = auth.finalize_and_get_session()
    assert sess is auth.session
    assert tok == DEMO_TOKEN
    assert any(c["url"] == f"{PORTAL_URL}login?doauthenticate=1" for c in auth.session.calls)


def test_verdo_login_password_doauthenticate_redirect_to_login_raises() -> None:
    def handler(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        if method == "GET" and "oidcid=2" in url:
            return _FakeHttpResp(
                "https://id.verdo.com/login/email",
                '<form method="post" action="https://id.verdo.com/login/email"><input type="email" name="Email"></form>',
            )
        if method == "POST" and "login/email" in url:
            return _FakeHttpResp(
                "https://id.verdo.com/login/password",
                '<form method="post" action="https://id.verdo.com/login/password"><input type="password" name="Password"></form>',
            )
        if method == "POST" and "login/password" in url:
            return _FakeHttpResp(
                "https://id.verdo.com/callback",
                f'<form method="post" action="{PORTAL_URL}signin-oidc"><input type="hidden" name="id_token" value="id-tok"></form>',
            )
        if method == "POST" and "signin-oidc" in url:
            return _FakeHttpResp(
                f"{PORTAL_URL}default.aspx",
                '<html><head><meta name="me" content=""></head>'
                "<body><script>$ts.ready(function() { location.href='/login?doauthenticate=1'; })</script></body></html>",
            )
        if method == "GET" and url == f"{PORTAL_URL}login?doauthenticate=1":
            return _FakeHttpResp(f"{PORTAL_URL}login", "<html><body>Login</body></html>")
        raise AssertionError(f"Unexpected call: {method} {url}")

    sess = FakeVerdoHttpSession(handler)
    client = VerdoClient(PORTAL_URL, DEMO_EMAIL, DEMO_PASS, session=sess, retry_delay=0)
    with pytest.raises(VerdoLoginError):
        client.login_password()
    urls = [c["url"] for c in sess.calls]
    assert not any("api/usergroups" in u for u in urls)
    assert not any("mit-forbrug" in u for u in urls)


# ------------------------------------------------------------------ Delayed dr-usercontracts & <meta name="me"> (#108)


def test_verdo_hydrate_ignores_session_token_meta_and_reads_me_from_mit_forbrug() -> None:
    from kmd_easy_energy.api.verdo_client import _hydrate_session_and_token

    def handler(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        if method == "GET" and url == f"{PORTAL_URL}mit-forbrug":
            return _FakeHttpResp(
                f"{PORTAL_URL}mit-forbrug",
                f'<html><head><meta name="token" content="session-keepalive-token">'
                f'<meta name="me" content="{DEMO_TOKEN}"><meta name="groups" value="kunder"></head></html>',
            )
        raise AssertionError(f"Unexpected call: {method} {url}")

    sess = FakeVerdoHttpSession(handler)
    landing = _FakeHttpResp(
        f"{PORTAL_URL}Forside",
        '<html><head><meta name="me" content=""><meta name="token" content="session-keepalive-token">'
        '<meta name="groups" value="kunder"></head></html>',
    )
    tok = _hydrate_session_and_token(sess, PORTAL_URL, landing, retry_delay=0)
    assert tok == DEMO_TOKEN
    assert [c["url"] for c in sess.calls] == [f"{PORTAL_URL}mit-forbrug"]


def test_verdo_list_heat_contracts_polls_on_empty_count_and_warms_mit_forbrug(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("kmd_easy_energy.api.verdo_client.time.sleep", sleeps.append)

    contract_calls = 0
    mit_forbrug_calls = 0

    def handler(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        nonlocal contract_calls, mit_forbrug_calls
        assert method == "GET"
        if url == f"{PORTAL_URL}mit-forbrug":
            mit_forbrug_calls += 1
            return _FakeHttpResp(
                url,
                f'<html><head><meta name="me" content="{DEMO_TOKEN}"></head></html>',
            )
        if "dr-usercontracts" in url:
            contract_calls += 1
            if contract_calls == 1:
                assert "$and:active$eq:1" not in url
            else:
                assert "$and:active$eq:1" in url
            if contract_calls < 4:
                return _FakeHttpResp(url, {"result": {"count": 0, "data": []}})
            return _FakeHttpResp(
                url,
                {
                    "result": {
                        "count": 1,
                        "data": [
                            {
                                "id": 900001,
                                "contractnumber": DEMO_CONTRACT,
                                "types": "Varme",
                                "active": "1",
                            }
                        ],
                    }
                },
            )
        raise AssertionError(f"Unexpected call: {method} {url}")

    sess = FakeVerdoHttpSession(handler)
    client = VerdoClient(PORTAL_URL, session=sess, user_token=DEMO_TOKEN, contract_poll_interval=5.0)
    with caplog.at_level("DEBUG", logger="kmd_easy_energy.api.verdo_client"):
        contracts = client.list_heat_contracts()

    assert len(contracts) == 1
    assert contracts[0]["contract"] == DEMO_CONTRACT
    assert mit_forbrug_calls == 1
    assert sleeps == [2.0, 3.0, 5.0]
    assert any("4 attempt(s)" in rec.message for rec in caplog.records)
    combined_logs = "\n".join(rec.message for rec in caplog.records)
    assert DEMO_TOKEN not in combined_logs
    assert DEMO_CONTRACT not in combined_logs


def test_verdo_list_heat_contracts_stops_immediately_on_non_heat_contracts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("kmd_easy_energy.api.verdo_client.time.sleep", sleeps.append)

    def handler(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        if "dr-usercontracts" in url:
            return _FakeHttpResp(
                url,
                {
                    "result": {
                        "count": 1,
                        "data": [{"id": 900010, "contractnumber": "12345678", "types": "El", "active": "1"}],
                    }
                },
            )
        raise AssertionError(f"Unexpected call: {method} {url}")

    sess = FakeVerdoHttpSession(handler)
    client = VerdoClient(PORTAL_URL, session=sess, user_token=DEMO_TOKEN, contract_poll_interval=5.0)
    assert client.list_heat_contracts() == []
    assert len(sess.calls) == 1
    assert sleeps == []


def test_verdo_list_heat_contracts_inactive_fallback_after_polling_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("kmd_easy_energy.api.verdo_client.time.sleep", sleeps.append)

    def handler_inactive(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        if url == f"{PORTAL_URL}mit-forbrug":
            return _FakeHttpResp(url, f'<html><head><meta name="me" content="{DEMO_TOKEN}"></head></html>')
        if "dr-usercontracts" in url:
            if "$and:active$eq:1" in url or len([c for c in sess.calls if "dr-usercontracts" in c["url"]]) == 1:
                return _FakeHttpResp(url, {"result": {"count": 0, "data": []}})
            return _FakeHttpResp(
                url,
                {
                    "result": {
                        "count": 1,
                        "data": [{"id": 900005, "contractnumber": DEMO_CONTRACT, "types": "Varme", "active": "0"}],
                    }
                },
            )
        raise AssertionError(f"Unexpected call: {method} {url}")

    sess = FakeVerdoHttpSession(handler_inactive)
    client = VerdoClient(
        PORTAL_URL,
        session=sess,
        user_token=DEMO_TOKEN,
        contract_poll_interval=5.0,
        contract_poll_max_attempts=3,
    )
    contracts = client.list_heat_contracts()
    assert len(contracts) == 1
    assert contracts[0]["cid"] == "900005"
    assert contracts[0]["active"] is False
    assert sleeps == [2.0, 3.0]

    # Permanent count: 0 returns [] bounded by contract_poll_max_attempts + final unfiltered check
    def handler_empty(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        if url == f"{PORTAL_URL}mit-forbrug":
            return _FakeHttpResp(url, f'<html><head><meta name="me" content="{DEMO_TOKEN}"></head></html>')
        if "dr-usercontracts" in url:
            return _FakeHttpResp(url, {"result": {"count": 0, "data": []}})
        raise AssertionError(f"Unexpected call: {method} {url}")

    sess2 = FakeVerdoHttpSession(handler_empty)
    client2 = VerdoClient(
        PORTAL_URL,
        session=sess2,
        user_token=DEMO_TOKEN,
        contract_poll_interval=5.0,
        contract_poll_max_attempts=3,
    )
    assert client2.list_heat_contracts() == []
    assert len([c for c in sess2.calls if "dr-usercontracts" in c["url"]]) == 4


def test_verdo_list_heat_contracts_raises_login_error_on_login_redirect() -> None:
    def handler_login_html(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        return _FakeHttpResp(f"{PORTAL_URL}login", "<html><body>Login</body></html>")

    client1 = VerdoClient(PORTAL_URL, session=FakeVerdoHttpSession(handler_login_html), user_token=DEMO_TOKEN, retry_delay=0)
    with pytest.raises(VerdoLoginError):
        client1.list_heat_contracts()

    def handler_mit_forbrug_login(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        if "dr-usercontracts" in url:
            return _FakeHttpResp(url, {"result": {"count": 0, "data": []}})
        if url == f"{PORTAL_URL}mit-forbrug":
            return _FakeHttpResp(f"{PORTAL_URL}login", "<html><body>Login</body></html>")
        raise AssertionError(f"Unexpected call: {method} {url}")

    client2 = VerdoClient(PORTAL_URL, session=FakeVerdoHttpSession(handler_mit_forbrug_login), user_token=DEMO_TOKEN, retry_delay=0)
    with pytest.raises(VerdoLoginError):
        client2.list_heat_contracts()


# ------------------------------------------------------------------ Portal contract selection & zero-chart guard (#108)


def test_verdo_fetch_selects_portal_contract_before_charts_and_after_relogin() -> None:
    session_state = {"bound": False}

    def handler(method: str, url: str, call: dict) -> _FakeHttpResp:
        assert method == "GET"
        if "dr-usercontracts" in url:
            return _FakeHttpResp(
                url,
                {
                    "result": {
                        "count": 1,
                        "data": [
                            {
                                "id": 900001,
                                "contractnumber": DEMO_CONTRACT,
                                "types": "Vand, Varme",
                                "active": "1",
                            }
                        ],
                    }
                },
            )
        if url == f"{PORTAL_URL}mit-forbrug":
            p = call["params"]
            if p.get("cid") == DEMO_CID and p.get("contract") == DEMO_CONTRACT and p.get("active") == "1":
                session_state["bound"] = True
            return _FakeHttpResp(
                url,
                f'<html><head><meta name="me" content="{DEMO_TOKEN}"></head></html>',
            )
        p = call["params"]
        res, measure, owner = p["resolution"], p["measure"], p["ownerid"]
        if owner == "568":
            if res == "year":
                return _FakeHttpResp(url, _chart_payload([("2024-01-01T00:00:00", 31.0), ("2025-01-01T00:00:00", 32.0), ("2026-01-01T00:00:00", 33.5)], unit="°C"))
            if res == "month":
                return _FakeHttpResp(url, _chart_payload([("2026-11-01T00:00:00", 33.5)], unit="°C"))
            if res == "week":
                if p["inclusivefrom"].startswith("2026-10-31") or p["inclusivefrom"].startswith("2026-11-01"):
                    return _FakeHttpResp(url, _chart_payload([(_cph_iso(date(2026, 11, 29)), 33.5)], unit="°C"))
                return _FakeHttpResp(url, _chart_payload([], unit="°C", nodata_code=2))
        if not session_state["bound"]:
            # Unselected session returns all zeros without nodata
            if res == "year":
                return _FakeHttpResp(url, _chart_payload([("2024-01-01T00:00:00", 0.0), ("2025-01-01T00:00:00", 0.0), ("2026-01-01T00:00:00", 0.0)], unit="kWh" if measure == "energy" else "m3"))
            return _FakeHttpResp(url, _chart_payload([("2026-11-01T00:00:00", 0.0)], unit="kWh" if measure == "energy" else "m3"))
        if res == "year":
            val = 4200.0 if measure == "energy" else 110.0
            return _FakeHttpResp(url, _chart_payload([("2024-01-01T00:00:00", val), ("2025-01-01T00:00:00", val), ("2026-01-01T00:00:00", val)], unit="kWh" if measure == "energy" else "m3"))
        if res == "month":
            val = 900.0 if measure == "energy" else 25.0
            return _FakeHttpResp(url, _chart_payload([("2026-11-01T00:00:00", val)], unit="kWh" if measure == "energy" else "m3"))
        if res == "week":
            if p["inclusivefrom"].startswith("2026-10-31") or p["inclusivefrom"].startswith("2026-11-01"):
                val = 45.0 if measure == "energy" else 1.2
                return _FakeHttpResp(url, _chart_payload([(_cph_iso(date(2026, 11, 29)), val)], unit="kWh" if measure == "energy" else "m3"))
            return _FakeHttpResp(url, _chart_payload([], unit="kWh" if measure == "energy" else "m3", nodata_code=2))
        if res == "hour":
            return _FakeHttpResp(url, _chart_payload([(_cph_iso(date(2026, 11, 29), h), 1.8) for h in range(24)], unit="kWh"))
        raise AssertionError(f"Unexpected call: {url} {p}")

    sess = FakeVerdoHttpSession(handler)
    client = VerdoClient(PORTAL_URL, session=sess, user_token=DEMO_TOKEN, contract=DEMO_CONTRACT, cid=DEMO_CID, retry_delay=0)
    fetched1 = client.fetch(TODAY, first_sync=False)
    assert fetched1["annual_energy"]["2026"] == 4200
    assert fetched1["daily_rows"] == [{"date": "2026-11-29", "kwh": 45.0, "m3": 1.2}]

    # Simulate re-login creating a fresh unbound server-side session
    session_state["bound"] = False
    sess.calls.clear()
    fetched2 = client.fetch(TODAY, first_sync=False)
    assert fetched2["annual_energy"]["2026"] == 4200
    assert any(c["url"] == f"{PORTAL_URL}mit-forbrug" and c["params"].get("cid") == DEMO_CID for c in sess.calls)


def test_verdo_fetch_retries_portal_contract_on_all_zero_yearly_without_nodata() -> None:
    select_calls = 0

    def handler(method: str, url: str, call: dict) -> _FakeHttpResp:
        nonlocal select_calls
        assert method == "GET"
        if "dr-usercontracts" in url:
            return _FakeHttpResp(
                url,
                {"result": {"count": 1, "data": [{"id": 900001, "contractnumber": DEMO_CONTRACT, "types": "Varme", "active": "1"}]}},
            )
        if url == f"{PORTAL_URL}mit-forbrug":
            select_calls += 1
            return _FakeHttpResp(url, f'<html><head><meta name="me" content="{DEMO_TOKEN}"></head></html>')
        p = call["params"]
        res, measure, owner = p["resolution"], p["measure"], p["ownerid"]
        if owner == "568":
            return _FakeHttpResp(url, _chart_payload([("2026-01-01T00:00:00", 33.5)] if res == "year" else [], unit="°C"))
        if select_calls == 1 and res == "year":
            return _FakeHttpResp(
                url,
                _chart_payload([("2024-01-01T00:00:00", 0.0), ("2025-01-01T00:00:00", 0.0), ("2026-01-01T00:00:00", 0.0)], unit="kWh" if measure == "energy" else "m3"),
            )
        if res == "year":
            val = 3000.0 if measure == "energy" else 80.0
            return _FakeHttpResp(url, _chart_payload([("2026-01-01T00:00:00", val)], unit="kWh" if measure == "energy" else "m3"))
        if res == "month":
            val = 500.0 if measure == "energy" else 15.0
            return _FakeHttpResp(url, _chart_payload([("2026-11-01T00:00:00", val)], unit="kWh" if measure == "energy" else "m3"))
        if res == "week":
            if p["inclusivefrom"].startswith("2026-10-31") or p["inclusivefrom"].startswith("2026-11-01"):
                val = 20.0 if measure == "energy" else 0.8
                return _FakeHttpResp(url, _chart_payload([(_cph_iso(date(2026, 11, 29)), val)], unit="kWh" if measure == "energy" else "m3"))
            return _FakeHttpResp(url, _chart_payload([], unit="kWh" if measure == "energy" else "m3", nodata_code=2))
        if res == "hour":
            return _FakeHttpResp(url, _chart_payload([(_cph_iso(date(2026, 11, 29), h), 1.0) for h in range(24)], unit="kWh"))
        raise AssertionError(f"Unexpected call: {url} {p}")

    sess = FakeVerdoHttpSession(handler)
    client = VerdoClient(PORTAL_URL, session=sess, user_token=DEMO_TOKEN, retry_delay=0)
    fetched = client.fetch(TODAY, first_sync=False)
    assert select_calls == 2
    assert fetched["annual_energy"]["2026"] == 3000


def test_verdo_fetch_raises_on_persistent_all_zero_without_nodata() -> None:
    def handler(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        if "dr-usercontracts" in url:
            return _FakeHttpResp(
                url,
                {"result": {"count": 1, "data": [{"id": 900001, "contractnumber": DEMO_CONTRACT, "types": "Varme", "active": "1"}]}},
            )
        if url == f"{PORTAL_URL}mit-forbrug":
            return _FakeHttpResp(url, f'<html><head><meta name="me" content="{DEMO_TOKEN}"></head></html>')
        p = call["params"]
        if p["ownerid"] == "568":
            return _FakeHttpResp(url, _chart_payload([("2026-01-01T00:00:00", 33.5)], unit="°C"))
        assert p["resolution"] == "year"
        return _FakeHttpResp(
            url,
            _chart_payload([("2024-01-01T00:00:00", 0.0), ("2025-01-01T00:00:00", 0.0), ("2026-01-01T00:00:00", 0.0)], unit="kWh" if p["measure"] == "energy" else "m3"),
        )

    sess = FakeVerdoHttpSession(handler)
    client = VerdoClient(PORTAL_URL, session=sess, user_token=DEMO_TOKEN, retry_delay=0)
    with pytest.raises(VerdoError, match="varmekontrakten blev ikke valgt"):
        client.fetch(TODAY, first_sync=False)
    assert not any(c["params"].get("resolution") in ("month", "week", "hour") for c in sess.calls if "listchartdata.ashx" in c["url"])


def test_verdo_fetch_raises_login_error_when_select_portal_contract_redirects_to_login() -> None:
    def handler_login_redirect(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        if "dr-usercontracts" in url:
            return _FakeHttpResp(
                url,
                {"result": {"count": 1, "data": [{"id": 900001, "contractnumber": DEMO_CONTRACT, "types": "Varme", "active": "1"}]}},
            )
        if url == f"{PORTAL_URL}mit-forbrug":
            return _FakeHttpResp(f"{PORTAL_URL}login", "<html><body>Login</body></html>")
        raise AssertionError(f"Unexpected call: {url}")

    client1 = VerdoClient(PORTAL_URL, session=FakeVerdoHttpSession(handler_login_redirect), user_token=DEMO_TOKEN, retry_delay=0)
    with pytest.raises(VerdoLoginError):
        client1.fetch(TODAY, first_sync=False)

    def handler_401(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        if "dr-usercontracts" in url:
            return _FakeHttpResp(
                url,
                {"result": {"count": 1, "data": [{"id": 900001, "contractnumber": DEMO_CONTRACT, "types": "Varme", "active": "1"}]}},
            )
        if url == f"{PORTAL_URL}mit-forbrug":
            return _FakeHttpResp(url, "", status_code=401)
        raise AssertionError(f"Unexpected call: {url}")

    client2 = VerdoClient(PORTAL_URL, session=FakeVerdoHttpSession(handler_401), user_token=DEMO_TOKEN, retry_delay=0)
    with pytest.raises(VerdoLoginError):
        client2.fetch(TODAY, first_sync=False)


def test_verdo_fetch_allows_nodata_without_false_positive() -> None:
    def handler(method: str, url: str, call: dict) -> _FakeHttpResp:
        assert method == "GET"
        if "dr-usercontracts" in url:
            return _FakeHttpResp(
                url,
                {"result": {"count": 1, "data": [{"id": 900001, "contractnumber": DEMO_CONTRACT, "types": "Varme", "active": "1"}]}},
            )
        if url == f"{PORTAL_URL}mit-forbrug":
            return _FakeHttpResp(url, f'<html><head><meta name="me" content="{DEMO_TOKEN}"></head></html>')
        p = call["params"]
        unit = "°C" if p["ownerid"] == "568" else ("kWh" if p["measure"] == "energy" else "m3")
        return _FakeHttpResp(
            url,
            _chart_payload([("2024-01-01T00:00:00", 0.0), ("2025-01-01T00:00:00", 0.0), ("2026-01-01T00:00:00", 0.0)], unit=unit, nodata_code=2),
        )

    sess = FakeVerdoHttpSession(handler)
    client = VerdoClient(PORTAL_URL, session=sess, user_token=DEMO_TOKEN, retry_delay=0)
    fetched = client.fetch(TODAY, first_sync=False)
    assert fetched["daily_rows"] == []
    assert fetched["annual_energy"] == {}


# ------------------------------------------------------------------ Lazy urllib/SSL opener & executor instantiation (#108)


def test_urllib_and_verdo_session_build_opener_lazily() -> None:
    import urllib.request

    from kmd_easy_energy.api.kmd_mitid_auth import UrllibSession
    from kmd_easy_energy.api.verdo_client import VerdoSession, _VerdoRedirectHandler

    u_sess = UrllibSession()
    v_sess = VerdoSession()
    VerdoClient(PORTAL_URL, DEMO_EMAIL, DEMO_PASS)
    assert u_sess._opener is None
    assert v_sess._opener is None

    opener_first = v_sess.opener
    opener_second = v_sess.opener
    assert opener_first is opener_second
    assert isinstance(opener_first, urllib.request.OpenerDirector)
    handlers = opener_first.handlers
    assert any(isinstance(h, urllib.request.HTTPSHandler) for h in handlers)
    assert any(isinstance(h, _VerdoRedirectHandler) for h in handlers)
    # Must NOT register local-scheme or cleartext handlers (SSRF / file:// hardening).
    assert not any(
        isinstance(
            h,
            (
                urllib.request.FileHandler,
                urllib.request.FTPHandler,
                urllib.request.DataHandler,
                urllib.request.HTTPHandler,
            ),
        )
        for h in handlers
    )
    header_names = {k for k, _ in opener_first.addheaders}
    assert {"User-Agent", "Accept-Language"} <= header_names


@pytest.mark.asyncio
async def test_async_validate_verdo_password_instantiates_client_in_executor() -> None:
    from kmd_easy_energy.config_flow import async_validate_verdo_password

    in_executor = False
    instantiated_in_executor: list[bool] = []
    fake_client = MagicMock()
    fake_client.list_heat_contracts.return_value = [{"cid": DEMO_CID, "contract": DEMO_CONTRACT}]

    class _FakeHass:
        async def async_add_executor_job(self, func, *args):
            nonlocal in_executor
            in_executor = True
            try:
                return func(*args)
            finally:
                in_executor = False

    def _make_client(*args, **kwargs):  # noqa: ARG001
        instantiated_in_executor.append(in_executor)
        return fake_client

    with patch("kmd_easy_energy.config_flow.VerdoClient", side_effect=_make_client):
        contracts = await async_validate_verdo_password(_FakeHass(), PORTAL_URL, DEMO_EMAIL, DEMO_PASS)

    assert instantiated_in_executor == [True]
    assert contracts == [{"cid": DEMO_CID, "contract": DEMO_CONTRACT}]
    fake_client.login_password.assert_called_once()
    fake_client.list_heat_contracts.assert_called_once()
    fake_client.discard_credentials.assert_called_once()


@pytest.mark.asyncio
async def test_async_sync_verdo_instantiates_client_in_executor(tmp_path: Path) -> None:
    from kmd_easy_energy.coordinator import KMDEasyEnergyCoordinator
    from test_coordinator import FakeStore, make_coordinator

    store = FakeStore({})
    _, hass, entry, _ = make_coordinator(tmp_path, store=store)
    entry.data = {
        **entry.data,
        CONF_BACKEND: BACKEND_VERDO,
        CONF_VERDO_AUTH_METHOD: VERDO_AUTH_PASSWORD,
        CONF_UTILITY: "Verdo Varme (Herning)",
        CONF_UTILITY_ID: "verdo-herning",
        CONF_PORTAL_URL: PORTAL_URL,
        CONF_VERDO_USERNAME: DEMO_EMAIL,
        CONF_VERDO_PASSWORD: DEMO_PASS,
    }
    with patch("kmd_easy_energy.coordinator.store_for", return_value=store):
        coord = KMDEasyEnergyCoordinator(hass, entry, PORTAL_URL)

    in_executor = False
    instantiated_in_executor: list[bool] = []

    async def _fake_executor(func, *args):
        nonlocal in_executor
        in_executor = True
        try:
            return func(*args)
        finally:
            in_executor = False

    hass.async_add_executor_job = _fake_executor

    fake_client = MagicMock()
    fake_client.fetch.return_value = {
        "contract_meta": {"cid": DEMO_CID, "contract": DEMO_CONTRACT},
        "annual_energy": {},
        "monthly_energy": {},
        "daily_rows": [],
        "hourly_rows": [],
        "annual_cooling": {},
        "monthly_cooling": {},
        "daily_cooling": {},
    }

    def _make_verdo_client(*args, **kwargs):  # noqa: ARG001
        instantiated_in_executor.append(in_executor)
        return fake_client

    with (
        patch.object(coord, "_make_verdo_client", side_effect=_make_verdo_client),
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=TODAY),
    ):
        await coord.async_sync_verdo()

    assert instantiated_in_executor == [True]
    fake_client.fetch.assert_called_once()
    fake_client.discard_credentials.assert_called_once()


# ------------------------------------------------------------------ Timeout hardening (#118)


def test_verdo_default_timeouts_are_45s() -> None:
    from kmd_easy_energy.api.kmd_mitid_auth import UrllibSession
    from kmd_easy_energy.api.verdo_client import DEFAULT_VERDO_TIMEOUT, VerdoSession

    assert DEFAULT_VERDO_TIMEOUT == 45
    assert VerdoSession().default_timeout == 45
    assert VerdoClient(PORTAL_URL).timeout == 45
    assert VerdoMitIDAuthenticator(PORTAL_URL).timeout == 45

    seen_timeouts: list[int] = []
    sess = UrllibSession(default_timeout=45)
    with patch.object(
        sess,
        "_req",
        side_effect=lambda *args, **kwargs: seen_timeouts.append(kwargs["timeout"]),
    ):
        sess.get("https://example.invalid/")
        sess.post("https://example.invalid/")
        sess.put("https://example.invalid/")
    assert seen_timeouts == [45, 45, 45]


def test_verdo_mitid_poll_once_treats_read_timeout_as_waiting() -> None:
    import urllib.error

    auth = VerdoMitIDAuthenticator(PORTAL_URL)
    auth.mitid_client = MagicMock()
    auth.mitid_client.poll_app_authentication_status.side_effect = [
        TimeoutError("The read operation timed out"),
        urllib.error.URLError(TimeoutError("The read operation timed out")),
        RuntimeError("MitID network failure"),
    ]

    assert auth.poll_once()["status"] == "waiting"
    assert auth.poll_once()["status"] == "waiting"
    with pytest.raises(RuntimeError, match="MitID network failure"):
        auth.poll_once()


def test_verdo_mitid_finalize_timeouts_raise_verdo_error_without_retrying_post() -> None:
    auth = VerdoMitIDAuthenticator(PORTAL_URL)
    auth.mitid_client = MagicMock()
    auth.mitid_client.complete_app_authentication.side_effect = TimeoutError(
        "The read operation timed out"
    )

    with pytest.raises(VerdoError) as err1:
        auth.finalize_and_get_session()
    assert not isinstance(err1.value, VerdoLoginError)
    assert "MitID-godkendelse" in str(err1.value)

    # Now let complete_app_authentication succeed, and time out on POST /signin
    auth.mitid_client.complete_app_authentication.side_effect = None
    auth.mitid_client.finalize_authentication_and_get_authorization_code.return_value = "secret-code"
    auth._signin_url = "https://netseidbroker.mitid.dk/signin?secret=123"
    auth._signin_referer = "https://netseidbroker.mitid.dk/login"
    auth._signin_payload = {"ReturnUrl": "/cb"}

    post_calls = {"count": 0}

    def _timeout_post(*args, **kwargs):  # noqa: ARG001
        post_calls["count"] += 1
        raise TimeoutError("The read operation timed out")

    auth.session = SimpleNamespace(post=_timeout_post)  # type: ignore[assignment]
    with pytest.raises(VerdoError) as err2:
        auth.finalize_and_get_session()
    assert post_calls["count"] == 1  # single-use AuthCode POST is never retried
    assert "netseidbroker.mitid.dk/signin" in str(err2.value)
    assert "secret=123" not in str(err2.value)


def test_verdo_hydrate_retries_transient_timeout_on_doauthenticate() -> None:
    from kmd_easy_energy.api.verdo_client import _hydrate_session_and_token

    calls = {"count": 0}

    def handler(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        if method == "GET" and url == f"{PORTAL_URL}login?doauthenticate=1":
            calls["count"] += 1
            if calls["count"] == 1:
                raise TimeoutError("The read operation timed out")
            return _FakeHttpResp(
                f"{PORTAL_URL}Forside",
                f'<html><head><meta name="me" content="{DEMO_TOKEN}"><meta name="groups" value="1"></head></html>',
            )
        raise AssertionError(f"Unexpected call: {method} {url}")

    landing = _FakeHttpResp(
        f"{PORTAL_URL}default.aspx",
        "<html><script>$ts.ready(function() { location.href='/login?doauthenticate=1'; })</script></html>",
    )
    tok = _hydrate_session_and_token(
        FakeVerdoHttpSession(handler),  # type: ignore[arg-type]
        PORTAL_URL,
        landing,
        retry_delay=0,
    )
    assert tok == DEMO_TOKEN
    assert calls["count"] == 2


def test_verdo_list_heat_contracts_retries_timeout_and_raises_when_all_timeout() -> None:
    attempts = {"count": 0}

    def handler_recover(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise TimeoutError("The read operation timed out")
        return _FakeHttpResp(
            url,
            {
                "result": {
                    "count": 1,
                    "data": [
                        {
                            "id": 900001,
                            "contractnumber": DEMO_CONTRACT,
                            "types": "Varme",
                            "active": "1",
                            "meter_ids_consumption": DEMO_METER,
                        }
                    ],
                }
            },
        )

    client_ok = VerdoClient(
        PORTAL_URL,
        session=FakeVerdoHttpSession(handler_recover),  # type: ignore[arg-type]
        user_token=DEMO_TOKEN,
        retry_delay=0,
    )
    contracts = client_ok.list_heat_contracts()
    assert len(contracts) == 1
    assert attempts["count"] == 2

    def handler_always_timeout(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        raise TimeoutError("The read operation timed out")

    client_fail = VerdoClient(
        PORTAL_URL,
        session=FakeVerdoHttpSession(handler_always_timeout),  # type: ignore[arg-type]
        user_token=DEMO_TOKEN,
        retry_delay=0,
        contract_poll_interval=0,
        contract_poll_max_attempts=2,
    )
    with pytest.raises(VerdoError, match="dr-usercontracts"):
        client_fail.list_heat_contracts()


def test_verdo_fetch_chart_retries_and_fetch_keeps_daily_when_hourly_times_out() -> None:
    chart_calls = {"yr_energy": 0, "hourly": 0}

    def handler(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        if "dr-usercontracts" in url:
            return _FakeHttpResp(
                url,
                {
                    "result": {
                        "count": 1,
                        "data": [
                            {
                                "id": 900001,
                                "contractnumber": DEMO_CONTRACT,
                                "types": "Varme",
                                "active": "1",
                                "meter_ids_consumption": DEMO_METER,
                            }
                        ],
                    }
                },
            )
        if url == f"{PORTAL_URL}mit-forbrug":
            return _FakeHttpResp(
                url,
                f'<html><head><meta name="me" content="{DEMO_TOKEN}"></head></html>',
            )
        p = call["params"]
        res = p["resolution"]
        measure = p["measure"]
        owner = p["ownerid"]
        if res == "year":
            if owner == "568":
                return _FakeHttpResp(url, _chart_payload([("2026-01-01T00:00:00", 34.0)], unit="°C"))
            if measure == "energy":
                chart_calls["yr_energy"] += 1
                if chart_calls["yr_energy"] == 1:
                    raise TimeoutError("The read operation timed out")
                return _FakeHttpResp(url, _chart_payload([("2026-01-01T00:00:00", 1200.0)], unit="kWh"))
            return _FakeHttpResp(url, _chart_payload([("2026-01-01T00:00:00", 30.0)], unit="m3"))
        if res == "month":
            if owner == "568":
                return _FakeHttpResp(url, _chart_payload([("2026-11-01T00:00:00", 33.0)], unit="°C"))
            if measure == "energy":
                return _FakeHttpResp(url, _chart_payload([("2026-11-01T00:00:00", 500.0)], unit="kWh"))
            return _FakeHttpResp(url, _chart_payload([("2026-11-01T00:00:00", 12.0)], unit="m3"))
        if res == "week":
            if p["inclusivefrom"].startswith("2026-10-31") or p["inclusivefrom"].startswith("2026-11-01"):
                days = [
                    (_cph_iso(date(2026, 11, 26)), 30.0, 0.8, 32.0),
                    (_cph_iso(date(2026, 11, 27)), 40.0, 1.0, 34.0),
                ]
                if owner == "568":
                    return _FakeHttpResp(url, _chart_payload([(d, c) for d, _, _, c in days], unit="°C"))
                if measure == "energy":
                    return _FakeHttpResp(url, _chart_payload([(d, e) for d, e, _, _ in days], unit="kWh"))
                return _FakeHttpResp(url, _chart_payload([(d, v) for d, _, v, _ in days], unit="m3"))
            return _FakeHttpResp(url, _chart_payload([], unit="kWh", nodata_code=2))
        if res == "hour":
            chart_calls["hourly"] += 1
            if chart_calls["hourly"] == 1:
                return _FakeHttpResp(
                    url,
                    _chart_payload([(_cph_iso(date(2026, 11, 26), 0), 1.5)], unit="kWh"),
                )
            raise TimeoutError("The read operation timed out")
        raise AssertionError(f"Unexpected call: {url} {p}")

    client = VerdoClient(
        PORTAL_URL,
        session=FakeVerdoHttpSession(handler),  # type: ignore[arg-type]
        user_token=DEMO_TOKEN,
        contract=DEMO_CONTRACT,
        cid=DEMO_CID,
        retry_delay=0,
    )
    fetched = client.fetch(TODAY, first_sync=False)
    assert chart_calls["yr_energy"] == 2
    assert len(fetched["daily_rows"]) == 2
    assert len(fetched["hourly_intervals"]) == 1

    # Exhausted _fetch_chart raises VerdoError (not VerdoLoginError)
    def always_timeout(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        raise TimeoutError("The read operation timed out")

    bad_client = VerdoClient(
        PORTAL_URL,
        session=FakeVerdoHttpSession(always_timeout),  # type: ignore[arg-type]
        user_token=DEMO_TOKEN,
        retry_delay=0,
    )
    with pytest.raises(VerdoError, match="forbrugsdata \\(year/energy\\)"):
        bad_client._fetch_chart(
            owner_id="561",
            cid=DEMO_CID,
            contract=DEMO_CONTRACT,
            measure="energy",
            unit="kWh",
            resolution="year",
            start_iso="2026-01-01T00:00:00Z",
            end_iso="2027-01-01T00:00:00Z",
        )


# ------------------------------------------------------------------ 2025 & Jan-Sep backfill (#127)


def test_apply_verdo_data_preserves_prior_year_and_purges_zero_only_daily_months() -> None:
    day_oct = date(2026, 10, 15)
    day_nov = date(2026, 11, 29)
    state: dict = {
        "monthly": {
            "2025": {"Jan": 1500, "Okt": 900},
            "2026": {"Jan": 1400, "Sep": 700, "Okt": 950},
        },
        "annual": {"2025": 12000, "2026": 10000},
        "cooling": {
            "annual": {"2025": 31.5, "2026": 33.0},
            "monthly_2025": {"Jan": 31.0, "Okt": 32.5},
            "monthly_2026": {"Okt": 33.5},
        },
        "daily_kwh_history": {
            "2026-09-01": 0.0,
            "2026-09-02": 0.0,
            day_oct.isoformat(): 30.0,
        },
        "daily_m3_history": {
            "2026-09-01": 0.0,
            "2026-09-02": 0.0,
            day_oct.isoformat(): 0.9,
        },
    }
    fetched = {
        "contract_meta": {"cid": DEMO_CID, "contract": DEMO_CONTRACT},
        "daily_rows": [
            {"date": day_oct.isoformat(), "kwh": 30.0, "m3": 0.9},
            {"date": day_nov.isoformat(), "kwh": 50.0, "m3": 1.4},
        ],
        "daily_cooling": {day_nov.isoformat(): 35.0},
        "monthly_energy": {2026: {9: 750.0, 10: 950.0}},
        "annual_energy": {"2026": 10500},
        "monthly_cooling": {2026: {10: 33.5}},
        "annual_cooling": {"2025": 31.5, "2026": 34.0},
        "hourly_intervals": [],
        "energy_unit": "kWh",
        "energy_source": "direct",
        "cooling_unit": "°C",
        "requests": 10,
    }

    apply_verdo_data(state, fetched, TODAY, cooling_low_limit=25.0)

    assert state["monthly"]["2025"] == {"Jan": 1500, "Okt": 900}
    assert state["annual"]["2025"] == 12000
    assert state["cooling"]["annual"]["2025"] == 31.5
    assert state["cooling"]["monthly_2025"] == {"Jan": 31.0, "Okt": 32.5}
    # Stale 0-only Sep daily placeholder purged so portal monthly 750 kWh isn't masked
    assert "2026-09-01" not in state["daily_kwh_history"]
    assert "2026-09-01" not in state["daily_m3_history"]
    assert state["monthly"]["2026"]["Jan"] == 1400
    assert state["monthly"]["2026"]["Sep"] == 750
    assert state["monthly"]["2026"]["Nov"] == 50
    assert state["verdo"]["history_v2"] is True


def test_verdo_client_fetch_drops_zero_daily_months_and_derives_missing_months() -> None:
    seen_month_years: set[str] = set()

    def handler(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        if "dr-usercontracts" in url:
            return _FakeHttpResp(
                url,
                {"result": {"count": 1, "data": [{"id": 900001, "contractnumber": DEMO_CONTRACT, "types": "Varme", "active": "1"}]}},
            )
        if url == f"{PORTAL_URL}mit-forbrug":
            return _FakeHttpResp(url, f'<html><head><meta name="me" content="{DEMO_TOKEN}"></head></html>')
        p = call["params"]
        res, measure, owner = p["resolution"], p["measure"], p["ownerid"]
        if res == "year":
            if owner == "568":
                return _FakeHttpResp(url, _chart_payload([("2025-01-01T00:00:00", 31.0), ("2026-01-01T00:00:00", 33.0)], unit="°C"))
            if measure == "energy":
                return _FakeHttpResp(url, _chart_payload([("2025-01-01T00:00:00", 11000.0), ("2026-01-01T00:00:00", 8500.0)], unit="kWh"))
            return _FakeHttpResp(url, _chart_payload([("2025-01-01T00:00:00", 300.0), ("2026-01-01T00:00:00", 230.0)], unit="m3"))
        if res == "month":
            seen_month_years.add(p["inclusivefrom"][:4])
            # 2025 query (`inclusivefrom` 2024-12-31T23:00Z)
            if p["inclusivefrom"].startswith("2024-12") or p["inclusivefrom"].startswith("2025-01"):
                if owner == "568":
                    return _FakeHttpResp(url, _chart_payload([("2025-01-01T00:00:00", 31.0)], unit="°C"))
                if measure == "energy":
                    return _FakeHttpResp(url, _chart_payload([("2025-01-01T00:00:00", 1600.0)], unit="kWh"))
                return _FakeHttpResp(url, _chart_payload([("2025-01-01T00:00:00", 44.0)], unit="m3"))
            # 2026 query: Aug has only m3 + cooling, Sep & Oct have direct energy
            if owner == "568":
                return _FakeHttpResp(
                    url,
                    _chart_payload([("2026-08-01T00:00:00", 30.0), ("2026-09-01T00:00:00", 32.0), ("2026-10-01T00:00:00", 34.0)], unit="°C"),
                )
            if measure == "energy":
                return _FakeHttpResp(
                    url,
                    _chart_payload([("2026-08-01T00:00:00", 0.0), ("2026-09-01T00:00:00", 600.0), ("2026-10-01T00:00:00", 1000.0)], unit="kWh"),
                )
            return _FakeHttpResp(
                url,
                _chart_payload([("2026-08-01T00:00:00", 20.0), ("2026-09-01T00:00:00", 16.0), ("2026-10-01T00:00:00", 26.0)], unit="m3"),
            )
        if res == "week":
            # Oct has real daily rows; Sep returns all-0.0 placeholder rows without nodata
            if p["inclusivefrom"].startswith("2026-09-30") or p["inclusivefrom"].startswith("2026-10-01"):
                if owner == "568":
                    return _FakeHttpResp(url, _chart_payload([(_cph_iso(date(2026, 10, 5)), 34.0)], unit="°C"))
                if measure == "energy":
                    return _FakeHttpResp(url, _chart_payload([(_cph_iso(date(2026, 10, 5)), 35.0)], unit="kWh"))
                return _FakeHttpResp(url, _chart_payload([(_cph_iso(date(2026, 10, 5)), 1.0)], unit="m3"))
            if p["inclusivefrom"].startswith("2026-08-31") or p["inclusivefrom"].startswith("2026-09-01"):
                zeros = [(_cph_iso(date(2026, 9, d)), 0.0) for d in (1, 2, 3)]
                return _FakeHttpResp(url, _chart_payload(zeros, unit="°C" if owner == "568" else ("kWh" if measure == "energy" else "m3")))
            return _FakeHttpResp(url, _chart_payload([], unit="kWh", nodata_code=2))
        if res == "hour":
            return _FakeHttpResp(url, _chart_payload([(_cph_iso(date(2026, 10, 5), 0), 1.5)], unit="kWh"))
        raise AssertionError(url)

    client = VerdoClient(PORTAL_URL, session=FakeVerdoHttpSession(handler), user_token=DEMO_TOKEN, retry_delay=0)
    fetched = client.fetch(TODAY, first_sync=False, include_prev_year_monthly=True)

    # 2025 monthly chart fetched despite first_sync=False
    assert fetched["monthly_energy"][2025][1] == 1600.0
    assert fetched["monthly_cooling"][2025][1] == 31.0
    # 2026-08 fell back per-month to m3 * cooling * 1.163; 2026-09 kept direct 600.0
    assert fetched["monthly_energy"][2026][8] == round(20.0 * 30.0 * WATER_HEAT_CAPACITY_KWH_PER_M3_K, 2)
    assert fetched["monthly_energy"][2026][9] == 600.0
    # Placeholder all-zero 2026-09 daily rows dropped while 2026-10 real daily row remains
    assert [r["date"] for r in fetched["daily_rows"]] == ["2026-10-05"]
    assert seen_month_years


def test_coordinator_verdo_sync_flags_trigger_backfill_then_stay_incremental() -> None:
    from kmd_easy_energy.coordinator import KMDEasyEnergyCoordinator

    # Pre-history_v2 partial cache (only Oct & Nov -> <6 months, no 2025 monthly) -> backfill
    partial = {
        "daily_kwh_history": {"2026-10-01": 25.0, "2026-11-01": 40.0},
        "monthly": {"2026": {"Okt": 700, "Nov": 900}},
        "cooling": {"annual": {"2025": 31.0, "2026": 33.0}},
    }
    assert KMDEasyEnergyCoordinator._verdo_sync_flags(partial, TODAY) == (True, True)

    # history_v2 present with 2025 monthly energy, but missing 2025 monthly cooling -> prev-year monthly only
    missing_cool_m = {
        "daily_kwh_history": {"2026-10-01": 25.0, "2026-11-01": 40.0},
        "monthly": {"2025": {"Jan": 1500}, "2026": {"Okt": 700}},
        "cooling": {"annual": {"2025": 31.0, "2026": 33.0}},
        "verdo": {"history_v2": True},
    }
    assert KMDEasyEnergyCoordinator._verdo_sync_flags(missing_cool_m, TODAY) == (False, True)

    # Complete cache -> incremental sync
    complete = {
        "daily_kwh_history": {"2026-10-01": 25.0, "2026-11-01": 40.0},
        "monthly": {"2025": {"Jan": 1500}, "2026": {"Okt": 700}},
        "cooling": {"annual": {"2025": 31.0, "2026": 33.0}, "monthly_2025": {"Jan": 31.0}},
        "verdo": {"history_v2": True},
    }
    assert KMDEasyEnergyCoordinator._verdo_sync_flags(complete, TODAY) == (False, False)


def test_verdo_parsing_contracts_boundary_overlap_and_hardening_regressions() -> None:
    import http.cookiejar

    # 1. parse_heat_contracts filters heat BEFORE active (active el + inactive heat still finds heat)
    contracts = parse_heat_contracts(
        {
            "result": {
                "data": [
                    {"id": 1, "contractnumber": "EL1", "types": "El", "active": "1"},
                    {"id": 2, "contractnumber": "HEAT1", "types": "Varme", "active": "0"},
                ]
            }
        }
    )
    assert len(contracts) == 1
    assert contracts[0]["contract"] == "HEAT1"
    assert contracts[0]["active"] is False

    # 2. parse_chart_response rejects NaN, Inf, and negative values
    pts, unit, _ = parse_chart_response(
        {
            "dynamic": [{"unit": "kWh"}],
            "items": [
                {"ident": "2026-11-01T00:00:00", "values": [{"value": float("nan")}]},
                {"ident": "2026-11-02T00:00:00", "values": [{"value": float("inf")}]},
                {"ident": "2026-11-03T00:00:00", "values": [{"value": -5.0}]},
                {"ident": "2026-11-04T00:00:00", "values": [{"value": 12.5}]},
            ],
        }
    )
    assert unit == "kWh"
    assert pts == [("2026-11-04T00:00:00", 12.5)]

    # 3. normalize_verdo_url rejects cleartext HTTP and private/loopback IPs
    for bad in ("http://selvbetjening.verdo.dk/", "https://127.0.0.1/", "https://ha.local/"):
        with pytest.raises(VerdoError):
            normalize_verdo_url(bad)

    # 4. discard_credentials clears cookie jar too
    client = VerdoClient(PORTAL_URL, DEMO_EMAIL, DEMO_PASS, user_token=DEMO_TOKEN)
    cookie = http.cookiejar.Cookie(
        version=0, name="sid", value="secret", port=None, port_specified=False,
        domain="selvbetjening.verdo.dk", domain_specified=True, domain_initial_dot=False,
        path="/", path_specified=True, secure=True, expires=None, discard=True,
        comment=None, comment_url=None, rest={}, rfc2109=False,
    )
    client.session.cj.set_cookie(cookie)
    assert len(list(client.session.cj)) == 1
    client.discard_credentials()
    assert len(list(client.session.cj)) == 0
    assert client.password == "" and client.user_token == ""

    # 5. verdo_mapping safely ignores non-integer year keys in monthly_energy
    state = apply_verdo_data({}, {"monthly_energy": {"not-a-year": {1: 100.0}, "2026": {11: 500.0}}}, TODAY)
    assert "not-a-year" not in state["monthly"]
    assert state["monthly"]["2026"]["Nov"] == 500.0


def test_verdo_fetch_oldest_to_newest_so_newer_month_wins_overlap() -> None:
    """When two monthly queries overlap on a boundary day, the newer month's value must win."""
    def handler(method: str, url: str, call: dict) -> _FakeHttpResp:  # noqa: ARG001
        if "dr-usercontracts" in url:
            return _FakeHttpResp(
                url,
                {"result": {"count": 1, "data": [{"id": 900001, "contractnumber": DEMO_CONTRACT, "types": "Varme", "active": "1"}]}},
            )
        if url == f"{PORTAL_URL}mit-forbrug":
            return _FakeHttpResp(url, f'<meta name="me" content="{DEMO_TOKEN}">')
        p = call["params"]
        res, measure = p["resolution"], p["measure"]
        if res == "year":
            return _FakeHttpResp(url, _chart_payload([("2026-01-01T00:00:00", 1000.0 if measure == "energy" else 20.0)], unit="kWh" if measure == "energy" else "m3"))
        if res == "month":
            return _FakeHttpResp(url, _chart_payload([("2026-11-01T00:00:00", 500.0 if measure == "energy" else 10.0)], unit="kWh" if measure == "energy" else "m3"))
        if res == "week":
            if measure == "energy":
                # October query returns stale 10.0 for Nov 1; November query returns authoritative 42.0
                if p["inclusivefrom"].startswith("2026-09-30") or p["inclusivefrom"].startswith("2026-10-01"):
                    return _FakeHttpResp(url, _chart_payload([(_cph_iso(date(2026, 11, 1)), 10.0)], unit="kWh"))
                return _FakeHttpResp(url, _chart_payload([(_cph_iso(date(2026, 11, 1)), 42.0)], unit="kWh"))
            return _FakeHttpResp(url, _chart_payload([], unit="m3", nodata_code=2))
        return _FakeHttpResp(url, _chart_payload([], unit="kWh", nodata_code=2))

    sess = FakeVerdoHttpSession(handler)
    client = VerdoClient(PORTAL_URL, session=sess, user_token=DEMO_TOKEN, retry_delay=0)
    fetched = client.fetch(date(2026, 11, 10), first_sync=False)
    by_day = {r["date"]: r["kwh"] for r in fetched["daily_rows"]}
    assert by_day["2026-11-01"] == 42.0


@pytest.mark.asyncio
async def test_verdo_client_async_fetch_uses_aiohttp_and_transfers_cookies() -> None:
    """VerdoClient.async_fetch works natively with async aiohttp & asyncio.sleep contract polling."""
    import http.cookiejar
    from kmd_easy_energy.api.http_resilience import RetryPolicy

    contract_calls = {"n": 0}

    class _FakeAioResp:
        def __init__(self, status: int, body: str, url: str) -> None:
            self.status = status
            self._body = body
            self.url = url
            self.headers: dict[str, str] = {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def text(self) -> str:
            return self._body

    class _FakeAioSession:
        def get(self, url: str, **kw):
            params = kw.get("params") or {}
            if "dr-usercontracts" in url:
                contract_calls["n"] += 1
                if contract_calls["n"] == 1:
                    return _FakeAioResp(200, json.dumps({"result": {"count": 0, "data": []}}), url)
                return _FakeAioResp(
                    200,
                    json.dumps({"result": {"count": 1, "data": [{"id": 900001, "contractnumber": DEMO_CONTRACT, "types": "Varme", "active": "1"}]}}),
                    url,
                )
            if url == f"{PORTAL_URL}mit-forbrug":
                return _FakeAioResp(200, f'<meta name="me" content="{DEMO_TOKEN}">', url)
            res = params.get("resolution")
            measure = params.get("measure")
            if res == "year":
                return _FakeAioResp(200, json.dumps(_chart_payload([("2026-01-01T00:00:00", 5000.0 if measure == "energy" else 100.0)], unit="kWh" if measure == "energy" else "m3")), url)
            if res == "month":
                return _FakeAioResp(200, json.dumps(_chart_payload([("2026-11-01T00:00:00", 500.0 if measure == "energy" else 10.0)], unit="kWh" if measure == "energy" else "m3")), url)
            if res == "week" and measure == "energy":
                return _FakeAioResp(200, json.dumps(_chart_payload([(_cph_iso(date(2026, 11, 27)), 33.5)], unit="kWh")), url)
            return _FakeAioResp(200, json.dumps(_chart_payload([], unit="kWh", nodata_code=2)), url)

    client = VerdoClient(
        PORTAL_URL,
        user_token=DEMO_TOKEN,
        retry_delay=0.0,
        contract_poll_interval=0.0,
    )
    cookie = http.cookiejar.Cookie(
        version=0, name="ASP.NET_SessionId", value="s123", port=None, port_specified=False,
        domain="selvbetjening.verdo.dk", domain_specified=True, domain_initial_dot=False,
        path="/", path_specified=True, secure=True, expires=None, discard=True,
        comment=None, comment_url=None, rest={}, rfc2109=False,
    )
    client.session.cj.set_cookie(cookie)
    # Verify cookie transfer helper populates aiohttp CookieJar
    import aiohttp as _aiohttp
    from yarl import URL as _URL

    jar = _aiohttp.CookieJar()
    client._transfer_cookies_to_jar(jar)
    assert jar.filter_cookies(_URL(PORTAL_URL))["ASP.NET_SessionId"].value == "s123"

    fetched = await client.async_fetch(
        _FakeAioSession(),
        TODAY,
        first_sync=False,
        retry_policy=RetryPolicy(max_attempts=2, base_delay=0.0, jitter=0.0),
    )
    assert contract_calls["n"] == 2
    assert fetched["energy_source"] == "direct"
    assert fetched["daily_rows"] == [{"date": "2026-11-27", "kwh": 33.5}]


def test_verdo_timeout_reraises_drop_raw_cause() -> None:
    from kmd_easy_energy.api.verdo_client import _follow_redirects_and_forms

    secret = "raw-verdo-timeout-secret"
    timeout_err = TimeoutError(f"timed out with token={secret}")

    # 1. meta-refresh GET timeout
    meta_resp = SimpleNamespace(
        url=PORTAL_URL,
        text='<meta http-equiv="refresh" content="0;url=https://selvbetjening.verdo.dk/next">',
    )
    sess_meta = MagicMock()
    sess_meta.get.side_effect = timeout_err
    with pytest.raises(VerdoError) as exc_info:
        _follow_redirects_and_forms(sess_meta, meta_resp, timeout=5)
    assert exc_info.value.__cause__ is None
    assert secret not in str(exc_info.value)

    # 2. auto GET form timeout
    get_resp = SimpleNamespace(
        url=PORTAL_URL,
        text='<form method="get" action="https://netseidbroker.dk/auth"><input name="x" value="1"></form>',
    )
    sess_get = MagicMock()
    sess_get.get.side_effect = timeout_err
    with pytest.raises(VerdoError) as exc_info:
        _follow_redirects_and_forms(sess_get, get_resp, timeout=5)
    assert exc_info.value.__cause__ is None
    assert secret not in str(exc_info.value)

    # 3. auto POST form timeout
    post_resp = SimpleNamespace(
        url=PORTAL_URL,
        text=(
            '<body onload="document.forms[0].submit()">'
            '<form method="post" action="https://selvbetjening.verdo.dk/cb">'
            '<input type="hidden" name="code" value="abc"></form></body>'
        ),
    )
    sess_post = MagicMock()
    sess_post.post.side_effect = timeout_err
    with pytest.raises(VerdoError) as exc_info:
        _follow_redirects_and_forms(sess_post, post_resp, timeout=5)
    assert exc_info.value.__cause__ is None
    assert secret not in str(exc_info.value)

    # 4. VerdoMitIDAuthenticator.finalize_and_get_session signin callback timeout
    auth = VerdoMitIDAuthenticator.__new__(VerdoMitIDAuthenticator)
    auth.portal_url = PORTAL_URL
    auth.timeout = 5
    auth._signin_url = f"{PORTAL_URL}signin-oidc"
    auth._signin_referer = "https://netseidbroker.dk/"
    auth._signin_payload = {}
    auth.mitid_client = MagicMock(
        complete_app_authentication=MagicMock(),
        finalize_authentication_and_get_authorization_code=MagicMock(return_value="code-1"),
    )
    auth.session = MagicMock()
    auth.session.post.side_effect = timeout_err
    with pytest.raises(VerdoError) as exc_info:
        auth.finalize_and_get_session()
    assert exc_info.value.__cause__ is None
    assert secret not in str(exc_info.value)

    # 5. VerdoClient.login_password email POST timeout
    email_page = SimpleNamespace(
        url="https://login.verdo.dk/step1",
        text='<form action="/step1" method="post"><input type="email" name="email"></form>',
        raise_for_status=lambda: None,
    )
    sess_pw1 = MagicMock()
    sess_pw1.get.return_value = email_page
    sess_pw1.post.side_effect = timeout_err
    with pytest.raises(VerdoError) as exc_info:
        VerdoClient(PORTAL_URL, DEMO_EMAIL, DEMO_PASS, session=sess_pw1, retry_delay=0.0).login_password()
    assert exc_info.value.__cause__ is None
    assert secret not in str(exc_info.value)

    # 6. VerdoClient.login_password password POST timeout
    pw_page = SimpleNamespace(
        url="https://login.verdo.dk/step2",
        text='<form action="/step2" method="post"><input type="password" name="Password"></form>',
        raise_for_status=lambda: None,
    )
    sess_pw2 = MagicMock()
    sess_pw2.get.return_value = email_page
    sess_pw2.post.side_effect = [pw_page, timeout_err]
    with pytest.raises(VerdoError) as exc_info:
        VerdoClient(PORTAL_URL, DEMO_EMAIL, DEMO_PASS, session=sess_pw2, retry_delay=0.0).login_password()
    assert exc_info.value.__cause__ is None
    assert secret not in str(exc_info.value)
