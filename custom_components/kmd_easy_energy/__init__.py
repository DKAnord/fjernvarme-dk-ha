"""KMD Easy Energy integration."""

from __future__ import annotations

import logging
from typing import Any, TypeAlias

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.service import async_register_admin_service

from .capabilities import CAP_SETTLEMENT
from .const import (
    BACKEND_KMD,
    CONF_ACCESS_TOKEN,
    CONF_ACONTO_DKK_PER_YEAR,
    CONF_BONUS_TEMP,
    CONF_DISABLE_MOTIVATION,
    CONF_FIXED_FEE_DKK_PER_M2_YEAR,
    CONF_FIXED_FEE_DKK_PER_YEAR,
    CONF_FORWARD_TEMP,
    CONF_HEATED_AREA_M2,
    CONF_LOCATION_NAME,
    CONF_MITID_USERNAME,
    CONF_MOTIVATION_DKK_PER_KWH_PER_K,
    CONF_MOTIVATION_PCT_PER_K,
    CONF_NOTIFY_SERVICE,
    CONF_PENALTY_TEMP,
    CONF_PORTAL_URL,
    CONF_PRICE_DKK_PER_KWH,
    CONF_UTILITY,
    CONF_UTILITY_ID,
    CONF_UTILITY_LATITUDE,
    CONF_UTILITY_LONGITUDE,
    CONF_UTILITY_STATUS,
    DOMAIN,
    SIGNAL_MITID_CHALLENGE,
    WS_TYPE_CONFIGURE_UTILITY,
    WS_TYPE_DASHBOARD_GET,
    WS_TYPE_MITID_SUBSCRIBE,
    WS_TYPE_UPDATE_TOKEN,
)
from .coordinator import KMDEasyEnergyCoordinator
from .frontend_card import (
    async_ensure_lovelace_card_resource,
    async_register_frontend_card_static_path,
    async_remove_lovelace_card_resource,
    integration_version,
)
from .mitid_runner import sanitize_error_message
from .outdoor_temp import migrate_location
from .util import (
    delete_legacy_www_cache,
    legacy_www_cache_paths,
    store_for,
    unique_id_for,
    validate_public_https_url,
)
from .utilities_catalog import (
    DEFAULT_PORTAL_URL,
    async_load_utilities,
    find_utility_meta as _find_utility_meta,
    resolve_portal_url as _resolve_portal_url,
)

_LOGGER = logging.getLogger(__name__)
PLATFORMS = ["sensor", "button", "binary_sensor"]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

KMDEasyEnergyConfigEntry: TypeAlias = ConfigEntry[KMDEasyEnergyCoordinator]

_TARIFF_OPTION_KEYS = (
    CONF_BONUS_TEMP,
    CONF_FORWARD_TEMP,
    CONF_PENALTY_TEMP,
    CONF_PRICE_DKK_PER_KWH,
    CONF_MOTIVATION_PCT_PER_K,
    CONF_MOTIVATION_DKK_PER_KWH_PER_K,
    CONF_FIXED_FEE_DKK_PER_M2_YEAR,
    CONF_HEATED_AREA_M2,
    CONF_FIXED_FEE_DKK_PER_YEAR,
    CONF_ACONTO_DKK_PER_YEAR,
)

_CONFIGURE_FIELDS: dict[Any, Any] = {
    vol.Optional("utility_id"): cv.string,
    vol.Optional("portal_url"): cv.string,
    vol.Optional("location_name"): cv.string,
    vol.Optional("mitid_username"): cv.string,
    vol.Optional("notify_service"): cv.string,
    vol.Optional(CONF_BONUS_TEMP): vol.Coerce(float),
    vol.Optional(CONF_PENALTY_TEMP): vol.Coerce(float),
    vol.Optional(CONF_DISABLE_MOTIVATION): cv.boolean,
    vol.Optional(CONF_FORWARD_TEMP): vol.Coerce(float),
    vol.Optional(CONF_PRICE_DKK_PER_KWH): vol.Coerce(float),
    vol.Optional(CONF_MOTIVATION_PCT_PER_K): vol.Coerce(float),
    vol.Optional(CONF_MOTIVATION_DKK_PER_KWH_PER_K): vol.Coerce(float),
    vol.Optional(CONF_FIXED_FEE_DKK_PER_M2_YEAR): vol.Coerce(float),
    vol.Optional(CONF_HEATED_AREA_M2): vol.Coerce(float),
    vol.Optional(CONF_FIXED_FEE_DKK_PER_YEAR): vol.Coerce(float),
    vol.Optional(CONF_ACONTO_DKK_PER_YEAR): vol.Coerce(float),
    vol.Optional("start_sync"): cv.boolean,
    vol.Optional("complete_setup"): cv.boolean,
}

