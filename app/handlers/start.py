from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import Message

from app.database import async_session
from app.database.operations import get_or_create_user

router = Router()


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
        "Я AI-ассистент на базе ChatGPT.\n"
        "Просто напиши мне сообщение, и я постараюсь помочь!"
    )