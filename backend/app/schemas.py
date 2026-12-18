"""Pydantic-схемы API v1."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------- auth
class LoginRequest(BaseModel):
    email: str
    password: str = Field(min_length=1, max_length=256)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: "UserOut"


class RefreshRequest(BaseModel):
    refresh_token: str | None = None


class PasswordChange(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=256)


class UserOut(ORMModel):
    id: str
    email: str
    full_name: str
    role: str
    is_active: bool
    timezone: str
    avatar_color: str
    # п.23: время утреннего дайджеста «ЧЧ:ММ». None — не присылать.
    digest_time: str | None = None
    created_at: datetime | None = None


class UserCreate(BaseModel):
    email: str
    password: str = Field(min_length=8, max_length=256)
    full_name: str
    role: Literal["manager", "admin"] = "manager"
    timezone: str | None = None


class UserUpdate(BaseModel):
    full_name: str | None = None
    role: Literal["manager", "admin"] | None = None
    is_active: bool | None = None
    timezone: str | None = None
    password: str | None = Field(default=None, min_length=8, max_length=256)
    # п.23: «ЧЧ:ММ» или пустая строка/None — отключить рассылку.
    digest_time: str | None = None


class SessionOut(ORMModel):
    id: str
    is_current: bool = False
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    device_label: str | None
    user_agent: str | None


# ---------------------------------------------------------------- clients
class ContactIn(BaseModel):
    name: str
    position: str | None = None
    phone: str | None = None
    email: str | None = None
    is_primary: bool = False


class ContactOut(ORMModel):
    id: str
    client_id: str
    name: str
    position: str | None
    phone: str | None
    email: str | None
    is_primary: bool


class ClientCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    type: Literal["legal", "individual"] = "legal"
    legal_name: str | None = None
    tax_id: str | None = None
    registration_id: str | None = None
    address: str | None = None
    status: str = "active"
    notes_public: str | None = None
    contacts: list[ContactIn] = Field(default_factory=list)


class ClientUpdate(BaseModel):
    name: str | None = None
    type: Literal["legal", "individual"] | None = None
    legal_name: str | None = None
    tax_id: str | None = None
    registration_id: str | None = None
    address: str | None = None
    status: str | None = None
    notes_public: str | None = None
    version: int | None = None


class ClientNextStep(BaseModel):
    """Ближайшее открытое дело клиента (п.19 «30 идей»).

    Менеджер смотрит список и должен сразу понимать, что делать дальше.
    Поэтому отдаём не «5 задач», а конкретную ближайшую и её вид.
    """

    title: str
    # task — обычная задача; waiting — ждём клиента; overdue — уже просрочено.
    kind: Literal["task", "waiting", "overdue"]
    due_date: date | None = None


class ClientRisk(BaseModel):
    """Почему клиент требует внимания (п.20 «30 идей»).

    Раньше риск был безликим флажком. Теперь у него есть причина: за что
    именно взяться и насколько срочно.
    """

    reason: str
    level: Literal["warning", "critical"]


class ClientOut(ORMModel):
    id: str
    owner_id: str
    type: str
    name: str
    legal_name: str | None
    tax_id: str | None
    registration_id: str | None
    address: str | None
    status: str
    notes_public: str | None
    version: int
    created_at: datetime
    updated_at: datetime
    # п.19, п.20: заполняются списком клиентов, в одиночной карточке — None.
    next_step: ClientNextStep | None = None
    risk: ClientRisk | None = None


class ClientDetailOut(ClientOut):
    contacts: list[ContactOut] = Field(default_factory=list)
    projects_count: int = 0
    open_tasks: int = 0
    overdue_tasks: int = 0
    debt: float = 0.0


class PagedClients(BaseModel):
    items: list[ClientOut]
    next_cursor: str | None = None
    total: int


# ---------------------------------------------------------------- projects
class ProjectCreate(BaseModel):
    email: EmailStr | None = None
    name: str = Field(min_length=1, max_length=255)
    location: str | None = None
    status: str = "new"
    stage_group: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    planned_revenue: float | None = None
    estimated_cost: float | None = None
    volume: float | None = None
    service_flag: str | None = None
    done_before: str | None = None
    done_last_sprint: str | None = None
    plan_next_sprint: str | None = None
    problems_text: str | None = None
    meeting_comment: str | None = None


class ProjectUpdate(BaseModel):
    email: EmailStr | None = None
    name: str | None = None
    location: str | None = None
    status: str | None = None
    stage_group: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    planned_revenue: float | None = None
    estimated_cost: float | None = None
    volume: float | None = None
    service_flag: str | None = None
    done_before: str | None = None
    done_last_sprint: str | None = None
    plan_next_sprint: str | None = None
    problems_text: str | None = None
    meeting_comment: str | None = None
    version: int | None = None


class ProjectOut(ORMModel):
    email: str | None = None
    id: str
    client_id: str
    name: str
    location: str | None
    status: str
    stage_group: str | None
    start_date: date | None
    end_date: date | None
    planned_revenue: float | None
    estimated_cost: float | None
    expected_profit: float | None
    volume: float | None
    service_flag: str | None
    done_before: str | None
    done_last_sprint: str | None
    plan_next_sprint: str | None
    problems_text: str | None
    meeting_comment: str | None
    version: int
    # п.14 «30 идей»: откуда проект. Пусто — заведён вручную.
    source_row: int | None = None


class ProvenanceEntry(BaseModel):
    """Одно событие происхождения значения (п.14 «30 идей»).

    Менеджер спрашивает не «кто менял», а «откуда это число». Поэтому в
    одной строке и источник (импорт/вручную), и автор, и момент, и что
    было до.
    """

    at: datetime
    actor: str | None = None
    action: str
    detail: str
    before: str | None = None
    after: str | None = None


class ProjectProvenance(BaseModel):
    """Полная история важных полей проекта (п.14 «30 идей»)."""

    project_id: str
    # Строка файла, из которой пришёл проект. None — заведён в системе.
    source_row: int | None = None
    origin: str
    created_at: datetime
    # Кто создал и кто последним менял суммы — готовыми фразами.
    created_by: str | None = None
    entries: list[ProvenanceEntry] = Field(default_factory=list)


# ---------------------------------------------------------------- suggest
class MessageSuggestion(BaseModel):
    """Черновик следующего сообщения клиенту (п.25 «30 идей»).

    `source_kind` и `source_label` — не украшение: менеджер должен видеть,
    откуда взялся текст. Без источника подсказка — просто догадка.
    """

    text: str
    source_kind: Literal["task", "commitment", "note", "none"]
    source_id: str | None = None
    source_quote: str | None = None
    source_label: str


# ---------------------------------------------------------------- contracts
class ContractCreate(BaseModel):
    number: str | None = None
    project_id: str | None = None
    signed_at: date | None = None
    starts_at: date | None = None
    ends_at: date | None = None
    amount: float | None = None
    currency: str = "RUB"
    # п.15 «30 идей»: договор связан со счётом. Раньше в карточке были
    # только номер и сумма — непонятно, оплачен он. Поле необязательное:
    # старые договоры счёта не имеют.
    invoice_id: str | None = None


class ContractDocumentRef(BaseModel):
    """Подписанный файл договора (п.15 «30 идей»).

    Это `Document` с `contract_id` — обратная связь, поэтому отдельной
    колонки в договоре нет.
    """

    id: str
    filename: str
    size: int
    mime_type: str


class ContractOut(ORMModel):
    id: str
    client_id: str
    project_id: str | None
    number: str | None
    signed_at: date | None
    starts_at: date | None
    ends_at: date | None
    amount: float | None
    currency: str
    invoice_id: str | None = None
    # Заполняются при выдаче: сколько зачтено по связанному счёту и как он
    # называется в интерфейсе. Отдельные поля, чтобы фронтенд не дёргал
    # счета по одному.
    invoice_number: str | None = None
    invoice_paid: float | None = None
    # Список, а не одно поле: к договору бывает и скан, и приложение.
    documents: list[ContractDocumentRef] = Field(default_factory=list)


# ---------------------------------------------------------------- notes & AI
class NoteCreate(BaseModel):
    body: str = Field(min_length=1)
    project_id: str | None = None
    source_type: Literal["text", "voice", "import"] = "text"
    idempotency_key: str | None = None
    timezone: str | None = None
    run_ai: bool = True
    # Дата, к которой относится заметка. Не задана — берётся момент создания.
    note_date: date | None = None
    # «Актуальные» — ручной список: новая заметка по умолчанию не в нём.
    is_actual: bool = False


class NoteUpdate(BaseModel):
    body: str | None = None
    version: int | None = None
    # Дата заметки: по ней считаются относительные сроки («завтра», «в пятницу»).
    # None в теле запроса — сбросить дату и вернуться к дате создания.
    note_date: date | None = None
    # Ручная отметка «Актуальна»: false — снять отметку (заметка остаётся
    # в истории, но не показывается в списке «Актуальные»).
    is_actual: bool | None = None


class NoteOut(ORMModel):
    id: str
    client_id: str
    project_id: str | None
    author_id: str
    body: str
    source_type: str
    ai_status: str
    ai_error: str | None
    created_at: datetime
    version: int
    note_date: date | None = None
    is_actual: bool = False
    actual_marked_at: datetime | None = None


class ExtractionSummaryOut(BaseModel):
    """Итог разбора одной строкой (п.2 «30 идей»).

    Менеджеру не нужен список всех сущностей сразу — нужны числа и возможность
    раскрыть детали. Поэтому сводка считается на сервере и отдаётся готовой:
    фронтенд не дублирует правила подсчёта.
    """

    tasks: int = 0
    waiting: int = 0
    completed: int = 0
    questions: int = 0
    # Готовая строка вида «2 задачи · 1 ожидание · 1 вопрос».
    # Пустая строка, если разбирать было нечего.
    headline: str = ""
    # Есть ли что раскрывать. Пустой результат — не повод показывать «0 задач».
    has_details: bool = False


class AIStatusOut(BaseModel):
    note_id: str
    ai_status: str
    ai_error: str | None = None
    runs: list[dict[str, Any]] = Field(default_factory=list)
    tasks_created: int = 0
    commitments_created: int = 0
    summary: ExtractionSummaryOut = Field(default_factory=ExtractionSummaryOut)
    needs_review: list[dict[str, Any]] = Field(default_factory=list)
    # п.18: какая модель реально обработала заметку.
    # "local-rules" — ключа нет, "local-rules-fallback" — AI упал.
    model: str | None = None
    # п.19: true, если AI не сработал и применены локальные правила.
    used_fallback: bool = False
    # п.19: человекочитаемое пояснение, что случилось с AI.
    provider_note: str | None = None
    # п.7: выполненные действия, зафиксированные в истории.
    completed: list[dict[str, Any]] = Field(default_factory=list)


class TranscriptRequest(BaseModel):
    text: str = Field(min_length=1, description="Результат STT-сервиса; в MVP передаётся клиентом")
    client_id: str | None = None


# ---------------------------------------------------------------- tasks
class TaskCreate(BaseModel):
    client_id: str
    project_id: str | None = None
    title: str = Field(min_length=1, max_length=512)
    description: str | None = None
    type: str = "call"
    priority: Literal["low", "normal", "high", "critical"] = "normal"
    due_at: datetime | None = None
    due_date: date | None = None
    timezone: str | None = None
    conditional: bool = False


class TaskUpdate(BaseModel):
    """Частичная правка задачи (п.6 «30 идей»).

    Менеджер исправляет то, что предложил AI, не пересоздавая задачу:
    формулировку, тип, приоритет, срок, сторону действия.
    """

    title: str | None = None
    description: str | None = None
    type: str | None = None
    priority: str | None = None
    due_at: datetime | None = None
    due_date: date | None = None
    version: int | None = None
    # п.23: менеджер может поправить то, что предложил AI.
    event_kind: str | None = None
    # Кто действует: мы или клиент. Раньше поле было объявлено дважды —
    # второй `str` перекрывал Literal, и проверка значения не работала.
    actor: Literal["us", "client"] | None = None
    # Снять или поставить пометку «нужно уточнить».
    needs_review: bool | None = None


class TaskReviewDecision(BaseModel):
    """Решение по предложенной AI задаче (п.23).

    accept   — принять как есть, снять пометку уточнения;
    edit     — принять с правками (title/due_date/actor передаются рядом);
    reject   — отклонить: задача удаляется, остаётся запись в аудите.
    """
    decision: str = Field(description="accept | edit | reject")
    title: str | None = None
    due_date: date | None = None
    actor: Literal["us", "client"] | None = None
    type: str | None = None
    comment: str | None = None


class TaskComplete(BaseModel):
    result_note: str | None = None


class TaskReschedule(BaseModel):
    due_at: datetime | None = None
    due_date: date | None = None
    reason: str | None = None


class TaskWaiting(BaseModel):
    """«Жду до…»: до какой даты ждём клиента.

    Дата — обязательное поле для ожидания; null снимает ожидание.
    """

    waiting_until: date | None = None


class TaskBulkAction(BaseModel):
    """Массовое действие над задачами (v1.2).

    complete   — закрыть выбранные;
    reopen     — вернуть в работу;
    reschedule — перенести срок (нужен due_date).
    """
    ids: list[str] = Field(min_length=1, max_length=200)
    action: Literal["complete", "reopen", "reschedule"]
    due_date: date | None = None
    due_at: datetime | None = None
    result_note: str | None = None


class TaskHistoryItem(BaseModel):
    id: str
    action: str
    actor: str | None = None
    metadata: dict[str, Any] | None = None
    created_at: datetime


class TaskHistoryOut(BaseModel):
    items: list[TaskHistoryItem]
    total: int


class TaskOut(ORMModel):
    id: str
    client_id: str
    client_name: str | None = None
    project_id: str | None
    assignee_id: str
    source_note_id: str | None
    title: str
    description: str | None
    type: str
    priority: str
    status: str
    due_at: datetime | None
    due_date: date | None
    timezone: str
    origin: str
    source_quote: str | None
    confidence: float | None
    conditional: bool
    needs_review: bool
    review_reason: str | None
    # P0 AI Task Extraction 2.0: тип события и исполнитель.
    # Нужны интерфейсу, чтобы отделить «мы ждём клиента» от «надо сделать»
    # и показать конкретный вопрос из уточнения (п.3, 8, 14).
    event_kind: str = "todo"
    actor: str = "us"
    review_question: str | None = None
    # «Жду до…»: дата, до которой ждём ответа клиента (решение 17.12.2026).
    waiting_until: date | None = None
    # Размытые сроки: exact | approx | open, исходная фраза и границы периода.
    due_precision: str | None = None
    due_phrase: str | None = None
    due_period_start: date | None = None
    due_period_end: date | None = None
    completed_at: datetime | None
    result_note: str | None
    version: int


class TaskListOut(BaseModel):
    items: list[TaskOut]
    total: int


# ------------------------------------------------- задача как «чат заметок»
class TaskChatNote(BaseModel):
    id: str
    body: str
    source_type: str
    ai_status: str
    created_at: datetime
    author_name: str | None = None
    #: true, если из этой заметки родилась открытая задача
    spawned_task: bool = False


class TaskChatOut(BaseModel):
    """Всё, что нужно карточке задачи: сама задача, клиент и лента заметок.

    Зачем одним запросом: менеджер открывает задачу и сразу видит, о чём
    договаривались раньше, и может продолжить разговор заметкой. Если бы
    карточка делала три запроса, между ними лента успевала разъехаться.
    """

    task: TaskOut
    client: dict[str, Any]
    notes: list[TaskChatNote] = Field(default_factory=list)
    has_more: bool = False
    next_before: datetime | None = None


# ---------------------------------------------------------------- planner
class PlannerBucket(BaseModel):
    key: str
    label: str
    tasks: list[TaskOut]


class PlannerOut(BaseModel):
    date_from: date
    date_to: date
    overdue: list[TaskOut]
    today: list[TaskOut]
    week: list[TaskOut]
    later: list[TaskOut]
    needs_review: list[TaskOut]


class PlannerSummary(BaseModel):
    today: int
    overdue: int
    week: int
    needs_review: int
    completed_today: int


# ---------------------------------------------------------------- экран «Сегодня»
class TodayCounters(BaseModel):
    """Счётчики для KPI главного экрана (требования, п.19)."""

    today: int
    overdue: int
    payments: int
    review: int
    done_today: int
    week: int


class TodayOut(BaseModel):
    """Один запрос на весь экран «Сегодня» (п.19-31).

    items — открытые задачи (просроченные и сегодня), уже отсортированные:
    просроченные -> критичные -> по времени (п.22).
    done  — закрытые сегодня, для кнопки «Показать выполненные» (п.31).
    """

    date: date
    counters: TodayCounters
    items: list[TaskOut]
    done: list[TaskOut]


# ---------------------------------------------------------------- finance
class InvoiceCreate(BaseModel):
    project_id: str | None = None
    number: str | None = None
    issue_date: date | None = None
    due_date: date | None = None
    amount: float = 0
    currency: str = "RUB"
    status: Literal["draft", "issued", "paid", "void"] = "issued"


class InvoiceOut(ORMModel):
    id: str
    client_id: str
    project_id: str | None
    number: str | None
    issue_date: date | None
    due_date: date | None
    amount: float
    currency: str
    status: str
    remaining: float | None = None


class PaymentCreate(BaseModel):
    invoice_id: str | None = None
    paid_at: date | None = None
    amount: float = Field(gt=0, allow_inf_nan=False)
    currency: str = "RUB"
    reference: str | None = None


class PaymentOut(ORMModel):
    id: str
    client_id: str
    paid_at: date | None
    amount: float
    currency: str
    reference: str | None


class AllocationIn(BaseModel):
    invoice_id: str
    amount: float


class FinancialSummary(BaseModel):
    billed: float
    paid: float
    allocated: float
    debt: float
    overdue_amount: float
    currency: str = "RUB"
    invoices: int
    unpaid_invoices: int
    # п.17 «30 идей»: долг словами, а не только числом. Менеджер видит
    # «выставлено 500 000, зачтено 200 000 из оплат, остаток 300 000» и
    # может объяснить клиенту, откуда взялась сумма.
    debt_explanation: str = ""
    # Почему оплачено больше, чем зачтено: деньги пришли, но не разнесены.
    unallocated_paid: float = 0.0


# ---------------------------------------------------------------- documents
class DocumentOut(ORMModel):
    id: str
    client_id: str
    project_id: str | None
    filename: str
    mime_type: str
    size: int
    created_at: datetime


# ---------------------------------------------------------------- reports
class ReportRequest(BaseModel):
    format: Literal["pdf", "xlsx"] = "pdf"
    scope: Literal["all", "client"] = "all"
    client_id: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    statuses: list[str] = Field(default_factory=list)
    # Состав отчёта (§7, п.88–89). Пустой список = всё, что есть.
    # projects — объекты и договоры, tasks — задачи и обязательства,
    # finance — invoices/payments и задолженность.
    sections: list[Literal["projects", "tasks", "finance"]] = Field(default_factory=list)


class ReportOut(ORMModel):
    id: str
    format: str
    scope: str
    client_id: str | None
    status: str
    error: str | None
    created_at: datetime
    finished_at: datetime | None


# ---------------------------------------------------------------- notifications
class NotificationOut(ORMModel):
    id: str
    task_id: str | None
    channel: str
    title: str
    body: str | None
    scheduled_at: datetime
    read_at: datetime | None
    status: str


class NotificationSettingsIn(BaseModel):
    channels: list[str] = Field(default_factory=lambda: ["in_app"])
    quiet_hours_start: str | None = "22:00"
    quiet_hours_end: str | None = "08:00"
    morning_digest: bool = True
    overdue_alerts: bool = True
    due_soon_alerts: bool = True


# ---------------------------------------------------------------- admin/sync
class TransferRequest(BaseModel):
    to_user_id: str
    comment: str | None = None


class AISettingsIn(BaseModel):
    model: str | None = None
    enabled: bool | None = None
    max_tokens: int | None = None


class SyncOperationIn(BaseModel):
    operation_id: str
    entity: str
    action: Literal["create", "update", "delete"]
    base_version: int | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class SyncPushRequest(BaseModel):
    operations: list[SyncOperationIn] = Field(default_factory=list)


class SyncPushResult(BaseModel):
    operation_id: str
    status: str
    entity_id: str | None = None
    conflict: bool = False
    message: str | None = None


class SyncPushResponse(BaseModel):
    results: list[SyncPushResult]
    server_time: datetime


class SyncPullResponse(BaseModel):
    since: int
    until: int
    changes: list[dict[str, Any]]
    server_time: datetime


class ImportResult(BaseModel):
    source: str
    clients_created: int
    clients_reused: int
    projects_created: int
    tasks_created: int
    problems_created: int
    skipped_rows: list[int]
    warnings: list[str] = Field(default_factory=list)


class ImportDuplicate(BaseModel):
    """Строка файла, которая уже есть в базе (п.12 «30 идей»).

    Без этого списка повторный импорт того же файла молча удваивал
    задачи: менеджер видел «создано 120», хотя 120 уже существовали.
    """

    row: int
    client_name: str
    task_title: str
    due_date: date | None = None
    # Чем именно совпало: клиент + название + срок.
    reason: str


class ImportPreview(ImportResult):
    sample: list[list[str]]
    # п.12: сколько строк файла повторяют уже существующие задачи.
    duplicates: list[ImportDuplicate] = Field(default_factory=list)
    duplicates_count: int = 0


class DashboardOut(BaseModel):
    user: UserOut
    summary: PlannerSummary
    financial: FinancialSummary
    overdue: list[TaskOut]
    today: list[TaskOut]
    critical_clients: list[dict[str, Any]]
    ai_health: dict[str, Any]


TokenResponse.model_rebuild()
