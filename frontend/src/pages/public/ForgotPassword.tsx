import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router';
import { useAuth } from '../../auth/useAuth';
import { authErrorMessage } from '../../auth/types';
import { AuthCard, Field } from '../../components/Form';
import { Notice } from '../../components/States';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';

export default function ForgotPassword() {
  useDocumentTitle('Forgot password');
  const { service } = useAuth();
  const navigate = useNavigate();
  const [email, setEmail] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    const normalized = email.trim().toLowerCase();
    try {
      await service.forgotPassword(normalized);
      navigate(`/reset-password?email=${encodeURIComponent(normalized)}`);
    } catch (err) {
      setError(authErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthCard title="Forgot your password?" subtitle="We'll email you a code to reset it.">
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
        <button className="btn btn-primary w-full" type="submit" disabled={busy || !email}>
          {busy ? 'Sending…' : 'Send reset code'}
        </button>
      </form>
      <p className="mt-4 text-center text-[0.9rem]">
        <Link to="/signin">Back to sign in</Link>
      </p>
    </AuthCard>
  );
}
