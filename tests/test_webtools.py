"""Tests for the KMD EnergyKey / Webtools 3 backend, cooling (ΔT), flow & diagnostics."""

from __future__ import annotations

import json
import ssl
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import aiohttp
import pytest
from homeassistant.helpers.redact import async_redact_data

from kmd_easy_energy.api.webtools_client import (
    WebtoolsClient,
    WebtoolsError,
    WebtoolsLoginError,
    build_webtools_ssl_context,
    local_midnight_ms,
    normalize_webtools_url,
    prescale_energy_factor,
    select_views,
)
from kmd_easy_energy.config_flow import (
    CUSTOM_WEBTOOLS,
    KMDEasyEnergyConfigFlow,
    KMDEasyEnergyOptionsFlow,
    webtools_unique_id,
)
from kmd_easy_energy.const import (
    AUTO_SYNC_BACKENDS,
    BACKEND_WEBTOOLS,
    CONF_AUTO_SYNC,
    CONF_AUTO_SYNC_HOUR,
    CONF_BACKEND,
    CONF_PORTAL_URL,
    CONF_UTILITY,
    CONF_UTILITY_ID,
    CONF_WT_ITEM_CATEGORY,
    CONF_WT_ITEM_ID,
    CONF_WT_PASSWORD,
    CONF_WT_USERNAME,
)
from kmd_easy_energy.diagnostics import TO_REDACT, async_get_config_entry_diagnostics
from kmd_easy_energy.sensor import KMDCoolingSensor, KMDOverviewSensor, sensors_for
from kmd_easy_energy.webtools_mapping import apply_webtools_data

CPH_TZ = ZoneInfo("Europe/Copenhagen")

PORTAL_URL = "https://webtools.example-forsyning.dk/"
METER_ID = "1000001$200000001"
METER_ID_2 = "1000001$200000002"
OLD_METER_ID = "1000001$100000000"
SERIES_ENERGY = f"{METER_ID}$energyCase$3000001$usageConsumption$district_heating"
SERIES_COOLING = f"{METER_ID}$energyCase$3000001$cooling$district_heating"
USERNAME = "demo_user"
PASSWORD = "demo_pass_secret"
TODAY = date(2026, 11, 25)

FRB_UTILITY = {
    "id": "frederiksberg-forsyning",
    "name": "Frederiksberg Forsyning",
    "city": "Frederiksberg",
    "portal_url": "https://webtools.frb-forsyning.dk/",
    "status": "pending_test",
    "backend": BACKEND_WEBTOOLS,
    "latitude": 55.679,
    "longitude": 12.534,
}


def _hour_dps(d: date, *, neg_hour: int | None = None, incomplete_hour: int | None = None) -> list[dict]:
    base = datetime(d.year, d.month, d.day, tzinfo=CPH_TZ)
    dps = []
    for h in range(24):
        s_dt = base + timedelta(hours=h)
        e_dt = s_dt + timedelta(hours=1)
        if incomplete_hour == h:
            dps.append(
                {
                    "start": int(s_dt.timestamp() * 1000),
                    "end": int(e_dt.timestamp() * 1000),
                    "value": 0,
                    "complete": False,
                    "null": True,
                }
            )
            continue
        val = -0.0019 if neg_hour == h else 0.002
        dps.append(
            {
                "start": int(s_dt.timestamp() * 1000),
                "end": int(e_dt.timestamp() * 1000),
                "value": val,
                "complete": True,
                "null": False,
            }
        )
    return dps


def _day_dps(dates: list[tuple[date, float, bool]]) -> list[dict]:
    out = []
    for d, val, ok in dates:
        s_ms = local_midnight_ms(d)
        e_ms = local_midnight_ms(d + timedelta(days=1))
        out.append(
            {
                "start": s_ms,
                "end": e_ms,
                "value": val,
                "complete": ok,
                "null": not ok,
            }
        )
    return out


class _FakeCookieJar:
    def __init__(self) -> None:
        self.cookies: dict[str, str] = {}

    def update_cookies(self, cookies: dict[str, str], response_url=None) -> None:  # noqa: ARG002
        self.cookies.update(cookies)


class _FakeResponse:
    def __init__(self, status: int, body) -> None:
        self.status = status
        self._body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    async def text(self) -> str:
        if isinstance(self._body, str):
            return self._body
        return json.dumps(self._body)

    async def json(self, content_type=None):  # noqa: ARG002
        if isinstance(self._body, str):
            return json.loads(self._body)
        return self._body


class FakeWebtoolsSession:
    """In-memory aiohttp ClientSession stub matching Webtools 3 HTTP semantics."""

    def __init__(self, handler=None) -> None:
        self.calls: list[dict] = []
        self.cookie_jar = _FakeCookieJar()
        self._handler = handler

    def request(self, method: str, url: str, *, params=None, data=None, headers=None, timeout=None):
        call = {
            "method": method,
            "url": url,
            "params": dict(params or {}),
            "data": dict(data or {}) if isinstance(data, dict) else data,
            "headers": dict(headers or {}),
        }
        self.calls.append(call)
        if self._handler is not None:
            status, body = self._handler(method, url, call)
            return _FakeResponse(status, body)
        return _FakeResponse(404, {})


