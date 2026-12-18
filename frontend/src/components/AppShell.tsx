"use client";

/**
 * Каркас приложения: сайдбар + верхняя панель + область контента.
 *
 * Десктопный макет Мари (1440):
 *  - боковая 222px, тёмная #111d2a, подпись раздела, активный пункт #193938
 *    с акцентным текстом #59dfc5;
 *  - верхняя панель 65px: хлебные крошки «Рабочее пространство › …»,
 *    одно поле поиска (открывает палитру), колокольчик, «Новая заметка»;
 *  - поля 36px, спокойный холст.
 *
 * Мобильная компоновка прежняя: выдвижной сайдбар, заголовок страницы
 * в топбаре, нижняя навигация MobileNav, размеры контролов не уменьшены.
 */

import Link, { useLinkStatus } from "next/link";
import { usePathname } from "next/navigation";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import { useAuth, UserBadge } from "@/components/AuthProvider";
import CommandPalette, { KeyboardShortcuts } from "@/components/CommandPalette";
import {
  IconAdmin,
  IconClients,
  IconFinance,
  IconHelp,
  IconLogout,
  IconNotes,
  IconPlanner,
  IconPlus,
  IconReports,
  IconSearch,
  IconSettings,
  IconSpark,
  IconToday,
} from "@/components/icons";
import { ForteOnBrand } from "@/components/ForteOnBrand";
import { MobileNav } from "@/components/MobileNav";
import { NotificationsBell } from "@/components/NotificationsBell";
import Onboarding from "@/components/Onboarding";
import { api, TodayPayload } from "@/lib/api";

/** Порядок разделов из макета. Подписи-подсказки не выводим. */
const NAV_ITEMS = [
  { href: "/today", label: "Сегодня", Icon: IconToday },
  { href: "/planner", label: "Планировщик", Icon: IconPlanner, badge: "overdue" as const },
  { href: "/clients", label: "Клиенты", Icon: IconClients },
  { href: "/notes", label: "Заметки", Icon: IconNotes },
  { href: "/mail", label: "Форти", Icon: IconSpark },
  { href: "/finance", label: "Финансы", Icon: IconFinance },
  { href: "/reports", label: "Отчёты", Icon: IconReports },
  { href: "/settings", label: "Настройки", Icon: IconSettings },
  { href: "/help", label: "Помощь", Icon: IconHelp },
  { href: "/admin", label: "Администрирование", Icon: IconAdmin, adminOnly: true },
];

const PAGE_TITLES: Record<string, string> = {
  "/mail": "Форти",
  "/free-note": "Свободная заметка",
  "/today": "Сегодня",
  "/planner": "Планировщик",
  "/clients": "Клиенты",
  "/notes": "Заметки",
  "/finance": "Финансы",
  "/reports": "Отчёты",
  "/settings": "Настройки",
  "/help": "Помощь",
  "/admin": "Администрирование",
};

function pageTitle(pathname: string): string {
  if (PAGE_TITLES[pathname]) return PAGE_TITLES[pathname];
  const base = `/${pathname.split("/")[1] ?? ""}`;
  if (pathname.startsWith("/clients/")) return "Карточка клиента";
  if (PAGE_TITLES[base]) return PAGE_TITLES[base];
  return "ForteOn";
}

