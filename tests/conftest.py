"""Pytest session configuration ensuring tests never touch the production SQLite database."""
import os
import tempfile
from pathlib import Path
import pytest

_TEST_DB_DIR = Path(tempfile.mkdtemp(prefix="music_bot_pytest_"))
_TEST_DB_PATH = _TEST_DB_DIR / "test_bot_database.sqlite3"
os.environ["DATABASE_PATH"] = str(_TEST_DB_PATH)


@pytest.fixture(scope="session", autouse=True)
def isolate_test_database():
    """Force database.db and config.DATABASE_PATH onto a temporary test SQLite file."""
    import config
    import database

    config.DATABASE_PATH = _TEST_DB_PATH
    database.DATABASE_PATH = _TEST_DB_PATH
    database.db.db_path = _TEST_DB_PATH
    yield
