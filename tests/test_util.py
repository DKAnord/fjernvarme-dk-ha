"""Unit tests for privacy, unique_id, and cache helpers."""

from __future__ import annotations

from pathlib import Path

from kmd_easy_energy.util import (
    cache_has_sensor_data,
    delete_legacy_www_cache,
    redact_secret,
    redact_url,
    sanitize_cache,
    unique_id_for,
)


def test_redact_url_oidc_code() -> None:
    url = "https://minvarme.kredslob.dk/min-varme?code=SECRETVALUE123&state=abc"
    out = redact_url(url)
    assert "SECRETVALUE123" not in out
    assert "code=[REDACTED]" in out
    assert "state=abc" in out


def test_redact_url_tokens_and_fragment() -> None:
    url = "https://example/cb#access_token=eyJhbGciOi&id_token=xyz&foo=1"
    out = redact_url(url)
    assert "eyJhbGciOi" not in out
    assert "id_token=[REDACTED]" in out


def test_redact_bearer() -> None:
    out = redact_secret("Authorization: Bearer super-secret-token")
    assert "super-secret-token" not in out
    assert "Bearer [REDACTED]" in out


def test_sanitize_cache_strips_otp_and_token() -> None:
    clean = sanitize_cache(
        {
            "annual": {"2026": 100},
            "mitid_otp_code": "1234",
            "mitid_qr_svg": "<svg />",
            "access_token": "abc",
            "sync_state": "otp_ready",
            "sync_message": "secret",
        }
    )
    assert "mitid_otp_code" not in clean
    assert "mitid_qr_svg" not in clean
    assert "access_token" not in clean
    assert clean["sync_state"] == "idle"
    assert clean["sync_message"] == ""
    assert clean["annual"] == {"2026": 100}


def test_unique_id_for_known_and_custom() -> None:
    assert unique_id_for("kredslob") == "kredslob"
    assert unique_id_for("Kredslob", "https://minvarme.kredslob.dk/") == "kredslob"
    assert unique_id_for("custom", "https://www.example-varme.dk/login") == "custom:example-varme.dk"
    assert unique_id_for("custom", "") == "custom"


def test_cache_has_sensor_data() -> None:
    assert not cache_has_sensor_data({})
    assert not cache_has_sensor_data(None)
    assert cache_has_sensor_data({"annual": {"2026": 1}})
    assert cache_has_sensor_data({"daily": {"total": 12}})
    assert cache_has_sensor_data({"hdd_7d": 8.5})


def test_delete_legacy_www_cache(tmp_path: Path) -> None:
    f = tmp_path / "kmd_easy_energy_cache_kredslob.json"
    f.write_text("{}", encoding="utf-8")
    other = tmp_path / "data.json"
    other.write_text("keep", encoding="utf-8")
    delete_legacy_www_cache([f])
    assert not f.exists()
    assert other.read_text() == "keep"


def test_validate_public_https_url_and_ssrf_blocks() -> None:
    from kmd_easy_energy.util import validate_public_https_url

    assert validate_public_https_url("https://minvarme.kredslob.dk:443/min-varme") == (
        "https://minvarme.kredslob.dk/min-varme"
    )
    assert validate_public_https_url(
        "https://idpproxy.identity.kmd.dk/SAML", allow_hosts=(".kmd.dk",)
    ) == "https://idpproxy.identity.kmd.dk/SAML"
    assert validate_public_https_url(
        "https://evil.example.com/SAML", allow_hosts=(".kmd.dk",)
    ) is None

    for bad in (
        "",
        "http://minvarme.kredslob.dk/",
        "file:///etc/passwd",
        "ftp://example.dk/a",
        "https://localhost/login",
        "https://127.0.0.1/login",
        "https://169.254.169.254/latest/meta-data",
        "https://172.16.0.1/api",
        "https://[::1]/api",
        "https://ha.local/api",
        "https://service.internal/api",
        "https://minvarme.kredslob.dk:8443/",
        "https://user:pass@minvarme.kredslob.dk/",
    ):
        assert validate_public_https_url(bad) is None, f"should reject {bad}"


def test_redact_url_verdo_token_cid_contract_and_eforsyning_cache_key() -> None:
    from kmd_easy_energy.util import SENSITIVE_CACHE_KEYS

    assert "eforsyning_password" in SENSITIVE_CACHE_KEYS
    clean = sanitize_cache({"eforsyning_password": "pw", "annual": {"2026": 1}})
    assert "eforsyning_password" not in clean

    verdo_url = (
        "https://selvbetjening.verdo.dk/services/api/rest/v1/dr-usercontracts"
        "?pagesize=200&filter=token$eq:11111111-2222-3333-4444-555555555555$and:active$eq:1"
    )
    redacted = redact_url(verdo_url)
    assert "11111111-2222" not in redacted
    assert "token$eq:[REDACTED]$and:active$eq:1" in redacted

    chart_url = "https://selvbetjening.verdo.dk/listchartdata.ashx?cid=900001_1&contract=4000012345&unit=kWh"
    red_chart = redact_url(chart_url)
    assert "900001_1" not in red_chart
    assert "4000012345" not in red_chart
    assert "cid=[REDACTED]" in red_chart
    assert "contract=[REDACTED]" in red_chart


