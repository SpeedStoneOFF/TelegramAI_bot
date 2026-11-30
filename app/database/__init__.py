from pathlib import Path

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy import text
from app.database.models import Base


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
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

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


# Закрытие подключения
async def close_db():
    await engine.dispose()