function SidebarLinkProgress() {
  const { pending } = useLinkStatus();
  return <span aria-hidden className={`sidebar-link-progress ${pending ? "is-pending" : ""}`} />;
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { user, signOut } = useAuth();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [overdue, setOverdue] = useState(0);
  const mainRef = useRef<HTMLElement>(null);
  const previousPath = useRef(pathname);

  useLayoutEffect(() => {
    const changed = previousPath.current !== pathname;
    previousPath.current = pathname;
    if (!changed || document.documentElement.dataset.motion === "off" || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const animation = mainRef.current?.animate([
      { opacity: 0.86, transform: "translateY(5px)" },
      { opacity: 1, transform: "translateY(0)" },
    ], {
      duration: 180,
      easing: "cubic-bezier(.2, .7, .3, 1)",
    });
    return () => animation?.cancel();
  }, [pathname]);

  /** Статус сети виден интерфейсу: менеджер понимает, почему не сохраняется. */
  const [online, setOnline] = useState(true);

  useEffect(() => {
    const update = () => setOnline(navigator.onLine);
    update();
    window.addEventListener("online", update);
    window.addEventListener("offline", update);
    return () => {
      window.removeEventListener("online", update);
      window.removeEventListener("offline", update);
    };
  }, []);

  useEffect(() => {
    if (!mobileOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMobileOpen(false);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [mobileOpen]);

  const items = NAV_ITEMS.filter((item) => !item.adminOnly || user?.role === "admin");

  const refreshOverdue = useCallback(async () => {
    try {
      const data = await api<TodayPayload>("/tasks/today");
      setOverdue(data.counters.overdue);
    } catch {
      /* счётчик не критичен — молча пропускаем */
    }
  }, []);

  useEffect(() => {
    if (user?.id) void refreshOverdue();
  }, [refreshOverdue, pathname, user?.id]);

  const openPalette = () =>
    window.dispatchEvent(new CustomEvent("forteon:palette"));

  if (!user) return <div className="min-h-dvh bg-canvas" />;

  return (
    <div className="forteon-workspace flex min-h-screen w-full max-w-full overflow-x-clip bg-canvas">
      {mobileOpen && (
        <button
          type="button"
          tabIndex={-1}
          className="forteon-overlay fixed inset-0 z-[45] bg-[#0b1220]/45 md:hidden"
          onClick={() => setMobileOpen(false)}
          aria-label="Закрыть меню"
        />
      )}

      {/* Боковая навигация: на десктопе 222px, на мобильном — выдвижной drawer */}
      <aside
        id="forteon-sidebar"
        data-open={mobileOpen}
        className="forteon-sidebar fixed inset-y-0 left-0 z-50 flex w-[240px] shrink-0 flex-col border-r border-[var(--border)] bg-[var(--sidebar)] md:sticky md:top-0 md:h-dvh md:w-[222px]"
      >
        <div className="flex h-[68px] shrink-0 items-center justify-between gap-2 px-3 md:h-[65px] md:px-4">
          <Link
            href="/today"
            onClick={() => setMobileOpen(false)}
            className="focus-ring flex min-h-[44px] items-center rounded-lg px-1 transition-opacity hover:opacity-90"
            aria-label="ForteOn — на главную"
          >
            <ForteOnBrand />
          </Link>
          <button
            type="button"
            onClick={() => setMobileOpen(false)}
            className="focus-ring grid h-11 w-11 shrink-0 place-items-center rounded-lg text-[var(--sidebar-muted)] hover:bg-white/10 hover:text-white md:hidden"
            aria-label="Закрыть боковое меню"
          >
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
              strokeWidth="2" strokeLinecap="round" aria-hidden="true">
              <path d="m6 6 12 12M18 6 6 18" />
            </svg>
          </button>
        </div>

        <nav className="flex-1 overflow-y-auto px-2 pb-2 pt-3 md:px-3" aria-label="Основная навигация">
          <p className="mb-2 hidden px-2 text-[10.5px] font-semibold uppercase tracking-[0.08em] text-[var(--sidebar-muted)] md:block">
            Рабочее пространство
          </p>
          <div className="space-y-0.5">
            {items.map(({ href, label, Icon, badge }) => {
              const active = pathname === href || pathname.startsWith(`${href}/`);
              const showBadge = badge === "overdue" && overdue > 0;
              return (
                <Link
                  key={href}
                  href={href}
                  onClick={() => setMobileOpen(false)}
                  aria-current={active ? "page" : undefined}
                  className={`forteon-nav-link focus-ring relative flex h-11 items-center gap-2.5 rounded-[9px] px-2.5 text-[14px] font-medium transition-colors md:h-10 ${
                    active
                      ? "bg-[var(--sidebar-active)] text-[var(--accent)]"
                      : "text-[var(--sidebar-muted)] hover:bg-[var(--sidebar-hover)] hover:text-[var(--sidebar-ink)]"
                  }`}
                >
                  <Icon size={18} className="shrink-0" />
                  <span className="min-w-0 flex-1 truncate">{label}</span>
                  <SidebarLinkProgress />
                  {showBadge && (
                    <span className="shrink-0 rounded-full bg-[var(--danger)] px-1.5 py-0.5 text-[11px] font-semibold leading-none text-white">
                      {overdue}
                    </span>
                  )}
                </Link>
              );
            })}
          </div>
        </nav>

        <div className="shrink-0 border-t border-white/10 px-2.5 py-3 md:px-3">
          {user && (
            <div className="flex items-center gap-2 rounded-lg px-1 py-1">
              <UserBadge user={user} />
              <button
                onClick={signOut}
                title="Выйти из аккаунта"
                aria-label="Выйти из аккаунта"
                className="focus-ring grid h-11 w-11 shrink-0 place-items-center rounded-lg text-[var(--sidebar-muted)] transition-colors hover:bg-white/10 hover:text-white md:h-9 md:w-9"
              >
                <IconLogout size={18} />
              </button>
            </div>
          )}
        </div>
      </aside>

      <div className="flex min-w-0 max-w-full flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-[68px] shrink-0 items-center gap-2 border-b border-[var(--border)] bg-surface/95 px-3 md:h-[65px] md:gap-3 md:px-9">
          <button
            type="button"
            onClick={() => setMobileOpen(true)}
            className="focus-ring grid h-11 w-11 shrink-0 place-items-center rounded-lg text-[var(--muted)] transition-colors hover:bg-[var(--surface-3)] md:hidden"
            aria-label="Открыть меню"
            aria-controls="forteon-sidebar"
            aria-expanded={mobileOpen}
          >
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
              <path d="M4 6h16M4 12h16M4 18h16" />
            </svg>
          </button>

          {/* Мобильный заголовок страницы */}
          <span key={pathname} className="forteon-page-title min-w-0 flex-1 truncate text-[17px] font-semibold tracking-[-0.02em] text-ink md:hidden">
            {pageTitle(pathname)}
          </span>

          {/* Десктопные хлебные крошки */}
          <nav aria-label="Хлебные крошки" className="hidden min-w-0 flex-1 items-center gap-2 text-[13px] md:flex">
            <span className="shrink-0 text-[var(--muted)]">Рабочее пространство</span>
            <span aria-hidden className="shrink-0 text-[var(--border-strong)]">›</span>
            <span className="truncate font-medium text-ink">{pageTitle(pathname)}</span>
          </nav>

          <span
            role="status"
            aria-live="polite"
            title={online ? "Соединение есть" : "Нет сети — изменения не сохранятся"}
            className={`hidden h-8 items-center gap-1.5 rounded-lg px-2 text-[12px] font-medium sm:flex ${
              online ? "text-[var(--muted)]" : "bg-[var(--danger-soft)] text-[var(--danger)]"
            }`}
          >
            <span
              aria-hidden
              className={`h-1.5 w-1.5 rounded-full ${online ? "bg-[var(--success)]" : "bg-[var(--danger)]"}`}
            />
            {online ? "онлайн" : "нет сети"}
          </span>

          {/* Одно поле поиска: открывает палитру */}
          <button
            type="button"
            onClick={openPalette}
            title="Поиск по CRM (Ctrl+K)"
            aria-label="Поиск по CRM"
            className="focus-ring hidden h-10 items-center gap-2 rounded-control border border-[var(--border-strong)] bg-[var(--surface-2)] px-3 text-[13px] text-[var(--muted)] transition-colors hover:border-[var(--muted)] hover:text-ink lg:inline-flex lg:w-[300px] xl:w-[340px]"
          >
            <IconSearch size={16} className="shrink-0" />
            <span className="min-w-0 flex-1 truncate text-left">Клиент, договор, телефон</span>
            <kbd className="shrink-0 rounded border border-[var(--border)] bg-surface px-1.5 py-0.5 text-[10.5px] leading-none text-[var(--muted)]">
              Ctrl K
            </kbd>
          </button>

          <NotificationsBell overdue={overdue} />

          <button
            type="button"
            onClick={openPalette}
            title="Командная палитра (Ctrl+K)"
            aria-label="Командная палитра"
            className="focus-ring hidden h-11 w-11 shrink-0 place-items-center rounded-lg text-[var(--muted)] transition-colors hover:bg-[var(--surface-3)] hover:text-ink lg:hidden md:inline-flex"
          >
            <IconSearch size={18} />
          </button>

          <Link
            href="/notes"
            className="focus-ring flex h-11 min-h-[44px] shrink-0 items-center gap-1.5 rounded-control bg-primary px-3 text-[13.5px] font-semibold text-[var(--on-primary)] transition-colors hover:bg-[var(--primary-hover)] sm:h-10 sm:min-h-10 sm:px-4"
          >
            <IconPlus size={17} strokeWidth={2} />
            <span className="hidden sm:inline">Новая заметка</span>
            <span className="sm:hidden">Заметка</span>
          </Link>
        </header>

        {!online && (
          <div
            role="alert"
            className="mx-3 mt-3 rounded-control border border-[var(--danger)] bg-[var(--danger-soft)] px-3.5 py-2.5 text-[13px] leading-snug text-[var(--danger)] md:mx-9"
          >
            Нет соединения с интернетом. Изменения не сохранятся, пока сеть не
            вернётся — текст заметки останется в редакторе.
          </div>
        )}

        <main ref={mainRef} className="min-w-0 max-w-full flex-1 px-3 pb-24 pt-4 md:px-9 md:pb-9 md:pt-7">
          {children}
        </main>
      </div>

      <MobileNav overdue={overdue} />

      <CommandPalette />
      <KeyboardShortcuts />
      <Onboarding />
    </div>
  );
}
