"""Coordinator with full dashboard dataset, incremental cache, multi-unit support & Open-Meteo HDD."""

from __future__ import annotations

import asyncio
import calendar
from collections import deque
from collections.abc import Callable, Mapping
import datetime as dt_mod
from datetime import datetime, timedelta
import hashlib
import inspect
import json
import logging
import re
from typing import Any

import aiohttp

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_time_change
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .api.eforsyning_client import EforsyningClient, EforsyningLoginError
from .api.forsyningonline_client import (
    ForsyningOnlineClient,
    ForsyningOnlineError,
    ForsyningOnlineLoginError,
    ForsyningOnlineMitIDAuthenticator,
)
from .api.kmd_client import KMDClient
from .api.kmd_mitid_auth import KMDMitIDAuthenticator, UrllibSession
from .api.verdo_client import (
    VERDO_COOLING_MIN_TARGET_C,
    VerdoClient,
    VerdoError,
    VerdoLoginError,
    VerdoMitIDAuthenticator,
)
from .api.wattson_client import (
    WattsOnAuthError,
    WattsOnClient,
    WattsOnError,
    WattsOnNotFound,
    WattsOnRateLimited,
    parse_heat_items,
    parse_heat_utilisations,
)
from .api.webtools_client import (
    WebtoolsClient,
    WebtoolsError,
    WebtoolsLoginError,
    async_get_webtools_ssl_context,
)
from .cache_store import (
    _CONSUMPTION_CACHE_KEYS,
    CacheStore,
    _is_num,
    _migrate_unscaled_kmd_cache,
    _rebuild_hourly_mtd_from_points,
    _scale_num,
    clear_consumption_cache,
    consumption_history_stale,
    migrate_cache_schema,
    sanitize_meters_for_cache,
    sanitize_state_for_storage,
)
from .capabilities import (
    CAP_AUTO_SYNC,
    CAP_BENCHMARK,
    CAP_COOLING,
    CAP_EXPECTED_ENERGY,
    CAP_EXPECTED_RETURN,
    CAP_EXPECTED_VOLUME,
    CAP_FORWARD_TEMP,
    CAP_MITID,
    CAP_SETTLEMENT,
    _has_cooling,
    effective_capabilities,
    entity_capabilities,
    has_benchmark,
    has_expected_energy,
    has_expected_return,
    has_expected_volume,
    has_forward_temp,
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
    CONF_AUTO_SYNC,
    CONF_AUTO_SYNC_HOUR,
    CONF_AUTO_SYNC_INTERVAL_HOURS,
    CONF_BACKEND,
    CONF_BONUS_TEMP,
    CONF_CUSTOMER_ID,
    CONF_CUSTOMER_NUMBER,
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
    CONF_KMD_SUPPLY,
    CONF_LOCATION_NAME,
    CONF_MEASUREMENT_POINT_ID,
    CONF_MITID_USERNAME,
    CONF_NOTIFY_SERVICE,
    CONF_OUTDOOR_TEMP_ENTITY,
    CONF_PENALTY_TEMP,
    CONF_PORTAL_URL,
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
    DEFAULT_AUTO_SYNC,
    DEFAULT_AUTO_SYNC_HOUR,
    DEFAULT_AUTO_SYNC_INTERVAL_BY_BACKEND,
    DEFAULT_AUTO_SYNC_INTERVAL_HOURS,
    DEFAULT_SYNC_REMINDER,
    DEFAULT_SYNC_REMINDER_BY_BACKEND,
    DEFAULT_WT_ITEM_CATEGORY,
    DOMAIN,
    EVENT_MITID_CHALLENGE,
    FIRST_SYNC_BACKFILL_MONTHS,
    INTERNAL_ENTRY_DATA_KEYS,
    REPAIR_ISSUE_AUTH_FAILED_PREFIX,
    SIGNAL_MITID_CHALLENGE,
    SYNC_BACKFILL_MONTHS,
    UPDATE_INTERVAL,
    FO_AUTH_MITID,
    FO_AUTH_PASSWORD,
    FORSYNINGONLINE_DEFAULT_PORTAL_URL,
    VERDO_AUTH_MITID,
    VERDO_AUTH_PASSWORD,
    VERDO_DEFAULT_PORTAL_URL,
)
from .derived import (
    _COOLING_MONTH_NAMES,
    _apply_kmd_cooling_daily,
    _apply_kmd_cooling_monthly,
    _cooling_float,
    _parse_cooling_day_iso,
    _parse_cooling_month_key,
    _parse_iso_dt,
    _populate_return_temp_from_hourly,
    _weighted_cooling_avg,
    build_settlement,
    date_offset_months,
    enrich_derived,
    expected_return_temp_from_state,
    forward_temp_series_from_state,
    is_calendar_year_period,
    latest_complete_reading_date,
    opt_num,
    parse_any_date,
    parse_daily_month_start,
    portal_fixed_inputs_from_state,
)
from .eforsyning_mapping import apply_eforsyning_data
from .insights import (
    DK_TZ,
    compact_hourly_point,
    copenhagen_today,
    hour_start_local,
    last_local_day,
    merge_hourly_points,
    parse_iso_dt,
)
from .kmd_supply import (
    MSG_MULTIPLE_HEAT,
    MSG_NO_HEAT,
    KMDSupplySelectionError,
    classify_kmd_meter,
    diagnostics_supplies,
    format_no_heat_message,
    meter_point_id,
    select_heat_meter,
    supply_key,
)
from .mitid_runner import (
    async_dismiss_mitid_notification,
    async_mitid_notification,
    async_notify,
    async_run_mitid_flow,
    mitid_challenge_payload,
    mitid_notification_id,
    sanitize_error_message,
)
from .outdoor_temp import (
    SENSOR_ERROR,
    Location,
    async_sensor_daily_means,
    combine_parts,
    resolve_location,
    source_signature,
    usable_sensor_days,
)
from .statistics import (
    async_get_statistics_base_sums,
    build_hybrid_energy_buckets,
    import_hourly_statistics,
)
from .sync_reminder import compute_sync_reminder, parse_last_sync
from .tariff import match_utility_for_entry, resolve_tariff
from .util import (
    cache_has_sensor_data,
    delete_legacy_www_cache,
    legacy_www_cache_paths,
    read_legacy_www_cache,
    sanitize_cache,
    store_for,
)
from .utilities_catalog import async_load_utilities, cached_utilities, load_utilities
from .forsyningonline_mapping import apply_forsyningonline_data
from .verdo_mapping import apply_verdo_data
from .wattson_mapping import apply_wattson_data
from .weather import (
    HDD_BASE,
    M_FULL,
    M_KEYS,
    WEATHER_ARCHIVE_START,
    _approx_monthly_hdd,
    _compute_weather_and_insights,
    _insights_from_monthly,
    _open_meteo_daily,
    async_fetch_open_meteo_archive,
    async_fetch_open_meteo_recent,
    async_update_weather,
    refresh_insights,
)
from .webtools_mapping import apply_webtools_data

_LOGGER = logging.getLogger(__name__)

# Number of consecutive auth failures on a scheduled credential backend before
# raising an auto-clearing HA Repair issue.
_AUTH_REPAIR_THRESHOLD = 2

__all__ = [
    "HDD_BASE",
    "WEATHER_ARCHIVE_START",
    "M_KEYS",
    "M_FULL",
    "_open_meteo_daily",
    "_approx_monthly_hdd",
    "_insights_from_monthly",
    "refresh_insights",
    "_compute_weather_and_insights",
    "_CONSUMPTION_CACHE_KEYS",
    "clear_consumption_cache",
    "_scale_num",
    "_is_num",
    "_rebuild_hourly_mtd_from_points",
    "_migrate_unscaled_kmd_cache",
    "consumption_history_stale",
    "date_offset_months",
    "_COOLING_MONTH_NAMES",
    "_cooling_float",
    "_parse_cooling_month_key",
    "_parse_cooling_day_iso",
    "_weighted_cooling_avg",
    "_apply_kmd_cooling_monthly",
    "_apply_kmd_cooling_daily",
    "_populate_return_temp_from_hourly",
    "_parse_iso_dt",
    "_safe_kmd_error_path",
    "KMDLoginError",
    "KMDEasyEnergyCoordinator",
]


def _entry_snapshot_from(
    data: Mapping[str, Any] | None,
    options: Mapping[str, Any] | None,
) -> tuple[str, str]:
    """Deterministic fingerprint of (entry.data, entry.options)."""
    return (
        json.dumps(dict(data or {}), sort_keys=True, default=str),
        json.dumps(dict(options or {}), sort_keys=True, default=str),
    )


def _user_facing_snapshot_from(
    data: Mapping[str, Any] | None,
    options: Mapping[str, Any] | None,
) -> tuple[str, str]:
    """Fingerprint of user-editable config excluding internal persistence keys."""
    clean_data = {
        k: v for k, v in (data or {}).items() if k not in INTERNAL_ENTRY_DATA_KEYS
    }
    return (
        json.dumps(clean_data, sort_keys=True, default=str),
        json.dumps(dict(options or {}), sort_keys=True, default=str),
    )


def _safe_kmd_error_path(err: aiohttp.ClientResponseError) -> str:
    """Return a PII-free KMD API path (e.g. /api/profile/get) or empty string."""
    req_info = getattr(err, "request_info", None)
    url = getattr(req_info, "url", None) if req_info is not None else None
    path = getattr(url, "path", None) if url is not None else None
    if not isinstance(path, str) or not path.startswith("/api/"):
        return ""
    parts = [p for p in path.split("/") if p]
    if len(parts) < 2:
        return ""
    safe_parts = parts[:3]
    if not all(re.fullmatch(r"[A-Za-z0-9_-]+", p) for p in safe_parts):
        return ""
    return "/" + "/".join(safe_parts)


class KMDLoginError(RuntimeError):
    """Backend rejected login/credentials (MitID token, password, or refresh token)."""


class KMDEasyEnergyCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Session-based coordinator with concurrency locks and structured storage.

    There is no background polling against KMD: ``_async_update_data`` only
    re-reads the private cache. Each user sync is one MitID login, a fetch of
    everything since the last sync (plus Energy statistics import), after which
    the short-lived access token is discarded and never persisted.
    """

    # Class-level defaults (also used by tests that bypass __init__).
    backend: str = BACKEND_KMD
    started_auto_sync_signature: tuple[bool, int, int] | None = None
    registered_entity_capabilities: frozenset[str] | None = None
    _integration_version: str | None = None
    _AUTO_SYNC_RETRY_DELAY: int = 900  # 15 minutes
    _auto_retry_unsub: Callable[[], None] | None = None
    _state_lock: asyncio.Lock | None = None
    _sync_lock: asyncio.Lock | None = None
    _suppressed_entry_snapshots: deque[tuple[str, str]] | None = None
    _last_entry_snapshot: tuple[str, str] | None = None
    _last_user_config_fp: tuple[str, str] | None = None
    _consecutive_auth_failures: int = 0

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        portal_url: str = "https://minvarme.kredslob.dk/",
        *,
        integration_version: str | None = None,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
            config_entry=entry,
        )
        self.entry = entry
        self._portal_url = portal_url
        self._integration_version = integration_version
        self.client: KMDClient | None = None
        self.last_sync: datetime | None = None
        self._reminder_sig: tuple[Any, ...] | None = None
        utility_id = str(entry.data.get(CONF_UTILITY_ID, "kredslob")).strip() or "kredslob"
        self._utility_id = utility_id
        self._store = store_for(hass, entry.entry_id, owner=entry)
        self._legacy_paths = legacy_www_cache_paths(hass, utility_id)
        self._initial_setup_complete: bool | None = None
        self.sync_state: str = "idle"
        self.sync_message: str = ""
        self.mitid_otp_code: str | None = None
        self.mitid_qr_svg: str | None = None
        self.mitid_qr_frames: list[str] = []
        self._sync_task: asyncio.Task[None] | None = None
        backend = str(entry.data.get(CONF_BACKEND) or BACKEND_KMD).strip().lower()
        self.backend: str = backend if backend in BACKENDS else BACKEND_KMD
        self.started_auto_sync_signature: tuple[bool, int, int] | None = None
        self.registered_entity_capabilities: frozenset[str] | None = None
        self._auto_retry_unsub: Callable[[], None] | None = None
        self._state_lock = asyncio.Lock()
        self._sync_lock = asyncio.Lock()
        self._suppressed_entry_snapshots = deque(maxlen=16)
        self._last_entry_snapshot = _entry_snapshot_from(entry.data, entry.options)
        self._last_user_config_fp = _user_facing_snapshot_from(entry.data, entry.options)
        self._consecutive_auth_failures = 0

    def _get_state_lock(self) -> asyncio.Lock:
        lock = self._state_lock
        if lock is None:
            lock = asyncio.Lock()
            self._state_lock = lock
        return lock

    def _get_sync_lock(self) -> asyncio.Lock:
        lock = self._sync_lock
        if lock is None:
            lock = asyncio.Lock()
            self._sync_lock = lock
        return lock

    def _get_suppressed_snapshots(self) -> deque[tuple[str, str]]:
        snaps = self._suppressed_entry_snapshots
        if snaps is None:
            snaps = deque(maxlen=16)
            self._suppressed_entry_snapshots = snaps
        return snaps

    def _async_update_entry_silently(
        self,
        *,
        data: Mapping[str, Any] | None = None,
        options: Mapping[str, Any] | None = None,
    ) -> None:
        """Persist internal entry updates without triggering a mid-sync refresh."""
        next_data = dict(data) if data is not None else dict(self.entry.data)
        next_options = dict(options) if options is not None else dict(self.entry.options)
        snap = _entry_snapshot_from(next_data, next_options)
        self._get_suppressed_snapshots().append(snap)
        self._last_entry_snapshot = snap
        self._last_user_config_fp = _user_facing_snapshot_from(next_data, next_options)
        kwargs: dict[str, Any] = {}
        if data is not None:
            kwargs["data"] = data
        if options is not None:
            kwargs["options"] = options
        self.hass.config_entries.async_update_entry(self.entry, **kwargs)

    def should_ignore_entry_update(self, entry: ConfigEntry) -> bool:
        """Return True if an entry update came from internal persistence (no user change)."""
        entry_data = getattr(entry, "data", None)
        entry_options = getattr(entry, "options", None)
        if entry_data is None and entry_options is None:
            return False
        snap = _entry_snapshot_from(entry_data, entry_options)
        user_fp = _user_facing_snapshot_from(entry_data, entry_options)
        suppressed = self._get_suppressed_snapshots()
        if snap in suppressed:
            suppressed.remove(snap)
            self._last_entry_snapshot = snap
            self._last_user_config_fp = user_fp
            return True
        prev_snap = self._last_entry_snapshot
        prev_user_fp = self._last_user_config_fp
        self._last_entry_snapshot = snap
        self._last_user_config_fp = user_fp
        # If data/options actually changed, but ONLY internal persistence keys changed
        # (user-facing fingerprint is identical), ignore the spurious mid-sync trigger.
        if prev_snap is not None and snap != prev_snap and prev_user_fp == user_fp:
            return True
        return False

    def _create_background_task(self, coro: Any, name: str) -> Any:
        """Spawn a background task bound to the config entry when supported."""
        bg_fn = getattr(self.entry, "async_create_background_task", None)
        if callable(bg_fn):
            return bg_fn(self.hass, coro, name=name)
        return self.hass.async_create_task(coro)

    async def async_shutdown(self) -> None:
        """Cancel active sync tasks and timers cleanly on config entry unload."""
        self._cancel_auto_retry()
        task = self._sync_task
        self._sync_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Ignoring error from cancelled sync task on unload: %s", err)
        if self.sync_state not in ("idle", "error"):
            await self._async_dismiss_mitid_notification()
            self.sync_state = "idle"
            self.sync_message = ""
            self.mitid_otp_code = None
            self.mitid_qr_svg = None
            self.mitid_qr_frames = []

    def _auth_repair_issue_id(self) -> str:
        return f"{REPAIR_ISSUE_AUTH_FAILED_PREFIX}{self.entry.entry_id}"

    def _async_create_auth_repair(self) -> None:
        """Create a Repairs issue for persistent auth failure on scheduled backends only."""
        if self.uses_mitid:
            return
        try:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                self._auth_repair_issue_id(),
                is_fixable=False,
                is_persistent=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="auth_failed",
                translation_placeholders={
                    "utility_name": str(
                        self.entry.data.get(CONF_UTILITY)
                        or self.entry.title
                        or self.data_source
                    ),
                    "data_source": self.data_source,
                },
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Could not create auth repair issue: %s", err)

    def _async_clear_auth_repair(self) -> None:
        """Auto-clear any previous auth repair issue once sync succeeds."""
        self._consecutive_auth_failures = 0
        if self.uses_mitid:
            return
        try:
            ir.async_delete_issue(self.hass, DOMAIN, self._auth_repair_issue_id())
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Could not clear auth repair issue: %s", err)

    def dashboard_payload(self) -> dict[str, Any]:
        """Return a sanitized full dashboard data payload for WebSocket consumers."""
        base = dict(self.data or {})
        base.update(self._meta_preserving_thresholds(base))
        clean = sanitize_cache(base)
        clean.pop("eforsyning_password", None)
        clean.pop("mitid_qr_frames", None)
        clean.pop("selected_supply_key", None)
        if "kmd_supplies" in clean:
            clean["kmd_supplies"] = diagnostics_supplies(clean.get("kmd_supplies"))
        if "meters" in clean:
            clean["meter_count"] = len(clean["meters"]) if isinstance(clean["meters"], list) else 0
            clean.pop("meters", None)
        return clean

    @callback
    def _cancel_auto_retry(self) -> None:
        unsub = self._auto_retry_unsub
        self._auto_retry_unsub = None
        if unsub is not None:
            unsub()

    def _make_client(
        self,
        access_token: str,
        customer_id: str | None = None,
        customer_number: str | None = None,
    ) -> KMDClient:
        """Build a one-sync KMD client. The token lives only in this object."""
        customer_id = customer_id or self._opt(CONF_CUSTOMER_ID)
        customer_number = customer_number or self._opt(CONF_CUSTOMER_NUMBER)
        return KMDClient(
            async_get_clientsession(self.hass),
            access_token,
            customer_id=customer_id,
            customer_number=customer_number,
            referer=self._portal_url,
        )

    @property
    def is_eforsyning(self) -> bool:
        return self.backend == BACKEND_EFORSYNING

    @property
    def is_wattson(self) -> bool:
        return self.backend == BACKEND_WATTSON

    @property
    def is_webtools(self) -> bool:
        return self.backend == BACKEND_WEBTOOLS

    @property
    def is_verdo(self) -> bool:
        return self.backend == BACKEND_VERDO

    @property
    def verdo_auth_method(self) -> str:
        raw = str(self._opt(CONF_VERDO_AUTH_METHOD, VERDO_AUTH_MITID) or VERDO_AUTH_MITID)
        return VERDO_AUTH_PASSWORD if raw.strip().lower() == VERDO_AUTH_PASSWORD else VERDO_AUTH_MITID

    @property
    def is_forsyningonline(self) -> bool:
        return self.backend == BACKEND_FORSYNINGONLINE

    @property
    def forsyningonline_auth_method(self) -> str:
        raw = str(self._opt(CONF_FO_AUTH_METHOD, FO_AUTH_PASSWORD) or FO_AUTH_PASSWORD)
        return FO_AUTH_MITID if raw.strip().lower() == FO_AUTH_MITID else FO_AUTH_PASSWORD

    @property
    def uses_mitid(self) -> bool:
        """KMD Easy Energy, Verdo MitID, and Forsyning Online MitID use MitID."""
        if self.is_verdo:
            return self.verdo_auth_method == VERDO_AUTH_MITID
        if self.is_forsyningonline:
            return self.forsyningonline_auth_method == FO_AUTH_MITID
        return self.backend not in AUTO_SYNC_BACKENDS

    @property
    def data_source(self) -> str:
        return {
            BACKEND_EFORSYNING: "E|Forsyning",
            BACKEND_WATTSON: "Watts On",
            BACKEND_WEBTOOLS: "KMD EnergyKey / Webtools",
            BACKEND_VERDO: "Verdo Selvbetjening",
            BACKEND_FORSYNINGONLINE: "Forsyning Online",
        }.get(self.backend, "KMD Easy Energy")

    def _opt(self, key: str, default: Any = None) -> Any:
        value = self.entry.options.get(key)
        if value is None:
            value = self.entry.data.get(key, default)
        return value

    @property
    def sync_reminder_enabled(self) -> bool:
        default = (
            self.uses_mitid
            if (self.is_verdo or self.is_forsyningonline)
            else DEFAULT_SYNC_REMINDER_BY_BACKEND.get(self.backend, DEFAULT_SYNC_REMINDER)
        )
        return bool(self._opt(CONF_SYNC_REMINDER, default))

    @property
    def auto_sync_enabled(self) -> bool:
        """Automatic daily sync — only for backends that need no MitID."""
        return (not self.uses_mitid) and bool(self._opt(CONF_AUTO_SYNC, DEFAULT_AUTO_SYNC))

    def _detected_capabilities_for(self, state: Mapping[str, Any] | None = None) -> list[str] | None:
        """Detected capabilities for ``state`` (Watts On / Webtools / Verdo data + settlement)."""
        src = state if state is not None else getattr(self, "data", None)
        detected: set[str] = set()
        if isinstance(src, Mapping):
            meta = src.get("wattson")
            if isinstance(meta, Mapping):
                detected.update(str(c) for c in (meta.get("detected") or []) if c)
            wt = src.get("webtools")
            if isinstance(wt, Mapping):
                detected.update(str(c) for c in (wt.get("detected") or []) if c)
            vd = src.get("verdo")
            if isinstance(vd, Mapping):
                detected.update(str(c) for c in (vd.get("detected") or []) if c)
            fo = src.get("forsyningonline")
            if isinstance(fo, Mapping):
                detected.update(str(c) for c in (fo.get("detected") or []) if c)
            stl = src.get("settlement")
            rem = stl.get("remaining_dkk") if isinstance(stl, Mapping) else None
            if isinstance(rem, (int, float)) and not isinstance(rem, bool):
                detected.add(CAP_SETTLEMENT)
            if has_benchmark(src):
                detected.add(CAP_BENCHMARK)
            if has_forward_temp(src):
                detected.add(CAP_FORWARD_TEMP)
            if has_expected_return(src):
                detected.add(CAP_EXPECTED_RETURN)
            if _has_cooling(src):
                detected.add(CAP_COOLING)
            if has_expected_energy(src):
                detected.add(CAP_EXPECTED_ENERGY)
            if has_expected_volume(src):
                detected.add(CAP_EXPECTED_VOLUME)
        return sorted(detected) if detected else None

    @property
    def detected_capabilities(self) -> list[str] | None:
        """Data kinds actually available for optional entities (None before first sync)."""
        return self._detected_capabilities_for(getattr(self, "data", None))

    def _entity_capabilities_for(
        self, state: Mapping[str, Any] | None = None
    ) -> frozenset[str]:
        caps = entity_capabilities(
            self.backend, self._detected_capabilities_for(state)
        )
        if self.is_verdo or self.is_forsyningonline:
            drop = {CAP_AUTO_SYNC} if self.uses_mitid else {CAP_MITID}
            caps = frozenset(c for c in caps if c not in drop)
        return caps

    @property
    def backend_capabilities(self) -> frozenset[str]:
        """Capabilities that decide which entities exist."""
        return self._entity_capabilities_for(getattr(self, "data", None))

    def capabilities(self, state: dict[str, Any] | None = None) -> list[str]:
        """Backend capabilities that the cached data can actually fill."""
        return effective_capabilities(
            self.backend,
            self.data if state is None else state,
            reminder_enabled=self.sync_reminder_enabled,
            auto_sync_enabled=self.auto_sync_enabled,
            mitid_enabled=self.uses_mitid,
        )

    @property
    def auto_sync_signature(self) -> tuple[bool, int, int]:
        return (self.auto_sync_enabled, self.auto_sync_hour, self.auto_sync_interval_hours)

    @property
    def auto_sync_hour(self) -> int:
        try:
            hour = int(self._opt(CONF_AUTO_SYNC_HOUR, DEFAULT_AUTO_SYNC_HOUR))
        except (TypeError, ValueError):
            hour = DEFAULT_AUTO_SYNC_HOUR
        return min(23, max(0, hour))

    @property
    def auto_sync_interval_hours(self) -> int:
        default = DEFAULT_AUTO_SYNC_INTERVAL_BY_BACKEND.get(
            self.backend, DEFAULT_AUTO_SYNC_INTERVAL_HOURS
        )
        try:
            interval = int(self._opt(CONF_AUTO_SYNC_INTERVAL_HOURS, default))
        except (TypeError, ValueError):
            interval = default
        return interval if interval in AUTO_SYNC_INTERVAL_HOURS else default

    def sync_reminder(self, now: datetime | None = None) -> dict[str, Any]:
        """Current soft-reminder attributes (computed locally, no KMD call)."""
        return compute_sync_reminder(
            self.last_sync, now or dt_util.utcnow(), self.sync_reminder_enabled
        )

    def _load_last_sync(self, state: dict[str, Any]) -> None:
        """Restore last sync time from cache (fallback: last fetch time ``updated``)."""
        parsed = parse_last_sync(state.get("last_sync"))
        if parsed is None and cache_has_sensor_data(state):
            parsed = parse_last_sync(state.get("updated"))
        if parsed is not None:
            self.last_sync = parsed

    @callback
    def async_start_reminder_timer(self) -> Callable[[], None]:
        """Re-evaluate the weekend reminder hourly (local only, no KMD call)."""

        @callback
        def _tick(_now: datetime) -> None:
            self.async_refresh_reminder()

        return async_track_time_change(self.hass, _tick, minute=0, second=7)

    @callback
    def async_refresh_reminder(self) -> None:
        rem = self.sync_reminder()
        sig = (rem["sync_reminder"], rem["days_since_sync"], rem["sync_reminder_enabled"])
        if sig == self._reminder_sig:
            return
        self._reminder_sig = sig
        if self.data is not None:
            self.data = {**self.data, **rem}
            self.async_update_listeners()

    @property
    def has_usable_cache(self) -> bool:
        """Whether current/cached coordinator data can drive sensors."""
        return cache_has_sensor_data(self.data)

    def _cache_store(self) -> CacheStore:
        return CacheStore(self.hass, self._store, self._legacy_paths)

    async def async_initialize_cache(self) -> dict[str, Any]:
        """Load private store, migrate leftover www/ caches, and preload self.data."""
        async with self._get_state_lock():
            state, needs_save = await self._cache_store().async_load_and_migrate_legacy(
                persist_changes=False
            )
            await async_load_utilities(self.hass)
            self._load_last_sync(state)
            state.update(self._meta_preserving_thresholds(state))
            unscaled_migrated = _migrate_unscaled_kmd_cache(state)
            if unscaled_migrated:
                try:
                    await self._async_import_statistics(state)
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning(
                        "Optional post-migration Energy statistics import failed: %s", err
                    )
            if needs_save or unscaled_migrated:
                await self._store.async_save(sanitize_state_for_storage(state))
            if self._initial_setup_complete is None:
                self._initial_setup_complete = bool(
                    state.get("initial_setup_complete", cache_has_sensor_data(state))
                )
            state["initial_setup_complete"] = self._initial_setup_complete
            self.data = state
            return state

    async def _async_load_cache(self) -> dict[str, Any]:
        if self.data:
            return dict(self.data)
        state = await self._store.async_load()
        clean = sanitize_cache(state or {})
        migrate_cache_schema(clean)
        return clean

    async def _async_save_cache(self, state: dict[str, Any]) -> None:
        await self._store.async_save(sanitize_state_for_storage(state))

    async def async_remove_storage(self) -> None:
        """Delete private store and any leftover public cache files."""
        await self._cache_store().async_remove()

    def mitid_challenge_payload(self) -> dict[str, Any]:
        """Live MitID challenge for the card (contains the OTP / QR frames)."""
        return mitid_challenge_payload(
            entry_id=self.entry.entry_id,
            utility_id=self._utility_id,
            sync_state=self.sync_state,
            sync_message=self.sync_message,
            otp_code=self.mitid_otp_code,
            qr_svg=self.mitid_qr_svg,
            qr_frames=getattr(self, "mitid_qr_frames", None),
        )

    def _fire_mitid_event(self) -> None:
        """Publish the MitID sync status (bus) and the live challenge (dispatcher)."""
        self.hass.bus.async_fire(
            EVENT_MITID_CHALLENGE,
            {
                "entry_id": self.entry.entry_id,
                "utility_id": self._utility_id,
                "sync_state": self.sync_state,
                "sync_message": self.sync_message,
                "has_otp": bool(self.mitid_otp_code),
                "has_qr": bool(self.mitid_qr_svg or getattr(self, "mitid_qr_frames", None)),
            },
        )
        async_dispatcher_send(
            self.hass, SIGNAL_MITID_CHALLENGE, self.mitid_challenge_payload()
        )

    async def _fetch_open_meteo_recent(self, lat: float, lon: float) -> dict[str, float]:
        """Open-Meteo daily means for the last 7 days + today (forecast API)."""
        return await async_fetch_open_meteo_recent(
            async_get_clientsession(self.hass), lat, lon
        )

    async def _fetch_open_meteo_archive(
        self,
        lat: float,
        lon: float,
        start: dt_mod.date | None = None,
        end: dt_mod.date | None = None,
    ) -> dict[str, float]:
        return await async_fetch_open_meteo_archive(
            async_get_clientsession(self.hass),
            lat,
            lon,
            start,
            end,
            today=copenhagen_today(),
        )

    def _base_meta(self) -> dict[str, Any]:
        location = self._opt(CONF_LOCATION_NAME, "") or ""
        mitid_user = str(self._opt(CONF_MITID_USERNAME, "") or "").strip()
        masked_user = (
            f"{mitid_user[:2]}***{mitid_user[-1]}"
            if len(mitid_user) >= 4
            else ("***" if mitid_user else "")
        )
        notify_svc = str(self._opt(CONF_NOTIFY_SERVICE, "") or "").strip()
        raw_utility_id = str(self.entry.data.get(CONF_UTILITY_ID, "kredslob")).strip() or "kredslob"
        utility_id = raw_utility_id
        utility_status = str(self.entry.data.get(CONF_UTILITY_STATUS, "confirmed") or "confirmed")
        cached = cached_utilities()
        matched = match_utility_for_entry(self.entry.data, cached) if cached is not None else None
        if matched:
            matched_id = str(matched.get("id") or "").strip()
            if raw_utility_id in ("custom", "eforsyning-custom", "webtools-custom") and matched_id not in (
                "",
                "custom",
                "eforsyning-custom",
                "webtools-custom",
            ):
                utility_id = matched_id
                utility_status = str(matched.get("status") or "confirmed")
            elif matched.get("status") == "confirmed" and utility_status == "pending_test":
                utility_status = "confirmed"
            if not location and matched.get("city"):
                location = str(matched["city"])

        def _explicit_pos_temp(key: str) -> float | None:
            raw = self._opt(key)
            if raw is None or raw == "":
                return None
            try:
                val = float(raw)
            except (TypeError, ValueError):
                return None
            return val if val > 0 else None

        return {
            "utility": self.entry.data.get(CONF_UTILITY) or self.entry.title or "KMD Easy Energy",
            "utility_id": utility_id,
            "utility_status": utility_status,
            "portal_url": self._portal_url,
            "location": location,
            "bonus_temp": _explicit_pos_temp(CONF_BONUS_TEMP),
            "penalty_temp": _explicit_pos_temp(CONF_PENALTY_TEMP),
            "backend": self.backend,
            "data_source": self.data_source,
            "auto_sync": self.auto_sync_enabled,
            "auto_sync_hour": self.auto_sync_hour if self.auto_sync_enabled else None,
            "auto_sync_interval_hours": (
                self.auto_sync_interval_hours if self.auto_sync_enabled else None
            ),
            "login_expires_at": self.entry.data.get(CONF_WATTS_REFRESH_EXPIRES_AT)
            if self.is_wattson
            else None,
            "has_mitid_username": bool(mitid_user),
            "mitid_username_masked": masked_user,
            "notify_service": notify_svc,
            "entry_id": self.entry.entry_id,
            "integration_version": self._integration_version,
            "sync_state": self.sync_state,
            "sync_message": self.sync_message,
            **self.sync_reminder(),
        }

    def _meta_preserving_thresholds(
        self,
        existing: dict[str, Any],
        *,
        allow_explicit_override: bool = False,
    ) -> dict[str, Any]:
        """Return _base_meta() without clobbering tariff-resolved or existing thresholds."""
        meta = self._base_meta()
        has_resolved = (
            "tariff" in existing
            or existing.get("bonus_temp") is not None
            or existing.get("penalty_temp") is not None
        )
        if has_resolved:
            if not allow_explicit_override or meta.get("bonus_temp") is None:
                meta.pop("bonus_temp", None)
            if not allow_explicit_override or meta.get("penalty_temp") is None:
                meta.pop("penalty_temp", None)
        return meta

    async def _async_backfill_history(
        self,
        state: dict[str, Any],
        mp: dict[str, Any],
        kwh_unit: dict[str, Any] | None,
        m3_unit: dict[str, Any] | None,
        today: dt_mod.date,
        first_sync: bool = False,
    ) -> None:
        """Extend daily/hourly history during a KMD sync."""
        if not self.client:
            return
        inst = mp.get("InstallationId")
        point = mp.get("MeasurementPointId")
        if not inst or not point:
            return

        energy_factor = KMDClient.energy_factor(kwh_unit)
        today_s = today.isoformat()
        if state.get("daily_history_fetched_on") != today_s and kwh_unit:
            history = dict(state.get("daily_kwh_history") or {})
            for year in (today.year - 1, today.year):
                raw = await self.client.get_consumption_timeseries(
                    inst,
                    point,
                    kwh_unit,
                    2,
                    datetime(year, 1, 1),
                    datetime(year, 12, 31),
                )
                series = raw.get("Series") or []
                rows = (series[0] or {}).get("Data") or [] if series else []
                for item in rows:
                    if not item.get("IsComplete") and not item.get("Value"):
                        continue
                    df = str(item.get("DateFrom") or "")[:10]
                    if len(df) == 10 and item.get("Value") is not None:
                        history[df] = _scale_num(item["Value"], energy_factor)
            state["daily_kwh_history"] = history
            state["daily_history_fetched_on"] = today_s

        existing = merge_hourly_points(state.get("hourly_kwh") or [])
        max_months = FIRST_SYNC_BACKFILL_MONTHS if first_sync else SYNC_BACKFILL_MONTHS
        covered_months: set[tuple[int, int]] = set()
        for item in existing:
            try:
                parsed = parse_iso_dt(str(item.get("DateFrom") or ""))
                if parsed:
                    loc = hour_start_local(parsed)
                    covered_months.add((loc.year, loc.month))
            except Exception:  # noqa: BLE001
                continue

        cursor = (today.replace(day=1) - dt_mod.timedelta(days=1)).replace(day=1)
        end_limit = date_offset_months(today, -12)
        filled = 0
        while cursor >= end_limit and filled < max_months:
            key = (cursor.year, cursor.month)
            month_end = (
                datetime(
                    cursor.year,
                    cursor.month,
                    calendar.monthrange(cursor.year, cursor.month)[1],
                )
                + timedelta(days=1)
            )
            month_start = datetime(cursor.year, cursor.month, 1)
            if key not in covered_months:
                if kwh_unit:
                    series = await self.client.get_hourly_with_fallback(
                        inst, point, kwh_unit, month_start, month_end
                    )
                    state["hourly_kwh"] = merge_hourly_points(
                        state.get("hourly_kwh") or [],
                        [p for x in series if (p := compact_hourly_point(x, factor=energy_factor))],
                    )
                if m3_unit:
                    series = await self.client.get_hourly_with_fallback(
                        inst, point, m3_unit, month_start, month_end
                    )
                    state["hourly_m3"] = merge_hourly_points(
                        state.get("hourly_m3") or [],
                        [p for x in series if (p := compact_hourly_point(x))],
                    )
                filled += 1
            cursor = (cursor - dt_mod.timedelta(days=1)).replace(day=1)
        state["hourly_backfill_fetched_on"] = today_s
        state["hourly_kwh_points"] = len(state.get("hourly_kwh") or [])

    # Thin backward-compatible static/class wrappers delegating to derived.py
    @staticmethod
    def _expected_return_temp_from_state(state: dict[str, Any], year: int) -> float | None:
        return expected_return_temp_from_state(state, year)

    @staticmethod
    def _forward_temp_series_from_state(
        state: dict[str, Any],
        year: int,
        *,
        temp_weight_by: str = "volume",
    ) -> tuple[float | None, dict[str, float]]:
        return forward_temp_series_from_state(state, year, temp_weight_by=temp_weight_by)

    @staticmethod
    def _portal_fixed_inputs_from_state(
        state: Mapping[str, Any],
    ) -> tuple[float | None, float | None]:
        return portal_fixed_inputs_from_state(state)

    @staticmethod
    def _opt_num(val: Any) -> float | None:
        return opt_num(val)

    @staticmethod
    def _parse_any_date(raw: Any) -> dt_mod.date | None:
        return parse_any_date(raw)

    @classmethod
    def _is_calendar_year_period(
        cls,
        period: Any,
        settlement_period: Mapping[str, Any] | None,
        year: int,
    ) -> bool:
        return is_calendar_year_period(period, settlement_period, year)

    @classmethod
    def _parse_daily_month_start(
        cls, daily_obj: Mapping[str, Any] | None, today: dt_mod.date
    ) -> dt_mod.date:
        return parse_daily_month_start(daily_obj, today)

    @classmethod
    def _latest_complete_reading_date(
        cls,
        state: Mapping[str, Any],
        daily_kwh: Mapping[dt_mod.date, float],
        today: dt_mod.date,
    ) -> dt_mod.date:
        return latest_complete_reading_date(state, daily_kwh, today)

    @classmethod
    def _build_settlement(
        cls,
        state: Mapping[str, Any],
        tariff: Any,
        *,
        user_overrode_price: bool,
        today: dt_mod.date,
    ) -> dict[str, Any]:
        return build_settlement(
            state, tariff, user_overrode_price=user_overrode_price, today=today
        )

    def _enrich_derived(self, state: dict[str, Any]) -> None:
        """Attach tariff, motivation, forecast and leak flags to coordinator data."""
        enrich_derived(
            state,
            entry=self.entry,
            backend=self.backend,
            today=copenhagen_today(),
            opt_fn=self._opt,
            outdoor_temp_summary_fn=self._outdoor_temp_summary,
            entity_capabilities_fn=self._entity_capabilities_for,
            effective_capabilities_fn=self.capabilities,
        )

    def _schedule_reload_if_capabilities_grew(
        self, state: Mapping[str, Any], before: set[str]
    ) -> None:
        after = set(self._entity_capabilities_for(state))
        registered = getattr(self, "registered_entity_capabilities", None)
        grew = (after - before) or (registered is not None and (after - registered))
        lost_stl = (
            CAP_SETTLEMENT in (before - after)
            or (registered is not None and CAP_SETTLEMENT in (registered - after))
        )
        if grew or lost_stl:
            self.hass.config_entries.async_schedule_reload(self.entry.entry_id)

    def _cost_statistics_signature(self, state: Mapping[str, Any]) -> str:
        """Fingerprint of variable tariff settings and energy series bounds."""
        tariff = state.get("tariff") if isinstance(state.get("tariff"), Mapping) else {}
        buckets, _ = build_hybrid_energy_buckets(state)
        first_dt = buckets[0][0].isoformat() if buckets else ""
        last_dt = buckets[-1][0].isoformat() if buckets else ""
        payload = {
            "tariff": {
                key: tariff.get(key)
                for key in (
                    "utility_id",
                    "price_dkk_per_kwh",
                    "price_dkk_per_m3",
                    "bonus_temp",
                    "penalty_temp",
                    "forward_temp",
                    "forward_temp_source",
                    "motivation_mode",
                    "cooling_min_temp",
                    "cooling_bonus_temp",
                    "motivation_dkk_per_kwh_per_k",
                    "motivation_pct_per_k",
                    "motivation_bonus_dkk_per_kwh_per_k",
                    "motivation_penalty_dkk_per_kwh_per_k",
                    "motivation_max_pct",
                    "motivation_bonus",
                    "disable_motivation",
                )
            },
            "count": len(buckets),
            "first": first_dt,
            "last": last_dt,
        }
        raw = json.dumps(payload, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    async def _async_import_statistics(
        self,
        state: dict[str, Any],
        *,
        day: dt_mod.date | None = None,
        kinds: tuple[str, ...] | None = None,
    ) -> dict[str, int]:
        """Anchor cumulative sums in the recorder and queue external statistics."""
        base_sums = await async_get_statistics_base_sums(
            self.hass, self.entry, state, kinds=kinds
        )
        kwargs: dict[str, Any] = {}
        if base_sums:
            kwargs["base_sums"] = base_sums
        if kinds is not None:
            kwargs["kinds"] = kinds
        imported = import_hourly_statistics(self.hass, self.entry, state, **kwargs)
        eff_day = (day or copenhagen_today()).isoformat()
        has_price = bool((state.get("tariff") or {}).get("price_dkk_per_kwh"))
        if kinds == ("cost",):
            prev = dict(state.get("statistics_imported") or {})
            prev["cost"] = imported.get("cost", 0)
            state["statistics_imported"] = prev
            if imported.get("cost", 0) > 0:
                state["statistics_imported_on"] = eff_day
            if imported.get("cost", 0) > 0 or not has_price:
                state["cost_statistics_sig"] = self._cost_statistics_signature(state)
        else:
            if any(imported.values()):
                state["statistics_imported_on"] = eff_day
                state["statistics_imported"] = imported
            if imported.get("cost", 0) > 0 or not has_price:
                state["cost_statistics_sig"] = self._cost_statistics_signature(state)
        return imported

    async def _async_update_data(self) -> dict[str, Any]:
        """Return cached data only. Never contacts KMD (no background polling)."""
        async with self._get_state_lock():
            state = await self._async_load_cache()
            await async_load_utilities(self.hass)
            self._load_last_sync(state)
            if self._initial_setup_complete is None:
                self._initial_setup_complete = bool(
                    state.get("initial_setup_complete", cache_has_sensor_data(state))
                )
            state.pop("token_expired", None)
            state.update(self._base_meta())
            state["initial_setup_complete"] = self._initial_setup_complete
            _migrate_unscaled_kmd_cache(state)
            self._enrich_derived(state)
            components = getattr(getattr(self.hass, "config", None), "components", None)
            if (
                components
                and "recorder" in components
                and (
                    state.get("hourly_kwh")
                    or state.get("daily_stat_kwh")
                    or state.get("verdo_hours")
                    or state.get("webtools_hours")
                    or state.get("forsyningonline_hours")
                )
            ):
                sig = self._cost_statistics_signature(state)
                if state.get("cost_statistics_sig") != sig:
                    try:
                        await self._async_import_statistics(state, kinds=("cost",))
                        await self._async_save_cache(state)
                    except Exception as err:  # noqa: BLE001
                        _LOGGER.warning("Optional cost statistics refresh failed: %s", err)
            return state

    @property
    def outdoor_temp_entity(self) -> str | None:
        value = str(self.entry.options.get(CONF_OUTDOOR_TEMP_ENTITY) or "").strip()
        return value or None

    @property
    def weather_location(self) -> Location | None:
        """Open-Meteo location: options override -> HA home -> utility coordinates."""
        return resolve_location(self.entry.options, self.entry.data, self.hass.config)

    @property
    def weather_signature(self) -> str:
        return source_signature(self.weather_location, self.outdoor_temp_entity)

    async def _async_sensor_days(
        self, start: dt_mod.date, end: dt_mod.date, today: dt_mod.date | None = None
    ) -> tuple[dict[str, float], str | None]:
        """Usable daily means from the optional HA sensor's long-term statistics."""
        entity_id = self.outdoor_temp_entity
        if not entity_id:
            return {}, None
        try:
            means, status = await async_sensor_daily_means(self.hass, entity_id, start, end)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Reading outdoor temperature statistics failed: %s", err)
            return {}, SENSOR_ERROR
        return usable_sensor_days(means, today), status

    async def _async_update_weather(self, state: dict[str, Any]) -> None:
        """Daily outdoor temperatures: HA sensor statistics first, Open-Meteo per missing day."""
        await async_update_weather(
            state,
            location=self.weather_location,
            entity_id=self.outdoor_temp_entity,
            today=copenhagen_today(),
            fetch_sensor_days=self._async_sensor_days,
            fetch_recent=self._fetch_open_meteo_recent,
            fetch_archive=self._fetch_open_meteo_archive,
        )

    def _outdoor_temp_summary(self, state: dict[str, Any]) -> dict[str, Any]:
        """Non-recorded attribute: which source the temperatures come from (no coordinates)."""
        entity_id = self.outdoor_temp_entity
        location = self.weather_location
        parts = state.get("outdoor_temp_parts") or {}
        summary = combine_parts(parts)
        label = None
        if entity_id:
            st = self.hass.states.get(entity_id) if getattr(self.hass, "states", None) else None
            name = getattr(st, "name", None) if st is not None else None
            label = name if isinstance(name, str) and name else entity_id
        summary.update(
            {
                "entity_id": entity_id,
                "sensor_name": label,
                "sensor_status": state.get("outdoor_temp_sensor_status") if entity_id else None,
                "configured_location": location.kind if location else None,
                "pending": bool(state.get("weather_source_sig"))
                and state.get("weather_source_sig") != source_signature(location, entity_id),
            }
        )
        return summary

    async def async_refresh_weather(self) -> None:
        """Re-read outdoor temperatures after an options change (no utility call)."""
        if self._sync_task and not self._sync_task.done():
            return
        async with self._get_state_lock():
            state = await self._async_load_cache()
            if not cache_has_sensor_data(state):
                return
            await self._async_update_weather(state)
            self._enrich_derived(state)
            await self._async_save_cache(state)
            self.async_set_updated_data(state)

    async def _async_fill_gap_since_last_sync(
        self,
        state: dict[str, Any],
        mp: dict[str, Any],
        kwh_unit: dict[str, Any] | None,
        m3_unit: dict[str, Any] | None,
        today: dt_mod.date,
    ) -> None:
        """Fetch hourly data from the last stored hour up to the current month."""
        if not self.client:
            return
        inst = mp.get("InstallationId")
        point = mp.get("MeasurementPointId")
        if not inst or not point:
            return
        energy_factor = KMDClient.energy_factor(kwh_unit)
        month_start = today.replace(day=1)
        oldest = date_offset_months(today, -12)
        for key, unit, factor in (
            ("hourly_kwh", kwh_unit, energy_factor),
            ("hourly_m3", m3_unit, 1.0),
        ):
            if not unit:
                continue
            points = state.get(key) or []
            last_day = last_local_day(points)
            if last_day is None or last_day >= month_start:
                continue
            start = max(last_day, oldest)
            series = await self.client.get_hourly_with_fallback(
                inst,
                point,
                unit,
                datetime(start.year, start.month, start.day),
                datetime(month_start.year, month_start.month, month_start.day),
            )
            state[key] = merge_hourly_points(
                points, [p for x in series if (p := compact_hourly_point(x, factor=factor))]
            )

    async def _async_fetch_from_kmd(self, state: dict[str, Any]) -> dict[str, Any]:
        """Fetch everything since the last sync with the one-sync client."""
        if not self.client:
            raise RuntimeError("Intet KMD-login i denne synkronisering")
        first_sync = not (state.get("hourly_kwh") or [])
        try:
            accounts = await self.client.discover_accounts()
            preferred_key = self._opt(CONF_KMD_SUPPLY)
            preferred_mp = self._opt(CONF_MEASUREMENT_POINT_ID)
            preferred_cid = self._opt(CONF_CUSTOMER_ID)
            choice = select_heat_meter(
                accounts,
                preferred_key=str(preferred_key).strip() if preferred_key else None,
                preferred_customer_id=str(preferred_cid).strip() if preferred_cid else None,
                preferred_measurement_point_id=str(preferred_mp).strip() if preferred_mp else None,
            )
            state["kmd_supplies"] = choice["supplies"]
            _LOGGER.info(
                "KMD supply selection status=%s customers=%s meters=%s kinds=%s selection=%s",
                choice["status"],
                choice["supplies"].get("customer_count"),
                choice["supplies"].get("meter_count"),
                choice["supplies"].get("kinds"),
                choice["supplies"].get("selection"),
            )
            if choice["status"] == "no_heat":
                state["meters"] = []
                state["available_units"] = []
                raise KMDSupplySelectionError(
                    format_no_heat_message(choice["supplies"]),
                    choice["supplies"],
                )
            if choice["status"] == "multiple":
                state["meters"] = []
                state["available_units"] = []
                raise KMDSupplySelectionError(MSG_MULTIPLE_HEAT, choice["supplies"])

            account = choice["account"] or {}
            mp = choice["meter"] or {}
            cid, cnum = account.get("customer_id"), account.get("customer_number")
            self.client.set_customer(
                str(cid) if cid else None,
                str(cnum) if cnum else None,
            )
            meters = list(account.get("meters") or [mp])
            new_supply = supply_key(
                str(cid) if cid else None,
                meter_point_id(mp),
            )
            units = mp.get("Units") or []
            kwh_unit = KMDClient.find_energy_unit(units)
            energy_factor = KMDClient.energy_factor(kwh_unit)
            prev_supply = state.get("selected_supply_key")
            prev_factor = state.get("kmd_energy_factor")
            if (
                (prev_supply and new_supply and prev_supply != new_supply)
                or (energy_factor != 1.0 and prev_factor != energy_factor)
                or (prev_factor is not None and prev_factor != energy_factor)
            ):
                _LOGGER.info(
                    "KMD selected meter or energy unit changed (kundeforhold %s, unit=%s, factor=%s); clearing cached consumption",
                    account.get("customer_index"),
                    (kwh_unit or {}).get("Name") if isinstance(kwh_unit, dict) else None,
                    energy_factor,
                )
                clear_consumption_cache(state)
                first_sync = True
            state["selected_supply_key"] = new_supply
            state["kmd_energy_factor"] = energy_factor
            state["kmd_energy_unit"] = str((kwh_unit or {}).get("Name") or "kWh")
            available_units = [
                {
                    "Id": u.get("Id"),
                    "Name": u.get("Name"),
                    "Description": u.get("Description"),
                    "Decimals": u.get("Decimals"),
                    "Order": u.get("Order"),
                }
                for u in units
                if isinstance(u, dict)
            ]
            _LOGGER.info(
                "KMD heat meter units (kundeforhold %s, kind=%s): %s",
                account.get("customer_index"),
                classify_kmd_meter(mp),
                available_units,
            )

            m3_unit = KMDClient.find_unit(units, "m3") or KMDClient.find_unit(units, "m³")
            temp_unit = KMDClient.find_unit(units, "°C") or KMDClient.find_unit(units, "C")

            now_local = dt_util.now()
            yr = now_local.year
            mo = now_local.month
            last_dom = calendar.monthrange(yr, mo)[1]
            cph_tz = await dt_util.async_get_time_zone("Europe/Copenhagen")

            state["meters"] = sanitize_meters_for_cache(meters)
            state["available_units"] = available_units
            state["has_direct_temp"] = bool(temp_unit)
            state["updated"] = now_local.isoformat(timespec="seconds")

            if kwh_unit:
                # 1. Monthly (ZoomLevel=1) for previous year + current year
                monthly_map = state.setdefault("monthly", {})
                annual_map = state.setdefault("annual", {})
                monthly_fetched_ok = False
                for target_yr in (yr - 1, yr):
                    yr_s = str(target_yr)
                    try:
                        m_raw = await self.client.get_consumption_timeseries(
                            mp["InstallationId"],
                            mp["MeasurementPointId"],
                            kwh_unit,
                            1,
                            datetime(target_yr, 1, 1),
                            datetime(target_yr, 12, 31),
                        )
                        monthly_fetched_ok = True
                        s_list = m_raw.get("Series") or []
                        m_data = (s_list[0] or {}).get("Data") or [] if s_list else []
                        if m_data:
                            yr_dict = monthly_map.setdefault(yr_s, {})
                            for item in m_data:
                                df_str = item.get("DateFrom") or ""
                                if len(df_str) >= 7 and item.get("Value") is not None:
                                    m_idx = int(df_str[5:7])
                                    v = float(item["Value"]) * energy_factor
                                    yr_dict[M_KEYS[m_idx - 1]] = (
                                        int(v) if v.is_integer() else round(v, 2)
                                    )
                            m_tot = m_raw.get("Total") if isinstance(m_raw, dict) else None
                            raw_m_tot = m_tot.get("Value") if isinstance(m_tot, dict) else None
                            if _is_num(raw_m_tot) and float(raw_m_tot) > 0:
                                annual_map[yr_s] = round(float(raw_m_tot) * energy_factor)
                            else:
                                annual_map[yr_s] = round(
                                    sum(v for v in yr_dict.values() if isinstance(v, (int, float)))
                                )
                    except Exception as err:  # noqa: BLE001
                        _LOGGER.warning("Monthly fetch (%s) failed: %s", yr_s, err)

                if consumption_history_stale(state):
                    _LOGGER.info(
                        "KMD daily/hourly history does not match monthly totals; "
                        "clearing cached history for a full heat-meter backfill"
                    )
                    for key in (
                        "daily_kwh_history",
                        "daily_history_fetched_on",
                        "hourly_kwh",
                        "hourly_m3",
                        "hourly_temp",
                        "hourly_kwh_points",
                        "hourly_backfill_fetched_on",
                        "hourly",
                        "statistics_imported_on",
                        "statistics_imported",
                    ):
                        state.pop(key, None)
                    first_sync = True

                # 2. Daily (ZoomLevel=2) for current month
                d_raw: dict[str, Any] = {}
                try:
                    d_raw = await self.client.get_consumption_timeseries(
                        mp["InstallationId"],
                        mp["MeasurementPointId"],
                        kwh_unit,
                        2,
                        datetime(yr, mo, 1),
                        datetime(yr, mo, last_dom),
                    )
                except aiohttp.ClientResponseError as err:
                    if err.status in (401, 403) or not monthly_fetched_ok:
                        raise
                    _LOGGER.warning(
                        "Optional KMD daily fetch (%s-%02d) failed (HTTP %s); keeping monthly data",
                        yr,
                        mo,
                        err.status,
                    )
                except Exception as err:  # noqa: BLE001
                    if not monthly_fetched_ok:
                        raise
                    _LOGGER.warning(
                        "Optional KMD daily fetch (%s-%02d) failed: %s", yr, mo, err
                    )
                d_s_list = d_raw.get("Series") or []
                d_data = (d_s_list[0] or {}).get("Data") or [] if d_s_list else []
                days: dict[str, int | float] = {}
                complete_vals: list[int | float] = []
                complete_day_dts: list[datetime] = []
                latest_date: str | None = None
                latest_complete = False
                for item in d_data:
                    val = item.get("Value")
                    is_comp = bool(item.get("IsComplete"))
                    if is_comp or (val is not None and float(val) > 0):
                        df_str = item.get("DateFrom") or ""
                        if len(df_str) >= 10:
                            d_num = str(int(df_str[8:10]))
                            fv = float(val or 0) * energy_factor
                            num_v: int | float = int(fv) if fv.is_integer() else round(fv, 2)
                            days[d_num] = num_v
                            latest_date = df_str[:10]
                            latest_complete = is_comp
                            if is_comp:
                                complete_vals.append(num_v)
                                complete_day_dts.append(datetime.fromisoformat(latest_date))
                if days:
                    vals = list(days.values())
                    stat_vals = complete_vals or vals
                    d_tot = d_raw.get("Total") if isinstance(d_raw, dict) else None
                    raw_d_tot = d_tot.get("Value") if isinstance(d_tot, dict) else None
                    daily_total = (
                        round(float(raw_d_tot) * energy_factor, 2)
                        if _is_num(raw_d_tot) and float(raw_d_tot) > 0
                        else round(sum(vals), 2)
                    )
                    history = dict(state.get("daily_kwh_history") or {})
                    for d_num, val in days.items():
                        try:
                            history[f"{yr}-{mo:02d}-{int(d_num):02d}"] = val
                        except (TypeError, ValueError):
                            continue
                    state["daily_kwh_history"] = history
                    state["daily"] = {
                        "month": f"{M_FULL[mo - 1]} {yr}",
                        "days": days,
                        "total": daily_total,
                        "gennemsnit": round(sum(stat_vals) / len(stat_vals), 1),
                        "minimum": min(stat_vals),
                        "maksimum": max(stat_vals),
                        "latest_date": latest_date,
                        "latest_complete": latest_complete,
                    }

                # 3. Hourly (ZoomLevel=3) across complete MTD days
                if complete_day_dts:
                    h_series: list[dict[str, Any]] = []
                    try:
                        h_series = await self.client.get_hourly_with_fallback(
                            mp["InstallationId"],
                            mp["MeasurementPointId"],
                            kwh_unit,
                            complete_day_dts[0],
                            complete_day_dts[-1] + timedelta(days=1),
                        )
                    except aiohttp.ClientResponseError as err:
                        if err.status in (401, 403):
                            raise
                        _LOGGER.warning(
                            "Optional KMD hourly MTD fetch failed (HTTP %s); keeping daily/monthly data",
                            err.status,
                        )
                    except Exception as err:  # noqa: BLE001
                        _LOGGER.warning("Optional KMD hourly MTD fetch failed: %s", err)
                    state["hourly_kwh_points"] = len(h_series)
                    state["hourly_kwh"] = merge_hourly_points(
                        state.get("hourly_kwh") or [],
                        [p for x in h_series if (p := compact_hourly_point(x, factor=energy_factor))],
                    )
                    valid_day_isos = {d.date().isoformat() for d in complete_day_dts}
                    by_day: dict[str, dict[int, list[float]]] = {}
                    for x in h_series:
                        df_raw = x.get("DateFrom") or ""
                        if not df_raw:
                            continue
                        dt_obj = _parse_iso_dt(df_raw)
                        if not dt_obj:
                            continue
                        dt_loc = (
                            dt_obj.astimezone(cph_tz)
                            if dt_obj.tzinfo
                            else dt_obj.replace(tzinfo=cph_tz)
                        )
                        day_iso = dt_loc.date().isoformat()
                        if day_iso not in valid_day_isos:
                            continue
                        by_day.setdefault(day_iso, {}).setdefault(dt_loc.hour, []).append(
                            float(x.get("Value") or 0) * energy_factor
                        )
                    buckets: list[list[float]] = [[] for _ in range(24)]
                    n_days = 0
                    for day_hrs in by_day.values():
                        if len(day_hrs) < 23:
                            continue
                        hr_avgs = {hr_idx: sum(vals) / len(vals) for hr_idx, vals in day_hrs.items()}
                        nonzero_hrs = sum(1 for v in hr_avgs.values() if v > 0)
                        if nonzero_hrs >= 12:
                            n_days += 1
                            for hr_idx, val in hr_avgs.items():
                                if 0 <= hr_idx < 24:
                                    buckets[hr_idx].append(val)
                    if h_series:
                        raw_sample = [
                            (x.get("DateFrom"), x.get("Value"), x.get("IsComplete"))
                            for x in (h_series[:3] + (h_series[-3:] if len(h_series) > 3 else []))
                        ]
                    else:
                        raw_sample = []
                    if n_days >= 1 and all(buckets):
                        avg_24 = [round(sum(b) / len(b), 2) for b in buckets]
                        _LOGGER.info(
                            "KMD hourly MTD profile: n_days=%d, points=%d, sum(avg_24)=%.2f kWh/d vs daily_avg=%s, sample=%s, avg_24=%s",
                            n_days,
                            len(h_series),
                            sum(avg_24),
                            (state.get("daily") or {}).get("gennemsnit"),
                            raw_sample,
                            avg_24,
                        )
                        hr_obj = state.setdefault("hourly", {})
                        hr_obj["period"] = f"{M_KEYS[mo - 1].lower()}-{yr} MTD ({n_days} dage)"
                        hr_obj["days_averaged"] = n_days
                        hr_obj["kwh"] = avg_24
                    elif h_series:
                        _LOGGER.info(
                            "KMD hourly MTD skipped: n_days=%d, points=%d, sample=%s",
                            n_days,
                            len(h_series),
                            raw_sample,
                        )
                        state.pop("hourly", None)
                    else:
                        state.pop("hourly", None)

            cph_today = copenhagen_today(now_local)
            start_mo = datetime(yr, mo, 1)
            month_hourly_end = max(
                start_mo + timedelta(days=1),
                min(
                    datetime(yr, mo, last_dom) + timedelta(days=1),
                    datetime(cph_today.year, cph_today.month, cph_today.day) + timedelta(days=1),
                ),
            )
            if m3_unit:
                try:
                    m3_series = await self.client.get_hourly_with_fallback(
                        mp["InstallationId"],
                        mp["MeasurementPointId"],
                        m3_unit,
                        start_mo,
                        month_hourly_end,
                    )
                    state["hourly_m3"] = merge_hourly_points(
                        state.get("hourly_m3") or [],
                        [p for x in m3_series if (p := compact_hourly_point(x))],
                    )
                except aiohttp.ClientResponseError as err:
                    if err.status in (401, 403):
                        raise
                    _LOGGER.warning("Optional KMD hourly (m3) fetch failed (HTTP %s)", err.status)
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Optional KMD hourly (m3) fetch failed: %s", err)
            if temp_unit:
                try:
                    state["hourly_temp"] = await self.client.get_hourly_with_fallback(
                        mp["InstallationId"],
                        mp["MeasurementPointId"],
                        temp_unit,
                        start_mo,
                        month_hourly_end,
                    )
                except aiohttp.ClientResponseError as err:
                    if err.status in (401, 403):
                        raise
                    _LOGGER.warning("Optional KMD hourly (temp) fetch failed (HTTP %s)", err.status)
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Optional KMD hourly (temp) fetch failed: %s", err)

            # 3b. Optional cooling endpoint
            get_cooling_fn = getattr(self.client, "get_cooling_info", None)
            if get_cooling_fn and mp.get("MeasurementPointId"):
                try:
                    c_mon = await get_cooling_fn(
                        mp["MeasurementPointId"],
                        mp.get("MeterTypeId"),
                        2,
                        datetime(yr, 1, 1),
                        datetime(yr, 12, 31),
                    )
                    mon_counts = _apply_kmd_cooling_monthly(state, yr, mo, c_mon)
                    daily_rows = 0
                    if isinstance(c_mon, dict) and (c_mon.get("CoolingData") or []):
                        try:
                            c_day = await get_cooling_fn(
                                mp["MeasurementPointId"],
                                mp.get("MeterTypeId"),
                                3,
                                datetime(yr, mo, 1),
                                datetime(yr, mo, last_dom),
                            )
                            daily_rows = _apply_kmd_cooling_daily(
                                state,
                                yr,
                                mo,
                                c_day,
                                populate_m3=not bool(m3_unit),
                            )
                        except Exception as err:  # noqa: BLE001
                            _LOGGER.debug("Optional KMD daily cooling fetch failed: %s", err)
                    cooling_summary = {**mon_counts, "daily_rows": daily_rows}
                    state["kmd_cooling"] = cooling_summary
                    if any(cooling_summary.values()):
                        _LOGGER.info("KMD cooling summary: %s", cooling_summary)
                except Exception as err:  # noqa: BLE001
                    _LOGGER.debug("Optional KMD cooling fetch failed: %s", err)

            if state.get("hourly_temp") and not (state.get("return_temp") or {}).get(f"monthly_{yr}"):
                _populate_return_temp_from_hourly(state, yr)

            # 4. Settlement period + Forecast overview
            try:
                sp = await self.client.get_current_settlement_period()
                state["settlement_period"] = sp
                if kwh_unit and isinstance(sp, dict):
                    df = _parse_iso_dt(sp.get("DateFrom"))
                    dt_end = _parse_iso_dt(sp.get("DateTo"))
                    if df and dt_end:
                        ov = await self.client.get_consumption_overview(
                            mp["InstallationId"], mp["MeasurementPointId"], kwh_unit, df, dt_end
                        )
                        state["overview"] = ov
                        if ov.get("Actual") and ov.get("Expected"):
                            df_p = str(sp.get("DateFrom"))[:10].split("-")
                            dt_p = str(sp.get("DateTo"))[:10].split("-")
                            act_kwh = round(float(ov["Actual"]["Value"]) * energy_factor)
                            state["forecast"] = {
                                "period": f"{df_p[2]}.{df_p[1]}.{df_p[0]} - {dt_p[2]}.{dt_p[1]}.{dt_p[0]}",
                                "expected_kwh": act_kwh,
                                "kmd_actual_kwh": act_kwh,
                                "budget_kwh": round(float(ov["Expected"]["Value"]) * energy_factor),
                                "source": "kmd",
                            }
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Optional settlement/overview failed: %s", err)

            # 5. Balance & Invoices
            try:
                bal = await self.client.get_balance()
                state["balance"] = bal
                bl_obj = state.setdefault("billing", {})
                if isinstance(bal, dict) and bal.get("Balance") is not None:
                    bl_obj["saldo_kr"] = round(float(bal["Balance"]), 2)
                stmt = await self.client.get_balance_statement(0, 10)
                invs = [x for x in stmt if x.get("Type") == "2" and (x.get("Amount") or 0) > 0]
                if invs:
                    latest = invs[0]
                    dt_p = str(latest["Date"])[:10].split("-")
                    bl_obj["last_bill_date"] = f"{dt_p[2]}.{dt_p[1]}.{dt_p[0]}"
                    bl_obj["last_bill_kr"] = round(float(latest["Amount"]), 2)
                    yr_sum = sum(float(x["Amount"]) for x in invs if str(x.get("Year")) == str(yr))
                    if yr_sum > 0:
                        bl_obj[f"total_{yr}_kr"] = round(yr_sum, 2)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Optional balance/statement failed: %s", err)

            # 6. Open-Meteo weather + insights
            await self._async_update_weather(state)

            try:
                await self._async_fill_gap_since_last_sync(
                    state, mp, kwh_unit, m3_unit, copenhagen_today(now_local)
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Optional gap fill since last sync failed: %s", err)
            try:
                await self._async_backfill_history(
                    state, mp, kwh_unit, m3_unit, copenhagen_today(now_local), first_sync
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Optional history backfill failed: %s", err)

            self._enrich_derived(state)
            try:
                await self._async_import_statistics(
                    state, day=copenhagen_today(now_local)
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Optional Energy statistics import failed: %s", err)

            return state
        except aiohttp.ClientResponseError as err:
            ep = _safe_kmd_error_path(err)
            if err.status in (401, 403):
                _LOGGER.warning(
                    "KMD auth error HTTP %s%s", err.status, f" on {ep}" if ep else ""
                )
                raise KMDLoginError(
                    f"KMD afviste login (HTTP {err.status}) — prøv at synkronisere igen"
                ) from None
            _LOGGER.warning(
                "KMD API error HTTP %s%s", err.status, f" on {ep}" if ep else ""
            )
            raise RuntimeError(
                f"KMD API-fejl (HTTP {err.status}{f' på {ep}' if ep else ''})"
            ) from None

    async def async_sync_with_token(
        self,
        access_token: str,
        customer_id: str | None = None,
        customer_number: str | None = None,
    ) -> None:
        """Run one sync with a fresh access token, then discard the token."""
        async with self._get_sync_lock():
            async with self._get_state_lock():
                state = await self._async_load_cache()
            await async_load_utilities(self.hass)
            before = set(entity_capabilities(self.backend, self._detected_capabilities_for(state)))
            state.pop("token_expired", None)
            self.client = self._make_client(access_token, customer_id, customer_number)
            try:
                state = await self._async_fetch_from_kmd(state)
            except KMDSupplySelectionError as err:
                async with self._get_state_lock():
                    state["kmd_supplies"] = err.supplies
                    state.update(self._meta_preserving_thresholds(state))
                    await self._async_save_cache(state)
                    self.async_set_updated_data(state)
                raise
            finally:
                self.client = None
            async with self._get_state_lock():
                self.last_sync = dt_util.utcnow()
                state["last_sync"] = self.last_sync.isoformat(timespec="seconds")
                self._initial_setup_complete = True
                state["initial_setup_complete"] = True
                state.update(self._meta_preserving_thresholds(state))
                await self._async_save_cache(state)
                self._reminder_sig = None
                self.async_set_updated_data(state)
            self._schedule_reload_if_capabilities_grew(state, before)

    async def async_update_token(
        self,
        access_token: str,
        customer_id: str | None = None,
        customer_number: str | None = None,
    ) -> None:
        """Backwards-compatible alias: one-shot sync with a pasted token (not stored)."""
        await self.async_sync_with_token(access_token, customer_id, customer_number)

    # ------------------------------------------------------------------
    # E|Forsyning backend (forbrugernummer + webpinkode, no MitID)
    # ------------------------------------------------------------------
    def _make_eforsyning_client(self) -> EforsyningClient:
        return EforsyningClient(
            async_get_clientsession(self.hass),
            str(self._opt(CONF_EF_USERNAME, "") or ""),
            str(self._opt(CONF_EF_PASSWORD, "") or ""),
            str(self._opt(CONF_EF_SUPPLIER_ID, "") or ""),
            self._opt(CONF_EF_INSTALLATION_ID),
        )

    async def async_sync_eforsyning(self) -> None:
        """One E|Forsyning sync: login -> daily readings -> map -> statistics."""
        async with self._get_sync_lock():
            async with self._get_state_lock():
                state = await self._async_load_cache()
            await async_load_utilities(self.hass)
            before = set(entity_capabilities(self.backend, self._detected_capabilities_for(state)))
            today = copenhagen_today()
            first_sync = not (state.get("daily_kwh_history") or {})
            client = self._make_eforsyning_client()
            try:
                fetched = await client.async_fetch(today, years_back=1 if first_sync else 0)
            except EforsyningLoginError as err:
                raise KMDLoginError(sanitize_error_message(err, max_len=160)) from None
            except Exception as err:  # noqa: BLE001
                raise RuntimeError(
                    sanitize_error_message(err, max_len=160)
                    or f"E|Forsyning-fejl ({type(err).__name__})"
                ) from None
            finally:
                client.discard_credentials()
            apply_eforsyning_data(state, fetched, today)
            await self._async_finish_backend_sync(state, today)
            self._schedule_reload_if_capabilities_grew(state, before)

    async def _async_finish_backend_sync(self, state: dict[str, Any], today: dt_mod.date) -> None:
        """Shared tail of a non-MitID sync: derive, import statistics, save, publish."""
        state["updated"] = dt_util.now().isoformat(timespec="seconds")
        await self._async_update_weather(state)
        async with self._get_state_lock():
            self._enrich_derived(state)
            try:
                await self._async_import_statistics(state, day=today)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Optional Energy statistics import failed: %s", err)
            self.last_sync = dt_util.utcnow()
            state["last_sync"] = self.last_sync.isoformat(timespec="seconds")
            self._initial_setup_complete = True
            state["initial_setup_complete"] = True
            state.update(self._meta_preserving_thresholds(state))
            await self._async_save_cache(state)
            self._reminder_sig = None
            self._async_clear_auth_repair()
            self.async_set_updated_data(state)

    # ------------------------------------------------------------------
    # Watts On backend (Aalborg Forsyning; rotating Azure AD B2C refresh token)
    # ------------------------------------------------------------------
    async def _async_store_watts_token(self, token: str, expires_at: str | None) -> None:
        """Persist a rotated refresh token without triggering a mid-sync refresh."""
        data = {**self.entry.data, CONF_WATTS_REFRESH_TOKEN: token}
        if expires_at:
            data[CONF_WATTS_REFRESH_EXPIRES_AT] = expires_at
        self._async_update_entry_silently(data=data)

    def _make_wattson_client(self) -> WattsOnClient:
        client = WattsOnClient(
            async_get_clientsession(self.hass),
            str(self.entry.data.get(CONF_WATTS_REFRESH_TOKEN) or ""),
            on_refresh_token=self._async_store_watts_token,
        )
        client.user_id = self.entry.data.get(CONF_WATTS_USER_ID) or None
        return client

    async def async_sync_wattson(self, *, automatic: bool = False) -> None:
        """One Watts On sync: refresh token -> heat intervals -> map -> statistics."""
        if not self.entry.data.get(CONF_WATTS_REFRESH_TOKEN):
            raise KMDLoginError("Watts On-login mangler — genkonfigurer integrationen")
        async with self._get_sync_lock():
            async with self._get_state_lock():
                state = await self._async_load_cache()
            await async_load_utilities(self.hass)
            today = copenhagen_today()
            today_s = today.isoformat()
            yesterday_s = (today - dt_mod.timedelta(days=1)).isoformat()
            meta_prev = state.get("wattson") or {}
            client = self._make_wattson_client()
            device_id = str(self.entry.data.get(CONF_WATTS_DEVICE_ID) or "")
            device_meta = dict(meta_prev.get("device") or {})
            endpoint = str(self._opt(CONF_WATTS_ENDPOINT, "") or "").strip() or meta_prev.get(
                "endpoint"
            )
            stored = state.get("wattson_hours") or {}
            if stored:
                newest = datetime.fromisoformat(max(stored))
                start = dt_util.start_of_local_day(dt_util.as_local(newest) - timedelta(days=2))
            else:
                start = dt_util.start_of_local_day(dt_util.now().replace(month=1, day=1))
            util_fetched_on = meta_prev.get("utilisations_fetched_on")
            util_fetched_slot = meta_prev.get("utilisations_fetched_slot")
            now_slot = f"{today_s}:{dt_util.now(DK_TZ).hour // 6}"
            try:
                if not device_id or not device_meta:
                    devices = await client.async_devices()
                    heat = [d for d in devices if d.get("kind") == "heat"]
                    chosen = (
                        next((d for d in devices if d["id"] == device_id), None)
                        if device_id
                        else None
                    ) or (heat[0] if heat else None)
                    if chosen is None:
                        kinds = sorted({str(d.get("kind") or d.get("type") or "?") for d in devices})
                        raise RuntimeError(
                            "Ingen varmemåler fundet i Watts On-kontoen (fandt: "
                            + (", ".join(kinds) or "ingen")
                            + ")"
                        )
                    device_id = chosen["id"]
                    device_meta = {k: chosen.get(k) for k in ("kind", "type", "unit")}
                    if device_id != self.entry.data.get(CONF_WATTS_DEVICE_ID):
                        self._async_update_entry_silently(
                            data={**self.entry.data, CONF_WATTS_DEVICE_ID: device_id}
                        )
                used, items, probe = await client.async_heat_consumptions(
                    device_id, start, endpoint or None
                )
                parsed = parse_heat_items(
                    items,
                    unit_hint=device_meta.get("unit"),
                    unit_override=str(self._opt(CONF_WATTS_ENERGY_UNIT, "auto") or "auto"),
                )
                cached_utils = state.get("wattson_utilisations") or {}
                prev_util_status = meta_prev.get("utilisations_status")
                skip_util_fetch = automatic and (
                    (isinstance(cached_utils, Mapping) and yesterday_s in cached_utils)
                    or (prev_util_status == "not_found" and util_fetched_on == today_s)
                    or (
                        util_fetched_slot == now_slot
                        and prev_util_status in ("ok", "empty", "not_found")
                    )
                )
                utilisations: list[dict[str, Any]] = []
                if skip_util_fetch:
                    util_status = str(prev_util_status or ("ok" if cached_utils else "cached"))
                else:
                    cached_u_days = [
                        k
                        for k in (cached_utils if isinstance(cached_utils, Mapping) else {})
                        if isinstance(k, str) and len(k) >= 10
                    ]
                    if cached_u_days:
                        last_rt = dt_mod.date.fromisoformat(max(cached_u_days)[:10])
                        util_start = dt_util.start_of_local_day(
                            datetime(last_rt.year, last_rt.month, last_rt.day, tzinfo=DK_TZ)
                            - timedelta(days=14)
                        )
                    else:
                        util_start = dt_util.start_of_local_day(
                            datetime(today.year, today.month, today.day, tzinfo=DK_TZ)
                            - timedelta(days=365)
                        )
                    try:
                        raw_utils = await client.async_heat_utilisations(device_id, util_start)
                    except WattsOnNotFound:
                        util_status = "not_found"
                        util_fetched_on = today_s
                        util_fetched_slot = now_slot
                    except (WattsOnRateLimited, WattsOnError) as err:
                        util_status = "error"
                        _LOGGER.debug(
                            "Optional Watts On utilisations fetch skipped: %s",
                            type(err).__name__,
                        )
                    else:
                        utilisations = parse_heat_utilisations(raw_utils)
                        util_status = "ok" if (utilisations or cached_utils) else "empty"
                        util_fetched_on = today_s
                        util_fetched_slot = now_slot
            except WattsOnAuthError:
                raise KMDLoginError(
                    "Watts On-login er udløbet — vælg Genkonfigurer på integrationen og log ind igen"
                ) from None
            except WattsOnRateLimited:
                raise RuntimeError("Watts On beder os vente (for mange forespørgsler)") from None
            except WattsOnNotFound:
                raise RuntimeError(
                    "Fandt ikke Watts On-adressen til varmedata — se README (beta)"
                ) from None
            except WattsOnError as err:
                raise RuntimeError(
                    sanitize_error_message(err, max_len=160) or "Watts On-fejl"
                ) from None
            finally:
                client.discard()
            temp_weighting = resolve_tariff(
                self.entry, today=today, utilities=cached_utilities()
            ).temp_weighting
            before = set(entity_capabilities(self.backend, self._detected_capabilities_for(state)))
            apply_wattson_data(
                state,
                parsed,
                today,
                {
                    "endpoint": used,
                    "probe": probe,
                    "device": device_meta,
                    "requests_last_sync": client.requests,
                    "fetched_from": start.isoformat(),
                    "utilisations_status": util_status,
                    "utilisations_fetched_on": util_fetched_on,
                    "utilisations_fetched_slot": util_fetched_slot,
                },
                utilisations=utilisations,
                temp_weight_by=temp_weighting,
            )
            await self._async_finish_backend_sync(state, today)
            self._schedule_reload_if_capabilities_grew(state, before)

    # ------------------------------------------------------------------
    # KMD EnergyKey / Webtools 3 backend (username + password, no MitID)
    # ------------------------------------------------------------------
    @staticmethod
    def _cached_hourly_days_from_store(state: Mapping[str, Any], key: str) -> set[str]:
        by_day: dict[dt_mod.date, set[datetime]] = {}
        store = state.get(key)
        if not isinstance(store, Mapping):
            return set()
        for start_s in store:
            try:
                raw_dt = datetime.fromisoformat(str(start_s))
                if raw_dt.tzinfo is None:
                    raw_dt = raw_dt.replace(tzinfo=DK_TZ)
                utc_hour = raw_dt.astimezone(dt_mod.timezone.utc).replace(
                    minute=0, second=0, microsecond=0
                )
                day = utc_hour.astimezone(DK_TZ).date()
            except (ValueError, OverflowError):
                continue
            by_day.setdefault(day, set()).add(utc_hour)

        complete = set()
        for day, hours in by_day.items():
            midnight = datetime.combine(day, dt_mod.time.min, tzinfo=DK_TZ)
            following = midnight + timedelta(days=1)
            duration = following.astimezone(dt_mod.timezone.utc) - midnight.astimezone(dt_mod.timezone.utc)
            if len(hours) * timedelta(hours=1) == duration:
                complete.add(day.isoformat())
        return complete

    @classmethod
    def _cached_webtools_hourly_days(cls, state: Mapping[str, Any]) -> set[str]:
        return cls._cached_hourly_days_from_store(state, "webtools_hours")

    def _make_webtools_client(self, ssl_context: Any = None) -> WebtoolsClient:
        portal_url = str(self._opt(CONF_PORTAL_URL, self._portal_url) or self._portal_url or "")
        item_id = self._opt(CONF_WT_ITEM_ID)
        item_category = str(
            self._opt(CONF_WT_ITEM_CATEGORY, DEFAULT_WT_ITEM_CATEGORY)
            or DEFAULT_WT_ITEM_CATEGORY
        )
        return WebtoolsClient(
            portal_url,
            str(self._opt(CONF_WT_USERNAME, "") or ""),
            str(self._opt(CONF_WT_PASSWORD, "") or ""),
            item_id=str(item_id) if item_id else None,
            item_category=item_category,
            ssl_context=ssl_context,
        )

    async def async_sync_webtools(self) -> None:
        """One Webtools 3 sync: login -> meter/views -> daily/hourly/cooling -> statistics."""
        async with self._get_sync_lock():
            async with self._get_state_lock():
                state = await self._async_load_cache()
            await async_load_utilities(self.hass)
            before = set(entity_capabilities(self.backend, self._detected_capabilities_for(state)))
            today = copenhagen_today()
            first_sync = not (state.get("daily_kwh_history") or {})
            cached_hourly_days = self._cached_webtools_hourly_days(state)
            ssl_ctx = await async_get_webtools_ssl_context(self.hass)
            client = self._make_webtools_client(ssl_context=ssl_ctx)
            try:
                fetched = await client.async_fetch(
                    today,
                    first_sync=first_sync,
                    cached_hourly_days=cached_hourly_days,
                )
            except WebtoolsLoginError as err:
                raise KMDLoginError(sanitize_error_message(err, max_len=160)) from None
            except WebtoolsError as err:
                raise RuntimeError(
                    sanitize_error_message(err, max_len=160) or "Webtools-fejl"
                ) from None
            except Exception as err:  # noqa: BLE001
                raise RuntimeError(
                    sanitize_error_message(err, max_len=160) or "Webtools-fejl"
                ) from None
            finally:
                await client.async_close()
                client.discard_credentials()

            meter = fetched.get("meter") if isinstance(fetched, Mapping) else None
            if isinstance(meter, Mapping) and meter.get("id"):
                meter_id = str(meter["id"])
                meter_cat = str(meter.get("category") or DEFAULT_WT_ITEM_CATEGORY)
                if (
                    meter_id != self.entry.data.get(CONF_WT_ITEM_ID)
                    or meter_cat != self.entry.data.get(CONF_WT_ITEM_CATEGORY)
                ):
                    self._async_update_entry_silently(
                        data={
                            **self.entry.data,
                            CONF_WT_ITEM_ID: meter_id,
                            CONF_WT_ITEM_CATEGORY: meter_cat,
                        }
                    )

            apply_webtools_data(state, fetched, today)
            await self._async_finish_backend_sync(state, today)
            self._schedule_reload_if_capabilities_grew(state, before)

    # ------------------------------------------------------------------
    # Verdo Selvbetjening backend (MitID or email + password)
    # ------------------------------------------------------------------
    @classmethod
    def _cached_verdo_hourly_days(cls, state: Mapping[str, Any]) -> set[str]:
        return cls._cached_hourly_days_from_store(state, "verdo_hours")

    def _make_verdo_client(
        self,
        *,
        session: Any = None,
        user_token: str | None = None,
    ) -> VerdoClient:
        portal_url = str(
            self._opt(CONF_PORTAL_URL, self._portal_url)
            or self._portal_url
            or VERDO_DEFAULT_PORTAL_URL
        )
        contract = self._opt(CONF_VERDO_CONTRACT)
        cid = self._opt(CONF_VERDO_CID)
        return VerdoClient(
            portal_url,
            str(self._opt(CONF_VERDO_USERNAME, "") or ""),
            str(self._opt(CONF_VERDO_PASSWORD, "") or ""),
            contract=str(contract) if contract else None,
            cid=str(cid) if cid else None,
            session=session,
            user_token=user_token,
        )

    async def _async_finish_verdo_fetch(
        self,
        state: dict[str, Any],
        fetched: dict[str, Any],
        today: dt_mod.date,
        before: set[str],
    ) -> None:
        cmeta = fetched.get("contract_meta") if isinstance(fetched, Mapping) else None
        if isinstance(cmeta, Mapping) and cmeta.get("cid") and cmeta.get("contract"):
            cid_val = str(cmeta["cid"])
            contract_val = str(cmeta["contract"])
            if (
                cid_val != self.entry.data.get(CONF_VERDO_CID)
                or contract_val != self.entry.data.get(CONF_VERDO_CONTRACT)
            ):
                self._async_update_entry_silently(
                    data={
                        **self.entry.data,
                        CONF_VERDO_CID: cid_val,
                        CONF_VERDO_CONTRACT: contract_val,
                    }
                )
        apply_verdo_data(
            state,
            fetched,
            today,
            cooling_low_limit=VERDO_COOLING_MIN_TARGET_C,
        )
        await self._async_finish_backend_sync(state, today)
        self._schedule_reload_if_capabilities_grew(state, before)

    @staticmethod
    def _verdo_sync_flags(
        state: Mapping[str, Any], today: dt_mod.date
    ) -> tuple[bool, bool]:
        """Return ``(first_sync, include_prev_year_monthly)`` for Verdo fetches."""
        daily_hist = state.get("daily_kwh_history") or {}
        verdo_meta = state.get("verdo") or {}
        prev_yr_s = str(today.year - 1)
        pos_months = {
            str(d)[:7]
            for d, v in daily_hist.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
        }
        first_sync = (not daily_hist) or (
            not verdo_meta.get("history_v2") and len(pos_months) < 6
        )
        has_prev_monthly = bool((state.get("monthly") or {}).get(prev_yr_s))
        cool = state.get("cooling") or {}
        has_prev_cool = bool(cool.get(f"monthly_{prev_yr_s}"))
        has_prev_cool_ann = bool((cool.get("annual") or {}).get(prev_yr_s))
        include_prev_year_monthly = (
            first_sync
            or (not has_prev_monthly)
            or (has_prev_cool_ann and not has_prev_cool)
        )
        return (first_sync, include_prev_year_monthly)

    async def _async_sync_verdo_common(
        self,
        *,
        session: Any = None,
        user_token: str | None = None,
    ) -> None:
        async with self._get_sync_lock():
            async with self._get_state_lock():
                state = await self._async_load_cache()
            await async_load_utilities(self.hass)
            before = set(self._entity_capabilities_for(state))
            today = copenhagen_today()
            first_sync, include_prev_year_monthly = self._verdo_sync_flags(state, today)
            cached_hourly_days = self._cached_verdo_hourly_days(state)

            client: Any = None
            try:
                client = await self.hass.async_add_executor_job(
                    lambda: self._make_verdo_client(session=session, user_token=user_token)
                )
                async_fetch_fn = getattr(client, "async_fetch", None)
                use_async_fetch = inspect.iscoroutinefunction(async_fetch_fn) and (
                    not isinstance(client, VerdoClient)
                    or isinstance(getattr(client, "session", None), UrllibSession)
                )
                if use_async_fetch:
                    fetched = await async_fetch_fn(
                        today,
                        first_sync=first_sync,
                        include_prev_year_monthly=include_prev_year_monthly,
                        cached_hourly_days=cached_hourly_days,
                    )
                else:
                    fetched = await self.hass.async_add_executor_job(
                        lambda: client.fetch(
                            today,
                            first_sync=first_sync,
                            include_prev_year_monthly=include_prev_year_monthly,
                            cached_hourly_days=cached_hourly_days,
                        )
                    )
            except VerdoLoginError as err:
                raise KMDLoginError(sanitize_error_message(err, max_len=160)) from None
            except VerdoError as err:
                raise RuntimeError(
                    sanitize_error_message(err, max_len=160) or "Verdo-fejl"
                ) from None
            except Exception as err:  # noqa: BLE001
                raise RuntimeError(
                    sanitize_error_message(err, max_len=160) or "Verdo-fejl"
                ) from None
            finally:
                if client is not None:
                    client.discard_credentials()
            await self._async_finish_verdo_fetch(state, fetched, today, before)

    async def async_sync_verdo(self) -> None:
        """One Verdo email+password sync: FoxIDs login -> contracts -> charts -> stats."""
        await self._async_sync_verdo_common()

    async def async_sync_verdo_with_session(self, session: Any, user_token: str) -> None:
        """One Verdo MitID sync using an already-authenticated session and token."""
        await self._async_sync_verdo_common(session=session, user_token=user_token)

    # ------------------------------------------------------------------
    # Forsyning Online (365Portal, e.g. Guldborgsund Forsyning — #155)
    # ------------------------------------------------------------------
    @classmethod
    def _cached_forsyningonline_hourly_days(cls, state: Mapping[str, Any]) -> set[str]:
        return cls._cached_hourly_days_from_store(state, "forsyningonline_hours")

    def _make_forsyningonline_client(
        self,
        *,
        session: Any = None,
        user_token: str | None = None,
        auth_method: str | None = None,
    ) -> ForsyningOnlineClient:
        portal_url = str(
            self._opt(CONF_PORTAL_URL, self._portal_url)
            or self._portal_url
            or FORSYNINGONLINE_DEFAULT_PORTAL_URL
        )
        loc_guid = self._opt(CONF_FO_LOCATION_GUID)
        rel_id = self._opt(CONF_FO_RELATION_ID)
        prefix = self._opt(CONF_FO_PREFIX)
        method = auth_method or self.forsyningonline_auth_method
        return ForsyningOnlineClient(
            portal_url,
            str(self._opt(CONF_FO_USERNAME, "") or ""),
            str(self._opt(CONF_FO_PASSWORD, "") or ""),
            prefix=str(prefix) if prefix else None,
            location_guid=str(loc_guid) if loc_guid else None,
            relation_id=str(rel_id) if rel_id else None,
            session=session,
            user_token=user_token,
            auth_method=method,
        )

    async def _async_maybe_notify_beta_feedback(self, state: dict[str, Any]) -> None:
        """Create/update one persistent HA notification for unconfirmed #155 testers."""
        if state.get("utility_status") == "confirmed":
            return
        fo_meta = state.get("forsyningonline")
        if not isinstance(fo_meta, dict):
            return
        mode = "probe_only" if fo_meta.get("probe_only") else "has_data"
        if fo_meta.get("feedback_notified_mode") == mode:
            return
        util_name = str(
            self.entry.data.get(CONF_UTILITY) or self.entry.title or "Guldborgsund Forsyning"
        )
        probe = fo_meta.get("probe_log") if isinstance(fo_meta.get("probe_log"), Mapping) else {}
        counts = probe.get("counts") if isinstance(probe.get("counts"), Mapping) else {}
        if mode == "probe_only":
            body = (
                f"Login mod **{util_name}** lykkedes, men 0 fjernvarmerækker matchede automatisk endnu.\n\n"
                "Åbn **Dansk Fjernvarme**-kortet på dit dashboard og tryk **📋 Kopiér test-log** → "
                "**💬 Åbn #155 på GitHub** (eller hent *Download diagnostik*). "
                "Loggen er 100 % renset for adgangskoder, tokens, GUID'er, navn, adresse og forbrugstal."
            )
        else:
            body = (
                f"Første test-synkronisering mod **{util_name}** fandt data "
                f"(år={counts.get('annual_years', 0)}, måneder={counts.get('monthly_months', 0)}, "
                f"døgn={counts.get('daily_rows', 0)}, timer={counts.get('hourly_points', 0)}, "
                f"m³={counts.get('m3_days', 0)}).\n\n"
                "Hjælp med at bekræfte værket på **#155**: Åbn dashboard-kortet og tryk "
                "**📋 Kopiér test-log** → **💬 Åbn #155 på GitHub** "
                "(100 % renset for persondata og tokens)."
            )
        try:
            from homeassistant.components import persistent_notification

            persistent_notification.async_create(
                self.hass,
                body,
                title=f"🧪 {util_name} (#155) — test-tilbagemelding påkrævet",
                notification_id=f"{DOMAIN}_beta_feedback_{self.entry.entry_id}",
            )
            fo_meta["feedback_notified_mode"] = mode
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Beta feedback persistent notification failed: %s", err)

    async def _async_finish_forsyningonline_fetch(
        self,
        state: dict[str, Any],
        fetched: dict[str, Any],
        today: dt_mod.date,
        before: set[str],
    ) -> None:
        loc_meta = fetched.get("location_meta") if isinstance(fetched, Mapping) else None
        if isinstance(loc_meta, Mapping) and loc_meta.get("locationGuid"):
            guid_val = str(loc_meta["locationGuid"])
            rel_val = str(loc_meta.get("relationId") or "")
            if (
                guid_val != self.entry.data.get(CONF_FO_LOCATION_GUID)
                or rel_val != str(self.entry.data.get(CONF_FO_RELATION_ID) or "")
            ):
                self._async_update_entry_silently(
                    data={
                        **self.entry.data,
                        CONF_FO_LOCATION_GUID: guid_val,
                        CONF_FO_RELATION_ID: rel_val,
                    }
                )
        apply_forsyningonline_data(state, fetched, today)
        probe_only = bool(fetched.get("probe_only"))
        self.last_sync_probe_only = probe_only
        await self._async_maybe_notify_beta_feedback(state)
        await self._async_finish_backend_sync(state, today)
        if probe_only:
            self._push_sync_ui(
                "idle",
                "Test-tilstand (#155): Login OK, men ingen varmerækker matchede endnu — "
                "kopiér test-loggen på kortet og del i #155.",
            )
        self._schedule_reload_if_capabilities_grew(state, before)

    async def _async_sync_forsyningonline_common(
        self,
        *,
        session: Any = None,
        user_token: str | None = None,
        session_meta: Mapping[str, Any] | None = None,
    ) -> None:
        async with self._get_sync_lock():
            async with self._get_state_lock():
                state = await self._async_load_cache()
            await async_load_utilities(self.hass)
            before = set(self._entity_capabilities_for(state))
            today = copenhagen_today()
            first_sync = not bool(
                state.get("daily_kwh_history")
                or state.get("monthly")
                or state.get("annual")
            )
            cached_hourly_days = self._cached_forsyningonline_hourly_days(state)
            extra_pii = list((session_meta or {}).get("pii_literals") or [])
            auth_method = (
                str((session_meta or {}).get("auth_method") or "")
                or ("mitid" if user_token else self.forsyningonline_auth_method)
            )
            client: Any = None
            try:
                client = await self.hass.async_add_executor_job(
                    lambda: self._make_forsyningonline_client(
                        session=session,
                        user_token=user_token,
                        auth_method=auth_method,
                    )
                )
                fetched = await self.hass.async_add_executor_job(
                    lambda: client.fetch(
                        today,
                        first_sync=first_sync,
                        cached_hourly_days=cached_hourly_days,
                        extra_pii_literals=extra_pii,
                    )
                )
            except ForsyningOnlineLoginError as err:
                raise KMDLoginError(sanitize_error_message(err, max_len=160)) from None
            except ForsyningOnlineError as err:
                raise RuntimeError(
                    sanitize_error_message(err, max_len=160) or "Forsyning Online-fejl"
                ) from None
            except Exception as err:  # noqa: BLE001
                raise RuntimeError(
                    sanitize_error_message(err, max_len=160) or "Forsyning Online-fejl"
                ) from None
            finally:
                if client is not None:
                    client.discard_credentials()
            await self._async_finish_forsyningonline_fetch(state, fetched, today, before)

    async def async_sync_forsyningonline(self) -> None:
        """One Forsyning Online username+password sync with 5-stage discovery & probe log."""
        await self._async_sync_forsyningonline_common()

    async def async_sync_forsyningonline_with_session(
        self,
        session: Any,
        user_token: str,
        session_meta: Mapping[str, Any] | None = None,
    ) -> None:
        """One Forsyning Online MitID sync using an authenticated session & JWT."""
        await self._async_sync_forsyningonline_common(
            session=session,
            user_token=user_token,
            session_meta=session_meta,
        )

    async def _async_run_eforsyning_sync(self, automatic: bool = False) -> None:
        await self._async_run_backend_sync(automatic)

    async def _async_run_backend_sync(
        self, automatic: bool = False, *, retry: bool = False
    ) -> None:
        """Run one E|Forsyning / Watts On / Webtools / Verdo password sync."""
        self._cancel_auto_retry()
        source = self.data_source
        try:
            self._push_sync_ui("fetching_data", f"Henter data fra {source}…")
            if self.is_wattson:
                if automatic:
                    await self.async_sync_wattson(automatic=True)
                else:
                    await self.async_sync_wattson()
            elif self.is_webtools:
                await self.async_sync_webtools()
            elif self.is_verdo:
                await self.async_sync_verdo()
            elif self.is_forsyningonline:
                await self.async_sync_forsyningonline()
            else:
                await self.async_sync_eforsyning()
            self._async_clear_auth_repair()
            if not (self.is_forsyningonline and getattr(self, "last_sync_probe_only", False)):
                self._push_sync_ui("idle", "")
        except asyncio.CancelledError:
            self._push_sync_ui("idle", "")
            raise
        except Exception as err:  # noqa: BLE001
            detail = sanitize_error_message(err) or type(err).__name__
            _LOGGER.warning(
                "%s %s sync failed: %s", source, "automatic" if automatic else "manual", detail
            )
            if isinstance(err, KMDLoginError) and not self.uses_mitid:
                self._consecutive_auth_failures += 1
                if self._consecutive_auth_failures >= _AUTH_REPAIR_THRESHOLD:
                    self._async_create_auth_repair()
            if (
                automatic
                and not retry
                and not isinstance(err, KMDLoginError)
                and self.auto_sync_enabled
            ):
                @callback
                def _retry(_now: datetime) -> None:
                    self._auto_retry_unsub = None
                    self._create_background_task(
                        self.async_start_sync(automatic=True, retry=True),
                        name=f"{DOMAIN}_{self.entry.entry_id}_auto_retry",
                    )

                self._auto_retry_unsub = async_call_later(
                    self.hass, self._AUTO_SYNC_RETRY_DELAY, _retry
                )
                self._push_sync_ui(
                    "error",
                    f"Fejl: {detail[:185]} — prøver igen om 15 min.",
                )
            else:
                self._push_sync_ui("error", f"Fejl: {detail}")

    async def async_start_sync(
        self, automatic: bool = False, *, retry: bool = False
    ) -> None:
        """Backend-independent "Synkroniser" (card, button, ``sync`` service)."""
        if self.uses_mitid:
            await self.async_start_mitid_sync()
            return
        if not automatic:
            self._cancel_auto_retry()
        if self._sync_task and not self._sync_task.done():
            _LOGGER.info("Sync already running")
            return
        self._sync_task = self._create_background_task(
            self._async_run_backend_sync(automatic, retry=retry),
            name=f"{DOMAIN}_{self.entry.entry_id}_sync",
        )

    def needs_eforsyning_billing_backfill(self) -> bool:
        """Return True for upgraded E|Forsyning entries missing billing_summary."""
        if not self.is_eforsyning:
            return False
        ef_meta = (self.data or {}).get("eforsyning") if isinstance(self.data, Mapping) else None
        return bool(
            isinstance(ef_meta, Mapping)
            and (ef_meta.get("years") or ef_meta.get("readings_last_fetch"))
            and not ef_meta.get("billing_summary")
            and not ef_meta.get("billing_checked")
        )

    @callback
    def async_start_auto_sync(self) -> Callable[[], None]:
        """Scheduled automatic sync for E|Forsyning / Watts On / Webtools / Verdo password."""
        self.started_auto_sync_signature = self.auto_sync_signature
        if not self.auto_sync_enabled:
            return lambda: None

        @callback
        def _scheduled(_now: datetime) -> None:
            self._create_background_task(
                self.async_start_sync(automatic=True),
                name=f"{DOMAIN}_{self.entry.entry_id}_auto_sync",
            )

        interval = self.auto_sync_interval_hours
        if interval >= 24:
            hour_spec: int | list[int] = self.auto_sync_hour
            stale_after = timedelta(hours=26)
        else:
            anchor = self.auto_sync_hour
            hour_spec = [h for h in range(24) if (h - anchor) % interval == 0]
            stale_after = timedelta(minutes=interval * 60 + 25)

        minute_spec = 17
        second_spec = 0
        if self.is_eforsyning:
            digest = int.from_bytes(
                hashlib.sha256(str(self.entry.entry_id).encode("utf-8")).digest()[:4],
                "big",
            )
            minute_spec = 2 + (digest % 56)
            second_spec = (digest // 56) % 60

        unsub_daily = async_track_time_change(
            self.hass, _scheduled, hour=hour_spec, minute=minute_spec, second=second_spec
        )
        unsub_start: Callable[[], None] | None = None
        if self.last_sync is None:
            unsub_start = async_call_later(self.hass, 10, _scheduled)
        elif (dt_util.utcnow() - self.last_sync) > stale_after:
            unsub_start = async_call_later(self.hass, 120, _scheduled)
        elif self.needs_eforsyning_billing_backfill():
            unsub_start = async_call_later(self.hass, 15, _scheduled)

        def _unsub() -> None:
            unsub_daily()
            if unsub_start:
                unsub_start()
            self._cancel_auto_retry()

        return _unsub

    async def async_set_setup_state(
        self, complete: bool, meta_updates: dict[str, Any] | None = None
    ) -> None:
        """Update initial setup state and/or utility metadata without losing cached data."""
        async with self._get_state_lock():
            if meta_updates:
                data = dict(self.entry.data)
                data.update(meta_updates)
                # Clear any shadowed keys from options so metadata updates take effect.
                opts = dict(self.entry.options)
                opts_changed = False
                for k in (CONF_PORTAL_URL, CONF_LOCATION_NAME, CONF_NOTIFY_SERVICE, CONF_MITID_USERNAME):
                    if k in meta_updates and k in opts:
                        opts.pop(k, None)
                        opts_changed = True
                if meta_updates.get(CONF_PORTAL_URL):
                    self._portal_url = str(meta_updates[CONF_PORTAL_URL]).strip()
                if meta_updates.get(CONF_UTILITY_ID):
                    self._utility_id = str(meta_updates[CONF_UTILITY_ID]).strip()
                    self._legacy_paths = legacy_www_cache_paths(self.hass, self._utility_id)
                self._async_update_entry_silently(
                    data=data,
                    options=opts if opts_changed else None,
                )

            self._initial_setup_complete = complete
            if not complete:
                self.sync_state = "idle"
                self.sync_message = ""
                self.mitid_otp_code = None
                self.mitid_qr_svg = None
                self.mitid_qr_frames = []
            await async_load_utilities(self.hass)
            state = dict(self.data or await self._async_load_cache())
            if self.registered_entity_capabilities is not None:
                prev_caps = set(self.registered_entity_capabilities)
            elif isinstance(state.get("backend_capabilities"), (list, tuple, set)):
                prev_caps = {str(c) for c in state["backend_capabilities"]}
            else:
                prev_caps = set(self._entity_capabilities_for(state))
            state.update(self._base_meta())
            state["initial_setup_complete"] = complete
            self._enrich_derived(state)
            await self._async_save_cache(state)
            self.async_set_updated_data(state)
        self._schedule_reload_if_capabilities_grew(state, prev_caps)

    def _push_sync_ui(
        self,
        sync_state: str,
        sync_message: str,
        otp_code: str | None = None,
        qr_svg: str | None = None,
        qr_frames: list[str] | None = None,
        *,
        update_state: bool = True,
    ) -> None:
        self.sync_state = sync_state
        self.sync_message = sync_message
        self.mitid_otp_code = otp_code
        frames = [f for f in (qr_frames or []) if f]
        if not frames and qr_svg:
            frames = [qr_svg]
        self.mitid_qr_frames = frames
        self.mitid_qr_svg = frames[0] if frames else None
        if update_state:
            cur = dict(self.data or {})
            cur.update(self._meta_preserving_thresholds(cur, allow_explicit_override=True))
            if self._initial_setup_complete is not None:
                cur["initial_setup_complete"] = self._initial_setup_complete
            self.async_set_updated_data(cur)
            self._fire_mitid_event()
        else:
            async_dispatcher_send(
                self.hass, SIGNAL_MITID_CHALLENGE, self.mitid_challenge_payload()
            )

    def _mitid_notification_id(self) -> str:
        return mitid_notification_id(self.entry.entry_id)

    async def _async_mitid_notification(self, message: str) -> None:
        await async_mitid_notification(
            self.hass,
            self.entry.entry_id,
            message,
            pn_module=persistent_notification,
        )

    async def _async_dismiss_mitid_notification(self) -> None:
        await async_dismiss_mitid_notification(
            self.hass,
            self.entry.entry_id,
            pn_module=persistent_notification,
        )

    async def _async_notify(self, notify_svc: str, title: str, message: str) -> None:
        await async_notify(self.hass, notify_svc, title, message)

    async def async_start_mitid_sync(
        self,
        mitid_username: str | None = None,
        notify_service: str | None = None,
    ) -> None:
        """Start 100% pure-Python MitID + OIDC sync inside Home Assistant."""
        if not self.uses_mitid:
            await self.async_start_sync()
            return
        if mitid_username is not None or notify_service is not None:
            data = dict(self.entry.data)
            opts = dict(self.entry.options)
            opts_changed = False
            if mitid_username and mitid_username.strip():
                data[CONF_MITID_USERNAME] = mitid_username.strip()
                if CONF_MITID_USERNAME in opts:
                    opts.pop(CONF_MITID_USERNAME, None)
                    opts_changed = True
            if notify_service is not None:
                data[CONF_NOTIFY_SERVICE] = notify_service.strip()
                if CONF_NOTIFY_SERVICE in opts:
                    opts.pop(CONF_NOTIFY_SERVICE, None)
                    opts_changed = True
            self._async_update_entry_silently(
                data=data,
                options=opts if opts_changed else None,
            )

        username = str(self._opt(CONF_MITID_USERNAME, "") or "").strip()
        if not username:
            self._push_sync_ui("error", "Fejl: Indtast dit MitID Bruger-ID først")
            return

        if self._sync_task and not self._sync_task.done():
            _LOGGER.info("MitID sync already running")
            return

        notify_svc = str(self._opt(CONF_NOTIFY_SERVICE, "") or "").strip()
        self._sync_task = self._create_background_task(
            self._async_run_mitid_flow(username, notify_svc),
            name=f"{DOMAIN}_{self.entry.entry_id}_mitid_sync",
        )

    async def _async_run_mitid_flow(self, username: str, notify_svc: str) -> None:
        await async_run_mitid_flow(
            self,
            username,
            notify_svc,
            kmd_auth_cls=KMDMitIDAuthenticator,
            verdo_auth_cls=VerdoMitIDAuthenticator,
            forsyningonline_auth_cls=ForsyningOnlineMitIDAuthenticator,
            sleep_fn=asyncio.sleep,
        )
