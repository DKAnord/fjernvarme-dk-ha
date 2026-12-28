"""Tests for the Forsyning Online (365Portal / Guldborgsund Forsyning #155) backend."""

from __future__ import annotations

import base64
from datetime import date
import gzip
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from kmd_easy_energy.api.forsyningonline_client import (
    FORSYNINGONLINE_API_BASE,
    FORSYNINGONLINE_DEFAULT_URL,
    PAGE_ID_DEFAULT,
    PAGE_ID_MENU,
    PAGE_ID_SETTINGS,
    ForsyningOnlineClient,
    ForsyningOnlineError,
    ForsyningOnlineLoginError,
    ForsyningOnlineMitIDAuthenticator,
    _decode_resp_json,
    _detect_metric,
    _detect_unit_from_text,
    _format_x_mask,
    _parse_temporal_label,
    _resp_json,
    _strip_html,
    extract_forsyningonline_prefix,
    normalize_forsyningonline_url,
)
from kmd_easy_energy.diagnostics import _redact_data
from kmd_easy_energy.config_flow import (
    KMDEasyEnergyConfigFlow,
    forsyningonline_unique_id,
)
from kmd_easy_energy.const import (
    BACKEND_FORSYNINGONLINE,
    CONF_AUTO_SYNC,
    CONF_AUTO_SYNC_HOUR,
    CONF_BACKEND,
    CONF_FO_AUTH_METHOD,
    CONF_FO_LOCATION_GUID,
    CONF_FO_PASSWORD,
    CONF_FO_PREFIX,
    CONF_FO_RELATION_ID,
    CONF_FO_USERNAME,
    CONF_MITID_USERNAME,
    CONF_PORTAL_URL,
    CONF_SYNC_REMINDER,
    CONF_UTILITY,
    CONF_UTILITY_ID,
    CONF_UTILITY_STATUS,
    FO_AUTH_MITID,
    FO_AUTH_PASSWORD,
)
from kmd_easy_energy.coordinator import KMDEasyEnergyCoordinator
from kmd_easy_energy.forsyningonline_mapping import apply_forsyningonline_data
from kmd_easy_energy.statistics import build_hybrid_energy_buckets


GULD_UTILITY = {
    "id": "guldborgsund-forsyning",
    "name": "Guldborgsund Forsyning",
    "city": "Nykøbing F / Guldborgsund",
    "portal_url": FORSYNINGONLINE_DEFAULT_URL,
    "forsyningonline_prefix": "guldborgsund",
    "backend": BACKEND_FORSYNINGONLINE,
    "status": "pending_test",
    "tier": "verified_portal",
    "latitude": 54.769,
    "longitude": 11.874,
}
DEMO_USER = "kunde@example.invalid"
DEMO_PASS = "synthetic-password-123"
DEMO_LOC_GUID = "aaaaaaaa-1111-2222-3333-bbbbbbbbbbbb"
DEMO_REL_ID = "REL-778899"
DEMO_JWT = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTYiLCJleHAiOjQ3MDAwMDAwMDB9.sigval123"


class _FakeResp:
    def __init__(
        self,
        *,
        json_data=None,
        text: str = "",
        content: bytes | None = None,
        headers: dict[str, str] | None = None,
        url: str = "",
        status_code: int = 200,
    ) -> None:
        self._json = json_data
        self.content = content
        self.headers = dict(headers or {})
        self.text = text if text else (json.dumps(json_data) if json_data is not None else "")
        self.url = url
        self.status_code = status_code

    def json(self):
        if self._json is not None:
            return self._json
        return json.loads(self.text)

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _MockSession:
    def __init__(self, handler) -> None:
        self.handler = handler
        self.calls: list[tuple[str, str, dict]] = []
        self.cj = MagicMock()

    def get(self, url: str, **kw):
        self.calls.append(("GET", url, kw))
        return self.handler("GET", url, kw)

    def post(self, url: str, **kw):
        self.calls.append(("POST", url, kw))
        return self.handler("POST", url, kw)


def _flow(utility: dict | None = None) -> KMDEasyEnergyConfigFlow:
    flow = KMDEasyEnergyConfigFlow()
    flow.hass = MagicMock()
    flow.hass.services.async_services.return_value = {"notify": {}}
    flow.hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *a: fn(*a))
    flow.hass.config_entries.async_update_entry = MagicMock()
    flow.context = {"source": "user"}
    flow._selected_utility = dict(utility or GULD_UTILITY)
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    flow.async_create_entry = MagicMock(side_effect=lambda **kw: {"type": "create_entry", **kw})
    flow.async_show_form = MagicMock(side_effect=lambda **kw: {"type": "form", **kw})
    flow.async_update_reload_and_abort = MagicMock(side_effect=lambda e, **kw: {"type": "abort", **kw})
    return flow


def test_url_normalization_prefix_and_ssrf_guards() -> None:
    assert normalize_forsyningonline_url(FORSYNINGONLINE_DEFAULT_URL) == FORSYNINGONLINE_DEFAULT_URL
    assert extract_forsyningonline_prefix(FORSYNINGONLINE_DEFAULT_URL) == "guldborgsund"
    assert extract_forsyningonline_prefix("https://forsyningonline.dk/andet/login") == "andet"
    assert extract_forsyningonline_prefix(FORSYNINGONLINE_DEFAULT_URL, "Custom_1") == "custom_1"

    for bad in (
        "http://forsyningonline.dk/guldborgsund/login",
        "https://evil.example.invalid/guldborgsund/login",
        "https://127.0.0.1/login",
        "https://169.254.169.254/latest/meta-data",
    ):
        with pytest.raises(ForsyningOnlineError):
            normalize_forsyningonline_url(bad)


def test_password_login_success_401_and_timeout() -> None:
    def _ok(method: str, url: str, kw: dict):
        if url.endswith("/auth/token"):
            return _FakeResp(json_data={"token": DEMO_JWT, "urlRoute": "guldborgsund"})
        if url.endswith("/user/current"):
            return _FakeResp(json_data={"email": DEMO_USER, "name": "Demo Bruger"})
        if url.endswith("/Location/all"):
            return _FakeResp(
                json_data=[
                    {
                        "locationGuid": DEMO_LOC_GUID,
                        "relationId": DEMO_REL_ID,
                        "utilityName": "Guldborgsund Forsyning A/S",
                        "description": "Eksempelvej 1",
                        "status": None,
                    }
                ]
            )
        if url.endswith("/relay/Location/set"):
            return _FakeResp(json_data={"ok": True})
        if url.endswith("/tenant/current"):
            return _FakeResp(json_data={"id": "t-1"})
        raise AssertionError(f"unexpected {method} {url}")

    sess = _MockSession(_ok)
    client = ForsyningOnlineClient(FORSYNINGONLINE_DEFAULT_URL, DEMO_USER, DEMO_PASS, session=sess)
    locs = client.login_password()
    assert len(locs) == 1
    assert client.location_guid == DEMO_LOC_GUID
    assert client.relation_id == DEMO_REL_ID
    urls = [u for _, u, _ in sess.calls]
    user_idx = next(i for i, u in enumerate(urls) if u.endswith("/user/current"))
    loc_set_idx = next(i for i, u in enumerate(urls) if u.endswith("/relay/Location/set"))
    assert user_idx < loc_set_idx
    assert any(u.endswith("/tenant/current") for u in urls)
    assert client._user_current_status == 200
    assert client._tenant_current_status == 200
    assert client._loc_set_status == 200
    client.discard_credentials()
    assert client.password == "" and client.token == ""
    sess.cj.clear.assert_called_once()

    # 401 -> ForsyningOnlineLoginError
    sess_401 = _MockSession(lambda m, u, kw: _FakeResp(status_code=401, json_data={"message": "Unauthorized"}))
    c401 = ForsyningOnlineClient(FORSYNINGONLINE_DEFAULT_URL, DEMO_USER, "bad", session=sess_401)
    with pytest.raises(ForsyningOnlineLoginError):
        c401.login_password()

    # timeout -> ForsyningOnlineError(is_timeout=True)
    def _timeout(m, u, kw):
        raise TimeoutError("timed out")

    ct = ForsyningOnlineClient(FORSYNINGONLINE_DEFAULT_URL, DEMO_USER, DEMO_PASS, session=_MockSession(_timeout))
    with pytest.raises(ForsyningOnlineError) as exc_info:
        ct.login_password()
    assert exc_info.value.is_timeout is True


