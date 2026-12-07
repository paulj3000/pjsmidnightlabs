/**
 * AI QA dashboard (§51). Two strictly separate parts:
 * - Measured: facts from stored QA records and CI reports (untested requirements, failed automated tests, defects
 *   requiring analysis or awaiting retest). Nothing here comes from AI.
 * - AI findings: open recommendations and recent analyses of the `qa.*` features, labelled "Simulated" when they
 *   came from the Simulated provider. They are proposals, never verified defects or test results.
 * Read-only: it never starts an analysis or changes a record.
 */
import { Link, useSearchParams } from 'react-router';
import { StatTile } from '../../../../components/Platform';
import { EmptyState, ErrorState, Loading } from '../../../../components/States';
import { useDocumentTitle } from '../../../../hooks/useDocumentTitle';
import { errorMessage } from '../../../../services/apiClient';
import type { DefectBrief, QaRecommendationView, QaRunBrief } from '../../../../types/aiQa';
import { formatDateTime, labelize } from '../../../../utils/format';
import { useLoader } from '../../qa/pageKit';
import {
  AiGateNotice,
  NotConfigured,
  ProjectSelect,
  SeverityText,
  useAiGate,
  useProjects,
} from '../pm/pmKit';
import { NeverPassedNote, useQaApi } from './qaKit';

const FEATURE_PATH: Record<string, string> = {
  'qa.manager_report': 'manager',
  'qa.test_plan': 'plan',
  'qa.test_cases': 'cases',
  'qa.manual_assistant': 'manual',
  'qa.visual_review': 'visual',
  'qa.regression': 'regression',
  'qa.coverage': 'coverage',
  'qa.defect_analysis': 'defects',
  'qa.failure_analysis': 'failures',
};

function SimulatedLabel({ show, label }: { show: boolean | null | undefined; label?: string | null }) {
  if (!show) return null;
  return (
    <span
      className="rounded-control border border-warn px-1.5 text-[0.75rem] font-semibold text-warn"
      data-testid="simulated"
    >
      {label ?? 'Simulated'}
    </span>
  );
}

function Panel({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="card flex flex-col gap-2" aria-label={title}>
      <h3 className="m-0 text-base">{title}</h3>
      {children}
    </section>
  );
}

function None() {
  return <p className="m-0 text-muted">None.</p>;
}

function DefectList({ items }: { items: DefectBrief[] }) {
  if (!items.length) return <None />;
  return (
    <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[0.85rem]">
      {items.map((d) => (
        <li key={d.defect_id} className="flex flex-wrap items-baseline gap-2" data-testid="measured-defect">
          <Link to={`/qa/defects/${encodeURIComponent(d.defect_id)}`}>{d.key ?? d.defect_id}</Link>
          <span className="wrap-anywhere">{d.title}</span>
          {d.severity && <SeverityText value={d.severity} />}
          {d.status && <span className="text-muted">{labelize(d.status)}</span>}
        </li>
      ))}
    </ul>
  );
}

function RecommendationList({ items }: { items: QaRecommendationView[] }) {
  if (!items.length) return <None />;
  return (
    <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[0.85rem]">
      {items.map((r) => (
        <li
          key={r.recommendation_id}
          className="flex flex-wrap items-baseline gap-2"
          data-testid="ai-recommendation"
        >
          <Link
            to={`/ai/recommendations/${encodeURIComponent(r.recommendation_id)}`}
            className="wrap-anywhere"
          >
            {r.title}
          </Link>
          <span className="text-muted">{labelize(r.status)}</span>
          <SimulatedLabel show={r.simulated} label={r.label} />
        </li>
      ))}
    </ul>
  );
}

function AnalysisList({ items, projectId }: { items: QaRunBrief[]; projectId: string }) {
  if (!items.length) return <None />;
  return (
    <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[0.85rem]">
      {items.map((r) => (
        <li key={r.run_id} className="flex flex-wrap items-baseline gap-2" data-testid="ai-analysis">
          <Link
            to={`/ai/qa/${FEATURE_PATH[r.feature] ?? ''}?project=${encodeURIComponent(projectId)}&run=${encodeURIComponent(r.run_id)}`}
          >
            {labelize(r.feature.replace('qa.', ''))}
          </Link>
          <span className="text-muted">{labelize(r.status)}</span>
          <span className="text-muted">{formatDateTime(r.created_at)}</span>
          <SimulatedLabel show={r.simulated} label={r.label} />
        </li>
      ))}
    </ul>
  );
}

