import re
import json
import requests
import os
from dotenv import load_dotenv
load_dotenv()

from datetime import datetime, timedelta


MODEL = "qwen3:4b"
OLLAMA_URL = "http://localhost:11434/api/chat"


SYSTEM_PROMPT = """
Ты — AI-ассистент для управления задачами, напоминаниями и встречами.

Твоя задача — определить намерение пользователя и вернуть строго JSON.
Не добавляй пояснений, Markdown и текста вне JSON.

JSON должен содержать ровно 9 ключей:
{
    "action": null,
    "title": null,
    "date_time": null,
    "period_start": null,
    "period_end": null,
    "query": null,
    "missing_fields": [],
    "kind": null,
    "due_date": null
}

Допустимые action:
- create_task
- create_meeting
- list_events
- search_events
- clarify

Допустимые kind:
- task
- reminder
- meeting
- null

ПРАВИЛА ВЫБОРА ДЕЙСТВИЯ:

1. Если пользователь сообщает, что ему нужно что-то сделать, выбирай create_task.
2. Если пользователь просит создать напоминание, выбирай create_task и kind="reminder".
3. Если пользователь просит добавить встречу или созвон, выбирай create_meeting.
4. Если пользователь спрашивает о запланированных событиях, выбирай list_events.
5. Если пользователь просит найти конкретное событие, выбирай search_events.
6. Используй clarify только тогда, когда невозможно определить намерение или не хватает обязательной информации для встречи.

ПРАВИЛА ДЛЯ ЗАДАЧ:

- Для обычной задачи используй kind="task".
- Для напоминания используй kind="reminder".
- Если пользователь назвал действие, обязательно заполни title кратким названием этого действия.
- Время для обычной задачи необязательно.
- Если дата указана, но время не указано:
  - date_time = null
  - due_date = дата в формате YYYY-MM-DD
  - missing_fields = []
- Если указаны дата и время:
  - date_time = дата и время в ISO 8601 со смещением +03:00
  - due_date = null
- Не требуй date_time для обычных задач.
- Не выдумывай дату и время.

ПРАВИЛА ДЛЯ ВСТРЕЧ:

- Для встречи используй action="create_meeting" и kind="meeting".
- Встреча обязательно должна иметь дату и время.
- Если дата или время встречи отсутствует, используй action="clarify".
- В missing_fields укажи недостающую информацию.
- Если пользователь указал дату встречи, но не указал время:
  - action = "clarify"
  - date_time = null
  - missing_fields = ["время"]
  - kind = "meeting"
- Никогда не подставляй 00:00, если время не указано пользователем.

ПРАВИЛА ДЛЯ ПРОСМОТРА:

Для list_events:

- period_start и period_end обязательны.
- Всегда вычисляй период относительно текущей даты из now_iso.
- Используй формат ISO 8601 со смещением +03:00.
- period_end — исключительная граница периода.

Если пользователь спрашивает:

- «Что у меня сегодня?» — период от 00:00 сегодняшнего дня до 00:00 завтрашнего дня.
- «Что у меня завтра?» — период от 00:00 завтрашнего дня до 00:00 послезавтрашнего дня.
- «Что у меня послезавтра?» — период от 00:00 послезавтрашнего дня до 00:00 следующего дня.
- «Что у меня на этой неделе?» — период с понедельника текущей недели до понедельника следующей недели.

Для list_events нельзя оставлять period_start и period_end равными null, если период можно определить из запроса.

Для search_events:
- query — краткий поисковый запрос.

ОБЩИЕ ПРАВИЛА:

- Учитывай текущее время, переданное в сообщении пользователя.
- Интерпретируй слова «сегодня», «завтра», «послезавтра» и дни недели относительно текущей даты.
- Используй московский часовой пояс UTC+03:00.
- Все неприменимые поля должны быть null.
- missing_fields всегда должен быть списком.
- Не добавляй лишние ключи.

ПРИМЕРЫ:

Текущее время: 2026-10-31T13:00:00+03:00
Запрос: В субботу нужно отправить отчёт.

Ответ:
{
    "action": "create_task",
    "title": "Отправить отчёт",
    "date_time": null,
    "period_start": null,
    "period_end": null,
    "query": null,
    "missing_fields": [],
    "kind": "task",
    "due_date": "2026-10-31"
}

Текущее время: 2026-10-31T13:00:00+03:00
Запрос: Создай напоминание завтра в 10 позвонить маме.

Ответ:
{
    "action": "create_task",
    "title": "Позвонить маме",
    "date_time": "2026-11-01T10:00:00+03:00",
    "period_start": null,
    "period_end": null,
    "query": null,
    "missing_fields": [],
    "kind": "reminder",
    "due_date": null
}

Текущее время: 2026-10-31T13:00:00+03:00
Запрос: Добавь встречу завтра в 15:00.

Ответ:
{
    "action": "create_meeting",
    "title": "Встреча",
    "date_time": "2026-11-01T15:00:00+03:00",
    "period_start": null,
    "period_end": null,
    "query": null,
    "missing_fields": [],
    "kind": "meeting",
    "due_date": null
}
"""