SERVICE_UPDATE_TOKEN_SCHEMA = vol.Schema(
    {
        vol.Required("access_token"): cv.string,
        vol.Optional("customer_id"): cv.string,
        vol.Optional("customer_number"): cv.string,
        vol.Optional("entry_id"): cv.string,
    }
)
SERVICE_REFRESH_SCHEMA = vol.Schema(
    {
        vol.Optional("entry_id"): cv.string,
    }
)
SERVICE_RESET_SETUP_SCHEMA = vol.Schema(
    {
        vol.Optional("entry_id"): cv.string,
    }
)
SERVICE_SYNC_SCHEMA = vol.Schema(
    {
        vol.Optional("entry_id"): cv.string,
        vol.Optional("utility_id"): cv.string,
    }
)
SERVICE_START_MITID_SYNC_SCHEMA = vol.Schema(
    {
        vol.Optional("entry_id"): cv.string,
        vol.Optional("utility_id"): cv.string,
        vol.Optional("mitid_username"): cv.string,
        vol.Optional("notify_service"): cv.string,
    }
)
SERVICE_CONFIGURE_UTILITY_SCHEMA = vol.Schema(
    {
        vol.Optional("entry_id"): cv.string,
        **_CONFIGURE_FIELDS,
    }
)


def _needs_eforsyning_billing_backfill(coord: Any) -> bool:
    """Return True if an E|Forsyning coordinator has pre-v1.5 cache lacking billing."""
    if getattr(coord, "is_eforsyning", False) is not True:
        return False
    checker = getattr(coord, "needs_eforsyning_billing_backfill", None)
    return bool(checker()) if callable(checker) else False


def _coordinator_for_entry(
    hass: HomeAssistant, entry: ConfigEntry | None
) -> KMDEasyEnergyCoordinator | None:
    """Return the loaded coordinator from ``entry.runtime_data`` or ``hass.data`` mirror."""
    if entry is None:
        return None
    runtime_data = getattr(entry, "runtime_data", None)
    if runtime_data is not None:
        return runtime_data
    domain_data = hass.data.get(DOMAIN)
    if isinstance(domain_data, dict):
        return domain_data.get(entry.entry_id)
    return None


def _all_loaded_coordinators(hass: HomeAssistant) -> dict[str, KMDEasyEnergyCoordinator]:
    """Return mapping of ``entry_id -> coordinator`` for all loaded entries."""
    coords: dict[str, KMDEasyEnergyCoordinator] = {}
    config_entries = getattr(hass, "config_entries", None)
    if config_entries is not None:
        loaded_fn = getattr(config_entries, "async_loaded_entries", None)
        entries = loaded_fn(DOMAIN) if callable(loaded_fn) else config_entries.async_entries(DOMAIN)
        for entry in entries:
            coord = _coordinator_for_entry(hass, entry)
            if coord is not None:
                coords[entry.entry_id] = coord
    domain_data = hass.data.get(DOMAIN)
    if isinstance(domain_data, dict):
        for eid, coord in domain_data.items():
            if coord is not None and eid not in coords:
                coords[eid] = coord
    return coords


