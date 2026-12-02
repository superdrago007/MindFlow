import { Link } from "react-router-dom";
import AuthLayout from "../components/AuthLayout";

export default function PasswordResetUnavailablePage() {
  return (
    <AuthLayout
      mode="login"
      title="Password reset unavailable"
      subtitle="Password reset by email is temporarily unavailable. Please return to sign in."
      footer={
        <Link className="font-semibold text-[var(--accent)] hover:text-[var(--accent-strong)]" to="/login">
          Back to sign in
        </Link>
      }
    >
      <p className="text-sm text-[var(--text-secondary)]">
        If you need help accessing your account, contact the MindFlow administrator.
      </p>
    </AuthLayout>
  );
}
