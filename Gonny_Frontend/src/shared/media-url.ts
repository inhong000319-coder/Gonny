import { resolveApiBaseUrl } from "./api/client";

// 업로드 이미지(/uploads/...)는 상대 경로로 내려온다 - API와 같은
// 호스트:포트에서 서빙되므로(app/main.py가 /uploads를 마운트) apiClient와
// 같은 기준으로 절대 URL을 만든다. 이미 절대 URL(TourAPI 등 http(s)://로
// 시작)이면 그대로 둔다.
export function resolveMediaUrl(path: string | null | undefined): string | null {
  if (!path) {
    return null;
  }
  return path.startsWith("http") ? path : `${resolveApiBaseUrl()}${path}`;
}

type JournalPreviewSource = {
  content_blocks: Array<{ type: string; url?: string | null }>;
  image_urls: string[];
};

// 대표 이미지 - content_blocks의 첫 이미지 블록, 없으면 image_urls[0].
// 커뮤니티 피드(CommunityFeedJournal)와 다이어리(TravelJournal) 둘 다
// 같은 모양이라 공용으로 쓴다.
export function getJournalPreviewImageUrl(journal: JournalPreviewSource): string | null {
  const imageBlock = journal.content_blocks.find((block) => block.type === "image" && block.url);
  const rawUrl = imageBlock?.url || journal.image_urls[0];
  return resolveMediaUrl(rawUrl ?? null);
}

// TourAPI(firstimage)가 http://로 내려줄 때가 있다 - 페이지가 https로
// 서비스되면 혼합 콘텐츠로 막힌다. tong.visitkorea.or.kr은 https로도
// 열리는 것을 확인했다(curl로 200 확인, http는 301로 https로 리다이렉트).
// 다른 호스트가 섞여 있을 가능성에 대비해 어차피 onError로 숨기지만,
// 변환 자체는 여기 한 곳에서만 한다.
export function toHttpsImageUrl(url: string | null | undefined): string | null {
  if (!url) {
    return null;
  }
  return url.startsWith("http://") ? `https://${url.slice("http://".length)}` : url;
}
