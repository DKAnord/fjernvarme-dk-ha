"""Coordinator cache location, auth failure, and startup resilience."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import ClientResponseError

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from kmd_easy_energy.const import EVENT_MITID_CHALLENGE, SIGNAL_MITID_CHALLENGE
from kmd_easy_energy.coordinator import KMDEasyEnergyCoordinator, KMDLoginError
from kmd_easy_energy.util import legacy_www_cache_paths, sanitize_cache


class FakeStore:
    def __init__(self, data=None) -> None:
        self.data = data
        self.saved: list[dict] = []
        self.removed = False

    async def async_load(self):
        return self.data

    async def async_save(self, data):
        self.data = data
        self.saved.append(data)

    async def async_remove(self):
        self.removed = True
        self.data = None


def _entry(tmp_path: Path, **data):
    payload = {
        "utility": "Kredsløb",
        "utility_id": "kredslob",
        "portal_url": "https://minvarme.kredslob.dk/",
        **data,
    }
    entry = SimpleNamespace(
        entry_id="entry-1",
        title="Kredsløb",
        data=payload,
        options={},
        unique_id="kredslob",
        async_on_unload=lambda *a, **k: None,
        async_start_reauth=MagicMock(),
    )
    return entry


def _hass(tmp_path: Path):
    hass = MagicMock()
    hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))
    hass.config.latitude = 56.15
    hass.config.longitude = 10.10
    hass.bus.async_fire = MagicMock()
    hass.services.async_call = AsyncMock()
    hass.services.has_service = MagicMock(return_value=False)
    hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *a: fn(*a))
    hass.async_create_task = MagicMock()
    return hass


def make_coordinator(tmp_path: Path, store: FakeStore | None = None, **entry_data):
    entry = _entry(tmp_path, **entry_data)
    hass = _hass(tmp_path)
    store = store or FakeStore()
    with patch.object(DataUpdateCoordinator, "__init__", lambda *a, **k: None):
        coord = KMDEasyEnergyCoordinator.__new__(KMDEasyEnergyCoordinator)
        coord.hass = hass
        coord.entry = entry
        coord._portal_url = entry.data["portal_url"]
        coord.client = None
        coord.last_sync = None
        coord._reminder_sig = None
        coord._utility_id = "kredslob"
        coord._store = store
        coord._legacy_paths = legacy_www_cache_paths(hass, "kredslob")
        coord._initial_setup_complete = None
        coord.sync_state = "idle"
        coord.sync_message = ""
        coord.mitid_otp_code = None
        coord.mitid_qr_svg = None
        coord.mitid_qr_frames = []
        coord._sync_task = None
        coord.backend = str(entry.data.get("backend") or "kmd")
        coord.data = {}
        coord.logger = MagicMock()
        coord.name = "kmd_easy_energy"
        coord.config_entry = entry
    return coord, hass, entry, store


@pytest.mark.asyncio
async def test_initialize_cache_uses_store_not_www(tmp_path: Path) -> None:
    store = FakeStore({"annual": {"2026": 9}, "mitid_otp_code": "9999"})
    coord, hass, _, _ = make_coordinator(tmp_path, store=store)
    # A leftover public file must not be the live cache location
    public = tmp_path / "www" / "varme" / "kmd_easy_energy_cache_kredslob.json"
    public.parent.mkdir(parents=True)
    public.write_text(json.dumps({"annual": {"2026": 1}}), encoding="utf-8")

    state = await coord.async_initialize_cache()
    assert state["annual"]["2026"] == 9
    assert "mitid_otp_code" not in state
    # Store data is the source of truth; we do not write under www/
    assert all(not str(p).startswith(str(tmp_path / "www")) for p in [coord._store])
    # When the private store already has data we leave leftover www files
    # for the first initialize? Current code only migrates when store is empty.
    # Migration is tested separately.


@pytest.mark.asyncio
async def test_migrates_and_deletes_legacy_www_cache(tmp_path: Path) -> None:
    store = FakeStore(None)
    coord, hass, _, store = make_coordinator(tmp_path, store=store)
    public = tmp_path / "www" / "varme" / "kmd_easy_energy_cache_kredslob.json"
    public.parent.mkdir(parents=True)
    public.write_text(
        json.dumps({"annual": {"2025": 50}, "mitid_otp_code": "1234", "daily": {"total": 3}}),
        encoding="utf-8",
    )
    seed = tmp_path / "www" / "varme" / "data.json"
    seed.write_text(json.dumps({"annual": {"1999": 1}, "marker": "do-not-seed"}), encoding="utf-8")

    state = await coord.async_initialize_cache()
    assert state["annual"]["2025"] == 50
    assert "mitid_otp_code" not in state
    assert "marker" not in state
    assert state["annual"].get("1999") is None
    assert not public.exists(), "legacy public cache should be deleted after migration"
    assert seed.exists() and "do-not-seed" in seed.read_text(), "data.json must not be deleted or used"
    assert store.data is not None
    assert "mitid_otp_code" not in store.data


@pytest.mark.asyncio
async def test_save_cache_strips_otp_and_stays_private(tmp_path: Path) -> None:
    coord, hass, _, store = make_coordinator(tmp_path)
    await coord._async_save_cache(
        {
            "annual": {"2026": 4},
            "mitid_otp_code": "1234",
            "mitid_qr_svg": "<svg />",
            "sync_state": "otp_ready",
        }
    )
    assert store.data is not None
    assert "mitid_otp_code" not in store.data
    assert "mitid_qr_svg" not in store.data
    assert store.data["sync_state"] == "idle"
    www = tmp_path / "www"
    if www.exists():
        leftovers = list(www.rglob("*.json"))
        assert leftovers == []


@pytest.mark.asyncio
async def test_update_data_is_cache_only_no_kmd_call(tmp_path: Path) -> None:
    """HA restart / refresh restores cached values without contacting KMD."""
    store = FakeStore(
        {
            "annual": {"2026": 77},
            "daily": {"total": 5},
            "last_sync": "2026-11-19T18:30:00+00:00",
            "token_expired": True,
        }
    )
    coord, hass, entry, _ = make_coordinator(tmp_path, store=store)
    coord.data = None
    with patch("kmd_easy_energy.coordinator.KMDClient", side_effect=AssertionError("no KMD")):
        state = await coord._async_update_data()
    assert state["annual"]["2026"] == 77
    assert "token_expired" not in state
    assert state["last_sync"] == "2026-11-19T18:30:00+00:00"
    assert coord.client is None
    from kmd_easy_energy.const import UPDATE_INTERVAL

    assert UPDATE_INTERVAL is None


@pytest.mark.asyncio
async def test_last_sync_falls_back_to_updated_for_migrated_cache(tmp_path: Path) -> None:
    store = FakeStore({"annual": {"2026": 3}, "updated": "2026-11-20T07:00:00+01:00"})
    coord, *_ = make_coordinator(tmp_path, store=store)
    await coord.async_initialize_cache()
    assert coord.last_sync is not None
    assert coord.last_sync.isoformat().startswith("2026-11-20T07:00:00")


@pytest.mark.asyncio
async def test_sync_with_token_discards_token_and_records_last_sync(tmp_path: Path) -> None:
    store = FakeStore({"annual": {"2026": 1}})
    coord, hass, entry, store = make_coordinator(tmp_path, store=store)
    coord.async_set_updated_data = MagicMock()
    seen_clients = []

    async def fake_fetch(state):
        seen_clients.append(coord.client)
        state = dict(state)
        state["annual"] = {"2026": 99}
        return state

    coord._async_fetch_from_kmd = fake_fetch
    secret = "fake-session-token-not-real"
    await coord.async_sync_with_token(secret)
    assert seen_clients and seen_clients[0] is not None  # token used during the sync
    assert coord.client is None  # ...and discarded right after
    assert coord.last_sync is not None
    assert store.data["annual"]["2026"] == 99
    assert store.data["last_sync"]
    assert store.data["initial_setup_complete"] is True
    assert secret not in json.dumps(store.data, default=str)
    hass.config_entries.async_update_entry.assert_not_called()  # nothing written to the entry
    published = coord.async_set_updated_data.call_args[0][0]
    assert secret not in json.dumps(published, default=str)


@pytest.mark.asyncio
async def test_sync_401_is_login_error_and_keeps_cache(tmp_path: Path) -> None:
    store = FakeStore({"annual": {"2026": 77}, "daily": {"total": 5}})
    coord, hass, entry, store = make_coordinator(tmp_path, store=store)
    coord.data = dict(store.data)
    coord.async_set_updated_data = MagicMock()
    err = ClientResponseError(MagicMock(), (), status=401, message="Unauthorized")
    fake_client = MagicMock()
    fake_client.discover_accounts = AsyncMock(side_effect=err)
    with patch.object(coord, "_make_client", return_value=fake_client):
        with pytest.raises(KMDLoginError):
            await coord.async_sync_with_token("fake")
    assert coord.client is None
    assert coord.last_sync is None
    assert store.saved == []  # cache untouched
    assert coord.data["annual"]["2026"] == 77
    entry.async_start_reauth.assert_not_called()


@pytest.mark.asyncio
async def test_sync_transient_http_error_is_plain_error(tmp_path: Path) -> None:
    coord, *_ = make_coordinator(tmp_path)
    err = ClientResponseError(MagicMock(), (), status=502, message="Bad Gateway")
    fake_client = MagicMock()
    fake_client.discover_accounts = AsyncMock(side_effect=err)
    with patch.object(coord, "_make_client", return_value=fake_client):
        with pytest.raises(RuntimeError) as exc:
            await coord.async_sync_with_token("fake")
    assert not isinstance(exc.value, KMDLoginError)
    assert "502" in str(exc.value)


def _hp(day: str, hour: int = 0, value: float = 1.0) -> dict:
    return {"DateFrom": f"{day}T{hour:02d}:00:00+01:00", "Value": value, "IsComplete": True}


@pytest.mark.asyncio
async def test_gap_fill_fetches_from_last_stored_day_to_month_start(tmp_path: Path) -> None:
    import datetime as dt

    coord, *_ = make_coordinator(tmp_path)
    coord.client = MagicMock()
    coord.client.get_hourly_with_fallback = AsyncMock(return_value=[_hp("2026-01-30", 5, 2.0)])
    state = {"hourly_kwh": [_hp("2026-01-28", 23)], "hourly_m3": [_hp("2026-02-02", 1)]}
    mp = {"InstallationId": "i", "MeasurementPointId": "m"}
    await coord._async_fill_gap_since_last_sync(
        state, mp, {"Id": "kwh"}, {"Id": "m3"}, dt.date(2026, 2, 4)
    )
    # kWh: last stored day 28 Jan (< 1 Feb) -> fetch 28 Jan .. 1 Feb. m³ already in Feb -> no call.
    coord.client.get_hourly_with_fallback.assert_awaited_once()
    args = coord.client.get_hourly_with_fallback.await_args.args
    assert args[3] == dt.datetime(2026, 1, 28) and args[4] == dt.datetime(2026, 2, 1)
    assert len(state["hourly_kwh"]) == 2


@pytest.mark.asyncio
async def test_backfill_first_sync_full_year_then_few_months(tmp_path: Path) -> None:
    import datetime as dt

    coord, *_ = make_coordinator(tmp_path)
    coord.client = MagicMock()
    coord.client.get_consumption_timeseries = AsyncMock(return_value={"Series": []})
    coord.client.get_hourly_with_fallback = AsyncMock(return_value=[])
    mp = {"InstallationId": "i", "MeasurementPointId": "m"}
    state: dict = {"hourly_kwh": [_hp("2026-11-03")]}
    await coord._async_backfill_history(state, mp, {"Id": "k"}, None, dt.date(2026, 11, 22), True)
    assert coord.client.get_hourly_with_fallback.await_count == 12
    coord.client.get_hourly_with_fallback.reset_mock()
    await coord._async_backfill_history(state, mp, {"Id": "k"}, None, dt.date(2026, 11, 22), False)
    assert coord.client.get_hourly_with_fallback.await_count == 3


def test_statistics_rows_idempotent_for_repeated_syncs() -> None:
    """Same hours imported twice (two syncs a day) -> same rows, unique starts."""
    from kmd_easy_energy.insights import (
        cumulative_statistic_rows,
        hourly_points_to_buckets,
        merge_hourly_points,
    )

    first = [_hp("2026-11-20", h, 1.0) for h in range(24)]
    again = merge_hourly_points(first, [_hp("2026-11-20", h, 1.0) for h in range(12, 24)])
    rows_a = cumulative_statistic_rows(hourly_points_to_buckets(first, complete_only=True))
    rows_b = cumulative_statistic_rows(hourly_points_to_buckets(again, complete_only=True))
    assert len(again) == 24
    assert rows_a == rows_b
    starts = [r["start"] for r in rows_b]
    assert len(starts) == len(set(starts))


def test_reminder_refresh_updates_listeners_only_on_change(tmp_path: Path) -> None:
    from datetime import datetime, timezone

    coord, *_ = make_coordinator(tmp_path)
    coord.data = {"annual": {"2026": 1}}
    coord.async_update_listeners = MagicMock()
    sat = datetime(2026, 11, 21, 10, 0, tzinfo=timezone.utc)
    coord.last_sync = datetime(2026, 11, 17, 10, 0, tzinfo=timezone.utc)  # Tuesday
    with patch("kmd_easy_energy.coordinator.dt_util.utcnow", return_value=sat):
        coord.async_refresh_reminder()
        coord.async_refresh_reminder()
    assert coord.async_update_listeners.call_count == 1
    assert coord.data["sync_reminder"] is True
    assert coord.data["sync_reminder_message"] == "Det er 4 dage siden sidste synkronisering — tryk Synkroniser, når du har et øjeblik."


@pytest.mark.asyncio
async def test_remove_storage_clears_store_and_legacy(tmp_path: Path) -> None:
    public = tmp_path / "www" / "varme" / "kmd_easy_energy_cache_kredslob.json"
    public.parent.mkdir(parents=True)
    public.write_text("{}", encoding="utf-8")
    store = FakeStore({"annual": {"2026": 1}})
    coord, *_ = make_coordinator(tmp_path, store=store)
    await coord.async_remove_storage()
    assert store.removed is True
    assert not public.exists()


def test_push_sync_ui_keeps_otp_off_state_and_bus(tmp_path: Path) -> None:
    """OTP/QR go to the dispatcher (websocket) only, never to state or the bus.

    The recorder stores every bus event, so the bus event carries status only.
    """
    coord, hass, *_ = make_coordinator(tmp_path)
    coord.data = {"annual": {"2026": 1}}
    coord.async_set_updated_data = MagicMock()
    with patch("kmd_easy_energy.coordinator.async_dispatcher_send") as send:
        coord._push_sync_ui("otp_ready", "Indtast kode på kortet.", otp_code="1234")
    assert coord.mitid_otp_code == "1234"
    published = coord.async_set_updated_data.call_args[0][0]
    assert "mitid_otp_code" not in published
    assert "mitid_qr_svg" not in published
    hass.bus.async_fire.assert_called()
    ev_name, ev_data = hass.bus.async_fire.call_args[0]
    assert ev_name == EVENT_MITID_CHALLENGE
    assert "otp_code" not in ev_data and "qr_svg" not in ev_data and "qr_frames" not in ev_data
    assert "1234" not in json.dumps(ev_data)
    assert ev_data["has_otp"] is True and ev_data["has_qr"] is False
    sig, payload = send.call_args[0][1:]
    assert sig == SIGNAL_MITID_CHALLENGE
    assert payload["otp_code"] == "1234"
    assert payload["entry_id"] == "entry-1"


def test_push_sync_ui_delivers_both_qr_frames(tmp_path: Path) -> None:
    coord, hass, *_ = make_coordinator(tmp_path)
    coord.async_set_updated_data = MagicMock()
    with patch("kmd_easy_energy.coordinator.async_dispatcher_send") as send:
        coord._push_sync_ui("qr_ready", "Scan", qr_frames=["<svg>1</svg>", "<svg>2</svg>"])
    payload = send.call_args[0][2]
    assert payload["qr_frames"] == ["<svg>1</svg>", "<svg>2</svg>"]
    assert payload["otp_code"] is None
    ev_data = hass.bus.async_fire.call_args[0][1]
    assert ev_data["has_qr"] is True
    assert "<svg" not in json.dumps(ev_data)


class _FakeAuth:
    """Scripted MitID authenticator (no network, no real MitID)."""

    def __init__(self, script):
        self.script = list(script)
        self.started = None

    def start_session(self, portal_url, username):
        self.started = (portal_url, username)

    def poll_once(self):
        return self.script.pop(0)

    def finalize_and_exchange_token(self):
        return "fake-token-not-real"


def _run_flow(tmp_path: Path, script):
    coord, hass, *_ = make_coordinator(tmp_path)
    coord.async_set_updated_data = MagicMock()
    coord.async_sync_with_token = AsyncMock()
    auth = _FakeAuth(script)
    pushed: list[dict] = []
    with (
        patch("kmd_easy_energy.coordinator.KMDMitIDAuthenticator", return_value=auth),
        patch(
            "kmd_easy_energy.coordinator.async_dispatcher_send",
            side_effect=lambda h, sig, payload: pushed.append(dict(payload)),
        ),
        patch("kmd_easy_energy.coordinator.persistent_notification") as pn,
        patch("kmd_easy_energy.coordinator.asyncio.sleep", AsyncMock()),
    ):
        hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *a: fn(*a))
        import asyncio as _asyncio

        _asyncio.run(coord._async_run_mitid_flow("mitid-user-test", ""))
    return coord, hass, auth, pushed, pn


def test_mitid_flow_qr_only_tablet_path_completes_without_code(tmp_path: Path) -> None:
    """Tablet/PC setup: QR frames shown, scanned, approved — no OTP ever needed."""
    frames_a = ["<svg>a1</svg>", "<svg>a2</svg>"]
    frames_b = ["<svg>b1</svg>", "<svg>b2</svg>"]
    script = [
        {"status": "waiting"},
        {"status": "qr_ready", "qr_frames": frames_a, "qr_svg": frames_a[0]},
        {"status": "qr_ready", "qr_frames": frames_a, "qr_svg": frames_a[0]},  # unchanged
        {"status": "qr_ready", "qr_frames": frames_b, "qr_svg": frames_b[0]},  # rotated
        {"status": "verified"},
        {"status": "verified"},
        {"status": "completed"},
    ]
    coord, hass, auth, pushed, pn = _run_flow(tmp_path, script)
    assert auth.started == ("https://minvarme.kredslob.dk/", "mitid-user-test")
    coord.async_sync_with_token.assert_awaited_once_with("fake-token-not-real")
    qr_pushes = [p for p in pushed if p["sync_state"] == "qr_ready"]
    # Pushed once per distinct QR (not once per poll), always both frames.
    assert [p["qr_frames"] for p in qr_pushes] == [frames_a, frames_b]
    assert all(p["otp_code"] is None for p in pushed)
    assert [p["sync_state"] for p in pushed].count("verified") == 1
    # Ends idle with the challenge cleared.
    assert pushed[-1]["sync_state"] == "idle"
    assert pushed[-1]["qr_frames"] == [] and pushed[-1]["otp_code"] is None
    assert coord.mitid_qr_frames == [] and coord.mitid_qr_svg is None
    # Nothing secret ever hits the bus (recorder) or a service call.
    bus_blob = json.dumps([c.args for c in hass.bus.async_fire.call_args_list], default=str)
    assert "<svg" not in bus_blob
    hass.services.async_call.assert_not_called()
    pn.async_dismiss.assert_called()
    qr_notices = [str(c) for c in pn.async_create.call_args_list]
    assert any("Dansk Fjernvarme: Dashboard" in msg for msg in qr_notices)
    assert all("<svg" not in msg for msg in qr_notices)


def test_mitid_flow_otp_path_pushes_code_once(tmp_path: Path) -> None:
    script = [
        {"status": "otp_ready", "otp_code": "4821"},
        {"status": "otp_ready", "otp_code": "4821"},
        {"status": "verified"},
        {"status": "completed"},
    ]
    coord, hass, auth, pushed, pn = _run_flow(tmp_path, script)
    otp_pushes = [p for p in pushed if p["sync_state"] == "otp_ready"]
    assert len(otp_pushes) == 1 and otp_pushes[0]["otp_code"] == "4821"
    bus_blob = json.dumps([c.args for c in hass.bus.async_fire.call_args_list], default=str)
    assert "4821" not in bus_blob
    # Persistent notification created via helper (no call_service event to record).
    assert any("4821" in str(c) for c in pn.async_create.call_args_list)
    hass.services.async_call.assert_not_called()


def test_mitid_flow_error_clears_challenge(tmp_path: Path) -> None:
    script = [
        {"status": "qr_ready", "qr_frames": ["<svg>x</svg>", "<svg>y</svg>"]},
        {"status": "error", "message": "Authentication was not accepted"},
    ]
    coord, hass, auth, pushed, pn = _run_flow(tmp_path, script)
    assert pushed[-1]["sync_state"] == "error"
    assert pushed[-1]["qr_frames"] == []
    coord.async_sync_with_token.assert_not_awaited()
    pn.async_dismiss.assert_called()
    qr_notices = [str(c) for c in pn.async_create.call_args_list]
    assert any("Dansk Fjernvarme: Dashboard" in msg for msg in qr_notices)
    assert all("<svg" not in msg for msg in qr_notices)


def test_sanitize_matches_event_split() -> None:
    """OTP may live on the coordinator object and in a bus event, never in persisted state."""
    persisted = sanitize_cache({"mitid_otp_code": "0000", "annual": {"2026": 1}})
    assert "mitid_otp_code" not in persisted


def test_mitid_flow_kmd_login_error_shows_on_card_without_reauth(tmp_path: Path) -> None:
    script = [{"status": "verified"}, {"status": "completed"}]
    coord, hass, *_ = make_coordinator(tmp_path)
    coord.async_set_updated_data = MagicMock()
    coord.async_sync_with_token = AsyncMock(side_effect=KMDLoginError("KMD afviste login (HTTP 401)"))
    auth = _FakeAuth(script)
    pushed: list[dict] = []
    with (
        patch("kmd_easy_energy.coordinator.KMDMitIDAuthenticator", return_value=auth),
        patch(
            "kmd_easy_energy.coordinator.async_dispatcher_send",
            side_effect=lambda h, sig, payload: pushed.append(dict(payload)),
        ),
        patch("kmd_easy_energy.coordinator.persistent_notification"),
        patch("kmd_easy_energy.coordinator.asyncio.sleep", AsyncMock()),
    ):
        import asyncio as _asyncio

        _asyncio.run(coord._async_run_mitid_flow("mitid-user-test", ""))
    assert pushed[-1]["sync_state"] == "error"
    assert "HTTP 401" in pushed[-1]["sync_message"]
    coord.entry.async_start_reauth.assert_not_called()


def test_coordinator_base_meta_exposes_integration_version(tmp_path: Path) -> None:
    entry = _entry(tmp_path)
    hass = _hass(tmp_path)
    with patch.object(DataUpdateCoordinator, "__init__", lambda *a, **k: None):
        coord = KMDEasyEnergyCoordinator(hass, entry, integration_version="1.2.0")
        default_coord = KMDEasyEnergyCoordinator(hass, entry)
    assert coord._base_meta()["integration_version"] == "1.2.0"
    assert default_coord._base_meta()["integration_version"] is None


def test_coordinator_uses_async_get_time_zone_instead_of_zoneinfo() -> None:
    """Ensure coordinator.py never constructs ZoneInfo on the event loop."""
    src = (
        Path(__file__).resolve().parents[1]
        / "custom_components"
        / "kmd_easy_energy"
        / "coordinator.py"
    ).read_text(encoding="utf-8")
    assert "zoneinfo" not in src
    assert "ZoneInfo(" not in src
    assert 'await dt_util.async_get_time_zone("Europe/Copenhagen")' in src


@pytest.mark.asyncio
async def test_initialize_cache_upgrades_eforsyning_custom_to_confirmed_utility(tmp_path: Path) -> None:
    coord, _, _, _ = make_coordinator(
        tmp_path,
        store=FakeStore({}),
        backend="eforsyning",
        utility="Hadsund Fjernvarme a.m.b.a.",
        utility_id="eforsyning-custom",
        utility_status="pending_test",
        portal_url="https://eforsyning.dk/hadsundfjernvarme/",
        eforsyning_supplier_id="49C73776-76BE-4382-BA5C-2B4E7384CC34",
    )
    state = await coord.async_initialize_cache()
    assert state["utility_id"] == "hadsund-fjernvarme"
    assert state["utility_status"] == "confirmed"
    assert state["location"] == "Hadsund"


def test_kmd_client_find_energy_unit_and_factor() -> None:
    from kmd_easy_energy.api.kmd_client import KMDClient

    mwh_units = [{"Id": "u1", "Name": "m3"}, {"Id": "u2", "Name": "MWh"}]
    assert KMDClient.find_energy_unit(mwh_units) == {"Id": "u2", "Name": "MWh"}
    kwh_units = [{"Id": "u1", "Name": "kWh"}, {"Id": "u2", "Name": "MWh"}]
    assert KMDClient.find_energy_unit(kwh_units) == {"Id": "u1", "Name": "kWh"}
    gj_units = [{"Id": "u1", "Name": "GJ"}]
    assert KMDClient.find_energy_unit(gj_units) == {"Id": "u1", "Name": "GJ"}

    assert KMDClient.energy_factor({"Name": "MWh"}) == 1000.0
    assert KMDClient.energy_factor({"Name": "GJ"}) == pytest.approx(1.0 / 0.0036)
    assert KMDClient.energy_factor({"Name": "kWh"}) == 1.0


@pytest.mark.asyncio
async def test_fetch_from_kmd_scales_mwh_meter_to_kwh(tmp_path: Path) -> None:
    import datetime as dt
    from kmd_easy_energy.insights import DK_TZ

    coord, hass, _, _ = make_coordinator(
        tmp_path,
        utility="Bornholms Energi & Forsyning (BEOF)",
        utility_id="beof",
        portal_url="https://minforsyning.beof.dk/",
    )
    mwh_unit = {"Id": "u-mwh", "Name": "MWh", "Description": "Megawatttimer", "Decimals": 3, "Order": 1}
    m3_unit = {"Id": "u-m3", "Name": "m3", "Description": "Kubikmeter", "Decimals": 2, "Order": 2}
    fake_client = MagicMock()
    fake_client.discover_accounts = AsyncMock(
        return_value=[
            {
                "customer": {"CustomerId": "c1", "CustomerNumber": "cn1"},
                "customer_index": 1,
                "customer_id": "c1",
                "customer_number": "cn1",
                "meters": [
                    {
                        "InstallationId": "inst1",
                        "MeasurementPointId": "mp1",
                        "ConsumptionType": 5,
                        "Units": [mwh_unit, m3_unit],
                    }
                ],
            }
        ]
    )
    fake_client.set_customer = MagicMock()

    async def fake_ts(inst, mp, unit, zoom, d_from, d_to):
        if zoom == 1 and d_from.year == 2026:
            return {
                "Series": [
                    {
                        "Data": [
                            {"DateFrom": "2026-01-01T00:00:00", "Value": 2.5},
                            {"DateFrom": "2026-02-01T00:00:00", "Value": 9.5},
                        ]
                    }
                ]
            }
        if zoom == 2 and d_from == dt.datetime(2026, 11, 1):
            return {
                "Series": [
                    {
                        "Data": [
                            {"DateFrom": "2026-11-22T00:00:00", "Value": 0.048, "IsComplete": True},
                        ]
                    }
                ]
            }
        return {"Series": []}

    hourly_mwh = [
        {"DateFrom": f"2026-11-22T{h:02d}:00:00+01:00", "Value": 0.002, "IsComplete": True}
        for h in range(24)
    ]

    async def fake_hourly(inst, mp, unit, d_from, d_to):
        if unit.get("Name") == "MWh" and d_from.date() == dt.date(2026, 11, 22):
            return hourly_mwh
        return []

    fake_client.get_consumption_timeseries = AsyncMock(side_effect=fake_ts)
    fake_client.get_hourly_with_fallback = AsyncMock(side_effect=fake_hourly)
    fake_client.get_current_settlement_period = AsyncMock(
        return_value={"DateFrom": "2026-01-01T00:00:00Z", "DateTo": "2026-12-31T00:00:00Z"}
    )
    fake_client.get_consumption_overview = AsyncMock(
        return_value={"Actual": {"Value": 12.0}, "Expected": {"Value": 14.5}}
    )
    fake_client.get_balance = AsyncMock(return_value={})
    fake_client.get_balance_statement = AsyncMock(return_value=[])

    coord.client = fake_client
    coord._async_update_weather = AsyncMock()
    fixed_now = dt.datetime(2026, 11, 24, 12, 0, tzinfo=DK_TZ)
    with patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now):
        state = await coord._async_fetch_from_kmd({})

    assert state["kmd_energy_factor"] == 1000.0
    assert state["kmd_energy_unit"] == "MWh"
    assert state["monthly"]["2026"]["Jan"] == 2500
    assert state["monthly"]["2026"]["Feb"] == 9500
    assert state["annual"]["2026"] == 12000
    assert state["daily"]["days"]["22"] == 48
    assert state["daily"]["total"] == 48
    assert state["daily_kwh_history"]["2026-11-22"] == 48
    assert len(state["hourly_kwh"]) == 24
    assert state["hourly_kwh"][0]["Value"] == 2.0
    assert state["hourly"]["kwh"][0] == 2.0
    assert state["forecast"]["expected_kwh"] == 12000
    assert state["forecast"]["budget_kwh"] == 14500


@pytest.mark.asyncio
async def test_initialize_cache_migrates_unscaled_mwh_kmd_cache(tmp_path: Path) -> None:
    store = FakeStore(
        {
            "available_units": [{"Id": "u1", "Name": "MWh"}, {"Id": "u2", "Name": "m3"}],
            "monthly": {"2026": {"Jan": 2.5, "Feb": 9.5}},
            "annual": {"2026": 12},
            "daily": {
                "month": "November 2026",
                "days": {"22": 0.048},
                "total": 0.048,
                "gennemsnit": 0.0,
                "minimum": 0.048,
                "maksimum": 0.048,
            },
            "daily_kwh_history": {"2026-11-22": 0.048},
            "hourly_kwh": [{"DateFrom": "2026-11-22T00:00:00+01:00", "Value": 0.002, "IsComplete": True}],
            "hourly": {"period": "nov-2026 MTD (1 dage)", "days_averaged": 1, "kwh": [0.002] * 24},
            "forecast": {"period": "01.01.2026 - 31.12.2026", "expected_kwh": 12, "budget_kwh": 14.5},
        }
    )
    coord, _, _, store = make_coordinator(
        tmp_path,
        store=store,
        utility="Bornholms Energi & Forsyning (BEOF)",
        utility_id="beof",
        portal_url="https://minforsyning.beof.dk/",
    )

    state = await coord.async_initialize_cache()
    assert state["kmd_unscaled_migrated"] == 1000.0
    assert state["kmd_energy_unit"] == "MWh"
    assert state["monthly"]["2026"]["Jan"] == 2500
    assert state["monthly"]["2026"]["Feb"] == 9500
    assert state["annual"]["2026"] == 12000
    assert state["daily"]["days"]["22"] == 48
    assert state["daily"]["total"] == 48.0
    assert state["daily_kwh_history"]["2026-11-22"] == 48
    assert state["hourly_kwh"][0]["Value"] == 2.0
    assert state["hourly"]["kwh"][0] == 2.0
    assert state["forecast"]["expected_kwh"] == 12000
    assert state["forecast"]["budget_kwh"] == 14500
    assert len(store.saved) == 1

    # Subsequent cache-only update must not double-scale
    state2 = await coord._async_update_data()
    assert state2["annual"]["2026"] == 12000


@pytest.mark.asyncio
async def test_enrich_derived_backfills_available_units_for_cached_wattson_state(tmp_path: Path) -> None:
    store = FakeStore(
        {
            "monthly": {"2026": {"Nov": 420.0}},
            "daily_kwh_history": {"2026-11-24": 18.5},
            "hourly_kwh": [{"DateFrom": "2026-11-24T00:00:00+01:00", "Value": 0.8, "IsComplete": True}],
            "hourly": {"period": "nov-2026 MTD (1 dage)", "days_averaged": 1, "kwh": [0.8] * 24},
            "hourly_m3": [{"DateFrom": "2026-11-24T00:00:00+01:00", "Value": 0.05, "IsComplete": True}],
            "hourly_temp": [{"DateFrom": "2026-11-24T00:00:00+01:00", "Value": 34.5, "IsComplete": True}],
            "has_direct_temp": True,
            "wattson": {"detected": ["daily", "hourly", "monthly", "temperatures", "volume"]},
        }
    )
    coord, _, _, _ = make_coordinator(
        tmp_path,
        store=store,
        backend="wattson",
        utility="Hillerød Forsyning",
        utility_id="hillerod-forsyning",
        portal_url="https://hfors.dk/selvbetjening/se-forbrug-regninger/watts-on-din-forbrugsapp-til-vand-varme",
    )

    state = await coord._async_update_data()
    assert state["available_units"] == [{"Name": "kWh"}, {"Name": "m3"}, {"Name": "°C"}]


@pytest.mark.asyncio
async def test_initialize_cache_migrates_rounded_mwh_cache_recovers_hourly_daily_forecast_and_stats(
    tmp_path: Path,
) -> None:
    hourly_pts = (
        [
            {"DateFrom": f"2026-11-21T{h:02d}:00:00+01:00", "Value": 0.0018, "IsComplete": True}
            for h in range(24)
        ]
        + [
            {"DateFrom": f"2026-11-22T{h:02d}:00:00+01:00", "Value": 0.0016, "IsComplete": True}
            for h in range(24)
        ]
        + [
            {"DateFrom": f"2026-11-23T{h:02d}:00:00+01:00", "Value": 0.0005, "IsComplete": False}
            for h in range(10)
        ]
    )
    store = FakeStore(
        {
            "available_units": [{"Id": "u1", "Name": "MWh"}, {"Id": "u2", "Name": "m3"}],
            "monthly": {"2026": {"Jan": 1.85, "Nov": 0.875}},
            "annual": {"2026": 3},
            "daily": {
                "month": "November 2026",
                "days": {"21": 0.042, "22": 0.038, "23": 0.005},
                "total": 0.085,
                "gennemsnit": 0.0,
                "minimum": 0.0,
                "maksimum": 0.042,
                "latest_date": "2026-11-23",
                "latest_complete": False,
            },
            "daily_kwh_history": {"2026-11-21": 0.042, "2026-11-22": 0.038, "2026-11-23": 0.005},
            "hourly_kwh": hourly_pts,
            "hourly": {"period": "nov-2026 MTD (2 dage)", "days_averaged": 2, "kwh": [0.0] * 24},
            "forecast": {"period": "01.11.2026 - 30.11.2026", "expected_kwh": 1, "budget_kwh": 1},
            "overview": {"Actual": {"Value": 0.875}, "Expected": {"Value": 1.425}},
        }
    )
    coord, _, _, store = make_coordinator(
        tmp_path,
        store=store,
        utility="Frederikshavn Forsyning",
        utility_id="frederikshavn-forsyning",
        portal_url="https://www.forsyningen.dk/selvbetjening",
    )

    with patch(
        "kmd_easy_energy.coordinator.import_hourly_statistics",
        return_value={"energy": 48, "volume": 0},
    ) as mock_import:
        state = await coord.async_initialize_cache()

    mock_import.assert_called_once()
    assert state["kmd_unscaled_migrated"] == 1000.0
    assert state["statistics_imported"] == {"energy": 48, "volume": 0}
    assert state["daily"]["days"] == {"21": 42, "22": 38, "23": 5}
    assert state["daily"]["total"] == 85
    assert state["daily"]["gennemsnit"] == 40.0
    assert state["daily"]["minimum"] == 38
    assert state["daily"]["maksimum"] == 42
    assert state["hourly"]["days_averaged"] == 2
    assert state["hourly"]["period"] == "nov-2026 MTD (2 dage)"
    assert state["hourly"]["kwh"] == [1.7] * 24
    assert state["forecast"]["expected_kwh"] == 875
    assert state["forecast"]["budget_kwh"] == 1425


@pytest.mark.asyncio
async def test_hillerod_coordinator_dynamic_forward_temp_from_cache_and_manual_override(
    tmp_path: Path,
) -> None:
    store = FakeStore(
        {
            "monthly": {"2026": {"Jan": 1000.0, "Jul": 200.0}},
            "daily": {"month": "November 2026", "days": {"24": 30.0}, "total": 30.0, "latest_complete": True, "latest_date": "2026-11-24"},
            "daily_kwh_history": {"2026-01-15": 1000.0, "2026-07-15": 200.0, "2026-11-24": 30.0},
            "daily_m3_history": {"2026-01-15": 20.0, "2026-07-15": 10.0, "2026-11-24": 1.0},
            "daily_forward_temp": {"2026-01-15": 70.0, "2026-07-15": 55.0},
            "return_temp": {
                "annual": {"2026": 38.0},
                "monthly_2026": {"Jan": 40.0, "Jul": 42.0},
            },
            "latest_reading": {"date": "2026-11-24", "temp_return": 38.0, "temp_forward": 65.0},
            "wattson": {"detected": ["daily", "monthly", "temperatures", "volume"]},
        }
    )
    coord, _, _, _ = make_coordinator(
        tmp_path,
        store=store,
        backend="wattson",
        utility="Hillerød Forsyning",
        utility_id="hillerod-forsyning",
        portal_url="https://hfors.dk/selvbetjening/se-forbrug-regninger/watts-on-din-forbrugsapp-til-vand-varme",
    )

    from datetime import date

    with (
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=date(2026, 11, 24)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=date(2026, 11, 24)),
        patch("kmd_easy_energy.insights.copenhagen_today", return_value=date(2026, 11, 24)),
    ):
        state = await coord._async_update_data()
        # Energy-weighted annual forward temp (Hillerød tariff uses kWh): (70*1000 + 55*200) / 1200 = 67.5 °C -> expected 37.5 °C
        assert state["forward_temp"] == 67.5
        assert state["forward_temp_source"] == "meter"
        assert state["expected_return_temp"] == 37.5
        assert state["expected_return_auto"] is True
        assert state["bonus_temp"] == 0.0
        assert state["penalty_temp"] == 37.5
        assert state["motivation_status"] == "penalty"  # 38.0 > 37.5, +0.5 °C
        assert state["motivation_dkk_per_kwh"] == 0.00335
        assert state["return_temp"]["forward_monthly_2026"] == {"Jan": 70.0, "Jul": 55.0}
        assert state["return_temp"]["expected_monthly_2026"] == {"Jan": 37.0, "Jul": 47.0}

        # Manual forward_temp override (80 °C -> 37.0 °C) clears auto monthly curve.
        coord.entry.options = {"forward_temp": 80.0}
        state_manual = await coord._async_update_data()
        assert state_manual["forward_temp"] == 80.0
        assert state_manual["forward_temp_source"] == "manual"
        assert state_manual["expected_return_temp"] == 37.0
        assert state_manual["expected_return_auto"] is False
        assert state_manual["penalty_temp"] == 37.0
        assert state_manual["motivation_status"] == "penalty"  # 38.0 > 37.0
        assert "expected_monthly_2026" not in state_manual["return_temp"]


@pytest.mark.asyncio
async def test_hedensted_coordinator_fixed_fee_and_annual_forecast_cost(
    tmp_path: Path,
) -> None:
    store = FakeStore(
        {
            "annual": {"2026": 8000.0},
            "monthly": {"2026": {"Okt": 1200.0, "Nov": 900.0}},
            "daily": {
                "month": "November 2026",
                "days": {"24": 40.0},
                "total": 900.0,
                "latest_complete": True,
                "latest_date": "2026-11-24",
            },
            "daily_kwh_history": {
                f"2026-11-{d:02d}": 40.0 for d in range(1, 25)
            },
            "weather": {
                "daily_temp": {
                    f"2026-11-{d:02d}": 7.0 for d in range(1, 25)
                }
            },
            "return_temp": {"annual": {"2026": 40.0}, "monthly_2026": {"Okt": 40.0, "Nov": 40.0}},
            "latest_reading": {"date": "2026-11-24", "temp_return": 40.0},
            "eforsyning": {"detected": ["daily", "monthly", "temperatures", "volume"]},
        }
    )
    coord, _, _, _ = make_coordinator(
        tmp_path,
        store=store,
        backend="eforsyning",
        utility="Hedensted Fjernvarme",
        utility_id="hedensted-fjernvarme",
        portal_url="https://eforsyning.dk/hedenstedfjernvarme/",
    )
    from datetime import date

    coord.entry.options = {"heated_area_m2": 162.0}
    with (
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=date(2026, 11, 24)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=date(2026, 11, 24)),
        patch("kmd_easy_energy.insights.copenhagen_today", return_value=date(2026, 11, 24)),
    ):
        state = await coord._async_update_data()

        # Partial fixed fee (area fee only; Hedensted meter fee 787.50 not entered yet)
        assert state["tariff"]["fixed_fee_dkk_per_m2_year"] == 33.75
        assert state["tariff"]["annual_fixed_fee_dkk"] == 5467.5
        assert state["tariff"]["fixed_fees_complete"] is False
        assert state["cost_estimate"]["excludes_fixed_fees"] is True
        assert state["cost_estimate"]["annual_fixed_fee_dkk"] == 5467.5
        assert state["cost_estimate"]["forecast_annual_kwh"] == state["degree_day"]["forecast_annual_kwh"]
        expected_total = int(
            round(
                state["cost_estimate"]["forecast_annual_kwh"]
                * state["cost_estimate"]["effective_price_dkk_per_kwh"]
                + 5467.5
            )
        )
        assert state["cost_estimate"]["forecast_annual_dkk"] == expected_total
        assert state["degree_day"]["forecast_annual_dkk"] == float(expected_total)

        # Full fixed fees (area + Hedensted meter subscription) mark excludes_fixed_fees=False
        coord.entry.options = {"heated_area_m2": 162.0, "fixed_fee_dkk_per_year": 787.5}
        state_full = await coord._async_update_data()
        assert state_full["tariff"]["fixed_fees_complete"] is True
        assert state_full["tariff"]["annual_fixed_fee_dkk"] == 6255.0
        assert state_full["cost_estimate"]["excludes_fixed_fees"] is False
        assert state_full["cost_estimate"]["annual_fixed_fee_dkk"] == 6255.0


def _make_ikast_kmd_client(*, extra_units=None, cooling_side_effect=None, balance_val=None):
    import datetime as dt

    kwh_unit = {"Id": "u-kwh", "Name": "kWh", "Description": "Kilowatttimer", "Decimals": 0, "Order": 1}
    units = [kwh_unit, *(extra_units or [])]
    fake_client = MagicMock()
    fake_client.discover_accounts = AsyncMock(
        return_value=[
            {
                "customer": {"CustomerId": "c1", "CustomerNumber": "cn1"},
                "customer_index": 1,
                "customer_id": "c1",
                "customer_number": "cn1",
                "meters": [
                    {
                        "InstallationId": "inst1",
                        "MeasurementPointId": "mp-ikast-1",
                        "MeterTypeId": 10,
                        "ConsumptionType": 5,
                        "Units": units,
                    }
                ],
            }
        ]
    )
    fake_client.set_customer = MagicMock()

    async def fake_ts(inst, mp, unit, zoom, d_from, d_to):
        if unit.get("Name") == "kWh" and zoom == 1 and d_from.year == 2026:
            return {
                "Series": [
                    {
                        "Data": [
                            {"DateFrom": "2026-01-01T00:00:00", "Value": 1400},
                            {"DateFrom": "2026-11-01T00:00:00", "Value": 600},
                        ]
                    }
                ]
            }
        if unit.get("Name") == "kWh" and zoom == 2 and d_from == dt.datetime(2026, 11, 1):
            return {
                "Series": [
                    {
                        "Data": [
                            {"DateFrom": "2026-11-22T00:00:00", "Value": 40, "IsComplete": True},
                            {"DateFrom": "2026-11-23T00:00:00", "Value": 42, "IsComplete": True},
                        ]
                    }
                ]
            }
        return {"Series": []}

    fake_client.get_consumption_timeseries = AsyncMock(side_effect=fake_ts)
    fake_client.get_hourly_with_fallback = AsyncMock(return_value=[])
    if cooling_side_effect is not None:
        fake_client.get_cooling_info = AsyncMock(side_effect=cooling_side_effect)
    else:
        fake_client.get_cooling_info = AsyncMock(return_value={"CoolingData": []})
    fake_client.get_current_settlement_period = AsyncMock(
        return_value={"DateFrom": "2026-01-01T00:00:00Z", "DateTo": "2026-12-31T00:00:00Z"}
    )
    fake_client.get_consumption_overview = AsyncMock(return_value={})
    fake_client.get_balance = AsyncMock(return_value=balance_val if balance_val is not None else {})
    fake_client.get_balance_statement = AsyncMock(return_value=[])
    return fake_client


@pytest.mark.asyncio
async def test_kmd_energi_ikast_enriches_cooling_flow_and_dynamic_tariff(tmp_path: Path) -> None:
    import datetime as dt
    from kmd_easy_energy.insights import DK_TZ

    coord, _, _, _ = make_coordinator(
        tmp_path,
        utility="Energi Ikast",
        utility_id="energi-ikast",
        portal_url="https://energi-ikast.dk/",
    )

    async def fake_cooling(mp_id, meter_type_id, zoom, d_from, d_to):
        assert mp_id == "mp-ikast-1"
        assert meter_type_id == 10
        if zoom == 2:
            return {
                "CoolingData": [
                    {
                        "Period": "Januar",
                        "DegreesIn": 68.0,
                        "DegreesOut": 36.0,
                        "Degrees": 32.0,
                        "Flow": 40.0,
                        "Energy": 1400.0,
                    },
                    {
                        "Period": "November",
                        "DegreesIn": 62.0,
                        "DegreesOut": 35.0,
                        "Degrees": 27.0,
                        "Flow": 20.0,
                        "Energy": 600.0,
                    },
                ]
            }
        if zoom == 3:
            return {
                "CoolingData": [
                    {
                        "DateFrom": "2026-11-22T00:00:00Z",
                        "DegreesIn": 64.0,
                        "DegreesOut": 35.0,
                        "Flow": 1.2,
                    },
                    {
                        "DateFrom": "2026-11-23T00:00:00Z",
                        "DegreesIn": 62.0,
                        "DegreesOut": 36.5,
                        "Flow": 1.3,
                    },
                ]
            }
        return {"CoolingData": []}

    coord.client = _make_ikast_kmd_client(cooling_side_effect=fake_cooling)
    coord._async_update_weather = AsyncMock()
    fixed_now = dt.datetime(2026, 11, 24, 12, 0, tzinfo=DK_TZ)
    with (
        patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now),
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 11, 24)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=dt.date(2026, 11, 24)),
    ):
        state = await coord._async_fetch_from_kmd({})

    assert state["kmd_cooling"] == {
        "monthly_rt": 2,
        "monthly_fwd": 2,
        "monthly_flow": 2,
        "daily_rows": 2,
    }
    assert state["return_temp"]["monthly_2026"] == {"Jan": 36.0, "Nov": 35.0}
    assert state["return_temp"]["annual"]["2026"] == 35.7
    assert state["return_temp"]["forward_monthly_2026"] == {"Jan": 68.0, "Nov": 62.0}
    assert state["return_temp"]["forward_annual"]["2026"] == 66.0
    assert state["forward_temp"] == 66.0
    assert state["expected_return_temp"] == 34.0
    assert state["penalty_temp"] == 34.0
    assert state["bonus_temp"] == 0.0
    # Annual return_temp is 35.7 °C > 34.0 °C target -> penalty (+1.7 K)
    assert state["latest_reading"]["temp_return"] == 36.5
    assert state["motivation_return_temp"] == 35.7
    assert state["motivation_return_temp_basis"] == "annual"
    assert state["motivation_status"] == "penalty"
    assert state["motivation_dkk_per_kwh"] == round((35.7 - 34.0) * 0.00375, 5)
    assert state["daily_m3_history"] == {"2026-11-22": 1.2, "2026-11-23": 1.3}
    assert state["daily_m3"]["source"] == "kmd_cooling"
    assert state["daily_m3"]["total"] == 2.5
    assert state["cost_estimate"]["base_price_dkk_per_kwh"] == round(0.59625, 4)
    assert state["energy_price_dkk_per_kwh"] == 0.59625
    assert {"temperatures", "volume", "cost"} <= set(state["capabilities"])


@pytest.mark.asyncio
async def test_kmd_cooling_delta_t_not_mistaken_for_return_temp(tmp_path: Path) -> None:
    import datetime as dt
    from kmd_easy_energy.insights import DK_TZ

    coord, _, _, _ = make_coordinator(
        tmp_path,
        utility="Energi Ikast",
        utility_id="energi-ikast",
        portal_url="https://energi-ikast.dk/",
    )

    async def fake_cooling(*args):
        return {
            "CoolingData": [
                {
                    "Period": "Januar",
                    "Degrees": 30.5,
                    "DegreesIn": None,
                    "DegreesOut": None,
                    "Flow": None,
                }
            ]
        }

    coord.client = _make_ikast_kmd_client(cooling_side_effect=fake_cooling)
    coord._async_update_weather = AsyncMock()
    fixed_now = dt.datetime(2026, 11, 24, 12, 0, tzinfo=DK_TZ)
    with (
        patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now),
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 11, 24)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=dt.date(2026, 11, 24)),
    ):
        state = await coord._async_fetch_from_kmd({})

    assert not state.get("return_temp")
    assert "temperatures" not in state["capabilities"]


@pytest.mark.asyncio
async def test_kmd_cooling_http_error_does_not_fail_sync(tmp_path: Path) -> None:
    import datetime as dt
    from kmd_easy_energy.insights import DK_TZ

    coord, _, _, _ = make_coordinator(
        tmp_path,
        utility="Energi Ikast",
        utility_id="energi-ikast",
        portal_url="https://energi-ikast.dk/",
    )
    err = ClientResponseError(MagicMock(), (), status=403, message="Forbidden")
    coord.client = _make_ikast_kmd_client(cooling_side_effect=err)
    coord._async_update_weather = AsyncMock()
    fixed_now = dt.datetime(2026, 11, 24, 12, 0, tzinfo=DK_TZ)
    with (
        patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now),
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 11, 24)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=dt.date(2026, 11, 24)),
    ):
        state = await coord._async_fetch_from_kmd({})

    assert state["annual"]["2026"] == 2000
    assert state["energy_price_dkk_per_kwh"] == 0.59625
    assert state["cost_estimate"]["base_price_dkk_per_kwh"] == round(0.59625, 4)
    assert "temperatures" not in state["capabilities"]


@pytest.mark.asyncio
async def test_kmd_null_balance_does_not_crash_or_claim_billing(tmp_path: Path) -> None:
    import datetime as dt
    from kmd_easy_energy.insights import DK_TZ

    coord, _, _, _ = make_coordinator(
        tmp_path,
        utility="Energi Ikast",
        utility_id="energi-ikast",
        portal_url="https://energi-ikast.dk/",
    )
    coord.client = _make_ikast_kmd_client(balance_val={"Balance": None})
    coord._async_update_weather = AsyncMock()
    fixed_now = dt.datetime(2026, 11, 24, 12, 0, tzinfo=DK_TZ)
    with (
        patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now),
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 11, 24)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=dt.date(2026, 11, 24)),
    ):
        state = await coord._async_fetch_from_kmd({})

    assert "saldo_kr" not in (state.get("billing") or {})
    assert "billing" not in state["capabilities"]


@pytest.mark.asyncio
async def test_kmd_hourly_temp_fallback_populates_return_temp(tmp_path: Path) -> None:
    import datetime as dt
    from kmd_easy_energy.insights import DK_TZ

    coord, _, _, _ = make_coordinator(
        tmp_path,
        utility="Energi Ikast",
        utility_id="energi-ikast",
        portal_url="https://energi-ikast.dk/",
    )
    temp_unit = {"Id": "u-temp", "Name": "°C", "Description": "Temperatur", "Decimals": 1, "Order": 2}
    client = _make_ikast_kmd_client(extra_units=[temp_unit])

    async def fake_hourly(inst, mp, unit, d_from, d_to):
        if unit.get("Name") == "°C":
            return [
                {"DateFrom": "2026-11-22T01:00:00+01:00", "Value": 34.0, "IsComplete": True},
                {"DateFrom": "2026-11-22T02:00:00+01:00", "Value": 36.0, "IsComplete": True},
            ]
        return []

    client.get_hourly_with_fallback = AsyncMock(side_effect=fake_hourly)
    coord.client = client
    coord._async_update_weather = AsyncMock()
    fixed_now = dt.datetime(2026, 11, 24, 12, 0, tzinfo=DK_TZ)
    with (
        patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now),
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 11, 24)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=dt.date(2026, 11, 24)),
    ):
        state = await coord._async_fetch_from_kmd({})

    assert state["return_temp"]["monthly_2026"] == {"Nov": 35.0}
    assert state["return_temp"]["annual"]["2026"] == 35.0
    assert "temperatures" in state["capabilities"]


@pytest.mark.asyncio
async def test_update_data_backfills_cost_statistics_and_refreshes_on_price_change(
    tmp_path: Path,
) -> None:
    from kmd_easy_energy.const import CONF_HEATED_AREA_M2, CONF_PRICE_DKK_PER_KWH

    store = FakeStore(
        {
            "annual": {"2026": 300.0},
            "monthly": {"2026": {"Nov": 100.0}},
            "daily": {"days": {"24": 3.0}, "total": 3.0, "latest_complete": True},
            "hourly_kwh": [
                {"DateFrom": "2026-11-24T00:00:00.000Z", "Value": 1.0, "IsComplete": True},
                {"DateFrom": "2026-11-24T01:00:00.000Z", "Value": 2.0, "IsComplete": True},
            ],
            "statistics_imported": {"energy": 2, "volume": 0},
        }
    )
    coord, hass, entry, store = make_coordinator(tmp_path, store=store)
    hass.config.components = {"recorder"}
    recorder = SimpleNamespace(
        async_add_executor_job=AsyncMock(side_effect=lambda fn, *a: fn(*a))
    )
    prior_cost = {"change": None}

    def fake_stat_during_period(_hass, start_time, end_time, stat_id, types, units):
        return dict(prior_cost)

    with (
        patch("homeassistant.components.recorder.get_instance", return_value=recorder),
        patch(
            "homeassistant.components.recorder.statistics.statistic_during_period",
            side_effect=fake_stat_during_period,
        ) as stat_lookup,
        patch(
            "homeassistant.components.recorder.statistics.async_add_external_statistics"
        ) as add,
    ):
        state = await coord._async_update_data()
        coord.data = state
        assert add.call_count == 1
        assert add.call_args_list[0].args[1]["statistic_id"] == "kmd_easy_energy:cost_entry_1"
        assert state["statistics_imported"] == {"energy": 2, "volume": 0, "cost": 2}
        assert state["cost_statistics_sig"]
        assert store.saved

        # Second startup/refresh with unchanged signature is a no-op
        await coord._async_update_data()
        assert add.call_count == 1

        # Fixed-fee / area option change does NOT re-import variable cost statistics
        entry.options[CONF_HEATED_AREA_M2] = 140.0
        state = await coord._async_update_data()
        coord.data = state
        assert add.call_count == 1

        # Price change DOES re-import cost statistics with recorder base-sum anchoring
        prior_cost["change"] = 50.0
        entry.options[CONF_PRICE_DKK_PER_KWH] = 0.95
        state = await coord._async_update_data()
        assert add.call_count == 2
        assert stat_lookup.call_count >= 2
        rows = list(add.call_args_list[1].args[2])
        assert [r["sum"] for r in rows] == [50.95, 52.85]


@pytest.mark.asyncio
async def test_odder_coordinator_uses_annual_return_temp_for_ytd_and_forecast(
    tmp_path: Path,
) -> None:
    import datetime as dt
    from kmd_easy_energy.insights import DK_TZ

    store = FakeStore(
        {
            "annual": {"2026": 8000.0},
            "monthly": {"2026": {"Jan": 2000.0, "Nov": 1000.0}},
            "daily": {
                "month": "November 2026",
                "days": {"26": 50.0},
                "total": 1000.0,
                "latest_complete": True,
                "latest_date": "2026-11-26",
            },
            "daily_kwh_history": {
                **{f"2026-11-{d:02d}": 40.0 for d in range(1, 26)},
                "2026-11-26": 50.0,
            },
            "daily_return_temp": {"2026-11-26": 42.72},
            "daily_forward_temp": {"2026-11-26": 62.0},
            "weather": {
                "daily_temp": {f"2026-11-{d:02d}": 7.0 for d in range(1, 27)}
            },
            "return_temp": {
                "annual": {"2026": 35.4},
                "monthly_2026": {"Jan": 34.0, "Nov": 38.0},
                "forward_annual": {"2026": 62.0},
                "forward_monthly_2026": {"Jan": 62.0, "Nov": 58.0},
            },
            "latest_reading": {"date": "2026-11-26", "temp_return": 42.72, "temp_forward": 62.0},
            "eforsyning": {"detected": ["daily", "monthly", "temperatures", "volume"]},
        }
    )
    coord, _, _, _ = make_coordinator(
        tmp_path,
        store=store,
        backend="eforsyning",
        utility="Odder Forsyningsselskab I/S",
        utility_id="eforsyning-custom",
        portal_url="https://eforsyning.dk/odderforsyningsselskab-varme/",
    )
    coord.entry.options = {"heated_area_m2": 198.0, "fixed_fee_dkk_per_year": 1250.0}
    fixed_now = dt.datetime(2026, 11, 27, 12, 0, tzinfo=DK_TZ)
    with (
        patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now),
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 11, 27)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=dt.date(2026, 11, 27)),
    ):
        state = await coord._async_update_data()

    assert state["tariff"]["utility_id"] == "odder-forsyning"
    assert state["expected_return_temp"] == 35.0
    assert state["motivation_return_temp"] == 35.4
    assert state["motivation_return_temp_basis"] == "annual"
    assert state["motivation_status"] == "penalty"

    rate = round(0.8625 * 0.03, 6)
    assert state["motivation_dkk_per_kwh"] == round(0.4 * rate, 5)

    est = state["cost_estimate"]
    assert est["annual_return_temp"] == 35.4
    assert est["return_temp_basis"] == "annual"
    assert est["adjustment_pct"] == 1.2
    assert est["effective_price_dkk_per_kwh"] == round(0.8625 + 0.4 * rate, 4)
    assert est["latest_day_return_temp"] == 42.7
    assert est["latest_day_effective_price_dkk_per_kwh"] == round(0.8625 + 7.72 * rate, 4)
    # Nov forward temp is 58 °C -> dynamic target 36.0 °C (not 35.0 °C), Nov return 38.0 °C -> +2.0 °C (+6%).
    assert est["current_month_effective_price_dkk_per_kwh"] == round(0.8625 + 2.0 * rate, 4)
    assert est["forecast_annual_dkk"] == int(
        round(est["forecast_annual_kwh"] * est["effective_price_dkk_per_kwh"] + 5705.0)
    )


@pytest.mark.asyncio
async def test_settlement_derivation_across_backends(tmp_path: Path) -> None:
    import datetime as dt
    from kmd_easy_energy.insights import DK_TZ

    fixed_now = dt.datetime(2026, 11, 27, 12, 0, tzinfo=DK_TZ)

    # 1) KMD without aconto -> empty settlement, no settlement capability
    base_state = {
        "annual": {"2026": 8000.0},
        "monthly": {"2026": {"Jan": 2000.0, "Nov": 1000.0}},
        "daily": {"month": "November 2026", "days": {"26": 50.0}, "total": 1000.0, "latest_complete": True, "latest_date": "2026-11-26"},
        "daily_kwh_history": {f"2026-11-{d:02d}": 40.0 for d in range(1, 27)},
        "weather": {"daily_temp": {f"2026-11-{d:02d}": 7.0 for d in range(1, 27)}},
        "billing": {"total_2026_kr": 9000.0, "saldo_kr": 0.0},
    }
    coord, _, _, store_kmd = make_coordinator(tmp_path, store=FakeStore(dict(base_state)))
    with (
        patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now),
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 11, 27)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=dt.date(2026, 11, 27)),
    ):
        state_no = await coord._async_update_data()
    assert state_no["settlement"] == {}
    assert "settlement" not in state_no["capabilities"]

    # 2) KMD with manual aconto (no fixed fees -> Model B blocks settlement!)
    coord.entry.options = {"aconto_dkk_per_year": 12000.0}
    with (
        patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now),
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 11, 27)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=dt.date(2026, 11, 27)),
    ):
        state_kmd = await coord._async_update_data()
    stl_kmd = state_kmd["settlement"]
    assert stl_kmd["source"] == "manual_aconto_blocked"
    assert stl_kmd["blocked_reason"] == "missing_fixed_fees"
    assert stl_kmd["excludes_fixed_fees"] is True
    assert "remaining_dkk" not in stl_kmd
    assert "settlement" not in state_kmd["capabilities"]

    # 3) KMD with complete fixed fees -> unlocks manual_aconto without KMD ledger contamination
    store_kmd.data["settlement_period"] = {
        "DateFrom": "2026-10-01T00:00:00Z",
        "DateTo": "2026-12-31T00:00:00Z",
    }
    coord.data = None
    coord.entry.options = {
        "aconto_dkk_per_year": 12000.0,
        "heated_area_m2": 150.0,
        "fixed_fee_dkk_per_m2_year": 30.0,
        "fixed_fee_dkk_per_year": 1060.0,
    }
    with (
        patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now),
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 11, 27)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=dt.date(2026, 11, 27)),
    ):
        state_kmd_fixed = await coord._async_update_data()
    stl_fixed = state_kmd_fixed["settlement"]
    assert stl_fixed["source"] == "manual_aconto"
    assert stl_fixed["excludes_fixed_fees"] is False
    assert stl_fixed["aconto_paid_dkk"] is None
    assert stl_fixed["ytd_vs_paid_dkk"] is None
    assert stl_fixed["period_basis"] == "calendar_year"
    assert stl_fixed["period"] == "01.01.2026 - 31.12.2026"
    assert stl_fixed["subannual_billing_period"] == "01.10.2026 - 31.12.2026"
    assert stl_fixed["remaining_dkk"] == round(state_kmd_fixed["cost_estimate"]["forecast_annual_dkk"] - 12000.0, 2)
    assert "settlement" in state_kmd_fixed["capabilities"]

    # 4) E|Forsyning automatic vs manual aconto override vs manual price override
    ef_state = dict(base_state)
    ef_state["eforsyning"] = {
        "year_marker": {
            "aarsmaerke": 2026,
            "aarsmaerke_start": "01-01-2026",
            "aarsmaerke_slut": "31-12-2026",
        },
        "billing_summary": {
            "remaining_dkk": -320.5,
            "expected_total_dkk": 9679.5,
            "aconto_total_dkk": 10000.0,
            "aconto_paid_dkk": 7500.0,
            "aconto_upcoming_dkk": 2500.0,
            "energy_ytd_kwh": 8000.0,
            "energy_forecast_kwh": 9500.0,
        },
    }
    coord_ef, _, _, _ = make_coordinator(
        tmp_path,
        store=FakeStore(ef_state),
        backend="eforsyning",
        utility="Sorø Fjernvarme",
        utility_id="soroe-fjernvarme",
    )
    with (
        patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now),
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 11, 27)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=dt.date(2026, 11, 27)),
    ):
        s_auto = await coord_ef._async_update_data()
    assert s_auto["settlement"]["source"] == "eforsyning"
    assert s_auto["settlement"]["status"] == "credit"
    assert s_auto["settlement"]["remaining_dkk"] == -320.5
    assert s_auto["settlement"]["period_basis"] == "utility_year"
    assert s_auto["settlement"]["early_period"] is False

    coord_ef.entry.options = {"aconto_dkk_per_year": 9000.0}
    with (
        patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now),
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 11, 27)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=dt.date(2026, 11, 27)),
    ):
        s_man_aconto = await coord_ef._async_update_data()
    assert s_man_aconto["settlement"]["source"] == "eforsyning_manual_aconto"
    assert s_man_aconto["settlement"]["remaining_dkk"] == 679.5
    assert s_man_aconto["settlement"]["status"] == "debit"

    coord_ef.entry.options = {"aconto_dkk_per_year": 9000.0, "price_dkk_per_kwh": 0.9}
    with (
        patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now),
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 11, 27)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=dt.date(2026, 11, 27)),
    ):
        s_man_price_blocked = await coord_ef._async_update_data()
    assert s_man_price_blocked["settlement"]["source"] == "manual_aconto_blocked"

    coord_ef.entry.options = {"aconto_dkk_per_year": 9000.0, "price_dkk_per_kwh": 0.9, "heated_area_m2": 140.0}
    with (
        patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now),
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 11, 27)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=dt.date(2026, 11, 27)),
    ):
        s_man_price = await coord_ef._async_update_data()
    assert s_man_price["settlement"]["source"] == "manual_aconto"

    # 5) Watts On (Aalborg has m2 + suggested meter fee -> needs BOTH to unlock)
    coord_w, _, _, _ = make_coordinator(
        tmp_path,
        store=FakeStore(dict(base_state)),
        backend="wattson",
        utility="Aalborg Forsyning",
        utility_id="aalborg-forsyning",
    )
    coord_w.entry.options = {"aconto_dkk_per_year": 11000.0, "heated_area_m2": 140.0}
    with (
        patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now),
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 11, 27)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=dt.date(2026, 11, 27)),
    ):
        s_w_partial = await coord_w._async_update_data()
    assert s_w_partial["settlement"]["source"] == "manual_aconto_blocked"
    assert "settlement" not in s_w_partial["capabilities"]

    coord_w.entry.options = {
        "aconto_dkk_per_year": 11000.0,
        "heated_area_m2": 140.0,
        "fixed_fee_dkk_per_year": 1220.0,
    }
    with (
        patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now),
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 11, 27)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=dt.date(2026, 11, 27)),
    ):
        s_w = await coord_w._async_update_data()
    assert s_w["settlement"]["source"] == "manual_aconto"
    assert "settlement" in s_w["capabilities"]


@pytest.mark.asyncio
async def test_fetch_from_kmd_prefers_unrounded_total_on_mwh_meter(tmp_path: Path) -> None:
    """Use KMD Total.Value on MWh meters so rounded 0.01 MWh bars do not drift totals (#24)."""
    import datetime as dt
    from kmd_easy_energy.insights import DK_TZ

    coord, _, _, _ = make_coordinator(
        tmp_path,
        utility="Frederikshavn Forsyning",
        utility_id="frederikshavn-forsyning",
        portal_url="https://www.forsyningen.dk/selvbetjening",
    )
    mwh_unit = {"Id": "u-mwh", "Name": "MWh", "Description": "Megawatttimer", "Decimals": 3, "Order": 1}
    fake_client = MagicMock()
    fake_client.discover_accounts = AsyncMock(
        return_value=[
            {
                "customer": {"CustomerId": "c1", "CustomerNumber": "cn1"},
                "customer_index": 1,
                "customer_id": "c1",
                "customer_number": "cn1",
                "meters": [
                    {
                        "InstallationId": "inst1",
                        "MeasurementPointId": "mp1",
                        "ConsumptionType": 5,
                        "Units": [mwh_unit],
                    }
                ],
            }
        ]
    )
    fake_client.set_customer = MagicMock()

    async def fake_ts(inst, mp, unit, zoom, d_from, d_to):
        if zoom == 1 and d_from.year == 2026:
            return {
                "Total": {"Value": 7.71},
                "Series": [
                    {
                        "Data": [
                            {"DateFrom": "2026-01-01T00:00:00", "Value": 6.84},
                            {"DateFrom": "2026-11-01T00:00:00", "Value": 0.84},
                        ]
                    }
                ],
            }
        if zoom == 2 and d_from == dt.datetime(2026, 11, 1):
            return {
                "Total": {"Value": 0.843},
                "Series": [
                    {
                        "Data": [
                            {"DateFrom": "2026-11-22T00:00:00", "Value": 0.43, "IsComplete": True},
                            {"DateFrom": "2026-11-23T00:00:00", "Value": 0.42, "IsComplete": True},
                        ]
                    }
                ],
            }
        return {"Series": []}

    fake_client.get_consumption_timeseries = AsyncMock(side_effect=fake_ts)
    fake_client.get_hourly_with_fallback = AsyncMock(return_value=[])
    fake_client.get_current_settlement_period = AsyncMock(
        return_value={"DateFrom": "2026-11-01T00:00:00Z", "DateTo": "2026-11-30T00:00:00Z"}
    )
    fake_client.get_consumption_overview = AsyncMock(
        return_value={"Actual": {"Value": 1.1}, "Expected": {"Value": 0.224}}
    )
    fake_client.get_balance = AsyncMock(return_value={})
    fake_client.get_balance_statement = AsyncMock(return_value=[])

    coord.client = fake_client
    coord._async_update_weather = AsyncMock()
    fixed_now = dt.datetime(2026, 11, 24, 12, 0, tzinfo=DK_TZ)
    with patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now):
        state = await coord._async_fetch_from_kmd({})

    assert state["annual"]["2026"] == 7710
    assert state["daily"]["total"] == 843.0
    assert state["forecast"]["expected_kwh"] == 1100
    assert state["forecast"]["budget_kwh"] == 224
    assert state["forecast"]["period"] == "01.11.2026 - 30.11.2026"


