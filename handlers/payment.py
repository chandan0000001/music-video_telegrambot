"""
Payment and Subscription Router for Google Pay UPI
Handles paywall selection, dynamic QR generation (10-min validity), 12-digit UTR submission,
and automated verification with permanent admin proof logging.
"""
from utils.text_format import legacy_to_html
import re
import time
import asyncio
import logging
from typing import Optional
from pathlib import Path
from datetime import datetime, timezone
from aiogram import Router, F
from aiogram.filters import CommandStart, StateFilter, Command
from aiogram.types import Message, CallbackQuery, BufferedInputFile, FSInputFile
from aiogram.fsm.context import FSMContext

from config import (
    ADMIN_IDS,
    PAYMENT_UPI_ID,
    SUBSCRIPTION_PLANS,
    ORDER_EXPIRY_MINUTES,
    SUPPORTED_VIDEO_RESOLUTIONS,
    MIN_DONATE_AMOUNT,
    MAX_ACTIVE_PENDING_ORDERS,
)
from database import db
from utils.callback_data import parse_callback
from utils.rate_limiter import payment_abuse_guard
from services.payment_service import payment_service
from services.media_service import media_service
from keyboards.quality_keyboard import (
    get_payment_qr_keyboard,
    get_utr_input_keyboard,
    get_utr_check_again_keyboard,
    get_admin_payment_alert_keyboard,
    get_video_quality_keyboard,
    get_donate_keyboard,
)
from handlers.states import UserStates
from utils.time_utils import get_current_ist_str
from utils.validators import extract_youtube_id
from utils.progress import send_vanishing_message

logger = logging.getLogger(__name__)
router = Router(name="payment_router")

_ORDER_UI_MAX_TRACKED = 500
_order_ui_messages: dict[str, dict[str, list[tuple[int, int]]]] = {}


def _track_order_ui_message(order_id: str, chat_id: Optional[int], message_id: Optional[int], kind: str = "qr") -> None:
    """Track payment QR and UTR prompt messages so they vanish cleanly on submission, approval, or closure."""
    if not order_id or not chat_id or not message_id:
        return
    if order_id not in _order_ui_messages and len(_order_ui_messages) >= _ORDER_UI_MAX_TRACKED:
        oldest_key = next(iter(_order_ui_messages))
        _order_ui_messages.pop(oldest_key, None)
    entry = _order_ui_messages.setdefault(order_id, {"qr": [], "prompt": []})
    bucket = entry.setdefault(kind, [])
    pair = (int(chat_id), int(message_id))
    if pair not in bucket:
        bucket.append(pair)


async def _delete_message_pairs(bot, pairs: list[tuple[int, int]]) -> None:
    if not bot or not pairs:
        return
    for chat_id, msg_id in pairs:
        try:
            await bot.delete_message(chat_id=chat_id, message_id=msg_id)
        except Exception:
            pass


async def _cleanup_order_ui_messages(bot, order_id: str, kinds: tuple[str, ...] = ("qr", "prompt")) -> None:
    """Delete tracked QR and/or UTR prompt messages for an order."""
    entry = _order_ui_messages.get(order_id)
    if not entry:
        return
    pairs: list[tuple[int, int]] = []
    for k in kinds:
        pairs.extend(entry.pop(k, []))
    if not entry.get("qr") and not entry.get("prompt"):
        _order_ui_messages.pop(order_id, None)
    await _delete_message_pairs(bot, pairs)


async def _retire_stale_callback_message(callback: CallbackQuery) -> None:
    """Delete a stale QR photo / UTR prompt or strip inline buttons from an inactive order message."""
    msg = callback.message
    if not msg:
        return
    is_photo = bool(getattr(msg, "photo", None))
    msg_text = getattr(msg, "text", "") or ""
    if is_photo or "Enter 12-Digit UPI UTR" in msg_text:
        try:
            await msg.delete()
            return
        except Exception:
            pass
    try:
        await msg.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


def format_plan_name(order_type: str, quality: str = "720p") -> str:
    """Format human-readable plan name."""
    if order_type == "donate":
        return "❤️ Bot Support Donation (INR)"
    if order_type.startswith("sub_"):
        key = order_type.replace("sub_", "").lower()
        if key == "light":
            key = "go"
        if key in SUBSCRIPTION_PLANS:
            return SUBSCRIPTION_PLANS[key]["badge"]
        return f"{key.capitalize()} Pass"
    return f"HD Video Pass ({quality})"


