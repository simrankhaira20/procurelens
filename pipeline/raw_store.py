"""The one place a connector's output gets written to raw_records. Idempotency is
enforced by the DB (ON CONFLICT on the (source_name, source_record_id, content_hash)
unique constraint), not by the caller tracking what it's already seen -- safe to
re-run a connector over an overlapping window with no special-casing.
"""

from typing import NamedTuple, Optional

from psycopg.types.json import Json

from connectors.base import RawRecord


class InsertResult(NamedTuple):
    raw_record_id: Optional[int]  # None only if the row genuinely can't be found (shouldn't happen)
    was_new: bool


def insert_raw_record(conn, source_name: str, record: RawRecord, run_id: Optional[str] = None) -> InsertResult:
    """Returns the raw_records.id either way, plus whether this call actually
    wrote a new row. The id is always populated (even on a duplicate) so
    callers -- e.g. documents.raw_record_id -- can link to the underlying raw
    record without caring whether this particular call was the one that
    originally wrote it."""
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
        if row is not None:
            return InsertResult(raw_record_id=row[0], was_new=True)

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id FROM raw_records
            WHERE source_name = %s AND source_record_id = %s AND content_hash = %s
            """,
            (source_name, record.source_record_id, record.content_hash),
        )
        existing = cur.fetchone()
    return InsertResult(raw_record_id=existing[0] if existing else None, was_new=False)
