from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.config import settings
from app.database import async_session
from app.database.operations import get_or_create_user

router = Router()


def _welcome_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Купить подписку — 200 ⭐",
                    callback_data="buy_subscription",
                )
            ]
        ]
    )


@router.message(CommandStart())
async def start_handler(message: Message):
    # Регистрируем пользователя сразу, чтобы его видела админ-панель.
    async with async_session() as session:
        async with session.begin():
            await get_or_create_user(
                session,
                telegram_id=message.from_user.id,
                username=message.from_user.username,
            )

    await message.answer(
        "Привет! 👋\n\n"
    "Я AI-ассистент на базе ChatGPT. Могу помогать с вопросами, текстами, идеями и другими задачами.\n\n"
    "⭐️ Подписка: 200 Telegram Stars за 30 дней.\n"
    "📊 Дневной лимит: 100 запросов.\n\n"
    "После успешной оплаты доступ будет начислен автоматически.\n"
    "Важно: ответы ИИ могут содержать ошибки. Не отправляй боту пароли, платёжные данные и другую конфиденциальную информацию.\n\n"
    "Чтобы начать, просто напиши сообщение. Для покупки подписки нажми кнопку ниже или используй команду /buy.",
        reply_markup=_welcome_keyboard(),
    )
