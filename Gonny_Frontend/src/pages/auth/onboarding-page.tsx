import { AuthLayout } from "../../app/layouts/auth-layout";
import { useNavigate } from "react-router-dom";
import { Button } from "../../shared/components/ui/button";
import { useDocumentTitle } from "../../shared/hooks/use-document-title";

export function OnboardingPage() {
  useDocumentTitle("온보딩");
  const navigate = useNavigate();

  return (
    <AuthLayout>
      <div className="stack">
        <Button className="auth-back-button" onClick={() => navigate(-1)} variant="ghost">
          ← 이전 화면으로
        </Button>
        <h1 className="section-title">기본 여행 취향 설정</h1>
        <label className="field">
          <span>닉네임</span>
          <input defaultValue="고니" />
        </label>
        <label className="field">
          <span>기본 동행자</span>
          <select className="select" defaultValue="커플">
            <option>혼자</option>
            <option>커플</option>
            <option>친구</option>
            <option>가족</option>
          </select>
        </label>
        <Button>저장하고 시작하기</Button>
      </div>
    </AuthLayout>
  );
}
