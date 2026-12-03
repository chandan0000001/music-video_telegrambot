"""
Dedicated X (Twitter) Media Downloader Handler
Supports original high-res photos, videos, and GIFs from public X/Twitter posts.
"""
from utils.text_format import legacy_to_html, service_error_html
import html
import logging
from pathlib import Path
from aiogram import Router, F
from aiogram.types import (
    Message,
    CallbackQuery,
    FSInputFile,
    InputMediaPhoto,
    InputMediaVideo
)
from aiogram.filters import CommandStart, StateFilter, Command
from aiogram.fsm.context import FSMContext
from aiogram.exceptions import TelegramEntityTooLarge

from database import db
from utils.callback_data import get_retry_source_message
from keyboards.quality_keyboard import get_link_retry_keyboard
from services.twitter_service import twitter_service
from services.telegram_service import telegram_service
from services.ffmpeg_service import ffmpeg_service
from keyboards.main_menu import get_twitter_menu_keyboard, get_back_to_main_keyboard
from utils.validators import is_valid_twitter_url, is_cancel_intent
from utils.rate_limiter import link_spam_guard
from utils.queue_manager import queue_manager
from utils.disk_cleaner import cleanup_dir_async
from utils.progress import (
    DownloadProgressTracker,
    UploadProgressTracker,
    AsyncProgressReporter,
    AsyncUploadProgressReporter,
    TrackedFSInputFile,
    send_vanishing_message,
    vanish_status_message
)
from handlers.states import UserStates

logger = logging.getLogger(__name__)
router = Router(name="twitter_router")

TWITTER_HUB_TEXT = (
    "╔══════════════════════════════════════╗\n"
    "         𝕏 X (TWITTER) DOWNLOADER 𝕏\n"
    "╚══════════════════════════════════════╝\n\n"
    "⚡ **Original HD Videos, Photos & GIFs**\n"
    "──────────────────────────────────────\n"
    "• 🎬 **Videos:** 1080p Original Bitrate (Up to 2GB)\n"
    "• 📸 **Photos:** Original Uncompressed Quality (?name=orig)\n"
    "• 🌀 **GIFs:** Smooth Looping MP4 Animations\n"
    "──────────────────────────────────────\n"
    "👉 *Paste your X or Twitter link below:*"
)


@router.callback_query(F.data == "menu:twitter")
async def cb_menu_twitter(callback: CallbackQuery, state: FSMContext) -> None:
    """Open dedicated X (Twitter) Downloader hub."""
    user = callback.from_user
    if user and await db.is_user_blocked(user.id):
        await callback.answer("🚫 You are restricted from using this service.", show_alert=True)
        return

    await state.set_state(UserStates.waiting_for_twitter)
    if callback.message:
        sent_msg = None
        try:
            sent_msg = await callback.message.edit_text(
                text=legacy_to_html(TWITTER_HUB_TEXT),
                reply_markup=get_twitter_menu_keyboard(),
                parse_mode="HTML"
            )
        except Exception:
            sent_msg = await callback.message.answer(
                text=legacy_to_html(TWITTER_HUB_TEXT),
                reply_markup=get_twitter_menu_keyboard(),
                parse_mode="HTML"
            )
        from utils.selection_session import selection_session_manager
        await selection_session_manager.register_session(
            bot=callback.bot,
            user_id=user.id if user else 0,
            chat_id=callback.message.chat.id,
            message_id=sent_msg.message_id if sent_msg else callback.message.message_id
        )
    await callback.answer()


@router.message(Command("twitter"))
@router.message(Command("x"))
async def cmd_twitter(message: Message, state: FSMContext) -> None:
    """Handle /twitter or /x command."""
    user = message.from_user
    if user and await db.is_user_blocked(user.id):
        await message.answer("🚫 *You have been restricted from using this service.*")
        return

    await state.set_state(UserStates.waiting_for_twitter)
    sent = await message.answer(
        text=legacy_to_html(TWITTER_HUB_TEXT),
        reply_markup=get_twitter_menu_keyboard(),
        parse_mode="HTML"
    )
    from utils.selection_session import selection_session_manager
    chat_id = getattr(getattr(message, "chat", None), "id", getattr(user, "id", 0)) if user else 0
    await selection_session_manager.register_session(
        bot=message.bot,
        user_id=user.id if user else 0,
        chat_id=chat_id,
        message_id=getattr(sent, "message_id", None)
    )


