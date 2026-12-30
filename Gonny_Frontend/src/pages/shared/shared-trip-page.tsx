import { useMemo, useState, type CSSProperties } from "react";
import { useParams } from "react-router-dom";
import { PublicLayout } from "../../app/layouts/public-layout";
import { SharedItineraryItem, SharedTripStay } from "../../features/share/api/get-shared-trip";
import { GonnyMap, addAccommodationPinDay, type MapLine, type MapPin } from "../../shared/map";
import { useSharedTripQuery } from "../../features/share/hooks/use-shared-trip-query";
import { formatSharedAccommodationLines } from "../../features/trips/utils/format-accommodation-label";
import { useDocumentTitle } from "../../shared/hooks/use-document-title";
import "./shared-trip-page.css";

// 지도 핀 id(공백 포함 가능)를 항목 줄의 id 속성으로 쓸 수 있게 한다
// (trip-create-form.tsx/trip-detail-page.tsx의 같은 이름 헬퍼와 동일한 규칙).
function htmlIdForMapPin(pinId: string): string {
  return `map-pin-${pinId.replace(/\s+/g, "-")}`;
}

// day-accommodation.ts의 findStayForDay와 같은 공식("d일차 밤에 묵는
// 숙소는 d박째 숙소")이지만, 이 화면의 SharedTripStay는 (API 응답을
// 그대로 통과시키는) snake_case 필드라 그 유틸은 그대로 못 쓴다.
function findSharedStayForDay(stays: SharedTripStay[], dayNumber: number): SharedTripStay | null {
  return stays.find((stay) => dayNumber >= stay.start_night && dayNumber < stay.start_night + stay.nights) ?? null;
}

const timeSlotLabelKo: Record<string, string> = {
  morning: "오전",
  afternoon: "오후",
  evening: "저녁",
};

function labelTimeSlot(value: string) {
  return timeSlotLabelKo[value] ?? value;
}

function groupByDay(items: SharedItineraryItem[]) {
  return items.reduce<Array<{ day: number; items: SharedItineraryItem[] }>>((groups, item) => {
    const current = groups.find((group) => group.day === item.day_number);
    if (current) {
      current.items.push(item);
      return groups;
    }

    groups.push({ day: item.day_number, items: [item] });
    return groups;
  }, []).sort((left, right) => left.day - right.day);
}

