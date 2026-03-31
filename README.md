# Telegram Pinecone Assistant

Telegram-бот с долговременной памятью в Pinecone.

Бот:
- общается с пользователем в Telegram;
- ищет релевантную память перед ответом;
- сохраняет новые сообщения в векторную БД;
- определяет дубликаты/вариации по косинусному сходству;
- пишет логи в `bot_logs.json` в формате JSON Lines.

## Структура проекта

- `telegram_pinecone_bot.py` — основной бот на `pyTelegramBotAPI`
- `pinecone_manager.py` — менеджер чтения/записи в Pinecone
- `bot_logs.json` — лог-файл (создается при запуске)
- `requirement.txt` — зависимости проекта

## Требования

- Python 3.10+ (рекомендуется 3.11)
- Telegram Bot Token
- Pinecone API key + созданный index
- OpenAI API key

## Установка

1. Создайте и активируйте виртуальное окружение:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

2. Установите зависимости:

```powershell
pip install -r requirement.txt
```

## Переменные окружения

Создайте `.env` в корне проекта:

```env
TELEGRAM_BOT_TOKEN=your_telegram_bot_token
PINECONE_API_KEY=your_pinecone_api_key
PINECONE_INDEX_NAME=your_index_name
OPENAI_API_KEY=your_openai_api_key

# Опционально
OPENAI_CHAT_MODEL=gpt-4o-mini
MEMORY_TOP_K=5
MEMORY_SIMILARITY_THRESHOLD=0.85
MEMORY_HIGH_SIMILARITY_ACTION=update
```

### Пояснение параметров памяти

- `MEMORY_SIMILARITY_THRESHOLD`:
  - `score < threshold` → новая информация, сохраняется;
  - `score >= threshold` → дубликат/вариация.
- `MEMORY_HIGH_SIMILARITY_ACTION`:
  - `skip` — не сохранять;
  - `update` — обновить ближайший слот памяти.

## Запуск

```powershell
python telegram_pinecone_bot.py
```

После старта бот:
- проверяет подключение к Pinecone через `describe_index_stats()`;
- начинает polling Telegram;
- логирует все ключевые действия в консоль и `bot_logs.json`.

## Как устроена память

1. При новом сообщении бот ищет похожие записи в Pinecone.
2. Формирует ответ LLM с учетом найденного контекста.
3. Сохраняет сообщение пользователя с проверкой сходства.
4. Сохраняет ответ ассистента с проверкой сходства.

Для предотвращения перезаписи между ролями:
- поиск ближайшего `best_id` выполняется с фильтром по `user_id` и `role`;
- `user` обновляет только `user`, `assistant` обновляет только `assistant`.

## Логи

Файл `bot_logs.json` хранится в формате JSON Lines (по одной JSON-записи на строку).

Пример:

```json
{"timestamp":"2026-03-31T18:56:30","level":"INFO","logger":"telegram_pinecone_bot","message":"Сохранение user memory: {...}"}
```

## Полезные команды

- Проверка, что бот помнит пользователя: команда `/memory` в Telegram.
- Очистка памяти (через Python): используйте методы `delete_by_ids`, `delete_by_filter`, `delete_all` из `PineconeManager`.

## Типовые проблемы

- `PINECONE_INDEX_NAME is required`  
  Не задана переменная окружения `PINECONE_INDEX_NAME`.

- `OPENAI_API_KEY is required`  
  Не задан ключ OpenAI.

- `on_high_similarity must be either 'skip' or 'update'`  
  Неверное значение `MEMORY_HIGH_SIMILARITY_ACTION`; используйте только `skip` или `update`.

- В IDE warning `Import "pinecone" could not be resolved`  
  Обычно выбран не тот интерпретатор Python. Переключите IDE на `venv`.