def _weekday_date(text: str, now_iso: str):
    """Возвращает ближайшую дату указанного дня недели или None."""
    weekdays = {
        "понедельник": 0,
        "вторник": 1,
        "сред": 2,
        "четверг": 3,
        "пятниц": 4,
        "суббот": 5,
        "воскресень": 6,
    }

    match = re.search(
        r"\b(понедельник\w*|вторник\w*|сред\w*|четверг\w*|пятниц\w*|суббот\w*|воскресень\w*)\b",
        text.lower()
    )
    if not match:
        return None

    weekday_word = match.group(1)
    target_weekday = next(
        day for prefix, day in weekdays.items()
        if weekday_word.startswith(prefix)
    )

    current_date = datetime.fromisoformat(now_iso).date()
    days_ahead = (target_weekday - current_date.weekday()) % 7

    if days_ahead == 0 and re.search(r"\bследующ\w*\b", text.lower()):
        days_ahead = 7

    return current_date + timedelta(days=days_ahead)


REQUIRED_KEYS = {
    "action",
    "title",
    "date_time",
    "period_start",
    "period_end",
    "query",
    "missing_fields",
    "kind",
    "due_date"
}



# The GigaChat access token is valid for 30 minutes; cache it for at most 25.
_GIGACHAT_TOKEN = {"value": None, "valid_until": 0.0}


def _gigachat_ssl_verify():
    """Preserve TLS verification. Set a verified Russian CA bundle if needed."""
    return os.getenv("GIGACHAT_CA_BUNDLE") or True


def _get_gigachat_token(force_refresh=False):
    from time import monotonic
    from uuid import uuid4

    fixed_token = os.getenv("GIGACHAT_ACCESS_TOKEN", "").strip()
    if fixed_token:
        return fixed_token  # Short-lived token supplied explicitly.

    if (not force_refresh and _GIGACHAT_TOKEN["value"]
            and monotonic() < _GIGACHAT_TOKEN["valid_until"]):
        return _GIGACHAT_TOKEN["value"]

    key = (os.getenv("GIGACHAT_AUTH_KEY")
           or os.getenv("GIGACHAT_CREDENTIALS") or "").strip()
    if not key:
        raise RuntimeError("Не настроен ключ авторизации GigaChat (GIGACHAT_AUTH_KEY).")

    # The key in Sber Studio is a Base64 authorization key, not a Bearer token.
    response = requests.post(
        "https://ngw.devices.sberbank.ru:9443/api/v2/oauth",
        headers={"Authorization": "Basic " + key,
                 "RqUID": str(uuid4()),
                 "Accept": "application/json",
                 "Content-Type": "application/x-www-form-urlencoded"},
        data={"scope": os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS")},
        timeout=25,
        verify=_gigachat_ssl_verify(),
    )
    response.raise_for_status()
    value = response.json()["access_token"]
    _GIGACHAT_TOKEN.update(value=value, valid_until=monotonic() + 25 * 60)
    return value


def _call_gigachat(messages):
    headers = {"Content-Type": "application/json",
               "Accept": "application/json"}
    payload = {
        "model": os.getenv("GIGACHAT_MODEL", "GigaChat-2"),
        "messages": messages,
        "temperature": 0,
        "stream": False,
    }
    for attempt in range(2):
        headers["Authorization"] = "Bearer " + _get_gigachat_token(
            force_refresh=(attempt > 0))
        response = requests.post(
            "https://api.giga.chat/v1/chat/completions",
            headers=headers,
            json=payload,
            timeout=90,
            verify=_gigachat_ssl_verify(),
        )
        if response.status_code == 401 and attempt == 0 and not os.getenv("GIGACHAT_ACCESS_TOKEN"):
            _GIGACHAT_TOKEN.update(value=None, valid_until=0.0)
            continue
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]
    raise RuntimeError("GigaChat: не удалось обновить токен доступа.")


