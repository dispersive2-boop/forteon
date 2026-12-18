"use client";

/**
 * Главный экран «Сегодня» — рабочее место менеджера.
 *
 * Реализует DESIGN TASKS v2.1, §3 (п.19-31):
 *  19  компактные KPI без огромных пустых пространств
 *  20  под KPI — фильтры задач
 *  21  по умолчанию просроченные + сегодняшние открытые
 *  22  сортировка: просроченные -> критичные -> по времени (на сервере)
 *  23  в задаче: checkbox, название, клиент, дата/время, приоритет
 *  24  клик по строке открывает подробности справа
 *  25  checkbox закрывает задачу с возможностью отменить (undo)
 *  26  в контексте: «Перенести», «Открыть клиента», «Исходная заметка»
 *  27  без времени показываем дату, без выдуманного «09:00»
 *  28  просрочка — тонкая полоса, не красная заливка строки
 *  29  пустое состояние с кнопкой «Добавить заметку»
 *  30  счётчики обновляются без перезагрузки страницы
 *  31  кнопка «Показать выполненные», по умолчанию скрыты
 *
 * Плюс §1 (п.4-8): список ~65%, контекстная панель ~35% минимум 300px,
 * при узком экране панель уходит в drawer.
 */

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useAuth } from "@/components/AuthProvider";
import { IconPlus } from "@/components/icons";
import { TaskChatBody, useTaskChat } from "@/components/TaskChat";
import {
  Button,
  ButtonLink,
  Card,
  DoneTaskRow,
  EmptyState,
  ErrorState,
  Modal,
  ReviewChip,
  SectionTitle,
  Skeleton,
  Stat,
  Tabs,
  TaskItem,
  priorityLabel,
} from "@/components/ui";
import { api, Digest, TodayPayload, Task } from "@/lib/api";
import { dateRu, dateTimeRu, money, relativeDay, TASK_TYPE_LABELS } from "@/lib/format";

type FilterKey =
  | "all"
  | "overdue"
  | "waiting"
  | "payment"
  | "call"
  | "document"
  | "delivery"
  | "review"
  | "done";

type UndoAction =
  | { kind: "complete"; task: Task }
  | { kind: "reschedule"; task: Task; previousDueDate: string | null }
  | { kind: "waiting"; task: Task; previousWaitingUntil: string | null };

const FILTERS: { key: FilterKey; label: string }[] = [
  { key: "all", label: "Все" },
  { key: "overdue", label: "Просрочено" },
  { key: "waiting", label: "Ожидания" },
  { key: "payment", label: "Оплаты" },
  { key: "call", label: "Звонки" },
  { key: "document", label: "Документы" },
  { key: "delivery", label: "Поставки" },
  { key: "review", label: "Уточнить" },
  { key: "done", label: "Выполненные" },
];

/** Перенос на N дней вперёд — быстрые кнопки в диалоге (п.26, п.74). */
const SHIFTS = [
  { days: 1, label: "Завтра" },
  { days: 3, label: "+3 дня" },
  { days: 7, label: "Через неделю" },
];