def test_mitid_authenticator_end_to_end() -> None:
    aux_obj = {
        "coreClient": {"checksum": base64.b64encode(b"\xaa\xbb\xcc").decode("ascii")},
        "parameters": {"authenticationSessionId": "sess-xyz"},
    }
    aux_b64 = base64.b64encode(json.dumps(aux_obj).encode("utf-8")).decode("ascii")
    mitid_html = (
        f'<input id="clientInfoAux" value="{aux_b64}" />'
        '<form id="loginForm" method="post" action="https://netseidbroker.dk/op/signin">'
        '<input type="hidden" name="ReturnUrl" value="/op/connect/authorize" />'
        "</form>"
    )

    def _handler(method: str, url: str, kw: dict):
        if url.endswith("/idp/broker/get"):
            return _FakeResp(json_data={"url": "https://netseidbroker.dk/op/connect/authorize?client_id=test"})
        if url.startswith("https://netseidbroker.dk/op/connect/authorize"):
            return _FakeResp(text=mitid_html, url="https://netseidbroker.dk/op/mitid")
        if url == "https://netseidbroker.dk/op/signin":
            assert kw["data"]["AuthCode"] == "mitid-auth-code"
            return _FakeResp(text="<html>ok</html>", url="https://forsyningonline.dk/guldborgsund/callback?code=cb-code-999")
        if url.endswith("/idp/user/get"):
            assert kw["json"]["code"] == "cb-code-999"
            assert kw["json"]["prefix"] == "guldborgsund"
            return _FakeResp(json_data={"idpUserId": "opaque-id"})
        if url.endswith("/idp/contract/all"):
            return _FakeResp(
                json_data=[
                    {
                        "locationGuid": DEMO_LOC_GUID,
                        "relationId": DEMO_REL_ID,
                        "utilityName": "Guldborgsund Forsyning A/S",
                        "description": "Testvej 42",
                    }
                ]
            )
        if url.endswith("/idp/location/token/get"):
            assert kw["params"]["customerLocationId"] == DEMO_LOC_GUID
            return _FakeResp(json_data={"token": DEMO_JWT, "location": DEMO_LOC_GUID, "relation": DEMO_REL_ID})
        if url.endswith("/user/current"):
            assert kw["headers"]["Referer"] == "https://forsyningonline.dk/"
            return _FakeResp(json_data={"email": DEMO_USER})
        if url.endswith("/relay/Location/set"):
            assert kw["headers"]["Referer"] == "https://forsyningonline.dk/"
            return _FakeResp(json_data={"ok": True})
        raise AssertionError(f"unexpected {method} {url}")

    fake_bc = MagicMock()
    fake_bc.identify_as_user_and_get_available_authenticators.return_value = ["APP"]
    fake_bc.finalize_authentication_and_get_authorization_code.return_value = "mitid-auth-code"

    auth = ForsyningOnlineMitIDAuthenticator(FORSYNINGONLINE_DEFAULT_URL)
    auth.session = _MockSession(_handler)
    with patch("kmd_easy_energy.api.forsyningonline_client.BrowserClient", return_value=fake_bc):
        auth.start_session(FORSYNINGONLINE_DEFAULT_URL, "mitid-user-demo")
        sess, token, meta = auth.finalize_and_get_session()

    assert sess is auth.session
    assert token == DEMO_JWT
    assert meta["locationGuid"] == DEMO_LOC_GUID
    assert meta["relationId"] == DEMO_REL_ID
    assert meta["auth_method"] == "mitid"
    assert "Testvej 42" in meta["pii_literals"]


def test_stage1_menu_and_water_m3_guard() -> None:
    pages = {
        PAGE_ID_SETTINGS: {"elementType": 24, "userDescription": "Test Person", "userDescription2": "Eksempelvej 1"},
        PAGE_ID_MENU: {
            "elementType": 10,
            "menuSections": [
                {
                    "title": "Forbrug",
                    "links": [
                        {"title": "Fjernvarme", "pageRequests": [{"pageId": "p-heat"}]},
                        {"title": "Vand", "pageRequests": [{"pageId": "p-water"}]},
                        {"title": "Spildevand", "pageRequests": [{"pageId": "p-waste"}]},
                        {"title": "Fakturaer", "pageRequests": [{"pageId": "p-bill"}]},
                    ],
                }
            ],
        },
        "p-heat": {
            "elementType": 9,
            "title": "Fjernvarme forbrug",
            "sections": [
                {
                    "elementType": 6,
                    "chartType": 2,
                    "xAxisLabel": "Dato",
                    "yAxisLabel": "kWh",
                    "data": [
                        {"name": "10-12-2026", "value": 42.5},
                        {"name": "11-12-2026", "value": 38.0},
                    ],
                },
                {
                    "elementType": 6,
                    "chartType": 2,
                    "xAxisLabel": "Dato",
                    "yAxisLabel": "m³",
                    "legendTitle": "Varme gennemstrømning",
                    "data": [
                        {"name": "10-12-2026", "value": 1.2},
                        {"name": "11-12-2026", "value": 1.0},
                    ],
                },
                {
                    "elementType": 6,
                    "chartType": 2,
                    "xAxisLabel": "Dato",
                    "yAxisLabel": "m³",
                    "legendTitle": "Drikkevand",
                    "data": [
                        {"name": "10-12-2026", "value": 99.0},
                    ],
                },
            ],
        },
        PAGE_ID_DEFAULT: {"elementType": 9, "title": "Forside", "sections": []},
    }

    def _handler(m, u, kw):
        if u.endswith("/relay/page"):
            pid = kw["json"]["pageId"]
            assert pid not in ("p-water", "p-waste", "p-bill"), f"water/billing page must be skipped: {pid}"
            return _FakeResp(json_data=pages.get(pid, {"elementType": 9, "sections": []}))
        return _FakeResp(json_data=[])

    client = ForsyningOnlineClient(
        FORSYNINGONLINE_DEFAULT_URL,
        session=_MockSession(_handler),
        user_token=DEMO_JWT,
    )
    res = client.fetch(date(2026, 12, 19))
    assert not res["probe_only"]
    by_day = {r["date"]: r for r in res["daily_rows"]}
    assert by_day["2026-12-10"]["kwh"] == 42.5
    assert by_day["2026-12-10"]["m3"] == 1.2  # NOT 99.0 from Drikkevand!
    assert by_day["2026-12-11"]["m3"] == 1.0
    assert "Forbrug Vand" in res["probe_log"]["skipped_labels"]
    assert "Test Person" not in res["probe_log"]["summary_text"]


