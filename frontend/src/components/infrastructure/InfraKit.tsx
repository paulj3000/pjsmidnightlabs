/**
 * Building blocks shared by the Infrastructure (hosts, enrollment, execution settings) and the agent /
 * execution profile pages. Every value from hosts or users is rendered as plain text.
 */
import type { ReactNode } from 'react';
import { NavLink } from 'react-router';
import type { HostStatus, JobStatus } from '../../types/orchestrator';
import {
  badgeClass,
  hostStatusLabel,
  hostStatusTone,
  jobStatusLabel,
  jobStatusTone,
  utilizationTone,
} from '../../utils/orchestratorLabels';
import { Notice } from '../States';

export function HostStatusBadge({ status }: { status: HostStatus | string | null | undefined }) {
  return (
    <span className={badgeClass(hostStatusTone(status))} title="Host status (computed from heartbeats)">
      {hostStatusLabel(status ?? 'unknown')}
    </span>
  );
}

export function JobStatusBadge({ status }: { status: JobStatus | string | null | undefined }) {
  return <span className={badgeClass(jobStatusTone(status))}>{jobStatusLabel(status)}</span>;
}

export function YesNo({
  value,
  yes = 'Yes',
  no = 'No',
}: {
  value: boolean | null | undefined;
  yes?: string;
  no?: string;
}) {
  if (value == null) return <span className="text-muted">Unknown</span>;
  return <span className={badgeClass(value ? 'good' : 'neutral')}>{value ? yes : no}</span>;
}

const BAR_TONE: Record<string, string> = {
  good: 'bg-good',
  warn: 'bg-warn',
  bad: 'bg-bad',
  neutral: 'bg-muted',
  info: 'bg-accent',
};

