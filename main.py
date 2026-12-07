import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand
from aiogram.fsm.storage.memory import MemoryStorage

from app.config import settings
from app.database import create_db, close_db
from app.handlers import start, chat, clear, admin, payments, refunds


async def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s"
    )

    # Создаём Telegram-бота
    bot = Bot(token=settings.bot_token)

    # Регистрируем команды в меню Telegram
    await bot.set_my_commands([
        BotCommand(command="start", description="Запустить бота"),
        BotCommand(command="clear", description="Очистить контекст диалога"),
        BotCommand(command="admin", description="Панель администратора"),
        BotCommand(command="buy", description="Купить подписку"),
        BotCommand(command="paysupport", description="Поддержка по оплате"),
    ])

    # Создаём диспетчер
    dp = Dispatcher(storage=MemoryStorage())

    # Подключаем обработчики
    dp.include_router(start.router)
    dp.include_router(clear.router)
    dp.include_router(admin.router)
    dp.include_router(refunds.router)
    dp.include_router(payments.router)
    dp.include_router(chat.router)

    # Создаём таблицы базы данных
    await create_db()
    logging.info("База данных успешно подключена")

    logging.info("Бот запускается...")

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        await close_db()


if __name__ == "__main__":
    asyncio.run(main())
