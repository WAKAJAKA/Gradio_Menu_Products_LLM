"""Модуль для обработки запросов к LLM — генерация рецепта."""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

from dotenv import load_dotenv

logger = logging.getLogger(__name__)
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)

# Ищем .env относительно этого файла, а не текущей папки
_env_path = Path(__file__).parent / ".env"
if _env_path.exists():
    load_dotenv(_env_path, override=True)
    logger.info(".env загружен: %s", _env_path)
else:
    logger.warning(".env не найден: %s", _env_path)

# ---------------------------------------------------------------------------
# Вспомогательная функция: LLM_API_URL ↔ LLM_BASE_URL
# ---------------------------------------------------------------------------


def _get_env(name: str, fallback: str) -> str:
    """Читает переменную окружения, поддерживая псевдонимы имён.

    Например, ``_get_env("LLM_API_URL", "...")`` сначала ищет ``LLM_API_URL``,
    затем ``LLM_BASE_URL`` — так что .env может использовать любой из них.
    """
    aliases = {
        "LLM_API_URL": ("LLM_BASE_URL",),
        "LLM_BASE_URL": ("LLM_API_URL",),
    }
    for alias in aliases.get(name, ()):
        value = os.getenv(alias)
        if value:
            return value
    return os.getenv(name, fallback)


# ---------------------------------------------------------------------------
# Конфигурация
# ---------------------------------------------------------------------------

DEFAULT_API_URL = _get_env("LLM_API_URL", "http://localhost:8000/v1/chat/completions")
# Гарантируем, что URL заканчивается на /chat/completions
if not DEFAULT_API_URL.endswith("/chat/completions"):
    DEFAULT_API_URL = DEFAULT_API_URL.rstrip("/") + "/chat/completions"
DEFAULT_MODEL = os.getenv("LLM_MODEL", "gigacode/GigaCode")
API_KEY = os.getenv("LLM_API_KEY", "")
FOLDER_ID = os.getenv("LLM_FOLDER_ID", "")

# Полное имя модели: gpt://{folder_id}/yandexgpt-5.1
if FOLDER_ID and not DEFAULT_MODEL.startswith("gpt://"):
    DEFAULT_MODEL = f"gpt://{FOLDER_ID}/{DEFAULT_MODEL}"


# ---------------------------------------------------------------------------
# Кастомное исключение
# ---------------------------------------------------------------------------


class APIError(Exception):
    """Ошибка взаимодействия с LLM API.

    Атрибуты
    --------
    retryable : bool
        Можно ли безопасно повторить запрос.
    """

    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.message = message
        self.retryable = retryable


# ---------------------------------------------------------------------------
# Сообщения об ошибках
# ---------------------------------------------------------------------------

ERR_AUTH = "Не настроен доступ к сервису."
ERR_LIMIT = "Превышен лимит запросов или закончились средства."
ERR_TOO_LONG = "Текст запроса слишком длинный. Сократите его."
ERR_SERVER = "Сервис временно недоступен. Попробуйте позже."
ERR_NETWORK = "Не удалось получить ответ. Попробуйте ещё раз."
ERR_BROKEN_JSON = "Получен некорректный ответ от сервера."
ERR_EMPTY = "Пустой ответ модели. Попробуйте переформулировать вопрос."
ERR_FILTERED = "Запрос отклонён системой фильтрации контента."

# ---------------------------------------------------------------------------
# Внутренние константы
# ---------------------------------------------------------------------------

VALID_FORMATS = ("Список продуктов", "Список + шаги")

SYSTEM_PROMPT = (
    "Ты — кулинарный помощник. Ты пишешь рецепты на русском языке. "
    "Если передано название блюда или список продуктов — напиши рецепт в запрошенном формате. "
    "Если передано не блюдо и не продукты — не выдумывай рецепт, а кратко попроси уточнить название блюда или список продуктов."
)


# ---------------------------------------------------------------------------
# Формирование промпта
# ---------------------------------------------------------------------------


def build_recipe_prompt(
    dish: str,
    people: int,
    output_format: str,
) -> str:
    """Собирает текстовый промпт для LLM.

    Параметры
    ---------
    dish : str
        Название блюда.
    people : int
        Количество порций (число).
    output_format : str
        Один из ``("Список продуктов", "Список + шаги")``.

    Возвращает
    ----------
    str
        Готовый промпт.
    """
    if output_format == "Список + шаги":
        format_instruction = (
            "Обязательно добавь от 5 до 8 коротких шагов приготовления. "
            "Каждый шаг — одно предложение."
        )
    else:
        format_instruction = "Пиши только ингредиенты, без шагов приготовления."

    return (
        f"Инструкция: Напиши рецепт для {dish} строго на {people} "
        f"{pluralize_person(people)}.\n\n"
        f"Формат ответа: {output_format}.\n\n"
        f"{format_instruction}\n\n"
        "Структура ответа:\n"
        "1. Список продуктов (по строке на продукт, с указанием количества).\n"
        "2. Если выбран формат «Список + шаги», после продуктов добавь "
        "раздел «Шаги приготовления» с пронумерованными пунктами (5–8)."
    )


