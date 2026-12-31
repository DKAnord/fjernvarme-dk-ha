"""Config flow and options flow for KMD Easy Energy."""

from __future__ import annotations

import hashlib
import logging
import time
from typing import Any
from urllib.parse import urlparse

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api.eforsyning_client import (
    EforsyningClient,
    EforsyningError,
    EforsyningLoginError,
    async_fetch_eforsyning_directory,
    async_resolve_supplier_input,
    installation_option_id,
    is_uuid,
    normalize_eforsyning_login,
)
from .api.wattson_client import (
    PkceLogin,
    WattsOnAuthError,
    WattsOnClient,
    WattsOnError,
    async_exchange_code,
    new_login,
    parse_redirect,
)
from .api.webtools_client import (
    WebtoolsClient,
    WebtoolsError,
    WebtoolsLoginError,
    async_get_webtools_ssl_context,
    normalize_webtools_url,
)
from .api.forsyningonline_client import (
    ForsyningOnlineError,
    ForsyningOnlineLoginError,
    extract_forsyningonline_prefix,
    normalize_forsyningonline_url,
    validate_forsyningonline_password,
)
from .api.verdo_client import (
    VerdoClient,
    VerdoError,
    VerdoLoginError,
    normalize_verdo_url,
)

from .const import (
    AUTO_SYNC_BACKENDS,
    AUTO_SYNC_INTERVAL_HOURS,
    BACKEND_EFORSYNING,
    BACKEND_FORSYNINGONLINE,
    BACKEND_KMD,
    BACKEND_VERDO,
    BACKEND_WATTSON,
    BACKEND_WEBTOOLS,
    BACKENDS,
    CONF_ACONTO_DKK_PER_YEAR,
    CONF_AUTO_SYNC,
    CONF_AUTO_SYNC_HOUR,
    CONF_AUTO_SYNC_INTERVAL_HOURS,
    CONF_BACKEND,
    CONF_BONUS_TEMP,
    CONF_DISABLE_MOTIVATION,
    CONF_FORWARD_TEMP,
    CONF_EF_INSTALLATION_ID,
    CONF_EF_PASSWORD,
    CONF_EF_SUPPLIER_ID,
    CONF_EF_USERNAME,
    CONF_FO_AUTH_METHOD,
    CONF_FO_LOCATION_GUID,
    CONF_FO_PASSWORD,
    CONF_FO_PREFIX,
    CONF_FO_RELATION_ID,
    CONF_FO_USERNAME,
    CONF_CUSTOMER_ID,
    CONF_KMD_SUPPLY,
    CONF_MEASUREMENT_POINT_ID,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_OUTDOOR_TEMP_ENTITY,
    CONF_UTILITY_LATITUDE,
    CONF_UTILITY_LONGITUDE,
    CONF_LOCATION_NAME,
    CONF_MITID_USERNAME,
    CONF_MOTIVATION_DKK_PER_KWH_PER_K,
    CONF_MOTIVATION_PCT_PER_K,
    CONF_FIXED_FEE_DKK_PER_M2_YEAR,
    CONF_HEATED_AREA_M2,
    CONF_FIXED_FEE_DKK_PER_YEAR,
    CONF_INCLUDE_OTP_IN_PUSH,
    CONF_NORMAL_HDD_YEAR,
    CONF_NOTIFY_SERVICE,
    CONF_PENALTY_TEMP,
    CONF_PORTAL_URL,
    CONF_PRICE_DKK_PER_KWH,
    CONF_PRICE_DKK_PER_M3,
    CONF_SYNC_REMINDER,
    CONF_UTILITY,
    CONF_UTILITY_ID,
    CONF_UTILITY_STATUS,
    CONF_VERDO_AUTH_METHOD,
    CONF_VERDO_CID,
    CONF_VERDO_CONTRACT,
    CONF_VERDO_PASSWORD,
    CONF_VERDO_USERNAME,
    CONF_WATTS_DEVICE_ID,
    CONF_WATTS_ENDPOINT,
    CONF_WATTS_ENERGY_UNIT,
    CONF_WATTS_REFRESH_EXPIRES_AT,
    CONF_WATTS_REFRESH_TOKEN,
    CONF_WATTS_USER_ID,
    CONF_WT_ITEM_CATEGORY,
    CONF_WT_ITEM_ID,
    CONF_WT_PASSWORD,
    CONF_WT_USERNAME,
    WATTS_ENERGY_UNITS,
    DEFAULT_AUTO_SYNC,
    DEFAULT_AUTO_SYNC_HOUR,
    DEFAULT_AUTO_SYNC_INTERVAL_BY_BACKEND,
    DEFAULT_AUTO_SYNC_INTERVAL_HOURS,
    DEFAULT_INCLUDE_OTP_IN_PUSH,
    DEFAULT_SYNC_REMINDER,
    DEFAULT_SYNC_REMINDER_BY_BACKEND,
    DEFAULT_WT_ITEM_CATEGORY,
    DOMAIN,
    FO_AUTH_MITID,
    FO_AUTH_PASSWORD,
    FORSYNINGONLINE_DEFAULT_PORTAL_URL,
    VERDO_AUTH_MITID,
    VERDO_AUTH_PASSWORD,
    VERDO_DEFAULT_PORTAL_URL,
)
from .util import unique_id_for, validate_public_https_url
from .utilities_catalog import (
    async_load_utilities_for_flow,
    load_utilities_for_flow as _load_utilities,
)

_LOGGER = logging.getLogger(__name__)

CUSTOM_UTILITY: dict[str, Any] = {
    "id": "custom",
    "name": "Custom KMD Easy Energy Utility",
    "city": "",
    "portal_url": "https://",
    "status": "pending_test",
    "tier": "custom",
    "notes": "Enter your utility's KMD Easy Energy self-service login URL.",
}


CUSTOM_EFORSYNING: dict[str, Any] = {
    "id": "eforsyning-custom",
    "name": "Andet E|Forsyning-værk",
    "city": "",
    "portal_url": "https://eforsyning.dk/",
    "status": "pending_test",
    "tier": "custom",
    "backend": BACKEND_EFORSYNING,
    "notes": "Indsæt portal-URL, slug eller forsyningid.",
}

CUSTOM_WEBTOOLS: dict[str, Any] = {
    "id": "webtools-custom",
    "name": "Andet KMD EnergyKey / Webtools-værk",
    "city": "",
    "portal_url": "https://",
    "status": "pending_test",
    "tier": "custom",
    "backend": BACKEND_WEBTOOLS,
    "notes": "Indtast portal-URL samt brugernavn og adgangskode fra Webtools.",
}

DIRECTORY_EFORSYNING_ID = "eforsyning-directory"
_EF_MANUAL_CHOICE = "__manual__"


def _match_curated_eforsyning(
    utilities: list[dict[str, Any]], supplier_id: str
) -> dict[str, Any] | None:
    target = str(supplier_id or "").strip().lower()
    if not target:
        return None
    return next(
        (
            u
            for u in utilities
            if str(u.get("eforsyning_supplier_id") or "").strip().lower() == target
        ),
        None,
    )


def _utility_from_resolved(
    resolved: dict[str, str],
    utilities: list[dict[str, Any]],
    fallback_name: str = "",
) -> dict[str, Any]:
    matched = _match_curated_eforsyning(utilities, resolved.get("supplier_id", ""))
    if matched:
        return dict(matched)
    return {
        "id": CUSTOM_EFORSYNING["id"],
        "name": resolved.get("name") or fallback_name or CUSTOM_EFORSYNING["name"],
        "city": resolved.get("city") or "",
        "portal_url": resolved.get("portal_url") or "https://eforsyning.dk/",
        "status": "pending_test",
        "tier": "custom",
        "backend": BACKEND_EFORSYNING,
        "eforsyning_supplier_id": resolved["supplier_id"],
    }

_PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


_INVISIBLE_INPUT_TABLE = str.maketrans("", "", "\u200b\u200c\u200d\ufeff")


def _clean_input(value: Any) -> str:
    """Trim whitespace and strip invisible copy-paste chars (ZWSP/BOM/NBSP)."""
    return str(value or "").translate(_INVISIBLE_INPUT_TABLE).replace("\u00a0", " ").strip()


def _normalize_kmd_portal_url(raw: Any, fallback: str = "") -> str:
    """Normalize and validate a KMD portal URL as a public HTTPS address.

    Prepends ``https://`` when the scheme is omitted (e.g. ``minvarme.kredslob.dk``).
    Raises ``ValueError`` for non-HTTPS schemes (``http://``, ``file://``, ``ftp://``),
    localhost, private/loopback IPs, or malformed URLs.
    """
    text = _clean_input(raw or fallback).strip("'\"<>")
    if not text or text in ("https://", "http://"):
        raise ValueError("Portal URL must be a valid public HTTPS address")
    if "://" not in text and "." in text:
        text = f"https://{text.lstrip('/')}"
    validated = validate_public_https_url(text)
    if not validated:
        raise ValueError("Portal URL must be a valid public HTTPS address")
    return validated


def _clean_supplier_input(value: Any) -> str:
    """Trim whitespace, quotes and braces copied around a UUID/URL/slug."""
    return _clean_input(value).strip("'\"{}<>()")


def _looks_like_watts_redirect(value: str) -> bool:
    """Return True if pasted text looks like a Watts On msauth:// redirect instead of a refresh token."""
    low = value.lower()
    return (
        "msauth://" in low
        or "msauth%3a%2f%2f" in low
        or ("code=" in low and ("state=" in low or "b2clogin" in low or "location" in low))
    )


def utility_backend(u: dict[str, Any] | None) -> str:
    backend = str((u or {}).get("backend") or BACKEND_KMD).strip().lower()
    return backend if backend in BACKENDS else BACKEND_KMD


CONF_WATTS_REDIRECT_URL = "wattson_redirect_url"
_WATTS_PKCE_DATA_KEY = f"{DOMAIN}_wattson_pkce"
_WATTS_PKCE_TTL_SECONDS = 1800.0
_WATTS_PKCE_MAX_PENDING = 16


def wattson_unique_id(user_id: str) -> str:
    """One entry per Watts On account, without storing the user id in clear."""
    return "wattson:" + hashlib.sha256(str(user_id).strip().encode()).hexdigest()[:16]


def _watts_device_label(dev: dict[str, Any]) -> str:
    kind = {"heat": "🔥 Varme", "water": "💧 Vand", "electricity": "⚡ El"}.get(
        str(dev.get("kind")), "❔ Ukendt"
    )
    unit = f", {dev['unit']}" if dev.get("unit") else ""
    typ = f" ({dev['type']}{unit})" if dev.get("type") else (f" ({dev['unit']})" if unit else "")
    return f"{kind}{typ} · …{str(dev.get('id'))[-6:]}"


def eforsyning_unique_id(supplier_id: str, username: str) -> str:
    """One entry per supplier + login, without storing the username in clear."""
    _, norm_user = normalize_eforsyning_login(username)
    digest = hashlib.sha256(f"{supplier_id.strip().lower()}|{norm_user}".encode()).hexdigest()
    return f"eforsyning:{supplier_id.strip().lower()}:{digest[:12]}"


def webtools_unique_id(portal_url: str, username: str) -> str:
    """One entry per Webtools host + username, without storing username in clear."""
    from .util import strip_url_userinfo_host

    host = strip_url_userinfo_host(portal_url)
    norm_user = str(username or "").strip().lower()
    digest = hashlib.sha256(f"{host}|{norm_user}".encode()).hexdigest()[:12]
    return f"webtools:{host}:{digest}"


async def async_validate_webtools(
    hass: Any, portal_url: str, username: str, password: str
) -> list[dict[str, Any]]:
    """Log in once to Webtools 3 and return discovered district heating meters."""
    ssl_ctx = await async_get_webtools_ssl_context(hass)
    client = WebtoolsClient(portal_url, username, password, ssl_context=ssl_ctx)
    try:
        await client.async_login()
        try:
            return await client.async_get_meters()
        finally:
            await client.async_logout()
    finally:
        await client.async_close()
        client.discard_credentials()


def _webtools_meter_label(idx: int, meter: dict[str, Any]) -> str:
    mid = str(meter.get("id") or "")
    tail = f"…{mid[-6:]}" if len(mid) > 6 else mid
    return f"🔥 Fjernvarmemåler {idx} ({tail})" if tail else f"🔥 Fjernvarmemåler {idx}"


def verdo_unique_id(utility_id: str, username: str) -> str:
    """One entry per Verdo utility + email login, without storing email in unique_id."""
    uid = str(utility_id or "verdo").strip().lower()
    norm_user = str(username or "").strip().lower()
    digest = hashlib.sha256(f"{uid}|{norm_user}".encode()).hexdigest()[:12]
    return f"verdo:{uid}:{digest}"


async def async_validate_verdo_password(
    hass: Any, portal_url: str, username: str, password: str
) -> list[dict[str, Any]]:
    """Log in once to Verdo Selvbetjening with email+password and return heat contracts."""

    def _run() -> list[dict[str, Any]]:
        client = VerdoClient(portal_url, username, password)
        try:
            client.login_password()
            return client.list_heat_contracts()
        finally:
            client.discard_credentials()

    return await hass.async_add_executor_job(_run)


