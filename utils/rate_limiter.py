"""
Rate Limiter and Concurrency Control
Implements per-user request throttling and concurrency limits for media processing.
"""
import time
import logging
import asyncio
from collections import defaultdict, deque
from typing import Callable, Dict, Any, Awaitable, Optional

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, Message, CallbackQuery, InlineQuery

from config import (
    RATE_LIMIT_REQUESTS,
    RATE_LIMIT_WINDOW,
    MAX_CONCURRENT_DOWNLOADS,
    ADMIN_IDS
)

logger = logging.getLogger(__name__)


class UserRateLimiter:
    """Sliding-window per-user rate limiter with zero cross-user lock contention."""

    def __init__(
        self,
        max_requests: int = RATE_LIMIT_REQUESTS,
        window_seconds: int = RATE_LIMIT_WINDOW,
        max_tracked_users: int = 10000,
    ):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_tracked_users = max(100, int(max_tracked_users))
        self._user_requests: Dict[int, deque] = defaultdict(deque)
        self._user_locks: Dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._calls_since_prune: int = 0

    def prune_stale(self, now: Optional[float] = None) -> int:
        """Evict expired per-user windows and idle locks so memory stays bounded."""
        cur = now if now is not None else time.time()
        removed = 0
        for uid in list(self._user_requests.keys()):
            lock = self._user_locks.get(uid)
            if lock is not None and lock.locked():
                continue
            timestamps = self._user_requests.get(uid)
            if timestamps is not None:
                while timestamps and (cur - timestamps[0]) > self.window_seconds:
                    timestamps.popleft()
            if not timestamps:
                self._user_requests.pop(uid, None)
                self._user_locks.pop(uid, None)
                removed += 1

        for uid in list(self._user_locks.keys()):
            if uid not in self._user_requests and not self._user_locks[uid].locked():
                self._user_locks.pop(uid, None)

        if len(self._user_requests) > self.max_tracked_users:
            overflow = len(self._user_requests) - self.max_tracked_users
            oldest = sorted(
                (uid for uid in self._user_requests if not self._user_locks[uid].locked()),
                key=lambda uid: self._user_requests[uid][-1] if self._user_requests[uid] else 0.0,
            )
            for uid in oldest[:overflow]:
                self._user_requests.pop(uid, None)
                self._user_locks.pop(uid, None)
                removed += 1
        return removed

    async def is_rate_limited(self, user_id: int) -> tuple[bool, float]:
        """
        Check if user exceeded request threshold.
        Returns (is_limited, retry_after_seconds).
        Admins and VIP users receive elevated/unrestricted limits.
        """
        # Admin bypass: 100% unrestricted
        if user_id in ADMIN_IDS:
            return False, 0.0

        from utils.vip_manager import vip_manager
        is_vip = await vip_manager.is_vip(user_id)
        effective_max = 25 if is_vip else self.max_requests

        now = time.time()
        self._calls_since_prune += 1
        if self._calls_since_prune >= 500 or len(self._user_requests) > self.max_tracked_users:
            self._calls_since_prune = 0
            self.prune_stale(now)

        # PERF-4: Sharded per-user lock eliminates global bottleneck
        async with self._user_locks[user_id]:
            timestamps = self._user_requests[user_id]

            # Evict timestamps outside current window
            while timestamps and (now - timestamps[0]) > self.window_seconds:
                timestamps.popleft()

            if len(timestamps) >= effective_max:
                earliest = timestamps[0]
                retry_after = round(self.window_seconds - (now - earliest), 1)
                return True, max(0.5, retry_after)

            timestamps.append(now)
            return False, 0.0


class ConcurrencyManager:
    """Manages system-wide concurrent media processing operations."""

    def __init__(self, max_concurrent: int = MAX_CONCURRENT_DOWNLOADS):
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self.max_concurrent = max_concurrent
        self._current_jobs = 0
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        await self._semaphore.acquire()
        async with self._lock:
            self._current_jobs += 1

    def release(self) -> None:
        self._semaphore.release()
        # Decrement non-async safely
        if self._current_jobs > 0:
            self._current_jobs -= 1

    @property
    def active_jobs_count(self) -> int:
        return self._current_jobs


