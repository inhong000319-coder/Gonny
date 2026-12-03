// 공공누리 제1유형(출처표시) 안내 문구 - 사진을 보여주는 화면(탐색
// 페이지, 푸터, 대안 장소 선택 화면의 전체 문구 자리)이 모두 이 한
// 컴포넌트를 써서 같은 내용을 가리키게 한다. 자리가 좁은 곳(대안 장소
// 선택 화면의 칩)은 짧은 "사진: 한국관광공사"를 따로 쓰되, 같은 화면
// 또는 푸터에 이 전체 문구가 보여야 한다.
type PhotoCreditProps = {
  className?: string;
};

export function PhotoCredit({ className }: PhotoCreditProps) {
  return (
    <p className={className}>
      사진은 한국관광공사가{" "}
      <a href="https://www.kogl.or.kr" rel="noopener noreferrer" target="_blank">
        공공누리 제1유형
      </a>
      으로 개방한 자료예요.{" "}
      <a href="https://korean.visitkorea.or.kr" rel="noopener noreferrer" target="_blank">
        한국관광공사
      </a>{" "}
      누리집에서 무료로 내려받을 수 있어요.
    </p>
  );
}