@pytest.mark.asyncio
async def test_stale_november_sync_in_december_does_not_lose_winter_days(
    tmp_path: Path,
) -> None:
    """Anchors HDD forecast and daily_kwh month to latest reading date when MitID sync is stale."""
    import datetime as dt
    from kmd_easy_energy.insights import DK_TZ

    store = FakeStore(
        {
            "annual": {"2026": 9000.0},
            "monthly": {"2026": {"Jan": 2000.0, "Okt": 1100.0}},
            "daily": {
                "month": "November 2026",
                "days": {str(d): 40.0 for d in range(1, 6)},
                "total": 200.0,
                "latest_complete": True,
                "latest_date": "2026-11-05",
            },
            "daily_kwh_history": {
                **{f"2026-10-{d:02d}": 35.0 for d in range(1, 32)},
                **{f"2026-11-{d:02d}": 40.0 for d in range(1, 6)},
            },
            "weather": {
                "daily_temp": {
                    **{f"2026-10-{d:02d}": 7.0 for d in range(1, 32)},
                    **{f"2026-11-{d:02d}": 7.0 for d in range(1, 6)},
                    **{f"2026-12-{d:02d}": 1.0 for d in range(1, 20)},
                }
            },
        }
    )
    coord, _, _, _ = make_coordinator(tmp_path, store=store)
    with (
        patch(
            "kmd_easy_energy.coordinator.dt_util.now",
            return_value=dt.datetime(2026, 12, 20, 12, 0, tzinfo=DK_TZ),
        ),
        patch(
            "kmd_easy_energy.coordinator.copenhagen_today",
            return_value=dt.date(2026, 12, 20),
        ),
        patch(
            "kmd_easy_energy.coordinator.tariff.copenhagen_today"
            if False
            else "kmd_easy_energy.tariff.copenhagen_today",
            return_value=dt.date(2026, 12, 20),
        ),
    ):
        state = await coord._async_update_data()

    assert state["degree_day"]["as_of_date"] == "2026-11-05"
    assert state["degree_day"]["kwh_per_hdd"] is not None
    # Remaining HDD must reflect Nov 6 - Dec 31 (> 700 HDD), NOT just Dec 21 - Dec 31 (< 200 HDD).
    assert state["degree_day"]["remaining_hdd_estimate"] > 700.0
    assert state["degree_day"]["forecast_annual_kwh"] > 11000.0