class LinkSpamGuard:
    """
    Enforces a strict 6-second cooldown between links and download triggers.
    Warns users on fast repeat links, and temporarily bans if violated repeatedly.
    """

    def __init__(self, cooldown_seconds: float = 6.0, max_tracked_users: int = 10000):
        self.cooldown_seconds = cooldown_seconds
        self.max_tracked_users = max(100, int(max_tracked_users))
        self._last_link_time: Dict[int, float] = {}
        self._spam_violations: Dict[int, list[float]] = defaultdict(list)
        self._temp_bans: Dict[int, float] = {}
        self._user_locks: Dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._calls_since_prune: int = 0

    def prune_stale(self, now: Optional[float] = None, max_idle_seconds: float = 3600.0) -> int:
        """Evict expired link cooldowns, bans, violations, and idle locks."""
        cur = now if now is not None else time.time()
        removed = 0
        for uid in list(self._temp_bans.keys()):
            if cur >= self._temp_bans[uid]:
                self._temp_bans.pop(uid, None)
                removed += 1
        for uid in list(self._spam_violations.keys()):
            valid = [v for v in self._spam_violations[uid] if (cur - v) < 30.0]
            if valid:
                self._spam_violations[uid] = valid
            else:
                self._spam_violations.pop(uid, None)
        for uid in list(self._last_link_time.keys()):
            lock = self._user_locks.get(uid)
            if lock is not None and lock.locked():
                continue
            if uid not in self._temp_bans and (cur - self._last_link_time[uid]) > max_idle_seconds:
                self._last_link_time.pop(uid, None)
                removed += 1
        active_uids = set(self._last_link_time) | set(self._spam_violations) | set(self._temp_bans)
        for uid in list(self._user_locks.keys()):
            if uid not in active_uids and not self._user_locks[uid].locked():
                self._user_locks.pop(uid, None)
        if len(self._last_link_time) > self.max_tracked_users:
            overflow = len(self._last_link_time) - self.max_tracked_users
            oldest = sorted(
                (uid for uid in self._last_link_time if not self._user_locks[uid].locked()),
                key=lambda uid: self._last_link_time[uid],
            )
            for uid in oldest[:overflow]:
                self._last_link_time.pop(uid, None)
                self._spam_violations.pop(uid, None)
                self._user_locks.pop(uid, None)
                removed += 1
        return removed

    async def check_link_spam(self, user_id: int) -> tuple[bool, str]:
        """
        Check if user is spamming links.
        Returns (is_blocked, message_to_user).
        Admins and VIP users are completely exempt.
        """
        if user_id in ADMIN_IDS:
            return False, ""

        from utils.vip_manager import vip_manager
        if await vip_manager.is_vip(user_id):
            return False, ""

        now = time.time()
        self._calls_since_prune += 1
        if self._calls_since_prune >= 500 or len(self._last_link_time) > self.max_tracked_users:
            self._calls_since_prune = 0
            self.prune_stale(now)

        # PERF-4: Sharded per-user lock
        async with self._user_locks[user_id]:
            # Check if user is currently under a temporary spam ban
            ban_until = self._temp_bans.get(user_id, 0.0)
            if now < ban_until:
                mins_left = int((ban_until - now) // 60) + 1
                return True, (
                    f"🚫 **Access Temporarily Restricted**\n\n"
                    f"You were restricted for repeated link spamming.\n"
                    f"Please try again in **{mins_left} minute(s)**."
                )

            # Check cooldown against last link
            last_time = self._last_link_time.get(user_id, 0.0)
            elapsed = now - last_time

            if elapsed < self.cooldown_seconds:
                remaining = int(self.cooldown_seconds - elapsed) + 1
                violations = self._spam_violations[user_id]
                # Keep violations from the last 30 seconds
                violations = [v for v in violations if (now - v) < 30.0]
                violations.append(now)
                self._spam_violations[user_id] = violations

                # If 3 or more violations within 30 seconds, trigger 10-minute temp ban
                if len(violations) >= 3:
                    self._temp_bans[user_id] = now + 600.0  # 10 minutes
                    self._spam_violations[user_id] = []
                    return True, (
                        "🚫 **Temporary Ban Activated (10 Minutes)**\n\n"
                        "You sent too many links too quickly despite warnings.\n"
                        "Your access has been temporarily paused for 10 minutes."
                    )

                return True, (
                    f"🏃💨 **Ladle, don't spam here! Saans toh lele, bullet train chala raha hai kya? 😂**\n\n"
                    f"⏳ Bot par thoda reham khao, **{remaining} second** ruko phir agla link bhejo!"
                )

            # Update last link time
            self._last_link_time[user_id] = now
            return False, ""


class PaymentAbuseGuard:
    """
    Cross-order anti-fraud and anti-spam guard for UPI QR generation and UTR submissions.
    Tracks weighted invalid/duplicate/rejected payment attempts and limits admin alert floods.
    """

    def __init__(
        self,
        max_points: int = 6,
        window_seconds: float = 900.0,
        ban_seconds: float = 1800.0,
        alert_cooldown: float = 120.0,
        persist: bool = True,
        db_backend: Optional[Any] = None,
    ):
        self.max_points = max_points
        self.window_seconds = window_seconds
        self.ban_seconds = ban_seconds
        self.alert_cooldown = alert_cooldown
        self.persist = persist
        self._db_backend = db_backend
        self._events: Dict[int, deque] = defaultdict(deque)
        self._payment_bans: Dict[int, float] = {}
        self._last_admin_alert: Dict[int, float] = {}
        self._user_locks: Dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    def _get_db(self) -> Optional[Any]:
        if not self.persist:
            return None
        if self._db_backend is not None:
            return self._db_backend
        from database import db
        return db

    async def check_payment_allowed(self, user_id: int) -> tuple[bool, str]:
        """Return (is_blocked, user_message) when user is under a payment cooldown."""
        if user_id <= 0 or user_id in ADMIN_IDS:
            return False, ""

        now = time.time()
        async with self._user_locks[user_id]:
            ban_until = self._payment_bans.get(user_id, 0.0)
            if ban_until <= now:
                self._payment_bans.pop(user_id, None)
                backend = self._get_db()
                if backend is not None:
                    try:
                        db_ban = await backend.get_payment_ban(user_id)
                        if db_ban > now:
                            self._payment_bans[user_id] = db_ban
                            ban_until = db_ban
                    except Exception as e:
                        logger.debug(f"Could not read persisted payment ban for {user_id}: {e}")

            if now < ban_until:
                mins_left = int((ban_until - now) // 60) + 1
                return True, (
                    "🚫 **Payment Verification Restricted**\n\n"
                    "Too many invalid, duplicate, or unverified payment attempts.\n"
                    f"Please try again in **{mins_left} minute(s)** or contact @coder_chandan."
                )
            return False, ""

    async def record_failed_attempt(self, user_id: int, weight: int = 1) -> bool:
        """Record weighted suspicious payment activity; return True if temporary ban triggers."""
        if user_id <= 0 or user_id in ADMIN_IDS:
            return False

        now = time.time()
        async with self._user_locks[user_id]:
            events = self._events[user_id]
            while events and (now - events[0][0]) > self.window_seconds:
                events.popleft()
            events.append((now, max(1, int(weight))))

            if sum(w for _, w in events) >= self.max_points:
                ban_until = now + self.ban_seconds
                self._payment_bans[user_id] = ban_until
                events.clear()
                backend = self._get_db()
                if backend is not None:
                    try:
                        await backend.set_payment_ban(user_id, ban_until)
                    except Exception as e:
                        logger.debug(f"Could not persist payment ban for {user_id}: {e}")
                return True
            return False

    async def should_send_admin_alert(self, user_id: int) -> bool:
        """Throttle repeated unverified-payment alerts per user to prevent admin chat spam."""
        if user_id <= 0:
            return True

        now = time.time()
        async with self._user_locks[user_id]:
            last_sent = self._last_admin_alert.get(user_id, 0.0)
            if (now - last_sent) < self.alert_cooldown:
                return False
            self._last_admin_alert[user_id] = now
            return True

    async def clear_user(self, user_id: int) -> None:
        """Reset recorded failure points and cooldowns after a verified payment."""
        if user_id <= 0:
            return
        async with self._user_locks[user_id]:
            self._events.pop(user_id, None)
            self._payment_bans.pop(user_id, None)
            self._last_admin_alert.pop(user_id, None)
            backend = self._get_db()
            if backend is not None:
                try:
                    await backend.clear_payment_ban(user_id)
                except Exception as e:
                    logger.debug(f"Could not clear persisted payment ban for {user_id}: {e}")

    def prune_stale(self, now: Optional[float] = None) -> int:
        """Evict expired payment abuse windows, cooldowns, alert timestamps, and idle locks."""
        cur = now if now is not None else time.time()
        removed = 0
        for uid in list(self._payment_bans.keys()):
            if cur >= self._payment_bans[uid]:
                self._payment_bans.pop(uid, None)
                removed += 1
        for uid in list(self._last_admin_alert.keys()):
            if (cur - self._last_admin_alert[uid]) > self.alert_cooldown:
                self._last_admin_alert.pop(uid, None)
                removed += 1
        for uid in list(self._events.keys()):
            events = self._events[uid]
            while events and (cur - events[0][0]) > self.window_seconds:
                events.popleft()
            if not events:
                self._events.pop(uid, None)
                removed += 1
        active_uids = set(self._events) | set(self._payment_bans) | set(self._last_admin_alert)
        for uid in list(self._user_locks.keys()):
            if uid not in active_uids and not self._user_locks[uid].locked():
                self._user_locks.pop(uid, None)
        return removed


# Global singletons
rate_limiter = UserRateLimiter()
inline_rate_limiter = UserRateLimiter(max_requests=15, window_seconds=60)
concurrency_manager = ConcurrencyManager()
link_spam_guard = LinkSpamGuard()
payment_abuse_guard = PaymentAbuseGuard()


def prune_rate_limiter_caches() -> int:
    """Run stale entry eviction across all in-memory rate-limiting singletons."""
    now = time.time()
    return (
        rate_limiter.prune_stale(now)
        + inline_rate_limiter.prune_stale(now)
        + link_spam_guard.prune_stale(now)
        + payment_abuse_guard.prune_stale(now)
    )


class ThrottlingMiddleware(BaseMiddleware):
    """Aiogram middleware for per-user rate limiting."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any]
    ) -> Any:
        user_id: Optional[int] = None
        target_message: Optional[Message] = None

        if isinstance(event, Message):
            user_id = event.from_user.id if event.from_user else None
            target_message = event
        elif isinstance(event, CallbackQuery):
            user_id = event.from_user.id if event.from_user else None
            target_message = event.message if isinstance(event.message, Message) else None
        elif isinstance(event, InlineQuery):
            user_id = event.from_user.id if event.from_user else None

        if user_id is None and isinstance(event, (Message, CallbackQuery, InlineQuery)):
            return None

        if user_id:
            from database import db
            if await db.is_user_blocked(user_id):
                if isinstance(event, CallbackQuery):
                    await event.answer("Your access is restricted.", show_alert=True)
                elif isinstance(event, InlineQuery):
                    await event.answer([], cache_time=5, is_personal=True)
                elif target_message:
                    await target_message.answer("Your access is restricted.")
                return None

            # Administrators have zero rate limits
            if user_id in ADMIN_IDS:
                return await handler(event, data)

            if isinstance(event, InlineQuery):
                # Short (<2 char) prompts return static cards without triggering yt-dlp
                if len((event.query or "").strip()) >= 2:
                    is_limited, _ = await inline_rate_limiter.is_rate_limited(user_id)
                    if is_limited:
                        await event.answer([], cache_time=1, is_personal=True)
                        return None
                return await handler(event, data)

            is_limited, retry_after = await rate_limiter.is_rate_limited(user_id)
            if is_limited:
                if isinstance(event, CallbackQuery):
                    await event.answer(
                        f"⏳ Please slow down! Wait {retry_after}s.",
                        show_alert=True
                    )
                elif target_message:
                    await target_message.answer(
                        f"⏳ **Rate limit reached!** Please wait `{retry_after}` seconds before trying again."
                    )
                return None

        return await handler(event, data)
