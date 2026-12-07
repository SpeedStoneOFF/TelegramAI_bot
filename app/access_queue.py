"""Очередь периодов доступа. Только расчёты, без базы и Telegram.

Периоды (оплаченные и подарочные) идут строго друг за другом в порядке
получения. У каждого есть kind ("paid" / "gift"), starts_at и ends_at.
"""
from datetime import datetime, timedelta

PAID = "paid"
GIFT = "gift"
ZERO = timedelta(0)


def remaining(period, now: datetime) -> timedelta:
    """Неиспользованная часть периода."""
    return max(ZERO, period.ends_at - max(period.starts_at, now))


def total_remaining(periods, now: datetime, kind: str) -> timedelta:
    return sum((remaining(p, now) for p in periods if p.kind == kind), ZERO)


def queue_end(periods, now: datetime) -> datetime:
    """Момент, с которого начнётся следующий добавленный период."""
    return max([now, *(p.ends_at for p in periods)])


def cut(period, now: datetime, amount: timedelta) -> timedelta:
    """Убирает не более amount из неиспользованной части периода."""
    left = remaining(period, now)
    taken = min(left, amount)

    if taken <= ZERO:
        return ZERO

    if taken == left and period.starts_at >= now:
        # Период ещё не начинался и удаляется целиком.
        period.starts_at = period.ends_at = now
    else:
        period.ends_at -= taken

    return taken


def repack(periods, now: datetime) -> None:
    """Сдвигает будущие периоды так, чтобы между ними не было дыр."""
    live = sorted(
        (p for p in periods if remaining(p, now) > ZERO),
        key=lambda p: (p.starts_at, p.id or 0),
    )
    cursor = now

    for period in live:
        if period.starts_at > now:
            length = period.ends_at - period.starts_at
            period.starts_at = cursor
            period.ends_at = cursor + length
        cursor = period.ends_at


def revoke_gift(periods, now: datetime, amount: timedelta) -> timedelta:
    """Снимает подарочное время, начиная с самого позднего подарка."""
    removed = ZERO

    for period in sorted(periods, key=lambda p: p.starts_at, reverse=True):
        if period.kind == GIFT and removed < amount:
            removed += cut(period, now, amount - removed)

    repack(periods, now)
    return removed


def legacy_queue(now, paid_until, gift_until, dated_payments):
    """Строит очередь из старой схемы (paid_until / gift_until).

    dated_payments: список (payment_id, start, end) невозвращённых платежей.
    Возвращает список (kind, payment_id, starts_at, ends_at).
    Раньше подарок мог накладываться на оплату и пропадать; здесь
    наложения разворачиваются в очередь, поэтому дни не теряются.
    """
    gift_left = max(ZERO, gift_until - now) if gift_until else ZERO
    paid = sorted(
        (item for item in dated_payments if item[2] > now),
        key=lambda item: item[1],
    )
    chunks = []

    if paid:
        head = max(ZERO, paid[0][1] - now)
        head_gift = min(head, gift_left)
        chunks.append((GIFT, None, head_gift))
        # Время до первого платежа, не занятое подарком, было оплачено.
        chunks.append((PAID, None, head - head_gift))
        gift_left -= head_gift
        chunks += [
            (PAID, pid, end - max(start, now)) for pid, start, end in paid
        ]
    elif paid_until and paid_until > now:
        chunks.append((PAID, None, paid_until - now))

    chunks.append((GIFT, None, gift_left))

    result = []
    cursor = now
    for kind, payment_id, length in chunks:
        if length > ZERO:
            result.append((kind, payment_id, cursor, cursor + length))
            cursor += length
    return result
