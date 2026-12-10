"""Framework-free tests for the core logic.

These exercise the parts that matter most — webhook parsing, HMAC verification,
and the new-vs-returning decision — using only the standard library + pydantic,
so they run without FastAPI or SQLAlchemy installed.

Run directly:   python tests/test_core.py
Or with pytest: pytest tests/test_core.py
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import security
from app.identity import ExtractedCall, extract_call, normalise_phone, record_call

SAMPLE = json.loads((Path(__file__).resolve().parent / "sample_payload.json").read_text())
SECRET = "whsec_test_secret"


# --------------------------------------------------------------------------- #
#  In-memory store implementing the CallerStore protocol
# --------------------------------------------------------------------------- #
@dataclass
class MemCaller:
    id: int
    name: Optional[str]
    phone: Optional[str]
    email: Optional[str]
    call_count: int = 0
    first_seen_unix: Optional[int] = None
    last_seen_unix: Optional[int] = None


@dataclass
class MemCall:
    id: int
    caller_id: int
    conversation_id: str
    is_returning_caller: bool


class InMemoryStore:
    def __init__(self) -> None:
        self.callers: list[MemCaller] = []
        self.calls: list[MemCall] = []

    def find_caller(self, anchors: list[str]) -> Optional[MemCaller]:
        for anchor in anchors:
            kind, _, value = anchor.partition(":")
            for c in self.callers:
                if kind == "phone" and c.phone == value:
                    return c
                if kind == "email" and (c.email or "") == value:
                    return c
                if kind == "name" and (c.name or "").lower() == value:
                    return c
        return None

    def create_caller(self, extracted: ExtractedCall) -> MemCaller:
        caller = MemCaller(
            id=len(self.callers) + 1,
            name=extracted.caller_name,
            phone=extracted.phone,
            email=(extracted.caller_email or "").strip().lower() or None,
            call_count=1,
            first_seen_unix=extracted.started_at_unix,
            last_seen_unix=extracted.started_at_unix,
        )
        self.callers.append(caller)
        return caller

    def touch_caller(self, caller: MemCaller, extracted: ExtractedCall) -> None:
        caller.call_count += 1
        if extracted.started_at_unix:
            caller.last_seen_unix = extracted.started_at_unix

    def add_call(self, caller: MemCaller, extracted: ExtractedCall, is_returning: bool) -> MemCall:
        call = MemCall(len(self.calls) + 1, caller.id, extracted.conversation_id, is_returning)
        self.calls.append(call)
        return call


# --------------------------------------------------------------------------- #
#  Tests
# --------------------------------------------------------------------------- #
def test_normalise_phone():
    assert normalise_phone("+49 160 1234567") == "+491601234567"
    assert normalise_phone("(030) 999-99999") == "03099999999"
    assert normalise_phone("") is None
    assert normalise_phone(None) is None


def test_extract_call():
    c = extract_call(SAMPLE)
    assert c.conversation_id == "conv_0001"
    assert c.phone == "+491601234567"           # pulled from system__caller_id + normalised
    assert c.caller_name == "Jana Krause"
    assert c.caller_email == "jana.krause@example.com"
    assert c.call_reason.startswith("Book a follow-up")
    assert c.call_successful == "success"
    assert c.summary and "blood test" in c.summary
    assert c.caller_dob == "1987-03-14"
    assert c.recording_consent is True
    assert c.reminder_opt_in is True
    assert len(c.transcript) == 9
    assert c.transcript[0].role == "agent"
    assert c.anchors()[0] == "phone:+491601234567"


def test_hmac_roundtrip_and_tamper():
    body = json.dumps(SAMPLE).encode()
    ts = int(time.time())
    header = security.build_signature_header(body, SECRET, ts)
    # valid
    security.verify_signature(body, header, SECRET, now=ts)
    # tampered body -> mismatch
    try:
        security.verify_signature(body + b"x", header, SECRET, now=ts)
        raise AssertionError("tampered body should have failed")
    except security.SignatureError:
        pass
    # stale timestamp -> rejected
    try:
        security.verify_signature(body, header, SECRET, tolerance_secs=60, now=ts + 10_000)
        raise AssertionError("stale timestamp should have failed")
    except security.SignatureError:
        pass
    # wrong secret -> mismatch
    try:
        security.verify_signature(body, header, "wrong", now=ts)
        raise AssertionError("wrong secret should have failed")
    except security.SignatureError:
        pass


def test_new_then_returning_then_different():
    store = InMemoryStore()

    # 1. First call from Jana -> NEW
    r1 = record_call(store, extract_call(SAMPLE))
    assert r1.is_returning is False
    assert r1.caller.call_count == 1

    # 2. Second call, same phone, new conversation -> RETURNING, same caller
    second = json.loads(json.dumps(SAMPLE))
    second["data"]["conversation_id"] = "conv_0002"
    r2 = record_call(store, extract_call(second))
    assert r2.is_returning is True
    assert r2.caller.id == r1.caller.id
    assert r2.caller.call_count == 2

    # 3. A different person (different phone) -> NEW, second caller
    other = json.loads(json.dumps(SAMPLE))
    other["data"]["conversation_id"] = "conv_0003"
    other["data"]["conversation_initiation_client_data"]["dynamic_variables"]["system__caller_id"] = "+49 170 7654321"
    other["data"]["metadata"]["phone_call"]["external_number"] = "+49 170 7654321"
    other["data"]["analysis"]["data_collection_results"]["caller_name"]["value"] = "Markus Vogel"
    other["data"]["analysis"]["data_collection_results"]["caller_email"]["value"] = "markus@example.com"
    r3 = record_call(store, extract_call(other))
    assert r3.is_returning is False
    assert r3.caller.id != r1.caller.id

    assert len(store.callers) == 2
    assert len(store.calls) == 3


def _run_all():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    passed = 0
    for t in tests:
        t()
        print(f"  PASS  {t.__name__}")
        passed += 1
    print(f"\n{passed}/{len(tests)} tests passed.")


if __name__ == "__main__":
    _run_all()
