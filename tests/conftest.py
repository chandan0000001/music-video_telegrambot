"""Pytest session configuration ensuring tests never touch the production SQLite database."""
import ipaddress
import os
import socket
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


@pytest.fixture(autouse=True)
def mock_offline_dns(monkeypatch):
    """Provide deterministic DNS resolution in offline/sandboxed test environments."""
    def _mock_getaddrinfo(host, port, *args, **kwargs):
        host_str = str(host or "")
        try:
            ip = ipaddress.ip_address(host_str)
            return [(2, 1, 6, "", (str(ip), port or 80))]
        except ValueError:
            pass
        if host_str.lower() in ("localhost", "ip6-localhost"):
            return [(2, 1, 6, "", ("127.0.0.1", port or 80))]
        return [(2, 1, 6, "", ("8.8.8.8", port or 80))]

    monkeypatch.setattr("utils.validators.socket.getaddrinfo", _mock_getaddrinfo)
