/**
 * Shared building blocks of the AI Project Manager pages (v0.6, PML02). AI output is untrusted data: every string
 * is rendered as a React text node (never HTML or Markdown, links are not made clickable). Simulated runs always
 * show the "Simulated" label and every cost is labelled as an estimate.
 */
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { EmptyState, ErrorState, Loading, Notice } from '../../../../components/States';
import { useApi } from '../../../../services/ApiContext';
import type { AiPmApi } from '../../../../services/aiPmApi';
import { errorMessage } from '../../../../services/apiClient';
import type { AiStatus } from '../../../../types/ai';
import type { AiRun, Finding } from '../../../../types/aiPm';
import { formatDateTime, labelize, relativeTime } from '../../../../utils/format';
import { useLoader } from '../../qa/pageKit';

export const POLL_MS = 2000;
const TERMINAL = new Set(['succeeded', 'failed']);

/** The PM API, or null when this site has no AI API. */
// eslint-disable-next-line react-refresh/only-export-components
export function usePmApi(): AiPmApi | null {
  const api = useApi();
  return api.ai?.configured ? api.ai.pm : null;
}

export interface AiGateState {
  /** False when the site has no AI API URL. */
  configured: boolean;
  status: AiStatus | undefined;
  /** True when AI runs can be requested (platform and account enabled). */
  canRun: boolean;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAiGate(): AiGateState {
  const api = useApi();
  const configured = Boolean(api.ai?.configured);
  const state = useLoader(
    (signal) => (api.ai && configured ? api.ai.getAiStatus(signal) : Promise.resolve(undefined)),
    `ai-status:${configured}`,
  );
  const status = state.data;
  const canRun = configured && Boolean(status?.ai_enabled) && status?.account_enabled !== false;
  return { configured, status, canRun };
}

/** Not-configured and disabled states shown above every PM page. */
export function AiGateNotice({ gate }: { gate: AiGateState }) {
  if (!gate.configured) return null;
  if (!gate.status) return null;
  if (!gate.status.ai_enabled) {
    return (
      <Notice kind="warning">
        AI is disabled for this platform. Saved analyses stay readable; new analyses cannot be requested.
      </Notice>
    );
  }
  if (gate.status.account_enabled === false) {
    return (
      <Notice kind="warning">
        AI is disabled for your account. An owner can enable it in AI settings. Nothing is sent to an AI
        provider until then.
      </Notice>
    );
  }
  return gate.status.simulated_only ? (
    <Notice kind="info">
      Only the Simulated provider is configured: results are generated for testing and are labelled
      “Simulated”.
    </Notice>
  ) : null;
}

export function NotConfigured() {
  return (
    <EmptyState title="AI is not configured for this site">
      This deployment publishes no AI API URL. The AI Project Manager needs the AI API (see the AI
      documentation).
    </EmptyState>
  );
}

/** Plain text with preserved line breaks. Never interprets markup. */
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

export function TextList({ items, empty }: { items: string[] | undefined; empty?: string }) {
  if (!items?.length) return empty ? <p className="text-muted">{empty}</p> : null;
  return (
    <ul className="m-0 flex list-disc flex-col gap-1 pl-5">
      {items.map((t, i) => (
        <li key={i} className="wrap-anywhere whitespace-pre-wrap">
          {t}
        </li>
      ))}
    </ul>
  );
}

/** Evidence references as plain code text (they are record ids, not links). */
export function Evidence({ refs }: { refs: string[] | undefined }) {
  if (!refs?.length) return null;
  return (
    <div className="mt-1 flex flex-wrap gap-1 text-[0.75rem] text-muted" data-testid="evidence">
      <span>Evidence:</span>
      {refs.map((r) => (
        <code key={r} className="wrap-anywhere">
          {r}
        </code>
      ))}
    </div>
  );
}

const SEVERITY_CLASS: Record<string, string> = {
  critical: 'text-bad',
  high: 'text-bad',
  medium: 'text-warn',
  low: 'text-muted',
  info: 'text-muted',
};

export function SeverityText({ value }: { value: string }) {
  return (
    <span className={`text-[0.8rem] font-semibold ${SEVERITY_CLASS[value] ?? ''}`} data-testid="severity">
      {labelize(value)}
    </span>
  );
}

export function FindingList({ title, items }: { title: string; items: Finding[] | undefined }) {
  if (!items?.length) return null;
  return (
    <section aria-label={title} className="flex flex-col gap-2">
      <h3 className="m-0 text-base">{title}</h3>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {items.map((f, i) => (
          <li key={i} className="rounded-control border border-line p-2" data-testid="finding">
            <div className="flex flex-wrap items-baseline gap-2">
              <strong className="wrap-anywhere">{f.title}</strong>
              <SeverityText value={f.severity} />
            </div>
            <PlainText>{f.detail}</PlainText>
            <Evidence refs={f.evidence_refs} />
          </li>
        ))}
      </ul>
    </section>
  );
}

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="flex flex-col gap-1">
      <h3 className="m-0 text-base">{title}</h3>
      {children}
    </section>
  );
}

/** "Simulated" label, estimated cost, model and time of a run. */
export function RunMeta({ run }: { run: AiRun }) {
  const cost = run.cost;
  return (
    <div className="flex flex-wrap items-center gap-2 text-[0.8rem] text-muted" data-testid="run-meta">
      {run.simulated && (
        <span
          className="rounded-control border border-warn px-1.5 font-semibold text-warn"
          data-testid="simulated"
        >
          {run.label ?? 'Simulated'}
        </span>
      )}
      <span data-testid="run-status">{labelize(run.status)}</span>
      {run.trigger === 'scheduled' && <span>Scheduled</span>}
      {cost && (
        <span data-testid="run-cost">
          {run.simulated ? 'Simulated — no cost' : `Estimated cost $${cost.amount_usd.toFixed(4)}`}
          {cost.label && !run.simulated ? ` (${cost.label})` : ''}
        </span>
      )}
      {run.model && <span>Model {run.model}</span>}
      <span title={formatDateTime(run.created_at)}>{relativeTime(run.created_at)}</span>
    </div>
  );
}