@pytest.mark.asyncio
async def test_m3_tariff_blocks_without_readings_and_computes_with_m3(
    tmp_path: Path,
) -> None:
    """Utilities charging price_dkk_per_m3 block settlement when m³ is absent and add m³ costs when present."""
    import datetime as dt
    from kmd_easy_energy.insights import DK_TZ

    base = {
        "annual": {"2026": 10000.0},
        "monthly": {"2026": {"Jan": 2000.0, "Nov": 1000.0}},
        "daily": {
            "month": "November 2026",
            "days": {"26": 40.0},
            "total": 1000.0,
            "latest_complete": True,
            "latest_date": "2026-11-26",
        },
        "daily_kwh_history": {f"2026-11-{d:02d}": 40.0 for d in range(1, 27)},
        "weather": {"daily_temp": {f"2026-11-{d:02d}": 7.0 for d in range(1, 27)}},
    }
    coord, _, _, store_m3 = make_coordinator(
        tmp_path,
        store=FakeStore(dict(base)),
        backend="eforsyning",
        utility="Greve Fjernvarme",
        utility_id="greve-fjernvarme",
        portal_url="https://eforsyning.dk/greve/",
    )
    coord.entry.options = {
        "heated_area_m2": 140.0,
        "fixed_fee_dkk_per_year": 375.0,
        "aconto_dkk_per_year": 14000.0,
    }
    fixed_now = dt.datetime(2026, 11, 27, 12, 0, tzinfo=DK_TZ)
    with (
        patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now),
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 11, 27)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=dt.date(2026, 11, 27)),
    ):
        state_no_m3 = await coord._async_update_data()

    assert state_no_m3["cost_estimate"]["excludes_m3_cost"] is True
    assert state_no_m3["settlement"]["source"] == "manual_aconto_blocked"
    assert state_no_m3["settlement"]["blocked_reason"] == "missing_m3_volume"
    assert "settlement" not in state_no_m3["capabilities"]

    # Provide m³ history -> unlocks and adds 6.48 kr/m³ across YTD & forecast
    store_m3.data["daily_m3_history"] = {f"2026-11-{d:02d}": 1.5 for d in range(1, 27)}
    coord.data = None
    with (
        patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now),
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 11, 27)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=dt.date(2026, 11, 27)),
    ):
        state_m3 = await coord._async_update_data()

    assert state_m3["cost_estimate"]["excludes_m3_cost"] is False
    assert state_m3["cost_estimate"]["volume_price_dkk_per_m3"] == 6.48
    assert state_m3["cost_estimate"]["forecast_annual_dkk"] > state_no_m3["cost_estimate"]["forecast_annual_dkk"] + 1500
    assert state_m3["settlement"]["source"] == "manual_aconto"
    assert "settlement" in state_m3["capabilities"]


