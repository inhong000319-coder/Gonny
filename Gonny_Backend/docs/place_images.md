# 장소 사진(TourAPI) 실측 결과 (B-1)

이 문서는 서울·부산·제주 각 3곳(총 9곳, 우선순위 8 이상 실제 카탈로그 장소)의 `content_id`로
`detailCommon2`·`detailImage2`를 실제로 1회씩 호출해(2026-12-03, 읽기 전용) 확인한 결과다.
서비스 키는 어디에도 기록하지 않는다.

## 실측 대상

| city  | place_id             | content_id |
| ----- | -------------------- | ---------- |
| seoul | gyeongbokgung         | 126508     |
| seoul | bukchon               | 126537     |
| seoul | myeongdong            | 264311     |
| busan | haeundae-beach        | 126081     |
| busan | blue-line-park        | 2672393    |
| busan | gwangalli-beach       | 127925     |
| jeju  | hamdeok-beach         | 126451     |
| jeju  | woljeongri            | 1918639    |
| jeju  | seongsan-ilchulbong   | 126435     |

## 결론 요약

- **9곳 모두** `detailCommon2`·`detailImage2` 양쪽에서 정상 응답(`resultCode: "0000"`)을 받았다. 호출
  한도 오류(`LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR`)는 이 9곳×2호출(18회) 범위에서는
  발생하지 않았다 - 다만 B-2가 서울·부산·제주 전체(수백 곳)를 돌면 하루 한도에 걸릴 가능성이
  높다(재시작 가능하게 설계해야 하는 이유).
- **저작권 유형 필드(`cpyrhtDivCd`)가 실제로 있다.** 값은 `"Type1"`/`"Type3"` 형태로 내려온다(과제
  스펙의 "kogl1"/"kogl3"는 우리가 저장할 때 붙이는 내부 표기이지 TourAPI 원본 값이 아니다 - 매핑:
  `Type1` → `kogl1`, `Type3` → `kogl3`). 9곳 전부 Type1 또는 Type3였고, 다른 유형이나 빈 값은
  관측되지 않았다.
- **이미지 URL은 9곳 전부 이미 `https://`였다.** `tong.visitkorea.or.kr` 호스트로, http로 내려온
  사례는 이번 표본에서 없었다(탐색 페이지의 `seasonal_feed.image_url`과 달리 - 그쪽은 다른 필드
  경로라 http인 경우가 있었다). 다만 B-2는 혹시 모를 http 응답에 대비해 안전하게 변환해서
  저장한다.
- **중요한 함정**: `detailCommon2`의 최상위 `firstimage`/`cpyrhtDivCd` 쌍과 `detailImage2`가 돌려주는
  개별 이미지 목록의 `cpyrhtDivCd`가 **서로 다를 수 있다.** 실제로 성산일출봉(`126435`)은
  `detailCommon2.cpyrhtDivCd`가 `Type1`이지만, `detailImage2`가 돌려준 개별 이미지 3장은 전부
  `Type3`였다. 즉 "대표 이미지 하나의 유형만 보고 전체를 판단"하면 안 되고, **실제로 쓸 이미지
  각각의 `cpyrhtDivCd`를 따로 확인해야 한다** - B-2는 `detailImage2` 목록을 돌며 각 이미지의
  `cpyrhtDivCd`를 개별로 검사해서 1·3유형이 아니거나 필드 자체가 없는 이미지는 그 이미지만
  건너뛴다(장소 전체를 버리는 게 아니라 "쓸 수 있는 사진이 하나도 없을 때만" 그 장소를 뺀다).

## 필드별 실측 값 (9곳 전체, 대표 예시 3개)

### detailCommon2 (장소당 1건)

```json
{
  "contentid": "126508",
  "title": "경복궁",
  "firstimage": "https://tong.visitkorea.or.kr/cms/resource/98/3487598_image2_1.jpg",
  "firstimage2": "https://tong.visitkorea.or.kr/cms/resource/98/3487598_image3_1.jpg",
  "cpyrhtDivCd": "Type1"
}
```

### detailImage2 (장소당 여러 건 - 성산일출봉 예시, common과 유형이 다른 경우)

```json
[
  { "originimgurl": "https://tong.visitkorea.or.kr/cms/resource/87/2653587_image2_1.jpg", "cpyrhtDivCd": "Type3", "imgname": "성산일출봉" },
  { "originimgurl": "https://tong.visitkorea.or.kr/cms/resource/93/1876193_image2_1.jpg", "cpyrhtDivCd": "Type3", "imgname": "제주_성산일출축제 8" },
  { "originimgurl": "https://tong.visitkorea.or.kr/cms/resource/86/2653586_image2_1.jpg", "cpyrhtDivCd": "Type3", "imgname": "성산일출봉" }
]
```

## B-2 설계에 반영할 점

1. `detailCommon2`가 아니라 **`detailImage2`의 이미지 목록**을 우선 본다 - 더 많은 후보가 있고,
   각 이미지의 `cpyrhtDivCd`를 개별로 확인할 수 있다. `detailImage2`가 빈 목록이면 `detailCommon2`의
   `firstimage`+`cpyrhtDivCd`를 대신 본다(이것도 1·3유형일 때만).
2. 선택한 이미지의 `cpyrhtDivCd`가 `Type1`/`Type3`가 아니거나 필드 자체가 없으면 그 이미지는
   쓰지 않는다. 쓸 수 있는 이미지가 하나도 없는 장소는 결과(`place_images/{city}.json`)에
   아예 넣지 않는다(과제 스펙 그대로).
3. URL은 저장 전에 `http://` → `https://`로 보정한다(이번 표본엔 없었지만 안전장치로 유지).
4. 호출 간 간격(`time.sleep`)을 두고, `content_id`별로 이미 받은 결과는 건너뛰는 재시작 기능을
   넣는다(기존 `scripts/collect_place_candidates.py`의 캐시 재개 패턴을 그대로 따른다).
5. `content_id`가 없는 장소는 애초에 대상에서 뺀다(이름으로 추측해 연결하지 않는다 - 과제
   constraint).
