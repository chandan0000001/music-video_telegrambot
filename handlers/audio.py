"""
Audio Download and FFmpeg Conversion Handler
"""
from utils.text_format import legacy_to_html, service_error_html
import asyncio
import html
import logging
from aiogram import Router, F
from aiogram.types import CallbackQuery

from database import db
from utils.callback_data import parse_callback
from services.media_service import media_service
from services.telegram_service import telegram_service
from keyboards.quality_keyboard import (
    get_audio_format_keyboard,
    get_audio_quality_keyboard,
    get_retry_keyboard,
    get_cancel_download_keyboard
)
from keyboards.main_menu import get_back_to_main_keyboard
from utils.queue_manager import queue_manager
from utils.progress import DownloadProgressTracker, AsyncProgressReporter, vanish_status_message
from utils.animation_helper import send_download_animation, vanish_download_animation
from utils.task_registry import task_registry

logger = logging.getLogger(__name__)
router = Router(name="audio_router")


@router.callback_query(F.data.startswith("opt_audio:"))
async def cb_choose_audio_format(callback: CallbackQuery) -> None:
    """Prompt user to select audio container format (MP3, M4A, WAV)."""
    parts = await parse_callback(callback, "opt_audio", 2)
    if parts is None:
        return
    video_id = parts[1]
    from utils.selection_session import selection_session_manager
    if not await selection_session_manager.enforce_session_validity(callback, video_id):
        return
    text = (
        "🎧 <b>AUDIO FORMAT SELECTION</b>\n"
        "────────────────────\n"
        "Choose your preferred audio format:\n"
        "• <b>MP3:</b> Universally compatible\n"
        "• <b>M4A:</b> AAC codec, crisp &amp; compact\n"
        "• <b>WAV:</b> Lossless uncompressed audio"
    )
    if callback.message:
        try:
            await callback.message.edit_text(
                text=text,
                reply_markup=get_audio_format_keyboard(video_id),
                parse_mode="HTML"
            )
        except Exception:
            await callback.message.answer(
                text=text,
                reply_markup=get_audio_format_keyboard(video_id),
                parse_mode="HTML"
            )

        # Track session with 10-min TTL
        user_id = callback.from_user.id if callback.from_user else 0
        from utils.selection_session import selection_session_manager
        await selection_session_manager.register_session(
            bot=callback.bot,
            user_id=user_id,
            chat_id=callback.message.chat.id,
            message_id=callback.message.message_id,
            video_id=video_id
        )
    await callback.answer()


@router.callback_query(F.data.startswith("afmt:"))
async def cb_choose_audio_bitrate(callback: CallbackQuery) -> None:
    """Prompt user to select audio bitrate quality (128, 192, 320 kbps)."""
    parts = await parse_callback(callback, "afmt", 3)
    if parts is None:
        return
    video_id = parts[1]
    selected_format = parts[2].lower()
    if selected_format not in {"mp3", "m4a", "wav"}:
        await callback.answer("Unsupported audio format. Choose MP3, M4A or WAV.", show_alert=True)
        return

    from utils.selection_session import selection_session_manager
    if not await selection_session_manager.enforce_session_validity(callback, video_id):
        return
    await callback.answer()

    if callback.message:
        try:
            await callback.message.edit_text("🔍 <i>Preparing audio quality options...</i>", parse_mode="HTML")
        except Exception:
            pass

    canonical_url = f"https://www.youtube.com/watch?v={video_id}"
    status_cb = (lambda text: callback.message.edit_text(text, parse_mode="HTML")) if callback.message else None
    success, info, _ = await media_service.get_media_info(canonical_url, status_callback=status_cb)

    approx_sizes = info.get("approx_audio_sizes", {}) if (success and info) else {}

    text = (
        f"🎧 <b>AUDIO QUALITY ({selected_format.upper()})</b>\n"
        "────────────────────\n"
        "Select bitrate:\n"
        "• ⚡ <b>128 kbps:</b> Fast download, standard sound\n"
        "• ⚡ <b>192 kbps:</b> Balanced, crisp fidelity\n"
        "• ⚡ <b>320 kbps:</b> Maximum studio bitrate\n"
        "────────────────────\n"
        "💡 <i>Conversions use high-fidelity FFmpeg encoding.</i>"
    )

    if callback.message:
        try:
            await callback.message.edit_text(
                text=text,
                reply_markup=get_audio_quality_keyboard(video_id, selected_format, approx_sizes),
                parse_mode="HTML"
            )
        except Exception:
            pass

        # Track session with 10-min TTL
        user_id = callback.from_user.id if callback.from_user else 0
        from utils.selection_session import selection_session_manager
        await selection_session_manager.register_session(
            bot=callback.bot,
            user_id=user_id,
            chat_id=callback.message.chat.id,
            message_id=callback.message.message_id,
            video_id=video_id
        )


