import logging
import uuid

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
)

from app.billing_lock import billing_lock
from app.config import settings
from app.database import async_session
from app.database.operations import register_refunded_payment
from app.services.payment_recovery import (
    apply_payment_event,
    persist_successful_payment_event,
)

router = Router()

SUBSCRIPTION_PRICE = 200
SUBSCRIPTION_DAYS = 30
BUY_SUBSCRIPTION_CALLBACK = "buy_subscription"


def _valid_payment_payload(payload: str, telegram_user_id: int) -> bool:
    parts = payload.split("_")
    return (
        len(parts) == 4
        and parts[0] == "subscription"
        and parts[1] == str(SUBSCRIPTION_DAYS)
        and parts[2].isdigit()
        and int(parts[2]) == telegram_user_id
        and len(parts[3]) == 32
        and all(char in "0123456789abcdef" for char in parts[3].lower())
    )


async def _send_subscription_invoice(message: Message, telegram_user_id: int):
    payload = (
        f"subscription_{SUBSCRIPTION_DAYS}_"
        f"{telegram_user_id}_{uuid.uuid4().hex}"
    )

    await message.answer_invoice(
        title=f"Подписка на {SUBSCRIPTION_DAYS} дней",
        description=(
            f"Стоимость: {SUBSCRIPTION_PRICE} Telegram Stars. "
            f"Доступ к AI-ассистенту на {SUBSCRIPTION_DAYS} дней. "
            f"Дневной лимит: {settings.daily_request_limit} запросов."
        ),
        payload=payload,
        currency="XTR",
        prices=[
            LabeledPrice(
                label=f"Подписка на {SUBSCRIPTION_DAYS} дней",
                amount=SUBSCRIPTION_PRICE,
            )
        ],
        provider_token="",
    )


@router.message(Command("buy"))
async def buy_subscription_handler(message: Message):
    await _send_subscription_invoice(message, message.from_user.id)


@router.callback_query(lambda callback: callback.data == BUY_SUBSCRIPTION_CALLBACK)
async def buy_subscription_callback_handler(callback: CallbackQuery):
    if not isinstance(callback.message, Message):
        await callback.answer(
            "Не удалось открыть счёт. Используй команду /buy.",
            show_alert=True,
        )
        return

    await callback.answer()
    await _send_subscription_invoice(
        callback.message,
        callback.from_user.id,
    )


@router.message(Command("paysupport"))
async def pay_support_handler(message: Message):
    contact = settings.support_contact
    await message.answer(
        f"По вопросам оплаты напиши: {contact}"
        if contact
        else "Контакт поддержки пока не указан. Попробуй позже."
    )


@router.pre_checkout_query()
async def pre_checkout_handler(query: PreCheckoutQuery):
    if (
        not _valid_payment_payload(query.invoice_payload, query.from_user.id)
        or query.currency != "XTR"
        or query.total_amount != SUBSCRIPTION_PRICE
    ):
        await query.answer(
            ok=False,
            error_message="Некорректные данные оплаты.",
        )
        return

    await query.answer(ok=True)


@router.message(lambda message: message.successful_payment is not None)
async def successful_payment_handler(message: Message):
    payment_info = message.successful_payment
    charge_id = payment_info.telegram_payment_charge_id

    if (
        not _valid_payment_payload(
            payment_info.invoice_payload,
            message.from_user.id,
        )
        or payment_info.currency != "XTR"
        or payment_info.total_amount != SUBSCRIPTION_PRICE
    ):
        logging.error(
            "Платёж с некорректными данными: user_id=%s charge_id=%s",
            message.from_user.id,
            charge_id,
        )
        await message.answer(
            "Платёж получен, но его данные не прошли проверку. "
            "Обратись в поддержку через /paysupport."
        )
        return

    # Сначала сохраняем само событие на диск. Если SQLite временно недоступна,
    # событие останется в журнале и будет повторно обработано при запуске.
    event = {
        "telegram_user_id": message.from_user.id,
        "username": message.from_user.username,
        "telegram_payment_charge_id": charge_id,
        "invoice_payload": payment_info.invoice_payload,
        "amount": payment_info.total_amount,
        "currency": payment_info.currency,
        "subscription_days": SUBSCRIPTION_DAYS,
    }

    try:
        journal_path = persist_successful_payment_event(event)
    except Exception:
        logging.exception(
            "Не удалось сохранить событие оплаты в локальный журнал: %s",
            charge_id,
        )
        await message.answer(
            "Оплата получена, но сейчас не удалось сохранить подтверждение. "
            "Пожалуйста, не оплачивай повторно и обратись через /paysupport."
        )
        return

    try:
        registered = await apply_payment_event(event)
    except Exception:
        # Журнал намеренно не удаляем: следующий запуск повторит начисление.
        logging.exception(
            "Платёж оставлен в очереди восстановления: user_id=%s charge_id=%s",
            message.from_user.id,
            charge_id,
        )
        await message.answer(
            "Оплата получена. Начисление временно задерживается из-за сбоя. "
            "Повторно оплачивать подписку не нужно — бот автоматически "
            "повторит обработку."
        )
        return

    try:
        journal_path.unlink(missing_ok=True)
    except OSError:
        # Повторная обработка безопасна: уникальный charge_id не даст начислить
        # подписку второй раз.
        logging.exception("Не удалось удалить обработанный журнал оплаты: %s", charge_id)

    # Уведомление находится отдельно от транзакции начисления подписки.
    try:
        if registered:
            await message.answer(
                "Оплата успешно получена! 🎉\\n\\n"
                f"Тебе начислено {SUBSCRIPTION_DAYS} дней подписки."
            )
        else:
            await message.answer(
                "Этот платёж уже был обработан. Повторное начисление не требуется."
            )
    except Exception:
        logging.exception(
            "Подписка обработана, но уведомление не доставлено: charge_id=%s",
            charge_id,
        )


@router.message(lambda message: message.refunded_payment is not None)
async def refunded_payment_handler(message: Message):
    payment_info = message.refunded_payment
    charge_id = payment_info.telegram_payment_charge_id

    try:
        async with billing_lock, async_session() as session:
            async with session.begin():
                registered = await register_refunded_payment(
                    session=session,
                    telegram_payment_charge_id=charge_id,
                )

        if registered:
            logging.info("Возврат платежа зарегистрирован: %s", charge_id)
        else:
            logging.warning(
                "Возврат не зарегистрирован или уже обработан: %s", charge_id
            )
    except Exception:
        logging.exception("Ошибка обработки входящего возврата: charge_id=%s", charge_id)
