import { useState, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router';
import { useAuth } from '../../auth/useAuth';
import { authErrorMessage } from '../../auth/types';
import { AuthCard, Field } from '../../components/Form';
import { Notice } from '../../components/States';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';

export default function ConfirmAccount() {
  useDocumentTitle('Confirm account');
  const { service } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [email, setEmail] = useState(params.get('email') ?? '');
  const [code, setCode] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(
    params.get('unconfirmed') ? 'Your account is not confirmed yet. Enter the code we emailed you.' : null,
  );
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await service.confirmSignUp(email.trim().toLowerCase(), code.trim());
      navigate(`/signin?confirmed=1&email=${encodeURIComponent(email.trim().toLowerCase())}`);
    } catch (err) {
      setError(authErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function resend() {
    setError(null);
    setInfo(null);
    try {
      await service.resendSignUpCode(email.trim().toLowerCase());
      setInfo('A new confirmation code has been sent to your email address.');
    } catch (err) {
      setError(authErrorMessage(err));
    }
  }

  return (
    <AuthCard
      title="Confirm your account"
      subtitle="Enter the 6-digit verification code sent to your email address."
    >
      {info && <Notice kind="info">{info}</Notice>}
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
          label="Confirmation code"
          inputMode="numeric"
          autoComplete="one-time-code"
          required
          value={code}
          onChange={(e) => setCode(e.target.value)}
          maxLength={10}
        />
        <button className="btn btn-primary w-full" type="submit" disabled={busy || !email || !code}>
          {busy ? 'Confirming…' : 'Confirm account'}
        </button>
      </form>
      <p className="mt-4 text-center text-[0.9rem]">
        Didn&apos;t get a code?{' '}
        <button type="button" className="link-button" onClick={() => void resend()} disabled={!email}>
          Resend code
        </button>
        {' · '}
        <Link to="/signin">Back to sign in</Link>
      </p>
    </AuthCard>
  );
}
