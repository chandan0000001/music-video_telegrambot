"""
Telegram Music & Video Downloader Bot
Main entrypoint executing long polling on local Linux environment.
"""
import sys
import asyncio
from aiogram import Bot, Dispatcher

from config import BOT_TOKEN, ADMIN_IDS, TELEGRAM_API_SERVER
from database import db
from utils.fsm_storage import SQLiteStorage
from utils.logger import setup_logger
from utils.rate_limiter import ThrottlingMiddleware
from utils.http_client import http_client
from handlers import setup_routers
from services.ffmpeg_service import ffmpeg_service
from services.mtproto_service import mtproto_service

# Initialize logger
logger = setup_logger("music_bot")
_background_tasks: set[asyncio.Task] = set()


async def daily_quota_reset_task() -> None:
    """MED-4: Background cron task that resets subscriber daily download counters at midnight UTC."""
    from datetime import datetime, timezone, timedelta
    while True:
        try:
            now = datetime.now(timezone.utc)
            next_midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=5, microsecond=0)
            sleep_secs = max(60.0, (next_midnight - now).total_seconds())
            await asyncio.sleep(sleep_secs)
            await db.reset_daily_quotas()
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"Error in daily quota reset background task: {e}")
            await asyncio.sleep(60)


async def on_startup(bot: Bot) -> None:
    """Startup initialization: verify environment, DB, and FFmpeg."""
    logger.info("Initializing Telegram Music & Video Downloader Bot...")

    # 1. Initialize SQLite Database Schema & Connection Pool
    try:
        await db.init_db()
        await db.connect()
        logger.info("Database schema initialized and verified.")
    except Exception as e:
        logger.critical(f"Failed to initialize database: {e}")
        raise

    # 2. Check FFmpeg availability
    probe_test = await ffmpeg_service._run_command(["ffmpeg", "-version"], timeout=5)
    if not probe_test[0]:
        logger.warning("FFmpeg binary test failed or FFmpeg is not in system PATH! Please install FFmpeg.")
    else:
        logger.info("FFmpeg engine verified successfully.")

    # 3. Check YouTube Cookies
    from config import get_cookie_file
    c_file = get_cookie_file()
    if c_file:
        logger.info(f"🍪 YouTube Cookies: LOADED from {c_file} ({c_file.stat().st_size} bytes)")
    else:
        logger.warning("⚠️ YouTube Cookies: No valid cookies.txt found! Put cookies.txt in ~/music_bot/ or ~/")

    # 4. Storage Cleaner, Session Expiry Cleaner & Queue Manager Startup
    from utils.disk_cleaner import purge_stale_temp_files_async, periodic_disk_cleaner_task
    from utils.queue_manager import queue_manager
    from utils.selection_session import selection_session_manager
    await purge_stale_temp_files_async()
    _background_tasks.add(asyncio.create_task(periodic_disk_cleaner_task()))
    _background_tasks.add(asyncio.create_task(daily_quota_reset_task()))
    _background_tasks.add(asyncio.create_task(selection_session_manager.periodic_cleaner_task()))
    queue_manager.start_worker()
    logger.info("Storage Cleaner, Quota Reset Cron, Session Expiry Watcher, and Queue Manager started.")

    bot_info = await bot.get_me()
    logger.info(f"Bot connected: @{bot_info.username} (ID: {bot_info.id})")
    logger.info(f"Loaded {len(ADMIN_IDS)} administrator ID(s).")

    # 5. Start MTProto Direct Uploader (for up to 2000 MB single-file transfers)
    if mtproto_service.is_configured:
        ok = await mtproto_service.start()
        logger.info(f"MTProto 2GB High-Speed Engine started: {ok}")

    # 6. Register Telegram Command Menu
    from aiogram.types import BotCommand
    commands = [
        BotCommand(command="start", description="🚀 Launch Main Menu & Dashboard"),
        BotCommand(command="ytmusic", description="🔴 YouTube Music Studio Downloader"),
        BotCommand(command="instagram", description="📸 Instagram Reels & Media Downloader"),
        BotCommand(command="twitter", description="🐦 X (Twitter) Media Downloader"),
        BotCommand(command="search", description="🔍 Search songs by title or artist"),
        BotCommand(command="referral", description="🎁 Invite Friends & Earn VIP"),
        BotCommand(command="coupon", description="🎟️ Redeem Coupon or Promo Code"),
        BotCommand(command="plan", description="💎 View VIP plan & daily quota"),
        BotCommand(command="status", description="💎 Check your active plan & quota"),
        BotCommand(command="history", description="📜 View recent searches & downloads"),
        BotCommand(command="help", description="📖 Features guide & specs"),
        BotCommand(command="about", description="ℹ️ Engine specs & developer info"),
    ]
    try:
        await bot.set_my_commands(commands)
        logger.info("Bot command menu registered with Telegram.")
    except Exception as e:
        logger.warning(f"Failed to register command menu: {e}")


