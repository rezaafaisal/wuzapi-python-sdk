import asyncio
import logging
from typing import Any, Dict, Optional

from .client import WuzapiClient

logger = logging.getLogger("wuzapi_sdk")

# How long to wait for status to change after connect (seconds)
_CONNECT_WAIT = 5.0
_POLL_INTERVAL = 0.5


class WuzapiService:
    """Wraps WuzapiClient with idempotent session management.

    Problems handled at this layer (previously a common source of
    inconsistent connect/QR flows):
    - `connect` when already connected → Wuzapi replies "already connected";
      treated as success here.
    - Frontend showing a QR code even though credentials are still logged in
      (only the socket dropped) → `show_qrcode` now refuses to hand out a QR
      if already logged in, and auto-connects first if the socket is down.
    - `logout` needs the Wuzapi session to be connected → connects first if needed.
    """

    def __init__(self, client: WuzapiClient):
        self.client = client

    # ─── Messaging (passthrough) ───────────────────────────────────────

    async def send_message(self, phone: str, message: str):
        return await self.client.send_message(phone=phone, message=message)

    async def send_document_url(
        self, phone: str, document_url: str, filename: Optional[str] = None
    ):
        return await self.client.send_document_url(
            receiver=phone, document_url=document_url, filename=filename
        )

    async def send_image_url(self, phone: str, image_url: str, caption: str = ""):
        return await self.client.send_image_url(
            receiver=phone, image_url=image_url, caption=caption
        )

    async def set_typing(self, phone: str):
        await self.client.set_typing(phone=phone)

    async def check_number(self, phone: str):
        return await self.client.check_number(phone=phone)

    # ─── Session management ────────────────────────────────────────────

    async def get_session_state(self) -> Dict[str, bool]:
        return await self.client.session_state()

    async def check_status(self) -> Dict[str, Any]:
        """Full status + a consistent set of flags for the frontend to rely on."""
        result = await self.client.check_status()
        if WuzapiClient.is_success(result):
            data = result.get("data") or {}
            connected = bool(data.get("connected") or data.get("Connected"))
            logged_in = bool(data.get("loggedIn") or data.get("LoggedIn"))
            result["data"] = {
                **(data if isinstance(data, dict) else {}),
                "connected": connected,
                "logged_in": logged_in,
                "qr_required": not logged_in,
            }
        return result

    async def connect(self) -> Dict[str, Any]:
        """Connect the WhatsApp session — idempotent & doesn't ask for a QR unless needed."""
        state = await self.client.session_state()
        if state["connected"] and state["logged_in"]:
            return self._session_result(state, "WhatsApp already connected and logged in", qr_required=False)

        result = await self.client.connect()
        message = (result.get("message") or "").lower()
        if not WuzapiClient.is_success(result) and "already" not in message:
            return result

        # Wait for status to stabilize — connect is async on the Wuzapi side
        deadline = asyncio.get_event_loop().time() + _CONNECT_WAIT
        while asyncio.get_event_loop().time() < deadline:
            state = await self.client.session_state()
            if state["connected"]:
                break
            await asyncio.sleep(_POLL_INTERVAL)

        if not state["connected"]:
            return {
                "code": 503,
                "message": "Failed to connect the WhatsApp session — try again",
                "data": {**state, "qr_required": not state["logged_in"]},
                "success": False,
            }

        if state["logged_in"]:
            return self._session_result(state, "WhatsApp connected and logged in", qr_required=False)
        return self._session_result(
            state, "WhatsApp connected — please scan the QR code to log in", qr_required=True
        )

    async def disconnect(self) -> Dict[str, Any]:
        """Drop the socket (login credentials stay saved, no QR needed on reconnect)."""
        state = await self.client.session_state()
        if not state["connected"]:
            return self._session_result(
                state, "WhatsApp session already disconnected", qr_required=not state["logged_in"]
            )
        result = await self.client.disconnect()
        message = (result.get("message") or "").lower()
        if not WuzapiClient.is_success(result) and "not connected" in message:
            result = self._session_result(
                {"connected": False, "logged_in": state["logged_in"]},
                "WhatsApp session already disconnected",
                qr_required=not state["logged_in"],
            )
        return result

    async def logout(self) -> Dict[str, Any]:
        """Full logout — clears credentials; a QR scan will be required afterwards."""
        state = await self.client.session_state()
        if not state["logged_in"]:
            return self._session_result(state, "WhatsApp session already logged out", qr_required=True)
        if not state["connected"]:
            # Wuzapi needs a connected session to process logout
            await self.client.connect()
            await asyncio.sleep(1)
        return await self.client.logout()

    async def show_qrcode(self) -> Dict[str, Any]:
        """Fetch the login QR — only if genuinely not logged in yet."""
        state = await self.client.session_state()
        if state["logged_in"]:
            return self._session_result(
                state, "WhatsApp already logged in — no QR scan needed", qr_required=False
            )

        if not state["connected"]:
            # QR is only available while connected — connect first
            connect_result = await self.connect()
            if not WuzapiClient.is_success(connect_result):
                return connect_result
            state = await self.client.session_state()
            if state["logged_in"]:
                return self._session_result(
                    state, "WhatsApp already logged in — no QR scan needed", qr_required=False
                )

        result = await self.client.show_qrcode()
        message = (result.get("message") or "").lower()
        if not WuzapiClient.is_success(result) and "logged in" in message:
            # Race: logged in right as we asked for the QR
            return self._session_result(
                {"connected": True, "logged_in": True},
                "WhatsApp already logged in — no QR scan needed",
                qr_required=False,
            )
        if WuzapiClient.is_success(result) and isinstance(result.get("data"), dict):
            result["data"] = {**result["data"], **state, "qr_required": True}
        return result

    @staticmethod
    def _session_result(state: Dict[str, bool], message: str, qr_required: bool) -> Dict[str, Any]:
        return {
            "code": 200,
            "message": message,
            "data": {**state, "qr_required": qr_required},
            "success": True,
        }
