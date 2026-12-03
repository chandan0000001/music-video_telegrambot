"""
Quality and Format Selection Keyboards
Interactive inline buttons for choosing audio formats/bitrates and video resolutions.
"""
import asyncio
from utils.task_registry import task_token
from typing import List, Dict, Optional
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from config import SUBSCRIPTION_PLANS, is_4k_capable_plan, MIN_DONATE_AMOUNT, SUPPORTED_VIDEO_RESOLUTIONS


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
    """Label available resolutions with their access level."""
    resolutions = sorted(
        {res for res in available_resolutions if res in SUPPORTED_VIDEO_RESOLUTIONS and res[:-1].isdigit()},
        key=lambda res: int(res[:-1]),
    )
    buttons = []
    for res in resolutions:
        height = int(res[:-1])
        quality = {"1440p": "2K", "2160p": "4K"}.get(res, res)
        if height <= 720:
            label = f"{quality} · Free"
        elif is_admin or (has_active_sub and (height <= 1080 or is_4k_capable_plan(plan_tier))):
            label = f"{quality} · Unlocked"
        else:
            label = f"🔒 {quality} · {'VIP' if height <= 1080 else 'Pro / MAX'}"
        buttons.append(InlineKeyboardButton(text=label, callback_data=f"vdl:{video_id}:{res}"))
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([
        InlineKeyboardButton(text="‹ Download options", callback_data=f"sel:{video_id}"),
        InlineKeyboardButton(text="‹ Main menu", callback_data="menu:main"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def get_paywall_keyboard(
    video_id: str,
    quality: str,
    free_quality: Optional[str] = None,
    *,
    quota_exhausted: bool = False,
) -> InlineKeyboardMarkup:
    """Offer the lowest eligible pass and a way back to free video."""
    rows = []
    if not quota_exhausted:
        plan_key = "go" if int(quality[:-1]) <= 1080 else "pro"
        plan = SUBSCRIPTION_PLANS[plan_key]
        rows.append([InlineKeyboardButton(
            text=f"Get {plan['name']} · ₹{plan['price']}",
            callback_data=f"pay:{plan_key}:{video_id}:{quality}",
        )])
    if free_quality:
        rows.append([InlineKeyboardButton(
            text=f"Continue in {free_quality} · Free", callback_data=f"vdl:{video_id}:{free_quality}",
        )])
    rows.append([InlineKeyboardButton(text="‹ Video quality", callback_data=f"opt_video:{video_id}")])
    if not quota_exhausted:
        rows.append([
            InlineKeyboardButton(text="Compare plans", callback_data="menu:plan"),
            InlineKeyboardButton(text="Redeem coupon", callback_data="coupon:redeem"),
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
                    text="Submit 12-digit UTR",
                    callback_data=f"submit_utr:{order_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    text="Contact support",
                    url="https://t.me/coder_chandan"
                ),
                InlineKeyboardButton(
                    text="Cancel order",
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
                    text="Cancel order",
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
                    text="Contact support",
                    url="https://t.me/coder_chandan"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="Check status",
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
            InlineKeyboardButton(text="‹ Main menu", callback_data="menu:main")
        ]
    ])


def get_link_retry_keyboard(platform: str) -> InlineKeyboardMarkup:
    """Offer to retry the original platform link or return to the main menu."""
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="↻ Retry", callback_data=f"retry_link:{platform}"),
        InlineKeyboardButton(text="‹ Main menu", callback_data="menu:main"),
    ]])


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