def _verdo_contract_label(idx: int, contract: dict[str, Any]) -> str:
    cnum = str(contract.get("contract") or "")
    tail = f"…{cnum[-4:]}" if len(cnum) > 4 else cnum
    addr = str(contract.get("address") or "").strip()
    if addr and tail:
        return f"🔥 Varme {idx} · aftale {tail} ({addr})"
    if tail:
        return f"🔥 Varme {idx} · aftale {tail}"
    return f"🔥 Varme {idx}"


def forsyningonline_unique_id(utility_id: str, username: str) -> str:
    """One entry per Forsyning Online utility + username login (email never stored in unique_id)."""
    uid = str(utility_id or "forsyningonline").strip().lower()
    norm_user = str(username or "").strip().lower()
    digest = hashlib.sha256(f"{uid}|{norm_user}".encode()).hexdigest()[:12]
    return f"fo:{uid}:{digest}"


async def async_validate_forsyningonline_password(
    hass: Any,
    portal_url: str,
    username: str,
    password: str,
    *,
    prefix: str | None = None,
) -> list[dict[str, Any]]:
    """Validate username+password once on Forsyning Online and return locations."""
    return await hass.async_add_executor_job(
        lambda: validate_forsyningonline_password(
            portal_url, username, password, prefix=prefix
        )
    )


def _fo_location_label(idx: int, loc: dict[str, Any]) -> str:
    uname = str(loc.get("utilityName") or "").strip()
    desc = str(loc.get("description") or "").strip()
    if uname and desc:
        return f"🔥 {uname} — {desc}"
    if desc:
        return f"🔥 Forbrugssted {idx} ({desc})"
    if uname:
        return f"🔥 {uname} #{idx}"
    return f"🔥 Forbrugssted {idx}"


def _has_duplicate_installation_nr(installs: list[dict[str, Any]]) -> bool:
    return len(installs) > 1 and len({str(i.get("InstallationNr")) for i in installs}) < len(installs)


async def async_validate_eforsyning(
    hass: Any, username: str, password: str, supplier_id: str
) -> list[dict[str, Any]]:
    """Log in once and return the installations (credentials are not logged)."""
    client = EforsyningClient(async_get_clientsession(hass), username, password, supplier_id)
    try:
        await client.async_login()
        return await client.async_get_installations()
    finally:
        client.discard_credentials()


def _installation_label(inst: dict[str, Any]) -> str:
    addr = str(inst.get("Adresse") or "").strip()
    nr = inst.get("InstallationNr")
    return f"{addr} (installation {nr})" if addr else f"Installation {nr}"


def _options_without_shadowed(
    entry: config_entries.ConfigEntry, keys: tuple[str, ...]
) -> dict[str, Any] | None:
    """Return a copy of entry.options with shadowed data keys removed, or None if unchanged."""
    opts = dict(getattr(entry, "options", None) or {})
    drop = set(keys) | {CONF_PORTAL_URL}
    cleaned = {k: v for k, v in opts.items() if k not in drop}
    return cleaned if cleaned != opts else None


def _status_badge(status: str | None) -> str:
    """Same confirmed / pending wording on KMD and Watts On setup steps."""
    if status == "confirmed":
        return "✅ Bekræftet (Confirmed working)"
    return "🧪 Afventer første test (Pending initial test)"


def _format_utility_label(u: dict[str, Any]) -> str:
    tier = u.get("tier") or ("confirmed" if u.get("status") == "confirmed" else "verified_portal")
    city = f" ({u['city']})" if u.get("city") else ""
    if utility_backend(u) == BACKEND_EFORSYNING:
        if u.get("status") == "confirmed":
            return f"✅ {u['name']}{city} — E|Forsyning (bekræftet live)"
        return f"🧪 {u['name']}{city} — E|Forsyning (afventer 1. test)"
    if utility_backend(u) == BACKEND_WATTSON:
        if u.get("status") == "confirmed":
            return f"✅ {u['name']}{city} — Watts On (bekræftet live)"
        return f"🧪 {u['name']}{city} — Watts On (afventer 1. test)"
    if utility_backend(u) == BACKEND_WEBTOOLS:
        if u.get("status") == "confirmed":
            return f"✅ {u['name']}{city} — Webtools (bekræftet live)"
        return f"🧪 {u['name']}{city} — Webtools (afventer 1. test)"
    if utility_backend(u) == BACKEND_VERDO:
        if u.get("status") == "confirmed":
            return f"✅ {u['name']}{city} — Verdo Selvbetjening (bekræftet live)"
        return f"🧪 {u['name']}{city} — Verdo Selvbetjening (MitID eller e-mail/kode)"
    if utility_backend(u) == BACKEND_FORSYNINGONLINE:
        if u.get("status") == "confirmed":
            return f"✅ {u['name']}{city} — Forsyning Online (bekræftet live)"
        return f"🧪 {u['name']}{city} — Forsyning Online (beta #155, test-log)"
    if u.get("status") == "confirmed":
        return f"✅ {u['name']}{city} — Bekræftet / Confirmed"
    if tier == "candidate":
        return f"🔎 {u['name']}{city} — Kandidat (afventer test)"
    return f"🧪 {u['name']}{city} — Afventer 1. test / Pending test"


_LAT_SELECTOR = NumberSelector(
    NumberSelectorConfig(min=-90, max=90, step="any", mode=NumberSelectorMode.BOX)
)
_LON_SELECTOR = NumberSelector(
    NumberSelectorConfig(min=-180, max=180, step="any", mode=NumberSelectorMode.BOX)
)


