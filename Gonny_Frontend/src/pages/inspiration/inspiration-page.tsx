import { useState } from "react";
import { AppShell } from "../../app/layouts/app-shell";
import { useSeasonalFeedQuery } from "../../features/inspiration/hooks/use-seasonal-feed-query";
import "./inspiration-page.css";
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
};

function toCityLabel(city: string) {
  return cityLabelKo[city] ?? city;
}

// 공공누리 제1유형 표기 - 사진을 쓰는 섹션이 하나라도 있으면 페이지
// 아래에 이 줄을 둔다. 링크는 site-footer.tsx의 TourAPI 출처 표기와
// 같은 URL/속성을 쓴다.
function PhotoSourceLine() {
  return (
    <p className="ip-photo-source">
      사진 출처:{" "}
      <a href="https://www.data.go.kr" rel="noopener noreferrer" target="_blank">
        한국관광공사 TourAPI
      </a>
      (공공누리 제1유형)
    </p>
  );
}

type CityCardsProps = {
  city: string;
  places: { title: string; activity_tags: string[]; image: { url: string } | null }[];
  failedKeys: Set<string>;
  onImageError: (key: string) => void;
};

function CitySection({ city, places, failedKeys, onImageError }: CityCardsProps) {
  const keyed = places.map((place, index) => ({ ...place, key: `${city}-${place.title}-${index}` }));
  const withPhotos = keyed.filter((place) => place.image && !failedKeys.has(place.key));
  const showGrid = withPhotos.length >= MIN_PHOTOS_FOR_GRID;

  return (
    <section className="ip-city-section">
      <h2>{toCityLabel(city)}</h2>
      {showGrid ? (
        <div className="ip-destination-grid">
          {withPhotos.map((place) => {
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

  const anyPhotoShown = cities.some((city) =>
    city.places.some((place, index) => place.image && !failedKeys.has(`${city.city}-${place.title}-${index}`)),
  );

  return (
    <AppShell>
      <section className="ip-hero">
        <h1>서울·부산·제주 대표 여행지</h1>
        <p>서울·부산·제주에서 가볼 만한 장소를 모아봤어요.</p>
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
              failedKeys={failedKeys}
              key={city.city}
              onImageError={handleImageError}
              places={city.places}
            />
          ))}
          {anyPhotoShown ? <PhotoSourceLine /> : null}
        </div>
      )}
    </AppShell>
  );
}
