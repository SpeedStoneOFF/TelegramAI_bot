from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.config import settings
from app.database import async_session

from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext

import logging

from app.database.operations import (
    is_additional_admin,
    get_admins,
    get_subscription,
    get_access_periods,
    get_utc_now,
    add_admin,
    remove_admin,
    get_user_by_telegram_id,
    grant_gift_days,
    revoke_gift_days,
    set_permanent_access,
    get_all_users,
    create_mass_gift_operation,
    get_mass_gift_operation,
    get_pending_mass_gift_recipients,
    process_mass_gift_recipient,
    complete_mass_gift_operation,
    get_pending_mass_gift_notifications,
    mark_mass_gift_notification_sent,
    get_unfinished_mass_gift_operations,
    get_mass_gift_recipient_telegram_id,
)

from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)

import asyncio

from app import access_queue
from app.billing_lock import billing_lock

router = Router()

class AdminStates(StatesGroup):
    waiting_for_admin_id = State()
    waiting_for_remove_admin_id = State()
    waiting_for_gift_user_id = State()
    waiting_for_gift_days = State()
    waiting_for_gift_reason = State()
    waiting_for_revoke_user_id = State()
    waiting_for_revoke_days = State()
    waiting_for_revoke_reason = State()
    waiting_for_check_user_id = State()
    waiting_for_permanent_add_user_id = State()
    waiting_for_permanent_remove_user_id = State()
    waiting_for_mass_gift_days = State()
    waiting_for_mass_gift_reason = State()
    waiting_for_mass_gift_confirmation = State()
    waiting_for_refund_user_id = State()

async def has_admin_access(telegram_id: int) -> bool:
    """Проверяет, является ли пользователь владельцем или администратором."""

    if telegram_id == settings.admin_id:
        return True

    async with async_session() as session:
        return await is_additional_admin(session, telegram_id)

@router.message(Command("cancel"))
async def cancel_handler(message: Message, state: FSMContext):
    if await state.get_state() is None:
        await message.answer("Отменять нечего.")
        return

    await state.clear()
    await message.answer("Действие отменено.")


# Не даём запускать одну и ту же массовую операцию дважды одновременно.
mass_gift_lock = asyncio.Lock()


async def run_mass_gift_operation(
    bot,
    operation_uuid: str,
) -> dict | None:
    async with mass_gift_lock:
        return await _run_mass_gift_operation(bot, operation_uuid)


async def send_with_retry(bot, chat_id: int, text: str) -> None:
    """Отправляет сообщение, выжидая при ограничении частоты Telegram."""
    for _ in range(3):
        try:
            await bot.send_message(chat_id=chat_id, text=text)
            return
        except TelegramRetryAfter as error:
            await asyncio.sleep(error.retry_after)

    await bot.send_message(chat_id=chat_id, text=text)


