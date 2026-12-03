"""
Regression tests for P0/P1 reliability, concurrency, privacy, and payment safety fixes.
"""
import asyncio
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from database import Database
from handlers.history import cmd_history
from handlers.payment import fulfill_paid_order
from utils.disk_cleaner import (
    cleanup_dir_async,
    purge_stale_temp_files,
    register_active_job_dir,
)
from utils.queue_manager import DownloadQueueManager
from utils.vip_manager import PRIORITY_ADMIN, PRIORITY_FREE, vip_manager


@pytest.mark.asyncio
async def test_mark_order_paid_rejects_expired_and_duplicate_utr_no_fallback(tmp_path):
    """P0: mark_order_paid must reject expired orders and conflicting UTRs instead of overriding status."""
    test_db = Database(db_path=tmp_path / "pay.db")
    await test_db.init_db()
    await test_db.add_or_update_user(101, "buyer", "Buyer")

    # 1. Expired order cannot be marked paid (with or without UTR)
    exp_id = await test_db.create_order(telegram_id=101, order_type="sub_go", amount_inr=35.0)
    past = (datetime.now(timezone.utc) - timedelta(minutes=20)).strftime("%Y-%m-%d %H:%M:%S")
    async with test_db._get_connection() as conn:
        await conn.execute("UPDATE orders SET expires_at = ? WHERE order_id = ?", (past, exp_id))
        await conn.commit()

    assert await test_db.mark_order_paid(exp_id, "123456789012") is None
    assert await test_db.mark_order_paid(exp_id) is None
    assert await test_db.get_user_subscription(101) is None

    # 2. Duplicate UTR on a second order must return None rather than falling back to legacy update
    ord1 = await test_db.create_order(telegram_id=101, order_type="single_1080", amount_inr=27.0)
    ord2 = await test_db.create_order(telegram_id=101, order_type="single_1080", amount_inr=27.0)
    shared_utr = "999888777666"
    assert (await test_db.mark_order_paid(ord1, shared_utr))["status"] == "paid"
    assert await test_db.mark_order_paid(ord2, shared_utr) is None
    ord2_row = await test_db.get_order(ord2)
    assert ord2_row["status"] == "pending"


@pytest.mark.asyncio
async def test_claim_order_fulfillment_and_fulfill_once(tmp_path):
    """P0: Concurrent fulfill_paid_order calls only deliver once per paid order."""
    test_db = Database(db_path=tmp_path / "fulfill.db")
    await test_db.init_db()
    await test_db.add_or_update_user(202, "vip", "VIP")
    order_id = await test_db.create_order(
        telegram_id=202,
        order_type="single_1080",
        amount_inr=27.0,
        media_id="vid_xyz",
        quality="1080p",
    )
    paid = await test_db.mark_order_paid(order_id, "111222333444")
    assert paid["status"] == "paid"

    msg = MagicMock()
    msg.answer = AsyncMock()
    pipeline_mock = AsyncMock()

    with patch("handlers.payment.db", test_db), patch(
        "handlers.video.execute_video_download_pipeline", pipeline_mock
    ):
        await asyncio.gather(
            fulfill_paid_order(msg, dict(paid)),
            fulfill_paid_order(msg, dict(paid)),
        )

    assert pipeline_mock.await_count == 1
    fresh = await test_db.get_order(order_id)
    assert fresh["fulfilled_at"] is not None


@pytest.mark.asyncio
async def test_admin_upload_release_does_not_corrupt_slot_counter():
    """P1: Releasing after an Admin upload bypass must not decrement another user's active upload count."""
    qm = DownloadQueueManager(max_downloads=2, max_uploads=1)

    async def _fake_prio(uid: int) -> int:
        return PRIORITY_ADMIN if uid == 999 else PRIORITY_FREE

    with patch("config.ADMIN_IDS", [999]), patch.object(
        vip_manager, "get_user_priority", side_effect=_fake_prio
    ):
        # Normal user acquires the single counted upload slot
        await qm.acquire_upload_slot(100)
        assert qm._active_uploads == 1

        # Second normal user blocks waiting for the slot
        waiter = asyncio.create_task(qm.acquire_upload_slot(101))
        await asyncio.sleep(0.02)
        assert not waiter.done()

        # Admin uploads (bypassed) and releases: must NOT touch _active_uploads or wake user 101!
        await qm.acquire_upload_slot(999)
        await qm._release_upload_async(999)
        await asyncio.sleep(0.02)
        assert qm._active_uploads == 1
        assert not waiter.done()

        # Releasing user 100 wakes user 101 cleanly
        await qm._release_upload_async(100)
        await asyncio.wait_for(waiter, timeout=1.0)
        assert qm._active_uploads == 1
        await qm._release_upload_async(101)
        assert qm._active_uploads == 0


