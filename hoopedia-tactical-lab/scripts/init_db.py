#!/usr/bin/env python3
"""Initialize the Hoopedia Tactical Lab database (SQLite or PostgreSQL via DATABASE_URL)."""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings
from app.database import Base, init_db


def main() -> int:
    settings = get_settings()
    settings.ensure_dirs()
    init_db()
    table_names = sorted(Base.metadata.tables.keys())
    print(f"Database initialized at: {settings.database_url}")
    print(f"Tables created ({len(table_names)}): {', '.join(table_names)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