async def _run_mass_gift_operation(
    bot,
    operation_uuid: str,
) -> dict | None:
    async with async_session() as session:
        operation = await get_mass_gift_operation(
            session,
            operation_uuid,
        )

        if operation is None:
            return None

        operation_id = operation.id

    # Начисляем дни только тем, кому они ещё не начислены.
    async with async_session() as session:
        recipients = await get_pending_mass_gift_recipients(
            session,
            operation_id,
        )
        recipient_ids = [recipient.id for recipient in recipients]

    for recipient_id in recipient_ids:
        async with billing_lock, async_session() as session:
            async with session.begin():
                operation = await get_mass_gift_operation(
                    session,
                    operation_uuid,
                )

                if operation is None:
                    return None

                await process_mass_gift_recipient(
                    session,
                    recipient_id,
                    operation,
                )

    # Отправляем уведомления о начислении.
    delivered = 0
    failed = 0

    async with async_session() as session:
        recipients = await get_pending_mass_gift_notifications(
            session,
            operation_id,
        )
        notification_ids = [recipient.id for recipient in recipients]

    for recipient_id in notification_ids:
        async with async_session() as session:
            telegram_id = await get_mass_gift_recipient_telegram_id(
                session,
                recipient_id,
            )

        if telegram_id is None:
            failed += 1
            continue

        try:
            # Получаем данные уведомления и закрываем сессию до сетевого запроса.
            async with async_session() as session:
                operation = await get_mass_gift_operation(
                    session,
                    operation_uuid,
                )

                if operation is None:
                    return None

                gift_days = operation.days
                gift_reason = operation.reason

            await send_with_retry(
                bot,
                telegram_id,
                f"🎁 Тебе начислено {gift_days} "
                "подарочных дней!\n\n"
                f"Причина: {gift_reason}",
            )

            async with async_session() as session:
                async with session.begin():
                    await mark_mass_gift_notification_sent(
                        session,
                        recipient_id,
                    )

            delivered += 1

        except (TelegramForbiddenError, TelegramBadRequest):
            # Бот заблокирован или чат недоступен: повторять бесполезно.
            failed += 1
            async with async_session() as session:
                async with session.begin():
                    await mark_mass_gift_notification_sent(session, recipient_id)

        except TelegramAPIError:
            failed += 1
            logging.exception(
                "Не удалось отправить уведомление получателю %s",
                recipient_id,
            )

    # Проверяем, остались ли неотправленные уведомления.
    async with async_session() as session:
        pending_notifications = await get_pending_mass_gift_notifications(
            session,
            operation_id,
        )

    completed = False

    if not pending_notifications:
        async with async_session() as session:
            async with session.begin():
                completed = await complete_mass_gift_operation(
                    session,
                    operation_id,
                )

    async with async_session() as session:
        operation = await get_mass_gift_operation(
            session,
            operation_uuid,
        )

        if operation is None:
            return None

        return {
            "operation_id": operation.operation_id,
            "total_users": operation.total_users,
            "successful_users": operation.successful_users,
            "completed": completed or operation.status == "completed",
            "days": operation.days,
            "reason": operation.reason,
            "delivered": delivered,
            "failed": failed,
        }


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
        text="Управление подписками",
        callback_data="admin_subscriptions",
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

