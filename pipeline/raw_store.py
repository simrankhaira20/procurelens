"""The one place a connector's output gets written to raw_records. Idempotency is
enforced by the DB (ON CONFLICT on the (source_name, source_record_id, content_hash)
unique constraint), not by the caller tracking what it's already seen -- safe to
re-run a connector over an overlapping window with no special-casing.
"""

from typing import Optional

from psycopg.types.json import Json

from connectors.base import RawRecord


def insert_raw_record(conn, source_name: str, record: RawRecord, run_id: Optional[str] = None) -> bool:
    """Returns True if a new row was written, False if this exact
    (source, record id, payload) combination already existed."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO raw_records (source_name, source_record_id, run_id, payload, content_hash)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (source_name, source_record_id, content_hash) DO NOTHING
            RETURNING id
            """,
            (source_name, record.source_record_id, run_id, Json(record.payload), record.content_hash),
        )
        row = cur.fetchone()
    return row is not None
