import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


# Определяем корневую папку проекта
BASE_DIR = Path(__file__).resolve().parent.parent

# Загружаем переменные из .env
load_dotenv(BASE_DIR / ".env")


@dataclass(frozen=True)
class Settings:
    bot_token: str
    openai_api_key: str
    openai_model: str
    admin_id: int
    openai_base_url: str
    support_contact: str
    daily_request_limit: int


def get_settings() -> Settings:
    bot_token = os.getenv("BOT_TOKEN")
    openai_api_key = os.getenv("OPENAI_API_KEY")
    openai_model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
    admin_id = os.getenv("ADMIN_ID")

    if not admin_id or not admin_id.isdigit():
        raise ValueError("Не найден или некорректен ADMIN_ID в файле .env")

    if not bot_token:
        raise ValueError("Не найден BOT_TOKEN в файле .env")

    if not openai_api_key:
        raise ValueError("Не найден OPENAI_API_KEY в файле .env")

    daily_limit = os.getenv("DAILY_REQUEST_LIMIT", "100")

    if not daily_limit.isdigit() or int(daily_limit) < 1:
        raise ValueError("DAILY_REQUEST_LIMIT должен быть положительным числом")

    return Settings(
        bot_token=bot_token,
        openai_api_key=openai_api_key,
        openai_model=openai_model,
        admin_id=int(admin_id),
        openai_base_url=os.getenv("OPENAI_BASE_URL") or "https://api.proxyapi.ru/v1",
        support_contact=os.getenv("SUPPORT_CONTACT", "").strip(),
        daily_request_limit=int(daily_limit),
    )


settings = get_settings()
