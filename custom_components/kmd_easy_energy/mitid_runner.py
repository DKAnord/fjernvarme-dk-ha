"""MitID flow orchestration, notifications, and live challenge payload helpers."""

from __future__ import annotations

import asyncio
from functools import partial
import inspect
import logging
import re
from collections.abc import Callable
from typing import Any

from homeassistant.components import persistent_notification

from .const import (
    CONF_INCLUDE_OTP_IN_PUSH,
    CONF_UTILITY,
    CONF_UTILITY_ID,
    DEFAULT_INCLUDE_OTP_IN_PUSH,
    DOMAIN,
)
from .util import redact_secret
from .utilities_catalog import async_load_utilities, resolve_kmd_oidc_hints

_LOGGER = logging.getLogger(__name__)

_EXTRA_SECRET_PATTERNS = (
    re.compile(r"(token\$eq:)[^&\s\"']+", re.IGNORECASE),
    re.compile(r"([?&#](?:cid|contract|sessionId|wt3SessionId)=)[^&\s\"']+", re.IGNORECASE),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
)


def sanitize_error_message(raw: Any, *, max_len: int = 220) -> str:
    """Strip tokens, JWTs, Verdo filter tokens, and sensitive query params from errors."""
    text = redact_secret(str(raw or ""))
    for pattern in _EXTRA_SECRET_PATTERNS:
        if pattern.groups:
            text = pattern.sub(r"\1[REDACTED]", text)
        else:
            text = pattern.sub("[REDACTED]", text)
    return text[:max_len]


def clear_session_cookies(obj: Any) -> None:
    """Best-effort cookie-jar cleanup on a UrllibSession or MitID authenticator."""
    if obj is None:
        return
    visited: set[int] = set()
    stack: list[Any] = [obj]
    while stack:
        cur = stack.pop()
        if cur is None or id(cur) in visited:
            continue
        visited.add(id(cur))
        cj = getattr(cur, "cj", None)
        if cj is not None and callable(getattr(cj, "clear", None)):
            try:
                cj.clear()
            except Exception:  # noqa: BLE001
                pass
        for attr in ("session", "_session", "mitid_client"):
            child = getattr(cur, attr, None)
            if child is not None and id(child) not in visited:
                stack.append(child)


def mitid_notification_id(entry_id: str) -> str:
    return f"{DOMAIN}_mitid_{entry_id}"


def mitid_challenge_payload(
    *,
    entry_id: str,
    utility_id: str,
    sync_state: str,
    sync_message: str,
    otp_code: str | None,
    qr_svg: str | None,
    qr_frames: list[str] | None,
) -> dict[str, Any]:
    """Live MitID challenge for the card (contains the OTP / QR frames)."""
    frames = list(qr_frames or [])
    if not frames and qr_svg:
        frames = [qr_svg]
    return {
        "entry_id": entry_id,
        "utility_id": utility_id,
        "sync_state": sync_state,
        "sync_message": sync_message,
        "otp_code": otp_code,
        "qr_frames": frames,
    }


async def async_mitid_notification(
    hass: Any,
    entry_id: str,
    message: str,
    *,
    pn_module: Any = persistent_notification,
) -> None:
    """Show a transient persistent notification without hitting call_service/recorder."""
    try:
        pn_module.async_create(
            hass,
            message,
            title="MitID-godkendelse",
            notification_id=mitid_notification_id(entry_id),
        )
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("persistent_notification create failed: %s", err)


async def async_dismiss_mitid_notification(
    hass: Any,
    entry_id: str,
    *,
    pn_module: Any = persistent_notification,
) -> None:
    try:
        pn_module.async_dismiss(hass, mitid_notification_id(entry_id))
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("persistent_notification dismiss failed: %s", err)


async def async_notify(hass: Any, notify_svc: str, title: str, message: str) -> None:
    if not notify_svc:
        return
    svc = notify_svc.replace("notify.", "").strip()
    if not svc or not hass.services.has_service("notify", svc):
        return
    try:
        await hass.services.async_call(
            "notify",
            svc,
            {
                "title": title,
                "message": message,
                "data": {"tag": "kmd-mitid", "priority": "high", "ttl": 0},
            },
            blocking=False,
        )
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("Optional notify.%s failed: %s", svc, err)


