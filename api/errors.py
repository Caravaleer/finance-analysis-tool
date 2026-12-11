"""Structured API errors rendered as {"error": {type, code, message, param, request_id}}.

The envelope shape follows Stripe's public API so clients can branch on `type`/`code`
without parsing human-readable messages.
"""

from __future__ import annotations

from typing import Any


class AxiomAPIError(Exception):
    """Domain exception rendered by the app-level handler as an error envelope."""

    def __init__(
        self,
        status_code: int,
        *,
        error_type: str,
        code: str,
        message: str,
        param: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_type = error_type
        self.code = code
        self.message = message
        self.param = param
        self.headers = headers or {}

    def to_envelope(self, request_id: str) -> dict[str, Any]:
        return {
            "error": {
                "type": self.error_type,
                "code": self.code,
                "message": self.message,
                "param": self.param,
                "request_id": request_id,
            }
        }
