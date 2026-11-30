"""
Start, Help, and About Command Handlers
"""
from utils.text_format import legacy_to_html
import html
import logging
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, ReplyKeyboardRemove
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext

from config import ADMIN_IDS
from database import db
from keyboards.main_menu import (
    get_main_menu_keyboard,
    get_back_to_main_keyboard,
    get_home_reply_keyboard,
    get_plan_catalog_keyboard,
    get_status_keyboard,
)
from keyboards.search_keyboard import get_media_type_keyboard
from services.media_service import media_service

logger = logging.getLogger(__name__)
router = Router(name="start_router")


def get_welcome_text(user_name: str = "Music Lover") -> str:
    """Clean, mobile-friendly welcome card."""
    return (
        "🎧 <b>Music &amp; Video Downloader</b>\n"
        "────────────────────\n"
        "▶️ YouTube · 📸 Instagram or X\n"
        "🎵 Studio Audio (MP3, M4A, WAV)\n"
        "🎬 HD &amp; 4K Video (up to 2 GB)\n\n"
        f"👋 Welcome, <b>{html.escape(user_name)}</b>!\n"
        "💡 <i>Use the menu below or paste any link to start.</i>"
    )


MAIN_MENU_TEXT = (
    "⚡ <b>MAIN MENU</b>\n"
    "────────────────────\n"
    "Choose an option below or paste any supported link."
)


WELCOME_TEXT = get_welcome_text("Music Lover")

HELP_TEXT = (
    "📖 <b>USER GUIDE</b>\n"
    "────────────────────\n"
    "🎯 <b>Quick Ways to Download:</b>\n"
    "• 🎵 <b>Song Search:</b> Send any song title or artist\n"
    "• ▶️ <b>YouTube:</b> Paste any YouTube or YT Music link\n"
    "• 📸 <b>Instagram:</b> Reels, Posts, Stories, Albums &amp; Profiles\n"
    "• 𝕏 <b>X (Twitter):</b> Tweets with HD video, GIF, or photos\n\n"
    "⚡ <b>Formats &amp; Quality:</b>\n"
    "• 🎧 <b>Audio:</b> MP3 (128k–320k), M4A, Lossless WAV\n"
    "• 🎬 <b>Free Video:</b> 144p – 720p HD\n"
    "• 👑 <b>VIP Video:</b> 1080p Full HD, 2K (1440p) &amp; 4K (2160p)\n\n"
    "💡 <b>Commands:</b> <code>/start</code> · <code>/plan</code> · <code>/ytmusic</code> · "
    "<code>/instagram</code> · <code>/twitter</code> · <code>/history</code> · <code>/privacy</code>"
)