def _resolve_entry_and_coordinator(
    hass: HomeAssistant,
    entry_id: str | None,
    utility_id: str | None = None,
) -> tuple[ConfigEntry, KMDEasyEnergyCoordinator]:
    """Pick a loaded config entry and its coordinator, or raise ServiceValidationError."""
    entries = list(hass.config_entries.async_entries(DOMAIN))
    picked: ConfigEntry | None = None
    if entry_id:
        picked = next((e for e in entries if e.entry_id == entry_id), None)
        if picked is None:
            raise ServiceValidationError(
                f"Config entry '{entry_id}' was not found",
                translation_domain=DOMAIN,
                translation_key="entry_not_found",
                translation_placeholders={"entry_id": str(entry_id)},
            )
    elif utility_id:
        want = str(utility_id).strip().lower()
        # Prefer a loaded entry matching utility_id.
        matches = [
            e
            for e in entries
            if str(e.data.get(CONF_UTILITY_ID, "")).strip().lower() == want
        ]
        picked = next(
            (e for e in matches if _coordinator_for_entry(hass, e) is not None),
            matches[0] if matches else None,
        )
        if picked is None:
            raise ServiceValidationError(
                f"No config entry found for utility '{utility_id}'",
                translation_domain=DOMAIN,
                translation_key="utility_not_found",
                translation_placeholders={"utility_id": str(utility_id)},
            )
    else:
        picked = next(
            (e for e in entries if _coordinator_for_entry(hass, e) is not None),
            entries[0] if entries else None,
        )
        if picked is None:
            raise ServiceValidationError(
                "No Dansk Fjernvarme config entry is configured",
                translation_domain=DOMAIN,
                translation_key="no_loaded_entry",
            )

    coord = _coordinator_for_entry(hass, picked)
    if coord is None:
        raise ServiceValidationError(
            f"Config entry '{picked.entry_id}' is not loaded",
            translation_domain=DOMAIN,
            translation_key="entry_not_loaded",
            translation_placeholders={"entry_id": str(picked.entry_id)},
        )
    return picked, coord


async def _async_apply_configure_utility(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coord: KMDEasyEnergyCoordinator,
    payload: dict[str, Any],
) -> None:
    """Shared implementation for both configure_utility service and admin WS command."""
    updates: dict[str, Any] = {}
    if getattr(coord, "backend", BACKEND_KMD) == BACKEND_KMD:
        utility_id = str(
            payload.get("utility_id") or entry.data.get(CONF_UTILITY_ID, "kredslob")
        ).strip()
        utilities = await async_load_utilities(hass)
        meta = _find_utility_meta(utility_id, utilities=utilities)
        updates[CONF_UTILITY_ID] = utility_id
        if meta:
            updates[CONF_UTILITY] = meta.get("name", utility_id)
            updates[CONF_UTILITY_STATUS] = meta.get("status", "pending_test")
            updates[CONF_PORTAL_URL] = meta.get("portal_url", DEFAULT_PORTAL_URL)
            if meta.get("city"):
                updates[CONF_LOCATION_NAME] = meta["city"]
            if meta.get("latitude") is not None:
                updates[CONF_UTILITY_LATITUDE] = meta["latitude"]
                updates[CONF_UTILITY_LONGITUDE] = meta["longitude"]
        if payload.get("portal_url"):
            raw_portal_url = str(payload["portal_url"]).strip()
            if "://" not in raw_portal_url and "." in raw_portal_url:
                raw_portal_url = f"https://{raw_portal_url.lstrip('/')}"
            validated_url = validate_public_https_url(raw_portal_url)
            if not validated_url:
                raise ServiceValidationError(
                    "Portal URL must be a valid public HTTPS address",
                    translation_domain=DOMAIN,
                    translation_key="invalid_portal_url",
                )
            updates[CONF_PORTAL_URL] = validated_url

    if payload.get("location_name") is not None:
        updates[CONF_LOCATION_NAME] = str(payload["location_name"]).strip()

    mitid_user = payload.get("mitid_username")
    if coord.uses_mitid and mitid_user:
        updates[CONF_MITID_USERNAME] = str(mitid_user).strip()
    notify_svc = payload.get("notify_service")
    if coord.uses_mitid and notify_svc is not None:
        updates[CONF_NOTIFY_SERVICE] = str(notify_svc).strip()

    tariff_updates: dict[str, Any] = {}
    for key in _TARIFF_OPTION_KEYS:
        if payload.get(key) is not None:
            tariff_updates[key] = float(payload[key])
    if payload.get(CONF_DISABLE_MOTIVATION) is not None:
        tariff_updates[CONF_DISABLE_MOTIVATION] = bool(payload[CONF_DISABLE_MOTIVATION])
    cur_penalty = entry.options.get(CONF_PENALTY_TEMP)
    if cur_penalty is None:
        cur_penalty = entry.data.get(CONF_PENALTY_TEMP)
    effective_disable_motiv = (
        tariff_updates[CONF_DISABLE_MOTIVATION]
        if CONF_DISABLE_MOTIVATION in tariff_updates
        else bool(entry.options.get(CONF_DISABLE_MOTIVATION, entry.data.get(CONF_DISABLE_MOTIVATION, False)))
    )
    if (
        not effective_disable_motiv
        and CONF_BONUS_TEMP in tariff_updates
        and tariff_updates[CONF_BONUS_TEMP] > 0
        and (
            (CONF_PENALTY_TEMP in tariff_updates and tariff_updates[CONF_PENALTY_TEMP] <= 0)
            or (CONF_PENALTY_TEMP not in tariff_updates and not cur_penalty)
        )
    ):
        tariff_updates[CONF_PENALTY_TEMP] = tariff_updates[CONF_BONUS_TEMP]

    if tariff_updates:
        cleaned_data = {k: v for k, v in entry.data.items() if k not in tariff_updates}
        new_opts = {
            k: v
            for k, v in entry.options.items()
            if k not in (CONF_PORTAL_URL,)
            and not (k in updates and k in (CONF_LOCATION_NAME, CONF_MITID_USERNAME, CONF_NOTIFY_SERVICE))
        }
        new_opts.update(tariff_updates)
        silent_update = getattr(coord, "_async_update_entry_silently", None)
        if callable(silent_update):
            silent_update(data=cleaned_data, options=new_opts)
        else:
            hass.config_entries.async_update_entry(entry, data=cleaned_data, options=new_opts)

    complete_setup = bool(payload.get("complete_setup", False))
    await coord.async_set_setup_state(complete_setup, meta_updates=updates or None)

    if coord.uses_mitid and payload.get("start_sync", False):
        await coord.async_start_mitid_sync(
            mitid_username=str(mitid_user).strip() if mitid_user else None,
            notify_service=str(notify_svc).strip() if notify_svc is not None else None,
        )
    elif _needs_eforsyning_billing_backfill(coord):
        await coord.async_start_sync(automatic=True)


