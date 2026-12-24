"""Who may decide a draft from the browser (ADR 0017).

Three checks, all on the server: the app is being used on this computer, the request comes from
one of its own pages, and the form was issued for this draft and this decision. They stop other
sites, scripts and mistakes. They are not a boundary against an agent running as the same user,
which can fetch the form and send any header.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections.abc import Callable
from urllib.parse import parse_qs

from fastapi import Request

MAX_FORM_BYTES = 4096
FORM_LIFETIME_S = 3600
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class FormTokens:
    """Tokens that say which form they were issued for. The key lasts as long as the process,
    so a form left open across a restart must be loaded again."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._key = secrets.token_bytes(32)
        self._clock = clock

    def issue(self, draft_id: str, action: str) -> str:
        issued = str(int(self._clock()))
        return f"{issued}.{self._sign(issued, draft_id, action)}"

    def valid(self, token: str, draft_id: str, action: str) -> bool:
        issued, _, signature = token.partition(".")
        expected = self._sign(issued, draft_id, action)
        if not hmac.compare_digest(signature.encode(), expected.encode()):
            return False
        return self._clock() - int(issued) <= FORM_LIFETIME_S  # signed, so it is our own number

    def _sign(self, issued: str, draft_id: str, action: str) -> str:
        message = "\n".join((issued, draft_id, action)).encode()
        return hmac.new(self._key, message, hashlib.sha256).hexdigest()


def on_this_computer(request: Request) -> bool:
    """The page was opened at a local address. This also refuses a site that points its own name
    at 127.0.0.1, and anyone reaching a server that listens beyond this computer."""
    return request.url.hostname in LOCAL_HOSTS


def from_own_page(request: Request) -> bool:
    """Stricter than the scan form: browsers always send this header to a local address, so a
    request without it did not come from a page."""
    return request.headers.get("sec-fetch-site") == "same-origin"


async def read_form(request: Request) -> dict[str, str] | None:
    """The submitted fields, or None when the form is too large."""
    body = await request.body()
    if len(body) > MAX_FORM_BYTES:
        return None
    return {k: v[0].strip() for k, v in parse_qs(body.decode("utf-8", "replace")).items()}