def _sample_handler(*, penalty_type: str = "Cooling", hidden_volume: bool = True, days_gap: bool = False):
    nov_dates = [
        (date(2026, 11, d), 0.050 + d * 0.001, True) for d in range(1, 18)
    ] + [
        (date(2026, 11, 22), 0.005, False),  # incomplete lag day -> skipped
        (date(2026, 11, 25), 0.060, True),   # today -> skipped (< today_iso)
    ]
    if days_gap:
        nov_dates = [(date(2026, 11, d), 0.045, True) for d in range(1, 10)]
    nov_cool = [(date(2026, 11, d), 20.0 + (d % 4) * 0.5, True) for d in range(1, 18)]
    temp_series_id = (
        SERIES_COOLING
        if penalty_type == "Cooling"
        else f"{METER_ID}$energyCase$3000001$returnTemperature$district_heating"
    )

    def handler(method: str, url: str, call: dict):
        if url.endswith("/wts/login"):
            if call["data"].get("password") != PASSWORD:
                return 500, {
                    "errorCode": 902,
                    "errorMsg": "Invalid login for username ''",
                    "metadata": {},
                }
            return 200, {"sessionId": "wt3-tok-123", "languageId": "da-dk", "alias": True}
        if url.endswith("/wts/logout"):
            return 200, {}
        if url.endswith("/wts/itemGroups"):
            return 200, [
                {
                    "id": "grp-1",
                    "street": "Hemmelig Vej 99",
                    "zipCode": "2000",
                    "city": "Frederiksberg",
                    "items": [
                        {
                            "id": OLD_METER_ID,
                            "itemType": "district_heating",
                            "itemCategory": "EnergyKeyMeter",
                            "active": False,
                            "customName": "Gammel måler",
                        },
                        {
                            "id": "water-99",
                            "itemType": "water",
                            "itemCategory": "EnergyKeyMeter",
                            "active": True,
                        },
                        {
                            "id": METER_ID,
                            "itemType": "district_heating",
                            "itemCategory": "EnergyKeyMeter",
                            "active": True,
                            "customName": "Privat Adresse",
                            "location": "Kælder",
                        },
                    ],
                }
            ]
        if "/wts/item/" in url:
            return 200, {
                "id": METER_ID,
                "active": True,
                "series": [
                    {
                        "id": SERIES_ENERGY,
                        "seriesType": "usageConsumption",
                        "visible": True,
                        "prescaleUnits": [
                            {"id": "mega@energy_watt", "prescale": "mega", "unit": "energy_watt"}
                        ],
                    },
                    {
                        "id": SERIES_COOLING,
                        "seriesType": "cooling",
                        "visible": True,
                        "prescaleUnits": [
                            {"id": "none@celcius", "prescale": "none", "unit": "celcius"}
                        ],
                    },
                ],
            }
        if "/wts/overviewDistrictHeating/" in url:
            return 200, {
                "temperatureValue": 20.0959,
                "temperatureLowLimit": 26,
                "temperatureHighLimit": 36,
                "penaltyType": penalty_type,
                "consumptionActual": 21.133,
                "consumptionExpected": 23.782,
                "consumptionPrescaleUnit": {
                    "id": "mega@energy_watt",
                    "prescale": "mega",
                    "unit": "energy_watt",
                },
                "start": local_midnight_ms(date(2026, 1, 1)),
                "end": local_midnight_ms(date(2026, 11, 1)),
            }
        if "/wts/consumptionView/list/" in url:
            return 200, [
                {
                    "id": 9045,
                    "name": "Energi",
                    "visible": True,
                    "unit": {"id": "mega@energy_watt", "prescale": "mega", "unit": "energy_watt"},
                    "zoomLevels": [{"id": "day_by_hours"}, {"id": "month_by_days"}],
                    "series": [{"id": SERIES_ENERGY, "seriesType": "usageConsumption"}],
                },
                {
                    "id": 9055,
                    "name": "Volumen",
                    "visible": not hidden_volume,
                    "unit": {"id": "none@cubic_meter", "prescale": "none", "unit": "cubic_meter"},
                    "zoomLevels": [{"id": "month_by_days"}],
                    "series": [{"id": "vol", "seriesType": "usageConsumptionSecondary"}],
                },
                {
                    "id": 9061,
                    "name": "Afkøling" if penalty_type == "Cooling" else "Returtemperatur",
                    "visible": True,
                    "unit": {"id": "none@celcius", "prescale": "none", "unit": "celcius"},
                    "zoomLevels": [{"id": "month_by_days"}],
                    "series": [
                        {
                            "id": temp_series_id,
                            "seriesType": "cooling" if penalty_type == "Cooling" else "returnTemperature",
                        }
                    ],
                },
            ]
        if url.endswith("/wts/consumptionView/data"):
            form = call["data"] or {}
            vid = str(form.get("viewId"))
            zl = form.get("zoomLevel")
            start_ms = int(form.get("start") or 0)
            s_day = datetime.fromtimestamp(start_ms / 1000.0, tz=CPH_TZ).date()
            if vid == "9045" and zl == "month_by_days":
                if s_day.year == 2026 and s_day.month == 11:
                    dps = _day_dps(nov_dates)
                elif s_day.year == 2026 and s_day.month == 10:
                    dps = _day_dps([(date(2026, 10, d), 0.040, True) for d in range(1, 32)])
                else:
                    dps = []
                return 200, {
                    "series": [
                        {
                            "key": f"{SERIES_ENERGY}$0",
                            "serieData": {"seriesId": SERIES_ENERGY, "datapoints": dps},
                        }
                    ]
                }
            if vid == "9045" and zl == "day_by_hours":
                dps = _hour_dps(
                    s_day,
                    neg_hour=12 if s_day == date(2026, 11, 17) else None,
                    incomplete_hour=None,
                )
                return 200, {
                    "series": [
                        {
                            "key": f"{SERIES_ENERGY}$0",
                            "serieData": {"seriesId": SERIES_ENERGY, "datapoints": dps},
                        }
                    ]
                }
            if vid == "9061" and zl == "month_by_days":
                dps = _day_dps(nov_cool) if (s_day.year == 2026 and s_day.month == 11) else []
                return 200, {
                    "series": [
                        {
                            "key": f"{temp_series_id}$0",
                            "serieData": {"seriesId": temp_series_id, "datapoints": dps},
                        }
                    ]
                }
        return 404, {}

    return handler