def test_stage2_home_widget_stage3_tabs_buttons_forms_preserve_queue() -> None:
    pages = {
        PAGE_ID_MENU: {
            "elementType": 10,
            "menuSections": [
                {
                    "title": "Overblik",
                    "links": [{"title": "Varme oversigt", "pageRequests": [{"pageId": "p-varme"}]}],
                }
            ],
        },
        "p-varme": {
            "elementType": 9,
            "title": "Varme",
            "sections": [
                {
                    "elementType": 12,
                    "tabList": [
                        {
                            "title": "Måned",
                            "pageRequests": [{"pageId": "p-tab-month"}],
                            "content": [],
                        },
                        {"title": "Vand", "pageRequests": [{"pageId": "p-tab-water"}]},
                    ],
                },
                {
                    "elementType": 4,
                    "pageRequests": [{"pageId": "p-form-submit"}],
                    "content": [
                        {
                            "elementType": 3,
                            "name": "period",
                            "label": "Periode",
                            "options": [{"label": "År", "value": "year"}],
                        }
                    ],
                },
            ],
        },
        PAGE_ID_DEFAULT: {
            "elementType": 9,
            "title": "Forside",
            "sections": [
                {
                    "elementType": 14,
                    "value1": "Fjernvarme",
                    "value2": "Se forbrug",
                    "pageRequests": [{"pageId": "p-widget"}],
                }
            ],
        },
        "p-widget": {
            "elementType": 9,
            "title": "Varme widget",
            "sections": [
                {
                    "elementType": 2,
                    "value": "Døgn",
                    "pageRequests": [{"pageId": "p-btn-day"}],
                }
            ],
        },
        "p-tab-month": {
            "elementType": 9,
            "title": "Varme måned 2026",
            "sections": [
                {
                    "elementType": 6,
                    "yAxisLabel": "MWh",
                    "data": [{"name": "Nov", "value": 1.5}],
                }
            ],
        },
        "p-btn-day": {
            "elementType": 9,
            "title": "Varme døgn",
            "sections": [
                {
                    "elementType": 6,
                    "yAxisLabel": "kWh",
                    "data": [{"name": "2026-12-12", "value": 33.0}],
                }
            ],
        },
        "p-form-submit": {
            "elementType": 9,
            "title": "Varme år",
            "sections": [
                {
                    "elementType": 6,
                    "yAxisLabel": "kWh",
                    "data": [{"name": "2026", "value": 12000}],
                }
            ],
        },
    }

    def _handler(m, u, kw):
        if u.endswith("/relay/page"):
            req = kw["json"]
            pid = req["pageId"]
            assert pid != "p-tab-water"
            if pid == "p-form-submit":
                assert req["option"]["form"]["period"] == "year"
            return _FakeResp(json_data=pages.get(pid, {"elementType": 9, "sections": []}))
        return _FakeResp(json_data=[])

    client = ForsyningOnlineClient(
        FORSYNINGONLINE_DEFAULT_URL,
        session=_MockSession(_handler),
        user_token=DEMO_JWT,
    )
    res = client.fetch(date(2026, 12, 19))
    # Stage 1 tab + form survived Stage 2 widget pop AND Stage 2 button ran!
    assert res["annual_energy"]["2026"] == 12000.0
    assert res["monthly_energy"]["2026"][11] == 1500.0
    assert {r["date"]: r["kwh"] for r in res["daily_rows"]}["2026-12-12"] == 33.0


def test_stage4_three_hop_drilldown_respects_cached_days_and_budget() -> None:
    pages = {
        PAGE_ID_MENU: {
            "elementType": 10,
            "menuSections": [{"title": "Varme", "links": [{"title": "Forbrug", "pageRequests": [{"pageId": "p-year"}]}]}],
        },
        "p-year": {
            "elementType": 9,
            "title": "Fjernvarme år",
            "sections": [
                {
                    "elementType": 6,
                    "yAxisLabel": "kWh",
                    "data": [{"name": "2026", "value": 9000, "pageRequests": [{"pageId": "p-month-2026"}]}],
                }
            ],
        },
        "p-month-2026": {
            "elementType": 9,
            "title": "Fjernvarme 2026",
            "sections": [
                {
                    "elementType": 6,
                    "yAxisLabel": "kWh",
                    "data": [{"name": "Dec", "value": 800, "pageRequests": [{"pageId": "p-day-dec"}]}],
                }
            ],
        },
        "p-day-dec": {
            "elementType": 9,
            "title": "Fjernvarme Dec 2026",
            "sections": [
                {
                    "elementType": 6,
                    "yAxisLabel": "kWh",
                    "data": [
                        {"name": "2026-12-17", "value": 30, "pageRequests": [{"pageId": "p-hr-cached"}]},
                        {"name": "2026-12-18", "value": 35, "pageRequests": [{"pageId": "p-hr-18"}]},
                    ],
                }
            ],
        },
        "p-hr-18": {
            "elementType": 9,
            "title": "Fjernvarme 2026-12-18 time",
            "sections": [
                {
                    "elementType": 6,
                    "yAxisLabel": "kWh",
                    "data": [{"name": f"{h:02d}:00", "value": 1.5} for h in range(24)],
                }
            ],
        },
    }
    requested: list[str] = []

    def _handler(m, u, kw):
        if u.endswith("/relay/page"):
            pid = kw["json"]["pageId"]
            requested.append(pid)
            return _FakeResp(json_data=pages.get(pid, {"elementType": 9, "sections": []}))
        return _FakeResp(json_data=[])

    client = ForsyningOnlineClient(
        FORSYNINGONLINE_DEFAULT_URL,
        session=_MockSession(_handler),
        user_token=DEMO_JWT,
        max_relay_requests=10,
    )
    res = client.fetch(date(2026, 12, 19), cached_hourly_days={"2026-12-17"})
    assert "p-hr-18" in requested
    assert "p-hr-cached" not in requested
    assert len(res["hourly_intervals"]) == 24
    assert "start" in res["hourly_intervals"][0] and "kwh" in res["hourly_intervals"][0]
    assert res["requests"] <= 10


def test_stage5_table_and_base64_csv_fallback() -> None:
    csv_text = "Dato;Varme kWh;Varme m3\n15-12-2026;40,5;1,1\n16-12-2026;41,0;1,2\n"
    csv_b64 = base64.b64encode(csv_text.encode("utf-8")).decode("ascii")
    pages = {
        PAGE_ID_MENU: {
            "elementType": 10,
            "menuSections": [{"title": "Varme", "links": [{"title": "Historik", "pageRequests": [{"pageId": "p-tbl"}]}]}],
        },
        "p-tbl": {
            "elementType": 9,
            "title": "Fjernvarme historik",
            "sections": [
                {
                    "elementType": 7,
                    "headers": [{"value": "Dato"}, {"value": "Varme (kWh)"}, {"value": "Afkøling (°C)"}],
                    "rows": [
                        {"data": [{"value": "14-12-2026"}, {"value": "39,2"}, {"value": "35,4"}]},
                    ],
                },
                {
                    "elementType": 2,
                    "value": "Eksport CSV",
                    "pageRequests": [{"pageId": "p-csv"}],
                },
            ],
        },
        "p-csv": {
            "elementType": 17,
            "mimeType": "text/csv",
            "name": "varme_export.csv",
            "data": csv_b64,
        },
    }

    def _handler(m, u, kw):
        if u.endswith("/relay/page"):
            return _FakeResp(json_data=pages.get(kw["json"]["pageId"], {"elementType": 9, "sections": []}))
        return _FakeResp(json_data=[])

    client = ForsyningOnlineClient(
        FORSYNINGONLINE_DEFAULT_URL,
        session=_MockSession(_handler),
        user_token=DEMO_JWT,
    )
    res = client.fetch(date(2026, 12, 19))
    by_day = {r["date"]: r for r in res["daily_rows"]}
    assert by_day["2026-12-14"]["kwh"] == 39.2
    assert by_day["2026-12-15"]["kwh"] == 40.5 and by_day["2026-12-15"]["m3"] == 1.1
    assert by_day["2026-12-16"]["kwh"] == 41.0 and by_day["2026-12-16"]["m3"] == 1.2
    assert res["daily_cooling"]["2026-12-14"] == 35.4


