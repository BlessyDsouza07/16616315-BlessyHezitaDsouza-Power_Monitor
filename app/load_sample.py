"""CLI: load the brief's sample messy gateway feed into the database.

Usage:  python -m app.load_sample
Idempotent (duplicates are ignored by packet_id).
"""
from __future__ import annotations

import json

from . import config, db, ingest


def main() -> None:
    db.init_db()
    conn = db.connect()
    try:
        summary = ingest.ingest_packets(conn, config.SAMPLE_FEED)
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    finally:
        conn.close()


if __name__ == "__main__":
    main()