def _kmd_http_err(status: int, path: str) -> ClientResponseError:
    from yarl import URL

    req_info = MagicMock()
    req_info.url = URL(f"https://easy-energy-plugin-api.kmd.dk{path}")
    return ClientResponseError(req_info, (), status=status, message="error")


@pytest.mark.asyncio
async def test_sync_kmd_500_includes_safe_endpoint_path(tmp_path: Path) -> None:
    coord, *_ = make_coordinator(tmp_path)
    fake_client = MagicMock()
    fake_client.discover_accounts = AsyncMock(
        side_effect=_kmd_http_err(500, "/api/profile/get")
    )
    with patch.object(coord, "_make_client", return_value=fake_client):
        with pytest.raises(RuntimeError) as exc:
            await coord.async_sync_with_token("fake")
    assert "HTTP 500 på /api/profile/get" in str(exc.value)


@pytest.mark.asyncio
async def test_kmd_daily_500_keeps_monthly_when_monthly_succeeded(tmp_path: Path) -> None:
    coord, *_ = make_coordinator(
        tmp_path,
        utility="Lolland Forsyning",
        utility_id="lolland-forsyning",
        portal_url="https://lollandforsyning.dk/kunde/varme/",
    )
    kwh_unit = {"Id": "u-kwh", "Name": "kWh", "Description": "kWh", "Decimals": 0, "Order": 1}
    m3_unit = {"Id": "u-m3", "Name": "m3", "Description": "m3", "Decimals": 2, "Order": 2}
    fake_client = MagicMock()
    fake_client.discover_accounts = AsyncMock(
        return_value=[
            {
                "customer": {"CustomerId": "c1", "CustomerNumber": "cn1"},
                "customer_index": 1,
                "customer_id": "c1",
                "customer_number": "cn1",
                "meters": [
                    {
                        "InstallationId": "inst1",
                        "MeasurementPointId": "mp1",
                        "ConsumptionType": 5,
                        "Units": [kwh_unit, m3_unit],
                    }
                ],
            }
        ]
    )
    fake_client.set_customer = MagicMock()

    async def fake_ts(inst, mp, unit, zoom, d_from, d_to):
        if zoom == 1 and d_from.year == 2026:
            return {"Series": [{"Data": [{"DateFrom": "2026-11-01T00:00:00", "Value": 850}]}]}
        if zoom == 1:
            return {"Series": []}
        if zoom == 2:
            raise _kmd_http_err(500, "/api/consumption/consumptionTimeSeries")
        return {"Series": []}

    fake_client.get_consumption_timeseries = AsyncMock(side_effect=fake_ts)
    fake_client.get_hourly_with_fallback = AsyncMock(
        side_effect=_kmd_http_err(500, "/api/consumption/consumptionTimeSeries")
    )
    fake_client.get_current_settlement_period = AsyncMock(return_value={})
    fake_client.get_balance = AsyncMock(return_value={})
    fake_client.get_balance_statement = AsyncMock(return_value=[])

    import datetime as dt
    from zoneinfo import ZoneInfo

    coord.client = fake_client
    coord._async_update_weather = AsyncMock()
    fixed_now = dt.datetime(2026, 12, 2, 12, 0, tzinfo=ZoneInfo("Europe/Copenhagen"))
    with patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now):
        state = await coord._async_fetch_from_kmd({})

    assert state["monthly"]["2026"]["Nov"] == 850
    assert [u["Name"] for u in state["available_units"]] == ["kWh", "m3"]


