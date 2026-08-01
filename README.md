# wuzapi-sdk

Python client & service SDK for [WuzAPI](https://github.com/asternic/wuzapi) — a
WhatsApp HTTP gateway. Wraps the raw HTTP API in an async `WuzapiClient`, and
adds idempotent session management (connect/QR/logout without race conditions,
auto-reconnect before sending) on top via `WuzapiService`.

## Install

Not published to PyPI — install directly from GitHub:

```bash
pip install git+https://github.com/rezaafaisal/wuzapi-python-sdk.git
```

Or add to `requirements.txt`:

```
wuzapi-sdk @ git+https://github.com/rezaafaisal/wuzapi-python-sdk.git
```

Or with a specific tag/branch:

```
wuzapi-sdk @ git+https://github.com/rezaafaisal/wuzapi-python-sdk.git@v0.1.0
```

## Usage

```python
import asyncio
from wuzapi_sdk import WuzapiClient, WuzapiService

client = WuzapiClient(base_url="https://your-wuzapi-host.com", token="your-token")
service = WuzapiService(client)

async def main():
    await service.connect()  # idempotent, no QR spam if already logged in
    result = await service.send_message(phone="081234567890", message="Halo!")
    print(result)  # {"code": 200, "message": "Success", "data": ..., "success": True}

asyncio.run(main())
```

### Handling failed sends

Pass `on_send_failure` to `WuzapiClient` to hook into messages that never
went out (e.g. to log them somewhere durable):

```python
def log_failed(kind: str, phone: str, content: str, reason: str) -> None:
    ...

client = WuzapiClient(base_url="...", token="...", on_send_failure=log_failed)
```

### Parsing webhooks

```python
from wuzapi_sdk import WuzapiWebhookPayload

payload = WuzapiWebhookPayload.model_validate(request_json)
if payload.event and payload.event.Message:
    text = payload.event.Message.text()
    sender = payload.event.Info.sender_jid() if payload.event.Info else None
```

## Why both a client and a service?

- `WuzapiClient` — thin wrapper over the raw HTTP API (retries, consistent
  `{code, message, data, success}` result shape, phone normalization, media
  fetch-to-base64 helpers).
- `WuzapiService` — session-management logic that's easy to get wrong
  per-project: idempotent connect, QR only shown when actually needed,
  logout requiring a connected session first, etc.

Use `WuzapiClient` directly if you just want raw API calls; use
`WuzapiService` if you're building connect/QR/logout UX.

## Development

```bash
pip install -e .
```