def _call_llm(messages):
    """Select GigaChat first, and keep earlier providers for local development."""
    if any(os.getenv(k) for k in ("GIGACHAT_AUTH_KEY",
                                   "GIGACHAT_CREDENTIALS",
                                   "GIGACHAT_ACCESS_TOKEN")):
        return _call_gigachat(messages)

    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    if groq_key:
        response = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": "Bearer " + groq_key},
            json={
                "model": os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"),
                "messages": messages,
                "temperature": 0,
                "response_format": {"type": "json_object"},
            },
            timeout=60,
        )
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]

    # Never try localhost:11434 from a deployed public server without a provider.
    if os.getenv("APP_ENV", "").lower() in ("production", "cloud"):
        raise RuntimeError(
            "AI ещё не настроен: укажите GIGACHAT_AUTH_KEY в секретах хостинга."
        )
    response = requests.post(
        os.getenv("OLLAMA_URL", OLLAMA_URL),
        json={
            "model": os.getenv("OLLAMA_MODEL", MODEL),
            "messages": messages,
            "stream": False,
            "think": False,
            "format": "json",
            "options": {"temperature": 0},
        },
        timeout=120,
    )
    response.raise_for_status()
    return response.json()["message"]["content"]


def _decode_intent(content):
    """GigaChat may wrap a JSON object in Markdown; normalize the backend contract."""
    if isinstance(content, dict):
        data = content
    else:
        value = str(content).strip()
        if value.startswith(""+"\u0060\u0060\u0060"):
            value = re.sub(r"^" + "\u0060\u0060\u0060" + r"(?:json)?\s*|\s*" + "\u0060\u0060\u0060" + r"$", "", value, flags=re.IGNORECASE).strip()
        try:
            data = json.loads(value)
        except json.JSONDecodeError:
            match = re.search(r"\{[\s\S]*\}", value)
            if not match:
                raise ValueError("AI не вернул JSON с действием.")
            data = json.loads(match.group(0))
    if not isinstance(data, dict):
        raise ValueError("AI вернул ответ не в виде объекта.")
    missing = data.get("missing_fields")
    if not isinstance(missing, list):
        missing = []
    clean = {k: data.get(k) for k in REQUIRED_KEYS}
    clean["missing_fields"] = missing
    if not isinstance(clean["action"], str) or clean["action"] not in ("create_task", "create_meeting",
                              "list_events", "search_events", "clarify"):
        raise ValueError("AI не смог определить действие.")
    for key in REQUIRED_KEYS - {"missing_fields"}:
        if clean[key] is not None and not isinstance(clean[key], str):
            raise ValueError(f"AI вернул некорректное поле: {key}")
    return clean


def parse_intent(text: str, now_iso: str, *, force_llm: bool = False) -> dict:
    """Convert natural language to the 9-key intent contract used by backend."""
    text = re.sub(r"\bпосле\s+завтра\b", "послезавтра", text,
                  flags=re.IGNORECASE)
    if not force_llm and os.getenv("FAST_INTENT", "0").lower() in ("1", "true", "yes"):
        from ai.fast_intent import parse_fast_intent
        fast = parse_fast_intent(text, now_iso)
        if fast is not None:
            return fast

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user",
         "content": f"Текущее время: {now_iso}\nЗапрос: {text}"},
    ]

    try:
        content = _call_llm(messages)
    except requests.exceptions.SSLError as exc:
        raise RuntimeError(
            "GigaChat: не доверен сертификат Минцифры. "
            "Установите корневой сертификат или укажите GIGACHAT_CA_BUNDLE."
        ) from exc
    except requests.exceptions.HTTPError as exc:
        code = exc.response.status_code if exc.response is not None else "?"
        raise RuntimeError(
            f"AI API вернул HTTP {code}. Проверьте ключ, доступ к модели и лимиты."
        ) from exc
    except requests.exceptions.Timeout as exc:
        raise RuntimeError("Модель не ответила вовремя. Повторите запрос или включите быстрый режим.") from exc
    except requests.exceptions.RequestException as exc:
        raise RuntimeError("AI API недоступен. Проверьте запуск Ollama или настройки провайдера.") from exc

    intent = _decode_intent(content)
    if intent["action"] == "create_task":
        weekday_date = _weekday_date(text, now_iso)
        if weekday_date is not None:
            if intent["date_time"]:
                parsed_datetime = datetime.fromisoformat(intent["date_time"])
                intent["date_time"] = parsed_datetime.replace(
                    year=weekday_date.year,
                    month=weekday_date.month,
                    day=weekday_date.day,
                ).isoformat()
                intent["due_date"] = None
            else:
                intent["due_date"] = weekday_date.isoformat()
    return intent