# ---------------------------------------------------------------------------
# Демо-ответ
# ---------------------------------------------------------------------------


def _demo_response(dish: str, people: int, output_format: str) -> str:
    """Демо-ответ, когда LLM API недоступен."""
    products = [
        f"{50 * people} г муки",
        f"{3 * people} яйца",
        f"{200 * people} мл молока",
        f"{100 * people} г сливочного масла",
        f"{50 * people} г сахара",
        "Щепотка соли",
    ]

    if output_format == "Список + шаги":
        steps = [
            "Смешайте муку, сахар и щепотку соли.",
            "Добавьте яйца и перемешайте.",
            "Влейте молоко, перемешайте до однородности.",
            f"Добавьте {100 * people} г растопленного сливочного масла.",
            "Дайте тесту постоять 10 минут.",
            "Обжаривайте на горячей сковороде по 1–2 минуты с каждой стороны.",
            "Подавайте с любимыми начинками.",
        ]
        return (
            f"**{dish}** — {people} {pluralize_person(people)}\n\n"
            f"**Продукты:**\n" + "\n".join(f"- {p}" for p in products) + "\n\n"
            "**Шаги приготовления:**\n"
            + "\n".join(f"{i + 1}. {s}" for i, s in enumerate(steps))
        )
    else:
        return (
            f"**{dish}** — {people} {pluralize_person(people)}\n\n"
            f"**Продукты:**\n" + "\n".join(f"- {p}" for p in products)
        )


# ---------------------------------------------------------------------------
# Вызов к LLM
# ---------------------------------------------------------------------------


def call_llm(prompt: str, system: str = SYSTEM_PROMPT) -> str:
    """Делает запрос к LLM через REST API с обработкой ошибок.

    Параметры
    ---------
    prompt : str
        Пользовательский промпт.
    system : str
        Системная инструкция.

    Возвращает
    ----------
    str
        Текст ответа модели.

    Raises
    ------
    APIError
        С соответствующим сообщением и флагом ``retryable``.
    """
    try:
        import httpx
    except ImportError:
        raise APIError(
            "Модуль httpx не установлен. Установите: pip install httpx",
            retryable=False,
        )

    payload = {
        "model": DEFAULT_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.7,
        "max_tokens": 2048,
    }

    headers = {"Content-Type": "application/json"}
    if API_KEY:
        headers["Authorization"] = f"Api-Key {API_KEY}"
    if FOLDER_ID:
        headers["OpenAI-Project"] = FOLDER_ID

    logger.debug("URL:   %s", DEFAULT_API_URL)
    logger.debug("model: %s", DEFAULT_MODEL)
    logger.debug("key:   %s", API_KEY[:10] + "..." if API_KEY else "(пусто)")
    if FOLDER_ID:
        logger.debug("folder: %s", FOLDER_ID)

    # --- 4xx — маппинг по коду, без повторов ---
    def _on_4xx(status_code: int) -> APIError:
        if status_code == 429:
            return APIError(ERR_LIMIT, retryable=False)
        if status_code == 400:
            return APIError(ERR_TOO_LONG, retryable=False)
        if status_code in (401, 403, 404):
            return APIError(ERR_AUTH, retryable=False)
        # остальные 4xx
        return APIError(ERR_AUTH, retryable=False)

    # --- 5xx — один повтор с задержкой ---
    def _on_5xx(status_code: int) -> APIError:
        return APIError(ERR_SERVER, retryable=True)

    # --- таймаут / сеть — один повтор с задержкой ---
    def _on_network(exc: Exception) -> APIError:
        return APIError(ERR_NETWORK, retryable=True)

    # --- пустой / битый ответ / фильтр ---
    def _on_empty(resp) -> str | APIError:
        try:
            data = resp.json()
        except ValueError:
            return APIError(ERR_BROKEN_JSON, retryable=False)

        # content_filter — OpenAI-совместимый формат
        choice = data.get("choices", [{}])[0]
        finish_reason = choice.get("finish_reason")
        if finish_reason == "content_filter":
            return APIError(ERR_FILTERED, retryable=False)

        # пустой / битый ответ
        try:
            content = choice.get("message", {}).get("content", "")
            if not content or not content.strip():
                return APIError(ERR_EMPTY, retryable=False)
            return content.strip()
        except (KeyError, IndexError):
            return APIError(ERR_EMPTY, retryable=False)

    # ---------- основная логика с retry ----------
    max_retries = 1  # максимум 1 повтор для retryable-ошибок

    for attempt in range(max_retries + 1):
        try:
            resp = httpx.post(
                DEFAULT_API_URL,
                json=payload,
                headers=headers,
                timeout=60,
            )

            # --- 4xx / 5xx ---
            if resp.status_code >= 400:
                logger.error("HTTP %d — %s", resp.status_code, resp.text[:500])
                err = (
                    _on_4xx(resp.status_code)
                    if resp.status_code < 500
                    else _on_5xx(resp.status_code)
                )
                if attempt < max_retries and err.retryable:
                    time.sleep(2)
                    continue
                raise err

            # --- успешный ответ: проверяем контент ---
            content = _on_empty(resp)
            if isinstance(content, APIError):
                raise content
            return content  # str

        except httpx.HTTPStatusError as exc:
            # raise_for_status() мог выбросить HTTPStatusError
            status = exc.response.status_code
            err = _on_4xx(status) if status < 500 else _on_5xx(status)
            if attempt < max_retries and err.retryable:
                time.sleep(2)
                continue
            raise err

        except (
            httpx.ConnectTimeout,
            httpx.ReadTimeout,
            httpx.ConnectError,
            httpx.ReadError,
            httpx.RemoteProtocolError,
        ) as exc:
            logger.exception("Сетевая ошибка при запросе к LLM")
            err = _on_network(exc)
            if attempt < max_retries and err.retryable:
                time.sleep(1)
                continue
            raise err

        except APIError:
            # уже сформированная APIError — пробрасываем без изменений
            raise

        except Exception:  # noqa: BLE001
            # непредвиденная ошибка httpx
            raise APIError(
                "Не удалось получить ответ. Попробуйте ещё раз.",
                retryable=True,
            )

    # Теоретически недостижимо (цикл всегда return или raise),
    # но необходимо для проверки типов.
    raise APIError("Не удалось получить ответ. Попробуйте ещё раз.", retryable=True)