# ------------------------------------------------------------------ client & TLS


def test_webtools_ssl_context_is_strict_and_loads_godaddy_r1() -> None:
    ctx = build_webtools_ssl_context()
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True
    assert ctx.cert_store_stats().get("x509_ca", 0) > 0


def test_url_normalization_and_unit_prescaling() -> None:
    assert normalize_webtools_url("webtools.frb-forsyning.dk/overblik/") == "https://webtools.frb-forsyning.dk"
    assert normalize_webtools_url("https://webtools.example.dk/foo") == "https://webtools.example.dk"
    with pytest.raises(WebtoolsError):
        normalize_webtools_url("")
    assert prescale_energy_factor("mega@energy_watt") == 1000.0
    assert prescale_energy_factor("kilo@energy_watt") == 1.0
    assert prescale_energy_factor("none@energy_watt") == 0.001
    assert prescale_energy_factor("giga@energy_watt") == 1_000_000.0
    assert prescale_energy_factor("giga@energy_joule") == pytest.approx(1.0 / 0.0036)
    assert prescale_energy_factor("mega@energy_joule") == pytest.approx(1.0 / 3.6)
    assert prescale_energy_factor("kilo@energy_joule") == pytest.approx(1.0 / 3600.0)


@pytest.mark.asyncio
async def test_login_handles_error_code_902_on_http_500_and_401() -> None:
    sess_bad = FakeWebtoolsSession(_sample_handler())
    with pytest.raises(WebtoolsLoginError):
        await WebtoolsClient(PORTAL_URL, USERNAME, "wrong", session=sess_bad).async_login()

    sess_401 = FakeWebtoolsSession(lambda m, u, c: (401, {}))
    with pytest.raises(WebtoolsLoginError):
        await WebtoolsClient(PORTAL_URL, USERNAME, PASSWORD, session=sess_401).async_login()


@pytest.mark.asyncio
async def test_client_session_headers_cookies_and_logout_on_error() -> None:
    sess = FakeWebtoolsSession(_sample_handler())
    client = WebtoolsClient(PORTAL_URL, USERNAME, PASSWORD, session=sess)
    login_info = await client.async_login()
    assert login_info == {"has_session": True, "language_id": "da-dk"}
    assert sess.cookie_jar.cookies.get("wt3SessionId") == "wt3-tok-123"
    meters = await client.async_get_meters()
    # Active district_heating only, PII keys stripped
    assert meters == [
        {
            "id": METER_ID,
            "category": "EnergyKeyMeter",
            "active": True,
            "item_type": "district_heating",
        }
    ]
    dumped = json.dumps(meters)
    assert "Hemmelig Vej" not in dumped and "Privat Adresse" not in dumped and "Kælder" not in dumped
    item_call = [c for c in sess.calls if "/wts/itemGroups" in c["url"]][0]
    assert item_call["headers"]["Session-Id"] == "wt3-tok-123"
    assert item_call["headers"]["X-Requested-With"] == "XMLHttpRequest"

    # Logout MUST be called even when an error interrupts async_fetch
    def failing_handler(method: str, url: str, call: dict):
        if url.endswith("/wts/login"):
            return 200, {"sessionId": "tok-err", "languageId": "da-dk"}
        if url.endswith("/wts/itemGroups"):
            return 200, [{"items": [{"id": METER_ID, "itemType": "district_heating", "active": True}]}]
        if "/wts/overviewDistrictHeating/" in url:
            return 401, {}
        if url.endswith("/wts/logout"):
            return 200, {}
        return 200, {}

    sess2 = FakeWebtoolsSession(failing_handler)
    with pytest.raises(WebtoolsLoginError):
        await WebtoolsClient(PORTAL_URL, USERNAME, PASSWORD, session=sess2).async_fetch(TODAY)
    assert any(c["url"].endswith("/wts/logout") for c in sess2.calls)


