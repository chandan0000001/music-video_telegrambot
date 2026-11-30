"""
Unit and Handler Tests
Tests Scenarios:
5. User selects a result.
6. User selects audio quality.
12. Admin accesses /admin.
13. Normal user attempts /admin.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from aiogram.types import Message, CallbackQuery, User, Chat

from config import ADMIN_IDS
from handlers.admin import cmd_admin, is_admin
from keyboards.search_keyboard import get_search_results_keyboard, get_media_type_keyboard
from keyboards.quality_keyboard import (
    get_audio_format_keyboard,
    get_audio_quality_keyboard,
    get_video_quality_keyboard
)


def test_scenario_5_and_6_keyboard_generation():
    """Test scenarios 5 & 6: Result selection and audio/video quality keyboards."""
    # 5 results keyboard
    sample_results = [
        {"id": f"vid_{i}", "title": f"Song {i}", "duration_str": "03:30"}
        for i in range(1, 6)
    ]
    results_kb = get_search_results_keyboard(sample_results)
    # 5 items + 1 cancel button = 6 rows
    assert len(results_kb.inline_keyboard) == 6
    assert results_kb.inline_keyboard[0][0].callback_data == "sel:vid_1"

    # User selects result -> media type choice
    media_kb = get_media_type_keyboard("vid_1")
    assert media_kb.inline_keyboard[0][0].callback_data == "opt_audio:vid_1"
    assert media_kb.inline_keyboard[0][1].callback_data == "opt_video:vid_1"

    # Audio format keyboard
    fmt_kb = get_audio_format_keyboard("vid_1")
    assert fmt_kb.inline_keyboard[0][0].callback_data == "afmt:vid_1:mp3"
    assert fmt_kb.inline_keyboard[0][1].callback_data == "afmt:vid_1:m4a"
    assert fmt_kb.inline_keyboard[0][2].callback_data == "afmt:vid_1:wav"

    # Audio quality keyboard (128, 192, 320 kbps)
    approx_sizes = {"128": "3.5 MB", "192": "5.2 MB", "320": "8.8 MB"}
    qual_kb = get_audio_quality_keyboard("vid_1", "mp3", approx_sizes)
    assert "128" in qual_kb.inline_keyboard[0][0].text
    assert qual_kb.inline_keyboard[0][0].callback_data == "adl:vid_1:mp3:128"
    assert "320" in qual_kb.inline_keyboard[2][0].text

    # Video quality keyboard (sorted low to high)
    vid_kb = get_video_quality_keyboard("vid_1", ["144p", "360p", "720p", "1080p"])
    assert "144p" in vid_kb.inline_keyboard[0][0].text
    assert vid_kb.inline_keyboard[0][0].callback_data == "vdl:vid_1:144p"


def test_admin_authorization_logic():
    """Test scenario 12 & 13 authorization filter."""
    admin_id = next(iter(ADMIN_IDS))
    normal_user_id = 999999999

    assert is_admin(admin_id) is True
    assert is_admin(normal_user_id) is False


@pytest.mark.asyncio
async def test_scenario_12_and_13_admin_command():
    """Test scenarios 12 & 13: Normal user gets denied, admin gets dashboard."""
    from database import db
    await db.init_db()

    admin_id = next(iter(ADMIN_IDS))
    normal_id = 999999999

    mock_state = MagicMock()
    mock_state.clear = AsyncMock()

    # Normal user attempt
    normal_msg = MagicMock(spec=Message)
    normal_msg.from_user = User(id=normal_id, is_bot=False, first_name="NormalUser")
    normal_msg.answer = AsyncMock()

    await cmd_admin(normal_msg, mock_state)
    normal_msg.answer.assert_awaited_once()
    assert "Access Denied" in normal_msg.answer.call_args[0][0]

    # Admin user attempt
    admin_msg = MagicMock(spec=Message)
    admin_msg.from_user = User(id=admin_id, is_bot=False, first_name="AdminUser")
    admin_msg.answer = AsyncMock()

    await cmd_admin(admin_msg, mock_state)
    admin_msg.answer.assert_awaited_once()
    assert "ADMIN DASHBOARD" in admin_msg.answer.call_args[1]["text"]


def test_main_menu_keyboard_has_ytmusic():
    """Verify main menu includes YouTube Music Downloader and dedicated hub keyboard."""
    from keyboards.main_menu import get_main_menu_keyboard, get_ytmusic_menu_keyboard
    menu_kb = get_main_menu_keyboard(is_admin=False)
    
    # Check that YouTube Music and user requested buttons exist
    all_callbacks = [btn.callback_data for row in menu_kb.inline_keyboard for btn in row if btn.callback_data]
    assert "menu:ytmusic" in all_callbacks
    assert "menu:search" in all_callbacks
    assert "menu:twitter" in all_callbacks
    assert "menu:instagram" in all_callbacks
    assert "menu:video" in all_callbacks
    assert "menu:referral" in all_callbacks

    yt_kb = get_ytmusic_menu_keyboard()
    yt_callbacks = [btn.callback_data for row in yt_kb.inline_keyboard for btn in row if btn.callback_data]
    assert "menu:main" in yt_callbacks


def test_welcome_text_personalization():
    """Verify welcome message is visually engaging and personalized."""
    from handlers.start import get_welcome_text
    text = get_welcome_text("Chandan")
    assert "Chandan" in text
    assert "Music &amp; Video" in text
    assert "YouTube" in text
    assert "Instagram or X" in text


@pytest.mark.asyncio
async def test_ytmusic_command_prompts_hub():
    """Verify /ytmusic command displays YouTube Music hub and sets state."""
    from handlers.ytmusic import cmd_ytmusic
    from handlers.states import UserStates

    mock_state = MagicMock()
    mock_state.set_state = AsyncMock()

    msg = MagicMock(spec=Message)
    msg.from_user = User(id=1234567, is_bot=False, first_name="Tester")
    msg.text = "/ytmusic"
    msg.answer = AsyncMock()

    await cmd_ytmusic(msg, mock_state)
    mock_state.set_state.assert_awaited_once_with(UserStates.waiting_for_ytmusic)
    msg.answer.assert_awaited_once()
    assert "YOUTUBE MUSIC" in msg.answer.call_args[1]["text"].upper()


def test_video_quality_keyboard_badges():
    """Verify video keyboard marks 144p-720p Free, 1080p ₹9/mo, 2K/4K ₹19/mo, and respects tier unlock."""
    from keyboards.quality_keyboard import get_video_quality_keyboard, get_paywall_keyboard
    kb = get_video_quality_keyboard("test_vid", ["144p", "360p", "480p", "720p", "1080p", "2160p"])

    button_texts = [btn.text for row in kb.inline_keyboard for btn in row]
    assert any("144p (Free)" in t for t in button_texts)
    assert any("360p (Free)" in t for t in button_texts)
    assert any("480p (Free)" in t for t in button_texts)
    assert any("720p (Free)" in t for t in button_texts)
    assert any("1080p (₹9/mo)" in t for t in button_texts)
    assert any("2160p (₹19/mo)" in t for t in button_texts)

    # Admin view: NO money amounts or prices shown!
    admin_kb = get_video_quality_keyboard("test_vid", ["144p", "360p", "480p", "720p", "1080p"], is_admin=True)
    admin_btn_texts = [btn.text for row in admin_kb.inline_keyboard for btn in row]
    assert not any("₹" in t for t in admin_btn_texts), "Admin buttons must never show monetary amounts!"
    assert any("Admin VIP" in t for t in admin_btn_texts), "Admin buttons must show VIP badge!"

    # Light Pass (go) unlocks 1080p cleanly while keeping 4K gated at ₹19/mo
    light_kb = get_video_quality_keyboard(
        "test_vid", ["720p", "1080p", "2160p"], has_active_sub=True, plan_tier="go"
    )
    light_texts = [btn.text for row in light_kb.inline_keyboard for btn in row]
    assert any("1080p (VIP Pass)" in t for t in light_texts)
    assert any("2160p (₹19/mo)" in t for t in light_texts)

    # Pro / Max subscriber unlocks both 1080p and 2160p
    pro_kb = get_video_quality_keyboard(
        "test_vid", ["720p", "1080p", "2160p"], has_active_sub=True, plan_tier="max"
    )
    pro_texts = [btn.text for row in pro_kb.inline_keyboard for btn in row]
    assert not any("₹" in t for t in pro_texts), "4K Subscriber buttons must not show price tags!"
    assert any("2160p (VIP Pass)" in t for t in pro_texts)

    pay_kb = get_paywall_keyboard("test_vid", "1080p")
    pay_callbacks = [btn.callback_data for row in pay_kb.inline_keyboard for btn in row if btn.callback_data]
    assert any("pay:go:test_vid:1080p" in c for c in pay_callbacks)
    assert any("pay:pro:test_vid:1080p" in c for c in pay_callbacks)
    assert any("pay:max:test_vid:1080p" in c for c in pay_callbacks)
    assert not any("pay:single:" in c for c in pay_callbacks)

    pay_4k_kb = get_paywall_keyboard("test_vid", "2160p")
    pay_4k_callbacks = [btn.callback_data for row in pay_4k_kb.inline_keyboard for btn in row if btn.callback_data]
    assert not any("pay:go:" in c for c in pay_4k_callbacks)
    assert any("pay:pro:test_vid:2160p" in c for c in pay_4k_callbacks)
    assert any("pay:max:test_vid:2160p" in c for c in pay_4k_callbacks)


def test_payment_pricing_and_qr_generation():
    """Verify pricing logic and dynamic QR byte generation."""
    from services.payment_service import payment_service
    from config import PAYMENT_UPI_ID

    assert payment_service.get_price("single", "720p") == 0.0
    assert payment_service.get_price("single", "1080p") == 9.0
    assert payment_service.get_price("single", "2160p") == 19.0
    assert payment_service.get_price("sub_go") == 9.0
    assert payment_service.get_price("sub_pro") == 19.0
    assert payment_service.get_price("sub_max") == 149.0

    qr_bytes, upi_uri = payment_service.generate_qr_bytes(9.0, "ORD_TEST_123")
    assert len(qr_bytes) > 200
    assert PAYMENT_UPI_ID in upi_uri
    assert "9.00" in upi_uri


@pytest.mark.asyncio
async def test_database_orders_and_subscriptions():
    """Verify order creation, UTR anti-fraud, and subscription quota enforcement."""
    from database import db
    await db.init_db()

    test_user = 888777666
    await db.add_or_update_user(test_user, "testuser", "Test")
    order_id = await db.create_order(
        telegram_id=test_user,
        order_type="single_720",
        amount_inr=19.0,
        media_id="vid_test_123",
        quality="720p"
    )
    assert order_id.startswith("ORD_")

    order = await db.get_order(order_id)
    assert order["status"] == "pending"
    assert order["amount_inr"] == 19.0

    # Mark paid with UTR
    import uuid
    test_utr = f"99{uuid.uuid4().int % 10000000000:010d}"
    assert await db.is_utr_already_used(test_utr) is False
    await db.mark_order_paid(order_id, test_utr)
    assert await db.is_utr_already_used(test_utr) is True

    # Test Subscription activation & quota
    sub_order_id = await db.create_order(
        telegram_id=test_user,
        order_type="sub_go",
        amount_inr=9.0
    )
    sub_utr = f"88{uuid.uuid4().int % 10000000000:010d}"
    await db.mark_order_paid(sub_order_id, sub_utr)

    sub = await db.get_user_subscription(test_user)
    assert sub["is_active"] is True
    assert sub["plan_tier"] == "go"
    assert sub["today_remaining"] == 30

    # Use 1 quota
    await db.use_subscription_video_quota(test_user)
    sub_after = await db.get_user_subscription(test_user)
    assert sub_after["today_remaining"] == 29


def test_subscription_tier_plans_config():
    """Verify Light (go), Pro 4K, and Max VIP Annual plan configurations and pricing."""
    from config import SUBSCRIPTION_PLANS
    assert "normal" in SUBSCRIPTION_PLANS
    assert "go" in SUBSCRIPTION_PLANS
    assert "pro" in SUBSCRIPTION_PLANS
    assert "max" in SUBSCRIPTION_PLANS

    assert SUBSCRIPTION_PLANS["go"]["price"] == 9
    assert SUBSCRIPTION_PLANS["pro"]["price"] == 19
    assert SUBSCRIPTION_PLANS["max"]["price"] == 149


@pytest.mark.asyncio
async def test_order_10_minute_expiry_logic():
    """Verify 10-minute order expiry validation."""
    from database import db
    from datetime import datetime, timezone, timedelta

    order_valid = {"expires_at": (datetime.now(timezone.utc) + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")}
    assert db.is_order_expired(order_valid) is False

    order_expired = {"expires_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")}
    assert db.is_order_expired(order_expired) is True


@pytest.mark.asyncio
async def test_admin_subscription_activate_and_revoke():
    """Verify Admin can activate any tier and revoke subscription for any user."""
    from database import db
    target_user = 555444333
    await db.add_or_update_user(target_user, "target", "TargetUser")

    # Activate Pro plan
    res = await db.activate_subscription(target_user, "pro", custom_days=30)
    assert res["plan_tier"] == "pro"
    assert res["daily_video_limit"] == 60

    sub = await db.get_user_subscription(target_user)
    assert sub["is_active"] is True
    assert sub["plan_tier"] == "pro"

    # Revoke subscription
    await db.deactivate_subscription(target_user)
    sub_revoked = await db.get_user_subscription(target_user)
    assert sub_revoked is None


def test_payment_qr_keyboard_no_unsupported_urls():
    """Verify QR keyboard has only valid Telegram-supported URL schemes and proper cancel callback."""
    from keyboards.quality_keyboard import get_payment_qr_keyboard, get_utr_input_keyboard
    kb = get_payment_qr_keyboard("ORD_TEST_999", "upi://pay?pa=test@okaxis")
    for row in kb.inline_keyboard:
        for btn in row:
            if btn.url:
                assert btn.url.startswith(("http://", "https://", "tg://")), f"Invalid URL scheme in button: {btn.url}"
    
    # Check Cancel Order button
    callbacks = [btn.callback_data for row in kb.inline_keyboard for btn in row if btn.callback_data]
    assert "cancel_order:ORD_TEST_999" in callbacks
    assert "submit_utr:ORD_TEST_999" in callbacks

    # Check UTR input cancel keyboard
    utr_kb = get_utr_input_keyboard("ORD_TEST_999")
    utr_callbacks = [btn.callback_data for row in utr_kb.inline_keyboard for btn in row if btn.callback_data]
    assert "cancel_order:ORD_TEST_999" in utr_callbacks


@pytest.mark.asyncio
async def test_mark_order_paid_idempotent_and_safe():
    """Verify mark_order_paid is idempotent and prevents crash on duplicate clicks."""
    from database import db
    import uuid

    test_user = 777666555
    await db.add_or_update_user(test_user, "idempotent_user", "Idem")
    order_id = await db.create_order(
        telegram_id=test_user,
        order_type="single_720",
        amount_inr=19.0,
        media_id="vid_safe_123",
        quality="720p"
    )
    test_utr = f"77{uuid.uuid4().int % 10000000000:010d}"

    # First mark paid
    res1 = await db.mark_order_paid(order_id, test_utr)
    assert res1 is not None
    assert res1["status"] == "paid"

    # Second mark paid (duplicate admin click) must NOT raise IntegrityError
    res2 = await db.mark_order_paid(order_id, test_utr)
    assert res2 is not None
    assert res2["status"] == "paid"

    # Check exclude_order_id anti-fraud behavior
    assert await db.is_utr_already_used(test_utr, exclude_order_id=order_id) is False
    assert await db.is_utr_already_used(test_utr) is True


def test_get_utr_check_again_keyboard_has_reenter_button():
    """Verify check again keyboard contains both recheck and re-enter UTR buttons."""
    from keyboards.quality_keyboard import get_utr_check_again_keyboard

    kb = get_utr_check_again_keyboard("ORD_12345", "630561788929")
    callbacks = [btn.callback_data for row in kb.inline_keyboard for btn in row if btn.callback_data]
    assert "recheck_utr:ORD_12345" in callbacks
    assert "submit_utr:ORD_12345" in callbacks


@pytest.mark.asyncio
async def test_all_subscription_prices_and_test_user_flow():
    """Verify all pricing tiers (Light=9, Pro 4K=19, Max=149) and test user lifecycle."""
    from database import db
    from services.payment_service import payment_service
    from config import SUBSCRIPTION_PLANS
    import uuid

    # 1. Price Verification
    assert payment_service.get_price("single", "720p") == 0.0
    assert payment_service.get_price("single", "1080p") == 9.0
    assert payment_service.get_price("single", "2160p") == 19.0

    assert SUBSCRIPTION_PLANS["normal"]["price"] == 0
    assert SUBSCRIPTION_PLANS["go"]["price"] == 9
    assert SUBSCRIPTION_PLANS["pro"]["price"] == 19
    assert SUBSCRIPTION_PLANS["max"]["price"] == 149

    assert payment_service.get_price("sub_go") == 9.0
    assert payment_service.get_price("sub_light") == 9.0
    assert payment_service.get_price("sub_pro") == 19.0
    assert payment_service.get_price("sub_max") == 149.0

    # 2. Test User Lifecycle
    test_user_id = 888777666
    await db.add_or_update_user(test_user_id, "testuser", "Test")

    # Start clean: deactivate any existing subscription
    await db.deactivate_subscription(test_user_id)
    sub = await db.get_user_subscription(test_user_id)
    assert sub is None or not sub.get("is_active")

    # Test Light Tier (go key: 9 INR, 30 days, 30 HD/day)
    res_go = await db.activate_subscription(test_user_id, "go")
    assert res_go["plan_tier"] == "go"
    assert res_go["daily_video_limit"] == 30
    assert res_go["days"] == 30
    sub_go = await db.get_user_subscription(test_user_id)
    assert sub_go["is_active"] is True
    assert sub_go["plan_tier"] == "go"
    assert sub_go["daily_limit"] == 30
    assert sub_go["today_remaining"] == 30

    # Quota consumption test
    await db.use_subscription_video_quota(test_user_id)
    sub_go_after = await db.get_user_subscription(test_user_id)
    assert sub_go_after["today_used"] == 1
    assert sub_go_after["today_remaining"] == 29

    # Test Pro 4K Tier (19 INR, 30 days, 60 HD/4K/day)
    res_pro = await db.activate_subscription(test_user_id, "pro")
    assert res_pro["plan_tier"] == "pro"
    assert res_pro["daily_video_limit"] == 60
    assert res_pro["days"] == 30
    sub_pro = await db.get_user_subscription(test_user_id)
    assert sub_pro["is_active"] is True
    assert sub_pro["plan_tier"] == "pro"
    assert sub_pro["daily_limit"] == 60

    # Test Max VIP Tier (Annual: 149 INR, 365 days, 150 HD/4K/day)
    res_max = await db.activate_subscription(test_user_id, "max")
    assert res_max["plan_tier"] == "max"
    assert res_max["daily_video_limit"] == 150
    assert res_max["days"] == 365
    sub_max = await db.get_user_subscription(test_user_id)
    assert sub_max["is_active"] is True
    assert sub_max["plan_tier"] == "max"
    assert sub_max["daily_limit"] == 150

    # 3. Test Order Creation & Payment Auto-Activation
    order_id = await db.create_order(
        telegram_id=test_user_id,
        order_type="sub_pro",
        amount_inr=19.0
    )
    test_utr = f"11{uuid.uuid4().int % 10000000000:010d}"
    paid_order = await db.mark_order_paid(order_id, test_utr)
    assert paid_order["status"] == "paid"
    sub_activated = await db.get_user_subscription(test_user_id)
    assert sub_activated["is_active"] is True
    assert sub_activated["plan_tier"] == "max"  # A lower-tier purchase extends the existing MAX pass.

    # 4. Deactivate All Subscriptions
    count = await db.deactivate_all_subscriptions()
    assert count >= 1
    sub_after_wipe = await db.get_user_subscription(test_user_id)
    assert sub_after_wipe is None


@pytest.mark.asyncio
async def test_database_optimized_pragmas_and_indexes():
    """Verify high-performance SQLite PRAGMAs and composite indexes."""
    from database import db

    async with db._get_connection() as conn:
        # Check WAL mode
        cur = await conn.execute("PRAGMA journal_mode;")
        row = await cur.fetchone()
        assert row[0].lower() == "wal"

        # Check synchronous mode (NORMAL = 1)
        cur = await conn.execute("PRAGMA synchronous;")
        row = await cur.fetchone()
        assert row[0] == 1  # 1 = NORMAL

        # Check foreign keys
        cur = await conn.execute("PRAGMA foreign_keys;")
        row = await cur.fetchone()
        assert row[0] == 1

        # Check composite indexes exist
        cur = await conn.execute("SELECT name FROM sqlite_master WHERE type = 'index';")
        indexes = {r[0] for r in await cur.fetchall()}
        assert "idx_orders_status_id" in indexes
        assert "idx_orders_utr_status" in indexes
        assert "idx_orders_user" in indexes
        assert "idx_search_history_user" in indexes
        assert "idx_search_history_query" in indexes
        assert "idx_downloads_user" in indexes
        assert "idx_user_subscriptions_expiry" in indexes

    # Verify optimize_database runs cleanly
    await db.optimize_database()


@pytest.mark.asyncio
async def test_youtube_playlist_link_handler_warning():
    """Verify handle_user_text sends warning for pure YouTube playlist links."""
    from handlers.search import handle_user_text
    from database import db
    await db.init_db()

    mock_msg = MagicMock(spec=Message)
    mock_msg.text = "https://www.youtube.com/playlist?list=PLrEnWoR732-BHrPp_QLgkMNl8774J565P"
    mock_msg.from_user = User(id=123456, is_bot=False, first_name="TestUser")
    mock_msg.answer = AsyncMock()

    mock_state = MagicMock()
    mock_state.clear = AsyncMock()
    mock_state.get_state = AsyncMock(return_value=None)

    await handle_user_text(mock_msg, mock_state)
    mock_state.clear.assert_awaited()
    mock_msg.answer.assert_awaited_once()
    assert "Playlists Are Currently Not Supported" in mock_msg.answer.call_args[0][0]


@pytest.mark.asyncio
async def test_cancel_phrases_clear_state_and_return_menu():
    """Verify phrases like 'ye parada hatado', 'ye parada haatado', 'cancel', 'back' clear FSM state and show main menu."""
    from handlers.search import handle_user_text
    from handlers.states import UserStates
    from database import db
    await db.init_db()

    for phrase in ["ye parada hatado", "ye parada haatado", "parda hata do", "cancel", "hata do", "back", "close", "band karo"]:
        mock_msg = MagicMock(spec=Message)
        mock_msg.text = phrase
        mock_msg.from_user = User(id=123456, is_bot=False, first_name="TestUser")
        mock_msg.answer = AsyncMock()

        mock_state = MagicMock()
        mock_state.clear = AsyncMock()
        mock_state.get_state = AsyncMock(return_value=UserStates.waiting_for_search_query)

        await handle_user_text(mock_msg, mock_state)
        mock_state.clear.assert_awaited()
        mock_msg.answer.assert_awaited_once()
        assert "Music &amp; Video" in mock_msg.answer.call_args[1]["text"]
        assert mock_msg.answer.call_args[1]["parse_mode"] == "HTML"


@pytest.mark.asyncio
async def test_admin_clear_search_history():
    """Verify admin /clear_searches command clears database records."""
    from handlers.admin import cb_clear_searches
    from database import db
    import config
    await db.init_db()

    # Register dummy user and dummy search
    await db.add_or_update_user(telegram_id=12345, username="tester", first_name="Tester")
    await db.record_search(12345, "Dummy Test Query")
    recent = await db.get_recent_searches(5)
    assert any(s["search_query"] == "Dummy Test Query" for s in recent)

    admin_id = next(iter(config.ADMIN_IDS)) if config.ADMIN_IDS else 12345
    if not config.ADMIN_IDS:
        config.ADMIN_IDS = {admin_id}

    mock_msg = MagicMock(spec=Message)
    mock_msg.from_user = User(id=admin_id, is_bot=False, first_name="Admin")
    mock_msg.answer = AsyncMock()

    await cb_clear_searches(mock_msg)
    mock_msg.answer.assert_awaited_once()
    assert "Successfully cleared" in mock_msg.answer.call_args[0][0]

    # Verify database is now empty of searches
    recent_after = await db.get_recent_searches(5)
    assert len(recent_after) == 0


@pytest.mark.asyncio
async def test_unsupported_link_funny_reply():
    """Verify funny reply is sent when an unsupported link (e.g. tiktok, facebook) is sent."""
    from handlers.search import handle_user_text
    mock_msg = MagicMock(spec=Message)
    mock_msg.text = "https://facebook.com/watch?v=12345"
    mock_msg.from_user = User(id=987654321, is_bot=False, first_name="TestUser")
    mock_msg.answer = AsyncMock()
    mock_state = MagicMock()
    mock_state.get_state = AsyncMock(return_value=None)

    await handle_user_text(mock_msg, mock_state)
    mock_msg.answer.assert_awaited_once()
    assert "Jaannii gharr akke marunga valid link bhejj" in mock_msg.answer.call_args[0][0]


@pytest.mark.asyncio
async def test_unknown_command_never_searches_youtube():
    """Verify unknown slash commands return Unknown Command error instead of searching YouTube."""
    from handlers.search import handle_user_text
    mock_msg = MagicMock(spec=Message)
    mock_msg.text = "/unknown_command_test 12345"
    mock_msg.from_user = User(id=123456, is_bot=False, first_name="TestUser")
    mock_msg.answer = AsyncMock()
    mock_state = MagicMock()
    mock_state.get_state = AsyncMock(return_value=None)

    await handle_user_text(mock_msg, mock_state)
    mock_msg.answer.assert_awaited_once()
    assert "Unknown command" in mock_msg.answer.call_args[0][0]


@pytest.mark.asyncio
async def test_plain_text_without_state_suggests_search():
    """Verify plain text without state offers a 1-tap search button rather than blindly searching."""
    from handlers.search import handle_user_text
    mock_msg = MagicMock(spec=Message)
    mock_msg.text = "Arijit Singh Kesariya"
    mock_msg.from_user = User(id=123456, is_bot=False, first_name="TestUser")
    mock_msg.answer = AsyncMock()
    mock_state = MagicMock()
    mock_state.get_state = AsyncMock(return_value=None)

    await handle_user_text(mock_msg, mock_state)
    mock_msg.answer.assert_awaited_once()
    assert "Looking for music?" in mock_msg.answer.call_args[0][0]
    # Check that search button is offered in reply_markup
    markup = mock_msg.answer.call_args[1]["reply_markup"]
    assert any("dosearch:" in btn.callback_data for row in markup.inline_keyboard for btn in row if btn.callback_data)


@pytest.mark.asyncio
async def test_emoji_or_blank_funny_reply():
    """Verify funny reply is sent when user sends pure emojis, dots, or symbols without words."""
    from handlers.search import handle_user_text
    mock_msg = MagicMock(spec=Message)
    mock_msg.text = "😂😂😂???"
    mock_msg.from_user = User(id=123456, is_bot=False, first_name="TestUser")
    mock_msg.answer = AsyncMock()
    mock_state = MagicMock()
    mock_state.get_state = AsyncMock(return_value=None)

    await handle_user_text(mock_msg, mock_state)
    mock_msg.answer.assert_awaited_once()
    assert "Antaryami thodi hu jo bina naam ke gaana dhund lu" in mock_msg.answer.call_args[0][0]


@pytest.mark.asyncio
async def test_invalid_utr_funny_reply():
    """Verify funny reply when user enters non-12-digit UTR in payment."""
    from handlers.payment import handle_utr_input
    mock_msg = MagicMock(spec=Message)
    mock_msg.text = "fake_utr_123"
    mock_msg.from_user = User(id=123456, is_bot=False, first_name="TestUser")
    mock_msg.answer = AsyncMock()
    mock_state = MagicMock()

    await handle_utr_input(mock_msg, mock_state)
    mock_msg.answer.assert_awaited_once()
    assert "Bhai ye kaisa UTR number hai? Hawa me payment ho gayi kya" in mock_msg.answer.call_args[0][0]


@pytest.mark.asyncio
async def test_invalid_coupon_funny_reply():
    """Verify funny reply when user enters an invalid/fake coupon code."""
    from handlers.coupons import handle_coupon_input
    mock_msg = MagicMock(spec=Message)
    mock_msg.text = "NOTREALCOUPON999"
    mock_msg.from_user = User(id=123456, is_bot=False, first_name="TestUser")
    mock_msg.answer = AsyncMock()
    mock_state = MagicMock()
    mock_state.clear = AsyncMock()

    await handle_coupon_input(mock_msg, mock_state)
    mock_msg.answer.assert_awaited_once()
    assert "Kaha se laate ho aise scheme-baaz coupon" in mock_msg.answer.call_args[0][0]



@pytest.mark.asyncio
async def test_about_text_removes_github_link():
    """Verify /about text does not contain github repository link and mentions contacting admin."""
    from handlers.start import ABOUT_TEXT
    assert "https://github.com" not in ABOUT_TEXT
    assert "Contact Admin" in ABOUT_TEXT


def test_audio_quality_buttons_remove_mb_size():
    """Verify audio quality buttons show clean bitrate without (~X.X MB) size approximations."""
    from keyboards.quality_keyboard import get_audio_quality_keyboard
    kb = get_audio_quality_keyboard("test_vid", "mp3", {"128": "2.4 MB", "192": "3.6 MB", "320": "6.0 MB"})
    button_texts = [row[0].text for row in kb.inline_keyboard[:3]]
    assert button_texts == ["⚡ 128 kbps", "⚡ 192 kbps", "⚡ 320 kbps"]
    for text in button_texts:
        assert "MB" not in text
        assert "(~" not in text


@pytest.mark.asyncio
async def test_admin_broadcast_media_under_30mb_calls_copy_message():
    """Verify admin media broadcasts under 30MB use native copy_message with zero local storage."""
    from handlers.admin import process_broadcast_text
    from database import db

    mock_msg = MagicMock()
    mock_msg.from_user = User(id=123456, is_bot=False, first_name="Admin")
    mock_msg.chat = MagicMock(id=123456)
    mock_msg.message_id = 999
    mock_msg.caption = "Important update!"
    mock_msg.text = None

    # Attach mock video under 30MB (15 MB)
    mock_video = MagicMock()
    mock_video.file_size = 15 * 1024 * 1024
    mock_msg.video = mock_video
    mock_msg.audio = None
    mock_msg.photo = None
    mock_msg.document = None
    mock_msg.voice = None
    mock_msg.animation = None

    mock_msg.answer = AsyncMock(return_value=AsyncMock())
    mock_msg.bot = MagicMock()
    mock_msg.bot.copy_message = AsyncMock()

    mock_state = MagicMock()
    mock_state.clear = AsyncMock()

    with patch("handlers.admin.is_admin", return_value=True), \
         patch.object(db, "get_all_users", AsyncMock(return_value=[{"telegram_id": 111, "is_blocked": 0}, {"telegram_id": 222, "is_blocked": 0}])):
        await process_broadcast_text(mock_msg, mock_state)

        assert mock_msg.bot.copy_message.call_count == 2
        mock_msg.bot.copy_message.assert_any_call(chat_id=111, from_chat_id=123456, message_id=999)
        mock_msg.bot.copy_message.assert_any_call(chat_id=222, from_chat_id=123456, message_id=999)


@pytest.mark.asyncio
async def test_admin_broadcast_media_exceeds_30mb_rejected():
    """Verify admin media broadcasts over 30MB are rejected with clear error."""
    from handlers.admin import process_broadcast_text

    mock_msg = MagicMock()
    mock_msg.from_user = User(id=123456, is_bot=False, first_name="Admin")
    mock_msg.caption = "Heavy video"
    mock_msg.text = None

    # Attach mock video exceeding 30MB (35 MB)
    mock_video = MagicMock()
    mock_video.file_size = 35 * 1024 * 1024
    mock_msg.video = mock_video
    mock_msg.audio = None
    mock_msg.photo = None
    mock_msg.document = None
    mock_msg.voice = None
    mock_msg.animation = None

    mock_msg.answer = AsyncMock()
    mock_state = MagicMock()
    mock_state.clear = AsyncMock()

    with patch("handlers.admin.is_admin", return_value=True):
        await process_broadcast_text(mock_msg, mock_state)

        mock_msg.answer.assert_awaited_once()
        assert "Too Large" in mock_msg.answer.call_args[0][0]
        assert "30 MB" in mock_msg.answer.call_args[0][0]


@pytest.mark.asyncio
async def test_admin_plan_subscribers_directory_uses_new_plans():
    """Verify admin plan subscribers view displays MAX VIP, Pro 4K Pass, and Light 1080p with no legacy labels."""
    from database import db
    from handlers.admin import cmd_or_cb_plan_subscribers, get_tier_badge

    await db.init_db()
    await db.deactivate_all_subscriptions()
    for i in range(15):
        uid = 910000 + i
        await db.add_or_update_user(uid, f"user_{i}", f"User {i}")
        await db.activate_subscription(uid, "max")

    assert "MAX VIP" in get_tier_badge("max")
    assert "Pro 4K" in get_tier_badge("pro")
    assert "Light 1080p" in get_tier_badge("go")
    assert "Light 1080p" in get_tier_badge("light")

    mock_msg = MagicMock(spec=Message)
    mock_msg.from_user = User(id=123456, is_bot=False, first_name="Admin")
    mock_msg.answer = AsyncMock()

    with patch("handlers.admin.is_admin", return_value=True):
        await cmd_or_cb_plan_subscribers(mock_msg)

    mock_msg.answer.assert_awaited_once()
    rendered = mock_msg.answer.call_args.kwargs.get("text") or mock_msg.answer.call_args.args[0]
    assert "MAX VIP" in rendered
    assert "Pro 4K Pass" in rendered
    assert "Light 1080p" in rendered
    assert "<b>15</b> user(s)" in rendered
    assert "...and 3 more." in rendered
    for legacy in ("Ultra Pass", "Go Pass", "Pro Pass"):
        assert legacy not in rendered









