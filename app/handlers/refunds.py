"""Возврат платежей в Stars. Доступен только главному администратору."""
import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.billing_lock import billing_lock
from app.config import settings
from app.database import async_session
from app.database.operations import (
    get_payment_used_days,
    get_payment_with_telegram_id,
    get_user_by_telegram_id,
    get_user_payments,
    register_refunded_payment,
)
from app.handlers.admin import AdminStates


router = Router()
# Все обработчики этого файла — только для владельца.
router.message.filter(F.from_user.id == settings.admin_id)
router.callback_query.filter(F.from_user.id == settings.admin_id)


def used_text(used: int | None, total: int) -> str:
    if used is None:
        return "использование неизвестно или период уже убран"
    return f"использовано {used} из {total} дн."


@router.callback_query(F.data == "refund_start")
async def refund_start(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AdminStates.waiting_for_refund_user_id)
    await callback.message.edit_text(
        "Возврат платежа\n\n"
        "Введи Telegram ID пользователя.\n\n"
        "Для отмены отправь /cancel."
    )
    await callback.answer()


@router.message(
    AdminStates.waiting_for_refund_user_id,
    F.text,
    ~F.text.startswith("/"),
)
async def refund_user(message: Message, state: FSMContext):
    if not message.text.isdecimal() or len(message.text) > 18:
        await message.answer("Введи корректный Telegram ID — только цифры.")
        return

    keyboard = InlineKeyboardBuilder()
    lines = []

    async with async_session() as session:
        user = await get_user_by_telegram_id(session, int(message.text))
        payments = await get_user_payments(session, user.id) if user else []

        for payment in payments:
            used = await get_payment_used_days(session, payment)
            date = payment.created_at.strftime("%d.%m.%Y")
            lines.append(
                f"№{payment.id}: {date}, {payment.amount} ⭐, "
                f"{used_text(used, payment.subscription_days)}"
            )
            keyboard.button(
                text=f"Вернуть №{payment.id}",
                callback_data=f"refund_pick:{payment.id}",
            )

    await state.clear()

    if not lines:
        await message.answer("Платежей, доступных для возврата, не найдено.")
        return

    keyboard.button(text="Отмена", callback_data="refund_cancel")
    keyboard.adjust(1)
    await message.answer(
        "Платежи пользователя:\n\n" + "\n".join(lines),
        reply_markup=keyboard.as_markup(),
    )


@router.callback_query(F.data.startswith("refund_pick:"))
async def refund_pick(callback: CallbackQuery):
    payment_id = int(callback.data.split(":")[1])

    async with async_session() as session:
        found = await get_payment_with_telegram_id(session, payment_id)

        if found is None or found[0].is_refunded:
            await callback.answer("Платёж не найден или уже возвращён.", show_alert=True)
            return

        payment, telegram_id = found
        used = await get_payment_used_days(session, payment)

    keyboard = InlineKeyboardBuilder()
    keyboard.button(
        text=f"Да, вернуть {payment.amount} ⭐",
        callback_data=f"refund_do:{payment.id}",
    )
    keyboard.button(text="Отмена", callback_data="refund_cancel")
    keyboard.adjust(1)

    await callback.message.edit_text(
        f"Вернуть платёж №{payment.id} пользователю {telegram_id}?\n\n"
        f"Сумма: {payment.amount} ⭐ (возвращается полностью)\n"
        f"{used_text(used, payment.subscription_days).capitalize()}\n\n"
        + (
            "Неиспользованные дни этого платежа будут убраны."
            if used is not None
            else "Внимание: дни этого старого платежа не будут убраны."
        ),
        reply_markup=keyboard.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data == "refund_cancel")
async def refund_cancel(callback: CallbackQuery):
    await callback.message.edit_text("Возврат отменён.")
    await callback.answer()


@router.callback_query(F.data.startswith("refund_do:"))
async def refund_do(callback: CallbackQuery):
    payment_id = int(callback.data.split(":")[1])
    await callback.answer("Выполняю возврат...")

    async with billing_lock:
        async with async_session() as session:
            found = await get_payment_with_telegram_id(session, payment_id)

        if found is None or found[0].is_refunded:
            await callback.message.answer("Платёж не найден или уже возвращён.")
            return

        payment, telegram_id = found
        charge_id = payment.telegram_payment_charge_id

        try:
            await callback.bot.refund_star_payment(
                user_id=telegram_id,
                telegram_payment_charge_id=charge_id,
            )
        except TelegramAPIError as error:
            # Уже возвращённый в Telegram платёж нужно только отметить в базе.
            if "CHARGE_ALREADY_REFUNDED" not in str(error):
                logging.exception("Возврат не выполнен: charge_id=%s", charge_id)
                await callback.message.answer(
                    f"❌ Возврат не подтверждён: {error}\n\n"
                    "Подписка не изменена. Можно повторить попытку."
                )
                return

        try:
            async with async_session() as session:
                async with session.begin():
                    await register_refunded_payment(session, charge_id)
        except Exception:
            logging.exception(
                "Звёзды возвращены, но база не обновлена: charge_id=%s",
                charge_id,
            )
            await callback.message.answer(
                "⚠️ Звёзды возвращены, но подписка не пересчитана. "
                "Повтори возврат этого платежа: деньги второй раз не уйдут."
            )
            return

    await callback.message.edit_text(
        f"✅ Платёж №{payment_id} возвращён, подписка пересчитана."
    )

    try:
        await callback.bot.send_message(
            telegram_id,
            f"Тебе возвращено {payment.amount} ⭐. "
            "Неиспользованные дни этого платежа убраны из подписки.",
        )
    except TelegramAPIError:
        await callback.message.answer("Уведомить пользователя не удалось.")
