// 타임라인(trip-create-form.tsx)이 쓰는 것과 같은 순환 규칙 - 7일 넘는
// 일정은 --day-1~6을 다시 돈다.
export function getDayColorVar(dayNumber: number): string {
  const dayIndex = ((dayNumber - 1) % 6) + 1;
  return `var(--day-${dayIndex})`;
}

// 핀 배경은 흰 글자(숫자) 대비가 필요해서 --day-N이 아니라 --day-N-text를
// 쓴다 - 흰 글자 대 각 -text 색의 대비는 전부 4.5:1 이상이다(PR 참고).
export function getDayTextColorVar(dayNumber: number): string {
  const dayIndex = ((dayNumber - 1) % 6) + 1;
  return `var(--day-${dayIndex}-text)`;
}

/** paint 표현식은 CSS 변수를 못 읽으므로, 실제 계산된 색 값(hex)을 읽어온다. */
export function resolveCssVar(varName: string, fallback: string): string {
  if (typeof window === "undefined") return fallback;
  const value = getComputedStyle(document.documentElement).getPropertyValue(varName).trim();
  return value || fallback;
}

const DAY_COLOR_FALLBACKS = ["#6f93c2", "#c98a5e", "#5fa89a", "#c9a63e", "#bd7e97", "#7a9d6f"];

/** 1~6일차 색을 실제 hex로 읽어온다 - MapLibre paint 표현식용. */
export function resolveDayColorHexByIndex(): string[] {
  return DAY_COLOR_FALLBACKS.map((fallback, index) => resolveCssVar(`--day-${index + 1}`, fallback));
}

export function dayColorIndex(dayNumber: number): number {
  return ((dayNumber - 1) % 6) + 1;
}