@pytest.mark.asyncio
async def test_concurrent_last_quota_unit_only_claimed_once(tmp_path):
    """P1: Two concurrent video requests for the final daily quota unit must allow exactly 1 claim."""
    test_db = Database(db_path=tmp_path / "quota.db")
    await test_db.init_db()
    await test_db.add_or_update_user(303, "subuser", "Sub")
    await test_db.activate_subscription(303, "go", custom_days=7)  # 20/day

    # Burn daily_video_limit - 1 units leaving exactly 1 remaining
    async with test_db._get_connection() as conn:
        await conn.execute(
            "UPDATE user_subscriptions SET today_video_used = daily_video_limit - 1 WHERE telegram_id = 303"
        )
        await conn.commit()

    results = await asyncio.gather(
        test_db.use_subscription_video_quota(303),
        test_db.use_subscription_video_quota(303),
        test_db.use_subscription_video_quota(303),
    )
    assert results.count(True) == 1
    assert results.count(False) == 2

    sub = await test_db.get_user_subscription(303)
    assert sub["today_used"] == sub["daily_limit"]
    assert sub["today_remaining"] == 0


@pytest.mark.asyncio
async def test_history_in_group_routes_to_dm_only():
    """P1: /history inside a group chat sends history via private DM instead of posting publicly in group."""
    msg = MagicMock()
    msg.from_user = MagicMock(id=505)
    msg.chat = MagicMock(id=-100999, type="supergroup")
    msg.answer = AsyncMock()
    msg.bot = MagicMock()
    msg.bot.send_message = AsyncMock(return_value=MagicMock(message_id=42))

    with patch("handlers.history.render_user_history", AsyncMock(return_value="<b>My Secret</b>")), patch(
        "utils.selection_session.selection_session_manager.register_session", AsyncMock()
    ):
        await cmd_history(msg)

    msg.bot.send_message.assert_awaited_once()
    dm_kwargs = msg.bot.send_message.await_args.kwargs
    assert dm_kwargs["chat_id"] == 505
    assert "My Secret" in dm_kwargs["text"]
    msg.answer.assert_awaited_once()
    assert "My Secret" not in msg.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_low_disk_cleaner_skips_active_job_directory(tmp_path):
    """P1: Active job directories must not be pruned by low-disk sweep even if older than max_age."""
    active_dir = tmp_path / "job_active_999"
    stale_dir = tmp_path / "job_abandoned_111"
    active_dir.mkdir()
    stale_dir.mkdir()

    active_file = active_dir / "ready_upload.mp4"
    stale_file = stale_dir / "orphan.mp4"
    active_file.write_bytes(b"keep-me")
    stale_file.write_bytes(b"delete-me")

    old_ts = time.time() - 300  # 5 minutes old (> 120s low-disk sweep)
    os.utime(active_file, (old_ts, old_ts))
    os.utime(active_dir, (old_ts, old_ts))
    os.utime(stale_file, (old_ts, old_ts))
    os.utime(stale_dir, (old_ts, old_ts))

    register_active_job_dir(active_dir)
    try:
        pruned = purge_stale_temp_files(temp_dir=tmp_path, max_age=120)
        assert pruned == 1
        assert active_dir.exists()
        assert active_file.exists()
        assert not stale_dir.exists()
    finally:
        await cleanup_dir_async(active_dir)

    assert not active_dir.exists()