async def _execute_twitter_download(
    message: Message, url: str, check_spam: bool = True, *, status_msg: Message | None = None,
) -> None:
    """Core download and dispatch pipeline for X/Twitter media with live download and upload meters."""
    user = message.from_user
    user_id = user.id if user else 0

    # 1. Anti-Spam Link Cooldown Check (if not already verified by router)
    if check_spam:
        is_spam, spam_msg = await link_spam_guard.check_link_spam(user_id)
        if is_spam:
            await send_vanishing_message(message, legacy_to_html(spam_msg), delay=90.0, parse_mode="HTML")
            return

    # 2. Per-User Concurrent Download Limit Check (Max 3)
    can_start, limit_msg = await queue_manager.can_user_start_job(user_id)
    if not can_start:
        await send_vanishing_message(message, legacy_to_html(limit_msg), delay=90.0, parse_mode="HTML")
        return

    chat_id = message.chat.id if message and message.chat else user_id
    checking_text = "🔍 <b>Checking X link…</b>"
    if status_msg is None:
        status_msg = await message.reply(checking_text, parse_mode="HTML")
    else:
        await status_msg.edit_text(checking_text, parse_mode="HTML", reply_markup=None)

    success, media_items, err_msg = await twitter_service.get_tweet_media(url)
    if not success or not media_items:
        if err_msg and ("access restricted" in err_msg.lower() or "private category" in err_msg.lower() or "members-only" in err_msg.lower()):
            await status_msg.edit_text(
                service_error_html(err_msg),
                reply_markup=get_back_to_main_keyboard(),
                parse_mode="HTML"
            )
            return

        await status_msg.edit_text(
            f"❌ {html.escape(err_msg or 'Could not retrieve media from this post.')}",
            reply_markup=get_link_retry_keyboard("twitter"),
            parse_mode="HTML"
        )
        return

    media_label = "Photo" if media_items[0]["type"] == "photo" else "Video"
    title = f"X / Twitter {media_label}" if len(media_items) == 1 else f"X Album ({len(media_items)} items)"

    # 3. Acquire Global Download Slot from 8/8 Queue
    acquired = await queue_manager.acquire_download_slot(
        user_id=user_id,
        media_title=title,
        status_msg=status_msg
    )
    if not acquired:
        return


    job_dir = twitter_service._get_job_dir()

    # 4. LIVE DOWNLOAD PROGRESS METER
    dl_tracker = DownloadProgressTracker(
        media_title=title,
        quality_label="Original HD",
        media_type=media_items[0]["type"] if len(media_items) == 1 else "video"
    )
    dl_reporter = AsyncProgressReporter(message=status_msg, tracker=dl_tracker)
    dl_reporter.start()

    try:
        downloaded = await twitter_service.download_all_media(media_items, job_dir, tracker=dl_tracker)
    except Exception as e:
        logger.error(f"Error during Twitter media download: {e}")
        downloaded = []
    finally:
        await dl_reporter.stop()
        await queue_manager.release_download_slot(user_id)

    if not downloaded:
        await status_msg.edit_text("❌ <b>Download failed</b>\nPlease try again.",
                                   reply_markup=get_link_retry_keyboard("twitter"), parse_mode="HTML")
        await cleanup_dir_async(job_dir)
        return

    # 5. Acquire Global Upload Slot from 8/8 Queue
    await queue_manager.acquire_upload_slot(user_id)

    # 6. LIVE UPLOAD PROGRESS METER
    total_upload_bytes = sum(item["file_path"].stat().st_size for item in downloaded if item.get("file_path"))
    up_tracker = UploadProgressTracker(
        media_title=title,
        total_bytes=max(1, total_upload_bytes),
        media_type=downloaded[0]["type"] if len(downloaded) == 1 else "video"
    )
    up_reporter = AsyncUploadProgressReporter(message=status_msg, tracker=up_tracker)
    up_reporter.start()

    try:
        # Delivery logic
        if len(downloaded) == 1:
            item = downloaded[0]
            item_type = item["type"]
            f_path = item["file_path"]

            tracked_file = TrackedFSInputFile(str(f_path), tracker=up_tracker)

            if item_type == "photo":
                await message.answer_photo(
                    photo=tracked_file,
                    caption=legacy_to_html("📸 *X (Twitter) Photo (Original HD)*", limit=900),
                    parse_mode="HTML"
                )
            elif item_type == "gif" and f_path.stat().st_size <= 48 * 1024 * 1024:
                await message.answer_animation(
                    animation=tracked_file,
                    caption=legacy_to_html("🌀 *X (Twitter) GIF*", limit=900),
                    parse_mode="HTML"
                )
            else:  # video or large GIF (> 48MB)
                await up_reporter.stop(render_final=False)

                duration = 0
                width = 1280
                height = 720
                probe = await ffmpeg_service.probe_media(f_path)
                if probe:
                    fmt = probe.get("format", {})
                    try:
                        duration = int(float(fmt.get("duration", 0)))
                    except Exception:
                        pass
                    for st in probe.get("streams", []):
                        if st.get("codec_type") == "video":
                            width = int(st.get("width") or 1280)
                            height = int(st.get("height") or 720)
                            break
                thumb_path = f_path.parent / f"{f_path.stem}_thumb.jpg"
                if not thumb_path.exists():
                    await ffmpeg_service.extract_thumbnail(f_path, thumb_path)

                sent = await telegram_service.send_video_file(
                    bot=message.bot,
                    chat_id=chat_id,
                    file_path=f_path,
                    title="X (Twitter) Video (Original HD)" if item_type != "gif" else "X (Twitter) GIF",
                    duration=duration,
                    width=width,
                    height=height,
                    thumbnail_path=thumb_path if thumb_path.exists() else None,
                    status_message=status_msg
                )
                if not sent:
                    raise RuntimeError("Failed to deliver X (Twitter) video via TelegramService")
        else:
            # Group into albums (Telegram limit: max 10 per media group)
            chunks = [downloaded[i:i + 10] for i in range(0, len(downloaded), 10)]
            for chunk_idx, chunk in enumerate(chunks):
                has_large_video = any(
                    it["type"] != "photo" and it["file_path"].stat().st_size > 48 * 1024 * 1024
                    for it in chunk
                )

                if len(chunk) > 1 and not has_large_video:
                    media_group = []
                    for idx, item in enumerate(chunk):
                        f_path = item["file_path"]
                        item_type = item["type"]
                        tracked_file = TrackedFSInputFile(str(f_path), tracker=up_tracker)
                        caption = (
                            f"📸 *X (Twitter) Album ({len(chunk)} item{'s' if len(chunk) > 1 else ''})*"
                            if idx == 0 else None
                        )

                        if item_type == "photo":
                            media_group.append(
                                InputMediaPhoto(
                                    media=tracked_file,
                                    caption=legacy_to_html(caption, limit=900),
                                    parse_mode="HTML"
                                )
                            )
                        else:  # video or gif in media group
                            media_group.append(
                                InputMediaVideo(
                                    media=tracked_file,
                                    caption=legacy_to_html(caption, limit=900),
                                    parse_mode="HTML"
                                )
                            )

                    try:
                        await message.answer_media_group(media=media_group)
                        continue
                    except TelegramEntityTooLarge:
                        logger.warning("Media group exceeded size limit, delivering items individually via TelegramService...")

                # Individual delivery fallback for chunks with large files or when media group rejected
                for idx, item in enumerate(chunk):
                    f_path = item["file_path"]
                    item_type = item["type"]
                    tracked_file = TrackedFSInputFile(str(f_path), tracker=up_tracker)
                    if item_type == "photo":
                        await message.answer_photo(
                            photo=tracked_file,
                            caption=legacy_to_html(f"📸 *X (Twitter) Album item {idx+1}/{len(chunk)}*", limit=900),
                            parse_mode="HTML"
                        )
                    elif item_type == "gif" and f_path.stat().st_size <= 48 * 1024 * 1024:
                        await message.answer_animation(
                            animation=tracked_file,
                            caption=legacy_to_html(f"🌀 *X (Twitter) Album item {idx+1}/{len(chunk)}*", limit=900),
                            parse_mode="HTML"
                        )
                    else:  # Large video/gif
                        duration = 0
                        width = 1280
                        height = 720
                        probe = await ffmpeg_service.probe_media(f_path)
                        if probe:
                            fmt = probe.get("format", {})
                            try:
                                duration = int(float(fmt.get("duration", 0)))
                            except Exception:
                                pass
                            for st in probe.get("streams", []):
                                if st.get("codec_type") == "video":
                                    width = int(st.get("width") or 1280)
                                    height = int(st.get("height") or 720)
                                    break
                        thumb_path = f_path.parent / f"{f_path.stem}_thumb.jpg"
                        if not thumb_path.exists():
                            await ffmpeg_service.extract_thumbnail(f_path, thumb_path)

                        await up_reporter.stop(render_final=False)
                        sent = await telegram_service.send_video_file(
                            bot=message.bot,
                            chat_id=chat_id,
                            file_path=f_path,
                            title=f"X (Twitter) Album Item {idx+1}/{len(chunk)}",
                            duration=duration,
                            width=width,
                            height=height,
                            thumbnail_path=thumb_path if thumb_path.exists() else None,
                            status_message=status_msg
                        )
                        if not sent:
                            raise RuntimeError("Could not send album video")
                        up_tracker.on_bytes_read(f_path.stat().st_size)
                        up_reporter = AsyncUploadProgressReporter(status_msg, up_tracker)
                        up_reporter.start()

        # Record download in database
        await db.record_download(
            telegram_id=user_id,
            media_title=title,
            source=url,
            media_type="video",
            selected_quality="Original HD",
            selected_format="twitter_media",
            status="completed"
        )

        await up_reporter.vanish(delay=0.1)

    except Exception as e:
        await up_reporter.stop(render_final=False)
        logger.error(f"Error delivering Twitter media to user {user_id}: {e}", exc_info=True)
        try:
            await status_msg.edit_text(
                "❌ <b>Delivery failed</b>\nPlease try again.",
                reply_markup=get_link_retry_keyboard("twitter"), parse_mode="HTML",
            )
        except Exception:
            pass
    finally:
        await up_reporter.stop(render_final=False)
        await queue_manager.release_upload_slot(user_id)
        await cleanup_dir_async(job_dir)


