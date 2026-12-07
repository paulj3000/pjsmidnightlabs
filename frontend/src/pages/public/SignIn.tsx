import { useState, type FormEvent } from 'react';
import { Link, Navigate, useNavigate, useSearchParams } from 'react-router';
import { safeNext } from '../../auth/redirect';
import { useAuth } from '../../auth/useAuth';
import { authErrorMessage } from '../../auth/types';
import { AuthCard, Field } from '../../components/Form';
import { Notice } from '../../components/States';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';

export default function SignIn() {
  useDocumentTitle('Sign in');
  const { signIn, user } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [email, setEmail] = useState(params.get('email') ?? '');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const next = safeNext(params.get('next'));

  if (user) return <Navigate to={next} replace />;

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const normalized = email.trim().toLowerCase();
      const result = await signIn(normalized, password);
      if (result.status === 'confirmSignUp') {
        navigate(`/confirm?unconfirmed=1&email=${encodeURIComponent(normalized)}`);
        return;
      }
      navigate(next, { replace: true });
    } catch (err) {
      setError(authErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthCard title="Sign in" subtitle="Welcome back to Pjs Midnight Labs.">
      {params.get('confirmed') && (
        <Notice kind="success">Your account is confirmed. Sign in to continue.</Notice>
      )}
      {params.get('reset') && (
        <Notice kind="success">Your password has been reset. Sign in with your new password.</Notice>
      )}
      {params.get('expired') && <Notice kind="warning">Your session has ended. Please sign in again.</Notice>}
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
          label="Password"
          type="password"
          required
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="current-password"
        />
        <button className="btn btn-primary w-full" type="submit" disabled={busy || !email || !password}>
          {busy ? 'Signing in…' : 'Sign in'}
        </button>
      </form>
      <p className="mt-4 text-center text-[0.9rem]">
        <Link to="/forgot-password">Forgot password?</Link> · <Link to="/signup">Create an account</Link>
      </p>
    </AuthCard>
  );
}
