"""Форти — ассистент по рабочему пространству ForteOn.

Раньше «Форти» был набором почтовых вызовов: он умел искать адресата и
черновик письма. Этого мало. Менеджер спрашивает «что нового по ЭКСПОЦ»,
«какие задачи горят», «напомни, о чём договорились с Чернильцевым» — и хочет
ответ по данным CRM, а не по почтовому ящику.

Модуль даёт три вещи:

* ``GET  /forti/overview`` — что вообще видит Форти: сколько клиентов,
  проектов, открытых задач и обязательств.
* ``GET  /forti/search`` — поиск по клиентам, контактам, проектам, договорам,
  счетам, задачам, заметкам и документам. Поля совпадают с
  ``/workspace-search``, поэтому ссылки в интерфейсе одинаковые.
* ``POST /forti/ask`` — свободный вопрос: сначала поиск по словам вопроса,
  затем ограниченный снимок данных и ответ модели.

Два принципиальных ограничения:

1. Модель никогда не получает всю базу и не придумывает данные. Если ответа
   нет в снимке — она обязана так и сказать.
2. Форти отвечает и без модели. Если провайдер молчит, возвращаем список
   найденного: молчащий ассистент хуже простого перечня.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Any, Iterable

import httpx
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..deps import get_current_user
from ..models import (
    PERSONAL_PLAN_TYPE,
    Client,
    ClientContact,
    Commitment,
    Contract,
    Document,
    Invoice,
    Note,
    Project,
    Task,
    User,
    utcnow,
)
from ..services.ai import _strip_json as _extract_json
from .clients import fold

router = APIRouter(prefix="/forti", tags=["forti"])
log = logging.getLogger("forteon.forti")

# Ответ модели — текст плюс, если просят, черновик письма. 2200 токенов
# хватает на абзац и короткое письмо, а reasoning-модели укладываются в бюджет.
ANSWER_TOKENS = 2200
# Снимок данных для модели: ~4 тысячи токенов русского текста. Больше не
# нужно — ответ становится невнятным, а счёт за токены растёт.
CONTEXT_LIMIT = 12_000
# Сколько совпадений показываем. Двадцати хватает, чтобы понять картину,
# и достаточно мало, чтобы не забить контекст модели.
MATCH_LIMIT = 8
# Предохранитель от полного сканирования: в рабочем пространстве тысячи
# записей, но если база вырастет на порядок, поиск не должен вставать.
SCAN_LIMIT = 4000

# Служебные слова вопроса: по ним искать в CRM бессмысленно, а «найди» или
# «покажи» иначе совпадут с любым названием.
STOP_WORDS = frozenset(
    """а без более бы был была были было быть в вам вас весь во вот все всего
    всех вы где да даже для до его ее ей ему если есть еще же за здесь и из или
    им их к как какая какие какой когда кто куда ли либо мне может мы на над надо
    нам нас наш не него нее нет ни них но ну о об однако он она они оно от очень
    по под при про с сам свой себе себя так также такой там те тем то того тоже
    той только том ты у уж уже чего чей чем что чтобы чья эта эти это этого этой
    этом этот я найди найти покажи показать скажи расскажи напиши составь подготовь
    отправь дай подскажи нужно хочу можно пожалуйста привет здравствуй
    нового новое новые последние последнее сейчас вообще там тут вроде""".split()
)

# Какие сущности ищем. Кортеж: вид, модель, название-для-заголовка, вкладка
# карточки клиента, поля для сравнения. Порядок важен: клиенты и проекты
# нужнее заметок, а MATCH_LIMIT обрезает именно хвост.
SOURCES = (
    ("client", Client, Client.name, "", (
        ("Название", Client.name), ("Юрлицо", Client.legal_name), ("ИНН", Client.tax_id),
    )),
    ("project", Project, Project.name, "projects", (
        ("Проект", Project.name), ("Адрес", Project.location),
    )),
    ("contact", ClientContact, ClientContact.name, "overview", (
        ("Контакт", ClientContact.name), ("Телефон", ClientContact.phone),
        ("Почта", ClientContact.email),
    )),
    ("contract", Contract, Contract.number, "projects", (
        ("Номер договора", Contract.number),
    )),
    ("invoice", Invoice, Invoice.number, "finance", (
        ("Номер счёта", Invoice.number),
    )),
    ("task", Task, Task.title, "tasks", (
        ("Задача", Task.title), ("Описание", Task.description),
    )),
    ("note", Note, Note.body, "overview", (
        ("Заметка", Note.body),
    )),
    ("document", Document, Document.filename, "documents", (
        ("Файл", Document.filename),
    )),
)

# Куда смотреть за client_id, когда совпала не сама карточка клиента.
CLIENT_ID_MODEL = {
    "contact": ClientContact,
    "project": Project,
    "contract": Contract,
    "invoice": Invoice,
    "task": Task,
    "note": Note,
    "document": Document,
}


class Question(BaseModel):
    """Свободный вопрос Форти."""

    text: str = Field(min_length=1, max_length=2000)


def _keywords(text: str) -> list[str]:
    """Значимые слова вопроса — по ним ищем в CRM.

    Отбрасываем служебные слова и всё короче трёх букв: по «по» найдётся
    половина базы, и совпадения перестанут что-либо значить. Фамилии и
    названия объектов длиннее, поэтому не теряются.
    """
    words = re.findall(r"[А-Яа-яЁёA-Za-z0-9@._-]{3,}", text)
    seen: list[str] = []
    for word in words:
        normalized = fold(word.strip("._-"))
        if len(normalized) < 3 or normalized in STOP_WORDS or normalized in seen:
            continue
        seen.append(normalized)
    return seen[:6]


def _scope(user: User) -> list:
    """Границы видимости: свои клиенты, администратору — все."""
    conditions = [Client.deleted_at.is_(None), Client.type != PERSONAL_PLAN_TYPE]
    if user.role != "admin":
        conditions.append(Client.owner_id == user.id)
    return conditions


def _count(db: Session, user: User, model, *conditions) -> int:
    """Считает записи внутри области видимости, всегда через join на Client."""
    query = select(model.id).select_from(model).join(Client, Client.id == model.client_id)
    return len(list(db.execute(query.where(*_scope(user), *conditions).limit(SCAN_LIMIT))))


def _snippet(value: str | None, needle: str, width: int = 120) -> str:
    """Короткий фрагмент вокруг совпадения — для заметок и описаний задач."""
    text = " ".join((value or "").split())
    if not text:
        return ""
    position = fold(text).find(needle)
    if position < 0:
        return text[:width]
    start = max(0, position - width // 3)
    end = min(len(text), start + width)
    return f"{'…' if start else ''}{text[start:end]}{'…' if end < len(text) else ''}"


def _matches(db: Session, user: User, terms: list[str], limit: int = MATCH_LIMIT) -> list[dict[str, Any]]:
    """Поиск по всем сущностям сразу.

    Перебираем не SQL-запросом с LIKE (SQLite не понимает кириллицу без
    casefold), а в Python — как в ``/workspace-search``. Записей тысячи,
    скорость приемлемая, зато поиск не зависит от регистра и «ё»/«е».
    """
    if not terms:
        return []

    owned = _scope(user)
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for kind, model, title, tab, fields in SOURCES:
        query = select(
            model.id, Client.id, Client.name, title, *(column for _, column in fields),
        ).select_from(model)
        if model is not Client:
            query = query.join(Client, Client.id == model.client_id)
            query = query.where(model.deleted_at.is_(None))
        query = query.where(*owned).limit(SCAN_LIMIT)

        for entity_id, client_id, client_name, title_value, *values in db.execute(
            query.order_by(title, model.id)
        ):
            key = f"{kind}:{entity_id}"
            if key in seen:
                continue
            for (field, _), value in zip(fields, values):
                haystack = fold(value)
                needle = next((term for term in terms if term in haystack), "")
                if not needle:
                    continue
                shown = value
                label = title_value or client_name
                if kind == "note":
                    shown = _snippet(value, needle)
                    label = client_name
                elif field in ("Описание", "Заметка"):
                    shown = _snippet(value, needle)
                if not shown:
                    continue
                results.append({
                    "id": key,
                    "kind": kind,
                    "label": label,
                    "client_name": client_name,
                    "client_id": client_id,
                    "matched_field": field,
                    "matched_value": shown,
                    "href": (
                        f"/clients/{client_id}?tab={tab}#{kind}-{entity_id}"
                        if tab else f"/clients/{client_id}"
                    ),
                })
                seen.add(key)
                break
        if len(results) >= limit:
            break
    return results[:limit]


def _recipients(db: Session, user: User, terms: list[str]) -> list[dict[str, str]]:
    """Адреса, которые можно подставить в письмо.

    Держим отдельно от поиска: у большинства контактов почты нет, и
    смешивать «нашёл клиента» с «нашёл адрес» — значит обещать письмо,
    которое некуда слать.
    """
    owned = _scope(user)
    collected: list[dict[str, str]] = []
    for model, kind in ((ClientContact, "contact"), (Project, "project")):
        query = (
            select(model.name, model.email, Client.name)
            .select_from(model)
            .join(Client, Client.id == model.client_id)
            .where(*owned, model.deleted_at.is_(None), model.email.is_not(None))
            .limit(SCAN_LIMIT)
        )
        for name, address, client_name in db.execute(query):
            haystack = fold(f"{name} {address} {client_name}")
            if terms and not any(term in haystack for term in terms):
                continue
            collected.append({
                "name": name,
                "email": address,
                "client_name": client_name,
                "source": kind,
            })
    deduplicated: dict[str, dict[str, str]] = {}
    for entry in collected:
        deduplicated.setdefault(entry["email"].casefold(), entry)
    return list(deduplicated.values())[:20]


def _client_ids(db: Session, matches: Iterable[dict[str, Any]]) -> list[str]:
    """Клиенты, которых касаются совпадения: их покажем модели подробно."""
    ids: list[str] = []
    for match in matches:
        client_id = match.get("client_id")
        if not client_id:
            model = CLIENT_ID_MODEL.get(str(match["kind"]))
            entity_id = str(match["id"]).split(":", 1)[-1]
            if model is not None:
                found = db.execute(select(model.client_id).where(model.id == entity_id)).first()
                client_id = found[0] if found else None
        if client_id and client_id not in ids:
            ids.append(client_id)
    return ids[:6]


def _money(value: Any) -> str:
    """Сумма в читаемом виде: 1 250 000 ₽ вместо 1250000.0000."""
    try:
        return f"{float(value):,.0f} ₽".replace(",", " ")
    except (TypeError, ValueError):
        return ""


def _client_brief(db: Session, client: Client) -> list[str]:
    """Компактное описание клиента: проекты, суммы, задачи, обязательства."""
    lines = [f"Клиент «{client.name}» (статус {client.status})"]
    if client.legal_name and client.legal_name != client.name:
        lines.append(f"  юрлицо: {client.legal_name}")
    if client.tax_id:
        lines.append(f"  ИНН: {client.tax_id}")

    contacts = db.execute(
        select(ClientContact.name, ClientContact.position, ClientContact.phone, ClientContact.email)
        .where(ClientContact.client_id == client.id, ClientContact.deleted_at.is_(None))
        .order_by(ClientContact.is_primary.desc(), ClientContact.name)
        .limit(4)
    ).all()
    for name, position, phone, email in contacts:
        parts = [part for part in (position, phone, email) if part]
        lines.append(f"  контакт: {name}" + (f" — {', '.join(parts)}" if parts else ""))

    projects = db.execute(
        select(Project.name, Project.status, Project.stage_group, Project.location,
               Project.planned_revenue, Project.estimated_cost)
        .where(Project.client_id == client.id, Project.deleted_at.is_(None))
        .order_by(Project.name)
        .limit(6)
    ).all()
    for name, status, stage, location, revenue, cost in projects:
        parts = [f"статус {status}"]
        if stage:
            parts.append(f"этап {stage}")
        if location:
            parts.append(location)
        if revenue is not None:
            parts.append(f"план {_money(revenue)}")
        if cost is not None:
            parts.append(f"себестоимость {_money(cost)}")
        lines.append(f"  проект «{name}»: " + ", ".join(parts))

    tasks = db.execute(
        select(Task.title, Task.due_date, Task.priority, Task.actor)
        .where(Task.client_id == client.id, Task.deleted_at.is_(None), Task.status == "open")
        .order_by(Task.due_date.is_(None), Task.due_date)
        .limit(6)
    ).all()
    for title, due, priority, actor in tasks:
        when = f"до {due.isoformat()}" if due else "без срока"
        who = "ждём клиента" if actor == "client" else "на нас"
        lines.append(f"  открытая задача: {title} ({when}, {who}, приоритет {priority})")

    commitments = db.execute(
        select(Commitment.description, Commitment.due_date, Commitment.promised_by)
        .where(Commitment.client_id == client.id, Commitment.deleted_at.is_(None),
               Commitment.status == "open")
        .order_by(Commitment.due_date.is_(None), Commitment.due_date)
        .limit(4)
    ).all()
    for description, due, promised_by in commitments:
        when = f"до {due.isoformat()}" if due else "без срока"
        side = "клиент обещал" if promised_by == "client" else "мы обещали"
        lines.append(f"  обязательство: {side} — {description} ({when})")

    notes = db.execute(
        select(Note.body, Note.created_at)
        .where(Note.client_id == client.id, Note.deleted_at.is_(None))
        .order_by(Note.created_at.desc())
        .limit(2)
    ).all()
    for body, created_at in notes:
        text = " ".join((body or "").split())
        if text:
            lines.append(f"  заметка {created_at.date().isoformat()}: {text[:220]}")

    return lines


def _context(db: Session, user: User, matches: list[dict[str, Any]]) -> str:
    """Снимок данных для модели: по найденным клиентам либо общий обзор."""
    lines: list[str] = []
    client_ids = _client_ids(db, matches)
    clients: list[Client] = []
    if client_ids:
        clients = list(db.scalars(
            select(Client).where(Client.id.in_(client_ids))
        ))
    if not clients:
        clients = list(db.scalars(
            select(Client)
            .where(*_scope(user))
            .order_by(Client.updated_at.desc())
            .limit(8)
        ))

    for client in clients:
        lines.extend(_client_brief(db, client))
        lines.append("")

    # Блок сроков добавляем всегда, а не только когда совпадений нет.
    # Иначе на вопрос «какие задачи горят» в снимок попадают только карточки
    # клиентов, которых коснулись совпадения, и дат в снимке не оказывается —
    # модель честно отвечает «задач со сроками нет», хотя они есть.
    today = utcnow().date()
    horizon = today + timedelta(days=14)
    upcoming = db.execute(
        select(Task.title, Task.due_date, Client.name)
        .select_from(Task)
        .join(Client, Client.id == Task.client_id)
        .where(*_scope(user), Task.deleted_at.is_(None), Task.status == "open",
               Task.due_date.is_not(None), Task.due_date <= horizon)
        .order_by(Task.due_date)
        .limit(12)
    ).all()
    if upcoming:
        # Подпись честная: фильтр берёт всё со сроком не позже горизонта,
        # включая просроченное. Назвать это «задачами на две недели» значит
        # подтолкнуть модель назвать просрочку будущим сроком.
        lines.append(f"Открытые задачи со сроком до {horizon.isoformat()} (включая просроченные):")
        for title, due, client_name in upcoming:
            lines.append(f"  {due.isoformat()}: {title} — {client_name}")
        lines.append("")

    overdue = db.execute(
        select(Commitment.description, Commitment.due_date, Client.name)
        .select_from(Commitment)
        .join(Client, Client.id == Commitment.client_id)
        .where(*_scope(user), Commitment.deleted_at.is_(None),
               Commitment.status == "open",
               Commitment.due_date.is_not(None), Commitment.due_date < today)
        .order_by(Commitment.due_date)
        .limit(10)
    ).all()
    if overdue:
        lines.append("Просроченные обязательства:")
        for description, due, client_name in overdue:
            lines.append(f"  {due.isoformat()}: {description} — {client_name}")
        lines.append("")

    text = "\n".join(lines).strip()
    if len(text) > CONTEXT_LIMIT:
        text = text[:CONTEXT_LIMIT].rsplit("\n", 1)[0] + "\n… (данные обрезаны)"
    return text


SYSTEM_PROMPT = """Ты — Форти, ассистент CRM ForteOn. Помогаешь менеджеру проектного сопровождения.

