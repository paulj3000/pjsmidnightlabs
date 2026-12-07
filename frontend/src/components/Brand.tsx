import { Link } from 'react-router';

export function Brand({ to = '/' }: { to?: string }) {
  return (
    <Link
      to={to}
      className="inline-flex min-w-0 items-center gap-2.5 text-ink no-underline!"
      aria-label="Pjs Midnight Labs home"
    >
      <svg className="size-[34px] flex-none" viewBox="0 0 64 64" aria-hidden="true">
        <rect width="64" height="64" rx="14" fill="#11172e" />
        <path d="M40 12a20 20 0 1 0 12 34A16 16 0 1 1 40 12z" fill="#8b9cff" />
        <circle cx="46" cy="20" r="3" fill="#5eead4" />
      </svg>
      <span className="flex min-w-0 flex-col">
        <span className="font-bold tracking-[0.01em]">Pjs Midnight Labs</span>
        <span className="truncate text-[0.72rem] text-muted max-lg:hidden">
          Agent Monitoring &amp; Development Operations
        </span>
      </span>
    </Link>
  );
}
