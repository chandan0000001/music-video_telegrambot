"""Regression cases from the November 30 audit; no external services required."""
import asyncio
import email
import io
import logging
import socket
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import pytest

from services.gmail_service import GmailService, _has_verified_dkim_and_auth
from utils.http_client import _safe_response, stream_url_to_file, download_carousel_batch, PublicResolver
from utils.logger import RedactingFilter, RedactingFormatter
from utils.time_utils import format_ist
from utils.validators import is_safe_url, classify_media_restriction, is_cancel_intent


@pytest.mark.parametrize('url', [
    'http://100.64.0.1', 'http://100.100.100.200',
    'https://user:password@youtube.com/',
    'https://127.0.0.1\\@www.youtube.com/watch?v=BjL7AuPsmEk',
    'http://[::ffff:100.64.0.1]/', 'http://[fe80::1%25eth0]/',
])
def test_unsafe_authorities_rejected(url):
    assert not is_safe_url(url)


def test_dns_failure_is_closed():
    with patch('utils.validators.socket.getaddrinfo', side_effect=socket.gaierror):
        assert not is_safe_url('https://youtube.com/watch?v=BjL7AuPsmEk')


def test_timezone_offset_preserved():
    assert format_ist('2026-11-30T10:15:00.123456+05:30') == '2026-11-30 10:15 AM IST'
    assert format_ist('2026-11-30T04:45:00Z') == '2026-11-30 10:15 AM IST'


def test_search_text_not_cancel_or_members_restriction():
    assert not is_cancel_intent('stop this song remix')
    assert classify_media_restriction('Remember this song is unavailable') is None
    assert classify_media_restriction('This is members-only content')[0]


def test_log_exception_argument_and_bot_url_redaction():
    token = '123456789:' + 'A' * 35
    record = logging.LogRecord('services.media', logging.ERROR, __file__, 1,
                               'Request failed: %s', (ValueError('https://api.telegram.org/bot' + token + '/getMe https://user:pass@proxy.test'),), None)
    RedactingFilter().filter(record)
    output = RedactingFormatter().format(record)
    assert token not in output
    assert 'user:pass' not in output


@pytest.mark.parametrize('headers', [
    ['mx.attacker.com; dkim=pass header.d=famapp.in; spf=pass'],
    ['mx.attacker.com; dkim=pass header.d=famapp.in; spf=pass', 'mx.google.com; dkim=none; spf=softfail'],
    ['mx.google.com; dkim=pass; spf=pass'],
    ['mx.google.com; dkim=pass header.d=attacker.com; spf=pass'],
    ['mx.google.com; dkim=pass header.d=famapp.in; spf=fail; dmarc=pass'],
    ['mx.google.com; dkim=pass header.d=famapp.in; spf=pass'] * 2,
])
def test_gmail_auth_cannot_borrow_upstream_pass(headers):
    msg = email.message.Message()
    for header in headers:
        msg['Authentication-Results'] = header
    assert not _has_verified_dkim_and_auth(msg, 'famapp.in')


def test_gmail_accepts_single_aligned_result():
    msg = email.message.Message()
    msg['Authentication-Results'] = 'mx.google.com; dkim=pass header.d=famapp.in; spf=pass'
    assert _has_verified_dkim_and_auth(msg, 'famapp.in')


@pytest.mark.asyncio
async def test_unrelated_mail_does_not_abort_retry():
    service = GmailService(user='test@example.com', app_password='dummy', auto_verify=True, retry_delay=0.001)
    with patch.object(service, '_fetch_recent_famapp_emails', return_value=([b'Subject: old receipt\n\nother UTR'], None, 1)), \
         patch.object(service, '_is_valid_fampay_credit_email', return_value=(False, 'UTR mismatch in FamApp email.')) as validate:
        ok, reason = await service.verify_utr_payment('123456789012', 19)
    assert not ok
    assert 'not received yet' in reason
    assert validate.call_count == 2


@pytest.mark.asyncio
async def test_redirect_blocked_before_second_request(monkeypatch):
    class Response:
        status = 302
        headers = {'Location': 'http://169.254.169.254/latest/meta-data/'}
    class Session:
        calls = 0
        @asynccontextmanager
        async def request(self, *args, **kwargs):
            self.calls += 1
            assert kwargs['allow_redirects'] is False
            yield Response()
    session = Session()
    monkeypatch.setattr('utils.http_client.is_safe_url', lambda url: url.startswith('https://public.test'))
    with pytest.raises(ValueError, match='Unsafe'):
        async with _safe_response(session, 'GET', 'https://public.test/file'):
            pytest.fail('redirect must not be yielded')
    assert session.calls == 1


@pytest.mark.asyncio
async def test_connector_rejects_rebound_dns():
    with patch('aiohttp.resolver.ThreadedResolver.resolve', AsyncMock(return_value=[{'host': '127.0.0.1'}])):
        with pytest.raises(OSError, match='Non-public'):
            await PublicResolver().resolve('cdn.example')


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', ['size', 'cancel', 'callback'])
async def test_partial_downloads_removed(tmp_path, monkeypatch, failure):
    class Response:
        status = 200
        headers = {'Content-Length': 'not-a-number'}
        content = AsyncMock()
    response = Response()
    response.content.read.side_effect = [b'abc', asyncio.CancelledError()] if failure == 'cancel' else [b'abc', b'def', b'']
    @asynccontextmanager
    async def safe(*args, **kwargs):
        yield response
    monkeypatch.setattr('utils.http_client._safe_response', safe)
    monkeypatch.setattr('utils.http_client.http_client.get_session', AsyncMock())
    path = tmp_path / 'partial.bin'
    if failure == 'cancel':
        with pytest.raises(asyncio.CancelledError):
            await stream_url_to_file('https://public.test', path)
    else:
        ok, _ = await stream_url_to_file('https://public.test', path, max_bytes=4 if failure == 'size' else 0,
                                        on_chunk=(lambda *args: False) if failure == 'callback' else None)
        assert not ok
    assert not path.exists()


@pytest.mark.asyncio
async def test_failed_carousel_releases_aggregate_budget(tmp_path, monkeypatch):
    monkeypatch.setattr('utils.http_client.probe_content_length', AsyncMock(return_value=0))
    async def stream(url, path, **kwargs):
        path.write_bytes(b'1234')
        await kwargs['on_chunk'](4, 4, 0)
        return url.endswith('good'), 4
    monkeypatch.setattr('utils.http_client.stream_url_to_file', stream)
    result = await download_carousel_batch([{'url': 'https://test/bad'}, {'url': 'https://test/good'}],
                                          tmp_path, concurrency=1, max_total_bytes=4)
    assert len(result) == 1
    assert result[0]['url'].endswith('good')


def test_module_loggers_reach_redacted_root_handler(tmp_path):
    from utils.logger import setup_logger
    root = logging.getLogger()
    previous = list(root.handlers)
    previous_level = root.level
    root.handlers = []
    try:
        target = tmp_path / 'audit.log'
        setup_logger('music_bot', target)
        logging.getLogger('services.audit_probe').error('URL https://api.telegram.org/bot%s/getMe', '123456789:' + 'A' * 35)
        output = target.read_text()
        assert 'services.audit_probe' in output
        assert 'A' * 35 not in output
        assert 'REDACTED' in output
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers = previous
        root.setLevel(previous_level)
