"""SQLAlchemy-backed implementation of the CallerStore protocol, plus a few
compliance helpers (access logging and retention purge).

The matching rule (phone, then email, then name) lives here as the anchor
lookup; the new-vs-returning decision stays in identity.py.
"""
from __future__ import annotations

import json
import time
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import config
from .db import AccessLog, Call, Caller
from .identity import ExtractedCall


class SqlAlchemyCallerStore:
    def __init__(self, session: Session) -> None:
        self.session = session

    def find_caller(self, anchors: list[str]) -> Optional[Caller]:
        """Look callers up by anchor in priority order (phone, email, name)."""
        for anchor in anchors:
            kind, _, value = anchor.partition(":")
            stmt = None
            if kind == "phone":
                stmt = select(Caller).where(Caller.phone == value)
            elif kind == "email":
                stmt = select(Caller).where(Caller.email == value)
            elif kind == "name":
                # Only match on name when there is no stronger identifier,
                # to avoid merging two different people who share a name.
                stmt = select(Caller).where(Caller.name.ilike(value))
            if stmt is not None:
                found = self.session.scalars(stmt).first()
                if found is not None:
                    return found
        return None

    def create_caller(self, extracted: ExtractedCall) -> Caller:
        caller = Caller(
            name=extracted.caller_name,
            phone=extracted.phone,
            email=(extracted.caller_email or "").strip().lower() or None,
            dob=extracted.caller_dob,
            call_count=1,
            first_seen_unix=extracted.started_at_unix,
            last_seen_unix=extracted.started_at_unix,
        )
        self.session.add(caller)
        self.session.flush()  # assign primary key
        return caller

    def touch_caller(self, caller: Caller, extracted: ExtractedCall) -> None:
        caller.call_count += 1
        if extracted.started_at_unix is not None:
            if caller.last_seen_unix is None or extracted.started_at_unix > caller.last_seen_unix:
                caller.last_seen_unix = extracted.started_at_unix
        # Backfill any identifier we didn't have before.
        if not caller.name and extracted.caller_name:
            caller.name = extracted.caller_name
        if not caller.phone and extracted.phone:
            caller.phone = extracted.phone
        if not caller.email and extracted.caller_email:
            caller.email = extracted.caller_email.strip().lower()
        if not caller.dob and extracted.caller_dob:
            caller.dob = extracted.caller_dob

    def add_call(self, caller: Caller, extracted: ExtractedCall, is_returning: bool) -> Call:
        started = extracted.started_at_unix or int(time.time())
        call = Call(
            caller_id=caller.id,
            conversation_id=extracted.conversation_id,
            started_at_unix=extracted.started_at_unix,
            duration_secs=extracted.duration_secs,
            summary=extracted.summary,
            call_successful=extracted.call_successful,
            call_reason=extracted.call_reason,
            is_returning_caller=is_returning,
            patient_status=extracted.patient_status,
            stated_name=extracted.caller_name,
            recording_consent=extracted.recording_consent,
            reminder_opt_in=extracted.reminder_opt_in,
            retention_until_unix=started + config.RETENTION_DAYS * 86400,
            transcript_json=json.dumps(
                [
                    {
                        "role": t.role,
                        "message": t.message,
                        "time_in_call_secs": t.time_in_call_secs,
                    }
                    for t in extracted.transcript
                ]
            ),
        )
        self.session.add(call)
        self.session.flush()
        return call


# --------------------------------------------------------------------------- #
#  Compliance helpers
# --------------------------------------------------------------------------- #
def log_access(session: Session, actor: str, action: str, resource: str) -> None:
    """md rule 9: record that `actor` opened `resource`."""
    session.add(
        AccessLog(at_unix=int(time.time()), actor=actor, action=action, resource=resource)
    )
    session.commit()


def _purge_call_content(call: Call) -> None:
    """Delete the call's CONTENT (transcript + free-text answers) but keep the
    row and its timestamps for audit. md rule 7."""
    call.summary = None
    call.call_reason = None
    call.transcript_json = None
    call.purged = True


def approve_and_purge(session: Session, call_id: int) -> Optional[Call]:
    """md rule 7: when the practice approves the summary, delete the content."""
    call = session.get(Call, call_id)
    if call is None:
        return None
    call.summary_approved = True
    _purge_call_content(call)
    session.commit()
    return call


def purge_expired(session: Session, now: Optional[int] = None) -> int:
    """md rule 7: purge content of any call past its retention window.
    Returns the number of calls purged."""
    now = now if now is not None else int(time.time())
    stmt = select(Call).where(
        Call.purged == False,  # noqa: E712
        Call.retention_until_unix.is_not(None),
        Call.retention_until_unix <= now,
    )
    calls = session.scalars(stmt).all()
    for call in calls:
        _purge_call_content(call)
    session.commit()
    return len(calls)