from aiogram import Router
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

router = Router()


def _terms_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Условия использования",
                    url="https://example.com/terms",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Политика конфиденциальности",
                    url="https://example.com/privacy",
                )
            ],
        ]
    )


@router.message(Command("terms"))
async def terms_handler(message: Message) -> None:
    await message.answer(
        "📄 Документы сервиса:\n\n"
        "Здесь будут опубликованы условия использования и политика конфиденциальности.",
        reply_markup=_terms_keyboard(),
    )
