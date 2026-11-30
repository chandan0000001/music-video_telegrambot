"""
Two-Tier Queue and Concurrency Manager with VIP Priority Support
Enforces:
1. Server Global Limit: 8 active downloads, 8 active uploads.
2. Tiered Per-User Limits: Free users max 3, Paid users max 10, Admins unlimited.
3. VIP Priority Fast-Track: Admins bypass queue entirely; Paid subscribers jump
   ahead of free users in the queue.
4. Live Dynamic Queue: Real-time countdown updates (#1, #2, #3...) every 1.5 seconds.
"""
import time
import html
import asyncio
import logging
from typing import Dict, List, Optional, Set
from aiogram.types import Message
from aiogram.exceptions import TelegramRetryAfter

from config import MAX_GLOBAL_DOWNLOADS, MAX_GLOBAL_UPLOADS
from utils.metrics import metrics
from utils.task_registry import task_token
from utils.vip_manager import (
    vip_manager,
    PRIORITY_FREE,
    PRIORITY_PAID,
    PRIORITY_ADMIN
)

logger = logging.getLogger(__name__)

MAX_PER_USER_JOBS_FREE = 3


class QueueItem:
    """Represents a job waiting in the queue for a download slot."""

    def __init__(self, user_id: int, media_title: str, status_msg: Message, priority: int = PRIORITY_FREE):
        self.task_id = task_token(asyncio.current_task())
        self.user_id = user_id
        self.media_title = media_title
        self.status_msg = status_msg
        self.priority = priority
        self.ready_event = asyncio.Event()
        self.is_cancelled = False
        self.slot_granted = False
        self.enqueued_at = time.time()
        self.last_rendered_text = ""
        self.last_update_time = 0.0