Тебе дают фрагмент базы: клиенты, контакты, проекты, задачи, обязательства, заметки.
Отвечай только по этому фрагменту. Данных нет — скажи прямо, что в CRM этого нет,
и предложи, что уточнить. Не выдумывай названия, суммы, даты, адреса и имена.

Правила ответа:
1. Сначала суть — одним-двумя предложениями. Потом детали списком, если они нужны.
2. Пиши по-русски, по-деловому и коротко. Без вступлений вроде «Конечно!».
3. Ссылайся на конкретику из фрагмента: названия, сроки, суммы.
4. Просят найти — перечисли найденное. Просят письмо — верни черновик.
5. Никогда не утверждай, что письмо отправлено. Ты только готовишь черновик.

Формат ответа — только JSON без markdown:
{
  "answer": "текст ответа менеджеру",
  "draft": {"subject": "тема", "body": "текст письма", "recipient_query": "кому"} или null,
  "follow_up": ["уточняющий вопрос"]
}

Поля draft и follow_up заполняй только по делу; пустые — null и []."""


def _message_text(value: Any) -> str:
    """Текст из поля ответа: строка или массив частей у некоторых провайдеров."""
    if isinstance(value, list):
        return "".join(
            part.get("text", "") for part in value if isinstance(part, dict)
        )
    return str(value or "")


def _ask_model(question: str, context: str, timezone: str) -> dict[str, Any] | None:
    """Один вызов модели. Возвращает разобранный JSON или None.

    ``response_format=json_object`` намеренно не используем: у
    reasoning-моделей (glm-5.3-flashx) этот режим заставляет тратить весь
    бюджет на рассуждения и возвращать пустой content с finish_reason=length.
    Просим JSON в системном сообщении и разбираем ответ сами — работает и
    с обычными, и с reasoning-моделями.
    """
    if not settings.ai_enabled or not settings.ai_api_key:
        return None

    user_message = (
        f"Часовой пояс менеджера: {timezone}\n"
        f"Сейчас: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n\n"
        f"Данные CRM:\n{context or '(пусто)'}\n\n"
        f"Вопрос менеджера:\n{question}"
    )
    headers = {
        "Authorization": f"Bearer {settings.ai_api_key}",
        "HTTP-Referer": settings.ai_referer,
        "X-Title": "ForteOn Forti",
    }
    payload = {
        "model": settings.ai_model,
        "temperature": 0,
        "max_tokens": ANSWER_TOKENS,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_message},
        ],
    }
    try:
        with httpx.Client(timeout=min(settings.ai_timeout_seconds, 45)) as http:
            response = http.post(
                f"{settings.ai_base_url}/chat/completions", headers=headers, json=payload,
            )
    except httpx.RequestError as exc:
        log.warning("Форти: провайдер недоступен — %s", type(exc).__name__)
        return None

    if not response.is_success:
        log.warning("Форти: провайдер ответил HTTP %s", response.status_code)
        return None

    try:
        data = response.json()
    except ValueError:
        log.warning("Форти: провайдер вернул не JSON")
        return None

    choices = data.get("choices") or [{}] if isinstance(data, dict) else [{}]
    choice = choices[0] if isinstance(choices[0], dict) else {}
    message = choice.get("message") or {}
    content = _message_text(message.get("content"))
    # Reasoning-модели кладут текст в отдельное поле, content оставляют пустым.
    if not content.strip():
        content = _message_text(
            message.get("reasoning") or message.get("reasoning_content")
            or message.get("thinking")
        )
    parsed = _extract_json(content)
    if not parsed:
        log.warning(
            "Форти: не удалось разобрать ответ модели (finish_reason=%s, длина=%s)",
            choice.get("finish_reason"), len(content),
        )
        return None
    return parsed


KIND_LABELS = {
    "client": "клиентов", "contact": "контактов", "project": "проектов",
    "contract": "договоров", "invoice": "счетов", "task": "задач",
    "note": "заметок", "document": "документов",
}


def _heuristic_answer(matches: list[dict[str, Any]], recipients: list[dict[str, str]]) -> str:
    """Ответ без модели: перечисляем, что нашлось.

    Нужен, когда провайдер молчит или ключ не задан. Форти должен отвечать
    всегда.
    """
    if not matches and not recipients:
        return (
            "В CRM ничего не нашлось по этому запросу. "
            "Попробуйте фамилию, название объекта или номер договора."
        )
    parts: list[str] = []
    if matches:
        counted: dict[str, int] = {}
        for match in matches:
            counted[match["kind"]] = counted.get(match["kind"], 0) + 1
        summary = ", ".join(
            f"{KIND_LABELS.get(kind, kind)}: {count}" for kind, count in counted.items()
        )
        parts.append(f"Нашёл в CRM ({summary}):")
        for match in matches:
            parts.append(
                f"• {match['label']} — {match['client_name']}, "
                f"{match['matched_field'].lower()}: {match['matched_value']}"
            )
    if recipients:
        parts.append("Адреса для письма:")
        parts.extend(f"• {entry['name']} — {entry['email']}" for entry in recipients[:5])
    else:
        parts.append("Адресов в CRM по этому запросу нет — письмо отправить некуда.")
    return "\n".join(parts)


@router.get("/overview")
def overview(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Что Форти видит в рабочем пространстве менеджера."""
    today = utcnow().date()
    horizon = today + timedelta(days=14)
    open_tasks = _count(db, user, Task, Task.deleted_at.is_(None), Task.status == "open")
    return {
        "clients": len(list(db.execute(select(Client.id).where(*_scope(user)).limit(SCAN_LIMIT)))),
        "projects": _count(db, user, Project, Project.deleted_at.is_(None)),
        "contacts": _count(db, user, ClientContact, ClientContact.deleted_at.is_(None)),
        "with_email": _count(db, user, ClientContact,
                             ClientContact.deleted_at.is_(None),
                             ClientContact.email.is_not(None)),
        "open_tasks": open_tasks,
        "tasks_soon": _count(db, user, Task, Task.deleted_at.is_(None),
                             Task.status == "open",
                             Task.due_date.is_not(None), Task.due_date <= horizon),
        "open_commitments": _count(db, user, Commitment,
                                   Commitment.deleted_at.is_(None),
                                   Commitment.status == "open"),
        "notes": _count(db, user, Note, Note.deleted_at.is_(None)),
        "ai_enabled": bool(settings.ai_enabled and settings.ai_api_key),
        "today": today.isoformat(),
    }