@router.callback_query(F.data.startswith("pay:"))
async def cb_select_payment_plan(callback: CallbackQuery) -> None:
    """User selected a subscription plan (Light 1080p ₹9, Pro 4K ₹19, Max Annual ₹149) from paywall."""
    from utils.selection_session import selection_session_manager
    if not await selection_session_manager.enforce_session_validity(callback):
        return

    parts = await parse_callback(callback, "pay", (3, 4))
    if parts is None:
        return
    plan_type = parts[1]        # 'go'/'light', 'pro', 'max'
    raw_video_id = parts[2]
    raw_quality = parts[3] if len(parts) > 3 else "1080p"

    # HIGH-4: Sanitize video_id and quality against strict patterns and allowlist
    clean_video_id = extract_youtube_id(f"https://www.youtube.com/watch?v={raw_video_id}")
    if not clean_video_id:
        clean_video_id = raw_video_id if re.fullmatch(r"^[a-zA-Z0-9_-]{11}$", raw_video_id) else None
    if not clean_video_id:
        await callback.answer("Invalid video ID format.", show_alert=True)
        return

    clean_quality = raw_quality if raw_quality in SUPPORTED_VIDEO_RESOLUTIONS else "1080p"

    user = callback.from_user
    user_id = user.id if user else 0

    # Admin bypass: Never charge or show paywall to admin
    if user_id in ADMIN_IDS:
        await callback.answer("👑 Admin free bypass active! Downloading video...", show_alert=False)
        from handlers.video import execute_video_download_pipeline
        if callback.message:
            await execute_video_download_pipeline(
                status_msg=callback.message,
                video_id=clean_video_id,
                resolution=clean_quality,
                user_id=user_id,
                bot=callback.bot
            )
        return

    can_create, block_reason = await _can_start_payment_order(user_id)
    if not can_create:
        await callback.answer("Please finish or cancel your pending order first.", show_alert=True)
        if callback.message:
            await callback.message.answer(legacy_to_html(block_reason), parse_mode="HTML")
        return

    # Answer callback immediately if user passed validation to avoid Telegram spinner hang during QR/metadata setup
    await callback.answer("Generating UPI QR code...")

    # Map plan cleanly to Light 1080p (go ₹9), Pro 4K (pro ₹19), or Max Annual (max ₹149)
    if plan_type in ("go", "light"):
        plan_key = "pro" if clean_quality in ("1440p", "2160p") else "go"
    elif plan_type == "pro":
        plan_key = "pro"
    elif plan_type == "max":
        plan_key = "max"
    else:
        plan_key = "pro" if clean_quality in ("1440p", "2160p") else "go"

    order_type = f"sub_{plan_key}"
    amount = payment_service.get_price(order_type)
    plan_display = format_plan_name(order_type)

    # Get video title
    info_success, info, _ = await media_service.get_media_info(f"https://www.youtube.com/watch?v={clean_video_id}")
    video_title = info.get("title", f"YouTube_{clean_video_id}") if info_success and info else f"YouTube_{clean_video_id}"

    # Create pending order in database (10-min validity)
    order_id = await db.create_order(
        telegram_id=user_id,
        order_type=order_type,
        amount_inr=amount,
        media_id=clean_video_id,
        media_title=video_title,
        quality=clean_quality
    )

    # Generate Dynamic UPI QR Code
    qr_bytes, upi_uri = payment_service.generate_qr_bytes(
        amount=amount,
        order_id=order_id,
        note=f"{plan_display} Download"
    )

    caption = (
        f"🧾 **Order ID:** `{order_id}`\n"
        f"💎 **Selected Plan:** {plan_display}\n"
        f"💰 **Amount to Pay:** `₹{amount:.2f}`\n"
        f"⏰ **Valid For:** `{ORDER_EXPIRY_MINUTES} Minutes` (Complete payment before expiry)\n\n"
        f"📱 **Pay with ANY UPI App:**\n"
        f"• Google Pay • PhonePe • Paytm • FamPay • BHIM • CRED • Any Bank App\n"
        f"• **UPI ID (Tap to Copy):** `{PAYMENT_UPI_ID}`\n\n"
        f"**How to Complete Payment:**\n"
        f"1️⃣ Scan this QR code or send payment to `{PAYMENT_UPI_ID}`.\n"
        f"2️⃣ Pay the exact amount of **₹{amount:.2f}**.\n"
        f"3️⃣ Tap **✅ Submit 12-Digit UTR** below and submit your 12-digit transaction number.\n\n"
        f"⚡ *Once verified, your video is downloaded & delivered to you automatically!*"
    )

    qr_file = BufferedInputFile(qr_bytes, filename=f"payment_{order_id}.png")

    if callback.message:
        try:
            await callback.message.delete()
        except Exception:
            pass
        qr_msg = await callback.message.answer_photo(
            photo=qr_file,
            caption=legacy_to_html(caption, limit=900),
            reply_markup=get_payment_qr_keyboard(order_id, upi_uri),
            parse_mode="HTML"
        )
        _track_order_ui_message(order_id, callback.message.chat.id, qr_msg.message_id, kind="qr")
        await selection_session_manager.register_session(
            bot=callback.bot,
            user_id=user_id,
            chat_id=callback.message.chat.id,
            message_id=qr_msg.message_id,
            video_id=clean_video_id,
            is_photo=True,
            is_payment_qr=True,
        )


@router.callback_query(F.data.startswith("buy_plan:"))
async def cb_buy_plan_direct(callback: CallbackQuery) -> None:
    """User tapped direct buy button from /plan catalog (Light 1080p, Pro 4K, Max VIP)."""
    parts = await parse_callback(callback, "buy_plan", 2)
    if parts is None:
        return
    plan_key = parts[1].lower()
    if plan_key not in SUBSCRIPTION_PLANS or plan_key == "normal":
        plan_key = "go"

    user = callback.from_user
    user_id = user.id if user else 0

    if user_id in ADMIN_IDS:
        await callback.answer("👑 You are an Administrator! You already have permanent unlimited VIP access.", show_alert=True)
        return

    can_create, block_reason = await _can_start_payment_order(user_id)
    if not can_create:
        await callback.answer("Please finish or cancel your pending order first.", show_alert=True)
        if callback.message:
            await callback.message.answer(legacy_to_html(block_reason), parse_mode="HTML")
        return

    await callback.answer("Generating UPI QR code...")

    order_type = f"sub_{plan_key}"
    amount = payment_service.get_price(order_type)
    plan_display = format_plan_name(order_type)

    order_id = await db.create_order(
        telegram_id=user_id,
        order_type=order_type,
        amount_inr=amount,
        media_id=None,
        media_title=f"{plan_display} VIP Subscription",
        quality="VIP"
    )

    qr_bytes, upi_uri = payment_service.generate_qr_bytes(
        amount=amount,
        order_id=order_id,
        note=f"{plan_display} VIP"
    )

    caption = (
        f"💎 **{plan_display} Subscription QR**\n"
        f"🧾 **Order ID:** `{order_id}`\n"
        f"💰 **Amount to Pay:** `₹{amount:.2f} INR`\n"
        f"⏰ **Valid For:** `{ORDER_EXPIRY_MINUTES} Minutes`\n\n"
        f"📱 **Pay via Google Pay / PhonePe / Paytm / FamPay / Any UPI:**\n"
        f"• **UPI ID (Tap to Copy):** `{PAYMENT_UPI_ID}`\n\n"
        f"**After Paying:**\n"
        f"1️⃣ Tap **✅ Submit 12-Digit UTR** below.\n"
        f"2️⃣ Paste your 12-digit transaction UTR number.\n"
        f"⚡ *Your VIP subscription activates instantly!*"
    )

    qr_file = BufferedInputFile(qr_bytes, filename=f"vip_{order_id}.png")
    if callback.message:
        try:
            await callback.message.delete()
        except Exception:
            pass
        qr_msg = await callback.message.answer_photo(
            photo=qr_file,
            caption=legacy_to_html(caption, limit=900),
            reply_markup=get_payment_qr_keyboard(order_id, upi_uri),
            parse_mode="HTML"
        )
        _track_order_ui_message(order_id, callback.message.chat.id, qr_msg.message_id, kind="qr")
        from utils.selection_session import selection_session_manager
        await selection_session_manager.register_session(
            bot=callback.bot,
            user_id=user_id,
            chat_id=callback.message.chat.id,
            message_id=qr_msg.message_id,
            is_photo=True,
            is_payment_qr=True,
        )


