/**
 * Shared pieces of the AI pages (v0.6): section navigation, "AI API not configured" / "AI is off" states and the
 * labels the spec requires (Simulated, Estimated, operating mode, and what kind of operation an item is). Every
 * AI- or user-supplied string is rendered as a React text node (plain text): no HTML or Markdown is interpreted.
 */
import type { ReactNode } from 'react';
import { Link, NavLink } from 'react-router';
import { Notice } from '../States';
import { useApi } from '../../services/ApiContext';
import type { AiApi } from '../../services/aiApi';
import type { AiMode, AiOperation, Impact, RecommendationStatus } from '../../types/aiCenter';

const AI_LINKS = [
  { to: '/ai', label: 'Command Center', end: true },
  { to: '/ai/recommendations', label: 'Recommendations', end: false },
  { to: '/ai/pm', label: 'Project Manager', end: false },
  { to: '/ai/qa', label: 'QA Manager', end: false },
  { to: '/ai/review', label: 'Code review', end: false },
  { to: '/ai/usage', label: 'Usage', end: true },
  { to: '/ai/settings', label: 'Settings', end: false },
];

/** Section navigation shared by the AI pages. */
export function AiNav() {
  return (
    <nav aria-label="AI sections" className="mb-4 overflow-x-auto border-b border-line">
      <ul className="m-0 flex list-none gap-1 p-0">
        {AI_LINKS.map((l) => (
          <li key={l.to}>
            <NavLink
              end={l.end}
              to={l.to}
              className={({ isActive }) =>
                `block border-b-2 px-3 py-2 whitespace-nowrap no-underline! ${
                  isActive ? 'border-accent text-ink' : 'border-transparent text-muted hover:text-ink'
                }`
              }
            >
              {l.label}
            </NavLink>
          </li>
        ))}
      </ul>
    </nav>
  );
}

/** The configured AI client, or null when this deployment publishes no AI API URL. */
// eslint-disable-next-line react-refresh/only-export-components
export function useAiApi(): AiApi | null {
  const api = useApi();
  return api.ai?.configured ? api.ai : null;
}

export function AiNotConfigured() {
  return (
    <Notice kind="info">
      <strong>AI API not configured.</strong> This site has no AI API URL, so AI features are unavailable. AI
      is optional: everything else works without it.
    </Notice>
  );
}

/** Renders children only when the AI API is configured; otherwise the "not configured" state. */
export function RequireAi({ children }: { children: (ai: AiApi) => ReactNode }) {
  const ai = useAiApi();
  return ai ? <>{children(ai)}</> : <AiNotConfigured />;
}

export function SimulatedBadge({ simulated }: { simulated: boolean | null | undefined }) {
  if (!simulated) return null;
  return (
    <span
      className="badge badge-warn"
      title="Produced by the simulated provider for development and tests; not by a real model."
    >
      Simulated
    </span>
  );
}

export function EstimatedBadge() {
  return (
    <span
      className="badge badge-neutral"
      title="Calculated from token counts and the configured price table; providers do not report money per request."
    >
      Estimated
    </span>
  );
}

const MODE_LABEL: Record<AiMode, string> = {
  advisory: 'Advisory',
  assisted: 'Assisted',
  policy: 'Policy',
};

const MODE_HINT: Record<AiMode, string> = {
  advisory: 'AI only analyses and recommends; nothing can be applied.',
  assisted: 'Authorized users can approve and apply recommendations one by one.',
  policy:
    'Low-impact recommendations matching your policies are applied automatically; everything else is manual.',
};

export function ModeBadge({ mode }: { mode: AiMode | null | undefined }) {
  if (!mode) return null;
  return (
    <span className="badge badge-info" title={MODE_HINT[mode]} data-testid="ai-mode">
      Mode: {MODE_LABEL[mode] ?? mode}
    </span>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function modeHint(mode: AiMode): string {
  return MODE_HINT[mode];
}

const OPERATION_LABEL: Record<string, string> = {
  read_only_analysis: 'Read-only analysis',
  draft_recommendation: 'Draft recommendation',
  awaiting_approval: 'Awaiting approval',
  authorized_platform_change: 'Authorized platform change',
  authorized_execution_job: 'Authorized execution job',
};

/** What an item is (spec section 49). Never implies that a recommended action was executed when it was not. */
export function OperationBadge({ operation }: { operation: AiOperation | null | undefined }) {
  if (!operation || operation === 'none') return null;
  const label = OPERATION_LABEL[operation] ?? labelOf(operation);
  const tone = operation.startsWith('authorized')
    ? 'good'
    : operation === 'awaiting_approval'
      ? 'warn'
      : 'neutral';
  return <span className={`badge badge-${tone}`}>{label}</span>;
}

const STATUS_TONE: Record<RecommendationStatus, string> = {
  draft: 'neutral',
  proposed: 'info',
  awaiting_approval: 'warn',
  approved: 'info',
  rejected: 'neutral',
  executing: 'info',
  executed: 'good',
  failed: 'bad',
  expired: 'neutral',
  superseded: 'neutral',
};

// eslint-disable-next-line react-refresh/only-export-components
export function labelOf(value: string): string {
  const s = value.replace(/_/g, ' ');
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export function RecStatusBadge({ status }: { status: RecommendationStatus }) {
  return <span className={`badge badge-${STATUS_TONE[status] ?? 'neutral'}`}>{labelOf(status)}</span>;
}

export function ImpactBadge({ impact }: { impact: Impact }) {
  const tone = impact === 'low' ? 'neutral' : impact === 'medium' ? 'info' : 'bad';
  return <span className={`badge badge-${tone}`}>{labelOf(impact)} impact</span>;
}

/** Shown on AI pages when AI is off for the platform or the account. */
export function AiOffNotice({ platform, account }: { platform: boolean; account: boolean }) {
  if (platform && account) return null;
  return (
    <Notice kind="warning">
      {!platform ? (
        <>
          AI is turned off for this platform (the operator has not enabled it). Nothing is sent to any AI
          provider.
        </>
      ) : (
        <>
          AI is off for your account. Turn it on in <Link to="/ai/settings">AI settings</Link>.
        </>
      )}
    </Notice>
  );
}

/** Plain-text block for AI or user text: whitespace preserved, nothing interpreted. */
export function PlainText({
  children,
  className = '',
}: {
  children: string | null | undefined;
  className?: string;
}) {
  if (!children) return null;
  return <p className={`m-0 whitespace-pre-wrap wrap-anywhere ${className}`}>{children}</p>;
}
