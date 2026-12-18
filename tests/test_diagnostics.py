"""Diagnostics must redact tokens, MitID user, meter/customer IDs and addresses."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from kmd_easy_energy.diagnostics import (
    TO_REDACT,
    _summarize_coordinator,
    async_get_config_entry_diagnostics,
)


def test_summarize_omits_series_and_tokens() -> None:
    summary = _summarize_coordinator(
        {
            "utility_id": "kredslob",
            "access_token": "secret-token",
            "mitid_username": "user1234",
            "hourly_kwh": [{"DateFrom": "2026-11-01T00:00:00.000Z", "Value": 1}],
            "hourly_m3": [1, 2, 3],
            "meters": [{"InstallationId": "inst-1", "Address": "Hemmeligvej 1"}],
            "available_units": [{"Name": "kWh", "Id": "u1"}],
            "daily": {"total": 12.5},
            "sync_state": "error",
            "sync_message": "Fejl: timeout",
            "token_expired": False,
            "kmd_supplies": {
                "customer_count": 2,
                "meter_count": 2,
                "kinds": ["electricity", "heat"],
                "selection": "auto",
                "selected_kind": "heat",
                "meters": [
                    {
                        "kind": "electricity",
                        "units": ["kWh"],
                        "customer_index": 1,
                        "key": "cust-secret::mp-el",
                        "selected": False,
                    },
                    {
                        "kind": "heat",
                        "units": ["kWh", "m3"],
                        "customer_index": 2,
                        "key": "cust-secret::mp-heat",
                        "selected": True,
                    },
                ],
            },
        }
    )
    dumped = str(summary)
    assert "secret-token" not in dumped
    assert "user1234" not in dumped
    assert "Hemmeligvej" not in dumped
    assert "inst-1" not in dumped
    assert summary["hourly_kwh_points"] == 1
    assert summary["hourly_m3_points"] == 3
    assert summary["meter_count"] == 1
    assert summary["energy_mtd_kwh"] == 12.5
    assert summary["sync_state"] == "error"
    assert summary["sync_message"] == "Fejl: timeout"
    assert _summarize_coordinator({"sync_message": ""})["sync_message"] is None
    assert "kWh" in summary["available_unit_names"]
    assert summary["kmd_supplies"]["selected_kind"] == "heat"
    assert summary["kmd_supplies"]["customer_count"] == 2
    dumped = str(summary["kmd_supplies"])
    assert "cust-secret" not in dumped
    assert "mp-el" not in dumped
    assert "mp-heat" not in dumped
    assert "key" not in dumped


@pytest.mark.asyncio
async def test_diagnostics_redacts_entry_secrets() -> None:
    entry = SimpleNamespace(
        title="Kredsløb",
        unique_id="kredslob",
        domain="kmd_easy_energy",
        version=1,
        entry_id="entry-1",
        data={
            "access_token": "tok_live_abc",
            "mitid_username": "mitid-user-42",
            "customer_id": "cust-99",
            "customer_number": "cn-88",
            "utility_id": "kredslob",
            "latitude": 56.153,
            "longitude": 10.106,
            "notify_service": "mobile_app_pixel_test",
        },
        options={"portal_url": "https://minvarme.kredslob.dk/"},
    )
    coordinator = MagicMock()
    coordinator.data = {
        "utility_id": "kredslob",
        "meters": [{"InstallationId": "inst-secret", "Address": "Vej 9"}],
        "hourly_m3": [],
    }
    hass = MagicMock()
    hass.data = {"kmd_easy_energy": {"entry-1": coordinator}}

    result = await async_get_config_entry_diagnostics(hass, entry)
    blob = str(result)
    assert "tok_live_abc" not in blob
    assert "mitid-user-42" not in blob
    assert "cust-99" not in blob
    assert "cn-88" not in blob
    assert "inst-secret" not in blob
    assert "Vej 9" not in blob
    assert result["entry"]["data"]["access_token"] == "**REDACTED**"
    assert result["entry"]["data"]["mitid_username"] == "**REDACTED**"
    assert result["entry"]["data"]["customer_id"] == "**REDACTED**"
    assert result["entry"]["data"]["latitude"] == "**REDACTED**"
    assert result["entry"]["data"]["longitude"] == "**REDACTED**"
    assert result["entry"]["data"]["notify_service"] == "**REDACTED**"
    assert result["entry"]["data"]["utility_id"] == "kredslob"
    assert result["coordinator"]["utility_id"] == "kredslob"
    assert "access_token" in TO_REDACT
    assert "InstallationId" in TO_REDACT
    assert "Address" in TO_REDACT


def test_diagnostics_summarizes_eforsyning_billing_summary() -> None:
    summary = _summarize_coordinator(
        {
            "backend": "eforsyning",
            "eforsyning": {
                "years": [2026],
                "readings_last_fetch": 10,
                "billing_summary": {"remaining_dkk": -120.0},
            },
        }
    )
    assert summary["eforsyning"] == {
        "years": [2026],
        "readings_last_fetch": 10,
        "has_billing_summary": True,
        "has_benchmark": False,
    }


def test_diagnostics_redacts_verdo_secrets_and_summarizes_non_pii() -> None:
    import asyncio
    import json
    from types import SimpleNamespace
    from homeassistant.helpers.redact import async_redact_data
    from kmd_easy_energy.diagnostics import TO_REDACT, async_get_config_entry_diagnostics

    summary = _summarize_coordinator(
        {
            "backend": "verdo",
            "verdo": {
                "energy_unit": "kWh",
                "energy_source": "direct",
                "cooling_unit": "°C",
                "daily_rows_last_fetch": 42,
                "hourly_points_stored": 24,
                "requests_last_sync": 8,
                "detected": ["cooling", "daily", "hourly", "monthly", "volume"],
                "secret_raw_leak": "DO_NOT_FORWARD",
            },
        }
    )
    assert summary["verdo"] == {
        "energy_unit": "kWh",
        "energy_source": "direct",
        "cooling_unit": "°C",
        "daily_rows_last_fetch": 42,
        "hourly_points_stored": 24,
        "requests_last_sync": 8,
        "detected": ["cooling", "daily", "hourly", "monthly", "volume"],
    }

    entry = SimpleNamespace(
        entry_id="e_vd",
        title="Verdo Varme (Randers)",
        unique_id="verdo:verdo-randers:abc123",
        domain="kmd_easy_energy",
        version=1,
        data={
            "backend": "verdo",
            "utility_id": "verdo-randers",
            "verdo_auth_method": "password",
            "verdo_username": "demo@example.invalid",
            "verdo_password": "super-secret-verdo-password",
            "verdo_contract": "99887766",
            "verdo_cid": "9990001_1",
            "verdo_token": "00000000-0000-0000-0000-000000000001",
        },
        options={},
    )
    hass = SimpleNamespace(
        data={
            "kmd_easy_energy": {
                "e_vd": SimpleNamespace(
                    data={
                        "backend": "verdo",
                        "verdo": summary["verdo"],
                        "contractnumber": "99887766",
                        "meter_ids_consumption": ["570000000000000001"],
                    }
                )
            }
        }
    )
    diag = asyncio.run(async_get_config_entry_diagnostics(hass, entry))
    dumped = json.dumps(diag, default=str)
    for secret in (
        "demo@example.invalid",
        "super-secret-verdo-password",
        "99887766",
        "9990001_1",
        "00000000-0000-0000-0000-000000000001",
    ):
        assert secret not in dumped
    assert diag["coordinator"]["verdo"] == summary["verdo"]

    redacted_payload = async_redact_data(
        {
            "verdo_token": "tok-1",
            "contractnumber": "99887766",
            "meter_ids_consumption": ["m1"],
            "meter_ids_production": ["m2"],
            "meter_infos": [{"id": "m1"}],
        },
        TO_REDACT,
    )
    for k in ("verdo_token", "contractnumber", "meter_ids_consumption", "meter_ids_production", "meter_infos"):
        assert redacted_payload[k] == "**REDACTED**"


@pytest.mark.asyncio
async def test_diagnostics_tightened_redaction_and_runtime_data() -> None:
    import json

    entry = SimpleNamespace(
        entry_id="e-strict",
        title="Hjemmeadresse",
        unique_id="kredslob",
        domain="kmd_easy_energy",
        version=1,
        data={
            "utility_id": "kredslob",
            "portal_url": "https://minvarme.kredslob.dk/login?token=secret-qs&code=xyz",
            "location_name": "Hemmelig By",
            "cookies": "session=abc123",
            "CustomerName": "Anders And",
            "ForbrugerNavn": "Anders And",
            "SerialNumber": "SER-998877",
            "GSRN": "571313180000012345",
        },
        options={
            "wattson_endpoint": "heating/api/11111111-2222-3333-4444-555555555555",
            "outdoor_temp_entity": "sensor.ude",
        },
        runtime_data=SimpleNamespace(
            data={
                "utility_id": "kredslob",
                "sync_state": "error",
                "sync_message": (
                    "HTTP 500 for https://selvbetjening.verdo.dk/api?filter=token$eq:abcd-1234 "
                    "user@example.invalid Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3OCJ9.sig1234567890"
                ),
                "wattson": {
                    "endpoint": "heating/api/11111111-2222-3333-4444-555555555555",
                    "probe": ["heating/api/11111111-2222-3333-4444-555555555555?token=leak"],
                },
            }
        ),
    )
    hass = SimpleNamespace(data={})
    diag = await async_get_config_entry_diagnostics(hass, entry)
    blob = json.dumps(diag, default=str)
    for leak in (
        "secret-qs",
        "code=xyz",
        "Hemmelig By",
        "session=abc123",
        "Anders And",
        "SER-998877",
        "571313180000012345",
        "11111111-2222-3333-4444-555555555555",
        "abcd-1234",
        "user@example.invalid",
        "eyJhbGciOiJIUzI1NiJ9",
    ):
        assert leak not in blob, leak
    assert diag["entry"]["data"]["portal_url"] == "https://minvarme.kredslob.dk/login"
    assert diag["entry"]["options"]["outdoor_temp_entity"] == "sensor.ude"
    assert diag["coordinator"]["wattson"]["endpoint"] == "heating/api/DEVICE_ID"