async def _close_inactive_order_callback(
    callback: CallbackQuery,
    state: FSMContext,
    order_id: str,
    alert_text: str,
    show_alert: bool = True,
) -> None:
    """Clear state/session, vanish stale QR/prompt messages, and alert the user."""
    from utils.selection_session import selection_session_manager

    user_id = callback.from_user.id if callback.from_user else 0
    await state.clear()
    selection_session_manager.clear_session(user_id)
    await _cleanup_order_ui_messages(callback.bot, order_id)
    await _retire_stale_callback_message(callback)
    await callback.answer(alert_text, show_alert=show_alert)


@router.callback_query(F.data.startswith("submit_utr:"))
async def cb_prompt_utr_submission(callback: CallbackQuery, state: FSMContext) -> None:
    """Prompt user to input 12-digit UTR number only while order is strictly pending and unexpired."""
    parts = await parse_callback(callback, "submit_utr", 2)
    if parts is None:
        return
    order_id = parts[1]
    order = await db.get_order(order_id)
    if not order or not callback.from_user or order.get("telegram_id") != callback.from_user.id:
        await callback.answer("This order is unavailable for your account.", show_alert=True)
        return

    status = order.get("status")
    if status == "paid":
        await _close_inactive_order_callback(
            callback, state, order_id, "✅ This order has already been paid and completed."
        )
        return

    if db.is_order_expired(order) or status != "pending":
        if status == "pending":
            await db.mark_order_expired(order_id)
        await _close_inactive_order_callback(
            callback, state, order_id, "❌ This QR / order is no longer valid. Please generate a new QR."
        )
        return

    # Replace any previously open UTR input prompt cleanly so duplicates don't stack
    await _cleanup_order_ui_messages(callback.bot, order_id, kinds=("prompt",))

    if callback.message:
        if getattr(callback.message, "photo", None):
            _track_order_ui_message(order_id, callback.message.chat.id, callback.message.message_id, kind="qr")
        else:
            # User tapped 'Re-enter UTR' on an earlier review card; clean it once the new UTR is submitted
            _track_order_ui_message(order_id, callback.message.chat.id, callback.message.message_id, kind="prompt")

    await state.set_state(UserStates.waiting_for_utr)
    await state.update_data(order_id=order_id)

    prompt = (
        "📝 **Enter 12-Digit UPI UTR / Reference ID**\n\n"
        "Please copy the 12-digit **UTR number** from your Google Pay, PhonePe, or Paytm receipt and paste it below.\n\n"
        "💡 *Example:* `412356789012`\n\n"
        "👉 *Send your 12-digit UTR now:*"
    )
    if callback.message:
        prompt_msg = await callback.message.answer(
            legacy_to_html(prompt),
            reply_markup=get_utr_input_keyboard(order_id),
            parse_mode="HTML"
        )
        _track_order_ui_message(order_id, callback.message.chat.id, prompt_msg.message_id, kind="prompt")
    await callback.answer()


@router.callback_query(F.data.startswith("cancel_order:"))
async def cb_cancel_order(callback: CallbackQuery, state: FSMContext) -> None:
    """Cancel pending payment order, remove QR/prompt UI, and return cleanly."""
    parts = callback.data.split(":")
    order_id = parts[1] if len(parts) > 1 else ""
    order = await db.get_order(order_id) if order_id else None
    if not order or not callback.from_user or order.get("telegram_id") != callback.from_user.id:
        await callback.answer("This order is unavailable for your account.", show_alert=True)
        return

    user = callback.from_user
    user_id = user.id if user else 0
    is_admin = user_id in ADMIN_IDS
    from utils.selection_session import selection_session_manager

    status = order.get("status")
    if status == "paid":
        await _close_inactive_order_callback(
            callback, state, order_id, "✅ This order is already paid and cannot be cancelled."
        )
        return

    if status != "pending":
        await _close_inactive_order_callback(
            callback, state, order_id, "ℹ️ This order is already closed.", show_alert=False
        )
        return

    await state.clear()
    await db.cancel_order(order_id)
    selection_session_manager.clear_session(user_id)

    # Cleanly remove BOTH QR photo and any open UTR prompt messages
    await _cleanup_order_ui_messages(callback.bot, order_id)
    if callback.message:
        try:
            await callback.message.delete()
        except Exception:
            pass

    # If this order was for a specific video, return back to that video's quality selection!
    media_id = order.get("media_id") if order else None
    if media_id and callback.message:
        success, info, _ = await media_service.get_media_info(f"https://www.youtube.com/watch?v={media_id}")
        if success and info:
            resolutions = info.get("available_resolutions", [])
            sub = await db.get_user_subscription(user_id)
            has_active_sub = bool(sub and sub.get("is_active") and sub.get("today_remaining", 0) > 0)
            admin_banner = "👑 **Admin Access:** All resolutions unlocked (Free & Unlimited)\n" if is_admin else (
                f"⚡ **VIP Pass Active ({format_plan_name('sub_' + sub['plan_tier'])}):** {sub['today_remaining']}/{sub['daily_limit']} HD videos remaining today\n" if has_active_sub else ""
            )
            text = (
                f"❌ *Order `{order_id}` was cancelled.*\n\n"
                f"🎬 **Video Resolution Selection**\n\n"
                f"**Title:** {info['title']}\n"
                f"**Duration:** `{info['duration_str']}`\n\n"
                f"{admin_banner}"
                f"Select a genuinely available resolution below (low to high):"
            )
            await callback.message.answer(
                text=legacy_to_html(text),
                reply_markup=get_video_quality_keyboard(
                    video_id=media_id,
                    available_resolutions=resolutions,
                    is_admin=is_admin,
                    has_active_sub=has_active_sub,
                    plan_tier=sub.get("plan_tier") if sub else None,
                ),
                parse_mode="HTML"
            )
            await callback.answer("Order cancelled. Returned to video options.")
            return

    # Clean cancel: short confirmation only, no duplicate welcome card overlay
    await callback.answer("Order cancelled.")