export default function Dashboard() {
  useDocumentTitle('AI QA Manager');
  const qa = useQaApi();
  const gate = useAiGate();
  const { projects } = useProjects();
  const [params, setParams] = useSearchParams();
  const projectId = params.get('project') ?? '';
  const state = useLoader(
    (signal) => (qa && projectId ? qa.getDashboard(projectId, signal) : Promise.resolve(null)),
    `qa-dashboard:${projectId}:${Boolean(qa)}`,
  );
  if (!qa) return <NotConfigured />;
  const d = state.data;
  const facts = d?.measured.facts;
  return (
    <div className="flex flex-col gap-4">
      <AiGateNotice gate={gate} />
      <div className="max-w-sm">
        <ProjectSelect
          projects={projects}
          value={projectId}
          onChange={(id) => {
            const next = new URLSearchParams(params);
            if (id) next.set('project', id);
            else next.delete('project');
            setParams(next, { replace: true });
          }}
        />
      </div>
      {!projectId && (
        <EmptyState title="Choose a project">
          The AI QA dashboard summarises one project at a time.
        </EmptyState>
      )}
      {projectId && state.error && <ErrorState message={errorMessage(state.error)} />}
      {projectId && !d && !state.error && <Loading />}
      {d && facts && (
        <>
          <section className="flex flex-col gap-3" aria-label="Measured QA facts" data-testid="measured">
            <div>
              <h2 className="m-0 text-lg">Measured</h2>
              <p className="m-0 text-[0.8rem] text-muted">{d.measured.label}</p>
            </div>
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              <StatTile label="Active test cases" value={facts.active_cases ?? 0} />
              <StatTile label="Never executed" value={facts.cases_never_executed ?? 0} />
              <StatTile
                label="Requirements without cases"
                value={facts.requirements_without_linked_cases ?? 0}
                tone={(facts.requirements_without_linked_cases ?? 0) > 0 ? 'warn' : undefined}
              />
              <StatTile
                label="Failing automated suites"
                value={d.measured.failed_automated_tests.length}
                tone={d.measured.failed_automated_tests.length > 0 ? 'bad' : undefined}
              />
            </div>
            <div className="grid gap-3 md:grid-cols-2">
              <Panel title="Untested requirements">
                {d.measured.untested_requirements.length ? (
                  <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[0.85rem]">
                    {d.measured.untested_requirements.map((r) => (
                      <li key={r.requirement_id} className="wrap-anywhere">
                        <code>{r.key ?? r.requirement_id}</code> {r.title}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <None />
                )}
              </Panel>
              <Panel title="Failed automated tests">
                {d.measured.failed_automated_tests.length ? (
                  <ul className="m-0 flex list-none flex-col gap-2 p-0 text-[0.85rem]">
                    {d.measured.failed_automated_tests.map((r) => (
                      <li key={r.report_id} data-testid="failed-report">
                        <Link to={`/qa/automated/${encodeURIComponent(r.report_id)}`}>
                          {r.suite || r.report_id}
                        </Link>{' '}
                        <span className="text-muted">
                          {r.framework} · {r.branch} · {r.commit_sha?.slice(0, 7)}
                        </span>
                        <ul className="m-0 list-disc pl-5">
                          {r.failed_tests.map((t) => (
                            <li key={t.index} className="wrap-anywhere">
                              {t.name}
                            </li>
                          ))}
                        </ul>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <None />
                )}
              </Panel>
              <Panel title="Defects requiring analysis">
                <DefectList items={d.measured.defects_requiring_analysis} />
              </Panel>
              <Panel title="Defects awaiting retest">
                <DefectList items={d.measured.defects_awaiting_retest} />
              </Panel>
            </div>
          </section>
          <section className="flex flex-col gap-3" aria-label="AI findings" data-testid="ai-findings">
            <div>
              <h2 className="m-0 text-lg">AI findings</h2>
              <p className="m-0 text-[0.8rem] text-muted">{d.ai.label}</p>
            </div>
            <div className="grid gap-3 md:grid-cols-2">
              <Panel title="Recommended QA tests">
                <RecommendationList items={d.ai.recommended_tests} />
              </Panel>
              <Panel title="AI-generated QA plans">
                <RecommendationList items={d.ai.qa_plans} />
              </Panel>
              <Panel title="Suggested regression tests">
                <RecommendationList items={d.ai.regression_tests} />
              </Panel>
              <Panel title="Proposed defects and tasks">
                <RecommendationList items={[...d.ai.proposed_defects, ...d.ai.proposed_tasks]} />
              </Panel>
              <Panel title="Recent AI QA analyses">
                <AnalysisList items={d.ai.recent_analyses} projectId={projectId} />
              </Panel>
              <Panel title="Related">
                <p className="m-0 text-[0.85rem]">
                  Visual QA: {d.visual_qa.enabled ? 'enabled for this project' : 'off for this project'}
                  {d.visual_qa.enabled && !d.visual_qa.external_providers_allowed
                    ? ' (Simulated or local providers only)'
                    : ''}
                  .
                </p>
                <p className="m-0 text-[0.85rem]">{d.related.code_review}</p>
                <p className="m-0 text-[0.85rem]">
                  {d.related.release_readiness} <Link to="/qa/readiness">Release readiness</Link>
                </p>
              </Panel>
            </div>
            <div>
              <Link to="/ai/recommendations">Open the Recommendation Center</Link>
            </div>
            <NeverPassedNote />
          </section>
        </>
      )}
    </div>
  );
}