def test_select_views_dynamic_resolution() -> None:
    views = [
        {
            "id": 9045,
            "name": "Energi",
            "visible": True,
            "unit": {"id": "mega@energy_watt", "prescale": "mega", "unit": "energy_watt"},
            "zoomLevels": [{"id": "day_by_hours"}, {"id": "month_by_days"}],
            "series": [{"seriesType": "usageConsumption"}],
        },
        {
            "id": 9055,
            "name": "Volumen",
            "visible": False,
            "unit": {"id": "none@cubic_meter", "prescale": "none", "unit": "cubic_meter"},
            "zoomLevels": [{"id": "month_by_days"}],
            "series": [{"seriesType": "usageConsumptionSecondary"}],
        },
        {
            "id": 9061,
            "name": "Temperatur",
            "visible": True,
            "unit": {"id": "none@celcius", "prescale": "none", "unit": "celcius"},
            "zoomLevels": [{"id": "month_by_days"}],
            "series": [{"seriesType": "unknownTemp"}],
        },
    ]
    sel = select_views(views, {"series": []})
    assert sel["energy"]["view_id"] == "9045"
    assert sel["energy"]["factor"] == 1000.0
    assert "volume" not in sel  # hidden volume excluded
    assert "temp_unknown" in sel


@pytest.mark.asyncio
async def test_client_fetch_and_january_prev_dec_cooling() -> None:
    sess = FakeWebtoolsSession(_sample_handler())
    fetched = await WebtoolsClient(PORTAL_URL, USERNAME, PASSWORD, session=sess).async_fetch(
        TODAY, first_sync=True
    )
    assert any(c["url"].endswith("/wts/logout") for c in sess.calls)
    daily_dates = {r["date"]: r for r in fetched["daily_rows"]}
    assert "2026-11-22" not in daily_dates  # complete=False skipped
    assert "2026-11-25" not in daily_dates  # today excluded
    assert daily_dates["2026-11-01"]["kwh"] == pytest.approx(51.0)
    assert fetched["daily_cooling"]["2026-11-01"] == pytest.approx(20.5)
    assert fetched["hourly_intervals"]
    assert all(it["kwh"] >= 0 for it in fetched["hourly_intervals"])  # negative hourly meter corrections rejected

    # Verify January first_sync fetches (2027, 1) AND (2026, 12) for cooling/temp_months
    jan_calls: list[tuple[int, int]] = []

    def jan_handler(method: str, url: str, call: dict):
        status, body = _sample_handler()(method, url, call)
        if url.endswith("/wts/consumptionView/data") and str((call["data"] or {}).get("viewId")) == "9061":
            s_ms = int(call["data"]["start"])
            d = datetime.fromtimestamp(s_ms / 1000.0, tz=CPH_TZ).date()
            jan_calls.append((d.year, d.month))
        return status, body

    sess_jan = FakeWebtoolsSession(jan_handler)
    await WebtoolsClient(PORTAL_URL, USERNAME, PASSWORD, session=sess_jan).async_fetch(
        date(2027, 1, 10), first_sync=True
    )
    assert (2027, 1) in jan_calls and (2026, 12) in jan_calls


# ------------------------------------------------------------------ mapping & sensors


@pytest.mark.asyncio
async def test_mapping_cooling_separation_hourly_clamp_and_forecast() -> None:
    sess = FakeWebtoolsSession(_sample_handler(penalty_type="Cooling", hidden_volume=True))
    fetched = await WebtoolsClient(PORTAL_URL, USERNAME, PASSWORD, session=sess).async_fetch(
        TODAY, first_sync=True
    )
    state: dict = {}
    apply_webtools_data(state, fetched, TODAY)

    # Cooling kept strictly separate from return_temp
    assert not state["return_temp"].get("annual")
    assert "latest" not in state["return_temp"]
    assert state["cooling"]["annual"]["2026"] == 20.1
    assert state["cooling"]["low_limit"] == 26.0
    assert state["cooling"]["high_limit"] == 36.0
    assert state["cooling"]["penalty_type"] == "Cooling"
    assert state["cooling"]["monthly_2026"]["Nov"] > 0

    # Hourly intervals feed 24h card profile clamped >= 0, while hourly_kwh stays [] for Energy stats
    assert state["hourly_kwh"] == []
    assert len(state["hourly"]["kwh"]) == 24
    assert all(v >= 0.0 for v in state["hourly"]["kwh"])

    # Forecast from overviewDistrictHeating
    assert state["forecast"]["expected_kwh"] == 21133
    assert state["forecast"]["budget_kwh"] == 23782
    assert "2026" in state["forecast"]["period"]

    # Detected optional capabilities
    assert state["webtools"]["detected"] == ["cooling", "forecast", "hourly"]