def test_legacy_www_cache_paths_validates_utility_id(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from kmd_easy_energy.util import legacy_www_cache_paths

    hass = SimpleNamespace(config=SimpleNamespace(path=lambda rel: str(tmp_path / rel)))
    good = legacy_www_cache_paths(hass, "energi-ikast")
    assert len(good) == 2
    assert good[0].name == "kmd_easy_energy_cache_energi-ikast.json"

    for bad_uid in ("../etc/passwd", "a/b", "foo bar", "kredslob;rm"):
        paths = legacy_www_cache_paths(hass, bad_uid)
        assert len(paths) == 1
        assert paths[0].name == "kmd_easy_energy_cache.json"


def test_redact_json_form_matrix_and_xml_secrets() -> None:
    import json

    json_payloads = [
        ('{"access_token": "json_atok_987654321", "expires_in": 3600}', ("json_atok_987654321",), "expires_in", 3600),
        ('{"verdo_password": "VerdoJsonPass2026!", "customer": "100"}', ("VerdoJsonPass2026!",), "customer", "100"),
        (
            '{"refresh_token": "rt_json_11223344", "client_secret": "cs_json_55667788"}',
            ("rt_json_11223344", "cs_json_55667788"),
            None,
            None,
        ),
        ('{"x-api-key": "xkey_json_abcdef1234", "status": 403}', ("xkey_json_abcdef1234",), "status", 403),
        (
            '{"Set-Cookie": ".ASPXAUTH=ASPX_JSON_SECRET_99; Path=/; HttpOnly", "ok": false}',
            ("ASPX_JSON_SECRET_99",),
            "ok",
            False,
        ),
    ]
    for raw, secrets, keep_key, keep_val in json_payloads:
        out = redact_secret(raw)
        for sec in secrets:
            assert sec not in out
        parsed = json.loads(out)
        if keep_key is not None:
            assert parsed[keep_key] == keep_val

    pydict_out = redact_secret("{'wt3SessionId': 'wt3_pydict_secret_77', 'unit': 'MWh'}")
    assert "wt3_pydict_secret_77" not in pydict_out
    assert "'unit': 'MWh'" in pydict_out

    saml_out = redact_secret("SAMLResponse=PHNhbWxwOlNlY3JldFBheWxvYWQ=&RelayState=relay_tok_11")
    assert "PHNhbWxwOlNlY3JldFBheWxvYWQ=" not in saml_out
    assert "relay_tok_11" not in saml_out

    pkce_out = redact_secret("code_verifier=pkce_head_verifier_998877&grant_type=authorization_code")
    assert "pkce_head_verifier_998877" not in pkce_out
    assert "grant_type=authorization_code" in pkce_out

    matrix_out = redact_url(
        "https://portal.forsyning.dk/api/data;jsessionid=JSESS_MATRIX_9988;wt3sessionid=WT3_MAT_77?from=2026-01-01"
    )
    assert "JSESS_MATRIX_9988" not in matrix_out
    assert "WT3_MAT_77" not in matrix_out
    assert "from=2026-01-01" in matrix_out

    xml_out = redact_secret(
        "<Login><Password>SoapPass_2026!</Password><AccessToken>SoapTok_8899</AccessToken><Unit>MWh</Unit></Login>"
    )
    assert "SoapPass_2026!" not in xml_out
    assert "SoapTok_8899" not in xml_out
    assert "<Unit>MWh</Unit>" in xml_out

    xml_sess_out = redact_secret("<Fault><wt3SessionId>wt3_soap_5544</wt3SessionId><Code>401</Code></Fault>")
    assert "wt3_soap_5544" not in xml_sess_out
    assert "<Code>401</Code>" in xml_sess_out

    fake_or = "sk-or-" + "v1-" + "0123456789abcdef" * 2
    fake_slack = "xoxb-" + "1234567890-" + "1234567890123-" + "FakeTestToken123456789012"
    tok_out = redact_secret(f"err {fake_or} hook {fake_slack}")
    assert "0123456789abcdef0123456789abcdef" not in tok_out
    assert "FakeTestToken123456789012" not in tok_out

    for benign_secret in (
        "Årsforbrug 2026: 14,82 MWh (afkøling 34,2 °C, fremløb 68,5 °C, retur 34,3 °C)",
        '{"utility": "kredslob", "energy_kwh": 14820.5, "return_temp_c": 34.3, "tariff_zone": "normal"}',
        '{"token_bucket_capacity": 60, "password_policy_min_length": 12, "key_count": 3}',
        "<MeterReading><Unit>MWh</Unit><Value>12.45</Value><Status>OK</Status></MeterReading>",
        "grant_type=client_credentials&scope=meter.read&unit=MWh",
    ):
        assert redact_secret(benign_secret) == benign_secret

    for benign_url in (
        "https://minvarme.kredslob.dk/forbrug/oversigt?year=2026&unit=kWh&resolution=hour",
        "https://www.fh.dk/selvbetjening/mit-fh?plant=156&utility=1",
    ):
        assert redact_url(benign_url) == benign_url
