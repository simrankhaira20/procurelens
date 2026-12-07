import psycopg
import pytest

from config.settings import settings


@pytest.fixture(scope="session")
def db_conn():
    """Live connection to the Postgres instance defined by DATABASE_URL.

    Requires `docker compose up -d` to be running. Tests that use this fixture
    are integration tests, not unit tests -- they verify the schema actually
    applied, not just that the SQL file parses. autocommit=True so each test's
    writes are immediately visible/durable without manual transaction juggling.
    """
    conn = psycopg.connect(settings.database_url, autocommit=True)
    yield conn
    conn.close()


@pytest.fixture
def clean_test_source(db_conn):
    """Removes any rows written under source_name='test_source' during a test,
    regardless of whether the test passed or failed."""
    yield
    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM raw_records WHERE source_name = 'test_source'")
        cur.execute("DELETE FROM ingestion_runs WHERE source_name = 'test_source'")