async def _can_start_payment_order(user_id: int) -> tuple[bool, str]:
    """Enforce payment anti-abuse cooldowns and per-user active pending order cap."""
    if user_id <= 0 or user_id in ADMIN_IDS:
        return True, ""

    is_banned, ban_msg = await payment_abuse_guard.check_payment_allowed(user_id)
    if is_banned:
        return False, ban_msg

    open_pending = await db.count_active_pending_orders(user_id)
    if open_pending >= MAX_ACTIVE_PENDING_ORDERS:
        return False, (
            f"⏳ **Pending Order Limit Reached (`{open_pending}/{MAX_ACTIVE_PENDING_ORDERS}`)**\n\n"
            f"You already have `{open_pending}` active pending payment QR orders.\n"
            f"Please finish paying an existing order or tap **❌ Cancel Order** on one before creating another."
        )
    return True, ""


def _is_hard_payment_block(msg: str) -> bool:
    """Return True when payment check failed due to fraud, attempt limit, or cooldown restriction."""
    return (
        "Fraud Alert" in msg
        or "attempt limit reached" in msg
        or "Payment Verification Restricted" in msg
    )


def _verified_banner_text(order: dict, utr: str) -> str:
    """Format verified payment confirmation text tailored to donations vs purchases."""
    next_step = (
        "❤️ *Confirming your donation receipt...*"
        if order.get("order_type") == "donate"
        else "🚀 *Starting fulfillment now...*"
    )
    return (
        f"🎉 **Payment Verified Successfully!**\n\n"
        f"• **Amount:** `₹{order['amount_inr']:.2f}`\n"
        f"• **UTR:** `{utr}`\n\n"
        f"{next_step}"
    )


async def process_utr_submission(message: Message, state: FSMContext, order_id: str, text: str) -> None:
    """Handle 12-digit UTR verification with QR/prompt cleanup and a 30-second countdown video."""
    user = message.from_user
    user_name = user.username or user.first_name if user else "User"
    user_id = user.id if user else 0
    from utils.selection_session import selection_session_manager

    order = await db.get_order(order_id)
    if not order or not user or order.get("telegram_id") != user_id:
        await state.clear()
        selection_session_manager.clear_session(user_id)
        await message.answer("❌ Order record not found.")
        return

    status = order.get("status")
    if status == "paid":
        await state.clear()
        selection_session_manager.clear_session(user_id)
        await _cleanup_order_ui_messages(message.bot, order_id)
        await message.answer(
            legacy_to_html("✅ **Order Already Paid**\n\n"
            f"Order `{order_id}` has already been verified and completed.\n"
            "If you want to start a new transaction, please generate a fresh QR."),
            parse_mode="HTML",
        )
        return

    if db.is_order_expired(order):
        if status == "pending":
            await db.mark_order_expired(order_id)
        await state.clear()
        selection_session_manager.clear_session(user_id)
        await _cleanup_order_ui_messages(message.bot, order_id)
        await message.answer(
            legacy_to_html("❌ **Order Expired**\n\n"
            "The 10-minute validity period for this order has elapsed.\n"
            "Please select the plan or donation amount again to generate a fresh QR code."),
            parse_mode="HTML"
        )
        return

    if status != "pending":
        await state.clear()
        selection_session_manager.clear_session(user_id)
        await _cleanup_order_ui_messages(message.bot, order_id)
        await message.answer(
            legacy_to_html("❌ **QR / Order Invalid**\n\n"
            f"Order `{order_id}` is no longer active (`{status}`). Please generate a fresh QR."),
            parse_mode="HTML",
        )
        return

    selection_session_manager.clear_session(user_id)

    is_banned, ban_msg = await payment_abuse_guard.check_payment_allowed(user_id)
    if is_banned:
        await state.clear()
        await _cleanup_order_ui_messages(message.bot, order_id)
        await message.answer(legacy_to_html(ban_msg), parse_mode="HTML")
        return

    # Vanish QR code photo and UTR input prompt immediately on UTR submission
    await _cleanup_order_ui_messages(message.bot, order_id)

    countdown_video_path = Path(__file__).resolve().parent.parent / "assets" / "animations" / "countdown_30s.mp4"
    status_caption = (
        f"⏳ <b>Verifying Payment with Bank...</b>\n\n"
        f"• <b>UTR:</b> <code>{text}</code>\n"
        f"• <b>Order ID:</b> <code>{order_id}</code>\n"
        f"• <b>Amount:</b> <code>₹{order['amount_inr']:.2f}</code>\n\n"
        f"🔍 <i>Checking bank settlement records in real-time... Please wait (30s).</i>"
    )

    checking_msg = None
    is_video_msg = False

    if countdown_video_path.exists():
        try:
            checking_msg = await message.answer_video(
                video=FSInputFile(str(countdown_video_path)),
                caption=status_caption,
                parse_mode="HTML"
            )
            is_video_msg = True
        except Exception as e:
            logger.warning(f"Could not send countdown video: {e}")

    if not checking_msg:
        checking_msg = await message.answer(
            legacy_to_html(f"⏳ *Queued UTR* `{text}` *for synchronized payment verification (30s)...*"),
            parse_mode="HTML"
        )
        is_video_msg = False

    total_wait = 30.0
    start_time = time.monotonic()
    verified = False
    msg = ""

    first_check = True
    while True:
        verified, msg = await payment_service.verify_order_utr(order_id, text, user_submission=first_check)
        first_check = False
        if verified or _is_hard_payment_block(msg) or "auto-verification is disabled" in msg:
            break
        elapsed = time.monotonic() - start_time
        if elapsed >= total_wait:
            break
        sleep_chunk = min(7.5, total_wait - elapsed)
        if sleep_chunk > 0:
            await asyncio.sleep(sleep_chunk)

    await state.clear()

    if verified:
        fresh_order = await db.get_order(order_id)
        already_fulfilled = bool(fresh_order and fresh_order.get("fulfilled_at"))
        verified_text = _verified_banner_text(order, text)
        if is_video_msg:
            try:
                await checking_msg.delete()
            except Exception:
                pass
            await message.answer(legacy_to_html(verified_text), parse_mode="HTML")
        else:
            await checking_msg.edit_text(legacy_to_html(verified_text), parse_mode="HTML")

        if not already_fulfilled:
            # Notify Admin with permanent proof receipt
            await notify_admin_payment_proof(message.bot, order, text, user_name, user_id, auto_verified=True)
            # Dispatch video fulfillment or subscription activation
            fulfillment_msg = await message.answer("⏳ Preparing your purchase…")
            await fulfill_paid_order(fulfillment_msg, order)
    elif _is_hard_payment_block(msg):
        block_text = f"❌ **Payment Verification Blocked**\n\n{msg}"
        if is_video_msg:
            try:
                await checking_msg.delete()
            except Exception:
                pass
            await message.answer(legacy_to_html(block_text), parse_mode="HTML")
        else:
            await checking_msg.edit_text(legacy_to_html(block_text), parse_mode="HTML")
    else:
        # After 30s without automatic bank confirmation -> Payment Under Review
        review_text = (
            "⚠️ <b>Payment Under Review</b>\n\n"
            f"We could not automatically confirm UTR <code>{text}</code> with the bank within 30 seconds.\n\n"
            f"• <b>Order ID:</b> <code>{order_id}</code>\n"
            f"• <b>Amount Due:</b> <code>₹{order['amount_inr']:.2f}</code>\n"
            f"• <b>Submitted UTR:</b> <code>{text}</code>\n\n"
            "📌 <b>What happens next?</b>\n"
            "Your transaction has been submitted for manual admin verification. Our administrator will verify the bank credit and approve your access shortly.\n\n"
            "💡 <i>You can also contact Admin directly with your payment screenshot for instant approval:</i>"
        )
        keyboard = get_utr_check_again_keyboard(order_id, text)
        if is_video_msg:
            try:
                await checking_msg.delete()
            except Exception:
                pass
            await message.answer(review_text, reply_markup=keyboard, parse_mode="HTML")
        else:
            await checking_msg.edit_text(
                review_text,
                reply_markup=keyboard,
                parse_mode="HTML"
            )

        # Notify Admin with manual verification guide (cooldown-throttled per user)
        if await payment_abuse_guard.should_send_admin_alert(user_id):
            await alert_admin_unverified_payment(message.bot, order, text, user_name, user_id)


