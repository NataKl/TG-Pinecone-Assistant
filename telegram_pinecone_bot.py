import os
import time
import uuid
import logging
import json
from typing import Any, Dict, List

from dotenv import load_dotenv
from openai import OpenAI
import telebot

from pinecone_manager import COSINE_SIMILARITY_THRESHOLD, PineconeManager


logger = logging.getLogger("telegram_pinecone_bot")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def setup_logging() -> None:
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    logger.propagate = False

    json_formatter = JsonFormatter()

    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(json_formatter)
    logger.addHandler(console_handler)

    file_handler = logging.FileHandler("bot_logs.json", encoding="utf-8")
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(json_formatter)
    logger.addHandler(file_handler)


def _build_memory_context(memories: List[Any]) -> str:
    context_lines: List[str] = []
    for item in memories:
        metadata = item.get("metadata", {}) if isinstance(item, dict) else getattr(item, "metadata", {})
        score = item.get("score") if isinstance(item, dict) else getattr(item, "score", None)
        text = metadata.get("text")
        if not text:
            continue
        prefix = f"[score={score:.4f}] " if isinstance(score, (float, int)) else ""
        context_lines.append(f"{prefix}{text}")
    return "\n".join(context_lines[:10])


def _extract_matches(query_result: Any) -> List[Any]:
    if isinstance(query_result, dict):
        return query_result.get("matches", []) or []
    return getattr(query_result, "matches", []) or []


def _safe_send(bot: telebot.TeleBot, chat_id: int, text: str) -> None:
    if len(text) <= 4000:
        bot.send_message(chat_id, text)
        return
    for i in range(0, len(text), 4000):
        bot.send_message(chat_id, text[i : i + 4000])