# ---------------------------------------------------------------------------
# Обработчик высокого уровня
# ---------------------------------------------------------------------------


def handle_recipe_api(
    dish: str,
    people: str,
    output_format: str,
) -> str:
    """Обработчик вызова API рецепта.

    Параметры
    ---------
    dish : str
        Название блюда.
    people : str
        Количество людей (число).
    output_format : str
        ``"Список продуктов"`` или ``"Список + шаги"``.

    Возвращает
    ----------
    str
        Сформированный рецепт. Если LLM API недоступен — возвращает демо-ответ.

    Raises
    ------
    ValueError
        Если ``output_format`` невалиден или ``people`` не является числом.
    """
    dish = dish.strip()
    if not dish:
        return "Введите название блюда или рецепт."

    if output_format not in VALID_FORMATS:
        raise ValueError(
            f"Недопустимый формат: {output_format!r}. "
            f"Допустимые: {', '.join(VALID_FORMATS)}"
        )

    try:
        people_count = int(people)
        if people_count < 1:
            raise ValueError
    except (ValueError, TypeError):
        return "Количество людей должно быть корректным целым числом."

    prompt = build_recipe_prompt(dish, people_count, output_format)

    try:
        result = call_llm(prompt)
    except APIError as exc:
        return f"⚠️ {exc.message}"

    return result


# ---------------------------------------------------------------------------
# Утилиты
# ---------------------------------------------------------------------------


def pluralize_person(n: int) -> str:
    """Возвращает склонение слова «человек» для числа ``n``."""
    if n == 1:
        return "человека"
    mod10 = n % 10
    mod100 = n % 100
    if mod10 == 1 and mod100 != 11:
        return "человека"
    if 2 <= mod10 <= 4 and not 12 <= mod100 <= 14:
        return "человека"
    return "человек"


# ---------------------------------------------------------------------------
# CLI-точка входа (для тестирования)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Генерация рецепта через LLM")
    parser.add_argument("dish", help="Название блюда")
    parser.add_argument("people", type=int, help="Количество человек")
    parser.add_argument(
        "format",
        choices=VALID_FORMATS,
        default="Список продуктов",
        help="Формат вывода",
    )
    args = parser.parse_args()

    print(handle_recipe_api(args.dish, args.people, args.format))
