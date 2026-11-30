import asyncio
from unittest.mock import AsyncMock, patch
import pytest
from database import Database
from services.payment_service import PaymentService


@pytest.mark.asyncio
async def test_first_use_foreign_keys(tmp_path):
    db = Database(tmp_path / 'db.sqlite')
    await db.init_db()
    assert await db.record_search(101, 'song')
    assert await db.record_download(102, 'title', 'youtube', 'audio', '192', 'mp3')
    assert await db.create_order(103, 'single', 19)


@pytest.mark.asyncio
async def test_coupon_race_and_preserve_tier_usage(tmp_path):
    db = Database(tmp_path / 'db.sqlite')
    await db.init_db()
    await db.activate_subscription(101, 'max')
    assert await db.use_subscription_video_quota(101)
    await db.create_coupon('ONCE', days=7, max_uses=1)
    results = await asyncio.gather(db.redeem_coupon(101, 'ONCE'), db.redeem_coupon(102, 'ONCE'))
    assert sum(r[0] for r in results) == 1
    await db.activate_subscription(101, 'go', 7)
    async with db._get_connection() as conn:
        row = await (await conn.execute('SELECT * FROM user_subscriptions WHERE telegram_id=101')).fetchone()
        assert row['plan_tier'] == 'max'
        assert row['today_video_used'] == 1


@pytest.mark.asyncio
async def test_failed_coupon_activation_rolls_back(tmp_path):
    db = Database(tmp_path / 'db.sqlite')
    await db.init_db()
    await db.create_coupon('RETRY')
    with patch.object(db, '_activate_subscription_locked', AsyncMock(side_effect=RuntimeError('failure'))):
        with pytest.raises(RuntimeError):
            await db.redeem_coupon(101, 'RETRY')
    assert (await db.redeem_coupon(101, 'RETRY'))[0]


@pytest.mark.asyncio
async def test_concurrent_referrals_grant_one_milestone(tmp_path):
    db = Database(tmp_path / 'db.sqlite')
    await db.init_db()
    await db.add_or_update_user(101, None, None)
    results = await asyncio.gather(*(db.record_referral(101, uid) for uid in range(201, 205)))
    assert sum(r[2] for r in results) == 1
    async with db._get_connection() as conn:
        row = await (await conn.execute('SELECT COUNT(*) FROM referral_rewards')).fetchone()
        assert row[0] == 1


@pytest.mark.asyncio
async def test_late_manual_approval_is_explicit_and_pending_only(tmp_path):
    db = Database(tmp_path / 'db.sqlite')
    await db.init_db()
    order = await db.create_order(101, 'single', 19)
    async with db._get_connection() as conn:
        await conn.execute("UPDATE orders SET expires_at='2000-01-01' WHERE order_id=?", (order,))
        await conn.commit()
    assert await db.mark_order_paid(order, '123456789012', allow_late_pending=True)
    rejected = await db.create_order(102, 'single', 19)
    await db.mark_order_expired(rejected)
    assert not await db.mark_order_paid(rejected, '123456789013', allow_late_pending=True)


@pytest.mark.asyncio
async def test_background_checks_do_not_consume_attempts_or_fraud_points():
    order = {'telegram_id': 101, 'status': 'pending', 'amount_inr': 19}
    with patch('services.payment_service.db') as db, patch('services.payment_service.payment_abuse_guard') as guard, \
         patch('services.payment_service.gmail_service.verify_utr_payment', AsyncMock(return_value=(False, 'not received yet'))):
        db.get_order = AsyncMock(return_value=order)
        db.is_order_expired.return_value = False
        db.increment_order_attempts = AsyncMock(return_value=1)
        db.is_utr_already_used = AsyncMock(return_value=False)
        db.record_order_utr = AsyncMock()
        guard.check_payment_allowed = AsyncMock(return_value=(False, ''))
        guard.record_failed_attempt = AsyncMock()
        for i in range(5):
            await PaymentService().verify_order_utr('order', '123456789012', user_submission=i == 0)
        assert db.increment_order_attempts.await_count == 1
        guard.record_failed_attempt.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('tier,days', [('unknown', 7), ('go', 0), ('go', 9999999999)])
async def test_invalid_subscription_inputs(tmp_path, tier, days):
    db = Database(tmp_path / 'db.sqlite')
    await db.init_db()
    with pytest.raises(ValueError):
        await db.activate_subscription(101, tier, days)


@pytest.mark.asyncio
async def test_subscription_payment_grant_failure_does_not_mark_paid(tmp_path):
    db = Database(tmp_path / 'db.sqlite')
    await db.init_db()
    order = await db.create_order(101, 'sub_go', 9)
    with patch.object(db, '_activate_subscription_locked', AsyncMock(side_effect=RuntimeError('failure'))):
        ok, _, _ = await db.atomic_claim_and_mark_paid(order, '123456789012')
        assert not ok
    assert (await db.get_order(order))['status'] == 'pending'


@pytest.mark.asyncio
async def test_previous_day_job_cannot_refund_new_day_usage(tmp_path):
    db = Database(tmp_path / 'db.sqlite')
    await db.init_db()
    await db.activate_subscription(101, 'go')
    await db.use_subscription_video_quota(101)
    assert not await db.refund_subscription_video_quota(101, quota_date='2000-01-01')
    assert (await db.get_user_subscription(101))['today_used'] == 1
