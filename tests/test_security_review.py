from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiogram.types import CallbackQuery, InlineQuery, User
from handlers.payment import cb_cancel_order, cb_recheck_utr
from handlers.start import get_welcome_text
from services.gmail_service import GmailService
from utils.rate_limiter import ThrottlingMiddleware


def test_welcome_escapes_name():
    text = get_welcome_text('<a href="https://evil.test">Admin</a>')
    assert '<a href=' not in text
    assert '&lt;a href=' in text


def test_email_text_cannot_approve_payment():
    with patch('services.gmail_service.imaplib.IMAP4_SSL') as connect:
        ok, reason = GmailService('test@example.com', 'password', auto_verify=False)._sync_check_utr('123456789012', 19)
    assert not ok
    assert 'Manual' in reason
    connect.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('handler,data', [(cb_cancel_order, 'cancel_order:other'), (cb_recheck_utr, 'recheck_utr:other:123456789012')])
async def test_other_users_cannot_act_on_order(handler, data):
    callback = MagicMock(spec=CallbackQuery)
    callback.message = None
    callback.data = data
    callback.from_user = User(id=123, is_bot=False, first_name='Test')
    callback.answer = AsyncMock()
    state = AsyncMock()
    with patch('handlers.payment.db.get_order', AsyncMock(return_value={'telegram_id': 456, 'status': 'paid'})), patch('handlers.payment.db.cancel_order', AsyncMock()) as cancel, patch('handlers.payment.fulfill_paid_order', AsyncMock()) as fulfill:
        await handler(callback, state)
    cancel.assert_not_called()
    fulfill.assert_not_called()
    state.clear.assert_not_called()
    callback.answer.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('data', ['vdl:video:720p', 'adl:video:mp3:320', 'dosearch:test', 'coupon:redeem'])
async def test_expensive_callbacks_are_throttled(data):
    callback = MagicMock(spec=CallbackQuery)
    callback.message = None
    callback.data = data
    callback.from_user = User(id=123, is_bot=False, first_name='Test')
    callback.answer = AsyncMock()
    handler = AsyncMock()
    with patch('database.db.is_user_blocked', AsyncMock(return_value=False)), patch('utils.rate_limiter.rate_limiter.is_rate_limited', AsyncMock(return_value=(True, 2))):
        await ThrottlingMiddleware()(handler, callback, {})
    handler.assert_not_called()
    callback.answer.assert_awaited_once()


@pytest.mark.asyncio
async def test_inline_queries_are_throttled_and_blocked():
    """HIGH-1: Verify InlineQuery events pass blocked-user and search rate limits."""
    inline = MagicMock(spec=InlineQuery)
    inline.from_user = User(id=777123, is_bot=False, first_name='InlineUser')
    inline.query = 'lofi chill beats'
    inline.answer = AsyncMock()
    handler = AsyncMock()

    # 1. Rate-limited inline search returns empty non-cached response without hitting handler
    with patch('database.db.is_user_blocked', AsyncMock(return_value=False)), patch(
        'utils.rate_limiter.inline_rate_limiter.is_rate_limited', AsyncMock(return_value=(True, 12.0))
    ):
        await ThrottlingMiddleware()(handler, inline, {})
    handler.assert_not_called()
    inline.answer.assert_awaited_once_with([], cache_time=1, is_personal=True)

    # 2. Short (<2 char) inline prompt bypasses expensive search limiter cleanly
    inline.query = ''
    inline.answer.reset_mock()
    with patch('database.db.is_user_blocked', AsyncMock(return_value=False)), patch(
        'utils.rate_limiter.inline_rate_limiter.is_rate_limited', AsyncMock(return_value=(True, 12.0))
    ):
        await ThrottlingMiddleware()(handler, inline, {})
    handler.assert_awaited_once()

    # 3. Blocked user inline query is stopped cleanly
    handler.reset_mock()
    inline.query = 'song'
    with patch('database.db.is_user_blocked', AsyncMock(return_value=True)):
        await ThrottlingMiddleware()(handler, inline, {})
    handler.assert_not_called()
    inline.answer.assert_awaited_once_with([], cache_time=5, is_personal=True)