@router.message(UserStates.waiting_for_utr, ~CommandStart(), ~F.text.startswith("/"))
async def handle_utr_input(message: Message, state: FSMContext) -> None:
    """Handle 12-digit UTR text sent by user and request payment review."""
    text = (message.text or "").strip()
    if not text.isdigit() or len(text) != 12:
        await send_vanishing_message(
            message,
            "🧐 <b>Bhai ye kaisa UTR number hai? Hawa me payment ho gayi kya? 😂</b>\n\n"
            "⚠️ <i>UPI Reference ID / UTR me exactly <b>12 numeric digits</b> hone chahiye.</i>\n\n"
            "Screenshot dekh ke apna asli 12-digit UTR dhyan se bhejo!",
            delay=90.0,
            parse_mode="HTML"
        )
        return

    data = await state.get_data()
    order_id = data.get("order_id")
    if not order_id:
        user_id = message.from_user.id if message.from_user else 0
        latest_pending = await db.get_latest_pending_order(user_id)
        if latest_pending:
            order_id = latest_pending["order_id"]
        else:
            await state.clear()
            await message.answer("❌ Order session expired. Please type `/start` to begin again.")
            return

    await process_utr_submission(message, state, order_id, text)


@router.callback_query(F.data.startswith("recheck_utr:"))
async def cb_recheck_utr(callback: CallbackQuery, state: FSMContext) -> None:
    """User tapped 'Check Again' button."""
    parts = callback.data.split(":")
    if len(parts) != 3 or not parts[2].isascii() or not parts[2].isdigit() or len(parts[2]) != 12:
        await callback.answer("Invalid payment request.", show_alert=True)
        return
    order_id = parts[1]
    stored_order = await db.get_order(order_id)
    utr = (stored_order or {}).get("utr_number") or (parts[2] if len(parts) == 3 else "")
    if not utr:
        await callback.answer("No submitted UTR found. Please submit it first.", show_alert=True)
        return

    order = await db.get_order(order_id)
    if not order or not callback.from_user or order.get("telegram_id") != callback.from_user.id:
        await callback.answer("This order is unavailable for your account.", show_alert=True)
        return

    # If the order is ALREADY marked as paid (e.g. approved by Admin), deliver only if not already fulfilled!
    if order.get("status") == "paid":
        await state.clear()
        await _cleanup_order_ui_messages(callback.bot, order_id)
        if order.get("fulfilled_at"):
            await callback.answer("Order already paid and fulfilled.", show_alert=True)
            if callback.message:
                try:
                    await callback.message.edit_text(
                        legacy_to_html("✅ **Order Already Fulfilled!**\n\n"
                        f"• **Order ID:** `{order_id}`\n"
                        f"• **Amount:** `₹{order['amount_inr']:.2f}`\n\n"
                        "Your access or media for this order has already been delivered."),
                        parse_mode="HTML"
                    )
                except Exception:
                    pass
            return

        if callback.message:
            await callback.message.edit_text(
                legacy_to_html(_verified_banner_text(order, utr)),
                parse_mode="HTML"
            )
            await fulfill_paid_order(callback.message, order)
        return

    if db.is_order_expired(order):
        if order.get("status") == "pending":
            await db.mark_order_expired(order_id)
        await state.clear()
        await _cleanup_order_ui_messages(callback.bot, order_id)
        await _retire_stale_callback_message(callback)
        await callback.answer("Order expired. Please create a new request.", show_alert=True)
        return

    if order.get("status") != "pending":
        await state.clear()
        await _cleanup_order_ui_messages(callback.bot, order_id)
        await _retire_stale_callback_message(callback)
        await callback.answer("This order is no longer active.", show_alert=True)
        return

    user = callback.from_user
    user_name = user.username or user.first_name if user else "User"
    user_id = user.id if user else 0

    is_banned, ban_msg = await payment_abuse_guard.check_payment_allowed(user_id)
    if is_banned:
        await callback.answer("Payment verification temporarily restricted.", show_alert=True)
        if callback.message:
            await callback.message.answer(legacy_to_html(ban_msg), parse_mode="HTML")
        return

    if callback.message:
        await callback.message.edit_text(
            legacy_to_html(f"🔄 *Checking approval for UTR* `{utr}`..."),
            parse_mode="HTML"
        )

    verified, msg = await payment_service.verify_order_utr(order_id, utr)

    if verified:
        await state.clear()
        await _cleanup_order_ui_messages(callback.bot, order_id)
        if callback.message:
            await callback.message.edit_text(
                legacy_to_html(_verified_banner_text(order, utr)),
                parse_mode="HTML"
            )
            await notify_admin_payment_proof(callback.bot, order, utr, user_name, user_id, auto_verified=True)
            await fulfill_paid_order(callback.message, order)
    elif _is_hard_payment_block(msg):
        await state.clear()
        await _cleanup_order_ui_messages(callback.bot, order_id)
        await callback.answer("Verification blocked.", show_alert=True)
        if callback.message:
            await callback.message.edit_text(
                legacy_to_html(f"❌ **Payment Verification Blocked**\n\n{msg}"),
                parse_mode="HTML"
            )
    else:
        await callback.answer("Still under review by administrator.", show_alert=True)
        if callback.message:
            review_text = (
                "⚠️ <b>Payment Under Review</b>\n\n"
                f"UTR <code>{utr}</code> is currently being reviewed by the administrator.\n\n"
                f"• <b>Order ID:</b> <code>{order_id}</code>\n"
                f"• <b>Amount Due:</b> <code>₹{order['amount_inr']:.2f}</code>\n"
                f"• <b>Submitted UTR:</b> <code>{utr}</code>\n\n"
                "📌 <b>What happens next?</b>\n"
                "Our administrator will verify the bank credit and activate your access shortly.\n\n"
                "💡 <i>You can also contact Admin directly with your payment screenshot for instant approval:</i>"
            )
            await callback.message.edit_text(
                review_text,
                reply_markup=get_utr_check_again_keyboard(order_id, utr),
                parse_mode="HTML"
            )


