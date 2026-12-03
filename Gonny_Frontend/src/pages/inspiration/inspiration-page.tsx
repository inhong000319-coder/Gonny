import { useState } from "react";
import { AppShell } from "../../app/layouts/app-shell";
import { useSeasonalFeedQuery } from "../../features/inspiration/hooks/use-seasonal-feed-query";
import { Season } from "../../features/inspiration/api/get-seasonal-feed";
import "./inspiration-page.css";
import { SafeImage } from "../../shared/components/media/safe-image";
import { useDocumentTitle } from "../../shared/hooks/use-document-title";
import { toHttpsImageUrl } from "../../shared/media-url";

// 사진이 있는 항목이 이보다 적으면 카드 그리드 대신 기존 텍스트 목록으로
// 보여준다(사진 몇 장만 덜렁 놓이는 화면을 막는다). 3열 그리드(.ip-destination-grid)
// 에 맞춰 한 줄을 채울 수 있는 최소 장수로 뒀다.
const MIN_PHOTOS_FOR_GRID = 3;

const seasonLabelKo: Record<Season, string> = {
  spring: "봄",
  summer: "여름",
  autumn: "가을",
  winter: "겨울",
};

const cityLabelKo: Record<string, string> = {
  seoul: "서울",
  busan: "부산",
  jeju: "제주",
};

function toCityLabel(city: string) {
  return cityLabelKo[city] ?? city;
}

// 공공누리 제1유형 표기 - 사진을 쓰는 섹션에는 항상 이 줄을 둔다(탐색 사진은
// 이제 1유형이 확인된 것만 쓴다 - 2026-12-03 결정). 링크는 site-footer.tsx의
// TourAPI 출처 표기와 같은 URL/속성을 쓴다.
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

export function InspirationPage() {
  useDocumentTitle("탐색");
  const seasonalFeedQuery = useSeasonalFeedQuery();
  const seasonalFeed = seasonalFeedQuery.data;
  const [failedDestinationKeys, setFailedDestinationKeys] = useState<Set<string>>(new Set());
  const [failedFestivalKeys, setFailedFestivalKeys] = useState<Set<string>>(new Set());

  // 백엔드(seasonal_feed/service.py)의 _MAX_POPULAR_DESTINATIONS_WITH_IMAGE와
  // 맞춰 둔 숫자다 - 바뀌면 같이 맞춰야 한다.
  const destinations = seasonalFeed?.popular_destinations.slice(0, 9) ?? [];
  const destinationsWithPhotos = destinations
    .map((destination, index) => ({ ...destination, key: `${destination.city}-${destination.title}-${index}` }))
    .filter((destination) => destination.image_url && !failedDestinationKeys.has(destination.key));
  // 그리드 마지막 줄이 비어 보이지 않도록 3의 배수로만 카드로 올린다(3곳
  // 미만이면 기존 칩 목록으로 돌아간다).
  const destinationCardCount = Math.floor(destinationsWithPhotos.length / 3) * 3;
  const showDestinationGrid = destinationCardCount >= MIN_PHOTOS_FOR_GRID;
  const destinationCards = destinationsWithPhotos.slice(0, destinationCardCount);

  const festivals = seasonalFeed?.festivals.slice(0, 5) ?? [];
  const anyFestivalPhotoShown = festivals.some(
    (festival, index) => festival.image_url && !failedFestivalKeys.has(`${festival.city}-${festival.title}-${index}`),
  );

  return (
    <AppShell>
      <section className="ip-hero">
        <h1>지금 계절에 어울리는 여행지를 모아봤어요</h1>
        <p>서울·부산·제주의 인기 여행지와 이번 달 축제 정보를 한눈에 볼 수 있어요.</p>
      </section>

      <div className="ip-layout">
        <article className="ip-panel">
          <h2>시즌 추천</h2>
          {seasonalFeedQuery.isLoading ? (
            <p>시즌 정보를 불러오는 중이에요.</p>
          ) : seasonalFeedQuery.isError || !seasonalFeed ? (
            <p>지금은 시즌 추천 정보를 불러오지 못했어요.</p>
          ) : (
            <>
              <p>
                지금은 {seasonLabelKo[seasonalFeed.season]}이에요. 서울·부산·제주에서 지금 인기 있는 여행지를
                모아봤어요.
              </p>
              {destinations.length === 0 ? (
                <p>지금 보여드릴 인기 여행지가 아직 없어요.</p>
              ) : showDestinationGrid ? (
                <>
                  <div className="ip-destination-grid">
                    {destinationCards.map((destination) => {
                      const photoUrl = destination.image_url ? toHttpsImageUrl(destination.image_url) : null;
                      if (!photoUrl) {
                        return null;
                      }
                      return (
                        <article className="ip-destination-card" key={destination.key}>
                          <div className="ip-destination-photo">
                            <SafeImage
                              alt={destination.title}
                              onError={() =>
                                setFailedDestinationKeys((previous) => new Set(previous).add(destination.key))
                              }
                              src={photoUrl}
                            />
                          </div>
                          <div className="ip-destination-body">
                            <strong>
                              {toCityLabel(destination.city)} · {destination.title}
                            </strong>
                            {destination.address ? <span>{destination.address}</span> : null}
                          </div>
                        </article>
                      );
                    })}
                  </div>
                  <PhotoSourceLine />
                </>
              ) : (
                <div className="chip-list">
                  {destinations.map((destination, index) => (
                    <span className="chip" key={`${destination.city}-${destination.title}-${index}`}>
                      {toCityLabel(destination.city)} · {destination.title}
                    </span>
                  ))}
                </div>
              )}
            </>
          )}
        </article>

        <article className="ip-panel">
          <h2>축제 캘린더</h2>
          {seasonalFeedQuery.isLoading ? (
            <p>축제 정보를 불러오는 중이에요.</p>
          ) : seasonalFeedQuery.isError || !seasonalFeed ? (
            <p>지금은 축제 정보를 불러오지 못했어요.</p>
          ) : festivals.length > 0 ? (
            <>
              <div className="ip-festival-list">
                {festivals.map((festival, index) => {
                  const key = `${festival.city}-${festival.title}-${index}`;
                  const photoUrl =
                    festival.image_url && !failedFestivalKeys.has(key) ? toHttpsImageUrl(festival.image_url) : null;
                  return (
                    <div className="ip-festival-row" key={key}>
                      {photoUrl ? (
                        <SafeImage
                          alt=""
                          className="ip-festival-thumb"
                          onError={() => setFailedFestivalKeys((previous) => new Set(previous).add(key))}
                          src={photoUrl}
                        />
                      ) : null}
                      <div>
                        <strong>{festival.title}</strong>
                        <span>
                          {toCityLabel(festival.city)} · {festival.start_date} ~ {festival.end_date}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
              {anyFestivalPhotoShown ? <PhotoSourceLine /> : null}
            </>
          ) : (
            <p>서울·부산·제주에 이번 달 등록된 축제 정보가 아직 없어요.</p>
          )}
        </article>
      </div>
    </AppShell>
  );
}
