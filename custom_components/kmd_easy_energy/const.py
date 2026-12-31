"""Constants for KMD Easy Energy integration."""

DOMAIN = "kmd_easy_energy"

# Legacy key: KMD access tokens are no longer stored (session-based sync).
# Kept only so migration can remove it from old config entries.
CONF_ACCESS_TOKEN = "access_token"
CONF_UTILITY = "utility"
CONF_UTILITY_ID = "utility_id"
CONF_UTILITY_STATUS = "utility_status"
CONF_PORTAL_URL = "portal_url"
CONF_CUSTOMER_NUMBER = "customer_number"
CONF_CUSTOMER_ID = "customer_id"
# Selected district-heating kundeforhold + measurement point (KMD / MF2).
CONF_MEASUREMENT_POINT_ID = "measurement_point_id"
CONF_KMD_SUPPLY = "kmd_supply"
CONF_LATITUDE = "latitude"
CONF_LONGITUDE = "longitude"
# Utility (værk) coordinates from utilities.json: metadata and the last-resort
# Open-Meteo location. Only CONF_LATITUDE/CONF_LONGITUDE in *options* are an
# explicit user override (see outdoor_temp.resolve_location).
CONF_UTILITY_LATITUDE = "utility_latitude"
CONF_UTILITY_LONGITUDE = "utility_longitude"
# Optional HA outdoor temperature sensor (long-term statistics, local-first).
CONF_OUTDOOR_TEMP_ENTITY = "outdoor_temp_entity"
CONF_LOCATION_NAME = "location_name"
CONF_BONUS_TEMP = "bonus_temp"
CONF_PENALTY_TEMP = "penalty_temp"
CONF_FORWARD_TEMP = "forward_temp"
CONF_MITID_USERNAME = "mitid_username"
CONF_NOTIFY_SERVICE = "notify_service"
CONF_PRICE_DKK_PER_KWH = "price_dkk_per_kwh"
CONF_PRICE_DKK_PER_M3 = "price_dkk_per_m3"
CONF_MOTIVATION_DKK_PER_KWH_PER_K = "motivation_dkk_per_kwh_per_k"
CONF_MOTIVATION_PCT_PER_K = "motivation_pct_per_k"
CONF_DISABLE_MOTIVATION = "disable_motivation"
CONF_FIXED_FEE_DKK_PER_M2_YEAR = "fixed_fee_dkk_per_m2_year"
CONF_HEATED_AREA_M2 = "heated_area_m2"
CONF_FIXED_FEE_DKK_PER_YEAR = "fixed_fee_dkk_per_year"
CONF_ACONTO_DKK_PER_YEAR = "aconto_dkk_per_year"
CONF_NORMAL_HDD_YEAR = "normal_hdd_year"
CONF_SYNC_REMINDER = "sync_reminder"
DEFAULT_SYNC_REMINDER = True
CONF_INCLUDE_OTP_IN_PUSH = "include_otp_in_push"
DEFAULT_INCLUDE_OTP_IN_PUSH = False

# KMD plugin API
KMD_API_BASE = "https://easy-energy-plugin-api.kmd.dk"

# Zoom levels matching Novafos / KMD Easy Energy client
ZOOM_YEAR = 0
ZOOM_MONTH = 1
ZOOM_DAY = 2
ZOOM_HOUR = 3

# Consumption type IDs
CONSUMPTION_TYPE_HEATING = 5
CONSUMPTION_TYPE_WATER = 6

# Session-based sync: KMD only issues a ~1 h access token (no refresh token),
# so the integration never polls KMD in the background. Each sync is one MitID
# login -> fetch -> token discarded. The coordinator only re-reads its cache.
UPDATE_INTERVAL = None

# Hourly history months fetched per sync (first sync = full year backfill).
FIRST_SYNC_BACKFILL_MONTHS = 12
SYNC_BACKFILL_MONTHS = 3

# Private HA Store version (config/.storage/kmd_easy_energy.<entry_id>)
STORAGE_VERSION = 1
CACHE_SCHEMA_VERSION = 2

