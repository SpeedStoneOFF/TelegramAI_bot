import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy import select, text
from app import access_queue
from app.database.models import AccessPeriod, Base, Payment, Subscription


# Путь к файлу базы данных
BASE_DIR = Path(__file__).resolve().parents[2]
DATABASE_PATH = BASE_DIR / "bot_database.db"

DATABASE_URL = f"sqlite+aiosqlite:///{DATABASE_PATH}"


# Создаём подключение к SQLite
engine = create_async_engine(
    DATABASE_URL,
    echo=False,
)


# Фабрика асинхронных сессий
async_session = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


# Создание таблиц базы данных
async def create_db():
    backup_before_migration()

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

        # Добавляем фактическую стоимость ProxyAPI для существующих баз.
        # NULL означает, что сумма не была получена (в том числе для старых записей).
        ai_usage_result = await connection.execute(
            text("PRAGMA table_info(ai_usage)")
        )
        ai_usage_columns = {row[1] for row in ai_usage_result.fetchall()}
        if "actual_cost_rub" not in ai_usage_columns:
            await connection.execute(
                text("ALTER TABLE ai_usage ADD COLUMN actual_cost_rub FLOAT")
            )

        result = await connection.execute(
            text("PRAGMA table_info(payments)")
        )
        columns = {
            row[1] for row in result.fetchall()
        }

        if "is_refunded" not in columns:
            await connection.execute(
                text(
                    "ALTER TABLE payments "
                    "ADD COLUMN is_refunded BOOLEAN NOT NULL DEFAULT 0"
                )
            )

        if "refunded_at" not in columns:
            await connection.execute(
                text(
                    "ALTER TABLE payments "
                    "ADD COLUMN refunded_at DATETIME"
                )
            )

        if "refund_status" not in columns:
            await connection.execute(
                text(
                    "ALTER TABLE payments "
                    "ADD COLUMN refund_status VARCHAR(20) NOT NULL DEFAULT 'none'"
                )
            )

        if "refund_notification_sent" not in columns:
            # Старые возвраты уже обрабатывались прежним кодом; не отправляем
            # пользователям повторные уведомления задним числом.
            await connection.execute(
                text(
                    "ALTER TABLE payments "
                    "ADD COLUMN refund_notification_sent BOOLEAN NOT NULL DEFAULT 1"
                )
            )

        if "period_start" not in columns:
            await connection.execute(
                text(
                    "ALTER TABLE payments "
                    "ADD COLUMN period_start DATETIME"
                )
            )

        if "period_end" not in columns:
            await connection.execute(
                text(
                    "ALTER TABLE payments "
                    "ADD COLUMN period_end DATETIME"
                )
            )


    await migrate_to_access_queue()


def backup_before_migration() -> None:
    """Копирует базу старой схемы перед переносом сроков."""
    if not DATABASE_PATH.exists():
        return

    backup_path = DATABASE_PATH.with_name("bot_database.backup-v0.db")
    source = sqlite3.connect(DATABASE_PATH)

    try:
        version = source.execute("PRAGMA user_version").fetchone()[0]
        if version == 0 and not backup_path.exists():
            target = sqlite3.connect(backup_path)
            try:
                source.backup(target)
            finally:
                target.close()
            logging.info("Резервная копия базы: %s", backup_path)
    finally:
        source.close()


def _utc(value):
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


async def migrate_to_access_queue() -> None:
    """Один раз переносит paid_until / gift_until в очередь периодов."""
    async with async_session() as session:
        async with session.begin():
            version = (await session.execute(text("PRAGMA user_version"))).scalar()
            if version >= 1:
                return

            now = datetime.now(timezone.utc)
            subscriptions = (await session.execute(select(Subscription))).scalars().all()

            for subscription in subscriptions:
                payments = (await session.execute(
                    select(Payment).where(
                        Payment.user_id == subscription.user_id,
                        Payment.is_refunded.is_(False),
                        Payment.period_start.is_not(None),
                        Payment.period_end.is_not(None),
                    )
                )).scalars().all()

                queue = access_queue.legacy_queue(
                    now,
                    _utc(subscription.paid_until),
                    _utc(subscription.gift_until),
                    [(p.id, _utc(p.period_start), _utc(p.period_end)) for p in payments],
                )

                for kind, payment_id, starts_at, ends_at in queue:
                    session.add(AccessPeriod(
                        user_id=subscription.user_id,
                        kind=kind,
                        payment_id=payment_id,
                        starts_at=starts_at,
                        ends_at=ends_at,
                    ))

            await session.flush()
            await session.execute(text("PRAGMA user_version = 1"))


# Закрытие подключения
async def close_db():
    await engine.dispose()
