/**
 * Shared building blocks for the v0.2 platform pages: status badges, safe external links, warnings,
 * tabs and stat tiles. Every value is rendered as text; nothing submitted by agents or GitHub is ever
 * interpreted as HTML.
 */
import type { ReactNode } from 'react';
import { Link, NavLink } from 'react-router';
import type {
  AgentStatus,
  ChecksState,
  Connectivity,
  MergeState,
  ProjectStatus,
  ReviewState,
  Severity,
  Warning,
} from '../types/platform';
import { PROJECT_STATUS_LABELS } from '../types/platform';
import { labelize } from '../utils/format';

type Tone = 'good' | 'info' | 'warn' | 'bad' | 'neutral';

function Badge({ tone, children, title }: { tone: Tone; children: ReactNode; title?: string }) {
  return (
    <span className={`badge badge-${tone}`} title={title}>
      {children}
    </span>
  );
}

const AGENT_TONES: Record<AgentStatus, Tone> = {
  unknown: 'neutral',
  online: 'good',
  offline: 'bad',
  idle: 'neutral',
  assigned: 'info',
  working: 'info',
  testing: 'info',
  reviewing: 'info',
  blocked: 'warn',
  completed: 'good',
  failed: 'bad',
};

/** Effective agent status: what the agent reported, unless it has stopped reporting (then offline). */
export function AgentStatusBadge({
  status,
  title,
}: {
  status: AgentStatus | null | undefined;
  title?: string;
}) {
  const value = status ?? 'unknown';
  return (
    <Badge tone={AGENT_TONES[value] ?? 'neutral'} title={title ?? 'Agent status'}>
      {labelize(value)}
    </Badge>
  );
}

const CONNECTIVITY: Record<Connectivity, { tone: Tone; label: string; title: string }> = {
  online: { tone: 'good', label: 'Online', title: 'Reported or sent a heartbeat recently' },
  late: {
    tone: 'warn',
    label: 'Late',
    title: 'No report or heartbeat for longer than the warning threshold',
  },
  offline: {
    tone: 'bad',
    label: 'Offline',
    title: 'No report or heartbeat for longer than the offline threshold',
  },
  unknown: { tone: 'neutral', label: 'Unknown', title: 'No report or heartbeat has been received' },
};

/** Observed connectivity, derived only from when reports/heartbeats arrived. */
export function ConnectivityBadge({ connectivity }: { connectivity: Connectivity | null | undefined }) {
  const c = CONNECTIVITY[connectivity ?? 'unknown'];
  return (
    <span className={`badge badge-outline-${c.tone === 'good' ? 'good' : 'muted'}`} title={c.title}>
      <span aria-hidden="true" className={`dot dot-${c.tone}`} /> {c.label}
    </span>
  );
}

const PROJECT_TONES: Record<ProjectStatus, Tone> = {
  planning: 'neutral',
  active_development: 'info',
  testing: 'info',
  ready_for_release: 'good',
  production: 'good',
  on_hold: 'warn',
  archived: 'neutral',
};

export function ProjectStatusBadge({ status }: { status: ProjectStatus }) {
  return <Badge tone={PROJECT_TONES[status] ?? 'neutral'}>{PROJECT_STATUS_LABELS[status] ?? status}</Badge>;
}

const SEVERITY_TONES: Record<Severity, Tone> = {
  debug: 'neutral',
  info: 'info',
  success: 'good',
  warning: 'warn',
  error: 'bad',
};

export function SeverityBadge({ severity }: { severity: Severity }) {
  return <Badge tone={SEVERITY_TONES[severity] ?? 'neutral'}>{labelize(severity)}</Badge>;
}