@pytest.mark.asyncio
async def test_mapping_return_temperature_penalty_portal() -> None:
    sess = FakeWebtoolsSession(_sample_handler(penalty_type="ReturnTemperature", hidden_volume=False))
    fetched = await WebtoolsClient(PORTAL_URL, USERNAME, PASSWORD, session=sess).async_fetch(
        TODAY, first_sync=True
    )
    state: dict = {}
    apply_webtools_data(state, fetched, TODAY)
    assert state["cooling"] == {}
    assert state["return_temp"]["annual"]["2026"] == pytest.approx(20.7)
    assert "temperatures" in state["webtools"]["detected"]
    assert "cooling" not in state["webtools"]["detected"]

    # Overview return temp fallback applies when daily rows omit temp_return
    state_fallback: dict = {}
    fetched_no_daily_rt = {
        **fetched,
        "daily_rows": [{"date": "2026-11-01", "days": 1, "kwh": 51.0}],
    }
    apply_webtools_data(state_fallback, fetched_no_daily_rt, TODAY)
    assert state_fallback["return_temp"]["annual"]["2026"] == 20.1
    assert state_fallback["cooling"] == {}


def test_kmd_cooling_sensor_and_overview_attributes() -> None:
    coord = MagicMock()
    coord.last_sync = None
    coord.data = {
        "backend": BACKEND_WEBTOOLS,
        "data_source": "KMD EnergyKey / Webtools",
        "capabilities": ["auto_sync", "cooling", "cost", "daily", "forecast", "hourly", "monthly"],
        "cooling": {
            "latest": 20.1,
            "latest_date": "2026-11-17",
            "annual": {"2026": 20.1},
            "low_limit": 26,
            "high_limit": 36,
            "period": "01.01.2026 - 01.11.2026",
            "penalty_type": "Cooling",
        },
        "return_temp": {},
    }
    coord.backend_capabilities = frozenset({"cooling", "hourly", "daily", "monthly", "forecast"})
    coord.capabilities = MagicMock(return_value=set(coord.data["capabilities"]))
    entry = SimpleNamespace(entry_id="e_frb", title="Frederiksberg")

    created = {type(s).__name__: s for s in sensors_for(coord, entry)}
    assert "KMDCoolingSensor" in created
    assert "KMDReturnTempSensor" not in created
    cool_sensor: KMDCoolingSensor = created["KMDCoolingSensor"]
    assert cool_sensor.native_value == 20.1
    assert cool_sensor.extra_state_attributes["low_limit"] == 26
    assert cool_sensor.extra_state_attributes["high_limit"] == 36

    ov_sensor: KMDOverviewSensor = created["KMDOverviewSensor"]
    assert ov_sensor.extra_state_attributes["cooling"]["latest"] == 20.1


# ------------------------------------------------------------------ config flow


def _flow(utility: dict | None = None):
    flow = KMDEasyEnergyConfigFlow()
    flow.hass = MagicMock()
    flow.hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *a: fn(*a))
    flow.context = {"source": "user"}
    flow._selected_utility = dict(utility or FRB_UTILITY)
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    flow.async_create_entry = MagicMock(side_effect=lambda **kw: {"type": "create_entry", **kw})
    flow.async_show_form = MagicMock(side_effect=lambda **kw: {"type": "form", **kw})
    flow.async_update_reload_and_abort = MagicMock(side_effect=lambda e, **kw: {"type": "abort", **kw})
    return flow


