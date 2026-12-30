# Copyright 2026 Lusoris
# SPDX-License-Identifier: EUPL-1.2
"""HTTPS-only urllib opener shared by CI verification tools."""

from __future__ import annotations

import email.message
import urllib.error
import urllib.parse
import urllib.request
from typing import IO, override


class HTTPSRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Follow redirects to HTTPS only; any other scheme raises HTTPError with the status of the redirect."""

    @override
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: email.message.Message,
        newurl: str,
    ) -> urllib.request.Request | None:
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise urllib.error.HTTPError(req.full_url, code, f"redirect to {newurl} refused, not HTTPS", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def https_opener(user_agent: str) -> urllib.request.OpenerDirector:
    """Return an opener that speaks HTTPS only: no file://, ftp:// or plain http:// handler.

    Each caller names itself: some hosts refuse urllib's default User-Agent.
    """
    if not user_agent or any(ch in user_agent for ch in ("\r", "\n")):
        raise ValueError("user_agent must be a non-empty single-line string")
    opener = urllib.request.OpenerDirector()
    for handler in (
        urllib.request.HTTPSHandler(),
        HTTPSRedirectHandler(),
        urllib.request.HTTPDefaultErrorHandler(),
        urllib.request.HTTPErrorProcessor(),
        urllib.request.UnknownHandler(),
    ):
        opener.add_handler(handler)
    opener.addheaders = [("User-Agent", user_agent)]
    return opener