@pytest.mark.asyncio
async def test_kmd_daily_500_still_fails_when_monthly_also_failed(tmp_path: Path) -> None:
    coord, *_ = make_coordinator(tmp_path)
    kwh_unit = {"Id": "u-kwh", "Name": "kWh", "Description": "kWh", "Decimals": 0, "Order": 1}
    fake_client = MagicMock()
    fake_client.discover_accounts = AsyncMock(
        return_value=[
            {
                "customer": {"CustomerId": "c1", "CustomerNumber": "cn1"},
                "customer_index": 1,
                "customer_id": "c1",
                "customer_number": "cn1",
                "meters": [
                    {
                        "InstallationId": "inst1",
                        "MeasurementPointId": "mp1",
                        "ConsumptionType": 5,
                        "Units": [kwh_unit],
                    }
                ],
            }
        ]
    )
    fake_client.set_customer = MagicMock()
    fake_client.get_consumption_timeseries = AsyncMock(
        side_effect=_kmd_http_err(500, "/api/consumption/consumptionTimeSeries")
    )
    import datetime as dt
    from zoneinfo import ZoneInfo

    coord.client = fake_client
    coord._async_update_weather = AsyncMock()
    fixed_now = dt.datetime(2026, 12, 2, 12, 0, tzinfo=ZoneInfo("Europe/Copenhagen"))
    with patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now):
        with pytest.raises(RuntimeError) as exc:
            await coord._async_fetch_from_kmd({})
    assert "HTTP 500 på /api/consumption/consumptionTimeSeries" in str(exc.value)


@pytest.mark.asyncio
async def test_kmd_m3_and_temp_hourly_fetch_caps_end_date_at_today(tmp_path: Path) -> None:
    coord, *_ = make_coordinator(
        tmp_path,
        utility="Halsnæs Forsyning",
        utility_id="halsnaes-forsyning",
        portal_url="https://hnf.dk/selvbetjening/",
    )
    kwh_unit = {"Id": "u-kwh", "Name": "kWH", "Description": "kWh", "Decimals": 0, "Order": 1}
    m3_unit = {"Id": "u-m3", "Name": "M3", "Description": "m3", "Decimals": 2, "Order": 2}
    temp_unit = {"Id": "u-temp", "Name": "°C", "Description": "°C", "Decimals": 1, "Order": 3}

    fake_client = MagicMock()
    fake_client.discover_accounts = AsyncMock(
        return_value=[
            {
                "customer": {"CustomerId": "c1", "CustomerNumber": "cn1"},
                "customer_index": 1,
                "customer_id": "c1",
                "customer_number": "cn1",
                "meters": [
                    {
                        "InstallationId": "inst1",
                        "MeasurementPointId": "mp1",
                        "ConsumptionType": 5,
                        "Units": [kwh_unit, m3_unit, temp_unit],
                    }
                ],
            }
        ]
    )
    fake_client.set_customer = MagicMock()
    fake_client.get_consumption_timeseries = AsyncMock(return_value={"Series": []})

    hourly_calls: list[tuple[str, object, object]] = []

    async def fake_hourly(inst, mp, unit, d_from, d_to):
        hourly_calls.append((unit["Name"], d_from, d_to))
        return []

    fake_client.get_hourly_with_fallback = AsyncMock(side_effect=fake_hourly)
    fake_client.get_current_settlement_period = AsyncMock(return_value={})
    fake_client.get_balance = AsyncMock(return_value={})
    fake_client.get_balance_statement = AsyncMock(return_value=[])

    import datetime as dt
    from zoneinfo import ZoneInfo

    coord.client = fake_client
    coord._async_update_weather = AsyncMock()
    fixed_now = dt.datetime(2026, 12, 2, 12, 0, tzinfo=ZoneInfo("Europe/Copenhagen"))
    with patch("kmd_easy_energy.coordinator.dt_util.now", return_value=fixed_now):
        await coord._async_fetch_from_kmd({})

    assert ("M3", dt.datetime(2026, 12, 1), dt.datetime(2026, 12, 3)) in hourly_calls
    assert ("°C", dt.datetime(2026, 12, 1), dt.datetime(2026, 12, 3)) in hourly_calls
    assert ("M3", dt.datetime(2026, 12, 1), dt.datetime(2027, 1, 1)) not in hourly_calls
    assert ("°C", dt.datetime(2026, 12, 1), dt.datetime(2027, 1, 1)) not in hourly_calls


def test_enrich_derived_backfills_cooling_daily_m3_and_temp_corr(tmp_path: Path) -> None:
    import datetime as dt
    from kmd_easy_energy.const import BACKEND_KMD

    coord, _, _, _ = make_coordinator(tmp_path)
    today = dt.date(2026, 12, 6)

    # 15 complete days + partial trailing day (Dec 5) in hourly_m3
    daily_kwh_hist = {}
    daily_temp = {}
    hourly_m3 = []
    for day_offset in range(1, 16):
        d = today - dt.timedelta(days=16 - day_offset)
        t = -1.0 + day_offset * 0.7
        daily_temp[d.isoformat()] = round(t, 1)
        daily_kwh_hist[d.isoformat()] = round(50.0 - 2.0 * t, 1)
    # Dec 3 & Dec 4 full m3 (24 hours each), Dec 5 partial (only 4 hours, marked latest_complete=False)
    for day_num in (3, 4):
        for hr in range(24):
            hourly_m3.append(
                {
                    "DateFrom": f"2026-12-{day_num:02d}T{hr:02d}:00:00+01:00",
                    "Value": 0.05,
                    "IsComplete": True,
                }
            )
    for hr in range(4):
        hourly_m3.append(
            {
                "DateFrom": f"2026-12-05T{hr:02d}:00:00+01:00",
                "Value": 0.01,
                "IsComplete": True,
            }
        )

    state = {
        "backend": BACKEND_KMD,
        "daily": {
            "month": "December 2026",
            "days": {
                "1": daily_kwh_hist["2026-12-01"],
                "2": daily_kwh_hist["2026-12-02"],
                "3": daily_kwh_hist["2026-12-03"],
                "4": daily_kwh_hist["2026-12-04"],
                "5": 5,
            },
            "latest_date": "2026-12-05",
            "latest_complete": False,
        },
        "daily_kwh_history": daily_kwh_hist,
        "hourly_m3": hourly_m3,
        "daily_forward_temp": {"2026-12-03": 68.0, "2026-12-04": 70.0},
        "daily_return_temp": {"2026-12-03": 33.0, "2026-12-04": 34.0},
        "return_temp": {
            "annual": {"2026": 33.5},
            "monthly_2026": {"Dec": 33.5},
            "forward_annual": {"2026": 69.0},
            "forward_monthly_2026": {"Dec": 69.0},
        },
        "weather": {"daily_temp": daily_temp},
    }
    with patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=today):
        coord._enrich_derived(state)

    # Pre-upgrade cooling backfill from daily_forward_temp - daily_return_temp
    assert state["daily_cooling"] == {"2026-12-03": 35.0, "2026-12-04": 36.0}
    assert state["cooling"]["latest"] == 36.0
    assert state["cooling"]["daily_days"] == {"3": 35.0, "4": 36.0}
    # Partial Dec 5 is excluded from daily_m3["days"] and latest_reading
    assert state["daily_m3"]["days"] == {"3": 1.2, "4": 1.2}
    assert "5" not in state["daily_m3"]["days"]
    assert state["latest_reading"]["date"] == "2026-12-04"
    assert state["latest_reading"]["m3"] == 1.2
    assert state["latest_reading"]["kwh"] == daily_kwh_hist["2026-12-04"]
    assert state["latest_reading"]["cooling"] == 36.0
    # Daily return/forward maps populated for current month
    assert state["return_temp"]["daily_forward"] == {"3": 68.0, "4": 70.0}
    assert state["return_temp"]["daily_return"] == {"3": 33.0, "4": 34.0}
    # Daily temperature correlation computed and cached in insights
    corr = state["insights"]["daily_temp_corr"]
    assert corr["reliable"] is True
    assert corr["slope_kwh_per_c"] == 2.0
    assert "cooling" in state["backend_capabilities"]
    assert "forward_temp" in state["backend_capabilities"]

    # Reload scheduling when new issue #124 capabilities grow from empty cache
    coord.registered_entity_capabilities = frozenset({"daily", "monthly"})
    coord.hass.config_entries.async_schedule_reload = MagicMock()
    coord._schedule_reload_if_capabilities_grew(state, {"daily", "monthly"})
    coord.hass.config_entries.async_schedule_reload.assert_called_once_with(coord.entry.entry_id)


