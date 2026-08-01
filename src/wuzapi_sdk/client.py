import asyncio
import logging
import random
from typing import Any, Callable, Dict, Literal, Optional

import httpx

from .utils import document_url_to_base64, image_url_to_base64, normalize_phone_number

logger = logging.getLogger("wuzapi_sdk")

# How long to wait for the session to come back up after auto-reconnect (seconds)
_ENSURE_SESSION_WAIT = 5.0
_ENSURE_POLL_INTERVAL = 0.5

SendFailureHook = Callable[[str, str, str, str], None]
"""Called as (kind, phone, content, reason) whenever a send fails, so the
host app can log/alert on messages that never went out."""


class WuzapiClient:
    """Client for the WuzAPI WhatsApp HTTP gateway.

    All HTTP methods return a dict with a consistent shape:
        {"code": int, "message": str, "data": Any, "success": bool}
    Never returns None — check success with ``WuzapiClient.is_success(result)``
    or ``result["success"]``.
    """

    def __init__(
        self,
        base_url: str,
        token: str,
        timeout: float = 60.0,
        connect_timeout: float = 10.0,
        send_delay_min_seconds: float = 1.0,
        send_delay_max_seconds: float = 3.0,
        on_send_failure: Optional[SendFailureHook] = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.token = token
        # Fail fast on connect (retries can still kick in); reads stay generous
        self.timeout = httpx.Timeout(timeout, connect=connect_timeout)
        self.send_delay_min_seconds = send_delay_min_seconds
        self.send_delay_max_seconds = send_delay_max_seconds
        self.on_send_failure = on_send_failure

    # ─── Helpers ───────────────────────────────────────────────────────

    @staticmethod
    def is_success(result: Optional[Dict[str, Any]]) -> bool:
        return bool(result) and result.get("success") is True

    @staticmethod
    def cleaned_phone_number(phone_number: str) -> str:
        return normalize_phone_number(phone_number)

    async def session_state(self) -> Dict[str, bool]:
        """WhatsApp session status: connected (socket to WA) & logged_in (credentials)."""
        result = await self.check_status()
        data = (result.get("data") or {}) if self.is_success(result) else {}
        # Older Wuzapi uses lowercase keys, newer uses PascalCase — support both
        return {
            "connected": bool(data.get("connected") or data.get("Connected")),
            "logged_in": bool(data.get("loggedIn") or data.get("LoggedIn")),
        }

    async def ensure_session(self) -> bool:
        """Make sure the WhatsApp session is connected & logged in before sending.

        Wuzapi persists login credentials in its own DB, but after a restart
        or disconnect the session doesn't automatically reconnect. Calling
        this before a send recovers the socket without requiring a QR scan.
        """
        state = await self.session_state()
        if state["connected"] and state["logged_in"]:
            return True

        if state["connected"] and not state["logged_in"]:
            # Connected but not logged in → genuinely needs a QR scan, can't self-heal
            logger.warning("Wuzapi: session connected but not logged in — QR scan required")
            return False

        logger.info("Wuzapi: session not connected, attempting auto-reconnect...")
        result = await self.connect()
        message = (result.get("message") or "").lower()
        if not self.is_success(result) and "already" not in message:
            logger.error("Wuzapi auto-reconnect failed: %s", result.get("message"))
            return False

        deadline = asyncio.get_event_loop().time() + _ENSURE_SESSION_WAIT
        while asyncio.get_event_loop().time() < deadline:
            state = await self.session_state()
            if state["connected"] and state["logged_in"]:
                logger.info("Wuzapi: session recovered (auto-reconnect succeeded)")
                return True
            await asyncio.sleep(_ENSURE_POLL_INTERVAL)

        logger.error(
            "Wuzapi: auto-reconnect timed out (connected=%s, logged_in=%s)",
            state["connected"],
            state["logged_in"],
        )
        return False

    async def _throttle_send(self) -> None:
        """Random delay before each send so the sending pattern doesn't look
        bot-like to Meta (risk of the WA account getting blocked)."""
        delay = random.uniform(self.send_delay_min_seconds, self.send_delay_max_seconds)
        logger.debug("Wuzapi throttle: waiting %.1fs before send", delay)
        await asyncio.sleep(delay)

    def _log_failed_send(self, kind: str, phone: str, content: str, reason: str) -> None:
        logger.error(
            "Wuzapi send failed | kind=%s | phone=%s | reason=%s | content=%.500s",
            kind,
            phone,
            reason,
            content,
        )
        if self.on_send_failure is not None:
            self.on_send_failure(kind, phone, content, reason)

    def _session_error(self) -> Dict[str, Any]:
        return {
            "code": 503,
            "message": "WhatsApp session is not connected or not logged in",
            "data": None,
            "success": False,
        }

    # ─── Messaging ─────────────────────────────────────────────────────

    async def send_message(self, phone: str, message: str) -> Dict[str, Any]:
        cleaned = self.cleaned_phone_number(phone)
        if not await self.ensure_session():
            logger.error("Wuzapi send_message FAILED to %s: session not ready", cleaned)
            self._log_failed_send("text", cleaned, message, "WhatsApp session not connected/logged in")
            return self._session_error()

        await self._throttle_send()
        await self.set_typing(cleaned)
        await asyncio.sleep(1)

        payload = {"Phone": cleaned, "Body": message}
        logger.info("Wuzapi send_message → %s | message: %.50s...", cleaned, message)
        result = await self._core("chat/send/text", payload)
        if self.is_success(result):
            logger.info("Wuzapi send_message SUCCESS to %s", cleaned)
        else:
            logger.error("Wuzapi send_message FAILED to %s: %s", cleaned, result.get("message"))
            self._log_failed_send("text", cleaned, message, result.get("message") or "unknown error")
        return result

    async def send_image_url(
        self, receiver: str, image_url: str, caption: Optional[str] = None
    ) -> Dict[str, Any]:
        cleaned = self.cleaned_phone_number(receiver)
        if not await self.ensure_session():
            logger.error("Wuzapi send_image_url FAILED to %s: session not ready", cleaned)
            self._log_failed_send(
                "image", cleaned, f"url={image_url} caption={caption or ''}",
                "WhatsApp session not connected/logged in",
            )
            return self._session_error()
        await self._throttle_send()
        image = await image_url_to_base64(image_url)
        payload = {"Phone": cleaned, "Image": image, "Caption": caption or ""}
        result = await self._core("chat/send/image", payload)
        if not self.is_success(result):
            self._log_failed_send(
                "image", cleaned, f"url={image_url} caption={caption or ''}",
                result.get("message") or "unknown error",
            )
        return result

    async def send_document_url(
        self, receiver: str, document_url: str, filename: Optional[str] = None
    ) -> Dict[str, Any]:
        cleaned = self.cleaned_phone_number(receiver)
        if not await self.ensure_session():
            logger.error("Wuzapi send_document_url FAILED to %s: session not ready", cleaned)
            self._log_failed_send(
                "document", cleaned, f"url={document_url} filename={filename or ''}",
                "WhatsApp session not connected/logged in",
            )
            return self._session_error()
        await self._throttle_send()
        document, derived_filename = await document_url_to_base64(document_url)
        payload = {
            "Phone": cleaned,
            "Document": document,
            "FileName": filename or derived_filename,
        }
        result = await self._core("chat/send/document", payload)
        if not self.is_success(result):
            self._log_failed_send(
                "document", cleaned, f"url={document_url} filename={filename or derived_filename}",
                result.get("message") or "unknown error",
            )
        return result

    async def set_typing(self, phone: str) -> None:
        """Best-effort — a presence failure should never fail the send."""
        cleaned_phone = self.cleaned_phone_number(phone)
        result = await self._core("chat/presence", {"Phone": cleaned_phone, "State": "composing"})
        if not self.is_success(result):
            logger.debug("Wuzapi set_typing failed (ignored): %s", result.get("message"))

    async def check_number(self, phone: str) -> Dict[str, Any]:
        if not await self.ensure_session():
            return self._session_error()
        payload = {"Phone": [self.cleaned_phone_number(phone)]}
        return await self._core("user/check", json_data=payload, method="POST")

    # ─── Session management (raw — smarter logic lives in WuzapiService) ─

    async def check_status(self) -> Dict[str, Any]:
        return await self._core("session/status", method="GET")

    async def connect(self) -> Dict[str, Any]:
        payload = {"Subscribe": ["Message", "ReadReceipt"], "Immediate": True}
        return await self._core("session/connect", json_data=payload)

    async def disconnect(self) -> Dict[str, Any]:
        return await self._core("session/disconnect")

    async def logout(self) -> Dict[str, Any]:
        return await self._core("session/logout")

    async def show_qrcode(self) -> Dict[str, Any]:
        return await self._core("session/qr", method="GET")

    # ─── Core HTTP ─────────────────────────────────────────────────────

    async def _core(
        self,
        tail_url: str,
        json_data: Optional[Dict[str, Any]] = None,
        method: Literal["GET", "POST"] = "POST",
        retries: int = 2,
    ) -> Dict[str, Any]:
        url = f"{self.base_url}/{tail_url}"
        headers = {"token": self.token, "Content-Type": "application/json"}
        last_error: Dict[str, Any] = {
            "code": 503,
            "message": "Wuzapi unreachable",
            "data": None,
            "success": False,
        }

        for attempt in range(retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    if method == "GET":
                        response = await client.get(url=url, headers=headers)
                    else:
                        response = await client.post(url=url, headers=headers, json=json_data)

                response.raise_for_status()
                response_json = response.json()
                logger.info("Wuzapi [%s] %s → 200", method, url)
                return {
                    "code": response.status_code,
                    "message": "Success",
                    "data": response_json.get("data"),
                    "success": True,
                }

            except httpx.HTTPStatusError as e:
                # Server responded — don't retry, return the error as-is
                error_body = {}
                try:
                    error_body = e.response.json()
                except Exception:
                    pass
                error_message = error_body.get("error", str(e))
                if not isinstance(error_message, str):
                    error_message = str(error_message)
                logger.error(
                    "Wuzapi HTTP error [%s] %s %s: %s",
                    method, url, e.response.status_code, error_message,
                )
                return {
                    "code": e.response.status_code,
                    "message": error_message,
                    "data": None,
                    "success": False,
                }

            except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                # Request never reached the server → safe to retry (no double-send)
                logger.warning(
                    "Wuzapi connect error [%s] %s (attempt %d/%d): %s",
                    method, url, attempt + 1, retries + 1, e,
                )
                last_error = {
                    "code": 503,
                    "message": f"Could not connect to Wuzapi: {e}",
                    "data": None,
                    "success": False,
                }

            except httpx.TimeoutException:
                logger.error("Wuzapi timeout [%s] %s", method, url)
                last_error = {
                    "code": 504,
                    "message": "Wuzapi timeout",
                    "data": None,
                    "success": False,
                }
                # Read timeout: request may already have been processed by the
                # server — only safe to retry for GET (avoid double-sending messages)
                if method != "GET":
                    return last_error

            except httpx.RequestError as e:
                logger.error(
                    "Wuzapi request error [%s] %s: %s (base_url=%s, token=%s...)",
                    method, url, e, self.base_url, self.token[:8] if self.token else "(empty)",
                )
                last_error = {
                    "code": 503,
                    "message": f"Request error to Wuzapi: {e}",
                    "data": None,
                    "success": False,
                }
                if method != "GET":
                    return last_error

            except ValueError as e:
                logger.error("Wuzapi JSON decode error [%s] %s: %s", method, url, e)
                return {
                    "code": 502,
                    "message": "Wuzapi response was not valid JSON",
                    "data": None,
                    "success": False,
                }

            except Exception as e:
                logger.error("Wuzapi unexpected error [%s] %s: %s", method, url, e, exc_info=True)
                return {
                    "code": 500,
                    "message": f"Unexpected error: {e}",
                    "data": None,
                    "success": False,
                }

            if attempt < retries:
                await asyncio.sleep(0.5 * (attempt + 1))

        return last_error
