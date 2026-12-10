"""Pydantic response models for the dashboard's REST API."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel


class TurnOut(BaseModel):
    role: str
    message: str
    time_in_call_secs: Optional[float] = None


class CallOut(BaseModel):
    id: int
    conversation_id: str
    started_at_unix: Optional[int] = None
    duration_secs: Optional[int] = None
    summary: Optional[str] = None
    call_successful: Optional[str] = None
    call_reason: Optional[str] = None
    is_returning_caller: bool
    patient_status: Optional[str] = None
    stated_name: Optional[str] = None
    recording_consent: Optional[bool] = None
    reminder_opt_in: Optional[bool] = None
    retention_until_unix: Optional[int] = None
    summary_approved: bool = False
    purged: bool = False
    transcript: list[TurnOut] = []


class CallerOut(BaseModel):
    id: int
    name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    dob: Optional[str] = None
    call_count: int
    first_seen_unix: Optional[int] = None
    last_seen_unix: Optional[int] = None


class CallerDetailOut(CallerOut):
    calls: list[CallOut] = []
