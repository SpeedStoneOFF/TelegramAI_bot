import logging
import uuid

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message, PreCheckoutQuery, LabeledPrice

from app.billing_lock import billing_lock
from app.config import settings
from app.database import async_session
from app.database.operations import (
    get_or_create_user,
    register_successful_payment,
    register_refunded_payment,
)

router = Router()

SUBSCRIPTION_PRICE = 200
SUBSCRIPTION_DAYS = 30


@router.message(Command("buy"))
async def buy_subscription_handler(message: Message):
    payload = (
        f"subscription_30_{message.from_user.id}_{uuid.uuid4().hex}"
    )

    await message.answer_invoice(
        title="Подписка на 30 дней",
        description="30 дней доступа к AI-ассистенту.",
        payload=payload,
        currency="XTR",
        prices=[
            LabeledPrice(
                label="Подписка на 30 дней",
                amount=SUBSCRIPTION_PRICE,
            )
        ],
        provider_token="",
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
    parts = query.invoice_payload.split("_")

    valid_payload = (
        len(parts) == 4
        and parts[0] == "subscription"
        and parts[1] == "30"
        and parts[2].isdigit()
        and int(parts[2]) == query.from_user.id
        and len(parts[3]) == 32
    )

    if (
        not valid_payload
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

    parts = payment_info.invoice_payload.split("_")

    if (
        len(parts) != 4
        or parts[0] != "subscription"
        or parts[1] != "30"
        or not parts[2].isdigit()
        or int(parts[2]) != message.from_user.id
        or len(parts[3]) != 32
        or payment_info.currency != "XTR"
        or payment_info.total_amount != SUBSCRIPTION_PRICE
    ):
        logging.error(
            "Платёж с некорректными данными: user_id=%s charge_id=%s",
            message.from_user.id,
            payment_info.telegram_payment_charge_id,
        )
        await message.answer(
            "Не удалось проверить платёж. Напиши /paysupport."
        )
        return

    try:
        async with billing_lock, async_session() as session:
            async with session.begin():
                user = await get_or_create_user(
                    session,
                    telegram_id=message.from_user.id,
                    username=message.from_user.username,
                )

                registered = await register_successful_payment(
                    session=session,
                    user_id=user.id,
                    telegram_payment_charge_id=(
                        payment_info.telegram_payment_charge_id
                    ),
                    invoice_payload=payment_info.invoice_payload,
                    amount=payment_info.total_amount,
                    currency=payment_info.currency,
                    subscription_days=SUBSCRIPTION_DAYS,
                )

        if registered:
            await message.answer(
                "Оплата успешно получена! 🎉\n\n"
                "Тебе начислено 30 дней подписки."
            )
        else:
            await message.answer(
                "Этот платёж уже был обработан. "
                "Повторное начисление не требуется."
            )

    except Exception:
        logging.exception(
            "Ошибка обработки успешного платежа: user_id=%s charge_id=%s",
            message.from_user.id,
            payment_info.telegram_payment_charge_id,
        )
        await message.answer(
            "Оплата получена, но возникла ошибка при начислении. "
            "Напиши /paysupport."
        )


@router.message(lambda message: message.refunded_payment is not None)
async def refunded_payment_handler(message: Message):
    payment_info = message.refunded_payment

    try:
        async with billing_lock, async_session() as session:
            async with session.begin():
                registered = await register_refunded_payment(
                    session=session,
                    telegram_payment_charge_id=(
                        payment_info.telegram_payment_charge_id
                    ),
                )

        if registered:
            logging.info(
                "Возврат платежа зарегистрирован: %s",
                payment_info.telegram_payment_charge_id,
            )
        else:
            logging.warning(
                "Возврат не зарегистрирован или уже обработан: %s",
                payment_info.telegram_payment_charge_id,
            )

    except Exception:
        logging.exception(
            "Ошибка обработки возврата: charge_id=%s",
            payment_info.telegram_payment_charge_id,
        )