async def _async_setup_services(hass: HomeAssistant) -> None:
    """Register domain services once."""

    async def handle_update_token(call: ServiceCall) -> None:
        _, coord = _resolve_entry_and_coordinator(hass, call.data.get("entry_id"))
        try:
            await coord.async_sync_with_token(
                call.data["access_token"],
                call.data.get("customer_id"),
                call.data.get("customer_number"),
            )
        except Exception as err:  # noqa: BLE001
            detail = sanitize_error_message(err)
            raise HomeAssistantError(
                f"Synkronisering fejlede: {detail}",
                translation_domain=DOMAIN,
                translation_key="sync_failed",
                translation_placeholders={"error": detail},
            ) from None

    async def handle_sync(call: ServiceCall) -> None:
        """Backend-independent sync (MitID for KMD, login for E|Forsyning)."""
        _, coord = _resolve_entry_and_coordinator(
            hass, call.data.get("entry_id"), call.data.get("utility_id")
        )
        await coord.async_start_sync()

    async def handle_refresh(call: ServiceCall) -> None:
        entry_id = call.data.get("entry_id")
        if entry_id:
            _, coord = _resolve_entry_and_coordinator(hass, entry_id)
            await coord.async_request_refresh()
            return
        coords = _all_loaded_coordinators(hass)
        if not coords:
            raise ServiceValidationError(
                "No loaded Dansk Fjernvarme config entry found",
                translation_domain=DOMAIN,
                translation_key="no_loaded_entry",
            )
        for coord in coords.values():
            await coord.async_request_refresh()

    async def handle_configure_utility(call: ServiceCall) -> None:
        entry, coord = _resolve_entry_and_coordinator(hass, call.data.get("entry_id"))
        await _async_apply_configure_utility(hass, entry, coord, dict(call.data))

    async def handle_reset_setup(call: ServiceCall) -> None:
        _, coord = _resolve_entry_and_coordinator(hass, call.data.get("entry_id"))
        await coord.async_set_setup_state(False)

    async def handle_start_mitid_sync(call: ServiceCall) -> None:
        _, coord = _resolve_entry_and_coordinator(
            hass, call.data.get("entry_id"), call.data.get("utility_id")
        )
        await coord.async_start_mitid_sync(
            mitid_username=(
                str(call.data["mitid_username"]).strip()
                if call.data.get("mitid_username")
                else None
            ),
            notify_service=(
                str(call.data["notify_service"]).strip()
                if call.data.get("notify_service") is not None
                else None
            ),
        )

    for svc_name, handler, schema in (
        ("update_token", handle_update_token, SERVICE_UPDATE_TOKEN_SCHEMA),
        ("configure_utility", handle_configure_utility, SERVICE_CONFIGURE_UTILITY_SCHEMA),
        ("reset_setup", handle_reset_setup, SERVICE_RESET_SETUP_SCHEMA),
        ("start_mitid_sync", handle_start_mitid_sync, SERVICE_START_MITID_SYNC_SCHEMA),
    ):
        if not hass.services.has_service(DOMAIN, svc_name):
            async_register_admin_service(hass, DOMAIN, svc_name, handler, schema=schema)

    for svc_name, handler, schema in (
        ("refresh", handle_refresh, SERVICE_REFRESH_SCHEMA),
        ("sync", handle_sync, SERVICE_SYNC_SCHEMA),
    ):
        if not hass.services.has_service(DOMAIN, svc_name):
            hass.services.async_register(DOMAIN, svc_name, handler, schema=schema)


