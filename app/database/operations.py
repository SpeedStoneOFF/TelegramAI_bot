from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from datetime import datetime, timedelta, timezone

from app.database.models import (
    User,
    Conversation,
    Message,
    ConversationMemory,
    Admin,
    Subscription,
    GiftSubscriptionLog,
    MassGiftOperation,
    MassGiftRecipient,
    Payment,
)


import uuid


async def get_or_create_user(
    session: AsyncSession,
    telegram_id: int,
    username: str | None,
) -> User:
    """Находит пользователя или создаёт нового."""

    result = await session.execute(
        select(User).where(User.telegram_id == telegram_id)
    )
    user = result.scalar_one_or_none()

    if user is None:
        user = User(
            telegram_id=telegram_id,
            username=username,
        )
        session.add(user)
        await session.flush()
    else:
        user.username = username

    return user


async def get_or_create_conversation(
    session: AsyncSession,
    user_id: int,
) -> Conversation:
    """Находит существующий диалог или создаёт новый."""

    result = await session.execute(
        select(Conversation)
        .where(Conversation.user_id == user_id)
        .order_by(Conversation.id)
    )
    conversation = result.scalars().first()

    if conversation is None:
        conversation = Conversation(user_id=user_id)
        session.add(conversation)
        await session.flush()

    return conversation


async def save_message(
    session: AsyncSession,
    conversation_id: int,
    role: str,
    content: str,
) -> Message:
    """Сохраняет сообщение в истории диалога."""

    message = Message(
        conversation_id=conversation_id,
        role=role,
        content=content,
    )

    session.add(message)
    await session.flush()

    return message


async def get_conversation_history(
    session: AsyncSession,
    conversation_id: int,
) -> list[dict[str, str]]:
    """Получает последние 20 сообщений для передачи AI."""

    result = await session.execute(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.id.desc())
        .limit(20)
    )

    messages = result.scalars().all()

    return [
        {
            "role": message.role,
            "content": message.content,
        }
        for message in reversed(messages)
    ]



async def get_conversation_memory(
    session: AsyncSession,
    conversation_id: int,
) -> tuple[str, int]:
    """Получает долгосрочную память и ID последнего обработанного сообщения."""

    result = await session.execute(
        select(ConversationMemory).where(
            ConversationMemory.conversation_id == conversation_id
        )
    )

    memory = result.scalar_one_or_none()

    if memory is None:
        memory = ConversationMemory(
            conversation_id=conversation_id,
            summary="",
            last_message_id=0,
        )
        session.add(memory)
        await session.flush()

    return memory.summary, memory.last_message_id




async def save_conversation_memory(
    session: AsyncSession,
    conversation_id: int,
    summary: str,
    last_message_id: int,
) -> None:
    """Сохраняет долгосрочную память и ID последнего обработанного сообщения."""

    result = await session.execute(
        select(ConversationMemory).where(
            ConversationMemory.conversation_id == conversation_id
        )
    )

    memory = result.scalar_one_or_none()

    if memory is None:
        memory = ConversationMemory(
            conversation_id=conversation_id,
            summary=summary,
            last_message_id=last_message_id,
        )
        session.add(memory)
    else:
        memory.summary = summary
        memory.last_message_id = last_message_id

    await session.flush()




async def get_new_messages_for_memory(
    session: AsyncSession,
    conversation_id: int,
    last_message_id: int,
    limit: int = 20,
) -> list[dict]:
    """Получает ограниченную пачку новых сообщений вместе с их ID."""

    result = await session.execute(
        select(Message)
        .where(
            Message.conversation_id == conversation_id,
            Message.id > last_message_id,
        )
        .order_by(Message.id)
        .limit(limit)
    )

    messages = result.scalars().all()

    return [
        {
            "id": message.id,
            "role": message.role,
            "content": message.content,
        }
        for message in messages
    ]

async def is_additional_admin(
    session: AsyncSession,
    telegram_id: int,
) -> bool:
    """Проверяет, является ли пользователь дополнительным администратором."""

    result = await session.execute(
        select(Admin).where(Admin.telegram_id == telegram_id)
    )

    return result.scalar_one_or_none() is not None


async def add_admin(
    session: AsyncSession,
    telegram_id: int,
    added_by: int,
) -> bool:
    """Добавляет нового администратора."""

    if await is_additional_admin(session, telegram_id):
        return False

    admin = Admin(
        telegram_id=telegram_id,
        added_by=added_by,
    )

    session.add(admin)
    await session.flush()

    return True


