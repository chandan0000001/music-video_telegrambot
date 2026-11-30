import asyncio
from unittest.mock import AsyncMock, patch
import pytest
from utils.queue_manager import DownloadQueueManager


@pytest.mark.asyncio
async def test_cancel_after_promotion_reclaims_slot():
    queue = DownloadQueueManager(max_downloads=1)
    entered = asyncio.Event()
    async def render(*args):
        entered.set()
        await asyncio.Event().wait()
    with patch('utils.queue_manager.vip_manager.get_user_priority', AsyncMock(return_value=0)), \
         patch.object(queue, 'start_worker'), patch.object(queue, '_render_queue_message', render):
        assert await queue.acquire_download_slot(101, 'first', AsyncMock())
        waiter = asyncio.create_task(queue.acquire_download_slot(102, 'second', AsyncMock()))
        await entered.wait()
        await queue.release_download_slot(101)
        assert queue._active_downloads == 1
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert queue._active_downloads == 0
        assert not queue._waiting_queue
        assert not queue._user_active_jobs


@pytest.mark.asyncio
async def test_double_release_does_not_release_sibling():
    queue = DownloadQueueManager(max_downloads=2)
    with patch('utils.queue_manager.vip_manager.get_user_priority', AsyncMock(return_value=0)), patch.object(queue, 'start_worker'):
        await queue.acquire_download_slot(101, 'first', AsyncMock())
        await queue.acquire_download_slot(102, 'second', AsyncMock())
        await queue.release_download_slot(101)
        await queue.release_download_slot(101)
        assert queue._active_downloads == 1
        await queue.release_download_slot(102)
        assert queue._active_downloads == 0


@pytest.mark.asyncio
async def test_cancel_targets_only_selected_task():
    from utils.task_registry import TaskRegistry
    registry = TaskRegistry()
    first = asyncio.create_task(asyncio.Event().wait())
    second = asyncio.create_task(asyncio.Event().wait())
    registry.register(101, first)
    registry.register(101, second)
    try:
        assert registry.cancel(101, task_id=id(first))
        await asyncio.gather(first, return_exceptions=True)
        assert not second.done()
        registry.unregister(101)  # an unrelated caller cannot remove a live sibling
        assert registry.is_active(101)
    finally:
        second.cancel()
        await asyncio.gather(second, return_exceptions=True)
