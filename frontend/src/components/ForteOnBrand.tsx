/**
 * Логотип ForteOn по финальному знаку Мари.
 *
 * Знак — чистый SVG, геометрия 1:1 как в присланном файле: стойка F,
 * верхняя балка и отдельное выдвинутое крыло-акцент читаются как движение
 * вперёд. Wordmark «ForteOn» слитно: «Forte» и «On» разного цвета.
 * Тёмная тема (сайдбар): #F4F7FB / #59DFC5; светлая: #13243A / #127663.
 * Manrope 700, если установлен локально, иначе Golos Text/системный sans-serif —
 * без внешних запросов. Трекинг -0.03em.
 */
export function ForteOnBrand({
  variant = "sidebar",
  compact = false,
}: {
  variant?: "sidebar" | "light";
  /** Только знак, без подписи (узкие места). */
  compact?: boolean;
}) {
  const dark = variant === "sidebar";
  // На тёмной панели — фиксированные цвета Мари; на светлой поверхности
  // берём токены темы, чтобы в тёмной теме надпись не проваливалась в фон
  // (в светлой это те же #13243A / #127663, в тёмной — #f0f5f8 / #59dfc5).
  const forteColor = dark ? "#F4F7FB" : "var(--ink)";
  const onColor = dark ? "#59DFC5" : "var(--primary)";
  const markSize = compact ? 28 : 32;
  return (
    <span role="img" aria-label="ForteOn" className="forteon-brand inline-flex items-center gap-2.5">
      <svg
        aria-hidden="true"
        width={markSize}
        height={markSize}
        viewBox="0 0 48 48"
        className="shrink-0"
      >
        <rect x="1" y="1" width="46" height="46" rx="12" fill="#13243A" />
        <path d="M13 13C13 11.9 13.9 11 15 11H36L31.4 17.5H19.5V33.5L13 38Z" fill="#F4F7FB" />
        <path d="M22.5 22H34L29.5 28.5H22.5Z" fill="#59DFC5" />
      </svg>
      {!compact && (
        <span
          className="forteon-wordmark whitespace-nowrap text-[19px] leading-none"
          style={{
            fontFamily:
              '"Manrope", "Golos Text Variable", "Segoe UI", system-ui, -apple-system, sans-serif',
            fontWeight: 700,
            letterSpacing: "-0.03em",
          }}
        >
          <span style={{ color: forteColor }}>Forte</span>
          <span style={{ color: onColor }}>On</span>
        </span>
      )}
    </span>
  );
}
