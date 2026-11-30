from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from aiogram import Bot
from aiogram.types import Message, Chat, User, ReplyKeyboardRemove, InlineKeyboardMarkup
from handlers.home import handle_home_button
from keyboards.main_menu import get_home_reply_keyboard, get_main_menu_keyboard, HOME_ACTIONS


def test_persistent_keyboard_layout():
    keyboard = get_home_reply_keyboard()
    assert [b.text for b in keyboard.keyboard[0]] == ["❤️ DONATE", "🎵 SEARCH SONG"]
    assert [b.text for b in keyboard.keyboard[1]] == ["▶️ YOUTUBE", "📸 INSTAGRAM", "𝕏 X/Twitter"]
    assert [b.text for b in keyboard.keyboard[2]] == ["💎 STATUS", "☰ MORE"]
    assert not keyboard.is_persistent and not keyboard.one_time_keyboard
    assert [len(row) for row in keyboard.keyboard] == [2, 3, 2]
    assert all(button.text in HOME_ACTIONS for row in keyboard.keyboard for button in row)
    assert all(button.text != '⚙️ ADMIN' for row in keyboard.keyboard for button in row)


@pytest.mark.asyncio
@pytest.mark.parametrize('label,target,command', [
    ('🎵 SEARCH SONG', 'handlers.search.cmd_search', '/search'),
    ('▶️ YOUTUBE MUSIC', 'handlers.ytmusic.cmd_ytmusic', '/ytmusic'),
    ('🎟 REDEEM COUPON', 'handlers.coupons.cmd_redeem_coupon', '/coupon'),
    ('💎 STATUS', 'handlers.start.cmd_or_cb_status', '/status'),
    ('⚡ VIP PLANS', 'handlers.start.cmd_or_cb_plan', '/plan'),
])
async def test_reply_button_routes_command_without_label_as_query(label, target, command):
    bot = Bot(token='123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi')
    message = Message(message_id=1, date=datetime.now(timezone.utc),
                      chat=Chat(id=123, type='private'),
                      from_user=User(id=123, first_name='Test', is_bot=False),
                      text=label).as_(bot)
    state = AsyncMock()
    with patch(target, new_callable=AsyncMock) as handler:
        await handle_home_button(message, state)
        passed = handler.call_args.args[0]
        assert passed.text == command
        assert passed.from_user.id == 123
        assert passed.bot is bot
        state.clear.assert_awaited_once()
    await bot.session.close()


@pytest.mark.asyncio
async def test_more_and_main_menu_replace_keyboard_and_clear_input_state():
    bot = Bot(token='123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi')
    state = AsyncMock()
    for label, expected_rows in [('☰ MORE', [2, 2, 1]), ('🏠 MAIN MENU', [2, 3, 2])]:
        message = Message(message_id=1, date=datetime.now(timezone.utc),
                          chat=Chat(id=123, type='private'),
                          from_user=User(id=123, first_name='Test', is_bot=False),
                          text=label).as_(bot)
        with patch.object(Message, 'answer', new_callable=AsyncMock) as answer:
            await handle_home_button(message, state)
            answer.assert_awaited_once()
            keyboard = answer.call_args.kwargs['reply_markup']
            assert [len(row) for row in keyboard.keyboard] == expected_rows
            if label == '☰ MORE':
                labels = [b.text for row in keyboard.keyboard for b in row]
                assert '🙈 HIDE BAR' not in labels
                assert keyboard.keyboard[-1][0].text == '🏠 MAIN MENU'
            else:
                assert keyboard.keyboard[0] and [b.text for b in keyboard.keyboard[0]] == [
                    '❤️ DONATE', '🎵 SEARCH SONG'
                ]
    assert state.clear.await_count == 2
    await bot.session.close()