def test_probe_only_and_strict_pii_scrubbing() -> None:
    pages = {
        PAGE_ID_SETTINGS: {
            "elementType": 24,
            "userDescription": "Anders Eksempel",
            "userDescription2": "Nørregade 99, Nykøbing",
        },
        PAGE_ID_MENU: {
            "elementType": 10,
            "menuSections": [
                {
                    "title": f"Min konto {DEMO_USER} 010290-1234",
                    "links": [
                        {
                            "title": "Varme Anders Eksempel 571313123456789012 måler 98765432",
                            "pageRequests": [{"pageId": "p-empty"}],
                        }
                    ],
                }
            ],
        },
        "p-empty": {
            "elementType": 9,
            "title": f"Nørregade 99 {DEMO_LOC_GUID} {DEMO_JWT} 20304050",
            "sections": [],
        },
    }

    def _handler(m, u, kw):
        if u.endswith("/relay/page"):
            return _FakeResp(json_data=pages.get(kw["json"]["pageId"], {"elementType": 9, "sections": []}))
        return _FakeResp(json_data=[])

    client = ForsyningOnlineClient(
        FORSYNINGONLINE_DEFAULT_URL,
        username=DEMO_USER,
        location_guid=DEMO_LOC_GUID,
        relation_id=DEMO_REL_ID,
        session=_MockSession(_handler),
        user_token=DEMO_JWT,
    )
    res = client.fetch(date(2026, 12, 19), extra_pii_literals=["Hemmelig Adresse 12"])
    assert res["probe_only"] is True
    blob = json.dumps(res["probe_log"], ensure_ascii=False)
    for secret in (
        DEMO_USER,
        "Anders Eksempel",
        "Nørregade 99",
        DEMO_LOC_GUID,
        DEMO_REL_ID,
        DEMO_JWT,
        "010290-1234",
        "571313123456789012",
        "98765432",
        "20304050",
    ):
        assert secret not in blob, f"PII leaked in probe_log: {secret!r}"
    assert "mode=probe_only" in res["probe_log"]["summary_text"]


def test_request_budget_cap_and_cycle_dedup() -> None:
    pages = {
        PAGE_ID_MENU: {
            "elementType": 10,
            "menuSections": [
                {
                    "title": "Varme",
                    "links": [
                        {"title": f"Varme {i}", "pageRequests": [{"pageId": "p-cycle"}]}
                        for i in range(10)
                    ],
                }
            ],
        },
        "p-cycle": {
            "elementType": 9,
            "title": "Varme loop",
            "sections": [
                {"elementType": 2, "value": f"Døgn {i}", "pageRequests": [{"pageId": f"p-next-{i}"}]}
                for i in range(15)
            ],
        },
    }

    def _handler(m, u, kw):
        if u.endswith("/relay/page"):
            return _FakeResp(json_data=pages.get(kw["json"]["pageId"], {"elementType": 9, "sections": []}))
        return _FakeResp(json_data=[])

    client = ForsyningOnlineClient(
        FORSYNINGONLINE_DEFAULT_URL,
        session=_MockSession(_handler),
        user_token=DEMO_JWT,
        max_relay_requests=6,
    )
    res = client.fetch(date(2026, 12, 19))
    assert res["requests"] <= 6
    assert res["probe_only"] is True


def test_mapping_preserves_cache_on_probe_and_feeds_statistics() -> None:
    today = date(2026, 12, 19)
    state: dict = {"monthly": {"2025": {"Dec": 950}}, "annual": {"2025": 11000}}
    fetched = {
        "daily_rows": [{"date": "2026-12-17", "kwh": 24.0, "m3": 0.9}],
        "monthly_energy": {"2026": {11: 600}},
        "annual_energy": {},
        "hourly_intervals": [{"start": f"2026-12-17T{h:02d}:00:00+01:00", "kwh": 1.0} for h in range(24)],
        "daily_cooling": {"2026-12-17": 36.2},
        "energy_unit": "kWh",
        "energy_source": "chart_daily",
        "requests": 5,
        "probe_only": False,
        "probe_log": {"summary_text": "ok", "counts": {"daily_rows": 1}},
    }
    apply_forsyningonline_data(state, fetched, today)
    assert state["monthly"]["2025"]["Dec"] == 950
    assert state["monthly"]["2026"]["Nov"] == 600
    assert state["annual"]["2026"] == 624
    assert state["cooling"]["latest"] == 36.2
    assert len(state["forsyningonline_hours"]) == 24
    assert "hourly" in state["forsyningonline"]["detected"]
    assert "volume" in state["forsyningonline"]["detected"]
    assert "cooling" in state["forsyningonline"]["detected"]

    buckets, is_hourly = build_hybrid_energy_buckets(state)
    assert is_hourly is True
    assert len(buckets) == 24

    # Subsequent probe_only fetch must NOT wipe existing data.
    apply_forsyningonline_data(
        state,
        {"probe_only": True, "requests": 3, "probe_log": {"summary_text": "empty"}},
        today,
    )
    assert state["annual"]["2026"] == 624
    assert state["forsyningonline"]["probe_only"] is True
    assert state["forsyningonline"]["probe_log"]["summary_text"] == "empty"


@pytest.mark.asyncio
async def test_coordinator_beta_feedback_notification_dedup(tmp_path: Path) -> None:
    hass = MagicMock()
    hass.config.path = lambda *p: str(tmp_path.joinpath(*p))
    hass.config.components = set()
    hass.config.latitude = 54.769
    hass.config.longitude = 11.874
    hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *a: fn(*a))
    hass.config_entries.async_update_entry = MagicMock()
    hass.config_entries.async_reload = AsyncMock()
    hass.services.has_service = MagicMock(return_value=False)

    entry = SimpleNamespace(
        entry_id="e_fo_1",
        title="Guldborgsund Forsyning",
        domain="kmd_easy_energy",
        data={
            CONF_BACKEND: BACKEND_FORSYNINGONLINE,
            CONF_FO_AUTH_METHOD: FO_AUTH_PASSWORD,
            CONF_UTILITY: "Guldborgsund Forsyning",
            CONF_UTILITY_ID: "guldborgsund-forsyning",
            CONF_UTILITY_STATUS: "pending_test",
            CONF_PORTAL_URL: FORSYNINGONLINE_DEFAULT_URL,
            CONF_FO_USERNAME: DEMO_USER,
            CONF_FO_PASSWORD: DEMO_PASS,
        },
        options={CONF_AUTO_SYNC: True, CONF_AUTO_SYNC_HOUR: 6},
        async_on_unload=lambda fn: None,
    )

    coord = KMDEasyEnergyCoordinator(hass, entry)
    coord._async_finish_backend_sync = AsyncMock()
    coord._schedule_reload_if_capabilities_grew = MagicMock()
    coord._async_update_entry_silently = MagicMock()

    with patch("homeassistant.components.persistent_notification.async_create") as pn_create:
        state: dict = {"utility_status": "pending_test"}
        # 1) First probe_only -> notifies once
        await coord._async_finish_forsyningonline_fetch(
            state,
            {
                "probe_only": True,
                "requests": 4,
                "location_meta": {"locationGuid": DEMO_LOC_GUID, "relationId": DEMO_REL_ID},
                "probe_log": {"counts": {}, "summary_text": "probe"},
            },
            date(2026, 12, 19),
            set(),
        )
        assert pn_create.call_count == 1
        assert coord.last_sync_probe_only is True

        # 2) Repeat probe_only -> deduped, no extra notification
        await coord._async_finish_forsyningonline_fetch(
            state,
            {"probe_only": True, "requests": 4, "probe_log": {"counts": {}, "summary_text": "probe"}},
            date(2026, 12, 19),
            set(),
        )
        assert pn_create.call_count == 1

        # 3) Transition to has_data -> updates notification once
        await coord._async_finish_forsyningonline_fetch(
            state,
            {
                "probe_only": False,
                "daily_rows": [{"date": "2026-12-18", "kwh": 22.0}],
                "requests": 6,
                "probe_log": {"counts": {"daily_rows": 1}, "summary_text": "data"},
            },
            date(2026, 12, 19),
            set(),
        )
        assert pn_create.call_count == 2
        assert coord.last_sync_probe_only is False

        # 4) Confirmed utility -> never notifies
        state_conf: dict = {"utility_status": "confirmed"}
        await coord._async_finish_forsyningonline_fetch(
            state_conf,
            {"probe_only": False, "daily_rows": [{"date": "2026-12-18", "kwh": 22.0}], "requests": 6, "probe_log": {}},
            date(2026, 12, 19),
            set(),
        )
        assert pn_create.call_count == 2


