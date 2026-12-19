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


def test_forsyningonline_diagnostics_redaction_and_probe_log() -> None:
    import asyncio
    import json
    from types import SimpleNamespace
    from homeassistant.helpers.redact import async_redact_data
    from kmd_easy_energy.diagnostics import TO_REDACT, async_get_config_entry_diagnostics

    probe_log = {
        "version": 1,
        "auth_method": "password",
        "portal_prefix": "guldborgsund",
        "locations_count": 1,
        "probe_only": True,
        "requests_used": 6,
        "attempts": [{"attempt_stage": "1_menu", "outcome": "pages_fetched", "detail": "candidates=1"}],
        "menu_labels": ["Varme Forbrug"],
        "skipped_labels": ["Vand"],
        "pages_seen": [
            {
                "page_label": "Varme",
                "element_counts": {"chart": 1, "tabs": 1},
                "tabs_labels": ["År", "Måned", "Døgn", "Time"],
                "button_labels": [],
                "form_fields": [],
                "charts": [],
                "tables": [],
            }
        ],
        "counts": {
            "annual_years": 0,
            "monthly_months": 0,
            "daily_rows": 0,
            "hourly_points": 0,
            "m3_days": 0,
            "cooling_days": 0,
            "temp_days": 0,
        },
        "summary_text": (
            "Forsyning Online probe (#155) | leak=alice@example.invalid "
            "uuid=12345678-1234-1234-1234-123456789abc phone=20304050 cpr=010290-1234"
        ),
    }

    entry = SimpleNamespace(
        entry_id="e_fo",
        title="Guldborgsund Forsyning",
        unique_id="fo:guldborgsund-forsyning:deadbeef",
        domain="kmd_easy_energy",
        version=1,
        data={
            "backend": "forsyningonline",
            "utility_id": "guldborgsund-forsyning",
            "forsyningonline_auth_method": "password",
            "forsyningonline_username": "fo-user@example.invalid",
            "forsyningonline_password": "super-secret-fo-password",
            "forsyningonline_location_guid": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
            "forsyningonline_relation_id": "REL-998877",
        },
        options={},
    )
    hass = SimpleNamespace(
        data={
            "kmd_easy_energy": {
                "e_fo": SimpleNamespace(
                    data={
                        "backend": "forsyningonline",
                        "forsyningonline": {
                            "energy_unit": "kWh",
                            "energy_source": "chart_daily",
                            "daily_rows_last_fetch": 0,
                            "monthly_points_last_fetch": 0,
                            "annual_years_last_fetch": 0,
                            "hourly_points_stored": 0,
                            "requests_last_sync": 6,
                            "detected": [],
                            "probe_only": True,
                            "probe_log": probe_log,
                        },
                        "locationGuid": "11111111-2222-3333-4444-555555555555",
                        "relationId": "REL-123456",
                        "customerLocationId": "CUST-LOC-123",
                        "userDescription": "Test Person",
                        "userDescription2": "Hemmelig Vej 9",
                    }
                )
            }
        }
    )
    diag = asyncio.run(async_get_config_entry_diagnostics(hass, entry))
    dumped = json.dumps(diag, default=str)
    for secret in (
        "fo-user@example.invalid",
        "super-secret-fo-password",
        "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "REL-998877",
        "11111111-2222-3333-4444-555555555555",
        "REL-123456",
        "CUST-LOC-123",
        "Test Person",
        "Hemmelig Vej 9",
        "alice@example.invalid",
        "12345678-1234-1234-1234-123456789abc",
        "20304050",
        "010290-1234",
    ):
        assert secret not in dumped, f"leaked {secret!r}"

    pl = diag["coordinator"]["forsyningonline"]["probe_log"]
    assert pl["attempts"] == probe_log["attempts"]
    assert pl["menu_labels"] == ["Varme Forbrug"]
    assert pl["skipped_labels"] == ["Vand"]
    assert pl["pages_seen"] == probe_log["pages_seen"]
    assert pl["counts"] == probe_log["counts"]
    assert "Forsyning Online probe (#155)" in pl["summary_text"]

    red = async_redact_data(
        {
            "forsyningonline_username": "u",
            "forsyningonline_password": "p",
            "forsyningonline_location_guid": "g",
            "forsyningonline_relation_id": "r",
            "locationGuid": "lg",
            "relationId": "ri",
            "customerLocationId": "cli",
            "userDescription": "ud1",
            "userDescription2": "ud2",
        },
        TO_REDACT,
    )
    assert all(v == "**REDACTED**" for v in red.values())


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