ABOUT_TEXT = (
    "ℹ️ <b>ABOUT BOT</b>\n"
    "────────────────────\n"
    "• <b>Bot:</b> Music &amp; Video Downloader (@songsuperzxbot)\n"
    "• <b>Engine:</b> Python 3.12+, aiogram 3, yt-dlp, FFmpeg &amp; MTProto\n"
    "• <b>Developer:</b> @coder_chandan\n"
    "• <b>Support / Inquiries:</b> Contact Admin (@coder_chandan)\n\n"
    "🔒 <i>30-Min Auto-Drain: Temporary files are deleted automatically after delivery.</i>"
)


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    """Handle /start command with deep-linking support for referrals and inline downloads."""
    await state.clear()
    user = message.from_user
    if not user:
        return

    from utils.selection_session import selection_session_manager
    selection_session_manager.clear_session(user.id)

    # Check if user is blocked
    if await db.is_user_blocked(user.id):
        await message.answer("🚫 *You have been restricted from using this service.*")
        return

    # Upsert user record
    await db.add_or_update_user(
        telegram_id=user.id,
        username=user.username,
        first_name=user.first_name
    )

    first_name = (user.first_name or "Music Lover")
    is_admin = user.id in ADMIN_IDS

    # Inspect deep link payload if present
    payload = ""
    if message.text:
        parts = message.text.split(maxsplit=1)
        if len(parts) > 1:
            payload = parts[1].strip()

    # Case 1: Download Deep Link from Inline Query (@songsuperzxbot)
    if payload.startswith("dl_"):
        video_id = payload[3:].strip()
        from utils.validators import YOUTUBE_ID_PATTERN
        if YOUTUBE_ID_PATTERN.fullmatch(video_id):
            try:
                info_success, info, _ = await media_service.get_media_info(f"https://www.youtube.com/watch?v={video_id}")
                title = info.get("title", f"Track {video_id}") if (info_success and info) else f"Track {video_id}"
                duration = (info.get("duration_str") or info.get("duration_string") or "N/A") if (info_success and info) else "N/A"
            except Exception:
                title = f"Track {video_id}"
                duration = "N/A"

            safe_title = html.escape(title)
            safe_dur = html.escape(duration)
            card_text = (
                f"🎯 <b>Selected Media:</b> {safe_title}\n"
                f"⏱ <b>Duration:</b> <code>{safe_dur}</code>\n\n"
                "How would you like to download this media?\n\n"
                "• 🎧 <b>Audio:</b> MP3 (128k–320k), M4A, or WAV\n"
                "• 🎬 <b>Video:</b> MP4 from 144p up to 4K UHD"
            )
            try:
                card_msg = await message.answer(
                    text=card_text,
                    reply_markup=get_media_type_keyboard(video_id),
                    parse_mode="HTML"
                )
            except Exception:
                card_msg = await message.answer(
                    text=f"🎯 Selected Media: {title}\n⏱ Duration: {duration}\n\nSelect download type below:",
                    reply_markup=get_media_type_keyboard(video_id),
                    parse_mode=None
                )
            from utils.selection_session import selection_session_manager
            chat_id = getattr(getattr(message, "chat", None), "id", user.id)
            await selection_session_manager.register_session(
                bot=message.bot,
                user_id=user.id,
                chat_id=chat_id,
                message_id=getattr(card_msg, "message_id", None),
                video_id=video_id
            )
            return

    # Case 2: Referral Invite Deep Link (ref_<inviter_id>)
    welcome_prefix = ""
    if payload.startswith("ref_"):
        inviter_str = payload[4:].strip()
        if inviter_str.isdigit():
            inviter_id = int(inviter_str)
            if inviter_id != user.id:
                success, total_refs, milestone_unlocked = await db.record_referral(inviter_id, user.id)
                if success:
                    welcome_prefix = "🎁 Welcome! You joined using a friend's invite link.\n\n"
                    # Notify inviter of friend join / VIP milestone
                    try:
                        if milestone_unlocked:
                            await message.bot.send_message(
                                chat_id=inviter_id,
                                text=(
                                    "🎉 <b>Referral Milestone Unlocked!</b>\n\n"
                                    f"Your friend <b>{html.escape(first_name)}</b> just joined using your invite link!\n"
                                    f"🏆 Total friends invited: <b>{total_refs}</b>\n"
                                    "🎁 <b>+7 Days of VIP Access</b> have been automatically credited to your account!\n\n"
                                    "Enjoy high-speed Full HD downloads! 🚀"
                                ),
                                parse_mode="HTML"
                            )
                        else:
                            needed = 3 - (total_refs % 3)
                            await message.bot.send_message(
                                chat_id=inviter_id,
                                text=(
                                    "👤 <b>New Friend Joined!</b>\n\n"
                                    f"<b>{html.escape(first_name)}</b> joined using your invite link.\n"
                                    f"📊 Total invited: <b>{total_refs}</b>\n"
                                    f"🎯 Invite <b>{needed} more</b> friend(s) to unlock <b>7 Days VIP free</b>!"
                                ),
                                parse_mode="HTML"
                            )
                    except Exception as e:
                        logger.warning(f"Failed to notify inviter {inviter_id}: {e}")

    await message.answer(
        text=welcome_prefix + get_welcome_text(first_name),
        reply_markup=get_home_reply_keyboard(is_admin),
        parse_mode="HTML"
    )


@router.message(Command("hide"))
async def cmd_hide(message: Message) -> None:
    """Hide the bottom quick bar cleanly on explicit user request."""
    await message.answer(
        text="🙈 <b>Quick Bar hidden.</b>\nSend /start anytime to bring it back.",
        reply_markup=ReplyKeyboardRemove(),
        parse_mode="HTML"
    )


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    """Handle /help command."""
    await message.answer(
        text=HELP_TEXT,
        reply_markup=get_back_to_main_keyboard(),
        parse_mode="HTML"
    )