@pytest.mark.asyncio
async def test_forsyningonline_config_flow_password_locations_mitid_and_reconfigure() -> None:
    # 1) auth method form -> password (single location)
    f1 = _flow()
    step = await f1.async_step_forsyningonline_auth_method()
    assert step["type"] == "form" and step["step_id"] == "forsyningonline_auth_method"
    pw_form = await f1.async_step_forsyningonline_auth_method({CONF_FO_AUTH_METHOD: FO_AUTH_PASSWORD})
    assert pw_form["step_id"] == "forsyningonline_password"

    one_loc = [{"locationGuid": DEMO_LOC_GUID, "relationId": DEMO_REL_ID, "utilityName": "Guldborgsund Forsyning", "description": "Adr 1"}]
    with patch("kmd_easy_energy.config_flow.async_validate_forsyningonline_password", AsyncMock(return_value=one_loc)):
        res1 = await f1.async_step_forsyningonline_password({CONF_FO_USERNAME: DEMO_USER, CONF_FO_PASSWORD: DEMO_PASS})
    assert res1["type"] == "create_entry"
    assert res1["data"][CONF_BACKEND] == BACKEND_FORSYNINGONLINE
    assert res1["data"][CONF_FO_LOCATION_GUID] == DEMO_LOC_GUID
    assert res1["data"][CONF_FO_PREFIX] == "guldborgsund"
    assert res1["options"] == {CONF_AUTO_SYNC: True, CONF_AUTO_SYNC_HOUR: 6, CONF_SYNC_REMINDER: False}
    assert f1.async_set_unique_id.await_args.args[0] == forsyningonline_unique_id("guldborgsund-forsyning", DEMO_USER)

    # 2) Multi-location picker
    f_multi = _flow()
    two_locs = [
        {"locationGuid": "loc-a", "relationId": "r1", "utilityName": "Guldborgsund", "description": "A"},
        {"locationGuid": "loc-b", "relationId": "r2", "utilityName": "Guldborgsund", "description": "B"},
    ]
    with patch("kmd_easy_energy.config_flow.async_validate_forsyningonline_password", AsyncMock(return_value=two_locs)):
        pick = await f_multi.async_step_forsyningonline_password({CONF_FO_USERNAME: DEMO_USER, CONF_FO_PASSWORD: DEMO_PASS})
    assert pick["type"] == "form" and pick["step_id"] == "forsyningonline_location"
    res_m = await f_multi.async_step_forsyningonline_location({CONF_FO_LOCATION_GUID: "loc-b"})
    assert res_m["type"] == "create_entry" and res_m["data"][CONF_FO_LOCATION_GUID] == "loc-b"

    # 3) Zero locations proceeds gracefully into Probe-Mode!
    f_zero = _flow()
    with patch("kmd_easy_energy.config_flow.async_validate_forsyningonline_password", AsyncMock(return_value=[])):
        res_z = await f_zero.async_step_forsyningonline_password({CONF_FO_USERNAME: DEMO_USER, CONF_FO_PASSWORD: DEMO_PASS})
    assert res_z["type"] == "create_entry"
    assert CONF_FO_LOCATION_GUID not in res_z["data"]

    # 4) MitID setup
    f_mitid = _flow()
    mit_res = await f_mitid.async_step_forsyningonline_mitid({CONF_MITID_USERNAME: "mitid-demo"})
    assert mit_res["type"] == "create_entry"
    assert mit_res["data"][CONF_FO_AUTH_METHOD] == FO_AUTH_MITID
    assert CONF_FO_PASSWORD not in mit_res["data"]

    # 5) Reconfigure password -> MitID and MitID -> password
    entry_pw = SimpleNamespace(
        entry_id="e_fo",
        title="Guldborgsund Forsyning",
        unique_id=forsyningonline_unique_id("guldborgsund-forsyning", DEMO_USER),
        data={
            CONF_BACKEND: BACKEND_FORSYNINGONLINE,
            CONF_FO_AUTH_METHOD: FO_AUTH_PASSWORD,
            CONF_UTILITY: "Guldborgsund Forsyning",
            CONF_UTILITY_ID: "guldborgsund-forsyning",
            CONF_PORTAL_URL: FORSYNINGONLINE_DEFAULT_URL,
            CONF_FO_USERNAME: DEMO_USER,
            CONF_FO_PASSWORD: DEMO_PASS,
            CONF_FO_PREFIX: "guldborgsund",
        },
        options={CONF_AUTO_SYNC: True, CONF_AUTO_SYNC_HOUR: 6, CONF_SYNC_REMINDER: False},
    )
    fr = _flow()
    fr._get_reconfigure_entry = MagicMock(return_value=entry_pw)
    fr.hass.config_entries.async_entries = MagicMock(return_value=[entry_pw])
    sw_mit = await fr.async_step_reconfigure_forsyningonline(
        {CONF_FO_AUTH_METHOD: FO_AUTH_MITID, CONF_MITID_USERNAME: "mitid-demo"}
    )
    assert sw_mit["type"] == "abort"
    assert sw_mit["data_updates"][CONF_FO_AUTH_METHOD] == FO_AUTH_MITID
    assert sw_mit["data_updates"][CONF_FO_PASSWORD] == ""
    assert sw_mit["options"][CONF_SYNC_REMINDER] is True

    # Reconfigure MitID -> Password
    entry_mit = SimpleNamespace(**{**entry_pw.__dict__, "data": {**entry_pw.data, CONF_FO_AUTH_METHOD: FO_AUTH_MITID, CONF_FO_PASSWORD: ""}})
    fr2 = _flow()
    fr2._get_reconfigure_entry = MagicMock(return_value=entry_mit)
    fr2.hass.config_entries.async_entries = MagicMock(return_value=[entry_mit])
    with patch("kmd_easy_energy.config_flow.async_validate_forsyningonline_password", AsyncMock(return_value=one_loc)):
        sw_pw = await fr2.async_step_reconfigure_forsyningonline(
            {CONF_FO_AUTH_METHOD: FO_AUTH_PASSWORD, CONF_FO_USERNAME: DEMO_USER, CONF_FO_PASSWORD: DEMO_PASS}
        )
    assert sw_pw["type"] == "abort"
    assert sw_pw["data_updates"][CONF_FO_AUTH_METHOD] == FO_AUTH_PASSWORD
    assert sw_pw["options"][CONF_SYNC_REMINDER] is False


