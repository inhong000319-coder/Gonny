import { useEffect, useMemo, useState, type CSSProperties } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import { AppShell } from "../../app/layouts/app-shell";
import { GonnyMap, addAccommodationPinDay, type MapLine, type MapPin } from "../../shared/map";
import { queryKeys } from "../../shared/api/query-keys";
import { AddExpenseForm } from "../../features/budget/components/add-expense-form";
import { BudgetSummaryCard } from "../../features/budget/components/budget-summary-card";
import { ExpenseList } from "../../features/budget/components/expense-list";
import { useBudgetSummaryQuery } from "../../features/budget/hooks/use-budget-summary-query";
import { useExpensesQuery } from "../../features/budget/hooks/use-expenses-query";
import { createItineraryItem } from "../../features/itinerary/api/create-itinerary-item";
import { deleteItineraryItem } from "../../features/itinerary/api/delete-itinerary-item";
import { updateItineraryItem } from "../../features/itinerary/api/update-itinerary-item";
import { downloadTripPdf } from "../../features/report/api/download-trip-pdf";
import { ReportInsights } from "../../features/report/components/report-insights";
import { ReportSummary } from "../../features/report/components/report-summary";
import { useTripReportQuery } from "../../features/report/hooks/use-trip-report-query";
import { ShareLinkModal } from "../../features/share/components/share-link-modal";
import { AccommodationChangePanel } from "../../features/trips/components/accommodation-change-panel";
import { TripHeader } from "../../features/trips/components/trip-header";
import { TripSummary } from "../../features/trips/components/trip-summary";
import "../../features/trips/styles/trip-detail.css";
import { findStayForDay } from "../../features/trips/utils/day-accommodation";
import { useTripDetailQuery } from "../../features/trips/hooks/use-trip-detail-query";
import { LoadErrorCard } from "../../shared/components/ui/load-error-card";
import { useDocumentTitle } from "../../shared/hooks/use-document-title";
import type { TripStayOverview } from "../../shared/types/domain";

type EditableItineraryItem = {
  id: number;
  day_number: number;
  time_slot: string;
  place_name: string;
  category: string;
  notes: string;
  // 지도 핀 좌표 - 서버 응답에만 있다(새로 추가/수정한 항목은 저장 전까지 null).
  latitude?: number | null;
  longitude?: number | null;
};

const timeSlotOptions = [
  { value: "morning", label: "오전" },
  { value: "afternoon", label: "오후" },
  { value: "evening", label: "저녁" },
];

const categoryOptions = ["관광", "식사", "카페", "쇼핑", "산책", "휴식", "체험"];

// 지도 핀 id(공백 포함 가능)를 항목 카드의 id 속성으로 쓸 수 있게 한다
// (trip-create-form.tsx의 같은 이름 헬퍼와 동일한 규칙).
function htmlIdForMapPin(pinId: string): string {
  return `map-pin-${pinId.replace(/\s+/g, "-")}`;
}

