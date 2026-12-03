import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from aiogram.types import Message, User, Chat, CallbackQuery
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


@pytest.mark.asyncio
async def test_utr_submission_deletes_qr_and_prompt_messages():
    from aiogram.types import CallbackQuery
    from handlers.payment import (
        _send_donation_qr,
        cb_prompt_utr_submission,
        process_utr_submission,
    )

    await db.init_db()
    test_uid = 987654325
    await db.add_or_update_user(test_uid, "qr_clean_user", "QRClean")

    bot = MagicMock()
    bot.delete_message = AsyncMock()
    bot.send_message = AsyncMock()

    qr_msg = MagicMock()
    qr_msg.message_id = 2001
    qr_msg.chat = Chat(id=test_uid, type="private")
    qr_msg.photo = [MagicMock()]

    prompt_msg = MagicMock()
    prompt_msg.message_id = 2002

    target_msg = MagicMock(spec=Message)
    target_msg.chat = Chat(id=test_uid, type="private")
    target_msg.bot = bot
    target_msg.answer_photo = AsyncMock(return_value=qr_msg)

    await _send_donation_qr(target_msg, test_uid, 10.0, bot=bot)
    pending = await db.get_latest_pending_order(test_uid)
    assert pending is not None
    order_id = pending["order_id"]

    # Tap "Submit 12-Digit UTR" on the QR message
    qr_msg.answer = AsyncMock(return_value=prompt_msg)
    cb = MagicMock(spec=CallbackQuery)
    cb.data = f"submit_utr:{order_id}"
    cb.from_user = User(id=test_uid, is_bot=False, first_name="QRClean")
    cb.message = qr_msg
    cb.bot = bot
    cb.answer = AsyncMock()

    state = MagicMock()
    state.set_state = AsyncMock()
    state.update_data = AsyncMock()
    state.clear = AsyncMock()

    await cb_prompt_utr_submission(cb, state)

    # Submit valid UTR and verify instantly
    submit_msg = MagicMock(spec=Message)
    submit_msg.text = "412345678901"
    submit_msg.from_user = User(id=test_uid, is_bot=False, first_name="QRClean")
    submit_msg.chat = Chat(id=test_uid, type="private")
    submit_msg.bot = bot
    submit_msg.answer = AsyncMock(return_value=MagicMock(edit_text=AsyncMock()))

    with patch(
        "handlers.payment.payment_service.verify_order_utr",
        new_callable=AsyncMock,
        return_value=(True, "Verified"),
    ), patch("handlers.payment.notify_admin_payment_proof", new_callable=AsyncMock), patch(
        "handlers.payment.fulfill_paid_order", new_callable=AsyncMock
    ):
        await process_utr_submission(submit_msg, state, order_id, "412345678901")

    deleted_pairs = {
        (call.kwargs["chat_id"], call.kwargs["message_id"])
        for call in bot.delete_message.await_args_list
    }
    assert (test_uid, 2001) in deleted_pairs
    assert (test_uid, 2002) in deleted_pairs


@pytest.mark.asyncio
async def test_cancel_from_prompt_deletes_both_qr_and_prompt():
    from aiogram.types import CallbackQuery
    from handlers.payment import _track_order_ui_message, cb_cancel_order

    await db.init_db()
    test_uid = 987654326
    await db.add_or_update_user(test_uid, "cancel_clean", "CancelClean")
    order_id = await db.create_order(
        telegram_id=test_uid,
        order_type="donate",
        amount_inr=10.0,
        media_id=None,
        media_title="Support Donation ₹10",
        quality="INR",
    )

    bot = MagicMock()
    bot.delete_message = AsyncMock()
    _track_order_ui_message(order_id, test_uid, 2101, kind="qr")
    _track_order_ui_message(order_id, test_uid, 2102, kind="prompt")

    prompt_cb_msg = MagicMock()
    prompt_cb_msg.message_id = 2102
    prompt_cb_msg.chat = Chat(id=test_uid, type="private")
    prompt_cb_msg.delete = AsyncMock()

    cb = MagicMock(spec=CallbackQuery)
    cb.data = f"cancel_order:{order_id}"
    cb.from_user = User(id=test_uid, is_bot=False, first_name="CancelClean")
    cb.message = prompt_cb_msg
    cb.bot = bot
    cb.answer = AsyncMock()

    state = MagicMock()
    state.clear = AsyncMock()

    await cb_cancel_order(cb, state)

    deleted_pairs = {
        (call.kwargs["chat_id"], call.kwargs["message_id"])
        for call in bot.delete_message.await_args_list
    }
    assert (test_uid, 2101) in deleted_pairs
    assert (test_uid, 2102) in deleted_pairs
    updated = await db.get_order(order_id)
    assert updated["status"] == "cancelled"


