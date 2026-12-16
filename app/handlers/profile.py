
import math
from datetime import datetime, timezone

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message
from sqlalchemy import func, select

from app.config import settings
from app.database import async_session
from app.database.models import AIUsage, Subscription
from app.database.operations import (
    get_access_periods,
    get_daily_requests,
    get_or_create_user,
    is_additional_admin,
)

router = Router()


def _days_left(seconds: float) -> int:
    return max(0, math.ceil(seconds / 86400))


@router.message(Command("profile", "subscription"))
async def profile_handler(message: Message):
    telegram_id = message.from_user.id
    now = datetime.now(timezone.utc)

    async with async_session() as session:
        async with session.begin():
            user = await get_or_create_user(
                session,
                telegram_id=telegram_id,
                username=message.from_user.username,
            )
            user_id = user.id
            periods = await get_access_periods(session, user_id)
            daily_used = await get_daily_requests(session, user_id)
            subscription = await session.scalar(
                select(Subscription).where(Subscription.user_id == user_id)
            )
            is_admin = (
                telegram_id == settings.admin_id
                or await is_additional_admin(session, telegram_id)
            )
            usage_result = await session.execute(
                select(
                    func.coalesce(func.sum(AIUsage.input_tokens), 0),
                    func.coalesce(func.sum(AIUsage.output_tokens), 0),
                    func.coalesce(func.sum(AIUsage.web_search_calls), 0),
                ).where(AIUsage.user_id == user_id)
            )
            total_input, total_output, total_searches = usage_result.one()

    permanent = bool(subscription and subscription.permanent_access)
    paid_seconds = 0.0
    gift_seconds = 0.0

    for period in periods:
        start = max(now, period.starts_at)
        seconds = max(0.0, (period.ends_at - start).total_seconds())
        if period.kind == "paid":
            paid_seconds += seconds
        elif period.kind == "gift":
            gift_seconds += seconds

    all_ends = [period.ends_at for period in periods]
    expiry = max(all_ends) if all_ends else None

    if permanent or is_admin:
        access_text = "Бессрочный административный доступ"
    elif periods:
        access_text = "Активен"
    else:
        access_text = "Не активен"

    if permanent or is_admin:
        limit_text = "Без дневного ограничения"
    else:
        remaining = max(0, settings.daily_request_limit - daily_used)
        limit_text = (
            f"{daily_used}/{settings.daily_request_limit} использовано; "
            f"осталось {remaining}"
        )

    expiry_text = (
        expiry.strftime("%d.%m.%Y %H:%M UTC")
        if expiry else "—"
    )

    text = (
        "👤 Профиль\n\n"
        f"Доступ: {access_text}\n"
        f"Окончание очереди доступа: {expiry_text}\n"
        f"Оплаченные дни в очереди: {_days_left(paid_seconds)}\n"
        f"Подарочные дни в очереди: {_days_left(gift_seconds)}\n\n"
        f"Дневной лимит: {limit_text}\n\n"
        "Использование AI за всё время:\n"
        f"Входные токены: {int(total_input):,}\n"
        f"Выходные токены: {int(total_output):,}\n"
        f"Вызовы веб-поиска: {int(total_searches):,}"
    )

    await message.answer(text)