export function TripDetailPage() {
  const { tripId = "101" } = useParams();
  const queryClient = useQueryClient();
  const { data: tripDetail, isError: isTripDetailError, refetch: refetchTripDetail } = useTripDetailQuery(tripId);
  useDocumentTitle(tripDetail?.overview.title);
  const { data: budget } = useBudgetSummaryQuery(tripId);
  const { data: expenses } = useExpensesQuery(tripId);
  const { data: report, isLoading: isReportLoading, isError: isReportError, refetch: refetchReport } =
    useTripReportQuery(tripId);
  const [editableItems, setEditableItems] = useState<EditableItineraryItem[]>([]);
  const [isPdfDownloading, setIsPdfDownloading] = useState(false);
  const [pdfError, setPdfError] = useState<string | null>(null);
  // 지도 - 항목 hover로 핀을 강조하고(hoveredMapPinId), 핀 클릭으로 그
  // 항목으로 스크롤+잠깐 강조한다(flashedMapPinId) - 결과 화면(A-3)과
  // 같은 연동 규칙.
  const [hoveredMapPinId, setHoveredMapPinId] = useState<string | null>(null);
  const [flashedMapPinId, setFlashedMapPinId] = useState<string | null>(null);
  const [newItem, setNewItem] = useState<EditableItineraryItem>({
    id: 0,
    day_number: 1,
    time_slot: "morning",
    place_name: "",
    category: "관광",
    notes: "",
  });

  useEffect(() => {
    if (!tripDetail) {
      return;
    }
    setEditableItems(
      tripDetail.itineraryItems.map((item) => ({
        id: item.id,
        day_number: item.day_number,
        time_slot: item.time_slot,
        place_name: item.place_name,
        category: item.category,
        notes: item.notes ?? "",
        latitude: item.latitude,
        longitude: item.longitude,
      })),
    );
  }, [tripDetail]);

  const itineraryByDay = useMemo(() => {
    return editableItems.reduce<Record<number, EditableItineraryItem[]>>((acc, item) => {
      if (!acc[item.day_number]) {
        acc[item.day_number] = [];
      }
      acc[item.day_number].push(item);
      return acc;
    }, {});
  }, [editableItems]);

  // 지도 핀 - "식사" 카테고리만 식사 핀(작은 원, 숫자 없음)으로 그리고
  // 나머지는 활동 핀(일차색 원 + 그날 방문 순번)으로 그린다. 숙소 핀은
  // GET /trips/{id}가 accommodation_id로 채워주는 stays[].latitude/
  // longitude(A-3)로 그린다 - 카탈로그에 없으면(지운 숙소 등) 좌표가
  // 없어 핀도 못 그린다.
  const stays = tripDetail?.overview.stays ?? [];
  const showStayLabels = stays.length > 1;
  const tripMapData = useMemo(() => {
    const pins: MapPin[] = [];
    const lines: MapLine[] = [];
    // 좌표 없는 "서로 다른 장소/숙소" 수를 센다 - 종일 일정 장소는
    // 슬롯(아침/오후/저녁)마다 행이 따로 저장돼 있고 숙소는 매일
    // 시작/끝에서 두 번씩 거쳐가므로, 발생 횟수를 그대로 더하면 실제보다
    // 훨씬 많이 집계된다(요구사항 6). 숙소는 stay_index, 장소는
    // 장소명으로 키를 둔다.
    const missingCoordinateKeys = new Set<string>();
    const addedAccommodationIndexes = new Set<number>();
    const timeSlotOrder: Record<string, number> = { morning: 0, afternoon: 1, evening: 2 };

    // 숙소 핀 index -> 핀 - 핀은 숙소마다 하나이고, 그 숙소에서 출발하거나
    // 돌아오는 일차를 dayNumbers에 더한다(지도 일차 필터에서 분할 숙소 중
    // 그날 출발·도착 숙소만 진하게 두는 데 쓴다).
    const accommodationPinsByIndex = new Map<number, MapPin>();

    function addAccommodationPin(stay: TripStayOverview | null, day: number): [number, number] | null {
      if (!stay) return null;
      if (stay.latitude == null || stay.longitude == null) {
        missingCoordinateKeys.add(`stay-${stay.stayIndex}`);
        return null;
      }
      if (!addedAccommodationIndexes.has(stay.stayIndex)) {
        addedAccommodationIndexes.add(stay.stayIndex);
        const stayLabel = showStayLabels ? String(stay.stayIndex + 1) : null;
        const pin: MapPin = {
          id: `accommodation-${stay.stayIndex}`,
          latitude: stay.latitude,
          longitude: stay.longitude,
          kind: "accommodation",
          // 숙소는 특정 일차에 속하지 않는다 - 필터·흐림은 dayNumbers로 판단.
          dayNumber: 0,
          stayLabel: stayLabel ?? undefined,
          ariaLabel: stayLabel ? `숙소 ${stayLabel}, ${stay.accommodationName}` : `숙소, ${stay.accommodationName}`,
          placeName: stay.accommodationName,
        };
        pins.push(pin);
        accommodationPinsByIndex.set(stay.stayIndex, pin);
      }
      const pin = accommodationPinsByIndex.get(stay.stayIndex);
      if (pin) addAccommodationPinDay(pin, day);
      return [stay.longitude, stay.latitude];
    }

    for (const [dayNumberKey, items] of Object.entries(itineraryByDay)) {
      const dayNumber = Number(dayNumberKey);
      const sorted = [...items].sort((a, b) => (timeSlotOrder[a.time_slot] ?? 99) - (timeSlotOrder[b.time_slot] ?? 99));
      const linePoints: [number, number][] = [];
      // 전날 밤(dayNumber-1박째) 묵은 숙소에서 출발 - 첫날(1일차)은 바로
      // 전날 밤이 없어 시작 숙소가 없다.
      const startStay = dayNumber > 1 ? findStayForDay(stays, dayNumber - 1) : null;
      // 오늘 밤(dayNumber박째) 묵을 숙소로 복귀 - 마지막 날(체크아웃 날)은
      // 그날 밤이 없어 findStayForDay가 null을 돌려준다.
      const endStay = findStayForDay(stays, dayNumber);
      const startPoint = addAccommodationPin(startStay, dayNumber);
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
          dayNumber,
          order: isMeal ? undefined : activityOrder,
          ariaLabel: isMeal ? `${dayNumber}일차 식사, ${item.place_name}` : `${dayNumber}일차 ${activityOrder}번째, ${item.place_name}`,
          placeName: item.place_name,
        });
        linePoints.push([item.longitude, item.latitude]);
      }

      const endPoint = addAccommodationPin(endStay, dayNumber);
      if (endPoint) linePoints.push(endPoint);

      if (linePoints.length >= 2) {
        lines.push({ id: `day-${dayNumber}`, dayNumber, points: linePoints });
      }
    }

    return { pins, lines, missingCoordinateCount: missingCoordinateKeys.size };
  }, [itineraryByDay, stays, showStayLabels]);

  // 지도 핀 클릭 -> 그 항목 카드로 스크롤 + 1초 강조(결과 화면과 같은 패턴).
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

  const createMutation = useMutation({
    mutationFn: () =>
      createItineraryItem(tripId, {
        day_number: newItem.day_number,
        time_slot: newItem.time_slot,
        place_name: newItem.place_name,
        category: newItem.category,
        notes: newItem.notes,
      }),
    onSuccess: async () => {
      setNewItem({
        id: 0,
        day_number: 1,
        time_slot: "morning",
        place_name: "",
        category: "관광",
        notes: "",
      });
      await queryClient.invalidateQueries({ queryKey: queryKeys.trip(tripId) });
    },
  });

  const updateMutation = useMutation({
    mutationFn: (item: EditableItineraryItem) =>
      updateItineraryItem(tripId, item.id, {
        day_number: item.day_number,
        time_slot: item.time_slot,
        place_name: item.place_name,
        category: item.category,
        notes: item.notes,
      }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.trip(tripId) });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (itemId: number) => deleteItineraryItem(tripId, itemId),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.trip(tripId) });
    },
  });

  const handleDownloadPdf = async () => {
    setIsPdfDownloading(true);
    setPdfError(null);
    try {
      await downloadTripPdf(tripId);
    } catch {
      setPdfError("PDF 다운로드에 실패했어요. 잠시 후 다시 시도해 주세요.");
    } finally {
      setIsPdfDownloading(false);
    }
  };

  if (!tripDetail) {
    if (isTripDetailError) {
      return (
        <AppShell>
          <LoadErrorCard
            description="네트워크 상태를 확인하고 다시 시도해 주세요."
            onRetry={() => refetchTripDetail()}
            title="여행 정보를 불러오지 못했어요."
          />
        </AppShell>
      );
    }

    return (
      <AppShell>
        <div className="card">
          <h2 className="section-title">여행 정보를 불러오고 있어요.</h2>
          <p className="section-subtitle">실제 저장된 일정과 기록 관리 화면을 준비하고 있어요.</p>
        </div>
      </AppShell>
    );
  }

  return (
    <AppShell>
      <TripHeader trip={tripDetail.overview} />

      <div className="td-layout">
        <div className="td-main">
          <section>
            <h2 className="section-title">여행 일정 수정</h2>
            <p className="section-subtitle">
              규칙기반으로 만든 일정이든 직접 만든 일정이든, 여기서 바로 수정하고 새 일정을 추가할 수 있어요.
            </p>

            <div className="td-day-list">
              {Object.keys(itineraryByDay)
                .map(Number)
                .sort((left, right) => left - right)
                .map((dayNumber) => {
                  // 숙소가 2곳 이상(분할 저장된 여행)일 때만 - 한 곳이면
                  // 화면이 지금과 완전히 같아야 한다(과제 constraint).
                  const dayStay =
                    tripDetail.overview.stays.length >= 2
                      ? findStayForDay(tripDetail.overview.stays, dayNumber)
                      : null;
                  // 2단계(결과 화면)와 같은 공식으로 일차 색을 순환시켜
                  // 앱 전체에서 "며칠째"가 같은 색 규칙으로 보이게 한다.
                  // 선(border)과 글자색은 대비가 달라 각각 -text 짝을 따로 쓴다.
                  const dayIndex = ((dayNumber - 1) % 6) + 1;
                  const dayColorStyle = {
                    "--day-color": `var(--day-${dayIndex})`,
                    "--day-color-text": `var(--day-${dayIndex}-text)`,
                  } as CSSProperties;

                  return (
                    <div className="td-day" key={dayNumber} style={dayColorStyle}>
                      <div className="td-day-head">
                        <strong className="td-day-title">{dayNumber}일차 일정</strong>
                        {dayStay ? <p className="td-day-stay">숙소: {dayStay.accommodationName}</p> : null}
                      </div>

                      <div className="td-day-items">
                        {itineraryByDay[dayNumber].map((item) => {
                          const itemMapPinId = `item-${item.id}`;
                          return (
                          <div
                            key={item.id}
                            id={htmlIdForMapPin(itemMapPinId)}
                            className={`td-item${flashedMapPinId === itemMapPinId ? " td-map-flash" : ""}`}
                            onMouseEnter={() => setHoveredMapPinId(itemMapPinId)}
                            onMouseLeave={() => setHoveredMapPinId(null)}
                          >
                            <div className="td-item-head">
                              <span className="td-item-time">
                                {timeSlotOptions.find((option) => option.value === item.time_slot)?.label ??
                                  item.time_slot}
                              </span>
                              <strong className="td-item-name">{item.place_name || "이름 없는 장소"}</strong>
                            </div>

                            <div className="td-field-grid">
                              <label className="field">
                                <span>일차</span>
                                <input
                                  min="1"
                                  type="number"
                                  value={item.day_number}
                                  onChange={(event) =>
                                    setEditableItems((prev) =>
                                      prev.map((current) =>
                                        current.id === item.id
                                          ? { ...current, day_number: Number(event.target.value) || 1 }
                                          : current,
                                      ),
                                    )
                                  }
                                />
                              </label>
                              <label className="field">
                                <span>시간대</span>
                                <select
                                  className="select"
                                  value={item.time_slot}
                                  onChange={(event) =>
                                    setEditableItems((prev) =>
                                      prev.map((current) =>
                                        current.id === item.id
                                          ? { ...current, time_slot: event.target.value }
                                          : current,
                                      ),
                                    )
                                  }
                                >
                                  {timeSlotOptions.map((option) => (
                                    <option key={option.value} value={option.value}>
                                      {option.label}
                                    </option>
                                  ))}
                                </select>
                              </label>
                            </div>

                            <div className="td-field-grid">
                              <label className="field">
                                <span>장소 이름</span>
                                <input
                                  value={item.place_name}
                                  onChange={(event) =>
                                    setEditableItems((prev) =>
                                      prev.map((current) =>
                                        current.id === item.id
                                          ? { ...current, place_name: event.target.value }
                                          : current,
                                      ),
                                    )
                                  }
                                />
                              </label>
                              <label className="field">
                                <span>카테고리</span>
                                <input
                                  list="itinerary-category-options"
                                  value={item.category}
                                  onChange={(event) =>
                                    setEditableItems((prev) =>
                                      prev.map((current) =>
                                        current.id === item.id
                                          ? { ...current, category: event.target.value }
                                          : current,
                                      ),
                                    )
                                  }
                                />
                              </label>
                            </div>

                            <label className="field">
                              <span>메모</span>
                              <textarea
                                rows={3}
                                value={item.notes}
                                onChange={(event) =>
                                  setEditableItems((prev) =>
                                    prev.map((current) =>
                                      current.id === item.id ? { ...current, notes: event.target.value } : current,
                                    ),
                                  )
                                }
                              />
                            </label>

                            <div className="row">
                              <button
                                className="button secondary"
                                disabled={updateMutation.isPending}
                                type="button"
                                onClick={() => updateMutation.mutate(item)}
                              >
                                저장
                              </button>
                              <button
                                className="button ghost"
                                disabled={deleteMutation.isPending}
                                type="button"
                                onClick={() => deleteMutation.mutate(item.id)}
                              >
                                삭제
                              </button>
                            </div>
                          </div>
                          );
                        })}
                      </div>
                    </div>
                  );
                })}

              {!editableItems.length ? (
                <div className="td-empty">
                  <strong>아직 저장된 일정이 없어요.</strong>
                  <p>아래에서 새 일정을 직접 추가하면 사용자가 직접 만드는 여행 일정으로 시작할 수 있어요.</p>
                </div>
              ) : null}
            </div>

            <datalist id="itinerary-category-options">
              {categoryOptions.map((option) => (
                <option key={option} value={option} />
              ))}
            </datalist>

            <div className="card td-add-card">
              <div>
                <h3 className="section-title">새 일정 추가</h3>
                <p className="section-subtitle">직접 새 장소를 넣어서 여행 일정을 손으로 완성할 수 있어요.</p>
              </div>
              <div className="td-field-grid">
                <label className="field">
                  <span>일차</span>
                  <input
                    min="1"
                    type="number"
                    value={newItem.day_number}
                    onChange={(event) =>
                      setNewItem((prev) => ({ ...prev, day_number: Number(event.target.value) || 1 }))
                    }
                  />
                </label>
                <label className="field">
                  <span>시간대</span>
                  <select
                    className="select"
                    value={newItem.time_slot}
                    onChange={(event) => setNewItem((prev) => ({ ...prev, time_slot: event.target.value }))}
                  >
                    {timeSlotOptions.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <div className="td-field-grid">
                <label className="field">
                  <span>장소 이름</span>
                  <input
                    value={newItem.place_name}
                    onChange={(event) => setNewItem((prev) => ({ ...prev, place_name: event.target.value }))}
                  />
                </label>
                <label className="field">
                  <span>카테고리</span>
                  <input
                    list="itinerary-category-options"
                    value={newItem.category}
                    onChange={(event) => setNewItem((prev) => ({ ...prev, category: event.target.value }))}
                  />
                </label>
              </div>
              <label className="field">
                <span>메모</span>
                <textarea
                  rows={4}
                  value={newItem.notes}
                  onChange={(event) => setNewItem((prev) => ({ ...prev, notes: event.target.value }))}
                />
              </label>
              <button
                className="button primary"
                disabled={createMutation.isPending || !newItem.place_name.trim()}
                onClick={() => createMutation.mutate()}
                type="button"
              >
                {createMutation.isPending ? "추가 중..." : "새 일정 추가"}
              </button>
            </div>
          </section>
        </div>

        <aside className="td-side">
          <GonnyMap
            pins={tripMapData.pins}
            lines={tripMapData.lines}
            selectedPinId={hoveredMapPinId}
            onPinClick={handleMapPinClick}
            heightPx={420}
            missingCoordinateCount={tripMapData.missingCoordinateCount}
          />
          <TripSummary
            budgetLabel={tripDetail.overview.budgetLabel}
            companionLabel={tripDetail.overview.companionLabel}
            weatherSummary={tripDetail.overview.weatherSummary}
          />
          <AccommodationChangePanel stays={tripDetail.overview.stays} tripId={tripId} />
          <BudgetSummaryCard budget={budget} />
          <ExpenseList expenses={expenses} />
          <AddExpenseForm tripId={tripId} />
          <ShareLinkModal tripId={tripId} />

          <div className="card td-actions-card">
            <div className="row">
              <button
                className="button secondary"
                disabled={isPdfDownloading}
                onClick={handleDownloadPdf}
                type="button"
              >
                {isPdfDownloading ? "PDF 생성 중..." : "PDF 다운로드"}
              </button>
              <Link className="admin-primary-link" to={`/trips/${tripId}/memory`}>
                여행 기록 관리로 이동
              </Link>
            </div>
            {pdfError ? (
              <p className="section-subtitle" style={{ color: "var(--status-critical)", margin: 0 }}>
                {pdfError}
              </p>
            ) : null}
          </div>
        </aside>
      </div>

      <div className="stack" style={{ marginTop: 20 }}>
        {isReportLoading ? (
          <div className="card">
            <h2 className="section-title">여행 회고를 불러오는 중이에요.</h2>
          </div>
        ) : isReportError ? (
          <LoadErrorCard
            description="네트워크 상태를 확인하고 다시 시도해 주세요."
            onRetry={() => refetchReport()}
            title="여행 회고를 불러오지 못했어요."
          />
        ) : !report ? null : !report.ready ? (
          <div className="card">
            <h2 className="section-title">여행 회고</h2>
            <p className="section-subtitle" style={{ marginBottom: 0 }}>
              {report.message ?? "여행이 아직 종료되지 않았어요."}
            </p>
          </div>
        ) : (
          <>
            <ReportSummary
              budget={report.budget ?? 0}
              budgetDiffPct={report.budget_diff_pct}
              distanceKm={report.distance_km}
              lodgingSpent={report.lodging_spent}
              totalSpent={report.total_spent ?? 0}
              visitedCount={report.visited_count ?? 0}
            />
            <ReportInsights insights={report.insights} />
            {report.satisfaction_rating || report.retrospective_note ? (
              <div className="card">
                <h2 className="section-title">내 만족도</h2>
                {report.satisfaction_rating ? (
                  <p style={{ margin: "0 0 8px" }}>
                    {"★".repeat(report.satisfaction_rating)}
                    {"☆".repeat(5 - report.satisfaction_rating)}
                  </p>
                ) : null}
                {report.retrospective_note ? (
                  <p className="section-subtitle" style={{ marginBottom: 0 }}>
                    {report.retrospective_note}
                  </p>
                ) : null}
              </div>
            ) : null}
          </>
        )}
      </div>
    </AppShell>
  );
}
