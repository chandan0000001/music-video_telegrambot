from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiogram.types import CallbackQuery, Message, Chat, User
from keyboards.quality_keyboard import get_admin_payment_alert_keyboard, get_utr_check_again_keyboard
from utils.text_format import legacy_to_html, callback_text
from utils.selection_session import SelectionSessionManager
from utils.callback_data import parse_callback


@pytest.mark.parametrize('text', ['**Payment** from @user_name <bad>', '*song [live] & remix*', '`<secret> &` **unclosed', '🔥' * 4000])
def test_safe_html_and_limits(text):
    rendered = legacy_to_html(text, limit=900)
    class Checker(HTMLParser):
        def __init__(self):
            super().__init__()
            self.stack = []
            self.text = ''
        def handle_starttag(self, tag, attrs):
            assert tag in ('b', 'code')
            assert not attrs
            self.stack.append(tag)
        def handle_endtag(self, tag):
            assert self.stack.pop() == tag
        def handle_data(self, data):
            self.text += data
    parser = Checker()
    parser.feed(rendered)
    assert not parser.stack
    assert len(parser.text.encode('utf-16-le')) <= 1800


def test_hindi_search_and_payment_callbacks_fit():
    assert len(callback_text('dosearch:', 'हिन्दी गाना 🔥' * 20).encode()) <= 64
    order_id = 'ORD_1796056558045_1234567890123_ABCDEF'
    for keyboard in [get_admin_payment_alert_keyboard(order_id, '123456789012'), get_utr_check_again_keyboard(order_id, '123456789012')]:
        assert all(len(button.callback_data.encode()) <= 64 for row in keyboard.inline_keyboard for button in row if button.callback_data)


def callback(uid, chat_id=-100, message_id=5, age=0):
    message = Message(message_id=message_id, date=datetime.now(timezone.utc)-timedelta(seconds=age), chat=Chat(id=chat_id, type='group'))
    return CallbackQuery(id='cb', from_user=User(id=uid, is_bot=False, first_name='User'), chat_instance='chat', message=message, data='opt_video:BjL7AuPsmEk')


@pytest.mark.asyncio
async def test_menu_owner_and_refreshed_timestamp():
    manager = SelectionSessionManager(ttl_seconds=600)
    await manager.register_session(None, 101, -100, 5)
    assert manager.check_validity(callback(101, age=1000))[0]  # refreshed registration
    assert not manager.check_validity(callback(102))[0]
    assert not manager.check_validity(callback(101, chat_id=-200))[0]
    manager.clear_session(101)
    assert not manager.check_validity(callback(102))[0]


@pytest.mark.asyncio
async def test_forged_video_id_rejected():
    cb = MagicMock(spec=CallbackQuery)
    cb.data = 'vdl:../../file:1080p'
    cb.answer = AsyncMock()
    assert await parse_callback(cb, 'vdl', 3) is None
    cb.answer.assert_awaited_once()


@pytest.mark.asyncio
async def test_status_explicit_html_is_not_double_escaped():
    from services.telegram_service import TelegramService
    message = AsyncMock()
    await TelegramService.update_status(message, '<b>Working &amp; waiting</b>', is_html=True)
    message.edit_text.assert_awaited_once_with('<b>Working &amp; waiting</b>', parse_mode='HTML')


def test_payment_annotations_resolve():
    from typing import get_type_hints
    from handlers.payment import _track_order_ui_message
    assert get_type_hints(_track_order_ui_message)['chat_id']


def test_service_error_preserves_safe_tags_without_double_escaping():
    from utils.text_format import service_error_html
    assert service_error_html('<b>Timed out</b> & retry') == '<b>Timed out</b> &amp; retry'
    assert service_error_html('<b><i>Broken</b>') == '<b><i>Broken</i></b>'
    assert '<a' not in service_error_html('<a href="https://example.com">error</a>')
