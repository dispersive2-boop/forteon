"""Нормализация дат из заметок (раздел 02 спецификации).

Правила:
* явная дата (2026-11-20, 20.11.2026, «20 ноября») — задача с точным сроком;
* относительные («завтра», «послезавтра», «в пятницу», «через 3 дня») считаются
  от времени исходной заметки в часовом поясе менеджера;
* если дату определить нельзя — due_at = None, задача уходит в «Уточнить»,
  вымышленный дедлайн НЕ создаётся.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
    "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
    "январь": 1, "февраль": 2, "март": 3, "апрель": 4, "май": 5, "июнь": 6,
    "июль": 7, "август": 8, "сентябрь": 9, "октябрь": 10, "ноябрь": 11, "декабрь": 12,
}

WEEKDAYS = {
    "понедельник": 0, "вторник": 1, "среду": 2, "среда": 2, "четверг": 3,
    "пятницу": 4, "пятница": 4, "субботу": 5, "суббота": 5, "воскресенье": 6,
}

# Слова-маркеры отсутствия срока и отрицания
NO_DEADLINE = ("без срока", "не срочно", "когда-нибудь", "когда получится", "без спешки", "нет срока")
NEGATORS = ("не надо", "не нужно", "не будем", "не звонить", "не отправлять", "отменил", "отменили", "отменяем")
CONDITIONAL_MARKERS = ("если", "при условии", "в случае", "как только", "после того как", "when")


# Запасные смещения для окружений без tzdata (Windows без пакета tzdata)
_FALLBACK_OFFSETS = {
    "asia/yekaterinburg": 5,
    "asia/yekaterinburg_custom": 5,
    "asia/novosibirsk": 7,
    "europe/moscow": 3,
    "utc": 0,
}


def get_tz(name: str | None, fallback: str = "Asia/Yekaterinburg") -> timezone:
    """ZoneInfo при наличии tzdata, иначе timezone с фиксированным смещением."""
    for candidate in (name, fallback, "UTC"):
        if not candidate:
            continue
        try:
            return ZoneInfo(candidate)
        except (ZoneInfoNotFoundError, ValueError, ModuleNotFoundError):
            offset = _FALLBACK_OFFSETS.get(candidate.strip().lower())
            if offset is not None:
                return timezone(timedelta(hours=offset), candidate)
            continue
    return timezone(timedelta(0), "UTC")


def localize(moment: datetime | None, tz_name: str | None) -> datetime:
    tz = get_tz(tz_name)
    if moment is None:
        moment = datetime.now(tz)
    elif moment.tzinfo is None:
        moment = moment.replace(tzinfo=tz)
    else:
        moment = moment.astimezone(tz)
    return moment


def utc_naive(moment: datetime) -> datetime:
    """В БД храним UTC без tzinfo (совместимо с SQLite и PostgreSQL)."""
    if moment.tzinfo is not None:
        return moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


DATE_FORMATS = ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d %m %Y")


def parse_explicit_date(text: str, reference: date | None = None) -> date | None:
    """Ищет абсолютную дату. Год без явного указания берёт из даты заметки."""
    reference = reference or date.today()

    def with_optional_year(day: int, month: int, text_year: str | None) -> date:
        if text_year is not None:
            year = int(text_year) + (2000 if len(text_year) == 2 else 0)
            return date(year, month, day)
        result = date(reference.year, month, day)
        return result if result >= reference else date(reference.year + 1, month, day)

    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None

    m = re.search(r"\b(\d{1,2})[.\-/](\d{1,2})(?:[.\-/](\d{2,4}))?\b", text)
    if m:
        day = int(m.group(1))
        month = int(m.group(2))
        year_raw = m.group(3)
        if 1 <= day <= 31 and 1 <= month <= 12:
            try:
                return with_optional_year(day, month, year_raw)
            except ValueError:
                return None

    m = re.search(r"\b(\d{1,2})\s+([а-яё]+)(?:\s+(\d{4}))?", text.lower())
    if m and m.group(2) in MONTHS:
        day = int(m.group(1))
        month = MONTHS[m.group(2)]
        try:
            return with_optional_year(day, month, m[3])
        except ValueError:
            return None
    return None


def parse_relative_date(text: str, reference: datetime) -> date | None:
    low = text.lower()

    if "послезавтра" in low:
        return (reference + timedelta(days=2)).date()
    if "завтра" in low:
        return (reference + timedelta(days=1)).date()
    if "сегодня" in low or "сейчас" in low:
        return reference.date()

    m = re.search(r"через\s+(\d+|один|одну|два|две|три|четыре|пять|шесть|семь)\s+"
                  r"(день|дня|дней|недел\w*|месяц\w*|год\w*)", low)
    if m:
        amount_raw = m.group(1)
        words = {"один": 1, "одну": 1, "два": 2, "две": 2, "три": 3, "четыре": 4,
                 "пять": 5, "шесть": 6, "семь": 7}
        amount = int(amount_raw) if amount_raw.isdigit() else words.get(amount_raw, 1)
        unit = m.group(2)
        if unit.startswith("д"):
            return (reference + timedelta(days=amount)).date()
        if unit.startswith("недел"):
            return (reference + timedelta(weeks=amount)).date()
        if unit.startswith("месяц"):
            return (reference + timedelta(days=30 * amount)).date()
        if unit.startswith("год"):
            return (reference + timedelta(days=365 * amount)).date()

    m = re.search(r"(?:до|к)\s+конца\s+(недели|месяца|квартала|года)", low)
    if m:
        unit = m.group(1)
        if unit == "недели":
            return (reference + timedelta(days=6 - reference.weekday())).date()
        if unit == "месяца":
            next_month = (reference.replace(day=28) + timedelta(days=4)).replace(day=1)
            return next_month - timedelta(days=1)
        if unit == "квартала":
            quarter_end_month = ((reference.month - 1) // 3 + 1) * 3
            next_month = date(reference.year + (1 if quarter_end_month == 12 else 0),
                              1 if quarter_end_month == 12 else quarter_end_month + 1, 1)
            return next_month - timedelta(days=1)
        if unit == "года":
            return date(reference.year, 12, 31)

    for word, weekday in WEEKDAYS.items():
        if re.search(rf"(?:в|во|к|до)\s+{word}", low):
            delta = (weekday - reference.weekday()) % 7
            if delta == 0:
                delta = 7
            return (reference + timedelta(days=delta)).date()

    m = re.search(r"(?:следующ\w+|на следующей)\s+неделе", low)
    if m:
        return (reference + timedelta(days=7)).date()
    m = re.search(r"(?:на этой|до конца) неделе", low)
    if m:
        return (reference + timedelta(days=6 - reference.weekday())).date()
    if "в начале недели" in low:
        return (reference + timedelta(days=(7 - reference.weekday()) % 7)).date()

    return None


# ---------------------------------------------------------------------------
# Размытые сроки (решение владельца от 17.12.2026)
#
# Точный дедлайн, примерный период («в начале января», «на следующей неделе»)
# и открытое ограничение («после Нового года», «после согласования») — это
# разные вещи. Для периода и условия due_at остаётся пустым: выдумывать
# конкретную дату нельзя, иначе «после Нового года» превратится в дедлайн
# 1 января. Исходная фраза и точность сохраняются рядом.
# ---------------------------------------------------------------------------

MONTH_WORDS = sorted(MONTHS, key=len, reverse=True)
_MONTH_RE = "|".join(MONTH_WORDS)
_PART_RE = r"начале|середине|конце|первой\s+половине|второй\s+половине"


@dataclass
class DueInfo:
    due_at: datetime | None = None
    reason: str = "none"        # exact | relative | approx | open | none
    precision: str | None = None  # exact | approx | open
    phrase: str | None = None
    period_start: date | None = None
    period_end: date | None = None


def _month_number(word: str) -> int | None:
    return MONTHS.get((word or "").lower())


def _last_day(year: int, month: int) -> int:
    nxt = date(year + (1 if month == 12 else 0), 1 if month == 12 else month + 1, 1)
    return (nxt - timedelta(days=1)).day


def _month_period(year: int, month: int, part: str) -> tuple[date, date]:
    part = (part or "").lower()
    last = _last_day(year, month)
    if part.startswith("начал") or part.startswith("первой"):
        return date(year, month, 1), date(year, month, 10 if part.startswith("начал") else 15)
    if part.startswith("середин"):
        return date(year, month, 10), date(year, month, 20)
    if part.startswith("второй"):
        return date(year, month, 16), date(year, month, last)
    return date(year, month, 21), date(year, month, last)


def _approximate_period(text: str, reference: date) -> tuple[date, date, str] | None:
    """Примерный период: возвращает (start, end, исходная фраза)."""
    low = (text or "").lower()

    # «на следующей неделе» — следующая календарная неделя (пн–вс).
    m = re.search(r"(?:на\s+)?следующ\w+\s+неделе", low)
    if m:
        start = reference + timedelta(days=(7 - reference.weekday()))
        return start, start + timedelta(days=6), m.group(0)
    m = re.search(r"на\s+этой\s+неделе", low)
    if m:
        return reference, reference + timedelta(days=6 - reference.weekday()), m.group(0)

    # «в начале недели» / «в конце недели».
    m = re.search(rf"в\s+({_PART_RE})\s+недели", low)
    if m:
        part = m.group(1)
        monday = reference - timedelta(days=reference.weekday())
        if part.startswith("начал") or part.startswith("первой"):
            start = monday
            end = monday + timedelta(days=2)
        elif part.startswith("середин"):
            start = monday + timedelta(days=2)
            end = monday + timedelta(days=4)
        else:
            start = monday + timedelta(days=4)
            end = monday + timedelta(days=6)
        # Период, который уже прошёл, переносим на следующую неделю.
        if end < reference:
            start += timedelta(days=7)
            end += timedelta(days=7)
        return start, end, m.group(0)

    # «в начале/середине/конце января» или «...следующего месяца».
    m = re.search(rf"в\s+({_PART_RE})\s+(?:следующего\s+|этого\s+)?({_MONTH_RE})\b", low)
    if m:
        part, month_word = m.group(1), m.group(2)
        month = _month_number(month_word)
        if month:
            year = reference.year + (1 if month < reference.month else 0)
            start, end = _month_period(year, month, part)
            return start, end, m.group(0)

    m = re.search(rf"в\s+({_PART_RE})\s+(?:следующего\s+|этого\s+)?месяца", low)
    if m:
        part = m.group(1)
        year, month = reference.year, reference.month
        if part.startswith("начал") and reference.day > 10:
            month += 1
            if month > 12:
                year, month = year + 1, 1
        elif part.startswith("середин") and reference.day > 20:
            month += 1
            if month > 12:
                year, month = year + 1, 1
        elif part.startswith("конц") and reference.day > 21:
            month += 1
            if month > 12:
                year, month = year + 1, 1
        start, end = _month_period(year, month, part)
        return start, end, m.group(0)

    return None


_OPEN_AFTER_RE = re.compile(
    r"\bпосле\s+((?!того\b|как\b|чего\b)[а-яёa-z0-9]+(?:\s+[а-яёa-z0-9]+){0,3})",
    re.IGNORECASE,
)
_OPEN_BEFORE_RE = re.compile(
    r"\b(?:до|по\s+результатам|по\s+итогам|по\s+согласованию\s+с)\s+"
    r"(согласования|оплаты|подписания|праздников|нового\s+года|получения|"
    r"встречи|звонка|проверки|утверждения|ответа|согласования\s+с\s+клиентом)",
    re.IGNORECASE,
)


def _open_constraint(text: str) -> str | None:
    """Открытое ограничение: «после Нового года», «после согласования»."""
    m = _OPEN_AFTER_RE.search(text or "")
    if m:
        phrase = m.group(0).strip(" ,.;:")
        # Хвост из «после» + слишком общего слова не считаем сроком.
        words = phrase.lower().split()
        if len(words) >= 2 and words[-1] not in ("этого", "этом", "которого"):
            return phrase
    m = _OPEN_BEFORE_RE.search(text or "")
    if m:
        return m.group(0).strip(" ,.;:")
    return None


def _date_phrase(text: str) -> str | None:
    """Исходная фраза с точной датой — для показа рядом с задачей."""
    for pattern in (
        r"\b\d{4}-\d{2}-\d{2}\b",
        r"\b\d{1,2}[.\-/]\d{1,2}(?:[.\-/]\d{2,4})?\b",
        rf"\b\d{{1,2}}\s+(?:{_MONTH_RE})(?:\s+\d{{4}})?\b",
    ):
        m = re.search(pattern, text or "", re.IGNORECASE)
        if m:
            return m.group(0)

    relative_patterns = (
        r"послезавтра|завтра|сегодня|сейчас",
        r"через\s+(?:\d+|один|одну|два|две|три|четыре|пять|шесть|семь)\s+"
        r"(?:день|дня|дней|недел\w*|месяц\w*|год\w*)",
        r"(?:до|к)\s+конца\s+(?:недели|месяца|квартала|года)",
        r"(?:в|во|к|до)\s+(?:понедельник|вторник|среду|среда|четверг|пятницу|"
        r"пятница|субботу|суббота|воскресенье)",
        r"(?:на\s+этой|до\s+конца)\s+неделе",
    )
    low = (text or "").lower()
    for pattern in relative_patterns:
        m = re.search(pattern, low)
        if m:
            return m.group(0)
    return None


def extract_due_info(text: str, note_moment: datetime, tz_name: str | None) -> DueInfo:
    """Подробный разбор срока: точность, исходная фраза, период или условие."""
    local_ref = localize(note_moment, tz_name)
    raw = text or ""
    low = raw.lower()

    if any(marker in low for marker in NO_DEADLINE):
        return DueInfo()

    # 1. Открытое ограничение — раньше точной даты: «после Нового года»
    #    не должно превращаться в дедлайн 1 января, а «после 15 января» —
    #    в точный срок 15 января.
    open_phrase = _open_constraint(raw)
    if open_phrase:
        return DueInfo(reason="open", precision="open", phrase=open_phrase)

    # 2. Примерный период: «в начале января», «на следующей неделе».
    period = _approximate_period(raw, local_ref.date())
    if period:
        start, end, phrase = period
        return DueInfo(
            reason="approx",
            precision="approx",
            phrase=phrase,
            period_start=start,
            period_end=end,
        )

    # 3. Точная дата или относительный срок с конкретным днём.
    explicit = parse_explicit_date(raw, local_ref.date())
    day = explicit or parse_relative_date(raw, local_ref)
    if day is not None:
        match = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", raw)
        hour, minute = (int(match[1]), int(match[2])) if match else (10, 0)
        local_due = datetime(day.year, day.month, day.day, hour, minute, tzinfo=local_ref.tzinfo)
        return DueInfo(
            due_at=utc_naive(local_due),
            reason="exact" if explicit else "relative",
            precision="exact",
            phrase=_date_phrase(raw),
        )

    return DueInfo()


def extract_due(text: str, note_moment: datetime, tz_name: str | None) -> tuple[datetime | None, str]:
    """Возвращает (due_at UTC naive, причина). Причина — 'exact'|'relative'|'none'."""
    info = extract_due_info(text, note_moment, tz_name)
    return info.due_at, ("explicit" if info.reason == "exact" else info.reason)


def is_negative(text: str) -> bool:
    low = (text or "").lower()
    return any(marker in low for marker in NEGATORS)


def is_conditional(text: str) -> bool:
    low = (text or "").lower()
    return any(marker in low for marker in CONDITIONAL_MARKERS)


def to_date(due_at: datetime | None, tz_name: str | None = None) -> date | None:
    if due_at is None:
        return None
    if tz_name:
        instant = due_at if due_at.tzinfo else due_at.replace(tzinfo=timezone.utc)
        return instant.astimezone(get_tz(tz_name)).date()
    return due_at.date()