@router.callback_query(F.data.startswith("adl:"))
async def cb_start_audio_download(callback: CallbackQuery) -> None:
    """Process and deliver audio with specified format and quality."""
    parts = await parse_callback(callback, "adl", 4)
    if parts is None:
        return
    video_id = parts[1]
    selected_format = parts[2].lower()
    if selected_format not in {"mp3", "m4a", "wav"}:
        await callback.answer("Unsupported audio format. Choose MP3, M4A or WAV.", show_alert=True)
        return
    bitrate = parts[3]
    if bitrate not in {"128", "192", "320"}:
        await callback.answer("Unsupported audio quality. Please choose a listed option.", show_alert=True)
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

    await callback.answer("Starting audio extraction...")
    status_msg = callback.message
    if not status_msg:
        return

    preserved_title = f"YouTube Audio ({video_id})"
    if status_msg.text and "Title:" in status_msg.text:
        try:
            preserved_title = status_msg.text.split("Title:")[1].split("\n")[0].strip()
        except Exception:
            pass
    else:
        cached = media_service._get_cached_raw_info(video_id)
        if cached and cached.get("title"):
            preserved_title = cached["title"]

    chat_id = status_msg.chat.id if status_msg and status_msg.chat else user_id
    try:
        await status_msg.edit_text(f"⏳ <b>Starting {selected_format.upper()} ({bitrate}kbps) audio download...</b>", parse_mode="HTML")
    except Exception:
        pass

    canonical_url = f"https://www.youtube.com/watch?v={video_id}"

    # Record initial pending download in database
    download_id = await db.record_download(
        telegram_id=user_id,
        media_title=preserved_title,
        source=canonical_url,
        media_type="audio",
        selected_quality=f"{bitrate}kbps",
        selected_format=selected_format,
        status="pending"
    )

    media_title = preserved_title
    anim_msg = None

    # Check per-user limit
    can_start, limit_msg = await queue_manager.can_user_start_job(user_id)
    if not can_start:
        await status_msg.edit_text(legacy_to_html(limit_msg), parse_mode="HTML")
        return

    cancel_kb = get_cancel_download_keyboard(user_id)
    current_task = asyncio.current_task()
    if current_task:
        task_registry.register(user_id, current_task)

    acquired_slot = False
    job_dir = None
    reporter = None
    retry_cb = f"adl:{video_id}:{selected_format}:{bitrate}"
    back_cb = f"opt_audio:{video_id}"

    try:
        job_dir = media_service._get_job_dir()
        # Check server storage health asynchronously before accepting jobs
        from utils.disk_cleaner import check_disk_space_available_async, cleanup_dir_async
        has_disk, _ = await check_disk_space_available_async(min_free_mb=600)
        if not has_disk:
            await vanish_download_animation(anim_msg)
            await status_msg.edit_text(
                legacy_to_html("⚠️ **Server Storage Busy**\n\n"
                "The server's media buffer is currently handling multiple large downloads. "
                "Please retry in 1–2 minutes once active downloads complete!"),
                reply_markup=get_retry_keyboard(f"adl:{video_id}:{selected_format}:{bitrate}", f"opt_audio:{video_id}"),
                parse_mode="HTML"
            )
            return

        # Acquire slot via dynamic 8/8 Queue
        acquired = await queue_manager.acquire_download_slot(
            user_id=user_id,
            media_title=media_title,
            status_msg=status_msg
        )
        if not acquired:
            await vanish_download_animation(anim_msg)
            return
        acquired_slot = True

        # Start companion entertainment animation non-blocking so download starts immediately
        if not anim_msg:
            anim_msg = asyncio.create_task(send_download_animation(callback.bot, chat_id))

        retry_cb = f"adl:{video_id}:{selected_format}:{bitrate}"
        back_cb = f"opt_audio:{video_id}"

        tracker = DownloadProgressTracker(
            media_title=media_title,
            quality_label=f"{selected_format.upper()} {bitrate}kbps",
            media_type="audio"
        )
        if current_task:
            task_registry.register(user_id, current_task, tracker=tracker)

        reporter = AsyncProgressReporter(status_msg, tracker, reply_markup=cancel_kb)
        reporter.start()

        async def _audio_status_cb(text: str) -> None:
            tracker.defer_updates(2.5)
            await telegram_service.update_status(status_msg, text, is_html=True)

        success, result, err, job_dir = await media_service.process_audio(
            video_url=canonical_url,
            job_dir=job_dir,
            output_format=selected_format,
            bitrate_kbps=bitrate,
            tracker=tracker,
            status_callback=_audio_status_cb
        )
        await reporter.stop()

        if acquired_slot:
            await queue_manager.release_download_slot(user_id)
            acquired_slot = False

        if not success or not result:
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
                    f"❌ <b>Audio Processing Failed:</b>\n{safe_err}\n\n"
                    f"Click below to retry the download or choose a different format:",
                    is_html=True, reply_markup=get_retry_keyboard(retry_cb, back_cb)
                )
            return

        await queue_manager.acquire_upload_slot(user_id)
        try:
            sent = await telegram_service.send_audio_file(
                bot=callback.bot,
                chat_id=chat_id,
                file_path=result["file_path"],
                title=result["title"],
                artist=result["artist"],
                duration=result["duration"],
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
            await vanish_download_animation(anim_msg)
            await db.update_download_status(download_id, "failed")
            await telegram_service.update_status_with_keyboard(
                status_msg,
                "❌ *Upload Failed:* Telegram was unable to accept the audio file.\n\n"
                "You can retry or choose a different audio format:",
                reply_markup=get_retry_keyboard(retry_cb, back_cb)
            )

    except asyncio.CancelledError:
        logger.info(f"Audio job aborted by user {user_id} ({canonical_url})")
        if reporter:
            await reporter.stop()
        await vanish_download_animation(anim_msg)
        await db.update_download_status(download_id, "cancelled")
        try:
            await telegram_service.update_status(
                status_msg,
                f"🛑 *Download Cancelled*\n"
                f"🎵 `{media_title}`\n\n"
                f"The download was stopped and temporary storage freed."
            )
        except Exception:
            pass
    except Exception as e:
        if reporter:
            await reporter.stop()
        await vanish_download_animation(anim_msg)
        logger.exception(f"Unhandled audio processing error for {canonical_url}: {e}")
        await db.update_download_status(download_id, "failed")
        await telegram_service.update_status_with_keyboard(
            status_msg,
            f"❌ *Error during processing:*\n{str(e)[:150]}\n\n"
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
