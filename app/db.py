"""SQLAlchemy models and session setup.

Tables:
  * callers     — one row per unique person (the "who called" list)
  * calls       — one row per conversation, linked to a caller
  * access_logs — md rule 9: a log of every time someone opens the data

A caller accumulates calls; call_count and last_seen are updated on every
repeat call so the dashboard can show returning callers at a glance.
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import ForeignKey, Integer, String, Text, create_engine
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship,
    sessionmaker,
)

from . import config

engine = create_engine(
    config.DATABASE_URL,
    echo=False,
    connect_args={"check_same_thread": False}
    if config.DATABASE_URL.startswith("sqlite")
    else {},
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Caller(Base):
    __tablename__ = "callers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[Optional[str]] = mapped_column(String(255))
    phone: Mapped[Optional[str]] = mapped_column(String(32), index=True, unique=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), index=True)
    dob: Mapped[Optional[str]] = mapped_column(String(32))
    call_count: Mapped[int] = mapped_column(Integer, default=0)
    first_seen_unix: Mapped[Optional[int]] = mapped_column(Integer)
    last_seen_unix: Mapped[Optional[int]] = mapped_column(Integer)

    calls: Mapped[list["Call"]] = relationship(
        back_populates="caller", order_by="Call.id.desc()", cascade="all, delete-orphan"
    )


class Call(Base):
    __tablename__ = "calls"

    id: Mapped[int] = mapped_column(primary_key=True)
    caller_id: Mapped[int] = mapped_column(ForeignKey("callers.id"), index=True)
    conversation_id: Mapped[str] = mapped_column(String(128), index=True, unique=True)
    started_at_unix: Mapped[Optional[int]] = mapped_column(Integer)
    duration_secs: Mapped[Optional[int]] = mapped_column(Integer)
    summary: Mapped[Optional[str]] = mapped_column(Text)
    call_successful: Mapped[Optional[str]] = mapped_column(String(32))
    call_reason: Mapped[Optional[str]] = mapped_column(Text)
    # System-observed: have we logged a call from this caller before?
    is_returning_caller: Mapped[bool] = mapped_column(default=False)
    # Self-declared: what the caller SAYS ("new" / "returning" patient).
    patient_status: Mapped[Optional[str]] = mapped_column(String(32))
    # The name the caller gave on THIS call (compared with the caller record's
    # stored name to flag "different name, same number").
    stated_name: Mapped[Optional[str]] = mapped_column(String(255))
    transcript_json: Mapped[Optional[str]] = mapped_column(Text)

    # Consents (md rules 5 & 6)
    recording_consent: Mapped[Optional[bool]] = mapped_column(default=None)
    reminder_opt_in: Mapped[Optional[bool]] = mapped_column(default=None)

    # Retention (md rule 7): purge the call CONTENT at this time, or when the
    # practice approves the summary, whichever comes first.
    retention_until_unix: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    summary_approved: Mapped[bool] = mapped_column(default=False)
    purged: Mapped[bool] = mapped_column(default=False)

    caller: Mapped["Caller"] = relationship(back_populates="calls")


class AccessLog(Base):
    """md rule 9: record every time a person opens caller/call data."""
    __tablename__ = "access_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    at_unix: Mapped[int] = mapped_column(Integer, index=True)
    actor: Mapped[str] = mapped_column(String(128))
    action: Mapped[str] = mapped_column(String(64))
    resource: Mapped[str] = mapped_column(String(128))


def init_db() -> None:
    Base.metadata.create_all(bind=engine)