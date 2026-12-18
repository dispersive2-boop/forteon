"use client";

/**
 * Заметки — §5 (46–64).
 *
 * Компоновка по гайду: слева поиск клиента, в центре лента, снизу
 * закреплённый редактор. Менеджер пишет обычным текстом, система сама
 * находит сроки и обязательства.
 *
 * Что важно и зачем:
 *  - заметка появляется в ленте сразу, со статусом «Анализируется»
 *    (п.56: не заставляем ждать ответа сервера);
 *  - у каждой созданной задачи есть «Почему создана?» с цитатой из
 *    заметки (п.57) — менеджер видит, из какой фразы родилось действие;
 *  - если срок не определён — чип «Уточнить срок» (п.58);
 *  - при ошибке AI текст не пропадает, есть «Повторить разбор» и
 *    «Исправить текст» (п.61–62);
 *  - менеджер никогда не видит ai_status как код и не видит JSON (п.63):
 *    только человеческие формулировки;
 *  - выбранный клиент восстанавливается (п.60).
 */

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { AudioDraft } from "@/components/AudioDraft";
import { useAuth } from "@/components/AuthProvider";

import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorState,
  Modal,
  ReviewChip,
  SectionTitle,
  Skeleton,
  inputClass,
  textareaClass,
} from "@/components/ui";
import { api, Note } from "@/lib/api";
import { PRIORITY_LABELS, TASK_TYPE_LABELS, dateRu, dateTimeRu, formatBytes, fuzzyDueLabel, isOverdue, relativeDay } from "@/lib/format";

type PickerClient = {
  id: string;
  name: string;
  status: string;
  last_note_at: string | null;
  open_tasks: number;
  score: number;
};

/** Задача, которую AI вытащил из заметки (приходит вместе с лентой). */
type NoteTask = {
  project_name?: string | null;
  client_name?: string | null;
  id: string;
  title: string;
  status: string;
  due_date: string | null;
  due_at: string | null;
  priority: string;
  type: string;
  source_quote: string | null;
  needs_review: boolean;
  /** P0 AI Task Extraction 2.0 (см. lib/api.ts). */
  event_kind?: "done" | "todo" | "waiting" | "unclear";
  actor?: "us" | "client";
  review_question?: string | null;
  /** Размытые сроки: период или открытое условие. */
  due_precision?: "exact" | "approx" | "open" | null;
  due_phrase?: string | null;
  due_period_start?: string | null;
  due_period_end?: string | null;
};

type NoteCommitment = {
  description: string;
  promised_by: string;
  due_date: string | null;
  source_quote: string | null;
};

/*
 * `Note.tasks` объявлен как короткий перечень {title, status} для карточки
 * клиента. Лента отдаёт расширенные задачи, поэтому заменяем поле через
 * Omit — иначе пересечение типов даёт NoteTaskRef & NoteTask.
 */
type FeedNote = Omit<Note, "tasks"> & {
  tasks?: NoteTask[];
  commitments?: NoteCommitment[];
  task_count?: number;
  open_task_count?: number;
  /** Локальная запись, которую ещё не подтвердил сервер (п.56). */
  optimistic?: boolean;
  /**
   * п.18–19: кто реально обработал заметку.
   * model = "local-rules" — AI не настроен; "local-rules-fallback" — AI упал.
   */
  model?: string | null;
  used_fallback?: boolean;
  provider_note?: string | null;
};

type SpeechRecognitionLike = {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: (event: {
    resultIndex: number;
    results: { length: number; [index: number]: { isFinal: boolean; 0: { transcript: string } } };
  }) => void;
  onend: () => void;
  onerror: () => void;
  start: () => void;
  stop: () => void;
};

/** Держим ссылку на движок, чтобы можно было остановить диктовку. */
type UploadedFile = { name: string; size: number };

const PAGE_SIZE = 20;
const STORE_CLIENT = "forteon.notes.client";

const EXAMPLES = [
  "Клиент просит КП до 25.11.2026, обещал оплату по счёту №214 до 05.12.2026.",
  "Позвонил, договорились о встрече в пятницу в 15:00 на объекте.",
  "Нужно переделать смету, замечания от 3 ноября. Срок — до конца месяца.",
];

/** «Общались сегодня» / «12 дней назад» — понятнее, чем дата. */
function freshness(iso: string | null): string {
  if (!iso) return "ещё не общались";
  return relativeDay(iso).replace("Сегодня", "сегодня").replace("Завтра", "завтра");
}

function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Человеческая формулировка состояния разбора — без кодов (п.63). */
function aiState(note: FeedNote): { tone: "warning" | "danger" | "neutral"; label: string } | null {
  if (note.optimistic) return { tone: "warning", label: "Анализируется" };
  if (note.ai_status === "pending" || note.ai_status === "queued") {
    return { tone: "warning", label: "Анализируется" };
  }
  if (note.ai_status === "failed") return { tone: "danger", label: "Не удалось разобрать" };
  if (note.ai_status === "skipped") return { tone: "neutral", label: "Сохранено без разбора" };
  return null;
}

type NoteDraft = {
  clientId: string | null;
  body: string;
  dictated: boolean;
  retry?: { clientId: string; body: string; key: string } | null;
};

function storedDraft(key: string): NoteDraft | null {
  try {
    const value = JSON.parse(window.localStorage.getItem(key) || "null");
    return typeof value?.body === "string" ? value : null;
  } catch {
    return null;
  }
}

function persistDraft(key: string, value: NoteDraft | null) {
  try {
    if (value) window.localStorage.setItem(key, JSON.stringify(value));
    else window.localStorage.removeItem(key);
  } catch {
    // Редактор остаётся доступен, если браузер запретил локальное сохранение.
  }
}

export default function NotesPage() {
  return (
    <Suspense fallback={<Skeleton className="h-24" />}>
      <NotesWorkspace />
    </Suspense>
  );
}