async def get_admins(session: AsyncSession) -> list[Admin]:
    """Возвращает список дополнительных администраторов."""

    result = await session.execute(
        select(Admin).order_by(Admin.created_at)
    )

    return list(result.scalars().all())


async def remove_admin(
    session: AsyncSession,
    telegram_id: int,
) -> bool:
    """Удаляет дополнительного администратора."""

    result = await session.execute(
        select(Admin).where(Admin.telegram_id == telegram_id)
    )

    admin = result.scalar_one_or_none()

    if admin is None:
        return False

    await session.delete(admin)
    await session.flush()

    return True

def get_utc_now() -> datetime:
    """Возвращает текущее время в UTC."""
    return datetime.now(timezone.utc)


def normalize_datetime(value: datetime | None) -> datetime | None:
    """Приводит дату из SQLite к UTC с часовым поясом."""
    if value is None:
        return None

    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)


async def get_or_create_subscription(
    session: AsyncSession,
    user_id: int,
) -> Subscription:
    """Находит подписку пользователя или создаёт запись."""

    result = await session.execute(
        select(Subscription).where(
            Subscription.user_id == user_id
        )
    )

    subscription = result.scalar_one_or_none()

    if subscription is None:
        subscription = Subscription(user_id=user_id)
        session.add(subscription)
        await session.flush()

    return subscription


async def has_subscription_access(
    session: AsyncSession,
    user_id: int,
    telegram_id: int,
    is_owner: bool = False,
) -> bool:
    """Проверяет наличие доступа к боту."""

    if is_owner:
        return True

    if await is_additional_admin(session, telegram_id):
        return True

    result = await session.execute(
        select(Subscription).where(
            Subscription.user_id == user_id
        )
    )

    subscription = result.scalar_one_or_none()

    if subscription is None:
        return False

    if subscription.permanent_access:
        return True

    now = get_utc_now()

    paid_until = normalize_datetime(subscription.paid_until)
    gift_until = normalize_datetime(subscription.gift_until)

    return (
        (paid_until is not None and paid_until > now)
        or
        (gift_until is not None and gift_until > now)
    )


async def grant_gift_days(
    session: AsyncSession,
    user_id: int,
    admin_telegram_id: int,
    days: int,
    reason: str,
) -> None:
    """Начисляет подарочные дни."""

    if days <= 0:
        raise ValueError("Количество дней должно быть больше нуля.")

    subscription = await get_or_create_subscription(
        session,
        user_id,
    )

    now = get_utc_now()
    gift_until = normalize_datetime(subscription.gift_until)

    start_date = max(now, gift_until) if gift_until else now

    subscription.gift_until = start_date + timedelta(days=days)

    log = GiftSubscriptionLog(
        user_id=user_id,
        admin_telegram_id=admin_telegram_id,
        action="grant",
        days=days,
        reason=reason,
    )

    session.add(log)
    await session.flush()



async def revoke_gift_days(
    session: AsyncSession,
    user_id: int,
    admin_telegram_id: int,
    days: int,
    reason: str,
) -> int:
    """Снимает подарочные дни, не затрагивая оплаченную подписку."""

    if days <= 0:
        raise ValueError("Количество дней должно быть больше нуля.")

    subscription = await get_or_create_subscription(
        session,
        user_id,
    )

    now = get_utc_now()
    gift_until = normalize_datetime(subscription.gift_until)

    if gift_until is None or gift_until <= now:
        actual_days = 0
        subscription.gift_until = now
    else:
        remaining = gift_until - now
        actual_days = min(
            days,
            (remaining.total_seconds() + 86400 - 1) // 86400,
        )
        actual_days = int(actual_days)

        subscription.gift_until = max(
            now,
            gift_until - timedelta(days=days),
        )

    if actual_days > 0:
        log = GiftSubscriptionLog(
            user_id=user_id,
            admin_telegram_id=admin_telegram_id,
            action="revoke",
            days=actual_days,
            reason=reason,
        )

        session.add(log)

    await session.flush()

    return actual_days


async def get_user_by_telegram_id(
    session: AsyncSession,
    telegram_id: int,
) -> User | None:
    """Находит пользователя по Telegram ID."""

    result = await session.execute(
        select(User).where(User.telegram_id == telegram_id)
    )

    return result.scalar_one_or_none()

async def get_subscription(
    session: AsyncSession,
    user_id: int,
) -> Subscription | None:
    result = await session.execute(
        select(Subscription).where(
            Subscription.user_id == user_id
        )
    )

    return result.scalar_one_or_none()

