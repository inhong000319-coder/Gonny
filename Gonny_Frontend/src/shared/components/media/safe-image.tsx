import { useState } from "react";

type SafeImageProps = {
  src: string;
  alt: string;
  className?: string;
  // 이미지 로드가 실패하면 자기 자신을 숨기는 것과 별개로, 부모가 그
  // 이미지를 감싸던 레이아웃(2단 구성 등)까지 접어야 할 때 쓴다.
  onError?: () => void;
};

// 깨진 이미지 아이콘이 보이지 않게, 로드 실패 시 아예 렌더링하지 않는다.
// loading="lazy"·decoding="async"는 모든 사용처에서 공통으로 강제한다.
export function SafeImage({ src, alt, className, onError }: SafeImageProps) {
  const [hidden, setHidden] = useState(false);
  if (hidden) {
    return null;
  }
  return (
    <img
      alt={alt}
      className={className}
      decoding="async"
      loading="lazy"
      onError={() => {
        setHidden(true);
        onError?.();
      }}
      src={src}
    />
  );
}