def test_kmd_hourly_m3_daily_m3_updates_across_syncs_and_month_rollover(tmp_path: Path) -> None:
    """KMD daily_m3 & KMDVolumeSensor refresh on every sync and roll over cleanly across months."""
    import datetime as dt
    from kmd_easy_energy.const import BACKEND_KMD
    from kmd_easy_energy.sensor import KMDVolumeSensor

    coord, _, entry, _ = make_coordinator(tmp_path)

    def _day_hours(day_iso: str, per_hour: float, count: int = 24) -> list[dict]:
        return [
            {
                "DateFrom": f"{day_iso}T{hr:02d}:00:00+01:00",
                "Value": per_hour,
                "IsComplete": True,
            }
            for hr in range(count)
        ]

    # Sync 1 (Dec 5): Dec 3 + Dec 4 complete (2.4 m³)
    state: dict = {
        "backend": BACKEND_KMD,
        "daily": {
            "month": "December 2026",
            "days": {"3": 30.0, "4": 30.0},
            "latest_date": "2026-12-04",
            "latest_complete": True,
        },
        "hourly_m3": _day_hours("2026-12-03", 0.05) + _day_hours("2026-12-04", 0.05),
    }
    with patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 12, 5)):
        coord._enrich_derived(state)
    coord.data = state
    vol_sensor = KMDVolumeSensor(coord, entry)
    assert state["daily_m3"]["total"] == pytest.approx(2.4)
    assert state["daily_m3"]["days"] == {"3": 1.2, "4": 1.2}
    assert vol_sensor.native_value == pytest.approx(2.4)

    # Sync 2 (Dec 7): Dec 5 + Dec 6 added -> daily_m3 & volume sensor must NOT stay frozen at 2.4
    state["daily"] = {
        "month": "December 2026",
        "days": {"3": 30.0, "4": 30.0, "5": 30.0, "6": 30.0},
        "latest_date": "2026-12-06",
        "latest_complete": True,
    }
    state["hourly_m3"] = (
        state["hourly_m3"]
        + _day_hours("2026-12-05", 0.05)
        + _day_hours("2026-12-06", 0.05)
    )
    with patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 12, 7)):
        coord._enrich_derived(state)
    assert state["daily_m3"]["total"] == pytest.approx(4.8)
    assert state["daily_m3"]["days"] == {"3": 1.2, "4": 1.2, "5": 1.2, "6": 1.2}
    assert vol_sensor.native_value == pytest.approx(4.8)

    # Sync 3 (Jan 1, month rollover before Jan m³ arrives): no phantom December spike
    state["daily"] = {"month": "Januar 2027", "days": {}, "total": None}
    with patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2027, 1, 1)):
        coord._enrich_derived(state)
    assert state["daily_m3"]["month"] == "Januar 2027"
    assert state["daily_m3"]["total"] is None
    assert vol_sensor.native_value is None

    # Sync 4 (Jan 3, Jan 1 & Jan 2 arrive): only January m³ counted, not December
    state["daily"] = {
        "month": "Januar 2027",
        "days": {"1": 40.0, "2": 40.0},
        "latest_date": "2027-01-02",
        "latest_complete": True,
    }
    state["hourly_m3"] = (
        state["hourly_m3"]
        + _day_hours("2027-01-01", 0.1)
        + _day_hours("2027-01-02", 0.1)
    )
    with patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2027, 1, 3)):
        coord._enrich_derived(state)
    assert state["daily_m3"]["month"] == "Januar 2027"
    assert state["daily_m3"]["days"] == {"1": 2.4, "2": 2.4}
    assert state["daily_m3"]["total"] == pytest.approx(4.8)
    assert vol_sensor.native_value == pytest.approx(4.8)


@pytest.mark.asyncio
async def test_kmd_calendar_year_forecast_uses_degree_day_and_preserves_kmd_actual(
    tmp_path: Path,
) -> None:
    """Issue #153: calendar-year KMD Prognose uses degree_day forecast_annual_kwh."""
    import datetime as dt

    daily_kwh_history = {
        f"2026-12-{d:02d}": 80.0 for d in range(1, 15)
    }
    daily_temp = {
        f"2026-12-{d:02d}": 2.0 for d in range(1, 15)
    }
    store = FakeStore(
        {
            "annual": {"2026": 15065.0},
            "monthly": {"2026": {"Jan": 2400.0, "Dec": 1120.0}},
            "daily": {
                "month": "December 2026",
                "days": {str(d): 80.0 for d in range(1, 15)},
                "total": 1120.0,
                "latest_date": "2026-12-14",
                "latest_complete": True,
            },
            "daily_kwh_history": daily_kwh_history,
            "weather": {"daily_temp": daily_temp},
            "settlement_period": {
                "DateFrom": "2026-01-01T00:00:00Z",
                "DateTo": "2026-12-31T00:00:00Z",
            },
            "forecast": {
                "period": "01.01.2026 - 31.12.2026",
                "expected_kwh": 15756,
                "budget_kwh": 16000,
            },
        }
    )
    coord, _, _, _ = make_coordinator(tmp_path, store=store)
    with patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 12, 15)):
        await coord.async_initialize_cache()
        state = await coord._async_update_data()

    dd_fc = state["degree_day"]["forecast_annual_kwh"]
    assert dd_fc is not None
    assert dd_fc > 15756
    assert state["forecast"]["expected_kwh"] == round(float(dd_fc))
    assert state["forecast"]["source"] == "degree_day"
    assert state["forecast"]["kmd_actual_kwh"] == 15756
    assert state["forecast"]["budget_kwh"] == 16000


@pytest.mark.asyncio
async def test_kmd_non_calendar_or_rollover_or_no_hdd_keeps_kmd_forecast(
    tmp_path: Path,
) -> None:
    """Issue #153: non-calendar periods, year rollover, or missing HDD keep KMD value."""
    import datetime as dt

    daily_kwh_history = {f"2026-12-{d:02d}": 80.0 for d in range(1, 15)}
    daily_temp = {f"2026-12-{d:02d}": 2.0 for d in range(1, 15)}

    # 1) Non-calendar settlement periods stay on KMD's own value
    for period, df_iso, dt_iso in (
        ("01.11.2026 - 30.11.2026", "2026-11-01T00:00:00Z", "2026-11-30T00:00:00Z"),
        ("01.04.2026 - 31.03.2027", "2026-04-01T00:00:00Z", "2027-03-31T00:00:00Z"),
    ):
        store = FakeStore(
            {
                "annual": {"2026": 15065.0},
                "daily": {
                    "month": "December 2026",
                    "days": {str(d): 80.0 for d in range(1, 15)},
                    "total": 1120.0,
                    "latest_date": "2026-12-14",
                    "latest_complete": True,
                },
                "daily_kwh_history": dict(daily_kwh_history),
                "weather": {"daily_temp": dict(daily_temp)},
                "settlement_period": {"DateFrom": df_iso, "DateTo": dt_iso},
                "forecast": {
                    "period": period,
                    "expected_kwh": 2200,
                    "budget_kwh": 2500,
                },
            }
        )
        coord, _, _, _ = make_coordinator(tmp_path, store=store)
        with patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 12, 15)):
            await coord.async_initialize_cache()
            state = await coord._async_update_data()
        assert state["degree_day"]["forecast_annual_kwh"] is not None
        assert state["forecast"]["expected_kwh"] == 2200
        assert state["forecast"]["source"] == "kmd"

    # 2) Year rollover (2027-01-02 with 2026 cached period & prior source="degree_day")
    store_rollover = FakeStore(
        {
            "annual": {"2026": 15065.0},
            "daily": {
                "month": "December 2026",
                "days": {str(d): 80.0 for d in range(1, 15)},
                "total": 1120.0,
                "latest_date": "2026-12-14",
                "latest_complete": True,
            },
            "daily_kwh_history": dict(daily_kwh_history),
            "weather": {"daily_temp": dict(daily_temp)},
            "settlement_period": {
                "DateFrom": "2026-01-01T00:00:00Z",
                "DateTo": "2026-12-31T00:00:00Z",
            },
            "forecast": {
                "period": "01.01.2026 - 31.12.2026",
                "expected_kwh": 16375,
                "kmd_actual_kwh": 15756,
                "budget_kwh": 16000,
                "source": "degree_day",
            },
        }
    )
    coord_roll, _, _, _ = make_coordinator(tmp_path, store=store_rollover)
    with patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2027, 1, 2)):
        await coord_roll.async_initialize_cache()
        state_roll = await coord_roll._async_update_data()
    assert state_roll["forecast"]["expected_kwh"] == 15756
    assert state_roll["forecast"]["source"] == "kmd"

    # 3) Calendar-year KMD period without weather/HDD data falls back to kmd_actual_kwh
    store_no_hdd = FakeStore(
        {
            "annual": {"2026": 15065.0},
            "daily": {
                "month": "December 2026",
                "days": {str(d): 80.0 for d in range(1, 15)},
                "total": 1120.0,
                "latest_date": "2026-12-14",
                "latest_complete": True,
            },
            "daily_kwh_history": dict(daily_kwh_history),
            "weather": {},
            "settlement_period": {
                "DateFrom": "2026-01-01T00:00:00Z",
                "DateTo": "2026-12-31T00:00:00Z",
            },
            "forecast": {
                "period": "01.01.2026 - 31.12.2026",
                "expected_kwh": 16375,
                "kmd_actual_kwh": 15756,
                "budget_kwh": 16000,
                "source": "degree_day",
            },
        }
    )
    coord_nohdd, _, _, _ = make_coordinator(tmp_path, store=store_no_hdd)
    with patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=dt.date(2026, 12, 15)):
        await coord_nohdd.async_initialize_cache()
        state_nohdd = await coord_nohdd._async_update_data()
    assert state_nohdd["degree_day"]["forecast_annual_kwh"] is None
    assert state_nohdd["forecast"]["expected_kwh"] == 15756
    assert state_nohdd["forecast"]["source"] == "kmd"


def test_portal_fixed_inputs_from_state_and_manual_precedence(tmp_path: Path) -> None:
    # Full billing year -> extracts BBR area and annual fixed fee incl. 25% VAT
    full_state = {
        "benchmark": {"area_m2": 148.0},
        "eforsyning": {
            "year_marker": {"start": "2026-01-01", "end": "2026-12-31"},
            "billing_summary": {
                "fixed_ex_vat_dkk": 2237.09,
                "total_ex_vat_dkk": 4625.16,
                "vat_dkk": 1156.29,
            },
        },
    }
    area, fixed = KMDEasyEnergyCoordinator._portal_fixed_inputs_from_state(full_state)
    assert area == 148.0
    assert fixed == round(2237.09 * (1.0 + 1156.29 / 4625.16), 2)

    # Partial billing year (< 330 days, e.g. mid-year move-in) -> skips fixed_ex_vat_dkk, keeps BBR area
    partial_state = {
        "benchmark": {"area_m2": 148.0},
        "eforsyning": {
            "year_marker": {"start": "2026-08-01", "end": "2026-12-31"},
            "billing_summary": {"fixed_ex_vat_dkk": 900.0},
        },
    }
    area_p, fixed_p = KMDEasyEnergyCoordinator._portal_fixed_inputs_from_state(partial_state)
    assert area_p == 148.0
    assert fixed_p is None

    # End-to-end _enrich_derived: automatic portal fixed fee applies when no manual options set,
    # and backs off immediately when user configures manual fixed fees
    coord, _, _, _ = make_coordinator(tmp_path)
    state_auto = {
        "annual": {"2026": 10000},
        "monthly": {"2026": {"Jan": 1500, "Dec": 900}},
        "benchmark": {"area_m2": 148.0},
        "eforsyning": {
            "year_marker": {"start": "2026-01-01", "end": "2026-12-31"},
            "billing_summary": {"fixed_ex_vat_dkk": 2400.0},
        },
    }
    from datetime import date

    with (
        patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=date(2026, 12, 15)),
        patch("kmd_easy_energy.tariff.copenhagen_today", return_value=date(2026, 12, 15)),
        patch("kmd_easy_energy.insights.copenhagen_today", return_value=date(2026, 12, 15)),
    ):
        coord._enrich_derived(state_auto)
        assert state_auto["tariff"]["annual_fixed_fee_dkk"] == 3000.0
        assert state_auto["tariff"]["fixed_fee_source"] == "portal"
        assert state_auto["cost_estimate"]["excludes_fixed_fees"] is False
        assert state_auto["cost_estimate"]["annual_fixed_fee_dkk"] == 3000.0

        coord.entry.options["heated_area_m2"] = 160.0
        coord.entry.options["fixed_fee_dkk_per_year"] = 1060.0
        coord._enrich_derived(state_auto)
        assert state_auto["tariff"]["fixed_fee_source"] == "manual"
        assert state_auto["tariff"]["annual_fixed_fee_dkk"] == round(23.75 * 160.0 + 1060.0, 2)


@pytest.mark.asyncio
async def test_setup_unload_lifecycle_migrates_portal_url_cancels_sync_and_no_leak(
    tmp_path: Path,
) -> None:
    import asyncio as _asyncio

    from kmd_easy_energy import async_setup_entry, async_unload_entry
    from kmd_easy_energy.const import CONF_PORTAL_URL, DOMAIN

    def _make_entry(options=None):
        on_unload_cbs: list = []

        def fake_update(target, *, data=None, options=None, unique_id=None):
            if data is not None:
                target.data = dict(data)
            if options is not None:
                target.options = dict(options)
            if unique_id is not None:
                target.unique_id = unique_id

        entry = SimpleNamespace(
            entry_id="e-life",
            title="Kredsløb",
            unique_id="kredslob",
            data={"utility_id": "kredslob", "utility": "Kredsløb", CONF_PORTAL_URL: "https://old.dk/"},
            options=dict(options or {}),
            runtime_data=None,
            async_on_unload=lambda cb: on_unload_cbs.append(cb),
            add_update_listener=MagicMock(return_value=lambda: None),
        )
        hass = _hass(tmp_path)
        hass.data = {}
        hass.config_entries = SimpleNamespace(
            async_update_entry=fake_update,
            async_forward_entry_setups=AsyncMock(),
            async_unload_platforms=AsyncMock(return_value=True),
            async_entries=lambda d: [entry] if d == DOMAIN else [],
        )
        hass.services = SimpleNamespace(
            has_service=MagicMock(return_value=True),
            async_register=MagicMock(),
            async_remove=MagicMock(),
        )
        return hass, entry, on_unload_cbs

    # 1) Setup migrates options[portal_url] -> data[portal_url], populates runtime_data + hass.data,
    #    and unload cancels an active _sync_task cleanly.
    hass, entry, _ = _make_entry(options={CONF_PORTAL_URL: "https://migrated.dk/", "price_dkk_per_kwh": 0.8})
    with (
        patch("kmd_easy_energy.async_register_frontend_card_static_path", AsyncMock()),
        patch("kmd_easy_energy.async_ensure_lovelace_card_resource", AsyncMock()),
        patch("kmd_easy_energy.integration_version", return_value="1.8.11"),
        patch("kmd_easy_energy._async_register_websocket"),
        patch("kmd_easy_energy.coordinator.store_for", return_value=FakeStore({})),
        patch.object(KMDEasyEnergyCoordinator, "async_config_entry_first_refresh", AsyncMock()),
        patch.object(KMDEasyEnergyCoordinator, "async_start_reminder_timer", return_value=lambda: None),
        patch.object(KMDEasyEnergyCoordinator, "async_start_auto_sync", return_value=lambda: None),
    ):
        assert await async_setup_entry(hass, entry) is True
    assert CONF_PORTAL_URL not in entry.options
    assert entry.data[CONF_PORTAL_URL] == "https://migrated.dk/"
    assert entry.runtime_data is hass.data[DOMAIN][entry.entry_id]

    coord = entry.runtime_data
    cancelled = _asyncio.Event()

    async def _long_sync():
        try:
            await _asyncio.sleep(60)
        except _asyncio.CancelledError:
            cancelled.set()
            raise

    coord._sync_task = _asyncio.create_task(_long_sync())
    await _asyncio.sleep(0)
    assert await async_unload_entry(hass, entry) is True
    assert cancelled.is_set()
    assert entry.runtime_data is None
    assert entry.entry_id not in hass.data.get(DOMAIN, {})

    # 2) Startup failure in first_refresh must NOT leak coordinator into hass.data or runtime_data
    hass2, entry2, _ = _make_entry()
    with (
        patch("kmd_easy_energy.async_register_frontend_card_static_path", AsyncMock()),
        patch("kmd_easy_energy.async_ensure_lovelace_card_resource", AsyncMock()),
        patch("kmd_easy_energy.integration_version", return_value="1.8.11"),
        patch("kmd_easy_energy._async_register_websocket"),
        patch("kmd_easy_energy.coordinator.store_for", return_value=FakeStore({})),
        patch.object(
            KMDEasyEnergyCoordinator,
            "async_config_entry_first_refresh",
            AsyncMock(side_effect=RuntimeError("boom")),
        ),
    ):
        with pytest.raises(RuntimeError, match="boom"):
            await async_setup_entry(hass2, entry2)
    assert entry2.runtime_data is None
    assert entry2.entry_id not in hass2.data.get(DOMAIN, {})