@pytest.mark.asyncio
async def test_config_flow_frederiksberg_single_and_multi_meter_and_custom() -> None:
    flow = _flow(FRB_UTILITY)
    form = await flow.async_step_webtools()
    fields = [str(k) for k in form["data_schema"].schema]
    assert fields == ["webtools_username", "webtools_password", "location_name"]  # preset URL known

    meters_single = [{"id": METER_ID, "category": "EnergyKeyMeter", "active": True}]
    with patch("kmd_easy_energy.config_flow.async_validate_webtools", AsyncMock(return_value=meters_single)):
        res = await flow.async_step_webtools({CONF_WT_USERNAME: USERNAME, CONF_WT_PASSWORD: PASSWORD})
    assert res["type"] == "create_entry"
    assert res["data"][CONF_BACKEND] == BACKEND_WEBTOOLS
    assert res["data"][CONF_UTILITY_ID] == "frederiksberg-forsyning"
    assert res["data"][CONF_WT_ITEM_ID] == METER_ID
    assert res["options"] == {CONF_AUTO_SYNC: True, CONF_AUTO_SYNC_HOUR: 6, "sync_reminder": False}
    uid = flow.async_set_unique_id.await_args.args[0]
    assert uid == webtools_unique_id("https://webtools.frb-forsyning.dk/", USERNAME)
    assert USERNAME not in uid

    # Multi-meter account shows webtools_meter picker
    flow2 = _flow(FRB_UTILITY)
    meters_two = [
        {"id": METER_ID, "category": "EnergyKeyMeter", "active": True},
        {"id": METER_ID_2, "category": "EnergyKeyMeter", "active": True},
    ]
    with patch("kmd_easy_energy.config_flow.async_validate_webtools", AsyncMock(return_value=meters_two)):
        pick = await flow2.async_step_webtools({CONF_WT_USERNAME: USERNAME, CONF_WT_PASSWORD: PASSWORD})
    assert pick["type"] == "form" and pick["step_id"] == "webtools_meter"
    res2 = await flow2.async_step_webtools_meter({CONF_WT_ITEM_ID: METER_ID_2})
    assert res2["type"] == "create_entry"
    assert res2["data"][CONF_WT_ITEM_ID] == METER_ID_2

    # Custom webtools asks for portal_url and validates invalid URL
    flow3 = _flow(dict(CUSTOM_WEBTOOLS))
    form3 = await flow3.async_step_webtools()
    assert CONF_PORTAL_URL in [str(k) for k in form3["data_schema"].schema]
    bad = await flow3.async_step_webtools(
        {CONF_WT_USERNAME: USERNAME, CONF_WT_PASSWORD: PASSWORD, CONF_PORTAL_URL: "https://"}
    )
    assert bad["type"] == "form" and bad["errors"][CONF_PORTAL_URL] == "webtools_portal_required"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (WebtoolsLoginError("x"), "webtools_invalid_auth"),
        (WebtoolsError("x"), "webtools_cannot_connect"),
        (RuntimeError("x"), "unknown"),
    ],
)
async def test_config_flow_webtools_error_mapping(exc, expected) -> None:
    flow = _flow(FRB_UTILITY)
    with patch("kmd_easy_energy.config_flow.async_validate_webtools", AsyncMock(side_effect=exc)):
        res = await flow.async_step_webtools({CONF_WT_USERNAME: USERNAME, CONF_WT_PASSWORD: PASSWORD})
    assert res["type"] == "form" and res["errors"]["base"] == expected

    with patch("kmd_easy_energy.config_flow.async_validate_webtools", AsyncMock(return_value=[])):
        res_empty = await flow.async_step_webtools({CONF_WT_USERNAME: USERNAME, CONF_WT_PASSWORD: PASSWORD})
    assert res_empty["errors"]["base"] == "webtools_no_heat_meter"

    res_missing = await flow.async_step_webtools({CONF_WT_USERNAME: "", CONF_WT_PASSWORD: ""})
    assert res_missing["errors"]["base"] == "webtools_missing"


@pytest.mark.asyncio
async def test_reconfigure_webtools_keeps_blank_password_and_options_auto_sync() -> None:
    assert BACKEND_WEBTOOLS in AUTO_SYNC_BACKENDS
    entry = SimpleNamespace(
        entry_id="e_frb",
        title="Frederiksberg Forsyning",
        data={
            CONF_BACKEND: BACKEND_WEBTOOLS,
            CONF_UTILITY: "Frederiksberg Forsyning",
            CONF_UTILITY_ID: "frederiksberg-forsyning",
            CONF_PORTAL_URL: PORTAL_URL,
            CONF_WT_USERNAME: USERNAME,
            CONF_WT_PASSWORD: PASSWORD,
            CONF_WT_ITEM_ID: METER_ID,
            CONF_WT_ITEM_CATEGORY: "EnergyKeyMeter",
        },
        options={CONF_AUTO_SYNC: True, CONF_AUTO_SYNC_HOUR: 6},
    )
    flow = _flow(FRB_UTILITY)
    flow._get_reconfigure_entry = MagicMock(return_value=entry)
    with patch(
        "kmd_easy_energy.config_flow.async_validate_webtools",
        AsyncMock(return_value=[{"id": METER_ID, "category": "EnergyKeyMeter"}]),
    ) as val_mock:
        res = await flow.async_step_reconfigure_webtools(
            {CONF_WT_USERNAME: "new_user", CONF_WT_PASSWORD: "", CONF_PORTAL_URL: PORTAL_URL}
        )
    assert res["type"] == "abort"
    assert res["data_updates"][CONF_WT_PASSWORD] == PASSWORD
    assert res["data_updates"][CONF_WT_USERNAME] == "new_user"
    val_mock.assert_awaited_once()

    opt_flow = KMDEasyEnergyOptionsFlow()
    opt_flow.hass = MagicMock()
    opt_flow._config_entry = entry
    # Use property-compatible mock when running standalone outside full HA flow manager
    with patch.object(KMDEasyEnergyOptionsFlow, "config_entry", new=entry, create=True):
        opt_form = await opt_flow.async_step_init()
    opt_fields = [str(k) for k in opt_form["data_schema"].schema]
    assert CONF_AUTO_SYNC in opt_fields and CONF_AUTO_SYNC_HOUR in opt_fields


# ------------------------------------------------------------------ coordinator & diagnostics


