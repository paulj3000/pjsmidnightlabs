import { useId, type InputHTMLAttributes, type ReactNode } from 'react';

export function Field({
  label,
  hint,
  ...props
}: InputHTMLAttributes<HTMLInputElement> & { label: string; hint?: ReactNode }) {
  const id = useId();
  const hintId = hint ? `${id}-hint` : undefined;
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <input id={id} aria-describedby={hintId} {...props} />
      {hint && (
        <small id={hintId} className="text-muted">
          {hint}
        </small>
      )}
    </div>
  );
}

export function AuthCard({
  title,
  subtitle,
  children,
}: {
  title: string;
  subtitle?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section
      className="mx-auto my-8 max-w-[440px] rounded-card border border-line bg-card p-5 shadow-card sm:p-8"
      aria-labelledby="auth-title"
    >
      <h1 id="auth-title">{title}</h1>
      {subtitle && <p className="text-muted">{subtitle}</p>}
      {children}
    </section>
  );
}