@pytest.mark.asyncio
async def test_instagram_and_twitter_preserve_original_max_quality(tmp_path):
    """Instagram and X must select highest uploaded resolution/bitrate without 1080p downscaling."""
    from services.instagram_service import InstagramService
    from services.twitter_service import TwitterService

    ig = InstagramService(temp_base=tmp_path / "ig")
    payload = {
        "items": [
            {
                "video_versions": [
                    {"width": 720, "height": 1280, "url": "https://cdn.ig/720.mp4"},
                    {"width": 2160, "height": 3840, "url": "https://cdn.ig/4k.mp4"},
                    {"width": 1080, "height": 1920, "url": "https://cdn.ig/1080.mp4"},
                ]
            }
        ]
    }
    parsed_ig = ig._parse_instagram_json_payload(payload)
    assert parsed_ig[0]["url"] == "https://cdn.ig/4k.mp4"

    # Single video download must NOT invoke cap_video_to_1080p
    tracker = MagicMock()
    job_dir = tmp_path / "ig_job"
    job_dir.mkdir()

    async def _fake_dl(url, dest_path, tracker=None):
        dest_path.write_bytes(b"original-4k-bytes")
        return True

    with patch.object(ig, "download_file", side_effect=_fake_dl), patch(
        "services.ffmpeg_service.ffmpeg_service.cap_video_to_1080p", AsyncMock()
    ) as cap_mock:
        res = await ig.download_all_media(parsed_ig, job_dir, tracker=tracker)
    assert len(res) == 1
    assert cap_mock.await_count == 0

    # Twitter picks highest bitrate variant from fxtwitter and highest resolution from yt-dlp fallback
    tw = TwitterService(temp_base=tmp_path / "tw")
    ok, items, _ = tw._parse_fxtwitter_response({
        "code": 200,
        "tweet": {
            "media": {
                "videos": [
                    {
                        "type": "video",
                        "url": "https://video.twimg.com/720.mp4",
                        "variants": [
                            {"content_type": "video/mp4", "bitrate": 832000, "url": "https://video.twimg.com/720.mp4"},
                            {"content_type": "video/mp4", "bitrate": 10368000, "url": "https://video.twimg.com/4k.mp4"},
                        ],
                    }
                ]
            }
        },
    })
    assert ok is True
    assert items[0]["url"] == "https://video.twimg.com/4k.mp4"


@pytest.mark.asyncio
async def test_light_pass_gates_4k_and_donate_minimum_4_inr(tmp_path):
    """Light ₹9 pass covers 1080p only (not 2160p), and Donate requires >= ₹4 INR before generating QR."""
    from handlers.payment import (
        cb_donate_preset_amount,
        fulfill_paid_order,
        handle_custom_donate_amount,
    )
    from handlers.states import UserStates
    from handlers.video import cb_start_video_download

    test_db = Database(db_path=tmp_path / "tiers_donate.db")
    await test_db.init_db()
    await test_db.add_or_update_user(707, "donor", "Donor")
    await test_db.activate_subscription(707, "go")  # ₹9 Light 1080p tier

    # Light Pass user clicking 2160p must see Pro 4K / Max VIP upgrade paywall without deducting quota
    cb_4k = MagicMock()
    cb_4k.data = "vdl:dQw4w9WgXcQ:2160p"
    cb_4k.from_user = MagicMock(id=707)
    cb_4k.bot = MagicMock()
    cb_4k.answer = AsyncMock()
    cb_4k.message = MagicMock()
    cb_4k.message.chat = MagicMock(id=707)
    cb_4k.message.message_id = 11
    cb_4k.message.edit_text = AsyncMock()

    with patch("handlers.video.db", test_db), patch(
        "utils.selection_session.selection_session_manager.enforce_session_validity", AsyncMock(return_value=True)
    ), patch(
        "utils.selection_session.selection_session_manager.register_session", AsyncMock()
    ):
        await cb_start_video_download(cb_4k)

    edit_txt = cb_4k.message.edit_text.await_args.kwargs["text"]
    assert "₹19" in edit_txt and "60 premium videos" in edit_txt
    assert (await test_db.get_user_subscription(707))["today_used"] == 0

    # Donation under ₹4 (< 4) must NOT create order or send QR
    msg_low = MagicMock()
    msg_low.text = "3"
    msg_low.from_user = MagicMock(id=707)
    msg_low.answer = AsyncMock()
    msg_low.answer_photo = AsyncMock()
    state = AsyncMock()

    with patch("handlers.payment.db", test_db):
        await handle_custom_donate_amount(msg_low, state)

    assert msg_low.answer_photo.await_count == 0
    assert "Minimum donation" in msg_low.answer.await_args.args[0]

    # Donation of ₹4 generates FamPay UPI QR and creates donate order cleanly
    msg_ok = MagicMock()
    msg_ok.text = "4"
    msg_ok.from_user = MagicMock(id=707)
    msg_ok.chat = MagicMock(id=707)
    msg_ok.bot = MagicMock()
    msg_ok.answer_photo = AsyncMock(return_value=MagicMock(message_id=99))

    with patch("handlers.payment.db", test_db), patch(
        "utils.selection_session.selection_session_manager.register_session", AsyncMock()
    ):
        await handle_custom_donate_amount(msg_ok, state)

    state.clear.assert_awaited()
    assert msg_ok.answer_photo.await_count == 1
    assert "₹4.00" in msg_ok.answer_photo.await_args.kwargs["caption"]

    # Preset callback ₹10 creates order + fulfills thank-you message
    cb_preset = MagicMock()
    cb_preset.data = "donate_amt:10"
    cb_preset.from_user = MagicMock(id=707)
    cb_preset.bot = MagicMock()
    cb_preset.answer = AsyncMock()
    cb_preset.message = MagicMock()
    cb_preset.message.chat = MagicMock(id=707)
    cb_preset.message.delete = AsyncMock()
    cb_preset.message.answer_photo = AsyncMock(return_value=MagicMock(message_id=100))

    with patch("handlers.payment.db", test_db), patch(
        "utils.selection_session.selection_session_manager.register_session", AsyncMock()
    ):
        await cb_donate_preset_amount(cb_preset, state)

    assert cb_preset.message.answer_photo.await_count == 1

    # Fulfilling donate order sends thank-you without failing on missing media_id
    d_order_id = await test_db.create_order(telegram_id=707, order_type="donate", amount_inr=10.0)
    paid_d = await test_db.mark_order_paid(d_order_id, "555666777888")
    thank_msg = MagicMock()
    thank_msg.answer = AsyncMock()
    with patch("handlers.payment.db", test_db):
        await fulfill_paid_order(thank_msg, paid_d)
    assert "Thank You for Donating" in thank_msg.answer.await_args.args[0]


