from __future__ import annotations

import json
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

MULTIPART_OVERHEAD_BYTES = 64 * 1024


class UploadBodyTooLarge(Exception):
    """Raised when a streamed multipart upload exceeds the configured bound."""


class SynthMedUploadLimitMiddleware:
    """Bound the raw multipart request body before it is spooled to disk.

    FastAPI parses the multipart body before route dependencies run, so checking
    ``UploadFile.size`` afterwards is too late to stop an oversized request from
    consuming temporary disk space. This middleware checks Content-Length up
    front and counts streamed bytes for requests without Content-Length.
    """

    def __init__(self, app: ASGIApp, *, path_suffix: str = "/synthmed/upload") -> None:
        self.app = app
        self.path_suffix = path_suffix

    async def _reject(self, send: Send, status_code: int, detail: str) -> None:
        body = json.dumps({"detail": detail}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": status_code,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    @staticmethod
    def _limit_message(settings: Any) -> str:
        return f"File exceeds the {settings.max_upload_bytes // (1024 * 1024)} MB upload limit."

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http" or not scope.get("path", "").endswith(self.path_suffix):
            await self.app(scope, receive, send)
            return

        app = scope.get("app")
        settings = getattr(app, "state", None) and getattr(app.state, "settings", None)
        if settings is None:
            await self.app(scope, receive, send)
            return

        max_body = settings.max_upload_bytes + MULTIPART_OVERHEAD_BYTES
        headers = dict(scope.get("headers") or [])
        declared = headers.get(b"content-length")
        if declared:
            try:
                if int(declared) > max_body:
                    await self._reject(send, 413, self._limit_message(settings))
                    return
            except ValueError:
                pass

        received = 0
        response_started = False

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body", b""))
                if received > max_body:
                    raise UploadBodyTooLarge(self._limit_message(settings))
            return message

        async def tracked_send(message: Message) -> None:
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except UploadBodyTooLarge as error:
            if response_started:
                raise
            await self._reject(send, 413, str(error))