@pytest.mark.asyncio
async def test_payment_abuse_ban_persists_across_restart(tmp_path):
    """MED-3: Verify PaymentAbuseGuard bans persist in SQLite across fresh instances."""
    from database import Database
    from utils.rate_limiter import PaymentAbuseGuard

    test_db = Database(tmp_path / 'persist_bans.sqlite3')
    await test_db.init_db()

    uid = 445566
    guard1 = PaymentAbuseGuard(max_points=6, window_seconds=60.0, ban_seconds=600.0, db_backend=test_db)
    await guard1.record_failed_attempt(uid, weight=3)
    assert await guard1.record_failed_attempt(uid, weight=3) is True

    # Simulate process restart with empty in-memory state
    guard2 = PaymentAbuseGuard(max_points=6, window_seconds=60.0, ban_seconds=600.0, db_backend=test_db)
    is_banned, msg = await guard2.check_payment_allowed(uid)
    assert is_banned is True
    assert 'Payment Verification Restricted' in msg

    await guard2.clear_user(uid)
    guard3 = PaymentAbuseGuard(max_points=6, window_seconds=60.0, ban_seconds=600.0, db_backend=test_db)
    still_banned, _ = await guard3.check_payment_allowed(uid)
    assert still_banned is False


def test_redacting_formatter_scrubs_secrets_in_tracebacks():
    """MED-4: Verify RedactingFormatter masks bot tokens and secrets inside exc_info tracebacks."""
    import logging
    from utils.logger import RedactingFormatter, RedactingFilter

    secret_pw = 'vzhzmssdveeniekk'
    fake_token = '123456789:ABCdefGHIjklMNOpqrsTUVwxyz123456789'
    formatter = RedactingFormatter(secrets=(fake_token, secret_pw))
    filt = RedactingFilter(token_to_mask=fake_token, extra_secrets=(secret_pw,))

    try:
        raise RuntimeError(f'IMAP login failed for pw={secret_pw} token={fake_token}')
    except RuntimeError:
        import sys
        record = logging.LogRecord(
            name='test',
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg='Delivery failed',
            args=(),
            exc_info=sys.exc_info(),
        )
        filt.filter(record)
        rendered = formatter.format(record)

    assert secret_pw not in rendered
    assert fake_token not in rendered
    assert '[REDACTED_SECRET]' in rendered
    assert '[REDACTED_BOT_TOKEN]' in rendered


@pytest.mark.asyncio
async def test_payment_callback_handles_missing_from_user_safely():
    """HIGH-2: Verify order callbacks reject safely when from_user is None."""
    callback = MagicMock(spec=CallbackQuery)
    callback.from_user = None
    callback.data = 'cancel_order:ORD123'
    callback.answer = AsyncMock()
    state = AsyncMock()
    with patch('handlers.payment.db.get_order', AsyncMock(return_value={'telegram_id': 10, 'status': 'pending'})):
        await cb_cancel_order(callback, state)
    callback.answer.assert_awaited_once()
    state.clear.assert_not_called()


@pytest.mark.asyncio
async def test_media_service_rejects_over_198gb_with_coming_soon_warning(tmp_path):
    """LOW-2: Verify explicit yt-dlp max_filesize guard and 1.98 GB warning message."""
    from config import MAX_DOWNLOAD_SIZE_BYTES
    from services.media_service import MediaService, MediaFileTooLargeError

    svc = MediaService(temp_base=tmp_path)
    video_id = 'dQw4w9WgXcQ'
    video_url = f'https://www.youtube.com/watch?v={video_id}'

    # 1. Pre-flight cached metadata check aborts >1.98 GB stream before downloading
    svc._set_cached_raw_info(
        video_id,
        {
            'title': 'Huge 4K Concert',
            'formats': [
                {'vcodec': 'avc1', 'acodec': 'none', 'height': 2160, 'filesize': MAX_DOWNLOAD_SIZE_BYTES + 50_000_000},
                {'vcodec': 'none', 'acodec': 'mp4a', 'filesize': 20_000_000},
            ],
        },
    )
    with patch.object(svc, '_sync_download') as sync_dl:
        ok, res, err, job_dir = await svc.process_video(video_url, '2160p')
    sync_dl.assert_not_called()
    assert not ok and res is None
    assert '1.98 GB' in err
    assert 'coming soon' in err.lower()
    svc.cleanup_job_dir(job_dir)

    # 2. Live progress hook aborts if unknown stream reports >1.98 GB mid-download
    hook = svc._make_size_progress_hook()
    with pytest.raises(MediaFileTooLargeError):
        hook({'status': 'downloading', 'total_bytes': MAX_DOWNLOAD_SIZE_BYTES + 1024})

    # 3. _sync_download raises MediaFileTooLargeError immediately if yt-dlp logs max-filesize abort
    with patch('services.media_service.yt_dlp.YoutubeDL') as ydl_cls, patch(
        'services.media_service.youtube_proxy_manager.get_proxies', return_value=['http://1.2.3.4:8080']
    ):
        def fake_dl(urls):
            logger_obj = ydl_cls.call_args.args[0].get('logger')
            logger_obj.info('[download] File is larger than max-filesize (2200000000 > 2076180480). Aborting.')
        ydl_cls.return_value.__enter__.return_value.download.side_effect = fake_dl
        with pytest.raises(MediaFileTooLargeError):
            svc._sync_download({'max_filesize': MAX_DOWNLOAD_SIZE_BYTES}, video_url)

    # 4. process_video passes max_filesize in ydl_opts and handles MediaFileTooLargeError cleanly
    svc._raw_info_cache.clear()
    captured_opts = {}
    def capture_sync_dl(ydl_opts, *args, **kwargs):
        captured_opts.update(ydl_opts)
        raise MediaFileTooLargeError('too large')
    with patch.object(svc, '_sync_download', side_effect=capture_sync_dl):
        ok2, _, err2, job_dir2 = await svc.process_video(video_url, '1080p')
    assert captured_opts['max_filesize'] == MAX_DOWNLOAD_SIZE_BYTES
    assert not ok2
    assert 'coming soon' in err2.lower()
    svc.cleanup_job_dir(job_dir2)


