# Copyright 2026 Lusoris
# SPDX-License-Identifier: EUPL-1.2
"""HTTPS-only urllib opener shared by CI verification tools."""

from __future__ import annotations

import urllib.request


def https_opener(user_agent: str) -> urllib.request.OpenerDirector:
    """Return an opener that speaks HTTPS only: no file://, ftp:// or plain http:// handler.

    Each caller names itself: some hosts refuse urllib's default User-Agent.
    """
    if not user_agent or any(ch in user_agent for ch in ("\r", "\n")):
        raise ValueError("user_agent must be a non-empty single-line string")
    opener = urllib.request.OpenerDirector()
    for handler in (
        urllib.request.HTTPSHandler(),
        urllib.request.HTTPRedirectHandler(),
        urllib.request.HTTPDefaultErrorHandler(),
        urllib.request.HTTPErrorProcessor(),
        urllib.request.UnknownHandler(),
    ):
        opener.add_handler(handler)
    opener.addheaders = [("User-Agent", user_agent)]
    return opener