def test_email_regex_linear_scaling_and_unicode() -> None:
    import time
    from kmd_easy_energy.diagnostics import _EMAIL_RE

    for n in (6000, 12000):
        payload = "a@" + "a." * n + "!"
        t0 = time.perf_counter()
        _EMAIL_RE.sub("[REDACTED]", payload)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        if n == 6000:
            assert elapsed_ms < 15.0, f"_EMAIL_RE n=6000 took {elapsed_ms:.2f} ms"
        else:
            assert elapsed_ms < 50.0, f"_EMAIL_RE n=12000 took {elapsed_ms:.2f} ms"

    for sample in (
        "Mail sø@eksempel.invalid",
        "Mail lærke@åben.invalid",
        "Mail boø@eksempel.invalid",
        "Mail søren@eksempel.invalid",
        "Mail æøå@skole-eksempel.invalid",
        "Mail: mor@eksempel.invalid-extra",
    ):
        cleaned = _EMAIL_RE.sub("[REDACTED]", sample)
        assert "@" not in cleaned, f"email leaked in {sample!r} -> {cleaned!r}"


def test_truncate_after_redaction_and_fp_uuid_preservation() -> None:
    from kmd_easy_energy.diagnostics import _sanitize_sync_message, _sanitize_wattson_endpoint

    pad = "x" * 216
    msg_cpr = _sanitize_sync_message(f"{pad} 010190-0001 trailing")
    assert msg_cpr is not None
    assert "010190" not in msg_cpr
    assert "0001" not in msg_cpr

    msg_email = _sanitize_sync_message(f"{pad} soren@eksempel.invalid trailing")
    assert msg_email is not None
    assert "soren" not in msg_email
    assert "ekse" not in msg_email

    ep_msg = _sanitize_wattson_endpoint(
        f"{pad} heating/api/soren@eksempel.invalid/010190-0001?api_key=sk_test_fake_123"
    )
    assert "soren" not in ep_msg
    assert "010190" not in ep_msg
    assert "sk_test_fake_123" not in ep_msg

    # Non-secret bare correlation UUID preserved in sync_message, while path UUIDs are redacted.
    corr = "id=a1b2c3d4-e5f6-7890-abcd-ef1234567890"
    assert _sanitize_sync_message(corr) == corr
    path_uuid_msg = _sanitize_sync_message(
        "HTTP 500 for https://portal.example.invalid/heating/api/11111111-2222-3333-4444-555555555555"
    )
    assert path_uuid_msg is not None
    assert "11111111-2222-3333-4444-555555555555" not in path_uuid_msg
    assert "DEVICE_ID" in path_uuid_msg

    # CPR spacing/dashes and Danish phone formats are redacted without touching dates/school years.
    for leak_sample, forbidden in (
        ("CPR 010190 0001", "010190"),
        ("CPR 010190–0001", "010190"),
        ("CPR 010190—0001", "010190"),
        ("CPR 01 01 90-0001", "0001"),
        ("cpr010190-0001", "010190"),
        ("Ref af010190-0001", "010190"),
        ("Ref 010190-0001a", "010190"),
        ("Tlf +45 20 30 40 50", "20 30 40 50"),
        ("Ring 004520304050", "20304050"),
        ("tlf:20304050", "20304050"),
        ("Tlf +46 70 123 45 67", "123 45 67"),
    ):
        assert forbidden not in (_sanitize_sync_message(leak_sample) or ""), leak_sample

    for safe in (
        "Dato 2026-03-18",
        "Dato 20261211",
        "Skoleår 2025-2026",
        "Frist 01.09.2026 kl. 12:00.",
        "Beløb 2500 kr",
        "Version 0.3.16-beta",
    ):
        assert _sanitize_sync_message(safe) == safe