@router.message(Command("about"))
async def cmd_about(message: Message) -> None:
    """Handle /about command."""
    await message.answer(
        text=ABOUT_TEXT,
        reply_markup=get_back_to_main_keyboard(),
        parse_mode="HTML"
    )


@router.message(Command("status"))
@router.callback_query(F.data == "menu:status")
async def cmd_or_cb_status(event: Message | CallbackQuery) -> None:
    """Display user's current account status, active subscription, remaining HD quota, and expiry."""
    from utils.time_utils import format_ist
    from config import SUBSCRIPTION_PLANS

    user = event.from_user
    if not user:
        return

    is_admin = user.id in ADMIN_IDS
    sub = await db.get_user_subscription(user.id)

    if is_admin:
        text = (
            "👑 <b>MY ACCOUNT &amp; USAGE STATUS</b>\n"
            "────────────────────\n"
            "• <b>Tier:</b> 👑 Administrator (Unlimited VIP)\n"
            "• <b>Video Quality:</b> 144p – 4K UHD Unlocked\n"
            "• <b>Daily HD Quota:</b> Unlimited\n"
            "• <b>Queue Priority:</b> Maximum (Instant Download)\n"
            "• <b>Status:</b> 🟢 Permanent Active"
        )
    elif sub and sub.get("is_active"):
        tier_key = (sub.get("plan_tier") or "go").lower()
        badge = SUBSCRIPTION_PLANS.get(tier_key, {}).get("badge", f"⚡ {tier_key.capitalize()} Pass")
        exp_ist = format_ist(sub.get("expiry_date"))
        used = int(sub.get("today_used", 0))
        limit = max(1, int(sub.get("daily_limit", 1)))
        remaining = int(sub.get("today_remaining", 0))
        text = (
            "📊 <b>MY ACCOUNT &amp; USAGE STATUS</b>\n"
            "────────────────────\n"
            f"• <b>Active Plan:</b> <b>{html.escape(badge)}</b>\n"
            f"• <b>Today's HD Quota:</b> <code>{remaining}/{limit}</code> remaining (used {used})\n"
            f"• <b>Audio Downloads:</b> Unlimited (320kbps MP3 / M4A / FLAC)\n"
            f"• <b>Expires On:</b> <code>{html.escape(exp_ist)}</code>\n"
            f"• <b>Status:</b> 🟢 Active Subscription\n\n"
            "⚡ <i>Failed or cancelled VIP downloads automatically refund your quota.</i>"
        )
    else:
        text = (
            "📊 <b>MY ACCOUNT &amp; USAGE STATUS</b>\n"
            "────────────────────\n"
            "• <b>Current Tier:</b> 🟢 Normal (Free Tier)\n"
            "• <b>Audio Downloads:</b> Unlimited (MP3 / M4A / WAV)\n"
            "• <b>Video Downloads:</b> Unlimited 144p – 720p HD\n"
            "• <b>1080p &amp; 4K UHD:</b> 🔒 Locked (VIP Required)\n"
            "• <b>Daily VIP Quota:</b> <code>0/0</code> videos remaining\n\n"
            "💡 <i>Upgrade to VIP to unlock 1080p Full HD, 4K UHD, and priority high-speed downloads!</i>"
        )

    kb = get_status_keyboard()
    if isinstance(event, CallbackQuery):
        await event.answer()
        if event.message:
            try:
                await event.message.edit_text(text=text, reply_markup=kb, parse_mode="HTML")
            except Exception:
                await event.message.answer(text=text, reply_markup=kb, parse_mode="HTML")
    else:
        await event.answer(text=text, reply_markup=kb, parse_mode="HTML")