# Bus event with the MitID sync *status only* (sync_state / sync_message and
# has_otp / has_qr flags). The recorder stores every bus event, so the OTP and
# QR are never put on the bus, on entity state, or in the recorder.
EVENT_MITID_CHALLENGE = "kmd_easy_energy_mitid_challenge"

# Internal dispatcher signal + websocket commands.
# Dispatcher signals and websocket messages are not recorded.
SIGNAL_MITID_CHALLENGE = "kmd_easy_energy_mitid_challenge_live"
WS_TYPE_MITID_SUBSCRIBE = "kmd_easy_energy/mitid/subscribe"
WS_TYPE_UPDATE_TOKEN = "kmd_easy_energy/update_token"
WS_TYPE_CONFIGURE_UTILITY = "kmd_easy_energy/configure_utility"
WS_TYPE_DASHBOARD_GET = "kmd_easy_energy/dashboard/get"

# Repairs issue prefix for persistent auth failures on scheduled credential backends.
REPAIR_ISSUE_AUTH_FAILED_PREFIX = "auth_failed_"


# Bundled Lovelace card served directly from frontend/ under /kmd_easy_energy/
# with cache_headers=True. The Lovelace resource URL includes ?v=<manifest version>
# so browsers and Companion apps fetch the updated bundle immediately instead of
# keeping a stale cached module (v0.2.x read removed attributes; legacy installs
# under /local/js/ are automatically migrated in storage-mode Lovelace).
CARD_JS_FILENAME = "kmd-easy-energy-card.js"
CARD_RESOURCE_PATH = f"/{DOMAIN}/{CARD_JS_FILENAME}"
LEGACY_CARD_RESOURCE_PATH = f"/local/js/{CARD_JS_FILENAME}"

# Volume is the district-heating circulating water (m³), not drinking water.
# SensorDeviceClass.WATER lets the entity be added on the Energy dashboard
# water/volume track; see README / CHANGELOG.

# ---------------------------------------------------------------------------
# Backends. "kmd" = KMD Easy Energy (MitID, session-based). "eforsyning" =
# E|Forsyning (eforsyning.dk / dff-edb.dk; forbrugernummer + webpinkode).
# "wattson" = Watts On (Watts A/S app backend; Azure AD B2C refresh token),
# used by Aalborg Forsyning (confirmed live) and other Watts On district-heating utilities.
# ---------------------------------------------------------------------------
CONF_BACKEND = "backend"
BACKEND_KMD = "kmd"
BACKEND_EFORSYNING = "eforsyning"
BACKEND_WATTSON = "wattson"
BACKEND_WEBTOOLS = "webtools"
BACKEND_VERDO = "verdo"
BACKEND_FORSYNINGONLINE = "forsyningonline"
BACKENDS = (
    BACKEND_KMD,
    BACKEND_EFORSYNING,
    BACKEND_WATTSON,
    BACKEND_WEBTOOLS,
    BACKEND_VERDO,
    BACKEND_FORSYNINGONLINE,
)
# Backends that log in without MitID and may sync automatically every day.
AUTO_SYNC_BACKENDS = (BACKEND_EFORSYNING, BACKEND_WATTSON, BACKEND_WEBTOOLS)

# E|Forsyning credentials (stored in the config entry like other HA
# integrations store passwords; never logged, redacted in diagnostics).
CONF_EF_USERNAME = "eforsyning_username"  # forbrugernummer
CONF_EF_PASSWORD = "eforsyning_password"  # webpinkode
CONF_EF_SUPPLIER_ID = "eforsyning_supplier_id"  # GetVaerkSettings forsyningid
CONF_EF_INSTALLATION_ID = "eforsyning_installation_id"
EFORSYNING_BASE_URL = "https://eforsyning.dk/"

# KMD EnergyKey / Webtools 3 credentials (stored in config entry, never logged).
CONF_WT_USERNAME = "webtools_username"
CONF_WT_PASSWORD = "webtools_password"
CONF_WT_ITEM_ID = "webtools_item_id"
CONF_WT_ITEM_CATEGORY = "webtools_item_category"
DEFAULT_WT_ITEM_CATEGORY = "EnergyKeyMeter"

