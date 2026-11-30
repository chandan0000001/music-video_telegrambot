"""
Quality and Format Selection Keyboards
Interactive inline buttons for choosing audio formats/bitrates and video resolutions.
"""
import asyncio
from utils.task_registry import task_token
from typing import List, Dict, Optional
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from config import SUBSCRIPTION_PLANS, is_4k_capable_plan, MIN_DONATE_AMOUNT


def get_audio_format_keyboard(video_id: str) -> InlineKeyboardMarkup:
    """Generate audio format selection buttons (MP3, M4A, WAV)."""
    buttons = [
        [
            InlineKeyboardButton(text="🎵 MP3", callback_data=f"afmt:{video_id}:mp3"),
            InlineKeyboardButton(text="🎶 M4A", callback_data=f"afmt:{video_id}:m4a"),
            InlineKeyboardButton(text="🎼 WAV", callback_data=f"afmt:{video_id}:wav"),
        ],
        [
            InlineKeyboardButton(text="🔙 Back", callback_data=f"sel:{video_id}"),
            InlineKeyboardButton(text="❌ Cancel", callback_data="cancel_action")
        ]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_audio_quality_keyboard(
    video_id: str,
    selected_format: str,
    approx_sizes: Optional[Dict[str, str]] = None
) -> InlineKeyboardMarkup:
    """Generate audio quality / bitrate selection buttons (128k, 192k, 320k)."""
    approx_sizes = approx_sizes or {}
    buttons = []

    bitrates = ["128", "192", "320"]
    for br in bitrates:
        text = f"⚡ {br} kbps"
        buttons.append([
            InlineKeyboardButton(
                text=text,
                callback_data=f"adl:{video_id}:{selected_format}:{br}"
            )
        ])

    buttons.append([
        InlineKeyboardButton(text="🔙 Change Format", callback_data=f"opt_audio:{video_id}"),
        InlineKeyboardButton(text="❌ Cancel", callback_data="cancel_action")
    ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_video_quality_keyboard(
    video_id: str,
    available_resolutions: List[str],
    is_admin: bool = False,
    has_active_sub: bool = False,
    plan_tier: Optional[str] = None,
) -> InlineKeyboardMarkup:
    """
    Generate video quality buttons sorted strictly from low to high.
    - 144p to 720p: 100% Free for all users.
    - 1080p: Unlocked with Light 1080p (₹9/mo) or higher pass.
    - 1440p / 2160p: Unlocked with Pro 4K (₹19/mo) or MAX VIP (₹149/yr).
    """
    go_p = SUBSCRIPTION_PLANS.get("go", {}).get("price", 9)
    pro_p = SUBSCRIPTION_PLANS.get("pro", {}).get("price", 19)
    can_4k = is_4k_capable_plan(plan_tier) if has_active_sub else False

    buttons = []
    # Two buttons per row for neat presentation
    row = []
    for res in available_resolutions:
        if res in ("144p", "240p", "360p", "480p", "720p"):
            btn_text = f"🎬 {res} (Free)"
        elif is_admin:
            btn_text = f"👑 {res} (Admin VIP)"
        elif res == "1080p":
            btn_text = "⚡ 1080p (VIP Pass)" if has_active_sub else f"🔒 1080p (₹{go_p}/mo)"
        else:
            btn_text = f"🚀 {res} (VIP Pass)" if can_4k else f"🔒 {res} (₹{pro_p}/mo)"
        row.append(InlineKeyboardButton(text=btn_text, callback_data=f"vdl:{video_id}:{res}"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)

    buttons.append([
        InlineKeyboardButton(text="🔙 Back", callback_data=f"sel:{video_id}"),
        InlineKeyboardButton(text="❌ Cancel", callback_data="cancel_action")
    ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_paywall_keyboard(video_id: str, quality: str) -> InlineKeyboardMarkup:
    """Keyboard for light monthly/annual passes (₹9 1080p, ₹19 2K/4K, ₹149/yr Max)."""
    go_p = SUBSCRIPTION_PLANS.get("go", {}).get("price", 9)
    pro_p = SUBSCRIPTION_PLANS.get("pro", {}).get("price", 19)
    max_p = SUBSCRIPTION_PLANS.get("max", {}).get("price", 149)

    rows = []
    if quality == "1080p":
        rows.append([
            InlineKeyboardButton(
                text=f"⚡ Light 1080p (30 Days) — ₹{go_p}",
                callback_data=f"pay:go:{video_id}:{quality}"
            )
        ])
    rows.append([
        InlineKeyboardButton(
            text=f"🚀 Pro 4K Pass (30 Days) — ₹{pro_p}",
            callback_data=f"pay:pro:{video_id}:{quality}"
        )
    ])
    rows.append([
        InlineKeyboardButton(
            text=f"👑 Max VIP Annual (1 Year) — ₹{max_p}",
            callback_data=f"pay:max:{video_id}:{quality}"
        )
    ])
    rows.append([
        InlineKeyboardButton(
            text="🎟️ Have a Coupon Code? Redeem Here",
            callback_data="coupon:redeem"
        )
    ])
    rows.append([
        InlineKeyboardButton(
            text="🔙 Back to Video Qualities",
            callback_data=f"opt_video:{video_id}"
        ),
        InlineKeyboardButton(text="❌ Cancel", callback_data="cancel_action")
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def get_donate_keyboard() -> InlineKeyboardMarkup:
    """Keyboard with INR UPI donation presets (strictly >= MIN_DONATE_AMOUNT)."""
    min_amt = max(4, MIN_DONATE_AMOUNT)
    presets = sorted({min_amt, 10, 21, 51, 101})
    row1 = [InlineKeyboardButton(text=f"❤️ ₹{a}", callback_data=f"donate_amt:{a}") for a in presets[:3]]
    row2 = [InlineKeyboardButton(text=f"🚀 ₹{a}", callback_data=f"donate_amt:{a}") for a in presets[3:]]
    rows = [row1]
    if row2:
        rows.append(row2)
    rows.append([
        InlineKeyboardButton(text=f"✏️ Custom Amount (Min ₹{min_amt})", callback_data="donate:custom")
    ])
    rows.append([
        InlineKeyboardButton(text="❌ Cancel", callback_data="cancel_action")
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def get_payment_qr_keyboard(order_id: str, upi_uri: str = "") -> InlineKeyboardMarkup:
    """Keyboard shown under Dynamic QR Code."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Submit 12-Digit UTR",
                    callback_data=f"submit_utr:{order_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    text="💬 Contact Admin (@coder_chandan)",
                    url="https://t.me/coder_chandan"
                ),
                InlineKeyboardButton(
                    text="❌ Cancel Order",
                    callback_data=f"cancel_order:{order_id}"
                )
            ]
        ]
    )


def get_utr_input_keyboard(order_id: str) -> InlineKeyboardMarkup:
    """Keyboard shown when prompting user for 12-digit UTR submission."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="❌ Cancel Order",
                    callback_data=f"cancel_order:{order_id}"
                )
            ]
        ]
    )


def get_utr_check_again_keyboard(order_id: str, utr: str) -> InlineKeyboardMarkup:
    """Keyboard shown if UTR is not yet detected in Gmail (e.g. slight delay or typo)."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💬 Contact Admin (@coder_chandan)",
                    url="https://t.me/coder_chandan"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🔄 Re-check Status",
                    callback_data=f"recheck_utr:{order_id}"
                ),
                InlineKeyboardButton(
                    text="✏️ Re-enter UTR",
                    callback_data=f"submit_utr:{order_id}"
                )
            ],
            [
                InlineKeyboardButton(text="🔙 Main Menu", callback_data="menu:main")
            ]
        ]
    )


def get_admin_payment_alert_keyboard(order_id: str, utr: str) -> InlineKeyboardMarkup:
    """Allows Admin to 1-tap force approve an order if needed."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Force Approve & Deliver",
                    callback_data=f"admin_approve:{order_id}"
                ),
                InlineKeyboardButton(
                    text="❌ Reject",
                    callback_data=f"admin_reject:{order_id}"
                )
            ]
        ]
    )


def get_retry_keyboard(
    retry_callback: str,
    back_callback: str
) -> InlineKeyboardMarkup:
    """Generate inline retry keyboard when download or processing fails."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🔄 Retry Download", callback_data=retry_callback)
        ],
        [
            InlineKeyboardButton(text="🔙 Change Quality", callback_data=back_callback),
            InlineKeyboardButton(text="❌ Cancel", callback_data="cancel_action")
        ]
    ])


def get_cancel_download_keyboard(user_id: int) -> InlineKeyboardMarkup:
    """Generate inline cancellation button shown during active downloads."""
    try:
        task = asyncio.current_task()
    except RuntimeError:
        task = None
    suffix = f":{task_token(task)}" if task else ""
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🛑 Cancel Download", callback_data=f"cancel_dl:{user_id}{suffix}")
        ]
    ])


def get_youtube_music_keyboard(video_id: str) -> InlineKeyboardMarkup:
    """
    Generate optimized YouTube Music fast-download keyboard.
    Allows 1-tap instant download for top audio bitrates, plus format/video options.
    """
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="⚡ MP3 320 kbps (High)", callback_data=f"adl:{video_id}:mp3:320"),
            InlineKeyboardButton(text="⚡ MP3 192 kbps (Standard)", callback_data=f"adl:{video_id}:mp3:192"),
        ],
        [
            InlineKeyboardButton(text="⚡ MP3 128 kbps (Fast)", callback_data=f"adl:{video_id}:mp3:128"),
            InlineKeyboardButton(text="🎶 M4A (AAC)", callback_data=f"adl:{video_id}:m4a:192"),
        ],
        [
            InlineKeyboardButton(text="🎼 Lossless WAV", callback_data=f"adl:{video_id}:wav:320"),
            InlineKeyboardButton(text="🎬 Video (MP4)", callback_data=f"opt_video:{video_id}"),
        ],
        [
            InlineKeyboardButton(text="❌ Cancel", callback_data="cancel_action")
        ]
    ])