@router.callback_query(F.data.startswith("admin_approve:"))
async def cb_admin_force_approve(callback: CallbackQuery) -> None:
    """Admin clicks 1-tap Force Approve."""
    user = callback.from_user
    if not user or user.id not in ADMIN_IDS:
        await callback.answer("Unauthorized.", show_alert=True)
        return

    parts = await parse_callback(callback, "admin_approve", (2, 3))
    if parts is None:
        return
    order_id = parts[1]
    stored_order = await db.get_order(order_id)
    utr = (stored_order or {}).get("utr_number") or (parts[2] if len(parts) == 3 else "")
    if not utr:
        await callback.answer("No submitted UTR found. Please submit it first.", show_alert=True)
        return

    order = await db.mark_order_paid(order_id, utr, allow_late_pending=True)
    if not order:
        await callback.answer(
            "❌ Order cannot be approved (not found, expired, or UTR already claimed).",
            show_alert=True
        )
        return

    if order.get("fulfilled_at"):
        await callback.answer("ℹ️ Order is already paid and fulfilled.", show_alert=True)
        if callback.message:
            try:
                await callback.message.edit_text(
                    legacy_to_html(f"ℹ️ **Order** `{order_id}` **Already Fulfilled**\n"
                    f"• UTR: `{utr}`\n"
                    f"• User ID: `{order['telegram_id']}`\n"
                    f"• Amount: `₹{order['amount_inr']:.2f}`"),
                    parse_mode="HTML"
                )
            except Exception as e:
                logger.warning(f"Could not edit admin message: {e}")
        return

    await callback.answer("✅ Order approved successfully!")
    from utils.selection_session import selection_session_manager
    selection_session_manager.clear_session(int(order["telegram_id"]))
    await _cleanup_order_ui_messages(callback.bot, order_id)
    if callback.message:
        try:
            await callback.message.edit_text(
                legacy_to_html(f"✅ **Order** `{order_id}` **Force-Approved by Admin**\n"
                f"• UTR: `{utr}`\n"
                f"• User ID: `{order['telegram_id']}`\n"
                f"• Amount: `₹{order['amount_inr']:.2f}`"),
                parse_mode="HTML"
            )
        except Exception as e:
            logger.warning(f"Could not edit admin message: {e}")

    # Deliver to user
    try:
        target_chat_id = order["telegram_id"]
        success_msg = await callback.bot.send_message(
            chat_id=target_chat_id,
            text=legacy_to_html(f"🎉 **Payment Approved by Admin!**\nStarting your delivery now..."),
            parse_mode="HTML"
        )
        await fulfill_paid_order(success_msg, order)
    except Exception as e:
        logger.error(f"Error sending fulfillment message to user: {e}")


@router.callback_query(F.data.startswith("admin_reject:"))
async def cb_admin_reject(callback: CallbackQuery) -> None:
    """Admin rejects invalid payment."""
    user = callback.from_user
    if not user or user.id not in ADMIN_IDS:
        await callback.answer("Unauthorized.", show_alert=True)
        return

    parts = await parse_callback(callback, "admin_reject", 2)
    if parts is None:
        return
    order_id = parts[1]
    order = await db.get_order(order_id)
    # HIGH-5: Use database.reject_order instead of raw connection
    if order and order.get("status") == "pending":
        await db.reject_order(order_id)
        await payment_abuse_guard.record_failed_attempt(int(order.get("telegram_id") or 0), weight=3)
    if order:
        from utils.selection_session import selection_session_manager
        selection_session_manager.clear_session(int(order["telegram_id"]))
        await _cleanup_order_ui_messages(callback.bot, order_id)

    if callback.message:
        try:
            await callback.message.edit_text(
                legacy_to_html(f"❌ **Order** `{order_id}` **Rejected by Admin.**"),
                parse_mode="HTML"
            )
        except Exception:
            pass
    await callback.answer("Rejected.")

    if order:
        try:
            await callback.bot.send_message(
                chat_id=order["telegram_id"],
                text=(
                    legacy_to_html(f"❌ **Payment Not Verified**\n\n"
                    f"Your payment for order `{order_id}` could not be verified by the administrator.\n"
                    f"If you completed the payment, please contact @coder_chandan directly with your payment receipt screenshot.")
                ),
                parse_mode="HTML"
            )
        except Exception as e:
            logger.warning(f"Could not notify user of order rejection: {e}")


