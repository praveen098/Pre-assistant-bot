#!/usr/bin/env python3
"""Send a correctly-signed sample webhook to the running server.

Lets you demo the whole pipeline without placing a real phone call. Uses only
the standard library so it needs no dependencies.

Examples
--------
    # one first-time caller
    python scripts/simulate_webhook.py

    # a second call from the SAME caller (same phone) -> shows "Returning"
    python scripts/simulate_webhook.py --returning

    # a different person -> a second "New" caller
    python scripts/simulate_webhook.py --new-caller

Set the same secret the server uses:
    export ELEVENLABS_WEBHOOK_SECRET=whsec_demo_secret
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import time
import urllib.request
import uuid
from pathlib import Path

SAMPLE = Path(__file__).resolve().parent.parent / "tests" / "sample_payload.json"


def sign(body: bytes, secret: str, ts: int) -> str:
    content = f"{ts}.".encode() + body
    digest = hmac.new(secret.encode(), content, hashlib.sha256).hexdigest()
    return f"t={ts},v0={digest}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000/webhook/elevenlabs")
    ap.add_argument("--returning", action="store_true", help="same caller, new conversation")
    ap.add_argument("--new-caller", action="store_true", help="a different caller")
    args = ap.parse_args()

    secret = os.getenv("ELEVENLABS_WEBHOOK_SECRET", "whsec_demo_secret")
    payload = json.loads(SAMPLE.read_text())

    # Always use a fresh conversation_id so it isn't rejected as a duplicate.
    payload["data"]["conversation_id"] = "conv_" + uuid.uuid4().hex[:10]
    payload["data"]["metadata"]["start_time_unix_secs"] = int(time.time())

    if args.new_caller:
        d = payload["data"]
        d["conversation_initiation_client_data"]["dynamic_variables"]["system__caller_id"] = "+49 170 7654321"
        d["metadata"]["phone_call"]["external_number"] = "+49 170 7654321"
        dcr = d["analysis"]["data_collection_results"]
        dcr["caller_name"]["value"] = "Markus Vogel"
        dcr["caller_email"]["value"] = "markus.vogel@example.com"
        dcr["call_reason"]["value"] = "Ask about repeat prescription"
        d["analysis"]["transcript_summary"] = "Markus Vogel called to ask about a repeat prescription."
    elif args.returning:
        # Same phone number as the sample -> should match the existing caller.
        payload["data"]["analysis"]["data_collection_results"]["call_reason"]["value"] = \
            "Reschedule the follow-up to next week"
        payload["data"]["analysis"]["transcript_summary"] = \
            "Jana Krause called back to reschedule her follow-up appointment to next week."

    body = json.dumps(payload).encode()
    ts = int(time.time())
    req = urllib.request.Request(
        args.url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "ElevenLabs-Signature": sign(body, secret, ts),
        },
    )
    try:
        with urllib.request.urlopen(req) as resp:
            print(resp.status, resp.read().decode())
    except urllib.error.HTTPError as e:
        print("HTTP", e.code, e.read().decode())


if __name__ == "__main__":
    main()
