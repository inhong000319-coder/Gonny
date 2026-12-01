import { useMemo, type CSSProperties } from "react";
import { useParams } from "react-router-dom";
import { PublicLayout } from "../../app/layouts/public-layout";
import { SharedItineraryItem } from "../../features/share/api/get-shared-trip";
import { GonnyMap, type MapLine, type MapPin } from "../../shared/map";
import { useSharedTripQuery } from "../../features/share/hooks/use-shared-trip-query";
import { formatSharedAccommodationLines } from "../../features/trips/utils/format-accommodation-label";
import { useDocumentTitle } from "../../shared/hooks/use-document-title";
import "./shared-trip-page.css";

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
  const sharedMapData = useMemo(() => {
    const pins: MapPin[] = [];
    const lines: MapLine[] = [];
    // 좌표 없는 "서로 다른 장소" 수를 장소명 기준으로 센다 - 종일 일정
    // 장소는 슬롯(아침/오후/저녁)마다 행이 따로 저장돼 있어, 발생 횟수를
    // 그대로 더하면 실제보다 훨씬 많이 집계된다(요구사항 6).
    const missingPlaceNames = new Set<string>();
    const timeSlotOrder: Record<string, number> = { morning: 0, afternoon: 1, evening: 2 };

    for (const group of groupedItems) {
      const sorted = [...group.items].sort(
        (a, b) => (timeSlotOrder[a.time_slot] ?? 99) - (timeSlotOrder[b.time_slot] ?? 99),
      );
      const linePoints: [number, number][] = [];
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
          missingPlaceNames.add(item.place_name);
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
      if (linePoints.length >= 2) {
        lines.push({ id: `day-${group.day}`, dayNumber: group.day, points: linePoints });
      }
    }

    return { pins, lines, missingCoordinateCount: missingPlaceNames.size };
  }, [groupedItems]);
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
          <h2 className="section-title">링크가 만료되었거나 존재하지 않습니다.</h2>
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
                  {group.items.map((item) => (
                    <p className="sp-item" key={item.id}>
                      <span className="sp-item-time">{labelTimeSlot(item.time_slot)}</span>
                      {item.place_name}
                    </p>
                  ))}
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