function isoDate(offsetDays = 0): string {
  const d = new Date();
  d.setDate(d.getDate() + offsetDays);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export default function TodayPage() {
  const { user } = useAuth();
  const [data, setData] = useState<TodayPayload | null>(null);
  // п.23: короткая сводка «что сегодня». Ошибка здесь не ломает экран.
  const [digest, setDigest] = useState<Digest | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [filter, setFilter] = useState<FilterKey>("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [undo, setUndo] = useState<UndoAction | null>(null);
  const undoTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** Защита от повторов клика: пока запрос по задаче идёт, второй не уходит. */
  const inFlight = useRef<Set<string>>(new Set());
  /** Ошибка последнего действия по строке: показываем у задачи, данные не теряем. */
  const [actionErrors, setActionErrors] = useState<Record<string, string>>({});
  /** «Жду до…»: пока идёт запрос, блокируем кнопку этой строки. */
  const [waitingBusyId, setWaitingBusyId] = useState<string | null>(null);
  const chat = useTaskChat();

  const load = useCallback(async () => {
    setError(null);
    try {
      const [payload, summary] = await Promise.all([
        api<TodayPayload>("/tasks/today"),
        api<Digest>("/digest").catch(() => null),
      ]);
      setData(payload);
      setDigest(summary);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось загрузить план на день");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => () => {
    if (undoTimer.current) clearTimeout(undoTimer.current);
  }, []);

  /*
    Пункт 7: шторка с подробностями задачи закрывается по Esc.
    На планшете с клавиатурой и при работе в браузере это ожидаемое
    поведение; раньше помогала только кнопка «Закрыть» и тап по фону.
  */
  useEffect(() => {
    if (!sheetOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setSheetOpen(false);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [sheetOpen]);

  const items = data?.items ?? [];
  const doneItems = data?.done ?? [];

  /** Строка «сегодня» в формате сервера — общая для всех сравнений. */
  const todayIso = useMemo(() => isoDate(), []);

  /**
   * п.9 «30 идей»: каждая цифра плана должна открывать свой список.
   * Раньше «Просрочено» было только числом — менеджер видел 5 просрочек,
   * но не мог посмотреть, какие именно, и шёл искать их вручную.
   */
  const visible = useMemo(() => {
    if (filter === "done") return [];
    if (filter === "all") return items;
    if (filter === "review") return items.filter((t) => t.needs_review);
    if (filter === "overdue") {
      return items.filter((t) => Boolean(t.due_date) && (t.due_date as string) < todayIso);
    }
    if (filter === "waiting") return items.filter((t) => t.event_kind === "waiting");
    return items.filter((t) => t.type === filter);
  }, [items, filter, todayIso]);

  const selected = useMemo(
    () => [...items, ...doneItems].find((t) => t.id === selectedId) ?? null,
    [items, doneItems, selectedId],
  );

  const counts = useMemo(() => {
    const acc: Record<FilterKey, number> = {
      all: items.length,
      overdue: 0,
      waiting: 0,
      payment: 0,
      call: 0,
      document: 0,
      delivery: 0,
      review: 0,
      done: doneItems.length,
    };
    for (const t of items) {
      if (t.type === "payment") acc.payment += 1;
      if (t.type === "call") acc.call += 1;
      if (t.type === "document") acc.document += 1;
      if (t.type === "delivery") acc.delivery += 1;
      if (t.needs_review) acc.review += 1;
      if (t.due_date && t.due_date < todayIso) acc.overdue += 1;
      if (t.event_kind === "waiting") acc.waiting += 1;
    }
    return acc;
  }, [items, doneItems, todayIso]);

  function clearActionError(taskId: string) {
    setActionErrors((prev) => {
      if (!(taskId in prev)) return prev;
      const next = { ...prev };
      delete next[taskId];
      return next;
    });
  }

  async function cancelUndo() {
    if (!undo) return;
    const action = undo;
    setUndo(null);
    if (undoTimer.current) clearTimeout(undoTimer.current);
    const { task } = action;
    try {
      if (action.kind === "complete") {
        await api(`/tasks/${task.id}/reopen`, { method: "POST" });
      } else if (action.kind === "reschedule") {
        await api(`/tasks/${task.id}/reschedule`, {
          method: "POST",
          body: {
            due_date: action.previousDueDate,
            due_at: null,
            reason: "Отмена переноса",
          },
        });
      } else {
        await api(`/tasks/${task.id}/waiting`, {
          method: "POST",
          body: { waiting_until: action.previousWaitingUntil },
        });
      }
      await load();
    } catch (err) {
      setActionErrors((prev) => ({
        ...prev,
        [task.id]: err instanceof Error ? err.message : "Не удалось отменить действие",
      }));
    }
  }

  function showUndo(action: UndoAction) {
    if (undoTimer.current) clearTimeout(undoTimer.current);
    setUndo(action);
    undoTimer.current = setTimeout(() => setUndo(null), 8000);
  }

  /** Пункт 25 и 30: закрытие без перезагрузки + отмена действия. */
  async function complete(task: Task) {
    if (inFlight.current.has(task.id)) return;
    inFlight.current.add(task.id);
    setBusyId(task.id);
    clearActionError(task.id);
    try {
      await api(`/tasks/${task.id}/complete`, { method: "POST", body: { result_note: null } });
      showUndo({ kind: "complete", task });
      if (selectedId === task.id) setSelectedId(null);
      await load();
    } catch (err) {
      const message = err instanceof Error ? err.message : "Не удалось закрыть задачу";
      setError(message);
      setActionErrors((prev) => ({ ...prev, [task.id]: message }));
    } finally {
      inFlight.current.delete(task.id);
      setBusyId(null);
    }
  }

  async function reopen(taskId: string) {
    if (inFlight.current.has(taskId)) return;
    inFlight.current.add(taskId);
    setBusyId(taskId);
    clearActionError(taskId);
    try {
      await api(`/tasks/${taskId}/reopen`, { method: "POST" });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось вернуть задачу");
    } finally {
      inFlight.current.delete(taskId);
      setBusyId(null);
    }
  }

  async function reschedule(taskId: string, dateValue: string) {
    if (inFlight.current.has(taskId)) return;
    const previous = items.find((t) => t.id === taskId) ?? null;
    inFlight.current.add(taskId);
    setBusyId(taskId);
    clearActionError(taskId);
    try {
      await api(`/tasks/${taskId}/reschedule`, {
        method: "POST",
        body: { due_date: dateValue, due_at: null, reason: "Перенос с экрана «Сегодня»" },
      });
      if (previous) {
        showUndo({ kind: "reschedule", task: previous, previousDueDate: previous.due_date });
      }
      await load();
    } catch (err) {
      const message = err instanceof Error ? err.message : "Не удалось перенести задачу";
      setError(message);
      setActionErrors((prev) => ({ ...prev, [taskId]: message }));
    } finally {
      inFlight.current.delete(taskId);
      setBusyId(null);
    }
  }

  /** «Жду до…»: дата, до которой ждём клиента. */
  async function waitingUntil(taskId: string, dateValue: string) {
    if (inFlight.current.has(taskId) || waitingBusyId === taskId) return;
    const previous = items.find((t) => t.id === taskId) ?? null;
    inFlight.current.add(taskId);
    setWaitingBusyId(taskId);
    clearActionError(taskId);
    try {
      await api(`/tasks/${taskId}/waiting`, {
        method: "POST",
        body: { waiting_until: dateValue },
      });
      if (previous) {
        showUndo({
          kind: "waiting",
          task: previous,
          previousWaitingUntil: previous.waiting_until ?? null,
        });
      }
      await load();
    } catch (err) {
      const message = err instanceof Error ? err.message : "Не удалось задать ожидание";
      setError(message);
      setActionErrors((prev) => ({ ...prev, [taskId]: message }));
    } finally {
      inFlight.current.delete(taskId);
      setWaitingBusyId(null);
    }
  }

  const todayLabel = new Date().toLocaleDateString("ru-RU", {
    weekday: "long",
    day: "numeric",
    month: "long",
  });
  const firstName = user?.full_name?.split(" ")[0] ?? "";

  if (error && !data) {
    return (
      <div className="mx-auto max-w-[1240px]">
        <ErrorState description={error} onRetry={() => { setLoading(true); void load(); }} />
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-[1600px]">
      {/*
        Заголовок страницы. Кнопку «Новая заметка» здесь не дублируем:
        она уже есть в топбаре (п.3). Две одинаковые кнопки на одном
        экране — избыточность (п.11), проверено скриншотом.
      */}
      <header className="mb-4">
        <h1 className="text-[24px] font-semibold leading-tight tracking-[-0.028em] text-ink">
          Сегодня
        </h1>
        <p className="mt-1 text-[13px] capitalize text-[var(--muted)]">
          {todayLabel}
          {firstName ? ` · ${firstName}` : ""}
        </p>
        {/*
          п.23: сводка одной строкой. Это то самое «стоит ли открывать
          систему»: менеджер видит цифры до того, как начал читать задачи.

          п.27: место под сводку занято всегда. Раньше блок появлялся после
          ответа сервера и сдвигал вниз все KPI — это и был CLS 0.11.
          Скелетон той же высоты удерживает макет на месте.
        */}
        {digest ? (
          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-control border border-[var(--border)] bg-canvas px-3 py-2">
            <p className="text-[12.5px] leading-snug text-ink">{digest.text}</p>
            <span className="text-[11.5px] text-[var(--muted)]">
              {digest.digest_time
                ? `Колокольчик приходит в ${digest.digest_time}`
                : "Утренняя сводка выключена"}
            </span>
          </div>
        ) : (
          <div className="mt-2" aria-hidden>
            <Skeleton className="h-[38px] rounded-control" />
          </div>
        )}
      </header>

      {/*
        Пункт 19: компактные KPI. Пункт 20: они же работают фильтрами.
        Сетка 3x2 на мобильном и строка на десктопе — иначе пятая плашка
        растягивалась на всю ширину (видно на скриншоте 390px).
      */}
      <div className="mb-4 grid grid-cols-3 gap-2 sm:flex sm:flex-wrap">
        {loading ? (
          Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-[62px] flex-1 rounded-control sm:w-[120px] sm:flex-none" />)
        ) : (
          <>
            <Stat
              label="На сегодня"
              value={data?.counters.today ?? 0}
              tone="primary"
              active={filter === "all"}
              onClick={() => setFilter("all")}
            />
            {/*
              п.9: цифра открывает список. Раньше «Просрочено» было только
              числом — менеджер видел проблему, но не мог сразу на неё перейти.
            */}
            <Stat
              label="Просрочено"
              value={data?.counters.overdue ?? 0}
              tone={(data?.counters.overdue ?? 0) > 0 ? "danger" : "neutral"}
              active={filter === "overdue"}
              onClick={() => setFilter("overdue")}
            />
            <Stat
              label="Ожидания"
              value={counts.waiting}
              tone={counts.waiting > 0 ? "warning" : "neutral"}
              active={filter === "waiting"}
              onClick={() => setFilter("waiting")}
            />
            <Stat
              label="Оплаты"
              value={data?.counters.payments ?? 0}
              tone={(data?.counters.payments ?? 0) > 0 ? "warning" : "neutral"}
              active={filter === "payment"}
              onClick={() => setFilter("payment")}
            />
            <Stat
              label="Уточнить"
              value={data?.counters.review ?? 0}
              tone={(data?.counters.review ?? 0) > 0 ? "warning" : "neutral"}
              active={filter === "review"}
              onClick={() => setFilter("review")}
            />
            <Stat
              label="Выполнено"
              value={data?.counters.done_today ?? 0}
              tone="success"
              active={filter === "done"}
              onClick={() => setFilter("done")}
            />
          </>
        )}
      </div>

      {/*
        п.27: «начните с просроченной» тоже резервирует место. Плашка нужна
        не всегда, но пока данные не пришли, её появление сдвигало список.
      */}
      {loading && (
        <div className="mb-4" aria-hidden>
          <Skeleton className="h-[62px] rounded-card" />
        </div>
      )}
      {!loading && items.length > 0 && (data?.counters.overdue ?? 0) > 0 && (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-card border border-[var(--border)] bg-surface px-3 py-2">
          <div className="min-w-0 flex-1">
            <p className="text-sm font-semibold text-ink">Начните с просроченной задачи</p>
            <p className="break-words text-sm text-[var(--muted)]">{items[0].title}</p>
          </div>
          <Button type="button" size="sm" variant="outline" onClick={() => {
            setSelectedId(items[0].id);
            setSheetOpen(true);
          }}>Открыть задачу</Button>
        </div>
      )}

      {error && data && (
        <div className="mb-3 flex flex-wrap items-center gap-3 rounded-control border border-[var(--danger)] bg-[var(--danger-soft)] px-3.5 py-2.5 text-[13px] text-[var(--danger)]">
          <span className="min-w-0 flex-1">{error}</span>
          <Button variant="outline" size="sm" onClick={() => void load()}>
            Повторить
          </Button>
        </div>
      )}

      {/* Пункт 4-6: список ~65%, контекст ~35% (мин. 300px) */}
      <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1.85fr)_minmax(300px,1fr)]">
        {/* ---------------------------------------------------- список задач */}
        <Card padded={false} className="overflow-hidden">
          <div className="border-b border-[var(--border)] px-4 pb-3 pt-3.5">
            <div className="mb-3 flex items-center justify-between gap-2">
              <h2 className="text-[16.5px] font-semibold tracking-[-0.015em] text-ink">
                План на день
              </h2>
              <span className="shrink-0 text-[12.5px] text-[var(--muted)]">
                {filter === "done" ? `${doneItems.length} закрыто` : `${visible.length} задач`}
              </span>
            </div>
            <Tabs items={FILTERS.map((f) => ({ ...f, count: counts[f.key] }))} value={filter} onChange={setFilter} />
          </div>

          <div key={filter} className={`min-h-[280px] px-2 py-2 ${loading ? "" : "forteon-tab-panel"}`}>
            {loading ? (
              <div className="space-y-1.5 px-2 py-1">
                {Array.from({ length: 5 }).map((_, i) => (
                  <Skeleton key={i} className="h-[62px] rounded-control" />
                ))}
              </div>
            ) : filter === "done" ? (
              doneItems.length ? (
                <div className="space-y-0.5">
                  {doneItems.map((task) => (
                    <DoneTaskRow
                      key={task.id}
                      task={task}
                      onReopen={busyId === task.id ? undefined : () => void reopen(task.id)}
                    />
                  ))}
                </div>
              ) : (
                <EmptyState
                  title="Сегодня ещё ничего не закрыто"
                  description="Закрытые задачи появятся здесь с временем завершения."
                />
              )
            ) : visible.length ? (
              <div className="space-y-0.5">
                {visible.map((task) => (
                  <TaskItem
                    key={task.id}
                    task={task}
                    active={selectedId === task.id}
                    busy={busyId === task.id}
                    onSelect={() => {
                      setSelectedId(task.id);
                      setSheetOpen(true);
                    }}
                    onComplete={() => void complete(task)}
                    onReschedule={() => {
                      setSelectedId(task.id);
                      setSheetOpen(true);
                    }}
                    onSnooze={(date) => void reschedule(task.id, date)}
                    onWaitingUntil={(date) => void waitingUntil(task.id, date)}
                    waitingBusy={waitingBusyId === task.id}
                    actionError={actionErrors[task.id] ?? null}
                    onDismissError={() => clearActionError(task.id)}
                  />
                ))}
              </div>
            ) : (
              /* Пункт 29: понятное пустое состояние + кнопка «Добавить заметку» */
              <EmptyState
                title={
                  filter === "all"
                    ? "На сегодня задач со сроком нет"
                    : "В этом фильтре задач нет"
                }
                description={
                  filter === "all"
                    ? "Задачи появляются из заметок: AI извлекает срок и тип. Задач без срока — в блоке «Уточнить»."
                    : "Выберите другой фильтр или добавьте заметку — AI предложит задачи."
                }
                action={
                  <div className="flex flex-wrap justify-center gap-2">
                    <ButtonLink href="/notes" size="sm">
                      Добавить заметку
                    </ButtonLink>
                    {filter === "all" ? (
                      <ButtonLink href="/planner" variant="outline" size="sm">
                        Открыть планировщик
                      </ButtonLink>
                    ) : (
                      <Button variant="outline" size="sm" onClick={() => setFilter("all")}>
                        Показать все
                      </Button>
                    )}
                  </div>
                }
              />
            )}
          </div>

          {/* Пункт 31: переключатель выполненных */}
          {!loading && doneItems.length > 0 && filter !== "done" && (
            <div className="border-t border-[var(--border)] px-3 py-2">
              <button
                type="button"
                onClick={() => setFilter("done")}
                /* Пункт 11: зона нажатия не меньше 44px на телефоне. */
                className="focus-ring inline-flex min-h-[44px] items-center rounded-lg px-2 py-1.5 text-[13px] font-medium text-primary transition-colors hover:bg-[var(--primary-soft)] sm:min-h-0"
              >
                Показать выполненные ({doneItems.length})
              </button>
            </div>
          )}
        </Card>

        {/* ------------------------------------------- контекстная панель (п.6) */}
        <div className="space-y-3">
          <ContextPanel
            task={selected}
            onReschedule={reschedule}
            onClose={() => setSelectedId(null)}
            busy={busyId === selected?.id}
            onOpenChat={(id) => void chat.open(id)}
          />

          {/* Уточнения без срока — часть работы, но не в основном списке */}
          {!loading && (data?.counters.review ?? 0) > 0 && (
            <Card>
              <SectionTitle
                title="Требуют уточнения"
                subtitle="AI не определил срок — решите, когда это сделать"
              />
              <Link
                href="/planner"
                className="focus-ring inline-flex min-h-[44px] items-center gap-1.5 rounded-lg text-[13.5px] font-medium text-primary hover:underline"
              >
                Открыть {data?.counters.review} задач <span aria-hidden>→</span>
              </Link>
            </Card>
          )}
        </div>
      </div>

      {/* ------------------------------------------------- мобильный drawer (п.8) */}
      {sheetOpen && selected && (
        <div className="fixed inset-0 z-[55] xl:hidden">
          <button
            type="button"
            className="forteon-overlay absolute inset-0 bg-[#0b1220]/45"
            onClick={() => setSheetOpen(false)}
            aria-label="Закрыть подробности"
          />
          <div className="forteon-floating forteon-sheet forteon-task-sheet absolute inset-x-0 bottom-0 max-h-[82dvh] overflow-y-auto overscroll-contain bg-surface p-4">
            <div className="mx-auto mb-3 h-1 w-10 rounded-full bg-[var(--border-strong)]" />
            <TaskContextContent
              task={selected}
              onReschedule={reschedule}
              onClose={() => setSheetOpen(false)}
              busy={busyId === selected.id}
              onOpenChat={(id) => void chat.open(id)}
            />
          </div>
        </div>
      )}

      {/* Задача как чат — из «Сегодня» тоже */}
      <Modal
        open={Boolean(chat.taskId)}
        title={chat.chat?.task.title ?? "Задача"}
        onClose={chat.close}
      >
        <TaskChatBody
          chat={chat.chat}
          loading={chat.loading}
          error={chat.error}
          draft={chat.draft}
          sending={chat.sending}
          onDraft={chat.setDraft}
          onRetry={chat.taskId ? () => void chat.open(chat.taskId!) : undefined}
          onHistory
          onSend={async () => {
            const text = chat.draft.trim();
            if (!text || !chat.chat) return;
            chat.setSending(true);
            chat.setError(null);
            try {
              await api(`/clients/${chat.chat.client.id}/notes`, {
                method: "POST",
                body: { body: text, run_ai: true, source_type: "text" },
              });
              chat.setDraft("");
              await chat.reload();
              await load();
            } catch (err) {
              chat.setError(
                err instanceof Error
                  ? `Заметка не сохранена: ${err.message}. Текст остался в поле.`
                  : "Заметка не сохранена.",
              );
            } finally {
              chat.setSending(false);
            }
          }}
        />
      </Modal>

      {/* Пункт 25: отмена закрытия (undo) */}
      {undo && (
        <div className="forteon-floating forteon-glass-inverse fixed bottom-20 left-1/2 z-50 flex w-[min(94vw,420px)] -translate-x-1/2 items-center gap-3 px-4 py-3 text-white lg:bottom-6">
          <span className="min-w-0 flex-1 truncate text-[13.5px]">
            {undo.kind === "complete"
              ? `Задача закрыта: ${undo.task.title}`
              : undo.kind === "reschedule"
                ? `Задача перенесена: ${undo.task.title}`
                : `Ожидание задано: ${undo.task.title}`}
          </span>
          <button
            type="button"
            onClick={() => void cancelUndo()}
            className="focus-ring shrink-0 rounded-lg px-2 py-1 text-[13px] font-semibold text-[#7DD3FC] hover:bg-white/10"
          >
            Отменить
          </button>
        </div>
      )}
    </div>
  );
}

/** Правая панель с подробностями выбранной задачи (п.6, п.24, п.26). */
function ContextPanel({
  task,
  onReschedule,
  onClose,
  busy,
  onOpenChat,
}: {
  task: Task | null;
  onReschedule: (id: string, date: string) => void;
  onClose: () => void;
  busy: boolean;
  onOpenChat: (id: string) => void;
}) {
  return (
    <Card className="sticky top-[80px] hidden xl:block">
      {task ? (
        <TaskContextContent
          task={task}
          onReschedule={onReschedule}
          onClose={onClose}
          busy={busy}
          onOpenChat={onOpenChat}
        />
      ) : (
        <div className="py-6 text-center">
          <div className="mx-auto mb-3 grid h-11 w-11 place-items-center rounded-full bg-[var(--surface-3)] text-[var(--muted)]">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
              <path d="M9 5h11M9 12h11M9 19h11M4 5h.01M4 12h.01M4 19h.01" />
            </svg>
          </div>
          <p className="text-[14px] font-medium text-ink">Выберите задачу</p>
          <p className="mx-auto mt-1 max-w-[240px] text-[12.5px] leading-relaxed text-[var(--muted)]">
            Здесь появятся клиент, срок, тип и ссылки на исходную заметку.
          </p>
        </div>
      )}
    </Card>
  );
}

function TaskContextContent({
  task,
  onReschedule,
  onClose,
  busy,
  onOpenChat,
}: {
  task: Task;
  onReschedule: (id: string, date: string) => void;
  onClose: () => void;
  busy: boolean;
  onOpenChat: (id: string) => void;
}) {
  return (
    <div>
      <div className="mb-3 flex items-start justify-between gap-2">
        <h3 className="min-w-0 text-[15.5px] font-semibold leading-snug text-ink">{task.title}</h3>
        <button
          type="button"
          onClick={onClose}
          aria-label="Закрыть"
          className="focus-ring grid h-8 w-8 shrink-0 place-items-center rounded-lg text-[var(--muted)] hover:bg-[var(--surface-3)]"
        >
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2">
            <path d="M18 6L6 18M6 6l12 12" />
          </svg>
        </button>
      </div>

      <dl className="space-y-2 text-[13px]">
        <Row label="Клиент">
          <Link
            href={`/clients/${task.client_id}`}
            className="focus-ring font-medium text-primary hover:underline"
          >
            {task.client_name ?? "Открыть клиента"}
          </Link>
        </Row>
        <Row label="Срок">{relativeDay(task.due_date)}</Row>
        {task.due_at && <Row label="Время">{dateTimeRu(task.due_at)}</Row>}
        <Row label="Дата">{task.due_date ? dateRu(task.due_date) : "не указана"}</Row>
        {task.waiting_until && (
          <Row label="Жду до">
            {dateRu(task.waiting_until)} · {relativeDay(task.waiting_until)}
          </Row>
        )}
        <Row label="Тип">{TASK_TYPE_LABELS[task.type] ?? task.type}</Row>
        <Row label="Приоритет">{priorityLabel(task.priority)}</Row>
        <Row label="Источник">
          {task.origin === "ai" ? "AI из заметки" : task.origin === "import" ? "Импорт отчёта" : "Создана вручную"}
        </Row>
      </dl>

      {task.needs_review && (
        <div className="mt-3 rounded-control bg-[var(--warning-soft)] px-3 py-2">
          <ReviewChip reason={task.review_reason} />
          <p className="mt-1 text-[12px] leading-snug text-[#8a5a12]">
            {task.review_reason || "Срок не определён — задайте дату."}
          </p>
        </div>
      )}

      {/* Пункт 26: «Перенести», «Открыть клиента», «Исходная заметка» */}
      <div className="mt-4 space-y-2">
        <p className="text-[11.5px] font-semibold uppercase tracking-[0.05em] text-[var(--muted)]">
          Перенести
        </p>
        <div className="flex flex-wrap gap-1.5">
          {SHIFTS.map((shift) => (
            <button
              key={shift.days}
              type="button"
              disabled={busy}
              onClick={() => onReschedule(task.id, isoDate(shift.days))}
              className="focus-ring h-9 rounded-lg border border-[var(--border-strong)] px-2.5 text-[12.5px] font-medium text-ink transition-colors hover:border-primary hover:text-primary disabled:cursor-not-allowed disabled:opacity-50"
            >
              {shift.label}
            </button>
          ))}
        </div>
        <input
          type="date"
          aria-label="Своя дата"
          defaultValue={task.due_date ?? ""}
          onChange={(event) => {
            if (event.target.value) onReschedule(task.id, event.target.value);
          }}
          className="focus-ring h-9 w-full rounded-lg border border-[var(--border-strong)] px-2.5 text-[12.5px] text-ink"
        />
      </div>

      <div className="mt-4 flex flex-wrap gap-2">
        <Button
          variant="outline"
          size="sm"
          onClick={() => onOpenChat(task.id)}
        >
          Чат по задаче
        </Button>
        <ButtonLink href={`/clients/${task.client_id}`} variant="outline" size="sm">
          Открыть клиента
        </ButtonLink>
        {task.source_note_id ? (
          <ButtonLink href={`/clients/${task.client_id}?tab=notes`} variant="subtle" size="sm">
            Исходная заметка
          </ButtonLink>
        ) : (
          <span className="inline-flex items-center rounded-lg bg-[var(--surface-3)] px-2.5 py-1.5 text-[12px] text-[var(--muted)]">
            Создана вручную
          </span>
        )}
      </div>
    </div>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <dt className="shrink-0 text-[var(--muted)]">{label}</dt>
      <dd className="min-w-0 truncate text-right text-ink">{children}</dd>
    </div>
  );
}
