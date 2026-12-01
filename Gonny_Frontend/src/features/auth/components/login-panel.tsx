import { useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../../../app/providers/auth-provider";
import { Button } from "../../../shared/components/ui/button";
import { SocialLoginButton } from "./social-login-button";
import "./login-panel.css";

export function LoginPanel() {
  const navigate = useNavigate();
  const location = useLocation();
  const { signInDemo } = useAuth();
  const returnTo = (location.state as { from?: string } | null)?.from ?? "/";

  const handleLogin = () => {
    signInDemo();
    navigate(returnTo, { replace: true });
  };

  return (
    <div className="auth-hero">
      <Button className="auth-back-button" onClick={() => navigate(-1)} variant="ghost">
        ← 이전 화면으로
      </Button>
      <div className="auth-copy">
        <h1 className="auth-title">로그인하고 여행을 이어서 준비해요</h1>
        <p className="auth-description">저장한 일정과 여행 기록을 어느 기기에서든 다시 볼 수 있어요.</p>
      </div>

      <div className="card stack">
        <h2 className="section-title" style={{ fontSize: "1.6rem", margin: 0 }}>
          소셜 로그인으로 계속하기
        </h2>
        <p className="section-subtitle" style={{ marginBottom: 8 }}>
          처음이면 자동으로 가입돼요.
        </p>
        <SocialLoginButton provider="kakao" onClick={handleLogin} />
        <SocialLoginButton provider="google" onClick={handleLogin} />
      </div>
    </div>
  );
}
