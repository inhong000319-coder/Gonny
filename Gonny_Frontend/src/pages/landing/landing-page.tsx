import { FormEvent, type CSSProperties, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { PublicLayout } from "../../app/layouts/public-layout";
import { apiClient } from "../../shared/api/client";
import { Button } from "../../shared/components/ui/button";
import { useCommunityJournalsQuery } from "../../features/community/hooks/use-community-journals-query";
import { SafeImage } from "../../shared/components/media/safe-image";
import { GonnyMap, type MapLine, type MapPin } from "../../shared/map";
import { getJournalPreviewImageUrl } from "../../shared/media-url";
import "./landing-page.css";

// 실제 서울 카탈로그 장소 3곳 + 숙소 1곳의 좌표 - "그림"처럼만 쓰는
// 비상호작용 지도용 상수(평점·방문자 수 등 지어낸 통계는 넣지 않았다).
// HERO_TIMELINE(텍스트 목업)의 "광화문"은 카탈로그에 없는 장소라 지도
// 쪽은 실제로 좌표가 있는 인근 장소(인사동)로 대신했다.
const HERO_MAP_PINS: MapPin[] = [
  {
    id: "hero-gyeongbokgung",
    latitude: 37.576030700049394,
    longitude: 126.97672186606306,
    kind: "activity",
    dayNumber: 1,
    order: 1,
    ariaLabel: "1일차 1번째, 경복궁",
    placeName: "경복궁",
  },
  {
    id: "hero-insadong",
    latitude: 37.57374,
    longitude: 126.9853,
    kind: "activity",
    dayNumber: 1,
    order: 2,
    ariaLabel: "1일차 2번째, 인사동",
    placeName: "인사동",
  },
  {
    id: "hero-bukchon",
    latitude: 37.5790529392,
    longitude: 126.9867060298,
    kind: "activity",
    dayNumber: 1,
    order: 3,
    ariaLabel: "1일차 3번째, 북촌한옥마을",
    placeName: "북촌한옥마을",
  },
  {
    id: "hero-accommodation",
    latitude: 37.566501918,
    longitude: 127.0033298707,
    kind: "accommodation",
    dayNumber: 1,
    ariaLabel: "숙소, 웨스턴 코업호텔앤레지던스",
    placeName: "웨스턴 코업호텔앤레지던스",
  },
];

const HERO_MAP_LINES: MapLine[] = [
  {
    id: "hero-day-1",
    dayNumber: 1,
    points: [
      [127.0033298707, 37.566501918],
      [126.97672186606306, 37.576030700049394],
      [126.9853, 37.57374],
      [126.9867060298, 37.5790529392],
      [127.0033298707, 37.566501918],
    ],
  },
];

// 도시 목록은 GET /rule-itinerary/options에서 가져온다(Gonny 공통 규칙
// V1, 2026.12.16) - city_label이 없는 항목은 코드를 그대로 라벨로 쓴다.
type LandingCityOption = { value: string; label: string };

function isCatalogCityEntry(value: unknown): value is { city: string; city_label?: string } {
  if (!value || typeof value !== "object") {
    return false;
  }
  return typeof (value as Record<string, unknown>).city === "string";
}

function normalizeCityOptions(payload: unknown): LandingCityOption[] {
  if (!payload || typeof payload !== "object") {
    return [];
  }
  const cities = (payload as { cities?: unknown }).cities;
  if (!Array.isArray(cities)) {
    return [];
  }
  return cities.filter(isCatalogCityEntry).map((entry) => ({
    value: entry.city,
    label: entry.city_label ?? entry.city,
  }));
}

const DURATION_OPTIONS = ["1박 2일", "2박 3일", "3박 4일"];

const COMPANION_OPTIONS = [
  { value: "solo", label: "혼자" },
  { value: "couple", label: "커플" },
  { value: "friend", label: "친구" },
  { value: "family", label: "가족" },
];

// 실제 스크린샷을 찍을 수단이 없어서, 결과 화면(2단계)과 같은 시각 언어로
// "서울 2박 3일" 예시를 손으로 만든 정적 목업이다 - 실제 존재하는 서울
// 장소 3곳을 예시로만 쓴다(평점·방문자 수 같은 지어낸 통계는 넣지 않았다).
const HERO_TIMELINE = [
  { time: "오전", name: "광화문", note: "수문장 교대식부터 가볍게 시작해요.", day: 1 },
  { time: "오후", name: "경복궁", note: "한복을 입으면 입장료 없이 들어갈 수 있어요.", day: 1 },
  { time: "저녁", name: "북촌한옥마을", note: "골목 사이로 전통 가옥을 둘러봐요.", day: 1 },
];

function dayColorStyle(day: number): CSSProperties {
  return {
    "--day-color": `var(--day-${day})`,
    "--day-color-text": `var(--day-${day}-text)`,
  } as CSSProperties;
}

export function LandingPage() {
  const navigate = useNavigate();
  const [cityOptions, setCityOptions] = useState<LandingCityOption[]>([]);
  const [cityOptionsLoading, setCityOptionsLoading] = useState(true);
  const [cityOptionsError, setCityOptionsError] = useState("");
  const [city, setCity] = useState("");
  const [duration, setDuration] = useState(DURATION_OPTIONS[1]);
  const [companion, setCompanion] = useState(COMPANION_OPTIONS[2].value);

  useEffect(() => {
    let cancelled = false;

    async function loadCityOptions() {
      setCityOptionsLoading(true);
      setCityOptionsError("");
      try {
        const response = await apiClient.get<unknown>("/rule-itinerary/options");
        const nextOptions = normalizeCityOptions(response.data);
        if (cancelled) {
          return;
        }
        setCityOptions(nextOptions);
        if (nextOptions.length === 0) {
          setCityOptionsError("도시 목록을 아직 불러오지 못했어요.");
        } else {
          setCity((current) => (current && nextOptions.some((option) => option.value === current)
            ? current
            : nextOptions[0].value));
        }
      } catch (loadError) {
        if (cancelled) {
          return;
        }
        setCityOptions([]);
        setCityOptionsError(loadError instanceof Error ? loadError.message : "도시 목록을 불러오지 못했어요.");
      } finally {
        if (!cancelled) {
          setCityOptionsLoading(false);
        }
      }
    }

    void loadCityOptions();
    return () => {
      cancelled = true;
    };
  }, []);

  // 랜딩 첫 화면 성능을 위해, 히어로의 지도 청크는 히어로가 실제로
  // 화면에 들어온 뒤에만 불러온다(IntersectionObserver) - 그 전엔 스켈레톤.
  const heroMapAnchorRef = useRef<HTMLDivElement | null>(null);
  const [heroMapVisible, setHeroMapVisible] = useState(false);
  useEffect(() => {
    const el = heroMapAnchorRef.current;
    if (!el || typeof IntersectionObserver === "undefined") {
      setHeroMapVisible(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setHeroMapVisible(true);
          observer.disconnect();
        }
      },
      { rootMargin: "200px" },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const { data: journalData, isLoading: journalsLoading } = useCommunityJournalsQuery({
    page: 1,
    pageSize: 3,
    sort: "recommendations",
    keyword: "",
  });
  const journals = journalData?.items ?? [];
  // 대표 이미지 로드 실패 시 그 카드만 텍스트 전용으로 접는다(A-1).
  const [failedJournalThumbIds, setFailedJournalThumbIds] = useState<Set<number>>(new Set());

  const handleQuickStart = (event: FormEvent) => {
    event.preventDefault();
    navigate("/planner", {
      state: {
        quickStart: { city, duration_label: duration, companion_type: companion },
      },
    });
  };

  return (
    <PublicLayout>
      <div className="lp-root">
        <section className="lp-hero grid-12">
          <div className="lp-hero-copy">
            <h1 className="lp-hero-title">
              도시와 날짜만 고르면
              <br />
              동선은 Gonny가 짜드려요.
            </h1>
            <p className="lp-hero-desc">
              장소 사이 이동 시간까지 계산한 하루 일정을, 입력 몇 번으로 받아볼 수 있어요.
            </p>

            <form className="lp-quickstart" onSubmit={handleQuickStart}>
              <label className="lp-quickstart-field">
                <span>도시</span>
                <select
                  className="select"
                  disabled={cityOptionsLoading || cityOptions.length === 0}
                  onChange={(event) => setCity(event.target.value)}
                  value={city}
                >
                  {cityOptionsLoading ? (
                    <option value="">도시 목록을 불러오고 있어요.</option>
                  ) : cityOptions.length === 0 ? (
                    <option value="">표시할 도시가 없어요.</option>
                  ) : (
                    cityOptions.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))
                  )}
                </select>
                {cityOptionsError ? <p className="lp-quickstart-field-error">{cityOptionsError}</p> : null}
              </label>
              <label className="lp-quickstart-field">
                <span>기간</span>
                <select className="select" onChange={(event) => setDuration(event.target.value)} value={duration}>
                  {DURATION_OPTIONS.map((option) => (
                    <option key={option} value={option}>
                      {option}
                    </option>
                  ))}
                </select>
              </label>
              <label className="lp-quickstart-field">
                <span>동행</span>
                <select className="select" onChange={(event) => setCompanion(event.target.value)} value={companion}>
                  {COMPANION_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </label>
              <Button disabled={!city} type="submit">
                일정 만들기 시작
              </Button>
            </form>

            <Link className="lp-hero-secondary-link" to="/inspiration">
              여행 이야기 먼저 둘러보기
            </Link>
          </div>

          <div aria-hidden="true" className="lp-hero-mock">
            <div className="lp-mock-card">
              <p className="lp-mock-title">서울 2박 3일 · 1일차</p>
              <div className="lp-mock-timeline">
                {HERO_TIMELINE.map((stop) => (
                  <div className="lp-mock-stop" key={stop.name} style={dayColorStyle(stop.day)}>
                    <span className="lp-mock-time">{stop.time}</span>
                    <div>
                      <strong>{stop.name}</strong>
                      <p>{stop.note}</p>
                    </div>
                  </div>
                ))}
              </div>
            </div>
            <div ref={heroMapAnchorRef} className="lp-mock-map">
              {heroMapVisible ? (
                <GonnyMap
                  pins={HERO_MAP_PINS}
                  lines={HERO_MAP_LINES}
                  interactive={false}
                  heightPx={220}
                />
              ) : null}
            </div>
          </div>
        </section>

        <span aria-hidden="true" className="route-line lp-divider" />

        <section className="lp-feature grid-12">
          <div className="lp-feature-copy">
            <h2>도시와 기간을 고르면 하루 동선이 나와요</h2>
            <p>
              오전·오후·저녁 흐름에 맞춰 장소를 배치하고, 장소 사이 이동 시간까지 함께 계산해서
              보여드려요.
            </p>
          </div>
          <div className="lp-feature-visual">
            <div className="lp-mini-day" style={dayColorStyle(1)}>
              <span className="lp-mini-day-label">1일차</span>
              <p>오전 남산타워 · 오후 명동 · 저녁 한강공원</p>
            </div>
            <div className="lp-mini-day" style={dayColorStyle(2)}>
              <span className="lp-mini-day-label">2일차</span>
              <p>오전 익선동 · 오후 성수동 · 저녁 홍대</p>
            </div>
          </div>
        </section>

        <span aria-hidden="true" className="route-line lp-divider" />

        <section className="lp-feature grid-12">
          <div className="lp-feature-copy">
            <h2>비 소식이 있으면 실내 일정으로 바꿔드려요</h2>
            <p>여행 날짜에 비 예보가 있으면 미리 알려드리고, 실내에서 즐길 수 있는 대안을 추천해요.</p>
          </div>
          <div className="lp-feature-visual">
            <div className="lp-weather-mock">
              <p className="lp-weather-mock-title">2일차 오후, 비 예보가 있어요</p>
              <p className="lp-weather-mock-desc">실내에서 즐길 수 있는 대안 코스를 준비했어요.</p>
              <div className="lp-weather-mock-chips">
                <span className="chip">국립중앙박물관</span>
                <span className="chip">전통찻집 투어</span>
              </div>
            </div>
          </div>
        </section>

        <span aria-hidden="true" className="route-line lp-divider" />

        <section className="lp-feature grid-12">
          <div className="lp-feature-copy">
            <h2>다녀온 뒤엔 나만의 기록을 남겨요</h2>
            <p>사진과 글로 여행을 기록하면, 다른 여행자의 다음 일정에 힌트가 돼요.</p>
          </div>
          <div className="lp-feature-visual">
            {journalsLoading ? (
              <div className="lp-journal-list">
                {Array.from({ length: 3 }).map((_, index) => (
                  <div className="lp-journal-card lp-journal-card-loading" key={`journal-loading-${index}`} />
                ))}
              </div>
            ) : journals.length ? (
              <div className="lp-journal-list">
                {journals.map((journal) => {
                  const thumbUrl = failedJournalThumbIds.has(journal.id) ? null : getJournalPreviewImageUrl(journal);
                  return (
                    <Link className="lp-journal-card" key={journal.id} to="/community/journals">
                      {thumbUrl ? (
                        <SafeImage
                          alt=""
                          className="lp-journal-thumb"
                          onError={() => setFailedJournalThumbIds((previous) => new Set(previous).add(journal.id))}
                          src={thumbUrl}
                        />
                      ) : null}
                      <div className="lp-journal-card-body">
                        <strong>{journal.title || journal.trip_title}</strong>
                        <p>
                          {journal.destination} · 추천 {journal.recommendation_count}
                        </p>
                      </div>
                    </Link>
                  );
                })}
              </div>
            ) : (
              <div className="lp-journal-example">
                <span className="lp-journal-example-label">이런 모습으로 남아요</span>
                <div className="lp-journal-card lp-journal-card-example">
                  <div className="lp-journal-card-body">
                    <strong>제주 2박 3일, 가족과 다녀왔어요</strong>
                    <p>제주 · 가족과 함께</p>
                  </div>
                </div>
              </div>
            )}
          </div>
        </section>

        <span aria-hidden="true" className="route-line lp-divider" />

        <section className="lp-feature grid-12">
          <div className="lp-feature-copy">
            <h2>동행자 취향까지 한 번에 맞춰요</h2>
            <p>함께 가는 사람의 취향을 등록하면, 그 취향에 맞는 장소를 일정에 함께 담아드려요.</p>
          </div>
          <div className="lp-feature-visual">
            <div className="lp-companion-mock">
              <span className="chip">파트너 · 미식</span>
              <span className="chip">친구 · 액티비티</span>
            </div>
          </div>
        </section>

        <section className="lp-closing">
          <h2>다른 여행자의 이야기도 둘러보세요</h2>
          <p>실제로 다녀온 사람들이 남긴 장소 기록이 다음 여행의 힌트가 될 수 있어요.</p>
          <Link to="/community">
            <Button variant="secondary">커뮤니티 둘러보기</Button>
          </Link>
        </section>
      </div>
    </PublicLayout>
  );
}
