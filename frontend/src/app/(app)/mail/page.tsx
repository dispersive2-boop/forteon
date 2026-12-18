"use client";

import Image from "next/image";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { useAuth } from "@/components/AuthProvider";
import { AudioDraft } from "@/components/AudioDraft";
import { Button, Skeleton, textareaClass } from "@/components/ui";
import { api } from "@/lib/api";

/**
 * Форти — ассистент по рабочему пространству, а не только почтовый поиск.
 *
 * Раньше страница сама разбирала команду регулярками и умела ровно две вещи:
 * найти адрес и собрать черновик. Теперь разбор и поиск живут на сервере
 * (/forti/ask, /forti/overview): ассистент видит клиентов, проекты, задачи и
 * заметки, а фронтенд занят только показом.
 *
 * Три состояния ответа важны отдельно:
 *   * answer — текст для человека, в том числе когда совпадений нет;
 *   * matches — на что сослаться, с готовыми ссылками в карточку клиента;
 *   * recipients — адреса из CRM. Именно они, а не совпадения, определяют,
 *     можно ли отправить письмо: у большинства контактов почты нет.
 */

type Match = {
  id: string;
  kind: string;
  label: string;
  client_name: string;
  matched_field: string;
  matched_value: string;
  href: string;
};

type Recipient = { name: string; email: string; client_name?: string; source?: string };
type Draft = { subject: string; body: string; recipient_query: string };

type Answer = {
  answer: string;
  matches: Match[];
  recipients: Recipient[];
  draft: Draft | null;
  follow_up: string[];
  used_ai: boolean;
};

type Overview = {
  clients: number;
  projects: number;
  open_tasks: number;
  with_email: number;
  ai_enabled: boolean;
};

type Turn = { question: string; answer?: Answer; failure?: string };

const kindLabels: Record<string, string> = {
  client: "Клиент",
  contact: "Контакт",
  project: "Проект",
  contract: "Договор",
  invoice: "Счёт",
  task: "Задача",
  note: "Заметка",
  document: "Документ",
};

export default function MailPage() {
  return <Suspense fallback={<Skeleton className="h-24" />}><Forti /></Suspense>;
}

