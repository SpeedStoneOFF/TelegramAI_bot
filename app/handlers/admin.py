from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.config import settings
from app.database import async_session
from app.database.operations import (
    is_additional_admin,
    get_admins,
)
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext

from app.database.operations import add_admin, remove_admin
from aiogram.exceptions import TelegramAPIError

router = Router()

class AdminStates(StatesGroup):
    waiting_for_admin_id = State()
    waiting_for_remove_admin_id = State()

async def has_admin_access(telegram_id: int) -> bool:
    """Проверяет, является ли пользователь владельцем или администратором."""

    if telegram_id == settings.admin_id:
        return True

    async with async_session() as session:
        return await is_additional_admin(session, telegram_id)


def get_admin_keyboard(is_owner: bool = False):
    keyboard = InlineKeyboardBuilder()

    keyboard.button(
        text="Список администраторов",
        callback_data="admin_list",
    )

    if is_owner:
        keyboard.button(
            text="Выдать права администратора",
            callback_data="admin_add",
        )

        keyboard.button(
            text="Снять права администратора",
            callback_data="admin_remove",
        )

    keyboard.button(
        text="Закрыть",
        callback_data="admin_close",
    )

    keyboard.adjust(1)

    return keyboard.as_markup()


@router.message(Command("admin"))
async def admin_panel(message: Message):
    if not await has_admin_access(message.from_user.id):
        await message.answer("У тебя нет доступа к админ-панели.")
        return

    is_owner = message.from_user.id == settings.admin_id

    role = "Главный администратор" if is_owner else "Администратор"

    await message.answer(
        f"Панель управления ботом\n\nТвоя роль: {role}",
        reply_markup=get_admin_keyboard(is_owner),
    )


@router.callback_query(F.data == "admin_list")
async def admin_list_handler(callback: CallbackQuery):
    if not await has_admin_access(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    async with async_session() as session:
        admins = await get_admins(session)

    text = (
        "Список администраторов\n\n"
        f"Главный администратор: {settings.admin_id}\n"
    )

    if admins:
        text += "\nДополнительные администраторы:\n"

        for index, admin in enumerate(admins, start=1):
            text += f"{index}. {admin.telegram_id}\n"
    else:
        text += "\nДополнительных администраторов пока нет."

    await callback.message.edit_text(
        text,
        reply_markup=get_admin_keyboard(
            callback.from_user.id == settings.admin_id
        ),
    )

    await callback.answer()


@router.callback_query(F.data == "admin_close")
async def admin_close_handler(callback: CallbackQuery):
    await callback.message.edit_text("Админ-панель закрыта.")
    await callback.answer()

@router.callback_query(F.data == "admin_add")
async def admin_add_start(
    callback: CallbackQuery,
    state: FSMContext,
):
    if callback.from_user.id != settings.admin_id:
        await callback.answer("Только главный администратор может выдавать права.", show_alert=True)
        return

    await state.set_state(AdminStates.waiting_for_admin_id)

    await callback.message.edit_text(
        "Отправь Telegram ID пользователя, которому нужно выдать права администратора.\n\n"
        "Для отмены отправь /cancel."
    )
    await callback.answer()


@router.message(AdminStates.waiting_for_admin_id)
async def admin_add_finish(
    message: Message,
    state: FSMContext,
):
    if message.text == "/cancel":
        await state.clear()
        await message.answer("Выдача прав отменена.")
        return

    if not message.text or not message.text.isdigit():
        await message.answer("Отправь корректный числовой Telegram ID.")
        return

    telegram_id = int(message.text)

    if telegram_id <= 0:
        await message.answer("Telegram ID должен быть положительным числом.")
        return

    if telegram_id == settings.admin_id:
        await message.answer("Этот пользователь уже является главным администратором.")
        return

    async with async_session() as session:
        async with session.begin():
            added = await add_admin(
                session,
                telegram_id,
                message.from_user.id,
            )

    if not added:
        await message.answer("Этот пользователь уже является администратором.")
        await state.clear()
        return

    await state.clear()

    try:
        await message.bot.send_message(
            telegram_id,
            "Поздравляем! 🎉\n\n"
            "Тебе выданы права администратора бота."
        )
        notification = "Пользователь уведомлён."
    except TelegramAPIError:
        notification = (
            "Не удалось отправить уведомление. "
            "Пользователь должен открыть бота и нажать /start."
        )

    await message.answer(
        f"Права администратора выданы пользователю {telegram_id}.\n"
        f"{notification}"
    )


@router.callback_query(F.data == "admin_remove")
async def admin_remove_start(
    callback: CallbackQuery,
    state: FSMContext,
):
    if callback.from_user.id != settings.admin_id:
        await callback.answer("Только главный администратор может снимать права.", show_alert=True)
        return

    await state.set_state(AdminStates.waiting_for_remove_admin_id)

    await callback.message.edit_text(
        "Отправь Telegram ID администратора, у которого нужно снять права.\n\n"
        "Для отмены отправь /cancel."
    )
    await callback.answer()


@router.message(AdminStates.waiting_for_remove_admin_id)
async def admin_remove_finish(
    message: Message,
    state: FSMContext,
):
    if message.text == "/cancel":
        await state.clear()
        await message.answer("Снятие прав отменено.")
        return

    if not message.text or not message.text.isdigit():
        await message.answer("Отправь корректный числовой Telegram ID.")
        return

    telegram_id = int(message.text)

    if telegram_id <= 0:
        await message.answer("Telegram ID должен быть положительным числом.")
        return

    if telegram_id == settings.admin_id:
        await message.answer("Нельзя снять права главного администратора.")
        return

    async with async_session() as session:
        async with session.begin():
            removed = await remove_admin(session, telegram_id)

    await state.clear()

    if not removed:
        await message.answer("Такого дополнительного администратора нет.")
        return

    try:
        await message.bot.send_message(
            telegram_id,
            "Уведомление: твои права администратора бота были отозваны."
        )
        notification = "Пользователь уведомлён."
    except TelegramAPIError:
        notification = "Не удалось доставить уведомление пользователю."

    await message.answer(
        f"Права администратора у пользователя {telegram_id} сняты.\n"
        f"{notification}"
    )