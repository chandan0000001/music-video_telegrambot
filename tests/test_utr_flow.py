import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from aiogram.types import Message, User, Chat
from database import db
from handlers.search import handle_user_text
from utils.selection_session import SelectionSessionManager


@pytest.mark.asyncio
async def test_12_digit_utr_without_pending_order():
    await db.init_db()
    test_uid = 987654321
    await db.add_or_update_user(test_uid, "utr_test_user", "UTR")

    msg = MagicMock(spec=Message)
    msg.text = "123456789012"
    msg.from_user = User(id=test_uid, is_bot=False, first_name="UTR")
    msg.chat = Chat(id=test_uid, type="private")
    msg.answer = AsyncMock()

    state = MagicMock()
    state.get_state = AsyncMock(return_value=None)
    state.clear = AsyncMock()

    await handle_user_text(msg, state)

    assert msg.answer.called
    args, kwargs = msg.answer.call_args
    assert "12-Digit Reference Number Detected" in args[0]
    assert "no active pending orders" in args[0]


@pytest.mark.asyncio
async def test_12_digit_utr_with_pending_order_triggers_submission():
    await db.init_db()
    test_uid = 987654322
    await db.add_or_update_user(test_uid, "pending_user", "Pending")

    order_id = await db.create_order(
        telegram_id=test_uid,
        order_type="donate",
        amount_inr=5.0,
        media_id=None,
        media_title="Support Donation ₹5",
        quality="INR",
    )

    msg = MagicMock(spec=Message)
    msg.text = "987654321098"
    msg.from_user = User(id=test_uid, is_bot=False, first_name="Pending")
    msg.chat = Chat(id=test_uid, type="private")
    msg.answer = AsyncMock()

    state = MagicMock()
    state.get_state = AsyncMock(return_value=None)
    state.clear = AsyncMock()
    state.set_state = AsyncMock()
    state.update_data = AsyncMock()

    with patch("handlers.payment.process_utr_submission", new_callable=AsyncMock) as mock_submit:
        await handle_user_text(msg, state)
        mock_submit.assert_awaited_once_with(msg, state, order_id, "987654321098")


@pytest.mark.asyncio
async def test_payment_qr_is_not_superseded():
    mgr = SelectionSessionManager(ttl_seconds=600.0)
    bot = MagicMock()
    bot.edit_message_caption = AsyncMock()
    bot.edit_message_text = AsyncMock()

    user_id = 555444333
    # Register a payment QR session
    await mgr.register_session(
        bot=bot,
        user_id=user_id,
        chat_id=123,
        message_id=1001,
        is_photo=True,
        is_payment_qr=True
    )

    # Now register a subsequent session (e.g. search prompt)
    await mgr.register_session(
        bot=bot,
        user_id=user_id,
        chat_id=123,
        message_id=1002,
        is_photo=False,
        is_payment_qr=False
    )

    # The payment QR message (1001) should NOT be superseded!
    assert not bot.edit_message_caption.called
    assert not bot.edit_message_text.called