@pytest.mark.asyncio
async def test_diagnostics_normalized_keys_containers_and_url_strip() -> None:
    import json
    from kmd_easy_energy.diagnostics import _strip_url_query

    assert (
        _strip_url_query("//user_synth:pass_synth@portal.eksempel.invalid/login?code=secret_qs")
        == "//portal.eksempel.invalid/login"
    )
    assert (
        _strip_url_query("https://portal.eksempel.invalid/u/010190-0001/soren@eksempel.invalid")
        == "https://portal.eksempel.invalid/u/[REDACTED]/[REDACTED]"
    )
    assert _strip_url_query("https://[::1]:8443/path?token=abc") == "https://[::1]:8443/path"

    entry = SimpleNamespace(
        entry_id="e-norm",
        title="Skovvej 12, 8000 Aarhus",
        unique_id="custom:user_synth:pass_synth@portal.eksempel.invalid",
        domain="kmd_easy_energy",
        version=1,
        data={
            "utility_id": "custom",
            "accessToken": "tok_camel_123",
            "customerId": "cust_camel_456",
            "installationId": "inst_camel_789",
            "api_key": "sk_test_fake_key",
            "otp": "998877",
            "session_id": "sess_camel_001",
            "user_id": "usr_camel_002",
            "emailAddress": "soren@eksempel.invalid",
            "postalCode": "8000",
            "serialNumber": "SER-LEAK-123",
            "location": "Skovvej 12",
            "nested_tuple": ({"api_key": "tuple_secret"}, "soren@eksempel.invalid"),
            "nested_set": {"010190-0001", "soren@eksempel.invalid"},
            "key_leak": {"soren@eksempel.invalid": "ok"},
        },
        options={"location": "Mette Hansen, 010190-0001"},
        runtime_data=SimpleNamespace(
            data={
                "utility_id": "custom",
                "location": "Skovvej 12, 8000 Aarhus",
                "available_units": [
                    {"Name": "kWh"},
                    {"Name": "Varme Skovvej 12 (571313180000012345)"},
                ],
                "wattson": {
                    "endpoint": "heating/api/soren@eksempel.invalid/010190-0001?api_key=sk_test_fake_123",
                    "probe": [{"result": "HTTP 404 søren@eksempel.invalid 010190-0001"}],
                    "device": {"kind": "heat", "type": "meter", "unit": "kWh", "serial": "SER-LEAK-999"},
                    "assumptions": ["vol_as_energy"],
                },
            }
        ),
    )
    hass = SimpleNamespace(data={})
    diag = await async_get_config_entry_diagnostics(hass, entry)
    blob = json.dumps(diag, ensure_ascii=False, default=str)
    for forbidden in (
        "Skovvej 12",
        "user_synth",
        "pass_synth",
        "tok_camel_123",
        "cust_camel_456",
        "inst_camel_789",
        "sk_test_fake_key",
        "998877",
        "sess_camel_001",
        "usr_camel_002",
        "soren@eksempel.invalid",
        "søren@eksempel.invalid",
        "SER-LEAK-123",
        "SER-LEAK-999",
        "tuple_secret",
        "010190-0001",
        "Mette Hansen",
        "571313180000012345",
        "sk_test_fake_123",
    ):
        assert forbidden not in blob, f"leaked {forbidden!r}"

    assert diag["entry"]["title"] == "**REDACTED**"
    assert diag["entry"]["unique_id"] == "**REDACTED**"
    assert diag["coordinator"]["location"] == "**REDACTED**"
    assert diag["coordinator"]["available_unit_names"] == ["kWh", "[REDACTED]"]
    assert diag["coordinator"]["wattson"]["device"] == {"kind": "heat", "type": "meter", "unit": "kWh"}
    assert diag["coordinator"]["wattson"]["assumptions"] == ["vol_as_energy"]


def test_ssrf_non_canonical_ipv4_and_userinfo_stripping() -> None:
    from kmd_easy_energy.config_flow import webtools_unique_id
    from kmd_easy_energy.util import unique_id_for, validate_public_https_url

    for bad in (
        "https://0177.0.0.1/api",
        "https://0251.0376.0251.0376/latest/meta-data",
        "https://0x7f.0.0.1/api",
        "https://0xa9.0xfe.0xa9.0xfe/latest/meta-data",
        "https://127.1/api",
        "https://2852039166/latest/meta-data",
        "https://portal.example.invalid/\x00evil",
        "https://portal.example.invalid/\x7fevil",
        "https://@portal.example.invalid/",
    ):
        assert validate_public_https_url(bad) is None, f"should reject {bad!r}"

    assert (
        unique_id_for("custom", "https://user_synth:pass_synth@portal.eksempel.invalid/login")
        == "custom:portal.eksempel.invalid"
    )
    wt_uid = webtools_unique_id(
        "https://user_synth:pass_synth@portal.eksempel.invalid/login", "demo@example.invalid"
    )
    assert "user_synth" not in wt_uid
    assert "pass_synth" not in wt_uid
    assert wt_uid.startswith("webtools:portal.eksempel.invalid:")


