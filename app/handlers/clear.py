import logging

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import delete, select

from app.database import async_session
from app.user_locks import acquire_user_lock
from app.database.models import (
    User,
    Conversation,
    Message as DBMessage,
    ConversationMemory,
)

router = Router()


@router.message(Command("clear"))
async def clear_handler(message: Message):
    keyboard = InlineKeyboardBuilder()

    keyboard.button(
        text="Да, очистить",
        callback_data="clear_confirm"
    )
    keyboard.button(
        text="Отмена",
        callback_data="clear_cancel"
    )

    keyboard.adjust(2)

    await message.answer(
        "Ты действительно хочешь очистить контекст?\n\n"
        "История переписки с AI будет удалена. "
        "Саму переписку в Telegram это не затронет.",
        reply_markup=keyboard.as_markup()
    )


@router.callback_query(F.data == "clear_confirm")
async def clear_confirm_handler(callback: CallbackQuery):
    # Отвечаем сразу: ожидание блокировки может быть долгим.
    await callback.answer()

    try:
        # Не даём очистке пересечься с обработкой нового сообщения
        # того же пользователя.
        async with acquire_user_lock(callback.from_user.id):
            async with async_session() as session:
                async with session.begin():
                    result = await session.execute(
                        select(User).where(
                            User.telegram_id == callback.from_user.id
                        )
                    )
                    user = result.scalar_one_or_none()

                    if user is not None:
                        result = await session.execute(
                            select(Conversation).where(
                                Conversation.user_id == user.id
                            )
                        )
                        conversation = result.scalars().first()

                        if conversation is not None:
                            await session.execute(
                                delete(DBMessage).where(
                                    DBMessage.conversation_id == conversation.id
                                )
                            )
                            await session.execute(
                                delete(ConversationMemory).where(
                                    ConversationMemory.conversation_id == conversation.id
                                )
                            )

        await callback.message.edit_text(
            "Контекст успешно очищен! Начинаем общение с чистого листа."
        )

    except Exception:
        logging.exception("Ошибка при очистке контекста")
        await callback.message.answer(
            "Не удалось очистить историю. Попробуй позже."
        )


@router.callback_query(F.data == "clear_cancel")
async def clear_cancel_handler(callback: CallbackQuery):
    await callback.message.edit_text(
        "Очистка контекста отменена."
    )
    await callback.answer()