def _clean_outdoor_options(user_input: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """Validate the outdoor temperature options.

    Latitude/longitude are an explicit override: both or neither. Empty
    fields (or 0/0) mean "use the HA home location". An empty sensor means
    "Open-Meteo only".
    """
    data = dict(user_input)
    entity = str(data.get(CONF_OUTDOOR_TEMP_ENTITY) or "").strip()
    if entity:
        if not entity.startswith("sensor."):
            return data, "outdoor_temp_entity_invalid"
        data[CONF_OUTDOOR_TEMP_ENTITY] = entity
    else:
        data.pop(CONF_OUTDOOR_TEMP_ENTITY, None)
    lat = data.get(CONF_LATITUDE)
    lon = data.get(CONF_LONGITUDE)
    if lat in (None, "") and lon in (None, ""):
        data.pop(CONF_LATITUDE, None)
        data.pop(CONF_LONGITUDE, None)
        return data, None
    if lat in (None, "") or lon in (None, ""):
        return data, "location_incomplete"
    try:
        la, lo = float(lat), float(lon)
    except (TypeError, ValueError):
        return data, "location_invalid"
    if la == 0 and lo == 0:
        data.pop(CONF_LATITUDE, None)
        data.pop(CONF_LONGITUDE, None)
        return data, None
    if not (-90 <= la <= 90 and -180 <= lo <= 180):
        return data, "location_invalid"
    data[CONF_LATITUDE], data[CONF_LONGITUDE] = la, lo
    return data, None


def _notify_service_selector(hass: Any, current: str = "") -> SelectSelector:
    """Build a dropdown selector of available Home Assistant notify services."""
    services_map: dict[str, Any] = {}
    try:
        all_services = hass.services.async_services() if hass and hasattr(hass, "services") else {}
        if isinstance(all_services, dict):
            raw_notify = all_services.get("notify") or {}
            if isinstance(raw_notify, dict):
                services_map = raw_notify
    except Exception:  # noqa: BLE001
        services_map = {}

    excluded = {"persistent_notification", "send_message", "notify"}
    names = [str(k) for k in services_map if str(k) not in excluded]
    mobile = sorted(n for n in names if n.startswith("mobile_app_"))
    other = sorted(n for n in names if not n.startswith("mobile_app_"))

    options: list[SelectOptionDict] = [
        SelectOptionDict(value="", label="— Ingen mobil-push / None —"),
    ]
    for svc in mobile:
        friendly = svc[len("mobile_app_") :].replace("_", " ").title()
        options.append(SelectOptionDict(value=svc, label=f"📱 {friendly} ({svc})"))
    for svc in other:
        options.append(SelectOptionDict(value=svc, label=f"🔔 {svc}"))

    cur = str(current or "").replace("notify.", "").strip()
    if cur and cur not in names:
        options.append(SelectOptionDict(value=cur, label=cur))

    return SelectSelector(
        SelectSelectorConfig(
            options=options,
            mode=SelectSelectorMode.DROPDOWN,
            custom_value=True,
        )
    )



def _kmd_supply_options(hass: Any, entry: config_entries.ConfigEntry) -> list[SelectOptionDict]:
    """Heat-meter choices from the last sync (labels have no addresses or ids)."""
    coordinator = getattr(entry, "runtime_data", None)
    if coordinator is None:
        entry_id = getattr(entry, "entry_id", None)
        domain_data = (getattr(hass, "data", {}) or {}).get(DOMAIN) or {}
        coordinator = domain_data.get(entry_id) if entry_id else None
    data = (getattr(coordinator, "data", None) or {}) if coordinator is not None else {}
    meters = ((data.get("kmd_supplies") or {}).get("meters") or [])
    heat = [m for m in meters if isinstance(m, dict) and m.get("kind") == "heat" and m.get("key")]
    choices = heat or [
        m
        for m in meters
        if isinstance(m, dict) and m.get("kind") not in ("electricity", "water") and m.get("key")
    ]
    options: list[SelectOptionDict] = []
    for i, meter in enumerate(choices, 1):
        units = ", ".join(str(u) for u in (meter.get("units") or []) if u)
        idx = meter.get("customer_index") or "?"
        label = f"🔥 Varme · kundeforhold {idx} · måler {i}"
        if units:
            label += f" ({units})"
        options.append(SelectOptionDict(value=str(meter["key"]), label=label))
    return options


class KMDEasyEnergyConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a 2-step config flow for KMD Easy Energy."""

    VERSION = 1
    # 1.2: KMD access tokens are no longer stored (session-based sync).
    MINOR_VERSION = 3

    def __init__(self) -> None:
        self._selected_utility: dict[str, Any] = dict(CUSTOM_UTILITY)
        self._utilities_cache: list[dict[str, Any]] = []
        self._ef_pending: dict[str, Any] = {}
        self._ef_installations: list[dict[str, Any]] = []
        self._ef_directory: list[dict[str, str]] = []
        self._ef_candidates: list[dict[str, str]] = []
        self._ef_manual_creds: dict[str, Any] | None = None
        self._watts_login: PkceLogin | None = None
        self._watts_local_pkce_store: dict[str, dict[str, Any]] = {"pending": {}, "used_codes": {}}
        self._watts_pending: dict[str, Any] = {}
        self._watts_devices: list[dict[str, Any]] = []
        self._wt_pending: dict[str, Any] = {}
        self._wt_meters: list[dict[str, Any]] = []
        self._verdo_pending: dict[str, Any] = {}
        self._verdo_contracts: list[dict[str, Any]] = []
        self._fo_pending: dict[str, Any] = {}
        self._fo_locations: list[dict[str, Any]] = []

    async def _async_set_entry_unique_id(
        self, utility_id: str | None, portal_url: str | None
    ) -> None:
        await self.async_set_unique_id(unique_id_for(utility_id, portal_url))
        self._abort_if_unique_id_configured()

    def _reconfigure_unique_id_update(
        self, entry: config_entries.ConfigEntry, new_unique_id: str
    ) -> tuple[bool, str | None]:
        """Check for collisions and return an updated unique_id when identity changes."""
        cur_unique_id = getattr(entry, "unique_id", None)
        if not new_unique_id or new_unique_id == cur_unique_id:
            return False, None
        config_entries_mgr = getattr(self.hass, "config_entries", None)
        if config_entries_mgr is not None:
            for other in config_entries_mgr.async_entries(DOMAIN) or ():
                if (
                    getattr(other, "entry_id", None) != entry.entry_id
                    and getattr(other, "unique_id", None) == new_unique_id
                ):
                    return True, None
        return False, new_unique_id

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> KMDEasyEnergyOptionsFlow:
        return KMDEasyEnergyOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 1: smart utility dropdown (or direct 1-step API submission)."""
        utilities = await async_load_utilities_for_flow(self.hass)
        self._utilities_cache = utilities

        if user_input is not None:
            selected_id = user_input[CONF_UTILITY_ID]
            if selected_id == DIRECTORY_EFORSYNING_ID:
                return await self.async_step_eforsyning_directory()
            if selected_id == "custom":
                self._selected_utility = dict(CUSTOM_UTILITY)
            elif selected_id == CUSTOM_EFORSYNING["id"]:
                self._selected_utility = dict(CUSTOM_EFORSYNING)
            elif selected_id == CUSTOM_WEBTOOLS["id"]:
                self._selected_utility = dict(CUSTOM_WEBTOOLS)
            else:
                self._selected_utility = next(
                    (u for u in utilities if u.get("id") == selected_id),
                    dict(CUSTOM_UTILITY),
                )
            if utility_backend(self._selected_utility) == BACKEND_EFORSYNING:
                return await self.async_step_eforsyning()
            if utility_backend(self._selected_utility) == BACKEND_WATTSON:
                return await self.async_step_wattson()
            if utility_backend(self._selected_utility) == BACKEND_WEBTOOLS:
                return await self.async_step_webtools()
            if utility_backend(self._selected_utility) == BACKEND_VERDO:
                return await self.async_step_verdo_auth_method()
            if utility_backend(self._selected_utility) == BACKEND_FORSYNINGONLINE:
                return await self.async_step_forsyningonline_auth_method()
            return await self.async_step_auth()

        options: list[SelectOptionDict] = [
            SelectOptionDict(value=u["id"], label=_format_utility_label(u))
            for u in utilities
        ]
        options.append(
            SelectOptionDict(
                value="custom",
                label="⚙️ Andet KMD Easy Energy værk (brugerdefineret URL)",
            )
        )
        options.append(
            SelectOptionDict(
                value=DIRECTORY_EFORSYNING_ID,
                label="🔎 Søg blandt alle E|Forsyning-værker (300+ på eforsyning.dk)",
            )
        )
        options.append(
            SelectOptionDict(
                value=CUSTOM_EFORSYNING["id"],
                label="⚙️ Andet E|Forsyning-værk (indsæt portal-URL, slug eller forsyningid)",
            )
        )
        options.append(
            SelectOptionDict(
                value=CUSTOM_WEBTOOLS["id"],
                label="⚙️ Andet KMD EnergyKey / Webtools-værk (brugernavn + adgangskode)",
            )
        )
        default_id = utilities[0]["id"] if utilities else "kredslob"
        schema = vol.Schema(
            {
                vol.Required(CONF_UTILITY_ID, default=default_id): SelectSelector(
                    SelectSelectorConfig(
                        options=options,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                )
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_auth(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 2: utility portal, MitID User ID and optional notify service."""
        errors: dict[str, str] = {}
        u = self._selected_utility

        if user_input is not None:
            try:
                portal_url = _normalize_kmd_portal_url(
                    user_input.get(CONF_PORTAL_URL), u.get("portal_url") or ""
                )
            except ValueError:
                errors[CONF_PORTAL_URL] = "invalid_portal_url"
                portal_url = ""
            if not errors:
                customer_id = _clean_input(user_input.get(CONF_CUSTOMER_ID))
                location_name = _clean_input(user_input.get(CONF_LOCATION_NAME) or u.get("city"))
                mitid_username = _clean_input(user_input.get(CONF_MITID_USERNAME))
                notify_service = _clean_input(user_input.get(CONF_NOTIFY_SERVICE))

                entry_data: dict[str, Any] = {
                    CONF_UTILITY: u.get("name") or "KMD Easy Energy",
                    CONF_UTILITY_ID: u.get("id", "custom"),
                    CONF_UTILITY_STATUS: u.get("status", "pending_test"),
                    CONF_PORTAL_URL: portal_url,
                    CONF_LOCATION_NAME: location_name,
                }
                if mitid_username:
                    entry_data[CONF_MITID_USERNAME] = mitid_username
                if notify_service:
                    entry_data[CONF_NOTIFY_SERVICE] = notify_service
                if u.get("latitude") is not None:
                    # Utility metadata / last-resort Open-Meteo location (the HA
                    # home location wins; only options can override it).
                    entry_data[CONF_UTILITY_LATITUDE] = u["latitude"]
                    entry_data[CONF_UTILITY_LONGITUDE] = u["longitude"]

                if customer_id:
                    entry_data[CONF_CUSTOMER_ID] = customer_id
                await self._async_set_entry_unique_id(
                    entry_data.get(CONF_UTILITY_ID), entry_data.get(CONF_PORTAL_URL)
                )
                return self.async_create_entry(
                    title=entry_data[CONF_UTILITY],
                    data=entry_data,
                )

        status_badge = _status_badge(u.get("status"))
        schema = vol.Schema(
            {
                vol.Required(CONF_PORTAL_URL, default=u.get("portal_url", "https://")): str,
                vol.Optional(CONF_MITID_USERNAME, default=""): str,
                vol.Optional(CONF_NOTIFY_SERVICE, default=""): _notify_service_selector(self.hass),
                vol.Optional(CONF_CUSTOMER_ID, default=""): str,
                vol.Optional(CONF_LOCATION_NAME, default=u.get("city", "")): str,
            }
        )
        return self.async_show_form(
            step_id="auth",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "utility_name": str(u.get("name") or "KMD Easy Energy"),
                "portal_url": str(u.get("portal_url") or "https://"),
                "status_badge": status_badge,
                "notes": str(u.get("notes") or ""),
            },
        )

    async def async_step_eforsyning_directory(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Searchable live directory of E|Forsyning district-heating utilities."""
        errors: dict[str, str] = {}
        if not self._ef_directory:
            try:
                self._ef_directory = await async_fetch_eforsyning_directory(
                    async_get_clientsession(self.hass)
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("E|Forsyning directory lookup failed, falling back to manual: %s", err)
                self._selected_utility = dict(CUSTOM_EFORSYNING)
                return await self.async_step_eforsyning()

        if user_input is not None:
            chosen_url = str(user_input.get("eforsyning_directory_url") or "").strip()
            if not chosen_url or chosen_url == _EF_MANUAL_CHOICE:
                self._selected_utility = dict(CUSTOM_EFORSYNING)
                return await self.async_step_eforsyning()
            chosen_entry = next(
                (d for d in self._ef_directory if d["portal_url"] == chosen_url),
                {"name": "", "portal_url": chosen_url},
            )
            try:
                candidates = await async_resolve_supplier_input(
                    async_get_clientsession(self.hass), chosen_url
                )
            except EforsyningError:
                errors["base"] = "eforsyning_supplier_lookup_failed"
            else:
                if len(candidates) == 1:
                    self._selected_utility = _utility_from_resolved(
                        candidates[0],
                        self._utilities_cache,
                        fallback_name=chosen_entry.get("name", ""),
                    )
                    return await self.async_step_eforsyning()
                self._ef_candidates = candidates
                self._ef_manual_creds = None
                return await self.async_step_eforsyning_supplier()

        options = [
            SelectOptionDict(value=d["portal_url"], label=d["name"])
            for d in self._ef_directory
        ]
        options.append(
            SelectOptionDict(
                value=_EF_MANUAL_CHOICE,
                label="⚙️ Indtast URL, slug eller forsyningid manuelt",
            )
        )
        return self.async_show_form(
            step_id="eforsyning_directory",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        "eforsyning_directory_url", default=options[0]["value"]
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=options, mode=SelectSelectorMode.DROPDOWN
                        )
                    )
                }
            ),
            errors=errors,
            description_placeholders={"count": str(len(self._ef_directory))},
        )

    async def async_step_eforsyning_supplier(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Disambiguate when an E|Forsyning portal page embeds multiple suppliers."""
        if user_input is not None:
            chosen_id = str(user_input.get(CONF_EF_SUPPLIER_ID) or "").strip()
            picked = next(
                (c for c in self._ef_candidates if c.get("supplier_id") == chosen_id),
                self._ef_candidates[0] if self._ef_candidates else {"supplier_id": chosen_id},
            )
            self._selected_utility = _utility_from_resolved(picked, self._utilities_cache)
            if self._ef_manual_creds is not None:
                saved_creds = dict(self._ef_manual_creds)
                self._ef_manual_creds = None
                return await self.async_step_eforsyning(saved_creds)
            return await self.async_step_eforsyning()

        options = [
            SelectOptionDict(
                value=c["supplier_id"],
                label=(
                    f"{c.get('name') or 'E|Forsyning'} "
                    f"({c.get('portal_url') or c.get('app_server_url') or c['supplier_id'][:8]})"
                ),
            )
            for c in self._ef_candidates
        ]
        return self.async_show_form(
            step_id="eforsyning_supplier",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_EF_SUPPLIER_ID, default=options[0]["value"]
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=options, mode=SelectSelectorMode.DROPDOWN
                        )
                    )
                }
            ),
        )

    async def async_step_eforsyning(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """E|Forsyning: forbrugernummer/webpinkode or e-mail/password instead of MitID."""
        errors: dict[str, str] = {}
        u = self._selected_utility
        known_supplier = str(u.get("eforsyning_supplier_id") or "").strip()

        if user_input is not None:
            raw_username = _clean_input(user_input.get(CONF_EF_USERNAME))
            _, username = normalize_eforsyning_login(raw_username)
            password = str(user_input.get(CONF_EF_PASSWORD) or "")
            raw_supplier = (
                known_supplier or _clean_supplier_input(user_input.get(CONF_EF_SUPPLIER_ID))
            )
            location_name = _clean_input(user_input.get(CONF_LOCATION_NAME) or u.get("city"))
            if not username or not password:
                errors["base"] = "eforsyning_missing"
            elif not raw_supplier:
                errors[CONF_EF_SUPPLIER_ID] = "eforsyning_supplier_required"
            else:
                supplier_id = raw_supplier
                if not known_supplier and not is_uuid(raw_supplier):
                    try:
                        candidates = await async_resolve_supplier_input(
                            async_get_clientsession(self.hass), raw_supplier
                        )
                    except EforsyningError:
                        errors[CONF_EF_SUPPLIER_ID] = "eforsyning_supplier_lookup_failed"
                        candidates = []
                    if not errors:
                        if len(candidates) > 1:
                            self._ef_candidates = candidates
                            self._ef_manual_creds = {
                                CONF_EF_USERNAME: username,
                                CONF_EF_PASSWORD: password,
                                CONF_LOCATION_NAME: location_name,
                            }
                            return await self.async_step_eforsyning_supplier()
                        u = _utility_from_resolved(candidates[0], self._utilities_cache)
                        self._selected_utility = u
                        supplier_id = str(u.get("eforsyning_supplier_id") or "")
                        location_name = (
                            user_input.get(CONF_LOCATION_NAME) or u.get("city") or ""
                        ).strip()

                if not errors:
                    await self.async_set_unique_id(eforsyning_unique_id(supplier_id, username))
                    self._abort_if_unique_id_configured()
                    try:
                        installs = await async_validate_eforsyning(
                            self.hass, username, password, supplier_id
                        )
                    except EforsyningLoginError:
                        errors["base"] = "invalid_auth"
                    except EforsyningError:
                        errors["base"] = "cannot_connect"
                    except Exception:  # noqa: BLE001
                        _LOGGER.exception("Unexpected E|Forsyning error during setup")
                        errors["base"] = "unknown"
                    else:
                        self._ef_pending = {
                            CONF_BACKEND: BACKEND_EFORSYNING,
                            CONF_UTILITY: u.get("name") or "E|Forsyning",
                            CONF_UTILITY_ID: u.get("id", CUSTOM_EFORSYNING["id"]),
                            CONF_UTILITY_STATUS: u.get("status", "pending_test"),
                            CONF_PORTAL_URL: u.get("portal_url") or "https://eforsyning.dk/",
                            CONF_LOCATION_NAME: location_name,
                            CONF_EF_USERNAME: username,
                            CONF_EF_PASSWORD: password,
                            CONF_EF_SUPPLIER_ID: supplier_id,
                        }
                        if u.get("latitude") is not None:
                            self._ef_pending[CONF_UTILITY_LATITUDE] = u["latitude"]
                            self._ef_pending[CONF_UTILITY_LONGITUDE] = u["longitude"]
                        self._ef_installations = installs
                        if len(installs) > 1:
                            return await self.async_step_eforsyning_installation()
                        if installs and installs[0].get("InstallationNr") is not None:
                            self._ef_pending[CONF_EF_INSTALLATION_ID] = str(
                                installs[0]["InstallationNr"]
                            )
                        return self._create_eforsyning_entry()

        fields: dict[Any, Any] = {
            vol.Required(CONF_EF_USERNAME, default=""): str,
            vol.Required(CONF_EF_PASSWORD): _PASSWORD_SELECTOR,
        }
        if not known_supplier:
            fields[vol.Required(CONF_EF_SUPPLIER_ID, default="")] = str
        fields[vol.Optional(CONF_LOCATION_NAME, default=u.get("city", ""))] = str
        return self.async_show_form(
            step_id="eforsyning",
            data_schema=vol.Schema(fields),
            errors=errors,
            description_placeholders={
                "utility_name": str(u.get("name") or "E|Forsyning"),
                "portal_url": str(u.get("portal_url") or "https://eforsyning.dk/"),
                "status_badge": _status_badge(u.get("status")),
                "example_url": "https://eforsyning.dk/hjvarme",
            },
        )

    async def async_step_eforsyning_installation(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the installation when the account has more than one."""
        if user_input is not None:
            self._ef_pending[CONF_EF_INSTALLATION_ID] = str(user_input[CONF_EF_INSTALLATION_ID])
            return self._create_eforsyning_entry()
        dup_inr = _has_duplicate_installation_nr(self._ef_installations)
        options = [
            SelectOptionDict(
                value=installation_option_id(i, include_ejendom=dup_inr),
                label=_installation_label(i),
            )
            for i in self._ef_installations
        ]
        return self.async_show_form(
            step_id="eforsyning_installation",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_EF_INSTALLATION_ID, default=options[0]["value"]): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                    )
                }
            ),
        )

    def _create_eforsyning_entry(self) -> ConfigFlowResult:
        data = dict(self._ef_pending)
        self._ef_pending = {}
        return self.async_create_entry(
            title=str(data.get(CONF_UTILITY) or "E|Forsyning"),
            data=data,
            options={
                CONF_AUTO_SYNC: DEFAULT_AUTO_SYNC,
                CONF_AUTO_SYNC_HOUR: DEFAULT_AUTO_SYNC_HOUR,
                CONF_SYNC_REMINDER: DEFAULT_SYNC_REMINDER_BY_BACKEND[BACKEND_EFORSYNING],
            },
        )

    # ------------------------------------------------------------------
    # Watts On: browser login, paste the msauth:// redirect
    # ------------------------------------------------------------------
    def _watts_pkce_store(self) -> dict[str, dict[str, Any]]:
        """Short-lived in-memory cache of active Watts On PKCE states & used codes."""
        hass_data = getattr(self.hass, "data", None)
        if isinstance(hass_data, dict):
            store = hass_data.get(_WATTS_PKCE_DATA_KEY)
            if not isinstance(store, dict):
                store = {"pending": {}, "used_codes": {}}
                hass_data[_WATTS_PKCE_DATA_KEY] = store
            else:
                store.setdefault("pending", {})
                store.setdefault("used_codes", {})
            return store
        return self._watts_local_pkce_store

    def _prune_watts_pkce_store(self, store: dict[str, dict[str, Any]]) -> None:
        now = time.monotonic()
        pending = store["pending"]
        expired_states = [
            st
            for st, item in pending.items()
            if now - float(item.get("created_at", 0.0)) >= _WATTS_PKCE_TTL_SECONDS
        ]
        for st in expired_states:
            pending.pop(st, None)
        while len(pending) > _WATTS_PKCE_MAX_PENDING:
            oldest_state = min(pending, key=lambda st: float(pending[st].get("created_at", 0.0)))
            pending.pop(oldest_state, None)

        used_codes = store["used_codes"]
        expired_codes = [
            digest
            for digest, ts in used_codes.items()
            if now - float(ts) >= _WATTS_PKCE_TTL_SECONDS
        ]
        for digest in expired_codes:
            used_codes.pop(digest, None)
        while len(used_codes) > _WATTS_PKCE_MAX_PENDING * 2:
            oldest_digest = min(used_codes, key=lambda d: float(used_codes[d]))
            used_codes.pop(oldest_digest, None)

    def _watts_form_login(self) -> PkceLogin:
        store = self._watts_pkce_store()
        self._prune_watts_pkce_store(store)
        if self._watts_login is None or self._watts_login.state not in store["pending"]:
            login = new_login()
            self._watts_login = login
            store["pending"][login.state] = {
                "login": login,
                "created_at": time.monotonic(),
            }
            self._prune_watts_pkce_store(store)
        return self._watts_login

    async def _async_watts_login(
        self, user_input: dict[str, Any]
    ) -> tuple[WattsOnClient | None, list[dict[str, Any]], str | None, str | None]:
        """Validate pasted redirect URL (or advanced refresh token).

        Returns (client, devices, refresh_expires_at, error_key). Never logs
        the pasted URL, the code or any token.
        """
        session = async_get_clientsession(self.hass)
        pasted = _clean_input(user_input.get(CONF_WATTS_REDIRECT_URL))
        token = _clean_input(user_input.get(CONF_WATTS_REFRESH_TOKEN))
        if not pasted and token and _looks_like_watts_redirect(token):
            pasted, token = token, ""
        expires: str | None = None
        current_login = self._watts_form_login()
        store = self._watts_pkce_store()
        matched_login = current_login
        try:
            if pasted:
                try:
                    code, state = parse_redirect(pasted)
                except WattsOnAuthError as err:
                    if str(err) == "b2c_error":
                        self._watts_login = None
                    return None, [], None, {
                        "no_code": "wattson_no_code",
                        "state_mismatch": "wattson_state_mismatch",
                        "b2c_error": "wattson_login_cancelled",
                    }.get(str(err), "wattson_no_code")
                if state:
                    pending_item = store["pending"].get(state)
                    if pending_item is None:
                        return None, [], None, "wattson_state_mismatch"
                    matched_login = pending_item["login"]
                else:
                    matched_login = current_login
                code_digest = hashlib.sha256(code.encode("utf-8")).hexdigest()
                if code_digest in store["used_codes"]:
                    self._watts_login = None
                    return None, [], None, "wattson_code_rejected"
                store["used_codes"][code_digest] = time.monotonic()
                # The code is single-use: rotate the form's login link on any
                # attempt, while keeping matched_login.state in pending until
                # completion/TTL in case the user logs in again in the open tab.
                self._watts_login = None
                tokens = await async_exchange_code(session, code, matched_login.verifier)
                expires = tokens.get("refresh_expires_at")
                client = WattsOnClient(
                    session,
                    str(tokens["refresh_token"]),
                    access_token=str(tokens["access_token"]),
                    access_expires_in=int(tokens.get("expires_in") or 3600),
                )
            elif token:
                client = WattsOnClient(session, token)
            else:
                return None, [], None, "wattson_missing"
            await client.async_user_id()
            devices = await client.async_devices()
        except WattsOnAuthError:
            return None, [], None, "wattson_code_rejected" if pasted else "wattson_token_rejected"
        except WattsOnError:
            return None, [], None, "wattson_cannot_connect"
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Unexpected Watts On error during login")
            return None, [], None, "unknown"
        if pasted:
            store["pending"].pop(matched_login.state, None)
        return client, devices, expires, None

    def _watts_schema(self) -> vol.Schema:
        return vol.Schema(
            {
                vol.Optional(CONF_WATTS_REDIRECT_URL, default=""): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.TEXT, multiline=True)
                ),
                vol.Optional(CONF_WATTS_REFRESH_TOKEN, default=""): _PASSWORD_SELECTOR,
            }
        )

    async def async_step_wattson(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Watts On: open the login link, paste the final msauth:// address."""
        errors: dict[str, str] = {}
        u = self._selected_utility
        if user_input is not None:
            client, devices, expires, error = await self._async_watts_login(user_input)
            if error:
                errors["base"] = error
            else:
                assert client is not None
                await self.async_set_unique_id(wattson_unique_id(client.user_id or ""))
                self._abort_if_unique_id_configured()
                self._watts_pending = {
                    CONF_BACKEND: BACKEND_WATTSON,
                    CONF_UTILITY: u.get("name") or "Watts On",
                    CONF_UTILITY_ID: u.get("id", "aalborg-forsyning"),
                    CONF_UTILITY_STATUS: u.get("status", "pending_test"),
                    CONF_PORTAL_URL: u.get("portal_url") or "https://aalborgforsyning.dk/",
                    CONF_LOCATION_NAME: u.get("city", ""),
                    CONF_WATTS_REFRESH_TOKEN: client.refresh_token,
                    CONF_WATTS_USER_ID: client.user_id,
                }
                if expires:
                    self._watts_pending[CONF_WATTS_REFRESH_EXPIRES_AT] = expires
                if u.get("latitude") is not None:
                    self._watts_pending[CONF_UTILITY_LATITUDE] = u["latitude"]
                    self._watts_pending[CONF_UTILITY_LONGITUDE] = u["longitude"]
                client.discard()
                heat = [d for d in devices if d.get("kind") == "heat"]
                if len(heat) == 1:
                    self._watts_pending[CONF_WATTS_DEVICE_ID] = heat[0]["id"]
                    return self._create_wattson_entry()
                # Several heat meters, or none we could recognise: let the user pick
                # (only devices that are not clearly water/electricity).
                self._watts_devices = heat or [
                    d for d in devices if d.get("kind") not in ("water", "electricity")
                ]
                if not self._watts_devices:
                    errors["base"] = "wattson_no_heat_meter"
                else:
                    return await self.async_step_wattson_device()
        login = self._watts_form_login()
        return self.async_show_form(
            step_id="wattson",
            data_schema=self._watts_schema(),
            errors=errors,
            description_placeholders={
                "utility_name": str(u.get("name") or "Watts On"),
                "auth_url": login.url,
                "status_badge": _status_badge(u.get("status")),
            },
        )

    async def async_step_wattson_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the heat meter when there are several (or none recognised)."""
        if user_input is not None:
            self._watts_pending[CONF_WATTS_DEVICE_ID] = str(user_input[CONF_WATTS_DEVICE_ID])
            return self._create_wattson_entry()
        options = [
            SelectOptionDict(value=str(d["id"]), label=_watts_device_label(d))
            for d in self._watts_devices
        ]
        return self.async_show_form(
            step_id="wattson_device",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_WATTS_DEVICE_ID, default=options[0]["value"]): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                    )
                }
            ),
        )

    def _create_wattson_entry(self) -> ConfigFlowResult:
        data = dict(self._watts_pending)
        self._watts_pending = {}
        self._watts_devices = []
        return self.async_create_entry(
            title=str(data.get(CONF_UTILITY) or "Watts On"),
            data=data,
            options={
                CONF_AUTO_SYNC: DEFAULT_AUTO_SYNC,
                CONF_AUTO_SYNC_HOUR: DEFAULT_AUTO_SYNC_HOUR,
                CONF_AUTO_SYNC_INTERVAL_HOURS: DEFAULT_AUTO_SYNC_INTERVAL_BY_BACKEND[
                    BACKEND_WATTSON
                ],
                CONF_SYNC_REMINDER: DEFAULT_SYNC_REMINDER_BY_BACKEND[BACKEND_WATTSON],
                CONF_WATTS_ENERGY_UNIT: "auto",
            },
        )

    async def async_step_reconfigure_wattson(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Log in to Watts On again (e.g. after the session expired)."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            client, _devices, expires, error = await self._async_watts_login(user_input)
            if error:
                errors["base"] = error
            else:
                assert client is not None
                try:
                    if entry.unique_id and wattson_unique_id(client.user_id or "") != entry.unique_id:
                        errors["base"] = "wattson_wrong_account"
                    else:
                        updates: dict[str, Any] = {
                            CONF_WATTS_REFRESH_TOKEN: client.refresh_token,
                            CONF_WATTS_USER_ID: client.user_id,
                        }
                        if expires:
                            updates[CONF_WATTS_REFRESH_EXPIRES_AT] = expires
                        cleaned_opts = _options_without_shadowed(entry, ())
                        kwargs: dict[str, Any] = {"data_updates": updates}
                        if cleaned_opts is not None:
                            kwargs["options"] = cleaned_opts
                        return self.async_update_reload_and_abort(entry, **kwargs)
                finally:
                    client.discard()
        login = self._watts_form_login()
        return self.async_show_form(
            step_id="reconfigure_wattson",
            data_schema=self._watts_schema(),
            errors=errors,
            description_placeholders={
                "utility_name": str(entry.data.get(CONF_UTILITY) or entry.title),
                "auth_url": login.url,
                "status_badge": _status_badge(entry.data.get(CONF_UTILITY_STATUS)),
            },
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Allow updating portal URL, MitID User ID, notify service or customer ID."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        current_data = {**entry.data, **entry.options}
        utility_name = str(current_data.get(CONF_UTILITY) or entry.title or "KMD Easy Energy")
        if entry.data.get(CONF_BACKEND) == BACKEND_EFORSYNING:
            return await self.async_step_reconfigure_eforsyning(user_input)
        if entry.data.get(CONF_BACKEND) == BACKEND_WATTSON:
            return await self.async_step_reconfigure_wattson(user_input)
        if entry.data.get(CONF_BACKEND) == BACKEND_WEBTOOLS:
            return await self.async_step_reconfigure_webtools(user_input)
        if entry.data.get(CONF_BACKEND) == BACKEND_VERDO:
            return await self.async_step_reconfigure_verdo(user_input)
        if entry.data.get(CONF_BACKEND) == BACKEND_FORSYNINGONLINE:
            return await self.async_step_reconfigure_forsyningonline(user_input)

        if user_input is not None:
            try:
                portal_url = _normalize_kmd_portal_url(
                    user_input.get(CONF_PORTAL_URL), current_data.get(CONF_PORTAL_URL) or ""
                )
            except ValueError:
                errors[CONF_PORTAL_URL] = "invalid_portal_url"
                portal_url = ""
            if not errors:
                customer_id = _clean_input(user_input.get(CONF_CUSTOMER_ID))
                location_name = _clean_input(user_input.get(CONF_LOCATION_NAME))
                mitid_username = _clean_input(user_input.get(CONF_MITID_USERNAME))
                notify_service = _clean_input(user_input.get(CONF_NOTIFY_SERVICE))

                updates: dict[str, Any] = {
                    CONF_PORTAL_URL: portal_url,
                    CONF_LOCATION_NAME: location_name,
                    CONF_MITID_USERNAME: mitid_username,
                    CONF_NOTIFY_SERVICE: notify_service,
                    CONF_CUSTOMER_ID: customer_id,
                }
                cleaned_opts = _options_without_shadowed(
                    entry,
                    (
                        CONF_PORTAL_URL,
                        CONF_LOCATION_NAME,
                        CONF_MITID_USERNAME,
                        CONF_NOTIFY_SERVICE,
                        CONF_CUSTOMER_ID,
                    ),
                )
                new_uid = unique_id_for(entry.data.get(CONF_UTILITY_ID), portal_url)
                collision, uid_update = self._reconfigure_unique_id_update(entry, new_uid)
                if collision:
                    return self.async_abort(reason="already_configured")
                kwargs: dict[str, Any] = {"data_updates": updates}
                if cleaned_opts is not None:
                    kwargs["options"] = cleaned_opts
                if uid_update is not None:
                    kwargs["unique_id"] = uid_update
                return self.async_update_reload_and_abort(entry, **kwargs)

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_PORTAL_URL,
                    default=current_data.get(CONF_PORTAL_URL, "https://minvarme.kredslob.dk/"),
                ): str,
                vol.Optional(
                    CONF_MITID_USERNAME,
                    default=current_data.get(CONF_MITID_USERNAME, ""),
                ): str,
                vol.Optional(
                    CONF_NOTIFY_SERVICE,
                    default=str(current_data.get(CONF_NOTIFY_SERVICE, "")).replace("notify.", "").strip(),
                ): _notify_service_selector(
                    self.hass, str(current_data.get(CONF_NOTIFY_SERVICE, ""))
                ),
                vol.Optional(
                    CONF_CUSTOMER_ID,
                    default=current_data.get(CONF_CUSTOMER_ID, ""),
                ): str,
                vol.Optional(
                    CONF_LOCATION_NAME,
                    default=current_data.get(CONF_LOCATION_NAME, ""),
                ): str,
            }
        )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "utility_name": utility_name,
                "portal_url": str(current_data.get(CONF_PORTAL_URL, "https://minvarme.kredslob.dk/")),
            },
        )


    async def async_step_reconfigure_eforsyning(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change forbrugernummer / e-mail / password / forsyningid (empty password = keep)."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        data = dict(entry.data)
        if user_input is not None:
            raw_username = _clean_input(user_input.get(CONF_EF_USERNAME))
            _, username = normalize_eforsyning_login(raw_username)
            password = str(user_input.get(CONF_EF_PASSWORD) or "") or str(
                data.get(CONF_EF_PASSWORD) or ""
            )
            supplier_id = _clean_supplier_input(
                user_input.get(CONF_EF_SUPPLIER_ID) or data.get(CONF_EF_SUPPLIER_ID)
            )
            if supplier_id and not is_uuid(supplier_id):
                try:
                    candidates = await async_resolve_supplier_input(
                        async_get_clientsession(self.hass), supplier_id
                    )
                except EforsyningError:
                    errors[CONF_EF_SUPPLIER_ID] = "eforsyning_supplier_lookup_failed"
                else:
                    if len(candidates) == 1:
                        supplier_id = candidates[0]["supplier_id"]
                    else:
                        errors[CONF_EF_SUPPLIER_ID] = "eforsyning_supplier_lookup_failed"
            if not errors:
                new_uid = eforsyning_unique_id(supplier_id, username)
                collision, uid_update = self._reconfigure_unique_id_update(entry, new_uid)
                if collision:
                    return self.async_abort(reason="already_configured")
                try:
                    installs = await async_validate_eforsyning(
                        self.hass, username, password, supplier_id
                    )
                except EforsyningLoginError:
                    errors["base"] = "invalid_auth"
                except EforsyningError:
                    errors["base"] = "cannot_connect"
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Unexpected E|Forsyning error during reconfigure")
                    errors["base"] = "unknown"
                else:
                    updates: dict[str, Any] = {
                        CONF_EF_USERNAME: username,
                        CONF_EF_PASSWORD: password,
                        CONF_EF_SUPPLIER_ID: supplier_id,
                    }
                    if (
                        len(installs) == 1
                        and installs[0].get("InstallationNr") is not None
                        and not data.get(CONF_EF_INSTALLATION_ID)
                    ):
                        updates[CONF_EF_INSTALLATION_ID] = str(installs[0]["InstallationNr"])
                    cleaned_opts = _options_without_shadowed(entry, ())
                    kwargs: dict[str, Any] = {"data_updates": updates}
                    if cleaned_opts is not None:
                        kwargs["options"] = cleaned_opts
                    if uid_update is not None:
                        kwargs["unique_id"] = uid_update
                    return self.async_update_reload_and_abort(entry, **kwargs)
        schema = vol.Schema(
            {
                vol.Required(CONF_EF_USERNAME, default=str(data.get(CONF_EF_USERNAME) or "")): str,
                vol.Optional(CONF_EF_PASSWORD, default=""): _PASSWORD_SELECTOR,
                vol.Required(
                    CONF_EF_SUPPLIER_ID, default=str(data.get(CONF_EF_SUPPLIER_ID) or "")
                ): str,
            }
        )
        return self.async_show_form(
            step_id="reconfigure_eforsyning",
            data_schema=schema,
            errors=errors,
            description_placeholders={"utility_name": str(data.get(CONF_UTILITY) or entry.title)},
        )

    # ------------------------------------------------------------------
    # KMD EnergyKey / Webtools 3: username + password, no MitID
    # ------------------------------------------------------------------
    async def async_step_webtools(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Webtools 3: portal URL (if custom), username, and password."""
        errors: dict[str, str] = {}
        u = self._selected_utility
        preset_url = str(u.get("portal_url") or "").strip()
        is_custom = u.get("id") == CUSTOM_WEBTOOLS["id"] or not preset_url.startswith("http")

        if user_input is not None:
            username = _clean_input(user_input.get(CONF_WT_USERNAME))
            password = str(user_input.get(CONF_WT_PASSWORD) or "")
            raw_url = _clean_input(user_input.get(CONF_PORTAL_URL) or preset_url)
            location_name = _clean_input(user_input.get(CONF_LOCATION_NAME) or u.get("city"))
            if not username or not password:
                errors["base"] = "webtools_missing"
            elif not raw_url or raw_url in ("https://", "http://"):
                errors[CONF_PORTAL_URL] = "webtools_portal_required"
            else:
                try:
                    portal_url = normalize_webtools_url(raw_url)
                except WebtoolsError:
                    errors[CONF_PORTAL_URL] = "webtools_portal_required"
                    portal_url = raw_url
                if not errors:
                    await self.async_set_unique_id(webtools_unique_id(portal_url, username))
                    self._abort_if_unique_id_configured()
                    try:
                        meters = await async_validate_webtools(
                            self.hass, portal_url, username, password
                        )
                    except WebtoolsLoginError:
                        errors["base"] = "webtools_invalid_auth"
                    except WebtoolsError:
                        errors["base"] = "webtools_cannot_connect"
                    except Exception:  # noqa: BLE001
                        _LOGGER.exception("Unexpected Webtools error during setup")
                        errors["base"] = "unknown"
                    else:
                        if not meters:
                            errors["base"] = "webtools_no_heat_meter"
                        else:
                            self._wt_pending = {
                                CONF_BACKEND: BACKEND_WEBTOOLS,
                                CONF_UTILITY: u.get("name") or "KMD EnergyKey / Webtools",
                                CONF_UTILITY_ID: u.get("id", CUSTOM_WEBTOOLS["id"]),
                                CONF_UTILITY_STATUS: u.get("status", "pending_test"),
                                CONF_PORTAL_URL: portal_url,
                                CONF_LOCATION_NAME: location_name,
                                CONF_WT_USERNAME: username,
                                CONF_WT_PASSWORD: password,
                            }
                            if u.get("latitude") is not None:
                                self._wt_pending[CONF_UTILITY_LATITUDE] = u["latitude"]
                                self._wt_pending[CONF_UTILITY_LONGITUDE] = u["longitude"]
                            self._wt_meters = meters
                            if len(meters) > 1:
                                return await self.async_step_webtools_meter()
                            self._wt_pending[CONF_WT_ITEM_ID] = meters[0]["id"]
                            self._wt_pending[CONF_WT_ITEM_CATEGORY] = meters[0].get(
                                "category", DEFAULT_WT_ITEM_CATEGORY
                            )
                            return self._create_webtools_entry()

        fields: dict[Any, Any] = {
            vol.Required(CONF_WT_USERNAME, default=""): str,
            vol.Required(CONF_WT_PASSWORD): _PASSWORD_SELECTOR,
        }
        if is_custom:
            fields[vol.Required(CONF_PORTAL_URL, default=preset_url or "https://")] = str
        fields[vol.Optional(CONF_LOCATION_NAME, default=u.get("city", ""))] = str
        return self.async_show_form(
            step_id="webtools",
            data_schema=vol.Schema(fields),
            errors=errors,
            description_placeholders={
                "utility_name": str(u.get("name") or "KMD EnergyKey / Webtools"),
                "portal_url": preset_url or "https://webtools.frb-forsyning.dk/",
                "status_badge": _status_badge(u.get("status")),
            },
        )

    async def async_step_webtools_meter(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the district heating meter when the Webtools account has more than one."""
        if user_input is not None:
            chosen_id = str(user_input[CONF_WT_ITEM_ID])
            chosen = next((m for m in self._wt_meters if m["id"] == chosen_id), None)
            self._wt_pending[CONF_WT_ITEM_ID] = chosen_id
            self._wt_pending[CONF_WT_ITEM_CATEGORY] = (
                chosen.get("category", DEFAULT_WT_ITEM_CATEGORY)
                if chosen
                else DEFAULT_WT_ITEM_CATEGORY
            )
            return self._create_webtools_entry()
        options = [
            SelectOptionDict(value=str(m["id"]), label=_webtools_meter_label(i, m))
            for i, m in enumerate(self._wt_meters, 1)
        ]
        return self.async_show_form(
            step_id="webtools_meter",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_WT_ITEM_ID, default=options[0]["value"]): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                    )
                }
            ),
        )

    def _create_webtools_entry(self) -> ConfigFlowResult:
        data = dict(self._wt_pending)
        self._wt_pending = {}
        self._wt_meters = []
        return self.async_create_entry(
            title=str(data.get(CONF_UTILITY) or "KMD EnergyKey / Webtools"),
            data=data,
            options={
                CONF_AUTO_SYNC: DEFAULT_AUTO_SYNC,
                CONF_AUTO_SYNC_HOUR: DEFAULT_AUTO_SYNC_HOUR,
                CONF_SYNC_REMINDER: DEFAULT_SYNC_REMINDER_BY_BACKEND[BACKEND_WEBTOOLS],
            },
        )

    async def async_step_reconfigure_webtools(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Update Webtools username, password (empty = keep) or portal URL."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        data = dict(entry.data)
        if user_input is not None:
            username = _clean_input(user_input.get(CONF_WT_USERNAME))
            password = str(user_input.get(CONF_WT_PASSWORD) or "") or str(
                data.get(CONF_WT_PASSWORD) or ""
            )
            raw_url = _clean_input(user_input.get(CONF_PORTAL_URL) or data.get(CONF_PORTAL_URL))
            if not username or not password:
                errors["base"] = "webtools_missing"
            else:
                try:
                    portal_url = normalize_webtools_url(raw_url)
                except WebtoolsError:
                    errors[CONF_PORTAL_URL] = "webtools_portal_required"
                    portal_url = raw_url
                if not errors:
                    new_uid = webtools_unique_id(portal_url, username)
                    collision, uid_update = self._reconfigure_unique_id_update(entry, new_uid)
                    if collision:
                        return self.async_abort(reason="already_configured")
                    try:
                        meters = await async_validate_webtools(
                            self.hass, portal_url, username, password
                        )
                    except WebtoolsLoginError:
                        errors["base"] = "webtools_invalid_auth"
                    except WebtoolsError:
                        errors["base"] = "webtools_cannot_connect"
                    except Exception:  # noqa: BLE001
                        _LOGGER.exception("Unexpected Webtools error during reconfigure")
                        errors["base"] = "unknown"
                    else:
                        if not meters:
                            errors["base"] = "webtools_no_heat_meter"
                        else:
                            updates: dict[str, Any] = {
                                CONF_WT_USERNAME: username,
                                CONF_WT_PASSWORD: password,
                                CONF_PORTAL_URL: portal_url,
                            }
                            if not data.get(CONF_WT_ITEM_ID):
                                updates[CONF_WT_ITEM_ID] = meters[0]["id"]
                                updates[CONF_WT_ITEM_CATEGORY] = meters[0].get(
                                    "category", DEFAULT_WT_ITEM_CATEGORY
                                )
                            cleaned_opts = _options_without_shadowed(entry, (CONF_PORTAL_URL,))
                            kwargs: dict[str, Any] = {"data_updates": updates}
                            if cleaned_opts is not None:
                                kwargs["options"] = cleaned_opts
                            if uid_update is not None:
                                kwargs["unique_id"] = uid_update
                            return self.async_update_reload_and_abort(entry, **kwargs)
        schema = vol.Schema(
            {
                vol.Required(CONF_WT_USERNAME, default=str(data.get(CONF_WT_USERNAME) or "")): str,
                vol.Optional(CONF_WT_PASSWORD, default=""): _PASSWORD_SELECTOR,
                vol.Required(
                    CONF_PORTAL_URL, default=str(data.get(CONF_PORTAL_URL) or "https://")
                ): str,
            }
        )
        return self.async_show_form(
            step_id="reconfigure_webtools",
            data_schema=schema,
            errors=errors,
            description_placeholders={"utility_name": str(data.get(CONF_UTILITY) or entry.title)},
        )

    # ------------------------------------------------------------------
    # Verdo Selvbetjening: choose MitID or Email + Password
    # ------------------------------------------------------------------
    async def async_step_verdo_auth_method(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 2 for Verdo: pick MitID or Email + Password login."""
        u = self._selected_utility
        if user_input is not None:
            method = str(user_input.get(CONF_VERDO_AUTH_METHOD) or VERDO_AUTH_MITID).strip().lower()
            if method == VERDO_AUTH_PASSWORD:
                return await self.async_step_verdo_password()
            return await self.async_step_verdo_mitid()

        options = [
            SelectOptionDict(
                value=VERDO_AUTH_MITID,
                label="MitID (QR / engangskode direkte i Home Assistant)",
            ),
            SelectOptionDict(
                value=VERDO_AUTH_PASSWORD,
                label="E-mail + adgangskode (automatisk daglig synkronisering)",
            ),
        ]
        return self.async_show_form(
            step_id="verdo_auth_method",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_VERDO_AUTH_METHOD, default=VERDO_AUTH_MITID): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
                    )
                }
            ),
            description_placeholders={
                "utility_name": str(u.get("name") or "Verdo Varme"),
                "portal_url": str(u.get("portal_url") or VERDO_DEFAULT_PORTAL_URL),
                "status_badge": _status_badge(u.get("status")),
                "notes": str(u.get("notes") or ""),
            },
        )

    async def async_step_verdo_mitid(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Verdo Selvbetjening setup with MitID (no password stored)."""
        u = self._selected_utility
        portal_url = normalize_verdo_url(str(u.get("portal_url") or VERDO_DEFAULT_PORTAL_URL))
        if user_input is not None:
            location_name = _clean_input(user_input.get(CONF_LOCATION_NAME) or u.get("city"))
            mitid_username = _clean_input(user_input.get(CONF_MITID_USERNAME))
            notify_service = _clean_input(user_input.get(CONF_NOTIFY_SERVICE))

            entry_data: dict[str, Any] = {
                CONF_BACKEND: BACKEND_VERDO,
                CONF_VERDO_AUTH_METHOD: VERDO_AUTH_MITID,
                CONF_UTILITY: u.get("name") or "Verdo Varme",
                CONF_UTILITY_ID: u.get("id", "verdo-randers"),
                CONF_UTILITY_STATUS: u.get("status", "pending_test"),
                CONF_PORTAL_URL: portal_url,
                CONF_LOCATION_NAME: location_name,
            }
            if mitid_username:
                entry_data[CONF_MITID_USERNAME] = mitid_username
            if notify_service:
                entry_data[CONF_NOTIFY_SERVICE] = notify_service
            if u.get("latitude") is not None:
                entry_data[CONF_UTILITY_LATITUDE] = u["latitude"]
                entry_data[CONF_UTILITY_LONGITUDE] = u["longitude"]

            await self._async_set_entry_unique_id(
                entry_data[CONF_UTILITY_ID], entry_data[CONF_PORTAL_URL]
            )
            return self.async_create_entry(
                title=entry_data[CONF_UTILITY],
                data=entry_data,
            )

        schema = vol.Schema(
            {
                vol.Optional(CONF_MITID_USERNAME, default=""): str,
                vol.Optional(CONF_NOTIFY_SERVICE, default=""): _notify_service_selector(self.hass),
                vol.Optional(CONF_LOCATION_NAME, default=u.get("city", "")): str,
            }
        )
        return self.async_show_form(
            step_id="verdo_mitid",
            data_schema=schema,
            description_placeholders={
                "utility_name": str(u.get("name") or "Verdo Varme"),
                "portal_url": portal_url,
                "status_badge": _status_badge(u.get("status")),
            },
        )

    async def async_step_verdo_password(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Verdo Selvbetjening setup with email + password (supports auto-sync)."""
        errors: dict[str, str] = {}
        u = self._selected_utility
        portal_url = normalize_verdo_url(str(u.get("portal_url") or VERDO_DEFAULT_PORTAL_URL))
        if user_input is not None:
            username = _clean_input(user_input.get(CONF_VERDO_USERNAME))
            password = str(user_input.get(CONF_VERDO_PASSWORD) or "")
            location_name = _clean_input(user_input.get(CONF_LOCATION_NAME) or u.get("city"))
            if not username or not password:
                errors["base"] = "verdo_missing"
            else:
                await self.async_set_unique_id(
                    verdo_unique_id(str(u.get("id") or "verdo"), username)
                )
                self._abort_if_unique_id_configured()
                try:
                    contracts = await async_validate_verdo_password(
                        self.hass, portal_url, username, password
                    )
                except VerdoLoginError:
                    errors["base"] = "verdo_invalid_auth"
                except VerdoError:
                    errors["base"] = "verdo_cannot_connect"
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Unexpected Verdo error during setup")
                    errors["base"] = "unknown"
                else:
                    if not contracts:
                        errors["base"] = "verdo_no_heat_contract"
                    else:
                        self._verdo_pending = {
                            CONF_BACKEND: BACKEND_VERDO,
                            CONF_VERDO_AUTH_METHOD: VERDO_AUTH_PASSWORD,
                            CONF_UTILITY: u.get("name") or "Verdo Varme",
                            CONF_UTILITY_ID: u.get("id", "verdo-randers"),
                            CONF_UTILITY_STATUS: u.get("status", "pending_test"),
                            CONF_PORTAL_URL: portal_url,
                            CONF_LOCATION_NAME: location_name,
                            CONF_VERDO_USERNAME: username,
                            CONF_VERDO_PASSWORD: password,
                        }
                        if u.get("latitude") is not None:
                            self._verdo_pending[CONF_UTILITY_LATITUDE] = u["latitude"]
                            self._verdo_pending[CONF_UTILITY_LONGITUDE] = u["longitude"]
                        self._verdo_contracts = contracts
                        if len(contracts) > 1:
                            return await self.async_step_verdo_contract()
                        self._verdo_pending[CONF_VERDO_CID] = contracts[0]["cid"]
                        self._verdo_pending[CONF_VERDO_CONTRACT] = contracts[0]["contract"]
                        return self._create_verdo_password_entry()

        schema = vol.Schema(
            {
                vol.Required(CONF_VERDO_USERNAME, default=""): str,
                vol.Required(CONF_VERDO_PASSWORD): _PASSWORD_SELECTOR,
                vol.Optional(CONF_LOCATION_NAME, default=u.get("city", "")): str,
            }
        )
        return self.async_show_form(
            step_id="verdo_password",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "utility_name": str(u.get("name") or "Verdo Varme"),
                "portal_url": portal_url,
                "status_badge": _status_badge(u.get("status")),
            },
        )

    async def async_step_verdo_contract(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the district heating contract when the Verdo account has more than one."""
        if user_input is not None:
            chosen_cid = str(user_input[CONF_VERDO_CID])
            chosen = next((c for c in self._verdo_contracts if c["cid"] == chosen_cid), None)
            self._verdo_pending[CONF_VERDO_CID] = chosen_cid
            if chosen:
                self._verdo_pending[CONF_VERDO_CONTRACT] = chosen["contract"]
            return self._create_verdo_password_entry()
        options = [
            SelectOptionDict(value=str(c["cid"]), label=_verdo_contract_label(i, c))
            for i, c in enumerate(self._verdo_contracts, 1)
        ]
        return self.async_show_form(
            step_id="verdo_contract",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_VERDO_CID, default=options[0]["value"]): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                    )
                }
            ),
        )

    def _create_verdo_password_entry(self) -> ConfigFlowResult:
        data = dict(self._verdo_pending)
        self._verdo_pending = {}
        self._verdo_contracts = []
        return self.async_create_entry(
            title=str(data.get(CONF_UTILITY) or "Verdo Varme"),
            data=data,
            options={
                CONF_AUTO_SYNC: DEFAULT_AUTO_SYNC,
                CONF_AUTO_SYNC_HOUR: DEFAULT_AUTO_SYNC_HOUR,
                CONF_SYNC_REMINDER: False,
            },
        )

    async def async_step_reconfigure_verdo(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Update Verdo auth method (MitID vs email+password) and credentials."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        data = dict(entry.data)
        portal_url = normalize_verdo_url(str(data.get(CONF_PORTAL_URL) or VERDO_DEFAULT_PORTAL_URL))
        cur_method = str(data.get(CONF_VERDO_AUTH_METHOD) or VERDO_AUTH_MITID).strip().lower()

        if user_input is not None:
            method = str(user_input.get(CONF_VERDO_AUTH_METHOD) or cur_method).strip().lower()
            location_name = _clean_input(user_input.get(CONF_LOCATION_NAME) or data.get(CONF_LOCATION_NAME))
            if method == VERDO_AUTH_PASSWORD:
                username = _clean_input(user_input.get(CONF_VERDO_USERNAME))
                password = str(user_input.get(CONF_VERDO_PASSWORD) or "") or str(
                    data.get(CONF_VERDO_PASSWORD) or ""
                )
                if not username or not password:
                    errors["base"] = "verdo_missing"
                else:
                    new_uid = verdo_unique_id(str(data.get(CONF_UTILITY_ID) or "verdo"), username)
                    collision, uid_update = self._reconfigure_unique_id_update(entry, new_uid)
                    if collision:
                        return self.async_abort(reason="already_configured")
                    try:
                        contracts = await async_validate_verdo_password(
                            self.hass, portal_url, username, password
                        )
                    except VerdoLoginError:
                        errors["base"] = "verdo_invalid_auth"
                    except VerdoError:
                        errors["base"] = "verdo_cannot_connect"
                    except Exception:  # noqa: BLE001
                        _LOGGER.exception("Unexpected Verdo error during reconfigure")
                        errors["base"] = "unknown"
                    else:
                        if not contracts:
                            errors["base"] = "verdo_no_heat_contract"
                        else:
                            updates: dict[str, Any] = {
                                CONF_VERDO_AUTH_METHOD: VERDO_AUTH_PASSWORD,
                                CONF_VERDO_USERNAME: username,
                                CONF_VERDO_PASSWORD: password,
                                CONF_LOCATION_NAME: location_name,
                            }
                            if not data.get(CONF_VERDO_CID):
                                updates[CONF_VERDO_CID] = contracts[0]["cid"]
                                updates[CONF_VERDO_CONTRACT] = contracts[0]["contract"]
                            new_opts = _options_without_shadowed(
                                entry,
                                (
                                    CONF_PORTAL_URL,
                                    CONF_LOCATION_NAME,
                                    CONF_MITID_USERNAME,
                                    CONF_NOTIFY_SERVICE,
                                ),
                            )
                            if cur_method != VERDO_AUTH_PASSWORD:
                                new_opts = dict(new_opts if new_opts is not None else entry.options)
                                new_opts.setdefault(CONF_AUTO_SYNC, DEFAULT_AUTO_SYNC)
                                new_opts.setdefault(CONF_AUTO_SYNC_HOUR, DEFAULT_AUTO_SYNC_HOUR)
                                new_opts[CONF_SYNC_REMINDER] = False
                            kwargs: dict[str, Any] = {"data_updates": updates}
                            if new_opts is not None:
                                kwargs["options"] = new_opts
                            if uid_update is not None:
                                kwargs["unique_id"] = uid_update
                            return self.async_update_reload_and_abort(entry, **kwargs)
            else:
                new_uid = unique_id_for(
                    str(data.get(CONF_UTILITY_ID) or "verdo-randers"), portal_url
                )
                collision, uid_update = self._reconfigure_unique_id_update(entry, new_uid)
                if collision:
                    return self.async_abort(reason="already_configured")
                mitid_username = _clean_input(user_input.get(CONF_MITID_USERNAME))
                notify_service = _clean_input(user_input.get(CONF_NOTIFY_SERVICE))
                updates = {
                    CONF_VERDO_AUTH_METHOD: VERDO_AUTH_MITID,
                    CONF_MITID_USERNAME: mitid_username,
                    CONF_NOTIFY_SERVICE: notify_service,
                    CONF_LOCATION_NAME: location_name,
                    CONF_VERDO_PASSWORD: "",
                }
                new_opts = _options_without_shadowed(
                    entry,
                    (
                        CONF_PORTAL_URL,
                        CONF_LOCATION_NAME,
                        CONF_MITID_USERNAME,
                        CONF_NOTIFY_SERVICE,
                    ),
                )
                if cur_method != VERDO_AUTH_MITID:
                    new_opts = dict(new_opts if new_opts is not None else entry.options)
                    new_opts[CONF_SYNC_REMINDER] = True
                kwargs = {"data_updates": updates}
                if new_opts is not None:
                    kwargs["options"] = new_opts
                if uid_update is not None:
                    kwargs["unique_id"] = uid_update
                return self.async_update_reload_and_abort(entry, **kwargs)

        method_options = [
            SelectOptionDict(
                value=VERDO_AUTH_MITID,
                label="MitID (QR / engangskode direkte i Home Assistant)",
            ),
            SelectOptionDict(
                value=VERDO_AUTH_PASSWORD,
                label="E-mail + adgangskode (automatisk daglig synkronisering)",
            ),
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_VERDO_AUTH_METHOD, default=cur_method): SelectSelector(
                    SelectSelectorConfig(options=method_options, mode=SelectSelectorMode.DROPDOWN)
                ),
                vol.Optional(
                    CONF_MITID_USERNAME, default=str(data.get(CONF_MITID_USERNAME) or "")
                ): str,
                vol.Optional(
                    CONF_NOTIFY_SERVICE,
                    default=str(data.get(CONF_NOTIFY_SERVICE, "")).replace("notify.", "").strip(),
                ): _notify_service_selector(
                    self.hass, str(data.get(CONF_NOTIFY_SERVICE, ""))
                ),
                vol.Optional(
                    CONF_VERDO_USERNAME, default=str(data.get(CONF_VERDO_USERNAME) or "")
                ): str,
                vol.Optional(CONF_VERDO_PASSWORD, default=""): _PASSWORD_SELECTOR,
                vol.Optional(
                    CONF_LOCATION_NAME, default=str(data.get(CONF_LOCATION_NAME) or "")
                ): str,
            }
        )
        return self.async_show_form(
            step_id="reconfigure_verdo",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "utility_name": str(data.get(CONF_UTILITY) or entry.title),
                "portal_url": portal_url,
            },
        )

    # ------------------------------------------------------------------
    # Forsyning Online (365Portal, e.g. Guldborgsund Forsyning — #155)
    # ------------------------------------------------------------------
    async def async_step_forsyningonline_auth_method(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 2 for Forsyning Online: pick Username+Password or MitID."""
        u = self._selected_utility
        if user_input is not None:
            method = str(user_input.get(CONF_FO_AUTH_METHOD) or FO_AUTH_PASSWORD).strip().lower()
            if method == FO_AUTH_MITID:
                return await self.async_step_forsyningonline_mitid()
            return await self.async_step_forsyningonline_password()

        options = [
            SelectOptionDict(
                value=FO_AUTH_PASSWORD,
                label="Brugernavn + adgangskode (automatisk daglig synkronisering)",
            ),
            SelectOptionDict(
                value=FO_AUTH_MITID,
                label="MitID (QR / engangskode direkte i Home Assistant)",
            ),
        ]
        return self.async_show_form(
            step_id="forsyningonline_auth_method",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_FO_AUTH_METHOD, default=FO_AUTH_PASSWORD): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
                    )
                }
            ),
            description_placeholders={
                "utility_name": str(u.get("name") or "Guldborgsund Forsyning"),
                "portal_url": str(u.get("portal_url") or FORSYNINGONLINE_DEFAULT_PORTAL_URL),
                "status_badge": _status_badge(u.get("status")),
                "notes": str(u.get("notes") or ""),
            },
        )

    async def async_step_forsyningonline_mitid(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Forsyning Online setup with MitID (no password stored)."""
        u = self._selected_utility
        portal_url = normalize_forsyningonline_url(
            str(u.get("portal_url") or FORSYNINGONLINE_DEFAULT_PORTAL_URL)
        )
        prefix = extract_forsyningonline_prefix(portal_url, u.get("forsyningonline_prefix"))
        if user_input is not None:
            location_name = _clean_input(user_input.get(CONF_LOCATION_NAME) or u.get("city"))
            mitid_username = _clean_input(user_input.get(CONF_MITID_USERNAME))
            notify_service = _clean_input(user_input.get(CONF_NOTIFY_SERVICE))

            entry_data: dict[str, Any] = {
                CONF_BACKEND: BACKEND_FORSYNINGONLINE,
                CONF_FO_AUTH_METHOD: FO_AUTH_MITID,
                CONF_FO_PREFIX: prefix,
                CONF_UTILITY: u.get("name") or "Guldborgsund Forsyning",
                CONF_UTILITY_ID: u.get("id", "guldborgsund-forsyning"),
                CONF_UTILITY_STATUS: u.get("status", "pending_test"),
                CONF_PORTAL_URL: portal_url,
                CONF_LOCATION_NAME: location_name,
            }
            if mitid_username:
                entry_data[CONF_MITID_USERNAME] = mitid_username
            if notify_service:
                entry_data[CONF_NOTIFY_SERVICE] = notify_service
            if u.get("latitude") is not None:
                entry_data[CONF_UTILITY_LATITUDE] = u["latitude"]
                entry_data[CONF_UTILITY_LONGITUDE] = u["longitude"]

            await self._async_set_entry_unique_id(
                entry_data[CONF_UTILITY_ID], entry_data[CONF_PORTAL_URL]
            )
            return self.async_create_entry(
                title=entry_data[CONF_UTILITY],
                data=entry_data,
            )

        schema = vol.Schema(
            {
                vol.Optional(CONF_MITID_USERNAME, default=""): str,
                vol.Optional(CONF_NOTIFY_SERVICE, default=""): _notify_service_selector(self.hass),
                vol.Optional(CONF_LOCATION_NAME, default=u.get("city", "")): str,
            }
        )
        return self.async_show_form(
            step_id="forsyningonline_mitid",
            data_schema=schema,
            description_placeholders={
                "utility_name": str(u.get("name") or "Guldborgsund Forsyning"),
                "portal_url": portal_url,
                "status_badge": _status_badge(u.get("status")),
            },
        )

    async def async_step_forsyningonline_password(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Forsyning Online setup with username + password (supports auto-sync)."""
        errors: dict[str, str] = {}
        u = self._selected_utility
        portal_url = normalize_forsyningonline_url(
            str(u.get("portal_url") or FORSYNINGONLINE_DEFAULT_PORTAL_URL)
        )
        prefix = extract_forsyningonline_prefix(portal_url, u.get("forsyningonline_prefix"))
        if user_input is not None:
            username = _clean_input(user_input.get(CONF_FO_USERNAME))
            password = str(user_input.get(CONF_FO_PASSWORD) or "")
            location_name = _clean_input(user_input.get(CONF_LOCATION_NAME) or u.get("city"))
            if not username or not password:
                errors["base"] = "fo_missing"
            else:
                await self.async_set_unique_id(
                    forsyningonline_unique_id(str(u.get("id") or "forsyningonline"), username)
                )
                self._abort_if_unique_id_configured()
                try:
                    locations = await async_validate_forsyningonline_password(
                        self.hass, portal_url, username, password, prefix=prefix
                    )
                except ForsyningOnlineLoginError:
                    errors["base"] = "fo_invalid_auth"
                except ForsyningOnlineError:
                    errors["base"] = "fo_cannot_connect"
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Unexpected Forsyning Online error during setup")
                    errors["base"] = "unknown"
                else:
                    self._fo_pending = {
                        CONF_BACKEND: BACKEND_FORSYNINGONLINE,
                        CONF_FO_AUTH_METHOD: FO_AUTH_PASSWORD,
                        CONF_FO_PREFIX: prefix,
                        CONF_UTILITY: u.get("name") or "Guldborgsund Forsyning",
                        CONF_UTILITY_ID: u.get("id", "guldborgsund-forsyning"),
                        CONF_UTILITY_STATUS: u.get("status", "pending_test"),
                        CONF_PORTAL_URL: portal_url,
                        CONF_LOCATION_NAME: location_name,
                        CONF_FO_USERNAME: username,
                        CONF_FO_PASSWORD: password,
                    }
                    if u.get("latitude") is not None:
                        self._fo_pending[CONF_UTILITY_LATITUDE] = u["latitude"]
                        self._fo_pending[CONF_UTILITY_LONGITUDE] = u["longitude"]
                    self._fo_locations = locations
                    if len(locations) > 1:
                        return await self.async_step_forsyningonline_location()
                    if locations:
                        self._fo_pending[CONF_FO_LOCATION_GUID] = locations[0]["locationGuid"]
                        self._fo_pending[CONF_FO_RELATION_ID] = locations[0].get("relationId") or ""
                    # 0 locations proceeds gracefully into Probe-Mode!
                    return self._create_forsyningonline_password_entry()

        schema = vol.Schema(
            {
                vol.Required(CONF_FO_USERNAME, default=""): str,
                vol.Required(CONF_FO_PASSWORD): _PASSWORD_SELECTOR,
                vol.Optional(CONF_LOCATION_NAME, default=u.get("city", "")): str,
            }
        )
        return self.async_show_form(
            step_id="forsyningonline_password",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "utility_name": str(u.get("name") or "Guldborgsund Forsyning"),
                "portal_url": portal_url,
                "status_badge": _status_badge(u.get("status")),
            },
        )

    async def async_step_forsyningonline_location(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the supply location when the Forsyning Online account has more than one."""
        if user_input is not None:
            chosen_guid = str(user_input[CONF_FO_LOCATION_GUID])
            chosen = next(
                (loc for loc in self._fo_locations if loc["locationGuid"] == chosen_guid),
                None,
            )
            self._fo_pending[CONF_FO_LOCATION_GUID] = chosen_guid
            if chosen:
                self._fo_pending[CONF_FO_RELATION_ID] = chosen.get("relationId") or ""
            return self._create_forsyningonline_password_entry()

        options = [
            SelectOptionDict(value=str(loc["locationGuid"]), label=_fo_location_label(i, loc))
            for i, loc in enumerate(self._fo_locations, 1)
        ]
        return self.async_show_form(
            step_id="forsyningonline_location",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_FO_LOCATION_GUID, default=options[0]["value"]
                    ): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                    )
                }
            ),
        )

    def _create_forsyningonline_password_entry(self) -> ConfigFlowResult:
        data = dict(self._fo_pending)
        self._fo_pending = {}
        self._fo_locations = []
        return self.async_create_entry(
            title=str(data.get(CONF_UTILITY) or "Guldborgsund Forsyning"),
            data=data,
            options={
                CONF_AUTO_SYNC: DEFAULT_AUTO_SYNC,
                CONF_AUTO_SYNC_HOUR: DEFAULT_AUTO_SYNC_HOUR,
                CONF_SYNC_REMINDER: False,
            },
        )

    async def async_step_reconfigure_forsyningonline(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Update Forsyning Online auth method (Password vs MitID) and credentials."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        data = dict(entry.data)
        portal_url = normalize_forsyningonline_url(
            str(data.get(CONF_PORTAL_URL) or FORSYNINGONLINE_DEFAULT_PORTAL_URL)
        )
        prefix = extract_forsyningonline_prefix(portal_url, data.get(CONF_FO_PREFIX))
        cur_method = str(data.get(CONF_FO_AUTH_METHOD) or FO_AUTH_PASSWORD).strip().lower()

        if user_input is not None:
            method = str(user_input.get(CONF_FO_AUTH_METHOD) or cur_method).strip().lower()
            location_name = _clean_input(
                user_input.get(CONF_LOCATION_NAME) or data.get(CONF_LOCATION_NAME)
            )
            if method == FO_AUTH_PASSWORD:
                username = _clean_input(user_input.get(CONF_FO_USERNAME))
                password = str(user_input.get(CONF_FO_PASSWORD) or "") or str(
                    data.get(CONF_FO_PASSWORD) or ""
                )
                if not username or not password:
                    errors["base"] = "fo_missing"
                else:
                    new_uid = forsyningonline_unique_id(
                        str(data.get(CONF_UTILITY_ID) or "forsyningonline"), username
                    )
                    collision, uid_update = self._reconfigure_unique_id_update(entry, new_uid)
                    if collision:
                        return self.async_abort(reason="already_configured")
                    try:
                        locations = await async_validate_forsyningonline_password(
                            self.hass, portal_url, username, password, prefix=prefix
                        )
                    except ForsyningOnlineLoginError:
                        errors["base"] = "fo_invalid_auth"
                    except ForsyningOnlineError:
                        errors["base"] = "fo_cannot_connect"
                    except Exception:  # noqa: BLE001
                        _LOGGER.exception("Unexpected Forsyning Online error during reconfigure")
                        errors["base"] = "unknown"
                    else:
                        updates: dict[str, Any] = {
                            CONF_FO_AUTH_METHOD: FO_AUTH_PASSWORD,
                            CONF_FO_PREFIX: prefix,
                            CONF_FO_USERNAME: username,
                            CONF_FO_PASSWORD: password,
                            CONF_LOCATION_NAME: location_name,
                        }
                        if locations and not data.get(CONF_FO_LOCATION_GUID):
                            updates[CONF_FO_LOCATION_GUID] = locations[0]["locationGuid"]
                            updates[CONF_FO_RELATION_ID] = locations[0].get("relationId") or ""
                        new_opts = _options_without_shadowed(
                            entry,
                            (
                                CONF_PORTAL_URL,
                                CONF_LOCATION_NAME,
                                CONF_MITID_USERNAME,
                                CONF_NOTIFY_SERVICE,
                            ),
                        )
                        if cur_method != FO_AUTH_PASSWORD:
                            new_opts = dict(new_opts if new_opts is not None else entry.options)
                            new_opts.setdefault(CONF_AUTO_SYNC, DEFAULT_AUTO_SYNC)
                            new_opts.setdefault(CONF_AUTO_SYNC_HOUR, DEFAULT_AUTO_SYNC_HOUR)
                            new_opts[CONF_SYNC_REMINDER] = False
                        kwargs: dict[str, Any] = {"data_updates": updates}
                        if new_opts is not None:
                            kwargs["options"] = new_opts
                        if uid_update is not None:
                            kwargs["unique_id"] = uid_update
                        return self.async_update_reload_and_abort(entry, **kwargs)
            else:
                new_uid = unique_id_for(
                    str(data.get(CONF_UTILITY_ID) or "guldborgsund-forsyning"), portal_url
                )
                collision, uid_update = self._reconfigure_unique_id_update(entry, new_uid)
                if collision:
                    return self.async_abort(reason="already_configured")
                mitid_username = _clean_input(user_input.get(CONF_MITID_USERNAME))
                notify_service = _clean_input(user_input.get(CONF_NOTIFY_SERVICE))
                updates = {
                    CONF_FO_AUTH_METHOD: FO_AUTH_MITID,
                    CONF_FO_PREFIX: prefix,
                    CONF_MITID_USERNAME: mitid_username,
                    CONF_NOTIFY_SERVICE: notify_service,
                    CONF_LOCATION_NAME: location_name,
                    CONF_FO_PASSWORD: "",
                }
                new_opts = _options_without_shadowed(
                    entry,
                    (
                        CONF_PORTAL_URL,
                        CONF_LOCATION_NAME,
                        CONF_MITID_USERNAME,
                        CONF_NOTIFY_SERVICE,
                    ),
                )
                if cur_method != FO_AUTH_MITID:
                    new_opts = dict(new_opts if new_opts is not None else entry.options)
                    new_opts[CONF_SYNC_REMINDER] = True
                kwargs = {"data_updates": updates}
                if new_opts is not None:
                    kwargs["options"] = new_opts
                if uid_update is not None:
                    kwargs["unique_id"] = uid_update
                return self.async_update_reload_and_abort(entry, **kwargs)

        method_options = [
            SelectOptionDict(
                value=FO_AUTH_PASSWORD,
                label="Brugernavn + adgangskode (automatisk daglig synkronisering)",
            ),
            SelectOptionDict(
                value=FO_AUTH_MITID,
                label="MitID (QR / engangskode direkte i Home Assistant)",
            ),
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_FO_AUTH_METHOD, default=cur_method): SelectSelector(
                    SelectSelectorConfig(options=method_options, mode=SelectSelectorMode.DROPDOWN)
                ),
                vol.Optional(
                    CONF_FO_USERNAME, default=str(data.get(CONF_FO_USERNAME) or "")
                ): str,
                vol.Optional(CONF_FO_PASSWORD, default=""): _PASSWORD_SELECTOR,
                vol.Optional(
                    CONF_MITID_USERNAME, default=str(data.get(CONF_MITID_USERNAME) or "")
                ): str,
                vol.Optional(
                    CONF_NOTIFY_SERVICE,
                    default=str(data.get(CONF_NOTIFY_SERVICE, "")).replace("notify.", "").strip(),
                ): _notify_service_selector(
                    self.hass, str(data.get(CONF_NOTIFY_SERVICE, ""))
                ),
                vol.Optional(
                    CONF_LOCATION_NAME, default=str(data.get(CONF_LOCATION_NAME) or "")
                ): str,
            }
        )
        return self.async_show_form(
            step_id="reconfigure_forsyningonline",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "utility_name": str(data.get(CONF_UTILITY) or entry.title),
                "portal_url": portal_url,
            },
        )


class KMDEasyEnergyOptionsFlow(config_entries.OptionsFlow):
    """Handle options for KMD Easy Energy."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            cleaned, error = _clean_outdoor_options(user_input)
            if error is None:
                # Never store portal_url in options (belongs in entry.data via Reconfigure).
                cleaned.pop(CONF_PORTAL_URL, None)
                if CONF_AUTO_SYNC_INTERVAL_HOURS in cleaned:
                    try:
                        iv = int(cleaned[CONF_AUTO_SYNC_INTERVAL_HOURS])
                    except (TypeError, ValueError):
                        iv = DEFAULT_AUTO_SYNC_INTERVAL_HOURS
                    cleaned[CONF_AUTO_SYNC_INTERVAL_HOURS] = (
                        iv if iv in AUTO_SYNC_INTERVAL_HOURS else DEFAULT_AUTO_SYNC_INTERVAL_HOURS
                    )
                cleaned[CONF_DISABLE_MOTIVATION] = bool(
                    cleaned.get(CONF_DISABLE_MOTIVATION, False)
                )
                bonus_val = float(cleaned.get(CONF_BONUS_TEMP) or 0.0)
                penalty_val = float(cleaned.get(CONF_PENALTY_TEMP) or 0.0)
                if not cleaned[CONF_DISABLE_MOTIVATION] and bonus_val > 0 and penalty_val <= 0:
                    cleaned[CONF_PENALTY_TEMP] = bonus_val
                supply = str(cleaned.get(CONF_KMD_SUPPLY) or "").strip()
                if supply:
                    from .kmd_supply import parse_supply_key

                    cleaned[CONF_KMD_SUPPLY] = supply
                    cid, mp = parse_supply_key(supply)
                    if cid:
                        cleaned[CONF_CUSTOMER_ID] = cid
                    if mp:
                        cleaned[CONF_MEASUREMENT_POINT_ID] = mp
                else:
                    cleaned.pop(CONF_KMD_SUPPLY, None)
                return self.async_create_entry(title="", data=cleaned)
            errors["base"] = error

        opts = {**self.config_entry.data, **self.config_entry.options}
        # Only an explicit options override is a user location; utility
        # coordinates in entry.data are metadata and never pre-filled.
        explicit = self.config_entry.options
        if user_input is not None:
            explicit = {**explicit, **user_input}
        backend = str(self.config_entry.data.get(CONF_BACKEND) or BACKEND_KMD)
        verdo_password_mode = (
            backend == BACKEND_VERDO
            and str(opts.get(CONF_VERDO_AUTH_METHOD, VERDO_AUTH_MITID)).strip().lower()
            == VERDO_AUTH_PASSWORD
        )
        fo_password_mode = (
            backend == BACKEND_FORSYNINGONLINE
            and str(opts.get(CONF_FO_AUTH_METHOD, FO_AUTH_PASSWORD)).strip().lower()
            == FO_AUTH_PASSWORD
        )
        uses_mitid = (
            (backend == BACKEND_KMD)
            or (backend == BACKEND_VERDO and not verdo_password_mode)
            or (backend == BACKEND_FORSYNINGONLINE and not fo_password_mode)
        )
        reminder_default = (
            False
            if (verdo_password_mode or fo_password_mode)
            else DEFAULT_SYNC_REMINDER_BY_BACKEND.get(backend, DEFAULT_SYNC_REMINDER)
        )
        fields: dict[Any, Any] = {
            vol.Optional(
                CONF_LOCATION_NAME,
                default=opts.get(CONF_LOCATION_NAME, ""),
            ): str,
        }
        if uses_mitid:
            fields[
                vol.Optional(
                    CONF_NOTIFY_SERVICE,
                    default=str(opts.get(CONF_NOTIFY_SERVICE, "")).replace("notify.", "").strip(),
                )
            ] = _notify_service_selector(
                self.hass, str(opts.get(CONF_NOTIFY_SERVICE, ""))
            )
            fields[
                vol.Optional(
                    CONF_INCLUDE_OTP_IN_PUSH,
                    default=bool(
                        opts.get(CONF_INCLUDE_OTP_IN_PUSH, DEFAULT_INCLUDE_OTP_IN_PUSH)
                    ),
                )
            ] = bool
        schema = vol.Schema(
            {
                **fields,
                vol.Optional(
                    CONF_DISABLE_MOTIVATION,
                    default=bool(opts.get(CONF_DISABLE_MOTIVATION, False)),
                ): bool,
                vol.Optional(
                    CONF_BONUS_TEMP,
                    default=float(opts.get(CONF_BONUS_TEMP) or 0.0),
                ): vol.Coerce(float),
                vol.Optional(
                    CONF_PENALTY_TEMP,
                    default=float(opts.get(CONF_PENALTY_TEMP) or 0.0),
                ): vol.Coerce(float),
                vol.Optional(
                    CONF_FORWARD_TEMP,
                    default=float(opts.get(CONF_FORWARD_TEMP) or 0.0),
                ): vol.Coerce(float),
                vol.Optional(
                    CONF_OUTDOOR_TEMP_ENTITY,
                    description={"suggested_value": explicit.get(CONF_OUTDOOR_TEMP_ENTITY)},
                ): EntitySelector(
                    EntitySelectorConfig(domain="sensor", device_class="temperature")
                ),
                vol.Optional(
                    CONF_LATITUDE,
                    description={"suggested_value": explicit.get(CONF_LATITUDE)},
                ): _LAT_SELECTOR,
                vol.Optional(
                    CONF_LONGITUDE,
                    description={"suggested_value": explicit.get(CONF_LONGITUDE)},
                ): _LON_SELECTOR,
                vol.Optional(
                    CONF_PRICE_DKK_PER_KWH,
                    default=float(opts.get(CONF_PRICE_DKK_PER_KWH) or 0.0),
                ): vol.Coerce(float),
                vol.Optional(
                    CONF_PRICE_DKK_PER_M3,
                    default=float(opts.get(CONF_PRICE_DKK_PER_M3) or 0.0),
                ): vol.Coerce(float),
                vol.Optional(
                    CONF_MOTIVATION_PCT_PER_K,
                    default=float(opts.get(CONF_MOTIVATION_PCT_PER_K) or 0.0),
                ): vol.Coerce(float),
                vol.Optional(
                    CONF_MOTIVATION_DKK_PER_KWH_PER_K,
                    default=float(opts.get(CONF_MOTIVATION_DKK_PER_KWH_PER_K) or 0.0),
                ): vol.Coerce(float),
                vol.Optional(
                    CONF_FIXED_FEE_DKK_PER_M2_YEAR,
                    default=float(opts.get(CONF_FIXED_FEE_DKK_PER_M2_YEAR) or 0.0),
                ): vol.Coerce(float),
                vol.Optional(
                    CONF_HEATED_AREA_M2,
                    default=float(opts.get(CONF_HEATED_AREA_M2) or 0.0),
                ): vol.Coerce(float),
                vol.Optional(
                    CONF_FIXED_FEE_DKK_PER_YEAR,
                    default=float(opts.get(CONF_FIXED_FEE_DKK_PER_YEAR) or 0.0),
                ): vol.Coerce(float),
                vol.Optional(
                    CONF_ACONTO_DKK_PER_YEAR,
                    default=float(opts.get(CONF_ACONTO_DKK_PER_YEAR) or 0.0),
                ): vol.Coerce(float),
                vol.Optional(
                    CONF_NORMAL_HDD_YEAR,
                    default=float(opts.get(CONF_NORMAL_HDD_YEAR) or 0.0),
                ): vol.Coerce(float),
                vol.Optional(
                    CONF_SYNC_REMINDER,
                    default=bool(opts.get(CONF_SYNC_REMINDER, reminder_default)),
                ): bool,
            }
        )
        if backend in AUTO_SYNC_BACKENDS or verdo_password_mode or fo_password_mode:
            default_iv = DEFAULT_AUTO_SYNC_INTERVAL_BY_BACKEND.get(
                backend, DEFAULT_AUTO_SYNC_INTERVAL_HOURS
            )
            try:
                cur_iv = int(opts.get(CONF_AUTO_SYNC_INTERVAL_HOURS, default_iv))
            except (TypeError, ValueError):
                cur_iv = default_iv
            if cur_iv not in AUTO_SYNC_INTERVAL_HOURS:
                cur_iv = default_iv
            iv_options = [str(h) for h in AUTO_SYNC_INTERVAL_HOURS]
            schema = schema.extend(
                {
                    vol.Optional(
                        CONF_AUTO_SYNC,
                        default=bool(opts.get(CONF_AUTO_SYNC, DEFAULT_AUTO_SYNC)),
                    ): bool,
                    vol.Optional(
                        CONF_AUTO_SYNC_INTERVAL_HOURS,
                        default=str(cur_iv),
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=iv_options,
                            translation_key="auto_sync_interval_hours",
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    ),
                    vol.Optional(
                        CONF_AUTO_SYNC_HOUR,
                        default=int(opts.get(CONF_AUTO_SYNC_HOUR, DEFAULT_AUTO_SYNC_HOUR)),
                    ): vol.All(vol.Coerce(int), vol.Range(min=0, max=23)),
                }
            )
        if backend == BACKEND_KMD:
            supply_opts = _kmd_supply_options(self.hass, self.config_entry)
            if supply_opts:
                current_supply = str(opts.get(CONF_KMD_SUPPLY) or "")
                values = {o["value"] for o in supply_opts}
                default_supply = current_supply if current_supply in values else supply_opts[0]["value"]
                schema = schema.extend(
                    {
                        vol.Optional(
                            CONF_KMD_SUPPLY,
                            default=default_supply,
                        ): SelectSelector(
                            SelectSelectorConfig(
                                options=supply_opts, mode=SelectSelectorMode.DROPDOWN
                            )
                        ),
                    }
                )
        if backend == BACKEND_WATTSON:
            schema = schema.extend(
                {
                    vol.Optional(
                        CONF_WATTS_ENERGY_UNIT,
                        default=str(opts.get(CONF_WATTS_ENERGY_UNIT) or "auto"),
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=list(WATTS_ENERGY_UNITS), mode=SelectSelectorMode.DROPDOWN
                        )
                    ),
                    vol.Optional(
                        CONF_WATTS_ENDPOINT,
                        default=str(opts.get(CONF_WATTS_ENDPOINT) or ""),
                    ): str,
                }
            )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
