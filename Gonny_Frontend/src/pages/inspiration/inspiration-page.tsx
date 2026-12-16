import { useState } from "react";
import { AppShell } from "../../app/layouts/app-shell";
import { useSeasonalFeedQuery } from "../../features/inspiration/hooks/use-seasonal-feed-query";
import "./inspiration-page.css";
import { PhotoCredit } from "../../shared/components/media/photo-credit";
import { SafeImage } from "../../shared/components/media/safe-image";
import { useDocumentTitle } from "../../shared/hooks/use-document-title";
import { toHttpsImageUrl } from "../../shared/media-url";

// 사진이 있는 장소가 이보다 적으면 카드 그리드 대신 기존 텍스트 목록으로
// 보여준다(사진 몇 장만 덜렁 놓이는 화면을 막는다).
const MIN_PHOTOS_FOR_GRID = 3;

const cityLabelKo: Record<string, string> = {
  seoul: "서울",
  busan: "부산",
  jeju: "제주",
  gyeongju: "경주",
};

// city_label은 GET /seasonal-feed 응답(city_profiles 기반, Gonny 공통
// 규칙 V1, 2026.12.16)에 있으면 우선 쓰고, 없으면 기존 cityLabelKo 표로
// 대체한다.
function toCityLabel(city: string, cityLabel?: string) {
  return cityLabel ?? cityLabelKo[city] ?? city;
}

type PlaceLike = { title: string; activity_tags: string[]; image: { url: string } | null };

function toKeyedPlaces(city: string, places: PlaceLike[]) {
  return places.map((place, index) => ({ ...place, key: `${city}-${place.title}-${index}` }));
}

// 그리드 마지막 줄이 비어 보이지 않도록 3의 배수로만 카드로 올린다(3곳
// 미만이면 칩 목록으로 돌아간다). 사진 로드 실패로 장수가 바뀌어도
// 같은 규칙을 적용한다.
function selectCards<T extends { image: { url: string } | null; key: string }>(
  keyedPlaces: T[],
  failedKeys: Set<string>,
) {
  const withPhotos = keyedPlaces.filter((place) => place.image && !failedKeys.has(place.key));
  const cardCount = Math.floor(withPhotos.length / 3) * 3;
  return withPhotos.slice(0, cardCount);
}

type CityCardsProps = {
  city: string;
  cityLabel?: string;
  places: PlaceLike[];
  failedKeys: Set<string>;
  onImageError: (key: string) => void;
};

function CitySection({ city, cityLabel, places, failedKeys, onImageError }: CityCardsProps) {
  const keyed = toKeyedPlaces(city, places);
  const cards = selectCards(keyed, failedKeys);
  const showGrid = cards.length >= MIN_PHOTOS_FOR_GRID;

  return (
    <section className="ip-city-section">
      <h2>{toCityLabel(city, cityLabel)}</h2>
      {showGrid ? (
        <div className="ip-destination-grid">
          {cards.map((place) => {
            const photoUrl = place.image ? toHttpsImageUrl(place.image.url) : null;
            if (!photoUrl) {
              return null;
            }
            return (
              <article className="ip-destination-card" key={place.key}>
                <div className="ip-destination-photo">
                  <SafeImage alt={place.title} onError={() => onImageError(place.key)} src={photoUrl} />
                </div>
                <div className="ip-destination-body">
                  <strong>{place.title}</strong>
                  {place.activity_tags.length > 0 ? <span>{place.activity_tags.join(" · ")}</span> : null}
                </div>
              </article>
            );
          })}
        </div>
      ) : (
        <div className="chip-list">
          {keyed.map((place) => (
            <span className="chip" key={place.key}>
              {place.title}
            </span>
          ))}
        </div>
      )}
    </section>
  );
}

export function InspirationPage() {
  useDocumentTitle("탐색");
  const seasonalFeedQuery = useSeasonalFeedQuery();
  const seasonalFeed = seasonalFeedQuery.data;
  const [failedKeys, setFailedKeys] = useState<Set<string>>(new Set());

  const cities = seasonalFeed?.cities ?? [];
  const handleImageError = (key: string) => setFailedKeys((previous) => new Set(previous).add(key));

  const anyPhotoShown = cities.some(
    (city) => selectCards(toKeyedPlaces(city.city, city.places), failedKeys).length > 0,
  );

  return (
    <AppShell>
      <section className="ip-hero">
        <h1>국내 대표 여행지</h1>
        <p>도시별 대표 장소를 사진으로 살펴보세요.</p>
      </section>

      {seasonalFeedQuery.isLoading ? (
        <p className="ip-status">여행지 정보를 불러오는 중이에요.</p>
      ) : seasonalFeedQuery.isError || !seasonalFeed ? (
        <p className="ip-status">지금은 여행지 정보를 불러오지 못했어요.</p>
      ) : cities.length === 0 ? (
        <p className="ip-status">지금 보여드릴 여행지가 아직 없어요.</p>
      ) : (
        <div className="ip-cities">
          {cities.map((city) => (
            <CitySection
              city={city.city}
              cityLabel={city.city_label}
              failedKeys={failedKeys}
              key={city.city}
              onImageError={handleImageError}
              places={city.places}
            />
          ))}
          {anyPhotoShown ? <PhotoCredit className="ip-photo-source" /> : null}
        </div>
      )}
    </AppShell>
  );
}
