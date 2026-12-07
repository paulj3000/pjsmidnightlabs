import { Link } from 'react-router';

export function Brand({ to = '/' }: { to?: string }) {
  return (
    <Link to={to} className="brand" aria-label="Pjs Midnight Labs home">
      <svg className="brand-mark" viewBox="0 0 64 64" aria-hidden="true">
        <rect width="64" height="64" rx="14" fill="#11172e" />
        <path d="M40 12a20 20 0 1 0 12 34A16 16 0 1 1 40 12z" fill="#8b9cff" />
        <circle cx="46" cy="20" r="3" fill="#5eead4" />
      </svg>
      <span className="brand-text">
        <span className="brand-name">Pjs Midnight Labs</span>
        <span className="brand-subtitle">Agent Monitoring &amp; Development Operations</span>
      </span>
    </Link>
  );
}