def _start_session_accepts_oidc_hints(start_fn: Any) -> bool:
    """True when ``start_session`` accepts ``utility_code`` and ``login_type`` kwargs."""
    try:
        sig = inspect.signature(start_fn)
    except (TypeError, ValueError):
        return False
    params = sig.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return True
    return "utility_code" in params and "login_type" in params


async def async_run_mitid_flow(
    coordinator: Any,
    username: str,
    notify_svc: str,
    *,
    kmd_auth_cls: Callable[[], Any],
    verdo_auth_cls: Callable[[str], Any],
    forsyningonline_auth_cls: Callable[[str], Any] | None = None,
    sleep_fn: Callable[[float], Any] = asyncio.sleep,
) -> None:
    """Run one pure-Python MitID flow with privacy-safe push and cookie cleanup."""
    hass = coordinator.hass
    auth: Any = None
    verdo_session: Any = None
    fo_session: Any = None
    util_name = str(
        coordinator.entry.data.get(CONF_UTILITY)
        or coordinator.entry.title
        or "KMD Easy Energy"
    )
    include_otp_in_push = bool(
        coordinator._opt(CONF_INCLUDE_OTP_IN_PUSH, DEFAULT_INCLUDE_OTP_IN_PUSH)
    )
    is_fo = bool(getattr(coordinator, "is_forsyningonline", False))
    try:
        if coordinator.is_verdo:
            auth = await hass.async_add_executor_job(verdo_auth_cls, coordinator._portal_url)
            coordinator._push_sync_ui("starting", "Starter MitID-login (100% i Home Assistant)…")
            await hass.async_add_executor_job(auth.start_session, coordinator._portal_url, username)
        elif is_fo:
            if forsyningonline_auth_cls is None:
                raise RuntimeError("Forsyning Online MitID authenticator mangler")
            auth = await hass.async_add_executor_job(
                forsyningonline_auth_cls, coordinator._portal_url
            )
            coordinator._push_sync_ui("starting", "Starter MitID-login (100% i Home Assistant)…")
            await hass.async_add_executor_job(auth.start_session, coordinator._portal_url, username)
        else:
            auth = await hass.async_add_executor_job(kmd_auth_cls)
            utilities = await async_load_utilities(hass)
            utility_code, login_type = resolve_kmd_oidc_hints(
                coordinator.entry.data.get(CONF_UTILITY_ID),
                util_name,
                coordinator._portal_url,
                utilities=utilities,
            )
            coordinator._push_sync_ui("starting", "Starter MitID-login (100% i Home Assistant)…")
            if (utility_code or login_type) and _start_session_accepts_oidc_hints(
                auth.start_session
            ):
                await hass.async_add_executor_job(
                    partial(
                        auth.start_session,
                        coordinator._portal_url,
                        username,
                        utility_code=utility_code,
                        login_type=login_type,
                    )
                )
            else:
                await hass.async_add_executor_job(
                    auth.start_session, coordinator._portal_url, username
                )

        coordinator._push_sync_ui("waiting_app", "Åbn MitID-appen på din telefon og lås den op…")
        await coordinator._async_notify(
            notify_svc,
            f"🔥 {util_name}",
            "Åbn MitID-appen på din telefon og lås den op for at godkende.",
        )

        otp_notified = False
        last_otp: str | None = None
        last_qr_frames: list[str] | None = None
        deadline = asyncio.get_running_loop().time() + 120
        while asyncio.get_running_loop().time() < deadline:
            t0 = asyncio.get_running_loop().time()
            res = await hass.async_add_executor_job(auth.poll_once)
            elapsed = asyncio.get_running_loop().time() - t0
            st = res.get("status")
            if st == "otp_ready" and res.get("otp_code"):
                code = str(res["otp_code"])
                if code != last_otp:
                    last_otp = code
                    last_qr_frames = None
                    coordinator._push_sync_ui(
                        "otp_ready",
                        "Indtast 4-cifret kode i MitID-appen (se notifikation eller dashboard-kortet).",
                        otp_code=code,
                    )
                    await coordinator._async_mitid_notification(
                        f"Indtast engangskoden {code} i MitID-appen og godkend."
                    )
                if not otp_notified:
                    push_msg = (
                        f"Indtast de 4 cifre ({code}) i MitID-appen og godkend."
                        if include_otp_in_push
                        else "Godkend login i MitID-appen."
                    )
                    await coordinator._async_notify(
                        notify_svc,
                        "🔑 MitID-kode klar",
                        push_msg,
                    )
                    otp_notified = True
            elif st == "qr_ready" and (res.get("qr_frames") or res.get("qr_svg")):
                frames = [str(f) for f in (res.get("qr_frames") or [res["qr_svg"]]) if f]
                if frames != last_qr_frames:
                    first_qr = last_qr_frames is None
                    last_qr_frames = frames
                    last_otp = None
                    coordinator._push_sync_ui(
                        "qr_ready",
                        "Scan QR-koden på Fjernvarme-kortet med MitID-appen på din telefon.",
                        qr_frames=frames,
                        update_state=first_qr,
                    )
                    if first_qr:
                        await coordinator._async_mitid_notification(
                            "MitID venter på QR-scanning. QR-koden vises kun på dashboard-kortet "
                            "\"Dansk Fjernvarme: Dashboard\" (ikke på enheds-/integrationssiden) — "
                            "åbn kortet nu for at scanne den, eller tilføj det via Redigér dashboard → "
                            "Tilføj kort → Dansk Fjernvarme: Dashboard. Opsætter du på samme telefon som "
                            "MitID-appen (eller uden kortet åbent), kan du i stedet slå 4-cifrede "
                            "engangskoder til i MitID-appen."
                        )
            elif st == "verified":
                if coordinator.sync_state != "verified":
                    last_otp = None
                    last_qr_frames = None
                    coordinator._push_sync_ui("verified", "Kode/QR godkendt — bekræft i MitID-appen…")
                    await coordinator._async_mitid_notification(
                        "Kode/QR er godkendt — bekræft login i MitID-appen."
                    )
            elif st == "completed":
                break
            elif st == "error":
                raise RuntimeError(str(res.get("message") or "MitID afvist eller annulleret"))
            await sleep_fn(0.15 if elapsed < 0.2 else 0)
        else:
            raise RuntimeError("MitID timeout (120s) — prøv igen")

        coordinator._push_sync_ui(
            "fetching_data", "Godkendt — henter fjernvarmedata siden sidste synkronisering…"
        )
        await coordinator._async_dismiss_mitid_notification()
        if coordinator.is_verdo:
            verdo_session, verdo_token = await hass.async_add_executor_job(
                auth.finalize_and_get_session
            )
            try:
                await coordinator.async_sync_verdo_with_session(verdo_session, verdo_token)
            finally:
                verdo_token = ""
                clear_session_cookies(verdo_session)
                verdo_session = None
        elif is_fo:
            fo_session, fo_token, fo_meta = await hass.async_add_executor_job(
                auth.finalize_and_get_session
            )
            try:
                await coordinator.async_sync_forsyningonline_with_session(
                    fo_session, fo_token, fo_meta
                )
            finally:
                fo_token = ""
                clear_session_cookies(fo_session)
                fo_session = None
        else:
            access_token = await hass.async_add_executor_job(auth.finalize_and_exchange_token)
            try:
                await coordinator.async_sync_with_token(access_token)
            finally:
                access_token = ""
        if not (is_fo and getattr(coordinator, "last_sync_probe_only", False)):
            coordinator._push_sync_ui("idle", "")
        await coordinator._async_notify(
            notify_svc, f"✅ {util_name} opdateret", "Fjernvarmedata er hentet."
        )
    except asyncio.CancelledError:
        coordinator._push_sync_ui("idle", "")
        await coordinator._async_dismiss_mitid_notification()
        raise
    except Exception as err:  # noqa: BLE001
        detail = sanitize_error_message(err)
        _LOGGER.warning("Native MitID sync failed: %s", detail)
        coordinator._push_sync_ui("error", f"Fejl: {detail}")
        await coordinator._async_dismiss_mitid_notification()
        await coordinator._async_notify(notify_svc, f"⚠️ {util_name} sync fejlede", detail)
    finally:
        clear_session_cookies(fo_session)
        clear_session_cookies(verdo_session)
        clear_session_cookies(auth)
        fo_session = None
        verdo_session = None
        auth = None