@router.message(UserStates.waiting_for_twitter, ~CommandStart(), ~F.text.startswith("/"))
async def handle_twitter_waiting_input(message: Message, state: FSMContext) -> None:
    """Handle text input when in waiting_for_twitter state."""
    text = (message.text or "").strip()
    if not text:
        return

    if is_cancel_intent(text):
        await state.clear()
        from config import ADMIN_IDS
        from keyboards.main_menu import get_home_reply_keyboard
        is_admin = bool(message.from_user and message.from_user.id in ADMIN_IDS)
        await message.answer(
            text="❌ Cancelled. Choose an option below or paste any link.",
            reply_markup=get_home_reply_keyboard(is_admin),
        )
        return

    if is_valid_twitter_url(text):
        await state.clear()
        await _execute_twitter_download(message, text)
    else:
        await message.answer(
            legacy_to_html("⚠️ *Invalid X (Twitter) URL!*\n\n"
            "Please paste a valid link to an X/Twitter post.\n\n"
            "💡 *Example:* `https://x.com/username/status/1234567890`"),
            reply_markup=get_back_to_main_keyboard(),
            parse_mode="HTML"
        )


@router.message(StateFilter(None), F.text.func(lambda text: bool(text and is_valid_twitter_url(text))))
async def handle_direct_twitter_url(message: Message, state: FSMContext) -> None:
    """Catch any direct Twitter/X URL pasted anywhere without prior state."""
    text = (message.text or "").strip()
    if not text:
        return

    await state.clear()
    await _execute_twitter_download(message, text)


@router.callback_query(F.data == "retry_link:twitter")
async def cb_retry_twitter_link(callback: CallbackQuery, state: FSMContext) -> None:
    source = get_retry_source_message(callback)
    if source is None:
        await callback.answer("Please send the original link again.", show_alert=True)
        return
    url = source.text.strip()
    if "://" not in url:
        url = "https://" + url
    if not is_valid_twitter_url(url):
        await callback.answer("Please send the original link again.", show_alert=True)
        return
    await callback.answer()
    await state.clear()
    await _execute_twitter_download(source, url, status_msg=callback.message)