def main() -> None:
    load_dotenv()
    setup_logging()

    telegram_token = os.getenv("TELEGRAM_BOT_TOKEN")
    pinecone_index_name = os.getenv("PINECONE_INDEX_NAME")
    openai_api_key = os.getenv("OPENAI_API_KEY")
    openai_chat_model = os.getenv("OPENAI_CHAT_MODEL", "gpt-4o-mini")
    memory_top_k = int(os.getenv("MEMORY_TOP_K", "5"))
    raw_high_similarity_action = os.getenv("MEMORY_HIGH_SIMILARITY_ACTION", "update")
    similarity_threshold = float(os.getenv("MEMORY_SIMILARITY_THRESHOLD", str(COSINE_SIMILARITY_THRESHOLD)))
    high_similarity_action = (raw_high_similarity_action or "update").strip().lower()
    if high_similarity_action not in {"skip", "update"}:
        logger.warning(
            "Некорректное MEMORY_HIGH_SIMILARITY_ACTION=%r, использую 'update'.",
            raw_high_similarity_action,
        )
        high_similarity_action = "update"

    if not telegram_token:
        raise ValueError("TELEGRAM_BOT_TOKEN is required.")
    if not pinecone_index_name:
        raise ValueError("PINECONE_INDEX_NAME is required.")
    if not openai_api_key:
        raise ValueError("OPENAI_API_KEY is required.")

    bot = telebot.TeleBot(telegram_token)
    llm_client = OpenAI(api_key=openai_api_key)
    memory = PineconeManager(index_name=pinecone_index_name, openai_api_key=openai_api_key)
    logger.info(
        "Конфигурация: index=%s, model=%s, top_k=%s, threshold=%.3f, high_similarity_action=%s",
        pinecone_index_name,
        openai_chat_model,
        memory_top_k,
        similarity_threshold,
        high_similarity_action,
    )

    # Проверка подключения к Pinecone при старте бота.
    try:
        stats = memory.index.describe_index_stats()
        logger.info("Подключение к Pinecone успешно. Stats: %s", stats)
    except Exception:
        logger.exception("Ошибка подключения к Pinecone. Проверьте ключ, index name и сеть.")
        raise

    @bot.message_handler(commands=["start", "help"])
    def handle_start(message: telebot.types.Message) -> None:
        help_text = (
            "Привет! Я бот-помощник с долговременной памятью.\n\n"
            "Как это работает:\n"
            "- Я ищу в памяти похожие факты о вас перед ответом.\n"
            "- Новую информацию сохраняю в Pinecone.\n"
            "- Если информация дублируется (высокое сходство), обновляю или пропускаю.\n\n"
            "Просто отправьте сообщение."
        )
        bot.send_message(message.chat.id, help_text)

    @bot.message_handler(commands=["memory"])
    def handle_memory(message: telebot.types.Message) -> None:
        try:
            user_id = message.from_user.id if message.from_user else message.chat.id
            logger.info("Команда /memory от user_id=%s", user_id)
            query_result = memory.query_by_text(
                text="Ключевые факты о пользователе",
                top_k=memory_top_k,
                filter={"user_id": {"$eq": str(user_id)}},
                include_metadata=True,
                include_values=False,
            )
            matches = _extract_matches(query_result)
            logger.info("/memory: найдено %s записей для user_id=%s", len(matches), user_id)
            if not matches:
                bot.send_message(message.chat.id, "Память пока пустая.")
                return
            memory_text = _build_memory_context(matches)
            _safe_send(bot, message.chat.id, f"Что я помню:\n\n{memory_text}")
        except Exception:
            logger.exception("Ошибка при обработке /memory")
            bot.send_message(message.chat.id, "Ошибка чтения памяти. Попробуйте еще раз.")

    @bot.message_handler(content_types=["text"])
    def handle_text(message: telebot.types.Message) -> None:
        try:
            user_id = message.from_user.id if message.from_user else message.chat.id
            username = message.from_user.username if message.from_user else None
            user_text = (message.text or "").strip()
            if not user_text:
                return
            logger.info("Новое сообщение от user_id=%s, text=%r", user_id, user_text[:200])

            # 1) Сначала читаем релевантную память пользователя
            query_result = memory.query_by_text(
                text=user_text,
                top_k=memory_top_k,
                filter={"user_id": {"$eq": str(user_id)}},
                include_metadata=True,
                include_values=False,
            )
            matches = _extract_matches(query_result)
            memory_context = _build_memory_context(matches)
            logger.info("Поиск памяти user_id=%s: найдено %s фрагментов", user_id, len(matches))

            # 2) Формируем ответ модели с учётом контекста памяти
            system_prompt = (
                "Ты дружелюбный Telegram-ассистент. "
                "Используй память о пользователе только как контекст, не выдумывай факты. "
                "Если данных не хватает, уточняй."
            )
            user_prompt = (
                f"Память о пользователе:\n{memory_context or 'Память пока пустая.'}\n\n"
                f"Новое сообщение пользователя:\n{user_text}"
            )
            completion = llm_client.chat.completions.create(
                model=openai_chat_model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.4,
            )
            assistant_text = completion.choices[0].message.content or "Не получилось сформировать ответ."
            _safe_send(bot, message.chat.id, assistant_text)
            logger.info("Ответ пользователю user_id=%s отправлен", user_id)

            # 3) Сохраняем пользовательское сообщение в память с проверкой сходства
            doc_id = f"user-{user_id}-{uuid.uuid4().hex}"
            user_metadata: Dict[str, Any] = {
                "user_id": str(user_id),
                "username": username or "",
                "role": "user",
                "source": "telegram",
                "timestamp": int(time.time()),
            }
            user_memory_result = memory.save_memory_with_similarity_check(
                doc_id=doc_id,
                text=user_text,
                metadata=user_metadata,
                similarity_threshold=similarity_threshold,
                on_high_similarity=high_similarity_action,
                similarity_filter={
                    "user_id": {"$eq": str(user_id)},
                    "role": {"$eq": "user"},
                },
            )
            logger.info("Сохранение user memory: %s", user_memory_result)

            # 4) (Опционально) сохраняем и ответ ассистента для более связного контекста
            assistant_doc_id = f"assistant-{user_id}-{uuid.uuid4().hex}"
            assistant_metadata: Dict[str, Any] = {
                "user_id": str(user_id),
                "username": username or "",
                "role": "assistant",
                "source": "telegram",
                "timestamp": int(time.time()),
            }
            assistant_memory_result = memory.save_memory_with_similarity_check(
                doc_id=assistant_doc_id,
                text=assistant_text,
                metadata=assistant_metadata,
                similarity_threshold=similarity_threshold,
                on_high_similarity=high_similarity_action,
                similarity_filter={
                    "user_id": {"$eq": str(user_id)},
                    "role": {"$eq": "assistant"},
                },
            )
            logger.info("Сохранение assistant memory: %s", assistant_memory_result)
        except Exception:
            logger.exception("Ошибка в обработчике текстового сообщения")
            bot.send_message(message.chat.id, "Произошла ошибка при обработке сообщения. Попробуйте еще раз.")

    logger.info("Telegram Pinecone assistant bot is running...")
    bot.infinity_polling(skip_pending=True, timeout=30, long_polling_timeout=30)


if __name__ == "__main__":
    main()