@pytest.mark.asyncio
async def test_paid_order_blocks_resubmit_and_cancel_and_retires_qr():
    from aiogram.types import CallbackQuery
    from handlers.payment import (
        cb_prompt_utr_submission,
        cb_cancel_order,
        process_utr_submission,
    )

    await db.init_db()
    test_uid = 987654327
    await db.add_or_update_user(test_uid, "paid_guard", "PaidGuard")
    order_id = await db.create_order(
        telegram_id=test_uid,
        order_type="donate",
        amount_inr=10.0,
        media_id=None,
        media_title="Support Donation ₹10",
        quality="INR",
    )
    await db.mark_order_paid(order_id, "833727098844")

    bot = MagicMock()
    bot.delete_message = AsyncMock()

    stale_qr_msg = MagicMock()
    stale_qr_msg.message_id = 2201
    stale_qr_msg.chat = Chat(id=test_uid, type="private")
    stale_qr_msg.photo = [MagicMock()]
    stale_qr_msg.text = ""
    stale_qr_msg.delete = AsyncMock()
    stale_qr_msg.edit_reply_markup = AsyncMock()
    stale_qr_msg.answer = AsyncMock()

    state = MagicMock()
    state.clear = AsyncMock()
    state.set_state = AsyncMock()
    state.update_data = AsyncMock()

    # 1. Trying to tap Submit UTR on already-paid QR is blocked and retires stale QR
    cb_submit = MagicMock(spec=CallbackQuery)
    cb_submit.data = f"submit_utr:{order_id}"
    cb_submit.from_user = User(id=test_uid, is_bot=False, first_name="PaidGuard")
    cb_submit.message = stale_qr_msg
    cb_submit.bot = bot
    cb_submit.answer = AsyncMock()

    await cb_prompt_utr_submission(cb_submit, state)
    assert not state.set_state.called
    assert stale_qr_msg.delete.called
    assert "already been paid" in cb_submit.answer.call_args.args[0].lower()

    # 2. Trying to tap Cancel on already-paid order is blocked and keeps status='paid'
    stale_qr_msg.delete.reset_mock()
    cb_cancel = MagicMock(spec=CallbackQuery)
    cb_cancel.data = f"cancel_order:{order_id}"
    cb_cancel.from_user = User(id=test_uid, is_bot=False, first_name="PaidGuard")
    cb_cancel.message = stale_qr_msg
    cb_cancel.bot = bot
    cb_cancel.answer = AsyncMock()

    await cb_cancel_order(cb_cancel, state)
    assert "already paid" in cb_cancel.answer.call_args.args[0].lower()
    assert (await db.get_order(order_id))["status"] == "paid"

    # 3. Direct UTR submission against an already-paid order is rejected
    msg = MagicMock(spec=Message)
    msg.text = "999888777666"
    msg.from_user = User(id=test_uid, is_bot=False, first_name="PaidGuard")
    msg.chat = Chat(id=test_uid, type="private")
    msg.bot = bot
    msg.answer = AsyncMock()

    await process_utr_submission(msg, state, order_id, "999888777666")
    assert "Order Already Paid" in msg.answer.call_args.args[0]


@pytest.mark.asyncio
async def test_buy_plan_direct_creates_pending_order_and_qr():
    """Verify buy_plan:go generates pending sub_go order and sends UPI QR."""
    from handlers.payment import cb_buy_plan_direct

    bot = MagicMock()
    user_id = 888999000
    await db.add_or_update_user(user_id, "buyer", "Buyer")

    msg = MagicMock(spec=Message)
    msg.message_id = 999
    msg.chat = Chat(id=user_id, type="private")
    msg.delete = AsyncMock()
    msg.answer_photo = AsyncMock()
    photo_resp = MagicMock()
    photo_resp.message_id = 1000
    msg.answer_photo.return_value = photo_resp

    cb = MagicMock(spec=CallbackQuery)
    cb.data = "buy_plan:pro"
    cb.from_user = User(id=user_id, is_bot=False, first_name="Buyer")
    cb.message = msg
    cb.bot = bot
    cb.answer = AsyncMock()

    await cb_buy_plan_direct(cb)

    assert cb.answer.called
    assert msg.answer_photo.called
    latest = await db.get_latest_pending_order(user_id)
    assert latest is not None
    assert latest["order_type"] == "sub_pro"
    assert latest["amount_inr"] == 19.0



@pytest.mark.asyncio
async def test_short_status_callback_reads_saved_utr_without_charging_an_attempt(tmp_path):
    from database import Database
    from handlers.payment import cb_recheck_utr

    test_db = Database(tmp_path / "status.sqlite")
    await test_db.init_db()
    uid = 424242
    order_id = await test_db.create_order(uid, "sub_go", 9)
    utr = "412345678901"
    await test_db.record_order_utr(order_id, utr)

    callback = MagicMock()
    callback.data = f"recheck_utr:{order_id}"
    callback.from_user.id = uid
    callback.answer = AsyncMock()
    callback.message.edit_text = AsyncMock()
    verify = AsyncMock(return_value=(False, "Awaiting review"))
    with (
        patch("handlers.payment.db", test_db),
        patch("handlers.payment.payment_service.verify_order_utr", verify),
        patch("handlers.payment.payment_abuse_guard.check_payment_allowed", AsyncMock(return_value=(False, ""))),
    ):
        await cb_recheck_utr(callback, AsyncMock())

    verify.assert_awaited_once_with(order_id, utr, user_submission=False)
    callback.answer.assert_awaited_once()
    assert "Payment under review" in callback.message.edit_text.await_args.args[0]
