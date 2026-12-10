"""HMAC verification for ElevenLabs post-call webhooks.

ElevenLabs signs each webhook and sends the signature in the
``ElevenLabs-Signature`` header, in the form::

    t=1739537297,v0=3f9a...hex...

The signed content is ``"{timestamp}.{raw_request_body}"`` and the digest is
HMAC-SHA256 using the webhook's shared secret. This mirrors what the official
SDK's ``webhooks.construct_event`` does, implemented here with the standard
library so it has no third-party dependencies and is trivial to unit-test.

We verify the signature AND that the timestamp is recent, which protects
against replayed payloads.
"""
from __future__ import annotations

import hashlib
import hmac
import time
from typing import Optional


class SignatureError(Exception):
    """Raised when a webhook signature is missing, malformed, or invalid."""


def _parse_header(header: str) -> tuple[str, str]:
    """Pull the timestamp (t=) and v0 digest out of the signature header."""
    timestamp: Optional[str] = None
    digest: Optional[str] = None
    for part in header.split(","):
        part = part.strip()
        if part.startswith("t="):
            timestamp = part[2:]
        elif part.startswith("v0="):
            digest = part[3:]
    if not timestamp or not digest:
        raise SignatureError("Signature header missing 't' or 'v0' component")
    return timestamp, digest


def compute_signature(payload: bytes, secret: str, timestamp: str) -> str:
    """Return the hex HMAC-SHA256 digest for a payload at a given timestamp."""
    signed_content = f"{timestamp}.".encode("utf-8") + payload
    return hmac.new(secret.encode("utf-8"), signed_content, hashlib.sha256).hexdigest()


def build_signature_header(payload: bytes, secret: str, timestamp: Optional[int] = None) -> str:
    """Build a full signature header. Used by the simulation script and tests."""
    ts = str(timestamp if timestamp is not None else int(time.time()))
    return f"t={ts},v0={compute_signature(payload, secret, ts)}"


def verify_signature(
    payload: bytes,
    header: Optional[str],
    secret: str,
    tolerance_secs: int = 1800,
    now: Optional[int] = None,
) -> None:
    """Verify an incoming webhook. Raises SignatureError on any problem.

    Args:
        payload: the raw request body bytes (verify BEFORE json parsing).
        header: value of the ElevenLabs-Signature header.
        secret: the webhook shared secret.
        tolerance_secs: max allowed age of the signature timestamp.
        now: override current time (for deterministic tests).
    """
    if not secret:
        raise SignatureError("No webhook secret configured on the server")
    if not header:
        raise SignatureError("Missing ElevenLabs-Signature header")

    timestamp, provided = _parse_header(header)

    current = now if now is not None else int(time.time())
    try:
        ts_int = int(timestamp)
    except ValueError as exc:
        raise SignatureError("Signature timestamp is not an integer") from exc
    if abs(current - ts_int) > tolerance_secs:
        raise SignatureError("Signature timestamp is outside the allowed tolerance")

    expected = compute_signature(payload, secret, timestamp)
    # Constant-time comparison to avoid leaking the digest via timing.
    if not hmac.compare_digest(expected, provided):
        raise SignatureError("Signature mismatch")