export function ChecksBadge({ checks }: { checks: ChecksState | null | undefined }) {
  if (!checks || checks.state === 'unknown') {
    return (
      <Badge tone="neutral" title="No check results have been received">
        Checks unknown
      </Badge>
    );
  }
  const tone: Tone = checks.state === 'success' ? 'good' : checks.state === 'failure' ? 'bad' : 'info';
  const label =
    checks.state === 'success'
      ? `Checks passing (${checks.passed})`
      : checks.state === 'failure'
        ? `${checks.failed} of ${checks.total} checks failing`
        : `${checks.pending} checks pending`;
  return <Badge tone={tone}>{label}</Badge>;
}

const MERGE: Record<MergeState, { tone: Tone; label: string }> = {
  conflicts: { tone: 'bad', label: 'Merge conflicts' },
  clean: { tone: 'good', label: 'Mergeable' },
  blocked: { tone: 'warn', label: 'Merge blocked' },
  behind: { tone: 'warn', label: 'Behind base' },
  draft: { tone: 'neutral', label: 'Draft' },
  unknown: { tone: 'neutral', label: 'Mergeability unknown' },
};

export function MergeStateBadge({ state }: { state: MergeState | null | undefined }) {
  const m = MERGE[state ?? 'unknown'];
  return <Badge tone={m.tone}>{m.label}</Badge>;
}

export function ReviewBadge({ review }: { review: ReviewState | null | undefined }) {
  if (!review || review.decision === 'unknown') return <Badge tone="neutral">Review unknown</Badge>;
  if (review.decision === 'approved') return <Badge tone="good">Approved ({review.approvals})</Badge>;
  if (review.decision === 'changes_requested') return <Badge tone="warn">Changes requested</Badge>;
  return <Badge tone="info">Awaiting review</Badge>;
}

export function ConclusionBadge({
  status,
  conclusion,
}: {
  status: string | null;
  conclusion: string | null;
}) {
  if (status && status !== 'completed') return <Badge tone="info">{labelize(status)}</Badge>;
  if (!conclusion) return <Badge tone="neutral">Unknown</Badge>;
  const tone: Tone =
    conclusion === 'success'
      ? 'good'
      : ['failure', 'timed_out', 'cancelled', 'action_required', 'startup_failure'].includes(conclusion)
        ? 'bad'
        : 'neutral';
  return <Badge tone={tone}>{labelize(conclusion)}</Badge>;
}

