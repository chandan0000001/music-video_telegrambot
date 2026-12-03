"""
Main Menu Keyboards
Inline navigation buttons for start and help commands.
"""
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton


def get_main_menu_keyboard(is_admin: bool = False) -> InlineKeyboardMarkup:
    """Generate main navigation inline keyboard with user preferred layout matching sample UI."""
    buttons = [
        [
            InlineKeyboardButton(text="🔍 Search Music", callback_data="menu:search"),
            InlineKeyboardButton(text="▶️ YouTube Music", callback_data="menu:ytmusic"),
        ],
        [
            InlineKeyboardButton(text="𝕏 X / Twitter", callback_data="menu:twitter"),
            InlineKeyboardButton(text="📸 Instagram", callback_data="menu:instagram"),
        ],
        [
            InlineKeyboardButton(text="🎬 YouTube Video", callback_data="menu:video"),
        ],
        [
            InlineKeyboardButton(text="🎁 Invite & Earn VIP", callback_data="menu:referral"),
            InlineKeyboardButton(text="🎟️ Redeem Coupon", callback_data="coupon:redeem"),
        ],
        [
            InlineKeyboardButton(text="⚡ VIP Plans", callback_data="menu:plan"),
            InlineKeyboardButton(text="📊 My Status", callback_data="menu:status"),
        ],
        [
            InlineKeyboardButton(text="📜 My History", callback_data="menu:history"),
            InlineKeyboardButton(text="❔ Help", callback_data="menu:help"),
        ],
    ]

    if is_admin:
        buttons.append([
            InlineKeyboardButton(text="🔒 Privacy", callback_data="menu:privacy"),
            InlineKeyboardButton(text="💬 Support", url="https://t.me/coder_chandan"),
            InlineKeyboardButton(text="⚙️ Admin", callback_data="admin:dashboard")
        ])
    else:
        buttons.append([
            InlineKeyboardButton(text="🔒 Privacy", callback_data="menu:privacy"),
            InlineKeyboardButton(text="ℹ️ About", callback_data="menu:about"),
            InlineKeyboardButton(text="💬 Support", url="https://t.me/coder_chandan"),
        ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_ytmusic_menu_keyboard() -> InlineKeyboardMarkup:
    """Keyboard for dedicated YouTube Music Downloader hub."""
    return get_back_to_main_keyboard()


def get_twitter_menu_keyboard() -> InlineKeyboardMarkup:
    """Keyboard for dedicated X (Twitter) Downloader hub."""
    return get_back_to_main_keyboard()


def get_instagram_menu_keyboard() -> InlineKeyboardMarkup:
    """Keyboard for dedicated Instagram Downloader hub."""
    return get_back_to_main_keyboard()


def get_back_to_main_keyboard() -> InlineKeyboardMarkup:
    """Generate universal clean 'Back to Main Menu' keyboard for all sub-sections."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="‹ Main menu", callback_data="menu:main")
            ]
        ]
    )


def get_session_expired_keyboard() -> InlineKeyboardMarkup:
    """Generate clean 'Start Again' keyboard for expired windows and sessions."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🚀 Start Again (/start)", callback_data="menu:main")
            ]
        ]
    )


def get_plan_catalog_keyboard() -> InlineKeyboardMarkup:
    """Generate keyboard for VIP subscription plans catalog with direct buy options."""
    from config import SUBSCRIPTION_PLANS
    plan_rows = []
    for key in ("go", "pro", "max"):
        plan = SUBSCRIPTION_PLANS[key]
        plan_rows.append([
            InlineKeyboardButton(
                text=f"{plan['name']} · ₹{plan['price']} / {plan['days']} days",
                callback_data=f"buy_plan:{key}",
            )
        ])

    return InlineKeyboardMarkup(
        inline_keyboard=[
            *plan_rows,
            [
                InlineKeyboardButton(text="📊 My Account Status", callback_data="menu:status"),
                InlineKeyboardButton(text="🎟️ Redeem Coupon", callback_data="coupon:redeem"),
            ],
            [
                InlineKeyboardButton(text="‹ Main menu", callback_data="menu:main"),
            ]
        ]
    )


def get_status_keyboard() -> InlineKeyboardMarkup:
    """Generate keyboard for Account Status & Quota screen."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="⚡ View / Upgrade VIP Plans", callback_data="menu:plan"),
            ],
            [
                InlineKeyboardButton(text="🎟️ Redeem Coupon", callback_data="coupon:redeem"),
                InlineKeyboardButton(text="🎁 Invite & Earn VIP", callback_data="menu:referral"),
            ],
            [
                InlineKeyboardButton(text="‹ Main menu", callback_data="menu:main"),
            ]
        ]
    )


# Telegram reply keyboards live below the composer, like a native control panel.
HOME_ACTIONS = {
    "▶️ YOUTUBE": "youtube",
    "𝕏 X": "twitter",
    "𝕏 X/Twitter": "twitter",
    "🎵 SEARCH MUSIC": "search",
    "🎵 SEARCH SONG": "search",
    "☰ MORE": "more",
    "▶️ YOUTUBE MUSIC": "ytmusic",
    "📸 INSTAGRAM": "instagram",
    "𝕏 X / TWITTER": "twitter",
    "🎬 YOUTUBE VIDEO": "video",
    "🎁 INVITE & EARN": "referral",
    "🎟 REDEEM COUPON": "coupon",
    "📜 HISTORY": "history",
    "❔ HELP": "help",
    "❤️ DONATE": "donate",
    "💎 STATUS": "status",
    "📊 STATUS": "status",
    "⚡ VIP PLANS": "plan",
    "⚡ PLANS": "plan",
    "💎 PLANS": "plan",
    "🏠 MAIN MENU": "main",
    "⚙️ ADMIN": "admin",
}


def _reply_keyboard(rows, placeholder):
    from aiogram.types import ReplyKeyboardMarkup, KeyboardButton
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=label) for label in row] for row in rows],
        resize_keyboard=True,
        is_persistent=False,
        one_time_keyboard=False,
        input_field_placeholder=placeholder,
    )


def get_home_reply_keyboard(is_admin: bool = False):
    """Keep the primary download actions below the composer."""
    return _reply_keyboard([
        ["▶️ YOUTUBE", "📸 INSTAGRAM", "𝕏 X/Twitter"],
        ["🎵 SEARCH SONG", "☰ MORE"],
    ], "Paste a link or search for a song…")


def get_more_reply_keyboard(is_admin: bool = False):
    """Keep account, rewards, support and navigation in one place."""
    rows = [
        ["⚡ VIP PLANS", "💎 STATUS"],
        ["🎁 INVITE & EARN", "🎟 REDEEM COUPON"],
        ["📜 HISTORY", "❔ HELP"],
        ["❤️ DONATE", "⚙️ ADMIN"] if is_admin else ["❤️ DONATE"],
        ["🏠 MAIN MENU"],
    ]
    return _reply_keyboard(rows, "Choose an option or return to the main menu…")


def get_youtube_hub_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎧 Music & Audio", callback_data="menu:ytmusic"),
         InlineKeyboardButton(text="🎬 Video & Shorts", callback_data="menu:video")],
        [InlineKeyboardButton(text="‹ Main menu", callback_data="menu:main")],
    ])
