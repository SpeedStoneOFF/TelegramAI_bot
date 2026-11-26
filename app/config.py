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

    return Settings(
        bot_token=bot_token,
        openai_api_key=openai_api_key,
        openai_model=openai_model,
        admin_id=int(admin_id),
    )


settings = get_settings()
