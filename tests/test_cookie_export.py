import http.cookiejar
import time
from unittest.mock import patch
import pytest
from scripts.sync_chrome_cookies import write_scoped_cookies


def cookie(domain, name='session', expires=None):
    return http.cookiejar.Cookie(0, name, 'test-value', None, False, domain, True,
                                 domain.startswith('.'), '/', True, True, expires,
                                 expires is None, None, None, {'HttpOnly': None}, False)


def test_export_scopes_domains_preserves_httponly_and_permissions(tmp_path):
    path = tmp_path / 'cookies.txt'
    count = write_scoped_cookies([
        cookie('.youtube.com'), cookie('accounts.google.com'),
        cookie('.youtube.com.evil.test'), cookie('.unrelated.test'),
        cookie('.instagram.com'), cookie('.youtube.com', 'expired', int(time.time())-10),
    ], path)
    assert count == 2
    assert path.stat().st_mode & 0o777 == 0o600
    jar = http.cookiejar.MozillaCookieJar(str(path))
    jar.load(ignore_discard=True)
    assert {c.domain for c in jar} == {'.youtube.com', 'accounts.google.com'}
    assert all(c.has_nonstandard_attr('HTTPOnly') or c.has_nonstandard_attr('HttpOnly') for c in jar)


def test_empty_export_keeps_existing_file(tmp_path):
    path = tmp_path / 'cookies.txt'
    path.write_text('existing')
    with pytest.raises(ValueError): write_scoped_cookies([], path)
    assert path.read_text() == 'existing'


def test_failed_replace_keeps_existing_file_and_removes_temp(tmp_path):
    path = tmp_path / 'cookies.txt'
    path.write_text('existing')
    with patch('scripts.sync_chrome_cookies.os.replace', side_effect=OSError):
        with pytest.raises(OSError): write_scoped_cookies([cookie('.youtube.com')], path)
    assert path.read_text() == 'existing'
    assert list(tmp_path.iterdir()) == [path]