/** Links out only to https URLs (GitHub and the project's own sites); anything else is shown as text. */
export function ExternalLink({ href, children }: { href: string | null | undefined; children: ReactNode }) {
  if (!href || !/^https:\/\//i.test(href)) return <>{children}</>;
  return (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
      <span className="sr-only"> (opens in a new tab)</span>
      <span aria-hidden="true"> ↗</span>
    </a>
  );
}

export function ShortSha({ sha }: { sha: string | null | undefined }) {
  if (!sha) return <span className="text-muted">—</span>;
  return (
    <code title={sha} className="text-[0.82rem]">
      {sha.slice(0, 7)}
    </code>
  );
}

export function Dash() {
  return <span className="text-muted">—</span>;
}

const WARNING_ICON: Record<Severity, string> = {
  debug: '·',
  info: 'ℹ',
  success: '✓',
  warning: '⚠',
  error: '✕',
};

export function WarningList({
  warnings,
  empty = 'Nothing needs attention.',
  agentNames,
  onDismiss,
}: {
  warnings: Warning[];
  empty?: string;
  agentNames?: Record<string, string>;
  /** When given, each item gets a Dismiss button. */
  onDismiss?: (warning: Warning, index: number) => void;
}) {
  if (warnings.length === 0) return <p className="text-muted">{empty}</p>;
  return (
    <ul className="m-0 flex list-none flex-col gap-2 p-0" aria-label="Warnings">
      {warnings.map((w, i) => (
        <li
          key={`${w.code}-${w.agent_id ?? ''}-${w.repo_id ?? ''}-${w.pr_number ?? ''}-${w.branch ?? ''}-${i}`}
          data-testid="warning"
          data-code={w.code}
          className={`flex items-start gap-2 rounded-control border border-line px-3 py-2 warning-${w.severity}`}
        >
          <span aria-hidden="true" className="w-4 text-center">
            {WARNING_ICON[w.severity]}
          </span>
          <div className="min-w-0 flex-1">
            <span className="wrap-anywhere">{w.message}</span>
            <div className="flex flex-wrap gap-x-3 text-[0.8rem] text-muted">
              <span>{labelize(w.code)}</span>
              {w.agent_id && (
                <Link to={`/agents/${encodeURIComponent(w.agent_id)}`}>
                  {agentNames?.[w.agent_id] ?? 'View agent'}
                </Link>
              )}
              {w.url && <ExternalLink href={w.url}>Open on GitHub</ExternalLink>}
            </div>
          </div>
          {onDismiss && (
            <button
              type="button"
              className="btn btn-sm flex-none"
              aria-label={`Dismiss: ${w.message}`}
              onClick={() => onDismiss(w, i)}
            >
              Dismiss
            </button>
          )}
        </li>
      ))}
    </ul>
  );
}

export interface TabDef {
  id: string;
  label: string;
  count?: number;
}

/** Tabs backed by URLs (`base` + `/` + id; the first tab is `base` itself), so every tab is linkable. */
export function Tabs({ base, tabs, label }: { base: string; tabs: TabDef[]; label: string }) {
  return (
    <nav aria-label={label} className="mb-4 overflow-x-auto border-b border-line">
      <ul className="m-0 flex list-none gap-1 p-0">
        {tabs.map((t, i) => (
          <li key={t.id}>
            <NavLink
              end
              to={i === 0 ? base : `${base}/${t.id}`}
              className={({ isActive }) =>
                `block border-b-2 px-3 py-2 whitespace-nowrap no-underline! ${
                  isActive ? 'border-accent text-ink' : 'border-transparent text-muted hover:text-ink'
                }`
              }
            >
              {t.label}
              {t.count !== undefined && <span className="ml-1 text-[0.8rem] text-muted">({t.count})</span>}
            </NavLink>
          </li>
        ))}
      </ul>
    </nav>
  );
}

export function StatTile({
  label,
  value,
  hint,
  to,
  tone,
}: {
  label: string;
  value: ReactNode;
  hint?: string;
  to?: string;
  tone?: 'bad' | 'warn';
}) {
  const body = (
    <>
      <span className="text-[0.8rem] text-muted">{label}</span>
      <span
        className={`text-[1.6rem] font-bold tabular-nums ${tone === 'bad' ? 'text-bad' : tone === 'warn' ? 'text-warn' : ''}`}
      >
        {value}
      </span>
      {hint && <span className="text-xs text-muted">{hint}</span>}
    </>
  );
  const cls = 'flex flex-col gap-1 rounded-card border border-line bg-card p-4 text-ink';
  return to ? (
    <Link to={to} data-testid="stat" className={`${cls} no-underline! hover:border-accent`}>
      {body}
    </Link>
  ) : (
    <div data-testid="stat" className={cls}>
      {body}
    </div>
  );
}

export function PageHeader({
  title,
  description,
  actions,
  breadcrumb,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  breadcrumb?: ReactNode;
}) {
  return (
    <>
      {breadcrumb && (
        <nav className="mb-2 text-[0.85rem] text-muted" aria-label="Breadcrumb">
          {breadcrumb}
        </nav>
      )}
      <div className="mb-5 flex flex-col items-start justify-between gap-4 sm:flex-row sm:flex-wrap">
        <div className="min-w-0">
          <h1 className="wrap-anywhere">{title}</h1>
          {description && <p className="text-muted">{description}</p>}
        </div>
        {actions}
      </div>
    </>
  );
}

export const FILTER_ROW =
  'filters flex flex-col items-stretch gap-2.5 sm:flex-row sm:flex-wrap sm:items-center *:max-sm:w-full [&_input[type=search]]:min-w-0 sm:[&_input[type=search]]:min-w-[220px] sm:[&_input[type=search]]:flex-[1_1_220px] mb-4';