async def notify_admin_payment_proof(bot, order: dict, utr: str, user_name: str, user_id: int, auto_verified: bool = True) -> None:
    """Send permanent proof receipt to administrator for logging and user support."""
    now_str = get_current_ist_str()
    plan_desc = format_plan_name(order.get("order_type", ""), order.get("quality", "720p"))
    status_label = "✅ 100% Automated Instant Verification" if auto_verified else "✅ Admin Force-Approved"

    receipt = (
        f"💰 ━━━━━━━━━━━━━━━━━━━ 💰\n"
        f"   ✅ **PAYMENT CONFIRMED (PROOF LOG)**\n"
        f"💰 ━━━━━━━━━━━━━━━━━━━ 💰\n\n"
        f"• **Order ID:** `{order['order_id']}`\n"
        f"• **User:** @{user_name} (ID: `{user_id}`)\n"
        f"• **Plan:** {plan_desc}\n"
        f"• **Amount Paid:** `₹{order['amount_inr']:.2f}`\n"
        f"• **UTR Number:** `{utr}`\n"
        f"• **Payment Method:** FamPay / UPI\n"
        f"• **Timestamp:** `{now_str}`\n"
        f"• **Status:** `{status_label}`\n\n"
        f"💾 *Saved permanently in database.*"
    )
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(chat_id=admin_id, text=legacy_to_html(receipt), parse_mode="HTML")
        except Exception as e:
            logger.warning(f"Could not deliver payment proof to admin {admin_id}: {e}")


async def alert_admin_unverified_payment(bot, order: dict, utr: str, user_name: str, user_id: int) -> None:
    """Alert admin when automated check is pending with clear manual verification instructions."""
    plan_desc = format_plan_name(order.get("order_type", ""), order.get("quality", "720p"))
    order_id = order["order_id"]
    amount = order["amount_inr"]

    admin_alert = (
        f"⚠️ ━━━━━━━━━━━━━━━━━━━ ⚠️\n"
        f"   ⏳ **PAYMENT PENDING GMAIL VERIFICATION**\n"
        f"⚠️ ━━━━━━━━━━━━━━━━━━━ ⚠️\n\n"
        f"A user submitted a UTR. Verify the actual credit in your bank or payment provider before approving.\n\n"
        f"• **User:** @{user_name} (`{user_id}`)\n"
        f"• **Order ID:** `{order_id}`\n"
        f"• **Plan:** {plan_desc}\n"
        f"• **Amount Due:** `₹{amount:.2f}`\n"
        f"• **Submitted UTR:** `{utr}`\n\n"
        f"💡 **Admin Verification Guide:**\n"
        f"1. Open your **FamPay / UPI App** on your phone.\n"
        f"2. Go to **Transaction History**.\n"
        f"3. Verify if **₹{amount:.2f}** was credited with UTR `{utr}`.\n"
        f"4. If credited, tap **[ ✅ Force Approve & Deliver ]** below.\n"
        f"5. If fraudulent or not received, tap **[ ❌ Reject ]**."
    )
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(
                chat_id=admin_id,
                text=legacy_to_html(admin_alert),
                reply_markup=get_admin_payment_alert_keyboard(order_id, utr),
                parse_mode="HTML"
            )
        except Exception as e:
            logger.warning(f"Could not alert admin {admin_id}: {e}")


async def fulfill_paid_order(message: Message, order: dict) -> None:
    """Deliver video, subscription pass, or donation thank-you strictly once per paid order."""
    order_id = order.get("order_id")
    if order.get("fulfilled_at"):
        logger.info(f"Skipping duplicate fulfillment for already-fulfilled order {order_id}.")
        return
    if order_id:
        claimed = await db.claim_order_fulfillment(order_id)
        if not claimed:
            logger.warning(f"Fulfillment already claimed or order invalid for {order_id}; skipping.")
            return

    media_id = order.get("media_id")
    quality = order.get("quality") or "720p"
    order_type = order.get("order_type", "")

    if order_type == "donate":
        amt = float(order.get("amount_inr") or 0)
        await message.answer(
            legacy_to_html(f"🙏 **Thank You for Donating ₹{amt:.2f}!**\n\n"
            f"Your INR UPI support helps keep high-speed downloads running for everyone ❤️"),
            parse_mode="HTML"
        )
        return

    if order_type.startswith("sub_"):
        plan_key = order_type.replace("sub_", "").lower()
        plan_info = SUBSCRIPTION_PLANS.get(plan_key, SUBSCRIPTION_PLANS["go"])
        await message.answer(
            legacy_to_html(f"👑 **{plan_info['badge']} Activated!**\n\n"
            f"• **Daily HD Quota:** `{plan_info['daily_limit']} Videos/day`\n"
            f"• **Duration:** `{plan_info['days']} Days`\n"
            f"• **Features:** {plan_info['description']}\n\n"
            f"Enjoy unlimited high-speed downloads!"),
            parse_mode="HTML"
        )

    if media_id:
        from handlers.video import execute_video_download_pipeline
        await execute_video_download_pipeline(
            status_msg=message,
            video_id=media_id,
            resolution=quality,
            user_id=order["telegram_id"]
        )


# ------------------------------------------------------------------
# Donate (INR UPI Only • Minimum ₹4 to show QR)
# ------------------------------------------------------------------

def _donate_prompt_text() -> str:
    min_amt = max(4, MIN_DONATE_AMOUNT)
    return (
        "❤️ <b>SUPPORT THE BOT (DONATE)</b>\n"
        "────────────────────\n"
        "If this bot saves you time, you can support server &amp; proxy costs via <b>INR UPI</b>.\n\n"
        f"• <b>Currency:</b> INR (Indian Rupees UPI only)\n"
        f"• <b>Minimum QR Amount:</b> <code>₹{min_amt}</code>\n\n"
        "👇 <i>Pick an amount below or enter a custom INR amount:</i>"
    )


