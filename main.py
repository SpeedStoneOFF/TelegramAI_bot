import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand
from aiogram.fsm.storage.memory import MemoryStorage

from app.config import settings
from app.database import create_db, close_db
from app.handlers import start, chat, clear, admin, payments, refunds, profile, terms
from app.services.payment_recovery import payment_recovery_worker
from app.services.delivery import delivery_worker

logger = logging.getLogger(__name__)


async def _close_resources(
    bot: Bot,
    background_tasks: list[asyncio.Task],
) -> None:
    """Отменяет фоновые задачи и освобождает внешние ресурсы."""
    tasks = [task for task in background_tasks if task is not None]
    for task in tasks:
        task.cancel()
    if tasks:
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, Exception) and not isinstance(
                result, asyncio.CancelledError
            ):
                logger.error(
                    "Ошибка фоновой задачи при остановке",
                    exc_info=(type(result), result, result.__traceback__),
                )

    try:
        await bot.session.close()
        logger.info("Сессия Telegram закрыта")
    except Exception:
        logger.exception("Не удалось корректно закрыть сессию Telegram")

    try:
        await close_db()
        logger.info("Соединения с базой данных закрыты")
    except Exception:
        logger.exception("Не удалось корректно закрыть соединения с БД")


async def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )

    bot = Bot(token=settings.bot_token)
    dp = Dispatcher(storage=MemoryStorage())
    background_tasks: list[asyncio.Task] = []

    dp.include_router(start.router)
    dp.include_router(clear.router)
    dp.include_router(admin.router)
    dp.include_router(refunds.router)
    dp.include_router(payments.router)
    dp.include_router(profile.router)
    dp.include_router(terms.router)
    dp.include_router(chat.router)

    try:
        await create_db()
        logger.info("База данных успешно подключена")

        await bot.set_my_commands([
            BotCommand(command="start", description="Запустить бота"),
            BotCommand(command="clear", description="Очистить контекст диалога"),
            BotCommand(command="admin", description="Панель администратора"),
            BotCommand(command="buy", description="Купить подписку"),
            BotCommand(command="paysupport", description="Поддержка по оплате"),
            BotCommand(command="profile", description="Мой профиль и подписка"),
            BotCommand(command="terms", description="Документы сервиса"),
        ])

        background_tasks.append(asyncio.create_task(
            payment_recovery_worker(bot),
            name="payment-recovery-worker",
        ))
        background_tasks.append(asyncio.create_task(
            delivery_worker(bot),
            name="telegram-delivery-worker",
        ))
        logger.info("Фоновые worker'ы запущены")
        logger.info("Бот запускается...")

        await dp.start_polling(
            bot,
            handle_signals=True,
            close_bot_session=False,
        )
        logger.info("Polling остановлен")

    except asyncio.CancelledError:
        logger.info("Получен запрос на остановку приложения")
        raise
    except KeyboardInterrupt:
        logger.info("Получен Ctrl+C, останавливаем бота")
    except Exception:
        logger.exception("Критическая ошибка во время запуска или работы бота")
        raise
    finally:
        await _close_resources(bot, background_tasks)
        logger.info("Завершение работы бота выполнено")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logging.getLogger(__name__).info("Бот остановлен пользователем")