@pytest.mark.asyncio
async def test_mid_sync_internal_update_suppressed_and_sync_lock_serializes(
    tmp_path: Path,
) -> None:
    import asyncio as _asyncio

    from kmd_easy_energy import _async_entry_updated
    from kmd_easy_energy.const import CONF_WATTS_REFRESH_TOKEN, DOMAIN

    coord, hass, entry, _ = make_coordinator(
        tmp_path, backend="wattson", wattson_refresh_token="tok-1"
    )
    entry.runtime_data = coord
    hass.data = {DOMAIN: {entry.entry_id: coord}}
    coord.async_request_refresh = AsyncMock()
    coord.started_auto_sync_signature = coord.auto_sync_signature

    def fake_update(target, *, data=None, options=None):
        if data is not None:
            target.data = dict(data)
        if options is not None:
            target.options = dict(options)

    hass.config_entries = SimpleNamespace(
        async_update_entry=fake_update,
        async_schedule_reload=MagicMock(),
    )

    # Rotating Watts On token silently must NOT trigger _async_entry_updated refresh
    await coord._async_store_watts_token("tok-2", "2027-01-01T00:00:00Z")
    assert entry.data[CONF_WATTS_REFRESH_TOKEN] == "tok-2"
    await _async_entry_updated(hass, entry)
    coord.async_request_refresh.assert_not_awaited()

    # A real user option change MUST trigger _async_entry_updated refresh
    entry.options = {"price_dkk_per_kwh": 0.99}
    await _async_entry_updated(hass, entry)
    coord.async_request_refresh.assert_awaited_once()

    # _sync_lock serializes overlapping async_sync_with_token calls
    active = 0
    max_active = 0

    async def fake_fetch(state):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await _asyncio.sleep(0.02)
        active -= 1
        return state

    coord._async_fetch_from_kmd = fake_fetch
    coord.async_set_updated_data = MagicMock()
    with patch.object(coord, "_make_client", return_value=MagicMock()):
        await _asyncio.gather(
            coord.async_sync_with_token("tok-a"),
            coord.async_sync_with_token("tok-b"),
        )
    assert max_active == 1


@pytest.mark.asyncio
async def test_mitid_otp_push_privacy_default_vs_opt_in_and_cookie_cleanup(
    tmp_path: Path,
) -> None:
    from kmd_easy_energy.const import CONF_INCLUDE_OTP_IN_PUSH

    class _CookieAuth:
        def __init__(self, script):
            self._script = list(script)
            self.session = SimpleNamespace(cj=MagicMock())

        def start_session(self, portal_url, username):
            pass

        def poll_once(self):
            return self._script.pop(0)

        def finalize_and_exchange_token(self):
            return "fresh-jwt"

    script = [
        {"status": "otp_ready", "otp_code": "7391"},
        {"status": "verified"},
        {"status": "completed"},
    ]

    # 1) Default (include_otp_in_push=False): push notification does NOT include the 4-digit OTP
    coord, hass, entry, _ = make_coordinator(tmp_path)
    hass.services.has_service = MagicMock(return_value=True)
    coord.async_set_updated_data = MagicMock()
    coord.async_sync_with_token = AsyncMock()
    auth1 = _CookieAuth(script)
    with (
        patch("kmd_easy_energy.coordinator.KMDMitIDAuthenticator", return_value=auth1),
        patch("kmd_easy_energy.coordinator.async_dispatcher_send"),
        patch("kmd_easy_energy.coordinator.persistent_notification"),
        patch("kmd_easy_energy.coordinator.asyncio.sleep", AsyncMock()),
    ):
        await coord._async_run_mitid_flow("mitid-user", "mobile_app_phone")
    push_messages = [c.args[2]["message"] for c in hass.services.async_call.call_args_list]
    assert any("Godkend login i MitID-appen" in m for m in push_messages)
    assert all("7391" not in m for m in push_messages)
    auth1.session.cj.clear.assert_called_once()

    # 2) Opt-in (include_otp_in_push=True): push notification includes (7391) for same-phone users
    coord2, hass2, entry2, _ = make_coordinator(tmp_path)
    entry2.options[CONF_INCLUDE_OTP_IN_PUSH] = True
    hass2.services.has_service = MagicMock(return_value=True)
    coord2.async_set_updated_data = MagicMock()
    coord2.async_sync_with_token = AsyncMock()
    auth2 = _CookieAuth(script)
    with (
        patch("kmd_easy_energy.coordinator.KMDMitIDAuthenticator", return_value=auth2),
        patch("kmd_easy_energy.coordinator.async_dispatcher_send"),
        patch("kmd_easy_energy.coordinator.persistent_notification"),
        patch("kmd_easy_energy.coordinator.asyncio.sleep", AsyncMock()),
    ):
        await coord2._async_run_mitid_flow("mitid-user", "mobile_app_phone")
    push_messages2 = [c.args[2]["message"] for c in hass2.services.async_call.call_args_list]
    assert any("(7391)" in m for m in push_messages2)
    auth2.session.cj.clear.assert_called_once()


@pytest.mark.asyncio
async def test_repairs_only_on_persistent_scheduled_backend_auth_failure_and_auto_clears(
    tmp_path: Path,
) -> None:
    coord, hass, entry, _ = make_coordinator(tmp_path, backend="eforsyning")
    coord._push_sync_ui = MagicMock()
    coord.async_sync_eforsyning = AsyncMock(side_effect=KMDLoginError("Afvist"))

    with (
        patch("kmd_easy_energy.coordinator.ir.async_create_issue") as create_issue,
        patch("kmd_easy_energy.coordinator.ir.async_delete_issue") as delete_issue,
    ):
        # Single failure does not spam a repair yet
        await coord._async_run_backend_sync(automatic=True)
        create_issue.assert_not_called()

        # Second consecutive auth failure creates WARNING repair issue
        await coord._async_run_backend_sync(automatic=True)
        create_issue.assert_called_once()
        assert create_issue.call_args.kwargs["translation_key"] == "auth_failed"

        # Next successful sync auto-clears the repair issue
        coord.async_sync_eforsyning = AsyncMock()
        await coord._async_run_backend_sync(automatic=True)
        delete_issue.assert_called_once()


@pytest.mark.asyncio
async def test_open_meteo_7d_window_archive_start_and_lag_backfill(tmp_path: Path) -> None:
    import datetime as dt

    today = dt.date(2026, 12, 18)
    coord, hass, _, _ = make_coordinator(tmp_path)
    hass.config.latitude, hass.config.longitude = (56.15, 10.10)
    # 7 complete days: Dec 11..Dec 17 (plus Dec 18 ignored for 7d HDD)
    recent = {f"2026-12-{d:02d}": 7.0 for d in range(11, 19)}
    # Archive lags 3 days behind yesterday (stops at Dec 14)
    archive = {"2025-01-01": 2.0, "2026-12-13": 5.0, "2026-12-14": 6.0}
    coord._fetch_open_meteo_recent = AsyncMock(return_value=recent)
    coord._fetch_open_meteo_archive = AsyncMock(return_value=archive)
    state: dict = {"monthly": {}}
    with patch("kmd_easy_energy.coordinator.copenhagen_today", return_value=today):
        await coord._async_update_weather(state)

    # Exactly 7 days * (17 - 7) = 70.0 (not 80.0!)
    assert state["hdd_7d"] == 70.0
    # Archive starts at prev_year-01-01 (2025-01-01), NOT 2022-01-01
    arch_args = coord._fetch_open_meteo_archive.await_args.args
    assert arch_args[2] == dt.date(2025, 1, 1)
    assert arch_args[3] == dt.date(2026, 12, 17)
    # Recent temperatures merged into archive to close the Dec 15..17 lag!
    daily_temp = state["weather"]["daily_temp"]
    assert daily_temp["2026-12-14"] == 6.0  # archive value preserved
    assert daily_temp["2026-12-15"] == 7.0  # lag backfilled from recent
    assert daily_temp["2026-12-17"] == 7.0  # yesterday backfilled from recent


def test_complete_consumption_cache_keys_and_schema_v2_migration() -> None:
    from kmd_easy_energy.cache_store import (
        CACHE_SCHEMA_VERSION,
        clear_consumption_cache,
        migrate_cache_schema,
    )

    state = {
        "verdo": {"detected": ["cooling"]},
        "verdo_hours": {"2026-11-01T00:00:00+01:00": [1.0]},
        "eforsyning": {"years": [2026]},
        "benchmark": {"year": 2026},
        "daily_stat_kwh": [{"DateFrom": "2026-11-01", "Value": 10}],
        "daily_stat_m3": [{"DateFrom": "2026-11-01", "Value": 0.3}],
        "data_granularity": "daily",
        "degree_day": {"forecast_annual_kwh": 9000},
        "abnormal_consumption": {"abnormal": False},
        "daily_days": {"1": 10},
        "weather": {"monthly_temp": {"2026-11": 5.0}},
        "eforsyning_password": "secret",
        "meters": [{"InstallationId": "inst-secret", "Address": "Hemmelig 1", "Type": "Varme"}],
    }
    assert migrate_cache_schema(state) is True
    assert state["cache_schema_version"] == CACHE_SCHEMA_VERSION
    assert "eforsyning_password" not in state
    assert state["meters"] == [{"Type": "Varme"}]

    clear_consumption_cache(state)
    for k in (
        "verdo",
        "verdo_hours",
        "eforsyning",
        "benchmark",
        "daily_stat_kwh",
        "daily_stat_m3",
        "data_granularity",
        "degree_day",
        "abnormal_consumption",
        "daily_days",
    ):
        assert k not in state
    assert "weather" in state


@pytest.mark.asyncio
async def test_mitid_flow_forwards_catalog_kmd_utility_code_and_login_type(tmp_path: Path) -> None:
    from kmd_easy_energy.const import CONF_PORTAL_URL, CONF_UTILITY, CONF_UTILITY_ID
    from kmd_easy_energy.mitid_runner import async_run_mitid_flow

    store = FakeStore({})
    _, hass, entry, _ = make_coordinator(tmp_path, store=store)
    entry.data = {
        **entry.data,
        CONF_UTILITY_ID: "energi-ikast",
        CONF_UTILITY: "Energi Ikast",
        CONF_PORTAL_URL: "https://energi-ikast.dk/",
    }
    with patch("kmd_easy_energy.coordinator.store_for", return_value=store):
        coord = KMDEasyEnergyCoordinator(hass, entry, "https://energi-ikast.dk/")
    coord.async_sync_with_token = AsyncMock()
    coord._async_notify = AsyncMock()
    coord._async_mitid_notification = AsyncMock()
    coord._async_dismiss_mitid_notification = AsyncMock()

    seen_calls: list[dict[str, Any]] = []

    class FakeKmdAuth:
        def start_session(
            self,
            portal_url: str,
            username: str,
            *,
            utility_code: str | None = None,
            login_type: str | None = None,
        ) -> None:
            seen_calls.append(
                {
                    "portal_url": portal_url,
                    "username": username,
                    "utility_code": utility_code,
                    "login_type": login_type,
                }
            )

        def poll_once(self) -> dict[str, Any]:
            return {"status": "completed"}

        def finalize_and_exchange_token(self) -> str:
            return "tok"

    async def _no_sleep(_: float) -> None:
        return None

    await async_run_mitid_flow(
        coord,
        "mitid-user",
        "",
        kmd_auth_cls=FakeKmdAuth,
        verdo_auth_cls=MagicMock(),
        sleep_fn=_no_sleep,
    )
    assert seen_calls == [
        {
            "portal_url": "https://energi-ikast.dk/",
            "username": "mitid-user",
            "utility_code": "0464000",
            "login_type": "mf",
        }
    ]

    # When portal_url is manually overridden to a different host, catalog hint is skipped
    seen_calls.clear()
    coord._portal_url = "https://custom-other-portal.example.dk/"
    await async_run_mitid_flow(
        coord,
        "mitid-user",
        "",
        kmd_auth_cls=FakeKmdAuth,
        verdo_auth_cls=MagicMock(),
        sleep_fn=_no_sleep,
    )
    assert seen_calls == [
        {
            "portal_url": "https://custom-other-portal.example.dk/",
            "username": "mitid-user",
            "utility_code": None,
            "login_type": None,
        }
    ]


@pytest.mark.asyncio
async def test_async_sync_verdo_prefers_async_fetch_and_falls_back_to_sync(tmp_path: Path) -> None:
    from kmd_easy_energy.const import (
        BACKEND_VERDO,
        CONF_BACKEND,
        CONF_PORTAL_URL,
        CONF_UTILITY,
        CONF_UTILITY_ID,
        CONF_VERDO_AUTH_METHOD,
        CONF_VERDO_PASSWORD,
        CONF_VERDO_USERNAME,
        VERDO_AUTH_PASSWORD,
    )

    sample_payload = {
        "contract_meta": {"cid": "cid-1", "contract": "con-1"},
        "annual_energy": {},
        "monthly_energy": {},
        "daily_rows": [],
        "hourly_intervals": [],
        "annual_cooling": {},
        "monthly_cooling": {},
        "daily_cooling": {},
    }

    store = FakeStore({})
    _, hass, entry, _ = make_coordinator(tmp_path, store=store)
    entry.data = {
        **entry.data,
        CONF_BACKEND: BACKEND_VERDO,
        CONF_VERDO_AUTH_METHOD: VERDO_AUTH_PASSWORD,
        CONF_UTILITY: "Verdo Varme (Herning)",
        CONF_UTILITY_ID: "verdo-herning",
        CONF_PORTAL_URL: "https://selvbetjening.verdo.dk/",
        CONF_VERDO_USERNAME: "user@example.dk",
        CONF_VERDO_PASSWORD: "secret",
    }
    with patch("kmd_easy_energy.coordinator.store_for", return_value=store):
        coord = KMDEasyEnergyCoordinator(hass, entry, "https://selvbetjening.verdo.dk/")

    # 1. Async-capable client -> awaits async_fetch, never calls sync fetch
    async_client = SimpleNamespace(
        async_fetch=AsyncMock(return_value=sample_payload),
        fetch=MagicMock(side_effect=AssertionError("sync fetch should not be called")),
        discard_credentials=MagicMock(),
    )
    with patch.object(coord, "_make_verdo_client", return_value=async_client):
        await coord.async_sync_verdo()
    async_client.async_fetch.assert_awaited_once()
    async_client.fetch.assert_not_called()
    async_client.discard_credentials.assert_called_once()

    # 2. Sync-only client mock -> falls back cleanly to executor client.fetch
    sync_client = SimpleNamespace(
        fetch=MagicMock(return_value=sample_payload),
        discard_credentials=MagicMock(),
    )
    with patch.object(coord, "_make_verdo_client", return_value=sync_client):
        await coord.async_sync_verdo()
    sync_client.fetch.assert_called_once()
    sync_client.discard_credentials.assert_called_once()


def test_enrich_derived_cooling_motivation_mode_uses_keyword_thresholds() -> None:
    from datetime import date as _date

    from kmd_easy_energy.derived import enrich_derived
    from kmd_easy_energy.tariff import ResolvedTariff

    tariff = ResolvedTariff(
        price_dkk_per_kwh=0.75,
        price_dkk_per_m3=None,
        motivation_dkk_per_kwh_per_k=0.02,
        bonus_temp=None,
        penalty_temp=None,
        normal_hdd_year=3000.0,
        tariff_year=2026,
        source="test",
        source_note=None,
        utility_id="test-cool",
        motivation_bonus=True,
        motivation_mode="cooling",
        cooling_min_temp=25.0,
        cooling_bonus_temp=30.0,
    )
    entry = SimpleNamespace(data={"utility_id": "test-cool"}, options={})

    def _run(cooling_c: float) -> dict:
        state = {"cooling": {"annual": {"2026": cooling_c}}, "daily_kwh_history": {}}
        with patch("kmd_easy_energy.derived.resolve_tariff", return_value=tariff):
            enrich_derived(
                state,
                entry=entry,
                backend="kmd",
                today=_date(2026, 6, 15),
                opt_fn=lambda _k, d=None: d,
                outdoor_temp_summary_fn=lambda _s: {},
                entity_capabilities_fn=lambda _s: frozenset(),
                effective_capabilities_fn=lambda _s: [],
                utilities=[],
            )
        return state

    neutral = _run(28.0)
    assert neutral["motivation_status"] == "neutral"
    assert neutral["motivation_dkk_per_kwh"] == 0.0

    penalty = _run(22.0)
    assert penalty["motivation_status"] == "penalty"
    assert penalty["motivation_dkk_per_kwh"] > 0

    bonus = _run(33.0)
    assert bonus["motivation_status"] == "bonus"
    assert bonus["motivation_dkk_per_kwh"] < 0