function NotesWorkspace() {
  const params = useSearchParams();
  const router = useRouter();
  const free = usePathname() === "/free-note";
  const requestedId = params.get("client_id");
  const voiceRequested = params.get("voice") === "1";
  const { user } = useAuth();
  const draftKey = `forteon.${free ? "free-note" : "notes"}.draft.${user?.id ?? ""}`;
  const [draftClientOpen, setDraftClientOpen] = useState(false);
  /* ---------------------------------------------------------- состояние */
  const [query, setQuery] = useState("");
  const [picker, setPicker] = useState<PickerClient[]>([]);
  const [clientFilter, setClientFilter] = useState<{ id: string; name: string } | null>(null);
  const [notes, setNotes] = useState<FeedNote[]>([]);
  /** Фильтр ленты: только актуальные (ручная отметка менеджера). */
  const [actualOnly, setActualOnly] = useState(false);
  /** id заметки, по которой сейчас сохраняется отметка «Актуальна». */
  const [actualBusyId, setActualBusyId] = useState<string | null>(null);
  const [body, setBody] = useState("");
  const [loading, setLoading] = useState(true);
  const [pickerLoading, setPickerLoading] = useState(false);
  const [sending, setSending] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [feedError, setFeedError] = useState<string | null>(null);
  const [nextBefore, setNextBefore] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [recording, setRecording] = useState(false);
  const [dictated, setDictated] = useState(false);
  const [autoSaveVoice, setAutoSaveVoice] = useState(false);
  const [uploads, setUploads] = useState<UploadedFile[]>([]);
  /** Если правим текст уже сохранённой заметки — держим её id (п.62). */
  const [correcting, setCorrecting] = useState<string | null>(null);
  const [mobileStep, setMobileStep] = useState<"pick" | "write">("pick");
  /** Выбор старой заметки: отправить в анализ или задать ей дату. */
  const [oldNotesOpen, setOldNotesOpen] = useState(false);

  const areaRef = useRef<HTMLTextAreaElement | null>(null);
  const [showText, setShowText] = useState(false);
  const [readingFile, setReadingFile] = useState(false);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const sendLock = useRef(false);
  const pendingNote = useRef<{ clientId: string; body: string; key: string } | null>(null);
  const pollRef = useRef<number | null>(null);

  /* ------------------------------------------------------------ запросы */
  const fetchPicker = useCallback(async (q: string): Promise<PickerClient[]> => {
    const res = await api<{ items: PickerClient[] }>(
      `/clients/picker?limit=20${q ? `&q=${encodeURIComponent(q)}` : ""}`,
    );
    return res.items;
  }, []);

  const feedUrl = useCallback(
    (limit: number, before?: string | null) => {
      const params = new URLSearchParams({ limit: String(limit) });
      if (free) params.set("free", "true");
      else if (clientFilter) params.set("client_id", clientFilter.id);
      if (actualOnly) params.set("actual", "true");
      if (before) params.set("before", before);
      return `/notes/feed?${params.toString()}`;
    },
    [actualOnly, clientFilter, free],
  );

  const loadFirstPage = useCallback(async () => {
    setFeedError(null);
    try {
      const data = await api<{
        items: FeedNote[];
        next_before: string | null;
        has_more: boolean;
      }>(feedUrl(PAGE_SIZE));
      setNotes(data.items);
      setNextBefore(data.next_before);
      setHasMore(Boolean(data.has_more) && Boolean(data.next_before));
    } catch (err) {
      setFeedError(err instanceof Error ? err.message : "Не удалось загрузить ленту");
    }
  }, [feedUrl]);

  const loadOlder: () => Promise<void> = useCallback(async () => {
    if (!nextBefore || loadingOlder) return;
    setLoadingOlder(true);
    try {
      const data = await api<{
        items: FeedNote[];
        next_before: string | null;
        has_more: boolean;
      }>(feedUrl(PAGE_SIZE, nextBefore));
      setNotes((prev) => {
        const seen = new Set(prev.map((n) => n.id));
        return [...prev, ...data.items.filter((n) => !seen.has(n.id))];
      });
      setNextBefore(data.next_before);
      setHasMore(Boolean(data.has_more) && Boolean(data.next_before));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось загрузить более ранние заметки");
    } finally {
      setLoadingOlder(false);
    }
  }, [feedUrl, nextBefore, loadingOlder]);

  /* ------------------------------------------------------- первый рендер */
  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoading(true);
      try {
        const draft = storedDraft(draftKey);
        if (free) {
          setBody(draft?.body ?? "");
          setDictated(draft?.dictated ?? false);
          pendingNote.current = draft?.retry ?? null;
          setClientFilter({ id: "free", name: "Личный план" });
          setAutoSaveVoice(!draft?.body);
          setMobileStep("write");
          return;
        }
        const clientToLoad = draft?.clientId || requestedId;
        setAutoSaveVoice(voiceRequested && !draft?.body);
        const [items, requestedClient] = await Promise.all([
          fetchPicker("").catch(() => []),
          clientToLoad
            ? api<{ id: string; name: string }>(`/clients/${encodeURIComponent(clientToLoad)}`).catch(() => null)
            : Promise.resolve(null),
        ]);
        if (cancelled) return;
        setPicker(items);
        if (draft) {
          setBody(draft.body);
          setDictated(draft.dictated);
          pendingNote.current = draft.retry ?? null;
        }
        const storedId = window.localStorage.getItem(STORE_CLIENT);
        const restored = requestedClient ?? (!draft?.clientId && !requestedId && storedId
          ? items.find((client) => client.id === storedId) : undefined);
        if (!restored) setClientFilter(null);
        if (requestedId && draft?.clientId && draft.clientId !== requestedId) {
          setError("Восстановлен черновик другого клиента. Проверьте адресата перед отправкой.");
        } else if (requestedId && !requestedClient) setError("Не удалось открыть клиента для заметки.");
        if (restored) setClientFilter({ id: restored.id, name: restored.name });
        setMobileStep(restored || requestedId || draft?.body ? "write" : "pick");
      } catch {
        if (!cancelled) setPicker([]);
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [draftKey, fetchPicker, free, requestedId, voiceRequested]);

  useEffect(() => {
    if (loading || sending || correcting) return;
    const value = body.trim() ? { clientId: clientFilter?.id ?? null, body, dictated, retry: pendingNote.current } : null;
    persistDraft(draftKey, value);
  }, [body, clientFilter?.id, correcting, dictated, draftKey, loading, sending]);

  // Лента грузится после того, как определились с фильтром клиента
  useEffect(() => {
    if (loading) return;
    void loadFirstPage();
  }, [loading, loadFirstPage]);

  useEffect(() => {
    if (loading || window.matchMedia("(min-width: 1024px)").matches) return;
    window.scrollTo({ top: 0 });
  }, [loading, mobileStep]);

  // Поиск клиента с задержкой, чтобы не дёргать сервер на каждую букву
  useEffect(() => {
    if (free) return;
    let cancelled = false;
    setPickerLoading(true);
    const id = setTimeout(async () => {
      try {
        const items = await fetchPicker(query.trim());
        if (!cancelled) setPicker(items);
      } catch {
        if (!cancelled) setPicker([]);
      } finally {
        if (!cancelled) setPickerLoading(false);
      }
    }, 260);
    return () => {
      cancelled = true;
      clearTimeout(id);
    };
  }, [query, fetchPicker, free]);

  useEffect(() => {
    return () => {
      if (pollRef.current) window.clearTimeout(pollRef.current);
      const recognition = recognitionRef.current;
      recognitionRef.current = null;
      recognition?.stop();
    };
  }, []);

  /* ------------------------------------------------------------- выбор */
  const chooseClient = useCallback((client: { id: string; name: string } | null) => {
    setClientFilter(client);
    try {
      if (client) window.localStorage.setItem(STORE_CLIENT, client.id);
      else window.localStorage.removeItem(STORE_CLIENT);
    } catch {
      /* приватный режим */
    }
    setMobileStep(client ? "write" : "pick");
    if (client) areaRef.current?.focus();
  }, []);

  /* -------------------------------------------------- ожидание разбора AI */
  const pollNote = useCallback(
    (noteId: string) => {
      let attempts = 0;
      const tick = async () => {
        attempts += 1;
        try {
          const status = await api<{ ai_status: string }>(`/notes/${noteId}/ai-status`);
          if (status.ai_status !== "pending" && status.ai_status !== "queued") {
            await loadFirstPage();
            window.dispatchEvent(new Event("forteon:notifications"));
            return;
          }
        } catch {
          /* один сбой не должен ломать ожидание */
        }
        if (attempts < 12) {
          pollRef.current = window.setTimeout(tick, 1000);
        }
      };
      pollRef.current = window.setTimeout(tick, 900);
    },
    [loadFirstPage],
  );

  /* ----------------------------------------------------------- отправка */
  async function send(value = body, source: "text" | "voice" = dictated ? "voice" : "text") {
    if (sendLock.current || !value.trim()) return;
    if (!clientFilter) {
      setError("Сначала выберите клиента слева.");
      return;
    }

    const text = value.trim();
    const target = clientFilter;
    sendLock.current = true;

    // Исправление уже сохранённой заметки: PATCH, затем повторный разбор (п.62)
    if (correcting) {
      setSending(true);
      setError(null);
      try {
        await api(`/notes/${correcting}`, { method: "PATCH", body: { body: text } });
        await api(`/notes/${correcting}/reprocess`, { method: "POST" });
        setBody("");
        setCorrecting(null);
        const id = correcting;
        setNotes((prev) =>
          prev.map((n) => (n.id === id ? { ...n, body: text, ai_status: "pending" } : n)),
        );
        pollNote(id);
      } catch (err) {
        // Текст остаётся в поле — менеджер не теряет работу (п.61)
        setError(err instanceof Error ? err.message : "Не удалось сохранить исправление");
      } finally {
        sendLock.current = false;
        setSending(false);
      }
      return;
    }

    setSending(true);
    setError(null);

    if (pendingNote.current?.clientId !== target.id || pendingNote.current.body !== text) {
      pendingNote.current = { clientId: target.id, body: text, key: window.crypto?.randomUUID?.() ?? `note-${Date.now()}-${Math.random().toString(36).slice(2)}` };
    }
    const noteKey = pendingNote.current.key;
    persistDraft(draftKey, { clientId: target.id, body: text, dictated: source === "voice", retry: pendingNote.current });
    const tempId = `temp-${noteKey}`;
    const optimistic: FeedNote = {
      id: tempId,
      client_id: target.id,
      project_id: null,
      body: text,
      source_type: source,
      ai_status: "pending",
      ai_error: null,
      created_at: new Date().toISOString(),
      version: 1,
      client_name: target.name,
      tasks: [],
      commitments: [],
      optimistic: true,
    };
    // Заметка видна сразу, ещё до ответа сервера (п.56)
    setNotes((prev) => [optimistic, ...prev]);
    setBody("");
    setDictated(false);
    setUploads([]);

    try {
      const note = await api<Note>(free ? "/notes/free" : `/clients/${target.id}/notes`, {
        method: "POST",
        body: { body: text, run_ai: true, source_type: source, idempotency_key: noteKey },
      });
      pendingNote.current = null;
      persistDraft(draftKey, null);
      setNotes((prev) =>
        prev.map((n) =>
          n.id === tempId
            ? { ...n, id: note.id, created_at: note.created_at, optimistic: false }
            : n,
        ),
      );
      pollNote(note.id);
      window.dispatchEvent(new Event("forteon:notifications"));
      if (!free) {
        try {
          setPicker(await fetchPicker(""));
        } catch {
          /* список клиентов не критичен */
        }
      }
    } catch (err) {
      // Убираем пустышку и возвращаем текст, чтобы не потерять работу
      setNotes((prev) => prev.filter((n) => n.id !== tempId));
      setBody(text);
      setDictated(source === "voice");
      setError(
        err instanceof Error
          ? `Заметка не сохранена: ${err.message}. Текст остался в редакторе — попробуйте отправить ещё раз.`
          : "Заметка не сохранена. Текст остался в редакторе — попробуйте ещё раз.",
      );
    } finally {
      sendLock.current = false;
      setSending(false);
    }
  }

  /* ------------------------------------------------- повторный разбор */
  const reprocess = useCallback(
    async (noteId: string) => {
      setNotes((prev) =>
        prev.map((n) => (n.id === noteId ? { ...n, ai_status: "pending", ai_error: null } : n)),
      );
      try {
        await api(`/notes/${noteId}/reprocess`, { method: "POST" });
        pollNote(noteId);
      } catch (err) {
        setNotes((prev) =>
          prev.map((n) => (n.id === noteId ? { ...n, ai_status: "failed" } : n)),
        );
        setError(err instanceof Error ? err.message : "Не удалось повторить разбор");
      }
    },
    [pollNote],
  );

  /**
   * «Актуальна» / «Снять отметку» — ручной флаг менеджера. Снятие убирает
   * заметку из списка «Актуальные», но не удаляет её из истории и не зависит
   * от ИИ и статусов задач. Сохраняется на сервере, переживает перезагрузку.
   */
  const toggleActual = useCallback(
    async (note: FeedNote) => {
      if (note.optimistic || actualBusyId === note.id) return;
      // «Актуальные» — ручной список: true только после явной отметки.
      const next = !(note.is_actual === true);
      setActualBusyId(note.id);
      setError(null);
      setNotes((prev) => prev.map((n) => (n.id === note.id ? { ...n, is_actual: next } : n)));
      try {
        const updated = await api<Note>(`/notes/${note.id}`, {
          method: "PATCH",
          body: { is_actual: next },
        });
        setNotes((prev) =>
          prev.map((n) => (n.id === note.id ? { ...n, is_actual: updated.is_actual ?? next } : n)),
        );
        if (actualOnly && !next) {
          setNotes((prev) => prev.filter((n) => n.id !== note.id));
        }
      } catch (err) {
        setNotes((prev) =>
          prev.map((n) => (n.id === note.id ? { ...n, is_actual: !next } : n)),
        );
        setError(err instanceof Error ? err.message : "Не удалось сохранить отметку «Актуальна»");
      } finally {
        setActualBusyId(null);
      }
    },
    [actualBusyId, actualOnly],
  );

  /**
   * Старая заметка: разбор запускается только после явного действия менеджера.
   * Ждём ответ сервера (а не опрос, как у новой заметки): разбор синхронный,
   * и после него сразу перезагружаем ленту, чтобы показать новые задачи.
   */
  const analyzeOldNote = useCallback(
    async (noteId: string) => {
      await api(`/notes/${noteId}/reprocess`, { method: "POST" });
      await loadFirstPage();
      window.dispatchEvent(new Event("forteon:notifications"));
    },
    [loadFirstPage],
  );

  const saveOldNoteDate = useCallback(async (noteId: string, noteDate: string | null) => {
    const updated = await api<Note>(`/notes/${noteId}`, {
      method: "PATCH",
      body: { note_date: noteDate },
    });
    setNotes((prev) =>
      prev.map((n) => (n.id === noteId ? { ...n, note_date: updated.note_date ?? null } : n)),
    );
  }, []);

  const startCorrection = useCallback(
    (note: FeedNote) => {
      setCorrecting(note.id);
      setBody(note.body);
      if (!free && note.client_id) chooseClient({ id: note.client_id, name: note.client_name || "Клиент" });
      setMobileStep("write");
      requestAnimationFrame(() => areaRef.current?.focus());
    },
    [chooseClient, free],
  );

  /* ------------------------------------------------------------ вложения */
  async function attach(file: File) {
    setReadingFile(true);
    setError(null);
    const form = new FormData();
    form.append("file", file);
    try {
      const result = await api<{ text: string }>("/notes/document-text", { method: "POST", body: form });
      setBody((current) => [current.trim(), `Документ: ${file.name}\n${result.text}`].filter(Boolean).join("\n\n"));
      setUploads((current) => [...current, { name: file.name, size: file.size }]);
      requestAnimationFrame(() => areaRef.current?.focus());
    } catch (error) {
      setError(error instanceof Error ? error.message : "Не удалось прочитать файл.");
    } finally {
      setReadingFile(false);
    }
  }

  /* -------------------------------------------------------------- голос */
  function toggleDictation() {
    const w = window as unknown as {
      SpeechRecognition?: new () => SpeechRecognitionLike;
      webkitSpeechRecognition?: new () => SpeechRecognitionLike;
    };
    const Ctor = w.SpeechRecognition || w.webkitSpeechRecognition;
    if (!Ctor) {
      setError("Диктовка недоступна в этом браузере — наберите текст вручную.");
      return;
    }
    if (recording) {
      recognitionRef.current?.stop();
      return;
    }
    setError(null);
    const rec = new Ctor();
    const draft = body.trim();
    let spoken = "";
    let failed = false;
    rec.lang = "ru-RU";
    rec.interimResults = false;
    rec.continuous = true;
    rec.onresult = (event) => {
      if (recognitionRef.current !== rec) return;
      for (let index = event.resultIndex; index < event.results.length; index += 1) {
        if (event.results[index].isFinal) spoken += ` ${event.results[index][0].transcript}`;
      }
      if (spoken.trim()) {
        setDictated(true);
        setBody([draft, spoken.trim()].filter(Boolean).join(" "));
      }
    };
    rec.onend = () => {
      if (recognitionRef.current !== rec) return;
      recognitionRef.current = null;
      setRecording(false);
      if (!failed && autoSaveVoice && clientFilter && !correcting && spoken.trim()) {
        void send([draft, spoken.trim()].filter(Boolean).join(" "), "voice");
      }
    };
    rec.onerror = () => {
      if (recognitionRef.current !== rec) return;
      failed = true;
      setRecording(false);
      setError("Не удалось распознать речь. Проверьте микрофон и попробуйте снова.");
    };
    recognitionRef.current = rec;
    try {
      rec.start();
      setRecording(true);
    } catch {
      setError("Не удалось открыть микрофон. Проверьте разрешение браузера.");
    }
  }

  /* -------------------------------------------------------- производные */
  const grouped = useMemo(() => {
    const today: FeedNote[] = [];
    const earlier: FeedNote[] = [];
    const now = new Date();
    for (const note of notes) {
      const created = new Date(note.created_at);
      const sameDay =
        created.getDate() === now.getDate() &&
        created.getMonth() === now.getMonth() &&
        created.getFullYear() === now.getFullYear();
      (sameDay ? today : earlier).push(note);
    }
    return { today, earlier };
  }, [notes]);

  const derivedCount = useMemo(
    () => notes.reduce((sum, note) => sum + (note.tasks?.length ?? 0), 0),
    [notes],
  );

  /* ------------------------------------------------------------- разметка */
  if (loading) {
    return (
      <div className="mx-auto max-w-[1280px] space-y-4">
        <Skeleton className="h-24 rounded-card" />
        <div className="grid gap-4 lg:grid-cols-[300px_minmax(0,1fr)]">
          <Skeleton className="h-[420px] rounded-card" />
          <Skeleton className="h-[520px] rounded-card" />
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-[1280px] lg:flex lg:flex-col">
      <header className="mb-4 flex shrink-0 flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-[26px] font-semibold leading-tight tracking-[-0.026em] text-ink sm:text-[28px]">
            {free ? "Свободная заметка" : "Заметки"}
          </h1>
          <p className="mt-1 max-w-2xl text-[14.5px] leading-relaxed text-[var(--muted)]">
            {free ? "Надиктуйте планы и назовите объект в той же фразе, что и действие. Задачи появятся в планировщике."
              : "Опишите, что уже сделано, что нужно сделать и чего ждёте от клиента."}
          </p>
        </div>
        {!free && (
          <Button type="button" variant="outline" size="md" onClick={() => setOldNotesOpen(true)}>
            Старая заметка
          </Button>
        )}
      </header>

      <div className={`grid gap-4 lg:min-h-0 lg:flex-1 ${free ? "lg:grid-cols-1" : "lg:grid-cols-[280px_minmax(0,1fr)]"}`}>
        {/* ------------------------------------------------ поиск клиента */}
        <aside className={`min-h-0 ${free ? "hidden" : mobileStep === "write" ? "hidden lg:block" : ""}`}>
          <Card className="lg:flex lg:h-full lg:min-h-0 lg:flex-col">
            <SectionTitle title="Клиент" subtitle="Выберите клиента для заметки" />

            <div className="relative mb-2">
              <svg
                className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--muted)]"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
              >
                <circle cx="11" cy="11" r="7" />
                <path d="M20 20l-3.6-3.6" />
              </svg>
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Название, ИНН, телефон, контакт"
                aria-label="Найти клиента"
                className="focus-ring h-11 w-full min-w-0 rounded-control border border-[var(--border-strong)] bg-surface pl-9 pr-9 text-[14.5px] text-ink focus:placeholder:text-transparent"
              />
              {query && (
                <button
                  type="button"
                  onClick={() => setQuery("")}
                  aria-label="Сбросить поиск"
                  className="focus-ring absolute right-1.5 top-1/2 grid h-8 w-8 -translate-y-1/2 place-items-center rounded-md text-[var(--muted)] hover:bg-[var(--surface-3)]"
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round">
                    <path d="M18 6L6 18M6 6l12 12" />
                  </svg>
                </button>
              )}
            </div>

            <div className="mb-2 flex flex-wrap gap-1.5">
              <button
                type="button"
                disabled={recording}
                onClick={() => chooseClient(null)}
                className={`focus-ring h-11 min-h-[44px] rounded-lg px-2.5 text-[12.5px] font-medium transition-colors sm:h-8 sm:min-h-8 ${
                  clientFilter
                    ? "bg-[var(--surface-3)] text-[var(--muted)] hover:text-ink"
                    : "bg-primary text-[var(--on-primary)]"
                }`}
              >
                Все клиенты
              </button>
              {clientFilter && (
                <span className="inline-flex h-8 max-w-full items-center gap-1 rounded-lg bg-[var(--primary-soft)] px-2.5 text-[12.5px] font-medium text-primary">
                  <span className="truncate">{clientFilter.name}</span>
                </span>
              )}
            </div>

            {/* Мобильный второй шаг: лента доступна и без выбора клиента (п.64) */}
            <button
              type="button"
              onClick={() => setMobileStep("write")}
              className="focus-ring mb-2 flex h-11 w-full items-center justify-center gap-2 rounded-control bg-[var(--primary-soft)] text-[13.5px] font-medium text-primary lg:hidden"
            >
              Смотреть ленту заметок
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round">
                <path d="M9 18l6-6-6-6" />
              </svg>
            </button>

            <div className="space-y-0.5 rounded-control border border-[var(--border)] p-1.5 lg:min-h-0 lg:flex-1 lg:overflow-y-auto lg:overscroll-contain">
              {pickerLoading && picker.length === 0 && (
                <div className="space-y-1.5 p-1">
                  <Skeleton className="h-11" />
                  <Skeleton className="h-11" />
                  <Skeleton className="h-11" />
                </div>
              )}
              {!pickerLoading && picker.length === 0 && (
                <p className="px-2 py-4 text-center text-[13px] text-[var(--muted)]">
                  Клиенты не найдены. Попробуйте другой запрос.
                </p>
              )}
              {picker.map((client) => {
                const active = clientFilter?.id === client.id;
                return (
                  <button
                    key={client.id}
                    type="button"
                    disabled={recording}
                    onClick={() => chooseClient({ id: client.id, name: client.name })}
                    aria-pressed={active}
                    className={`flex w-full items-center gap-2.5 rounded-lg px-2 py-2.5 text-left transition-colors ${
                      active
                        ? "bg-[var(--primary-soft)] ring-1 ring-[var(--primary)]"
                        : "hover:bg-[var(--surface-2)]"
                    }`}
                  >
                    <span
                      className={`grid h-8 w-8 shrink-0 place-items-center rounded-full text-[12px] font-semibold ${
                        active ? "bg-[var(--primary)] text-white" : "bg-[var(--surface-3)] text-[var(--muted)]"
                      }`}
                    >
                      {client.name.slice(0, 2).toUpperCase()}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span
                        className={`block truncate text-[14px] font-medium ${
                          active ? "text-primary" : "text-ink"
                        }`}
                      >
                        {client.name}
                      </span>
                      <span className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[11.5px] text-[var(--muted)]">
                        <span>{freshness(client.last_note_at)}</span>
                        {client.open_tasks > 0 && (
                          <span className="font-medium text-[var(--warning)]">
                            {client.open_tasks} в работе
                          </span>
                        )}
                      </span>
                    </span>
                  </button>
                );
              })}
            </div>

            <p className="mt-2 text-[11.5px] leading-snug text-[var(--muted)]">
              {query
                ? "Сначала совпадения в названии"
                : "Сначала те, с кем общались недавно"}
            </p>
          </Card>
        </aside>

        <div className={`min-h-0 min-w-0 lg:flex lg:flex-col ${mobileStep === "pick" ? "hidden" : ""}`}>
          {!free && mobileStep === "write" && (
            <button
              type="button"
              disabled={recording}
              onClick={() => setMobileStep("pick")}
              className="focus-ring mb-3 inline-flex h-10 items-center gap-1.5 rounded-control border border-[var(--border-strong)] px-3 text-[13.5px] font-medium text-ink lg:hidden"
            >
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round">
                <path d="M15 18l-6-6 6-6" />
              </svg>
              Выбрать клиента
            </button>
          )}

          {error && (
            <div role="alert" className="mb-3 flex flex-wrap items-start justify-between gap-2 rounded-card border border-[var(--danger)] bg-[var(--danger-soft)] px-3.5 py-2.5 text-[13.5px] text-[var(--danger)]">
              <span className="min-w-0 flex-1">{error}</span>
              <button
                type="button"
                onClick={() => setError(null)}
                className="focus-ring rounded-md px-2 py-0.5 text-[12.5px] font-medium underline decoration-dotted"
              >
                Скрыть
              </button>
            </div>
          )}


          {/* На телефоне редактор перед лентой, на десктопе закреплён под ней. */}
          <Card
            className="forteon-floating mb-4 shrink-0 lg:order-first"
            padded
          >
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <span className="text-[12.5px] font-medium text-[var(--muted)]">
                {correcting ? "Исправление заметки" : "Новая заметка"}
              </span>
              {free ? <span className="text-[13px] text-[var(--muted)]">Личный план</span> : <button type="button" disabled={recording || sending || Boolean(correcting)}
                className="focus-ring max-w-full truncate rounded px-1 text-[13px] font-semibold text-primary"
                aria-expanded={draftClientOpen} onClick={() => { setQuery(""); setDraftClientOpen(!draftClientOpen); }}>
                {clientFilter ? `Клиент: ${clientFilter.name}` : "Выбрать клиента для заметки"}
              </button>}
            </div>

            {!free && draftClientOpen && (
              <div className="mb-3 space-y-2 rounded-control border border-[var(--border)] p-2">
                <input type="search" aria-label="Поиск клиента для черновика" value={query}
                  placeholder="Имя, телефон или ИНН" className={inputClass} onChange={(event) => setQuery(event.target.value)} />
                <div className="flex max-h-32 flex-wrap gap-2 overflow-auto">
                  {picker.slice(0, 12).map((client) => (
                    <Button key={client.id} type="button" size="sm" variant="outline" onClick={() => {
                      chooseClient(client);
                      setDraftClientOpen(false);
                    }}>{client.name}</Button>
                  ))}
                  {!pickerLoading && picker.length === 0 && <p className="text-sm text-[var(--muted)]">Клиенты не найдены.</p>}
                </div>
              </div>
            )}
            <div className="mb-3 flex flex-wrap items-center gap-1.5">
              <input
                ref={fileRef}
                type="file"
                accept=".pdf,.docx,.txt,.jpg,.jpeg,.png,.webp,.tif,.tiff"
                className="hidden"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (file) void attach(file);
                  e.target.value = "";
                }}
              />
              <Button type="button" variant="outline" size="lg" aria-label="Голосовая заметка"
                aria-pressed={recording} disabled={readingFile || sending} onClick={toggleDictation}>
                <svg width="25" height="25" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden>
                  <rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5 11a7 7 0 0014 0M12 18v3M8.5 21h7" />
                </svg>
                {recording ? "Стоп" : "Голос"}
              </Button>
              <Button type="button" variant="outline" size="lg" disabled={recording || sending}
                onClick={() => {
                  setShowText(true);
                  requestAnimationFrame(() => areaRef.current?.focus());
                }}>
                <svg width="25" height="25" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" aria-hidden>
                  <path d="M5 4h14a2 2 0 012 2v10a2 2 0 01-2 2H9l-5 3v-3a2 2 0 01-1-2V6a2 2 0 012-2zM7 9h10M7 13h6" />
                </svg>
                Текст
              </Button>
              <Button type="button" variant="outline" size="lg" aria-label="Разобрать файл"
                loading={readingFile} disabled={recording || sending} onClick={() => fileRef.current?.click()}>
                <span aria-hidden className="text-2xl leading-none">+</span> Файл
              </Button>

            </div>
            {(showText || body || correcting) && (
            <textarea
              ref={areaRef}
              value={body}
              readOnly={recording || sending}
              onChange={(e) => setBody(e.target.value)}
              onKeyDown={(e) => {
                if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                  e.preventDefault();
                  void send();
                }
              }}
              rows={3}
              placeholder="Например: отправить смету в пятницу, проверить оплату в понедельник."
              aria-label="Текст заметки"
              className={`${textareaClass} min-h-[84px] max-h-48 !text-base leading-relaxed`}
            />
            )}

            {uploads.length > 0 && (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {uploads.map((file, index) => (
                  <span
                    key={`${file.name}-${index}`}
                    className="inline-flex max-w-full items-center gap-1.5 rounded-full bg-[var(--surface-3)] px-2.5 py-1 text-[11.5px] text-[var(--muted)]"
                  >
                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                      <path d="M21 11.5a8.4 8.4 0 01-8.5 8.5 8.5 8.5 0 01-3.9-.9L3 21l1.9-5.6A8.5 8.5 0 1121 11.5z" />
                    </svg>
                    <span className="truncate">{file.name}</span>
                    <span className="shrink-0">{formatBytes(file.size)}</span>
                  </span>
                ))}
              </div>
            )}

            <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
              {user && body.trim() && !correcting && (
                <Button type="button" size="sm" variant="ghost" disabled={recording || sending} onClick={() => {
                  sessionStorage.setItem(`forteon.forti.instruction.${user.id}`, body.trim().slice(0, 4000));
                  router.push("/mail");
                }}>Письмо с Форти</Button>
              )}
              <div className="flex-1" />

              {correcting && (
                <Button
                  variant="ghost"
                  size="md"
                  onClick={() => {
                    setCorrecting(null);
                    setBody("");
                  }}
                >
                  Отменить
                </Button>
              )}
              <Button
                onClick={() => void send()}
                loading={sending}
                disabled={!body.trim() || !clientFilter || recording || readingFile}
                size="md"
              >
                {correcting ? "Сохранить и разобрать" : "Разобрать заметку"}
              </Button>
            </div>

            {clientFilter && !correcting && (
              <label className="mt-2 flex items-center gap-2 text-sm text-[var(--muted)]">
                <input type="checkbox" className="accent-primary" checked={autoSaveVoice} disabled={recording}
                  onChange={(e) => setAutoSaveVoice(e.target.checked)} />
                Сохранить и разобрать после диктовки
              </label>
            )}
            {user && <AudioDraft userId={free ? `${user.id}:free` : user.id} disabled={recording || sending} onTranscript={(text) => {
              setBody((current) => [current.trim(), text].filter(Boolean).join(" "));
              setDictated(true);
            }} />}
            {!body && !correcting && (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {EXAMPLES.slice(0, 2).map((example) => (
                  <button
                    key={example}
                    type="button"
                    onClick={() => {
                      setBody(example);
                      areaRef.current?.focus();
                    }}
                    className="focus-ring max-w-full truncate rounded-full border border-[var(--border)] px-2.5 py-1 text-[12px] text-[var(--muted)] transition-colors hover:border-primary hover:text-primary"
                  >
                    {example}
                  </button>
                ))}
              </div>
            )}
          </Card>

          {/* ------------------------------------------------------- лента */}
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2 lg:order-1 lg:shrink-0">
            <h2 className="text-[17px] font-semibold tracking-[-0.015em] text-ink">Лента</h2>
            <div className="flex flex-wrap items-center gap-2">
              <div
                role="group"
                aria-label="Фильтр заметок"
                className="flex rounded-control border border-[var(--border-strong)] bg-[var(--surface-2)] p-0.5"
              >
                <button
                  type="button"
                  aria-pressed={!actualOnly}
                  onClick={() => setActualOnly(false)}
                  className={`focus-ring h-9 min-h-[44px] rounded-[7px] px-3 text-[12.5px] font-medium transition-colors sm:h-8 sm:min-h-8 ${
                    !actualOnly
                      ? "bg-[var(--primary-soft)] text-[var(--primary)] ring-1 ring-inset ring-[var(--primary)]/25"
                      : "text-[var(--muted)] hover:text-ink"
                  }`}
                >
                  Все
                </button>
                <button
                  type="button"
                  aria-pressed={actualOnly}
                  onClick={() => setActualOnly(true)}
                  className={`focus-ring h-9 min-h-[44px] rounded-[7px] px-3 text-[12.5px] font-medium transition-colors sm:h-8 sm:min-h-8 ${
                    actualOnly
                      ? "bg-[var(--primary-soft)] text-[var(--primary)] ring-1 ring-inset ring-[var(--primary)]/25"
                      : "text-[var(--muted)] hover:text-ink"
                  }`}
                >
                  Актуальные
                </button>
              </div>
              <span className="text-[12.5px] text-[var(--muted)]">
                {notes.length > 0
                  ? `Заметки: ${notes.length} · Задачи: ${derivedCount}`
                  : null}
              </span>
            </div>
          </div>

          <div aria-label="Лента заметок" className="min-h-0 lg:order-2 lg:flex-1 lg:pr-2">
            {feedError ? (
              <ErrorState
                title="Лента не загрузилась"
                description={feedError}
                onRetry={() => void loadFirstPage()}
              />
            ) : notes.length === 0 ? (
              <EmptyState
                title={
                  actualOnly
                    ? "Актуальных заметок нет"
                    : clientFilter && !free
                      ? "У этого клиента заметок нет"
                      : "Заметок пока нет"
                }
                description={
                  actualOnly
                    ? "Снимите фильтр, чтобы увидеть всю историю заметок."
                    : free
                      ? "Надиктуйте или напишите первый план."
                      : clientFilter
                        ? "Создайте первую заметку для этого клиента."
                        : "Выберите клиента, чтобы создать заметку."
                }
                action={
                  actualOnly ? (
                    <Button variant="outline" size="sm" onClick={() => setActualOnly(false)}>
                      Показать все заметки
                    </Button>
                  ) : undefined
                }
              />
            ) : (
              <div className="space-y-2.5">
                {grouped.today.length > 0 && (
                  <p className="pt-1 text-[11.5px] font-semibold uppercase tracking-[0.06em] text-[var(--muted)]">
                    Сегодня
                  </p>
                )}
                {grouped.today.map((note) => (
                  <NoteCard
                    key={note.id}
                    note={note}
                    onReprocess={reprocess}
                    onCorrect={startCorrection}
                    onToggleActual={() => void toggleActual(note)}
                    actualBusy={actualBusyId === note.id}
                  />
                ))}

                {grouped.earlier.length > 0 && (
                  <p className="pt-2 text-[11.5px] font-semibold uppercase tracking-[0.06em] text-[var(--muted)]">
                    Ранее
                  </p>
                )}
                {grouped.earlier.map((note) => (
                  <NoteCard
                    key={note.id}
                    note={note}
                    onReprocess={reprocess}
                    onCorrect={startCorrection}
                    onToggleActual={() => void toggleActual(note)}
                    actualBusy={actualBusyId === note.id}
                  />
                ))}

                {hasMore && (
                  <div className="pt-1">
                    <Button
                      variant="outline"
                      size="md"
                      loading={loadingOlder}
                      onClick={() => void loadOlder()}
                      className="w-full"
                    >
                      Показать более ранние
                    </Button>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>

      <OldNotesModal
        open={oldNotesOpen}
        onClose={() => setOldNotesOpen(false)}
        onAnalyze={analyzeOldNote}
        onDateSaved={saveOldNoteDate}
      />
    </div>
  );
}

/* -------------------------------------------------- выбор старой заметки */

/**
 * «Старая заметка» (решение владельца от 17.12.2026): задачи формируются
 * только из заметок, но заметки, созданные раньше, можно выбрать вручную —
 * отправить их текст в анализ или задать им дату, от которой считаются
 * относительные сроки («завтра», «в пятницу»).
 */
function OldNotesModal({
  open,
  onClose,
  onAnalyze,
  onDateSaved,
}: {
  open: boolean;
  onClose: () => void;
  onAnalyze: (noteId: string) => Promise<void>;
  onDateSaved: (noteId: string, noteDate: string | null) => Promise<void>;
}) {
  const [search, setSearch] = useState("");
  const [items, setItems] = useState<FeedNote[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [dateDrafts, setDateDrafts] = useState<Record<string, string>>({});

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    const timer = setTimeout(async () => {
      try {
        const query = new URLSearchParams({ limit: "40" });
        if (search.trim()) query.set("q", search.trim());
        const data = await api<{ items: FeedNote[] }>(`/notes/feed?${query.toString()}`);
        if (!cancelled) setItems(data.items);
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "Не удалось загрузить заметки");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }, 250);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [open, search]);

  async function saveDate(note: FeedNote, analyzeAfter: boolean) {
    const value = (dateDrafts[note.id] ?? note.note_date ?? "").trim();
    if (!value) {
      setError("Выберите дату заметки.");
      return;
    }
    setBusyId(note.id);
    setError(null);
    try {
      await onDateSaved(note.id, value);
      if (analyzeAfter) await onAnalyze(note.id);
      setItems((prev) => prev.map((n) => (n.id === note.id ? { ...n, note_date: value } : n)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось сохранить дату");
    } finally {
      setBusyId(null);
    }
  }

  async function analyze(note: FeedNote) {
    setBusyId(note.id);
    setError(null);
    try {
      await onAnalyze(note.id);
      setItems((prev) => prev.map((n) => (n.id === note.id ? { ...n, ai_status: "ok" } : n)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось отправить заметку в анализ");
    } finally {
      setBusyId(null);
    }
  }

  return (
    <Modal open={open} title="Старая заметка: анализ и дата" onClose={onClose}>
      <p className="mb-3 text-[13px] leading-relaxed text-[var(--muted)]">
        Задачи по-прежнему берутся только из заметок. Здесь можно выбрать заметку,
        созданную раньше, и запустить её разбор заново или задать ей дату — от неё
        посчитаются относительные сроки вроде «завтра» и «в пятницу».
      </p>
      <input
        type="search"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
        placeholder="Поиск по тексту заметки"
        aria-label="Поиск старой заметки"
        className={inputClass}
      />
      {error && <p className="mt-2 text-[12.5px] text-[var(--danger)]">{error}</p>}
      <div className="mt-3 max-h-[52vh] space-y-2 overflow-y-auto pr-1">
        {loading && items.length === 0 && <Skeleton className="h-16" />}
        {!loading && items.length === 0 && (
          <p className="py-4 text-center text-[13px] text-[var(--muted)]">Заметок не найдено.</p>
        )}
        {items.map((note) => {
          const busy = busyId === note.id;
          const dateValue = dateDrafts[note.id] ?? note.note_date ?? "";
          return (
            <div key={note.id} className="rounded-control border border-[var(--border)] p-2.5">
              <div className="mb-1 flex flex-wrap items-center gap-2 text-[12px] text-[var(--muted)]">
                <span className="font-medium text-ink">{note.client_name ?? "Клиент"}</span>
                <span>{dateTimeRu(note.created_at)}</span>
                {note.source_type === "import" && <Badge tone="neutral">импорт</Badge>}
                {note.note_date && <Badge tone="primary">дата заметки: {dateRu(note.note_date)}</Badge>}
              </div>
              <p className="mb-2 line-clamp-3 whitespace-pre-wrap text-[13px] leading-snug text-ink [overflow-wrap:anywhere]">
                {note.body}
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="date"
                  value={dateValue}
                  onChange={(e) => setDateDrafts((prev) => ({ ...prev, [note.id]: e.target.value }))}
                  aria-label="Дата заметки"
                  className="h-9 rounded-lg border border-[var(--border-strong)] bg-surface px-2 text-[13px] text-ink"
                />
                <Button
                  size="sm"
                  variant="outline"
                  loading={busy}
                  onClick={() => void saveDate(note, false)}
                >
                  Сохранить дату
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  loading={busy}
                  onClick={() => void saveDate(note, true)}
                >
                  Дата и разобрать
                </Button>
                <Button size="sm" loading={busy} onClick={() => void analyze(note)}>
                  В анализ
                </Button>
              </div>
            </div>
          );
        })}
      </div>
    </Modal>
  );
}

/* ------------------------------------------------------------------ карточка */

function NoteCard({
  note,
  onReprocess,
  onCorrect,
  onToggleActual,
  actualBusy = false,
}: {
  note: FeedNote;
  onReprocess: (id: string) => void;
  onCorrect: (note: FeedNote) => void;
  onToggleActual?: () => void;
  actualBusy?: boolean;
}) {
  const state = aiState(note);
  const tasks = note.tasks ?? [];
  const commitments = note.commitments ?? [];
  const realId = !note.optimistic;

  /*
    п.59: ИИ иногда формулирует задачу неточно. Менеджер должен исправить её
    прямо здесь, не уходя в карточку клиента и не открывая модальное окно.
    Правим через PATCH /tasks/{id} — тот же эндпоинт, что и везде.
  */
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftTitle, setDraftTitle] = useState("");
  const [draftDate, setDraftDate] = useState("");
  const [draftType, setDraftType] = useState("other");
  const [draftActor, setDraftActor] = useState<"us" | "client">("us");

  function editTask(task: NoteTask) {
    setEditingId(task.id);
    setDraftTitle(task.title);
    setDraftDate(task.due_date ?? "");
    setDraftType(task.type in TASK_TYPE_LABELS ? task.type : "other");
    setDraftActor(task.actor ?? "us");
  }
  const isActual = note.is_actual === true;
  const [savingEdit, setSavingEdit] = useState(false);
  /** п.23: решение по предложенной задаче — id задачи, которую сейчас решаем. */
  const [reviewingId, setReviewingId] = useState<string | null>(null);
  const [reviewError, setReviewError] = useState<string | null>(null);

  async function saveTaskTitle(taskId: string) {
    const title = draftTitle.trim();
    if (!title) {
      setEditingId(null);
      return;
    }
    setSavingEdit(true);
    try {
      await api(`/tasks/${taskId}`, {
        method: "PATCH", body: { title, due_date: draftDate || null, type: draftType, actor: draftActor },
      });
      if (taskId) {
        // Обновляем локально, чтобы не ждать перезагрузку всей ленты.
        const target = tasks.find((t) => t.id === taskId);
        if (target) Object.assign(target, { title, due_date: draftDate || null, type: draftType, actor: draftActor });
      }
      setEditingId(null);
      setReviewError(null);
    } catch (error) {
      setReviewError(error instanceof Error ? error.message : "Не удалось сохранить задачу");
    } finally {
      setSavingEdit(false);
    }
  }

  /**
   * п.23: менеджер принимает, правит или отклоняет предложенную задачу.
   *
   * Раньше единственным выходом было «Уточнить срок» без действий — задача
   * висела в списке, и убрать её было нельзя. Здесь же явное решение:
   *   accept — задача остаётся как есть, признак уточнения снимается;
   *   edit   — отправляем уточнённые поля (срок и/или формулировку);
   *   reject — задача мягко удаляется, в журнал пишется rejected_by_user.
   */
  async function decideReview(taskId: string, decision: "accept" | "edit" | "reject") {
    setReviewingId(taskId);
    setReviewError(null);
    try {
      const body: Record<string, unknown> = { decision };
      if (decision === "edit") {
        const title = draftTitle.trim();
        if (title) body.title = title;
        body.due_date = draftDate || null;
        body.type = draftType;
        body.actor = draftActor;
      }
      await api(`/tasks/${taskId}/review`, { method: "POST", body });
      // Локально отражаем результат, не дожидаясь перезагрузки всей ленты.
      const target = tasks.find((t) => t.id === taskId);
      if (target) {
        if (decision === "reject") {
          target.status = "deleted";
        } else {
          if (decision === "edit") Object.assign(target, { title: draftTitle.trim() || target.title,
            due_date: draftDate || null, type: draftType, actor: draftActor });
          target.needs_review = false;
          target.review_question = null;
        }
      }
      setEditingId(null);
      setDraftTitle("");
    } catch (err) {
      setReviewError(
        err instanceof Error ? err.message : "Не удалось применить решение по задаче",
      );
    } finally {
      setReviewingId(null);
    }
  }

  return (
    <article className="rounded-card border border-[var(--border)] bg-surface p-3.5 shadow-soft transition-colors">
      <header className="mb-1.5 flex flex-wrap items-center gap-x-2 gap-y-1">
        <Link
          href={`/clients/${note.client_id}`}
          className="max-w-full truncate text-[13.5px] font-semibold text-ink hover:text-primary focus-ring rounded"
        >
          {note.client_name ?? "Клиент"}
        </Link>
        <span className="text-[12px] text-[var(--muted)]">{dateTimeRu(note.created_at)}</span>
        {note.note_date && (
          <span
            title="Дата, к которой относится заметка: от неё считаются относительные сроки"
            className="shrink-0 rounded-full bg-[var(--primary-soft)] px-2 py-0.5 text-[10.5px] font-semibold uppercase tracking-[0.04em] text-primary"
          >
            дата заметки: {dateRu(note.note_date)}
          </span>
        )}
        {note.source_type === "voice" && <Badge tone="neutral">голос</Badge>}
        {state && (
          <Badge tone={state.tone}>
            {state.label}
            {state.tone === "warning" && <span className="ml-0.5 animate-pulse">…</span>}
          </Badge>
        )}
        {/*
          п.18–19: менеджер должен понимать, кто реально разобрал заметку.
          Молчать про fallback нельзя: локальные правила слабее модели, и
          «почему задача странная» должно иметь видимую причину.
        */}
        {realId && note.model && (
          <span
            title={note.provider_note ?? undefined}
            className={`shrink-0 rounded-full px-2 py-0.5 text-[10.5px] font-semibold uppercase tracking-[0.04em] ${
              note.used_fallback
                ? "bg-[var(--warning-soft)] text-[var(--warning)]"
                : "bg-[var(--primary-soft)] text-primary"
            }`}
          >
            {note.used_fallback ? "локальные правила" : "AI"}
          </span>
        )}
        {realId && onToggleActual && (
          <span className="ml-auto inline-flex shrink-0 items-center gap-1.5">
            {isActual && (
              <span className="inline-flex items-center gap-1 rounded-full bg-[var(--primary-soft)] px-2 py-0.5 text-[11.5px] font-semibold text-[var(--primary)]">
                <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                  <path d="M20 6L9 17l-5-5" />
                </svg>
                Актуальна
              </span>
            )}
            <button
              type="button"
              disabled={actualBusy}
              aria-pressed={isActual}
              title={
                isActual
                  ? "Снять отметку «Актуальна»: заметка останется в истории"
                  : "Отметить заметку актуальной (ручной список)"
              }
              onClick={onToggleActual}
              className={`focus-ring inline-flex h-8 min-h-[44px] items-center gap-1 rounded-full border px-2.5 text-[11.5px] font-medium transition-colors disabled:opacity-50 sm:min-h-8 ${
                isActual
                  ? "border-[var(--border-strong)] bg-surface text-[var(--muted)] hover:border-primary hover:text-primary"
                  : "border-[var(--primary)]/35 bg-[var(--primary-soft)] text-[var(--primary)] hover:brightness-95"
              }`}
            >
              {actualBusy && (
                <span className="h-3 w-3 animate-spin rounded-full border-2 border-current border-t-transparent" />
              )}
              {isActual ? "Снять отметку" : "Актуальна"}
            </button>
          </span>
        )}
      </header>

      {/*
        п.19: AI упал — говорим прямо и показываем причину, но задачи всё равно
        показываем: они пришли из локальных правил и работать с ними можно.
      */}
      {realId && note.used_fallback && note.model === "local-rules-fallback" && (
        <div className="mt-1.5 rounded-control bg-[var(--warning-soft)] px-2.5 py-2 break-words text-[13px] leading-snug text-[var(--warning)]">
          {note.provider_note ?? "Заметку обработали по локальным правилам."}
        </div>
      )}

      <p className="whitespace-pre-wrap text-[14px] leading-relaxed text-ink [overflow-wrap:anywhere]">
        {note.body}
      </p>

      {/* Ошибка разбора: не код, а понятный текст + два действия (п.61–62) */}
      {note.ai_status === "failed" && realId && (
        <div className="mt-2 flex flex-wrap items-center gap-2 rounded-control bg-[var(--danger-soft)] px-2.5 py-2">
          <span className="min-w-0 flex-1 text-[12.5px] leading-snug text-[var(--danger)]">
            {/*
              Если задачи уже есть — они из предыдущего успешного разбора.
              Обещать «задачи не созданы» в этом случае было бы неправдой.
            */}
            {tasks.length > 0
              ? "Повторный разбор не удался. Задачи из предыдущего разбора сохранены."
              : "Разбор не удался — задачи не созданы. Заметка сохранена."}
          </span>
          <button
            type="button"
            onClick={() => onReprocess(note.id)}
            className="focus-ring h-8 rounded-lg border border-[var(--danger)] px-2.5 text-[12.5px] font-medium text-[var(--danger)] transition-colors hover:bg-[var(--danger)] hover:text-white"
          >
            Повторить разбор
          </button>
          <button
            type="button"
            onClick={() => onCorrect(note)}
            className="focus-ring h-8 rounded-lg px-2.5 text-[12.5px] font-medium text-[var(--danger)] underline decoration-dotted"
          >
            Исправить текст
          </button>
        </div>
      )}

      {/* Сохранено без разбора — предлагаем разобрать, а не молчим */}
      {note.ai_status === "skipped" && realId && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <span className="text-[12.5px] text-[var(--muted)]">Задачи не извлекались.</span>
          <button
            type="button"
            onClick={() => onReprocess(note.id)}
            className="focus-ring h-8 rounded-lg bg-[var(--primary-soft)] px-2.5 text-[12.5px] font-medium text-primary"
          >
            Разобрать
          </button>
        </div>
      )}

      {(tasks.length > 0 || commitments.length > 0) && (
        <details className="mt-2.5 border-t border-[var(--border)] pt-2.5">
          <summary className="cursor-pointer font-medium text-ink">
            Задачи: {tasks.filter((task) => task.status !== "deleted").length} · Ожидания: {commitments.length} · Уточнить: {tasks.filter((task) => task.needs_review && task.status !== "deleted").length}
          </summary>
          <div className="mt-2 space-y-1.5">
          {tasks.filter((task) => task.status !== "deleted").map((task) => (
            <div key={task.id} className="rounded-control bg-[var(--surface-2)] px-2.5 py-2">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span
                  aria-hidden
                  className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                    task.priority === "critical"
                      ? "bg-[var(--danger)]"
                      : task.priority === "high"
                        ? "bg-[var(--warning)]"
                        : "bg-primary"
                  }`}
                />
                {editingId === task.id ? (
                  <span className="flex min-w-0 flex-1 items-center gap-1.5">
                    <input
                      autoFocus
                      value={draftTitle}
                      onChange={(e) => setDraftTitle(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") void saveTaskTitle(task.id);
                        if (e.key === "Escape") setEditingId(null);
                      }}
                      className="focus-ring min-w-0 flex-1 rounded-md border border-[var(--border-strong)] px-2 py-1 text-[13.5px]"
                      aria-label="Исправить формулировку задачи"
                    />
                    <Button
                      size="sm"
                      variant="primary"
                      loading={savingEdit}
                      onClick={() => void saveTaskTitle(task.id)}
                    >
                      Сохранить
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => setEditingId(null)}>
                      Отмена
                    </Button>
                  </span>
                ) : (
                  <>
                    <span
                      className={`min-w-0 flex-1 break-words text-[13.5px] font-medium ${
                        task.status === "done" ? "text-[var(--muted)] line-through" : "text-ink"
                      }`}
                    >
                      {task.title}
                      {task.project_name && (
                        <span className="mt-0.5 block text-xs font-normal text-[var(--muted)]">
                          Объект: {task.project_name}
                        </span>
                      )}
                    </span>
                    <button
                      type="button"
                      onClick={() => editTask(task)}
                      title="Исправить формулировку задачи"
                      aria-label="Исправить формулировку задачи"
                      className="focus-ring shrink-0 rounded px-1.5 py-1 text-[11.5px] font-medium text-primary hover:bg-[var(--primary-soft)]"
                    >
                      Исправить
                    </button>
                  </>
                )}
                {task.due_date && (
                  <span
                    className={`shrink-0 text-[12px] ${
                      isOverdue({ due_date: task.due_date, status: task.status })
                        ? "font-medium text-[var(--danger)]"
                        : "text-[var(--muted)]"
                    }`}
                  >
                    до {relativeDay(`${task.due_date}T00:00:00Z`).toLowerCase()}
                  </span>
                )}
                {(() => {
                  // Размытый срок показываем как период/условие, а не как дату:
                  // «после Нового года» — не дедлайн 1 января.
                  const fuzzy = fuzzyDueLabel(task);
                  if (!fuzzy) return null;
                  const range =
                    fuzzy.kind === "approx" && task.due_period_start && task.due_period_end
                      ? `${dateRu(task.due_period_start)} — ${dateRu(task.due_period_end)}`
                      : null;
                  return (
                    <span
                      title={
                        fuzzy.kind === "open"
                          ? `Условие из заметки: «${task.source_quote ?? fuzzy.text}». Точной даты нет — уточните срок, когда понадобится напоминание.`
                          : `Примерный период из заметки: «${task.source_quote ?? fuzzy.text}». Точная дата не назначена.`
                      }
                      className={`shrink-0 rounded-full px-2 py-0.5 text-[11.5px] font-medium ${
                        fuzzy.kind === "open"
                          ? "bg-[var(--info-soft)] text-[var(--info)]"
                          : "bg-[var(--warning-soft)] text-[var(--warning)]"
                      }`}
                    >
                      {fuzzy.kind === "open" ? "условие: " : "период: "}
                      {fuzzy.text}
                      {range ? ` (${range})` : ""}
                    </span>
                  );
                })()}
                {task.event_kind === "waiting" ? (
                  <span className="shrink-0 rounded-full bg-[var(--warning-soft)] px-1.5 py-0.5 text-[10.5px] font-semibold uppercase tracking-[0.04em] text-[var(--warning)]">
                    {task.actor === "client" ? "ждём клиента" : "ждём"}
                  </span>
                ) : null}
                {task.needs_review && <ReviewChip reason={task.review_question} />}
                <span className="shrink-0 text-[11.5px] text-[var(--muted)]">
                  {PRIORITY_LABELS[task.priority] ?? task.priority}
                </span>
              </div>

              {editingId === task.id && (
                <div className="mt-2 flex flex-wrap gap-2">
                  <input type="date" aria-label="Дата задачи" value={draftDate} onChange={(e) => setDraftDate(e.target.value)} className="rounded border bg-surface px-2" />
                  <select aria-label="Тип задачи" value={draftType} onChange={(e) => setDraftType(e.target.value)} className="rounded border bg-surface px-2">
                    {Object.entries(TASK_TYPE_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                  </select>
                  <select aria-label="Кто выполняет" value={draftActor} onChange={(e) => setDraftActor(e.target.value as "us" | "client")} className="rounded border bg-surface px-2">
                    <option value="us">Мы</option><option value="client">Клиент</option>
                  </select>
                </div>
              )}
              {/* п.14: в уточнении должен быть понятный вопрос, а не «уточните» */}
              {task.needs_review && task.review_question && (
                <p className="mt-1 break-words text-[13px] leading-snug text-[var(--warning)]">
                  {task.review_question}
                </p>
              )}

              {/* п.23: решение по предложенной задаче — явными кнопками,
                  иначе задача навсегда висит в «Уточнить» */}
              {task.needs_review && (
                <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                  {editingId === task.id ? (
                    <Button
                      size="sm"
                      variant="primary"
                      loading={reviewingId === task.id}
                      onClick={() => void decideReview(task.id, "edit")}
                    >
                      Сохранить и принять
                    </Button>
                  ) : (
                    <Button
                      size="sm"
                      variant="primary"
                      loading={reviewingId === task.id}
                      onClick={() => void decideReview(task.id, "accept")}
                    >
                      Нужно сделать
                    </Button>
                  )}
                  {editingId !== task.id && (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => editTask(task)}
                    >
                      Изменить
                    </Button>
                  )}
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={reviewingId === task.id}
                    onClick={() => void decideReview(task.id, "reject")}
                  >
                    Задача не нужна
                  </Button>
                </div>
              )}

              {reviewError && (editingId === task.id || task.needs_review) && (
                <p className="mt-1 text-[12px] text-[var(--danger)]">{reviewError}</p>
              )}

              {/* «Почему создана?» — цитата из заметки (п.17) */}
              <details className="mt-1">
                <summary className="cursor-pointer list-none text-[12px] font-medium text-primary hover:underline">
                  Почему создана?
                </summary>
                <p className="mt-1 rounded-md border-l-2 border-[var(--border-strong)] bg-white px-2 py-1 text-[12.5px] italic leading-snug text-[var(--muted)]">
                  {task.source_quote
                    ? `«${task.source_quote}»`
                    : "Цитата не сохранена — проверьте формулировку заметки."}
                </p>
              </details>
            </div>
          ))}

          {commitments.map((commitment, index) => (
            <div key={`${commitment.description}-${index}`} className="rounded-control bg-[#fffdf5] px-2.5 py-2">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="rounded-full bg-[var(--warning-soft)] px-1.5 py-0.5 text-[10.5px] font-semibold uppercase tracking-[0.04em] text-[var(--warning)]">
                  {commitment.promised_by === "us" ? "наше обещание" : "обещание клиента"}
                </span>
                <span className="min-w-0 flex-1 break-words text-[13px] text-ink">
                  {commitment.description}
                </span>
                {commitment.due_date && (
                  <span className="shrink-0 text-[12px] text-[var(--muted)]">
                    до {relativeDay(`${commitment.due_date}T00:00:00Z`).toLowerCase()}
                  </span>
                )}
              </div>
              {commitment.source_quote && (
                <p className="mt-1 border-l-2 border-[#e7d9a8] pl-2 text-[12px] italic leading-snug text-[var(--muted)]">
                  «{commitment.source_quote}»
                </p>
              )}
            </div>
          ))}
          </div>
        </details>
      )}
    </article>
  );
}