@pytest.mark.asyncio
async def test_start_shows_collapsible_quick_bar_only_and_cancel_stays_clean(tmp_path):
    from aiogram.types import ReplyKeyboardMarkup
    from database import Database
    from handlers.payment import cb_cancel_order
    from handlers.start import cb_cancel_action, cb_main_menu, cmd_start

    test_db = Database(db_path=tmp_path / "start_ui.db")
    await test_db.init_db()
    bot = Bot(token='123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi')
    state = AsyncMock()

    message = Message(
        message_id=1,
        date=datetime.now(timezone.utc),
        chat=Chat(id=321, type='private'),
        from_user=User(id=321, first_name='Tester', is_bot=False),
        text='/start',
    ).as_(bot)

    with patch("handlers.start.db", test_db), patch.object(
        Message, "answer", new_callable=AsyncMock
    ) as answer:
        await cmd_start(message, state)
        answer.assert_awaited_once()
        markup = answer.await_args.kwargs["reply_markup"]
        assert isinstance(markup, ReplyKeyboardMarkup)
        assert not markup.is_persistent
        assert [b.text for b in markup.keyboard[0]] == ["❤️ DONATE", "🎵 SEARCH SONG"]
        assert [b.text for b in markup.keyboard[1]] == ["▶️ YOUTUBE", "📸 INSTAGRAM", "𝕏 X/Twitter"]

    # Cancelling inline menu or order returns Quick Bar cleanly without 15-button inline clutter
    cb_cancel = MagicMock()
    cb_cancel.from_user = MagicMock(id=321)
    cb_cancel.answer = AsyncMock()
    cb_cancel.message = MagicMock()
    cb_cancel.message.delete = AsyncMock()
    cb_cancel.message.answer = AsyncMock()
    await cb_cancel_action(cb_cancel, state)
    cb_cancel.message.delete.assert_awaited_once()
    assert isinstance(cb_cancel.message.answer.await_args.kwargs["reply_markup"], ReplyKeyboardMarkup)

    order_id = await test_db.create_order(telegram_id=321, order_type="donate", amount_inr=10.0)
    cb_ord = MagicMock()
    cb_ord.data = f"cancel_order:{order_id}"
    cb_ord.from_user = MagicMock(id=321)
    cb_ord.answer = AsyncMock()
    cb_ord.message = MagicMock()
    cb_ord.message.delete = AsyncMock()
    cb_ord.message.answer = AsyncMock()
    with patch("handlers.payment.db", test_db):
        await cb_cancel_order(cb_ord, state)
    cb_ord.message.delete.assert_awaited_once()
    # Donation cancel: clean callback answer only, no overlay message
    cb_ord.answer.assert_awaited_once()

    # menu:main returns clean collapsible Quick Bar
    cb_main = MagicMock()
    cb_main.from_user = MagicMock(id=321)
    cb_main.answer = AsyncMock()
    cb_main.message = MagicMock()
    cb_main.message.answer = AsyncMock()
    await cb_main_menu(cb_main, state)
    assert cb_main.message.delete.called
    assert isinstance(cb_main.message.answer.await_args.kwargs["reply_markup"], ReplyKeyboardMarkup)

    await bot.session.close()


def test_admin_tools_only_on_more_page():
    from keyboards.main_menu import get_more_reply_keyboard
    assert len(get_home_reply_keyboard(True).keyboard) == 3
    user_labels = [b.text for row in get_more_reply_keyboard().keyboard for b in row]
    admin_labels = [b.text for row in get_more_reply_keyboard(True).keyboard for b in row]
    assert '⚙️ ADMIN' not in user_labels
    assert '🙈 HIDE BAR' not in user_labels
    assert '❤️ DONATE' not in user_labels  # moved cleanly to first page!
    assert '⚙️ ADMIN' in admin_labels
    assert admin_labels[-2:] == ['⚙️ ADMIN', '🏠 MAIN MENU']


@pytest.mark.asyncio
async def test_status_button_shows_active_plan(tmp_path):
    """Tapping 💎 STATUS or running /status renders the user's currently active plan."""
    from database import Database

    test_db = Database(db_path=tmp_path / "status_ui.db")
    await test_db.init_db()
    await test_db.add_or_update_user(telegram_id=555123, username="vipuser", first_name="VIP")
    await test_db.activate_subscription(telegram_id=555123, plan_tier="max", custom_days=365)

    bot = Bot(token='123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi')
    state = AsyncMock()
    message = Message(
        message_id=10,
        date=datetime.now(timezone.utc),
        chat=Chat(id=555123, type='private'),
        from_user=User(id=555123, first_name='VIP', is_bot=False),
        text='💎 STATUS',
    ).as_(bot)

    with patch("handlers.start.db", test_db), patch.object(
        Message, "answer", new_callable=AsyncMock
    ) as answer:
        await handle_home_button(message, state)
        answer.assert_awaited_once()
        rendered_text = answer.await_args.kwargs["text"]
        assert "Active Plan:" in rendered_text
        assert "MAX VIP" in rendered_text

    await bot.session.close()