_WS_REGISTERED = f"{DOMAIN}_ws_registered"
# Sync states where a live challenge (or its status) is worth replaying to a
# card that subscribes mid-flow, e.g. a wall tablet that opens the dashboard
# after the sync was started from another device.
_ACTIVE_SYNC_STATES = {"starting", "waiting_app", "otp_ready", "qr_ready", "verified", "fetching_data"}


@websocket_api.websocket_command(
    {
        vol.Required("type"): WS_TYPE_MITID_SUBSCRIBE,
        vol.Required("entry_id"): vol.All(cv.string, vol.Length(min=1)),
    }
)
@callback
def ws_subscribe_mitid_challenge(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Stream the live MitID challenge (OTP / QR frames) for a specific entry.

    Requires ``entry_id`` in the WebSocket schema (eliminating cross-entry
    challenge broadcasts) while preserving non-admin wall-tablet access.
    """
    want = msg.get("entry_id")

    @callback
    def forward(payload: dict[str, Any]) -> None:
        if want and payload.get("entry_id") != want:
            return
        connection.send_message(websocket_api.event_message(msg["id"], payload))

    connection.subscriptions[msg["id"]] = async_dispatcher_connect(
        hass, SIGNAL_MITID_CHALLENGE, forward
    )
    connection.send_result(msg["id"])

    coords = _all_loaded_coordinators(hass)
    if want:
        coord = coords.get(want)
        if coord is not None and getattr(coord, "sync_state", "idle") in _ACTIVE_SYNC_STATES:
            forward(coord.mitid_challenge_payload())
    else:
        for coord in list(coords.values()):
            if getattr(coord, "sync_state", "idle") in _ACTIVE_SYNC_STATES:
                forward(coord.mitid_challenge_payload())


@websocket_api.websocket_command(
    {
        vol.Required("type"): WS_TYPE_UPDATE_TOKEN,
        vol.Required("entry_id"): vol.All(cv.string, vol.Length(min=1)),
        vol.Required("access_token"): vol.All(cv.string, vol.Length(min=1)),
        vol.Optional("customer_id"): cv.string,
        vol.Optional("customer_number"): cv.string,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_update_token(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Admin-only WebSocket one-shot token sync (never hits HA event bus / recorder)."""
    try:
        entry, coord = _resolve_entry_and_coordinator(hass, msg["entry_id"])
    except ServiceValidationError as err:
        connection.send_error(msg["id"], "not_found", str(err))
        return
    try:
        await coord.async_sync_with_token(
            msg["access_token"],
            msg.get("customer_id"),
            msg.get("customer_number"),
        )
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "sync_failed", sanitize_error_message(err))
        return
    connection.send_result(msg["id"], {"ok": True, "entry_id": entry.entry_id})


