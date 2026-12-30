import type { MapPin } from "./types";

// 지도 일차 필터 판단 - 숙소 핀은 특정 일차에 속하지 않는다(매일의 출발·
// 도착 지점). 그래서 필터 버튼 목록·흐림·일차 범위 맞추기에서 숙소 핀의
// dayNumber(0)는 쓰지 않고, 숙소 핀은 dayNumbers(그 숙소에서 출발하거나
// 그 숙소로 돌아오는 일차)로만 판단한다.

/** 필터 버튼으로 보여줄 일차 - 활동·식사 핀의 일차만 모은다. */
export function getFilterDayNumbers(pins: MapPin[]): number[] {
  return Array.from(new Set(pins.filter((pin) => pin.kind !== "accommodation").map((pin) => pin.dayNumber))).sort(
    (a, b) => a - b,
  );
}

/**
 * 고른 일차에서 이 핀을 흐리게 할지.
 * - 활동·식사 핀: 그 일차가 아니면 흐리게.
 * - 숙소 핀: 숙소가 한 곳뿐이거나 dayNumbers 정보가 없으면 항상 진하게,
 *   분할 숙소면 그 일차에 출발 또는 도착하는 숙소만 진하게.
 */
export function isPinDimmed(pin: MapPin, activeDay: number | "all", accommodationPinCount: number): boolean {
  if (activeDay === "all") return false;
  if (pin.kind !== "accommodation") return pin.dayNumber !== activeDay;
  if (accommodationPinCount <= 1 || !pin.dayNumbers) return false;
  return !pin.dayNumbers.includes(activeDay);
}

export function countAccommodationPins(pins: MapPin[]): number {
  return pins.filter((pin) => pin.kind === "accommodation").length;
}

/** 일차를 골랐을 때 화면 범위에 넣을 핀 - 그 일차 핀과 진하게 남는 숙소 핀. */
export function getDayFocusPins(pins: MapPin[], activeDay: number | "all"): MapPin[] {
  if (activeDay === "all") return pins;
  const accommodationPinCount = countAccommodationPins(pins);
  return pins.filter((pin) => !isPinDimmed(pin, activeDay, accommodationPinCount));
}

/** 숙소 핀의 dayNumbers에 일차를 하나 더한다(중복 없이, 오름차순 유지). */
export function addAccommodationPinDay(pin: MapPin, day: number): void {
  const days = pin.dayNumbers ?? [];
  if (!days.includes(day)) {
    pin.dayNumbers = [...days, day].sort((a, b) => a - b);
  }
}
