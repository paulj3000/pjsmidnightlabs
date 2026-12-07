import { useState, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router';
import { useAuth } from '../../auth/useAuth';
import { authErrorMessage } from '../../auth/types';
import { AuthCard, Field } from '../../components/Form';
import { PASSWORD_HINT, passwordProblem } from '../../utils/password';
import { Notice } from '../../components/States';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';

export default function ResetPassword() {
  useDocumentTitle('Reset password');
  const { service } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [email, setEmail] = useState(params.get('email') ?? '');
  const [code, setCode] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    const problem = passwordProblem(password);
    if (problem) return setError(problem);
    setBusy(true);
    try {
      const normalized = email.trim().toLowerCase();
      await service.confirmForgotPassword(normalized, code.trim(), password);
      navigate(`/signin?reset=1&email=${encodeURIComponent(normalized)}`);
    } catch (err) {
      setError(authErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthCard
      title="Reset your password"
      subtitle="If an account exists for this email, a reset code has been sent."
    >
      {error && <Notice kind="error">{error}</Notice>}
      <form onSubmit={onSubmit} noValidate>
        <Field
          label="Email address"
          type="email"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          autoComplete="email"
        />
        <Field
          label="Reset code"
          inputMode="numeric"
          autoComplete="one-time-code"
          required
          value={code}
          onChange={(e) => setCode(e.target.value)}
        />
        <Field
          label="New password"
          type="password"
          required
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="new-password"
          hint={PASSWORD_HINT}
        />
        <button
          className="btn btn-primary w-full"
          type="submit"
          disabled={busy || !email || !code || !password}
        >
          {busy ? 'Resetting…' : 'Reset password'}
        </button>
      </form>
      <p className="mt-4 text-center text-[0.9rem]">
        <Link to="/forgot-password">Send a new code</Link> · <Link to="/signin">Back to sign in</Link>
      </p>
    </AuthCard>
  );
}