async def on_shutdown(bot: Bot) -> None:
    """Graceful shutdown: close MTProto, HTTP client pool, DB pool, and Bot session."""
    logger.info("Shutting down bot and closing network sessions...")
    from utils.queue_manager import queue_manager
    tasks = set(_background_tasks) | queue_manager._bg_tasks
    if queue_manager._queue_worker_task:
        tasks.add(queue_manager._queue_worker_task)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    _background_tasks.clear()
    try:
        await mtproto_service.stop()
    finally:
        try:
            await http_client.close_all()
        finally:
            try:
                await db.close()
            finally:
                await bot.session.close()
    logger.info("Bot stopped cleanly.")


async def main() -> None:
    """Main application loop."""
    # Check if placeholder token is still present
    if not BOT_TOKEN or BOT_TOKEN in ("PASTE_NEW_REGENERATED_BOT_TOKEN_HERE", "YOUR_BOT_TOKEN_HERE"):
        print("\n" + "=" * 65)
        print("⚠️  BOT TOKEN NOT CONFIGURED")
        print("=" * 65)
        print("Please edit 'config.py' and replace:")
        print("  BOT_TOKEN = \"YOUR_BOT_TOKEN_HERE\"")
        print("with your actual bot token from @BotFather.")
        print("=" * 65 + "\n")
        sys.exit(1)

    # Initialize Bot & Dispatcher with high-throughput network session
    from aiogram.client.session.aiohttp import AiohttpSession
    from aiogram.client.telegram import TelegramAPIServer

    session = AiohttpSession(timeout=600.0)
    if TELEGRAM_API_SERVER:
        server = TelegramAPIServer.from_base(TELEGRAM_API_SERVER)
        session = AiohttpSession(api=server, timeout=600.0)
        logger.info(f"Using custom Telegram Bot API Server: {TELEGRAM_API_SERVER} (up to 2000 MB uploads)")

    bot = Bot(token=BOT_TOKEN, session=session)
    dp = Dispatcher(storage=SQLiteStorage(db))

    # Register Middlewares
    dp.message.outer_middleware(ThrottlingMiddleware())
    dp.callback_query.outer_middleware(ThrottlingMiddleware())
    dp.inline_query.outer_middleware(ThrottlingMiddleware())

    # Register Handlers
    root_router = setup_routers()
    dp.include_router(root_router)

    # Register Lifecycle Hooks
    dp.startup.register(on_startup)

    # Start Long Polling
    try:
        logger.info("Starting Telegram long polling...")
        # Drop pending updates to avoid processing stale backlog
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types()
        )
    except (KeyboardInterrupt, SystemExit):
        logger.info("Execution interrupted by user.")
    except Exception:
        logger.exception("Critical execution error")
        raise
    finally:
        await on_shutdown(bot)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        print("\nProcess terminated.")
