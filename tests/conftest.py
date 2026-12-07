import psycopg
import pytest

from config.settings import settings


@pytest.fixture(scope="session")
def db_conn():
    """Live connection to the Postgres instance defined by DATABASE_URL.

    Requires `docker compose up -d` to be running. Tests that use this fixture
    are integration tests, not unit tests -- they verify the schema actually
    applied, not just that the SQL file parses.
    """
    conn = psycopg.connect(settings.database_url)
    yield conn
    conn.close()
