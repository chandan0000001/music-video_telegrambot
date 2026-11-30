"""
Video Download and FFmpeg Remuxing Handler
"""
from utils.text_format import legacy_to_html, service_error_html
import html
from datetime import datetime, timezone
from typing import Optional, Any
import asyncio
import logging
from aiogram import Router, F
from aiogram.types import CallbackQuery, Message

from config import ADMIN_IDS, SUBSCRIPTION_PLANS, is_4k_capable_plan, SUPPORTED_VIDEO_RESOLUTIONS
from database import db
from utils.callback_data import parse_callback
from services.media_service import media_service
from services.telegram_service import telegram_service
from keyboards.quality_keyboard import (
    get_video_quality_keyboard,
    get_retry_keyboard,
    get_cancel_download_keyboard,
    get_paywall_keyboard
)
from keyboards.main_menu import get_back_to_main_keyboard
from utils.queue_manager import queue_manager
from utils.progress import DownloadProgressTracker, AsyncProgressReporter, vanish_status_message
from utils.animation_helper import send_download_animation, vanish_download_animation
from utils.task_registry import task_registry

logger = logging.getLogger(__name__)
router = Router(name="video_router")


@router.callback_query(F.data.startswith("opt_video:"))
async def cb_choose_video_quality(callback: CallbackQuery) -> None:
    """Inspect and present available video resolutions from low to high."""
    parts = await parse_callback(callback, "opt_video", 2)
    if parts is None:
        return
    video_id = parts[1]
    from utils.selection_session import selection_session_manager
    if not await selection_session_manager.enforce_session_validity(callback, video_id):
        return

    await callback.answer()
    if callback.message:
        try:
            await callback.message.edit_text("🔍 <i>Probing available video streams...</i>", parse_mode="HTML")
        except Exception:
            pass

    canonical_url = f"https://www.youtube.com/watch?v={video_id}"
    status_cb = (lambda text: callback.message.edit_text(text, parse_mode="HTML")) if callback.message else None
    success, info, err = await media_service.get_media_info(canonical_url, status_callback=status_cb)

    if not success or not info:
        if callback.message:
            safe_err = service_error_html(err or "Unknown error.")
            try:
                await callback.message.edit_text(
                    f"❌ <b>Could not load video streams:</b>\n{safe_err}",
                    parse_mode="HTML"
                )
            except Exception:
                try:
                    await callback.message.edit_text(
                        f"❌ Could not load video streams:\n{err or 'Unknown error.'}",
                        parse_mode=None
                    )
                except Exception:
                    pass
        return

    resolutions = info.get("available_resolutions", [])
    if not resolutions:
        logger.warning(f"No specific resolutions detected by extractor for {canonical_url}. Falling back to standard universal tiers.")
        resolutions = ["144p", "240p", "360p", "480p", "720p", "1080p", "1440p", "2160p"]

    user = callback.from_user
    user_id = user.id if user else 0
    is_admin = user_id in ADMIN_IDS
    sub = await db.get_user_subscription(user_id)
    has_active_sub = bool(sub and sub.get("is_active"))

    admin_banner = "👑 <b>Admin Access:</b> All resolutions unlocked (Free &amp; Unlimited)\n" if is_admin else (
        f"⚡ <b>VIP Pass Active ({html.escape(sub['plan_tier'].capitalize())}):</b> {sub['today_remaining']}/{sub['daily_limit']} HD videos remaining today\n" if has_active_sub else ""
    )

    safe_title = html.escape(info.get("title", "Unknown Title"))
    safe_duration = html.escape(info.get("duration_str", "00:00"))

    text = (
        "🎬 <b>VIDEO RESOLUTION SELECTION</b>\n"
        "────────────────────\n"
        f"🎬 <b>Title:</b> {safe_title}\n"
        f"⏱ <b>Duration:</b> <code>{safe_duration}</code>\n"
        "────────────────────\n"
        "✨ <b>144p – 720p HD:</b> 100% Free\n"
        "⚡ <b>1080p · 2K · 4K:</b> VIP Pass\n"
        "────────────────────\n"
        f"{admin_banner}"
        "Select a genuinely available resolution below (low to high):"
    )

    if callback.message:
        sub_tier = sub.get("plan_tier") if sub else None
        try:
            await callback.message.edit_text(
                text=text,
                reply_markup=get_video_quality_keyboard(
                    video_id=video_id,
                    available_resolutions=resolutions,
                    is_admin=is_admin,
                    has_active_sub=has_active_sub,
                    plan_tier=sub_tier,
                ),
                parse_mode="HTML"
            )
        except Exception as e:
            logger.warning(f"Failed to edit with HTML in cb_choose_video_quality: {e}. Fallback to plain text.")
            plain_text = (
                f"🎬 Video Resolution Selection\n\n"
                f"Title: {info.get('title', 'Unknown Title')}\n"
                f"Duration: {info.get('duration_str', '00:00')}\n\n"
                f"Select a genuinely available resolution below (low to high):"
            )
            await callback.message.edit_text(
                text=plain_text,
                reply_markup=get_video_quality_keyboard(
                    video_id=video_id,
                    available_resolutions=resolutions,
                    is_admin=is_admin,
                    has_active_sub=has_active_sub,
                    plan_tier=sub_tier,
                ),
                parse_mode=None
            )

        # Track quality selection session with 10-min TTL
        await selection_session_manager.register_session(
            bot=callback.bot,
            user_id=user_id,
            chat_id=callback.message.chat.id,
            message_id=callback.message.message_id,
            video_id=video_id
        )
    await callback.answer()


