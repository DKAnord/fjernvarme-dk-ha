"""E|Forsyning backend: client protocol, parsing, mapping, coordinator, flow.

No network: every response comes from tests/fixtures_eforsyning.py.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import fixtures_eforsyning as fx
from kmd_easy_energy.api.eforsyning_client import (
    EforsyningClient,
    EforsyningError,
    EforsyningLoginError,
    access_token_for,
    async_fetch_eforsyning_directory,
    async_resolve_supplier_input,
    installation_option_id,
    is_uuid,
    normalize_eforsyning_url,
    normalize_eforsyning_login,
    parse_billing_summary,
    parse_eforsyning_directory,
    parse_eforsyning_vaerker_directory,
    parse_monthly_temperatures,
    parse_normtal,
    parse_number,
    parse_readings,
    parse_side_data,
    parse_umbraco_suppliers,
    response_has_lines,
)
from kmd_easy_energy.eforsyning_mapping import apply_eforsyning_data

ROOT = Path(__file__).resolve().parents[1]
ACCESS = hashlib.md5(
    (hashlib.md5(fx.PASSWORD.encode()).hexdigest() + fx.SERVER_TOKEN).encode()
).hexdigest()


def _client(
    session: fx.FakeSession,
    installation_id: str | None = None,
    retry_delays: tuple[float, ...] = (0.0, 0.0, 0.0),
) -> EforsyningClient:
    return EforsyningClient(
        session, fx.USERNAME, fx.PASSWORD, fx.SUPPLIER_ID, installation_id, retry_delays=retry_delays
    )


# --------------------------------------------------------------------- client
def test_access_token_is_md5_of_md5_password_plus_server_token() -> None:
    assert access_token_for(fx.PASSWORD, fx.SERVER_TOKEN) == ACCESS
    assert len(ACCESS) == 32


@pytest.mark.asyncio
async def test_login_sequence_and_password_never_on_the_wire() -> None:
    session = fx.FakeSession()
    client = _client(session)
    await client.async_login()
    urls = [c["url"] for c in session.calls]
    assert urls[0] == "https://umbraco.eforsyning.dk/umbraco/dff/dffapi/GetVaerkerMedEforsyningerForTekniker"
    assert urls[1] == f"{fx.APP_SERVER}system/getsecuritytoken/project/app/consumer/{fx.USERNAME}"
    assert urls[2] == f"{fx.APP_SERVER}system/login/project/app/consumer/{fx.USERNAME}/installation/1/id/{ACCESS}"
    assert all(fx.PASSWORD not in json.dumps(c, default=str) for c in session.calls)
    assert all(c["headers"]["Accept"] == "application/json" for c in session.calls)
    assert all(len(c["headers"]["X-Session-ID"]) == 8 for c in session.calls)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "routes",
    [
        {"getsecuritytoken": {"Token": ""}},
        {"system/login": fx.LOGIN_FAIL},
        {"getsecuritytoken": (401, {})},
    ],
)
async def test_rejected_login_is_login_error(routes) -> None:
    with pytest.raises(EforsyningLoginError):
        await _client(fx.FakeSession(routes)).async_login()


@pytest.mark.asyncio
async def test_unknown_supplier_and_http_errors_are_plain_errors() -> None:
    with pytest.raises(EforsyningError) as err:
        await _client(fx.FakeSession({"GetVaerkerMedEforsyningerForTekniker": []})).async_login()
    assert not isinstance(err.value, EforsyningLoginError)
    with pytest.raises(EforsyningError) as err:
        await _client(fx.FakeSession({"GetVaerkerMedEforsyningerForTekniker": (500, {})})).async_login()
    assert not isinstance(err.value, EforsyningLoginError)

    # HTTP 404 on Umbraco 18 vaerksliste falls back to legacy GetVaerkSettings.
    legacy_ok = _client(fx.FakeSession({"GetVaerkerMedEforsyningerForTekniker": (404, {})}))
    await legacy_ok.async_login()
    assert legacy_ok._api == fx.APP_SERVER

    with pytest.raises(EforsyningError) as err:
        await _client(
            fx.FakeSession(
                {
                    "GetVaerkerMedEforsyningerForTekniker": (404, {}),
                    "GetVaerkSettings": {"AppServerUri": None},
                }
            )
        ).async_login()
    assert not isinstance(err.value, EforsyningLoginError)


@pytest.mark.asyncio
async def test_missing_credentials_fail_before_any_request() -> None:
    session = fx.FakeSession()
    with pytest.raises(EforsyningLoginError):
        await EforsyningClient(session, "", "", fx.SUPPLIER_ID).async_login()
    assert session.calls == []


@pytest.mark.asyncio
async def test_post_bodies_are_json_without_content_type() -> None:
    session = fx.FakeSession()
    client = _client(session)
    await client.async_login()
    await client.async_get_installations()
    await client.async_get_daily(2026)
    posts = [c for c in session.calls if c["method"] == "POST"]
    assert posts and all("Content-Type" in c["skip_auto_headers"] for c in posts)
    body = json.loads(posts[-1]["data"])
    assert body["Aflaesningsfilter"] == "afDagsvis"
    assert body["AarsMaerke"] == 2026
    assert body["Ejendomnr"] == fx.USERNAME
    assert "&anr=1&inr=1" in posts[-1]["url"]


@pytest.mark.asyncio
async def test_installation_selection_prefers_configured_number() -> None:
    two = {"Installationer": [dict(fx.INSTALLATIONS["Installationer"][0]), dict(fx.INSTALLATIONS["Installationer"][0], InstallationNr=2, AktivNr=7)]}
    client = _client(fx.FakeSession({"FindInstallationer": two}), installation_id="2")
    await client.async_login()
    await client.async_get_installations()
    assert client.installation["InstallationNr"] == 2
    assert client.moved_in == date(2019, 6, 1)


@pytest.mark.asyncio
async def test_no_installations_is_an_error() -> None:
    client = _client(fx.FakeSession({"FindInstallationer": {"Installationer": []}}))
    await client.async_login()
    with pytest.raises(EforsyningError):
        await client.async_get_installations()


@pytest.mark.asyncio
async def test_fetch_tries_new_year_in_january_and_skips_empty_years() -> None:
    def forbrug(method, url, kwargs):
        year = json.loads(kwargs["data"])["AarsMaerke"]
        return fx.daily_response() if year == 2026 else fx.NO_DATA_ERROR

    session = fx.FakeSession({"getforbrug": forbrug})
    out = await _client(session).async_fetch(date(2027, 1, 5), years_back=0)
    calls = [
        (json.loads(c["data"])["AarsMaerke"], json.loads(c["data"])["Aflaesningsfilter"])
        for c in session.calls
        if "getforbrug" in c["url"]
    ]
    assert calls == [(2026, "afDagsvis"), (2026, "afMaanedsvis"), (2027, "afDagsvis")]
    assert out["years"] == [2026]
    assert len(out["readings"]) == 3
    assert "monthly_temps" not in out  # daily fixture has duplicate month -> ignored
    assert "Adresse" not in json.dumps(out, ensure_ascii=False)  # no address / meter no. leaks
    assert fx.USERNAME not in json.dumps(out)


@pytest.mark.asyncio
async def test_fetch_first_sync_includes_previous_billing_year() -> None:
    session = fx.FakeSession()
    await _client(session).async_fetch(date(2026, 11, 5), years_back=1)
    calls = [
        (json.loads(c["data"])["AarsMaerke"], json.loads(c["data"])["Aflaesningsfilter"])
        for c in session.calls
        if "getforbrug" in c["url"]
    ]
    assert calls == [
        (2025, "afDagsvis"),
        (2025, "afMaanedsvis"),
        (2026, "afDagsvis"),
        (2026, "afMaanedsvis"),
    ]


@pytest.mark.asyncio
async def test_discard_credentials() -> None:
    client = _client(fx.FakeSession())
    await client.async_login()
    client.discard_credentials()
    assert client._access == "" and client._password == ""


# -------------------------------------------------------------------- parsing
def test_parse_number_danish_format_and_unknowns() -> None:
    assert parse_number("1.234,56") == 1234.56
    assert parse_number("0,025") == 0.025
    assert parse_number("") is None
    assert parse_number(None) is None
    assert parse_number("abc") is None
    assert parse_number("312", filter_above=150) is None  # missing decimal comma
    assert parse_number(31.2) == 31.2


def test_parse_readings_units_and_temps() -> None:
    rows = parse_readings(fx.daily_response())
    assert [r["date"] for r in rows] == ["2026-11-01", "2026-11-02", "2026-11-03"]
    first = rows[0]
    assert first["kwh"] == 25.0  # 0,025 MWh
    assert first["m3"] == 0.6
    assert first["temp_forward"] == 70.5
    assert first["temp_return"] == 31.2
    assert first["temp_expected_return"] == 37.0
    assert first["days"] == 1


def test_parse_readings_gj_kwh_unknown_unit_and_bad_temp() -> None:
    gj = fx._line("01-11-2026", "02-11-2026", "0,36", "1,0", "70", "312", unit="GJ")
    kwh = fx._line("02-11-2026", "03-11-2026", "25", "1,0", "70", "30", unit="kWh")
    odd = fx._line("03-11-2026", "04-11-2026", "25", "1,0", "", "", unit="Mcal")
    rows = parse_readings(fx.daily_response([gj, kwh, odd]))
    assert rows[0]["kwh"] == 100.0
    assert rows[0]["temp_return"] is None  # 312 °C -> unknown, not wrong
    assert rows[1]["kwh"] == 25.0
    assert rows[2]["kwh"] is None and rows[2]["temp_forward"] is None


def test_response_has_lines() -> None:
    assert response_has_lines(fx.daily_response())
    assert not response_has_lines(fx.NO_DATA_ERROR)
    assert not response_has_lines(fx.NO_LINES)
    assert not response_has_lines(None)


def test_parse_monthly_temperatures_ignores_daily_and_parses_monthly() -> None:
    # Daily response has multiple lines in the same (year, month) -> returns {}.
    assert parse_monthly_temperatures(fx.daily_response()) == {}

    monthly_raw = {
        "ForbrugsLinjer": {
            "AntLinjer": "2",
            "TForbrugsLinje": [
                {
                    "FraDatoStr": "01-07-2026",
                    "TilDatoStr": "01-08-2026",
                    "Tempfrem": "52,49",
                    "TempRetur": "33,33",
                    "Forv_Retur": "39,00",
                },
                {
                    "FraDatoStr": "31-10-2026",
                    "TilDatoStr": "01-12-2026",
                    "Tempfrem": "67,10",
                    "TempRetur": "37,80",
                    "Forv_Retur": "35,00",
                },
            ],
        },
        "IaltLinje": {
            "FraDatoStr": "01-01-2026",
            "TilDatoStr": "26-11-2026",
            "Tempfrem": "63,40",
            "TempRetur": "34,20",
            "Forv_Retur": "36,10",
        },
    }
    mt = parse_monthly_temperatures(monthly_raw)
    assert mt["monthly"]["2026"]["return"] == {"Jul": 33.33, "Nov": 37.8}
    assert mt["monthly"]["2026"]["forward"] == {"Jul": 52.49, "Nov": 67.1}
    assert mt["monthly"]["2026"]["expected_return"] == {"Jul": 39.0, "Nov": 35.0}
    assert mt["annual"]["2026"] == {"return": 34.2, "forward": 63.4, "expected_return": 36.1}

    # Non-calendar billing year in IaltLinje should not override calendar annual stats.
    non_cal = {
        **monthly_raw,
        "IaltLinje": {
            "FraDatoStr": "01-07-2026",
            "TilDatoStr": "26-11-2026",
            "Tempfrem": "60,00",
            "TempRetur": "33,00",
            "Forv_Retur": "37,00",
        },
    }
    assert "annual" not in parse_monthly_temperatures(non_cal)


@pytest.mark.asyncio
async def test_fetch_and_mapping_overlay_server_monthly_temperatures() -> None:
    def forbrug(method, url, kwargs):
        payload = json.loads(kwargs["data"])
        year = payload["AarsMaerke"]
        if payload["Aflaesningsfilter"] == "afMaanedsvis":
            if year == 2025:
                return {
                    "ForbrugsLinjer": {
                        "AntLinjer": "1",
                        "TForbrugsLinje": [
                            {
                                "FraDatoStr": "01-12-2025",
                                "TilDatoStr": "01-01-2026",
                                "Tempfrem": "70,20",
                                "TempRetur": "35,40",
                                "Forv_Retur": "34,80",
                            }
                        ],
                    }
                }
            return {
                "ForbrugsLinjer": {
                    "AntLinjer": "1",
                    "TForbrugsLinje": [
                        {
                            "FraDatoStr": "01-07-2026",
                            "TilDatoStr": "01-08-2026",
                            "Tempfrem": "52,49",
                            "TempRetur": "33,33",
                            "Forv_Retur": "39,00",
                        }
                    ],
                },
                "IaltLinje": {
                    "FraDatoStr": "01-01-2026",
                    "TilDatoStr": "05-11-2026",
                    "Tempfrem": "62,50",
                    "TempRetur": "33,90",
                    "Forv_Retur": "36,80",
                },
            }
        return fx.daily_response()

    session = fx.FakeSession({"getforbrug": forbrug})
    fetched_first = await _client(session).async_fetch(date(2026, 11, 5), years_back=1)
    assert fetched_first["monthly_temps"]["monthly"]["2026"]["return"]["Jul"] == 33.33
    assert fetched_first["monthly_temps"]["monthly"]["2025"]["return"]["Dec"] == 35.4

    state = apply_eforsyning_data({}, fetched_first, date(2026, 11, 5))
    assert state["return_temp"]["monthly_2026"]["Jul"] == 33.3
    assert state["return_temp"]["forward_monthly_2026"]["Jul"] == 52.5
    assert state["return_temp"]["expected_monthly_2026"]["Jul"] == 39.0
    assert state["return_temp"]["annual"]["2026"] == 33.9
    assert state["return_temp"]["forward_annual"]["2026"] == 62.5
    assert state["return_temp"]["expected_annual"]["2026"] == 36.8
    assert state["return_temp"]["monthly_2025"]["Dec"] == 35.4

    # Subsequent sync (years_back=0) preserves 2025 server monthly temps in state["eforsyning"].
    fetched_second = await _client(session).async_fetch(date(2026, 11, 5), years_back=0)
    assert "2025" not in fetched_second["monthly_temps"]["monthly"]
    state2 = apply_eforsyning_data(state, fetched_second, date(2026, 11, 5))
    assert state2["return_temp"]["monthly_2025"]["Dec"] == 35.4
    assert state2["return_temp"]["monthly_2026"]["Jul"] == 33.3


# -------------------------------------------------------------------- mapping
def _readings(**overrides):
    rows = parse_readings(fx.daily_response())
    return {"readings": rows, "years": [2026], "year_marker": fx.YEAR_MARKER, "installation": {}, **overrides}


def test_mapping_fills_daily_monthly_temps_and_daily_statistics() -> None:
    state = apply_eforsyning_data({}, _readings(), date(2026, 11, 5))
    assert state["daily"]["days"] == {"1": 25, "2": 30, "3": 20}
    assert state["daily"]["total"] == 75
    assert state["daily"]["latest_date"] == "2026-11-03"
    assert state["monthly"]["2026"]["Nov"] == 75
    assert state["daily_m3"]["total"] == 1.8
    # m³-weighted return temperature: (31.2*0.6 + 30*0.8 + 33*0.4) / 1.8
    assert state["return_temp"]["monthly_2026"]["Nov"] == round((31.2 * 0.6 + 30 * 0.8 + 33 * 0.4) / 1.8, 1)
    assert state["return_temp"]["expected_annual"]["2026"] == 37.0
    assert state["return_temp"]["expected_monthly_2026"]["Nov"] == 37.0
    assert state["daily_expected_return_temp"]["2026-11-01"] == 37.0
    assert state["latest_reading"]["temp_return"] == 33.0
    assert state["latest_reading"]["temp_expected_return"] == 37.0
    assert [p["DateFrom"] for p in state["daily_stat_kwh"]][0] == "2026-11-01T00:00:00+01:00"
    assert all(p["IsComplete"] for p in state["daily_stat_kwh"])
    assert state["hourly"] == {} and "hourly_kwh" not in state
    assert state["data_granularity"] == "daily"


def test_mapping_annual_only_when_year_is_covered() -> None:
    state = apply_eforsyning_data({}, _readings(), date(2026, 11, 5))
    assert state["annual"] == {}  # history starts in November -> no (wrong) year total
    state["daily_kwh_history"]["2026-01-02"] = 50.0
    state = apply_eforsyning_data(state, _readings(), date(2026, 11, 5))
    assert state["annual"]["2026"] == 125


def test_mapping_merges_history_excludes_today_and_spreads_gaps() -> None:
    gap = fx._line("05-11-2026", "08-11-2026", "0,030", "0,9", "70", "30")
    today = fx._line("08-11-2026", "09-11-2026", "0,010", "0,1", "70", "30")
    state = {"daily_kwh_history": {"2026-10-31": 40.0}}
    state = apply_eforsyning_data(state, {"readings": parse_readings(fx.daily_response([gap, today]))}, date(2026, 11, 8))
    hist = state["daily_kwh_history"]
    assert hist["2026-10-31"] == 40.0  # kept from earlier syncs
    assert hist["2026-11-05"] == hist["2026-11-06"] == hist["2026-11-07"] == 10.0
    assert "2026-11-08" not in hist  # today's partial reading is not used


def test_mapping_is_idempotent_for_repeated_syncs() -> None:
    a = apply_eforsyning_data({}, _readings(), date(2026, 11, 5))
    b = apply_eforsyning_data(json.loads(json.dumps(a)), _readings(), date(2026, 11, 5))
    assert a["daily_stat_kwh"] == b["daily_stat_kwh"]
    assert a["daily_kwh_history"] == b["daily_kwh_history"]


def test_statistics_import_uses_daily_rows_without_hourly() -> None:
    from kmd_easy_energy.statistics import import_hourly_statistics

    hass = MagicMock()
    hass.config.components = {"recorder"}
    state = apply_eforsyning_data({}, _readings(), date(2026, 11, 5))
    with patch("homeassistant.components.recorder.statistics.async_add_external_statistics") as add:
        res = import_hourly_statistics(hass, SimpleNamespace(entry_id="e1", title="Hjørring"), state)
    assert res == {"energy": 3, "volume": 3, "cost": 0}
    rows = list(add.call_args_list[0].args[2])
    assert [r["sum"] for r in rows] == [25.0, 55.0, 75.0]
    from zoneinfo import ZoneInfo

    assert rows[0]["start"].astimezone(ZoneInfo("Europe/Copenhagen")).hour == 0


# ---------------------------------------------------------------- coordinator
from test_coordinator import FakeStore, make_coordinator  # noqa: E402

EF_ENTRY = {
    "backend": "eforsyning",
    "utility": "Hjørring Varmeforsyning",
    "utility_id": "hjorring-varmeforsyning",
    "portal_url": "https://eforsyning.dk/hjvarme/",
    "eforsyning_username": fx.USERNAME,
    "eforsyning_password": fx.PASSWORD,
    "eforsyning_supplier_id": "B30A6948-2461-4827-B8EB-5D93169CCB8B",
}


def _ef_coord(tmp_path, store=None):
    coord, hass, entry, store = make_coordinator(tmp_path, store=store, **EF_ENTRY)
    coord.backend = "eforsyning"
    coord.async_set_updated_data = MagicMock()
    coord._async_update_weather = AsyncMock()
    return coord, hass, entry, store


@pytest.mark.asyncio
async def test_eforsyning_sync_maps_saves_and_reports_capabilities(tmp_path: Path) -> None:
    coord, hass, entry, store = _ef_coord(tmp_path, FakeStore({}))
    fetch = AsyncMock(return_value=_readings())
    with patch("kmd_easy_energy.coordinator.EforsyningClient.async_fetch", fetch), patch(
        "kmd_easy_energy.coordinator.copenhagen_today", return_value=date(2026, 11, 5)
    ), patch("kmd_easy_energy.coordinator.async_get_clientsession"):
        await coord.async_sync_eforsyning()
    assert fetch.await_args.kwargs["years_back"] == 1  # first sync: previous billing year too
    saved = store.data
    assert saved["daily"]["total"] == 75
    assert saved["last_sync"] and saved["initial_setup_complete"] is True
    caps = set(saved["capabilities"])
    assert {"daily", "monthly", "temperatures", "volume"} <= caps
    assert not caps & {"hourly", "billing", "forecast", "mitid"}
    assert saved["backend"] == "eforsyning" and saved["data_source"] == "E|Forsyning"
    assert [u["Name"] for u in saved["available_units"]] == ["kWh", "m3", "°C"]
    assert saved["has_direct_temp"] is False
    dumped = json.dumps(saved, default=str, ensure_ascii=False)
    assert fx.PASSWORD not in dumped and fx.USERNAME not in dumped
    hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.asyncio
async def test_eforsyning_login_error_keeps_cache(tmp_path: Path) -> None:
    coord, _, _, store = _ef_coord(tmp_path, FakeStore({"annual": {"2026": 7}}))
    fetch = AsyncMock(side_effect=EforsyningLoginError("E|Forsyning afviste login"))
    from kmd_easy_energy.coordinator import KMDLoginError

    with patch("kmd_easy_energy.coordinator.EforsyningClient.async_fetch", fetch), patch(
        "kmd_easy_energy.coordinator.async_get_clientsession"
    ):
        with pytest.raises(KMDLoginError):
            await coord.async_sync_eforsyning()
    assert store.saved == [] and coord.last_sync is None


@pytest.mark.asyncio
async def test_eforsyning_run_reports_error_on_card(tmp_path: Path) -> None:
    coord, _, _, _ = _ef_coord(tmp_path)
    coord.async_sync_eforsyning = AsyncMock(side_effect=RuntimeError("nede"))
    coord._push_sync_ui = MagicMock()
    await coord._async_run_eforsyning_sync()
    assert coord._push_sync_ui.call_args_list[-1].args == ("error", "Fejl: nede")


@pytest.mark.asyncio
async def test_start_mitid_sync_delegates_for_eforsyning(tmp_path: Path) -> None:
    coord, hass, _, _ = _ef_coord(tmp_path)
    with patch("kmd_easy_energy.coordinator.KMDMitIDAuthenticator") as mitid:
        await coord.async_start_mitid_sync()
    mitid.assert_not_called()
    hass.async_create_task.assert_called_once()  # E|Forsyning sync task, no MitID
    hass.async_create_task.call_args.args[0].close()


def test_reminder_and_auto_sync_defaults_per_backend(tmp_path: Path) -> None:
    ef, _, ef_entry, _ = _ef_coord(tmp_path)
    kmd, _, _, _ = make_coordinator(tmp_path)
    assert ef.sync_reminder_enabled is False and kmd.sync_reminder_enabled is True
    assert ef.auto_sync_enabled is True and kmd.auto_sync_enabled is False
    assert ef.auto_sync_hour == 6
    ef_entry.options = {"sync_reminder": True, "auto_sync_hour": 30}
    assert ef.sync_reminder_enabled is True and ef.auto_sync_hour == 23


def test_auto_sync_timer_only_for_eforsyning(tmp_path: Path) -> None:
    ef, _, _, _ = _ef_coord(tmp_path)
    kmd, _, _, _ = make_coordinator(tmp_path)
    with patch("kmd_easy_energy.coordinator.async_track_time_change") as track, patch(
        "kmd_easy_energy.coordinator.async_call_later"
    ) as later:
        kmd.async_start_auto_sync()()
        assert track.call_count == 0 and later.call_count == 0
        unsub = ef.async_start_auto_sync()
        assert track.call_args.kwargs["hour"] == 6
        assert later.call_count == 1  # never synced -> quick catch-up sync after start
        assert later.call_args.args[1] == 10
        unsub()
    ef.last_sync = datetime.now(timezone.utc) - timedelta(hours=30)
    with patch("kmd_easy_energy.coordinator.async_track_time_change"), patch(
        "kmd_easy_energy.coordinator.async_call_later"
    ) as later:
        unsub = ef.async_start_auto_sync()
        assert later.call_count == 1
        assert later.call_args.args[1] == 120
        unsub()
    ef.last_sync = datetime.now(timezone.utc)
    with patch("kmd_easy_energy.coordinator.async_track_time_change"), patch(
        "kmd_easy_energy.coordinator.async_call_later"
    ) as later:
        ef.async_start_auto_sync()
        assert later.call_count == 0

    # Upgraded v1.4.x cache (<26h since sync, readings present, no billing_summary/billing_checked)
    # schedules a 15s catch-up sync so automatic aconto populates without waiting until 06:17.
    ef.data = {"eforsyning": {"years": [2026], "readings_last_fetch": 42}}
    with patch("kmd_easy_energy.coordinator.async_track_time_change"), patch(
        "kmd_easy_energy.coordinator.async_call_later"
    ) as later:
        unsub = ef.async_start_auto_sync()
        assert later.call_count == 1
        assert later.call_args.args[1] == 15
        unsub()

    ef.data = {"eforsyning": {"years": [2026], "readings_last_fetch": 42, "billing_checked": True}}
    with patch("kmd_easy_energy.coordinator.async_track_time_change"), patch(
        "kmd_easy_energy.coordinator.async_call_later"
    ) as later:
        ef.async_start_auto_sync()()
        assert later.call_count == 0


# ---------------------------------------------------------- config / entities
def test_utilities_json_backend_field_and_hjorring() -> None:
    from kmd_easy_energy.config_flow import _format_utility_label

    data = json.loads((ROOT / "custom_components/kmd_easy_energy/utilities.json").read_text())
    by_id = {u["id"]: u for u in data["utilities"]}
    hj = by_id["hjorring-varmeforsyning"]
    assert hj["backend"] == "eforsyning"
    assert hj["eforsyning_supplier_id"] == "B30A6948-2461-4827-B8EB-5D93169CCB8B"
    assert hj["portal_url"] == "https://eforsyning.dk/hjvarme/"
    assert hj["status"] == "confirmed"
    assert hj["tier"] == "confirmed"
    assert _format_utility_label(hj) == "✅ Hjørring Varmeforsyning (Hjørring) — E|Forsyning (bekræftet live)"

    egedal = by_id["egedal-fjernvarme"]
    assert egedal["status"] == "pending_test"
    assert _format_utility_label(egedal) == "🧪 Egedal Fjernvarme A/S (Ølstykke / Stenløse) — E|Forsyning (afventer 1. test)"

    soroe = by_id["soroe-fjernvarme"]
    assert soroe["backend"] == "eforsyning"
    assert soroe["status"] == "confirmed"
    assert soroe["tier"] == "confirmed"
    assert soroe["eforsyning_supplier_id"] == "CE44A147-CE18-483B-81AF-29A188E33067"
    assert soroe["portal_url"] == "https://eforsyning.dk/soroe/"
    assert _format_utility_label(soroe) == "✅ Sorø Fjernvarme (Sorø) — E|Forsyning (bekræftet live)"

    fh = by_id["frederikshavn-forsyning"]
    assert fh["backend"] == "kmd"
    assert fh["status"] == "confirmed"
    assert fh["tier"] == "confirmed"

    eforsyning = {u["id"] for u in data["utilities"] if u.get("backend") == "eforsyning"}
    assert len(eforsyning) == 76
    assert "hoje-taastrup-fjernvarme" not in by_id
    assert eforsyning >= {
        "soroe-fjernvarme",
        "hadsund-fjernvarme",
        "hedensted-fjernvarme",
        "dronninglund-fjernvarme",
        "kongerslev-fjernvarme",
        "grenaa-varmevaerk",
        "vinderup-varmevaerk",
        "marstal-fjernvarme",
        "spjald-fjernvarme",
        "odder-forsyning",
        "hammel-fjernvarme",
        "haslev-fjernvarme",
        "lemvig-varmevaerk",
        "hornslet-fjernvarme",
        "holme-lundshoj-fjernvarme",
        "losning-fjernvarme",
        "hadsten-varmevaerk",
        "auning-varmevaerk",
        "haderslev-fjernvarme",
        "skanderborg-horning-fjernvarme",
        "helsinge-fjernvarme",
        "praestoe-fjernvarme",
        "vraa-varmevaerk",
        "varmega",
        "vildbjerg-varme",
        "sonfor-varme",
        "mosede-fjernvarmevaerk",
        "lokken-varmevaerk",
        "trustrup-lyngby-varmevaerk",
        "svogerslev-fjernvarme",
        "hinnerup-fjernvarme",
        "logten-skodstrup-fjernvarmevaerk",
        "ans-kraftvarmevaerk",
        "ghh-fjernvarme",
        "stoholm-fjernvarme",
        "skorping-varmevaerk",
        "skaarup-fjernvarme",
        "thorsoe-fjernvarmevaerk",
        "give-fjernvarme",
        "billund-varmevaerk",
        "bramming-fjernvarme",
        "gladsaxe-fjernvarme",
        "aalestrup-norager-energi",
        "greve-fjernvarme",
        "hjorring-varmeforsyning",
        "fjernvarme-horsens",
        "vestforbraending",
        "vejle-fjernvarme",
        "sonderborg-varme",
        "kjellerup-fjernvarme",
        "nykobing-sj",
        "viborg-varme",
        "naestved-fjernvarme",
        "svendborg-fjernvarme",
        "norfors-fjernvarme",
        "taarnby-forsyning",
        "aabenraa-fjernvarme",
    }
    hadsund = by_id["hadsund-fjernvarme"]
    assert hadsund["status"] == "confirmed"
    assert hadsund["tier"] == "confirmed"
    assert hadsund["eforsyning_supplier_id"] == "49C73776-76BE-4382-BA5C-2B4E7384CC34"
    assert hadsund["portal_url"] == "https://eforsyning.dk/hadsundfjernvarme/"
    hedensted = by_id["hedensted-fjernvarme"]
    assert hedensted["status"] == "confirmed"
    assert hedensted["tier"] == "confirmed"
    assert hedensted["eforsyning_supplier_id"] == "4F2200AF-8833-4237-81D9-E5CEF34582A2"
    assert hedensted["portal_url"] == "https://eforsyning.dk/hedenstedfjernvarme/"
    dronninglund = by_id["dronninglund-fjernvarme"]
    assert dronninglund["status"] == "confirmed"
    assert dronninglund["tier"] == "confirmed"
    assert dronninglund["eforsyning_supplier_id"] == "66D241DC-AE10-49F5-A176-81CC8C58BEF7"
    assert dronninglund["portal_url"] == "https://eforsyning.dk/dronninglundfjernvarme/"
    kongerslev = by_id["kongerslev-fjernvarme"]
    assert kongerslev["status"] == "confirmed"
    assert kongerslev["tier"] == "confirmed"
    assert kongerslev["eforsyning_supplier_id"] == "4A530E73-227F-4ACB-9D9B-A84905470921"
    assert kongerslev["portal_url"] == "https://eforsyning.dk/kongerslev/"
    grenaa = by_id["grenaa-varmevaerk"]
    assert grenaa["status"] == "confirmed"
    assert grenaa["tier"] == "confirmed"
    assert grenaa["eforsyning_supplier_id"] == "BE112409-C45D-4E63-BFF6-1C4E8F9ED990"
    assert grenaa["portal_url"] == "https://eforsyning.dk/grenaa-varmevaerk/"
    sonderborg = by_id["sonderborg-varme"]
    assert sonderborg["status"] == "confirmed"
    assert sonderborg["tier"] == "confirmed"
    assert sonderborg["eforsyning_supplier_id"] == "0DA4BF5F-2857-44FA-9CA3-F90A3C04B01F"
    assert sonderborg["portal_url"] == "https://www.sonderborg-varme.dk/eforsyning/"
    vinderup = by_id["vinderup-varmevaerk"]
    assert vinderup["status"] == "confirmed"
    assert vinderup["tier"] == "confirmed"
    assert vinderup["eforsyning_supplier_id"] == "C0584E30-4F38-4774-B32E-7F6E6AFCCA35"
    assert vinderup["portal_url"] == "https://eforsyning.dk/vinderupvarme/"
    marstal = by_id["marstal-fjernvarme"]
    assert marstal["status"] == "confirmed"
    assert marstal["tier"] == "confirmed"
    assert marstal["eforsyning_supplier_id"] == "6BC25F8C-370A-40AB-9971-603C31AEDCA8"
    assert marstal["portal_url"] == "https://www.solarmarstal.dk/eforsyning/"
    vestfor = by_id["vestforbraending"]
    assert vestfor["status"] == "confirmed"
    assert vestfor["tier"] == "confirmed"
    assert vestfor["eforsyning_supplier_id"] == "C3FFBD4F-139B-4F4B-A243-478C7B1DCE5A"
    assert vestfor["portal_url"] == "https://eforsyning.dk/vestfor/"
    spjald = by_id["spjald-fjernvarme"]
    assert spjald["status"] == "confirmed"
    assert spjald["tier"] == "confirmed"
    assert spjald["eforsyning_supplier_id"] == "B9B79876-4611-4549-933D-93A321AE1AEC"
    assert spjald["portal_url"] == "https://eforsyning.dk/spjaldvarme/"
    odder = by_id["odder-forsyning"]
    assert odder["status"] == "confirmed"
    assert odder["tier"] == "confirmed"
    assert odder["eforsyning_supplier_id"] == "ACD7B9D3-E7FA-41DF-A4C1-3E459AD74660"
    assert odder["portal_url"] == "https://eforsyning.dk/odderforsyningsselskab-varme/"
    hammel = by_id["hammel-fjernvarme"]
    assert hammel["status"] == "confirmed"
    assert hammel["tier"] == "confirmed"
    assert hammel["eforsyning_supplier_id"] == "F97D7E2D-EB87-4122-A01F-44244527317A"
    assert hammel["portal_url"] == "https://eforsyning.dk/hammelfjernvarme/"
    greve = by_id["greve-fjernvarme"]
    assert greve["status"] == "confirmed"
    assert greve["tier"] == "confirmed"
    assert greve["eforsyning_supplier_id"] == "B82285E4-1E8B-4F66-BA8C-4444E2329C22"
    assert greve["portal_url"] == "https://eforsyning.dk/grevefjernvarme/"
    viborg = by_id["viborg-varme"]
    assert viborg["status"] == "confirmed"
    assert viborg["tier"] == "confirmed"
    assert viborg["eforsyning_supplier_id"] == "074B5C36-0756-4BFF-A6F3-E694532776BA"
    assert viborg["portal_url"] == "https://eforsyning.dk/viborg/"
    aalestrup = by_id["aalestrup-norager-energi"]
    assert aalestrup["status"] == "confirmed"
    assert aalestrup["tier"] == "confirmed"
    assert aalestrup["eforsyning_supplier_id"] == "5AE1507E-D219-49F4-95FB-C87338FC67A0"
    assert aalestrup["portal_url"] == "https://eforsyning.dk/an-energi-varme/"
    aabenraa = by_id["aabenraa-fjernvarme"]
    assert aabenraa["status"] == "confirmed"
    assert aabenraa["tier"] == "confirmed"
    assert aabenraa["eforsyning_supplier_id"] == "36793E9C-71E7-4DD5-B386-654FEEEEDB21"
    assert aabenraa["portal_url"] == "https://eforsyning.dk/aabenraa-fjernvarme/"
    horsens = by_id["fjernvarme-horsens"]
    assert horsens["status"] == "confirmed"
    assert horsens["tier"] == "confirmed"
    assert horsens["eforsyning_supplier_id"] == "8B563AC8-706E-45C6-A23C-A6CABCAE3E41"
    assert horsens["portal_url"] == "https://eforsyning.dk/horsens/"
    thisted = by_id["thisted-varmeforsyning"]
    assert thisted["status"] == "confirmed"
    assert thisted["tier"] == "confirmed"
    assert thisted["eforsyning_supplier_id"] == "3D6C9D52-1BB8-4718-A7A1-CE27B9D137BA"
    assert thisted["portal_url"] == "https://eforsyning.dk/thisted-varmeforsyning/"
    haslev = by_id["haslev-fjernvarme"]
    assert haslev["status"] == "confirmed"
    assert haslev["tier"] == "confirmed"
    assert haslev["eforsyning_supplier_id"] == "7FDC9D76-21E2-40C8-BD62-F932DB4812E6"
    assert haslev["portal_url"] == "https://eforsyning.dk/haslev-fjernvarme/"
    lemvig = by_id["lemvig-varmevaerk"]
    assert lemvig["status"] == "confirmed"
    assert lemvig["tier"] == "confirmed"
    assert lemvig["eforsyning_supplier_id"] == "AC3C048A-78F6-4EEC-8B0E-34C8724F8EC9"
    assert lemvig["portal_url"] == "https://eforsyning.dk/lemvig/"
    hornslet = by_id["hornslet-fjernvarme"]
    assert hornslet["status"] == "confirmed"
    assert hornslet["tier"] == "confirmed"
    assert hornslet["eforsyning_supplier_id"] == "CB473D79-8603-415A-9B45-2342F9765E36"
    assert hornslet["portal_url"] == "https://eforsyning.dk/hornslet-fjernvarme/"
    holme = by_id["holme-lundshoj-fjernvarme"]
    assert holme["status"] == "confirmed"
    assert holme["tier"] == "confirmed"
    assert holme["eforsyning_supplier_id"] == "A9427320-591C-4FA4-9D05-30D223C17CB5"
    assert holme["portal_url"] == "https://eforsyning.dk/hl-fjernvarme-lundshoej/"
    losning = by_id["losning-fjernvarme"]
    assert losning["status"] == "confirmed"
    assert losning["tier"] == "confirmed"
    assert losning["eforsyning_supplier_id"] == "7EA4895A-8C70-47BC-AB7D-CF432EBC8A9B"
    assert losning["portal_url"] == "https://eforsyning.dk/losningfjernvarme/"
    hadsten = by_id["hadsten-varmevaerk"]
    assert hadsten["status"] == "confirmed"
    assert hadsten["tier"] == "confirmed"
    assert hadsten["eforsyning_supplier_id"] == "E75C66C7-CAEB-40E3-A0C3-AA7D5FF9940F"
    assert hadsten["portal_url"] == "https://eforsyning.dk/hadstenvarme/"
    auning = by_id["auning-varmevaerk"]
    assert auning["status"] == "confirmed"
    assert auning["tier"] == "confirmed"
    assert auning["eforsyning_supplier_id"] == "1E4C4A1C-8846-44E6-8563-9513710E9E3D"
    assert auning["portal_url"] == "https://eforsyning.dk/auningvarme/"
    haderslev = by_id["haderslev-fjernvarme"]
    assert haderslev["status"] == "confirmed"
    assert haderslev["tier"] == "confirmed"
    assert haderslev["eforsyning_supplier_id"] == "C3FF9A98-84EC-42F7-A7B0-44B1B24F8ACF"
    assert haderslev["portal_url"] == "https://eforsyning.dk/haderslev-fjernvarme/"
    skanderborg = by_id["skanderborg-horning-fjernvarme"]
    assert skanderborg["status"] == "confirmed"
    assert skanderborg["tier"] == "confirmed"
    assert skanderborg["eforsyning_supplier_id"] == "FB91926E-E079-470A-B4AA-CD7A42A233D8"
    assert skanderborg["portal_url"] == "https://eforsyning.dk/skanderborghorning/"
    helsinge = by_id["helsinge-fjernvarme"]
    assert helsinge["status"] == "confirmed"
    assert helsinge["tier"] == "confirmed"
    assert helsinge["eforsyning_supplier_id"] == "478043AB-B215-4E8D-B300-F2934C6E64CC"
    assert helsinge["portal_url"] == "https://eforsyning.dk/helsingefjernvarme/"
    praestoe = by_id["praestoe-fjernvarme"]
    assert praestoe["status"] == "confirmed"
    assert praestoe["tier"] == "confirmed"
    assert praestoe["eforsyning_supplier_id"] == "C874E090-2769-4C2B-A2A8-418ECCEE57CB"
    assert praestoe["portal_url"] == "https://eforsyning.dk/praestoe-fjernvarme/"
    vraa = by_id["vraa-varmevaerk"]
    assert vraa["status"] == "confirmed"
    assert vraa["tier"] == "confirmed"
    assert vraa["eforsyning_supplier_id"] == "84B22C9D-D752-48EF-B675-C6BCF6942D46"
    assert vraa["portal_url"] == "https://eforsyning.dk/vraa-varmevaerk/"
    varmega = by_id["varmega"]
    assert varmega["status"] == "confirmed"
    assert varmega["tier"] == "confirmed"
    assert varmega["eforsyning_supplier_id"] == "70972368-A45E-4D20-B24F-06FD41B22863"
    assert varmega["portal_url"] == "https://eforsyning.dk/varmega/"
    vildbjerg = by_id["vildbjerg-varme"]
    assert vildbjerg["status"] == "confirmed"
    assert vildbjerg["tier"] == "confirmed"
    assert vildbjerg["eforsyning_supplier_id"] == "A931B607-13BB-4306-AEB2-619B7DCEC992"
    assert vildbjerg["portal_url"] == "https://eforsyning.dk/vtvvarme/"
    sonfor = by_id["sonfor-varme"]
    assert sonfor["status"] == "confirmed"
    assert sonfor["tier"] == "confirmed"
    assert sonfor["eforsyning_supplier_id"] == "EA025A06-81B4-4FAA-83CE-320CE1346BAB"
    assert sonfor["portal_url"] == "https://eforsyning.dk/sonfor/"
    mosede = by_id["mosede-fjernvarmevaerk"]
    assert mosede["status"] == "confirmed"
    assert mosede["tier"] == "confirmed"
    assert mosede["eforsyning_supplier_id"] == "CA63442F-C524-4FA0-A8FC-BDBC688D0E2D"
    assert mosede["portal_url"] == "https://eforsyning.dk/mosede/"
    lokken = by_id["lokken-varmevaerk"]
    assert lokken["status"] == "confirmed"
    assert lokken["tier"] == "confirmed"
    assert lokken["eforsyning_supplier_id"] == "54EA9177-8AAB-4D90-8E08-66694AD324E4"
    assert lokken["portal_url"] == "https://eforsyning.dk/lokken/"
    tlv = by_id["trustrup-lyngby-varmevaerk"]
    assert tlv["status"] == "confirmed"
    assert tlv["tier"] == "confirmed"
    assert tlv["eforsyning_supplier_id"] == "6D41BB37-CDD5-45ED-8E49-E81C97804BE0"
    assert tlv["portal_url"] == "https://eforsyning.dk/tlv-varme/"
    skive = by_id["skive-fjernvarme"]
    assert skive["status"] == "confirmed"
    assert skive["tier"] == "confirmed"
    assert skive["eforsyning_supplier_id"] == "4FB83773-7F5D-41A3-B267-2963FC4A75FE"
    assert skive["portal_url"] == "https://eforsyning.dk/skivefjernvarme/"
    kjellerup = by_id["kjellerup-fjernvarme"]
    assert kjellerup["status"] == "confirmed"
    assert kjellerup["tier"] == "confirmed"
    assert kjellerup["eforsyning_supplier_id"] == "07026EBC-5635-4A70-B381-34BB896ACEDD"
    assert kjellerup["portal_url"] == "https://eforsyning.dk/kjellerupfjernvarme-varme/"
    svogerslev = by_id["svogerslev-fjernvarme"]
    assert svogerslev["status"] == "confirmed"
    assert svogerslev["tier"] == "confirmed"
    assert svogerslev["eforsyning_supplier_id"] == "AF8EC598-4CCC-426D-BC1E-6471908DCDB2"
    assert svogerslev["portal_url"] == "https://eforsyning.dk/svogerslevfjernvarme/"
    vejle = by_id["vejle-fjernvarme"]
    assert vejle["status"] == "confirmed"
    assert vejle["tier"] == "confirmed"
    assert vejle["eforsyning_supplier_id"] == "FDB50FD7-7260-4F99-B1FE-BC67AA85197E"
    assert vejle["portal_url"] == "https://www.vejlefjernvarme.dk/eforsyning/"
    hinnerup = by_id["hinnerup-fjernvarme"]
    assert hinnerup["status"] == "confirmed"
    assert hinnerup["tier"] == "confirmed"
    assert hinnerup["eforsyning_supplier_id"] == "10340F7C-C2B6-4009-BFFD-135C92EDC28A"
    assert hinnerup["portal_url"] == "https://eforsyning.dk/hinnerupfjernvarme/"
    logten = by_id["logten-skodstrup-fjernvarmevaerk"]
    assert logten["status"] == "confirmed"
    assert logten["tier"] == "confirmed"
    assert logten["eforsyning_supplier_id"] == "159C8291-DC56-4400-B1C5-55E766DB05D6"
    assert logten["portal_url"] == "https://eforsyning.dk/loegtenvarme/"
    ans = by_id["ans-kraftvarmevaerk"]
    assert ans["status"] == "confirmed"
    assert ans["tier"] == "confirmed"
    assert ans["eforsyning_supplier_id"] == "8449FD1D-7122-4922-A78C-2D6FB9E39226"
    assert ans["portal_url"] == "https://eforsyning.dk/ans/"
    ghh = by_id["ghh-fjernvarme"]
    assert ghh["status"] == "confirmed"
    assert ghh["tier"] == "confirmed"
    assert ghh["eforsyning_supplier_id"] == "BFBF459F-C861-4535-91F2-32C0F3875928"
    assert ghh["portal_url"] == "https://eforsyning.dk/ghh/"
    stoholm = by_id["stoholm-fjernvarme"]
    assert stoholm["status"] == "confirmed"
    assert stoholm["tier"] == "confirmed"
    assert stoholm["eforsyning_supplier_id"] == "841D27E7-73E6-4C14-8EB6-D7CC3B79733B"
    assert stoholm["portal_url"] == "https://eforsyning.dk/stoholmfjernvarme/"
    skorping = by_id["skorping-varmevaerk"]
    assert skorping["status"] == "confirmed"
    assert skorping["tier"] == "confirmed"
    assert skorping["eforsyning_supplier_id"] == "D6A03A64-647E-4544-9C1E-1EAE601CDF33"
    assert skorping["portal_url"] == "https://eforsyning.dk/skoerpingvarmevaerk/"
    skaarup = by_id["skaarup-fjernvarme"]
    assert skaarup["status"] == "confirmed"
    assert skaarup["tier"] == "confirmed"
    assert skaarup["eforsyning_supplier_id"] == "96009363-4B95-4D6A-BEB9-AF3B8C6E1C60"
    assert skaarup["portal_url"] == "https://eforsyning.dk/skaarup-fjernvarme/"
    thorsoe = by_id["thorsoe-fjernvarmevaerk"]
    assert thorsoe["status"] == "confirmed"
    assert thorsoe["tier"] == "confirmed"
    assert thorsoe["eforsyning_supplier_id"] == "3BD6914D-1D03-4AEF-B2F9-45EA1281A394"
    assert thorsoe["portal_url"] == "https://eforsyning.dk/thorsoefjernvarme/"
    give = by_id["give-fjernvarme"]
    assert give["status"] == "confirmed"
    assert give["tier"] == "confirmed"
    assert give["eforsyning_supplier_id"] == "001BC1AC-200B-4811-B449-A5F9D47F7030"
    assert give["portal_url"] == "https://eforsyning.dk/give-fjernvarme/"
    billund = by_id["billund-varmevaerk"]
    assert billund["status"] == "confirmed"
    assert billund["tier"] == "confirmed"
    assert billund["eforsyning_supplier_id"] == "0943A6CF-D4F5-47C2-9A1F-32B6BAA3CAD7"
    assert billund["portal_url"] == "https://eforsyning.dk/billundvarmevaerk/"
    svendborg = by_id["svendborg-fjernvarme"]
    assert svendborg["status"] == "confirmed"
    assert svendborg["tier"] == "confirmed"
    assert svendborg["eforsyning_supplier_id"] == "2DA3A257-1F7E-437D-9826-10AF986F40DD"
    assert svendborg["portal_url"] == "https://eforsyning.dk/svendborgfjernvarme/"
    bramming = by_id["bramming-fjernvarme"]
    assert bramming["status"] == "confirmed"
    assert bramming["tier"] == "confirmed"
    assert bramming["eforsyning_supplier_id"] == "742EE886-1D9B-4446-B0B4-580783EF68C6"
    assert bramming["portal_url"] == "https://eforsyning.dk/brammingfjernvarme/"
    naestved = by_id["naestved-fjernvarme"]
    assert naestved["status"] == "confirmed"
    assert naestved["tier"] == "confirmed"
    assert naestved["eforsyning_supplier_id"] == "EB786180-789E-47E4-B19B-3281E87109F5"
    assert naestved["portal_url"] == "https://eforsyning.dk/naestvedfjernvarme/"
    gladsaxe = by_id["gladsaxe-fjernvarme"]
    assert gladsaxe["status"] == "confirmed"
    assert gladsaxe["tier"] == "confirmed"
    assert gladsaxe["eforsyning_supplier_id"] == "8CBCABDB-C971-4548-8D26-F35881640DE8"
    assert gladsaxe["portal_url"] == "https://eforsyning.dk/gladsaxe/"
    norfors = by_id["norfors-fjernvarme"]
    assert norfors["status"] == "confirmed"
    assert norfors["tier"] == "confirmed"
    assert norfors["eforsyning_supplier_id"] == "44D82A4B-7C43-4838-A046-CDA86D8ED1CB"
    assert norfors["portal_url"] == "https://eforsyning.dk/norfors/"
    silkeborg = by_id["silkeborg-forsyning"]
    assert silkeborg["backend"] == "kmd"
    assert silkeborg["status"] == "confirmed"
    assert silkeborg["tier"] == "confirmed"
    bronderslev = by_id["bronderslev-forsyning"]
    assert bronderslev["backend"] == "kmd"
    assert bronderslev["status"] == "confirmed"
    assert bronderslev["tier"] == "confirmed"
    nyborg = by_id["nyborg-forsyning"]
    assert nyborg["backend"] == "kmd"
    assert nyborg["status"] == "confirmed"
    assert nyborg["tier"] == "confirmed"
    fors = by_id["fors-roskilde"]
    assert fors["backend"] == "kmd"
    assert fors["status"] == "confirmed"
    assert fors["tier"] == "confirmed"
    halsnaes = by_id["halsnaes-forsyning"]
    assert halsnaes["backend"] == "kmd"
    assert halsnaes["status"] == "confirmed"
    assert halsnaes["tier"] == "confirmed"
    envafors = by_id["envafors"]
    assert envafors["backend"] == "kmd"
    assert envafors["status"] == "confirmed"
    assert envafors["tier"] == "confirmed"
    galten = by_id["galten-varmevaerk"]
    assert galten["backend"] == "kmd"
    assert galten["status"] == "confirmed"
    assert galten["tier"] == "confirmed"
    lolland = by_id["lolland-forsyning"]
    assert lolland["backend"] == "kmd"
    assert lolland["status"] == "confirmed"
    assert lolland["tier"] == "confirmed"
    kerteminde = by_id["kerteminde-forsyning"]
    assert kerteminde["backend"] == "kmd"
    assert kerteminde["status"] == "confirmed"
    assert kerteminde["tier"] == "confirmed"
    struer = by_id["struer-energi"]
    assert struer["backend"] == "kmd"
    assert struer["status"] == "confirmed"
    assert struer["tier"] == "confirmed"
    glostrup = by_id["glostrup-forsyning"]
    assert glostrup["backend"] == "kmd"
    assert glostrup["status"] == "confirmed"
    assert glostrup["tier"] == "confirmed"
    ringsted = by_id["ringsted-forsyning"]
    assert ringsted["backend"] == "kmd"
    assert ringsted["status"] == "confirmed"
    assert ringsted["tier"] == "confirmed"
    assert ringsted["kmd_utility_code"] == "0612000"
    fh_kmd = by_id["forsyning-helsingor-kmd"]
    assert fh_kmd["backend"] == "kmd"
    assert fh_kmd["status"] == "confirmed"
    assert fh_kmd["tier"] == "confirmed"
    assert fh_kmd["kmd_utility_code"] == "0156001"
    for uid in eforsyning:
        u = by_id[uid]
        assert is_uuid(u["eforsyning_supplier_id"]), uid
        assert u["portal_url"].startswith("https://"), uid
        assert isinstance(u["latitude"], (int, float)) and isinstance(u["longitude"], (int, float)), uid
    albertslund = by_id["albertslund-forsyning"]
    assert albertslund["backend"] == "kmd"
    assert albertslund["status"] == "confirmed"
    assert albertslund["tier"] == "confirmed"
    assert albertslund["auth_method"] == "MitID"
    kalundborg = by_id["kalundborg-forsyning"]
    assert kalundborg["backend"] == "kmd"
    assert kalundborg["status"] == "confirmed"
    assert kalundborg["tier"] == "confirmed"
    assert kalundborg["auth_method"] == "MitID"
    vestforsyning = by_id["vestforsyning"]
    assert vestforsyning["backend"] == "kmd"
    assert vestforsyning["status"] == "confirmed"
    assert vestforsyning["tier"] == "confirmed"
    assert vestforsyning["auth_method"] == "MitID"
    wattson = {u["id"] for u in data["utilities"] if u.get("backend") == "wattson"}
    webtools = {u["id"] for u in data["utilities"] if u.get("backend") == "webtools"}
    verdo = {u["id"] for u in data["utilities"] if u.get("backend") == "verdo"}
    forsyningonline = {
        u["id"] for u in data["utilities"] if u.get("backend") == "forsyningonline"
    }
    others = eforsyning | wattson | webtools | verdo | forsyningonline
    assert wattson >= {"aalborg-forsyning", "forsyning-helsingor", "fjernvarme-fyn", "hillerod-forsyning"}
    assert webtools == {"frederiksberg-forsyning"}
    assert verdo == {"verdo-randers", "verdo-herning"}
    assert forsyningonline == {"guldborgsund-forsyning"}
    assert (
        _format_utility_label(by_id["guldborgsund-forsyning"])
        == "🧪 Guldborgsund Forsyning (Nykøbing F / Guldborgsund) — Forsyning Online (beta #155, test-log)"
    )
    frb = by_id["frederiksberg-forsyning"]
    assert frb["backend"] == "webtools"
    assert frb["portal_url"] == "https://webtools.frb-forsyning.dk/"
    assert (
        _format_utility_label(frb)
        == "✅ Frederiksberg Forsyning (Frederiksberg) — Webtools (bekræftet live)"
    )
    assert (
        _format_utility_label(by_id["verdo-randers"])
        == "✅ Verdo Varme (Randers) (Randers) — Verdo Selvbetjening (bekræftet live)"
    )
    assert by_id["hillerod-forsyning"]["status"] == "confirmed"
    assert by_id["hillerod-forsyning"]["tier"] == "confirmed"
    assert all(u["backend"] == "kmd" for k, u in by_id.items() if k not in others)


def _flow(utility: dict):
    from kmd_easy_energy.config_flow import KMDEasyEnergyConfigFlow

    flow = KMDEasyEnergyConfigFlow()
    flow.hass = MagicMock()
    flow.context = {"source": "user"}
    flow._selected_utility = utility
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    flow.async_create_entry = MagicMock(side_effect=lambda **kw: {"type": "create_entry", **kw})
    flow.async_show_form = MagicMock(side_effect=lambda **kw: {"type": "form", **kw})
    return flow


HJ = {
    "id": "hjorring-varmeforsyning",
    "name": "Hjørring Varmeforsyning",
    "city": "Hjørring",
    "portal_url": "https://eforsyning.dk/hjvarme/",
    "status": "pending_test",
    "backend": "eforsyning",
    "eforsyning_supplier_id": "B30A6948-2461-4827-B8EB-5D93169CCB8B",
    "latitude": 57.464,
    "longitude": 9.982,
}


@pytest.mark.asyncio
async def test_flow_eforsyning_asks_credentials_not_mitid_and_creates_entry() -> None:
    flow = _flow(dict(HJ))
    form = await flow.async_step_eforsyning()
    fields = [str(k) for k in form["data_schema"].schema]
    assert fields == ["eforsyning_username", "eforsyning_password", "location_name"]  # supplier known
    assert not any("mitid" in f for f in fields)
    with patch(
        "kmd_easy_energy.config_flow.async_validate_eforsyning",
        AsyncMock(return_value=fx.INSTALLATIONS["Installationer"]),
    ):
        res = await flow.async_step_eforsyning(
            {"eforsyning_username": fx.USERNAME, "eforsyning_password": fx.PASSWORD}
        )
    assert res["type"] == "create_entry"
    data = res["data"]
    assert data["backend"] == "eforsyning"
    assert data["eforsyning_supplier_id"] == HJ["eforsyning_supplier_id"]
    assert data["eforsyning_installation_id"] == "1"
    assert "mitid_username" not in data
    assert res["options"] == {"auto_sync": True, "auto_sync_hour": 6, "sync_reminder": False}
    uid = flow.async_set_unique_id.await_args.args[0]
    assert uid.startswith("eforsyning:b30a6948") and fx.USERNAME not in uid


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exc", "error"),
    [(EforsyningLoginError("x"), "invalid_auth"), (EforsyningError("x"), "cannot_connect"), (ValueError("x"), "unknown")],
)
async def test_flow_eforsyning_errors(exc, error) -> None:
    flow = _flow(dict(HJ))
    with patch("kmd_easy_energy.config_flow.async_validate_eforsyning", AsyncMock(side_effect=exc)):
        res = await flow.async_step_eforsyning(
            {"eforsyning_username": fx.USERNAME, "eforsyning_password": fx.PASSWORD}
        )
    assert res["type"] == "form" and res["errors"]["base"] == error


@pytest.mark.asyncio
async def test_flow_custom_eforsyning_requires_supplier_id_and_picks_installation() -> None:
    from kmd_easy_energy.config_flow import CUSTOM_EFORSYNING

    flow = _flow(dict(CUSTOM_EFORSYNING))
    form = await flow.async_step_eforsyning()
    assert "eforsyning_supplier_id" in [str(k) for k in form["data_schema"].schema]
    res = await flow.async_step_eforsyning({"eforsyning_username": "1", "eforsyning_password": "2"})
    assert res["errors"] == {"eforsyning_supplier_id": "eforsyning_supplier_required"}
    two = [dict(fx.INSTALLATIONS["Installationer"][0]), dict(fx.INSTALLATIONS["Installationer"][0], InstallationNr=2)]
    with patch("kmd_easy_energy.config_flow.async_validate_eforsyning", AsyncMock(return_value=two)):
        res = await flow.async_step_eforsyning(
            {"eforsyning_username": "1", "eforsyning_password": "2", "eforsyning_supplier_id": fx.SUPPLIER_ID}
        )
    assert res["step_id"] == "eforsyning_installation"
    res = await flow.async_step_eforsyning_installation({"eforsyning_installation_id": "2"})
    assert res["data"]["eforsyning_installation_id"] == "2"


def test_translations_cover_eforsyning_steps() -> None:
    for rel in ("strings.json", "translations/en.json", "translations/da.json"):
        data = json.loads((ROOT / "custom_components/kmd_easy_energy" / rel).read_text())
        steps = data["config"]["step"]
        for step in (
            "eforsyning",
            "eforsyning_directory",
            "eforsyning_supplier",
            "eforsyning_installation",
            "reconfigure_eforsyning",
        ):
            assert step in steps
            desc = steps[step].get("description", "")
            assert "<" not in desc and ">" not in desc
        assert {"eforsyning_username", "eforsyning_password", "eforsyning_supplier_id"} <= set(steps["eforsyning"]["data"])
        assert "{status_badge}" in steps["eforsyning"]["description"]
        assert "eforsyning_directory_url" in steps["eforsyning_directory"]["data"]
        assert "eforsyning_supplier_id" in steps["eforsyning_supplier"]["data"]
        assert {
            "invalid_auth",
            "cannot_connect",
            "eforsyning_supplier_required",
            "eforsyning_supplier_lookup_failed",
        } <= set(data["config"]["error"])
        assert {"auto_sync", "auto_sync_hour"} <= set(data["options"]["step"]["init"]["data"])
        raw_dump = json.dumps(data)
        assert "https://" not in raw_dump and "http://" not in raw_dump
    da_ef_desc = json.loads(
        (ROOT / "custom_components/kmd_easy_energy/translations/da.json").read_text()
    )["config"]["step"]["eforsyning"]["description"]
    assert "50+" in da_ef_desc
    assert "Sorø Fjernvarme" in da_ef_desc
    assert "Eksperimentel" not in da_ef_desc


# ---------------------------------------------- discovery & directory (B + C)
def test_is_uuid_and_normalize_eforsyning_url() -> None:
    assert is_uuid("8B563AC8-706E-45C6-A23C-A6CABCAE3E41")
    assert is_uuid(' "{8B563AC8-706E-45C6-A23C-A6CABCAE3E41}" ')
    assert not is_uuid("horsens")
    assert normalize_eforsyning_url("horsens") == "https://eforsyning.dk/horsens/"
    assert normalize_eforsyning_url("/horsens/") == "https://eforsyning.dk/horsens/"
    assert normalize_eforsyning_url("eforsyning.dk/horsens") == "https://eforsyning.dk/horsens/"
    assert normalize_eforsyning_url("www.vejlefjernvarme.dk/eforsyning") == "https://www.vejlefjernvarme.dk/eforsyning/"
    assert normalize_eforsyning_url("https://www.vejlefjernvarme.dk/eforsyning") == "https://www.vejlefjernvarme.dk/eforsyning/"
    for bad in (
        "",
        "http://eforsyning.dk/horsens/",
        "javascript:alert(1)",
        "https://localhost/eforsyning/",
        "https://127.0.0.1/eforsyning/",
        "https://ha.local/eforsyning/",
        "https://eforsyning.dk:8443/horsens/",
        "https://user:pass@eforsyning.dk/horsens/",
    ):
        assert normalize_eforsyning_url(bad) is None


def test_parse_umbraco_suppliers_single_multi_and_fallback() -> None:
    single = (
        '<script>indstillinger.umbraco = {"firmaNavn":"Fjernvarme Horsens","eforsyninger":'
        '[{"forsyningId":"8B563AC8-706E-45C6-A23C-A6CABCAE3E41","siteUrl":"https://eforsyning.dk/horsens/",'
        '"appServerUrl":"https://apiapp.dff-edb.dk/horsens/"}]};</script>'
    )
    res = parse_umbraco_suppliers(single, "https://eforsyning.dk/horsens/")
    assert res == [{
        "supplier_id": "8B563AC8-706E-45C6-A23C-A6CABCAE3E41",
        "name": "Fjernvarme Horsens",
        "portal_url": "https://eforsyning.dk/horsens/",
        "app_server_url": "https://apiapp.dff-edb.dk/horsens/",
    }]

    multi = (
        '<script>indstillinger.umbraco = {"firmaNavn":"Kjellerup Fjernvarme Amba","eforsyninger":['
        '{"forsyningId":"07026EBC-5635-4A70-B381-34BB896ACEDD","siteUrl":"https://eforsyning.dk/kjellerupfjernvarme-varme/","appServerUrl":"https://apiapp.dff-edb.dk/kjellerup/"},'
        '{"forsyningId":"8CD51FA1-33B8-4982-8C39-A830E6AE1D79","siteUrl":"https://eforsyning.dk/kjellerupfjernvarme-vand/","appServerUrl":"https://apiapp.dff-edb.dk/kjellerupvand/"}'
        ']};</script>'
    )
    matched = parse_umbraco_suppliers(multi, "https://eforsyning.dk/kjellerupfjernvarme-varme/")
    assert len(matched) == 1 and matched[0]["supplier_id"] == "07026EBC-5635-4A70-B381-34BB896ACEDD"
    all_choices = parse_umbraco_suppliers(multi, "https://eforsyning.dk/other/")
    assert len(all_choices) == 2

    fallback = '<script>var x = { forsyningId: "8B563AC8-706E-45C6-A23C-A6CABCAE3E41" };</script>'
    fb = parse_umbraco_suppliers(fallback, "https://eforsyning.dk/horsens/")
    assert len(fb) == 1 and fb[0]["supplier_id"] == "8B563AC8-706E-45C6-A23C-A6CABCAE3E41"


def test_parse_eforsyning_directory_filters_water_and_albertslund() -> None:
    sample_html = """
    <a href="javascript:selectPlant('https://eforsyning.dk/addit/');"><h5>Addit Vandv&#xE6;rk</h5></a>
    <a href="javascript:selectPlant('https://eforsyning.dk/albertslund/');"><h5>Albertslund Forsyning</h5></a>
    <a href="javascript:selectPlant('https://eforsyning.dk/htf/');"><h5>H&#xF8;je Taastrup Fjernvarme</h5></a>
    <a href="javascript:selectPlant('https://eforsyning.dk/aulumfjernvarme/');"><h5>Aulum Fjernvarme a.m.b.a. og Aulum Vandv&#xE6;rk a.m.b.a.</h5></a>
    <a href="javascript:selectPlant('https://eforsyning.dk/horsens/');"><h5>Fjernvarme Horsens</h5></a>
    <a href="javascript:selectPlant('https://www.vejlefjernvarme.dk/eforsyning/');"><h5>Vejle Fjernvarme</h5></a>
    """
    parsed = parse_eforsyning_directory(sample_html)
    names = [p["name"] for p in parsed]
    assert "Addit Vandværk" not in names
    assert "Albertslund Forsyning" not in names
    assert "Høje Taastrup Fjernvarme" not in names
    assert names == [
        "Aulum Fjernvarme a.m.b.a. og Aulum Vandværk a.m.b.a.",
        "Fjernvarme Horsens",
        "Vejle Fjernvarme",
    ]


class _LookupSession:
    def __init__(self, responses: dict[str, tuple[int, str]]) -> None:
        self._responses = responses
        self.urls: list[str] = []

    def get(self, url: str, **kwargs):
        self.urls.append(url)
        for key, val in self._responses.items():
            if key in url:
                status, text = val
                return _FakeResp(status, text, url)
        return _FakeResp(404, "", url)


class _FakeResp:
    def __init__(self, status: int, text: str, url: str) -> None:
        self.status = status
        self._text = text
        self.url = url

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def text(self) -> str:
        return self._text

    async def json(self, content_type=None):
        return json.loads(self._text)


@pytest.mark.asyncio
async def test_async_resolve_supplier_input_slug_and_errors() -> None:
    horsens_html = (
        '<script>indstillinger.umbraco = {"firmaNavn":"Fjernvarme Horsens","eforsyninger":'
        '[{"forsyningId":"8B563AC8-706E-45C6-A23C-A6CABCAE3E41","siteUrl":"https://eforsyning.dk/horsens/"}]};</script>'
    )
    gvs_json = json.dumps({
        "AppServerUri": "https://apiapp.dff-edb.dk/horsens/",
        "EforsyningUri": "https://eforsyning.dk/horsens/",
        "FirmaInfo": {"firmaNavn": "Fjernvarme Horsens", "by": "Horsens"},
    })
    sess = _LookupSession({
        "GetVaerkSettings": (200, gvs_json),
        "eforsyning.dk/horsens/": (200, horsens_html),
    })
    resolved = await async_resolve_supplier_input(sess, "horsens")
    assert len(resolved) == 1
    assert resolved[0]["supplier_id"] == "8B563AC8-706E-45C6-A23C-A6CABCAE3E41"
    assert resolved[0]["name"] == "Fjernvarme Horsens"
    assert resolved[0]["city"] == "Horsens"

    with pytest.raises(EforsyningError):
        await async_resolve_supplier_input(sess, "http://insecure.example/x")
    with pytest.raises(EforsyningError):
        await async_resolve_supplier_input(_LookupSession({"eforsyning.dk/empty/": (200, "<html></html>")}), "empty")


def test_parse_eforsyning_vaerker_directory_filters_and_normalizes() -> None:
    payload = [
        *fx.VAERKSLISTE,
        {
            "vaerkNavn": "Albertslund Forsyning",
            "forsyningId": "cccccccc-dddd-eeee-ffff-111111111111",
            "eforsyningKey": "11111111-1111-1111-1111-111111111111",
            "eforsyningFirmanavn": "Albertslund Forsyning",
            "appServerUri": "https://api.example.invalid/alb/",
            "siteUrl": "https://eforsyning.dk/albertslund/",
            "route": "albertslund",
        },
        {
            "vaerkNavn": "Odder Forsyningsselskab I/S",
            "forsyningId": "dddddddd-eeee-ffff-1111-222222222222",
            "eforsyningKey": "22222222-2222-2222-2222-222222222222",
            "eforsyningFirmanavn": "Odder Varmeværk",
            "appServerUri": "https://api.example.invalid/odder/",
            "siteUrl": "https://localhost:51144/odderforsyningsselskab-varme/",
            "route": "odderforsyningsselskab-varme",
        },
        {
            "vaerkNavn": "Spildevand Test",
            "forsyningId": "eeeeeeee-ffff-1111-2222-333333333333",
            "eforsyningKey": "33333333-3333-3333-3333-333333333333",
            "eforsyningFirmanavn": "Spildevand Test",
            "appServerUri": "https://api.example.invalid/spildevand/",
            "siteUrl": "https://eforsyning.dk/spildevand/",
            "route": "spildevand",
        },
    ]
    parsed = parse_eforsyning_vaerker_directory(payload)
    assert [p["name"] for p in parsed] == ["Odder Varmeværk", "Testværk"]
    assert parsed[0]["portal_url"] == "https://eforsyning.dk/odderforsyningsselskab-varme/"
    assert parsed[1]["supplier_id"] == fx.SUPPLIER_ID


@pytest.mark.asyncio
async def test_async_resolve_and_directory_use_umbraco18_vaerksliste() -> None:
    sess = _LookupSession(
        {"GetVaerkerMedEforsyningerForTekniker": (200, json.dumps(fx.VAERKSLISTE))}
    )
    directory = await async_fetch_eforsyning_directory(sess)
    assert [d["name"] for d in directory] == ["Testværk"]
    assert directory[0]["portal_url"] == fx.PORTAL_URL

    by_slug = await async_resolve_supplier_input(sess, "testvaerk")
    assert len(by_slug) == 1
    assert by_slug[0]["supplier_id"] == fx.SUPPLIER_ID
    assert by_slug[0]["app_server_url"] == fx.APP_SERVER
    assert by_slug[0]["eforsyning_key"] == fx.EFORSYNING_KEY

    by_uuid = await async_resolve_supplier_input(sess, fx.SUPPLIER_ID)
    assert len(by_uuid) == 1
    assert by_uuid[0]["app_server_url"] == fx.APP_SERVER


@pytest.mark.asyncio
async def test_flow_eforsyning_directory_and_url_lookup() -> None:
    from kmd_easy_energy.config_flow import DIRECTORY_EFORSYNING_ID, KMDEasyEnergyConfigFlow

    flow = _flow(dict(HJ))
    flow._utilities_cache = [
        {
            "id": "soroe-fjernvarme",
            "name": "Sorø Fjernvarme",
            "city": "Sorø",
            "portal_url": "https://eforsyning.dk/soroe/",
            "status": "confirmed",
            "backend": "eforsyning",
            "eforsyning_supplier_id": "CE44A147-CE18-483B-81AF-29A188E33067",
        }
    ]
    with patch(
        "kmd_easy_energy.config_flow.async_fetch_eforsyning_directory",
        AsyncMock(return_value=[
            {"name": "Avedøre Fjernvarme", "portal_url": "https://eforsyning.dk/avedore/"},
            {"name": "Sorø Fjernvarme", "portal_url": "https://eforsyning.dk/soroe/"},
        ]),
    ), patch("kmd_easy_energy.config_flow.async_get_clientsession"):
        form = await flow.async_step_eforsyning_directory()
    assert form["step_id"] == "eforsyning_directory"

    with patch(
        "kmd_easy_energy.config_flow.async_resolve_supplier_input",
        AsyncMock(return_value=[{
            "supplier_id": "CE44A147-CE18-483B-81AF-29A188E33067",
            "name": "Sorø Fjernvarme",
            "city": "Sorø",
            "portal_url": "https://eforsyning.dk/soroe/",
        }]),
    ), patch("kmd_easy_energy.config_flow.async_get_clientsession"):
        next_step = await flow.async_step_eforsyning_directory(
            {"eforsyning_directory_url": "https://eforsyning.dk/soroe/"}
        )
    assert next_step["step_id"] == "eforsyning"
    assert flow._selected_utility["id"] == "soroe-fjernvarme"
    assert flow._selected_utility["status"] == "confirmed"

    # Offline directory fallback goes straight to manual eforsyning step
    offline_flow = _flow(dict(HJ))
    with patch(
        "kmd_easy_energy.config_flow.async_fetch_eforsyning_directory",
        AsyncMock(side_effect=EforsyningError("offline")),
    ), patch("kmd_easy_energy.config_flow.async_get_clientsession"):
        fb = await offline_flow.async_step_eforsyning_directory()
    assert fb["step_id"] == "eforsyning"
    assert offline_flow._selected_utility["id"] == "eforsyning-custom"

    # Manual slug lookup on eforsyning-custom sets real utility name & portal URL
    from kmd_easy_energy.config_flow import CUSTOM_EFORSYNING

    slug_flow = _flow(dict(CUSTOM_EFORSYNING))
    with patch(
        "kmd_easy_energy.config_flow.async_resolve_supplier_input",
        AsyncMock(return_value=[{
            "supplier_id": "A16B623F-9AE8-4152-949B-03B19A96F644",
            "name": "Avedøre Fjernvarme amba",
            "city": "Hvidovre",
            "portal_url": "https://eforsyning.dk/avedore/",
        }]),
    ), patch(
        "kmd_easy_energy.config_flow.async_validate_eforsyning",
        AsyncMock(return_value=fx.INSTALLATIONS["Installationer"]),
    ), patch("kmd_easy_energy.config_flow.async_get_clientsession"):
        created = await slug_flow.async_step_eforsyning({
            "eforsyning_username": fx.USERNAME,
            "eforsyning_password": fx.PASSWORD,
            "eforsyning_supplier_id": "avedore",
        })
    assert created["type"] == "create_entry"
    assert created["title"] == "Avedøre Fjernvarme amba"
    assert created["data"]["portal_url"] == "https://eforsyning.dk/avedore/"
    assert created["data"]["eforsyning_supplier_id"] == "A16B623F-9AE8-4152-949B-03B19A96F644"

    # Multi-candidate portal shows eforsyning_supplier step and finishes setup
    multi_flow = _flow(dict(CUSTOM_EFORSYNING))
    with patch(
        "kmd_easy_energy.config_flow.async_resolve_supplier_input",
        AsyncMock(return_value=[
            {"supplier_id": "0EF3EA2A-DA10-416F-AF1C-B36FD44393C9", "name": "Ringkøbing", "portal_url": "https://eforsyning.dk/rfv/"},
            {"supplier_id": "2B956C80-A167-43DC-A29A-10F87AE69CFD", "name": "Tim", "portal_url": "https://eforsyning.dk/rfv-tim-fjernvarme/"},
        ]),
    ), patch("kmd_easy_energy.config_flow.async_get_clientsession"):
        pick = await multi_flow.async_step_eforsyning({
            "eforsyning_username": fx.USERNAME,
            "eforsyning_password": fx.PASSWORD,
            "eforsyning_supplier_id": "rfv",
        })
    assert pick["step_id"] == "eforsyning_supplier"
    with patch(
        "kmd_easy_energy.config_flow.async_validate_eforsyning",
        AsyncMock(return_value=fx.INSTALLATIONS["Installationer"]),
    ):
        done = await multi_flow.async_step_eforsyning_supplier({
            "eforsyning_supplier_id": "2B956C80-A167-43DC-A29A-10F87AE69CFD"
        })
    assert done["type"] == "create_entry"
    assert done["title"] == "Tim"


@pytest.mark.asyncio
async def test_diagnostics_redact_eforsyning_credentials() -> None:
    from kmd_easy_energy.diagnostics import async_get_config_entry_diagnostics

    entry = SimpleNamespace(
        entry_id="e1", title="Hjørring", unique_id="eforsyning:x", domain="kmd_easy_energy",
        version=1, data=dict(EF_ENTRY, eforsyning_installation_id="1"), options={},
    )
    hass = MagicMock()
    hass.data = {"kmd_easy_energy": {}}
    out = await async_get_config_entry_diagnostics(hass, entry)
    dumped = json.dumps(out, default=str)
    assert fx.PASSWORD not in dumped and fx.USERNAME not in dumped
    assert out["entry"]["data"]["eforsyning_password"] == "**REDACTED**"


def test_normalize_eforsyning_login_modes() -> None:
    assert normalize_eforsyning_login(" 123456 ") == ("consumer", "123456")
    assert normalize_eforsyning_login(" 123\u00a0456\u200b ") == ("consumer", "123456")
    assert normalize_eforsyning_login("0042") == ("consumer", "0042")
    assert normalize_eforsyning_login("  Hans.Nielsen+1@Example.DK ") == (
        "euser",
        "hans.nielsen+1@example.dk",
    )
    assert normalize_eforsyning_login("\ufeffHans.Nielsen@Example.DK\u200b") == (
        "euser",
        "hans.nielsen@example.dk",
    )
    assert normalize_eforsyning_login("bruger1") == ("user", "BRUGER1")
    assert normalize_eforsyning_login("") == ("consumer", "")


@pytest.mark.asyncio
async def test_euser_email_login_sequence_and_ejendom_nr_in_getforbrug() -> None:
    email_raw = "  Hans.Nielsen@Example.DK "
    email_norm = "hans.nielsen@example.dk"
    installs = {
        "Installationer": [
            dict(
                fx.INSTALLATIONS["Installationer"][0],
                EjendomNr=54321,
                AktivNr=1,
                InstallationNr=1,
            )
        ]
    }
    session = fx.FakeSession({"FindInstallationer": installs})
    client = EforsyningClient(session, email_raw, fx.PASSWORD, fx.SUPPLIER_ID)
    out = await client.async_fetch(date(2026, 11, 5), years_back=0)

    urls = [c["url"] for c in session.calls]
    assert urls[1] == f"{fx.APP_SERVER}system/getsecuritytoken/project/app/euser/{email_norm}"
    assert (
        urls[2]
        == f"{fx.APP_SERVER}system/login/project/app/euser/{email_norm}/installation/1/id/{ACCESS}"
    )

    forbrug_calls = [c for c in session.calls if "getforbrug" in c["url"]]
    assert forbrug_calls
    for call in forbrug_calls:
        assert "&unr=54321&anr=1&inr=1" in call["url"]
        body = json.loads(call["data"])
        assert body["Ejendomnr"] == "54321"
        serialized_call = json.dumps(call, default=str)
        assert email_norm not in serialized_call and "Hans.Nielsen" not in serialized_call
        assert fx.PASSWORD not in serialized_call

    serialized_out = json.dumps(out, default=str, ensure_ascii=False)
    assert email_norm not in serialized_out
    assert fx.PASSWORD not in serialized_out


@pytest.mark.asyncio
async def test_euser_missing_ejendom_nr_raises_error() -> None:
    bad_installs = {
        "Installationer": [
            {
                "EjendomNr": None,
                "Adresse": "Testvej 1",
                "InstallationNr": 1,
                "AktivNr": 1,
            }
        ]
    }
    session = fx.FakeSession({"FindInstallationer": bad_installs})
    client = EforsyningClient(session, "hans@example.dk", fx.PASSWORD, fx.SUPPLIER_ID)
    with pytest.raises(EforsyningError, match="ejendomsnummer"):
        await client.async_fetch(date(2026, 11, 5), years_back=0)
    assert not any("getforbrug" in c["url"] for c in session.calls)


@pytest.mark.asyncio
async def test_euser_multi_property_duplicate_installation_nr_selection() -> None:
    two_props = [
        {"EjendomNr": 1001, "AktivNr": 1, "InstallationNr": 1, "Adresse": "Vej 1"},
        {"EjendomNr": 2002, "AktivNr": 1, "InstallationNr": 1, "Adresse": "Vej 2"},
    ]
    assert installation_option_id(two_props[1], include_ejendom=True) == "2002:1:1"
    flow = _flow(dict(HJ))
    with patch(
        "kmd_easy_energy.config_flow.async_validate_eforsyning",
        AsyncMock(return_value=two_props),
    ):
        step = await flow.async_step_eforsyning(
            {"eforsyning_username": "Hans@Example.DK", "eforsyning_password": fx.PASSWORD}
        )
    assert step["step_id"] == "eforsyning_installation"
    field_schema = next(iter(step["data_schema"].schema.values()))
    option_values = [opt["value"] for opt in field_schema.config["options"]]
    assert option_values == ["1001:1:1", "2002:1:1"]

    res = await flow.async_step_eforsyning_installation({"eforsyning_installation_id": "2002:1:1"})
    assert res["type"] == "create_entry"
    assert res["data"]["eforsyning_username"] == "hans@example.dk"
    assert res["data"]["eforsyning_installation_id"] == "2002:1:1"

    session = fx.FakeSession({"FindInstallationer": {"Installationer": two_props}})
    client = EforsyningClient(
        session, "Hans@Example.DK", fx.PASSWORD, fx.SUPPLIER_ID, installation_id="2002:1:1"
    )
    await client.async_fetch(date(2026, 11, 5), years_back=0)
    assert client.installation["EjendomNr"] == 2002
    forbrug_calls = [c for c in session.calls if "getforbrug" in c["url"]]
    assert forbrug_calls and "&unr=2002&anr=1&inr=1" in forbrug_calls[0]["url"]


def test_eforsyning_unique_id_preserves_consumer_and_normalizes_email() -> None:
    from kmd_easy_energy.config_flow import eforsyning_unique_id

    expected_legacy = (
        f"eforsyning:{fx.SUPPLIER_ID.lower()}:"
        + hashlib.sha256(f"{fx.SUPPLIER_ID.lower()}|123456".encode()).hexdigest()[:12]
    )
    assert eforsyning_unique_id(fx.SUPPLIER_ID, "123456") == expected_legacy

    uid_upper = eforsyning_unique_id(fx.SUPPLIER_ID, "User@Example.DK")
    uid_lower = eforsyning_unique_id(fx.SUPPLIER_ID, " user@example.dk ")
    assert uid_upper == uid_lower
    assert "user@example.dk" not in uid_lower.lower()


@pytest.mark.asyncio
async def test_diagnostics_redact_eforsyning_email_credentials() -> None:
    from kmd_easy_energy.diagnostics import async_get_config_entry_diagnostics

    email = "hans.nielsen@example.dk"
    entry = SimpleNamespace(
        entry_id="e1",
        title="Næstved Fjernvarme",
        unique_id="eforsyning:euser",
        domain="kmd_easy_energy",
        version=1,
        data=dict(
            EF_ENTRY,
            eforsyning_username=email,
            eforsyning_installation_id="1001:1:1",
        ),
        options={},
    )
    hass = MagicMock()
    hass.data = {"kmd_easy_energy": {}}
    out = await async_get_config_entry_diagnostics(hass, entry)
    dumped = json.dumps(out, default=str)
    assert email not in dumped
    assert fx.PASSWORD not in dumped
    assert out["entry"]["data"]["eforsyning_username"] == "**REDACTED**"
    assert out["entry"]["data"]["eforsyning_password"] == "**REDACTED**"


def test_services_and_notice() -> None:
    assert "\nsync:" in (ROOT / "custom_components/kmd_easy_energy/services.yaml").read_text()
    notice = (ROOT / "NOTICE").read_text()
    assert "kpoppel/homeassistant-eforsyning" in notice and "Apache License" in notice
    header = (ROOT / "custom_components/kmd_easy_energy/api/eforsyning_client.py").read_text()[:1500]
    assert "kpoppel/homeassistant-eforsyning" in header and "Apache License" in header
    assert "changes" in header.lower()


def test_parse_billing_summary_variants_and_pii_safety() -> None:
    # 1) Standard MWh + "Til indbetaling", ignoring Restance & meter text
    mwh = parse_billing_summary(fx.billing_response())
    assert mwh["remaining_dkk"] == 1011.45
    assert mwh["expected_total_dkk"] == 5781.45
    assert mwh["aconto_paid_dkk"] == 4770.0  # Restance 1590 excluded
    assert mwh["aconto_total_dkk"] == 4770.0
    assert mwh["energy_ytd_kwh"] == 3361.0
    assert mwh["energy_remaining_kwh"] == 2144.0
    assert mwh["energy_forecast_kwh"] == 5505.0
    assert mwh["fixed_ex_vat_dkk"] == 2237.09
    assert mwh["vat_dkk"] == 1156.29
    assert "999999" not in json.dumps(mwh)
    assert "tekst" not in json.dumps(mwh)

    # 2) kWh + "Total med moms" + "Årets forventede beløb til opkrævning" (Sorø #85)
    soroe = parse_billing_summary(
        fx.billing_response(
            [
                {"linieType": "3", "antalEnheder": "4.200", "enhed": "kWh", "tekst": "88776655", "ialt": "2.940,00"},
                {"linieType": "3", "antalEnheder": "1.800", "enhed": "kWh", "tekst": "Forventet forbrug: 01-10-2026 til 31-12-2026", "ialt": "1.260,00"},
                {"linieType": "12", "tekst": "Total med moms", "ialt": "7.500,00"},
                {"linieType": "18", "tekst": "Opkrævet aconto", "ialt": "-6.000,00"},
                {"linieType": "20", "tekst": "Forventet indbetalt", "ialt": "-2.000,00"},
                {"linieType": "12", "tekst": "Årets forventede beløb til opkrævning", "ialt": "-500,00"},
            ]
        )
    )
    assert soroe["energy_ytd_kwh"] == 4200.0
    assert soroe["energy_forecast_kwh"] == 6000.0
    assert soroe["expected_total_dkk"] == 7500.0
    assert soroe["aconto_total_dkk"] == 8000.0
    assert soroe["remaining_dkk"] == -500.0
    assert "88776655" not in json.dumps(soroe)

    # 3) GJ exact 1/0.0036 conversion + mid-year split + motivation + "Til udbetaling"
    gj = parse_billing_summary(
        fx.billing_response(
            [
                {"linieType": "3", "antalEnheder": "1,8", "enhed": "Gj", "tekst": "11122233", "ialt": "300,00"},
                {"linieType": "3", "antalEnheder": "1,8", "enhed": "Gj", "tekst": "11122233", "ialt": "320,00"},
                {"linieType": "3", "antalEnheder": "3,6", "enhed": "Gj", "tekst": "Prognose: 01-07-2026 til 31-12-2026", "ialt": "640,00"},
                {"linieType": "22", "tekst": "Bonus", "ialt": "-100,00"},
                {"linieType": "12", "tekst": "Total, inkl. moms", "ialt": "3.000,00"},
                {"linieType": "18", "tekst": "Opkrævet aconto", "ialt": "-3.400,00"},
                {"linieType": "12", "tekst": "Til udbetaling", "ialt": "400,00"},
            ]
        )
    )
    assert gj["energy_ytd_kwh"] == 1000.0
    assert gj["energy_remaining_kwh"] == 1000.0
    assert gj["energy_forecast_kwh"] == 2000.0
    assert gj["motivation_ex_vat_dkk"] == -100.0
    assert gj["remaining_dkk"] == -400.0

    # 4) Signed "Årets forventede resultat" (#56)
    signed = parse_billing_summary(
        fx.billing_response(
            [
                {"linieType": "3", "antalEnheder": "5,290", "enhed": "MWh", "tekst": "6464705", "ialt": "2.073,68"},
                {"linieType": "12", "tekst": "Total med moms", "ialt": "8.324,46"},
                {"linieType": "18", "tekst": "Opkrævet acontorate (med moms)", "ialt": "-1.700,00"},
                {"linieType": "20", "tekst": "Forventet indbetalt", "ialt": "-6.800,00"},
                {"linieType": "12", "tekst": "Årets forventede resultat", "ialt": "-175,54"},
            ]
        )
    )
    assert signed["expected_total_dkk"] == 8324.46
    assert signed["aconto_paid_dkk"] == 1700.0
    assert signed["aconto_upcoming_dkk"] == 6800.0
    assert signed["aconto_total_dkk"] == 8500.0
    assert signed["remaining_dkk"] == -175.54

    assert parse_billing_summary(fx.NO_DATA_ERROR) == {}
    assert parse_billing_summary({"faktlini": []}) == {}

    # 5) Sign preservation on positive linieType 18/20 + cross-check rejection on contradictory lines
    reversed_aconto = parse_billing_summary(
        fx.billing_response(
            [
                {"linieType": "12", "tekst": "Total før moms", "ialt": "3.200,00"},
                {"linieType": "10", "tekst": "Moms", "ialt": "800,00"},
                {"linieType": "18", "tekst": "Aconto tilbageførsel", "ialt": "500,00"},
            ]
        )
    )
    assert reversed_aconto["expected_total_dkk"] == 4000.0
    assert reversed_aconto["aconto_paid_dkk"] == -500.0
    assert reversed_aconto["remaining_dkk"] == 4500.0

    contradictory = parse_billing_summary(
        fx.billing_response(
            [
                {"linieType": "12", "tekst": "Total med moms", "ialt": "10.000,00"},
                {"linieType": "18", "tekst": "Opkrævet aconto", "ialt": "-6.000,00"},
                {"linieType": "12", "tekst": "Til udbetaling", "ialt": "2.000,00"},
            ]
        )
    )
    assert contradictory["expected_total_dkk"] == 10000.0
    assert contradictory["aconto_total_dkk"] == 6000.0
    assert "remaining_dkk" not in contradictory

    inverted_neutral = parse_billing_summary(
        fx.billing_response(
            [
                {"linieType": "12", "tekst": "Total med moms", "ialt": "8.000,00"},
                {"linieType": "18", "tekst": "Opkrævet aconto", "ialt": "-9.000,00"},
                {"linieType": "12", "tekst": "Årets forventede resultat", "ialt": "1.000,00"},
            ]
        )
    )
    assert inverted_neutral["remaining_dkk"] == -1000.0

    # 6) Arrears + upcoming (linieType 18 Restance / Ikke betalt + linieType 20)
    dec_roll = parse_billing_summary(
        fx.billing_response(
            [
                {"linieType": "12", "tekst": "Total (incl.moms)", "ialt": "5.781,45"},
                {"linieType": "18", "tekst": "Tidl. opkrævet (incl. moms)", "ialt": "-4.770,00"},
                {"linieType": "18", "tekst": "Restance", "ialt": "1.590,00"},
                {"linieType": "20", "tekst": "Forventet indbetalt", "ialt": "-1.590,00"},
                {"linieType": "12", "tekst": "Til indbetaling", "ialt": "1.011,45"},
            ]
        )
    )
    assert dec_roll["aconto_paid_dkk"] == 3180.0
    assert dec_roll["aconto_upcoming_dkk"] == 1590.0
    assert dec_roll["aconto_total_dkk"] == 4770.0
    assert dec_roll["remaining_dkk"] == 1011.45

    unpaid_rate = parse_billing_summary(
        fx.billing_response(
            [
                {"linieType": "12", "tekst": "Total med moms", "ialt": "8.269,09"},
                {"linieType": "18", "tekst": "Opkrævet acontorate (med moms)", "ialt": "-3.400,00"},
                {"linieType": "18", "tekst": "Ikke betalt Acontorate", "ialt": "1.700,00"},
                {"linieType": "20", "tekst": "Forventet indbetalt: 16-04-2023 til 31-12-2023", "ialt": "-5.100,00"},
                {"linieType": "12", "tekst": "Årets forventede resultat", "ialt": "1.469,09"},
            ]
        )
    )
    assert unpaid_rate["aconto_paid_dkk"] == 1700.0
    assert unpaid_rate["aconto_upcoming_dkk"] == 5100.0
    assert unpaid_rate["aconto_total_dkk"] == 6800.0
    assert unpaid_rate["remaining_dkk"] == 1469.09

    # 7) Explicit debit/credit line with a small fee/carryover (100 kr.) is preserved
    fee_diff = parse_billing_summary(
        fx.billing_response(
            [
                {"linieType": "12", "tekst": "Total med moms", "ialt": "10.000,00"},
                {"linieType": "18", "tekst": "Opkrævet aconto", "ialt": "-9.500,00"},
                {"linieType": "12", "tekst": "Til indbetaling", "ialt": "600,00"},
            ]
        )
    )
    assert fee_diff["expected_total_dkk"] == 10000.0
    assert fee_diff["aconto_total_dkk"] == 9500.0
    assert fee_diff["remaining_dkk"] == 600.0


@pytest.mark.asyncio
async def test_eforsyning_billing_summary_aktivnr_fallback_and_reload(tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []
    urls: list[str] = []

    def billing_route(method, url, kwargs):
        urls.append(url)
        body = json.loads(kwargs["data"])
        calls.append(body)
        if body["aktivnr"] != 0:
            return {"faktlini": []}
        return fx.billing_response()

    session = fx.FakeSession({"getberegnregnskab": billing_route})
    out = await _client(session).async_fetch(date(2026, 11, 5), years_back=0)
    assert [c["aktivnr"] for c in calls] == [1, 0]
    assert "&anr=1" in urls[0] and "&anr=0" in urls[1]
    assert out["billing_checked"] is True
    assert out["billing_summary"]["remaining_dkk"] == 1011.45

    # Sync triggers one reload when CAP_SETTLEMENT unlocks, and preserves on transient error
    coord, hass, _, store = _ef_coord(tmp_path, FakeStore({}))
    with patch("kmd_easy_energy.coordinator.EforsyningClient.async_fetch", AsyncMock(return_value=out)), patch(
        "kmd_easy_energy.coordinator.copenhagen_today", return_value=date(2026, 11, 5)
    ), patch("kmd_easy_energy.coordinator.async_get_clientsession"):
        await coord.async_sync_eforsyning()
    hass.config_entries.async_schedule_reload.assert_called_once_with("entry-1")
    assert store.data["settlement"]["remaining_dkk"] == 1011.45
    assert store.data["eforsyning"]["billing_checked"] is True
    assert "settlement" in store.data["capabilities"]

    hass.config_entries.async_schedule_reload.reset_mock()
    coord.registered_entity_capabilities = frozenset(store.data["backend_capabilities"])
    second = dict(out)
    second.pop("billing_summary", None)  # same aarsmaerke -> carry forward
    with patch("kmd_easy_energy.coordinator.EforsyningClient.async_fetch", AsyncMock(return_value=second)), patch(
        "kmd_easy_energy.coordinator.copenhagen_today", return_value=date(2026, 11, 6)
    ), patch("kmd_easy_energy.coordinator.async_get_clientsession"):
        await coord.async_sync_eforsyning()
    hass.config_entries.async_schedule_reload.assert_not_called()
    assert store.data["settlement"]["remaining_dkk"] == 1011.45

    # Early period guard: < 30 days into heating year flags early_period=True
    early_fetch = dict(out)
    early_fetch["year_marker"] = {
        "aarsmaerke": 2026,
        "aarsmaerke_start": "01-11-2026",
        "aarsmaerke_slut": "31-10-2027",
    }
    early_fetch["billing_summary"] = {
        **out["billing_summary"],
        "remaining_dkk": -800.0,
        "expected_total_dkk": 7200.0,
        "aconto_total_dkk": 8000.0,
    }
    with patch("kmd_easy_energy.coordinator.EforsyningClient.async_fetch", AsyncMock(return_value=early_fetch)), patch(
        "kmd_easy_energy.coordinator.copenhagen_today", return_value=date(2026, 11, 15)
    ), patch("kmd_easy_energy.coordinator.async_get_clientsession"):
        await coord.async_sync_eforsyning()
    assert store.data["settlement"]["early_period"] is True
    assert store.data["settlement"]["period_days_elapsed"] == 14
    assert store.data["settlement"]["period"] == "01.11.2026 - 31.10.2027"


@pytest.mark.asyncio
async def test_eforsyning_options_save_triggers_missing_billing_backfill(tmp_path: Path) -> None:
    from kmd_easy_energy import _async_entry_updated, _needs_eforsyning_billing_backfill

    ef, hass, entry, _ = _ef_coord(
        tmp_path,
        FakeStore({"eforsyning": {"years": [2026], "readings_last_fetch": 30}}),
    )
    ef.data = {"eforsyning": {"years": [2026], "readings_last_fetch": 30}, "backend_capabilities": []}
    ef.started_auto_sync_signature = ef.auto_sync_signature
    ef.registered_entity_capabilities = None
    ef.async_request_refresh = AsyncMock()
    ef.async_start_sync = AsyncMock()
    hass.data = {"kmd_easy_energy": {entry.entry_id: ef}}

    assert _needs_eforsyning_billing_backfill(ef) is True
    await _async_entry_updated(hass, entry)
    ef.async_start_sync.assert_awaited_once_with(automatic=True)

    ef.async_start_sync.reset_mock()
    ef.data["eforsyning"]["billing_checked"] = True
    assert _needs_eforsyning_billing_backfill(ef) is False
    await _async_entry_updated(hass, entry)
    ef.async_start_sync.assert_not_awaited()


# ------------------------------------------------------- benchmark (normtal)
def _benchmark_routes(**overrides):
    routes = {
        "GetVaerkSettings": fx.SETTINGS_WITH_SITE,
        "umbraco/delivery/api/v2/content": fx.DELIVERY_SAMMENLIGN_PAGE,
        "sammenlign-forbrug": fx.SAMMENLIGN_PAGE,
        "getnormtal": fx.NORMTAL,
    }
    routes.update(overrides)
    return routes


def test_parse_side_data_flattens_vaerksdata() -> None:
    side = parse_side_data(fx.SAMMENLIGN_PAGE)
    assert side["fofScript"] == fx.FOF_SCRIPT
    assert side["menuTekst"] == "Sammenlign forbrug"
    delivery = parse_side_data(fx.DELIVERY_SAMMENLIGN_PAGE)
    assert delivery["fofScript"] == fx.FOF_SCRIPT
    assert parse_side_data({"vaerksdata": [{"Alias": "x", "Value": None}, "junk"]}) == {"x": ""}
    assert parse_side_data({"total": 0, "items": []}) == {}
    assert parse_side_data(None) == {} and parse_side_data({"vaerksdata": "nope"}) == {}


def test_parse_normtal_hadsten_example() -> None:
    bm = parse_normtal(fx.NORMTAL, year=2025, moved_in=date(2019, 6, 1))
    assert bm["normtal_kwh_per_m2"] == 92.0
    assert bm["realiseret_kwh_per_m2"] == 10.0
    assert bm["area_m2"] == 148.0
    assert bm["year"] == 2025
    assert bm["unit"] == "kWh/m²" and bm["source_unit"] == "MWh"
    assert bm["insufficient_data"] is False
    assert bm["area_factors"] == [{"label": "BBR boligareal", "m2": 148.0}]
    assert "realiseret_partial_year" not in bm


def test_parse_normtal_partial_year_zero_normtal_and_bad_answers() -> None:
    # Moved in during the benchmark year: the household figure is not comparable.
    partial = parse_normtal(fx.NORMTAL, year=2025, moved_in=date(2025, 4, 1))
    assert partial["realiseret_kwh_per_m2"] is None
    assert partial["realiseret_partial_year"] is True
    assert partial["normtal_kwh_per_m2"] == 92.0
    # Normtal 0 -> the portal says the data basis is too small.
    zero = parse_normtal({**fx.NORMTAL, "Normtal": "0,000", "Realiseret": "0,000"}, year=2025)
    assert zero["insufficient_data"] is True
    assert zero["normtal_kwh_per_m2"] is None and zero["realiseret_kwh_per_m2"] is None
    # A dot decimal (no comma) is a decimal, not a thousands separator.
    assert parse_normtal({**fx.NORMTAL, "Normtal": "0.092"})["normtal_kwh_per_m2"] == 92.0
    # GJ and m³ units.
    gj = parse_normtal({**fx.NORMTAL, "Enhed": "GJ", "Normtal": "0,36"})
    assert gj["normtal_kwh_per_m2"] == 100.0
    m3 = parse_normtal({**fx.NORMTAL, "Enhed": "m3", "Normtal": "1,25"})
    assert m3["normtal_m3_per_m2"] == 1.25 and m3["unit"] == "m³/m²"
    assert "normtal_kwh_per_m2" not in m3
    # No "I alt" line: sum of the m² factors.
    no_total = {k: v for k, v in fx.NORMTAL.items() if not k.startswith("Forklar3")}
    no_total["Forklar2Værdi"] = "20"
    assert parse_normtal(no_total)["area_m2"] == 168.0
    for bad in (None, {}, {"response": "fejl"}, {**fx.NORMTAL, "Enhed": "kr"}, {**fx.NORMTAL, "Normtal": "x"}):
        assert parse_normtal(bad) == {}


@pytest.mark.asyncio
async def test_fetch_benchmark_posts_raw_script_and_exposes_normtal(caplog) -> None:
    session = fx.FakeSession(_benchmark_routes())
    out = await _client(session).async_fetch(date(2026, 11, 5), years_back=0)
    bm = out["benchmark"]
    assert bm["normtal_kwh_per_m2"] == 92.0 and bm["year"] == 2025
    assert bm["realiseret_kwh_per_m2"] == 10.0 and bm["area_m2"] == 148.0
    assert out["readings"]  # the normal sync data is unaffected

    page = [c for c in session.calls if "umbraco/delivery/api/v2/content" in c["url"]]
    assert [c["url"] for c in page] == [
        "https://umbraco.eforsyning.dk/umbraco/delivery/api/v2/content"
        f"?fetch=children%3A{fx.EFORSYNING_KEY}&filter=contentType%3AsammenlignForbrug&take=2"
    ]
    assert page[0]["method"] == "GET" and ACCESS not in page[0]["url"]
    assert page[0]["headers"]["Accept"] == "application/json"

    post = [c for c in session.calls if "getnormtal" in c["url"]]
    assert len(post) == 1 and post[0]["method"] == "POST"
    assert post[0]["url"] == f"{fx.APP_SERVER}api/getnormtal?id={ACCESS}&unr={fx.USERNAME}&anr=1&inr=1"
    assert post[0]["data"] == fx.FOF_SCRIPT.encode("utf-8")
    assert post[0]["headers"]["Content-Type"].startswith("text/plain")
    assert "skip_auto_headers" not in post[0]
    assert ACCESS not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        {"umbraco/delivery/api/v2/content": (404, {})},
        {"umbraco/delivery/api/v2/content": ValueError("html, not json")},
        {"getnormtal": (500, {})},
        {"getnormtal": (401, {})},
        {"getnormtal": ValueError("not json")},
        {"getnormtal": {"response": "FOF-fejl"}},
        {"getnormtal": lambda *_: 1 / 0},
    ],
)
async def test_benchmark_errors_never_break_the_sync(overrides, caplog) -> None:
    import logging

    caplog.set_level(logging.DEBUG)
    session = fx.FakeSession(_benchmark_routes(**overrides))
    out = await _client(session).async_fetch(date(2026, 11, 5), years_back=0)
    assert "benchmark" not in out  # not checked -> keep cached value
    assert out["readings"] and out["years"] == [2026]
    assert ACCESS not in caplog.text and fx.PASSWORD not in caplog.text


@pytest.mark.asyncio
async def test_benchmark_absent_when_utility_has_no_script_or_site() -> None:
    # Umbraco 18 Delivery API v2 returns empty items when utility has no sammenlignForbrug page.
    session = fx.FakeSession(_benchmark_routes(**{"umbraco/delivery/api/v2/content": {"total": 0, "items": []}}))
    out = await _client(session).async_fetch(date(2026, 11, 5), years_back=0)
    assert out["benchmark"] == {}  # checked: the utility offers none
    assert not [c for c in session.calls if "getnormtal" in c["url"]]

    # Legacy fallback path when vaerksliste returns 404.
    no_script = {"vaerksdata": [{"Alias": "menuTekst", "Value": "Sammenlign forbrug"}]}
    session = fx.FakeSession(
        _benchmark_routes(
            GetVaerkerMedEforsyningerForTekniker=(404, {}),
            **{"sammenlign-forbrug": no_script},
        )
    )
    out = await _client(session).async_fetch(date(2026, 11, 5), years_back=0)
    assert out["benchmark"] == {}  # checked: the utility offers none
    assert not [c for c in session.calls if "getnormtal" in c["url"]]

    for uri in (None, "http://eforsyning.dk/x/", "https://127.0.0.1/x/"):
        settings = {**fx.SETTINGS, "EforsyningUri": uri}
        session = fx.FakeSession(
            _benchmark_routes(
                GetVaerkerMedEforsyningerForTekniker=(404, {}),
                GetVaerkSettings=settings,
            )
        )
        out = await _client(session).async_fetch(date(2026, 11, 5), years_back=0)
        assert out["benchmark"] == {}
        assert not [c for c in session.calls if "sammenlign" in c["url"] or "getnormtal" in c["url"]]


@pytest.mark.asyncio
async def test_benchmark_cleans_umbraco_html_markup_in_fof_script() -> None:
    html_fof = {
        "total": 1,
        "items": [
            {
                "contentType": "sammenlignForbrug",
                "properties": {
                    "fofScript": {
                        "markup": "<p>[+findEjendomsfaktor;101+]<br>[+findNormtal;-1+]</p><p>{&quot;Normtal&quot;: &quot;[normtal_1]&quot;}</p>",
                        "blocks": [],
                    }
                },
            }
        ],
    }
    session = fx.FakeSession(_benchmark_routes(**{"umbraco/delivery/api/v2/content": html_fof}))
    out = await _client(session).async_fetch(date(2026, 11, 5), years_back=0)
    assert out["benchmark"]["normtal_kwh_per_m2"] == 92.0
    post = [c for c in session.calls if "getnormtal" in c["url"]]
    assert post[0]["data"] == b'[+findEjendomsfaktor;101+]\n[+findNormtal;-1+]\n{"Normtal": "[normtal_1]"}'


def test_mapping_keeps_benchmark_until_a_fetch_says_otherwise() -> None:
    bm = parse_normtal(fx.NORMTAL, year=2025)
    state = apply_eforsyning_data({}, {**_readings(), "benchmark": bm}, date(2026, 11, 5))
    assert state["benchmark"]["normtal_kwh_per_m2"] == 92.0
    state = apply_eforsyning_data(state, _readings(), date(2026, 11, 6))  # not checked
    assert state["benchmark"]["normtal_kwh_per_m2"] == 92.0
    state = apply_eforsyning_data(state, {**_readings(), "benchmark": {}}, date(2026, 11, 7))
    assert "benchmark" not in state


@pytest.mark.asyncio
async def test_eforsyning_sync_benchmark_sensor_capability_and_overview(tmp_path: Path) -> None:
    from kmd_easy_energy.sensor import KMDBenchmarkSensor, KMDOverviewSensor, sensors_for

    out = await _client(fx.FakeSession(_benchmark_routes())).async_fetch(
        date(2026, 11, 5), years_back=0
    )
    coord, hass, entry, store = _ef_coord(tmp_path, FakeStore({}))
    with patch("kmd_easy_energy.coordinator.EforsyningClient.async_fetch", AsyncMock(return_value=out)), patch(
        "kmd_easy_energy.coordinator.copenhagen_today", return_value=date(2026, 11, 5)
    ), patch("kmd_easy_energy.coordinator.async_get_clientsession"):
        await coord.async_sync_eforsyning()
    saved = store.data
    assert saved["benchmark"]["normtal_kwh_per_m2"] == 92.0
    assert "benchmark" in saved["capabilities"] and "benchmark" in saved["backend_capabilities"]
    hass.config_entries.async_schedule_reload.assert_called_once_with("entry-1")
    assert fx.USERNAME not in json.dumps(saved["benchmark"], ensure_ascii=False)

    coord.data = saved
    names = {type(s).__name__ for s in sensors_for(coord, entry)}
    assert "KMDBenchmarkSensor" in names
    sensor = KMDBenchmarkSensor(coord, entry)
    assert sensor.native_value == 92.0
    assert sensor.native_unit_of_measurement == "kWh/m²"
    assert sensor.unique_id == f"{entry.entry_id}_benchmark_normtal"
    assert sensor.extra_state_attributes == {
        "year": 2025,
        "realiseret_kwh_per_m2": 10.0,
        "area_m2": 148.0,
        "insufficient_data": False,
    }
    coord.sync_reminder = MagicMock(return_value={})
    overview = KMDOverviewSensor(coord, entry).extra_state_attributes
    assert overview["benchmark"]["normtal_kwh_per_m2"] == 92.0
    assert overview["benchmark"]["year"] == 2025


def test_benchmark_sensor_only_for_eforsyning_with_data(tmp_path: Path) -> None:
    from kmd_easy_energy.capabilities import entity_capabilities

    assert "benchmark" not in entity_capabilities("eforsyning", None)
    assert "benchmark" in entity_capabilities("eforsyning", ["benchmark"])
    assert "benchmark" not in entity_capabilities("kmd", ["benchmark"])
    assert "benchmark" not in entity_capabilities("wattson", ["benchmark"])
    assert "benchmark" not in entity_capabilities("webtools", ["benchmark"])
    coord, _, _, _ = _ef_coord(tmp_path)
    insufficient = {"benchmark": {"year": 2025, "insufficient_data": True, "normtal_kwh_per_m2": None}}
    assert "benchmark" in (coord._detected_capabilities_for(insufficient) or [])
    assert coord._detected_capabilities_for({"benchmark": {}}) is None


def test_benchmark_sensor_supports_m3_unit(tmp_path: Path) -> None:
    from kmd_easy_energy.sensor import KMDBenchmarkSensor

    bm = parse_normtal({**fx.NORMTAL, "Enhed": "m3", "Normtal": "1,25", "Realiseret": "0,95"}, year=2025)
    coord, _, entry, _ = _ef_coord(tmp_path)
    coord.data = {"benchmark": bm}
    assert "benchmark" in (coord._detected_capabilities_for(coord.data) or [])

    sensor = KMDBenchmarkSensor(coord, entry)
    assert sensor.native_unit_of_measurement == "m³/m²"
    assert sensor.suggested_display_precision == 2
    assert sensor.native_value == 1.25
    assert sensor.extra_state_attributes == {
        "year": 2025,
        "realiseret_m3_per_m2": 0.95,
        "area_m2": 148.0,
        "insufficient_data": False,
    }


@pytest.mark.asyncio
async def test_timeout_wrapped_as_eforsyning_error_and_optional_calls_fail_soft() -> None:
    from kmd_easy_energy.api import eforsyning_client as ec

    assert ec._TIMEOUT.total == 30
    assert ec._TIMEOUT.connect == 10
    assert ec._TIMEOUT.sock_read == 25

    def _raise_timeout(*_args, **_kwargs):
        raise TimeoutError()

    with pytest.raises(EforsyningError, match="TimeoutError"):
        await _client(fx.FakeSession({"GetVaerkerMedEforsyningerForTekniker": _raise_timeout})).async_login()

    fake_session = MagicMock()
    fake_session.get = MagicMock(side_effect=TimeoutError())
    with pytest.raises(EforsyningError, match="TimeoutError"):
        await ec.async_lookup_vaerk_settings(fake_session, fx.SUPPLIER_ID)

    # Optional calls (afMaanedsvis, getberegnregnskab) timing out must fail-soft when daily succeeds.
    def _daily_ok_monthly_timeout(_method, _url, kwargs):
        flt = json.loads(kwargs["data"])["Aflaesningsfilter"]
        if flt == "afMaanedsvis":
            raise TimeoutError()
        return fx.daily_response()

    soft_session = fx.FakeSession(
        {"getforbrug": _daily_ok_monthly_timeout, "getberegnregnskab": _raise_timeout}
    )
    out = await _client(soft_session).async_fetch(date(2026, 11, 5), years_back=0)
    assert out["years"] == [2026]
    assert len(out["readings"]) == 3

    # When all attempted daily years fail with TimeoutError, async_fetch must raise EforsyningError.
    with pytest.raises(EforsyningError, match="getforbrug: TimeoutError"):
        await _client(fx.FakeSession({"getforbrug": _raise_timeout})).async_fetch(
            date(2026, 11, 5), years_back=0
        )


@pytest.mark.asyncio
async def test_eforsyning_empty_exception_includes_type_name(tmp_path: Path) -> None:
    coord, _, _, _ = _ef_coord(tmp_path, FakeStore({}))
    with patch(
        "kmd_easy_energy.coordinator.EforsyningClient.async_fetch",
        AsyncMock(side_effect=TimeoutError()),
    ), patch("kmd_easy_energy.coordinator.async_get_clientsession"):
        with pytest.raises(RuntimeError, match=r"E\|Forsyning-fejl \(TimeoutError\)"):
            await coord.async_sync_eforsyning()


@pytest.mark.asyncio
async def test_auto_sync_transient_error_schedules_single_retry_and_skips_login_error(
    tmp_path: Path,
) -> None:
    from kmd_easy_energy.coordinator import KMDLoginError

    coord, hass, _, _ = _ef_coord(tmp_path)
    coord._push_sync_ui = MagicMock()

    # 1. Transient error on automatic=True schedules one 15-minute retry
    coord.async_sync_eforsyning = AsyncMock(
        side_effect=RuntimeError("E|Forsyning getforbrug: TimeoutError")
    )
    retry_cancel = MagicMock()
    with patch(
        "kmd_easy_energy.coordinator.async_call_later", return_value=retry_cancel
    ) as later:
        await coord._async_run_backend_sync(automatic=True)
    later.assert_called_once()
    assert later.call_args.args[1] == 900
    assert coord._push_sync_ui.call_args_list[-1].args[0] == "error"
    assert "prøver igen om 15 min." in coord._push_sync_ui.call_args_list[-1].args[1]

    # 2. Failure on the retry itself does NOT schedule another retry
    with patch("kmd_easy_energy.coordinator.async_call_later") as later:
        await coord._async_run_backend_sync(automatic=True, retry=True)
    later.assert_not_called()
    retry_cancel.assert_called_once()
    assert coord._push_sync_ui.call_args_list[-1].args == (
        "error",
        "Fejl: E|Forsyning getforbrug: TimeoutError",
    )

    # 3. KMDLoginError does NOT schedule a retry
    coord.async_sync_eforsyning = AsyncMock(side_effect=KMDLoginError("afvist"))
    with patch("kmd_easy_energy.coordinator.async_call_later") as later:
        await coord._async_run_backend_sync(automatic=True)
    later.assert_not_called()

    # 4. Manual sync cancels any pending retry timer
    pending_cancel = MagicMock()
    coord._auto_retry_unsub = pending_cancel
    hass.async_create_task = MagicMock(side_effect=lambda coro: coro.close())
    await coord.async_start_sync(automatic=False)
    pending_cancel.assert_called_once()
    assert coord._auto_retry_unsub is None

    # 5. Unsubscribing auto-sync timer cancels any pending retry timer
    unload_cancel = MagicMock()
    coord._auto_retry_unsub = unload_cancel
    with patch("kmd_easy_energy.coordinator.async_track_time_change", return_value=MagicMock()), patch(
        "kmd_easy_energy.coordinator.async_call_later", return_value=MagicMock()
    ):
        unsub = coord.async_start_auto_sync()
    unsub()
    unload_cancel.assert_called_once()
    assert coord._auto_retry_unsub is None


def test_issue_124_eforsyning_cooling_expected_and_daily_maps() -> None:
    # 1. parse_readings carries cooling, expected_kwh (MWh/kWh/GJ), and expected_m3.
    gj_line = fx._line("01-11-2026", "02-11-2026", "0,36", "1,0", "70,0", "32,0", unit="GJ")
    gj_line["Afkoling"] = "38,0"
    gj_line["ForventetForbrugENG1"] = "0,72"
    gj_line["ForventetForbrugM3"] = "1,2"
    kwh_line = fx._line("02-11-2026", "03-11-2026", "25", "0,5", "68,0", "31,0", unit="kWh")
    kwh_line["Afkoling"] = ""
    kwh_line["ForventetForbrugENG1"] = "30"
    kwh_line["ForventetForbrugM3"] = "0,6"
    parsed = parse_readings(fx.daily_response([gj_line, kwh_line]))
    assert parsed[0]["cooling"] == 38.0
    assert parsed[0]["expected_kwh"] == 200.0
    assert parsed[0]["expected_m3"] == 1.2
    assert parsed[1]["cooling"] is None
    assert parsed[1]["expected_kwh"] == 30.0
    assert parsed[1]["expected_m3"] == 0.6

    # 2. parse_monthly_temperatures extracts Afkoling -> cooling.
    monthly_raw = {
        "ForbrugsLinjer": {
            "AntLinjer": "1",
            "TForbrugsLinje": [
                {
                    "FraDatoStr": "01-11-2026",
                    "TilDatoStr": "01-12-2026",
                    "Tempfrem": "68,50",
                    "TempRetur": "32,50",
                    "Forv_Retur": "36,00",
                    "Afkoling": "36,00",
                }
            ],
        },
        "IaltLinje": {
            "FraDatoStr": "01-01-2026",
            "TilDatoStr": "01-12-2026",
            "Tempfrem": "66,00",
            "TempRetur": "33,00",
            "Forv_Retur": "36,50",
            "Afkoling": "33,00",
        },
    }
    mt = parse_monthly_temperatures(monthly_raw)
    assert mt["monthly"]["2026"]["cooling"] == {"Nov": 36.0}
    assert mt["annual"]["2026"]["cooling"] == 33.0

    # 3. apply_eforsyning_data fills cooling (with fwd-ret fallback), daily maps, expected consumption, and latest_reading.
    state = apply_eforsyning_data(
        {},
        {"readings": parsed, "years": [2026], "year_marker": fx.YEAR_MARKER, "installation": {}},
        date(2026, 11, 5),
    )
    assert state["daily_cooling"]["2026-11-01"] == 38.0
    assert state["daily_cooling"]["2026-11-02"] == 37.0  # 68.0 - 31.0 fallback
    assert state["cooling"]["latest"] == 37.0
    assert state["cooling"]["latest_date"] == "2026-11-02"
    assert state["cooling"]["daily_days"] == {"1": 38.0, "2": 37.0}
    assert state["cooling"]["monthly_2026"]["Nov"] == round((38.0 * 1.0 + 37.0 * 0.5) / 1.5, 1)
    assert state["daily"]["expected_days"] == {"1": 200, "2": 30}
    assert state["daily_m3"]["days"] == {"1": 1.0, "2": 0.5}
    assert state["daily_m3"]["expected_days"] == {"1": 1.2, "2": 0.6}
    assert state["return_temp"]["daily_return"] == {"1": 32.0, "2": 31.0}
    assert state["return_temp"]["daily_forward"] == {"1": 70.0, "2": 68.0}
    assert state["return_temp"]["daily_expected"] == {"1": 37.0, "2": 37.0}
    assert state["latest_reading"] == {
        "date": "2026-11-02",
        "temp_return": 31.0,
        "temp_forward": 68.0,
        "kwh": 25.0,
        "m3": 0.5,
        "temp_expected_return": 37.0,
        "cooling": 37.0,
        "expected_kwh": 30.0,
        "expected_m3": 0.6,
    }

    # 4. Zero expected consumption does NOT pollute state or trigger expected capabilities;
    #    energy-only rows without temps still populate latest_reading.
    zero_exp_line = fx._line("01-11-2026", "02-11-2026", "0,020", "0,4", "", "", unit="MWh")
    zero_exp_line["Afkoling"] = ""
    zero_exp_line["Forv_Retur"] = ""
    zero_exp_line["ForventetForbrugENG1"] = "0"
    zero_exp_line["ForventetForbrugM3"] = "0"
    state_no_exp = apply_eforsyning_data(
        {},
        {"readings": parse_readings(fx.daily_response([zero_exp_line])), "years": [2026]},
        date(2026, 11, 5),
    )
    assert "daily_expected_kwh_history" not in state_no_exp
    assert "daily_expected_m3_history" not in state_no_exp
    assert "expected_days" not in state_no_exp["daily"]
    assert "expected_days" not in state_no_exp["daily_m3"]
    assert state_no_exp["latest_reading"]["date"] == "2026-11-01"
    assert state_no_exp["latest_reading"]["kwh"] == 20.0
    assert state_no_exp["latest_reading"]["m3"] == 0.4


@pytest.mark.asyncio
async def test_issue_156_eforsyning_retries_transient_500_overload_and_recovers(caplog) -> None:
    import logging

    caplog.set_level(logging.DEBUG)
    attempts = {"count": 0}

    def _token_handler(*_args):
        attempts["count"] += 1
        if attempts["count"] <= 2:
            return (500, "Maximum number of concurrent connections exceeded.  Please try again later")
        return {"Token": fx.SERVER_TOKEN}

    session = fx.FakeSession({"getsecuritytoken": _token_handler})
    client = _client(session)
    await client.async_login()

    assert attempts["count"] == 3
    token_calls = [c for c in session.calls if "getsecuritytoken" in c["url"]]
    assert len(token_calls) == 3
    corr_ids = {c["headers"]["X-Correlation-ID"] for c in token_calls}
    assert len(corr_ids) == 3
    assert fx.PASSWORD not in caplog.text
    assert ACCESS not in caplog.text


@pytest.mark.asyncio
async def test_issue_156_eforsyning_persistent_500_overload_raises_clear_error(caplog) -> None:
    import logging

    caplog.set_level(logging.DEBUG)
    session = fx.FakeSession(
        {"getsecuritytoken": (500, "Maximum number of concurrent connections exceeded.  Please try again later")}
    )
    client = _client(session)
    with pytest.raises(EforsyningError, match=r"midlertidigt overbelastet.*HTTP 500") as exc_info:
        await client.async_login()

    assert not isinstance(exc_info.value, EforsyningLoginError)
    token_calls = [c for c in session.calls if "getsecuritytoken" in c["url"]]
    assert len(token_calls) == 4
    assert fx.PASSWORD not in caplog.text
    assert ACCESS not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [429, 502, 503])
async def test_issue_156_eforsyning_retries_429_502_503_and_does_not_retry_401_403_404(
    status: int,
) -> None:
    attempts = {"count": 0}

    def _transient_handler(*_args):
        attempts["count"] += 1
        if attempts["count"] == 1:
            return (status, "Please try again later")
        return {"Token": fx.SERVER_TOKEN}

    session = fx.FakeSession({"getsecuritytoken": _transient_handler})
    await _client(session).async_login()
    assert attempts["count"] == 2

    for non_retry_status, expected_exc in (
        (401, EforsyningLoginError),
        (403, EforsyningLoginError),
        (404, EforsyningError),
    ):
        s_no = fx.FakeSession({"getsecuritytoken": (non_retry_status, {})})
        with pytest.raises(expected_exc):
            await _client(s_no).async_login()
        assert len([c for c in s_no.calls if "getsecuritytoken" in c["url"]]) == 1


def test_issue_156_eforsyning_auto_sync_spreads_schedule_deterministically(tmp_path: Path) -> None:
    from kmd_easy_energy.const import CONF_AUTO_SYNC, CONF_AUTO_SYNC_HOUR, CONF_BACKEND

    def _make_entry_coord(entry_id: str, hour: int = 6):
        coord, _, entry, _ = _ef_coord(tmp_path / entry_id)
        entry.entry_id = entry_id
        entry.options = {CONF_AUTO_SYNC: True, CONF_AUTO_SYNC_HOUR: hour}
        coord.last_sync = datetime.now(timezone.utc)
        coord.data = {"eforsyning": {"years": [2026], "readings_last_fetch": 10, "billing_checked": True}}
        assert entry.data[CONF_BACKEND] == "eforsyning"
        return coord

    c1 = _make_entry_coord("ef-entry-alpha", hour=6)
    c2 = _make_entry_coord("ef-entry-beta", hour=6)

    with patch("kmd_easy_energy.coordinator.async_track_time_change") as track, patch(
        "kmd_easy_energy.coordinator.async_call_later"
    ):
        c1.async_start_auto_sync()()
        kw1_a = dict(track.call_args.kwargs)
        c1.async_start_auto_sync()()
        kw1_b = dict(track.call_args.kwargs)
        c2.async_start_auto_sync()()
        kw2 = dict(track.call_args.kwargs)

    assert kw1_a == kw1_b
    assert kw1_a["hour"] == 6 and kw2["hour"] == 6
    assert 2 <= kw1_a["minute"] <= 57 and 0 <= kw1_a["second"] <= 59
    assert 2 <= kw2["minute"] <= 57 and 0 <= kw2["second"] <= 59
    assert (kw1_a["minute"], kw1_a["second"]) != (kw2["minute"], kw2["second"])


def test_eforsyning_parsing_meter_swap_and_multiday_temp_regressions() -> None:
    # Dot-decimal "34.5" must NOT inflate 10x to 345.0; bool & non-finite rejected
    assert parse_number("34.5") == 34.5
    assert parse_number("1.234,56") == 1234.56
    assert parse_number(True) is None
    assert parse_number(False) is None
    assert parse_number(float("nan")) is None
    assert parse_number(float("inf")) is None

    # Negative Forbrug rejected in parse_readings
    rows = parse_readings(
        {
            "ForbrugsLinjer": {
                "TForbrugsLinje": [
                    {
                        "FraDatoStr": "01-11-2026",
                        "TilDatoStr": "02-11-2026",
                        "TForbrugsTaellevaerk": [
                            {"IndexNavn": "ENG1", "Enhed_Txt": "kWh", "Forbrug": "-15,5"},
                            {"IndexNavn": "M3", "Forbrug": "-0,4"},
                        ],
                    }
                ]
            }
        }
    )
    assert rows[0]["kwh"] is None
    assert rows[0]["m3"] is None

    # Same-day meter swap rows accumulate instead of overwriting, and multi-day temp spreads across all days
    state = apply_eforsyning_data(
        {},
        {
            "readings": [
                {"date": "2026-11-01", "days": 1, "kwh": 20.0, "m3": 0.5, "temp_return": 30.0},
                {"date": "2026-11-01", "days": 1, "kwh": 15.0, "m3": 0.5, "temp_return": 32.0},
                {
                    "date": "2026-11-02",
                    "date_from": "2026-11-02",
                    "days": 3,
                    "kwh": 90.0,
                    "m3": 3.0,
                    "temp_return": 40.0,
                    "temp_forward": 70.0,
                },
            ]
        },
        date(2026, 11, 10),
    )
    assert state["daily_kwh_history"]["2026-11-01"] == 35.0
    assert state["daily_m3_history"]["2026-11-01"] == 1.0
    # 3-day reading attaches temp_return=40.0 to Nov 2, 3, 4 (total m3=3.0 vs Nov 1 m3=1.0 -> weighted avg = (32*1 + 40*3)/4 = 38.0)
    assert state["daily_return_temp"]["2026-11-02"] == 40.0
    assert state["daily_return_temp"]["2026-11-03"] == 40.0
    assert state["daily_return_temp"]["2026-11-04"] == 40.0
    assert state["return_temp"]["monthly_2026"]["Nov"] == 38.0


@pytest.mark.asyncio
async def test_eforsyning_vaerker_ttl_cache_and_ssrf_redirect_block() -> None:
    import aiohttp
    from kmd_easy_energy.api import eforsyning_client as ec

    ec.clear_vaerker_cache()
    calls = {"vaerker": 0}

    def handler(_method, url, _kwargs):
        calls["vaerker"] += 1
        if calls["vaerker"] == 1:
            return (
                200,
                [
                    {
                        "forsyningId": fx.SUPPLIER_ID,
                        "appServerUri": "https://app.eforsyning.dk/demo/",
                        "eforsyningFirmanavn": "Demo Varme",
                        "siteUrl": "https://eforsyning.dk/demo/",
                    }
                ],
            )
        return (503, {"error": "down"})

    shared_session = fx.FakeSession({"GetVaerkerMedEforsyningerForTekniker": handler})
    c1 = EforsyningClient(shared_session, "1", "2", fx.SUPPLIER_ID, retry_delays=(0.0,))
    assert await c1.async_get_app_server() == "https://app.eforsyning.dk/demo/"
    assert calls["vaerker"] == 1

    # Second client on the same session hits 6h TTL cache (0 new HTTP calls)
    c2 = EforsyningClient(shared_session, "1", "2", fx.SUPPLIER_ID, retry_delays=(0.0,))
    assert await c2.async_get_app_server() == "https://app.eforsyning.dk/demo/"
    assert calls["vaerker"] == 1

    # Force refresh fails with 503 -> falls back to cached AppServerUri gracefully
    assert await c2.async_get_app_server(force_refresh=True) == "https://app.eforsyning.dk/demo/"
    assert calls["vaerker"] >= 2

    # Private / HTTP AppServerUri rejected by _normalize_vaerk_entry
    assert ec._normalize_vaerk_entry(
        {"forsyningId": fx.SUPPLIER_ID, "appServerUri": "https://127.0.0.1/app/"}
    ) is None
    assert ec._normalize_vaerk_entry(
        {"forsyningId": fx.SUPPLIER_ID, "appServerUri": "http://app.eforsyning.dk/app/"}
    ) is None

    # 302 redirect to internal IP blocked in async_resolve_supplier_input
    class _RedirectResp:
        status = 302
        headers = {"Location": "http://127.0.0.1/admin"}
        url = "https://example-varme.dk/"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def text(self):
            return ""

    class _RedirectSession:
        def get(self, url, **_kw):
            if "GetVaerkerMedEforsyningerForTekniker" in url:
                raise aiohttp.ClientError("skip")
            return _RedirectResp()

    with pytest.raises(EforsyningError):
        await ec.async_resolve_supplier_input(_RedirectSession(), "https://example-varme.dk/")