function Forti() {
  const address = useSearchParams().get("to");
  const { user } = useAuth();
  const [overview, setOverview] = useState<Overview>();
  const [query, setQuery] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    void api<Overview>("/forti/overview").then(setOverview).catch(() => {});
  }, []);

  useEffect(() => {
    if (!user) return;
    const key = `forteon.forti.instruction.${user.id}`;
    const handoff = sessionStorage.getItem(key);
    if (handoff) {
      setQuery(handoff);
      sessionStorage.removeItem(key);
    }
  }, [user]);

  useEffect(() => {
    // Переход со страницы объекта: адрес уже известен, спрашивать не нужно.
    if (address) setTurns([{ question: "Почта объекта", answer: {
      answer: `Адрес объекта: ${address}`, matches: [],
      recipients: [{ name: "Объект", email: address }],
      draft: null, follow_up: [], used_ai: false,
    } }]);
  }, [address]);

  async function ask(question: string) {
    const value = question.trim();
    if (!value || busy) return;
    setBusy(true);
    setNotice("");
    try {
      const answer = await api<Answer>("/forti/ask", { method: "POST", body: { text: value } });
      setTurns((current) => [...current, { question: value, answer }]);
      setQuery("");
    } catch (error) {
      // Ошибку привязываем к вопросу: иначе непонятно, что именно не вышло.
      setTurns((current) => [...current, {
        question: value,
        failure: error instanceof Error ? error.message : "Форти не ответил.",
      }]);
    } finally {
      setBusy(false);
    }
  }

  async function copy(text: string, done: string) {
    try {
      await navigator.clipboard.writeText(text);
      setNotice(done);
    } catch {
      setNotice("Не удалось скопировать.");
    }
  }

  return (
    <div className="mx-auto max-w-[760px] space-y-5 pb-8">
      <header className="flex items-center gap-3">
        <Image src="/forti.png" width={56} height={56} alt="" />
        <div className="min-w-0">
          <h1 className="text-2xl font-semibold text-ink">Форти</h1>
          {overview && <p className="text-sm text-[var(--muted)]">
            Вижу {overview.clients} клиентов, {overview.projects} проектов, {overview.open_tasks} открытых задач
            {" · "}адресов в CRM: {overview.with_email}
          </p>}
        </div>
        <Link href="/settings#mail-settings" className="ml-auto shrink-0 text-sm text-primary">Настройки почты</Link>
      </header>

      <div aria-live="polite" className="space-y-4">
        {turns.map((turn, index) => (
          <div key={index} className="space-y-2">
            <p className="ml-auto w-fit max-w-[90%] whitespace-pre-wrap break-words rounded-2xl bg-[var(--primary-soft)] px-4 py-2.5 text-sm text-ink">
              {turn.question}
            </p>

            {turn.failure && <div className="forteon-floating p-4 text-sm text-[var(--danger,#b42318)]">
              {turn.failure}
            </div>}

            {turn.answer && <div className="forteon-floating max-w-full space-y-3 p-4 text-sm">
              <p className="whitespace-pre-wrap break-words">{turn.answer.answer}</p>

              {turn.answer.matches.length > 0 && <div className="space-y-1">
                <p className="text-xs font-semibold uppercase tracking-wide text-[var(--muted)]">Найдено в CRM</p>
                {turn.answer.matches.map((match) => (
                  <Link key={match.id} href={match.href}
                    className="flex flex-wrap items-baseline gap-x-2 rounded-xl bg-[var(--canvas)] px-3 py-2 hover:text-primary">
                    <span className="text-xs text-[var(--muted)]">{kindLabels[match.kind] ?? match.kind}</span>
                    <span className="font-semibold">{match.label}</span>
                    <span className="text-[var(--muted)]">{match.client_name}</span>
                    <span className="w-full text-xs text-[var(--muted)]">
                      {match.matched_field}: {match.matched_value}
                    </span>
                  </Link>
                ))}
              </div>}

              {turn.answer.recipients.length > 0 && <div className="space-y-1">
                <p className="text-xs font-semibold uppercase tracking-wide text-[var(--muted)]">Адреса</p>
                {turn.answer.recipients.map((contact, contactIndex) => (
                  <div key={`${contact.email}-${contactIndex}`}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-[var(--canvas)] px-3 py-2">
                    <div className="min-w-0">
                      <p className="font-semibold">{contact.name}</p>
                      <a className="break-all text-primary" href={`mailto:${contact.email}`}>{contact.email}</a>
                    </div>
                    <Button type="button" variant="ghost" size="sm"
                      onClick={() => void copy(contact.email, "Адрес скопирован.")}>
                      Копировать
                    </Button>
                  </div>
                ))}
              </div>}

              {turn.answer.draft && <div className="space-y-2 rounded-xl bg-[var(--canvas)] p-3">
                <p className="text-xs font-semibold uppercase tracking-wide text-[var(--muted)]">Черновик письма</p>
                {turn.answer.draft.subject && <p className="font-semibold">{turn.answer.draft.subject}</p>}
                <p className="whitespace-pre-wrap break-words">{turn.answer.draft.body}</p>
                <div className="flex flex-wrap gap-2">
                  <Button type="button" variant="ghost" size="sm" onClick={() => void copy(
                    [turn.answer?.draft?.subject, turn.answer?.draft?.body].filter(Boolean).join("\n\n"),
                    "Черновик скопирован.",
                  )}>Копировать текст</Button>
                  {turn.answer.recipients[0] && <a
                    className="text-sm text-primary"
                    href={`mailto:${turn.answer.recipients[0].email}?subject=${encodeURIComponent(turn.answer.draft.subject)}&body=${encodeURIComponent(turn.answer.draft.body)}`}>
                    Открыть в почте
                  </a>}
                </div>
              </div>}

              {!turn.answer.used_ai && turn.answer.matches.length > 0 && (
                <p className="text-xs text-[var(--muted)]">
                  Ответ собран по данным CRM без модели — провайдер недоступен.
                </p>
              )}
            </div>}
          </div>
        ))}
      </div>

      <form className="forteon-floating space-y-2 p-3" onSubmit={(event) => { event.preventDefault(); void ask(query); }}>
        <textarea aria-label="Сообщение Форти" className={textareaClass} rows={2} value={query} maxLength={2000}
          placeholder="Спросите про клиента, объект, задачи или попросите письмо"
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              void ask(query);
            }
          }} />
        <div className="flex items-center justify-end">
          <Button type="submit" loading={busy} disabled={!query.trim()}>Спросить</Button>
        </div>
        {user && <AudioDraft userId={`${user.id}:mail`} disabled={busy} onTranscript={setQuery} />}
      </form>
      {notice && <p role="status" className="text-sm text-[var(--muted)]">{notice}</p>}
    </div>
  );
}