/** Polls a run until it is finished. */
// eslint-disable-next-line react-refresh/only-export-components
export function useRun(pm: AiPmApi | null) {
  const [run, setRun] = useState<AiRun | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      if (timer.current) clearTimeout(timer.current);
    };
  }, []);

  const followRef = useRef<(current: AiRun) => void>(() => undefined);
  const follow = useCallback(
    (current: AiRun) => {
      setRun(current);
      if (!pm || TERMINAL.has(current.status)) return;
      timer.current = setTimeout(() => {
        pm.getRun(current.run_id).then(
          (next) => alive.current && followRef.current(next),
          (err: unknown) => alive.current && setError(err),
        );
      }, POLL_MS);
    },
    [pm],
  );
  useEffect(() => {
    followRef.current = follow;
  }, [follow]);

  const start = useCallback(
    async (feature: string, input: Record<string, unknown>, projectId?: string | null) => {
      if (!pm) return;
      if (timer.current) clearTimeout(timer.current);
      setBusy(true);
      setError(null);
      try {
        follow(await pm.startRun(feature, input, projectId));
      } catch (err) {
        setError(err);
      } finally {
        setBusy(false);
      }
    },
    [pm, follow],
  );

  const open = useCallback(
    async (runId: string) => {
      if (!pm) return;
      if (timer.current) clearTimeout(timer.current);
      setError(null);
      try {
        follow(await pm.getRun(runId));
      } catch (err) {
        setError(err);
      }
    },
    [pm, follow],
  );

  return { run, error, busy, start, open };
}

export function RunError({ error }: { error: unknown }) {
  if (!error) return null;
  return <Notice kind="error">{errorMessage(error)}</Notice>;
}

/** The finished (or running) run of a page: status, labels and the feature-specific rendering. */
export function RunView<O>({
  run,
  render,
}: {
  run: AiRun | null;
  render: (output: O, run: AiRun<O>) => ReactNode;
}) {
  if (!run) return null;
  return (
    <section className="card flex flex-col gap-3" aria-label="Analysis result" data-testid="run-view">
      <RunMeta run={run} />
      {(run.status === 'queued' || run.status === 'running') && (
        <Loading label="The AI analysis is running…" />
      )}
      {run.status === 'failed' && (
        <ErrorState
          title="The analysis failed"
          message={`${run.error?.message ?? 'Unknown error.'} (${run.error?.code ?? 'error'})`}
        />
      )}
      {run.status === 'succeeded' && run.output != null ? render(run.output as O, run as AiRun<O>) : null}
      {run.status === 'succeeded' && (
        <p className="m-0 text-[0.75rem] text-muted">
          AI output is advisory. Facts cite evidence you can check; nothing was changed in your projects.
        </p>
      )}
    </section>
  );
}

/** Earlier runs of one feature (summary list) with a button to open each. */
export function RunHistory({
  pm,
  feature,
  projectId,
  onOpen,
  refreshKey,
}: {
  pm: AiPmApi;
  feature: string;
  projectId?: string;
  onOpen: (runId: string) => void;
  refreshKey?: string;
}) {
  const state = useLoader(
    (signal) => pm.listRuns({ feature, project_id: projectId || undefined, limit: 10 }, signal),
    `runs:${feature}:${projectId ?? ''}:${refreshKey ?? ''}`,
  );
  const items = state.data?.data.items ?? [];
  return (
    <section className="card" aria-label="Earlier analyses">
      <h2 className="mt-0 text-base">Earlier analyses</h2>
      {state.loading && <Loading label="Loading earlier analyses…" />}
      {state.error && !state.data && <ErrorState message={errorMessage(state.error)} />}
      {state.data && items.length === 0 && <p className="text-muted">No earlier analyses.</p>}
      {items.length > 0 && (
        <ul className="m-0 flex list-none flex-col gap-1 p-0">
          {items.map((r) => (
            <li
              key={r.run_id}
              className="flex flex-wrap items-center justify-between gap-2"
              data-testid="history-run"
            >
              <RunMeta run={r} />
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => onOpen(r.run_id)}>
                Open
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export interface ProjectOption {
  project_id: string;
  name: string;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useProjects() {
  const api = useApi();
  const state = useLoader(
    (signal) => api.listProjects({ limit: 100 }, signal).then((r) => r.data.items),
    'pm-projects',
  );
  const projects: ProjectOption[] = (state.data ?? [])
    .filter((p) => p.status !== 'archived')
    .map((p) => ({ project_id: p.project_id, name: p.name }));
  return { projects, loading: state.loading, error: state.error };
}

export function ProjectSelect({
  projects,
  value,
  onChange,
  allowAll = false,
}: {
  projects: ProjectOption[];
  value: string;
  onChange: (id: string) => void;
  allowAll?: boolean;
}) {
  return (
    <label className="flex flex-col gap-1 text-[0.85rem]">
      Project
      <select aria-label="Project" value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{allowAll ? 'All projects' : 'Choose a project'}</option>
        {projects.map((p) => (
          <option key={p.project_id} value={p.project_id}>
            {p.name}
          </option>
        ))}
      </select>
    </label>
  );
}
