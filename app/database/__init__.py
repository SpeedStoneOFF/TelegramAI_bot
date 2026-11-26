from pathlib import Path

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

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


# Закрытие подключения
async def close_db():
    await engine.dispose()