def test_decode_resp_json_bom_gzip_xssi_and_double_encoded() -> None:
    payload = {"elementType": 10, "menuSections": []}
    raw_bytes = json.dumps(payload).encode("utf-8")

    # UTF-8 BOM
    r_bom = _FakeResp(
        content=b"\xef\xbb\xbf" + raw_bytes,
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    data, meta = _decode_resp_json(r_bom)
    assert data == payload
    assert meta["had_bom"] is True
    assert meta["json_type"] == "dict"

    # gzip compressed
    gz_bytes = gzip.compress(raw_bytes)
    r_gz = _FakeResp(
        content=gz_bytes,
        headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
    )
    data, meta = _decode_resp_json(r_gz)
    assert data == payload
    assert meta["decompressed"] == "gzip"

    # Angular XSSI prefix
    r_xssi = _FakeResp(
        text=")]}',\n" + json.dumps(payload),
        headers={"Content-Type": "application/json"},
    )
    assert _resp_json(r_xssi) == payload

    # Double-encoded JSON string
    r_double = _FakeResp(
        text=json.dumps(json.dumps(payload)),
        headers={"Content-Type": "application/json"},
    )
    data, meta = _decode_resp_json(r_double)
    assert data == payload
    assert meta["unwrapped_str"] is True


def test_raw_relation_id_type_preserved_and_400_fallback() -> None:
    # 1) Numeric int relationId stays int on initial Location/set, and "" stays "".
    sent_rels: list[object] = []

    def _handler_int(m, u, kw):
        if u.endswith("/auth/token"):
            return _FakeResp(json_data={"token": DEMO_JWT})
        if u.endswith("/user/current"):
            return _FakeResp(json_data={"id": "u-1"})
        if u.endswith("/Location/all"):
            return _FakeResp(
                json_data=[
                    {
                        "locationGuid": DEMO_LOC_GUID,
                        "relationId": 12345,
                        "utilityName": "Guldborgsund Forsyning",
                    }
                ]
            )
        if u.endswith("/relay/Location/set"):
            sent_rels.append(kw["json"]["relationId"])
            # Reject int with 400 so fallback sends "12345"
            if isinstance(kw["json"]["relationId"], int):
                return _FakeResp(status_code=400, json_data={"message": "bad type"})
            return _FakeResp(status_code=200, json_data={"ok": True})
        if u.endswith("/tenant/current"):
            return _FakeResp(json_data={"id": "t-1"})
        raise AssertionError(f"unexpected {m} {u}")

    c_int = ForsyningOnlineClient(
        FORSYNINGONLINE_DEFAULT_URL, DEMO_USER, DEMO_PASS, session=_MockSession(_handler_int)
    )
    c_int.login_password()
    assert sent_rels == [12345, "12345"]
    assert type(sent_rels[0]) is int
    assert type(sent_rels[1]) is str
    assert c_int._loc_set_status == 200
    assert c_int._loc_set_rel_type == "str"

    # 2) Empty string "" preserved verbatim, then retried as None on 400.
    sent_empty: list[object] = []

    def _handler_empty(m, u, kw):
        if u.endswith("/auth/token"):
            return _FakeResp(json_data={"token": DEMO_JWT})
        if u.endswith("/user/current"):
            return _FakeResp(json_data={})
        if u.endswith("/Location/all"):
            return _FakeResp(
                json_data=[
                    {
                        "locationGuid": DEMO_LOC_GUID,
                        "relationId": "",
                        "utilityName": "Guldborgsund Forsyning",
                    }
                ]
            )
        if u.endswith("/relay/Location/set"):
            sent_empty.append(kw["json"]["relationId"])
            if kw["json"]["relationId"] == "":
                return _FakeResp(status_code=400, json_data={"message": "bad rel"})
            return _FakeResp(status_code=200, json_data={"ok": True})
        if u.endswith("/tenant/current"):
            return _FakeResp(json_data={})
        raise AssertionError(f"unexpected {m} {u}")

    c_empty = ForsyningOnlineClient(
        FORSYNINGONLINE_DEFAULT_URL, DEMO_USER, DEMO_PASS, session=_MockSession(_handler_empty)
    )
    c_empty.login_password()
    assert sent_empty == ["", None]
    assert c_empty._loc_set_status == 200
    assert c_empty._loc_set_rel_type == "NoneType"


def test_menu_204_retries_location_set_and_succeeds() -> None:
    state = {"menu_calls": 0, "loc_set_calls": 0}

    def _handler(m, u, kw):
        if u.endswith("/relay/Location/set"):
            state["loc_set_calls"] += 1
            return _FakeResp(status_code=200, json_data={"ok": True})
        if u.endswith("/relay/page"):
            pid = kw["json"]["pageId"]
            if pid == PAGE_ID_MENU:
                state["menu_calls"] += 1
                if state["menu_calls"] == 1:
                    return _FakeResp(status_code=204, text="")
                return _FakeResp(
                    status_code=200,
                    json_data={
                        "elementType": 10,
                        "menuSections": [
                            {
                                "title": "Forbrug",
                                "links": [{"title": "Fjernvarme", "pageRequests": [{"pageId": "p-heat"}]}],
                            }
                        ],
                    },
                )
            if pid == PAGE_ID_DEFAULT:
                return _FakeResp(json_data={"elementType": 9, "title": "Forside", "sections": []})
            if pid == PAGE_ID_SETTINGS:
                return _FakeResp(json_data={"elementType": 24, "userDescription": "Test Navn"})
            if pid == "p-heat":
                return _FakeResp(
                    json_data={
                        "elementType": 9,
                        "title": "Fjernvarme",
                        "sections": [
                            {
                                "elementType": 6,
                                "yAxisLabel": "kWh",
                                "data": [{"name": "2026-12-18", "value": 44.0}],
                            }
                        ],
                    }
                )
        return _FakeResp(json_data=[])

    client = ForsyningOnlineClient(
        FORSYNINGONLINE_DEFAULT_URL,
        location_guid=DEMO_LOC_GUID,
        relation_id=DEMO_REL_ID,
        session=_MockSession(_handler),
        user_token=DEMO_JWT,
        retry_delay=0.0,
    )
    res = client.fetch(date(2026, 12, 22))
    assert state["menu_calls"] == 2
    assert state["loc_set_calls"] == 1
    assert res["probe_only"] is False
    diag = res["probe_log"]["bootstrap_diag"]
    assert diag["loc_set_status"] == 200
    assert diag["core_pages"]["menu"] == "200:et=10"
    assert diag["core_pages"]["default"] == "200:et=9"
    assert diag["core_pages"]["settings"] == "200:et=24"
    assert "diag:" in res["probe_log"]["summary_text"]
    assert "menu=200:et=10" in res["probe_log"]["summary_text"]
    assert DEMO_LOC_GUID not in json.dumps(res["probe_log"])
    assert DEMO_REL_ID not in json.dumps(res["probe_log"])


def test_2xx_reject_shapes_recorded_and_survive_diagnostics_redaction() -> None:
    cases = [
        ("204_empty", _FakeResp(status_code=204, text=""), "http_204_empty", "204:empty"),
        ("200_empty", _FakeResp(status_code=200, content=b"", text=""), "http_200_empty", "200:empty"),
        ("200_null", _FakeResp(status_code=200, text="null"), "http_200_null", "200:null"),
        ("200_empty_dict", _FakeResp(status_code=200, json_data={}), "http_200_empty_dict", "200:empty_dict"),
        ("200_list", _FakeResp(status_code=200, json_data=[1, 2]), "http_200_non_dict_list", "200:list"),
        (
            "200_bad_json",
            _FakeResp(
                status_code=200,
                text="<html>not json</html>",
                headers={"Content-Type": "text/html"},
            ),
            "http_200_invalid_json_html",
            "200:bad_json(html,len=21)",
        ),
    ]
    for label, bad_resp, expected_err, expected_core in cases:
        def _handler(m, u, kw, _resp=bad_resp):
            if u.endswith("/relay/page"):
                return _resp
            return _FakeResp(json_data=[])

        client = ForsyningOnlineClient(
            FORSYNINGONLINE_DEFAULT_URL,
            username=DEMO_USER,
            location_guid=DEMO_LOC_GUID,
            relation_id=DEMO_REL_ID,
            session=_MockSession(_handler),
            user_token=DEMO_JWT,
            retry_delay=0.0,
        )
        res = client.fetch(date(2026, 12, 22))
        assert res["probe_only"] is True, label
        plog = res["probe_log"]
        assert expected_err in plog["summary_text"], label
        assert plog["bootstrap_diag"]["core_pages"]["menu"] == expected_core, label

        redacted = _redact_data({"probe_log": plog})
        rb = redacted["probe_log"]["bootstrap_diag"]
        assert rb["core_pages"]["menu"] == expected_core, label
        for key in ("user_current_status", "tenant_current_status", "loc_set_status", "loc_set_rel_type", "core_pages"):
            assert key in rb, f"{label}: missing {key} after redaction"
        blob = json.dumps(redacted, ensure_ascii=False)
        for secret in (DEMO_USER, DEMO_LOC_GUID, DEMO_REL_ID, DEMO_JWT):
            assert secret not in blob, f"{label}: leaked {secret!r}"


def _nested_cell(text: str) -> dict:
    return {"value": "", "content": [{"elementType": 5, "value": text}]}


def test_guldborgsund_v193_topology_nested_cells_history_and_skip_widgets() -> None:
    today = date(2026, 12, 28)

    def _heat_form(sel_period: str, sel_date: str) -> dict:
        return {
            "elementType": 4,
            "pageRequests": [{"pageId": "p-varme-query"}],
            "content": [
                {
                    "elementType": 3,
                    "name": "meter",
                    "label": "Måler",
                    "value": "heat-1",
                    "options": [{"text": "Varmemåler", "value": "heat-1"}],
                },
                {
                    "elementType": 3,
                    "name": "date",
                    "label": "Dato",
                    "type": "date",
                    "value": sel_date,
                },
                {
                    "elementType": 3,
                    "name": "period",
                    "label": "Periode",
                    "value": sel_period,
                    "options": [
                        {"text": "År", "value": "year"},
                        {"text": "Måned", "value": "month"},
                        {"text": "Dag", "value": "day"},
                        {"text": "Time", "value": "hour"},
                    ],
                },
            ],
        }

    def _varme_response(period: str, sel_date: str) -> dict:
        dd, mm, yyyy = (int(p) for p in sel_date.split("-"))
        if period == "year":
            hdrs = [{"value": "År"}, {"value": "kWh"}, {"value": "m<sup>3</sup>"}]
            rows = [
                {"data": [_nested_cell(str(y)), _nested_cell(f"{10000 + y % 10 * 100},0"), _nested_cell("210,5")]}
                for y in range(2022, 2027)
            ]
            pts = [{"name": str(y), "value": 99999} for y in range(2022, 2027)]
        elif period == "month":
            hdrs = [{"value": "Måned"}, {"value": "kWh"}, {"value": "m<sup>3</sup>"}]
            base_kwh = 800 if yyyy == 2026 else 700
            rows = [
                {"data": [_nested_cell(m), _nested_cell(f"{base_kwh + i},0"), _nested_cell("18,2")]}
                for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "Maj", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dec"])
            ]
            pts = [{"name": m, "value": 100} for m in ["Jan", "Feb", "Mar", "Apr", "Maj", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dec"]]
        elif period == "day":
            hdrs = [{"value": "Dato"}, {"value": "kWh"}, {"value": "m<sup>3</sup>"}]
            if mm == 12:
                rows = [
                    {
                        "data": [
                            _nested_cell(str(d)),
                            _nested_cell("0,0" if d >= 28 else f"{30 + d},5"),
                            _nested_cell("0,0" if d >= 28 else "1,25"),
                        ]
                    }
                    for d in range(1, 32)
                ]
            else:
                rows = [
                    {"data": [_nested_cell(str(d)), _nested_cell(f"{25 + d},0"), _nested_cell("0,95")]}
                    for d in range(1, 31)
                ]
            pts = [{"name": str(d), "value": 10} for d in range(1, len(rows) + 1)]
        else:
            hdrs = [{"value": "Time"}, {"value": "kWh"}, {"value": "m<sup>3</sup>"}]
            rows = [
                {"data": [_nested_cell(f"{h:02d}:00"), _nested_cell(f"{1.0 + dd * 0.01:.2f}".replace(".", ",")), _nested_cell("0,05")]}
                for h in range(24)
            ]
            pts = [{"name": f"{h:02d}:00", "value": 0.1} for h in range(24)]

        return {
            "elementType": 9,
            "title": "Varme",
            "sections": [
                _heat_form(period, sel_date),
                {"elementType": 6, "chartType": 3, "xAxisLabel": "", "yAxisLabel": "", "legendTitle": "", "data": pts},
                {"elementType": 7, "headers": hdrs, "rows": rows},
            ],
        }

    pages = {
        PAGE_ID_SETTINGS: {"elementType": 24, "userDescription": "Test Bruger", "userDescription2": "Nørregade 99"},
        PAGE_ID_MENU: {
            "elementType": 10,
            "menuSections": [
                {
                    "title": "Forbrug",
                    "links": [
                        {"title": "Varme", "pageRequests": [{"pageId": "p-varme"}]},
                        {"title": "Vand", "pageRequests": [{"pageId": "p-vand-menu"}]},
                        {"title": "Sammenlign varmeforbrug", "pageRequests": [{"pageId": "p-compare"}]},
                    ],
                }
            ],
        },
        PAGE_ID_DEFAULT: {
            "elementType": 9,
            "title": "Forside",
            "sections": [
                {"elementType": 14, "value1": "Vandforbrug", "value2": "Se dit forbrug", "pageRequests": [{"pageId": "p-vand-widget"}]},
                {"elementType": 14, "value1": "Mine oplysninger", "value2": "Se og redigér dine kontaktoplysninger", "pageRequests": [{"pageId": "p-profile"}]},
            ],
        },
        "p-compare": {
            "elementType": 9,
            "title": "Sammenlign varmeforbrug",
            "sections": [
                {
                    "elementType": 4,
                    "pageRequests": [{"pageId": "p-compare-sub"}],
                    "content": [
                        {"elementType": 3, "name": "size", "label": "Boligstørrelse m<sup>2</sup>", "value": "120"},
                        {"elementType": 3, "name": "unit", "label": "Måleenhed", "value": "KWH", "options": [{"text": "KWH", "value": "KWH"}, {"text": "M3", "value": "M3"}]},
                    ],
                }
            ],
        },
        "p-varme": _varme_response("year", "28-12-2026"),
    }
    requested: list[str] = []

    def _handler(m, u, kw):
        if u.endswith("/relay/page"):
            req = kw["json"]
            pid = req["pageId"]
            requested.append(pid)
            assert pid not in ("p-vand-menu", "p-vand-widget", "p-profile", "p-compare-sub"), f"must skip {pid}"
            if pid == "p-varme-query":
                form = req["option"]["form"]
                return _FakeResp(json_data=_varme_response(form["period"], form["date"]))
            return _FakeResp(json_data=pages.get(pid, {"elementType": 9, "sections": []}))
        return _FakeResp(json_data=[])

    client = ForsyningOnlineClient(
        FORSYNINGONLINE_DEFAULT_URL,
        session=_MockSession(_handler),
        user_token=DEMO_JWT,
    )
    res = client.fetch(today, cached_hourly_days={"2026-12-26"})
    assert res["probe_only"] is False
    assert len(res["annual_energy"]) == 5
    # Labelled table value wins over chart's dummy 99999.
    assert res["annual_energy"]["2026"] == 10600.0
    assert res["monthly_energy"]["2026"][1] == 800.0
    assert res["monthly_energy"]["2025"][1] == 700.0

    by_day = {r["date"]: r for r in res["daily_rows"]}
    # Dec 1..27 present with kWh + m3; zero today (Dec 28) and future Dec 29..31 stripped!
    assert "2026-12-27" in by_day and by_day["2026-12-27"]["kwh"] == 57.5 and by_day["2026-12-27"]["m3"] == 1.25
    assert "2026-11-30" in by_day and by_day["2026-11-30"]["kwh"] == 55.0 and by_day["2026-11-30"]["m3"] == 0.95
    assert "2026-12-28" not in by_day
    assert "2026-12-29" not in by_day
    assert "2026-12-31" not in by_day

    # Cached 2026-12-26 skipped, while 2026-12-27 and 2026-12-25 fetched (plus default 2026-12-28 hourly).
    hr_days = {h["start"][:10] for h in res["hourly_intervals"]}
    assert "2026-12-27" in hr_days
    assert "2026-12-25" in hr_days
    assert "2026-12-26" not in hr_days
    assert "p-vand-widget" not in requested
    assert "p-profile" not in requested


def test_chart_inference_fallback_table_priority_and_water_guard() -> None:
    today = date(2026, 12, 28)
    pages = {
        PAGE_ID_MENU: {
            "elementType": 10,
            "menuSections": [
                {"title": "Forbrug", "links": [{"title": "Varme", "pageRequests": [{"pageId": "p-heat"}]}]}
            ],
        },
        "p-heat": {
            "elementType": 9,
            "title": "Varme",
            "sections": [
                {
                    "elementType": 6,
                    "chartType": 3,
                    "xAxisLabel": "",
                    "yAxisLabel": "",
                    "legendTitle": "",
                    "data": [
                        {"name": "2025", "value": 1111},
                        {"name": "2026", "value": 2222},
                    ],
                },
                {
                    "elementType": 7,
                    "headers": [{"value": "År"}, {"value": "kWh"}, {"value": "m 3"}],
                    "rows": [
                        {"data": [{"value": "2026"}, {"value": "9500"}]},
                    ],
                },
            ],
        },
        PAGE_ID_DEFAULT: {
            "elementType": 9,
            "title": "Forside",
            "sections": [],
        },
    }

    client = ForsyningOnlineClient(
        FORSYNINGONLINE_DEFAULT_URL,
        session=_MockSession(lambda m, u, kw: _FakeResp(json_data=pages.get(kw["json"]["pageId"], {"elementType": 9})) if u.endswith("/relay/page") else _FakeResp(json_data=[])),
        user_token=DEMO_JWT,
    )
    res = client.fetch(today)
    # 2025 came from inferred chart; 2026 came from explicit table (wins over chart 2222).
    assert res["annual_energy"]["2025"] == 1111.0
    assert res["annual_energy"]["2026"] == 9500.0
    pg = next(p for p in res["probe_log"]["pages_seen"] if p["page_label"] == "Varme")
    assert pg["charts"][0]["metric"] == "energy"
    assert pg["charts"][0]["metric_source"] == "inferred_page"
    assert pg["charts"][0]["pts_parsed"] == 2
    assert pg["tables"][0]["rows_parsed"] == 1

    # Water page with unlabelled chartType=3 and 'Forbrug m<sup>3</sup>' must yield 0 points.
    water_pages = {
        PAGE_ID_MENU: {
            "elementType": 10,
            "menuSections": [
                {"title": "Forbrug", "links": [{"title": "Vandforbrug", "pageRequests": [{"pageId": "p-water"}]}]}
            ],
        },
        PAGE_ID_DEFAULT: {
            "elementType": 9,
            "title": "Forside",
            "sections": [
                {"elementType": 14, "value1": "Vandforbrug", "value2": "Se forbrug", "pageRequests": [{"pageId": "p-water"}]},
            ],
        },
        "p-water": {
            "elementType": 9,
            "title": "Vandforbrug",
            "sections": [
                {"elementType": 6, "chartType": 3, "xAxisLabel": "", "yAxisLabel": "", "legendTitle": "", "data": [{"name": "2026", "value": 99}]},
                {"elementType": 7, "headers": [{"value": "År"}, {"value": "Forbrug m<sup>3</sup>"}], "rows": [{"data": [{"value": "2026"}, {"value": "99"}]}]},
            ],
        },
    }
    w_client = ForsyningOnlineClient(
        FORSYNINGONLINE_DEFAULT_URL,
        session=_MockSession(lambda m, u, kw: _FakeResp(json_data=water_pages.get(kw["json"]["pageId"], {"elementType": 9})) if u.endswith("/relay/page") else _FakeResp(json_data=[])),
        user_token=DEMO_JWT,
    )
    w_res = w_client.fetch(today)
    assert w_res["probe_only"] is True
    assert w_res["annual_energy"] == {}
    assert w_res["daily_rows"] == []


def test_temporal_and_unit_edge_cases() -> None:
    d_hint = date(2026, 12, 27)
    assert _strip_html("m<sup>3</sup>") == "m³"
    assert _strip_html("Boligstørrelse m<sup>2</sup>") == "Boligstørrelse m²"
    assert _detect_unit_from_text("m 3") == "m3"
    assert _detect_unit_from_text("m<sup>3</sup>") is None  # raw HTML stripped first:
    assert _detect_unit_from_text(_strip_html("m<sup>3</sup>")) == "m3"
    assert _detect_unit_from_text("Returtemperatur (°C)") == "°C"
    assert _detect_metric("Varme", "Returtemperatur (°C)", has_energy_on_page=True) == ("return_temp", "°C")

    assert _parse_temporal_label("00:00 - 01:00", year_hint=2026, month_hint=12, day_hint=d_hint) == ("hourly", "2026-12-27T00:00:00+01:00")
    assert _parse_temporal_label("Kl. 14:00", year_hint=2026, month_hint=12, day_hint=d_hint) == ("hourly", "2026-12-27T14:00:00+01:00")
    assert _parse_temporal_label("1. dec", year_hint=2026, month_hint=None, day_hint=None) == ("daily", "2026-12-01")
    assert _parse_temporal_label("01. dec. 2026", year_hint=2025, month_hint=None, day_hint=None) == ("daily", "2026-12-01")
    assert _parse_temporal_label("man 14-12-2026", year_hint=2026, month_hint=None, day_hint=None) == ("daily", "2026-12-14")
    assert _parse_temporal_label("01-12", year_hint=2026, month_hint=None, day_hint=None) == ("daily", "2026-12-01")
    assert _parse_temporal_label("12-2026", year_hint=2025, month_hint=None, day_hint=None) == ("monthly", "2026-12")
    assert _parse_temporal_label("01-01-2026 - 31-12-2026", year_hint=2026, month_hint=None, day_hint=None) == ("annual", "2026")
    assert _parse_temporal_label("01-12-2026 - 31-12-2026", year_hint=2026, month_hint=None, day_hint=None) == ("monthly", "2026-12")
    assert _parse_temporal_label("År 2025", year_hint=2026, month_hint=None, day_hint=None) == ("annual", "2025")
    assert _parse_temporal_label("2026 - Jan", year_hint=2025, month_hint=None, day_hint=None) == ("monthly", "2026-01")
    assert _parse_temporal_label("31-02-2026", year_hint=2026, month_hint=None, day_hint=None) is None


def test_pii_free_structural_telemetry_and_masking() -> None:
    assert _format_x_mask("Nørregade 99") == "A NN"
    assert _format_x_mask("14") == "DD"
    assert _format_x_mask("5") == "D"
    assert _format_x_mask("00:00 - 01:00") == "HH:mm-HH:mm"
    assert _format_x_mask("1. dec") == "D. MMM"
    assert _format_x_mask("01-01-2026 - 31-12-2026") == "DD-MM-YYYY-DD-MM-YYYY"

    pages = {
        PAGE_ID_MENU: {
            "elementType": 10,
            "menuSections": [{"title": "Varme", "links": [{"title": "Varme", "pageRequests": [{"pageId": "p-unk"}]}]}],
        },
        "p-unk": {
            "elementType": 9,
            "title": "Varme",
            "sections": [
                {
                    "elementType": 4,
                    "pageRequests": [{"pageId": "p-unk-q"}],
                    "content": [{"elementType": 3, "name": "date", "label": "Dato", "type": "date", "value": "28-12-2026"}],
                },
                {
                    "elementType": 6,
                    "chartType": 3,
                    "data": [{"name": "Nørregade 99", "value": 12}],
                },
                {
                    "elementType": 7,
                    "headers": [{"value": "År"}, {"value": "kWh"}],
                    "rows": [{"data": [{"custom": "Nørregade 99"}, {"value": "123,4"}]}],
                },
            ],
        },
        PAGE_ID_DEFAULT: {"elementType": 9, "sections": []},
    }
    client = ForsyningOnlineClient(
        FORSYNINGONLINE_DEFAULT_URL,
        session=_MockSession(lambda m, u, kw: _FakeResp(json_data=pages.get(kw["json"]["pageId"], {"elementType": 9})) if u.endswith("/relay/page") else _FakeResp(json_data=[])),
        user_token=DEMO_JWT,
    )
    res = client.fetch(date(2026, 12, 28))
    assert res["probe_only"] is True
    plog = res["probe_log"]
    pg = next(p for p in plog["pages_seen"] if p["page_label"] == "Varme")
    assert pg["form_date_mask"] == "DD-MM-YYYY"
    assert pg["charts"][0]["x_format"] == "A NN"
    assert pg["charts"][0]["pts_parsed"] == 0
    tb = pg["tables"][0]
    assert tb["rows_parsed"] == 0
    assert tb["row_shape"] == "data[2]:{custom}"
    assert tb["skip_reason"] == "no_date_match"
    assert "shape=data[2]:{custom}" in plog["summary_text"]
    assert "skip=no_date_match" in plog["summary_text"]

    redacted = _redact_data({"probe_log": plog})
    blob = json.dumps(redacted, ensure_ascii=False)
    assert "Nørregade" not in blob
    assert redacted["probe_log"]["pages_seen"][0]["tables"][0]["skip_reason"] == "no_date_match"
    assert redacted["probe_log"]["pages_seen"][0]["tables"][0]["row_shape"] == "data[2]:{custom}"