@pytest.mark.asyncio
async def test_coordinator_webtools_sync_and_diagnostics_redaction(tmp_path: Path) -> None:
    from kmd_easy_energy.coordinator import KMDEasyEnergyCoordinator
    from test_coordinator import FakeStore, make_coordinator

    store = FakeStore({})
    _, hass, entry, _ = make_coordinator(tmp_path, store=store)
    entry.data = {
        **entry.data,
        CONF_BACKEND: BACKEND_WEBTOOLS,
        CONF_UTILITY: "Frederiksberg Forsyning",
        CONF_UTILITY_ID: "frederiksberg-forsyning",
        CONF_PORTAL_URL: PORTAL_URL,
        CONF_WT_USERNAME: USERNAME,
        CONF_WT_PASSWORD: PASSWORD,
    }
    entry.options = {CONF_AUTO_SYNC: True, CONF_AUTO_SYNC_HOUR: 6, "sync_reminder": False}
    with patch("kmd_easy_energy.coordinator.store_for", return_value=store):
        coord = KMDEasyEnergyCoordinator(hass, entry, PORTAL_URL)
    assert coord.is_webtools is True
    assert coord.uses_mitid is False
    assert coord.data_source == "KMD EnergyKey / Webtools"

    sess = FakeWebtoolsSession(_sample_handler())
    with patch.object(
        coord,
        "_make_webtools_client",
        return_value=WebtoolsClient(PORTAL_URL, USERNAME, PASSWORD, session=sess),
    ), patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=TODAY):
        await coord.async_sync_webtools()

    assert store.data["cooling"]["annual"]["2026"] == 20.1
    assert store.data["forecast"]["expected_kwh"] == 21133
    assert store.data["daily_stat_kwh"]
    assert hass.config_entries.async_update_entry.called

    # Diagnostics redact credentials & meter IDs while preserving non-PII summary
    diag_entry = SimpleNamespace(
        entry_id="e_frb",
        title="Frederiksberg Forsyning",
        unique_id="webtools:example:abc",
        domain="kmd_easy_energy",
        version=1,
        data={
            CONF_BACKEND: BACKEND_WEBTOOLS,
            CONF_UTILITY: "Frederiksberg Forsyning",
            CONF_UTILITY_ID: "frederiksberg-forsyning",
            CONF_PORTAL_URL: PORTAL_URL,
            CONF_WT_USERNAME: USERNAME,
            CONF_WT_PASSWORD: PASSWORD,
            CONF_WT_ITEM_ID: METER_ID,
            "wt3SessionId": "wt3-tok-123",
            "sessionId": "wt3-tok-123",
        },
        options={},
    )
    hass.data = {"kmd_easy_energy": {"e_frb": SimpleNamespace(data=store.data)}}
    out = await async_get_config_entry_diagnostics(hass, diag_entry)
    dumped = json.dumps(out, default=str)
    for secret in (USERNAME, PASSWORD, METER_ID, "wt3-tok-123"):
        assert secret not in dumped
    wt_diag = out["coordinator"]["webtools"]
    assert wt_diag["energy_unit"] == "MWh"
    assert wt_diag["penalty_type"] == "Cooling"
    assert "cooling" in wt_diag["detected"]
    redacted_headers = async_redact_data({"Session-Id": "secret-hdr", "userId": "u1"}, TO_REDACT)
    assert redacted_headers["Session-Id"] == "**REDACTED**"
    assert redacted_headers["userId"] == "**REDACTED**"


def test_webtools_ssrf_url_validation_and_dst_fallback_averaging() -> None:
    from kmd_easy_energy.webtools_mapping import _hourly_profile

    for bad in (
        "http://webtools.frb-forsyning.dk",
        "https://localhost/",
        "https://127.0.0.1/",
        "https://10.0.0.1/",
        "https://ha.local/",
    ):
        with pytest.raises(WebtoolsError):
            normalize_webtools_url(bad)

    # Autumn DST fall-back (2026-10-25 has two 02:00 hours): hour=2 must average, not double
    store: dict[str, float] = {}
    for h in range(24):
        if h < 2:
            store[f"2026-10-25T{h:02d}:00:00+02:00"] = 1.0
        elif h == 2:
            store["2026-10-25T02:00:00+02:00"] = 2.0
            store["2026-10-25T02:00:00+01:00"] = 4.0
        else:
            store[f"2026-10-25T{h:02d}:00:00+01:00"] = 1.0
    prof = _hourly_profile(store, date(2026, 10, 26))
    assert prof["kwh"][2] == 3.0


@pytest.mark.asyncio
async def test_webtools_retries_502_and_volume_stops_early_after_2_empty_months() -> None:
    from kmd_easy_energy.api.http_resilience import RetryPolicy

    vol_months: list[int] = []
    flaky_calls = {"n": 0}
    base_handler = _sample_handler()

    def handler(method: str, url: str, call: dict):
        if url.endswith("/wts/itemGroups"):
            flaky_calls["n"] += 1
            if flaky_calls["n"] == 1:
                return (502, {"error": "bad gateway"})
        if url.endswith("/wts/consumptionView/list/"):
            status, views = base_handler(method, url, call)
            views = list(views) + [
                {
                    "id": 9099,
                    "name": "Volumen",
                    "visible": True,
                    "unit": {"id": "none@cubic_meter", "prescale": "NONE", "unit": "CUBIC_METER"},
                    "zoomLevels": [{"id": "month_by_days"}],
                    "series": [{"seriesType": "usageConsumption"}],
                }
            ]
            return (status, views)
        if url.endswith("/wts/consumptionView/data") and str((call["data"] or {}).get("viewId")) == "9099":
            s_ms = int(call["data"]["start"])
            mo = datetime.fromtimestamp(s_ms / 1000.0, tz=CPH_TZ).date().month
            vol_months.append(mo)
            if mo == 11:
                return (
                    200,
                    {
                        "series": [
                            {
                                "serieData": {
                                    "datapoints": [
                                        {"start": local_midnight_ms(date(2026, 11, 1)), "value": 1.2, "complete": True, "null": False}
                                    ]
                                }
                            }
                        ]
                    },
                )
            return (200, {"series": [{"serieData": {"datapoints": []}}]})
        return base_handler(method, url, call)

    sess = FakeWebtoolsSession(handler)
    client = WebtoolsClient(
        PORTAL_URL,
        USERNAME,
        PASSWORD,
        session=sess,
        retry_policy=RetryPolicy(max_attempts=3, base_delay=0.0, jitter=0.0),
    )
    fetched = await client.async_fetch(TODAY, first_sync=True)
    assert flaky_calls["n"] == 2
    # Nov (hit), Oct (empty #1), Sep (empty #2 -> early stop, never fetches Aug..Jan!)
    assert vol_months == [11, 10, 9]
    by_day = {r["date"]: r for r in fetched["daily_rows"]}
    assert by_day["2026-11-01"]["m3"] == 1.2


