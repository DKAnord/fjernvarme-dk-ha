"""Config flow unique_id, session-based sync (no token / reauth), migration, manifest."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kmd_easy_energy.config_flow import KMDEasyEnergyConfigFlow
from kmd_easy_energy.const import DOMAIN, UPDATE_INTERVAL
from kmd_easy_energy.util import unique_id_for


ROOT = Path(__file__).resolve().parents[1]


def test_flow_has_no_token_reauth_and_unique_id_helper() -> None:
    assert not hasattr(KMDEasyEnergyConfigFlow, "async_step_reauth")
    assert not hasattr(KMDEasyEnergyConfigFlow, "async_step_reauth_confirm")
    assert not hasattr(KMDEasyEnergyConfigFlow, "async_step_reauth_mitid")
    assert not hasattr(KMDEasyEnergyConfigFlow, "_validate_token")
    assert hasattr(KMDEasyEnergyConfigFlow, "_async_set_entry_unique_id")
    assert KMDEasyEnergyConfigFlow.VERSION == 1
    assert KMDEasyEnergyConfigFlow.MINOR_VERSION == 3
    src = (ROOT / "custom_components/kmd_easy_energy/config_flow.py").read_text()
    assert "CONF_ACCESS_TOKEN" not in src
    assert "ConfigEntryAuthFailed" not in src


def test_duplicate_unique_ids_collide() -> None:
    first = unique_id_for("kredslob", "https://minvarme.kredslob.dk/")
    second = unique_id_for("kredslob", "https://minvarme.kredslob.dk/")
    other = unique_id_for("envafors", "https://skenergi.dk/minforsyning/")
    custom_a = unique_id_for("custom", "https://varme.example.dk/login")
    custom_b = unique_id_for("custom", "https://www.varme.example.dk/other")
    assert first == second == "kredslob"
    assert other != first
    assert custom_a == custom_b == "custom:varme.example.dk"


def test_manifest_and_hacs_versions() -> None:
    manifest = json.loads((ROOT / "custom_components/kmd_easy_energy/manifest.json").read_text())
    hacs = json.loads((ROOT / "hacs.json").read_text())
    assert manifest["domain"] == DOMAIN
    assert manifest["version"].count(".") == 2
    assert manifest["config_flow"] is True
    assert manifest["iot_class"] == "cloud_polling"
    assert not any(r.startswith("requests") for r in manifest["requirements"])
    assert hacs["homeassistant"].count(".") == 2
    assert UPDATE_INTERVAL is None  # no background polling against KMD


def test_strings_have_no_token_or_reauth() -> None:
    for rel in (
        "custom_components/kmd_easy_energy/strings.json",
        "custom_components/kmd_easy_energy/translations/en.json",
        "custom_components/kmd_easy_energy/translations/da.json",
    ):
        data = json.loads((ROOT / rel).read_text())
        steps = data["config"]["step"]
        assert "reauth_confirm" not in steps and "reauth_mitid" not in steps
        assert "access_token" not in steps["auth"]["data"]
        assert "access_token" not in steps["reconfigure"]["data"]
        assert "already_configured" in data["config"]["abort"]
        assert "sync_reminder" in data["options"]["step"]["init"]["data"]
        assert "last_sync" in data["entity"]["sensor"]
        assert "sync_reminder" in data["entity"]["binary_sensor"]


def test_auth_step_points_to_dashboard_card() -> None:
    """Config flow must say Submit only creates the entry; MitID is on the card.

    Hassfest rejects HTML-like tags in translations (e.g. <device_id>), so the
    description must not contain < or >.
    """
    en = json.loads((ROOT / "custom_components/kmd_easy_energy/strings.json").read_text())
    da = json.loads((ROOT / "custom_components/kmd_easy_energy/translations/da.json").read_text())
    en_tr = json.loads((ROOT / "custom_components/kmd_easy_energy/translations/en.json").read_text())
    assert en["config"]["step"]["auth"]["description"] == en_tr["config"]["step"]["auth"]["description"]
    en_desc = en["config"]["step"]["auth"]["description"]
    da_desc = da["config"]["step"]["auth"]["description"]
    assert "After Submit" in en_desc
    assert "Gem & Start MitID-synkronisering" in en_desc
    assert "No MitID login happens in this dialog" in en_desc
    assert "Efter Submit" in da_desc
    assert "Gem & Start MitID-synkronisering" in da_desc
    assert "intet MitID-login i denne dialog" in da_desc
    for desc in (en_desc, da_desc):
        assert "<" not in desc and ">" not in desc


def test_services_include_start_mitid_sync() -> None:
    text = (ROOT / "custom_components/kmd_easy_energy/services.yaml").read_text()
    assert "start_mitid_sync:" in text


def test_notify_service_selector_discovers_mobile_first() -> None:
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from kmd_easy_energy.config_flow import _notify_service_selector

    hass = SimpleNamespace(
        services=SimpleNamespace(
            async_services=MagicMock(
                return_value={
                    "notify": {
                        "persistent_notification": {},
                        "send_message": {},
                        "slack_alerts": {},
                        "mobile_app_phone_b": {},
                        "mobile_app_phone_a": {},
                    }
                }
            )
        )
    )
    sel = _notify_service_selector(hass, current="notify.legacy_custom")
    opts = sel.config["options"]
    vals = [o["value"] for o in opts]
    assert vals == ["", "mobile_app_phone_a", "mobile_app_phone_b", "slack_alerts", "legacy_custom"]
    assert sel.config["custom_value"] is True


def test_no_auth_failed_anywhere_in_integration() -> None:
    cc = ROOT / "custom_components/kmd_easy_energy"
    for py in cc.rglob("*.py"):
        text = py.read_text()
        assert "ConfigEntryAuthFailed" not in text, py
        assert "async_start_reauth" not in text, py
        assert "TOKEN_WARN_AGE" not in text, py
        assert "token_expired\"]" not in text, py


def _fake_entry(data, options=None, minor=1):
    from types import SimpleNamespace

    return SimpleNamespace(
        version=1, minor_version=minor, data=dict(data), options=dict(options or {}), title="Kredsløb"
    )


def test_migrate_removes_stored_token_keeps_rest() -> None:
    import asyncio
    from unittest.mock import MagicMock

    from kmd_easy_energy import async_migrate_entry

    entry = _fake_entry(
        {"utility_id": "kredslob", "access_token": "old-fake-token", "mitid_username": "u"},
        {"access_token": "also-old", "price_dkk_per_kwh": 0.7},
    )
    hass = MagicMock()
    assert asyncio.run(async_migrate_entry(hass, entry)) is True
    kwargs = hass.config_entries.async_update_entry.call_args.kwargs
    assert "access_token" not in kwargs["data"]
    assert "access_token" not in kwargs["options"]
    assert kwargs["data"]["mitid_username"] == "u"
    assert kwargs["options"]["price_dkk_per_kwh"] == 0.7
    # 1.1 migrates straight through 1.2 to 1.3 in one update.
    assert kwargs["minor_version"] == 3
    assert hass.config_entries.async_update_entry.call_count == 1


def test_migrate_noop_when_current_and_refuses_future() -> None:
    import asyncio
    from unittest.mock import MagicMock

    from kmd_easy_energy import async_migrate_entry

    hass = MagicMock()
    assert asyncio.run(async_migrate_entry(hass, _fake_entry({"utility_id": "x"}, minor=3))) is True
    hass.config_entries.async_update_entry.assert_not_called()
    future = _fake_entry({})
    future.version = 2
    assert asyncio.run(async_migrate_entry(hass, future)) is False


def test_input_sanitizers_and_kmd_portal_url_normalization() -> None:
    from kmd_easy_energy.config_flow import (
        _clean_input,
        _clean_supplier_input,
        _looks_like_watts_redirect,
        _normalize_kmd_portal_url,
    )

    assert _clean_input("\ufeff\u200b bru\u00a0ger \u200c") == "bru ger"
    assert _normalize_kmd_portal_url("minvarme.kredslob.dk") == "https://minvarme.kredslob.dk"
    assert _normalize_kmd_portal_url(" 'https://minvarme.kredslob.dk/' ") == "https://minvarme.kredslob.dk/"
    assert _clean_supplier_input(' "{B30A6948-2461-4827-B8EB-5D93169CCB8B}" ') == "B30A6948-2461-4827-B8EB-5D93169CCB8B"
    assert _looks_like_watts_redirect("msauth://com.seasnve.watts/x?code=a&state=b") is True
    assert _looks_like_watts_redirect("eyJ_plain_refresh_token") is False


def test_translations_parity_and_reconfigure_descriptions() -> None:
    import re

    cc = ROOT / "custom_components/kmd_easy_energy"
    strings = json.loads((cc / "strings.json").read_text(encoding="utf-8"))
    en = json.loads((cc / "translations/en.json").read_text(encoding="utf-8"))
    da = json.loads((cc / "translations/da.json").read_text(encoding="utf-8"))

    # strings.json deduplicates the 2.1KB Watts On instructions via [%key:...%]
    reconf_desc = strings["config"]["step"]["reconfigure_wattson"]["description"]
    assert reconf_desc == "[%key:component::kmd_easy_energy::config::step::wattson::description%]"
    # Dead key removed across all 3 files
    for d in (strings, en, da):
        assert "eforsyning_directory_failed" not in d["config"]["error"]
        assert "portal_url" not in d["options"]["step"]["init"]["data"]
        assert "include_otp_in_push" in d["options"]["step"]["init"]["data"]
        assert "services" in d and "exceptions" in d and "issues" in d

    key_ref_re = re.compile(r"^\[%key:component::kmd_easy_energy::(.+)%\]$")

    def _resolve_refs(node: object, root: dict) -> object:
        if isinstance(node, dict):
            return {k: _resolve_refs(v, root) for k, v in node.items()}
        if isinstance(node, str):
            m = key_ref_re.match(node)
            if m:
                cur: object = root
                for part in m.group(1).split("::"):
                    assert isinstance(cur, dict) and part in cur, node
                    cur = cur[part]
                return cur
        return node

    assert _resolve_refs(strings, strings) == en
    assert "Dansk Fjernvarme" in en["config"]["abort"]["reconfigure_successful"]

    def _flat(d: dict, prefix: str = "") -> dict[str, str]:
        out: dict[str, str] = {}
        for k, v in d.items():
            p = f"{prefix}.{k}" if prefix else k
            if isinstance(v, dict):
                out.update(_flat(v, p))
            else:
                out[p] = str(v)
        return out

    f_s, f_en, f_da = _flat(strings), _flat(en), _flat(da)
    assert set(f_s) == set(f_en) == set(f_da)
    ph = re.compile(r"\{[a-zA-Z0-9_]+\}")
    for key in f_en:
        assert set(ph.findall(f_en[key])) == set(ph.findall(f_da[key])), key
        assert "<" not in f_en[key] and ">" not in f_en[key], key
        assert "<" not in f_da[key] and ">" not in f_da[key], key
        assert "http://" not in f_en[key] and "https://" not in f_en[key], key
        assert "http://" not in f_da[key] and "https://" not in f_da[key], key
    for step in ("reconfigure_eforsyning", "reconfigure_wattson", "reconfigure_webtools", "reconfigure_verdo"):
        assert "data_description" in da["config"]["step"][step]
        assert "data_description" in en["config"]["step"][step]


@pytest.mark.asyncio
async def test_kmd_initial_and_reconfigure_clears_fields_and_shadowed_options() -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from kmd_easy_energy.const import (
        CONF_CUSTOMER_ID,
        CONF_LOCATION_NAME,
        CONF_MITID_USERNAME,
        CONF_NOTIFY_SERVICE,
        CONF_PORTAL_URL,
        CONF_UTILITY_ID,
    )

    flow = KMDEasyEnergyConfigFlow()
    flow.hass = MagicMock()
    flow.hass.services.async_services.return_value = {"notify": {}}
    flow.hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *a: fn(*a))
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    flow.async_create_entry = MagicMock(side_effect=lambda **kw: {"type": "create_entry", **kw})
    flow.async_show_form = MagicMock(side_effect=lambda **kw: {"type": "form", **kw})
    flow.async_update_reload_and_abort = MagicMock(
        side_effect=lambda e, **kw: {"type": "abort", **kw}
    )

    step1 = await flow.async_step_user()
    assert step1["type"] == "form" and step1["step_id"] == "user"
    step2 = await flow.async_step_user({CONF_UTILITY_ID: "kredslob"})
    assert step2["type"] == "form" and step2["step_id"] == "auth"
    created = await flow.async_step_auth(
        {
            CONF_PORTAL_URL: "minvarme.kredslob.dk",
            CONF_MITID_USERNAME: "mitid-user",
            CONF_NOTIFY_SERVICE: "mobile_app_phone",
            CONF_CUSTOMER_ID: "cust-1",
            CONF_LOCATION_NAME: "Aarhus",
        }
    )
    assert created["type"] == "create_entry"
    assert created["data"][CONF_PORTAL_URL] == "https://minvarme.kredslob.dk"
    assert created["data"][CONF_MITID_USERNAME] == "mitid-user"
    assert created["data"][CONF_NOTIFY_SERVICE] == "mobile_app_phone"

    # Reconfigure clears optional fields when submitted empty AND drops shadowed options
    entry = SimpleNamespace(
        entry_id="e1",
        title="Kredsløb",
        data=dict(created["data"]),
        options={
            CONF_PORTAL_URL: "https://stale.example.dk/",
            CONF_LOCATION_NAME: "OldCity",
            CONF_NOTIFY_SERVICE: "mobile_app_old",
            "price_dkk_per_kwh": 0.8,
        },
    )
    flow._get_reconfigure_entry = MagicMock(return_value=entry)
    reconf = await flow.async_step_reconfigure(
        {
            CONF_PORTAL_URL: "https://new.kredslob.dk/",
            CONF_MITID_USERNAME: "",
            CONF_NOTIFY_SERVICE: "",
            CONF_CUSTOMER_ID: "",
            CONF_LOCATION_NAME: "Viby",
        }
    )
    assert reconf["type"] == "abort"
    assert reconf["data_updates"][CONF_PORTAL_URL] == "https://new.kredslob.dk/"
    assert reconf["data_updates"][CONF_MITID_USERNAME] == ""
    assert reconf["data_updates"][CONF_NOTIFY_SERVICE] == ""
    assert reconf["data_updates"][CONF_CUSTOMER_ID] == ""
    assert reconf["data_updates"][CONF_LOCATION_NAME] == "Viby"
    assert reconf["options"] == {"price_dkk_per_kwh": 0.8}


@pytest.mark.asyncio
async def test_options_flow_excludes_portal_url_and_defaults_otp_push_false() -> None:
    from types import SimpleNamespace
    from unittest.mock import MagicMock, patch

    from kmd_easy_energy.config_flow import KMDEasyEnergyOptionsFlow
    from kmd_easy_energy.const import (
        BACKEND_EFORSYNING,
        BACKEND_KMD,
        CONF_BACKEND,
        CONF_INCLUDE_OTP_IN_PUSH,
        CONF_PORTAL_URL,
    )

    kmd_entry = SimpleNamespace(
        entry_id="e-kmd",
        data={CONF_BACKEND: BACKEND_KMD, CONF_PORTAL_URL: "https://minvarme.kredslob.dk/"},
        options={},
    )
    opt_flow = KMDEasyEnergyOptionsFlow()
    opt_flow.hass = MagicMock()
    opt_flow.hass.services.async_services.return_value = {"notify": {}}
    with patch.object(KMDEasyEnergyOptionsFlow, "config_entry", new=kmd_entry, create=True):
        form = await opt_flow.async_step_init()
        keys = {str(k): k for k in form["data_schema"].schema}
        assert CONF_PORTAL_URL not in keys
        assert CONF_INCLUDE_OTP_IN_PUSH in keys
        assert keys[CONF_INCLUDE_OTP_IN_PUSH].default() is False
        saved = await opt_flow.async_step_init(
            {CONF_PORTAL_URL: "https://should-not-write.dk/", CONF_INCLUDE_OTP_IN_PUSH: True}
        )
        assert CONF_PORTAL_URL not in saved["data"]
        assert saved["data"][CONF_INCLUDE_OTP_IN_PUSH] is True

    ef_entry = SimpleNamespace(
        entry_id="e-ef",
        data={CONF_BACKEND: BACKEND_EFORSYNING},
        options={},
    )
    with patch.object(KMDEasyEnergyOptionsFlow, "config_entry", new=ef_entry, create=True):
        ef_form = await opt_flow.async_step_init()
        ef_keys = {str(k) for k in ef_form["data_schema"].schema}
        assert CONF_PORTAL_URL not in ef_keys
        assert CONF_INCLUDE_OTP_IN_PUSH not in ef_keys


@pytest.mark.asyncio
async def test_verdo_reconfigure_uses_single_atomic_update_and_wattson_discards_on_wrong_account() -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock, patch

    from kmd_easy_energy.const import (
        BACKEND_VERDO,
        CONF_BACKEND,
        CONF_PORTAL_URL,
        CONF_SYNC_REMINDER,
        CONF_VERDO_AUTH_METHOD,
        VERDO_AUTH_MITID,
        VERDO_AUTH_PASSWORD,
    )

    # Verdo reconfigure: must NOT call hass.config_entries.async_update_entry before abort
    flow = KMDEasyEnergyConfigFlow()
    flow.hass = MagicMock()
    flow.hass.services.async_services.return_value = {"notify": {}}
    flow.async_update_reload_and_abort = MagicMock(
        side_effect=lambda e, **kw: {"type": "abort", **kw}
    )
    v_entry = SimpleNamespace(
        entry_id="e-verdo",
        title="Verdo",
        data={
            CONF_BACKEND: BACKEND_VERDO,
            CONF_VERDO_AUTH_METHOD: VERDO_AUTH_PASSWORD,
            CONF_PORTAL_URL: "https://selvbetjening.verdo.dk/",
        },
        options={CONF_PORTAL_URL: "https://stale.verdo.dk/", CONF_SYNC_REMINDER: False},
    )
    flow._get_reconfigure_entry = MagicMock(return_value=v_entry)
    res = await flow.async_step_reconfigure_verdo(
        {CONF_VERDO_AUTH_METHOD: VERDO_AUTH_MITID, "mitid_username": "u1"}
    )
    assert res["type"] == "abort"
    flow.hass.config_entries.async_update_entry.assert_not_called()
    assert res["options"][CONF_SYNC_REMINDER] is True
    assert CONF_PORTAL_URL not in res["options"]

    # Watts On reconfigure discards client even when account mismatches
    w_entry = SimpleNamespace(
        entry_id="e-watts",
        title="Aalborg",
        unique_id="wattson:different",
        data={"utility": "Aalborg"},
        options={},
    )
    fake_client = MagicMock(user_id="other-user", refresh_token="rt")
    flow._get_reconfigure_entry = MagicMock(return_value=w_entry)
    flow.async_show_form = MagicMock(side_effect=lambda **kw: {"type": "form", **kw})
    with patch.object(
        flow,
        "_async_watts_login",
        AsyncMock(return_value=(fake_client, [], None, None)),
    ):
        w_res = await flow.async_step_reconfigure_wattson({"wattson_refresh_token": "rt"})
    assert w_res["errors"]["base"] == "wattson_wrong_account"
    fake_client.discard.assert_called_once()


@pytest.mark.asyncio
async def test_eforsyning_initial_and_reconfigure_clears_shadowed_portal_url() -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock, patch

    from kmd_easy_energy.const import (
        BACKEND_EFORSYNING,
        CONF_BACKEND,
        CONF_EF_PASSWORD,
        CONF_EF_SUPPLIER_ID,
        CONF_EF_USERNAME,
        CONF_LOCATION_NAME,
        CONF_PORTAL_URL,
    )

    supplier_uuid = "B30A6948-2461-4827-B8EB-5D93169CCB8B"
    flow = KMDEasyEnergyConfigFlow()
    flow.hass = MagicMock()
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    flow.async_create_entry = MagicMock(side_effect=lambda **kw: {"type": "create_entry", **kw})
    flow.async_show_form = MagicMock(side_effect=lambda **kw: {"type": "form", **kw})
    flow.async_update_reload_and_abort = MagicMock(
        side_effect=lambda e, **kw: {"type": "abort", **kw}
    )
    flow._selected_utility = {
        "id": "soroe-fjernvarme",
        "name": "Sorø Fjernvarme",
        "city": "Sorø",
        "portal_url": "https://eforsyning.dk/soroe/",
        "status": "confirmed",
        "backend": BACKEND_EFORSYNING,
        "eforsyning_supplier_id": supplier_uuid,
    }

    with patch(
        "kmd_easy_energy.config_flow.async_validate_eforsyning",
        AsyncMock(return_value=[{"InstallationNr": "101"}]),
    ):
        created = await flow.async_step_eforsyning(
            {
                CONF_EF_USERNAME: "123456",
                CONF_EF_PASSWORD: "secret-pin",
                CONF_LOCATION_NAME: "Sorø",
            }
        )
    assert created["type"] == "create_entry"
    assert created["data"][CONF_BACKEND] == BACKEND_EFORSYNING
    assert created["data"][CONF_EF_USERNAME] == "123456"
    assert created["data"][CONF_EF_SUPPLIER_ID] == supplier_uuid

    entry = SimpleNamespace(
        entry_id="e-ef",
        title="Sorø Fjernvarme",
        data=dict(created["data"]),
        options={CONF_PORTAL_URL: "https://stale.example.dk/", "auto_sync": True},
    )
    flow._get_reconfigure_entry = MagicMock(return_value=entry)
    with patch(
        "kmd_easy_energy.config_flow.async_validate_eforsyning",
        AsyncMock(return_value=[{"InstallationNr": "101"}]),
    ):
        reconf = await flow.async_step_reconfigure(
            {
                CONF_EF_USERNAME: "654321",
                CONF_EF_PASSWORD: "",
                CONF_EF_SUPPLIER_ID: supplier_uuid,
            }
        )
    assert reconf["type"] == "abort"
    assert reconf["data_updates"][CONF_EF_USERNAME] == "654321"
    assert reconf["data_updates"][CONF_EF_PASSWORD] == "secret-pin"
    assert reconf["options"] == {"auto_sync": True}


@pytest.mark.asyncio
async def test_kmd_portal_url_rejects_non_public_https_in_setup_and_reconfigure() -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from kmd_easy_energy.config_flow import _normalize_kmd_portal_url
    from kmd_easy_energy.const import CONF_PORTAL_URL, CONF_UTILITY_ID

    for bad_url in (
        "http://minvarme.kredslob.dk/",
        "file:///etc/passwd",
        "ftp://minvarme.kredslob.dk/",
        "https://localhost/",
        "https://127.0.0.1/",
        "https://172.16.0.1/",
        "https://homeassistant.local/",
        "https://",
        "",
    ):
        with pytest.raises(ValueError):
            _normalize_kmd_portal_url(bad_url)

    flow = KMDEasyEnergyConfigFlow()
    flow.hass = MagicMock()
    flow.hass.services.async_services.return_value = {"notify": {}}
    flow.hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *a: fn(*a))
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    flow.async_create_entry = MagicMock(side_effect=lambda **kw: {"type": "create_entry", **kw})
    flow.async_show_form = MagicMock(side_effect=lambda **kw: {"type": "form", **kw})
    flow.async_update_reload_and_abort = MagicMock(
        side_effect=lambda e, **kw: {"type": "abort", **kw}
    )

    await flow.async_step_user({CONF_UTILITY_ID: "kredslob"})
    for bad in ("http://minvarme.kredslob.dk/", "file:///etc/passwd", "https://127.0.0.1/"):
        res = await flow.async_step_auth({CONF_PORTAL_URL: bad})
        assert res["type"] == "form"
        assert res["errors"][CONF_PORTAL_URL] == "invalid_portal_url"

    entry = SimpleNamespace(
        entry_id="e1",
        title="Kredsløb",
        data={CONF_PORTAL_URL: "https://minvarme.kredslob.dk/"},
        options={},
    )
    flow._get_reconfigure_entry = MagicMock(return_value=entry)
    for bad in ("http://minvarme.kredslob.dk/", "https://localhost/", "https://10.0.0.1/"):
        res = await flow.async_step_reconfigure({CONF_PORTAL_URL: bad})
        assert res["type"] == "form"
        assert res["errors"][CONF_PORTAL_URL] == "invalid_portal_url"


@pytest.mark.asyncio
async def test_reconfigure_updates_unique_id_and_aborts_on_collision() -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock, patch

    from kmd_easy_energy.config_flow import (
        eforsyning_unique_id,
        verdo_unique_id,
        webtools_unique_id,
    )
    from kmd_easy_energy.const import (
        BACKEND_EFORSYNING,
        BACKEND_VERDO,
        BACKEND_WEBTOOLS,
        CONF_BACKEND,
        CONF_EF_PASSWORD,
        CONF_EF_SUPPLIER_ID,
        CONF_EF_USERNAME,
        CONF_PORTAL_URL,
        CONF_UTILITY_ID,
        CONF_VERDO_AUTH_METHOD,
        CONF_VERDO_PASSWORD,
        CONF_VERDO_USERNAME,
        CONF_WT_ITEM_ID,
        CONF_WT_PASSWORD,
        CONF_WT_USERNAME,
        DOMAIN,
        VERDO_AUTH_MITID,
        VERDO_AUTH_PASSWORD,
    )

    supplier_uuid = "B30A6948-2461-4827-B8EB-5D93169CCB8B"
    existing_entries: list[SimpleNamespace] = []
    flow = KMDEasyEnergyConfigFlow()
    flow.hass = MagicMock()
    flow.hass.services.async_services.return_value = {"notify": {}}
    flow.hass.config_entries.async_entries = MagicMock(
        side_effect=lambda d: existing_entries if d == DOMAIN else []
    )
    flow.async_update_reload_and_abort = MagicMock(
        side_effect=lambda e, **kw: {"type": "abort", "reason": "reconfigure_successful", **kw}
    )
    flow.async_abort = MagicMock(side_effect=lambda *, reason, **kw: {"type": "abort", "reason": reason})

    # 1. KMD custom portal URL change updates unique_id
    kmd_entry = SimpleNamespace(
        entry_id="e-kmd",
        title="Custom",
        unique_id="custom:old.example.dk",
        data={CONF_UTILITY_ID: "custom", CONF_PORTAL_URL: "https://old.example.dk/"},
        options={},
    )
    flow._get_reconfigure_entry = MagicMock(return_value=kmd_entry)
    kmd_res = await flow.async_step_reconfigure({CONF_PORTAL_URL: "https://new.example.dk/"})
    assert kmd_res["unique_id"] == "custom:new.example.dk"

    # 2. E|Forsyning updates unique_id and aborts on collision with another entry
    ef_entry = SimpleNamespace(
        entry_id="e-ef",
        title="Sorø",
        unique_id=eforsyning_unique_id(supplier_uuid, "111"),
        data={
            CONF_BACKEND: BACKEND_EFORSYNING,
            CONF_EF_USERNAME: "111",
            CONF_EF_PASSWORD: "pin",
            CONF_EF_SUPPLIER_ID: supplier_uuid,
        },
        options={},
    )
    flow._get_reconfigure_entry = MagicMock(return_value=ef_entry)
    with patch(
        "kmd_easy_energy.config_flow.async_validate_eforsyning",
        AsyncMock(return_value=[{"InstallationNr": "1"}]),
    ):
        ef_res = await flow.async_step_reconfigure_eforsyning(
            {CONF_EF_USERNAME: "222", CONF_EF_PASSWORD: "", CONF_EF_SUPPLIER_ID: supplier_uuid}
        )
    assert ef_res["unique_id"] == eforsyning_unique_id(supplier_uuid, "222")

    existing_entries.append(
        SimpleNamespace(entry_id="other-ef", unique_id=eforsyning_unique_id(supplier_uuid, "999"))
    )
    ef_dup = await flow.async_step_reconfigure_eforsyning(
        {CONF_EF_USERNAME: "999", CONF_EF_PASSWORD: "", CONF_EF_SUPPLIER_ID: supplier_uuid}
    )
    assert ef_dup == {"type": "abort", "reason": "already_configured"}

    # 3. Webtools updates unique_id and aborts on collision
    wt_entry = SimpleNamespace(
        entry_id="e-wt",
        title="FRB",
        unique_id=webtools_unique_id("https://a.example.dk/", "alice"),
        data={
            CONF_BACKEND: BACKEND_WEBTOOLS,
            CONF_PORTAL_URL: "https://a.example.dk/",
            CONF_WT_USERNAME: "alice",
            CONF_WT_PASSWORD: "pw",
            CONF_WT_ITEM_ID: "m1",
        },
        options={},
    )
    flow._get_reconfigure_entry = MagicMock(return_value=wt_entry)
    with patch(
        "kmd_easy_energy.config_flow.async_validate_webtools",
        AsyncMock(return_value=[{"id": "m1", "category": "EnergyKeyMeter"}]),
    ):
        wt_res = await flow.async_step_reconfigure_webtools(
            {CONF_WT_USERNAME: "bob", CONF_WT_PASSWORD: "", CONF_PORTAL_URL: "https://b.example.dk/"}
        )
    assert wt_res["unique_id"] == webtools_unique_id("https://b.example.dk/", "bob")

    existing_entries.append(
        SimpleNamespace(
            entry_id="other-wt",
            unique_id=webtools_unique_id("https://c.example.dk/", "carol"),
        )
    )
    wt_dup = await flow.async_step_reconfigure_webtools(
        {CONF_WT_USERNAME: "carol", CONF_WT_PASSWORD: "", CONF_PORTAL_URL: "https://c.example.dk/"}
    )
    assert wt_dup == {"type": "abort", "reason": "already_configured"}

    # 4. Verdo updates unique_id on email change, mode switch, and aborts on collision
    vd_entry = SimpleNamespace(
        entry_id="e-vd",
        title="Verdo",
        unique_id=verdo_unique_id("verdo-randers", "old@example.dk"),
        data={
            CONF_BACKEND: BACKEND_VERDO,
            CONF_UTILITY_ID: "verdo-randers",
            CONF_PORTAL_URL: "https://selvbetjening.verdo.dk/",
            CONF_VERDO_AUTH_METHOD: VERDO_AUTH_PASSWORD,
            CONF_VERDO_USERNAME: "old@example.dk",
            CONF_VERDO_PASSWORD: "pw",
        },
        options={},
    )
    flow._get_reconfigure_entry = MagicMock(return_value=vd_entry)
    with patch(
        "kmd_easy_energy.config_flow.async_validate_verdo_password",
        AsyncMock(return_value=[{"cid": "1", "contract": "2"}]),
    ):
        vd_pw = await flow.async_step_reconfigure_verdo(
            {
                CONF_VERDO_AUTH_METHOD: VERDO_AUTH_PASSWORD,
                CONF_VERDO_USERNAME: "new@example.dk",
                CONF_VERDO_PASSWORD: "",
            }
        )
    assert vd_pw["unique_id"] == verdo_unique_id("verdo-randers", "new@example.dk")

    vd_mitid = await flow.async_step_reconfigure_verdo(
        {CONF_VERDO_AUTH_METHOD: VERDO_AUTH_MITID, "mitid_username": "u1"}
    )
    assert vd_mitid["unique_id"] == "verdo-randers"

    existing_entries.append(
        SimpleNamespace(
            entry_id="other-vd",
            unique_id=verdo_unique_id("verdo-randers", "taken@example.dk"),
        )
    )
    vd_dup = await flow.async_step_reconfigure_verdo(
        {
            CONF_VERDO_AUTH_METHOD: VERDO_AUTH_PASSWORD,
            CONF_VERDO_USERNAME: "taken@example.dk",
            CONF_VERDO_PASSWORD: "",
        }
    )
    assert vd_dup == {"type": "abort", "reason": "already_configured"}


@pytest.mark.asyncio
async def test_options_flow_disable_motivation_skips_autopair() -> None:
    from types import SimpleNamespace
    from unittest.mock import patch

    from kmd_easy_energy.config_flow import KMDEasyEnergyOptionsFlow
    from kmd_easy_energy.const import (
        BACKEND_EFORSYNING,
        CONF_BACKEND,
        CONF_BONUS_TEMP,
        CONF_DISABLE_MOTIVATION,
        CONF_PENALTY_TEMP,
        CONF_UTILITY_ID,
    )

    flow = KMDEasyEnergyOptionsFlow()
    flow.hass = SimpleNamespace(
        states=SimpleNamespace(async_all=lambda _domain=None: []),
        config=SimpleNamespace(latitude=55.79, longitude=12.15),
    )
    entry = SimpleNamespace(
        entry_id="egedal-entry",
        data={CONF_BACKEND: BACKEND_EFORSYNING, CONF_UTILITY_ID: "egedal-fjernvarme"},
        options={},
    )
    with patch.object(KMDEasyEnergyOptionsFlow, "config_entry", new=property(lambda _self: entry)):
        res = await flow.async_step_init(
            {
                CONF_DISABLE_MOTIVATION: True,
                CONF_BONUS_TEMP: 50.0,
                CONF_PENALTY_TEMP: 0.0,
            }
        )
    assert res["type"] == "create_entry"
    assert res["data"][CONF_DISABLE_MOTIVATION] is True
    assert res["data"][CONF_BONUS_TEMP] == 50.0
    assert res["data"][CONF_PENALTY_TEMP] == 0.0
