import { ReactNode } from "react";

type EmptyStateProps = {
  title: string;
  description: string;
  action?: ReactNode;
};

// 카드 박스·장식 점선 없이, 왼쪽 정렬된 제목 + 한 줄 설명(+ 버튼)만
// 보여준다 - 박스 안에 들어갈 때(부모가 .card를 두는 경우)와 섹션
// 전체를 차지할 때 모두 자연스럽도록 여백은 토큰으로만 준다.
export function EmptyState({ title, description, action }: EmptyStateProps) {
  return (
    <div className="empty-state">
      <h3 className="empty-state-title">{title}</h3>
      <p className="empty-state-description">{description}</p>
      {action ? <div className="empty-state-action">{action}</div> : null}
    </div>
  );
}