export function SharedTripPage() {
  const { token = "" } = useParams();
  const { data, isLoading, isError } = useSharedTripQuery(token);
  useDocumentTitle(data?.title);
  const groupedItems = useMemo(() => groupByDay(data?.itinerary_items ?? []), [data]);
  const stays = data?.stays ?? [];
  const showStayLabels = stays.length > 1;
  const [flashedMapPinId, setFlashedMapPinId] = useState<string | null>(null);
  const sharedMapData = useMemo(() => {
    const pins: MapPin[] = [];
    const lines: MapLine[] = [];
    // 좌표 없는 "서로 다른 장소/숙소" 수를 센다 - 종일 일정 장소는
    // 슬롯(아침/오후/저녁)마다 행이 따로 저장돼 있고 숙소는 매일
    // 시작/끝에서 두 번씩 거쳐가므로, 발생 횟수를 그대로 더하면 실제보다
    // 훨씬 많이 집계된다(요구사항 6).
    const missingCoordinateKeys = new Set<string>();
    const addedAccommodationIndexes = new Set<number>();
    const timeSlotOrder: Record<string, number> = { morning: 0, afternoon: 1, evening: 2 };

    // 숙소 핀 index -> 핀 - 핀은 숙소마다 하나이고, 그 숙소에서 출발하거나
    // 돌아오는 일차를 dayNumbers에 더한다(지도 일차 필터에서 분할 숙소 중
    // 그날 출발·도착 숙소만 진하게 두는 데 쓴다).
    const accommodationPinsByIndex = new Map<number, MapPin>();

    function addAccommodationPin(stay: SharedTripStay | null, day: number): [number, number] | null {
      if (!stay) return null;
      if (stay.latitude == null || stay.longitude == null) {
        missingCoordinateKeys.add(`stay-${stay.stay_index}`);
        return null;
      }
      if (!addedAccommodationIndexes.has(stay.stay_index)) {
        addedAccommodationIndexes.add(stay.stay_index);
        const stayLabel = showStayLabels ? String(stay.stay_index + 1) : null;
        const pin: MapPin = {
          id: `accommodation-${stay.stay_index}`,
          latitude: stay.latitude,
          longitude: stay.longitude,
          kind: "accommodation",
          // 숙소는 특정 일차에 속하지 않는다 - 필터·흐림은 dayNumbers로 판단.
          dayNumber: 0,
          stayLabel: stayLabel ?? undefined,
          ariaLabel: stayLabel ? `숙소 ${stayLabel}, ${stay.accommodation_name}` : `숙소, ${stay.accommodation_name}`,
          placeName: stay.accommodation_name,
        };
        pins.push(pin);
        accommodationPinsByIndex.set(stay.stay_index, pin);
      }
      const pin = accommodationPinsByIndex.get(stay.stay_index);
      if (pin) addAccommodationPinDay(pin, day);
      return [stay.longitude, stay.latitude];
    }

    for (const group of groupedItems) {
      const sorted = [...group.items].sort(
        (a, b) => (timeSlotOrder[a.time_slot] ?? 99) - (timeSlotOrder[b.time_slot] ?? 99),
      );
      const linePoints: [number, number][] = [];
      const startStay = group.day > 1 ? findSharedStayForDay(stays, group.day - 1) : null;
      const endStay = findSharedStayForDay(stays, group.day);
      const startPoint = addAccommodationPin(startStay, group.day);
      if (startPoint) linePoints.push(startPoint);

      let activityOrder = 0;
      // 종일 일정 장소는 슬롯마다 별도 행으로 저장돼 있지만 지도엔 핀
      // 하나뿐이어야 한다 - 바로 앞 행과 같은 장소명이면 번호도 핀도
      // 새로 만들지 않는다.
      let previousPlaceName: string | null = null;
      for (const item of sorted) {
        const isSamePlaceAsPrevious = item.place_name === previousPlaceName;
        previousPlaceName = item.place_name;
        if (isSamePlaceAsPrevious) continue;
        if (item.latitude == null || item.longitude == null) {
          missingCoordinateKeys.add(item.place_name);
          continue;
        }
        const isMeal = item.category === "식사";
        if (!isMeal) activityOrder += 1;
        pins.push({
          id: `item-${item.id}`,
          latitude: item.latitude,
          longitude: item.longitude,
          kind: isMeal ? "meal" : "activity",
          dayNumber: group.day,
          order: isMeal ? undefined : activityOrder,
          ariaLabel: isMeal
            ? `${group.day}일차 식사, ${item.place_name}`
            : `${group.day}일차 ${activityOrder}번째, ${item.place_name}`,
          placeName: item.place_name,
        });
        linePoints.push([item.longitude, item.latitude]);
      }

      const endPoint = addAccommodationPin(endStay, group.day);
      if (endPoint) linePoints.push(endPoint);

      if (linePoints.length >= 2) {
        lines.push({ id: `day-${group.day}`, dayNumber: group.day, points: linePoints });
      }
    }

    return { pins, lines, missingCoordinateCount: missingCoordinateKeys.size };
  }, [groupedItems, stays, showStayLabels]);

  // 지도 핀 클릭 -> 그 항목 줄로 스크롤 + 1초 강조. 공유 화면은 읽기
  // 전용이라 반대 방향(항목 hover -> 핀 강조) 연동은 넣지 않는다(A-3).
  const handleMapPinClick = (pinId: string) => {
    const element = document.getElementById(htmlIdForMapPin(pinId));
    element?.scrollIntoView({
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
      block: "center",
    });
    setFlashedMapPinId(pinId);
    window.setTimeout(() => {
      setFlashedMapPinId((current) => (current === pinId ? null : current));
    }, 1000);
  };
  const accommodationLines = useMemo(
    () =>
      formatSharedAccommodationLines(
        (data?.stays ?? []).map((stay) => ({
          startNight: stay.start_night,
          nights: stay.nights,
          accommodationName: stay.accommodation_name,
          accommodationType: stay.accommodation_type,
        })),
      ),
    [data],
  );

  if (isLoading) {
    return (
      <PublicLayout>
        <div className="card">
          <h2 className="section-title">공유된 일정을 불러오는 중이에요.</h2>
        </div>
      </PublicLayout>
    );
  }

  if (isError || !data) {
    return (
      <PublicLayout>
        <div className="card">
          <h2 className="section-title">링크가 만료되었거나 존재하지 않아요.</h2>
          <p className="section-subtitle" style={{ marginBottom: 0 }}>
            공유한 분에게 새 링크를 요청해 주세요.
          </p>
        </div>
      </PublicLayout>
    );
  }

  return (
    <PublicLayout>
      <section className="page-hero panel">
        <h1 className="sp-title">{data.title}</h1>
        <p className="sp-meta">
          {data.destination} · {data.start_date} ~ {data.end_date}
        </p>
        {accommodationLines.map((line) => (
          <p className="sp-meta" key={line}>
            {line}
          </p>
        ))}
      </section>

      <GonnyMap
        pins={sharedMapData.pins}
        lines={sharedMapData.lines}
        onPinClick={handleMapPinClick}
        heightPx={360}
        missingCoordinateCount={sharedMapData.missingCoordinateCount}
        className="sp-map"
      />

      <div className="card sp-timeline-card">
        {groupedItems.length > 0 ? (
          groupedItems.map((group) => {
            const dayIndex = ((group.day - 1) % 6) + 1;
            const dayColorStyle = {
              "--day-color": `var(--day-${dayIndex})`,
              "--day-color-text": `var(--day-${dayIndex}-text)`,
            } as CSSProperties;

            return (
              <div className="sp-day" key={group.day} style={dayColorStyle}>
                <strong className="sp-day-title">DAY {group.day}</strong>
                <div className="sp-item-list">
                  {group.items.map((item) => {
                    const itemMapPinId = `item-${item.id}`;
                    return (
                      <p
                        key={item.id}
                        id={htmlIdForMapPin(itemMapPinId)}
                        className={`sp-item${flashedMapPinId === itemMapPinId ? " sp-map-flash" : ""}`}
                      >
                        <span className="sp-item-time">{labelTimeSlot(item.time_slot)}</span>
                        {item.place_name}
                      </p>
                    );
                  })}
                </div>
              </div>
            );
          })
        ) : (
          <p className="section-subtitle" style={{ marginBottom: 0 }}>
            아직 등록된 일정이 없어요.
          </p>
        )}
      </div>
    </PublicLayout>
  );
}
