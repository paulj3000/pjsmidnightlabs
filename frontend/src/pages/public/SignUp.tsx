import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router';
import { useAuth } from '../../auth/useAuth';
import { authErrorMessage } from '../../auth/types';
import { AuthCard, Field } from '../../components/Form';
import { PASSWORD_HINT, passwordProblem } from '../../utils/password';
import { Notice } from '../../components/States';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';

export default function SignUp() {
  useDocumentTitle('Sign up');
  const { service } = useAuth();
  const navigate = useNavigate();
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    const problem = passwordProblem(password);
    if (problem) return setError(problem);
    if (password !== confirm) return setError('Passwords do not match.');
    setBusy(true);
    try {
      const normalized = email.trim().toLowerCase();
      const result = await service.signUp(normalized, password, name.trim() || undefined);
      navigate(result.needsConfirmation ? `/confirm?email=${encodeURIComponent(normalized)}` : '/signin');
    } catch (err) {
      setError(authErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthCard
      title="Create your account"
      subtitle="Your private Pjs Midnight Labs account is created after you verify your email."
    >
      {error && <Notice kind="error">{error}</Notice>}
      <form onSubmit={onSubmit} noValidate>
        <Field
          label="Name (optional)"
          value={name}
          onChange={(e) => setName(e.target.value)}
          autoComplete="name"
          maxLength={100}
        />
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
          autoComplete="new-password"
          hint={PASSWORD_HINT}
        />
        <Field
          label="Confirm password"
          type="password"
          required
          value={confirm}
          onChange={(e) => setConfirm(e.target.value)}
          autoComplete="new-password"
        />
        <button className="btn btn-primary w-full" type="submit" disabled={busy || !email || !password}>
          {busy ? 'Creating account…' : 'Sign up'}
        </button>
      </form>
      <p className="mt-4 text-center text-[0.9rem]">
        Already have an account? <Link to="/signin">Sign in</Link>
      </p>
    </AuthCard>
  );
}