@router.message(Command("plan", "vip", "upgrade"))
@router.callback_query(F.data == "menu:plan")
async def cmd_or_cb_plan(event: Message | CallbackQuery) -> None:
    """Display VIP subscription plans catalogue, pricing, features, and direct checkout."""
    from config import SUBSCRIPTION_PLANS

    user = event.from_user
    if not user:
        return

    go_p = SUBSCRIPTION_PLANS.get("go", {}).get("price", 9)
    go_l = SUBSCRIPTION_PLANS.get("go", {}).get("daily_limit", 30)
    pro_p = SUBSCRIPTION_PLANS.get("pro", {}).get("price", 19)
    pro_l = SUBSCRIPTION_PLANS.get("pro", {}).get("daily_limit", 60)
    max_p = SUBSCRIPTION_PLANS.get("max", {}).get("price", 149)
    max_l = SUBSCRIPTION_PLANS.get("max", {}).get("daily_limit", 150)

    text = (
        "💎 <b>VIP SUBSCRIPTION PLANS &amp; PRICING</b>\n"
        "────────────────────\n"
        "Upgrade to VIP for crystal-clear 1080p &amp; 4K UHD video downloads, ultra-fast servers, and queue bypass.\n\n"
        f"⚡ <b>Light 1080p Pass — ₹{go_p} / 30 Days</b>\n"
        f"• 1080p Full HD video downloads unlocked\n"
        f"• <b>{go_l} HD Videos/day</b> daily limit\n"
        "• High-speed dedicated bandwidth\n\n"
        f"🚀 <b>Pro 4K Pass — ₹{pro_p} / 30 Days</b>\n"
        "• 1080p, 1440p (2K) &amp; 2160p (4K UHD) unlocked\n"
        f"• <b>{pro_l} HD/4K Videos/day</b> daily limit\n"
        "• High queue priority &amp; faster delivery\n\n"
        f"👑 <b>MAX VIP Annual — ₹{max_p} / 1 Year</b> 🔥 <i>(Best Value • Save 35%)</i>\n"
        "• All resolutions unlocked (1080p, 2K, 4K UHD, 2GB+)\n"
        f"• <b>{max_l} HD/4K Videos/day</b> daily limit\n"
        "• Highest priority queue (Instant Download)\n"
        "• 365 Days uninterrupted VIP access\n\n"
        "👇 <i>Tap a plan below to generate an instant UPI QR code:</i>"
    )

    kb = get_plan_catalog_keyboard()
    if isinstance(event, CallbackQuery):
        await event.answer()
        if event.message:
            try:
                await event.message.edit_text(text=text, reply_markup=kb, parse_mode="HTML")
            except Exception:
                await event.message.answer(text=text, reply_markup=kb, parse_mode="HTML")
    else:
        await event.answer(text=text, reply_markup=kb, parse_mode="HTML")


@router.callback_query(F.data == "menu:about")
async def cb_about_menu(callback: CallbackQuery) -> None:
    """Display about card from inline menu."""
    await callback.answer()
    if callback.message:
        try:
            await callback.message.edit_text(
                text=ABOUT_TEXT,
                reply_markup=get_back_to_main_keyboard(),
                parse_mode="HTML"
            )
        except Exception:
            await callback.message.answer(
                text=ABOUT_TEXT,
                reply_markup=get_back_to_main_keyboard(),
                parse_mode="HTML"
            )


PRIVACY_TEXT = (
    "🛡️ <b>Privacy Policy (@songsuperzxbot)</b>\n\n"
    "We are committed to absolute data privacy and minimal information collection:\n\n"
    "🔒 <b>Zero Permanent Media Retention:</b>\n"
    "All downloaded videos, reels, and audio tracks are processed in temporary folders and <b>permanently deleted immediately</b> after delivery to your chat.\n\n"
    "👤 <b>Data We Store:</b>\n"
    "• Numerical Telegram ID & Name (to manage download quotas & VIP status)\n"
    "• Recent search & download history (viewable only by you in /history)\n"
    "• 12-digit UPI UTR for payment validation (NO bank credentials or PINs)\n\n"
    "🚫 <b>What We Never Do:</b>\n"
    "• We never sell, rent, or trade your data with third parties\n"
    "• We never read or inspect messages in group chats\n"
    "• We never send unsolicited spam or marketing broadcasts\n\n"
    "🗑️ <b>Data Deletion:</b>\n"
    "Contact @coder_chandan anytime to request permanent erasure of your account data."
)


@router.message(Command("privacy", "policy"))
async def cmd_privacy(message: Message) -> None:
    """Handle /privacy or /policy command."""
    await message.answer(
        text=PRIVACY_TEXT,
        reply_markup=get_back_to_main_keyboard(),
        parse_mode="HTML"
    )


