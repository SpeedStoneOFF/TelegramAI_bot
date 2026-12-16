from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc)
    )

    conversations: Mapped[list["Conversation"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan"
    )


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE")
    )
    title: Mapped[str] = mapped_column(String(255), default="Новый диалог")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc)
    )

    user: Mapped["User"] = relationship(back_populates="conversations")
    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan"
    )


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc)
    )

    conversation: Mapped["Conversation"] = relationship(
        back_populates="messages"
    )


class ConversationMemory(Base):
    __tablename__ = "conversation_memories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"),
        unique=True,
    )

    summary: Mapped[str] = mapped_column(Text, default="")
    last_message_id: Mapped[int] = mapped_column(
        Integer,
        default=0,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

class Admin(Base):
    __tablename__ = "admins"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    telegram_id: Mapped[int] = mapped_column(
        BigInteger,
        unique=True,
        index=True,
    )

    added_by: Mapped[int] = mapped_column(BigInteger)

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
    )

class Subscription(Base):
    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        unique=True,
        index=True,
    )

    # Оплаченная подписка
    paid_until: Mapped[datetime | None] = mapped_column(
        DateTime,
        nullable=True,
    )

    # Подарочная подписка
    gift_until: Mapped[datetime | None] = mapped_column(
        DateTime,
        nullable=True,
    )

    # Бессрочный доступ, выданный главным администратором
    permanent_access: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class GiftSubscriptionLog(Base):
    __tablename__ = "gift_subscription_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        index=True,
    )

    admin_telegram_id: Mapped[int] = mapped_column(BigInteger)

    # grant или revoke
    action: Mapped[str] = mapped_column(String(20))

    days: Mapped[int] = mapped_column(Integer)

    reason: Mapped[str] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
    )


class MassGiftOperation(Base):
    __tablename__ = "mass_gift_operations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    # Уникальный идентификатор массовой выдачи
    operation_id: Mapped[str] = mapped_column(
        String(36),
        unique=True,
        index=True,
    )

    admin_telegram_id: Mapped[int] = mapped_column(BigInteger)

    days: Mapped[int] = mapped_column(Integer)

    reason: Mapped[str] = mapped_column(Text)

    # in_progress, completed, failed
    status: Mapped[str] = mapped_column(
        String(20),
        default="in_progress",
    )

    total_users: Mapped[int] = mapped_column(Integer, default=0)

    successful_users: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        nullable=True,
    )


class MassGiftRecipient(Base):
    __tablename__ = "mass_gift_recipients"
    __table_args__ = (
        UniqueConstraint(
            "operation_id",
            "user_id",
            name="uq_mass_gift_operation_user",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    operation_id: Mapped[int] = mapped_column(
        ForeignKey("mass_gift_operations.id", ondelete="CASCADE"),
        index=True,
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        index=True,
    )

    # pending, granted
    status: Mapped[str] = mapped_column(
        String(20),
        default="pending",
    )

    # Отдельный статус уведомления
    notification_sent: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
    )

    granted_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        nullable=True,
    )

class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        index=True,
    )

    # Уникальный идентификатор платежа Telegram
    telegram_payment_charge_id: Mapped[str] = mapped_column(
        String(255),
        unique=True,
    )

    # Уникальная нагрузка счёта
    invoice_payload: Mapped[str] = mapped_column(
        String(255),
        unique=True,
    )

    amount: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(10))

    subscription_days: Mapped[int] = mapped_column(Integer)

    period_start: Mapped[datetime | None] = mapped_column(
        DateTime,
        nullable=True,
    )

    period_end: Mapped[datetime | None] = mapped_column(
        DateTime,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
    )
    is_refunded: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )

    # none, pending, completed — состояние внешнего возврата.
    refund_status: Mapped[str] = mapped_column(
        String(20),
        default="none",
        nullable=False,
    )

    refunded_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        nullable=True,
    )

    # False означает, что уведомление о возврате ещё нужно доставить.
    refund_notification_sent: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

class AccessPeriod(Base):
    """Один период доступа в очереди пользователя."""

    __tablename__ = "access_periods"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    # paid или gift
    kind: Mapped[str] = mapped_column(String(10))
    payment_id: Mapped[int | None] = mapped_column(
        ForeignKey("payments.id"),
        nullable=True,
        index=True,
    )
    starts_at: Mapped[datetime] = mapped_column(DateTime)
    ends_at: Mapped[datetime] = mapped_column(DateTime)


class DailyUsage(Base):
    __tablename__ = "daily_usage"
    __table_args__ = (
        UniqueConstraint("user_id", "day", name="uq_daily_usage_user_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    day: Mapped[str] = mapped_column(String(10))
    requests: Mapped[int] = mapped_column(Integer, default=0)


class AIUsage(Base):
    """Статистика AI API и фактическое списание ProxyAPI в рублях."""

    __tablename__ = "ai_usage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), nullable=True, index=True
    )
    feature: Mapped[str] = mapped_column(String(30), default="chat")
    model: Mapped[str] = mapped_column(String(100))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    web_search_calls: Mapped[int] = mapped_column(Integer, default=0)
    # NULL для старых записей или ответов, где провайдер не вернул сумму.
    actual_cost_rub: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Устаревшее поле оставлено для совместимости со старой SQLite-базой.
    estimated_cost_usd: Mapped[float] = mapped_column(default=0.0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc), index=True
    )


class OutgoingMessage(Base):
    """Очередь исходящих сообщений для повторной доставки в Telegram."""

    __tablename__ = "outgoing_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), index=True
    )
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    text: Mapped[str] = mapped_column(Text)
    entities_json: Mapped[str] = mapped_column(Text, default="[]")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc), index=True
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
