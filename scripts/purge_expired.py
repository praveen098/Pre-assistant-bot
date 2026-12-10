#!/usr/bin/env python3
"""Purge the content of calls past their retention window (md rule 7).

Run on a schedule (cron / systemd timer) in production, e.g. nightly:
    python scripts/purge_expired.py

It deletes transcript + free-text answers for any call whose retention date has
passed, keeping only timestamps/metadata for audit.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import SessionLocal, init_db
from app.repository import purge_expired


def main() -> None:
    init_db()
    session = SessionLocal()
    try:
        n = purge_expired(session)
        print(f"Purged content of {n} expired call(s).")
    finally:
        session.close()


if __name__ == "__main__":
    main()
