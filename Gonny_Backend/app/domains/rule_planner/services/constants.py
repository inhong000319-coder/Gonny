TIME_SLOTS = ["morning", "afternoon", "evening"]
ACTIVITY_CATEGORIES = {"activity", "theme_park", "local_experience"}
ARRIVAL_DAY_CATEGORIES = {"food", "shopping", "relax", "culture", "photo", "cafe"}
MIDDLE_DAY_CATEGORIES = {"activity", "theme_park", "local_experience", "nature", "sightseeing"}
DEPARTURE_DAY_CATEGORIES = {"food", "shopping", "relax", "culture", "photo", "sightseeing"}
DEFAULT_CONCEPTS = ["sightseeing"]
DAY_DURATION_WARNING_THRESHOLD_HOURS = 10
DEFAULT_STYLE = "easy"
DEFAULT_COMPANION = "friend"
DEFAULT_CITY_BY_COUNTRY = {
    "korea": "seoul",
    "south korea": "seoul",
}
# "food" deliberately excluded from every slot here - lunch/dinner are no
# longer picked as one of the 3 morning/afternoon/evening activity slots
# (see RuleItineraryService._recommend_meals for the independent per-day
# meal recommendation that replaced it, same spirit as
# accommodation_recommendation). These 3 sets are now pure activity
# categories competing for the 3 slots.
SLOT_CATEGORY_PREFERENCE = {
    "morning": {"relax", "nature", "cafe", "sightseeing", "culture", "activity", "local_experience"},
    "afternoon": {"sightseeing", "shopping", "culture", "activity", "nature", "theme_park", "local_experience"},
    "evening": {"shopping", "relax", "photo", "nightlife", "activity", "theme_park", "local_experience"},
}
SEOUL_AREA_ROUTE_ORDER = [
    "jongno",
    "euljiro",
    "myeongdong",
    "dongdaemun",
    "seongsu",
    "hongdae",
    "yeouido",
    "gangnam",
    "jamsil",
    "itaewon",
]
SEOUL_AREA_NEIGHBORS = {
    "jongno": {"euljiro", "myeongdong", "dongdaemun"},
    "euljiro": {"jongno", "myeongdong", "dongdaemun"},
    "myeongdong": {"jongno", "euljiro", "namsan", "dongdaemun"},
    "dongdaemun": {"jongno", "euljiro", "myeongdong"},
    "seongsu": {"gangnam", "jamsil"},
    "hongdae": {"yeouido"},
    "yeouido": {"hongdae"},
    "gangnam": {"seongsu", "jamsil", "itaewon"},
    "jamsil": {"gangnam", "seongsu"},
    "itaewon": {"gangnam", "namsan"},
    "namsan": {"myeongdong", "itaewon"},
}
BUSAN_AREA_ROUTE_ORDER = [
    "nampo",
    "songdo",
    "gwangalli",
    "centum",
    "haeundae",
    "dongnae",
    # Phase 2 (#158) - appended after the original 6, never reordering or
    # reindexing them (tie-break order for the original 6 stays exactly
    # the same).
    "seomyeon",
    "gijang",
    "gupo",
    "gangseo",
    "gadeok",
]
BUSAN_AREA_NEIGHBORS = {
    # nampo also borders seomyeon (Busanjin-gu, one subway-1 hop northeast
    # of the old downtown nampo sits in).
    "nampo": {"songdo", "seomyeon"},
    "songdo": {"nampo"},
    # gwangalli (Suyeong-gu) and centum (Haeundae-gu, Udong) sit directly
    # across Suyeong Bay from each other, connected by Gwangan Bridge.
    # gwangalli also borders seomyeon (Suyeong-gu's western border is
    # Busanjin-gu, where seomyeon sits).
    "gwangalli": {"haeundae", "centum", "seomyeon"},
    # haeundae borders both centum (same Haeundae-gu, adjoining
    # neighborhood) and dongnae (Dongnae-gu's eastern border is
    # Haeundae-gu). haeundae also borders gijang (Gijang-gun sits directly
    # northeast of Haeundae-gu along the coast).
    "haeundae": {"gwangalli", "centum", "dongnae", "gijang"},
    # centum also borders gijang for the same Haeundae-gu-adjoining reason
    # as haeundae above.
    "centum": {"haeundae", "gwangalli", "gijang"},
    # dongnae is inland (Dongnae-gu), not on the coast like the other 5
    # original areas - its only real geographic adjacency here was
    # haeundae, which it borders to the east. dongnae also borders
    # seomyeon (Dongnae-gu's southwestern border is Busanjin-gu).
    "dongnae": {"haeundae", "seomyeon"},
    # seomyeon (Busanjin-gu) is a central subway hub bordering nampo,
    # dongnae and gwangalli (see each one's own comment above) and gupo
    # (Buk-gu, one subway-2/3 hop northwest along the same corridor).
    "seomyeon": {"nampo", "dongnae", "gwangalli", "gupo"},
    # gupo (Buk-gu) sits between seomyeon (southeast) and gangseo
    # (Gangseo-gu, across the Nakdong river to the west).
    "gupo": {"seomyeon", "gangseo"},
    # gangseo (Gangseo-gu) sits between gupo (east) and gadeok (further
    # south along the same Gangseo-gu corridor).
    "gangseo": {"gupo", "gadeok"},
    # gadeok (Gadeokdo, an island/peninsula at the southern end of
    # Gangseo-gu) is only reachable through gangseo.
    "gadeok": {"gangseo"},
    # gijang (Gijang-gun) borders both haeundae and centum - see each
    # one's own comment above.
    "gijang": {"haeundae", "centum"},
}
JEJU_AREA_ROUTE_ORDER = [
    "east-jeju",
    "seongsan",
    "seogwipo-west",
    "west-jeju",
]
JEJU_AREA_NEIGHBORS = {
    "east-jeju": {"seongsan"},
    "seongsan": {"east-jeju"},
    "seogwipo-west": {"west-jeju"},
    "west-jeju": {"seogwipo-west"},
}
# 경주(K2b, 2026.12.11) - 전용 ROUTE_ORDER는 두지 않는다(policies/city에
# 등록된 전용 정책 모듈이 없어 소비하는 곳이 없음). AREA_NEIGHBORS_BY_CITY는
# _recommend_meals가 city 어떤 값이든 안전하게 빈 set으로 기본 처리하므로
# 추가만 하면 된다. 이웃 쌍은 구역 중심 간 거리표가 아니라(예: bomun-west
# 16.4km는 이웃이 아님) K2b 과제가 명시한 5개 쌍을 그대로 쓴다.
GYEONGJU_AREA_NEIGHBORS = {
    "downtown": {"bomun", "west"},
    "bomun": {"downtown", "bulguksa", "north"},
    "bulguksa": {"bomun", "donghae"},
    "donghae": {"bulguksa"},
    "north": {"bomun"},
    "west": {"downtown"},
}
# 전주(J2, 2026.12.21) - 구역 중심 간 거리(km)가 6.6 미만인 쌍만 이웃으로
# 묶는다(place_expansion.city_config.CITY_CONFIGS["jeonju"].area_center_
# overrides 주석의 거리표 참고): 한옥마을-덕진 4.7, 한옥마을-효자 5.5,
# 덕진-팔복 4.7, 효자-팔복 5.9 (덕진-효자 6.6, 한옥마을-팔복 8.0은 이웃
# 아님).
JEONJU_AREA_NEIGHBORS = {
    "hanok-village": {"deokjin", "hyoja"},
    "deokjin": {"hanok-village", "palbok"},
    "palbok": {"deokjin", "hyoja"},
    "hyoja": {"hanok-village", "palbok"},
}
# Used by RuleItineraryService._recommend_meals to widen the meal-candidate
# search from "same area as the day's activities" to "a neighboring area"
# before falling back to the whole city - mirrors the *_AREA_NEIGHBORS
# dicts above, just keyed by city for a single lookup.
AREA_NEIGHBORS_BY_CITY: dict[str, dict[str, set[str]]] = {
    "seoul": SEOUL_AREA_NEIGHBORS,
    "busan": BUSAN_AREA_NEIGHBORS,
    "jeju": JEJU_AREA_NEIGHBORS,
    "gyeongju": GYEONGJU_AREA_NEIGHBORS,
    "jeonju": JEONJU_AREA_NEIGHBORS,
}
PLACE_NAME_KO = {
    "gyeongbokgung": "경복궁",
    "bukchon": "북촌한옥마을",
    "insadong": "인사동 거리",
    "myeongdong": "명동",
    "namsan-tower": "N서울타워",
    "hongdae": "홍대",
    "yeouido-hangang": "여의도 한강공원",
    "gangnam": "강남역 일대",
    "coex": "코엑스",
    "asakusa-sensoji": "센소지와 나카미세 거리",
    "ueno-park": "우에노 공원",
    "ameyoko": "아메요코 시장거리",
    "shibuya": "시부야 스크램블 교차로와 센터가이",
    "meiji-jingu": "메이지 신궁",
    "harajuku": "다케시타 거리와 하라주쿠",
    "tsukiji": "츠키지 장외시장",
    "ginza": "긴자",
    "odaiba": "오다이바 해변 지구",
    "dotonbori": "도톤보리",
    "kuromon-market": "구로몬 시장",
    "osaka-castle": "오사카성",
    "shinsaibashi": "신사이바시 쇼핑 아케이드",
    "tsutenkaku": "쓰텐카쿠와 신세카이",
    "umeda-sky": "우메다 스카이 빌딩",
    "nakazakicho": "나카자키초 카페 거리",
    "tennoji-park": "덴노지 공원",
    "sumiyoshi-taisha": "스미요시 타이샤",
    "grand-palace": "방콕 왕궁",
    "wat-pho": "왓 포",
    "wat-arun": "왓 아룬",
    "yaowarat": "야오와랏 로드",
    "chatuchak": "짜뚜짝 시장",
    "iconsiam": "아이콘시암",
    "lumpini": "룸피니 공원",
    "siam": "시암 스퀘어",
    "asiatique": "아시아티크 리버프론트",
    "arbat-street": "아르바트 거리",
    "sportivnaya-embankment": "스포르티브나야 해안 산책로",
    "tokarevsky-lighthouse": "토카레브스키 등대",
    "revolution-square": "혁명광장",
    "railway-station": "블라디보스토크 기차역",
    "svetlanskaya-street": "스베틀란스카야 거리",
    "eagle-nest": "이글스 네스트 전망대",
    "millionka": "밀리온카 지구",
    "cafe-tour-center": "도심 카페 코스",
    "eiffel-tower": "에펠탑",
    "louvre": "루브르 박물관",
    "montmartre": "몽마르트르",
    "seine-river": "센강 산책로",
    "le-marais": "르 마레",
    "orsay": "오르세 미술관",
    "luxembourg": "뤽상부르 공원",
    "saint-germain": "생제르맹",
    "lotte-world-adventure": "롯데월드 어드벤처",
    "e-land-hangang-cruise": "이랜드 한강 크루즈",
    "aqua-planet-jeju": "아쿠아플라넷 제주",
    "jeju-rail-bike": "제주레일바이크",
    "jeonju-hanok-hanbok-experience": "전주한옥마을 한복 체험",
    "hanbyeok-traditional-play": "한벽문화관 전통놀이 체험",
    "toei-kyoto-studio-park": "도에이 교토 스튜디오 파크",
    "sagano-romantic-train": "사가노 로맨틱 트레인",
    "disneyland-paris": "디즈니랜드 파리",
    "vedettes-du-pont-neuf-cruise": "베데트 뒤 퐁네프 센강 크루즈",
    "bioparco-di-roma": "비오파르코 디 로마",
    "cinecitta-world": "치네치타 월드",
    "tibidabo-amusement-park": "티비다보 놀이공원",
    "montjuic-cable-car": "몬주익 케이블카",
    "tokyo-disneysea": "도쿄 디즈니씨",
    "universal-studios-japan": "유니버설 스튜디오 재팬",
    "universal-studios-singapore": "유니버설 스튜디오 싱가포르",
    "maokong-gondola": "마오콩 곤돌라",
    "taipei-childrens-amusement-park": "타이베이 어린이 놀이공원",
    "marine-world-uminonakamichi": "마린월드 우미노나카미치",
    "fukuoka-open-top-bus": "후쿠오카 오픈톱버스",
    "chiang-mai-night-safari": "치앙마이 나이트 사파리",
    "chiang-mai-celadon-workshop": "치앙마이 셀라돈 워크숍",
    "skyline-luge-busan": "스카이라인 루지 부산",
    "haslla-art-world": "하슬라아트월드",
    "mahanakhon-skywalk": "마하나콘 스카이워크",
    "night-safari-singapore": "싱가포르 나이트 사파리",
}
AREA_LABEL_KO = {
    "jongno": "종로",
    "myeongdong": "명동",
    "namsan": "남산",
    "hongdae": "홍대",
    "yeouido": "여의도",
    "gangnam": "강남",
    "seongsu": "성수",
    "itaewon": "이태원",
    "jamsil": "잠실",
    "dongdaemun": "동대문",
    "euljiro": "을지로",
    "haeundae": "해운대",
    "gwangalli": "광안리",
    "nampo": "남포",
    "dongnae": "동래",
    "centum": "센텀시티",
    "gwangjin": "광진",
    "gwanak": "관악",
    "songdo": "송도",
    "seomyeon": "서면",
    "gupo": "구포·화명",
    "gangseo": "강서",
    "gadeok": "가덕도",
    "gijang": "기장",
    "east-jeju": "제주 동부",
    "west-jeju": "제주 서부",
    "seogwipo-west": "서귀포 서부",
    "jeju-city": "제주시",
    "dongbu": "제주 동북부",
    "namdong": "제주 남동부",
    "seogwipo-si": "서귀포 시내",
    "jungmun-andeok": "중문·안덕",
    "daejeong": "대정",
    "bukseo": "제주 북서부",
    "asakusa": "아사쿠사",
    "ueno": "우에노",
    "yanaka": "야나카",
    "shibuya": "시부야",
    "harajuku": "하라주쿠",
    "ginza": "긴자",
    "odaiba": "오다이바",
    "roppongi": "롯폰기",
    "akihabara": "아키하바라",
    "kiyosumi": "기요스미",
    "kichijoji": "기치조지",
    "ebisu": "에비스",
    "namba": "난바",
    "castle-area": "오사카성 일대",
    "shinsekai": "신세카이",
    "umeda": "우메다",
    "tennoji": "덴노지",
    "sumiyoshi": "스미요시",
    "bay-area": "베이 에어리어",
    "nakanoshima": "나카노시마",
    "fukushima": "후쿠시마",
    "old-city": "올드타운",
    "riverside": "리버사이드",
    "chinatown": "차이나타운",
    "chatuchak": "짜뚜짝",
    "silom": "실롬",
    "siam": "시암",
    "green-zone": "그린존",
    "ari": "아리",
    "asok": "아속",
    "city-center": "도심",
    "sentosa": "센토사",
    "seaside": "해안가",
    "tokarevsky": "토카레브스키",
    "russky-island": "루스키섬",
    "viewpoint": "전망대 일대",
    "suburb": "외곽",
    "canal": "운하 주변",
    "bercy": "베르시",
    "seongsan": "성산",
    "gujwa": "구좌",
    # 전주 J2(2026.12.21) - 구역 4개로 다시 잡으면서 hanok-village 표시명을
    # "한옥마을·구도심"으로 바꾼다(전주만 쓰는 slug - 충돌 없음).
    "hanok-village": "한옥마을·구도심",
    "jeonjucheon": "전주천",
    "deokjin": "덕진·전북대",
    "palbok": "팔복·수목원",
    "hyoja": "효자·서부",
    "uzumasa": "우즈마사",
    "arashiyama": "아라시야마",
    "marne-la-vallee": "마른라발레",
    "ile-de-la-cite": "시테섬",
    "villa-borghese": "빌라 보르게세",
    "castel-romano": "카스텔 로마노",
    "tibidabo": "티비다보",
    "montjuic": "몬주익",
    "wenshan": "원산",
    "shilin": "스린",
    "osiria": "오시리아",
    "gangdong": "강동",
    "bomun": "보문",
    "mandai": "만다이",
    "downtown": "시내권",
    "bulguksa": "불국사",
    "donghae": "동해안",
    "north": "북부(안강·양동)",
    "west": "서부(건천·산내)",
}
CONCEPT_LABEL_KO = {
    "food": "식사",
    "shopping": "쇼핑",
    "relax": "휴양",
    "sightseeing": "관광",
    "culture": "문화",
    "nature": "자연",
    "activity": "액티비티",
    "nightlife": "나이트라이프",
    "onsen": "온천",
    "walk": "걷기·산책",
    "sports": "레저·스포츠",
}
COMPANION_REASON_KO = {
    "solo": "혼자서도 부담 없이 움직이기 좋습니다.",
    "couple": "둘이서 분위기 있게 시간을 보내기 좋습니다.",
    "friend": "친구와 함께 즐기기 좋은 활기 있는 동선입니다.",
    "family": "가족과 함께 무리 없이 둘러보기 좋습니다.",
}
TIME_SLOT_REASON_KO = {
    "morning": "오전에 가볍게 시작하기 좋고",
    "afternoon": "하루의 핵심 일정으로 넣기 좋고",
    "evening": "저녁 시간에 여유롭게 마무리하기 좋고",
}
BUDGET_REASON_KO = {
    "low": "가성비를 살리기 좋으며",
    "medium": "비용과 만족도의 균형이 잘 맞고",
    "high": "조금 더 편안하고 완성도 있는 여행 예산과 잘 맞으며",
}
# Plain, short labels (not the full note-generator sentences above) - see
# services/reasons.py, which builds a short per-place reason tag rather
# than a prose note.
COMPANION_LABEL_KO = {
    "solo": "혼자",
    "couple": "커플",
    "friend": "친구",
    "family": "가족",
}
TIME_SLOT_LABEL_KO = {
    "morning": "오전",
    "afternoon": "오후",
    "evening": "저녁",
}
