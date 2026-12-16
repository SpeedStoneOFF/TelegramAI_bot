"""Durable journal and retry helpers for Telegram Stars payments/refunds."""

import asyncio
import json
import logging
import os
import re
import tempfile
from pathlib import Path

from aiogram.exceptions import TelegramAPIError
from sqlalchemy import select

from app.billing_lock import billing_lock
from app.database import async_session
from app.database.models import Payment, User
from app.database.operations import (
    get_or_create_user,
    get_pending_refunds,
    register_refunded_payment,
    register_successful_payment,
)

logger = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parents[2]
PAYMENT_JOURNAL_DIR = BASE_DIR / "data" / "pending_payments"

# Блокировки по charge_id защищают один процесс бота от одновременного
# выполнения одного возврата обработчиком и фоновым worker'ом.
_refund_locks: dict[str, asyncio.Lock] = {}
_notification_locks: dict[str, asyncio.Lock] = {}


def _key_lock(locks: dict[str, asyncio.Lock], key: str) -> asyncio.Lock:
    lock = locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        locks[key] = lock
    return lock


def _journal_path(charge_id: str) -> Path:
    safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", charge_id)
    return PAYMENT_JOURNAL_DIR / f"{safe_id}.json"


def persist_successful_payment_event(event: dict) -> Path:
    """Persist Telegram's successful-payment update before touching SQLite."""
    PAYMENT_JOURNAL_DIR.mkdir(parents=True, exist_ok=True)
    destination = _journal_path(event["telegram_payment_charge_id"])
    fd, temporary_name = tempfile.mkstemp(
        prefix=".payment-", suffix=".tmp", dir=PAYMENT_JOURNAL_DIR
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(event, file, ensure_ascii=False)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary_name, destination)
        # Синхронизируем запись каталога, чтобы rename был устойчивее к сбою питания.
        try:
            directory_fd = os.open(PAYMENT_JOURNAL_DIR, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            # Не все файловые системы поддерживают fsync каталога.
            logger.debug("Файловая система не поддерживает fsync каталога журнала")
    except Exception:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise
    return destination


async def apply_payment_event(event: dict) -> bool:
    """Atomically register payment and grant access; safe to call repeatedly."""
    async with billing_lock:
        async with async_session() as session:
            async with session.begin():
                user = await get_or_create_user(
                    session,
                    telegram_id=int(event["telegram_user_id"]),
                    username=event.get("username"),
                )
                return await register_successful_payment(
                    session=session,
                    user_id=user.id,
                    telegram_payment_charge_id=event["telegram_payment_charge_id"],
                    invoice_payload=event["invoice_payload"],
                    amount=int(event["amount"]),
                    currency=event["currency"],
                    subscription_days=int(event["subscription_days"]),
                )


async def process_payment_journal_file(path: Path, bot=None) -> bool:
    try:
        event = json.loads(path.read_text(encoding="utf-8"))
        registered = await apply_payment_event(event)
        # DB commit completed (or payment was already committed): clear journal.
        path.unlink(missing_ok=True)
        if registered and bot is not None:
            try:
                await bot.send_message(
                    int(event["telegram_user_id"]),
                    "Оплата успешно обработана после восстановления работы базы. "
                    f"Тебе начислено {int(event['subscription_days'])} дней подписки. 🎉",
                )
            except Exception:
                logger.exception(
                    "Подписка восстановлена, но уведомление не доставлено: %s",
                    event.get("telegram_payment_charge_id"),
                )
        return True
    except Exception:
        logger.exception("Не удалось восстановить платёж из журнала: %s", path.name)
        return False


async def recover_pending_payment_events(bot=None) -> int:
    """Retry all journaled payments; never double-grants access."""
    if not PAYMENT_JOURNAL_DIR.exists():
        return 0
    recovered = 0
    for path in sorted(PAYMENT_JOURNAL_DIR.glob("*.json")):
        if await process_payment_journal_file(path, bot=bot):
            recovered += 1
    return recovered


async def complete_refund_with_telegram(bot, payment, telegram_id: int) -> bool:
    """Finish one persisted refund intent without concurrent duplicate API calls."""
    charge_id = payment.telegram_payment_charge_id
    async with _key_lock(_refund_locks, charge_id):
        # Перечитываем состояние после получения блокировки: другой обработчик
        # мог уже выполнить возврат, пока этот вызов ожидал.
        async with async_session() as session:
            result = await session.execute(
                select(Payment).where(
                    Payment.telegram_payment_charge_id == charge_id
                )
            )
            current_payment = result.scalar_one_or_none()
            if current_payment is None:
                return False
            if current_payment.is_refunded:
                return True
            if current_payment.refund_status != "pending":
                return False

        try:
            await bot.refund_star_payment(
                user_id=telegram_id,
                telegram_payment_charge_id=charge_id,
            )
        except TelegramAPIError as error:
            if "CHARGE_ALREADY_REFUNDED" not in str(error):
                logger.exception("Не удалось завершить возврат: charge_id=%s", charge_id)
                return False

        try:
            async with billing_lock:
                async with async_session() as session:
                    async with session.begin():
                        await register_refunded_payment(session, charge_id)
            return True
        except Exception:
            logger.exception(
                "Telegram вернул Stars, но локальный возврат не завершён: %s",
                charge_id,
            )
            return False


async def deliver_refund_notification(bot, charge_id: str) -> bool:
    """Deliver a pending refund notice and mark it sent only after Telegram accepts it."""
    async with _key_lock(_notification_locks, charge_id):
        async with async_session() as session:
            result = await session.execute(
                select(Payment, User.telegram_id).join(
                    User, User.id == Payment.user_id
                ).where(Payment.telegram_payment_charge_id == charge_id)
            )
            row = result.first()
            if row is None:
                return False
            payment, telegram_id = row
            if not payment.is_refunded or payment.refund_notification_sent:
                return True
            amount = payment.amount

        try:
            await bot.send_message(
                telegram_id,
                f"Тебе возвращено {amount} ⭐. "
                "Неиспользованные дни этого платежа убраны из подписки.",
            )
        except Exception:
            logger.exception("Не удалось уведомить о возврате: %s", charge_id)
            return False

        try:
            async with async_session() as session:
                async with session.begin():
                    result = await session.execute(
                        select(Payment).where(
                            Payment.telegram_payment_charge_id == charge_id
                        )
                    )
                    payment = result.scalar_one_or_none()
                    if payment is not None:
                        payment.refund_notification_sent = True
            return True
        except Exception:
            # Сообщение уже могло уйти; повторная доставка после сбоя БД
            # возможна, поскольку Telegram sendMessage и SQLite не транзакционны.
            logger.exception("Уведомление доставлено, но статус не сохранён: %s", charge_id)
            return False


async def recover_pending_refunds(bot) -> tuple[int, int]:
    """Retry refund intents left pending by an earlier crash/database outage."""
    async with async_session() as session:
        pending = await get_pending_refunds(session)

    completed = 0
    failed = 0
    for payment, telegram_id in pending:
        if await complete_refund_with_telegram(bot, payment, telegram_id):
            completed += 1
        else:
            failed += 1
    return completed, failed


async def recover_pending_refund_notifications(bot) -> tuple[int, int]:
    """Retry notifications for completed refunds."""
    async with async_session() as session:
        result = await session.execute(
            select(Payment.telegram_payment_charge_id).where(
                Payment.is_refunded.is_(True),
                Payment.refund_notification_sent.is_(False),
            ).order_by(Payment.id)
        )
        charge_ids = list(result.scalars().all())

    sent = 0
    failed = 0
    for charge_id in charge_ids:
        if await deliver_refund_notification(bot, charge_id):
            sent += 1
        else:
            failed += 1
    return sent, failed


async def payment_recovery_worker(bot, interval_seconds: int = 60) -> None:
    """Periodically retries durable payment/refund operations while bot is running."""
    while True:
        try:
            await recover_pending_payment_events(bot=bot)
            completed, failed = await recover_pending_refunds(bot)
            notifications_sent, notifications_failed = (
                await recover_pending_refund_notifications(bot)
            )
            if completed or failed or notifications_sent or notifications_failed:
                logger.info(
                    "Восстановление возвратов: завершено=%s, ошибок=%s, "
                    "уведомлений отправлено=%s, ожидают=%s",
                    completed,
                    failed,
                    notifications_sent,
                    notifications_failed,
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Ошибка фонового восстановления платежей/возвратов")
        await asyncio.sleep(interval_seconds)