async def _send_donation_qr(target_msg: Message, user_id: int, amount: float, bot=None) -> None:
    """Create a pending INR donation order and send the dynamic UPI QR (requires amount >= MIN_DONATE_AMOUNT)."""
    order_id = await db.create_order(
        telegram_id=user_id,
        order_type="donate",
        amount_inr=float(amount),
        media_id=None,
        media_title=f"Support Donation ₹{amount:.0f}",
        quality="INR",
    )
    qr_bytes, upi_uri = payment_service.generate_qr_bytes(
        amount=float(amount),
        order_id=order_id,
        note="Support Donation",
    )
    caption = (
        f"❤️ **Donation QR Ready (`₹{amount:.2f}` INR)**\n"
        f"🧾 **Order ID:** `{order_id}`\n"
        f"⏰ **Valid For:** `{ORDER_EXPIRY_MINUTES} Minutes`\n\n"
        f"📱 **Pay via FamPay / GPay / PhonePe / Paytm / Any UPI:**\n"
        f"• **UPI ID (INR Only):** `{PAYMENT_UPI_ID}`\n\n"
        f"After paying, tap **✅ Submit 12-Digit UTR** below so Admin can confirm your donation receipt 🙏"
    )
    qr_file = BufferedInputFile(qr_bytes, filename=f"donate_{order_id}.png")
    qr_msg = await target_msg.answer_photo(
        photo=qr_file,
        caption=legacy_to_html(caption, limit=900),
        reply_markup=get_payment_qr_keyboard(order_id, upi_uri),
        parse_mode="HTML",
    )
    _track_order_ui_message(order_id, target_msg.chat.id, qr_msg.message_id, kind="qr")
    from utils.selection_session import selection_session_manager
    await selection_session_manager.register_session(
        bot=bot or target_msg.bot,
        user_id=user_id,
        chat_id=target_msg.chat.id,
        message_id=qr_msg.message_id,
        is_photo=True,
        is_payment_qr=True,
    )


@router.message(Command("donate"))
async def cmd_donate(message: Message, state: FSMContext) -> None:
    """Handle /donate command and ❤️ DONATE Quick Bar button."""
    await state.clear()
    await message.answer(
        text=_donate_prompt_text(),
        reply_markup=get_donate_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "menu:donate")
async def cb_donate_menu(callback: CallbackQuery, state: FSMContext) -> None:
    """Open INR donation selection."""
    await state.clear()
    await callback.answer()
    if callback.message:
        await callback.message.answer(
            text=_donate_prompt_text(),
            reply_markup=get_donate_keyboard(),
            parse_mode="HTML",
        )


@router.callback_query(F.data.startswith("donate_amt:"))
async def cb_donate_preset_amount(callback: CallbackQuery, state: FSMContext) -> None:
    """Generate UPI QR immediately for valid preset donation (>= MIN_DONATE_AMOUNT)."""
    parts = await parse_callback(callback, "donate_amt", 2)
    if parts is None:
        return
    try:
        amount = float(parts[1])
    except ValueError:
        await callback.answer("Invalid donation amount.", show_alert=True)
        return

    min_amt = max(4, MIN_DONATE_AMOUNT)
    if amount < min_amt:
        await callback.answer(f"Minimum donation for QR is ₹{min_amt} INR.", show_alert=True)
        return

    user_id = callback.from_user.id if callback.from_user else 0
    can_create, block_reason = await _can_start_payment_order(user_id)
    if not can_create:
        await callback.answer("Please finish or cancel your pending order first.", show_alert=True)
        if callback.message:
            await callback.message.answer(legacy_to_html(block_reason), parse_mode="HTML")
        return

    await state.clear()
    await callback.answer(f"Generating ₹{amount:.0f} INR QR...")
    if callback.message:
        try:
            await callback.message.delete()
        except Exception:
            pass
        await _send_donation_qr(callback.message, user_id, amount, bot=callback.bot)


@router.callback_query(F.data == "donate:custom")
async def cb_donate_custom(callback: CallbackQuery, state: FSMContext) -> None:
    """Prompt user to enter a custom INR donation amount (>= MIN_DONATE_AMOUNT)."""
    min_amt = max(4, MIN_DONATE_AMOUNT)
    await state.set_state(UserStates.waiting_for_donate_amount)
    await callback.answer()
    if callback.message:
        await callback.message.answer(
            f"✏️ <b>Enter Donation Amount (INR Only)</b>\n\n"
            f"Type any whole number from <code>₹{min_amt}</code> upwards (e.g. <code>15</code>, <code>50</code>, <code>100</code>).\n"
            f"<i>QR code only generates for amounts of ₹{min_amt} or more.</i>",
            parse_mode="HTML",
        )


@router.message(UserStates.waiting_for_donate_amount, ~CommandStart(), ~F.text.startswith("/"))
async def handle_custom_donate_amount(message: Message, state: FSMContext) -> None:
    """Validate custom INR donation input strictly (>= MIN_DONATE_AMOUNT) before creating QR."""
    raw = (message.text or "").strip().lstrip("₹").replace(",", "").strip()
    try:
        amount = round(float(raw), 2)
    except ValueError:
        await message.answer(
            f"⚠️ Please enter a valid INR number (e.g. <code>10</code>). Minimum is <code>₹{max(4, MIN_DONATE_AMOUNT)}</code>.",
            parse_mode="HTML",
        )
        return

    min_amt = max(4, MIN_DONATE_AMOUNT)
    if amount < min_amt:
        await message.answer(
            f"⚠️ <b>Minimum donation to show QR code is ₹{min_amt} INR.</b>\n"
            f"Please enter <code>₹{min_amt}</code> or higher (INR UPI only).",
            parse_mode="HTML",
        )
        return

    if amount > 100000:
        await message.answer("⚠️ Maximum single UPI donation allowed is ₹100,000 INR.")
        return

    await state.clear()
    user_id = message.from_user.id if message.from_user else 0
    can_create, block_reason = await _can_start_payment_order(user_id)
    if not can_create:
        await message.answer(legacy_to_html(block_reason), parse_mode="HTML")
        return
    await _send_donation_qr(message, user_id, amount, bot=message.bot)
