import { ErrorState, Loading, Notice } from '../../../../components/States';
import { useDocumentTitle } from '../../../../hooks/useDocumentTitle';
import { errorMessage } from '../../../../services/apiClient';
import { labelize } from '../../../../utils/format';
import { useLoader } from '../../qa/pageKit';
import { NotConfigured, useAiGate } from '../pm/pmKit';
import { useReviewApi } from './reviewKit';

export default function WorkflowTemplates() {
  useDocumentTitle('Review workflow templates');
  const gate = useAiGate();
  const api = useReviewApi();
  const state = useLoader(
    (signal) => (api ? api.getWorkflowTemplates(signal) : Promise.resolve(undefined)),
    `review-templates:${api ? 1 : 0}`,
  );
  if (!gate.configured) return <NotConfigured />;
  if (state.loading) return <Loading label="Loading templates…" />;
  if (state.error && !state.data) return <ErrorState message={errorMessage(state.error)} />;
  const c = state.data;
  if (!c) return null;
  return (
    <div className="flex flex-col gap-4" data-testid="workflow-templates">
      <Notice kind="info">
        Templates are guidance: the platform never runs a template automatically. AI-assisted steps are
        advisory; human steps are decisions only a person makes. Custom templates are not available in this
        version.
      </Notice>
      <section className="card" aria-label="Templates">
        <h2 className="mt-0 text-base">Templates</h2>
        <ul className="m-0 flex list-none flex-col gap-3 p-0">
          {c.templates.map((t) => (
            <li key={t.template_id} data-testid="template">
              <strong>{t.name}</strong>
              <p className="m-0 text-[0.85rem] text-muted">{t.purpose}</p>
              <ol className="m-0 pl-5 text-[0.85rem]">
                {t.steps.map((s, i) => (
                  <li key={i}>
                    {labelize(s.step)} — {labelize(s.kind)}
                    {s.advisory ? ' (advisory)' : ''}
                  </li>
                ))}
              </ol>
            </li>
          ))}
        </ul>
      </section>
      <section className="card" aria-label="Development lifecycle">
        <h2 className="mt-0 text-base">Development lifecycle</h2>
        <ol className="m-0 pl-5 text-[0.85rem]">
          {c.lifecycle.map((s) => (
            <li key={s.position}>
              {s.stage} <span className="text-muted">— {s.control}</span>
            </li>
          ))}
        </ol>
      </section>
    </div>
  );
}
