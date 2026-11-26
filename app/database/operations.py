from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import (
    User,
    Conversation,
    Message,
    ConversationMemory,
)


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
) -> list[dict]:
    """Получает новые сообщения вместе с их ID."""

    result = await session.execute(
        select(Message)
        .where(
            Message.conversation_id == conversation_id,
            Message.id > last_message_id,
        )
        .order_by(Message.id)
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