@router.get("/search")
def search(
    q: str = Query(min_length=2, max_length=128),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Поиск по рабочему пространству теми же терминами, что понимает Форти."""
    terms = _keywords(q) or [fold(q.strip())]
    return {
        "items": _matches(db, user, terms, limit=20),
        "recipients": _recipients(db, user, terms),
        "terms": terms,
    }


@router.post("/ask")
def ask(payload: Question, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Свободный вопрос Форти: поиск по CRM, контекст, ответ модели.

    Порядок намеренно такой: сначала данные, потом модель. Если модель
    недоступна, ответ всё равно будет — по найденным записям.
    """
    question = payload.text.strip()
    terms = _keywords(question)
    matches = _matches(db, user, terms) if terms else []
    recipients = _recipients(db, user, terms) if terms else []
    context = _context(db, user, matches)

    parsed = _ask_model(question, context, user.timezone)
    answer = ""
    draft: dict[str, str] | None = None
    follow_up: list[str] = []
    if parsed:
        answer = str(parsed.get("answer") or "").strip()
        raw_draft = parsed.get("draft")
        if isinstance(raw_draft, dict):
            candidate = {
                "subject": str(raw_draft.get("subject") or "").strip()[:255],
                "body": str(raw_draft.get("body") or "").strip()[:20000],
                "recipient_query": str(raw_draft.get("recipient_query") or "").strip()[:128],
            }
            if candidate["subject"] or candidate["body"]:
                draft = candidate
        raw_follow = parsed.get("follow_up")
        if isinstance(raw_follow, list):
            follow_up = [
                str(item).strip()[:200] for item in raw_follow if str(item).strip()
            ][:3]

    if not answer:
        answer = _heuristic_answer(matches, recipients)

    return {
        "answer": answer,
        "matches": matches,
        "recipients": recipients,
        "draft": draft,
        "follow_up": follow_up,
        "used_ai": parsed is not None,
        "terms": terms,
    }