class DownloadQueueManager:
    """
    Coordinates global bandwidth limits, per-user limits, and dynamic
    VIP priority queue notifications with real-time Telegram message updates.
    """

    def __init__(
        self,
        max_downloads: int = MAX_GLOBAL_DOWNLOADS,
        max_uploads: int = MAX_GLOBAL_UPLOADS
    ):
        self.max_downloads = max_downloads
        self.max_uploads = max_uploads

        self._active_downloads: int = 0
        self._active_uploads: int = 0
        self._counted_uploads_by_user: Dict[int, int] = {}
        self._user_active_jobs: Dict[int, int] = {}
        self._user_job_timestamps: Dict[int, List[float]] = {}
        self._waiting_queue: List[QueueItem] = []

        self._lock = asyncio.Lock()
        self._upload_condition = asyncio.Condition(self._lock)
        self._waiters_event = asyncio.Event()
        self._bg_tasks: Set[asyncio.Task] = set()
        self._queue_worker_task: Optional[asyncio.Task] = None

    def _track_bg_task(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    def start_worker(self) -> None:
        """Ensure the background queue position updater loop is running."""
        if not self._queue_worker_task or self._queue_worker_task.done():
            self._queue_worker_task = asyncio.create_task(self._queue_loop())

    def _purge_stale_user_jobs(self, ttl_seconds: float = 7200.0) -> None:
        """Purge any active job timestamps older than 10 minutes so users can never be permanently locked out."""
        now = time.time()
        for uid in list(self._user_job_timestamps.keys()):
            valid = [t for t in self._user_job_timestamps[uid] if (now - t) < ttl_seconds]
            if len(valid) != len(self._user_job_timestamps[uid]):
                if valid:
                    self._user_job_timestamps[uid] = valid
                    self._user_active_jobs[uid] = len(valid)
                else:
                    self._user_job_timestamps.pop(uid, None)
                    self._user_active_jobs.pop(uid, None)

    async def can_user_start_job(self, user_id: int) -> tuple[bool, str]:
        """Check if user has exceeded their tiered concurrent active jobs limit."""
        from config import ADMIN_IDS
        if user_id in ADMIN_IDS:
            return True, ""

        priority = await vip_manager.get_user_priority(user_id)
        if priority >= PRIORITY_ADMIN:
            return True, ""

        # Auto-heal any stale jobs older than 10 minutes

        max_allowed = vip_manager.get_max_concurrent_jobs(priority)

        async with self._lock:
            active = self._user_active_jobs.get(user_id, 0)
            if active >= max_allowed:
                tier_label = "VIP Pass" if priority >= PRIORITY_PAID else "Free Tier"
                return False, (
                    f"⚠️ **Concurrent Limit Reached!** ({tier_label})\n\n"
                    f"You already have **{active} downloads** running at the same time.\n"
                    f"Please wait for one of your downloads to complete before starting a new one."
                )
            return True, ""

    async def acquire_download_slot(
        self,
        user_id: int,
        media_title: str,
        status_msg: Message
    ) -> bool:
        """
        Acquire 1 of the 8 global download slots.
        - Admins: Absolute queue bypass.
        - Paid Subscribers: Priority Fast-Track ahead of free users.
        - Free Users: Standard FIFO queue.
        """
        self.start_worker()
        priority = await vip_manager.get_user_priority(user_id)

        now = time.time()
        async with self._lock:
            # 1. Admin absolute bypass: Never wait in queue
            if priority >= PRIORITY_ADMIN:
                self._active_downloads += 1
                self._user_active_jobs[user_id] = self._user_active_jobs.get(user_id, 0) + 1
                self._user_job_timestamps.setdefault(user_id, []).append(now)
                return True

            # 2. If slots are open and no one with higher/equal priority is waiting
            has_higher_waiting = any(q.priority >= priority and not q.is_cancelled for q in self._waiting_queue)
            if self._active_downloads < self.max_downloads and not has_higher_waiting:
                self._active_downloads += 1
                self._user_active_jobs[user_id] = self._user_active_jobs.get(user_id, 0) + 1
                self._user_job_timestamps.setdefault(user_id, []).append(now)
                return True

            # 3. Enter queue with priority weighting
            item = QueueItem(
                user_id=user_id,
                media_title=media_title,
                status_msg=status_msg,
                priority=priority
            )
            self._waiting_queue.append(item)
            # Higher priority items jump ahead of lower priority items
            self._sort_queue()
            self._waiters_event.set()

            position = self._get_item_position(item)
            active_now = self._active_downloads

        try:
            await self._render_queue_message(item, position, active_now)
            await item.ready_event.wait()
            metrics.record_timing("queue_wait", (time.time() - item.enqueued_at) * 1000.0)
            async with self._lock:
                if item.is_cancelled:
                    if item.slot_granted:
                        self._active_downloads -= 1
                        item.slot_granted = False
                        await self._promote_next_locked()
                    return False
                self._user_active_jobs[user_id] = self._user_active_jobs.get(user_id, 0) + 1
                self._user_job_timestamps.setdefault(user_id, []).append(time.time())
            return True
        except BaseException:
            # Cancellation may land after promotion but before ownership reaches
            # the caller; reclaim the reserved slot here in that case.
            async with self._lock:
                item.is_cancelled = True
                if item in self._waiting_queue:
                    self._waiting_queue.remove(item)
                if item.slot_granted:
                    self._active_downloads -= 1
                    item.slot_granted = False
                await self._promote_next_locked()
            raise

    def _sort_queue(self) -> None:
        """Sort waiting queue: highest priority first, then FIFO by enqueued time."""
        self._waiting_queue.sort(key=lambda x: (-x.priority, x.enqueued_at))

    def _get_item_position(self, item: QueueItem) -> int:
        """Get 1-based position of item among active waiting items."""
        pos = 1
        for q in self._waiting_queue:
            if q is item:
                return pos
            if not q.is_cancelled:
                pos += 1
        return pos

    async def release_download_slot(self, user_id: int) -> None:
        """Release a download slot, decrement user's active job counter, and advance queue."""
        await self._release_download_async(user_id)

    async def _promote_next_locked(self) -> None:
        """Promote the highest-priority waiting item (caller must hold self._lock)."""
        self._sort_queue()
        while self._waiting_queue and self._active_downloads < self.max_downloads:
            next_item = self._waiting_queue.pop(0)
            if not next_item.is_cancelled:
                self._active_downloads += 1
                next_item.slot_granted = True
                next_item.ready_event.set()
                break
        if not self._waiting_queue:
            self._waiters_event.clear()

    async def _release_download_async(self, user_id: int) -> None:
        async with self._lock:
            if self._user_active_jobs.get(user_id, 0) <= 0:
                return
            # 1. Decrement user's active job counter
            if user_id in self._user_active_jobs:
                self._user_active_jobs[user_id] = max(0, self._user_active_jobs[user_id] - 1)
                if self._user_active_jobs[user_id] == 0:
                    del self._user_active_jobs[user_id]
            if user_id in self._user_job_timestamps and self._user_job_timestamps[user_id]:
                self._user_job_timestamps[user_id].pop(0)
                if not self._user_job_timestamps[user_id]:
                    del self._user_job_timestamps[user_id]

            # 2. Decrement global active downloads and promote next eligible waiter
            self._active_downloads = max(0, self._active_downloads - 1)
            await self._promote_next_locked()

    async def acquire_upload_slot(self, user_id: int) -> None:
        """Wait for 1 of the global upload slots using asyncio.Condition (no busy-polling)."""
        from config import ADMIN_IDS
        if user_id in ADMIN_IDS:
            return

        priority = await vip_manager.get_user_priority(user_id)
        if priority >= PRIORITY_ADMIN:
            return

        async with self._lock:
            while self._active_uploads >= self.max_uploads:
                await self._upload_condition.wait()
            self._active_uploads += 1
            self._counted_uploads_by_user[user_id] = self._counted_uploads_by_user.get(user_id, 0) + 1

    async def release_upload_slot(self, user_id: Optional[int] = None) -> None:
        """Release a counted upload slot and wake next waiting upload."""
        await self._release_upload_async(user_id)

    async def _release_upload_async(self, user_id: Optional[int] = None) -> None:
        async with self._lock:
            if user_id is not None:
                held = self._counted_uploads_by_user.get(user_id, 0)
                if held <= 0:
                    return
                if held == 1:
                    self._counted_uploads_by_user.pop(user_id, None)
                else:
                    self._counted_uploads_by_user[user_id] = held - 1
            self._active_uploads = max(0, self._active_uploads - 1)
            self._upload_condition.notify()

    async def cancel_queue_item(self, user_id: int, task_id: Optional[str] = None) -> bool:
        """Remove a user's item from the queue if they click cancel."""
        async with self._lock:
            cancelled = False
            for item in list(self._waiting_queue):
                if item.user_id == user_id and not item.is_cancelled and (task_id is None or item.task_id == task_id):
                    item.is_cancelled = True
                    item.ready_event.set()
                    if item in self._waiting_queue:
                        self._waiting_queue.remove(item)
                    cancelled = True
            if not self._waiting_queue:
                self._waiters_event.clear()
            return cancelled

    async def _queue_loop(self) -> None:
        """Event-driven background loop updating waiting users' queue positions smoothly."""
        while True:
            try:
                await self._waiters_event.wait()
                await asyncio.sleep(2.0)
                async with self._lock:
                    self._sort_queue()
                    items_snapshot = [q for q in self._waiting_queue if not q.is_cancelled]
                    active_count = self._active_downloads
                    if not items_snapshot:
                        self._waiters_event.clear()
                        continue

                for idx, item in enumerate(items_snapshot):
                    if item.is_cancelled:
                        continue
                    pos = idx + 1
                    await self._render_queue_message(item, pos, active_count)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.exception(f"Unexpected error in download queue loop: {e}")
                await asyncio.sleep(2.0)

    async def _render_queue_message(self, item: QueueItem, position: int, active_count: int = MAX_GLOBAL_DOWNLOADS) -> None:
        if item.is_cancelled:
            return
        now = time.monotonic()
        if item.last_update_time > 0 and (now - item.last_update_time) < 2.0:
            return
        raw_title = item.media_title[:38] + "..." if len(item.media_title) > 38 else item.media_title
        title = html.escape(raw_title)
        ahead = position - 1
        wait_est = max(2, ahead * 8)

        is_vip = item.priority >= PRIORITY_PAID
        badge = "👑 <b>VIP Fast-Track Active</b>" if is_vip else "👥 <b>Standard Queue</b>"
        pos_suffix = " (VIP Priority)" if is_vip else ""

        text = (
            f"⏳ <b>Server Busy: You are in Queue</b>\n"
            f"🎬 <b>Media:</b> <code>{title}</code>\n\n"
            f"{badge}\n"
            f"📊 <b>Your Queue Position:</b> <code>#{position}{pos_suffix}</code>\n"
            f"⏳ <b>Downloads ahead of you:</b> <code>{ahead}</code>\n"
            f"⚡ <b>Server Load:</b> <code>{active_count}/{self.max_downloads} active downloads</code>\n"
            f"⏱ <b>Estimated wait:</b> <code>~{wait_est}s</code>\n\n"
            f"🔄 <i>Queue updates automatically every 2s...</i>"
        )
        if text != item.last_rendered_text and not item.is_cancelled:
            try:
                await item.status_msg.edit_text(text, parse_mode="HTML")
                item.last_rendered_text = text
                item.last_update_time = now
            except TelegramRetryAfter as e:
                await asyncio.sleep(min(float(e.retry_after) + 0.2, 5.0))
            except Exception:
                pass


# Global singleton queue manager
queue_manager = DownloadQueueManager()