@pytest.mark.asyncio
async def test_options_precedence_and_falsy_clears_across_coordinator(tmp_path: Path) -> None:
    from kmd_easy_energy.const import (
        CONF_BONUS_TEMP,
        CONF_CUSTOMER_ID,
        CONF_CUSTOMER_NUMBER,
        CONF_KMD_SUPPLY,
        CONF_LOCATION_NAME,
        CONF_MEASUREMENT_POINT_ID,
        CONF_MITID_USERNAME,
        CONF_NOTIFY_SERVICE,
        CONF_PENALTY_TEMP,
    )

    store = FakeStore({})
    coord, _, entry, _ = make_coordinator(tmp_path, store=store)
    entry.data = {
        **entry.data,
        CONF_CUSTOMER_ID: "OLD_CID",
        CONF_CUSTOMER_NUMBER: "OLD_CNUM",
        CONF_LOCATION_NAME: "OldCity",
        CONF_MITID_USERNAME: "olduser",
        CONF_NOTIFY_SERVICE: "notify.old",
        CONF_KMD_SUPPLY: "OLD_CID::OLD_MP",
        CONF_MEASUREMENT_POINT_ID: "OLD_MP",
        CONF_BONUS_TEMP: 30.0,
        CONF_PENALTY_TEMP: 40.0,
    }
    entry.options = {
        CONF_CUSTOMER_ID: "NEW_CID",
        CONF_CUSTOMER_NUMBER: "NEW_CNUM",
        CONF_LOCATION_NAME: "",
        CONF_MITID_USERNAME: "",
        CONF_NOTIFY_SERVICE: "",
        CONF_KMD_SUPPLY: "",
        CONF_MEASUREMENT_POINT_ID: "",
        CONF_BONUS_TEMP: 0.0,
        CONF_PENALTY_TEMP: 0.0,
    }

    with patch("kmd_easy_energy.coordinator.async_get_clientsession", return_value=MagicMock()):
        client = coord._make_client("tok-xyz")
    assert client._customer_id == "NEW_CID"
    assert client._customer_number == "NEW_CNUM"

    entry.options[CONF_CUSTOMER_ID] = ""
    with patch("kmd_easy_energy.coordinator.async_get_clientsession", return_value=MagicMock()):
        cleared_client = coord._make_client("tok-xyz")
    assert cleared_client._customer_id is None

    with patch("kmd_easy_energy.coordinator.cached_utilities", return_value=None):
        meta = coord._base_meta()
    assert meta["location"] == ""
    assert meta["notify_service"] == ""
    assert meta["has_mitid_username"] is False
    assert meta["bonus_temp"] is None
    assert meta["penalty_temp"] is None

    # _push_sync_ui preserves tariff-computed bonus_temp/penalty_temp when option is cleared to 0.0
    coord.data = {"bonus_temp": 33.5, "penalty_temp": 42.5}
    coord.async_set_updated_data = MagicMock()
    coord._fire_mitid_event = MagicMock()
    coord._push_sync_ui("syncing", "Working")
    pushed = coord.async_set_updated_data.call_args.args[0]
    assert pushed["bonus_temp"] == 33.5
    assert pushed["penalty_temp"] == 42.5

    # _async_fetch_from_kmd honours explicit "" clears for preferred supply keys
    from kmd_easy_energy.kmd_supply import KMDSupplySelectionError

    fake_kmd = MagicMock()
    fake_kmd.discover_accounts = AsyncMock(return_value=[])
    coord.client = fake_kmd
    with patch(
        "kmd_easy_energy.coordinator.select_heat_meter",
        return_value={
            "status": "no_heat",
            "supplies": {"customer_count": 0, "meter_count": 0, "kinds": [], "meters": []},
        },
    ) as sel_mock:
        entry.options[CONF_CUSTOMER_ID] = ""
        with pytest.raises(KMDSupplySelectionError):
            await coord._async_fetch_from_kmd({})
    assert sel_mock.call_args.kwargs["preferred_key"] is None
    assert sel_mock.call_args.kwargs["preferred_customer_id"] is None
    assert sel_mock.call_args.kwargs["preferred_measurement_point_id"] is None
    coord.client = None

    # async_start_mitid_sync honours explicit "" clear for mitid_username and notify_service
    coord._push_sync_ui = MagicMock()
    await coord.async_start_mitid_sync()
    assert coord._push_sync_ui.call_args.args[0] == "error"

    entry.options[CONF_MITID_USERNAME] = "optuser"

    def _fake_bg(coro, name=None):
        coro.close()
        return MagicMock(done=lambda: True)

    coord._create_background_task = _fake_bg
    with patch.object(coord, "_async_run_mitid_flow", new=MagicMock(return_value=MagicMock(close=lambda: None))) as run_mock:
        await coord.async_start_mitid_sync()
    assert run_mock.call_args.args == ("optuser", "")


def test_dashboard_payload_redacts_kmd_supplies_and_selected_supply_key(tmp_path: Path) -> None:
    store = FakeStore({})
    coord, _, _, _ = make_coordinator(tmp_path, store=store)
    coord.data = {
        "selected_supply_key": "CUST_SECRET::MP_SECRET",
        "kmd_supplies": {
            "customer_count": 1,
            "meter_count": 1,
            "kinds": ["heat"],
            "selection": "auto",
            "selected_kind": "heat",
            "meters": [
                {
                    "kind": "heat",
                    "units": ["kWh"],
                    "customer_index": 0,
                    "key": "CUST_SECRET::MP_SECRET",
                    "selected": True,
                }
            ],
        },
        "meters": [{"id": "raw-meter-id"}],
    }

    payload = coord.dashboard_payload()
    assert "selected_supply_key" not in payload
    assert "meters" not in payload
    assert payload["meter_count"] == 1
    supplies = payload["kmd_supplies"]
    assert supplies["customer_count"] == 1
    assert supplies["selected_kind"] == "heat"
    assert "key" not in supplies["meters"][0]
    assert "CUST_SECRET" not in str(payload)
    assert "MP_SECRET" not in str(payload)


@pytest.mark.asyncio
async def test_coordinator_sanitized_reraises_drop_raw_cause(tmp_path: Path) -> None:
    import aiohttp

    from yarl import URL

    from kmd_easy_energy.api.eforsyning_client import EforsyningLoginError
    from kmd_easy_energy.api.verdo_client import VerdoLoginError
    from kmd_easy_energy.api.wattson_client import WattsOnAuthError, WattsOnError
    from kmd_easy_energy.api.webtools_client import WebtoolsLoginError
    from kmd_easy_energy.const import (
        BACKEND_EFORSYNING,
        BACKEND_VERDO,
        BACKEND_WATTSON,
        BACKEND_WEBTOOLS,
        CONF_BACKEND,
        CONF_WATTS_REFRESH_TOKEN,
    )
    from kmd_easy_energy.coordinator import KMDLoginError

    secret = "raw-secret-token-value-123"
    store = FakeStore({})
    coord, _, entry, _ = make_coordinator(tmp_path, store=store)

    # KMD HTTP 401 and 500
    for status, exc_cls in ((401, KMDLoginError), (500, RuntimeError)):
        req_info = aiohttp.RequestInfo(
            url=URL(f"https://minvarme.kredslob.dk/api/profile/get?token={secret}"),
            method="GET",
            headers={},
            real_url=URL(f"https://minvarme.kredslob.dk/api/profile/get?token={secret}"),
        )
        raw_err = aiohttp.ClientResponseError(req_info, (), status=status, message=f"err {secret}")
        fake_kmd = MagicMock()
        fake_kmd.discover_accounts = AsyncMock(side_effect=raw_err)
        coord.client = fake_kmd
        with pytest.raises(exc_cls) as exc_info:
            await coord._async_fetch_from_kmd({})
        assert exc_info.value.__cause__ is None
        assert secret not in str(exc_info.value)
    coord.client = None

    # E|Forsyning
    entry.data = {**entry.data, CONF_BACKEND: BACKEND_EFORSYNING}
    ef_client = MagicMock()
    ef_client.async_fetch = AsyncMock(side_effect=EforsyningLoginError(f"bad ?token={secret}"))
    with patch.object(coord, "_make_eforsyning_client", return_value=ef_client):
        with pytest.raises(KMDLoginError) as exc_info:
            await coord.async_sync_eforsyning()
    assert exc_info.value.__cause__ is None
    assert secret not in str(exc_info.value)

    # Watts On
    entry.data = {
        **entry.data,
        CONF_BACKEND: BACKEND_WATTSON,
        CONF_WATTS_REFRESH_TOKEN: "rt-1",
    }
    for err, exc_cls in (
        (WattsOnAuthError(f"auth {secret}"), KMDLoginError),
        (WattsOnError(f"boom ?token={secret}"), RuntimeError),
    ):
        w_client = MagicMock(requests=0)
        w_client.async_devices = AsyncMock(side_effect=err)
        with patch.object(coord, "_make_wattson_client", return_value=w_client):
            with pytest.raises(exc_cls) as exc_info:
                await coord.async_sync_wattson()
        assert exc_info.value.__cause__ is None
        assert secret not in str(exc_info.value)

    # Webtools
    entry.data = {**entry.data, CONF_BACKEND: BACKEND_WEBTOOLS}
    wt_client = MagicMock()
    wt_client.async_fetch = AsyncMock(side_effect=WebtoolsLoginError(f"fail ?token={secret}"))
    wt_client.async_close = AsyncMock()
    with (
        patch("kmd_easy_energy.coordinator.async_get_webtools_ssl_context", AsyncMock(return_value=None)),
        patch.object(coord, "_make_webtools_client", return_value=wt_client),
    ):
        with pytest.raises(KMDLoginError) as exc_info:
            await coord.async_sync_webtools()
    assert exc_info.value.__cause__ is None
    assert secret not in str(exc_info.value)

    # Verdo
    entry.data = {**entry.data, CONF_BACKEND: BACKEND_VERDO}
    vd_client = SimpleNamespace(
        async_fetch=AsyncMock(side_effect=VerdoLoginError(f"fail ?token={secret}")),
        discard_credentials=MagicMock(),
    )
    with patch.object(coord, "_make_verdo_client", return_value=vd_client):
        with pytest.raises(KMDLoginError) as exc_info:
            await coord.async_sync_verdo()
    assert exc_info.value.__cause__ is None
    assert secret not in str(exc_info.value)


def test_enrich_derived_cooling_motivation_linear_and_tiered(tmp_path: Path) -> None:
    import datetime as dt_mod
    from kmd_easy_energy.derived import enrich_derived

    today = dt_mod.date(2026, 11, 15)
    yr_s = str(today.year)

    linear_utils = [
        {
            "id": "cool-linear",
            "tariffs": [
                {
                    "year": 2026,
                    "price_dkk_per_kwh": 0.60,
                    "motivation_mode": "cooling",
                    "cooling_min_temp": 25.0,
                    "cooling_bonus_temp": 36.0,
                    "motivation_dkk_per_kwh_per_k": 0.01,
                    "motivation_bonus": True,
                }
            ],
        },
        {
            "id": "cool-tiered",
            "tariffs": [
                {
                    "year": 2026,
                    "price_dkk_per_kwh": 0.50,
                    "motivation_mode": "cooling",
                    "cooling_tiers": [
                        {"below_c": 20.0, "dkk_per_kwh": 0.05},
                        {"below_c": 30.0, "dkk_per_kwh": 0.025},
                    ],
                }
            ],
        },
    ]

    coord, _, entry, _ = make_coordinator(tmp_path, utility_id="cool-linear")
    # Penalty case: 22.0 °C < 25.0 °C -> +0.03 DKK/kWh
    state_pen = {"cooling": {"annual": {yr_s: 22.0}, "latest": 22.0}}
    enrich_derived(
        state_pen,
        entry=entry,
        backend="kmd",
        today=today,
        opt_fn=coord._opt,
        outdoor_temp_summary_fn=coord._outdoor_temp_summary,
        entity_capabilities_fn=coord._entity_capabilities_for,
        effective_capabilities_fn=coord.capabilities,
        utilities=linear_utils,
    )
    assert state_pen["motivation_status"] == "penalty"
    assert state_pen["motivation_dkk_per_kwh"] == 0.03
    assert state_pen["bonus_temp"] is None
    assert state_pen["penalty_temp"] is None

    # Bonus case: 39.0 °C > 36.0 °C -> -0.03 DKK/kWh
    state_bon = {"cooling": {"annual": {yr_s: 39.0}, "latest": 39.0}}
    enrich_derived(
        state_bon,
        entry=entry,
        backend="kmd",
        today=today,
        opt_fn=coord._opt,
        outdoor_temp_summary_fn=coord._outdoor_temp_summary,
        entity_capabilities_fn=coord._entity_capabilities_for,
        effective_capabilities_fn=coord.capabilities,
        utilities=linear_utils,
    )
    assert state_bon["motivation_status"] == "bonus"
    assert state_bon["motivation_dkk_per_kwh"] == -0.03

    # Tiered cooling case: 18.0 °C < 20.0 °C -> +0.05 DKK/kWh
    coord_t, _, entry_t, _ = make_coordinator(tmp_path, utility_id="cool-tiered")
    state_tier = {"cooling": {"annual": {yr_s: 18.0}, "latest": 18.0}}
    enrich_derived(
        state_tier,
        entry=entry_t,
        backend="kmd",
        today=today,
        opt_fn=coord_t._opt,
        outdoor_temp_summary_fn=coord_t._outdoor_temp_summary,
        entity_capabilities_fn=coord_t._entity_capabilities_for,
        effective_capabilities_fn=coord_t.capabilities,
        utilities=linear_utils,
    )
    assert state_tier["motivation_status"] == "penalty"
    assert state_tier["motivation_dkk_per_kwh"] == 0.05


@pytest.mark.asyncio
async def test_base_meta_and_sync_preserve_none_and_dynamic_thresholds(tmp_path: Path) -> None:
    import datetime as dt_mod
    from kmd_easy_energy.const import CONF_BONUS_TEMP, CONF_PENALTY_TEMP

    # 1. Unmotivated utility (envafors): _base_meta(), async_initialize_cache(),
    #    _async_finish_backend_sync(), _push_sync_ui(), and dashboard_payload()
    #    must keep bonus_temp/penalty_temp as None.
    store = FakeStore({})
    coord, _hass, entry, _ = make_coordinator(
        tmp_path,
        store=store,
        utility="Envafors / SK Forsyning",
        utility_id="envafors",
        portal_url="https://www.envafors.dk/",
    )
    coord._state_lock = None
    coord._sync_lock = None
    coord._suppressed_entry_snapshots = None
    coord._last_entry_snapshot = None
    coord._last_user_config_fp = None
    coord._consecutive_auth_failures = 0
    coord._auto_retry_unsub = None
    coord._integration_version = "1.9.3"
    coord.registered_entity_capabilities = None
    coord.started_auto_sync_signature = None
    coord.async_set_updated_data = MagicMock(side_effect=lambda d: setattr(coord, "data", d))
    coord._async_update_weather = AsyncMock()
    coord._async_import_statistics = AsyncMock()

    meta = coord._base_meta()
    assert meta["bonus_temp"] is None
    assert meta["penalty_temp"] is None

    init_state = await coord.async_initialize_cache()
    assert init_state["bonus_temp"] is None
    assert init_state["penalty_temp"] is None

    state: dict = {"annual": {"2026": 1000}, "monthly": {"2026": {"Jan": 500}}}
    await coord._async_finish_backend_sync(state, dt_mod.date(2026, 11, 15))
    assert coord.data["bonus_temp"] is None
    assert coord.data["penalty_temp"] is None

    coord._push_sync_ui("idle", "")
    assert coord.data["bonus_temp"] is None
    assert coord.data["penalty_temp"] is None

    payload = coord.dashboard_payload()
    assert payload["bonus_temp"] is None
    assert payload["penalty_temp"] is None

    # 2. Motivated / dynamic threshold in coord.data with "tariff" present:
    #    dashboard_payload() and async_initialize_cache() preserve tariff-resolved
    #    thresholds (never clobbered to None or 30/40).
    coord.data = {
        **coord.data,
        "tariff": {"utility_id": "kredslob", "bonus_temp": 29.5, "penalty_temp": 38.5},
        "bonus_temp": 29.5,
        "penalty_temp": 38.5,
    }
    dyn_payload = coord.dashboard_payload()
    assert dyn_payload["bonus_temp"] == 29.5
    assert dyn_payload["penalty_temp"] == 38.5

    dyn_store = FakeStore(
        {
            "tariff": {"utility_id": "kredslob", "bonus_temp": 29.5, "penalty_temp": 38.5},
            "bonus_temp": 29.5,
            "penalty_temp": 38.5,
        }
    )
    coord._store = dyn_store
    dyn_init = await coord.async_initialize_cache()
    assert dyn_init["bonus_temp"] == 29.5
    assert dyn_init["penalty_temp"] == 38.5

    # 3. Explicit user override in entry.options: _base_meta() reflects explicit values.
    entry.options = {CONF_BONUS_TEMP: 28.0, CONF_PENALTY_TEMP: 37.0}
    override_meta = coord._base_meta()
    assert override_meta["bonus_temp"] == 28.0
    assert override_meta["penalty_temp"] == 37.0


def test_enrich_derived_wires_energisignatur_into_abnormal_consumption(tmp_path: Path) -> None:
    import datetime as dt_mod
    from kmd_easy_energy.derived import enrich_derived

    today = dt_mod.date(2026, 12, 16)
    target = dt_mod.date(2026, 12, 15)
    coord, _, entry, _ = make_coordinator(tmp_path, utility_id="galten-varmevaerk")

    # 15 prior days following kwh = 60 - 2.5 * temp, plus an acute leak (140 kWh at 8.0 °C) on target
    hist_kwh: dict[str, float] = {}
    daily_temp: dict[str, float] = {}
    for offset in range(2, 18):
        d = today - dt_mod.timedelta(days=offset)
        t = -2.0 + (offset * 0.6)
        t_r = round(t, 1)
        daily_temp[d.isoformat()] = t_r
        hist_kwh[d.isoformat()] = round(60.0 - 2.5 * t_r, 2)
    daily_temp[target.isoformat()] = 8.0
    hist_kwh[target.isoformat()] = 140.0

    state: dict = {
        "daily_kwh_history": hist_kwh,
        "daily": {
            "month": "Dec 2026",
            "days": {"15": 140.0},
            "latest_date": target.isoformat(),
            "latest_complete": True,
        },
        "weather": {"daily_temp": daily_temp},
        "cooling": {"annual": {"2026": 27.0}, "latest": 27.0},
    }
    enrich_derived(
        state,
        entry=entry,
        backend="kmd",
        today=today,
        opt_fn=coord._opt,
        outdoor_temp_summary_fn=coord._outdoor_temp_summary,
        entity_capabilities_fn=coord._entity_capabilities_for,
        effective_capabilities_fn=coord.capabilities,
    )
    abn = state["abnormal_consumption"]
    assert abn["abnormal"] is True
    assert abn["reason"] == "signature_adjusted_high"
    assert abn["target_temp_c"] == 8.0
    assert abn["expected_kwh"] == 40.0
    assert abn["excess_kwh"] == 100.0
    assert state["cooling"]["low_limit"] == 30.0
    assert state["motivation_status"] == "penalty"
