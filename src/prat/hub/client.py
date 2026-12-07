"""The client for a PRAT Hub's runner API: bearer token, JSON, timeouts, retries with backoff.

Every outgoing body is scanned with PRAT's own secret scanner first (prat.policy.secrets); a
match refuses the request, naming the kinds found and never the values. The token is held only
for the Authorization header: errors name the method, path and status, nothing else.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from prat.policy.secrets import find_secrets
from prat.web.tokens import token_permissions_ok

log = logging.getLogger(__name__)

API = "/api/v1"
TRIAGE_OUTCOMES = ("one_card", "epic", "needs_info", "merge", "answered", "decline", "park")


class HubError(Exception):
    """The hub could not be reached or refused a request. ``status``: the hub's HTTP status,
    when it answered."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class HubRefused(HubError):
    """A body that carries a secret was not sent."""


def read_token(path: Path | None) -> str:
    """The token in an owner-only file. Never logged or printed."""
    if path is None:
        raise HubError("[hub] token_file is not set")
    if token_permissions_ok(path) is False and path.exists():
        raise HubError(f"token file {path} must be readable by its owner only (chmod 600)")
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise HubError(f"cannot read the token file {path}: {exc.strerror}") from exc
    if not token:
        raise HubError(f"token file {path} is empty")
    return token


class HubClient:
    def __init__(
        self,
        url: str,
        token: str,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 15.0,
        retries: int = 3,
        backoff: float = 0.5,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._token = token
        self._http = httpx.Client(base_url=url.rstrip("/"), timeout=timeout, transport=transport)
        self._retries = retries
        self._backoff = backoff
        self._sleep = sleep

    def close(self) -> None:
        self._http.close()

    # Requests ----------------------------------------------------------------------

    def _check_body(self, body: Any) -> str:
        text = json.dumps(body)
        kinds = sorted({m.kind for m in find_secrets(text)})
        if self._token and self._token in text:
            kinds.append("hub_token")
        if kinds:
            raise HubRefused(f"not sent: the body contains a secret ({', '.join(kinds)})")
        return text

    def _request(self, method: str, path: str, body: Any = None) -> httpx.Response:
        content = self._check_body(body) if body is not None else None
        last = ""
        for attempt in range(self._retries + 1):
            if attempt:
                self._sleep(self._backoff * 2 ** (attempt - 1))
            try:
                response = self._http.request(
                    method,
                    API + path,
                    content=content,
                    headers={
                        "Authorization": f"Bearer {self._token}",
                        "Content-Type": "application/json",
                    },
                )
            except httpx.HTTPError as exc:
                last = type(exc).__name__
                continue
            if response.status_code >= 500:
                last = f"status {response.status_code}"
                continue
            return response
        raise HubError(f"{method} {path} failed after {self._retries + 1} tries ({last})")

    def _ok(self, method: str, path: str, body: Any = None) -> httpx.Response:
        response = self._request(method, path, body)
        if response.status_code >= 400:
            raise HubError(
                f"{method} {path}: the hub answered {response.status_code}",
                status=response.status_code,
            )
        return response

    # The runner API ------------------------------------------------------------------

    def work(self) -> dict[str, Any]:
        data = self._ok("GET", "/runner/work").json()
        return data if isinstance(data, dict) else {}

    def claim(self, hub_card_id: str, lease_seconds: int) -> bool:
        """True when claimed; False on 409 (another runner holds the card)."""
        response = self._request(
            "POST", f"/cards/{hub_card_id}/claim", {"lease_seconds": lease_seconds}
        )
        if response.status_code == 409:
            return False
        if response.status_code >= 400:
            raise HubError(f"claim: the hub answered {response.status_code}")
        return True

    def heartbeat(
        self, hub_card_id: str, lease_seconds: int, progress: dict[str, Any] | None = None
    ) -> None:
        """Extend the lease; ``progress`` (phase, done of total, step, cost) shows on the hub."""
        body: dict[str, Any] = {"lease_seconds": lease_seconds}
        if progress:
            body["progress"] = progress
        self._ok("POST", f"/cards/{hub_card_id}/heartbeat", body)

    def event(self, hub_card_id: str, to_status: str, detail: str = "") -> None:
        self._ok("POST", f"/cards/{hub_card_id}/events", {"to_status": to_status, "detail": detail})

    def resumed(self, hub_card_id: str, note: str = "") -> None:
        """Tell the hub a resume request was picked up, which clears it."""
        self._ok("POST", f"/cards/{hub_card_id}/resumed", {"note": note[:500]})

    def packet(self, hub_card_id: str, packet: dict[str, Any]) -> None:
        self._ok("POST", f"/cards/{hub_card_id}/packet", packet)

    def triage(self, request_id: str, outcome: str, payload: dict[str, Any]) -> None:
        self._ok("POST", f"/requests/{request_id}/triage", {"outcome": outcome, "payload": payload})

    def approvals(self, hub_card_id: str) -> list[dict[str, Any]]:
        data = self._ok("GET", f"/cards/{hub_card_id}/approvals").json()
        return [a for a in data if isinstance(a, dict)] if isinstance(data, list) else []
