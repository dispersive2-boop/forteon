"use client";

import { useState, type FormEvent } from "react";

import { ForteOnBrand } from "@/components/ForteOnBrand";
import { IconClients, IconEye, IconSpark, IconToday } from "@/components/icons";
import { Button, inputClass } from "@/components/ui";
import { ApiFailure, login } from "@/lib/api";

/**
 * Экран входа ForteOn.
 *
 * Приёмка 18.12.2026: слева — крупный продуктовый кадр на контрастной
 * фирменной панели с мягким светом (знак, заголовок, преимущества и
 * заметный высокий смартфон с реальным демо-скриншотом мобильной версии),
 * справа — чистая форма входа. Тексты и мобильный вход (только форма)
 * сохранены. Логика авторизации/API не меняется.
 */
export default function LoginPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (loading) return;
    setLoading(true);
    setError(null);
    try {
      await login(email.trim(), password);
      window.location.href = "/today";
    } catch (err) {
      setError(err instanceof ApiFailure ? err.message : "Не удалось войти. Проверьте соединение с API.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="forteon-login relative min-h-dvh overflow-x-hidden bg-canvas px-4 py-5 sm:px-6 sm:py-6">
      {/* Мягкий свет снаружи панелей — одна приглушённая деталь. */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 top-0 h-[300px] bg-[radial-gradient(70%_100%_at_50%_0%,rgba(18,118,99,0.10),transparent_72%)]"
      />

      <div className="relative mx-auto flex min-h-[calc(100dvh-2.5rem)] w-full max-w-[420px] items-center sm:min-h-[calc(100dvh-3rem)] lg:max-w-[1160px]">
        <div className="grid w-full gap-4 lg:grid-cols-[1.08fr_0.92fr]">
          {/* ---------------------------------------------- фирменная панель */}
          <aside
            aria-label="О ForteOn"
            className="relative hidden min-w-0 flex-col overflow-hidden rounded-[24px] border border-[#22384a] bg-[#0f2233] px-8 py-6 text-[#f0f5f8] shadow-[0_1px_2px_rgba(2,8,19,0.12),0_24px_50px_-30px_rgba(2,8,19,0.55)] lg:flex"
          >
            {/* Мягкий фирменный свет: без глянца и тяжёлого blur. */}
            <div
              aria-hidden="true"
              className="pointer-events-none absolute -left-28 -top-32 h-[440px] w-[440px] rounded-full bg-[radial-gradient(circle,rgba(89,223,197,0.20),transparent_62%)]"
            />
            <div
              aria-hidden="true"
              className="pointer-events-none absolute -bottom-32 -right-24 h-[380px] w-[380px] rounded-full bg-[radial-gradient(circle,rgba(89,223,197,0.12),transparent_64%)]"
            />

            <div className="relative flex h-full items-center gap-5">
              <div className="min-w-0 flex-1">
                <ForteOnBrand />
                <h2 className="mt-4 max-w-[17ch] text-[26px] font-semibold leading-[1.14] tracking-[-0.03em] text-[#f4f7fb]">
                  Работа с клиентами без хаоса
                </h2>
                <p className="mt-2 max-w-[38ch] text-[13.5px] leading-relaxed text-[#a8bbc6]">
                  Заметки, задачи, сроки и договоры — в одном спокойном рабочем пространстве.
                </p>
                <ul className="mt-3.5 space-y-1.5">
                  {[
                    { Icon: IconSpark, text: "Заметки сами превращаются в задачи и сроки" },
                    { Icon: IconToday, text: "План дня и просрочки всегда перед глазами" },
                    { Icon: IconClients, text: "Клиенты, договоры и оплаты — рядом" },
                  ].map(({ Icon, text }) => (
                    <li key={text} className="flex items-start gap-2.5 text-[12.5px] leading-snug text-[#dce7ec]">
                      <span className="mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-[8px] bg-[#193938] text-[#59dfc5]">
                        <Icon size={14} />
                      </span>
                      {text}
                    </li>
                  ))}
                </ul>
              </div>

              <PhoneMockup />
            </div>
          </aside>

          {/* -------------------------------------------------- чистая форма */}
          <section
            aria-labelledby="login-title"
            className="flex min-w-0 items-center rounded-[24px] border border-[var(--border)] bg-surface px-5 py-7 shadow-[0_1px_2px_rgba(2,8,19,0.04),0_18px_40px_-30px_rgba(2,8,19,0.28)] sm:px-8 sm:py-8 lg:px-10 lg:py-9"
          >
            <div className="mx-auto w-full max-w-[360px]">
              <div className="mb-5 lg:hidden">
                <ForteOnBrand variant="light" />
              </div>

              <h1
                id="login-title"
                className="text-[26px] font-semibold leading-tight tracking-[-0.03em] text-ink"
              >
                Вход в ForteOn
              </h1>
              <p className="mt-1.5 text-[14px] leading-relaxed text-[var(--muted)]">
                Введите данные рабочей учётной записи.
              </p>

              <form onSubmit={submit} className="mt-6 space-y-4" aria-busy={loading}>
                <div>
                  <label htmlFor="email" className="mb-1.5 block text-[13.5px] font-medium text-ink">
                    Рабочая почта
                  </label>
                  <input
                    id="email"
                    name="email"
                    type="email"
                    required
                    autoComplete="username"
                    value={email}
                    onChange={(event) => setEmail(event.target.value)}
                    placeholder="name@company.ru"
                    className={`${inputClass} h-12 !text-base`}
                  />
                </div>
                <div>
                  <label htmlFor="password" className="mb-1.5 block text-[13.5px] font-medium text-ink">
                    Пароль
                  </label>
                  <div className="relative">
                    <input
                      id="password"
                      name="password"
                      type={showPassword ? "text" : "password"}
                      required
                      autoComplete="current-password"
                      value={password}
                      onChange={(event) => setPassword(event.target.value)}
                      placeholder="Введите пароль"
                      className={`${inputClass} h-12 !pr-12 !text-base`}
                    />
                    <button
                      type="button"
                      aria-controls="password"
                      aria-label={showPassword ? "Скрыть пароль" : "Показать пароль"}
                      title={showPassword ? "Скрыть пароль" : "Показать пароль"}
                      onClick={() => setShowPassword((shown) => !shown)}
                      className="focus-ring absolute inset-y-0 right-0 grid w-12 place-items-center rounded-control text-[var(--muted)] transition-colors hover:text-ink"
                    >
                      <IconEye size={18} />
                    </button>
                  </div>
                </div>

                {error && (
                  <p
                    role="alert"
                    className="rounded-control border border-[var(--danger-soft)] bg-[var(--danger-soft)] px-3.5 py-2.5 text-[13.5px] leading-snug text-[var(--danger)]"
                  >
                    {error}
                  </p>
                )}

                <Button type="submit" size="lg" loading={loading} className="w-full">
                  {loading ? "Входим…" : "Войти"}
                </Button>
              </form>

              <p className="mt-5 border-t border-[var(--border)] pt-4 text-[13px] leading-relaxed text-[var(--muted)]">
                Нет доступа? Обратитесь к администратору.
              </p>
            </div>
          </section>
        </div>
      </div>
    </main>
  );
}

/**
 * Крупный высокий смартфон без растяжения: пропорции экрана 390×844
 * сохранены (aspect-ratio 390/844). Внутри — реальный скриншот мобильного
 * ForteOn (экран «Сегодня») на вымышленных демоданных из изолированной БД.
 */
function PhoneMockup() {
  return (
    <figure
      aria-label="Мобильная версия ForteOn: экран «Сегодня» на демонстрационных данных"
      className="flex shrink-0 flex-col items-center"
    >
      <div className="rounded-[32px] border border-[#2b4356] bg-[#0b1a28] p-[7px] shadow-[0_28px_54px_-24px_rgba(2,8,19,0.9)]">
        <div
          className="relative overflow-hidden rounded-[25px] bg-[#eff4f3]"
          style={{ height: "clamp(380px, 60vh, 540px)", aspectRatio: "390 / 844" }}
        >
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src="/login-phone-demo.png"
            alt="Экран «Сегодня» мобильного ForteOn на демонстрационных данных"
            className="block h-full w-full object-cover object-top"
            draggable={false}
          />
          {/* Динамический островок — часть рамки, не перекрывает контент. */}
          <span
            aria-hidden="true"
            className="absolute left-1/2 top-[9px] h-[13px] w-[50px] -translate-x-1/2 rounded-full bg-[#0b1a28]"
          />
        </div>
      </div>
      <figcaption className="mt-2.5 text-center text-[11px] leading-snug text-[#a8bbc6]">
        Мобильная версия на демо-данных
      </figcaption>
    </figure>
  );
}