@websocket_api.websocket_command(
    {
        vol.Required("type"): WS_TYPE_CONFIGURE_UTILITY,
        vol.Required("entry_id"): vol.All(cv.string, vol.Length(min=1)),
        **_CONFIGURE_FIELDS,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_configure_utility(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Admin-only WebSocket utility configuration (keeps MitID ID off event bus/recorder)."""
    try:
        entry, coord = _resolve_entry_and_coordinator(hass, msg["entry_id"])
    except ServiceValidationError as err:
        connection.send_error(msg["id"], "not_found", str(err))
        return
    try:
        await _async_apply_configure_utility(hass, entry, coord, msg)
    except ServiceValidationError as err:
        connection.send_error(msg["id"], "invalid_format", str(err))
        return
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "configure_failed", sanitize_error_message(err))
        return
    connection.send_result(msg["id"], {"ok": True, "entry_id": entry.entry_id})


@websocket_api.websocket_command(
    {
        vol.Required("type"): WS_TYPE_DASHBOARD_GET,
        vol.Required("entry_id"): vol.All(cv.string, vol.Length(min=1)),
    }
)
@callback
def ws_dashboard_get(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return the full sanitized dashboard payload for one config entry."""
    coords = _all_loaded_coordinators(hass)
    coord = coords.get(msg["entry_id"])
    if coord is None:
        connection.send_error(
            msg["id"],
            "not_found",
            f"Config entry '{msg['entry_id']}' is not loaded",
        )
        return
    payload_fn = getattr(coord, "dashboard_payload", None)
    payload = payload_fn() if callable(payload_fn) else dict(getattr(coord, "data", None) or {})
    connection.send_result(msg["id"], payload)


@callback
def _async_register_websocket(hass: HomeAssistant) -> None:
    if hass.data.get(_WS_REGISTERED):
        return
    websocket_api.async_register_command(hass, ws_subscribe_mitid_challenge)
    websocket_api.async_register_command(hass, ws_update_token)
    websocket_api.async_register_command(hass, ws_configure_utility)
    websocket_api.async_register_command(hass, ws_dashboard_get)
    hass.data[_WS_REGISTERED] = True


async def _async_entry_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Apply option changes (reminder on/off, prices) from cache — no KMD call."""
    coord = _coordinator_for_entry(hass, entry)
    if coord is None:
        return
    should_ignore = getattr(coord, "should_ignore_entry_update", None)
    if callable(should_ignore) and should_ignore(entry) is True:
        return
    if not coord.uses_mitid and coord.auto_sync_signature != coord.started_auto_sync_signature:
        hass.config_entries.async_schedule_reload(entry.entry_id)
        return
    prev_caps = set(
        coord.registered_entity_capabilities
        if coord.registered_entity_capabilities is not None
        else ((coord.data or {}).get("backend_capabilities") or ())
    )
    coord._reminder_sig = None
    if coord.weather_signature != (coord.data or {}).get("weather_source_sig", coord.weather_signature):
        try:
            await coord.async_refresh_weather()
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Could not refresh outdoor temperatures: %s", err)
    await coord.async_request_refresh()
    if _needs_eforsyning_billing_backfill(coord):
        await coord.async_start_sync(automatic=True)
    new_caps = set(coord.backend_capabilities)
    if (new_caps - prev_caps) or (CAP_SETTLEMENT in (prev_caps - new_caps)):
        hass.config_entries.async_schedule_reload(entry.entry_id)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate config entries (minor versions only; nothing user-visible breaks).

    1.1 -> 1.2: drop the stored KMD access token (session-based sync).
    1.2 -> 1.3: utility coordinates in entry.data become utility metadata
    (``utility_latitude``/``utility_longitude``); the outdoor temperature
    location now follows the HA home location unless options hold an explicit
    override (see ``outdoor_temp.migrate_location``).
    """
    if entry.version > 1:
        return False
    if entry.version != 1 or entry.minor_version >= 3:
        return True
    data = dict(entry.data)
    options = dict(entry.options)
    if entry.minor_version < 2:
        data = {k: v for k, v in data.items() if k != CONF_ACCESS_TOKEN}
        options = {k: v for k, v in options.items() if k != CONF_ACCESS_TOKEN}
        _LOGGER.info("Removed stored KMD access token from %s (session-based sync)", entry.title)
    if CONF_PORTAL_URL in options:
        opt_portal = str(options.pop(CONF_PORTAL_URL) or "").strip()
        if opt_portal:
            data[CONF_PORTAL_URL] = opt_portal
    data, options, dropped = migrate_location(data, options, hass.config)
    hass.config_entries.async_update_entry(
        entry, data=data, options=options, version=1, minor_version=3
    )
    _LOGGER.info(
        "Migrated %s to 1.3: outdoor temperature location %s",
        entry.title,
        "follows the HA home location (implicit coordinates removed)"
        if dropped
        else (
            "keeps the explicit override from options"
            if "latitude" in options
            else "follows the HA home location"
        ),
    )
    return True


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Set up domain-level services, WebSocket API, and warm utilities catalog."""
    await async_load_utilities(hass)
    await _async_setup_services(hass)
    _async_register_websocket(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: KMDEasyEnergyConfigEntry) -> bool:
    """Set up KMD Easy Energy from a config entry."""
    await async_register_frontend_card_static_path(hass)
    ver = await hass.async_add_executor_job(integration_version)
    await async_ensure_lovelace_card_resource(hass, version=ver)
    utilities = await async_load_utilities(hass)

    # Migrate legacy options[CONF_PORTAL_URL] -> entry.data[CONF_PORTAL_URL]
    # cleanly before registering listeners, establishing data-vs-options ownership.
    if CONF_PORTAL_URL in entry.options:
        new_opts = dict(entry.options)
        migrated_url = str(new_opts.pop(CONF_PORTAL_URL) or "").strip()
        new_data = dict(entry.data)
        if migrated_url and migrated_url != new_data.get(CONF_PORTAL_URL):
            new_data[CONF_PORTAL_URL] = migrated_url
        hass.config_entries.async_update_entry(entry, data=new_data, options=new_opts)

    portal_url = (
        entry.data.get(CONF_PORTAL_URL)
        or _resolve_portal_url(
            entry.data.get(CONF_UTILITY),
            entry.data.get(CONF_UTILITY_ID),
            utilities=utilities,
        )
    )
    if not entry.unique_id:
        hass.config_entries.async_update_entry(
            entry,
            unique_id=unique_id_for(
                entry.data.get(CONF_UTILITY_ID),
                entry.data.get(CONF_PORTAL_URL) or portal_url,
            ),
        )

    coordinator = KMDEasyEnergyCoordinator(
        hass, entry, portal_url=portal_url, integration_version=ver
    )

    await coordinator.async_initialize_cache()
    # Session-based: the first refresh only reads the private cache, so an HA
    # restart restores the last synced values without contacting KMD.
    await coordinator.async_config_entry_first_refresh()

    # Publish coordinator only AFTER first_refresh succeeds (no hass.data leak on error).
    entry.runtime_data = coordinator
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    entry.async_on_unload(coordinator.async_shutdown)
    entry.async_on_unload(coordinator.async_start_reminder_timer())
    entry.async_on_unload(coordinator.async_start_auto_sync())
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))

    await _async_setup_services(hass)
    _async_register_websocket(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: KMDEasyEnergyConfigEntry) -> bool:
    """Unload a config entry and cancel any running sync task cleanly."""
    coordinator = _coordinator_for_entry(hass, entry)
    if coordinator is not None:
        shutdown = getattr(coordinator, "async_shutdown", None)
        if callable(shutdown):
            await shutdown()
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        domain_data = hass.data.get(DOMAIN, {})
        if isinstance(domain_data, dict):
            domain_data.pop(entry.entry_id, None)
        if hasattr(entry, "runtime_data"):
            entry.runtime_data = None
    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Clean private storage, leftover public www/ cache files and the card resource."""
    store = store_for(hass, entry.entry_id)
    await store.async_remove()
    paths = legacy_www_cache_paths(hass, entry.data.get(CONF_UTILITY_ID))
    await hass.async_add_executor_job(delete_legacy_www_cache, paths)
    # The card resource is shared by all entries; only the last one takes it.
    config_entries = getattr(hass, "config_entries", None)
    entries = config_entries.async_entries(DOMAIN) if config_entries is not None else ()
    if not any(getattr(other, "entry_id", None) != entry.entry_id for other in entries):
        await async_remove_lovelace_card_resource(hass)