async def set_permanent_access(
    session: AsyncSession,
    user_id: int,
    enabled: bool,
) -> Subscription:
    """Выдаёт или снимает отдельно установленный бессрочный доступ."""

    subscription = await get_or_create_subscription(
        session,
        user_id,
    )

    subscription.permanent_access = enabled

    await session.flush()

    return subscription

async def get_all_users(session: AsyncSession) -> list[User]:
    """Возвращает всех зарегистрированных пользователей."""

    result = await session.execute(
        select(User).order_by(User.id)
    )

    return list(result.scalars().all())


async def create_mass_gift_operation(
    session: AsyncSession,
    admin_telegram_id: int,
    days: int,
    reason: str,
    total_users: int,
) -> MassGiftOperation:
    """Создаёт новую массовую операцию и список получателей."""

    operation = MassGiftOperation(
        operation_id=str(uuid.uuid4()),
        admin_telegram_id=admin_telegram_id,
        days=days,
        reason=reason,
        total_users=total_users,
        status="in_progress",
    )

    session.add(operation)
    await session.flush()

    result = await session.execute(
        select(User.id).order_by(User.id)
    )
    user_ids = result.scalars().all()

    for user_id in user_ids:
        session.add(
            MassGiftRecipient(
                operation_id=operation.id,
                user_id=user_id,
                status="pending",
            )
        )

    await session.flush()

    return operation



async def process_mass_gift_recipient(
    session: AsyncSession,
    recipient_id: int,
    operation: MassGiftOperation,
) -> bool:
    # Атомарно забираем получателя в обработку.
    result = await session.execute(
        update(MassGiftRecipient)
        .where(
            MassGiftRecipient.id == recipient_id,
            MassGiftRecipient.status == "pending",
        )
        .values(status="processing")
    )

    # Если запись уже обрабатывается или начислена — пропускаем.
    if result.rowcount != 1:
        return False

    recipient = await session.get(MassGiftRecipient, recipient_id)

    if recipient is None:
        return False

    await grant_gift_days(
        session,
        user_id=recipient.user_id,
        admin_telegram_id=operation.admin_telegram_id,
        days=operation.days,
        reason=operation.reason,
    )

    recipient.status = "granted"
    recipient.granted_at = get_utc_now()
    operation.successful_users += 1

    await session.flush()
    return True

async def get_pending_mass_gift_recipients(
    session: AsyncSession,
    operation_id: int,
) -> list[MassGiftRecipient]:
    """Возвращает получателей, которым ещё не начислены дни."""

    result = await session.execute(
        select(MassGiftRecipient)
        .where(
            MassGiftRecipient.operation_id == operation_id,
            MassGiftRecipient.status == "pending",
        )
        .order_by(MassGiftRecipient.id)
    )

    return list(result.scalars().all())


async def get_mass_gift_operation(
    session: AsyncSession,
    operation_id: str,
) -> MassGiftOperation | None:
    """Находит массовую операцию по её уникальному ID."""

    result = await session.execute(
        select(MassGiftOperation).where(
            MassGiftOperation.operation_id == operation_id
        )
    )

    return result.scalar_one_or_none()


async def get_unfinished_mass_gift_operations(
    session: AsyncSession,
) -> list[MassGiftOperation]:
    """Возвращает все незавершённые массовые операции."""

    result = await session.execute(
        select(MassGiftOperation)
        .where(
            MassGiftOperation.status == "in_progress"
        )
        .order_by(MassGiftOperation.id)
    )

    return list(result.scalars().all())



async def complete_mass_gift_operation(
    session: AsyncSession,
    operation_id: int,
) -> bool:
    operation = await session.get(MassGiftOperation, operation_id)

    if operation is None:
        return False

    result = await session.execute(
        select(MassGiftRecipient.id)
        .where(
            MassGiftRecipient.operation_id == operation_id,
            (
                    (MassGiftRecipient.status != "granted")
                    | (MassGiftRecipient.notification_sent == False)
            ),
        )
        .limit(1)
    )

    # Если остался хотя бы один необработанный получатель,
    # операцию пока нельзя завершать.
    if result.scalar_one_or_none() is not None:
        return False

    operation.status = "completed"
    operation.completed_at = get_utc_now()

    await session.flush()
    return True


async def get_pending_mass_gift_notifications(
    session: AsyncSession,
    operation_id: int,
) -> list[MassGiftRecipient]:
    """Возвращает получателей, которым нужно отправить уведомление."""

    result = await session.execute(
        select(MassGiftRecipient)
        .where(
            MassGiftRecipient.operation_id == operation_id,
            MassGiftRecipient.status == "granted",
            MassGiftRecipient.notification_sent.is_(False),
        )
        .order_by(MassGiftRecipient.id)
    )

    return list(result.scalars().all())



