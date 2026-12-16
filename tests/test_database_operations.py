import asyncio
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import operations
from app.database.models import AccessPeriod, Base, Conversation, Message, Payment, User


NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def run(coro):
    return asyncio.run(coro)


async def make_database(path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def test_payment_is_recorded_and_duplicate_is_ignored(tmp_path, monkeypatch):
    monkeypatch.setattr(operations, "get_utc_now", lambda: NOW)

    async def scenario():
        engine, sessions = await make_database(tmp_path / "payments.db")
        try:
            async with sessions() as session, session.begin():
                user = await operations.get_or_create_user(session, 10001, "tester")
                first = await operations.register_successful_payment(
                    session, user.id, "charge-1", "payload-1", 100, "XTR", 30
                )
                duplicate = await operations.register_successful_payment(
                    session, user.id, "charge-1", "payload-1", 100, "XTR", 30
                )
                assert first is True
                assert duplicate is False

            async with sessions() as session:
                payments = (await session.execute(select(Payment))).scalars().all()
                periods = (await session.execute(select(AccessPeriod))).scalars().all()
                assert len(payments) == 1
                assert len(periods) == 1
                assert periods[0].kind == "paid"
        finally:
            await engine.dispose()

    run(scenario())


def test_gift_days_can_be_revoked_without_removing_paid_days(tmp_path, monkeypatch):
    monkeypatch.setattr(operations, "get_utc_now", lambda: NOW)

    async def scenario():
        engine, sessions = await make_database(tmp_path / "gifts.db")
        try:
            async with sessions() as session, session.begin():
                user = await operations.get_or_create_user(session, 10002, None)
                await operations.register_successful_payment(
                    session, user.id, "charge-2", "payload-2", 100, "XTR", 30
                )
                await operations.grant_gift_days(
                    session, user.id, 999, 5, "test gift"
                )
                removed = await operations.revoke_gift_days(
                    session, user.id, 999, 5, "test revoke"
                )
                assert removed == 5

            async with sessions() as session:
                periods = (await session.execute(
                    select(AccessPeriod).order_by(AccessPeriod.id)
                )).scalars().all()
                assert len(periods) == 2
                assert periods[0].kind == "paid"
                assert periods[0].ends_at.replace(tzinfo=timezone.utc) == NOW.replace(tzinfo=timezone.utc).replace(day=31)
                assert periods[1].kind == "gift"
                assert periods[1].starts_at == periods[1].ends_at
        finally:
            await engine.dispose()

    run(scenario())


def test_refund_removes_only_the_refunded_payment_period(tmp_path, monkeypatch):
    monkeypatch.setattr(operations, "get_utc_now", lambda: NOW)

    async def scenario():
        engine, sessions = await make_database(tmp_path / "refund.db")
        try:
            async with sessions() as session, session.begin():
                user = await operations.get_or_create_user(session, 10003, None)
                await operations.register_successful_payment(
                    session, user.id, "charge-3", "payload-3", 100, "XTR", 30
                )
                await operations.register_successful_payment(
                    session, user.id, "charge-4", "payload-4", 100, "XTR", 30
                )
                changed = await operations.register_refunded_payment(
                    session, "charge-3"
                )
                assert changed is True
                repeated = await operations.register_refunded_payment(
                    session, "charge-3"
                )
                assert repeated is False

            async with sessions() as session:
                payments = (await session.execute(
                    select(Payment).order_by(Payment.id)
                )).scalars().all()
                periods = (await session.execute(
                    select(AccessPeriod).order_by(AccessPeriod.id)
                )).scalars().all()
                assert payments[0].is_refunded is True
                assert payments[1].is_refunded is False
                assert periods[0].starts_at == periods[0].ends_at
                assert periods[1].ends_at > periods[1].starts_at
        finally:
            await engine.dispose()

    run(scenario())


def test_conversation_history_returns_latest_twenty_in_order(tmp_path):
    async def scenario():
        engine, sessions = await make_database(tmp_path / "history.db")
        try:
            async with sessions() as session, session.begin():
                user = await operations.get_or_create_user(session, 10004, None)
                conversation = await operations.get_or_create_conversation(
                    session, user.id
                )
                for number in range(25):
                    await operations.save_message(
                        session, conversation.id, "user", f"message-{number}"
                    )
                history = await operations.get_conversation_history(
                    session, conversation.id
                )
                assert len(history) == 20
                assert history[0]["content"] == "message-5"
                assert history[-1]["content"] == "message-24"
        finally:
            await engine.dispose()

    run(scenario())