@pytest.mark.asyncio
async def test_webtools_explicit_copenhagen_date_conversion_under_utc() -> None:
    from datetime import datetime, timezone

    # 2026-10-31T23:00:00Z == 2026-11-01T00:00:00+01:00 (Europe/Copenhagen midnight).
    # Even if ms_to_local_dt returns a UTC-zoned datetime under TZ=UTC, explicit
    # .astimezone(CPH_TZ).date() must bucket every series on 2026-11-01 (not 2026-10-31).
    nov1_cph_midnight_ms = int(datetime(2026, 10, 31, 23, 0, tzinfo=timezone.utc).timestamp() * 1000)
    nov15_cph_midnight_ms = int(datetime(2026, 11, 14, 23, 0, tzinfo=timezone.utc).timestamp() * 1000)
    base_handler = _sample_handler(hidden_volume=False)

    def handler(method: str, url: str, call: dict):
        form = call.get("data") or {}
        if "/wts/overviewDistrictHeating/" in url:
            code, resp = base_handler(method, url, call)
            return (
                code,
                {
                    **resp,
                    "start": nov1_cph_midnight_ms,
                    "end": nov15_cph_midnight_ms,
                },
            )
        if url.endswith("/wts/consumptionView/data") and form.get("zoomLevel") == "month_by_days":
            mo = datetime.fromtimestamp(int(form.get("start") or 0) / 1000.0, tz=CPH_TZ).month
            if mo == 11:
                vid = str(form.get("viewId"))
                val = 0.042 if vid == "9045" else (28.5 if vid == "9061" else 1.4)
                return (
                    200,
                    {
                        "series": [
                            {
                                "key": f"{SERIES_ENERGY}$0",
                                "serieData": {
                                    "seriesId": SERIES_ENERGY,
                                    "datapoints": [
                                        {
                                            "start": nov1_cph_midnight_ms,
                                            "value": val,
                                            "complete": True,
                                            "null": False,
                                        }
                                    ],
                                },
                            }
                        ]
                    },
                )
            return (200, {"series": [{"serieData": {"datapoints": []}}]})
        return base_handler(method, url, call)

    def _utc_dt(ms: int | float) -> datetime:
        return datetime.fromtimestamp(float(ms) / 1000.0, tz=timezone.utc)

    sess = FakeWebtoolsSession(handler)
    with patch("kmd_easy_energy.api.webtools_client.ms_to_local_dt", side_effect=_utc_dt):
        fetched = await WebtoolsClient(PORTAL_URL, USERNAME, PASSWORD, session=sess).async_fetch(
            TODAY, first_sync=False
        )

    assert fetched["overview"]["period"] == "01.11.2026 - 15.11.2026"
    by_day = {r["date"]: r for r in fetched["daily_rows"]}
    assert "2026-10-31" not in by_day
    assert by_day["2026-11-01"]["kwh"] == 42.0  # 0.042 MWh (mega@energy_watt) -> 42.0 kWh
    assert by_day["2026-11-01"]["m3"] == 1.4
    assert fetched["daily_cooling"]["2026-11-01"] == 28.5


def test_webtools_overview_temp_respects_prior_year_period_on_jan1() -> None:
    jan1 = date(2027, 1, 1)
    rt_state = apply_webtools_data(
        {},
        {
            "daily_rows": [],
            "penalty_type": "ReturnTemperature",
            "overview": {
                "period": "01.01.2026 - 31.12.2026",
                "temperature_value": 31.2,
            },
        },
        jan1,
    )
    assert rt_state["return_temp"]["annual"]["2026"] == 31.2
    assert "2027" not in rt_state["return_temp"]["annual"]

    cool_state = apply_webtools_data(
        {},
        {
            "daily_rows": [],
            "penalty_type": "Cooling",
            "overview": {
                "period": "01.01.2026 - 31.12.2026",
                "temperature_value": 31.2,
            },
        },
        jan1,
    )
    assert cool_state["cooling"]["annual"]["2026"] == 31.2
    assert "2027" not in cool_state["cooling"]["annual"]