@pytest.mark.asyncio
async def test_rate_limiter_and_guards_prune_stale_entries():
    """LOW-3: Verify in-memory rate-limiter, LinkSpamGuard, and PaymentAbuseGuard bound memory."""
    import time
    from utils.rate_limiter import UserRateLimiter, LinkSpamGuard, PaymentAbuseGuard

    limiter = UserRateLimiter(max_requests=5, window_seconds=10, max_tracked_users=100)
    spam_guard = LinkSpamGuard(cooldown_seconds=6.0, max_tracked_users=100)
    pay_guard = PaymentAbuseGuard(max_points=6, window_seconds=10.0, ban_seconds=10.0, alert_cooldown=10.0, persist=False)

    with patch('utils.vip_manager.vip_manager.is_vip', AsyncMock(return_value=False)):
        await limiter.is_rate_limited(101)
        await limiter.is_rate_limited(102)
        await spam_guard.check_link_spam(201)
        await pay_guard.record_failed_attempt(301, weight=1)
        await pay_guard.should_send_admin_alert(301)

    assert len(limiter._user_requests) == 2
    assert len(spam_guard._last_link_time) == 1
    assert len(pay_guard._events) == 1

    future = time.time() + 4000.0
    assert limiter.prune_stale(now=future) == 2
    assert len(limiter._user_requests) == 0
    assert len(limiter._user_locks) == 0

    assert spam_guard.prune_stale(now=future) >= 1
    assert len(spam_guard._last_link_time) == 0
    assert len(spam_guard._user_locks) == 0

    assert pay_guard.prune_stale(now=future) >= 2
    assert len(pay_guard._events) == 0
    assert len(pay_guard._user_locks) == 0


@pytest.mark.asyncio
async def test_queue_loop_recovers_from_unexpected_exceptions():
    """LOW-4: Verify DownloadQueueManager._queue_loop survives transient exceptions cleanly."""
    import asyncio
    from utils.queue_manager import DownloadQueueManager, QueueItem

    qm = DownloadQueueManager(max_downloads=1, max_uploads=1)
    msg = MagicMock()
    msg.edit_text = AsyncMock()
    item = QueueItem(user_id=1234, media_title='Test Track', status_msg=msg)
    qm._waiting_queue.append(item)
    qm._waiters_event.set()

    done_event = asyncio.Event()
    calls = 0
    orig_sort = qm._sort_queue
    real_sleep = asyncio.sleep

    def flaky_sort():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError('transient glitch')
        done_event.set()
        return orig_sort()

    async def _fast_sleep(*_args, **_kwargs):
        await real_sleep(0)

    with patch.object(qm, '_sort_queue', side_effect=flaky_sort), patch(
        'utils.queue_manager.asyncio.sleep', new=_fast_sleep
    ):
        task = asyncio.create_task(qm._queue_loop())
        await asyncio.wait_for(done_event.wait(), timeout=2.0)
        await real_sleep(0.02)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert calls >= 2
    assert msg.edit_text.await_count >= 1
