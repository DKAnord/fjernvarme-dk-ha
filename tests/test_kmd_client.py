"""KMDClient against a mock aiohttp session (no real network)."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock

import pytest
from aiohttp import ClientResponseError

from kmd_easy_energy.api.kmd_client import KMDClient
from kmd_easy_energy.const import KMD_API_BASE


class FakeResp:
    def __init__(self, status: int, data, headers=None) -> None:
        self.status = status
        self._data = data
        self.headers = headers or {}
        self.request_info = MagicMock()
        self.history = ()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def raise_for_status(self):
        if self.status >= 400:
            raise ClientResponseError(
                self.request_info, self.history, status=self.status, message="error"
            )

    async def json(self):
        return self._data


class FakeSession:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.handlers: dict[str, FakeResp] = {}

    def set(self, method: str, suffix: str, resp: FakeResp) -> None:
        self.handlers[f"{method.upper()} {suffix}"] = resp

    def _handle(self, method: str, url: str, **kwargs) -> FakeResp:
        self.calls.append((method, url, kwargs))
        path = url[len(KMD_API_BASE) :] if url.startswith(KMD_API_BASE) else url
        key = f"{method.upper()} {path.split('?')[0]}"
        if key not in self.handlers:
            raise AssertionError(f"unexpected {key}; known={list(self.handlers)}")
        handler = self.handlers[key]
        if callable(handler):
            return handler(method, url, **kwargs)
        return handler

    def get(self, url: str, **kwargs) -> FakeResp:
        return self._handle("GET", url, **kwargs)

    def post(self, url: str, **kwargs) -> FakeResp:
        return self._handle("POST", url, **kwargs)


@pytest.mark.asyncio
async def test_get_profile_populates_customer_headers() -> None:
    session = FakeSession()
    session.set(
        "GET",
        "/api/profile/get",
        FakeResp(
            200,
            {"Customers": [{"CustomerId": "cid-1", "CustomerNumber": "cn-9"}]},
        ),
    )
    client = KMDClient(session, "tok", referer="https://minvarme.kredslob.dk/")
    data = await client.get_profile()
    assert data["Customers"][0]["CustomerId"] == "cid-1"
    assert client._customer_id == "cid-1"
    assert client._customer_number == "cn-9"
    auth = session.calls[0][2]["headers"]["Authorization"]
    assert auth == "Bearer tok"


@pytest.mark.asyncio
async def test_active_meters_include_units_and_401() -> None:
    session = FakeSession()
    session.set(
        "POST",
        "/api/meter/customerActiveMeters",
        FakeResp(401, {"error": "expired"}),
    )
    client = KMDClient(session, "tok", customer_id="c", customer_number="n")
    with pytest.raises(ClientResponseError) as err:
        await client.get_active_meters()
    assert err.value.status == 401
    body = session.calls[0][2]["json"]
    assert body == {"IncludeUnits": True}


@pytest.mark.asyncio
async def test_consumption_payload_shape() -> None:
    session = FakeSession()
    session.set(
        "POST",
        "/api/consumption/consumptionTimeSeries",
        FakeResp(200, {"Series": [{"Data": [{"DateFrom": "2026-11-01T00:00:00Z", "Value": 1, "IsComplete": True}]}]}),
    )
    client = KMDClient(session, "tok", customer_id="c", customer_number="n")
    unit = {"Id": 1, "Name": "kWh", "Decimals": 0}
    await client.get_consumption_timeseries(
        "inst", "mp", unit, 3, datetime(2026, 11, 1), datetime(2026, 11, 2)
    )
    payload = session.calls[0][2]["json"]
    assert payload["MeasurementPointId"] == "mp"
    assert payload["Unit"] == unit
    assert payload["Interval"] == "PT1H"
    assert payload["PriceData"] is False
    assert payload["ZoomLevel"] == 3
    assert payload["InstallationId"] == "inst"
    assert payload["DateFrom"].endswith("Z")
    assert payload["DateTo"].endswith("Z")


@pytest.mark.asyncio
async def test_balance_and_settlement_endpoints() -> None:
    session = FakeSession()
    session.set("GET", "/api/balancestatement/getbalance", FakeResp(200, {"Balance": 10.5}))
    session.set(
        "GET",
        "/api/customer/getcurrentsettlementperiod",
        FakeResp(200, {"DateFrom": "2026-01-01", "DateTo": "2026-12-31"}),
    )
    client = KMDClient(session, "tok", customer_id="c", customer_number="n")
    assert (await client.get_balance())["Balance"] == 10.5
    sp = await client.get_current_settlement_period()
    assert sp["DateFrom"].startswith("2026")


def test_format_api_dt_naive_and_aware() -> None:
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    from kmd_easy_energy.api.kmd_client import _format_api_dt

    naive = datetime(2026, 11, 1)
    assert _format_api_dt(naive) == "2026-11-01T00:00:00.000Z"
    # 00:00 Europe/Copenhagen on 1 Nov 2026 is 23:00 UTC on 31 Oct (CET, UTC+1)
    local_midnight = datetime(2026, 11, 1, 0, 0, tzinfo=ZoneInfo("Europe/Copenhagen"))
    assert _format_api_dt(local_midnight) == "2026-10-31T23:00:00.000Z"
    assert _format_api_dt(datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)) == "2026-11-01T00:00:00.000Z"


def test_local_day_utc_bounds_cet() -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from kmd_easy_energy.api.kmd_client import _local_day_utc_bounds

    start, end = _local_day_utc_bounds(datetime(2026, 11, 1))
    assert start.isoformat() == "2026-10-31T23:00:00+00:00"
    assert end.isoformat() == "2026-11-01T23:00:00+00:00"
    # DST-aware: 29 Mar 2026 is the CET->CEST transition in Denmark
    start_s, end_s = _local_day_utc_bounds(
        datetime(2026, 3, 29, tzinfo=ZoneInfo("Europe/Copenhagen"))
    )
    assert start_s.isoformat() == "2026-03-28T23:00:00+00:00"
    assert end_s.isoformat() == "2026-03-29T22:00:00+00:00"


@pytest.mark.asyncio
async def test_profile_with_two_kundeforhold_does_not_select_first() -> None:
    session = FakeSession()
    session.set(
        "GET",
        "/api/profile/get",
        FakeResp(
            200,
            {
                "Customers": [
                    {"CustomerId": "cust-el-synth", "CustomerNumber": "cn-el"},
                    {"CustomerId": "cust-heat-synth", "CustomerNumber": "cn-heat"},
                ]
            },
        ),
    )
    client = KMDClient(session, "tok", referer="https://example.invalid/")
    data = await client.get_profile()
    assert len(data["Customers"]) == 2
    assert client._customer_id is None
    assert client._customer_number is None


@pytest.mark.asyncio
async def test_discover_accounts_fetches_meters_per_kundeforhold() -> None:
    session = FakeSession()
    session.set(
        "GET",
        "/api/profile/get",
        FakeResp(
            200,
            {
                "Customers": [
                    {"CustomerId": "cust-el-synth", "CustomerNumber": "cn-el"},
                    {"CustomerId": "cust-heat-synth", "CustomerNumber": "cn-heat"},
                ]
            },
        ),
    )

    def meters_resp(method, url, **kwargs):
        headers = (kwargs.get("headers") or {})
        cid = headers.get("Customer-Id")
        if cid == "cust-el-synth":
            body = [
                {
                    "MeasurementPointId": "mp-el-synth",
                    "Type": "El",
                    "TypeCode": "E17",
                    "Units": [{"Name": "kWh"}],
                }
            ]
        elif cid == "cust-heat-synth":
            body = [
                {
                    "MeasurementPointId": "mp-heat-synth",
                    "Type": "Varme",
                    "Units": [{"Name": "kWh"}, {"Name": "m3"}],
                },
                {
                    "MeasurementPointId": "mp-water-synth",
                    "Type": "Vand",
                    "Units": [{"Name": "m3"}],
                },
            ]
        else:
            raise AssertionError(f"unexpected Customer-Id {cid}")
        return FakeResp(200, body)

    session.set("POST", "/api/meter/customerActiveMeters", meters_resp)
    client = KMDClient(session, "tok", referer="https://example.invalid/")
    accounts = await client.discover_accounts()
    assert len(accounts) == 2
    assert accounts[0]["customer_id"] == "cust-el-synth"
    assert accounts[0]["meters"][0]["Type"] == "El"
    assert accounts[1]["customer_id"] == "cust-heat-synth"
    assert [m["Type"] for m in accounts[1]["meters"]] == ["Varme", "Vand"]
    # Two meter POSTs, each with the matching customer header.
    meter_calls = [c for c in session.calls if c[0] == "POST"]
    assert len(meter_calls) == 2
    assert meter_calls[0][2]["headers"]["Customer-Id"] == "cust-el-synth"
    assert meter_calls[1][2]["headers"]["Customer-Id"] == "cust-heat-synth"


@pytest.mark.asyncio
async def test_discover_accounts_falls_back_to_default_when_customers_empty() -> None:
    session = FakeSession()
    session.set(
        "GET",
        "/api/profile/get",
        FakeResp(
            200,
            {"Customers": [{"CustomerId": "cust-empty", "CustomerNumber": "cn-empty"}]},
        ),
    )

    def meters_resp(method, url, **kwargs):
        headers = kwargs.get("headers") or {}
        if headers.get("Customer-Id") == "cust-empty":
            return FakeResp(200, [])
        return FakeResp(
            200,
            [{"MeasurementPointId": "mp-beof-1", "Units": [{"Name": "MWh"}]}],
        )

    session.set("POST", "/api/meter/customerActiveMeters", meters_resp)
    client = KMDClient(session, "tok", referer="https://minforsyning.beof.dk/")
    accounts = await client.discover_accounts()
    assert len(accounts) == 1
    assert accounts[0]["customer_id"] is None
    assert accounts[0]["meters"][0]["MeasurementPointId"] == "mp-beof-1"


@pytest.mark.asyncio
async def test_get_cooling_info_payload_shape() -> None:
    session = FakeSession()
    session.set(
        "POST",
        "/api/cooling/getcoolinginfo",
        FakeResp(
            200,
            {
                "CoolingData": [
                    {
                        "DateFrom": "2026-01-01T00:00:00Z",
                        "DegreesIn": 64.2,
                        "DegreesOut": 34.8,
                        "Degrees": 29.4,
                        "Flow": 18.5,
                        "Energy": 620.0,
                    }
                ]
            },
        ),
    )
    client = KMDClient(
        session,
        "tok",
        customer_id="cust-1",
        customer_number="cn-1",
        referer="https://minforsyning-2.kmd.dk/",
    )
    res = await client.get_cooling_info(
        "mp-1", "10", 2, datetime(2026, 1, 1), datetime(2026, 12, 31)
    )
    assert len(res["CoolingData"]) == 1
    method, url, kwargs = session.calls[0]
    assert method == "POST"
    assert url == f"{KMD_API_BASE}/api/cooling/getcoolinginfo"
    assert kwargs["headers"]["Authorization"] == "Bearer tok"
    assert kwargs["headers"]["Customer-Id"] == "cust-1"
    assert kwargs["headers"]["Customer-Number"] == "cn-1"
    payload = kwargs["json"]
    assert payload["MeasurementPointId"] == "mp-1"
    assert payload["MetertypeId"] == "10"
    assert payload["ZoomLevel"] == 2
    assert payload["DateFrom"] == "2025-12-31T23:00:00.000Z"
    assert payload["DateTo"] == "2026-12-31T22:59:59.000Z"

    await client.get_cooling_info(
        "mp-1", None, 3, datetime(2026, 11, 1), datetime(2026, 11, 30)
    )
    payload_no_mt = session.calls[1][2]["json"]
    assert "MetertypeId" not in payload_no_mt
    assert payload_no_mt["ZoomLevel"] == 3


@pytest.mark.asyncio
async def test_get_hourly_with_fallback_recovers_on_multiday_500() -> None:
    session = FakeSession()
    calls: list[str] = []

    def handler(_method: str, _url: str, **kwargs):
        payload = kwargs["json"]
        calls.append(f"{payload['DateFrom']}->{payload['DateTo']}")
        if len(calls) == 1:
            return FakeResp(500, {"error": "server error"})
        return FakeResp(
            200,
            {
                "Series": [
                    {
                        "Data": [
                            {
                                "DateFrom": payload["DateFrom"],
                                "Value": 2.5,
                                "IsComplete": True,
                            }
                        ]
                    }
                ]
            },
        )

    session.set("POST", "/api/consumption/consumptionTimeSeries", handler)
    client = KMDClient(session, "tok", customer_id="c", customer_number="n")
    unit = {"Id": 1, "Name": "kWh", "Decimals": 0}
    res = await client.get_hourly_with_fallback(
        "inst", "mp", unit, datetime(2026, 11, 1), datetime(2026, 11, 3)
    )
    assert len(calls) == 3  # 1 multi-day + 1 probe day + 1 remaining day
    assert len(res) == 2
    assert all(pt["Value"] == 2.5 for pt in res)


@pytest.mark.asyncio
async def test_get_hourly_with_fallback_aborts_early_when_probe_day_also_500() -> None:
    session = FakeSession()
    session.set(
        "POST",
        "/api/consumption/consumptionTimeSeries",
        FakeResp(500, {"error": "server error"}),
    )
    client = KMDClient(session, "tok", customer_id="c", customer_number="n")
    unit = {"Id": 1, "Name": "kWh", "Decimals": 0}
    res = await client.get_hourly_with_fallback(
        "inst", "mp", unit, datetime(2026, 11, 1), datetime(2026, 11, 20)
    )
    assert res == []
    assert len(session.calls) == 2  # multi-day + 1st day probe only, not 20 calls


@pytest.mark.asyncio
async def test_get_hourly_with_fallback_reraises_401() -> None:
    session = FakeSession()
    session.set(
        "POST",
        "/api/consumption/consumptionTimeSeries",
        FakeResp(401, {"error": "unauthorized"}),
    )
    client = KMDClient(session, "tok", customer_id="c", customer_number="n")
    unit = {"Id": 1, "Name": "kWh", "Decimals": 0}
    with pytest.raises(ClientResponseError) as err:
        await client.get_hourly_with_fallback(
            "inst", "mp", unit, datetime(2026, 11, 1), datetime(2026, 11, 3)
        )
    assert err.value.status == 401


@pytest.mark.asyncio
async def test_kmd_client_retries_429_and_sorts_mixed_tz_chronologically() -> None:
    """KMDClient sets explicit timeout, retries 429 (no dropped days), and sorts by UTC instant."""
    from kmd_easy_energy.api.http_resilience import RetryPolicy

    session = FakeSession()
    attempts = {"count": 0}

    def handler(_method: str, _url: str, **kwargs):
        assert kwargs["timeout"].total == 30
        assert kwargs["timeout"].connect == 10
        assert kwargs["timeout"].sock_read == 25
        attempts["count"] += 1
        # Simulate transient 429 on first call, then return mixed-offset timestamps
        if attempts["count"] == 1:
            return FakeResp(429, {"error": "rate_limit"}, headers={"Retry-After": "0"})
        return FakeResp(
            200,
            {
                "Series": [
                    {
                        "Data": [
                            {"DateFrom": "2026-10-25T02:00:00+02:00", "Value": 1.0, "IsComplete": True},
                            {"DateFrom": "2026-10-25T01:00:00Z", "Value": 2.0, "IsComplete": True},
                            {"DateFrom": "2026-10-25T02:00:00+01:00", "Value": 3.0, "IsComplete": True},
                            {"DateFrom": "2026-10-25T03:00:00+01:00", "Value": "bad", "IsComplete": True},
                        ]
                    }
                ]
            },
        )

    session.set("POST", "/api/consumption/consumptionTimeSeries", handler)
    policy = RetryPolicy(max_attempts=3, base_delay=0.0, jitter=0.0)
    client = KMDClient(
        session, "tok", customer_id="c", customer_number="n", retry_policy=policy
    )
    unit = {"Id": 1, "Name": "kWh", "Decimals": 0}
    pts = await client.get_hourly_with_fallback(
        "inst", "mp", unit, datetime(2026, 10, 25), datetime(2026, 10, 26)
    )
    # 02:00+02:00 (00:00Z) < 01:00Z (01:00Z, same instant as 02:00+01:00 -> deduplicated, higher score wins) < 03:00+01:00 (02:00Z)
    assert attempts["count"] >= 2
    assert len(pts) == 3
    assert pts[0]["DateFrom"] == "2026-10-25T02:00:00+02:00"
    assert pts[1]["Value"] == 3.0
    assert pts[2]["DateFrom"] == "2026-10-25T03:00:00+01:00"


def test_find_energy_unit_never_falls_back_to_volume_or_temp() -> None:
    assert KMDClient.find_energy_unit([{"Name": "m3"}, {"Name": "°C"}]) is None
    assert KMDClient.find_energy_unit([{"Name": "m3"}, {"Name": "GJ"}]) == {"Name": "GJ"}
    assert KMDClient.energy_factor("GJ") == pytest.approx(1.0 / 0.0036)