async def mark_mass_gift_notification_sent(
    session: AsyncSession,
    recipient_id: int,
) -> bool:
    """Отмечает успешную отправку уведомления."""

    recipient = await session.get(
        MassGiftRecipient,
        recipient_id,
    )

    if recipient is None or recipient.status != "granted":
        return False

    recipient.notification_sent = True

    await session.flush()

    return True

async def get_mass_gift_recipient_telegram_id(
    session: AsyncSession,
    recipient_id: int,
) -> int | None:
    result = await session.execute(
        select(User.telegram_id)
        .join(
            MassGiftRecipient,
            MassGiftRecipient.user_id == User.id,
        )
        .where(MassGiftRecipient.id == recipient_id)
    )

    return result.scalar_one_or_none()

async def register_successful_payment(
    session: AsyncSession,
    user_id: int,
    telegram_payment_charge_id: str,
    invoice_payload: str,
    amount: int,
    currency: str,
    subscription_days: int,
) -> bool:
    """Сохраняет платёж и начисляет оплаченные дни только один раз."""

    existing_payment = await session.execute(
        select(Payment).where(
            (Payment.telegram_payment_charge_id == telegram_payment_charge_id)
            | (Payment.invoice_payload == invoice_payload)
        )
    )

    if existing_payment.scalar_one_or_none() is not None:
        return False

    payment = Payment(
        user_id=user_id,
        telegram_payment_charge_id=telegram_payment_charge_id,
        invoice_payload=invoice_payload,
        amount=amount,
        currency=currency,
        subscription_days=subscription_days,
    )

    session.add(payment)

    subscription = await get_or_create_subscription(
        session,
        user_id,
    )

    now = get_utc_now()
    paid_until = normalize_datetime(subscription.paid_until)
    gift_until = normalize_datetime(subscription.gift_until)

    start_date = now

    if paid_until and paid_until > start_date:
        start_date = paid_until

    if gift_until and gift_until > start_date:
        start_date = gift_until

    end_date = start_date + timedelta(days=subscription_days)

    payment.period_start = start_date
    payment.period_end = end_date

    subscription.paid_until = end_date

    await session.flush()

    return True


async def register_refunded_payment(
    session: AsyncSession,
    telegram_payment_charge_id: str,
) -> bool:
    result = await session.execute(
        select(Payment).where(
            Payment.telegram_payment_charge_id == telegram_payment_charge_id
        )
    )
    payment = result.scalar_one_or_none()

    if payment is None or payment.is_refunded:
        return False

    now = normalize_datetime(get_utc_now())
    period_start = normalize_datetime(payment.period_start)
    period_end = normalize_datetime(payment.period_end)

    payment.is_refunded = True
    payment.refunded_at = get_utc_now()

    # Старые платежи без сохранённых периодов нельзя пересчитать точно.
    if period_start is None or period_end is None:
        return True

    # Определяем, сколько оплаченного времени ещё не использовано.
    if now <= period_start:
        unused_duration = period_end - period_start
    elif now < period_end:
        unused_duration = period_end - now
    else:
        unused_duration = None

    if unused_duration is not None:
        # Сдвигаем последующие оплаченные периоды назад.
        result = await session.execute(
            select(Payment).where(
                Payment.user_id == payment.user_id,
                Payment.is_refunded.is_(False),
                Payment.period_start >= payment.period_end,
            )
        )

        later_payments = result.scalars().all()

        for later_payment in later_payments:
            if later_payment.period_start is not None:
                later_payment.period_start = (
                    normalize_datetime(later_payment.period_start)
                    - unused_duration
                )

            if later_payment.period_end is not None:
                later_payment.period_end = (
                    normalize_datetime(later_payment.period_end)
                    - unused_duration
                )

    # Пересчитываем оплаченный срок по оставшимся платежам.
    result = await session.execute(
        select(Payment).where(
            Payment.user_id == payment.user_id,
            Payment.is_refunded.is_(False),
            Payment.period_end.is_not(None),
        )
    )

    active_payments = result.scalars().all()

    subscription = await get_or_create_subscription(
        session,
        payment.user_id,
    )

    remaining_periods = [
        normalize_datetime(item.period_end)
        for item in active_payments
    ]

    subscription.paid_until = (
        max(remaining_periods) if remaining_periods else now
    )

    return True