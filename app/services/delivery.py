import asyncio
import json
import logging
from datetime import datetime, timezone

from aiogram import Bot
from aiogram.types import MessageEntity
from sqlalchemy import select

from app.database import async_session
from app.database.models import OutgoingMessage

logger = logging.getLogger(__name__)
_delivery_lock = asyncio.Lock()
MAX_TELEGRAM_TEXT = 3500


def _utf16_length(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2


def build_message_chunks(
    text: str,
    citations: list[tuple[int, int, str]] | None = None,
) -> list[dict]:
    """Делит ответ на безопасные части и переводит цитаты в Telegram entities."""
    citations = citations or []
    chunks = []
    start = 0

    while start < len(text):
        end = min(start + MAX_TELEGRAM_TEXT, len(text))
        for citation_start, citation_end, _ in citations:
            if citation_start < end < citation_end and citation_start >= start:
                end = citation_end

        entities = []
        for citation_start, citation_end, url in citations:
            if start <= citation_start < citation_end <= end:
                entities.append({
                    "type": "text_link",
                    "offset": _utf16_length(text[start:citation_start]),
                    "length": _utf16_length(text[citation_start:citation_end]),
                    "url": url,
                })

        chunks.append({"text": text[start:end], "entities": entities})
        start = end

    return chunks or [{"text": "Не удалось сформировать ответ.", "entities": []}]


async def deliver_pending_messages(
    bot: Bot,
    user_id: int | None = None,
    limit: int = 50,
) -> int:
    """Отправляет pending-сообщения; ошибки оставляет для повторной попытки."""
    sent_count = 0
    async with _delivery_lock:
        async with async_session() as session:
            query = (
                select(OutgoingMessage.id, OutgoingMessage.chat_id,
                       OutgoingMessage.text, OutgoingMessage.entities_json)
                .where(OutgoingMessage.status == "pending")
                .order_by(OutgoingMessage.id)
                .limit(limit)
            )
            if user_id is not None:
                query = query.where(OutgoingMessage.user_id == user_id)
            rows = (await session.execute(query)).all()

        for row_id, chat_id, text, entities_json in rows:
            try:
                raw_entities = json.loads(entities_json or "[]")
                entities = [MessageEntity(**item) for item in raw_entities]
                await bot.send_message(
                    chat_id=chat_id,
                    text=text,
                    entities=entities or None,
                )
            except Exception as exc:
                async with async_session() as session:
                    current = await session.get(OutgoingMessage, row_id)
                    if current is not None and current.status == "pending":
                        current.attempts += 1
                        current.last_error = str(exc)[:2000]
                    await session.commit()
                logger.warning(
                    "Не удалось доставить исходящее сообщение id=%s; "
                    "оно останется в очереди: %s",
                    row_id, exc,
                )
                break
            else:
                async with async_session() as session:
                    current = await session.get(OutgoingMessage, row_id)
                    if current is not None and current.status == "pending":
                        current.status = "sent"
                        current.sent_at = datetime.now(timezone.utc)
                        current.last_error = None
                    await session.commit()
                sent_count += 1
    return sent_count

async def delivery_worker(bot: Bot, interval: int = 10) -> None:
    """Периодически повторяет доставку сохранённых сообщений."""
    while True:
        try:
            await deliver_pending_messages(bot)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Ошибка фоновой доставки сообщений")
        await asyncio.sleep(interval)
