import { useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { ErrorState, Loading, Notice } from '../../../../components/States';
import { useDocumentTitle } from '../../../../hooks/useDocumentTitle';
import { useApi } from '../../../../services/ApiContext';
import { errorMessage } from '../../../../services/apiClient';
import type { ReadinessItem, ReadinessView } from '../../../../types/aiReview';
import { labelize } from '../../../../utils/format';
import { useLoader } from '../../qa/pageKit';
import {
  AiGateNotice,
  Evidence,
  NotConfigured,
  PlainText,
  ProjectSelect,
  RunMeta,
  SeverityText,
  TextList,
  useAiGate,
  useProjects,
} from '../pm/pmKit';
import { useReviewApi } from './reviewKit';

function Items({ title, items }: { title: string; items: ReadinessItem[] }) {
  if (!items.length) return null;
  return (
    <div className="flex flex-col gap-1">
      <h4 className="m-0 text-[0.9rem]">{title}</h4>
      <ul className="m-0 flex list-none flex-col gap-1 p-0">
        {items.map((i, idx) => (
          <li key={idx} className="rounded-control border border-line p-2">
            <div className="flex flex-wrap items-baseline gap-2">
              <strong className="wrap-anywhere">{i.title}</strong>
              <SeverityText value={i.severity} />
            </div>
            <PlainText>{i.detail}</PlainText>
            <Evidence refs={i.evidence_refs} />
          </li>
        ))}
      </ul>
    </div>
  );
}

export function ReadinessPanel({ view }: { view: ReadinessView }) {
  const auth = view.authoritative;
  const ai = view.ai_advisory;
  const out = ai?.run.output;
  return (
    <div className="flex flex-col gap-3" data-testid="readiness">
      <section
        className="card flex flex-col gap-2"
        aria-label="Deterministic result"
        data-testid="authoritative"
      >
        <h3 className="m-0 text-base">Quality gates (authoritative)</h3>
        <p className="m-0">
          Status: <strong data-testid="gate-status">{labelize(auth.status)}</strong>
          {auth.owner_decision
            ? ` · owner decision: ${labelize(auth.owner_decision.decision)}`
            : ' · no owner decision'}
        </p>
        {auth.gates.length === 0 && (
          <p className="m-0 text-muted">Not assessed yet. Assess it in the QA Manager.</p>
        )}
        <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[0.85rem]">
          {auth.gates.map((g) => (
            <li key={g.gate_id}>
              {g.label}: <strong>{labelize(g.result)}</strong>
              {g.required ? '' : ' (optional)'} — {g.summary}
            </li>
          ))}
        </ul>
        <p className="m-0 text-[0.75rem] text-muted">{view.decision_authority}</p>
      </section>
      <section className="card flex flex-col gap-2" aria-label="AI analysis" data-testid="ai-advisory">
        <h3 className="m-0 text-base">AI analysis (advisory — never an approval)</h3>
        {!ai && <p className="m-0 text-muted">No AI analysis yet.</p>}
        {ai && (
          <>
            <RunMeta run={ai.run} />
            {ai.conflicts_with_gates && (
              <Notice kind="warning">
                The AI suggested “{labelize(ai.recommended_decision ?? '')}”, which the quality gates do not
                allow. It is shown as “{labelize(ai.effective_ai_recommendation)}”.
              </Notice>
            )}
            <p className="m-0">
              AI recommendation:{' '}
              <strong data-testid="ai-recommendation">{labelize(ai.effective_ai_recommendation)}</strong>
            </p>
            <p className="m-0 text-[0.8rem] text-muted">{ai.note}</p>
            {ai.run.status === 'failed' && (
              <ErrorState title="The analysis failed" message={ai.run.error?.message ?? 'Unknown error.'} />
            )}
            {out && (
              <>
                <PlainText>{out.summary}</PlainText>
                <Items title="Critical blockers" items={out.critical_blockers} />
                <Items title="Outstanding verification" items={out.outstanding_verification} />
                <Items title="Known risks" items={out.known_risks} />
                <div className="text-[0.85rem]">
                  <strong>Suggested QA actions:</strong>
                  <TextList items={out.suggested_qa_actions} empty="None." />
                </div>
                <div className="text-[0.85rem]">
                  <strong>Rationale:</strong>{' '}
                  <span className="whitespace-pre-wrap">{out.decision_rationale}</span>
                </div>
                <div className="text-[0.85rem]">
                  <strong>Missing information:</strong>
                  <TextList items={out.missing_information} empty="None reported." />
                </div>
              </>
            )}
          </>
        )}
      </section>
      <p className="m-0 text-[0.75rem] text-muted">
        Only the owner approves a release, in the QA Manager. This page never records an approval.
      </p>
    </div>
  );
}

export default function ReleaseReadiness() {
  useDocumentTitle('AI release readiness');
  const gate = useAiGate();
  const reviewApi = useReviewApi();
  const api = useApi();
  const { projects } = useProjects();
  const [params, setParams] = useSearchParams();
  const projectId = params.get('project') ?? '';
  const rcId = params.get('rc') ?? '';
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const releases = useLoader(
    (signal) =>
      projectId
        ? api.qa.listReleases(projectId, { limit: 50 }, signal).then((r) => r.data.items)
        : Promise.resolve([]),
    `rcs:${projectId}`,
  );
  const view = useLoader(
    (signal) =>
      reviewApi && projectId && rcId
        ? reviewApi.getReadiness(projectId, rcId, signal)
        : Promise.resolve(undefined),
    `readiness:${projectId}:${rcId}:${reviewApi ? 1 : 0}`,
  );
  if (!gate.configured) return <NotConfigured />;
  const start = async () => {
    if (!reviewApi) return;
    setBusy(true);
    setError(null);
    try {
      view.setData(await reviewApi.startReadiness(projectId, rcId));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="flex flex-col gap-4">
      <AiGateNotice gate={gate} />
      <div className="flex flex-wrap items-end gap-3">
        <div className="max-w-sm">
          <ProjectSelect
            projects={projects}
            value={projectId}
            onChange={(id) => setParams(id ? { project: id } : {})}
          />
        </div>
        <label className="flex flex-col gap-1 text-[0.85rem]">
          Release candidate
          <select
            aria-label="Release candidate"
            value={rcId}
            onChange={(e) =>
              setParams({ project: projectId, ...(e.target.value ? { rc: e.target.value } : {}) })
            }
          >
            <option value="">Choose a release candidate</option>
            {(releases.data ?? []).map((r) => (
              <option key={r.rc_id} value={r.rc_id}>
                {r.name} ({labelize(r.environment)})
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className="btn btn-primary"
          disabled={!gate.canRun || !projectId || !rcId || busy}
          onClick={() => void start()}
        >
          {busy ? 'Starting…' : 'Run AI readiness analysis'}
        </button>
      </div>
      {projectId && releases.data?.length === 0 && (
        <p className="m-0 text-muted">
          No release candidates in this project. Create one in the <Link to="/qa">QA Manager</Link>.
        </p>
      )}
      {error && <Notice kind="error">{error}</Notice>}
      {view.loading && projectId && rcId && <Loading label="Loading readiness…" />}
      {view.error && !view.data && <ErrorState message={errorMessage(view.error)} />}
      {view.data && <ReadinessPanel view={view.data} />}
    </div>
  );
}
