import base64
import hashlib
import hmac
import json
import logging
import threading
import time
from typing import Any

import qrcode

from .CustomSRP import CustomSRP, bytes_to_hex

_LOGGER = logging.getLogger(__name__)

_TRANSIENT_POLL_STATUSES = frozenset({429, 500, 502, 503, 504})
_EXPIRED_POLL_STATUSES = frozenset({401, 404, 410})
_CANCELLED_APP_STATUSES = frozenset({"REJECTED", "CANCELLED", "CANCELED", "ABORTED"})
_EXPIRED_APP_STATUSES = frozenset({"EXPIRED", "SESSION_EXPIRED", "NOT_FOUND"})


def _b64decode_padded(value: str) -> bytes:
    """Decode base64 safely with standard RFC 4648 ``=`` padding if unpadded."""
    cleaned = str(value or "").strip()
    rem = len(cleaned) % 4
    if rem:
        cleaned += "=" * (4 - rem)
    return base64.b64decode(cleaned)


def _safe_json(resp: Any) -> dict[str, Any]:
    """Parse JSON dict from a response object without raising raw payloads."""
    try:
        data = resp.json()
    except Exception:  # noqa: BLE001
        return {}
    return data if isinstance(data, dict) else {}


class BrowserClient:
    def __init__(
        self,
        client_hash: str,
        authentication_session_id: str,
        requests_session: Any = None,
    ):
        if requests_session is None:
            raise ValueError("requests_session is required")
        self.qr_display_thread_lock = threading.Lock()
        self.session = requests_session
        self._poll_max_retries = 2
        self._poll_retry_delay = 0.35
        self._last_qr_key: tuple[str, Any] | None = None

        self.client_hash = client_hash
        self.authentication_session_id = authentication_session_id
        self.combination_ids = {}  # human authenticator name -> combinationId offered by MitID

        r = self.session.get(
            f"https://www.mitid.dk/mitid-core-client-backend/v1/authentication-sessions/{authentication_session_id}"
        )
        if r.status_code != 200:
            _LOGGER.error(
                "Failed to get MitID authentication session, status code %s",
                r.status_code,
            )
            raise RuntimeError(f"Failed to get MitID authentication session (HTTP {r.status_code})")

        data = _safe_json(r)
        try:
            # This is all needed for flowValueProofs later on
            self.broker_security_context = data["brokerSecurityContext"]
            self.service_provider_name = data["serviceProviderName"]
            self.reference_text_header = data["referenceTextHeader"]
            self.reference_text_body = data["referenceTextBody"]
        except KeyError as err:
            raise RuntimeError("Unexpected MitID authentication session payload") from err

        self.status_message = (
            f"Beginning login session for {self.service_provider_name}"
        )
        _LOGGER.info("Beginning login session for %s", self.service_provider_name)
        _LOGGER.debug("%s", self.reference_text_header)
        _LOGGER.debug("%s", self.reference_text_body)

    def __set_qr_codes(self, qr1, qr2):
        with self.qr_display_thread_lock:
            self.qr1 = qr1
            self.qr2 = qr2

    def __get_qr_codes(self):
        with self.qr_display_thread_lock:
            return self.qr1, self.qr2

    def get_current_qr_codes(self):
        """Get current QR codes for external display (e.g., Home Assistant GUI)."""
        try:
            return self.__get_qr_codes()
        except AttributeError:
            return None

    def get_current_qr_key(self) -> tuple[str, Any] | None:
        """Return ``(channelBindingValue, updateCount)`` for the current QR frame pair."""
        return getattr(self, "_last_qr_key", None)

    def start_app_authentication(self):
        """Start APP authentication and return poll information."""
        self.__select_authenticator("APP")

        r = self.session.post(
            f"https://www.mitid.dk/mitid-code-app-auth/v1/authenticator-sessions/web/{self.current_authenticator_session_id}/init-auth",
            json={},
        )
        if r.status_code != 200:
            raise RuntimeError(f"Failed to request app login, status code {r.status_code}")

        data = _safe_json(r)
        if data.get("errorCode") == "auth.codeapp.authentication.parallel_sessions_detected":
            raise RuntimeError("Parallel app sessions detected")

        poll_url = data.get("pollUrl")
        ticket = data.get("ticket")
        if not poll_url or not ticket:
            raise RuntimeError("Unexpected MitID init-auth response (missing pollUrl/ticket)")

        self.poll_url = poll_url
        self.ticket = ticket
        self.auth_status = "waiting"
        self.status_message = "Waiting for MitID app"
        self.otp_code = None
        self._last_qr_key = None
        return {"poll_url": self.poll_url, "ticket": self.ticket}

    def poll_app_authentication_status(self):
        """Poll once for APP authentication status with transient retries.

        Returns a status dict; error responses include a structured ``reason``
        in ``{"user_cancelled", "session_expired", "transient_http", "protocol_changed"}``.
        """
        if not hasattr(self, "poll_url"):
            raise RuntimeError(
                "Authentication not started - call start_app_authentication() first"
            )

        max_retries = max(0, int(getattr(self, "_poll_max_retries", 2)))
        retry_delay = max(0.0, float(getattr(self, "_poll_retry_delay", 0.35)))
        r = None
        for attempt in range(max_retries + 1):
            r = self.session.post(self.poll_url, json={"ticket": self.ticket})
            if r.status_code == 200:
                break
            if r.status_code in _TRANSIENT_POLL_STATUSES and attempt < max_retries:
                _LOGGER.debug(
                    "MitID poll transient HTTP %s (attempt %d/%d); retrying",
                    r.status_code,
                    attempt + 1,
                    max_retries + 1,
                )
                if retry_delay > 0:
                    time.sleep(retry_delay * (attempt + 1))
                continue
            if r.status_code in _TRANSIENT_POLL_STATUSES:
                return {
                    "status": "error",
                    "reason": "transient_http",
                    "message": f"Poll request failed temporarily (HTTP {r.status_code})",
                }
            if r.status_code in _EXPIRED_POLL_STATUSES:
                return {
                    "status": "error",
                    "reason": "session_expired",
                    "message": f"MitID session expired (HTTP {r.status_code})",
                }
            return {
                "status": "error",
                "reason": "protocol_changed",
                "message": f"Poll request failed (HTTP {r.status_code})",
            }

        data = _safe_json(r)
        if not data:
            return {
                "status": "error",
                "reason": "protocol_changed",
                "message": "Invalid MitID poll response",
            }
        status = data.get("status")

        if status == "timeout":
            return {"status": "waiting", "message": "Waiting for response..."}

        if status == "channel_validation_otp":
            otp = data.get("channelBindingValue")
            if not otp:
                return {
                    "status": "error",
                    "reason": "protocol_changed",
                    "message": "Missing OTP value in MitID response",
                }
            self.otp_code = otp
            self.status_message = f"Use OTP code: {self.otp_code}"
            return {
                "status": "otp_ready",
                "message": self.status_message,
                "otp_code": self.otp_code,
            }

        if status == "channel_validation_tqr":
            channel_binding = data.get("channelBindingValue")
            update_count = data.get("updateCount")
            if not channel_binding or update_count is None:
                return {
                    "status": "error",
                    "reason": "protocol_changed",
                    "message": "Missing QR binding data in MitID response",
                }
            qr_key = (str(channel_binding), update_count)
            if getattr(self, "_last_qr_key", None) != qr_key or self.get_current_qr_codes() is None:
                half = len(channel_binding) // 2
                qr_data_1 = {
                    "v": 1,
                    "p": 1,
                    "t": 2,
                    "h": channel_binding[:half],
                    "uc": update_count,
                }
                qr1 = qrcode.QRCode(border=4)
                qr1.add_data(json.dumps(qr_data_1, separators=(",", ":")))
                qr1.make()

                qr_data_2 = {
                    "v": 1,
                    "p": 2,
                    "t": 2,
                    "h": channel_binding[half:],
                    "uc": update_count,
                }
                qr2 = qrcode.QRCode(border=4)
                qr2.add_data(json.dumps(qr_data_2, separators=(",", ":")))
                qr2.make()

                self.__set_qr_codes(qr1, qr2)
                self._last_qr_key = qr_key
            self.status_message = "Scan QR code with MitID app"
            return {"status": "qr_ready", "message": self.status_message}

        if status == "channel_verified":
            self.status_message = "QR verified, waiting for approval"
            return {"status": "verified", "message": self.status_message}

        if status == "OK" and data.get("confirmation") is True:
            payload = data.get("payload")
            if (
                not isinstance(payload, dict)
                or not payload.get("response")
                or not payload.get("responseSignature")
            ):
                return {
                    "status": "error",
                    "reason": "protocol_changed",
                    "message": "Missing payload in completed MitID response",
                }
            self.auth_response = payload["response"]
            self.auth_response_signature = payload["responseSignature"]
            return {"status": "completed", "message": "Authentication successful"}

        status_up = str(status or "").upper()
        if status_up in _CANCELLED_APP_STATUSES or (
            status == "OK" and data.get("confirmation") is False
        ):
            return {
                "status": "error",
                "reason": "user_cancelled",
                "message": "Authentication was rejected or cancelled",
            }
        if status_up in _EXPIRED_APP_STATUSES:
            return {
                "status": "error",
                "reason": "session_expired",
                "message": "MitID session expired",
            }

        return {
            "status": "error",
            "reason": "protocol_changed",
            "message": "Authentication was not accepted",
        }

    def complete_app_authentication(self):
        """Complete APP authentication after polling succeeds. Returns finalization session ID."""
        if not hasattr(self, "auth_response"):
            raise RuntimeError(
                "Authentication not completed - poll until status is 'completed'"
            )
        response = self.auth_response
        response_signature = self.auth_response_signature

        timer_1 = time.time()
        SRP = CustomSRP()
        A = SRP.SRPStage1()
        timer_1 = time.time() - timer_1

        r = self.session.post(
            f"https://www.mitid.dk/mitid-code-app-auth/v1/authenticator-sessions/web/{self.current_authenticator_session_id}/init",
            json={"randomA": {"value": A}},
        )
        if r.status_code != 200:
            raise RuntimeError(f"Failed to init app protocol, status code {r.status_code}")

        timer_2 = time.time()
        init_data = _safe_json(r)
        try:
            srpSalt = init_data["srpSalt"]["value"]
            randomB = init_data["randomB"]["value"]
        except (KeyError, TypeError) as err:
            raise RuntimeError("Unexpected MitID SRP init payload") from err

        m = hashlib.sha256()
        m.update(
            _b64decode_padded(response)
            + self.current_authenticator_session_flow_key.encode("utf8")
        )
        password = m.hexdigest()

        m1 = SRP.SRPStage3(
            srpSalt, randomB, password, self.current_authenticator_session_id
        )

        unhashed_flow_value_proof = self.__create_flow_value_proof()
        m = hashlib.sha256()
        unhashed_flow_value_proof_key = "flowValues" + bytes_to_hex(SRP.K_bits)
        m.update(unhashed_flow_value_proof_key.encode("utf8"))
        flow_value_proof_key = m.digest()

        flow_value_proof = hmac.new(
            flow_value_proof_key, unhashed_flow_value_proof, hashlib.sha256
        ).hexdigest()
        timer_2 = time.time() - timer_2

        r = self.session.post(
            f"https://www.mitid.dk/mitid-code-app-auth/v1/authenticator-sessions/web/{self.current_authenticator_session_id}/prove",
            json={"m1": {"value": m1}, "flowValueProof": {"value": flow_value_proof}},
        )
        if r.status_code != 200:
            raise RuntimeError(
                f"Failed to submit app response proof, status code {r.status_code}"
            )

        timer_3 = time.time()
        prove_data = _safe_json(r)
        try:
            m2 = prove_data["m2"]["value"]
        except (KeyError, TypeError) as err:
            raise RuntimeError("Unexpected MitID SRP prove payload") from err
        if not SRP.SRPStage5(m2):
            raise RuntimeError("m2 could not be validated during proving of app response")
        auth_enc = base64.b64encode(
            SRP.AuthEnc(_b64decode_padded(response_signature))
        ).decode("ascii")
        timer_3 = time.time() - timer_3

        front_end_processing_time = int((timer_1 + timer_2 + timer_3) * 1000)

        r = self.session.post(
            f"https://www.mitid.dk/mitid-code-app-auth/v1/authenticator-sessions/web/{self.current_authenticator_session_id}/verify",
            json={
                "encAuth": auth_enc,
                "frontEndProcessingTime": front_end_processing_time,
            },
        )
        if r.status_code != 204:
            raise RuntimeError(
                f"Failed to verify app response signature, status code {r.status_code}"
            )

        r = self.session.post(
            f"https://www.mitid.dk/mitid-core-client-backend/v2/authentication-sessions/{self.authentication_session_id}/next",
            json={"combinationId": ""},
        )
        if r.status_code != 200:
            raise RuntimeError(f"Failed to prove app login, status code {r.status_code}")

        r_json = _safe_json(r)
        if r_json.get("errors"):
            raise RuntimeError("Could not prove the app login. Please try again.")
        next_sid = r_json.get("nextSessionId")
        if not next_sid:
            raise RuntimeError("Unexpected MitID finalization payload (missing nextSessionId)")

        self.finalization_authentication_session_id = next_sid
        self.status_message = "App login was accepted, finalizing authentication"
        _LOGGER.info(
            "App login was accepted, you can now finalize authentication and receive your authorization code"
        )
        return self.finalization_authentication_session_id

    def __convert_human_authenticator_name_to_combination_id(self, authenticator_name):
        match authenticator_name:
            case "APP":
                return "S3"
            case "TOKEN":
                return "S1"
            case _:
                raise ValueError(f"No such authenticator name ({authenticator_name})")

    def __convert_combination_id_to_human_authenticator_name(self, combination_id):
        match combination_id:
            case "S4":  # App + MitID chip
                return "APP"
            case "S3":
                return "APP"
            case "L2":
                return "APP"
            case "S1":
                return "TOKEN"
            case _:
                raise ValueError(f"No such combination ID ({combination_id})")

    def identify_as_user_and_get_available_authenticators(self, user_id):
        self.user_id = user_id
        r = self.session.put(
            f"https://www.mitid.dk/mitid-core-client-backend/v1/authentication-sessions/{self.authentication_session_id}",
            json={"identityClaim": user_id},
        )

        if r.status_code != 200:
            _LOGGER.error(
                "Received status code (%s) while attempting to identify MitID user",
                r.status_code,
            )
            err_body = _safe_json(r)
            err_code = str(err_body.get("errorCode") or "")
            if r.status_code == 400 and err_code == "control.identity_not_found":
                _LOGGER.error("MitID user does not exist.")
                raise RuntimeError("MitID error: control.identity_not_found")

            if r.status_code == 400 and err_code == "control.authentication_session_not_found":
                _LOGGER.error("Authentication session not found")
                raise RuntimeError("MitID error: control.authentication_session_not_found")

            raise RuntimeError(
                f"MitID identify failed (HTTP {r.status_code}"
                + (f": {err_code[:64]})" if err_code else ")")
            )

        r = self.session.post(
            f"https://www.mitid.dk/mitid-core-client-backend/v2/authentication-sessions/{self.authentication_session_id}/next",
            json={"combinationId": ""},
        )

        if r.status_code != 200:
            _LOGGER.error(
                "Received status code (%s) while attempting to get authenticators for MitID user",
                r.status_code,
            )
            raise RuntimeError(f"MitID authenticator lookup failed (HTTP {r.status_code})")

        data = _safe_json(r)
        errors = data.get("errors")
        if (
            isinstance(errors, list)
            and errors
            and isinstance(errors[0], dict)
            and errors[0].get("errorCode") == "control.authenticator_cannot_be_started"
        ):
            error_text = (
                ((errors[0].get("userMessage") or {}).get("text") or {}).get("text")
                or "control.authenticator_cannot_be_started"
            )
            _LOGGER.error(
                "Could not get authenticators, got the following error text: %s",
                error_text,
            )
            raise RuntimeError(str(error_text))

        next_auth = data.get("nextAuthenticator") or {}
        try:
            self.current_authenticator_type = next_auth["authenticatorType"]
            self.current_authenticator_session_flow_key = next_auth[
                "authenticatorSessionFlowKey"
            ]
            self.current_authenticator_eafe_hash = next_auth["eafeHash"]
            self.current_authenticator_session_id = next_auth["authenticatorSessionId"]
        except KeyError as err:
            raise RuntimeError("Unexpected MitID nextAuthenticator payload") from err

        available_combinations = data.get("combinations") or []
        available_authenticators = {}
        for available_combination in available_combinations:
            try:
                human_name = self.__convert_combination_id_to_human_authenticator_name(
                    available_combination["id"]
                )
            except Exception:
                _LOGGER.debug(
                    "Ignoring unrecognized MitID combination ID: %s",
                    available_combination.get("id"),
                )
                continue
            items = available_combination.get("combinationItems") or []
            if items and isinstance(items[0], dict) and "name" in items[0]:
                available_authenticators[human_name] = items[0]["name"]

        self.__record_combination_ids(available_combinations)

        return available_authenticators

    def __record_combination_ids(self, combinations):
        offered = {}
        for combination in combinations:
            try:
                name = self.__convert_combination_id_to_human_authenticator_name(
                    combination["id"]
                )
            except Exception:
                continue
            offered.setdefault(name, []).append(combination["id"])

        self.combination_ids = {}
        for name, ids in offered.items():
            try:
                preferred = self.__convert_human_authenticator_name_to_combination_id(
                    name
                )
            except Exception:
                preferred = None
            self.combination_ids[name] = preferred if preferred in ids else ids[0]

    def __create_flow_value_proof(self):
        hashed_broker_security_context = hashlib.sha256(
            self.broker_security_context.encode("utf8")
        ).hexdigest()
        base64_reference_text_header = base64.b64encode(
            (self.reference_text_header.encode("utf8"))
        ).decode("ascii")
        base64_reference_text_body = base64.b64encode(
            (self.reference_text_body.encode("utf8"))
        ).decode("ascii")
        base64_service_provider_name = base64.b64encode(
            (self.service_provider_name.encode("utf8"))
        ).decode("ascii")
        return f"{self.current_authenticator_session_id},{self.current_authenticator_session_flow_key},{self.client_hash},{self.current_authenticator_eafe_hash},{hashed_broker_security_context},{base64_reference_text_header},{base64_reference_text_body},{base64_service_provider_name}".encode(
            "utf-8"
        )

    def __combination_id_for(self, authenticator_type):
        # Raises if authenticator_type isn't a name we know about at all.
        static_id = self.__convert_human_authenticator_name_to_combination_id(
            authenticator_type
        )

        if not self.combination_ids:
            return static_id  # selecting without a prior identify call

        combination_id = self.combination_ids.get(authenticator_type)
        if combination_id is None:
            offered = ", ".join(sorted(self.combination_ids)) or "none"
            raise RuntimeError(
                f"{authenticator_type} authentication is not available for this MitID user "
                f"(available: {offered})"
            )
        return combination_id

    def __select_authenticator(self, authenticator_type: str):
        if authenticator_type == self.current_authenticator_type:
            return

        combination_id = self.__combination_id_for(authenticator_type)

        r = self.session.post(
            f"https://www.mitid.dk/mitid-core-client-backend/v2/authentication-sessions/{self.authentication_session_id}/next",
            json={"combinationId": combination_id},
        )

        if r.status_code != 200:
            _LOGGER.error(
                "Received status code (%s) while attempting to get authenticators for MitID user",
                r.status_code,
            )
            raise RuntimeError(f"MitID authenticator selection failed (HTTP {r.status_code})")

        data = _safe_json(r)
        errors = data.get("errors")
        if (
            isinstance(errors, list)
            and errors
            and isinstance(errors[0], dict)
            and errors[0].get("errorCode") == "control.authenticator_cannot_be_started"
        ):
            error_text = (
                ((errors[0].get("userMessage") or {}).get("text") or {}).get("text")
                or "control.authenticator_cannot_be_started"
            )
            _LOGGER.error(
                "Could not get authenticators, got the following error text: %s",
                error_text,
            )
            raise RuntimeError(str(error_text))

        next_auth = data.get("nextAuthenticator") or {}
        try:
            self.current_authenticator_type = next_auth["authenticatorType"]
            self.current_authenticator_session_flow_key = next_auth[
                "authenticatorSessionFlowKey"
            ]
            self.current_authenticator_eafe_hash = next_auth["eafeHash"]
            self.current_authenticator_session_id = next_auth["authenticatorSessionId"]
        except KeyError as err:
            raise RuntimeError("Unexpected MitID nextAuthenticator payload") from err

        if self.current_authenticator_type != authenticator_type:
            raise RuntimeError(
                f"Was not able to choose the desired authenticator ({authenticator_type}), instead we received ({self.current_authenticator_type})"
            )

    def finalize_authentication_and_get_authorization_code(self):
        if not getattr(self, "finalization_authentication_session_id", None):
            raise RuntimeError(
                "No finalization session ID set, make sure you have completed an authentication flow."
            )

        r = self.session.put(
            f"https://www.mitid.dk/mitid-core-client-backend/v1/authentication-sessions/{self.finalization_authentication_session_id}/finalization"
        )
        if r.status_code != 200:
            _LOGGER.error(
                "Failed to retrieve authorization code, status code %s",
                r.status_code,
            )
            raise RuntimeError(f"Failed to retrieve authorization code (HTTP {r.status_code})")

        data = _safe_json(r)
        auth_code = data.get("authorizationCode")
        if not auth_code:
            raise RuntimeError("MitID finalization response missing authorizationCode")
        return auth_code