async def _send_quota_exhausted_notice(callback: CallbackQuery, status_msg: Message, sub: dict[str, Any]) -> None:
    """Notify subscriber when daily HD quota is exhausted and schedule auto-vanish."""
    await callback.answer("Daily video quota reached!", show_alert=True)
    plan_name = sub.get("plan_tier", "").capitalize()
    limit_num = sub.get("daily_limit", 0)
    await status_msg.edit_text(
        legacy_to_html(f"🎬 **Aaj ka quota khatam babu bhaiya! Pura internet aaj hi download karega kya? 😂**\n\n"
        f"You have used all **{limit_num} VIP videos** for today on your {plan_name} plan.\n\n"
        f"💡 *5:30 AM IST (00:00 UTC) ko quota reset hoga!*\n"
        f"Standard qualities (144p - 720p HD) aur music downloads abhi bhi completely free hain!"),
        parse_mode="HTML"
    )
    asyncio.create_task(vanish_status_message(status_msg, delay=90.0))


@router.callback_query(F.data.startswith("vdl:"))
async def cb_start_video_download(callback: CallbackQuery) -> None:
    """Check permissions, subscription quota, or trigger paywall."""
    parts = await parse_callback(callback, "vdl", 3)
    if parts is None:
        return
    video_id = parts[1]
    resolution = parts[2]
    if resolution not in SUPPORTED_VIDEO_RESOLUTIONS or not resolution.removesuffix("p").isdigit():
        await callback.answer("Unsupported video quality.", show_alert=True)
        return

    user = callback.from_user
    user_id = user.id if user else 0

    if user and await db.is_user_blocked(user_id):
        await callback.answer("Restricted user.", show_alert=True)
        return

    from utils.selection_session import selection_session_manager
    if not await selection_session_manager.enforce_session_validity(callback, video_id):
        return
    selection_session_manager.clear_session(user_id)

    status_msg = callback.message
    if not status_msg:
        return

    quota_deducted = False
    quota_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    # Check paywall for 1080p and higher resolutions (144p-720p is 100% Free)
    if int(resolution.removesuffix("p")) > 720:
        is_admin = user_id in ADMIN_IDS
        sub = await db.get_user_subscription(user_id)
        needs_4k = int(resolution.removesuffix("p")) > 1080
        sub_active = bool(sub and sub.get("is_active"))
        tier_allows_res = bool(sub_active and (not needs_4k or is_4k_capable_plan(sub.get("plan_tier"))))
        has_active_sub = bool(tier_allows_res and sub.get("today_remaining", 0) > 0)

        if not is_admin and not has_active_sub:
            if sub_active and tier_allows_res and sub.get("today_remaining", 0) <= 0:
                await _send_quota_exhausted_notice(callback, status_msg, sub)
                return

            go_price = SUBSCRIPTION_PLANS.get("go", {}).get("price", 9)
            pro_price = SUBSCRIPTION_PLANS.get("pro", {}).get("price", 19)
            max_price = SUBSCRIPTION_PLANS.get("max", {}).get("price", 149)
            res_label = (
                "4K UHD (2160p)" if resolution == "2160p"
                else ("2K QHD (1440p)" if resolution == "1440p" else "1080p Full HD")
            )
            upgrade_note = (
                f"⚡ <i>Your current Light Pass covers up to 1080p. Upgrade below for {html.escape(res_label)}:</i>\n\n"
                if (sub_active and needs_4k and not tier_allows_res)
                else f"Unlock <b>{html.escape(res_label)}</b> with a light monthly or annual pass:\n\n"
            )
            light_line = (
                f"⚡ <b>Light 1080p:</b> <code>₹{go_price} / 30 Days</code> (30 HD/day)\n"
                if resolution == "1080p" else ""
            )
            paywall_text = (
                f"💎 <b>PREMIUM VIDEO ACCESS ({html.escape(resolution)})</b>\n"
                "────────────────────\n"
                "✨ Standard qualities (<code>144p</code> – <code>720p HD</code>) &amp; music are <b>100% Free</b>.\n"
                f"{upgrade_note}"
                f"{light_line}"
                f"🚀 <b>Pro 4K Pass:</b> <code>₹{pro_price} / 30 Days</code> (2K/4K • 60/day)\n"
                f"👑 <b>Max VIP Annual:</b> <code>₹{max_price} / 1 Year</code> (All 4K/2GB • 150/day)\n"
                "────────────────────\n"
                "👇 <i>Tap below to generate your instant INR UPI QR code:</i>"
            )
            await status_msg.edit_text(
                text=paywall_text,
                reply_markup=get_paywall_keyboard(video_id, resolution),
                parse_mode="HTML"
            )
            await selection_session_manager.register_session(
                bot=callback.bot,
                user_id=user_id,
                chat_id=status_msg.chat.id,
                message_id=status_msg.message_id,
                video_id=video_id
            )
            await callback.answer()
            return
        elif has_active_sub and not is_admin:
            quota_deducted = await db.use_subscription_video_quota(user_id)
            if not quota_deducted:
                await _send_quota_exhausted_notice(callback, status_msg, sub)
                return

    preserved_title = None
    if status_msg.text and "Title:" in status_msg.text:
        try:
            preserved_title = status_msg.text.split("Title:")[1].split("\n")[0].strip()
        except Exception:
            preserved_title = None
    if not preserved_title:
        cached = media_service._get_cached_raw_info(video_id)
        if cached and cached.get("title"):
            preserved_title = cached["title"]

    try:
        await callback.answer(f"Starting {resolution} video download...")
    except Exception:
        pass
    try:
        await status_msg.edit_text(f"⏳ <b>Starting {resolution} video download...</b>", parse_mode="HTML")
    except Exception:
        pass
    await execute_video_download_pipeline(
        status_msg=status_msg,
        video_id=video_id,
        resolution=resolution,
        user_id=user_id,
        bot=callback.bot,
        video_title=preserved_title,
        quota_deducted=quota_deducted,
        quota_date=quota_date
    )