@router.callback_query(F.data == "admin_subscriptions")
async def admin_subscriptions_handler(callback: CallbackQuery):
    if not await has_admin_access(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    keyboard = InlineKeyboardBuilder()

    keyboard.button(
        text="Выдать подарочные дни",
        callback_data="subscription_gift_add",
    )

    keyboard.button(
        text="Снять подарочные дни",
        callback_data="subscription_gift_remove",
    )

    keyboard.button(
        text="Проверить подписку пользователя",
        callback_data="subscription_check",
    )

    if callback.from_user.id == settings.admin_id:
        keyboard.button(
            text="Выдать бессрочный доступ",
            callback_data="subscription_permanent_add",
        )

        keyboard.button(
            text="Снять бессрочный доступ",
            callback_data="subscription_permanent_remove",
        )

        keyboard.button(
            text="Массовая выдача подарочных дней",
            callback_data="subscription_gift_mass",
        )

        keyboard.button(
            text="Возврат платежа",
            callback_data="refund_start",
        )

    keyboard.button(
        text="Назад",
        callback_data="admin_back",
    )

    keyboard.adjust(1)

    await callback.message.edit_text(
        "Управление подписками\n\n"
        "Выбери нужное действие:",
        reply_markup=keyboard.as_markup(),
    )

    await callback.answer()

@router.callback_query(F.data == "subscription_gift_add")
async def subscription_gift_add_handler(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not await has_admin_access(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await state.set_state(AdminStates.waiting_for_gift_user_id)

    await callback.message.edit_text(
        "🎁 Выдача подарочных дней\n\n"
        "Введи Telegram ID пользователя, которому нужно выдать дни.\n\n"
        "Для отмены отправь /cancel."
    )

    await callback.answer()

@router.callback_query(F.data == "subscription_gift_remove")
async def subscription_gift_remove_handler(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not await has_admin_access(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await state.set_state(AdminStates.waiting_for_revoke_user_id)

    await callback.message.edit_text(
        "🎁 Снятие подарочных дней\n\n"
        "Введи Telegram ID пользователя, у которого нужно снять дни.\n\n"
        "Для отмены отправь /cancel."
    )

    await callback.answer()

@router.callback_query(F.data == "subscription_check")
async def subscription_check_handler(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not await has_admin_access(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await state.set_state(AdminStates.waiting_for_check_user_id)

    await callback.message.edit_text(
        "🔎 Проверка подписки\n\n"
        "Введи Telegram ID пользователя.\n\n"
        "Для отмены отправь /cancel."
    )

    await callback.answer()

@router.callback_query(F.data == "subscription_gift_mass")
async def mass_gift_handler(
    callback: CallbackQuery,
    state: FSMContext,
):
    if callback.from_user.id != settings.admin_id:
        await callback.answer(
            "Только главный администратор может выполнять массовую выдачу.",
            show_alert=True,
        )
        return

    await state.set_state(
        AdminStates.waiting_for_mass_gift_days
    )

    await callback.message.edit_text(
        "🎁 Массовая выдача подарочных дней\n\n"
        "Дни будут начислены всем пользователям бота.\n"
        "Оплаченные подписки не изменятся.\n\n"
        "Введи количество дней от 1 до 3650.\n\n"
        "Для отмены отправь /cancel."
    )

    await callback.answer()

@router.message(AdminStates.waiting_for_mass_gift_days, F.text, ~F.text.startswith("/"))
async def mass_gift_days_handler(
    message: Message,
    state: FSMContext,
):
    if message.from_user.id != settings.admin_id:
        await state.clear()
        await message.answer(
            "Только главный администратор может выполнять массовую выдачу."
        )
        return

    if not message.text or not message.text.isdigit():
        await message.answer("Введи целое положительное количество дней.")
        return

    days = int(message.text)

    if days < 1 or days > 3650:
        await message.answer("Можно выдать от 1 до 3650 дней.")
        return

    await state.update_data(mass_gift_days=days)
    await state.set_state(AdminStates.waiting_for_mass_gift_reason)

    await message.answer(
        f"Всем пользователям будет выдано {days} подарочных дней.\n\n"
        "Теперь укажи причину массовой выдачи."
    )

@router.message(AdminStates.waiting_for_mass_gift_reason, F.text, ~F.text.startswith("/"))
async def mass_gift_reason_handler(
    message: Message,
    state: FSMContext,
):
    if message.from_user.id != settings.admin_id:
        await state.clear()
        await message.answer(
            "Только главный администратор может выполнять массовую выдачу."
        )
        return

    reason = (message.text or "").strip()

    if not reason:
        await message.answer("Причина не должна быть пустой.")
        return

    if len(reason) > 500:
        await message.answer("Причина слишком длинная. Максимум 500 символов.")
        return

    await state.update_data(mass_gift_reason=reason)
    await state.set_state(
        AdminStates.waiting_for_mass_gift_confirmation
    )

    data = await state.get_data()

    keyboard = InlineKeyboardBuilder()

    keyboard.button(
        text="✅ Подтвердить выдачу",
        callback_data="mass_gift_confirm",
    )

    keyboard.button(
        text="❌ Отменить",
        callback_data="mass_gift_cancel",
    )

    keyboard.adjust(1)

    await message.answer(
        "⚠️ Подтверждение массовой выдачи\n\n"
        f"Количество дней: {data['mass_gift_days']}\n"
        f"Причина: {reason}\n\n"
        "После подтверждения дни будут начислены всем пользователям.",
        reply_markup=keyboard.as_markup(),
    )

@router.callback_query(F.data == "mass_gift_cancel")
async def mass_gift_cancel_handler(
    callback: CallbackQuery,
    state: FSMContext,
):
    if callback.from_user.id != settings.admin_id:
        await callback.answer(
            "Только главный администратор может выполнять это действие.",
            show_alert=True,
        )
        return

    await state.clear()

    await callback.message.edit_text(
        "Массовая выдача подарочных дней отменена."
    )

    await callback.answer("Отменено.")

@router.callback_query(F.data == "mass_gift_confirm")
async def mass_gift_confirm_handler(
    callback: CallbackQuery,
    state: FSMContext,
):
    if callback.from_user.id != settings.admin_id:
        await callback.answer(
            "Только главный администратор может выполнять массовую выдачу.",
            show_alert=True,
        )
        return

    if await state.get_state() != AdminStates.waiting_for_mass_gift_confirmation.state:
        await callback.answer(
            "Срок подтверждения истёк. Запусти выдачу заново.",
            show_alert=True,
        )
        return

    data = await state.get_data()
    days = data.get("mass_gift_days")
    reason = data.get("mass_gift_reason")

    if not isinstance(days, int) or not 1 <= days <= 3650 or not reason:
        await state.clear()
        await callback.answer(
            "Данные выдачи некорректны. Начни заново.",
            show_alert=True,
        )
        return

    await callback.answer("Создаю операцию...")
    await callback.message.edit_text(
        "⏳ Создаю массовую операцию и подготавливаю список пользователей..."
    )

    operation_uuid = None

    try:
        # Создаём операцию и список получателей в одной транзакции.
        async with async_session() as session:
            async with session.begin():
                users = await get_all_users(session)

                operation = await create_mass_gift_operation(
                    session=session,
                    admin_telegram_id=callback.from_user.id,
                    days=days,
                    reason=reason,
                    total_users=len(users),
                )

                operation_uuid = operation.operation_id

        await state.clear()

        # Запускаем сохранённую операцию.
        result = await run_mass_gift_operation(
            callback.bot,
            operation_uuid,
        )

        if result is None:
            await callback.message.answer(
                f"❌ Не удалось получить результат операции.\n"
                f"ID операции: {operation_uuid}"
            )
            return

        status = (
            "✅ Массовая выдача завершена!"
            if result["completed"]
            else "⚠️ Операция выполнена не полностью. "
                 "Оставшиеся уведомления требуют повторной отправки."
        )

        await callback.message.answer(
            f"{status}\n\n"
            f"ID операции: {result['operation_id']}\n"
            f"Начислено пользователей: {result['successful_users']}"
            f" из {result['total_users']}\n"
            f"Уведомлений доставлено: {result['delivered']}\n"
            f"Не доставлено: {result['failed']}\n"
            f"Начислено каждому: {result['days']} дн."
        )

    except Exception:
        logging.exception(
            "Ошибка массовой операции %s",
            operation_uuid,
        )

        await callback.message.answer(
            "❌ Произошла ошибка массовой выдачи.\n\n"
            f"ID операции: {operation_uuid or 'не создан'}\n"
            "Уже сохранённые начисления не должны повториться.\n\n"
            "Для продолжения восстановления отправь команду:\n"
            "/resume_mass_gifts"
        )

@router.message(Command("resume_mass_gifts"))
async def resume_mass_gifts_handler(message: Message):
    if message.from_user.id != settings.admin_id:
        await message.answer(
            "Только главный администратор может возобновлять массовые операции."
        )
        return

    async with async_session() as session:
        operations = await get_unfinished_mass_gift_operations(session)
        operation_uuids = [op.operation_id for op in operations]

    if not operation_uuids:
        await message.answer("Незавершённых массовых операций нет.")
        return

    await message.answer(
        f"Найдено незавершённых операций: {len(operation_uuids)}.\n"
        "Начинаю восстановление..."
    )

    for operation_uuid in operation_uuids:
        try:
            result = await run_mass_gift_operation(
                message.bot,
                operation_uuid,
            )

            if result is None:
                await message.answer(
                    f"❌ Не удалось восстановить операцию {operation_uuid}."
                )
                continue

            status = "Завершена" if result["completed"] else "Осталась незавершённой"

            await message.answer(
                f"Операция: {result['operation_id']}\n"
                f"Статус: {status}\n"
                f"Начислено: {result['successful_users']} "
                f"из {result['total_users']}\n"
                f"Уведомлений доставлено: {result['delivered']}\n"
                f"Не доставлено: {result['failed']}"
            )

        except Exception:
            logging.exception(
                "Ошибка восстановления массовой операции %s",
                operation_uuid,
            )
            await message.answer(
                f"❌ Ошибка при восстановлении операции {operation_uuid}. "
                "Подробности записаны в журнал."
            )

@router.callback_query(F.data == "subscription_permanent_add")
async def permanent_add_handler(
    callback: CallbackQuery,
    state: FSMContext,
):
    if callback.from_user.id != settings.admin_id:
        await callback.answer(
            "Только главный администратор может выдавать бессрочный доступ.",
            show_alert=True,
        )
        return

    await state.set_state(
        AdminStates.waiting_for_permanent_add_user_id
    )

    await callback.message.edit_text(
        "♾️ Выдача бессрочного доступа\n\n"
        "Введи Telegram ID пользователя.\n\n"
        "Для отмены отправь /cancel."
    )

    await callback.answer()

@router.callback_query(F.data == "subscription_permanent_remove")
async def permanent_remove_handler(
    callback: CallbackQuery,
    state: FSMContext,
):
    if callback.from_user.id != settings.admin_id:
        await callback.answer(
            "Только главный администратор может снимать бессрочный доступ.",
            show_alert=True,
        )
        return

    await state.set_state(
        AdminStates.waiting_for_permanent_remove_user_id
    )

    await callback.message.edit_text(
        "♾️ Снятие бессрочного доступа\n\n"
        "Введи Telegram ID пользователя.\n\n"
        "Для отмены отправь /cancel."
    )

    await callback.answer()

@router.message(AdminStates.waiting_for_permanent_remove_user_id, F.text, ~F.text.startswith("/"))
async def permanent_remove_user_id_handler(
    message: Message,
    state: FSMContext,
):
    if message.from_user.id != settings.admin_id:
        await state.clear()
        await message.answer(
            "Только главный администратор может выполнять это действие."
        )
        return

    if not message.text or not message.text.isdigit():
        await message.answer("Введи корректный Telegram ID — только цифры.")
        return

    telegram_id = int(message.text)

    async with async_session() as session:
        async with session.begin():
            user = await get_user_by_telegram_id(session, telegram_id)

            if user is None:
                await message.answer(
                    "Пользователь не найден. Возможно, он ещё не запускал бота."
                    "\nВведи другой ID или отправь /cancel."
                )
                return

            await set_permanent_access(
                session=session,
                user_id=user.id,
                enabled=False,
            )

    await state.clear()

    notification_sent = True

    try:
        await message.bot.send_message(
            chat_id=telegram_id,
            text=(
                "ℹ️ Твой отдельно выданный бессрочный доступ был снят.\n\n"
                "Если у тебя есть активная оплаченная или подарочная подписка, "
                "ты по-прежнему можешь пользоваться ботом."
            ),
        )
    except TelegramAPIError:
        notification_sent = False

    if notification_sent:
        await message.answer(
            f"Бессрочный доступ снят у пользователя {telegram_id}.\n"
            "Уведомление доставлено."
        )
    else:
        await message.answer(
            f"Бессрочный доступ снят у пользователя {telegram_id}.\n"
            "Не удалось доставить уведомление, но изменение сохранено."
        )


@router.message(AdminStates.waiting_for_permanent_add_user_id, F.text, ~F.text.startswith("/"))
async def permanent_add_user_id_handler(
    message: Message,
    state: FSMContext,
):
    if message.from_user.id != settings.admin_id:
        await state.clear()
        await message.answer(
            "Только главный администратор может выполнять это действие."
        )
        return

    if not message.text or not message.text.isdigit():
        await message.answer("Введи корректный Telegram ID — только цифры.")
        return

    telegram_id = int(message.text)

    async with async_session() as session:
        async with session.begin():
            user = await get_user_by_telegram_id(session, telegram_id)

            if user is None:
                await message.answer(
                    "Пользователь не найден. Возможно, он ещё не запускал бота."
                    "\nВведи другой ID или отправь /cancel."
                )
                return

            await set_permanent_access(
                session=session,
                user_id=user.id,
                enabled=True,
            )

    await state.clear()

    notification_sent = True

    try:
        await message.bot.send_message(
            chat_id=telegram_id,
            text="♾️ Тебе выдан бессрочный доступ к боту!",
        )
    except TelegramAPIError:
        notification_sent = False

    if notification_sent:
        await message.answer(
            f"Бессрочный доступ выдан пользователю {telegram_id}.\n"
            "Уведомление доставлено."
        )
    else:
        await message.answer(
            f"Бессрочный доступ выдан пользователю {telegram_id}.\n"
            "Не удалось доставить уведомление, но доступ сохранён."
        )


@router.message(AdminStates.waiting_for_check_user_id, F.text, ~F.text.startswith("/"))
async def check_user_id_handler(
    message: Message,
    state: FSMContext,
):
    if not await has_admin_access(message.from_user.id):
        await state.clear()
        await message.answer("У тебя больше нет доступа к управлению подписками.")
        return

    if not message.text or not message.text.isdigit():
        await message.answer("Введи корректный Telegram ID — только цифры.")
        return

    telegram_id = int(message.text)

    async with async_session() as session:
        user = await get_user_by_telegram_id(session, telegram_id)

        if user is None:
            await message.answer(
                "Пользователь не найден. Возможно, он ещё не запускал бота."
                "\nВведи другой ID или отправь /cancel."
            )
            return

        subscription = await get_subscription(session, user.id)
        periods = await get_access_periods(session, user.id)
        is_admin = await is_additional_admin(session, telegram_id)

    await state.clear()

    now = get_utc_now()
    permanent = subscription.permanent_access if subscription else False
    is_owner = telegram_id == settings.admin_id

    if is_owner or is_admin or permanent or periods:
        access_status = "✅ Активен"
    else:
        access_status = "❌ Неактивен"

    def days_text(kind: str) -> str:
        left = access_queue.total_remaining(periods, now, kind)
        return f"{left.total_seconds() / 86400:.1f} дн."

    until_text = (
        access_queue.queue_end(periods, now).strftime("%d.%m.%Y %H:%M UTC")
        if periods else "Нет"
    )

    if is_owner:
        permanent_text = "Главный администратор"
    elif is_admin:
        permanent_text = "Администратор (по роли)"
    else:
        permanent_text = "Да" if permanent else "Нет"

    await message.answer(
        f"📋 Информация о подписке\n\n"
        f"Telegram ID: {telegram_id}\n\n"
        f"Осталось оплаченных: {days_text(access_queue.PAID)}\n"
        f"Осталось подарочных: {days_text(access_queue.GIFT)}\n"
        f"Дни закончатся: {until_text}\n"
        f"Бессрочный доступ: {permanent_text}\n\n"
        f"Статус доступа: {access_status}"
    )


@router.message(AdminStates.waiting_for_revoke_user_id, F.text, ~F.text.startswith("/"))
async def revoke_user_id_handler(
    message: Message,
    state: FSMContext,
):
    if not await has_admin_access(message.from_user.id):
        await state.clear()
        await message.answer("У тебя больше нет доступа к управлению подписками.")
        return

    if not message.text or not message.text.isdigit():
        await message.answer("Введи корректный Telegram ID — только цифры.")
        return

    telegram_id = int(message.text)

    async with async_session() as session:
        user = await get_user_by_telegram_id(session, telegram_id)

    if user is None:
        await message.answer(
            "Пользователь не найден. Возможно, он ещё не запускал бота."
            "\nВведи другой ID или отправь /cancel."
        )
        return

    await state.update_data(revoke_user_id=telegram_id)
    await state.set_state(AdminStates.waiting_for_revoke_days)

    await message.answer(
        "Пользователь найден.\n\n"
        "Теперь введи количество подарочных дней, которые нужно снять."
    )

@router.message(AdminStates.waiting_for_revoke_days, F.text, ~F.text.startswith("/"))
async def revoke_days_handler(
    message: Message,
    state: FSMContext,
):
    if not await has_admin_access(message.from_user.id):
        await state.clear()
        await message.answer("У тебя больше нет доступа к управлению подписками.")
        return

    if not message.text or not message.text.isdigit():
        await message.answer("Введи количество дней целым положительным числом.")
        return

    days = int(message.text)

    if days <= 0 or days > 3650:
        await message.answer("Можно снять от 1 до 3650 дней.")
        return

    await state.update_data(revoke_days=days)
    await state.set_state(AdminStates.waiting_for_revoke_reason)

    await message.answer(
        f"Будет снято {days} дн.\n\n"
        "Теперь укажи причину снятия подарочных дней."
    )

@router.message(AdminStates.waiting_for_revoke_reason, F.text, ~F.text.startswith("/"))
async def revoke_reason_handler(
    message: Message,
    state: FSMContext,
):
    if not await has_admin_access(message.from_user.id):
        await state.clear()
        await message.answer("У тебя больше нет доступа к управлению подписками.")
        return

    reason = (message.text or "").strip()

    if not reason:
        await message.answer("Причина не должна быть пустой. Введи её ещё раз.")
        return

    if len(reason) > 500:
        await message.answer("Причина слишком длинная. Максимум 500 символов.")
        return

    data = await state.get_data()

    telegram_id = data["revoke_user_id"]
    days = data["revoke_days"]

    async with billing_lock, async_session() as session:
        async with session.begin():
            user = await get_user_by_telegram_id(session, telegram_id)

            if user is None:
                await state.clear()
                await message.answer("Пользователь не найден. Снятие отменено.")
                return

            actual_days = await revoke_gift_days(
                session=session,
                user_id=user.id,
                admin_telegram_id=message.from_user.id,
                days=days,
                reason=reason,
            )

    await state.clear()

    if actual_days == 0:
        await message.answer(
            f"У пользователя {telegram_id} нет активных подарочных дней. "
            "Ничего не снято."
        )
        return

    notification_sent = True

    try:
        await message.bot.send_message(
            chat_id=telegram_id,
            text=(
                f"🎁 У тебя сняли {actual_days} подарочных дней подписки.\n\n"
                f"Причина: {reason}"
            ),
        )
    except TelegramAPIError:
        notification_sent = False

    if notification_sent:
        await message.answer(
            f"Готово! У пользователя {telegram_id} снято "
            f"{actual_days} подарочных дней.\n"
            "Уведомление доставлено."
        )
    else:
        await message.answer(
            f"С пользователя {telegram_id} снято {actual_days} подарочных дней.\n"
            "Не удалось доставить уведомление, но операция сохранена."
        )

@router.message(AdminStates.waiting_for_gift_user_id, F.text, ~F.text.startswith("/"))
async def gift_user_id_handler(
    message: Message,
    state: FSMContext,
):
    if not await has_admin_access(message.from_user.id):
        await state.clear()
        await message.answer(
            "У тебя больше нет доступа к управлению подписками."
        )
        return

    if not message.text or not message.text.isdigit():
        await message.answer("Введи корректный Telegram ID — только цифры.")
        return

    telegram_id = int(message.text)

    async with async_session() as session:
        user = await get_user_by_telegram_id(session, telegram_id)

    if user is None:
        await message.answer(
            "Пользователь не найден. Возможно, он ещё не запускал бота."
            "\nВведи другой ID или отправь /cancel."
        )
        return

    await state.update_data(gift_user_id=telegram_id)
    await state.set_state(AdminStates.waiting_for_gift_days)

    await message.answer(
        "Пользователь найден.\n\n"
        "Теперь введи количество подарочных дней."
    )

@router.message(AdminStates.waiting_for_gift_days, F.text, ~F.text.startswith("/"))
async def gift_days_handler(
    message: Message,
    state: FSMContext,
):
    if not await has_admin_access(message.from_user.id):
        await state.clear()
        await message.answer(
            "У тебя больше нет доступа к управлению подписками."
        )
        return

    if not message.text or not message.text.isdigit():
        await message.answer("Введи количество дней целым положительным числом.")
        return

    days = int(message.text)

    if days <= 0 or days > 3650:
        await message.answer("Можно выдать от 1 до 3650 дней.")
        return

    await state.update_data(gift_days=days)
    await state.set_state(AdminStates.waiting_for_gift_reason)

    await message.answer(
        f"Будет выдано {days} дн.\n\n"
        "Теперь укажи причину выдачи подарочной подписки."
    )

@router.message(AdminStates.waiting_for_gift_reason, F.text, ~F.text.startswith("/"))
async def gift_reason_handler(
    message: Message,
    state: FSMContext,
):
    if not await has_admin_access(message.from_user.id):
        await state.clear()
        await message.answer("У тебя больше нет доступа к управлению подписками.")
        return

    reason = (message.text or "").strip()

    if not reason:
        await message.answer("Причина не должна быть пустой. Введи её ещё раз.")
        return

    if len(reason) > 500:
        await message.answer("Причина слишком длинная. Максимум 500 символов.")
        return

    data = await state.get_data()

    telegram_id = data["gift_user_id"]
    days = data["gift_days"]

    async with billing_lock, async_session() as session:
        async with session.begin():
            user = await get_user_by_telegram_id(session, telegram_id)

            if user is None:
                await state.clear()
                await message.answer("Пользователь не найден. Выдача отменена.")
                return

            await grant_gift_days(
                session=session,
                user_id=user.id,
                admin_telegram_id=message.from_user.id,
                days=days,
                reason=reason,
            )

    await state.clear()

    notification_sent = True

    try:
        await message.bot.send_message(
            chat_id=telegram_id,
            text=(
                f"🎁 Тебе выдали {days} подарочных дней подписки!\n\n"
                f"Причина: {reason}"
            ),
        )
    except TelegramAPIError:
        notification_sent = False

    if notification_sent:
        await message.answer(
            f"Готово! Пользователю {telegram_id} выдано {days} подарочных дней.\n"
            "Уведомление доставлено."
        )
    else:
        await message.answer(
            f"Подарочные дни сохранены: {days} дн. для пользователя {telegram_id}.\n"
            "Не удалось доставить уведомление, но операция не потеряна."
        )

@router.callback_query(F.data == "admin_back")
async def admin_back_handler(callback: CallbackQuery):
    if not await has_admin_access(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    is_owner = callback.from_user.id == settings.admin_id
    role = "Главный администратор" if is_owner else "Администратор"

    await callback.message.edit_text(
        f"Панель управления ботом\n\nТвоя роль: {role}",
        reply_markup=get_admin_keyboard(is_owner),
    )

    await callback.answer()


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


@router.message(AdminStates.waiting_for_admin_id, F.text, ~F.text.startswith("/"))
async def admin_add_finish(
    message: Message,
    state: FSMContext,
):
    if message.from_user.id != settings.admin_id:
        await state.clear()
        await message.answer("Эта функция доступна только главному администратору.")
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


@router.message(AdminStates.waiting_for_remove_admin_id, F.text, ~F.text.startswith("/"))
async def admin_remove_finish(
    message: Message,
    state: FSMContext,
):
    if message.from_user.id != settings.admin_id:
        await state.clear()
        await message.answer("Эта функция доступна только главному администратору.")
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