def test_redact_url_and_redact_secret_hardening() -> None:
    from kmd_easy_energy.util import redact_secret, redact_url

    probes = [
        (
            "https://user_synth:pass_synth@minvarme.kredslob.dk/login?code=abc_secret",
            ["pass_synth", "abc_secret"],
        ),
        (
            "//user_synth:pass_synth@portal.eksempel.invalid/login?code=secret_qs",
            ["pass_synth", "secret_qs"],
        ),
        (
            "https://portal.example.invalid/cb?next=https%3A%2F%2Fapp.invalid%2Fcb%3Fcode%3Dsecret_oidc_code%26access_token%3Dsecret_tok",
            ["secret_oidc_code", "secret_tok"],
        ),
        (
            "https://portal.example.invalid/api?filter=token%24eq%3Asecret_verdo_tok%24and%3Aactive%3D1",
            ["secret_verdo_tok"],
        ),
        (
            "https://portal.example.invalid/cb?email=mor%2540eksempel.invalid&cpr=010190%252D0001&redir=token%3Dfake_dbl_tok_456",
            ["mor%2540eksempel.invalid", "010190%252D0001", "fake_dbl_tok_456"],
        ),
        (
            "https://portal.example.invalid/cb?sessionId=sess_123&wt3SessionId=wt3_456&SAMLResponse=PHNhbWw+&otp=112233&api_key=sk_test_fake_123456&password=pw123&email=soren@eksempel.invalid",
            ["sess_123", "wt3_456", "PHNhbWw+", "112233", "sk_test_fake_123456", "pw123", "soren@eksempel.invalid"],
        ),
        ("Authorization: Basic dXNlcjpwYXNzMTIzNA==", ["dXNlcjpwYXNzMTIzNA=="]),
        ("Authorization: Bearer  secret_tok_999", ["secret_tok_999"]),
        ("Authorization: Token super_secret_token_value", ["super_secret_token_value"]),
        ("Cookie: session=fake_sess_abcdef", ["fake_sess_abcdef"]),
        ("Set-Cookie: sid=fake_sid_xyz; HttpOnly", ["fake_sid_xyz"]),
        ("err eyJhbGciOiJub25lIn0.eyJzdWIiOiJ1c3IxIn0.", ["eyJhbGciOiJub25lIn0"]),
        (
            "jwe=eyJhbGciOiJkaXIiLCJlbmMiOiJBMjU2R0NNIn0..FakeIv123456.FakeCipher123456.FakeTag123456",
            ["FakeCipher123456", "FakeTag123456"],
        ),
        ("export API_TOKEN=fake_token_123456", ["fake_token_123456"]),
        ("OTP_TOKEN=12345", ["12345"]),
        ("DATABASE_PASS=fake_pass_123456", ["fake_pass_123456"]),
    ]
    for raw, forbidden_list in probes:
        out = redact_secret(raw)
        for tok in forbidden_list:
            assert tok not in out, f"{tok!r} leaked from {raw!r} -> {out!r}"
    assert "pass_synth" not in redact_url("https://user_synth:pass_synth@example.invalid/p")