def _make_raw_famapp_email(
    *,
    from_hdr: str = "FamApp <no-reply@famapp.in>",
    auth_hdr: str = "mx.google.com; dkim=pass header.i=@famapp.in header.d=famapp.in; spf=pass",
    subject: str = "You received ₹19.0 in your FamX account",
    body_html: str = "<p>Hey Chandan, You have successfully received ₹19.00</p><p>UTR : 669916217795</p>",
    date_dt: Optional[datetime] = None,
) -> bytes:
    from email.message import EmailMessage
    from email.utils import format_datetime

    msg = EmailMessage()
    msg["From"] = from_hdr
    msg["To"] = "merchant@example.com"
    msg["Subject"] = subject
    msg["Date"] = format_datetime(date_dt or datetime.now(timezone.utc))
    if auth_hdr:
        msg["Authentication-Results"] = auth_hdr
    msg.set_content("FamApp notification")
    msg.add_alternative(body_html, subtype="html")
    return msg.as_bytes()


def test_gmail_famapp_auto_verify_strict_security():
    """FamApp Gmail verifier accepts valid DKIM incoming credits and rejects spoofs, outgoing txns, and stale emails."""
    from services.gmail_service import GmailService

    svc = GmailService("bot@gmail.com", "abcd efgh ijkl mnop", auto_verify=True)
    now_utc = datetime.now(timezone.utc)
    order_created = (now_utc - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")

    # 1. Legitimate DKIM-verified FamApp incoming credit passes
    good_raw = _make_raw_famapp_email(date_dt=now_utc)
    ok, _ = svc._is_valid_fampay_credit_email(good_raw, "669916217795", 19.0, order_created)
    assert ok is True

    # 2. Display-name spoof from attacker domain is rejected
    spoof_from = _make_raw_famapp_email(from_hdr='"no-reply@famapp.in" <attacker@evil.com>', date_dt=now_utc)
    ok, _ = svc._is_valid_fampay_credit_email(spoof_from, "669916217795", 19.0, order_created)
    assert ok is False

    # 3. Missing or failing DKIM header is rejected
    no_dkim = _make_raw_famapp_email(auth_hdr="mx.google.com; dkim=fail; spf=fail", date_dt=now_utc)
    ok, _ = svc._is_valid_fampay_credit_email(no_dkim, "669916217795", 19.0, order_created)
    assert ok is False

    # 4. Outgoing payment receipt ("Your payment of ₹19.0 is successful / successfully paid") is rejected
    outgoing = _make_raw_famapp_email(
        subject="Your payment of ₹19.0 is successful",
        body_html="<p>Hey Chandan, You have successfully paid ₹19.00</p><p>UTR : 669916217795</p>",
        date_dt=now_utc,
    )
    ok, _ = svc._is_valid_fampay_credit_email(outgoing, "669916217795", 19.0, order_created)
    assert ok is False

    # 5. Wrong amount or predated email rejected
    wrong_amt = _make_raw_famapp_email(
        subject="You received ₹9.0 in your FamX account",
        body_html="<p>You have successfully received ₹9.00</p><p>UTR : 669916217795</p>",
        date_dt=now_utc,
    )
    ok, _ = svc._is_valid_fampay_credit_email(wrong_amt, "669916217795", 19.0, order_created)
    assert ok is False

    stale_mail = _make_raw_famapp_email(date_dt=now_utc - timedelta(minutes=15))
    ok, _ = svc._is_valid_fampay_credit_email(stale_mail, "669916217795", 19.0, order_created)
    assert ok is False


@pytest.mark.asyncio
async def test_gmail_bulk_concurrent_queue_coalesces_imap_connections(monkeypatch):
    """Concurrent UTR checks queue behind a single IMAP batch snapshot instead of hitting Gmail 15 times."""
    import services.gmail_service as gs

    now_utc = datetime.now(timezone.utc)
    order_created = (now_utc - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")
    batch_size = 15
    raw_by_id = {}
    targets = []
    for i in range(batch_size):
        utr = f"6699162177{i:02d}"
        amt = float(4 + i)
        msg_id = str(i + 1).encode()
        raw_by_id[msg_id] = _make_raw_famapp_email(
            subject=f"You received ₹{amt:.1f} in your FamX account",
            body_html=f"<p>You have successfully received ₹{amt:.2f}</p><p>UTR : {utr}</p>",
            date_dt=now_utc,
        )
        targets.append((utr, amt))

    calls = {"imap_logins": 0}

    class FakeIMAP:
        def __init__(self, host, port, timeout=10):
            calls["imap_logins"] += 1

        def login(self, user, password):
            return "OK", [b"Logged in"]

        def select(self, mailbox, readonly=True):
            return "OK", [b"15"]

        def search(self, charset, *criteria):
            return "OK", [b" ".join(raw_by_id.keys())]

        def fetch(self, msg_id, parts):
            return "OK", [(b"1 (RFC822)", raw_by_id[msg_id])]

        def close(self):
            return "OK", []

        def logout(self):
            return "BYE", []

    monkeypatch.setattr(gs.imaplib, "IMAP4_SSL", FakeIMAP)
    svc = gs.GmailService(
        "bot@gmail.com",
        "abcd efgh ijkl mnop",
        auto_verify=True,
        batch_cache_ttl=4.0,
        retry_delay=0.02,
    )

    results = await asyncio.gather(
        *(svc.verify_utr_payment(utr, amt, order_created) for utr, amt in targets)
    )
    assert all(ok for ok, _ in results)
    assert calls["imap_logins"] == 1


@pytest.mark.asyncio
async def test_gmail_delayed_email_auto_retries_once(monkeypatch):
    """Queued requests whose FamApp alert arrives slightly late coalesce into 1 automatic retry fetch."""
    import services.gmail_service as gs

    now_utc = datetime.now(timezone.utc)
    order_created = (now_utc - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")
    targets = [(f"7788990011{i:02d}", float(10 + i)) for i in range(3)]
    raw_by_id = {
        str(i + 1).encode(): _make_raw_famapp_email(
            subject=f"You received ₹{amt:.1f} in your FamX account",
            body_html=f"<p>You have successfully received ₹{amt:.2f}</p><p>UTR : {utr}</p>",
            date_dt=now_utc,
        )
        for i, (utr, amt) in enumerate(targets)
    }

    calls = {"imap_logins": 0}

    class DelayedFakeIMAP:
        def __init__(self, host, port, timeout=10):
            calls["imap_logins"] += 1
            self.attempt = calls["imap_logins"]

        def login(self, user, password):
            return "OK", [b"Logged in"]

        def select(self, mailbox, readonly=True):
            return "OK", [b"3"]

        def search(self, charset, *criteria):
            if self.attempt == 1:
                return "OK", [b""]
            return "OK", [b" ".join(raw_by_id.keys())]

        def fetch(self, msg_id, parts):
            return "OK", [(b"1 (RFC822)", raw_by_id[msg_id])]

        def close(self):
            return "OK", []

        def logout(self):
            return "BYE", []

    monkeypatch.setattr(gs.imaplib, "IMAP4_SSL", DelayedFakeIMAP)
    svc = gs.GmailService(
        "bot@gmail.com",
        "abcd efgh ijkl mnop",
        auto_verify=True,
        batch_cache_ttl=4.0,
        retry_delay=0.05,
    )

    results = await asyncio.gather(
        *(svc.verify_utr_payment(utr, amt, order_created) for utr, amt in targets)
    )
    assert all(ok for ok, _ in results)
    assert calls["imap_logins"] == 2


def test_donation_verified_banner_text():
    """Donation confirmations show gratitude copy instead of paid-media fulfillment wording."""
    from handlers.payment import _verified_banner_text

    donate_banner = _verified_banner_text({"order_type": "donate", "amount_inr": 10.0}, "669916217795")
    assert "Thank you for supporting" in donate_banner
    assert "Your pass is active" not in donate_banner

    plan_banner = _verified_banner_text({"order_type": "subscription", "amount_inr": 19.0}, "669916217795")
    assert "Your pass is active" in plan_banner


@pytest.mark.asyncio
async def test_payment_pending_orders_cap_and_expiry(tmp_path: Path, monkeypatch):
    """Per-user pending QR order cap blocks spam and frees up automatically on cancel/expiry."""
    import handlers.payment as pay_mod
    from config import MAX_ACTIVE_PENDING_ORDERS

    test_db = Database(tmp_path / "pending_cap.sqlite3")
    await test_db.init_db()
    monkeypatch.setattr(pay_mod, "db", test_db)
    await pay_mod.payment_abuse_guard.clear_user(9090)

    await test_db.add_or_update_user(telegram_id=9090, username="qruser", first_name="QR")
    created_ids = []
    for i in range(MAX_ACTIVE_PENDING_ORDERS):
        oid = await test_db.create_order(telegram_id=9090, order_type="donate", amount_inr=10.0 + i)
        created_ids.append(oid)

    assert await test_db.count_active_pending_orders(9090) == MAX_ACTIVE_PENDING_ORDERS
    allowed, msg = await pay_mod._can_start_payment_order(9090)
    assert allowed is False
    assert "Pending Order Limit Reached" in msg

    # Cancelling one order frees a slot immediately
    await test_db.cancel_order(created_ids[0])
    assert await test_db.count_active_pending_orders(9090) == MAX_ACTIVE_PENDING_ORDERS - 1
    allowed_after, _ = await pay_mod._can_start_payment_order(9090)
    assert allowed_after is True


@pytest.mark.asyncio
async def test_payment_abuse_guard_cross_order_ban_and_alert_cooldown():
    """Repeated fraud/rejected attempts trigger temp payment ban and throttle admin alert spam."""
    from utils.rate_limiter import PaymentAbuseGuard
    from config import ADMIN_IDS

    guard = PaymentAbuseGuard(max_points=6, window_seconds=60.0, ban_seconds=300.0, alert_cooldown=60.0)
    uid = 818181

    # Admin alert anti-flood: 1st allowed, 2nd suppressed inside cooldown
    assert await guard.should_send_admin_alert(uid) is True
    assert await guard.should_send_admin_alert(uid) is False

    # Two heavy fraud events (3 points each) trigger temporary payment ban
    assert await guard.record_failed_attempt(uid, weight=3) is False
    assert await guard.record_failed_attempt(uid, weight=3) is True

    is_banned, ban_msg = await guard.check_payment_allowed(uid)
    assert is_banned is True
    assert "Payment Verification Restricted" in ban_msg

    # Legitimate verification resets history cleanly
    await guard.clear_user(uid)
    is_banned_after, _ = await guard.check_payment_allowed(uid)
    assert is_banned_after is False

    # Admin bypass never gets banned
    if ADMIN_IDS:
        admin_uid = next(iter(ADMIN_IDS))
        assert await guard.record_failed_attempt(admin_uid, weight=10) is False
        admin_banned, _ = await guard.check_payment_allowed(admin_uid)
        assert admin_banned is False