/** Horizontal utilisation bar with its value as text; `null`/`undefined` renders "No data". */
export function UtilizationBar({
  label,
  percent,
  warnAt,
}: {
  label: string;
  percent: number | null | undefined;
  warnAt?: number;
}) {
  if (percent == null || Number.isNaN(percent)) {
    return (
      <div className="flex items-center gap-2 text-[0.85rem]" data-testid="utilization">
        <span className="w-16 flex-none text-muted">{label}</span>
        <span className="text-muted">No data</span>
      </div>
    );
  }
  const value = Math.max(0, Math.min(100, Math.round(percent)));
  const tone = utilizationTone(value, warnAt);
  return (
    <div className="flex items-center gap-2 text-[0.85rem]" data-testid="utilization">
      <span className="w-16 flex-none text-muted">{label}</span>
      <div
        className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-line"
        role="progressbar"
        aria-label={`${label} utilization`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={value}
        aria-valuetext={`${value}%`}
      >
        <div className={`h-full ${BAR_TONE[tone]}`} style={{ width: `${value}%` }} />
      </div>
      <span className="w-12 flex-none text-right tabular-nums">{value}%</span>
    </div>
  );
}

/** Minimal inline SVG sparkline (no chart library). Values are 0–100; nulls are skipped. */
export function Sparkline({ label, values }: { label: string; values: Array<number | null | undefined> }) {
  const points = values
    .map((v, i) =>
      v == null ? null : { x: values.length <= 1 ? 50 : (i / (values.length - 1)) * 100, y: v },
    )
    .filter((p): p is { x: number; y: number } => p !== null);
  const known = points.map((p) => p.y);
  const summary =
    known.length === 0
      ? `${label}: no data`
      : `${label}: ${known.length} samples, latest ${Math.round(known[known.length - 1])}%, min ${Math.round(
          Math.min(...known),
        )}%, max ${Math.round(Math.max(...known))}%`;
  return (
    <figure className="m-0 flex min-w-0 flex-col gap-1">
      <figcaption className="text-[0.8rem] text-muted">{label}</figcaption>
      <svg
        role="img"
        aria-label={summary}
        viewBox="0 0 100 40"
        preserveAspectRatio="none"
        className="h-10 w-full rounded-control border border-line"
      >
        {points.length > 1 && (
          <polyline
            fill="none"
            stroke="currentColor"
            strokeWidth="1.5"
            vectorEffect="non-scaling-stroke"
            className="text-accent"
            points={points
              .map(
                (p) =>
                  `${p.x.toFixed(2)},${(40 - (Math.min(100, Math.max(0, p.y)) / 100) * 38 - 1).toFixed(2)}`,
              )
              .join(' ')}
          />
        )}
        {points.length === 1 && (
          <circle
            cx={points[0].x}
            cy={40 - (points[0].y / 100) * 38 - 1}
            r="1.5"
            className="fill-current text-accent"
          />
        )}
      </svg>
    </figure>
  );
}

function SectionNav({
  label,
  items,
}: {
  label: string;
  items: Array<{ to: string; label: string; end?: boolean }>;
}) {
  return (
    <nav aria-label={label} className="mb-5 overflow-x-auto border-b border-line">
      <ul className="m-0 flex list-none gap-1 p-0">
        {items.map((s) => (
          <li key={s.to}>
            <NavLink
              end={s.end}
              to={s.to}
              className={({ isActive }) =>
                `block border-b-2 px-3 py-2 whitespace-nowrap no-underline! ${
                  isActive ? 'border-accent text-ink' : 'border-transparent text-muted hover:text-ink'
                }`
              }
            >
              {s.label}
            </NavLink>
          </li>
        ))}
      </ul>
    </nav>
  );
}

export function InfraNav() {
  return (
    <SectionNav
      label="Infrastructure sections"
      items={[
        { to: '/infrastructure', label: 'Overview', end: true },
        { to: '/infrastructure/enroll', label: 'Enroll host' },
        { to: '/infrastructure/settings', label: 'Execution settings' },
        { to: '/infrastructure/budgets', label: 'Budgets' },
        { to: '/readiness', label: 'Readiness' },
        { to: '/agents/profiles', label: 'Agent profiles' },
        { to: '/agents/execution-profiles', label: 'Execution profiles' },
      ]}
    />
  );
}

export function AgentsNav() {
  return (
    <SectionNav
      label="Agent sections"
      items={[
        { to: '/agents', label: 'Reporting agents', end: true },
        { to: '/agents/profiles', label: 'Agent profiles' },
        { to: '/agents/execution-profiles', label: 'Execution profiles' },
      ]}
    />
  );
}

/** Banners shown wherever remote execution state matters: disabled (default) and emergency stop. */
export function ExecutionStateBanner({
  remoteExecutionEnabled,
  emergencyStop,
  emergencyStopReason,
  settingsLink = true,
}: {
  remoteExecutionEnabled: boolean;
  emergencyStop: boolean;
  emergencyStopReason?: string | null;
  settingsLink?: boolean;
}) {
  const link = settingsLink ? (
    <>
      {' '}
      <NavLink to="/infrastructure/settings">Execution settings</NavLink>
    </>
  ) : null;
  return (
    <>
      {emergencyStop && (
        <div data-testid="emergency-stop-banner">
          <Notice kind="error">
            <strong>Emergency stop is active.</strong> No job will be claimed or started, cancellation has
            been requested for running jobs and queued jobs are held.
            {emergencyStopReason ? (
              <>
                {' '}
                Reason: <span className="wrap-anywhere">{emergencyStopReason}</span>
              </>
            ) : null}
            {link}
          </Notice>
        </div>
      )}
      {!remoteExecutionEnabled && (
        <div data-testid="remote-disabled-banner">
          <Notice kind="warning">
            <strong>Remote execution is disabled.</strong> Hosts can register and report heartbeats, but no
            development job will run until remote execution is explicitly enabled for the account, the project
            and the host.
            {link}
          </Notice>
        </div>
      )}
    </>
  );
}

/** Definition list row helper for detail panels. */
export function Facts({ items }: { items: Array<[string, ReactNode]> }) {
  return (
    <dl className="m-0 grid grid-cols-1 gap-x-4 gap-y-2 sm:grid-cols-[minmax(0,12rem)_minmax(0,1fr)]">
      {items.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-[0.85rem] text-muted">{k}</dt>
          <dd className="m-0 min-w-0 wrap-anywhere">{v ?? <span className="text-muted">—</span>}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Formats a megabyte count as MB/GB text. */
// eslint-disable-next-line react-refresh/only-export-components
export function formatMb(mb: number | null | undefined): string {
  if (mb == null) return '—';
  if (mb >= 1024) return `${(mb / 1024).toFixed(mb >= 10240 ? 0 : 1)} GB`;
  return `${mb} MB`;
}
