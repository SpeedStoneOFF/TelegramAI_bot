from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app import access_queue


@dataclass
class Period:
    kind: str
    starts_at: datetime
    ends_at: datetime
    id: int = 1


def test_new_period_is_appended_after_existing_periods():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    first = Period("paid", now, now + timedelta(days=30))
    second_start = access_queue.queue_end([first], now)

    assert second_start == first.ends_at


def test_gift_revocation_does_not_touch_paid_period():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    paid = Period("paid", now, now + timedelta(days=30), 1)
    gift = Period("gift", now + timedelta(days=30), now + timedelta(days=40), 2)

    removed = access_queue.revoke_gift(
        [paid, gift], now, timedelta(days=5)
    )

    assert removed == timedelta(days=5)
    assert paid.ends_at == now + timedelta(days=30)
    assert gift.ends_at == now + timedelta(days=35)


def test_legacy_migration_preserves_overlapping_gift_and_paid_time():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    paid_start = now + timedelta(days=5)
    paid_end = now + timedelta(days=35)

    queue = access_queue.legacy_queue(
        now,
        paid_end,
        now + timedelta(days=10),
        [(7, paid_start, paid_end)],
    )

    assert sum((end - start for _, _, start, end in queue), timedelta()) == timedelta(days=35)
    assert all(queue[i][3] == queue[i + 1][2] for i in range(len(queue) - 1))
