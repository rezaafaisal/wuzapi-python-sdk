import base64
import mimetypes
import os

import httpx


def normalize_phone_number(phone: str) -> str:
    """Normalize phone number to E.164-like format without the leading +.

    Handles:
    - 08123456789      -> 628123456789
    - +628123456789     -> 628123456789
    - 628123456789@c.us -> 628123456789
    - 628123456789@s.whatsapp.net -> 628123456789
    """
    if not phone:
        return ""

    # Strip WhatsApp suffixes (e.g. "@s.whatsapp.net") and device id (e.g. ":46")
    phone = phone.split("@")[0].split(":")[0]

    # Keep only digits (drop +, spaces, dashes, etc.)
    phone = "".join(c for c in phone if c.isdigit())

    # Convert local 0-prefix to country code 62
    if phone.startswith("0"):
        phone = "62" + phone[1:]
    elif not phone.startswith("62"):
        phone = "62" + phone

    return phone


async def image_url_to_base64(image_url: str) -> str:
    """Fetch an image from a URL and return it as a data: URI."""
    async with httpx.AsyncClient(timeout=20) as client:
        resp = await client.get(
            image_url,
            headers={"Accept": "image/*", "User-Agent": "Mozilla/5.0"},
        )
        resp.raise_for_status()

        content_type = resp.headers.get("content-type", "image/jpeg")
        if not content_type.startswith("image/"):
            raise ValueError(f"URL did not return image, content-type={content_type}")

        image_base64 = base64.b64encode(resp.content).decode("utf-8")
        return f"data:{content_type};base64,{image_base64}"


async def document_url_to_base64(document_url: str) -> tuple[str, str]:
    """Fetch a document from a URL and return (data_uri, filename).

    WuzAPI requires the data URI to use application/octet-stream regardless
    of the actual content-type.
    """
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(document_url, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()

        content_type = resp.headers.get("content-type", "application/octet-stream").split(";")[0].strip()

        filename = os.path.basename(document_url.split("?")[0]) or "document"
        if "." not in filename:
            ext = mimetypes.guess_extension(content_type) or ""
            filename = f"{filename}{ext}"

        doc_base64 = base64.b64encode(resp.content).decode("utf-8")
        data_uri = f"data:application/octet-stream;base64,{doc_base64}"
        return data_uri, filename
