"""Service permission and schema tests (admin vs. non-admin wall-tablet sync)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import voluptuous as vol
from homeassistant.core import Context, HassJobType, ServiceRegistry
from homeassistant.exceptions import Unauthorized

from kmd_easy_energy import _async_setup_services
from kmd_easy_energy.const import CONF_UTILITY_ID, DOMAIN


def _build_hass():
    entry = SimpleNamespace(
        entry_id="entry-1",
        data={CONF_UTILITY_ID: "kredslob"},
        options={},
    )
    coord = SimpleNamespace(
        uses_mitid=True,
        async_sync_with_token=AsyncMock(),
        async_start_sync=AsyncMock(),
        async_request_refresh=AsyncMock(),
        async_set_setup_state=AsyncMock(),
        async_start_mitid_sync=AsyncMock(),
    )

    users = {
        "admin-user": SimpleNamespace(id="admin-user", is_admin=True),
        "tablet-user": SimpleNamespace(id="tablet-user", is_admin=False),
    }

    async def fake_get_user(user_id: str):
        return users.get(user_id)

    async def fake_executor(func, *args):
        return func(*args)

    def fake_run_hass_job(hassjob, *args, background=False):
        if hassjob.job_type is HassJobType.Callback:
            hassjob.target(*args)
            return None
        return asyncio.ensure_future(hassjob.target(*args))

    def fake_update_entry(target_entry, *, data=None, options=None):
        if data is not None:
            target_entry.data = dict(data)
        if options is not None:
            target_entry.options = dict(options)

    hass = SimpleNamespace(
        data={DOMAIN: {entry.entry_id: coord}},
        auth=SimpleNamespace(async_get_user=fake_get_user),
        bus=SimpleNamespace(async_fire_internal=MagicMock()),
        config_entries=SimpleNamespace(
            async_entries=lambda domain: [entry] if domain == DOMAIN else [],
            async_update_entry=fake_update_entry,
        ),
        async_add_executor_job=fake_executor,
        async_run_hass_job=fake_run_hass_job,
        async_create_task_internal=lambda coro, *a, **kw: asyncio.ensure_future(coro),
        async_create_background_task=lambda coro, *a, **kw: asyncio.ensure_future(coro),
        verify_event_loop_thread=lambda *a, **kw: None,
    )
    hass.services = ServiceRegistry(hass)
    return hass, entry, coord


@pytest.mark.asyncio
async def test_admin_services_reject_non_admin_user() -> None:
    hass, _, coord = _build_hass()
    await _async_setup_services(hass)
    tablet_ctx = Context(user_id="tablet-user")

    for service_name, payload in (
        ("configure_utility", {"entry_id": "entry-1", "price_dkk_per_kwh": 0.85}),
        ("reset_setup", {"entry_id": "entry-1"}),
        ("update_token", {"entry_id": "entry-1", "access_token": "tok-123"}),
        ("start_mitid_sync", {"entry_id": "entry-1", "mitid_username": "user1"}),
    ):
        with pytest.raises(Unauthorized):
            await hass.services.async_call(
                DOMAIN, service_name, payload, blocking=True, context=tablet_ctx
            )

    coord.async_set_setup_state.assert_not_awaited()
    coord.async_sync_with_token.assert_not_awaited()
    coord.async_start_mitid_sync.assert_not_awaited()


@pytest.mark.asyncio
async def test_admin_services_succeed_for_admin_user() -> None:
    hass, entry, coord = _build_hass()
    await _async_setup_services(hass)
    admin_ctx = Context(user_id="admin-user")

    await hass.services.async_call(
        DOMAIN,
        "configure_utility",
        {
            "entry_id": "entry-1",
            "utility_id": "kredslob",
            "portal_url": "https://minvarme.kredslob.dk/",
            "price_dkk_per_kwh": 0.79,
            "bonus_temp": 30,
            "penalty_temp": 40,
            "fixed_fee_dkk_per_m2_year": 33.75,
            "heated_area_m2": 162,
            "fixed_fee_dkk_per_year": 787.5,
            "aconto_dkk_per_year": 12500,
            "mitid_username": "admin-mitid",
            "notify_service": "mobile_app_phone",
            "complete_setup": True,
            "start_sync": False,
        },
        blocking=True,
        context=admin_ctx,
    )
    assert entry.options["price_dkk_per_kwh"] == 0.79
    assert entry.options["heated_area_m2"] == 162.0
    assert entry.options["aconto_dkk_per_year"] == 12500.0
    coord.async_set_setup_state.assert_awaited_once()

    await hass.services.async_call(
        DOMAIN,
        "reset_setup",
        {"entry_id": "entry-1"},
        blocking=True,
        context=admin_ctx,
    )
    assert coord.async_set_setup_state.await_count == 2

    await hass.services.async_call(
        DOMAIN,
        "update_token",
        {"entry_id": "entry-1", "access_token": "tok-abc"},
        blocking=True,
        context=admin_ctx,
    )
    coord.async_sync_with_token.assert_awaited_once_with("tok-abc", None, None)

    await hass.services.async_call(
        DOMAIN,
        "start_mitid_sync",
        {"utility_id": "kredslob", "mitid_username": "u2", "notify_service": ""},
        blocking=True,
        context=admin_ctx,
    )
    coord.async_start_mitid_sync.assert_awaited_once_with(
        mitid_username="u2", notify_service=""
    )


@pytest.mark.asyncio
async def test_non_admin_wall_tablet_can_sync_and_refresh_only() -> None:
    hass, _, coord = _build_hass()
    await _async_setup_services(hass)
    tablet_ctx = Context(user_id="tablet-user")

    await hass.services.async_call(
        DOMAIN, "sync", {"entry_id": "entry-1"}, blocking=True, context=tablet_ctx
    )
    await hass.services.async_call(
        DOMAIN, "sync", {"utility_id": "kredslob"}, blocking=True, context=tablet_ctx
    )
    assert coord.async_start_sync.await_count == 2

    await hass.services.async_call(
        DOMAIN, "refresh", {"entry_id": "entry-1"}, blocking=True, context=tablet_ctx
    )
    coord.async_request_refresh.assert_awaited_once()

    for forbidden_field in ("mitid_username", "notify_service"):
        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN,
                "sync",
                {"entry_id": "entry-1", forbidden_field: "spoof"},
                blocking=True,
                context=tablet_ctx,
            )


@pytest.mark.asyncio
async def test_services_raise_validation_error_for_unloaded_or_missing_entry() -> None:
    from homeassistant.exceptions import ServiceValidationError

    hass, entry, _ = _build_hass()
    # Entry exists in config_entries, but is unloaded (not in hass.data or runtime_data)
    hass.data[DOMAIN] = {}
    await _async_setup_services(hass)
    admin_ctx = Context(user_id="admin-user")
    tablet_ctx = Context(user_id="tablet-user")

    for svc, data, ctx in (
        ("update_token", {"entry_id": "entry-1", "access_token": "tok"}, admin_ctx),
        ("configure_utility", {"entry_id": "entry-1", "location_name": "X"}, admin_ctx),
        ("reset_setup", {"entry_id": "entry-1"}, admin_ctx),
        ("start_mitid_sync", {"entry_id": "entry-1"}, admin_ctx),
        ("sync", {"entry_id": "entry-1"}, tablet_ctx),
        ("refresh", {"entry_id": "entry-1"}, tablet_ctx),
        ("sync", {"entry_id": "does-not-exist"}, tablet_ctx),
    ):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(DOMAIN, svc, data, blocking=True, context=ctx)


def test_services_yaml_uses_config_entry_and_password_selectors() -> None:
    from pathlib import Path
    import yaml

    path = (
        Path(__file__).resolve().parents[1]
        / "custom_components"
        / "kmd_easy_energy"
        / "services.yaml"
    )
    svc_cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert svc_cfg["update_token"]["fields"]["access_token"]["selector"] == {
        "text": {"type": "password"}
    }
    for name in ("update_token", "refresh", "configure_utility", "reset_setup", "start_mitid_sync", "sync"):
        assert svc_cfg[name]["fields"]["entry_id"]["selector"] == {
            "config_entry": {"integration": DOMAIN}
        }


@pytest.mark.asyncio
async def test_websocket_commands_security_and_dashboard_payload() -> None:
    from kmd_easy_energy import (
        ws_configure_utility,
        ws_dashboard_get,
        ws_subscribe_mitid_challenge,
        ws_update_token,
    )
    from kmd_easy_energy.const import (
        WS_TYPE_CONFIGURE_UTILITY,
        WS_TYPE_DASHBOARD_GET,
        WS_TYPE_MITID_SUBSCRIBE,
        WS_TYPE_UPDATE_TOKEN,
    )

    # 1. ws_subscribe_mitid_challenge requires non-empty entry_id in schema, non-admin accessible
    assert not getattr(ws_subscribe_mitid_challenge, "_ws_require_admin", False)
    sub_schema = getattr(ws_subscribe_mitid_challenge, "_ws_schema")
    with pytest.raises(vol.Invalid):
        sub_schema({"id": 1, "type": WS_TYPE_MITID_SUBSCRIBE})
    with pytest.raises(vol.Invalid):
        sub_schema({"id": 1, "type": WS_TYPE_MITID_SUBSCRIBE, "entry_id": ""})
    assert sub_schema({"id": 1, "type": WS_TYPE_MITID_SUBSCRIBE, "entry_id": "entry-1"})["entry_id"] == "entry-1"

    # 2. ws_update_token and ws_configure_utility reject non-admin users with Unauthorized
    hass, entry, coord = _build_hass()
    coord.dashboard_payload = MagicMock(return_value={"entry_id": "entry-1", "annual": {"2026": 500}})
    tablet_conn = MagicMock()
    tablet_conn.user = SimpleNamespace(is_admin=False)
    with pytest.raises(Unauthorized):
        ws_update_token(
            hass,
            tablet_conn,
            {"id": 8, "type": WS_TYPE_UPDATE_TOKEN, "entry_id": "entry-1", "access_token": "jwt"},
        )
    with pytest.raises(Unauthorized):
        ws_configure_utility(
            hass,
            tablet_conn,
            {"id": 9, "type": WS_TYPE_CONFIGURE_UTILITY, "entry_id": "entry-1", "location_name": "X"},
        )
    # Non-admin wall tablet CAN read dashboard payload via ws_dashboard_get
    ws_dashboard_get(
        hass,
        tablet_conn,
        {"id": 9, "type": WS_TYPE_DASHBOARD_GET, "entry_id": "entry-1"},
    )
    tablet_conn.send_result.assert_called_with(9, {"entry_id": "entry-1", "annual": {"2026": 500}})

    conn = MagicMock()
    conn.user = SimpleNamespace(is_admin=True)

    # Execute ws_update_token (wrapped by @require_admin + @async_response)
    ws_update_token(
        hass,
        conn,
        {"id": 10, "type": WS_TYPE_UPDATE_TOKEN, "entry_id": "entry-1", "access_token": "jwt-tok"},
    )
    await asyncio.sleep(0)
    coord.async_sync_with_token.assert_awaited_once_with("jwt-tok", None, None)
    conn.send_result.assert_called_with(10, {"ok": True, "entry_id": "entry-1"})

    # Execute ws_configure_utility
    ws_configure_utility(
        hass,
        conn,
        {
            "id": 11,
            "type": WS_TYPE_CONFIGURE_UTILITY,
            "entry_id": "entry-1",
            "location_name": "Aarhus",
            "price_dkk_per_kwh": 0.92,
            "complete_setup": True,
        },
    )
    await asyncio.sleep(0)
    assert entry.options["price_dkk_per_kwh"] == 0.92
    coord.async_set_setup_state.assert_awaited_once()
    conn.send_result.assert_called_with(11, {"ok": True, "entry_id": "entry-1"})

    # Execute ws_dashboard_get (valid + missing entry)
    ws_dashboard_get(
        hass,
        conn,
        {"id": 12, "type": WS_TYPE_DASHBOARD_GET, "entry_id": "entry-1"},
    )
    conn.send_result.assert_called_with(12, {"entry_id": "entry-1", "annual": {"2026": 500}})

    ws_dashboard_get(
        hass,
        conn,
        {"id": 13, "type": WS_TYPE_DASHBOARD_GET, "entry_id": "missing-id"},
    )
    assert conn.send_error.call_args.args[:2] == (13, "not_found")


@pytest.mark.asyncio
async def test_configure_utility_service_and_ws_reject_unsafe_portal_urls() -> None:
    from homeassistant.exceptions import ServiceValidationError

    from kmd_easy_energy import ws_configure_utility
    from kmd_easy_energy.const import WS_TYPE_CONFIGURE_UTILITY

    hass, entry, coord = _build_hass()
    await _async_setup_services(hass)
    admin_ctx = Context(user_id="admin-user")

    for bad_url in (
        "http://minvarme.kredslob.dk/",
        "file:///etc/passwd",
        "ftp://example.dk/",
        "https://localhost/",
        "https://10.0.0.1/",
        "https://homeassistant.local/",
    ):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                "configure_utility",
                {"entry_id": "entry-1", "portal_url": bad_url},
                blocking=True,
                context=admin_ctx,
            )

        conn = MagicMock()
        conn.user = SimpleNamespace(is_admin=True)
        ws_configure_utility(
            hass,
            conn,
            {
                "id": 99,
                "type": WS_TYPE_CONFIGURE_UTILITY,
                "entry_id": "entry-1",
                "portal_url": bad_url,
            },
        )
        await asyncio.sleep(0)
        conn.send_error.assert_called_once()
        assert conn.send_error.call_args.args[1] == "invalid_format"

    # Valid public HTTPS (and schemeless domain) succeeds
    await hass.services.async_call(
        DOMAIN,
        "configure_utility",
        {"entry_id": "entry-1", "portal_url": "minvarme.kredslob.dk"},
        blocking=True,
        context=admin_ctx,
    )
    meta_updates = coord.async_set_setup_state.await_args.kwargs["meta_updates"]
    assert meta_updates["portal_url"] == "https://minvarme.kredslob.dk"


@pytest.mark.asyncio
async def test_configure_utility_penalty_autopairs_when_option_cleared_to_zero() -> None:
    from kmd_easy_energy.const import CONF_BONUS_TEMP, CONF_PENALTY_TEMP

    hass, entry, _ = _build_hass()
    entry.data[CONF_PENALTY_TEMP] = 40.0
    entry.options[CONF_PENALTY_TEMP] = 0.0
    await _async_setup_services(hass)
    admin_ctx = Context(user_id="admin-user")

    await hass.services.async_call(
        DOMAIN,
        "configure_utility",
        {"entry_id": "entry-1", CONF_BONUS_TEMP: 32.0},
        blocking=True,
        context=admin_ctx,
    )
    assert entry.options[CONF_BONUS_TEMP] == 32.0
    assert entry.options[CONF_PENALTY_TEMP] == 32.0


@pytest.mark.asyncio
async def test_update_token_error_drops_raw_cause() -> None:
    from homeassistant.exceptions import HomeAssistantError

    hass, _, coord = _build_hass()
    secret = "raw-jwt-secret-987654"
    coord.async_sync_with_token = AsyncMock(side_effect=RuntimeError(f"boom ?access_token={secret}"))
    await _async_setup_services(hass)
    admin_ctx = Context(user_id="admin-user")

    with pytest.raises(HomeAssistantError) as exc_info:
        await hass.services.async_call(
            DOMAIN,
            "update_token",
            {"entry_id": "entry-1", "access_token": "tok-abc"},
            blocking=True,
            context=admin_ctx,
        )
    assert exc_info.value.__cause__ is None
    assert secret not in str(exc_info.value)


@pytest.mark.asyncio
async def test_configure_utility_disable_motivation_persists_and_skips_autopair() -> None:
    from kmd_easy_energy.const import CONF_BONUS_TEMP, CONF_DISABLE_MOTIVATION, CONF_PENALTY_TEMP

    hass, entry, _ = _build_hass()
    await _async_setup_services(hass)
    admin_ctx = Context(user_id="admin-user")

    await hass.services.async_call(
        DOMAIN,
        "configure_utility",
        {
            "entry_id": "entry-1",
            CONF_DISABLE_MOTIVATION: True,
            CONF_BONUS_TEMP: 50.0,
        },
        blocking=True,
        context=admin_ctx,
    )
    assert entry.options[CONF_DISABLE_MOTIVATION] is True
    assert entry.options[CONF_BONUS_TEMP] == 50.0
    assert CONF_PENALTY_TEMP not in entry.options

    await hass.services.async_call(
        DOMAIN,
        "configure_utility",
        {
            "entry_id": "entry-1",
            CONF_DISABLE_MOTIVATION: False,
        },
        blocking=True,
        context=admin_ctx,
    )
    assert entry.options[CONF_DISABLE_MOTIVATION] is False
