import asyncio
from contextlib import asynccontextmanager


# Для каждого пользователя храним блокировку и число ожидающих/активных
# обработчиков. Запись удаляется после завершения последнего обработчика.
_user_locks: dict[int, tuple[asyncio.Lock, int]] = {}


@asynccontextmanager
async def acquire_user_lock(user_id: int):
    """Сериализует операции пользователя и очищает неиспользуемые блокировки."""
    entry = _user_locks.get(user_id)

    if entry is None:
        lock = asyncio.Lock()
        users = 0
    else:
        lock, users = entry

    # Между чтением и записью нет await: в рамках event loop это атомарно.
    _user_locks[user_id] = (lock, users + 1)
    acquired = False

    try:
        await lock.acquire()
        acquired = True
        yield
    finally:
        if acquired:
            lock.release()

        current = _user_locks.get(user_id)
        if current is not None and current[0] is lock:
            remaining = current[1] - 1
            if remaining <= 0 and not lock.locked():
                _user_locks.pop(user_id, None)
            else:
                _user_locks[user_id] = (lock, remaining)