@pytest.mark.asyncio
async def test_cache_deep_sanitization_and_store_load() -> None:
    from unittest.mock import AsyncMock
    from kmd_easy_energy.cache_store import CacheStore
    from kmd_easy_energy.util import sanitize_cache

    dirty = {
        "sync_state": "idle",
        "sync_message": "HTTP 401 Bearer secret_tok_999",
        "mitid_qr_frames": ["<svg>secret</svg>"],
        "mitid_username": "010190-0001",
        "wattson": {"access_token": "tok_nested_123", "energy_unit": "kWh"},
        "meters": [{"InstallationId": "inst_1", "Address": "Skovvej 12", "Type": "Heat"}],
        "annual": {"2026": 100},
    }
    clean = sanitize_cache(dirty)
    blob = str(clean)
    for tok in ("secret_tok_999", "<svg>secret</svg>", "010190-0001", "tok_nested_123", "inst_1", "Skovvej 12"):
        assert tok not in blob, tok
    assert clean["wattson"]["energy_unit"] == "kWh"
    assert clean["annual"] == {"2026": 100}

    # Deep nesting past max_depth fails closed (None).
    deep: dict[str, object] = {"leaf": "ok"}
    for _ in range(40):
        deep = {"n": deep}
    clean_deep = sanitize_cache(deep)
    assert "leaf" not in str(clean_deep)

    store = AsyncMock()
    store.async_load.return_value = dirty
    hass = MagicMock()
    hass.async_add_executor_job = AsyncMock(return_value=None)
    cs = CacheStore(hass, store, [])
    loaded, changed = await cs.async_load_and_migrate_legacy()
    assert changed is True
    assert "secret_tok_999" not in str(loaded)
    assert "tok_nested_123" not in str(loaded)
    assert "Skovvej 12" not in str(loaded)

    loaded2 = await cs.async_load()
    assert "secret_tok_999" not in str(loaded2)
    assert "tok_nested_123" not in str(loaded2)


@pytest.mark.asyncio
async def test_api_clients_suppress_cause_and_redact_discovery_log(caplog: pytest.LogCaptureFixture) -> None:
    import logging
    import aiohttp
    from kmd_easy_energy.api import eforsyning_client, kmd_mitid_auth, verdo_client, wattson_client

    class _BoomCM:
        def __init__(self, exc: Exception) -> None:
            self._exc = exc

        async def __aenter__(self):
            raise self._exc

        async def __aexit__(self, *args):
            return False

    class _BoomSession:
        def __init__(self, exc: Exception) -> None:
            self._exc = exc

        def get(self, *args, **kwargs):
            return _BoomCM(self._exc)

        def post(self, *args, **kwargs):
            return _BoomCM(self._exc)

        def request(self, *args, **kwargs):
            return _BoomCM(self._exc)

    ef = eforsyning_client.EforsyningClient(
        _BoomSession(aiohttp.ClientError("https://ef.example.invalid/?access=ef_secret_token_xyz")),
        "https://ef.example.invalid/",
        "ef_secret_token_xyz",
        "1234",
        "consumer",
        retry_delays=(0,),
    )
    with pytest.raises(eforsyning_client.EforsyningError) as ef_exc:
        await ef._request("GET", "https://ef.example.invalid/test", what="test")
    assert ef_exc.value.__cause__ is None

    wo = wattson_client.WattsOnClient(
        _BoomSession(aiohttp.ClientError("https://wo.example.invalid/?token=wattson_qs_secret")),
        "refresh_tok",
        access_token="access_tok",
        access_expires_in=3600,
    )
    with pytest.raises(wattson_client.WattsOnError) as wo_exc:
        await wo.get("test/path")
    assert wo_exc.value.__cause__ is None

    vd = verdo_client.VerdoClient("https://selvbetjening.verdo.dk/", "demo@example.invalid", "pw")
    with pytest.raises(verdo_client.VerdoError) as vd_exc:
        await vd._async_get(
            _BoomSession(aiohttp.ClientError("https://verdo.example.invalid/?filter=token$eq:verdo_secret_xyz")),
            "https://verdo.example.invalid/api",
        )
    assert vd_exc.value.__cause__ is None

    auth = kmd_mitid_auth.KMDMitIDAuthenticator()
    auth._discover_oidc_config_uncached = MagicMock(  # type: ignore[method-assign]
        side_effect=ValueError("bad https://portal.example.invalid/?token=kmd_secret_xyz")
    )
    with caplog.at_level(logging.ERROR, logger=kmd_mitid_auth.__name__):
        with pytest.raises(RuntimeError) as km_exc:
            auth._discover_oidc_config("https://portal.example.invalid/?code=portal_code_secret")
    assert km_exc.value.__cause__ is None
    assert "kmd_secret_xyz" not in caplog.text
    assert "portal_code_secret" not in caplog.text