# Verdo Selvbetjening credentials / contract identifiers (stored in config entry, never logged).
CONF_VERDO_AUTH_METHOD = "verdo_auth_method"
VERDO_AUTH_MITID = "mitid"
VERDO_AUTH_PASSWORD = "password"
CONF_VERDO_USERNAME = "verdo_username"
CONF_VERDO_PASSWORD = "verdo_password"
CONF_VERDO_CONTRACT = "verdo_contract"
CONF_VERDO_CID = "verdo_cid"
VERDO_DEFAULT_PORTAL_URL = "https://selvbetjening.verdo.dk/"

# Forsyning Online (365Portal, e.g. Guldborgsund Forsyning) credentials / location identifiers.
CONF_FO_AUTH_METHOD = "forsyningonline_auth_method"
FO_AUTH_PASSWORD = "password"
FO_AUTH_MITID = "mitid"
CONF_FO_USERNAME = "forsyningonline_username"
CONF_FO_PASSWORD = "forsyningonline_password"
CONF_FO_LOCATION_GUID = "forsyningonline_location_guid"
CONF_FO_RELATION_ID = "forsyningonline_relation_id"
CONF_FO_PREFIX = "forsyningonline_prefix"
FORSYNINGONLINE_DEFAULT_PORTAL_URL = "https://forsyningonline.dk/guldborgsund/login"

# Watts On. The refresh token is a credential: stored in the config entry
# (rotated tokens are persisted), never logged, redacted in diagnostics.
# The Watts password is never asked for or stored.
CONF_WATTS_REFRESH_TOKEN = "wattson_refresh_token"
CONF_WATTS_REFRESH_EXPIRES_AT = "wattson_refresh_expires_at"
CONF_WATTS_USER_ID = "wattson_user_id"
CONF_WATTS_DEVICE_ID = "wattson_device_id"
CONF_WATTS_ENDPOINT = "wattson_endpoint"  # advanced override (path template)
CONF_WATTS_ENERGY_UNIT = "wattson_energy_unit"  # auto | kWh | MWh | GJ
WATTS_ENERGY_UNITS = ("auto", "kWh", "MWh", "GJ")

# Automatic sync (only for backends that need no MitID: E|Forsyning, Watts On, Webtools).
CONF_AUTO_SYNC = "auto_sync"
CONF_AUTO_SYNC_HOUR = "auto_sync_hour"
CONF_AUTO_SYNC_INTERVAL_HOURS = "auto_sync_interval_hours"
AUTO_SYNC_INTERVAL_HOURS = (1, 2, 3, 6, 12, 24)
DEFAULT_AUTO_SYNC = True
DEFAULT_AUTO_SYNC_HOUR = 6
DEFAULT_AUTO_SYNC_INTERVAL_HOURS = 24
DEFAULT_AUTO_SYNC_INTERVAL_BY_BACKEND = {
    BACKEND_KMD: 24,
    BACKEND_EFORSYNING: 24,
    BACKEND_WATTSON: 1,
    BACKEND_WEBTOOLS: 24,
    BACKEND_VERDO: 24,
    BACKEND_FORSYNINGONLINE: 24,
}
# Weekend reminder default per backend (E|Forsyning / Watts On / Webtools sync themselves daily).
DEFAULT_SYNC_REMINDER_BY_BACKEND = {
    BACKEND_KMD: True,
    BACKEND_EFORSYNING: False,
    BACKEND_WATTSON: False,
    BACKEND_WEBTOOLS: False,
    BACKEND_VERDO: True,
    BACKEND_FORSYNINGONLINE: False,
}

# Internal persistence keys written to entry.data during syncs (token rotation,
# discovered device/meter/contract IDs). Updating only these keys must never
# trigger a mid-sync refresh in the entry update listener.
INTERNAL_ENTRY_DATA_KEYS = frozenset(
    {
        CONF_WATTS_REFRESH_TOKEN,
        CONF_WATTS_REFRESH_EXPIRES_AT,
        CONF_WATTS_USER_ID,
        CONF_WATTS_DEVICE_ID,
        CONF_WT_ITEM_ID,
        CONF_WT_ITEM_CATEGORY,
        CONF_VERDO_CID,
        CONF_VERDO_CONTRACT,
        CONF_FO_LOCATION_GUID,
        CONF_FO_RELATION_ID,
    }
)