@router.callback_query(F.data == "menu:privacy")
async def cb_privacy_menu(callback: CallbackQuery) -> None:
    """Display privacy policy from menu."""
    await callback.answer()
    if callback.message:
        try:
            await callback.message.edit_text(
                text=PRIVACY_TEXT,
                reply_markup=get_back_to_main_keyboard(),
                parse_mode="HTML"
            )
        except Exception:
            await callback.message.answer(
                text=PRIVACY_TEXT,
                reply_markup=get_back_to_main_keyboard(),
                parse_mode="HTML"
            )


@router.callback_query(F.data == "menu:main")
async def cb_main_menu(callback: CallbackQuery, state: FSMContext) -> None:
    """Return to clean Quick Bar main menu without inline button clutter."""
    await callback.answer()
    await state.clear()
    user_id = callback.from_user.id if callback.from_user else 0
    from utils.selection_session import selection_session_manager
    selection_session_manager.clear_session(user_id)
    is_admin = user_id in ADMIN_IDS
    if callback.message:
        try:
            await callback.message.delete()
        except Exception:
            try:
                await callback.message.edit_reply_markup(reply_markup=None)
            except Exception:
                pass
        await callback.message.answer(
            MAIN_MENU_TEXT, reply_markup=get_home_reply_keyboard(is_admin), parse_mode="HTML"
        )


@router.callback_query(F.data == "menu:help")
async def cb_help_menu(callback: CallbackQuery) -> None:
    """Display help from menu."""
    await callback.answer()
    if callback.message:
        if callback.message.photo:
            try:
                await callback.message.delete()
            except Exception:
                pass
            await callback.message.answer(
                text=HELP_TEXT,
                reply_markup=get_back_to_main_keyboard(),
                parse_mode="HTML"
            )
        else:
            try:
                await callback.message.edit_text(
                    text=HELP_TEXT,
                    reply_markup=get_back_to_main_keyboard(),
                    parse_mode="HTML"
                )
            except Exception:
                await callback.message.answer(
                    text=HELP_TEXT,
                    reply_markup=get_back_to_main_keyboard(),
                    parse_mode="HTML"
                )


@router.callback_query(F.data == "cancel_action")
async def cb_cancel_action(callback: CallbackQuery, state: FSMContext) -> None:
    """Cancel current inline flow cleanly without dumping a cluttered 15-button grid."""
    await state.clear()
    user_id = callback.from_user.id if callback.from_user else 0
    from utils.selection_session import selection_session_manager
    selection_session_manager.clear_session(user_id)
    is_admin = user_id in ADMIN_IDS

    if callback.message:
        try:
            await callback.message.delete()
        except Exception:
            pass
        await callback.message.answer(
            text="❌ Cancelled. Choose an option below or paste any link.",
            reply_markup=get_home_reply_keyboard(is_admin),
        )
    await callback.answer("Cancelled")


@router.callback_query(F.data.startswith("cancel_dl"))
async def cb_cancel_active_download(callback: CallbackQuery) -> None:
    """Abort an active in-flight download immediately."""
    from utils.task_registry import task_registry
    from utils.queue_manager import queue_manager
    parts = callback.data.split(":")
    if len(parts) not in (2, 3) or not parts[1].isdigit() or (len(parts) == 3 and (len(parts[2]) != 16 or any(c not in "0123456789abcdef" for c in parts[2]))):
        await callback.answer("Invalid cancel button.", show_alert=True)
        return
    task_id = parts[2] if len(parts) == 3 else None
    target_user_id = int(parts[1])
    user_id = callback.from_user.id if callback.from_user else 0

    if target_user_id and user_id != target_user_id:
        await callback.answer("⚠️ You can only cancel your own downloads.", show_alert=True)
        return

    uid_to_cancel = target_user_id or user_id
    queue_cancelled = await queue_manager.cancel_queue_item(uid_to_cancel, task_id=task_id)
    cancelled = task_registry.cancel(uid_to_cancel, task_id=task_id) or queue_cancelled
    if cancelled:
        await callback.answer("🛑 Download cancelled.")
        if callback.message:
            try:
                await callback.message.edit_text(
                    legacy_to_html("🛑 *Download Cancelled*\n"
                    "The download process was stopped and resources freed."),
                    parse_mode="HTML"
                )
            except Exception:
                pass
    else:
        await callback.answer("No active download in progress or already completed.", show_alert=True)