async def execute_video_download_pipeline(
    status_msg: Message,
    video_id: str,
    resolution: str,
    user_id: int,
    bot=None,
    anim_msg: Optional[Message] = None,
    video_title: Optional[str] = None,
    quota_deducted: bool = False,
    quota_date: Optional[str] = None
) -> None:
    """Download, remux, and deliver video file with progress tracking."""
    if bot is None:
        bot = status_msg.bot

    chat_id = status_msg.chat.id if status_msg and status_msg.chat else user_id
    canonical_url = f"https://www.youtube.com/watch?v={video_id}"

    quota_refunded = False

    async def _refund_quota_if_needed() -> None:
        nonlocal quota_refunded
        if quota_deducted and not quota_refunded:
            quota_refunded = True
            try:
                await db.refund_subscription_video_quota(user_id, quota_date=quota_date)
            except Exception as qe:
                logger.warning(f"Failed to refund video quota for user {user_id}: {qe}")

    # Record initial pending download in database
    try:
        download_id = await db.record_download(
            telegram_id=user_id,
            media_title=video_title or f"YouTube_{video_id}",
            source=canonical_url,
            media_type="video",
            selected_quality=resolution,
            selected_format="mp4",
            status="pending"
        )
    except BaseException:
        await _refund_quota_if_needed()
        raise

    cancel_kb = get_cancel_download_keyboard(user_id)
    current_task = asyncio.current_task()
    if current_task:
        task_registry.register(user_id, current_task)

    acquired_slot = False
    job_dir = None
    reporter = None
    retry_cb = f"vdl:{video_id}:{resolution}"
    back_cb = f"opt_video:{video_id}"

    if anim_msg is None:
        anim_msg = asyncio.create_task(send_download_animation(bot, chat_id))

    try:
        job_dir = media_service._get_job_dir()
        media_title = video_title or f"YouTube Video ({video_id})"
        if not video_title and status_msg.text and "Title:" in status_msg.text:
            try:
                media_title = status_msg.text.split("Title:")[1].split("\n")[0].strip()
            except Exception:
                pass

        # Check per-user limit
        can_start, limit_msg = await queue_manager.can_user_start_job(user_id)
        if not can_start:
            await _refund_quota_if_needed()
            await vanish_download_animation(anim_msg)
            await status_msg.edit_text(legacy_to_html(limit_msg), parse_mode="HTML")
            return

        # Check server storage health asynchronously before accepting large jobs
        from utils.disk_cleaner import check_disk_space_available_async, cleanup_dir_async
        has_disk, _ = await check_disk_space_available_async(min_free_mb=1000)
        if not has_disk:
            await _refund_quota_if_needed()
            await vanish_download_animation(anim_msg)
            await status_msg.edit_text(
                legacy_to_html("⚠️ **Server Storage Busy**\n\n"
                "The server's media buffer is currently handling multiple large downloads. "
                "Please retry in 1–2 minutes once active downloads complete!"),
                reply_markup=get_retry_keyboard(retry_cb, back_cb),
                parse_mode="HTML"
            )
            return

        # Acquire slot via dynamic Queue
        acquired = await queue_manager.acquire_download_slot(
            user_id=user_id,
            media_title=media_title,
            status_msg=status_msg
        )
        if not acquired:
            await _refund_quota_if_needed()
            await vanish_download_animation(anim_msg)
            return
        acquired_slot = True

        tracker = DownloadProgressTracker(
            media_title=media_title,
            quality_label=resolution,
            media_type="video"
        )
        if current_task:
            task_registry.register(user_id, current_task, tracker=tracker)

        reporter = AsyncProgressReporter(status_msg, tracker, reply_markup=cancel_kb)
        reporter.start()

        async def _video_status_cb(text: str) -> None:
            tracker.defer_updates(2.5)
            await telegram_service.update_status(status_msg, text, is_html=True)

        success, result, err, job_dir = await media_service.process_video(
            video_url=canonical_url,
            job_dir=job_dir,
            resolution=resolution,
            tracker=tracker,
            status_callback=_video_status_cb,
            video_title=media_title if media_title != f"YouTube Video ({video_id})" else None
        )
        await reporter.stop()

        if acquired_slot:
            await queue_manager.release_download_slot(user_id)
            acquired_slot = False

        if not success or not result:
            await _refund_quota_if_needed()
            await vanish_download_animation(anim_msg)
            await db.update_download_status(download_id, "failed")
            if err and (
                "access restricted" in err.lower()
                or "access notice" in err.lower()
                or "coming soon" in err.lower()
                or "file too large" in err.lower()
            ):
                await status_msg.edit_text(
                    service_error_html(err),
                    reply_markup=get_back_to_main_keyboard(),
                    parse_mode="HTML"
                )
            else:
                safe_err = service_error_html(err or "Unknown error occurred.")
                await telegram_service.update_status_with_keyboard(
                    status_msg,
                    f"❌ <b>Video Processing Failed:</b>\n{safe_err}\n\n"
                    f"Click below to retry the download or choose a different quality:",
                    is_html=True, reply_markup=get_retry_keyboard(retry_cb, back_cb)
                )
            return

        await queue_manager.acquire_upload_slot(user_id)
        try:
            sent = await telegram_service.send_video_file(
                bot=bot,
                chat_id=chat_id,
                file_path=result["file_path"],
                title=result["title"],
                duration=result["duration"],
                width=result["width"],
                height=result["height"],
                thumbnail_path=result["thumbnail_path"],
                status_message=status_msg
            )
        finally:
            await queue_manager.release_upload_slot(user_id)

        if sent:
            await db.update_download_status(download_id, "completed")
            await asyncio.gather(
                vanish_status_message(status_msg, delay=0.1),
                vanish_download_animation(anim_msg, delay=0.1),
                return_exceptions=True,
            )
        else:
            await _refund_quota_if_needed()
            await vanish_download_animation(anim_msg)
            await db.update_download_status(download_id, "failed")
            await telegram_service.update_status_with_keyboard(
                status_msg,
                "❌ *Upload Failed:* Telegram was unable to accept the video file.\n\n"
                "You can retry or choose a different resolution (e.g. 720p or 480p):",
                reply_markup=get_retry_keyboard(retry_cb, back_cb)
            )

    except asyncio.CancelledError:
        logger.info(f"Video job aborted by user {user_id} ({canonical_url})")
        await _refund_quota_if_needed()
        if reporter:
            await reporter.stop()
        await vanish_download_animation(anim_msg)
        await db.update_download_status(download_id, "cancelled")
        try:
            await telegram_service.update_status(
                status_msg,
                f"🛑 *Download Cancelled*\n"
                f"🎬 `{media_title}`\n\n"
                f"The download was stopped and temporary storage freed."
            )
        except Exception:
            pass
    except Exception as e:
        await _refund_quota_if_needed()
        if reporter:
            await reporter.stop()
        await vanish_download_animation(anim_msg)
        logger.exception(f"Unhandled video processing error for {canonical_url}: {e}")
        await db.update_download_status(download_id, "failed")
        await telegram_service.update_status_with_keyboard(
            status_msg,
            f"❌ *Error during video processing:*\n{str(e)[:150]}\n\n"
            f"Click below to retry the download:",
            reply_markup=get_retry_keyboard(retry_cb, back_cb)
        )
    finally:
        if reporter:
            await reporter.stop()
        await vanish_download_animation(anim_msg)
        task_registry.unregister(user_id, task=current_task)
        if acquired_slot:
            await queue_manager.release_download_slot(user_id)
        if job_dir:
            from utils.disk_cleaner import cleanup_dir_async
            await cleanup_dir_async(job_dir)
